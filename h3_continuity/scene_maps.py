"""Scene maps on Studio clips: a top-down plan per clip with an opening and an end layout.

Re-exports pure schema/validation/resolution helpers from ``scene_maps_schema.py``
and binds timeline ``box_slots`` / ``assemble_prompt`` for high-level callers.
"""

from . import scene_maps_schema as _schema
from .scene_maps_schema import (  # noqa: F401
    CAMERA_LOOK,
    DESCRIPTIONS,
    FEATURE,
    HEADER,
    LEGEND_POSITIONS,
    SHOT_ONE,
    _base,
    _close,
    _color,
    _draw,
    _error,
    _full,
    _layout,
    _map,
    _number,
    _phase,
    _place,
    _point,
    _quiet,
    _sections,
    _taken,
    _text,
    _without,
    check,
    digest,
    ensure,
    insert,
    names,
    resolve,
    source,
    validate,
)


def base_slots(timeline, index, context=39):
    """box_slots for box `index` as if its map were off."""
    from . import timeline as rules
    return rules.box_slots(_without(timeline, index), index, context)


def _gate(timeline, index, resolved, *, probe=None):
    from . import timeline as rules
    return _schema._gate(timeline, index, resolved, probe=probe, box_slots_fn=rules.box_slots)


def video_parts(timeline, index):
    from . import timeline as rules
    return _schema.video_parts(
        timeline, index, box_slots_fn=rules.box_slots, assemble_prompt_fn=rules.assemble_prompt
    )


def attach(timeline):
    from . import timeline as rules
    return _schema.attach(timeline, box_slots_fn=rules.box_slots)


def still_layout(timeline, index, target):
    """The layout a still of box `index` follows: the end for its last frame, otherwise the opening. None when the map
    is off or has no picture."""
    resolved = resolve(timeline, index)
    if resolved is None or not resolved['picture'] or not resolved['width'] or not resolved['height']:
        return None
    return resolved['end'] if (target or {}).get('kind') == 'last' else resolved['opening']


def still_line(name, layout):
    """What a still prompt says about the map when it is the reference called `name`."""
    from . import scene_map
    text = (f'{name} is a storyboard reference: a top-down plan of this place defining the camera viewpoint and where '
            'each subject stands; nothing from the plan is drawn.')
    description = scene_map.describe(scene_map.normalize(layout), layout['width'], layout['height'])
    return text + ' ' + description if description else text


def still_picture(timeline, index, layout):
    """PNG bytes of box `index`'s map picture at 1 MP with `layout` drawn on it."""
    import io
    buffer = io.BytesIO()
    _draw(_base(resolve(timeline, index)['picture'], index + 1), layout).save(buffer, format='PNG')
    return buffer.getvalue()


def preview(text, box_id):
    """What the Studio panel shows for a clip's map: {"video": {"mode", "parts", "reason"}, "stills": {...}}."""
    from . import timeline as rules
    parsed = rules.parse(text)
    index = next((number for number, box in enumerate(parsed.boxes) if box.id == box_id), None)
    if index is None:
        raise _error(f'there is no clip {box_id!r}')
    parts = video_parts(parsed, index)
    try:
        mode = rules.box_slots(parsed, index).mode
    except ValueError:
        mode = ''
    layouts = {kind: still_layout(parsed, index, {'kind': kind}) for kind in ('first', 'last')}
    stills = {kind: still_line('The map', layout) for kind, layout in layouts.items() if layout is not None}
    return {'video': {'mode': mode, 'parts': parts, 'reason': parts['reason'] if parts else ''}, 'stills': stills}
