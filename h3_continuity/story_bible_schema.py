"""Pure Cast/story-bible schema and lookup helpers (zero upward imports).

Extracted from ``story_bible.py`` so ``cast_memory``, ``reference_assets_schema``,
and ``timeline_core`` can inspect bible entities, schedules, and looks without
importing ``story_bible`` or ``timeline``.
"""

import re

from .timeline_core import primitives as rules

KINDS = ("character", "place", "prop")
JOINS = ("continue", "transition", "cut", "new_scene")
RETIRED_ACTIONS = ("build", "link", "recompile")
ENTITY_ID = re.compile(r"e[1-9]\d*")


def entities(bible):
    """The bible's entities, checked. Raises ValueError naming the first problem."""
    if not isinstance(bible, dict) or not isinstance(bible.get("entities"), list):
        raise ValueError("The bible must be an object with an entities list.")
    seen, clips = set(), {}
    for number, item in enumerate(bible["entities"], 1):
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not ENTITY_ID.fullmatch(item["id"]):
            given = f' ("{item["id"]}")' if isinstance(item, dict) and isinstance(item.get("id"), str) else ""
            raise ValueError(f"Entity {number}{given} needs an id like e1. Opening the Timeline in the Studio renumbers "
                             "its Cast ids.")
        name = item["id"]
        if name in seen:
            raise ValueError(f"Entity id {name} is used twice.")
        seen.add(name)
        if item.get("kind") not in KINDS:
            raise ValueError(f"Entity {name}'s kind must be character, place or prop.")
        if not isinstance(item.get("name"), str) or not item["name"].strip():
            raise ValueError(f"Entity {name} needs a name.")
        if not isinstance(item.get("pictures"), list) or not all(map(rules.is_picture_slot, item["pictures"])):
            raise ValueError(f"Entity {name}'s pictures must be image slots like image1.")
        if not isinstance(item.get("description"), str):
            raise ValueError(f"Entity {name}'s description must be text.")
        if "voice" in item and not isinstance(item["voice"], str):
            raise ValueError(f"Entity {name}'s voice must be text.")
        if "voice_clip" in item:
            slot = item["voice_clip"]
            if item["kind"] != "character" or not rules.is_voice_slot(slot):
                raise ValueError(f"Entity {name}'s voice clip must be a slot from audio4 up, on a character.")
            if slot in clips:
                raise ValueError(f"{clips[slot]} and {item['name']} can't share the voice clip @{slot}.")
            clips[slot] = item["name"]
        looks = item.get("looks")
        if not isinstance(looks, list) or not all(isinstance(look, dict) and isinstance(look.get("from"), str)
                                                  and isinstance(look.get("description"), str) for look in looks):
            raise ValueError(f"Entity {name}'s looks must each name a box and give a description.")
        if not all(isinstance(look.get("pictures", []), list)
                   and all(map(rules.is_picture_slot, look.get("pictures", []))) for look in looks):
            raise ValueError(f"Entity {name}'s look pictures must be image slots like image1.")
        starts = [look["from"] for look in looks]
        for box in starts:
            if starts.count(box) > 1:
                raise ValueError(f"Entity {name} has more than one look from box {box}.")
        pins = item.get("pins", [])
        if not isinstance(pins, list) or not all(
                isinstance(pin, dict) and isinstance(pin.get("box"), str) and pin["box"]
                and type(pin.get("frame")) is int and pin["frame"] >= 0 for pin in pins):
            raise ValueError(f"Entity {name}'s pins must each name a box and a frame from 0.")
    if "next" in bible and (type(bible["next"]) is not int or bible["next"] < 1):
        raise ValueError("The bible's next id must be a whole number above 0.")
    if "style" in bible and not (isinstance(bible["style"], dict) and isinstance(bible["style"].get("look"), str)):
        raise ValueError('The bible\'s style must be {"look": text}.')
    return bible["entities"]


def held_voices(bible, timeline):
    """Raises ValueError naming the first character whose voice clip the Timeline (its JSON object) doesn't hold."""
    clips = timeline.get("voice_clips")
    held = {clip.get("slot") for clip in clips if isinstance(clip, dict)} if isinstance(clips, list) else set()
    for item in entities(bible):
        if "voice_clip" in item and item["voice_clip"] not in held:
            raise ValueError(f"{item['name']}'s voice clip @{item['voice_clip']} isn't in the Timeline.")


def style(bible):
    """The look of the bible's style, or "" without one."""
    return ((bible or {}).get("style") or {}).get("look", "")


def _entity_id(value):
    return isinstance(value, str) and ENTITY_ID.fullmatch(value) is not None


def valid_schedule(schedule):
    """True for a box schedule: {"entities": [entity ids], "place": an entity id or None}."""
    return (isinstance(schedule, dict) and isinstance(schedule.get("entities"), list)
            and all(_entity_id(item) for item in schedule["entities"])
            and (schedule.get("place") is None or _entity_id(schedule["place"])))


def boxes(timeline):
    """The Timeline's boxes, checked: each has a string id and prompt, and a cast, schedule or join, if any,
    has its shape."""
    if not isinstance(timeline, dict) or not isinstance(timeline.get("boxes"), list):
        raise ValueError("The Timeline must be an object with a boxes list.")
    for number, box in enumerate(timeline["boxes"], 1):
        if not isinstance(box, dict) or not isinstance(box.get("id"), str) or not isinstance(box.get("prompt"), str):
            raise ValueError(f"Box {number} needs an id and a prompt.")
        cast = box.get("cast")
        if cast is not None and (not isinstance(cast, dict) or not all(
                isinstance(label, str) and isinstance(target, str) for label, target in cast.items())):
            raise ValueError(f"Box {number}'s cast must map subject labels to entity ids.")
        schedule = box.get("schedule")
        if schedule is not None and not valid_schedule(schedule):
            raise ValueError(f"Box {number}'s schedule must list entity ids and give a place id or null.")
        join = box.get("join")
        if join is not None and not (isinstance(join, dict) and join.get("kind") in JOINS
                                     and isinstance(join.get("note"), str)):
            raise ValueError(f"Box {number}'s join needs a kind (continue, transition, cut or new_scene) and a note.")
    return timeline["boxes"]


def join_kind(box):
    """The box's join kind: its join's kind when the flags allow it, else the kind its flags give (continue without
    a cut, cut, or new_scene)."""
    flags = ("new_scene" if box.get("new_scene") else "cut") if box.get("cut") else "continue"
    kind = (box.get("join") or {}).get("kind")
    return kind if kind == flags or (kind == "transition" and flags == "continue") else flags


def saved_join(kind, note):
    """The join to save for `kind` and `note`: {"kind", "note"} with the note trimmed, or None unless it is a
    transition or has a note."""
    text = (note or "").strip()
    return {"kind": kind, "note": text} if kind == "transition" or text else None


def look_at(entity, ids, index, *, position=None):
    """0 for the entity's description, or k for looks[k-1]: its latest look starting at or before box `index` of the
    box ids `ids`. A look whose box is missing has no effect."""
    if not entity["looks"]:
        return 0
    if position is None:
        position = {box: number for number, box in enumerate(ids)}
    chosen, start = 0, -1
    for number, look in enumerate(entity["looks"], 1):
        at = position.get(look["from"])
        if at is not None and start < at <= index:
            chosen, start = number, at
    return chosen


def wording(entity, ids, index, *, position=None):
    """The entity's wording at box `index` of the box ids `ids`."""
    look = look_at(entity, ids, index, position=position)
    return entity["looks"][look - 1]["description"] if look else entity["description"]
