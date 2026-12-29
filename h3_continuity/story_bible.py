"""The Cast registry: a Timeline's characters, places and props, their looks over time, reference pictures,
voice clips, and pinned frames.

The bible is the Timeline's top-level "bible" object; each box's "cast" maps its subject labels to entity ids and
its "schedule" lists the entities and place in that clip. `apply` updates the registry and explicit cast links
without ever rewriting clip prompts; `assign` inserts one entity's subject line into one clip on explicit request.
Nothing here calls a model."""
import copy
import json
import re

from . import h3_prompt_compile as compiler, prompt_spec as ps_mod, timeline as rules, tracks

DEFINITION = re.compile(r"(?m)^(<Subject [1-9]\d*>)\s+is\s+(.+?)\s*$")


def _definition(label, description, references):
    """The subject_definitions line: `label` is `description`, bound to its pictures."""
    return compiler.sentence(
        f"{label} is " + compiler.defined(compiler.clause(description), {"@" + ref: ["appearance"] for ref in references})
    )


def _plain(text):
    """Strip picture @mentions from a definition line, returning '' when no words remain."""
    cleaned = re.sub(r",?\s+(?:in|from)\s+@\w+|@\w+", "", text).strip()
    return cleaned if re.search(r"\w", cleaned) else ""

KINDS = ("character", "place", "prop")
JOINS = ("continue", "transition", "cut", "new_scene")
RETIRED_ACTIONS = ("build", "link", "recompile")
ENTITY_ID = re.compile(r"e[1-9]\d*")
SECTION = re.compile(r"(?ms)^\s*subject_definitions:\s*(.*?)(?=^\s*\w+:|\Z)")
# Another lowercase name heads a section when it is snake_case or alone on its line; "note: ..." stays prose.
HEADER = re.compile(r"(?m)^[ \t]*(summary|[a-z]+_[a-z_]*|[a-z]+(?=:[ \t]*\r?$)):")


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


def track_scope(timeline):
    """Per-box track id and chronological start for multi-track timelines, or None for flat single-track timelines."""
    if timeline is None:
        return None
    if isinstance(timeline, dict):
        if not isinstance(timeline.get("tracks"), list):
            return None
        items = timeline.get("boxes") or []
        if any(type(box.get("start")) is not int for box in items):
            return None
        spans = tracks.placements(timeline, duration=lambda box, _i: box.get("frames", 0))
        return {"track": [span["track"] for span in spans], "start": [span["start"] for span in spans]}
    if getattr(timeline, "tracks", None) is None:
        return None
    return {
        "track": [timeline.placements[box.id]["track"] for box in timeline.boxes],
        "start": [rules.box_start(timeline, i) for i in range(len(timeline.boxes))],
    }


def look_at(entity, ids, index, *, position=None, scope=None):
    """0 for the entity's description, or k for looks[k-1]: its latest look starting at or before box `index` of the
    box ids `ids`. A look whose box is missing has no effect. When `scope` is given for a multi-track timeline,
    only looks on the target clip's track are considered and ordered by chronological box start."""
    if not entity["looks"]:
        return 0
    if position is None:
        position = {box: number for number, box in enumerate(ids)}
    if scope is None:
        chosen, start = 0, -1
        for number, look in enumerate(entity["looks"], 1):
            at = position.get(look["from"])
            if at is not None and start < at <= index:
                chosen, start = number, at
        return chosen
    target_track, target_start = scope["track"][index], scope["start"][index]
    chosen, best_start = 0, None
    for number, look in enumerate(entity["looks"], 1):
        at = position.get(look["from"])
        if at is None or scope["track"][at] != target_track:
            continue
        look_start = scope["start"][at]
        if look_start <= target_start and (best_start is None or look_start > best_start):
            chosen, best_start = number, look_start
    return chosen


def wording(entity, ids, index, *, position=None, scope=None):
    """The entity's wording at box `index` of the box ids `ids`."""
    look = look_at(entity, ids, index, position=position, scope=scope)
    return entity["looks"][look - 1]["description"] if look else entity["description"]


def pictures_at(entity, ids, index, *, position=None, scope=None):
    """The entity's pictures at box `index` of the box ids `ids`: those of its latest look starting at or before the
    box that has pictures, else its own. A look whose box is missing has no effect."""
    if not entity["looks"]:
        return list(entity["pictures"])
    if position is None:
        position = {box: number for number, box in enumerate(ids)}
    if scope is None:
        chosen, start = entity["pictures"], -1
        for look in entity["looks"]:
            at = position.get(look["from"])
            if look.get("pictures") and at is not None and start < at <= index:
                chosen, start = look["pictures"], at
        return list(chosen)
    target_track, target_start = scope["track"][index], scope["start"][index]
    chosen, best_start = entity["pictures"], None
    for look in entity["looks"]:
        at = position.get(look["from"])
        if not look.get("pictures") or at is None or scope["track"][at] != target_track:
            continue
        look_start = scope["start"][at]
        if look_start <= target_start and (best_start is None or look_start > best_start):
            chosen, best_start = look["pictures"], look_start
    return list(chosen)


def owned(entity):
    """Every picture of the entity: its own, then each look's, each once."""
    looks = (slot for look in entity["looks"] for slot in look.get("pictures", []))
    return list(dict.fromkeys([*entity["pictures"], *looks]))


def line(label, wording, pictures):
    """The subject line for `label`: the wording as written when it names a picture, otherwise as Fast words it,
    bound to `pictures`. None for an empty wording."""
    text = re.sub(r"\s*\n\s*", " ", wording or "").strip()
    if not text:
        return None
    if any(kind == "image" for kind, _ in rules.mentions(text)):
        return f"{label} is {text}"
    return _definition(label, text, pictures)


def subject_lines(prompt):
    """{label: (start, end, text after "is")} for each `<Subject N> is …` line in the prompt's subject_definitions;
    the first line for a label wins."""
    section = SECTION.search(prompt or "")
    if not section:
        return {}
    found = {}
    for match in DEFINITION.finditer(section.group(1)):
        found.setdefault(match[1], (section.start(1) + match.start(1), section.start(1) + match.end(2), match[2]))
    return found


def opening_name(text, pictures):
    """A name from a line's opening words: up to the first comma, without pictures, a final stop or a leading
    article. "Subject from @imageN" when no words are left."""
    words = re.sub(r"[.!?…]+$", "", _plain(text.split(",", 1)[0])).strip()
    words = re.sub(r"^(?:a|an|the)\s+", "", words, flags=re.IGNORECASE)
    if words:
        return words[0].upper() + words[1:]
    return f"Subject from @{pictures[0]}" if pictures else "Subject"


def unique_name(name, taken):
    """`name`, or `name 2`, `name 3`… when another entity has it (compared in lowercase)."""
    used = {item.lower() for item in taken}
    number, result = 1, name
    while result.lower() in used:
        number += 1
        result = f"{name} {number}"
    return result


def pictures_of(text):
    return [slot for kind, slot in rules.mentions(text) if kind == "image"]


def next_number(bible):
    highest = max((int(item["id"][1:]) for item in bible["entities"]), default=0)
    return max(bible.get("next", 1), highest + 1)


def status(timeline):
    """Pure Entity Registry status: entities, each entity's active look per clip (`in_force`), frame `pins`,
    `voice_clips`, and linked/unlinked `subjects` (never `sources` or `differs`)."""
    items = boxes(timeline)
    known_list = entities(timeline["bible"]) if timeline.get("bible") is not None else []
    known = {item["id"]: item for item in known_list}
    ids = [box["id"] for box in items]
    position = {box: number for number, box in enumerate(ids)}
    scope = track_scope(timeline)
    in_force = {name: [look_at(entity, ids, index, position=position, scope=scope) for index in range(len(items))]
                for name, entity in known.items()}
    subjects = []
    for index, box in enumerate(items):
        found = subject_lines(box["prompt"])
        box_cast = box.get("cast") if isinstance(box.get("cast"), dict) else {}
        for label, (start, end, text) in found.items():
            current = box["prompt"][start:end]
            entity = known.get(box_cast.get(label))
            item = {"box": box["id"], "label": label, "entity": None, "look": None, "state": "unlinked",
                    "line": current, "text": text}
            if entity is not None:
                item.update(entity=entity["id"], look=in_force[entity["id"]][index], state="linked")
            subjects.append(item)
    pins = {name: copy.deepcopy(entity.get("pins", [])) for name, entity in known.items()}
    voice_clips = {name: entity["voice_clip"] for name, entity in known.items() if entity.get("voice_clip")}
    return {
        "entities": copy.deepcopy(known_list),
        "in_force": in_force,
        "pins": pins,
        "voice_clips": voice_clips,
        "subjects": subjects,
    }


def apply(timeline, bible, links=None):
    """Validate and apply `bible` and optional explicit `links` ({box id: {label: entity id, None to unlink, or
    "new"}}). Never compiles `box.source` and never mutates any clip prompt."""
    items = boxes(timeline)
    bible = copy.deepcopy(bible)
    known = {item["id"]: item for item in entities(bible)}
    held_voices(bible, timeline)
    if links is not None and (not isinstance(links, dict) or not all(isinstance(given, dict) for given in links.values())):
        raise ValueError("Links must map box ids to {label: entity id} objects.")
    casts = {}
    for box in items:
        given = (links or {}).get(box["id"], {})
        if box.get("cast") is None and not given:
            continue
        found = subject_lines(box["prompt"])
        cast = dict(box.get("cast") or {})
        for label, target in given.items():
            if target is None:
                cast.pop(label, None)
            elif target == "new" and label in found:
                text = found[label][2]
                pictures = pictures_of(text)
                made = {"id": f"e{next_number(bible)}", "kind": "character",
                        "name": unique_name(opening_name(text, pictures), [item["name"] for item in bible["entities"]]),
                        "pictures": pictures, "description": text, "looks": []}
                bible["entities"].append(made)
                bible["next"] = int(made["id"][1:]) + 1
                known[made["id"]] = made
                cast[label] = made["id"]
            elif target != "new":
                cast[label] = target
        cast = {label: target for label, target in cast.items() if target in known and label in found}
        if cast != box.get("cast"):
            casts[box["id"]] = cast
    return {"bible": bible, "casts": casts}


def assign(timeline, box_id, entity_id):
    """A deterministic proposal adding one bible identity; the caller applies all three changes atomically."""
    items = boxes(timeline)
    known = {item['id']: item for item in entities(timeline.get('bible'))}
    index = next((i for i, box in enumerate(items) if box['id'] == box_id), None)
    if index is None or entity_id not in known:
        raise ValueError('Choose an existing clip and Cast entity.')
    box, entity = items[index], known[entity_id]
    existing_spec = box.get('prompt_spec') if isinstance(box.get('prompt_spec'), dict) else None
    compiled_source = ps_mod.compile_prompt_spec(existing_spec) if existing_spec is not None else box['prompt']
    found = subject_lines(compiled_source)
    for label, target in (box.get('cast') or {}).items():
        if target == entity_id and label in found:
            return {'prompts': {}, 'prompt_specs': {}, 'casts': {}, 'schedules': {}, 'subject': label, 'changed': False}
    ids = [item['id'] for item in items]
    scope = track_scope(timeline)
    pictures = pictures_at(entity, ids, index, scope=scope)
    if any(slot in timeline.get('disabled_refs', []) for slot in pictures):
        raise ValueError('Enable this Cast entry’s pictures before adding it to the clip.')
    description = wording(entity, ids, index, scope=scope).strip()
    if not description and not pictures:
        raise ValueError('Add a description or picture to this entry in Cast first.')

    updated_spec = None
    if existing_spec is not None:
        spec = ps_mod.normalize_prompt_spec(existing_spec)
        used = ' '.join([timeline.get('prompt', ''), compiled_source, *(box.get('cast') or {})])
        number = max([int(n) for n in re.findall(r'<Subject ([1-9]\d*)>', used)] or [0]) + 1
        label = f'<Subject {number}>'
        desc_text = re.sub(r'\s*\n\s*', ' ', description or entity['name']).strip()
        has_inline_img = any(kind == 'image' for kind, _ in rules.mentions(desc_text))
        role = 'environment' if entity.get('kind') == 'place' else 'appearance'
        sources = [] if has_inline_img else [{'slot': slot, 'role': role} for slot in pictures]
        spec['subject_definitions'].append({'target': label, 'description': desc_text, 'sources': sources})
        if spec.get('mode') == 'base':
            spec['mode'] = 'auto'
        if pictures and not any(r.get('target') == label for r in spec['retention_analysis']):
            spec['retention_analysis'].append({
                'target': label,
                'shots': [s['number'] for s in spec['shots']],
                'scope': '',
                'relationship': 'fully_preserved',
                'detail': desc_text,
            })
        updated_spec = ps_mod.validate_prompt_spec(spec)
        text = ps_mod.compile_prompt_spec(updated_spec)
    else:
        text = box['prompt']
        headers = list(HEADER.finditer(text))
        keys = [h[1] for h in headers]
        if len(keys) != len(set(keys)) or ('detailed_description' in keys and 'integrated_multimodal_description' in keys):
            raise ValueError('Resolve duplicate prompt sections in Raw text before adding Cast.')
        used = ' '.join([timeline.get('prompt', ''), text, *(box.get('cast') or {})])
        number = max([int(n) for n in re.findall(r'<Subject ([1-9]\d*)>', used)] or [0]) + 1
        label = f'<Subject {number}>'
        definition = line(label, description or entity['name'], pictures)
        if 'subject_definitions' in keys:
            header = headers[keys.index('subject_definitions')]
            end = headers[keys.index('subject_definitions') + 1].start() if keys.index('subject_definitions') + 1 < len(headers) else len(text)
            at = len(text[:end].rstrip())
            text = text[:at] + '\n' + definition + text[at:]
        else:
            if 'integrated_multimodal_description' in keys:
                header = headers[keys.index('integrated_multimodal_description')]
                text = text[:header.start(1)] + 'detailed_description' + text[header.end(1):]
            elif not headers and text.strip():
                text = 'detailed_description:\n' + text
            text = 'subject_definitions:\n' + definition + ('\n\n' + text if text else '')
    cast = {**(box.get('cast') or {}), label: entity_id}
    if box.get('schedule'):
        schedule = copy.deepcopy(box['schedule'])
    else:
        linked = [known[target] for target in (box.get('cast') or {}).values() if target in known]
        schedule = {'entities': list(dict.fromkeys(e['id'] for e in linked if e['kind'] != 'place')),
                    'place': next((e['id'] for e in linked if e['kind'] == 'place'), None)}
    if entity['kind'] == 'place':
        schedule['place'] = entity_id
    elif entity_id not in schedule['entities']:
        schedule['entities'].append(entity_id)
    trial = copy.deepcopy(timeline)
    trial['boxes'][index]['prompt'] = text
    if updated_spec is not None:
        trial['boxes'][index]['prompt_spec'] = updated_spec
        reqs = list(trial.get('requires') or ())
        if ps_mod.FEATURE not in reqs:
            reqs.append(ps_mod.FEATURE)
        trial['requires'] = reqs
    slots = rules.box_slots(rules.parse(json.dumps(trial)), index)
    if ((slots.mode == 'ref2va' and len(slots.image_inputs) > rules.MAX_REF_IMAGES)
            or len(slots.audio_inputs) > rules.MAX_REF_AUDIOS or len(slots.video_inputs) > rules.MAX_REF_VIDEOS):
        raise ValueError('Adding this Cast entry exceeds H3’s reference limit.')
    prompt_specs = {box_id: updated_spec} if updated_spec is not None else {}
    return {'prompts': {box_id: text}, 'prompt_specs': prompt_specs, 'casts': {box_id: cast},
            'schedules': {box_id: schedule}, 'subject': label, 'changed': True}


def handle(body):
    """The answer to a bible request: {"ok": True, **result} or {"ok": False, "error": message}."""
    try:
        if not isinstance(body, dict):
            raise ValueError("The request must be a JSON object.")
        action, timeline = body.get("action"), body.get("timeline")
        if action == "assign":
            result = assign(timeline, body.get('box'), body.get('entity'))
        elif action == "apply":
            result = apply(timeline, body.get("bible"), body.get("links"))
        elif action == "status":
            result = status(timeline)
        elif action in RETIRED_ACTIONS:
            raise ValueError(
                f"Bible action {action!r} has been removed; Cast is now a pure entity registry "
                "(use status, apply, or assign)."
            )
        else:
            raise ValueError(f"Unknown bible action {action!r}; use status, apply or assign.")
    except ValueError as error:
        return {"ok": False, "error": str(error)}
    return {"ok": True, **result}
