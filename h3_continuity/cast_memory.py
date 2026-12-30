"""Cast memory: the earlier moments a box remembers, chosen from the Story bible.

A window is (source box index, frame after the source's replay, label), as `timeline.memory_sources` gives them.
Only moments from an entity's current look count, so a look change drops the older ones. Nothing here reads a file:
`visual_memory.records` checks that each source box is rendered."""
from . import story_bible, timeline as rules

MAX_WINDOWS = 3


def check(timeline):
    """Raises ValueError for a bible or a box schedule that Cast memory can't read."""
    if timeline.bible is not None:
        try:
            story_bible.entities(timeline.bible)
        except ValueError as error:
            raise ValueError(f"H3 Timeline: {error}") from None
    for number in range(1, len(timeline.boxes) + 1):
        schedule = _saved(timeline, number - 1)["schedule"]
        if schedule is not None and not story_bible.valid_schedule(schedule):
            raise ValueError(f"H3 Timeline: box {number}'s schedule must list entity ids and give a place id or null.")


def window_budget(timeline, index):
    """Remaining Cast memory window budget for box `index`: MAX_WINDOWS minus its video RefMods."""
    return max(0, MAX_WINDOWS - sum(ref["kind"] == "video" for ref in rules.box_slots(timeline, index).refmods))


def allows_predecessor_continuity(timeline, index):
    """Whether Cast box `index` allows predecessor cut continuity: true only when `new_scene` is false and a previous
    box exists on the track, and either Cast falls back to scene mode (no bible or no schedule) or both boxes share
    the same resolved `place` id."""
    box = timeline.boxes[index]
    if box.new_scene:
        return False
    before = rules.previous_index(timeline, index, False)
    if before is None:
        return False
    schedule = _saved(timeline, index)["schedule"]
    if not timeline.bible or schedule is None:
        return True
    place_id = schedule.get("place")
    if place_id is None:
        return False
    if not any(entity["id"] == place_id for entity in timeline.bible.get("entities", [])):
        return False
    previous = _saved(timeline, before)["schedule"]
    return previous is not None and previous.get("place") == place_id


def place_label(timeline, index):
    """The Cast memory window label for box `index`'s resolved scheduled place, or None when unresolved."""
    schedule = _saved(timeline, index)["schedule"]
    if not timeline.bible or schedule is None:
        return None
    place_id = schedule.get("place")
    if place_id is None:
        return None
    place = next((entity for entity in timeline.bible.get("entities", []) if entity["id"] == place_id), None)
    if place is None:
        return None
    cast = _saved(timeline, index)["cast"]
    label = next((key for key, value in cast.items() if value == place["id"]), place["name"])
    return f"showing {label}"


def windows(timeline, index):
    """Cast box `index`'s windows: each scheduled character then prop no picture shows as it looks now, then (except on a
    `new_scene`) its place unless it continues the previous box there, then the moment before a cut at the same
    place. At most 3 less the box's RefMods videos; Same scene's windows without a bible or a schedule."""
    box, schedule = timeline.boxes[index], _saved(timeline, index)["schedule"]
    budget = window_budget(timeline, index)
    if not timeline.bible or schedule is None:
        return [] if box.new_scene else rules.scene_sources(timeline, index)[:budget]
    ids = [item.id for item in timeline.boxes]
    position = {box_id: number for number, box_id in enumerate(ids)}
    scope = story_bible.track_scope(timeline)
    by_id = {entity["id"]: entity for entity in timeline.bible["entities"]}
    scheduled = [by_id.get(entity_id) for entity_id in schedule["entities"]]
    found = []
    for kind in ("character", "prop"):
        for entity in scheduled:
            if entity is not None and entity["kind"] == kind and not _shown(timeline, index, entity, ids, position, scope):
                found.append(_moment(timeline, index, entity, ids, position, _character_box, scope))
    if not box.new_scene:
        place = by_id.get(schedule.get("place"))
        before = rules.previous_index(timeline, index, False)
        at_place = allows_predecessor_continuity(timeline, index)
        if place is not None and not (at_place and not box.cut):
            found.append(_moment(timeline, index, place, ids, position, _place_box, scope))
        if at_place and box.cut:
            found.append((before, _near_end(timeline, before), "the moment before this cut"))
    result = []
    for window in found:
        if window is not None and all(window[:2] != chosen[:2] for chosen in result):
            result.append(window)
    return result[:budget]


def _saved(timeline, index):
    """Box `index`'s Story fields as saved; a Timeline built without `parse` has none."""
    return timeline.story[index] if index < len(timeline.story) else {"schedule": None, "cast": {}}


def _own(timeline, index):
    return rules.played_frames(timeline, index)


def _near_end(timeline, index):
    """5 frames before box `index`'s end, or its first frame when it plays fewer."""
    return max(0, _own(timeline, index) - 5)


def _before_start(timeline, source, start):
    if start is None:
        return False
    if timeline.tracks is None:
        return source < start
    return rules.box_start(timeline, source) < rules.box_start(timeline, start)


def _shown(timeline, index, entity, ids, position=None, scope=None):
    """Whether a picture the box mentions shows the entity as it looks now: one of its current look's own pictures,
    or its own for the description."""
    look = story_bible.look_at(entity, ids, index, position=position, scope=scope)
    own = entity["looks"][look - 1].get("pictures", []) if look else entity["pictures"]
    mentioned = {slot for kind, slot in rules.mentions(rules.assemble_prompt(timeline, index)) if kind == "image"}
    return bool(mentioned & set(own))


def _moment(timeline, index, entity, ids, position, earlier_box, scope=None):
    """The entity's window for box `index`: its latest pin from its current look before this box, else what
    `earlier_box` gives, labeled by the entity's label in the box or else its name. None without either."""
    look = story_bible.look_at(entity, ids, index, position=position, scope=scope)
    start = position[entity["looks"][look - 1]["from"]] if look else None
    track_set = set(rules.track_indices(timeline, index))
    target_start = rules.box_start(timeline, index)
    pins = []
    for order, pin in enumerate(entity.get("pins", [])):
        source = position.get(pin["box"])
        if source is None or source == index or source not in track_set:
            continue
        if timeline.tracks is None:
            if source >= index:
                continue
            rank = source
        else:
            rank = rules.box_start(timeline, source)
            if rank >= target_start:
                continue
        if _before_start(timeline, source, start) or pin["frame"] >= _own(timeline, source):
            continue
        pins.append((rank, order, source, pin["frame"]))
    moment = max(pins)[2:] if pins else earlier_box(timeline, index, entity, start)
    if moment is None:
        return None
    cast = _saved(timeline, index)["cast"]
    label = next((key for key, value in cast.items() if value == entity["id"]), entity["name"])
    return (*moment, f"showing {label}")


def _character_box(timeline, index, entity, start):
    """5 frames before the end of the first box of the entity's look before `index` that schedules it."""
    target_start = rules.box_start(timeline, index)
    for source in rules.track_indices(timeline, index):
        if source == index or rules.box_start(timeline, source) >= target_start or _before_start(timeline, source, start):
            continue
        schedule = _saved(timeline, source)["schedule"]
        if schedule is not None and entity["id"] in schedule["entities"]:
            return source, _near_end(timeline, source)
    return None


def _place_box(timeline, index, entity, start):
    """5 frames before the end of the latest box of the place's look before `index` that is set there."""
    target_start = rules.box_start(timeline, index)
    for source in reversed(rules.track_indices(timeline, index)):
        if source == index or rules.box_start(timeline, source) >= target_start or _before_start(timeline, source, start):
            continue
        schedule = _saved(timeline, source)["schedule"]
        if schedule is not None and schedule.get("place") == entity["id"]:
            return source, _near_end(timeline, source)
    return None
