"""The Cast registry: a Timeline's characters, places and props, their looks over time, reference pictures,
voice clips, and pinned frames.

The bible is the Timeline's top-level "bible" object; each box's "cast" maps its subject labels to entity ids and
its "schedule" lists the entities and place in that clip. `apply` updates the registry and explicit cast links
without ever rewriting clip prompts; `assign` inserts one entity's subject line into one clip on explicit request.
Nothing here calls a model."""
import copy
import json
import re

from . import h3_prompt_compile as compiler, prompt_spec as ps_mod, timeline as rules
from .story_bible_schema import (  # noqa: F401
    ENTITY_ID,
    JOINS,
    KINDS,
    RETIRED_ACTIONS,
    _entity_id,
    boxes,
    entities,
    held_voices,
    join_kind,
    look_at,
    saved_join,
    style,
    valid_schedule,
    wording,
)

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


SECTION = re.compile(r"(?ms)^\s*subject_definitions:\s*(.*?)(?=^\s*\w+:|\Z)")
# Another lowercase name heads a section when it is snake_case or alone on its line; "note: ..." stays prose.
HEADER = re.compile(r"(?m)^[ \t]*(summary|[a-z]+_[a-z_]*|[a-z]+(?=:[ \t]*\r?$)):")


def pictures_at(entity, ids, index, *, position=None):
    """The entity's pictures at box `index` of the box ids `ids`: those of its latest look starting at or before the
    box that has pictures, else its own. A look whose box is missing has no effect."""
    if not entity["looks"]:
        return list(entity["pictures"])
    if position is None:
        position = {box: number for number, box in enumerate(ids)}
    chosen, start = entity["pictures"], -1
    for look in entity["looks"]:
        at = position.get(look["from"])
        if look.get("pictures") and at is not None and start < at <= index:
            chosen, start = look["pictures"], at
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
    in_force = {name: [look_at(entity, ids, index, position=position) for index in range(len(items))]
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
    pictures = pictures_at(entity, ids, index)
    if any(slot in timeline.get('disabled_refs', []) for slot in pictures):
        raise ValueError('Enable this Cast entry’s pictures before adding it to the clip.')
    description = wording(entity, ids, index).strip()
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
