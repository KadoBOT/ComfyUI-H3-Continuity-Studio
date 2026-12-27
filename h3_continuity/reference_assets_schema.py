"""Pure reference-asset validation and native prompt mapping helpers.

Extracted from ``reference_assets.py`` so ``timeline_core`` can validate
reference preparation metadata and build native prompt lines without importing
``reference_assets`` or ``stills``.
"""

import copy
import re

from . import story_bible_schema as story_bible
from .timeline_core import primitives as rules

CATEGORIES = ('cast', 'locations', 'props')
ROLES = ('identity', 'appearance', 'location', 'prop', 'scene_layout')
HASH = re.compile(r'[a-f0-9]{64}')
PART_IDS = ('layout', 'unoccupied', 'empty', 'style')
LAYOUT_CHOICES = {'cast': ('human', 'creature', 'custom'), 'locations': ('grid', 'custom')}


def validate(value):
    if value is None:
        return {'version': 1, 'generate': dict.fromkeys(CATEGORIES, False), 'assets': [], 'requests': []}
    if not isinstance(value, dict) or value.get('version') != 1:
        raise ValueError('Reference preparation needs version 1.')
    flags = value.get('generate', {})
    if not isinstance(flags, dict) or any(k not in CATEGORIES or type(v) is not bool for k, v in flags.items()):
        raise ValueError('Reference preparation switches must be cast, locations or props booleans.')
    rows = value.get('assets', [])
    if not isinstance(rows, list):
        raise ValueError('Reference preparation assets must be a list.')
    keys = set()
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get('key'), str) or not row['key']
                or row['key'] in keys or row.get('category') not in CATEGORIES or row.get('role') not in ROLES):
            raise ValueError('Reference asset needs a unique key, category and role.')
        keys.add(row['key'])
        if 'included' in row and type(row['included']) is not bool:
            raise ValueError('Reference asset inclusion must be a boolean.')
        if 'input_fingerprint' in row and not HASH.fullmatch(str(row['input_fingerprint'])):
            raise ValueError('Reference asset design fingerprint is invalid.')
        if 'seed' in row:
            if type(row['seed']) is not int or not 0 <= row['seed'] <= rules.MAX_SEED:
                raise ValueError('Reference seed must be an unsigned 64-bit integer.')
        edits = row.get('part_overrides', {})
        if not isinstance(edits, dict) or any(
                id not in PART_IDS or not isinstance(own, dict) or set(own) - {'text', 'enabled', 'choice'}
                or ('choice' in own and (id != 'layout' or own['choice'] not in LAYOUT_CHOICES.get(row['category'], ())))
                or ('text' in own and not isinstance(own['text'], str))
                or ('enabled' in own and type(own['enabled']) is not bool) for id, own in edits.items()):
            raise ValueError('Reference prompt part edits must give text or enabled for layout, style, empty or unoccupied.')
        if not isinstance(row.get('candidates', []), list):
            raise ValueError('Reference candidates must be a list.')
        ids = set()
        for candidate in row.get('candidates', []):
            if (not isinstance(candidate, dict) or not isinstance(candidate.get('id'), str)
                    or candidate['id'] in ids or not HASH.fullmatch(str(candidate.get('sha256', '')))
                    or not HASH.fullmatch(str(candidate.get('input_fingerprint', '')))):
                raise ValueError('Reference candidate identity or hash is invalid.')
            rules.preview_file(candidate.get('file'))
            ids.add(candidate['id'])
        accepted = row.get('approved')
        if accepted is not None and (not isinstance(accepted, dict) or accepted.get('candidate_id') not in ids
                                    or type(accepted.get('revision')) is not int or accepted['revision'] < 1):
            raise ValueError('Reference approval must name a candidate and positive revision.')
    requests = value.get('requests', [])
    if not isinstance(requests, list) or any(not isinstance(r, dict) for r in requests):
        raise ValueError('Reference image requests must be a list of native receipts.')
    result = copy.deepcopy(value)
    result.update(generate={**dict.fromkeys(CATEGORIES, False), **flags}, assets=copy.deepcopy(rows),
                  requests=copy.deepcopy(requests))
    return result


def _look_from(entity, position, index):
    chosen, start = None, -1
    for look in entity['looks']:
        at = position.get(look['from'])
        if at is not None and start < at <= index:
            chosen, start = look['from'], at
    return chosen


def _candidate(row):
    accepted = row.get('approved')
    return next((c for c in row.get('candidates', []) if accepted and c['id'] == accepted['candidate_id']), None)


def _native_prompt_map(parsed):
    """Pure-JSON approved scoped asset labels by box id; zero disk/PIL/SHA-256 I/O."""
    state = validate(parsed.reference_preparation)
    saved = {row['key']: row for row in state['assets']}
    if not saved:
        return {}
    disabled = set(parsed.disabled_refs)
    ids = [box.id for box in parsed.boxes]
    position = {box_id: idx for idx, box_id in enumerate(ids)}
    entities = story_bible.entities(parsed.bible) if parsed.bible else []
    box_used = []
    for i, box in enumerate(parsed.boxes):
        story = parsed.story[i] if i < len(parsed.story) else {}
        schedule = story.get('schedule') or {}
        box_used.append({*schedule.get('entities', []), schedule.get('place'), *(story.get('cast') or {}).values()})
    by_box = {}

    def record(key, role, name, clips):
        stored = saved.pop(key, None)
        if not stored or not _candidate(stored):
            return
        slot = stored.get('slot')
        if slot in disabled:
            return
        role_label = 'scene layout' if role == 'scene_layout' else role
        line = '@' + slot + ' is the approved ' + role_label + ' reference for ' + name + '.'
        for clip_id in clips:
            by_box.setdefault(clip_id, []).append(line)

    for entity in entities:
        category = {'character': 'cast', 'place': 'locations', 'prop': 'props'}[entity['kind']]
        eid = entity['id']
        visible = [i for i, used in enumerate(box_used) if eid in used]
        look_starts = {i: _look_from(entity, position, i) for i in visible}
        versions = [(None, entity), *[(look['from'], look) for look in entity['looks']]]
        for start, _ in versions:
            key = 'entity:' + eid + (':look:' + start if start else '')
            role = ('appearance' if start else 'identity') if category == 'cast' else ('location' if category == 'locations' else 'prop')
            active = [ids[i] for i in visible if (category == 'cast' and start is None) or look_starts[i] == start]
            name = entity['name'] + (' — from ' + start if start else '')
            record(key, role, name, active)

    scene_groups = []
    for i, box in enumerate(parsed.boxes):
        if not i or box.new_scene:
            scene_groups.append((box.id, [box.id]))
        else:
            scene_groups[-1][1].append(box.id)
    for scene_id, clips in scene_groups:
        record('scene:' + scene_id, 'scene_layout', 'Composed scene — ' + scene_id, clips)

    return {clip_id: '\n'.join(lines) for clip_id, lines in by_box.items()}


def native_prompt(parsed, index):
    """Deliver approved scoped assets through the existing H3 mention/transport path."""
    if not parsed.reference_preparation:
        return ''
    cache = rules._cache(parsed)
    prompts = cache.get('native_prompts')
    if prompts is None:
        prompts = _native_prompt_map(parsed)
        cache['native_prompts'] = prompts
    return prompts.get(parsed.boxes[index].id, '')
