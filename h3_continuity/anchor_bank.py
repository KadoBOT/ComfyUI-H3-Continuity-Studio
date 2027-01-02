"""Multi-Scene Location Root Anchor Bank and Bridge / Video Layer anchor resolution.

Tracks canonical scene/location establishment roots across `Timeline` boxes so:
1. `Scene A -> Scene B -> Scene A` (`box.cut and box.new_scene`) returns anchor back to Scene A's
   canonical first clean establishment take (`mode='cut_memory'`, `same_shot=False`), and subsequent
   continuations / same-scene cuts in the returned Scene A inherit that canonical root instead of
   compounding multi-hop visual-memory drift; brand-new unseen locations still return `None` (`passthrough`).
2. Video Layers anchor to their host clip's resolved canonical scene root.
3. Bridges (`insert`, `flf2va`, `edit`) anchor to `before`'s resolved canonical scene root, flagging
   cross-scene joins (`cross_scene=True`) so `H3C_ContinuityProtection` auto-selects `'photometric'`'s
   smooth `[0.22, 0.42]` lighting-shift gate across distinct scenes.
"""

from __future__ import annotations

import copy
import json
import os
import re
from typing import NamedTuple

from . import bridges, store, story_bible, timeline


_ENV_ROLES = frozenset(("environment", "location", "place", "setting", "backdrop", "room", "scene", "scene_layout"))
_BEING_ROLES = frozenset(("appearance", "clothing", "pose", "object", "prop", "identity", "voice"))

_ENV_KEYWORDS_RE = re.compile(
    r"\b(?:"
    r"environment|backdrop|setting|location|plate|scenery|architecture|landscape|"
    r"interior|exterior|indoors|outdoors|room|kitchen|bedroom|bathroom|living\s+room|"
    r"dining\s+room|hallway|corridor|lobby|foyer|office|studio|workshop|laboratory|lab|"
    r"warehouse|factory|garage|basement|attic|cellar|rooftop|balcony|terrace|courtyard|"
    r"porch|street|alley|sidewalk|avenue|road|highway|intersection|bridge|tunnel| plaza|"
    r"square|market|park|forest|woods|jungle|beach|shore|desert|mountain|valley|canyon|"
    r"field|meadow|garden|hospital|clinic|ward|school|classroom|library|church|temple|"
    r"cathedral|museum|gallery|theater|cinema|stage|arena|stadium|gym|bar|pub|club|"
    r"cafe|diner|restaurant|bakery|shop|store|mall|supermarket|station|airport|cabin|"
    r"cockpit|train|subway|deck|ship|dock|harbor|pier|prison|cell|courtroom|palace|castle|"
    r"house|home|apartment|mansion|cottage|shack|barn"
    r")\b",
    re.IGNORECASE,
)

_BEING_KEYWORDS_RE = re.compile(
    r"\b(?:"
    r"appearance|clothing|outfit|wardrobe|costume|dressed|wearing|portrait|headshot|face|"
    r"woman|man|girl|boy|person|people|character|actor|actress|hero|heroine|villain|"
    r"protagonist|child|elderly|teenager|lady|gentleman|figure|creature|animal|dog|cat|"
    r"prop|weapon|vehicle|tool|holding|carries|carrying"
    r")\b",
    re.IGNORECASE,
)

_PIN_LOCATION_LABEL_RE = re.compile(
    r"\b(?:"
    r"scene|place|location|environment|setting|backdrop|plate|room|anchor|root|"
    r"establishing|lighting|palette|interior|exterior|kitchen|street|office|house|"
    r"apartment|studio|hallway|corridor|alley|rooftop|forest|park|beach|hospital|bar|cafe"
    r")\b",
    re.IGNORECASE,
)

_PIN_CHARACTER_ONLY_RE = re.compile(
    r"^\s*(?:showing\s+)?(?:character|actor|person|face|appearance|outfit|wardrobe|clothing|pose)\b",
    re.IGNORECASE,
)


class LocationAnchor(NamedTuple):
    root_index: int
    root_box_id: str
    match_kind: str
    key: tuple


def _norm_text(value) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.strip().lower().split())


def _entry_is_imported(entry) -> bool:
    if not isinstance(entry, dict):
        return False
    return bool(
        entry.get("imported")
        or (entry.get("timeline") or {}).get("imported")
        or entry.get("has_latents") is False
    )


def _box_is_imported(parsed, index: int, entries=None) -> bool:
    if timeline.is_imported(parsed, index):
        return True
    if isinstance(entries, dict):
        entry = entries.get(index + 1)
        if entry is not None and store.box_of(entry) == parsed.boxes[index].id and _entry_is_imported(entry):
            return True
    return False


def is_in_chain_appearance_reset(parsed, index: int) -> bool:
    """True when box `index` resets visual root mid-chain (non-cut `new_scene`, non-`new_scene` `plate_changes`,
    or a mid-clip `frame > 0` plate change). A `cut=True, new_scene=True` box with `frame == 0` `plate_changes`
    defers to the Location Root Anchor Bank so plate-revision returns match their earlier establishment take."""
    box = parsed.boxes[index]
    if box.new_scene and not box.cut:
        return True
    if not box.plate_changes:
        return False
    if not (box.cut and box.new_scene):
        return True
    return any(isinstance(ch, dict) and int(ch.get("frame", 0) or 0) > 0 for ch in box.plate_changes)


def _bible_index(parsed):
    bible = getattr(parsed, "bible", None)
    raw_entities = bible.get("entities") if isinstance(bible, dict) else None
    by_id = {}
    places_by_name = {}
    non_place_slots = set()
    place_slot_owners = {}
    if isinstance(raw_entities, list):
        for item in raw_entities:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                continue
            eid = item["id"]
            kind = item.get("kind")
            by_id[eid] = item
            pics = list(item.get("pictures") or ())
            for lk in item.get("looks") or ():
                if isinstance(lk, dict):
                    pics.extend(lk.get("pictures") or ())
            valid_pics = [s for s in pics if timeline.is_picture_slot(s)]
            if kind == "place":
                nname = _norm_text(item.get("name"))
                if nname and nname not in places_by_name:
                    places_by_name[nname] = item
                for slot in valid_pics:
                    place_slot_owners.setdefault(slot, item)
            elif kind in ("character", "prop"):
                non_place_slots.update(valid_pics)

    # Characters/props must never masquerade as shared location plates unless also explicitly owned by a place entity.
    non_place_slots -= set(place_slot_owners)
    return by_id, places_by_name, non_place_slots, place_slot_owners


def _safe_look_at(entity: dict, ids: list[str], index: int, position: dict[str, int]) -> int:
    looks = entity.get("looks")
    if not isinstance(looks, list) or not looks:
        return 0
    chosen, start = 0, -1
    for number, look in enumerate(looks, 1):
        if not isinstance(look, dict):
            continue
        at = position.get(look.get("from"))
        if at is not None and start < at <= index:
            chosen, start = number, at
    return chosen


def _safe_wording(entity: dict, look_num: int) -> str:
    looks = entity.get("looks")
    if look_num and isinstance(looks, list) and 1 <= look_num <= len(looks) and isinstance(looks[look_num - 1], dict):
        return str(looks[look_num - 1].get("description") or "")
    return str(entity.get("description") or "")


def _safe_pictures_at(entity: dict, ids: list[str], index: int, position: dict[str, int]) -> tuple[str, ...]:
    base_pics = [s for s in (entity.get("pictures") or ()) if timeline.is_picture_slot(s)]
    looks = entity.get("looks")
    if not isinstance(looks, list) or not looks:
        return tuple(sorted(set(base_pics), key=timeline.slot_number))
    chosen, start = base_pics, -1
    for look in looks:
        if not isinstance(look, dict):
            continue
        at = position.get(look.get("from"))
        lpics = [s for s in (look.get("pictures") or ()) if timeline.is_picture_slot(s)]
        if lpics and at is not None and start < at <= index:
            chosen, start = lpics, at
    return tuple(sorted(set(chosen), key=timeline.slot_number))


def _look_compatibility_token(entity: dict, ids: list[str], index: int, position: dict[str, int]) -> tuple:
    """Return a hashable look token matching identical `look_at` indices and look reverts with identical wording+pictures."""
    looks = entity.get("looks")
    if not isinstance(looks, list) or not looks:
        return ("look", 0)
    look_num = _safe_look_at(entity, ids, index, position)
    desc = _norm_text(_safe_wording(entity, look_num))
    pics = _safe_pictures_at(entity, ids, index, position)
    if desc or pics:
        return ("sig", desc, pics)
    return ("look", look_num)


def _place_identity(parsed, index: int, ids: list[str], position: dict[str, int], bible_info) -> tuple | None:
    """Return `(place_key, look_token, entity_or_none)` for box `index`, or `None` when unset."""
    by_id, places_by_name, _, _ = bible_info
    story_list = getattr(parsed, "story", ()) or ()
    story_item = story_list[index] if 0 <= index < len(story_list) and isinstance(story_list[index], dict) else {}
    sched = story_item.get("schedule")
    raw_place = sched.get("place") if isinstance(sched, dict) else None

    if raw_place is None:
        cast_map = story_item.get("cast")
        if isinstance(cast_map, dict):
            linked_places = []
            for target_id in cast_map.values():
                ent = by_id.get(target_id)
                if ent is not None and ent.get("kind") == "place" and ent["id"] not in linked_places:
                    linked_places.append(ent["id"])
            if len(linked_places) == 1:
                raw_place = linked_places[0]

    if not isinstance(raw_place, str) or not raw_place.strip():
        return None

    clean = raw_place.strip()
    norm = _norm_text(clean)
    if not norm:
        return None

    entity = by_id.get(clean)
    if entity is None:
        entity = places_by_name.get(norm)
    if entity is not None:
        # Only accept bible entities that represent places (ignore accidental character ID in malformed data).
        if entity.get("kind") not in (None, "place"):
            return None
        look_tok = _look_compatibility_token(entity, ids, index, position)
        return (("entity", entity["id"]), look_tok, entity)
    return (("name", norm), ("look", 0), None)


def _slot_revision_sig(parsed, index: int, slot: str) -> tuple:
    eff = timeline.effective_plates(parsed, index, frame=0)
    if slot in eff:
        rev = eff[slot]
        img = rev.get("image")
        img_sig = json.dumps(img, sort_keys=True, default=str) if img is not None else ""
        return ("plate", rev.get("id"), img_sig)
    repl = (getattr(parsed, "reference_replacements", None) or {}).get(slot)
    if repl is not None:
        return ("repl", json.dumps(repl, sort_keys=True, default=str))
    return ("slot", slot)


def _is_environment_clause(text: str) -> bool:
    if not text:
        return False
    has_env = bool(_ENV_KEYWORDS_RE.search(text))
    if not has_env:
        return False
    # Explicit environment/setting/backdrop/location role phrasing wins even if people are later mentioned in the shot.
    if re.search(
        r"\b(?:whose\s+environment|provides?\s+the\s+(?:\w+\s+){0,2}?(?:environment|backdrop|setting)|"
        r"serves?\s+as\s+the\s+(?:\w+\s+){0,2}?(?:environment|backdrop|setting)|"
        r"environment\s+(?:in|from|of|plate)|location\s+(?:in|from|of|plate)|setting\s+(?:in|from|of))\b",
        text,
        re.IGNORECASE,
    ):
        return True
    first_clause = re.split(r"[.;\n]", text, maxsplit=1)[0]
    if _BEING_KEYWORDS_RE.search(first_clause) and not re.search(r"\b(?:environment|plate|backdrop|location|setting)\b", first_clause, re.IGNORECASE):
        return False
    return True


def _prompt_binds_slot_as_environment(full_prompt: str, slot: str) -> bool:
    if not full_prompt:
        return False
    slot_re = re.compile(rf"(?<![\w@])@{re.escape(slot)}(?!\w)", re.IGNORECASE)

    # 1. Check `<Subject N> is ...` definitions first.
    subj_lines = story_bible.subject_lines(full_prompt)
    matched_in_subject = False
    for _label, (_s, _e, body) in subj_lines.items():
        if slot_re.search(body):
            matched_in_subject = True
            if _is_environment_clause(body):
                return True

    # If `<Subject N>` strictly bound `@slot` as a character/prop appearance definition, do not override from prose.
    if matched_in_subject:
        return False

    # 2. Check local clauses around inline `@imageN` mentions in freeform/T2VA/Ref2VA prose.
    for match in slot_re.finditer(full_prompt):
        left = max(0, match.start() - 80)
        right = min(len(full_prompt), match.end() + 80)
        window = full_prompt[left:right]
        # Isolate the sentence/line containing the mention.
        before_part = re.split(r"[.!?\n]", full_prompt[left:match.start()])[-1]
        after_part = re.split(r"[.!?\n]", full_prompt[match.end():right])[0]
        sentence = f"{before_part} @{slot} {after_part}"
        if _is_environment_clause(sentence) or _is_environment_clause(window):
            return True
    return False


def _env_plate_keys(parsed, index: int, ids: list[str], position: dict[str, int], bible_info) -> list[tuple]:
    """Return ordered, deduplicated environment/location `@imageN` plate keys active on box `index`."""
    _, _, non_place_slots, place_slot_owners = bible_info
    box = parsed.boxes[index]
    disabled = getattr(parsed, "disabled_refs", ()) or ()
    scene_map_slot = (getattr(parsed, "scene_map_slots", None) or {}).get(index)

    full_prompt = timeline.assemble_prompt(parsed, index)
    mentioned_images = []
    for kind, slot in timeline.mentions(full_prompt):
        if (
            kind == "image"
            and not timeline.reference_disabled(slot, disabled)
            and slot != scene_map_slot
            and slot not in mentioned_images
        ):
            mentioned_images.append(slot)

    fresh = timeline.is_fresh(parsed, index)
    first_slot = (
        box.first
        if (fresh and box.first and not timeline.reference_disabled(box.first, disabled) and box.first != scene_map_slot)
        else ""
    )

    spec_env_slots = set()
    spec_being_slots = set()
    spec = box.prompt_spec if isinstance(getattr(box, "prompt_spec", None), dict) else None
    if spec is not None:
        for subj in spec.get("subject_definitions") or ():
            if not isinstance(subj, dict):
                continue
            desc = str(subj.get("description") or "")
            sources = subj.get("sources") or ()
            roles = {str(src.get("role") or "").strip().lower() for src in sources if isinstance(src, dict)}
            subj_is_env = bool(roles & _ENV_ROLES) or (not (roles & _BEING_ROLES) and _is_environment_clause(desc))
            for src in sources:
                if not isinstance(src, dict):
                    continue
                slot = src.get("slot") or str(src.get("reference") or "").lstrip("@")
                if not timeline.is_picture_slot(slot) or timeline.reference_disabled(slot, disabled) or slot == scene_map_slot:
                    continue
                role = str(src.get("role") or "").strip().lower()
                if role in _ENV_ROLES or (not role and subj_is_env):
                    spec_env_slots.add(slot)
                elif role in _BEING_ROLES:
                    spec_being_slots.add(slot)

    box_blocked = (non_place_slots | spec_being_slots) - spec_env_slots

    keys = []

    def add_key(k: tuple):
        if k not in keys:
            keys.append(k)

    # 1. Active `Timeline.plates` revision used on this box (`@imageN` mention, fresh `first` slot, or frame-0 plate_change).
    eff_plates = timeline.effective_plates(parsed, index, frame=0)
    frame0_changed_slots = {
        ch.get("slot")
        for ch in (box.plate_changes or ())
        if isinstance(ch, dict) and int(ch.get("frame", 0) or 0) == 0 and ch.get("revision")
    }
    used_for_plates = set(mentioned_images) | ({first_slot} if first_slot else set()) | frame0_changed_slots
    for slot in sorted(eff_plates, key=timeline.slot_number):
        if (
            slot in used_for_plates
            and slot not in box_blocked
            and not timeline.reference_disabled(slot, disabled)
            and slot != scene_map_slot
        ):
            add_key(("env_plate", slot, _slot_revision_sig(parsed, index, slot)))

    # 2. Bible `kind == "place"` pictures actively referenced on this box within the place's active/compatible look.
    for slot in mentioned_images:
        if slot in place_slot_owners:
            ent = place_slot_owners[slot]
            active_pics = _safe_pictures_at(ent, ids, index, position)
            if slot in active_pics or not ent.get("looks"):
                look_tok = _look_compatibility_token(ent, ids, index, position)
                add_key(("env_plate", slot, _slot_revision_sig(parsed, index, slot), look_tok))

    # 3. Structured `prompt_spec` `role == "environment"` sources.
    for slot in sorted(spec_env_slots, key=timeline.slot_number):
        add_key(("env_plate", slot, _slot_revision_sig(parsed, index, slot)))

    # 4. `reference_descriptions` describing a mentioned `@imageN` slot as an environment/location.
    ref_descs = getattr(parsed, "reference_descriptions", None) or {}
    if isinstance(ref_descs, dict):
        for slot in mentioned_images:
            if slot not in box_blocked and isinstance(ref_descs.get(slot), str) and _is_environment_clause(ref_descs[slot]):
                add_key(("env_plate", slot, _slot_revision_sig(parsed, index, slot)))

    # 5. Raw / compiled prompt environment `@imageN` bindings.
    for slot in mentioned_images:
        if slot not in box_blocked and _prompt_binds_slot_as_environment(full_prompt, slot):
            add_key(("env_plate", slot, _slot_revision_sig(parsed, index, slot)))

    return keys


def _is_explicit_location_memory_item(item: dict, place_names: set[str]) -> bool:
    if not isinstance(item, dict):
        return False
    if item.get("anchor") is True:
        return True
    role = str(item.get("role") or "").strip().lower()
    if role in _ENV_ROLES or role in ("lighting", "anchor"):
        return True
    raw_label = item.get("label")
    if not isinstance(raw_label, str) or not raw_label.strip():
        return False
    norm_label = _norm_text(raw_label)
    if not norm_label or norm_label == "visual continuity":
        return False
    if _PIN_CHARACTER_ONLY_RE.search(norm_label) and not _PIN_LOCATION_LABEL_RE.search(norm_label):
        return False
    if norm_label in place_names or any(pname and pname in norm_label for pname in place_names):
        return True
    return bool(_PIN_LOCATION_LABEL_RE.search(norm_label))


def _selected_memory_target(parsed, index: int) -> int | None:
    """First valid earlier box referenced by a same-scene (`new_scene=False`) `memory='selected'` cut."""
    box = parsed.boxes[index]
    if not box.cut or box.new_scene or box.memory != "selected":
        return None
    for item in box.memories:
        if not isinstance(item, dict):
            continue
        candidates = [i for i, source in enumerate(parsed.boxes) if source.id == item.get("box")]
        if len(candidates) != 1:
            continue
        source = candidates[0]
        frame = item.get("frame", 0)
        if type(frame) is not int or frame < 0:
            continue
        if (
            source >= index
            if parsed.tracks is None
            else timeline.box_start(parsed, source) * timeline.FPS + frame
            >= timeline.box_start(parsed, index) * timeline.FPS
        ):
            continue
        return source
    return None


class LocationAnchorBank:
    """Per-track canonical location root registry across `parsed.boxes`."""

    def __init__(self, parsed, *, track_for: int = 0, entries=None):
        self.parsed = parsed
        self.entries = entries
        self.resolved_roots: dict[int, int | None] = {}
        self.canonical_roots: dict[int, int] = {}
        self.matches: dict[int, LocationAnchor] = {}
        self.place_roots: dict[tuple, int] = {}
        self.plate_roots: dict[tuple, tuple[int, tuple | None]] = {}
        self.place_identities: dict[int, tuple | None] = {}
        if parsed.boxes and 0 <= track_for < len(parsed.boxes):
            self._build(track_for)

    def _build(self, track_for: int) -> None:
        parsed = self.parsed
        ids = [b.id for b in parsed.boxes]
        position = {bid: idx for idx, bid in enumerate(ids)}
        bible_info = _bible_index(parsed)
        _, places_by_name, _, _ = bible_info
        place_names = set(places_by_name)
        indices = timeline.track_indices(parsed, track_for)
        track_order = {idx: pos for pos, idx in enumerate(indices)}

        for pos, idx in enumerate(indices):
            if timeline.clip_disabled(parsed, idx):
                self.resolved_roots[idx] = None
                self.canonical_roots[idx] = idx
                self.place_identities[idx] = None
                continue
            box = parsed.boxes[idx]
            place_info = _place_identity(parsed, idx, ids, position, bible_info)
            self.place_identities[idx] = place_info
            plate_keys = _env_plate_keys(parsed, idx, ids, position, bible_info)

            chain = timeline.continuation_chain(parsed, idx)
            prior_root: int | None = None
            matched: LocationAnchor | None = None

            if len(chain) >= 2:
                resets = [i for i in chain if is_in_chain_appearance_reset(parsed, i)]
                if resets:
                    latest = resets[-1]
                    prior_root = None if latest == idx else latest
                else:
                    head = chain[0]
                    head_root = self.resolved_roots.get(head)
                    prior_root = head if head_root is None else head_root
            elif pos == 0 or not box.cut or is_in_chain_appearance_reset(parsed, idx):
                prior_root = None
            elif box.new_scene:
                matched = self._match_returning_location(
                    idx, pos, indices, track_order, ids, position, place_info, plate_keys, place_names
                )
                if matched is not None:
                    prior_root = matched.root_index
            else:
                # Same-scene cut (`box.cut and not box.new_scene`).
                if box.memory == "off":
                    prior_root = None
                else:
                    target = _selected_memory_target(parsed, idx)
                    if target is not None:
                        if is_in_chain_appearance_reset(parsed, target):
                            prior_root = target
                        elif target in self.resolved_roots:
                            t_root = self.resolved_roots[target]
                            prior_root = target if t_root is None else t_root
                        else:
                            t_root = resolve_location_root(parsed, target, entries=self.entries)
                            prior_root = target if t_root is None else t_root
                    else:
                        start_pos = max(
                            p
                            for p, i in enumerate(indices[: pos + 1])
                            if not timeline.clip_disabled(parsed, i)
                            and (
                                p == 0
                                or (parsed.boxes[i].cut and parsed.boxes[i].new_scene)
                                or is_in_chain_appearance_reset(parsed, i)
                                or _selected_memory_target(parsed, i) is not None
                            )
                        )
                        start = indices[start_pos]
                        if start == idx:
                            prior_root = None
                        elif is_in_chain_appearance_reset(parsed, start):
                            prior_root = start
                        else:
                            s_root = self.resolved_roots.get(start)
                            prior_root = start if s_root is None else s_root

            self.resolved_roots[idx] = prior_root
            if matched is not None:
                self.matches[idx] = matched
            canon = idx if prior_root is None else prior_root
            self.canonical_roots[idx] = canon

            # Register canonical non-imported, non-disabled scene establishment roots into the bank (`setdefault` keeps the first!).
            if not timeline.clip_disabled(parsed, canon) and not _box_is_imported(parsed, canon, self.entries):
                place_pair = (place_info[0], place_info[1]) if place_info is not None else None
                if place_pair is not None:
                    self.place_roots.setdefault(place_pair, canon)
                for pkey in plate_keys:
                    self.plate_roots.setdefault(pkey, (canon, place_pair))

    def _places_conflict(self, info_a: tuple | None, pair_b: tuple | None) -> bool:
        if info_a is None or pair_b is None:
            return False
        return (info_a[0], info_a[1]) != pair_b

    def _match_returning_location(
        self,
        idx: int,
        pos: int,
        indices: list[int],
        track_order: dict[int, int],
        ids: list[str],
        position: dict[str, int],
        place_info: tuple | None,
        plate_keys: list[tuple],
        place_names: set[str],
    ) -> LocationAnchor | None:
        parsed = self.parsed
        box = parsed.boxes[idx]

        # (iii) Explicit cross-scene memory pin targeting an earlier scene:
        # 3a. Story bible place-entity frame `pins` within the active/compatible look.
        if place_info is not None and isinstance(place_info[2], dict):
            place_ent = place_info[2]
            cur_look_tok = place_info[1]
            pinned_candidates = []
            for order, pin in enumerate(place_ent.get("pins") or ()):
                if not isinstance(pin, dict):
                    continue
                t_idx = position.get(pin.get("box"))
                if t_idx is None or track_order.get(t_idx, pos) >= pos:
                    continue
                if _look_compatibility_token(place_ent, ids, t_idx, position) != cur_look_tok:
                    continue
                canon = self.canonical_roots.get(t_idx, t_idx)
                if not _box_is_imported(parsed, canon, self.entries):
                    pinned_candidates.append((track_order[canon], order, canon))
            if pinned_candidates:
                _, _, canon = min(pinned_candidates)
                return LocationAnchor(canon, parsed.boxes[canon].id, "pin", ("bible_pin", place_ent["id"], cur_look_tok))

        # 3b. Explicit location/environment/scene pin in `box.memories` (`memory == 'selected'`).
        if box.memory == "selected" and isinstance(box.memories, list):
            for item in box.memories:
                if not _is_explicit_location_memory_item(item, place_names):
                    continue
                t_idx = position.get(item.get("box"))
                if t_idx is None or track_order.get(t_idx, pos) >= pos:
                    continue
                target_place = self.place_identities.get(t_idx)
                target_pair = (target_place[0], target_place[1]) if target_place is not None else None
                if self._places_conflict(place_info, target_pair):
                    continue
                canon = self.canonical_roots.get(t_idx, t_idx)
                if not _box_is_imported(parsed, canon, self.entries):
                    return LocationAnchor(
                        canon,
                        parsed.boxes[canon].id,
                        "pin",
                        ("selected_pin", parsed.boxes[t_idx].id, _norm_text(item.get("label") or item.get("role") or "anchor")),
                    )

        # (i) Normalized `story[index].schedule.place` within active/compatible look (`look_at`).
        if place_info is not None:
            place_pair = (place_info[0], place_info[1])
            canon = self.place_roots.get(place_pair)
            if canon is not None and not _box_is_imported(parsed, canon, self.entries):
                return LocationAnchor(canon, parsed.boxes[canon].id, "place", place_pair)

        # (ii) Shared environment/location `@imageN` plate reference (never overriding an explicit place/look mismatch).
        for pkey in plate_keys:
            found = self.plate_roots.get(pkey)
            if found is None:
                continue
            canon, owner_pair = found
            if self._places_conflict(place_info, owner_pair):
                continue
            if not _box_is_imported(parsed, canon, self.entries):
                return LocationAnchor(canon, parsed.boxes[canon].id, "plate", pkey)

        return None

    def resolve_root(self, index: int) -> int | None:
        return self.resolved_roots.get(index)

    def canonical_scene_root(self, index: int) -> int:
        root = self.resolved_roots.get(index)
        return index if root is None else root

    def match_for(self, index: int) -> LocationAnchor | None:
        return self.matches.get(index)


def build_anchor_bank(parsed, *, track_for: int = 0, entries=None) -> LocationAnchorBank:
    return LocationAnchorBank(parsed, track_for=track_for, entries=entries)


def resolve_location_root(parsed, index: int, *, entries=None) -> int | None:
    """Return the prior canonical scene/location root index owning box `index`, or `None` when `index` starts a fresh root."""
    if not parsed.boxes or not (0 <= index < len(parsed.boxes)):
        return None
    return LocationAnchorBank(parsed, track_for=index, entries=entries).resolve_root(index)


def resolve_box_scene_root(parsed, index: int, *, entries=None) -> int:
    """Return the canonical scene root index governing box `index` (`index` itself when `index` is a scene root)."""
    return LocationAnchorBank(parsed, track_for=index, entries=entries).canonical_scene_root(index)


def _lookup_root_entry(parsed, root_index: int, entries, *, folder=None, manifest=None):
    root_box_id = parsed.boxes[root_index].id
    source = None
    src_dir = folder
    if isinstance(entries, dict):
        cand = entries.get(root_index + 1)
        if isinstance(cand, dict) and store.box_of(cand) == root_box_id:
            source = cand
        elif cand is None:
            by_id = entries.get(root_box_id)
            if isinstance(by_id, dict) and store.box_of(by_id) == root_box_id:
                source = by_id
            else:
                source = next(
                    (e for e in entries.values() if isinstance(e, dict) and store.box_of(e) == root_box_id),
                    None,
                )
    if source is None and folder is not None and manifest is not None:
        from . import stacks
        resolved = stacks._resolve_base_entry(folder, parsed, manifest, root_index)
        if resolved is not None:
            src_dir, source = resolved
    return source, src_dir


def layer_source_info(parsed, index: int, entries, is_done=None, *, folder=None, manifest=None) -> dict:
    """Resolve `protection_source` for a Video Layer on host clip `index`, anchored to `index`'s canonical scene root."""
    if not parsed.boxes or not (0 <= index < len(parsed.boxes)):
        return dict(status="skip", reason="Host clip out of range.")
    bank = LocationAnchorBank(parsed, track_for=index, entries=entries)
    root = bank.canonical_scene_root(index)
    if timeline.is_imported(parsed, root):
        return dict(status="skip", reason="Imported clip root has no native H3 latents; protection skipped.")
    source, src_dir = _lookup_root_entry(parsed, root, entries, folder=folder, manifest=manifest)
    if source is None or store.box_of(source) != parsed.boxes[root].id:
        return dict(status="error", reason="The host scene root needs rendering before layer protection can run.")
    if _entry_is_imported(source):
        return dict(status="skip", reason="Imported clip root has no native H3 latents; protection skipped.")
    check_dir = src_dir if src_dir is not None else folder
    if check_dir is not None and not store.has_segment_latents(check_dir, source):
        return dict(status="error", reason="The host scene root needs rendering before layer protection can run.")
    info = dict(
        status="ready",
        mode="cut_memory",
        same_shot=False,
        target_kind="layer",
        root_index=root,
        source=copy.deepcopy(source),
        context_noise=False,
        capstone_suppressed="Video layer: anchor statistical protection active.",
    )
    if src_dir is not None and folder is not None and os.path.normcase(os.path.abspath(src_dir)) != os.path.normcase(os.path.abspath(folder)):
        info["source_dir"] = src_dir
    return info


def _resolve_bridge_target(parsed, bridge_or_after):
    if isinstance(bridge_or_after, dict):
        after_idx = bridges.position(parsed, bridge_or_after)
        return after_idx, bridge_or_after
    if isinstance(bridge_or_after, str):
        after_idx = next((i for i, b in enumerate(parsed.boxes) if b.id == bridge_or_after), None)
        if after_idx is None:
            return None, None
        br = next((b for b in (parsed.bridges or ()) if b.get("before") == bridge_or_after), None)
        return after_idx, br
    if isinstance(bridge_or_after, int) and not isinstance(bridge_or_after, bool):
        if not (0 <= bridge_or_after < len(parsed.boxes)):
            return None, None
        box_id = parsed.boxes[bridge_or_after].id
        br = next((b for b in (parsed.bridges or ()) if b.get("before") == box_id), None)
        return bridge_or_after, br
    return None, None


def bridge_source_info(
    parsed,
    bridge_or_after,
    entries,
    is_done=None,
    *,
    folder=None,
    manifest=None,
    has_carried_video: bool | None = None,
) -> dict:
    """Resolve `protection_source` for a Bridge (`insert`, `flf2va`, `edit`), anchored to `before`'s canonical scene root.

    Flags `cross_scene=True` (`recommended_mode='photometric'`) when bridging across two distinct scene roots so
    `H3C_ContinuityProtection` uses the `[0.22, 0.42]` RGB photometric auto-gate without fighting lighting transitions.
    """
    after_idx, br_spec = _resolve_bridge_target(parsed, bridge_or_after)
    if after_idx is None:
        return dict(status="skip", reason="Bridge target clip is not in this timeline.")
    before_idx = timeline.previous_index(parsed, after_idx)
    if before_idx is None:
        return dict(status="skip", reason="Bridge has no preceding clip.")

    bank = LocationAnchorBank(parsed, track_for=after_idx, entries=entries)
    before_root = bank.canonical_scene_root(before_idx)
    after_root = bank.canonical_scene_root(after_idx)
    after_box = parsed.boxes[after_idx]

    before_place = bank.place_identities.get(before_idx)
    after_place = bank.place_identities.get(after_idx)
    explicit_place_shift = (
        before_place is not None
        and after_place is not None
        and (before_place[0], before_place[1]) != (after_place[0], after_place[1])
    )
    cross_scene = bool(
        before_root != after_root
        and (
            after_box.new_scene
            or bool(after_box.plate_changes)
            or explicit_place_shift
        )
    )

    if timeline.is_imported(parsed, before_root):
        return dict(status="skip", reason="Imported clip root has no native H3 latents; protection skipped.")
    source, src_dir = _lookup_root_entry(parsed, before_root, entries, folder=folder, manifest=manifest)
    if source is None or store.box_of(source) != parsed.boxes[before_root].id:
        return dict(status="error", reason="The preceding scene root needs rendering before bridge protection can run.")
    if _entry_is_imported(source):
        return dict(status="skip", reason="Imported clip root has no native H3 latents; protection skipped.")
    check_dir = src_dir if src_dir is not None else folder
    if check_dir is not None and not store.has_segment_latents(check_dir, source):
        return dict(status="error", reason="The preceding scene root needs rendering before bridge protection can run.")

    bmode = bridges.bridge_mode(br_spec) if isinstance(br_spec, dict) else "insert"
    if has_carried_video is None:
        if isinstance(br_spec, dict):
            has_carried = (bmode == "insert") or (bmode == "edit" and bridges.edit_carry_enabled(parsed, br_spec))
        else:
            has_carried = False
    else:
        has_carried = bool(has_carried_video)

    info = dict(
        status="ready",
        mode="continuation" if has_carried else "cut_memory",
        same_shot=False,
        target_kind="bridge",
        bridge_mode=bmode,
        cross_scene=cross_scene,
        recommended_mode="photometric" if cross_scene else "full",
        root_index=before_root,
        after_root_index=after_root,
        source=copy.deepcopy(source),
        context_noise=False,
        capstone_suppressed="Bridge holds both endpoints." if has_carried else "Bridge endpoints own the target poses.",
    )
    if src_dir is not None and folder is not None and os.path.normcase(os.path.abspath(src_dir)) != os.path.normcase(os.path.abspath(folder)):
        info["source_dir"] = src_dir
    return info


def _trace_manifest_scene_root(folder: str, manifest: dict, entry: dict | None):
    """Trace a saved manifest segment back to its canonical scene root entry `(src_dir, root_entry)` on disk."""
    if not isinstance(entry, dict):
        return folder, None
    segments = manifest.get("segments") or ()
    by_box = {store.box_of(e): e for e in segments if isinstance(e, dict) and store.box_of(e)}
    by_created = {e.get("created"): e for e in segments if isinstance(e, dict) and e.get("created")}
    for e in segments:
        if isinstance(e, dict):
            for alias in store.video_lineage_ids(e):
                by_created.setdefault(alias, e)

    cur = entry
    visited = set()
    for _ in range(len(segments) + 4):
        ident = (store.box_of(cur), cur.get("created"), cur.get("stem"))
        if ident in visited:
            break
        visited.add(ident)
        dp = (cur.get("timeline") or {}).get("degradation_protection")
        if isinstance(dp, dict):
            src_box = dp.get("source_box")
            src_created = dp.get("source_created")
            if src_created and src_created in by_created:
                target = by_created[src_created]
                if target is not cur:
                    cur = target
                    continue
            if src_box and src_box in by_box:
                target = by_box[src_box]
                if target is not cur:
                    cur = target
                    continue
            if src_created:
                from . import stacks
                found = stacks._find_take_by_created(folder, manifest, src_created)
                if found is not None:
                    return found
        carried_from = cur.get("carried_from")
        if carried_from and carried_from in by_created:
            prev = by_created[carried_from]
            if prev is not cur:
                cur = prev
                continue
        break
    if not store.has_segment_latents(folder, cur) and cur.get("created"):
        from . import stacks
        found = stacks._find_take_by_created(folder, manifest, cur.get("created"))
        if found is not None:
            return found
    return folder, cur


def resolve_segment_protection_source(segment) -> dict | None:
    """Resolve or adapt `protection_source` for `bridge` and `layer` `SegmentPlan` runs.

    - When `segment.protection_source` is already provided (e.g., via `bridge_source_info` / `layer_source_info`),
      synchronizes `'continuation'` vs `'cut_memory'` with `segment.carried_video is not None`.
    - When `segment.protection_source` is `None` (as emitted directly by `H3C_Timeline.bridge`,
      `_render_flf2va_bridge`, or `H3C_Timeline.layer`), inspects `segment.sequence.folder`'s `manifest.json`
      to anchor layers to their host clip's canonical scene root and bridges to `before`'s canonical scene root.
    - When no sequence folder or compatible native H3 root latent exists (e.g. synthetic unit-test segments
      without an anchor), returns a `'skip'` dict so `passthrough_reason` passes through without disk reads.
    """
    record = getattr(segment, "timeline", None) or {}
    info = getattr(segment, "protection_source", None)
    is_bridge = "bridge" in record
    is_layer = "layer" in record

    if info is not None:
        if is_bridge and isinstance(info, dict) and info.get("status") == "ready":
            has_carried = getattr(segment, "carried_video", None) is not None
            want_mode = "continuation" if has_carried else "cut_memory"
            if info.get("mode") != want_mode:
                updated = dict(info, mode=want_mode)
                if not updated.get("capstone_suppressed"):
                    updated["capstone_suppressed"] = (
                        "Bridge holds both endpoints." if has_carried else "Bridge endpoints own the target poses."
                    )
                return updated
        return info

    if not (is_bridge or is_layer):
        # Support direct H3C_Sequence -> H3C_Continue -> H3C_ContinuityProtection chains when a saved
        # manifest + native root segment latent exists on disk.
        if getattr(segment, "carried_video", None) is None:
            return None
        seq = getattr(segment, "sequence", None)
        folder = getattr(seq, "folder", None) if seq is not None else None
        base = getattr(seq, "base", None) if seq is not None else None
        if not folder or not isinstance(folder, str) or not isinstance(base, dict):
            return None
        manifest_path = os.path.join(folder, "manifest.json")
        if not os.path.isfile(manifest_path):
            return None
        manifest = store.load_manifest(folder)
        by_index = {
            int(e["index"]): e
            for e in (manifest.get("segments") or ())
            if isinstance(e, dict) and isinstance(e.get("index"), int)
        }
        cur = by_index.get(int(base.get("index", -1)), base)
        root_entry = cur
        visited: set[int] = set()
        while isinstance(cur, dict):
            idx_val = cur.get("index")
            if isinstance(idx_val, int):
                if idx_val in visited:
                    break
                visited.add(idx_val)
            ctx_val = int(cur.get("context_frames") or 0)
            if ctx_val <= 0:
                root_entry = cur
                break
            prev_entry = by_index.get(int(idx_val) - 1) if isinstance(idx_val, int) else None
            if prev_entry is None:
                root_entry = cur
                break
            cur = prev_entry
            root_entry = cur
        if not isinstance(root_entry, dict) or not store.has_segment_latents(folder, root_entry):
            if store.has_segment_latents(folder, base):
                root_entry = base
            else:
                return None
        latent_size = getattr(segment, "latent_size", None)
        want_hw = (
            tuple(int(d) * 16 for d in latent_size)
            if (isinstance(latent_size, tuple) and len(latent_size) == 2)
            else None
        )
        if want_hw is not None and (root_entry.get("latent_height"), root_entry.get("latent_width")) != want_hw:
            return None
        return dict(
            status="ready",
            mode="continuation",
            source=root_entry,
            source_dir=folder,
            context_noise=False,
            capstone_suppressed="",
            same_shot=True,
        )

    seq = getattr(segment, "sequence", None)
    folder = getattr(seq, "folder", None) if seq is not None else None
    if not folder or not isinstance(folder, str) or not os.path.isdir(folder):
        return dict(status="skip", reason="Bridge, replacement or layer: no protected continuing chain.")
    manifest_path = os.path.join(folder, "manifest.json")
    if not os.path.isfile(manifest_path):
        return dict(status="skip", reason="Bridge, replacement or layer: no protected continuing chain.")

    manifest = store.load_manifest(folder)
    segments = manifest.get("segments") or ()
    by_box = {store.box_of(e): e for e in segments if isinstance(e, dict) and store.box_of(e)}
    latent_size = getattr(segment, "latent_size", None)
    want_hw = tuple(int(d) * 16 for d in latent_size) if (isinstance(latent_size, tuple) and len(latent_size) == 2) else None

    if is_layer:
        host_box_id = record.get("box")
        host_entry = by_box.get(host_box_id) if host_box_id else None
        src_dir, root_entry = _trace_manifest_scene_root(folder, manifest, host_entry)
        if (
            root_entry is None
            or _entry_is_imported(root_entry)
            or not store.has_segment_latents(src_dir, root_entry)
            or (want_hw is not None and (root_entry.get("latent_height"), root_entry.get("latent_width")) != want_hw)
        ):
            return dict(status="skip", reason="Bridge, replacement or layer: no protected continuing chain.")
        out = dict(
            status="ready",
            mode="cut_memory",
            same_shot=False,
            target_kind="layer",
            source=copy.deepcopy(root_entry),
            context_noise=False,
            capstone_suppressed="Video layer: anchor statistical protection active.",
        )
        if os.path.normcase(os.path.abspath(src_dir)) != os.path.normcase(os.path.abspath(folder)):
            out["source_dir"] = src_dir
        return out

    # Bridge (`insert`, `flf2va`, `edit`)
    from_link = record.get("from") if isinstance(record.get("from"), dict) else {}
    to_link = record.get("to") if isinstance(record.get("to"), dict) else {}
    before_box_id = from_link.get("box")
    after_box_id = to_link.get("box") or record.get("bridge")

    before_entry = by_box.get(before_box_id) if before_box_id else None
    if before_entry is None and isinstance(getattr(seq, "base", None), dict):
        before_entry = seq.base
    after_entry = by_box.get(after_box_id) if after_box_id else None

    src_dir, before_root_entry = _trace_manifest_scene_root(folder, manifest, before_entry)
    if (
        before_root_entry is None
        or _entry_is_imported(before_root_entry)
        or not store.has_segment_latents(src_dir, before_root_entry)
        or (want_hw is not None and (before_root_entry.get("latent_height"), before_root_entry.get("latent_width")) != want_hw)
    ):
        return dict(status="skip", reason="Bridge, replacement or layer: no protected continuing chain.")

    _, after_root_entry = _trace_manifest_scene_root(folder, manifest, after_entry)
    after_memories = ((after_entry or {}).get("timeline") or {}).get("memories") or ()
    same_scene_mem = any(
        isinstance(m, dict)
        and m.get("label") in (
            "the previous shot before this cut",
            "the moment before this cut",
            "scene establishing view",
        )
        for m in after_memories
    )
    cross_scene = bool(
        after_root_entry is not None
        and store.box_of(after_root_entry) != store.box_of(before_root_entry)
        and not same_scene_mem
    )
    has_carried = getattr(segment, "carried_video", None) is not None
    bmode = str(record.get("mode") or "insert")
    out = dict(
        status="ready",
        mode="continuation" if has_carried else "cut_memory",
        same_shot=False,
        target_kind="bridge",
        bridge_mode=bmode,
        cross_scene=cross_scene,
        recommended_mode="photometric" if cross_scene else "full",
        source=copy.deepcopy(before_root_entry),
        context_noise=False,
        capstone_suppressed="Bridge holds both endpoints." if has_carried else "Bridge endpoints own the target poses.",
    )
    if os.path.normcase(os.path.abspath(src_dir)) != os.path.normcase(os.path.abspath(folder)):
        out["source_dir"] = src_dir
    return out
