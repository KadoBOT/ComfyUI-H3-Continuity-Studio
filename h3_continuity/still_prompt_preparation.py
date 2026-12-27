"""One explicit AI batch projecting current Timeline targets into editable still prompts.

Uses the unified dual AI backend (`story_backend.generate_text`) directly on live `box.prompt`,
`beat`, `ending_summary`, and Cast entities — with zero `H3C_Story` or `box.source` dependency."""

import asyncio
import copy
import dataclasses
import json
import os
import re

import folder_paths

from . import image_descriptions, reference_replacements, story_backend, story_bible, stills, studio_pictures, timeline as rules
from .still_prompt_schema import (  # noqa: F401
    BOX_FIELDS,
    COMPONENTS,
    NATIVE,
    _identifier,
    _records,
    _shots,
    _visual,
    validate,
)
from .timing import FPS

PH3_IMAGE = """The still generator is Pruna P-H3-Image, an image model based on MiniMax H3.
Write for one still image, not the H3 video/audio prompt format. The prompt is rendered as written with
the node's prompt upsampler off by default, so provide a complete, specific visual description.
Open the visible-state description by naming the concrete medium or image type requested by the user:
for example a documentary photograph, a frame from an anime TV series, an ink drawing or a screen print.
Describe one main subject caught at the requested instant, the viewpoint and framing, a few supporting
elements, material detail, and light with a physical source and direction. Follow the authored style;
do not impose photorealism. Use focused natural prose, without repetition, keyword lists or excessive length.
Avoid promotional quality words such as stunning, epic, cinematic, vibrant, hyper-detailed, 8k and masterpiece;
express the requested look with concrete medium, composition, texture, color and light instead.
For visible text requested by the user, quote each exact short string and specify its placement, then say
"no other text". Do not invent signs, labels, lettering or text when none is requested.
For referenced images, state what stays and what changes: preserve the assigned identity, approved layout,
materials and props, and describe the requested pose, expression, wardrobe, camera and lighting explicitly.
Every image delivered to P-H3-Image is a reference with an assigned role; the still is a new image, not an edit of one.
The Studio selects and orders those images and compiles logical @imageN names to native <Picture N> labels
and adds the edit instruction. Never guess picture ordinals or emit Edit <Picture 1>, subject_definitions,
<Subject N>, video section headers, [Shot N] stages, timestamps, dialogue or sound in image prose.
Keep supplied logical reference names and the existing JSON schema; native prompt syntax belongs to code."""

MINIMAX_IMAGE = """The still generator is MiniMax H3 Image.
Write a complete natural-language description of one visible instant, including the requested medium,
subject, framing, materials, light and exact requested lettering. Preserve the user's style and intent.
With references, describe what stays and what changes. Every image is a reference with an assigned role;
the still is a new image composed for its own camera, not an edit of any reference. Keep logical @imageN names; the Studio assigns native
<Picture N> labels at generation time. Do not guess picture ordinals or write video stages, timestamps,
dialogue or sound in still-image prose. Keep the existing JSON schema."""

SELF_IMAGE_MODELS = {'H3C_PH3ImageStill': 'P-H3-Image', 'H3C_MiniMaxH3ImageStill': 'MiniMax H3 Image'}
NATIVE_IMAGE_MODELS = {'PH3ImageConditioning': 'P-H3-Image', 'MiniMaxH3ImageConditioning': 'MiniMax H3 Image'}
CUSTOM_COMBO = 'CustomCombo'
_SWITCH_TYPES = {
    'LazySwitchKJ', 'ComfySwitchNode', 'ComfySoftSwitchNode', 'easy imageSwitch',
    'BranchNode', 'easy anythingIndexSwitch', 'easy imageIndexSwitch',
    'ImpactSwitch', 'ImageMaskSwitch', 'Any Switch (rgthree)',
}
_PRIMITIVE_CONTROL_TYPES = {
    'PrimitiveBoolean', 'PrimitiveInt', 'PrimitiveFloat', 'PrimitiveString',
    'PrimitiveStringMultiline', 'easy boolean', 'easy int', 'easy float', 'easy string',
}


def image_model_instructions(model):
    return {'P-H3-Image': PH3_IMAGE, 'MiniMax H3 Image': MINIMAX_IMAGE}.get(model, '')

COMPONENTS = ('subject', 'setting', 'style', 'lighting', 'color', 'camera')
BOX_FIELDS = ('id', 'prompt', 'frames', 'exact', 'cut', 'new_scene', 'loop_to_start', 'first', 'last', 'source', 'schedule', 'cast', 'join')
DEFAULT_INSTRUCTIONS = """Prepare one rich prompt for a single visible instant at each supplied target.
Describe six concrete components: subject and visible state; setting and approved spatial layout; visual style
and material detail; lighting and atmosphere; color palette; camera and composition. The prompt combines them
into natural image prose. Preserve the supplied identity, outfit schedule, location geometry, props and camera.
Preserve the scene's established lighting, exposure, color palette and clean material texture; enrich expression
and composition within the authored scene without shifting exposure or adding unsolicited screen effects (no
vignette, darkened corners, film grain, crackle, dust, scratches, lens flares, borders or overlays unless
explicitly requested).
Treat identity pictures as identity evidence, not as a fixed reference pose, expression, camera or lighting.
Describe the requested pose and expression actively. Integrate people and objects into the scene with coherent
perspective and scale, illumination direction and color, reflected light, cast and contact shadows, depth of
field and physically plausible occlusion. Preserve location geometry while adapting the view to the requested
camera. Describe one unified scene, with every subject illuminated and grounded within that environment.

Each context contains only its selected source shot and applicable visual context. First is its opening visible
moment; an interior Shot is its requested moment; Last is the reached end state at the supplied actual box end
after `duration_seconds` of action and camera movement.
For standalone Last targets (`next_boundary` is `cut` or `end`), depict the concrete scene state AFTER
`duration_seconds` have elapsed: treat `ending_summary` and `end_state` (when supplied) as authoritative for
final subject positions, completed poses/expressions, updated prop/object states, environmental aftermath, and
the camera framing/position reached after any camera movement (push-in, pull-out, pan, tilt, orbit, tracking).
Never paraphrase or repeat the opening First frame when action or camera motion occurred during the clip.
Continuous boundaries are owned by the following clip's First target (informed by `predecessor_ending` when
supplied): compare the predecessor ending and the new clip's opening, preserving reached state, screen direction,
prop ownership and appearance. If their states conflict or the endpoint is ambiguous, list the issue for review
instead of inventing an event.
Freeze action into one visible state. Exclude future events, motion sequences, dialogue, sound, music, timestamps
and H3 markup from prompt prose. Shot markers are temporal stages; they do not imply a cut or a new camera.
Keep logical @imageN names; never write native <Picture N> tokens, Qwen image ordinals or subject placeholder
labels in the saved prose.
Return exactly the requested IDs and members. Do not rewrite the story, timing, cast, schedule or instructions.
Reply only with the JSON object required by the response schema."""
NATIVE = re.compile(r'<(?:Subject|Picture|Audio|Video|Speaker)\s+\d+>|</?d>|<scenetrans>|\[(?:Shot|Audio)\b', re.I)
_THINK_BLOCK = re.compile(r'<think>.*?</think>', re.IGNORECASE | re.DOTALL)
_THINK_CLOSE = re.compile(r'</think>', re.IGNORECASE)
_FENCE = re.compile(r'^\s*```(?:json|text|markdown)?\s*\n?(.*?)\n?\s*```\s*$', re.IGNORECASE | re.DOTALL)


@dataclasses.dataclass
class StillReference:
    name: str
    label: str
    path: str | None = None
    file: dict | None = None


@dataclasses.dataclass
class StillBackendContext:
    timeline_id: str
    timeline: rules.Timeline
    document: dict
    context_frames: int = 39
    image_model: str = ''
    references: list = dataclasses.field(default_factory=list)
    descriptions: dict = dataclasses.field(default_factory=dict)
    reference_descriptions: dict = dataclasses.field(default_factory=dict)
    snapshot: dict | None = None
    settings: dict | None = None
    story_id: str = ''
    notes: list = dataclasses.field(default_factory=list)
    links: dict = dataclasses.field(default_factory=dict)
    base_url: str = ''
    initial_base_url: str = ''
    vision_model: str = ''
    vision_base_url: str = ''
    free_vram: bool = True
    planning: bool = False


def _is_link(value) -> bool:
    return (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and isinstance(value[1], int)
        and not isinstance(value[1], bool)
    )


def _strip_reasoning(text: str) -> str:
    cleaned = _THINK_BLOCK.sub('', str(text or ''))
    if _THINK_CLOSE.search(cleaned):
        cleaned = _THINK_CLOSE.split(cleaned)[-1]
    match = _FENCE.match(cleaned.strip())
    if match:
        cleaned = match.group(1)
    return cleaned.strip()


def _extract_json_object(reply: str) -> dict:
    cleaned = _strip_reasoning(reply)
    if not cleaned:
        raise ValueError('The model returned an empty reply.')
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for index, ch in enumerate(cleaned):
        if ch != '{':
            continue
        try:
            value, _ = decoder.raw_decode(cleaned, index)
            if isinstance(value, dict):
                return value
        except json.JSONDecodeError:
            continue
    raise ValueError('The model did not return a JSON object.')


def _schema_obj(properties: dict) -> dict:
    return {'type': 'object', 'properties': properties, 'required': list(properties), 'additionalProperties': False}


def _reply_format(name: str, schema: dict) -> dict:
    return {'type': 'json_schema', 'json_schema': {'name': name, 'strict': True, 'schema': schema}}


def _find_timeline_node(snapshot: dict, timeline_id=None, story_id=None) -> tuple[str, dict]:
    if timeline_id is not None and str(timeline_id).strip():
        tid = str(timeline_id).strip()
        node = snapshot.get(tid)
        if isinstance(node, dict) and node.get('class_type') == 'H3C_Timeline':
            return tid, node
    if story_id is not None and str(story_id).strip():
        sid = str(story_id).strip()
        for nid, node in snapshot.items():
            if isinstance(node, dict) and node.get('class_type') == 'H3C_Timeline':
                link = (node.get('inputs') or {}).get('story')
                if _is_link(link) and str(link[0]) == sid:
                    return str(nid), node
    matches = [
        (str(nid), node)
        for nid, node in snapshot.items()
        if isinstance(node, dict) and node.get('class_type') == 'H3C_Timeline'
    ]
    if len(matches) == 1:
        return matches[0]
    raise ValueError('Could not locate an H3C_Timeline node in the workflow snapshot.')


def _resolve_control(prompt, value, seen=frozenset()):
    if not _is_link(value):
        return True, value
    node_id, slot = str(value[0]), value[1]
    if node_id in seen:
        return False, None
    node = prompt.get(node_id)
    if not isinstance(node, dict):
        return False, None
    next_seen = seen | {node_id}
    ct, inputs = node.get('class_type'), node.get('inputs') or {}
    if ct in _PRIMITIVE_CONTROL_TYPES and slot == 0:
        return _resolve_control(prompt, inputs.get('value'), next_seen)
    if ct == CUSTOM_COMBO:
        if slot == 0:
            return _resolve_control(prompt, inputs.get('choice'), next_seen)
        if slot == 1:
            ok, choice = _resolve_control(prompt, inputs.get('choice'), next_seen)
            options = sorted(
                (int(m.group(1)), k)
                for k in inputs
                if (m := re.fullmatch(r'option(\d+)', k))
            )
            if ok and isinstance(choice, str) and options:
                for number, key in options:
                    if inputs.get(key) == choice:
                        return True, number - 1
            ok_idx, idx = _resolve_control(prompt, inputs.get('index'), next_seen)
            return (True, idx) if ok_idx and type(idx) is int and idx >= 0 else (False, None)
        return False, None
    if ct == 'ComfyNotNode' and slot == 0:
        ok, inner = _resolve_control(prompt, inputs.get('value'), next_seen)
        return (True, not inner) if ok else (False, None)
    if ct == 'InvertBooleanNode' and slot == 0:
        ok, inner = _resolve_control(prompt, inputs.get('boolean'), next_seen)
        return (True, not inner) if ok else (False, None)
    if ct in ('ComfyAndNode', 'ComfyOrNode') and slot == 0:
        entries = [val for key, val in inputs.items() if key.startswith('values.')]
        if not entries:
            return False, None
        resolved = [_resolve_control(prompt, val, next_seen) for val in entries]
        if not all(ok for ok, _ in resolved):
            return False, None
        values = [bool(val) for _, val in resolved]
        return True, (all(values) if ct == 'ComfyAndNode' else any(values))
    if ct == 'easy mathInt' and slot == 0:
        ok_a, a = _resolve_control(prompt, inputs.get('a'), next_seen)
        ok_b, b = _resolve_control(prompt, inputs.get('b'), next_seen)
        ok_op, op = _resolve_control(prompt, inputs.get('operation'), next_seen)
        if not (ok_a and ok_b and ok_op and type(a) is int and type(b) is int):
            return False, None
        ops = {
            'add': lambda: a + b,
            'subtract': lambda: a - b,
            'multiply': lambda: a * b,
            'divide': lambda: a // b if b != 0 else None,
            'modulo': lambda: a % b if b != 0 else None,
            'power': lambda: a ** b,
        }
        fn = ops.get(op)
        result = fn() if fn else None
        return (True, result) if type(result) is int else (False, None)
    if ct in _SWITCH_TYPES and slot == 0:
        ok, branch = _select_switch_input(prompt, node, next_seen)
        return _resolve_control(prompt, branch, next_seen) if ok else (False, None)
    return False, None


def _select_switch_input(prompt, node, seen):
    ct, inputs = node.get('class_type'), node.get('inputs') or {}
    if ct in ('LazySwitchKJ', 'ComfySwitchNode'):
        ok, sel = _resolve_control(prompt, inputs.get('switch'), seen)
        if not ok or type(sel) is not bool:
            return False, None
        return True, inputs.get('on_true' if sel else 'on_false')
    if ct == 'ComfySoftSwitchNode':
        if inputs.get('on_false') is None and inputs.get('on_true') is not None:
            return True, inputs.get('on_true')
        if inputs.get('on_true') is None and inputs.get('on_false') is not None:
            return True, inputs.get('on_false')
        ok, sel = _resolve_control(prompt, inputs.get('switch'), seen)
        if not ok or type(sel) is not bool:
            return False, None
        return True, inputs.get('on_true' if sel else 'on_false')
    if ct == 'easy imageSwitch':
        ok, sel = _resolve_control(prompt, inputs.get('boolean'), seen)
        if not ok or type(sel) is not bool:
            return False, None
        return True, inputs.get('image_a' if sel else 'image_b')
    if ct == 'BranchNode':
        ok, sel = _resolve_control(prompt, inputs.get('branch'), seen)
        names = inputs.get('branch_names')
        if not ok or not isinstance(sel, str) or not isinstance(names, list) or sel not in names:
            return False, None
        idx = names.index(sel)
        return True, inputs.get(f'autogrow.branch{idx}', inputs.get(f'branch{idx}'))
    if ct in ('easy anythingIndexSwitch', 'easy imageIndexSwitch'):
        ok, sel = _resolve_control(prompt, inputs.get('index'), seen)
        if not ok or type(sel) is not int or sel < 0:
            return False, None
        prefix = 'image' if ct == 'easy imageIndexSwitch' else 'value'
        return True, inputs.get(f'{prefix}{sel}')
    if ct in ('ImpactSwitch', 'ImageMaskSwitch'):
        ok, sel = _resolve_control(prompt, inputs.get('select'), seen)
        if not ok or type(sel) is not int or sel < 1:
            return False, None
        prefix = 'images' if ct == 'ImageMaskSwitch' else 'input'
        return True, inputs.get(f'{prefix}{sel}')
    if ct == 'Any Switch (rgthree)':
        keys = sorted(
            (int(m.group(1)), k)
            for k in inputs
            if (m := re.fullmatch(r'any_(\d+)', k))
        )
        for _, key in keys:
            val = inputs.get(key)
            if _is_link(val) and isinstance(prompt.get(str(val[0])), dict):
                return True, val
        return True, None
    return False, None


def _resolve_switch_link(prompt, link):
    switches = set()
    while _is_link(link):
        node_id = str(link[0])
        node = prompt.get(node_id)
        if not isinstance(node, dict) or node.get('class_type') not in _SWITCH_TYPES:
            return link
        if link[1] != 0 or node_id in switches:
            return None
        switches.add(node_id)
        ok, next_link = _select_switch_input(prompt, node, frozenset(switches))
        if not ok:
            return None
        link = next_link
    return link


def still_recipe_node(prompt, timeline_id):
    """Resolve the selected still recipe without executing its generator or switch controls."""
    if not isinstance(prompt, dict):
        return {}
    settings = (prompt.get(str(timeline_id)) or {}).get('inputs') or {}
    link = settings.get('still_recipe')
    if link is None and _is_link(settings.get('still_image')):
        resolved = _resolve_switch_link(prompt, settings['still_image'])
        return (prompt.get(str(resolved[0])) or {}) if _is_link(resolved) else {}
    if not _is_link(link):
        return {}
    link = _resolve_switch_link(prompt, link)
    if not _is_link(link):
        return {}
    node = prompt.get(str(link[0])) or {}
    if node.get('class_type') in SELF_IMAGE_MODELS:
        if link[1] != 1:
            return {}
    else:
        if link[1] != 0:
            return {}
        raw = (node.get('inputs') or {}).get('bindings')
        try:
            bindings = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            return {}
        if node.get('class_type') != 'H3C_StillRecipe' or not isinstance(bindings, dict) or bindings.get('adapter') != 'pixels':
            return {}
    return node


def still_model_for(prompt, timeline_id):
    node = still_recipe_node(prompt, timeline_id)
    model = SELF_IMAGE_MODELS.get(node.get('class_type'), '')
    settings = (prompt.get(str(timeline_id)) or {}).get('inputs') or {} if isinstance(prompt, dict) else {}
    image = settings.get('still_image')
    if model or not node or settings.get('still_recipe') is not None or not _is_link(image):
        return model
    resolved = _resolve_switch_link(prompt, image)
    if not _is_link(resolved):
        return ''
    seen, pending = set(), [str(resolved[0])]
    while pending:
        key = pending.pop()
        if key in seen:
            continue
        seen.add(key)
        current = prompt.get(key) or {}
        if current.get('class_type') in NATIVE_IMAGE_MODELS:
            return NATIVE_IMAGE_MODELS[current['class_type']]
        if current.get('class_type') in _SWITCH_TYPES:
            ok, branch = _select_switch_input(prompt, current, frozenset(seen))
            if ok and _is_link(branch):
                pending.append(str(branch[0]))
            continue
        pending.extend(str(value[0]) for value in (current.get('inputs') or {}).values() if _is_link(value))
    return ''


def renderer_for(prompt, timeline_id):
    """A pixel-only Timeline uses image rendering; a video output downstream keeps video rendering."""
    if not still_recipe_node(prompt, timeline_id):
        return 'video'

    def reaches(key, seen):
        key = str(key)
        if key == str(timeline_id):
            return True
        if key in seen:
            return False
        seen.add(key)
        return any(reaches(value[0], seen) for value in ((prompt.get(key) or {}).get('inputs') or {}).values() if _is_link(value))

    video_outputs = {'H3C_SaveSegment', 'SaveVideo', 'VHS_VideoCombine', 'SaveAnimatedWEBP', 'SaveAnimatedPNG'}
    return 'video' if any(
        node.get('class_type') in video_outputs and reaches(key, set())
        for key, node in prompt.items() if isinstance(node, dict)
    ) else 'image'


def _detect_image_model(snapshot: dict | None, timeline_id: str) -> str:
    return still_model_for(snapshot, timeline_id)


def _wired_image_path(snapshot: dict | None, link) -> str | None:
    if not isinstance(snapshot, dict) or not _is_link(link):
        return None
    node = snapshot.get(str(link[0]))
    if not isinstance(node, dict):
        return None
    inputs = node.get('inputs') or {}
    if node.get('class_type') in ('LoadImage', 'LoadImageMask') and isinstance(inputs.get('image'), str):
        candidate = folder_paths.get_annotated_filepath(inputs['image'])
        return candidate if candidate and os.path.isfile(candidate) else None
    return None


def _collect_references(snapshot: dict | None, tl_inputs: dict, parsed: rules.Timeline) -> list[StillReference]:
    paths = {}
    files = {}
    for key, val in (tl_inputs or {}).items():
        slot = key[len('images.'):] if key.startswith('images.') else key
        if rules.is_picture_slot(slot) and _is_link(val):
            paths[slot] = _wired_image_path(snapshot, val)
    for picture in parsed.pictures:
        slot = picture['slot']
        if slot not in parsed.reference_replacements:
            try:
                paths[slot] = studio_pictures.path(picture['file'])
                files[slot] = picture['file']
            except ValueError:
                paths[slot] = None
    for ref in parsed.refmods:
        if rules.is_picture_slot(ref['slot']):
            paths[ref['slot']] = None
    paths = reference_replacements.resolve(
        parsed, paths, lambda target, file: reference_replacements.file_path(file, target)
    )
    refs = []
    for slot, path in sorted(paths.items(), key=lambda pair: rules.slot_number(pair[0])):
        if not rules.is_picture_slot(slot) or rules.reference_disabled(slot, parsed.disabled_refs):
            continue
        refs.append(StillReference(name=slot, label=f'@{slot}', path=path, file=files.get(slot)))
    return refs


def _ref_source_stamp(parsed: rules.Timeline, ref: StillReference) -> str:
    if ref.path and os.path.isfile(ref.path):
        return image_descriptions.checksum(ref.path)
    mod = next((item for item in parsed.refmods if item['slot'] == ref.name), None)
    if mod:
        try:
            from . import refmods
            pack, _ = refmods.backend()
            path, _ = refmods.metadata(mod, pack)
            return 'refmod:' + image_descriptions.checksum(path) + ':' + str(mod.get('member', -1))
        except (ValueError, OSError, ImportError):
            pass
        return 'refmod:' + json.dumps(
            [mod['name'], mod.get('member'), mod.get('stamp'), mod.get('description', '')], sort_keys=True
        )
    return ''


def projection(document, instructions=None, context=39, references=()):
    """Semantic snapshot shared with the synchronous UI stale check; render state is deliberately absent."""
    if instructions is None:
        instructions = (document.get('still_prompt_preparation') or {}).get('instructions', DEFAULT_INSTRUCTIONS)
    boxes = []
    for box in document.get('boxes', []):
        boxes.append({key: copy.deepcopy(bool(box.get(key)) if key in ('exact', 'cut', 'new_scene', 'loop_to_start') else
                      box.get(key, '' if key in ('first', 'last', 'prompt') else None)) for key in BOX_FIELDS})
    return dict(version=1, instructions=instructions, context=int(context), prompt=document.get('prompt', ''),
                bible=copy.deepcopy(document.get('bible')), reference_descriptions=copy.deepcopy(document.get('reference_descriptions', {})),
                reference_replacements=copy.deepcopy(document.get('reference_replacements', {})),
                disabled_refs=copy.deepcopy(document.get('disabled_refs', [])), pictures=copy.deepcopy(document.get('pictures', [])),
                refmods=copy.deepcopy(document.get('refmods', [])),
                approved_references=sorted([dict(key=asset.get('key', ''), slot=asset.get('slot', ''),
                    included=asset.get('included') is not False, candidate_id=asset['approved'].get('candidate_id', ''),
                    revision=asset['approved'].get('revision', 0))
                    for asset in (document.get('reference_preparation') or {}).get('assets', []) if asset.get('approved')],
                    key=lambda asset: asset['key']),
                boxes=boxes, references=[dict(name=ref['name'], file=copy.deepcopy(ref.get('file')),
                                             description=ref.get('description', '')) for ref in references])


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


def _context(document, parsed, index, target, context, shots, style, frames):
    box = document['boxes'][index]
    frame = stills._target_frame(parsed, index, target, context)
    played, carried = rules.box_length(parsed, index, context)
    chosen = target.get('shot', 1)
    issues = []
    if target['kind'] == 'last':
        timed = [shot for shot in shots if shot['number'] in frames and frames[shot['number']] <= frame]
        chosen = timed[-1]['number'] if timed else shots[-1]['number']
        if len(shots) > 1 and any(shot['number'] not in frames for shot in shots):
            issues.append('Some source shot timing is missing, duplicated or beyond the actual box end; review the ending state.')
    selected = next((shot for shot in shots if shot['number'] == chosen), shots[0])
    later = [value for number, value in frames.items() if value > frames.get(chosen, 0)]
    shot = dict(number=selected['number'], text=_visual(selected['text']), start_frame=frames.get(chosen, 0),
                end_frame=min(later) if later else played - (0 if carried else 1))
    ids = [item['id'] for item in document['boxes']]
    bible = document.get('bible') or {'entities': []}
    labels = set(re.findall(r'<Subject [1-9]\d*>', shot['text']))
    definitions = {label: text for label, (_, _, text) in story_bible.subject_lines(box['prompt']).items() if label in labels}
    schedule = box.get('schedule') or {}
    selected_ids = set(schedule.get('entities') or ())
    selected_ids.update((box.get('cast') or {}).get(label) for label in labels)
    selected_ids.add(schedule.get('place'))
    selected_ids.update(entity['id'] for entity in bible.get('entities', []) if entity.get('name', '') and
                        re.search(r'\b' + re.escape(entity['name']) + r'\b', shot['text'], re.I))
    entities = [dict(id=entity['id'], kind=entity['kind'], name=entity['name'],
                     description=story_bible.wording(entity, ids, index), pictures=story_bible.pictures_at(entity, ids, index))
                for entity in bible.get('entities', []) if entity['id'] in selected_ids]
    visual = '\n'.join([document.get('prompt', ''), style, shot['text'], *definitions.values(),
                        *(entity['description'] for entity in entities)])
    refs = list(dict.fromkeys([slot for kind, slot in rules.mentions(visual) if kind == 'image'] +
                            [slot for entity in entities for slot in entity['pictures']]))
    is_disabled_last = target['kind'] == 'last' and (
        rules.continuing_follower(parsed, index) is not None or rules.is_loop_closing(parsed, index)
    )
    endpoint = box.get(target['kind'], '') if (
        (target['kind'] == 'last' and not is_disabled_last)
        or (target['kind'] == 'first' and rules.is_fresh(parsed, index))
    ) else ''
    if endpoint and endpoint not in refs:
        refs.append(endpoint)
    refs = [slot for slot in refs if not rules.reference_disabled(slot, parsed.disabled_refs)]
    duration_seconds = round(played / FPS, 1)
    result = dict(box=box['id'], target=dict(target), frame=frame, generated_ms=round((frame + max(0, carried - 1)) * 1000 / FPS),
                  end_ms=round((played + carried) * 1000 / FPS), delivered_ms=round(played * 1000 / FPS),
                  duration_seconds=duration_seconds,
                  shot=shot, subject_definitions=definitions, entities=entities, references=refs,
                  shared_visual_context=_visual(document.get('prompt', '')), style=_visual(style),
                  endpoint_reference=endpoint if endpoint in refs else '',
                  schedule=dict(entities=[item['id'] for item in entities if item['kind'] != 'place'], place=schedule.get('place')),
                  issues=issues)
    beat = str(box.get('beat') or '').strip()
    if beat:
        result['beat'] = beat
    if target['kind'] == 'last':
        after = rules.following_index(parsed, index)
        if after is None:
            result['next_boundary'] = 'loop' if rules.is_loop_closing(parsed, index) else 'end'
        elif not rules.is_fresh(parsed, after):
            result['next_boundary'] = 'continue'
        elif parsed.boxes[after].new_scene:
            result['next_boundary'] = 'new_scene'
        else:
            result['next_boundary'] = 'cut'
        ending_summary = str(box.get('ending_summary') or '').strip()
        if ending_summary:
            result['ending_summary'] = ending_summary
        from . import still_continuity
        end_state = still_continuity.extract_closing_end_state(
            box['prompt'], shot_number=chosen, prompt_spec=box.get('prompt_spec')
        )
        if end_state:
            result['end_state'] = end_state
    return result


def plan(document, instructions=DEFAULT_INSTRUCTIONS, context=39, references=()):
    """Pure selected-shot tasks; continuous boundaries belong to the next clip's First target."""
    parsed = rules.parse(json.dumps(document))
    if not parsed.boxes or any(not box.prompt.strip() for box in parsed.boxes):
        raise ValueError('Write a prompt for every Timeline box before preparing still prompts.')
    meta = []
    for index, box in enumerate(parsed.boxes):
        played, carried = rules.box_length(parsed, index, context)
        last = played - (0 if carried else 1)
        box_prompt = (
            rules.prompt_spec.compile_prompt_spec(box.prompt_spec, carry_ms=round(carried * 1000 / rules.FPS))
            if box.prompt_spec is not None and carried else box.prompt
        )
        shots, style = _shots(box_prompt)
        frames = rules._shot_frames(box_prompt, carried, last)
        meta.append((played, carried, last, shots, style, frames))
    records = []
    for index, box in enumerate(parsed.boxes):
        played, carried, last, shots, style, frames = meta[index]
        continuing_after = rules.continuing_follower(parsed, index)
        looping_last = rules.is_loop_closing(parsed, index)
        targets = [dict(kind='first'), *[dict(kind='shot', shot=shot['number']) for shot in shots
                   if shot['number'] != 1 and shot['number'] in frames],
                   *([dict(kind='last')] if last and continuing_after is None and not looping_last else [])]
        for target in targets:
            member = dict(box=box.id, target=target)
            item = _context(document, parsed, index, target, context, shots, style, frames)
            if target['kind'] == 'first' and not rules.is_fresh(parsed, index):
                prev_idx = rules.previous_index(parsed, index, adjacent=True)
                if prev_idx is not None:
                    _, _, prev_last, prev_shots, prev_style, prev_frames = meta[prev_idx]
                    if prev_last:
                        prev_ctx = _context(document, parsed, prev_idx, dict(kind='last'), context, prev_shots, prev_style, prev_frames)
                        item['predecessor_ending'] = {
                            'box': prev_ctx['box'],
                            'duration_seconds': prev_ctx['duration_seconds'],
                            'shot': prev_ctx['shot'],
                            **({'ending_summary': prev_ctx['ending_summary']} if prev_ctx.get('ending_summary') else {}),
                            **({'end_state': prev_ctx['end_state']} if prev_ctx.get('end_state') else {}),
                            **({'beat': prev_ctx['beat']} if prev_ctx.get('beat') else {}),
                        }
                        item['references'] = list(dict.fromkeys([*item['references'], *prev_ctx['references']]))
                        if prev_ctx['issues']:
                            item['issues'] = list(dict.fromkeys([*item['issues'], *prev_ctx['issues']]))
            records.append(dict(id=_identifier(member), members=[member], contexts=[item]))
    return dict(source=projection(document, instructions, context, references), prompts=records)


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


def parse(reply, prepared):
    data = _extract_json_object(reply)
    if 'prompts' not in data or not isinstance(data['prompts'], list):
        raise ValueError('The model must return a JSON object with a prompts list.')
    cleaned_rows = []
    for raw_item in data['prompts']:
        if not isinstance(raw_item, dict):
            raise ValueError('Each still prompt must be an object.')
        cleaned_rows.append({
            'id': raw_item.get('id'),
            'members': raw_item.get('members'),
            'prompt': raw_item.get('prompt'),
            'components': raw_item.get('components'),
            'issues': raw_item.get('issues', []),
        })
    records = _records(cleaned_rows, generated=True)
    expected = {item['id']: item for item in prepared['prompts']}
    if set(item['id'] for item in records) != set(expected):
        raise ValueError('The model changed the requested still prompt IDs.')
    for item in records:
        original = expected[item['id']]
        if item['members'] != original['members']:
            raise ValueError('The model changed the requested still prompt members.')
        allowed = {slot for context in original['contexts'] for slot in context['references']}
        found = rules.mentions('\n'.join([item['prompt'], *item['components'].values()]))
        if any(kind != 'image' or slot not in allowed for kind, slot in found):
            raise ValueError('The model invented a reference outside this still target context.')
        item['issues'] = list(dict.fromkeys([*item['issues'], *(issue for context in original['contexts'] for issue in context['issues'])]))
    ordered = {item['id']: item for item in records}
    return dict(version=1, instructions=prepared['source']['instructions'], source=copy.deepcopy(prepared['source']),
                prompts=[ordered[key] for key in expected])


def response_format(prepared):
    text = {'type': 'string'}
    target = {'anyOf': [_schema_obj({'kind': {'type': 'string', 'enum': ['first', 'last']}}),
                        _schema_obj({'kind': {'type': 'string', 'enum': ['shot']}, 'shot': {'type': 'integer', 'minimum': 2}})]}
    row = _schema_obj(dict(id={'type': 'string', 'enum': [item['id'] for item in prepared['prompts']]},
        members={'type': 'array', 'items': _schema_obj(dict(box=text, target=target))}, prompt=text,
        components=_schema_obj({key: text for key in COMPONENTS}), issues={'type': 'array', 'items': text}))
    return _reply_format('h3_still_prompts', _schema_obj({'prompts': {'type': 'array', 'items': row}}))


def _coerce_context_frames(value, fallback=39) -> int:
    for candidate in (value, fallback, 39):
        if isinstance(candidate, bool):
            continue
        if isinstance(candidate, (int, float)):
            return int(candidate)
        if isinstance(candidate, str) and candidate.strip().isdigit():
            return int(candidate.strip())
    return 39


def read(body):
    snapshot = copy.deepcopy(body.get('prompt') if isinstance(body.get('prompt'), dict) else body.get('snapshot'))
    tl_inputs = {}
    timeline_id = str(body.get('timeline_id') or '').strip()
    if isinstance(snapshot, dict):
        timeline_id, tl_node = _find_timeline_node(snapshot, timeline_id or body.get('timeline'), body.get('story'))
        tl_inputs = tl_node.get('inputs') or {}
        raw_timeline = tl_inputs.get('timeline')
        if not isinstance(raw_timeline, str):
            raise ValueError('The Timeline input must be a JSON string.')
        document = json.loads(raw_timeline)
        context_frames = _coerce_context_frames(tl_inputs.get('context_frames'), body.get('context_frames', 39))
        image_model = body.get('image_model') or _detect_image_model(snapshot, timeline_id)
    elif body.get('timeline') is not None:
        raw_timeline = body['timeline']
        document = json.loads(raw_timeline) if isinstance(raw_timeline, str) else copy.deepcopy(raw_timeline)
        if not isinstance(document, dict):
            raise ValueError('The still prompt request timeline must be a JSON object.')
        context_frames = _coerce_context_frames(body.get('context_frames'), 39)
        image_model = str(body.get('image_model') or '')
    else:
        raise ValueError('The still prompt request has no workflow snapshot or timeline.')

    instructions = body.get('instructions', (document.get('still_prompt_preparation') or {}).get('instructions', DEFAULT_INSTRUCTIONS))
    if not isinstance(instructions, str) or not instructions.strip():
        raise ValueError('Still prompt conversion instructions must be nonempty text.')
    source = body.get('source')
    source_references = source.get('references', []) if isinstance(source, dict) else []
    if not isinstance(source_references, list) or any(not isinstance(ref, dict) or set(ref) != {'name', 'file', 'description'}
            or not isinstance(ref['name'], str) or not isinstance(ref['description'], str)
            or ref['file'] is not None and not isinstance(ref['file'], dict) for ref in source_references):
        raise ValueError('Still prompt source references are invalid.')

    parsed = rules.parse(json.dumps(document))
    reference_replacements.refmods(parsed)
    refs = _collect_references(snapshot, tl_inputs, parsed)
    prepared = plan(document, instructions, context_frames, source_references)
    if source is not None and source != prepared['source']:
        raise ValueError('The Timeline or conversion instructions changed before still prompt preparation. Try again.')

    ctx = StillBackendContext(
        timeline_id=timeline_id,
        timeline=parsed,
        document=document,
        context_frames=context_frames,
        image_model=image_model,
        references=refs,
        descriptions={},
        reference_descriptions=dict(parsed.reference_descriptions),
        snapshot=snapshot,
        settings=body.get('settings') if isinstance(body.get('settings'), dict) else None,
        story_id=str(body.get('story') or ''),
    )
    return ctx, prepared


def _descriptions(ctx, wanted):
    descriptions = dict(getattr(ctx, 'descriptions', None) or {})
    parsed = getattr(ctx, 'timeline', None)
    replacements = reference_replacements.effective(parsed) if parsed is not None else {}
    ref_descs = getattr(ctx, 'reference_descriptions', None) or {}
    for ref in getattr(ctx, 'references', None) or ():
        if ref.name not in wanted or descriptions.get(ref.name):
            continue
        original = reference_replacements.origin(ref.name, replacements).get('source', ref.name)
        try:
            stamp = _ref_source_stamp(parsed, dataclasses.replace(ref, name=original)) if parsed is not None else (
                image_descriptions.checksum(ref.path) if getattr(ref, 'path', None) else ''
            )
        except OSError:
            continue
        if not stamp:
            continue
        shared = image_descriptions.lookup(stamp)
        # A shared manual Clear is authoritative even when the Timeline retains older saved text.
        if shared is not None:
            descriptions[ref.name] = shared['text']
            continue
        for name in dict.fromkeys([ref.name, original]):
            saved = ref_descs.get(name)
            if not saved:
                continue
            source = saved.get('source', '')
            matches = source == stamp
            if not matches and source.startswith('['):
                try:
                    scene = json.loads(source)
                    matches = isinstance(scene, list) and len(scene) == 4 and scene[0] == 'idea-scene-v1' and scene[-1] == stamp
                except ValueError:
                    pass
            if matches:
                descriptions[ref.name] = saved['text']
                break
    return descriptions


def _ctx_get(obj, key, default=None):
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


async def convert(job, backend_ctx=None):
    """Project `job.still_plan` into editable still prompts via `story_backend.generate_text`."""
    prepared = job.still_plan
    job.report('Preparing still prompts...')
    contexts = copy.deepcopy(prepared['prompts'])
    wanted = {slot for record in contexts for context in record['contexts'] for slot in context['references']}
    ctx = getattr(job, 'ctx', None)
    described = await asyncio.to_thread(_descriptions, ctx, wanted) if ctx is not None else {}
    ctx_refs = getattr(ctx, 'references', None) or ()
    references = [dict(name=ref.name, description=described.get(ref.name, ''))
                  for ref in ctx_refs if ref.name in wanted]
    pictures = [
        dict(label=getattr(ref, 'label', f'@{ref.name}'), path=ref.path,
             **({'file': ref.file} if getattr(ref, 'file', None) else {}))
        for ref in ctx_refs if ref.name in wanted and getattr(ref, 'path', None)
    ]
    system = DEFAULT_INSTRUCTIONS
    image_model = _ctx_get(ctx, 'image_model', '') or _ctx_get(backend_ctx, 'image_model', '')
    model_instructions = image_model_instructions(image_model)
    if model_instructions:
        system += '\n\n' + model_instructions
    user_content = json.dumps(
        dict(instructions=prepared['source']['instructions'], references=references, targets=contexts),
        ensure_ascii=False,
    )
    fmt = response_format(prepared)

    if backend_ctx is not None and callable(getattr(backend_ctx, 'ask', None)):
        messages = [
            dict(role='system', content=system),
            dict(role='user', content=user_content, pictures=pictures),
        ]
        reply = await backend_ctx.ask(messages, fmt)
    else:
        snapshot = _ctx_get(backend_ctx, 'snapshot') if _ctx_get(backend_ctx, 'snapshot') is not None else _ctx_get(ctx, 'snapshot')
        timeline_id = _ctx_get(backend_ctx, 'timeline_id') or _ctx_get(ctx, 'timeline_id')
        settings = _ctx_get(backend_ctx, 'settings') if _ctx_get(backend_ctx, 'settings') is not None else _ctx_get(ctx, 'settings')
        comfy = _ctx_get(backend_ctx, 'comfy') or getattr(job, 'comfy', None)
        reply = await story_backend.generate_text(
            system,
            user_content,
            pictures,
            snapshot=snapshot,
            timeline_id=timeline_id,
            settings=settings,
            comfy=comfy,
            job=job,
            response_format=fmt,
            min_max_length=max(2048, len(contexts) * 350),
        )
    return parse(reply, prepared)
