"""Pure still-prompt preparation schema, validation, and shot-splitting helpers.

Extracted from ``still_prompt_preparation.py`` so ``timeline_core.parse``,
``stills``, and ``still_continuity`` can validate persisted still prompts and
split shot text without importing the AI backend or ``stills``.
"""

import copy
import re

from .timeline_core import primitives as rules

COMPONENTS = ('subject', 'setting', 'style', 'lighting', 'color', 'camera')
BOX_FIELDS = ('id', 'prompt', 'frames', 'exact', 'cut', 'new_scene', 'loop_to_start', 'first', 'last', 'source', 'schedule', 'cast', 'join')
NATIVE = re.compile(r'<(?:Subject|Picture|Audio|Video|Speaker)\s+\d+>|</?d>|<scenetrans>|\[(?:Shot|Audio)\b', re.I)


def _shots(prompt):
    # Use exactly the marker/header boundaries of rules._shot_frames and the browser's promptShots.
    dialogue = list(re.finditer(r'<d>[\s\S]*?(?:</d>|$)', prompt))
    base = ['integrated_multimodal_description', 'overall_soundscape', 'non_diegetic_music']
    ref = ['subject_definitions', 'summary', 'retention_analysis', 'detailed_description', *base[1:]]
    headers = [m for m in re.finditer(r'^[ \t]*(' + '|'.join(dict.fromkeys(base + ref)) + r'):', prompt, re.M)
               if not any(d.start() <= m.start() < d.end() for d in dialogue)]
    structured = [m[1] for m in headers] in (base, ref)
    start, end = 0, len(prompt)
    if structured:
        at = next(i for i, m in enumerate(headers) if m[1] in ('detailed_description', base[0]))
        start, end = headers[at].end(), headers[at + 1].start()
    source = prompt[start:end]
    marked = source if structured else re.sub(r'<d>[\s\S]*?(?:</d>|$)', lambda m: ' ' * len(m[0]), source)
    markers = [m for m in re.finditer(r'^[ \t]*\[Shot ([1-9]\d*)\](?=\s|$)', marked, re.M if structured else re.M | re.I)
               if not structured or not any(d.start() <= start + m.start() < d.end() for d in dialogue)]
    shots = [dict(number=int(m[1]), text=source[m.end():markers[i + 1].start() if i + 1 < len(markers) else len(source)].strip())
             for i, m in enumerate(markers)]
    return shots or [dict(number=1, text=source.strip())], source[:markers[0].start()].strip() if markers else ''


def _visual(text):
    return re.sub(r'<d>[\s\S]*?(?:</d>|$)', '', text, flags=re.I).split('overall_soundscape:')[0].split('non_diegetic_music:')[0].strip()


def _identifier(member):
    target = member['target']
    return member['box'] + ':' + target['kind'] + (':' + str(target['shot']) if target['kind'] == 'shot' else '')


def _records(value, *, generated=False):
    if not isinstance(value, list):
        raise ValueError('Still prompts must be a list.')
    identifiers, members = set(), set()
    for item in value:
        if not isinstance(item, dict) or set(item) != {'id', 'members', 'prompt', 'components', 'issues'}:
            raise ValueError('Each still prompt needs id, members, prompt, components and issues.')
        if not isinstance(item['id'], str) or not item['id'] or item['id'] in identifiers:
            raise ValueError('Still prompt IDs must be unique.')
        identifiers.add(item['id'])
        if not isinstance(item['members'], list) or not item['members']:
            raise ValueError('Still prompt members must name at least one target.')
        for member in item['members']:
            if not isinstance(member, dict) or set(member) != {'box', 'target'} or not isinstance(member['box'], str) or not member['box']:
                raise ValueError('Still prompt members need a box and a target.')
            target = rules._preview_target(member['target'], 1)
            if target != member['target'] or target.get('shot') == 1:
                raise ValueError('Still prompt members must use the canonical First target.')
            key = _identifier(member)
            if key in members:
                raise ValueError('Still prompt members must be unique across records.')
            members.add(key)
        if item['id'] != _identifier(item['members'][0]):
            raise ValueError('Still prompt id must identify the first of its canonical members.')
        if not isinstance(item['prompt'], str) or generated and not item['prompt'].strip():
            raise ValueError('Still prompt prose must be text, nonempty for a generated reply.')
        components = item['components']
        if not isinstance(components, dict) or set(components) != set(COMPONENTS) or any(
                not isinstance(text, str) or generated and not text.strip() for text in components.values()):
            raise ValueError('Still prompt components need subject, setting, style, lighting, color and camera text.')
        if generated and NATIVE.search('\n'.join([item['prompt'], *components.values()])):
            raise ValueError('Still prompt prose must be renderer-neutral; keep logical @imageN references.')
        if not isinstance(item['issues'], list) or any(not isinstance(issue, str) for issue in item['issues']):
            raise ValueError('Still prompt issues must be a list of text.')
    return copy.deepcopy(value)


def validate(value):
    """Validate persisted metadata without re-preparing it; stale snapshots remain editable and portable."""
    if (not isinstance(value, dict) or set(value) - {'version', 'instructions', 'source', 'prompts'}
            or value.get('version') != 1 or not isinstance(value.get('instructions'), str)):
        raise ValueError('Still prompt preparation needs version 1, instructions, source and prompts.')
    result = dict(version=1, instructions=value['instructions'], source=value.get('source'), prompts=value.get('prompts', []))
    _records(result['prompts'])
    if result['source'] is None and not result['prompts']:
        return copy.deepcopy(result)
    if not isinstance(result['source'], dict) or result['source'].get('version') != 1:
        raise ValueError('Still prompt preparation instructions and source are invalid.')
    boxes = result['source'].get('boxes')
    if not isinstance(boxes, list) or any(not isinstance(box, dict) or set(box) != set(BOX_FIELDS)
            or not isinstance(box['id'], str) or not isinstance(box['prompt'], str) for box in boxes):
        raise ValueError('Still prompt preparation source needs its semantic box snapshots.')
    ids = [box['id'] for box in boxes]
    if len(set(ids)) != len(ids):
        raise ValueError('Still prompt preparation source box IDs must be unique.')
    for item in result['prompts']:
        members = item['members']
        if any(member['box'] not in ids for member in members):
            raise ValueError('Still prompt members must belong to the saved source snapshot.')
        if len(members) > 1:
            at = ids.index(members[0]['box'])
            if (len(members) != 2 or members[0]['target'] != {'kind': 'last'} or members[1]['target'] != {'kind': 'first'}
                    or at + 1 >= len(boxes) or members[1]['box'] != ids[at + 1] or boxes[at + 1]['cut']):
                raise ValueError('Shared still prompt members must be one continuous source boundary.')
    return copy.deepcopy(result)
