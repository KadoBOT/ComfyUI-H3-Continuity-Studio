"""Immutable local PNG imports for accepted frame guides."""

import copy
import dataclasses
import hashlib
import json
import re
import uuid
import io
import os
import stat as stat_mod
from pathlib import Path
from collections import OrderedDict
from threading import Lock

import av
import folder_paths
import torch
from PIL import Image, ImageOps, UnidentifiedImageError

from . import timeline as rules
from . import image_recipe, scene_map, still_scene
from .image_recipe import _link, _scalar, _ancestry
from . import nodes as continuity, store, takes, visual_memory, media, reference_replacements, refmods, timeline_prepare, story_bible, image_descriptions, layers, studio_pictures

REFERENCE_PORT = re.compile(r"ref_(images|videos|video_audios|audios)\.ref_(image|video|video_audio|audio)_(\d+)")


def _root():
    output = os.path.realpath(folder_paths.get_output_directory())
    root = os.path.realpath(os.path.join(output, "h3_previews"))
    if not folder_paths.is_within_directory(output, root):
        raise ValueError("H3 Timeline: saved images must stay inside output/h3_previews")
    return root


def file_path(file):
    relative = rules.preview_file(file)
    root = _root()
    path = os.path.realpath(os.path.join(root, file["filename"]))
    if not folder_paths.is_within_directory(root, path):
        raise ValueError("H3 Timeline: saved images must stay inside output/h3_previews")
    if not os.path.isfile(path):
        raise ValueError(f"H3 Timeline: the saved image {relative} is missing; restore the file or remove it in the "
                         "Timeline editor")
    return path


# Keep only descriptors, never uploaded bytes or decoded images.
_imports = OrderedDict()
_imports_lock = Lock()


def import_image(data: bytes) -> dict:
    root = _root()
    key = (root, hashlib.sha256(data).hexdigest())
    with _imports_lock:
        file = _imports.get(key)
        if file is not None:
            try:
                path = file_path(file)
            except ValueError:
                if os.path.lexists(os.path.join(root, file['filename'])):
                    raise
                del _imports[key]
            else:
                digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
                if file['filename'] != 'import_' + digest + '.png':
                    raise ValueError('H3 Timeline: the imported PNG has changed; restore its immutable file')
                _imports.move_to_end(key)
                return dict(file)
        file = _import_image(data)
        _imports[key] = dict(file)
        if len(_imports) > 32:
            _imports.popitem(last=False)
        return file


def _import_image(data: bytes) -> dict:
    try:
        with Image.open(io.BytesIO(data)) as source:
            image = ImageOps.exif_transpose(source)
            image = image.convert("RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB")
            image.info.clear()
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as error:
        raise ValueError(f"H3 Timeline: could not read the imported image: {error}") from None
    png = buffer.getvalue()
    file = {"filename": "import_" + hashlib.sha256(png).hexdigest() + ".png", "subfolder": "h3_previews",
            "type": "output"}
    root = _root()
    os.makedirs(root, exist_ok=True)
    path = os.path.join(root, file["filename"])
    try:
        with open(path, "xb") as output:
            output.write(png)
    except FileExistsError:
        if Path(file_path(file)).read_bytes() != png:
            raise ValueError("H3 Timeline: the imported PNG has changed; restore its immutable file")
    return file


_mask_imports = OrderedDict()
_mask_imports_lock = Lock()


def import_mask(data: bytes) -> dict:
    """Import an uploaded spatial mask as an immutable 8-bit grayscale PNG in output/h3_previews."""
    root = _root()
    key = (root, hashlib.sha256(data).hexdigest())
    with _mask_imports_lock:
        file = _mask_imports.get(key)
        if file is not None:
            try:
                path = file_path(file)
            except ValueError:
                if os.path.lexists(os.path.join(root, file["filename"])):
                    raise
                del _mask_imports[key]
            else:
                digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
                if file["filename"] != "mask_" + digest + ".png":
                    raise ValueError("H3 Timeline: the imported mask PNG has changed; restore its immutable file")
                _mask_imports.move_to_end(key)
                return dict(file)
        file = _import_mask(data)
        _mask_imports[key] = dict(file)
        if len(_mask_imports) > 32:
            _mask_imports.popitem(last=False)
        return file


def _import_mask(data: bytes) -> dict:
    try:
        with Image.open(io.BytesIO(data)) as source:
            image = ImageOps.exif_transpose(source)
            if "A" in image.getbands() or "transparency" in image.info:
                rgba = image.convert("RGBA")
                bg = Image.new("RGBA", rgba.size, (0, 0, 0, 255))
                image = Image.alpha_composite(bg, rgba).convert("L")
            else:
                image = image.convert("L")
            image.info.clear()
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as error:
        raise ValueError(f"H3 Timeline: could not read the spatial mask image: {error}") from None
    png = buffer.getvalue()
    file = {
        "filename": "mask_" + hashlib.sha256(png).hexdigest() + ".png",
        "subfolder": "h3_previews",
        "type": "output",
    }
    root = _root()
    os.makedirs(root, exist_ok=True)
    path = os.path.join(root, file["filename"])
    try:
        with open(path, "xb") as output:
            output.write(png)
    except FileExistsError:
        if Path(file_path(file)).read_bytes() != png:
            raise ValueError("H3 Timeline: the imported mask PNG has changed; restore its immutable file")
    return file


def _contained(root, *parts):
    root = os.path.realpath(root)
    path = os.path.realpath(os.path.join(root, *parts))
    if not folder_paths.is_within_directory(root, path):
        raise ValueError('H3 still source must stay inside its sequence folder')
    return path


def _is_reparse_or_link(st):
    return stat_mod.S_ISLNK(st.st_mode) or getattr(st, 'st_reparse_tag', 0) != 0


def _verified_child_dir(real_parent, name):
    if not isinstance(name, str) or not name or '/' in name or '\\' in name or name in ('.', '..'):
        return _contained(real_parent, name)
    candidate = os.path.join(real_parent, name)
    try:
        st = os.lstat(candidate)
    except OSError:
        return _contained(real_parent, name)
    if _is_reparse_or_link(st) or not stat_mod.S_ISDIR(st.st_mode):
        return _contained(real_parent, name)
    return candidate


def _safe_take_dirs(real_folder, saved):
    if not saved:
        takes_path = os.path.join(real_folder, 'takes')
        try:
            st = os.lstat(takes_path)
        except OSError:
            st = None
        if st is not None and _is_reparse_or_link(st):
            _contained(real_folder, 'takes')
        return {}
    real_takes = _verified_child_dir(real_folder, 'takes')
    safe_dirs = {}
    try:
        with os.scandir(real_takes) as it:
            for de in it:
                try:
                    st = de.stat(follow_symlinks=False)
                except OSError:
                    continue
                if not _is_reparse_or_link(st) and stat_mod.S_ISDIR(st.st_mode):
                    safe_dirs[de.name] = de.path
    except OSError:
        pass
    return safe_dirs


def _stamp_verified(real_dir, entry, pixels=False):
    """Single-lstat stamp inside an already-verified canonical directory, with realpath fallback on links/reparse."""
    name = (entry.get('video') or {}).get('file') if pixels else str(entry.get('stem', '')) + '.safetensors'
    if (not isinstance(name, str) or not name or os.path.basename(name) != name
            or '/' in name or '\\' in name or name in ('.', '..')):
        raise ValueError('H3 still source has an invalid saved filename')
    candidate = os.path.join(real_dir, name)
    try:
        st = os.lstat(candidate)
    except OSError:
        raise ValueError('H3 still source file is missing') from None
    if _is_reparse_or_link(st):
        real_path = _contained(real_dir, name)
        try:
            st = os.stat(real_path)
        except OSError:
            raise ValueError('H3 still source file is missing') from None
    if not stat_mod.S_ISREG(st.st_mode):
        raise ValueError('H3 still source file is missing')
    return [st.st_mtime_ns, st.st_size]


def _sequence(body):
    if not isinstance(body, dict):
        raise ValueError('H3 still request must be a JSON object')
    parsed = rules.parse(body.get('timeline') or '{}')
    root = os.path.realpath(continuity.sequences_root())
    name = store.validate_name(body.get('name') or '')
    folder = _contained(root, name)
    return parsed, folder, name


def _file(folder, entry, pixels=False):
    name = (entry.get('video') or {}).get('file') if pixels else str(entry.get('stem', '')) + '.safetensors'
    if not isinstance(name, str) or not name or os.path.basename(name) != name or '/' in name or '\\' in name:
        raise ValueError('H3 still source has an invalid saved filename')
    path = _contained(folder, name)
    if not os.path.isfile(path):
        raise ValueError('H3 still source file is missing')
    return path


def _last_frame_path(folder, entry):
    stem = entry.get('stem')
    if not isinstance(stem, str) or not stem or os.path.basename(stem) != stem or '/' in stem or '\\' in stem:
        return None
    path = _contained(folder, stem + '_last.png')
    return path if os.path.isfile(path) else None


def _last_frame_stamp(folder, entry):
    path = _last_frame_path(folder, entry)
    if path is None:
        raise ValueError('H3 still source last frame file is missing')
    stat = os.stat(path)
    return [stat.st_mtime_ns, stat.st_size]


def _pixel_source_path(folder, entry, pin):
    if (
        isinstance(pin, dict)
        and not pin.get('patch_mode')
        and not pin.get('patches')
        and type(pin.get('moment')) is int
        and pin.get('moment') == max(0, store.played_frames(entry) - 1)
    ):
        last_png = _last_frame_path(folder, entry)
        if last_png is not None:
            return last_png, True
    return _file(folder, entry, True), False


def _stamp(folder, entry, pixels=False):
    path = _file(folder, entry, pixels)
    if not pixels:
        return store.latent_stamp(folder, entry)
    stat = os.stat(path)
    return [stat.st_mtime_ns, stat.st_size]


def _entries(folder, *, manifest=None, saved=None, sections=('segments',)):
    real_folder = os.path.realpath(folder)
    manifest_path = os.path.join(real_folder, store.MANIFEST)
    try:
        st = os.lstat(manifest_path)
    except OSError:
        st = None
    if st is not None and _is_reparse_or_link(st):
        _contained(real_folder, store.MANIFEST)
    if manifest is None:
        manifest = store.load_manifest(real_folder)
    for section in sections:
        for entry in manifest.get(section, []) or ():
            if isinstance(entry, dict):
                yield real_folder, entry
    if saved is None:
        saved = takes.saved_takes(real_folder)
    safe_dirs = _safe_take_dirs(real_folder, saved)
    for item in saved:
        rel = item['folder']
        if isinstance(rel, str) and rel.startswith('takes/'):
            directory = safe_dirs.get(rel[6:])
            if directory is None:
                directory = _contained(real_folder, rel)
        else:
            directory = _contained(real_folder, rel)
        if item['entry']:
            yield directory, item['entry']


def _layer_entries(folder, *, manifest=None, saved=None):
    real_folder = os.path.realpath(folder)
    manifest_path = os.path.join(real_folder, store.MANIFEST)
    try:
        st = os.lstat(manifest_path)
    except OSError:
        st = None
    if st is not None and _is_reparse_or_link(st):
        _contained(real_folder, store.MANIFEST)
    if manifest is None:
        manifest = store.load_manifest(real_folder)
    for entry in manifest.get('layers', []):
        if isinstance(entry, dict) and entry.get('layer'):
            yield real_folder, entry
    if saved is None:
        saved = takes.saved_takes(real_folder)
    safe_dirs = _safe_take_dirs(real_folder, saved)
    for item in saved:
        rel = item['folder']
        if isinstance(rel, str) and rel.startswith('takes/'):
            directory = safe_dirs.get(rel[6:])
            if directory is None:
                directory = _contained(real_folder, rel)
        else:
            directory = _contained(real_folder, rel)
        if item['entry'] and item['entry'].get('layer'):
            yield directory, item['entry']


def _take(entry):
    logical = [entry.get('created'), (entry.get('timeline') or {}).get('box'),
               (entry.get('timeline') or {}).get('layout')]
    return hashlib.sha256(json.dumps(logical, sort_keys=True).encode()).hexdigest()


def sources(body):
    """Catalog current and archived logical take identities without decoding or loading tensors."""
    try:
        parsed, folder, name = _sequence(body)
        index = next((i for i, box in enumerate(parsed.boxes) if box.id == body.get('box')), None)
        if index is None:
            raise ValueError('H3 still target box is missing')
        target = body.get('target') or {'kind': 'first'}
        context = int((body.get('settings') or {}).get('context_frames') or 39)
        frame = _target_frame(parsed, index, target, context)
        preferred = [body['box']]
        if index and not rules.is_fresh(parsed, index):
            preferred.insert(0 if target.get('kind') == 'first' else 1, parsed.boxes[rules.previous_index(parsed,index)].id)
        manifest = store.load_manifest(folder)
        saved = takes.saved_takes(folder)
        box_index_by_id = {item.id: i for i, item in enumerate(parsed.boxes)}
        from . import still_continuity, stacks
        choices = []
        for directory, entry in _entries(folder, manifest=manifest, saved=saved):
            box = (entry.get('timeline') or {}).get('box')
            if box not in box_index_by_id:
                continue
            entry_box_idx = box_index_by_id[box]
            entry_played = max(1, store.played_frames(entry))
            entry_speed, entry_reverse, _ = still_continuity._clip_retiming(parsed, entry_box_idx)
            if box == body['box']:
                moment = min(max(0, frame - int(bool(entry.get('context_frames')))), entry_played - 1)
            else:
                trim_in, trim_end = still_continuity._trim_window(parsed, entry_box_idx, entry_played)
                moment = rules.map_retimed_playback_frame(
                    0, trim_in, trim_end, entry_speed, entry_reverse, delivered=1, closing=True
                )
            covering, patch_records, single_eligible = still_continuity._resolve_frame_patches(
                folder, parsed, manifest, entry_box_idx, entry, moment
            )
            patch_mode = None
            patch_id = None
            if covering:
                stamp = None
                pixel_stamp = None
                if single_eligible is not None:
                    p, p_dir, p_entry = single_eligible
                    try:
                        pixel_stamp = _stamp_verified(p_dir, p_entry, True)
                        patch_mode = 'patch'
                        patch_id = p.get('id')
                    except ValueError:
                        pixel_stamp = None
                if patch_mode is None:
                    try:
                        pixel_stamp = _stamp_verified(directory, entry, True)
                        patch_mode = 'stack'
                    except ValueError:
                        continue
            else:
                try:
                    stamp, pixel_stamp = _stamp_verified(directory, entry), None
                except ValueError:
                    try:
                        stamp, pixel_stamp = None, _stamp_verified(directory, entry, True)
                    except ValueError:
                        continue
            pin = dict(sequence=name, box=box, take=_take(entry), created=entry.get('created'),
                       layout=(entry.get('timeline') or {}).get('layout'), latent_stamp=stamp, moment=moment,
                       speed=entry_speed, reverse=entry_reverse)
            if pixel_stamp is not None:
                pin['pixel_stamp'] = pixel_stamp
            if patch_mode is not None:
                pin['patch_mode'] = patch_mode
                pin['patches'] = patch_records
                if patch_id is not None:
                    pin['patch_id'] = patch_id
            choices.append(pin)
        suggested = next((pin for box in preferred for pin in choices if pin['box'] == box), None)
        plan = still_continuity.resolve(
            parsed, index, target, manifest=manifest, folder=folder,
            continuity=body.get('continuity') or 'auto',
            box_previews=parsed.boxes[index].previews,
            explicit_source=body.get('source'),
            context_frames=context,
            saved_takes=saved,
        )
        workflow = body.get('workflow') or body.get('prompt')
        if hasattr(image_descriptions, 'has_continuity_vision'):
            vl_available = bool(image_descriptions.has_continuity_vision(workflow))
        else:
            vl_available = bool(workflow and hasattr(image_descriptions, 'has_vision_provider')
                                and image_descriptions.has_vision_provider(workflow))
        after_continuous = (
            rules.continuing_follower(parsed, index)
            if isinstance(target, dict) and target.get('kind') == 'last'
            else None
        )
        loop_closing = (
            rules.is_loop_closing(parsed, index)
            if isinstance(target, dict) and target.get('kind') == 'last'
            else False
        )
        first_idx = rules.first_clip_index(parsed) if loop_closing else None
        delegated_to = None
        if after_continuous is not None:
            delegated_to = {'box': parsed.boxes[after_continuous].id, 'clip': after_continuous + 1, 'target': {'kind': 'first'}}
        elif loop_closing and first_idx is not None:
            delegated_to = {'box': parsed.boxes[first_idx].id, 'clip': first_idx + 1, 'target': {'kind': 'first'}}
        return {'ok': True, 'choices': choices, 'suggested': suggested,
                'source_prompt': None,
                'guide_source': _previous_guide(parsed, index, frame, context),
                'disabled_by_continuous_next': after_continuous is not None,
                'disabled_by_loop_to_start': loop_closing,
                'delegated_to': delegated_to,
                'continuity': still_continuity.api_summary(plan, vl_available=vl_available)}
    except (ValueError, OSError, TypeError, KeyError) as error:
        return {'ok': False, 'error': str(error), 'choices': []}


def resolve_pin(body, pin):
    """Follow immutable identity across archival; never follow whichever take is current now."""
    parsed, folder, name = _sequence(body)
    if not isinstance(pin, dict):
        raise ValueError('H3 still source Pin must be a JSON object')
    label = f"H3 still source {pin.get('box')!r}"
    box_idx = next((i for i, box in enumerate(parsed.boxes) if box.id == pin.get('box')), None)
    if pin.get('sequence') != name or box_idx is None:
        raise ValueError(label + ' belongs to another sequence or missing box')
    from . import still_continuity
    if not still_continuity._pin_retiming_matches(parsed, box_idx, pin):
        raise ValueError(label + ' changed after selection')
    video_id = pin.get('video_id') or pin.get('layer')
    is_layer = bool(video_id) and video_id != pin.get('box')
    if is_layer:
        matched = [(directory, entry) for directory, entry in _layer_entries(folder)
                   if entry.get('layer') == video_id
                   and entry.get('created') == pin.get('created')
                   and (entry.get('timeline') or {}).get('layout') == pin.get('layout')
                   and _take(entry) == pin.get('take')]
    else:
        pinned_source = (
            parsed.source_take[box_idx]
            if box_idx < len(getattr(parsed, 'source_take', ()))
            else None
        )
        allow_pinned_take = bool(pinned_source) and pin.get('created') == pinned_source
        sections = ('segments', 'patches', 'layers') if allow_pinned_take else ('segments',)
        matched = [(directory, entry) for directory, entry in _entries(folder, sections=sections)
                   if (allow_pinned_take or ((entry.get('timeline') or {}).get('box') or entry.get('box')) == pin.get('box'))
                   and entry.get('created') == pin.get('created')
                   and (entry.get('timeline') or {}).get('layout') == pin.get('layout')
                   and _take(entry) == pin.get('take')]
    if len(matched) != 1:
        raise ValueError(label + (' is ambiguous' if matched else ' is missing or changed'))
    directory, entry = matched[0]
    moment = pin.get('moment')
    if type(moment) is not int or not 0 <= moment < store.played_frames(entry):
        raise ValueError(label + ' has an invalid delivered moment')

    patch_mode = pin.get('patch_mode')
    pin_patches = pin.get('patches')
    if not is_layer:
        from . import stacks
        box_patches = stacks._box_patches(parsed, box_idx)
        if box_patches or pin_patches or patch_mode:
            manifest = store.load_manifest(folder)
            active_patches = stacks._active_patches(folder, parsed, manifest, box_idx, entry)
            covering = [
                (p, p_dir, p_entry)
                for (p, p_dir, p_entry) in active_patches
                if p.get('kind') in stacks.VISUAL_PATCH_KINDS
                and p['in_frame'] <= moment < p['out_frame']
            ]
            current_patch_records = [
                stacks.visual_patch_stamp_record(p, p_dir, p_entry)
                for (p, p_dir, p_entry) in covering
            ]
            if current_patch_records != (pin_patches or []):
                raise ValueError(label + ' changed after selection')
            if current_patch_records:
                if pin.get('latent_stamp') is not None or pin.get('pixel_stamp') is None:
                    raise ValueError(label + ' changed after selection')
                if patch_mode == 'patch':
                    if len(covering) != 1:
                        raise ValueError(label + ' changed after selection')
                    p, p_dir, p_entry = covering[0]
                    if (
                        p_entry is None
                        or (pin.get('patch_id') is not None and p.get('id') != pin.get('patch_id'))
                        or not stacks.patch_raw_latent_eligible(
                            p, moment, moment + 1, allowed_kinds=stacks.VISUAL_PATCH_KINDS
                        )
                    ):
                        raise ValueError(label + ' changed after selection')
                    try:
                        actual = _stamp(p_dir, p_entry, True)
                        if actual != pin.get('pixel_stamp'):
                            raise ValueError(label + ' changed after selection')
                    except ValueError as error:
                        raise ValueError(label + ': ' + str(error)) from None
                    p_origin = stacks._patch_origin_frame(
                        p_entry, base_context_frames=int(entry.get('context_frames') or 0)
                    )
                    video_frame = moment - p_origin
                    if not (0 <= video_frame < store.played_frames(p_entry)):
                        raise ValueError(label + ' changed after selection')
                    return {
                        'folder': p_dir,
                        'entry': p_entry,
                        'frame': video_frame,
                        'video_frame': video_frame,
                        'conditioning': 'pixels',
                        'patch_mode': 'patch',
                    }
                if patch_mode == 'stack':
                    try:
                        actual = _stamp(directory, entry, True)
                        if actual != pin.get('pixel_stamp'):
                            raise ValueError(label + ' changed after selection')
                    except ValueError as error:
                        raise ValueError(label + ': ' + str(error)) from None
                    from . import still_continuity
                    stack_frame = still_continuity.stack_playback_frame(parsed, box_idx, moment)
                    return {
                        'folder': directory,
                        'entry': entry,
                        'frame': stack_frame,
                        'video_frame': stack_frame,
                        'conditioning': 'pixels',
                        'patch_mode': 'stack',
                        'sequence_folder': folder,
                        'box_index': box_idx,
                        'parsed': parsed,
                        'manifest': manifest,
                    }
                raise ValueError(label + ' changed after selection')
            elif patch_mode is not None:
                raise ValueError(label + ' changed after selection')

    pixels = pin.get('latent_stamp') is None
    expected = pin.get('pixel_stamp') if pixels else pin.get('latent_stamp')
    try:
        if expected is None:
            raise ValueError(label + ' changed after selection')
        if not pixels:
            actual = _stamp(directory, entry, False)
        else:
            try:
                actual = _stamp(directory, entry, True)
            except ValueError:
                if moment == max(0, store.played_frames(entry) - 1):
                    actual = _last_frame_stamp(directory, entry)
                else:
                    raise
        if actual != expected:
            raise ValueError(label + ' changed after selection')
    except ValueError as error:
        raise ValueError(label + ': ' + str(error)) from None
    frame = visual_memory.window_frame(entry, moment) if 'frames' in entry else moment
    return {'folder': directory, 'entry': entry, 'frame': frame,
            'conditioning': 'pixels' if pixels else 'original_latent'}


def _active_clip_entry(folder, parsed, index):
    """Resolve `(entry_dir, entry)` for box `index`: pinned `source_take` (manifest or takes/) or native segment."""
    _contained(folder, store.MANIFEST)
    manifest = store.load_manifest(folder)
    source_take = parsed.source_take[index] if index < len(getattr(parsed, 'source_take', ())) else None
    if source_take:
        for section in ('segments', 'patches', 'layers'):
            for entry in manifest.get(section) or []:
                if isinstance(entry, dict) and entry.get('created') == source_take:
                    return folder, entry
        take_root = _contained(folder, 'takes')
        if os.path.isdir(take_root):
            for saved in takes.saved_takes(folder):
                entry = saved.get('entry') if isinstance(saved, dict) else None
                if isinstance(entry, dict) and entry.get('created') == source_take:
                    directory = _contained(folder, saved['folder'])
                    return directory, entry
        raise ValueError(f'H3 clip take {source_take!r} is missing')
    clip_id = parsed.boxes[index].id
    segments = manifest.get('segments') or []
    matches = [e for e in segments if isinstance(e, dict) and store.box_of(e) == clip_id]
    if matches:
        return folder, max(matches, key=lambda e: str(e.get('created') or ''))
    fallback = next(
        (e for e in segments if isinstance(e, dict) and e.get('index') == index + 1 and store.box_of(e) in (None, clip_id)),
        None,
    )
    if fallback is not None:
        return folder, fallback
    raise ValueError(f'H3 clip {clip_id!r} has no rendered take yet')


def extract_clip_frame(body: dict) -> dict:
    """Extract clip-local 24fps frame `k` from a clip's active take via PyAV and import it into output/h3_previews."""
    try:
        parsed, folder, _ = _sequence(body)
        index = next((i for i, box in enumerate(parsed.boxes) if box.id == body.get('box')), None)
        if index is None:
            raise ValueError('H3 still target box is missing')
        frame = body.get('frame')
        if type(frame) is not int:
            raise ValueError('H3 patch frame must be an integer')
        played = rules.played_frames(parsed, index)
        if not 0 <= frame < played:
            raise ValueError(f'H3 patch frame {frame} is outside [0, {played})')
        with continuity.sequence_read_lock(folder):
            directory, entry = _active_clip_entry(folder, parsed, index)
            path = _file(directory, entry, pixels=True)
            fps = (entry.get('video') or {}).get('fps')
            video_frame = media.window_at_fps(frame, 1, fps)[0]
            rgb = media.read_frames(path, [video_frame])[video_frame]
        height, width = int(rgb.shape[0]), int(rgb.shape[1])
        buffer = io.BytesIO()
        Image.fromarray(rgb, mode='RGB').save(buffer, format='PNG')
        file = import_image(buffer.getvalue())
        return {'ok': True, 'file': file, 'frame': frame, 'width': width, 'height': height}
    except (ValueError, OSError, TypeError, KeyError, AttributeError, IndexError, av.error.FFmpegError) as error:
        return {'ok': False, 'error': str(error)}


def _target_frame(parsed, index, target, context):
    if isinstance(target, dict) and target.get('kind') == 'patch_frame':
        raw_frame = target.get('frame')
        if type(raw_frame) is not int:
            raise ValueError('H3 still patch_frame target needs an integer frame')
        played = rules.played_frames(parsed, index)
        if not 0 <= raw_frame < played:
            raise ValueError(f'H3 still patch_frame target frame {raw_frame} is outside [0, {played})')
        return raw_frame
    probe = rules.with_box(parsed, index, dataclasses.replace(parsed.boxes[index], previews=[{'target': target, 'frame': 0}]))
    resolved = rules.resolved_previews(probe, index, context)
    if not resolved:
        raise ValueError('H3 still target no longer resolves')
    return resolved[0]['frame']


def _previous_guide(parsed, index, frame, context):
    """Nearest earlier accepted guide; candidate order and current/future targets are irrelevant."""
    from . import still_scene
    first = next(i for i, box in enumerate(parsed.boxes) if box.id == still_scene.start(parsed,index))
    for at in range(index, first - 1, -1):
        if not any(item.get('guide') for item in parsed.boxes[at].previews):
            continue
        frames, carried = rules.box_length(parsed, at, context)
        last = frames - (0 if carried else 1)
        earlier = [item for item in rules.resolved_previews(parsed, at, context)
                   if item.get('guide') and 0 <= item['frame'] <= last
                   and (at < index or item['frame'] < frame)]
        if earlier:
            item = max(earlier, key=lambda item: item['frame'])
            return {'box': parsed.boxes[at].id, 'frame': item['frame'],
                    'target': copy.deepcopy(item.get('target') or {'kind': 'shot', 'shot': item['shot']}),
                    'file': copy.deepcopy(item['guide'])}
    return None


def load_guide_source(body, guide):
    parsed, _, _ = _sequence(body)
    target_box = next((box for box in parsed.boxes if box.id == guide.get('box')), None)
    if target_box is None or not any(item.get('guide') == guide.get('file') for item in target_box.previews):
        raise ValueError('H3 still previous accepted guide changed after preparation')
    path = Path(file_path(guide['file']))
    if hashlib.sha256(path.read_bytes()).hexdigest() != guide.get('sha256'):
        raise ValueError('H3 still previous accepted guide image changed after preparation')
    from . import shot_preview
    pixels = shot_preview.load_image(guide['file'])
    if hashlib.sha256(path.read_bytes()).hexdigest() != guide['sha256']:
        raise ValueError('H3 still previous accepted guide image changed while loading')
    return pixels


def resolve_pixel_source(resolved, pin):
    """Resolve `(path, is_last_png, media_entry, fps, video_frame)` for a pixel still pin (base, `patch@`, or `stack@`)."""
    directory, entry = resolved['folder'], resolved['entry']
    if resolved.get('patch_mode') == 'stack':
        from . import stacks
        seq_folder = resolved['sequence_folder']
        stack_entry = stacks.ensure_clip_stack(
            seq_folder, resolved['parsed'], resolved['manifest'], resolved['box_index']
        )
        if stack_entry is None or not stack_entry.get('video'):
            raise ValueError(f"H3 still source {pin['box']!r} has no composited video")
        path = _file(seq_folder, stack_entry, True)
        fps = (stack_entry.get('video') or {}).get('fps') or pin.get('fps') or rules.FPS
        video_frame = stacks.head_handle_frames(stack_entry) + max(0, int(resolved['video_frame']))
        return path, False, stack_entry, fps, video_frame
    path, is_last_png = _pixel_source_path(directory, entry, pin)
    fps = (entry.get('video') or {}).get('fps') or pin.get('fps') or rules.FPS
    video_frame = int(resolved['video_frame']) if 'video_frame' in resolved else int(pin['moment'])
    return path, is_last_png, entry, fps, video_frame


def load_source(body, pin):
    resolved = resolve_pin(body, pin)
    directory, entry = resolved['folder'], resolved['entry']
    # Recheck containment and stamps immediately before the actual loading boundary.
    pixels = resolved['conditioning'] == 'pixels'
    if pixels:
        if resolved.get('patch_mode') == 'stack':
            if _stamp(directory, entry, True) != pin.get('pixel_stamp'):
                raise ValueError(f"H3 still source {pin['box']!r} changed before loading")
            path, _, _, fps, stack_moment = resolve_pixel_source(resolved, pin)
            video_frame = media.window_at_fps(stack_moment, 1, fps)[0]
            arrays = media.read_frames(path, [video_frame])
            return resolved, torch.from_numpy(arrays[video_frame].copy()).float().unsqueeze(0) / 255
        path, is_last_png, _, fps, moment_in_video = resolve_pixel_source(resolved, pin)
        if is_last_png:
            try:
                expected_stamp = _stamp(directory, entry, True)
            except ValueError:
                expected_stamp = _last_frame_stamp(directory, entry)
            if expected_stamp != pin.get('pixel_stamp'):
                raise ValueError(f"H3 still source {pin['box']!r} changed before loading")
            frame_tensor = store.load_last_frame(directory, entry)
            if frame_tensor is not None:
                return resolved, frame_tensor
            path = _file(directory, entry, True)
        if _stamp(directory, entry, True) != pin.get('pixel_stamp'):
            raise ValueError(f"H3 still source {pin['box']!r} changed before loading")
        video_frame = media.window_at_fps(moment_in_video, 1, fps)[0]
        arrays = media.read_frames(path, [video_frame])
        return resolved, torch.from_numpy(arrays[video_frame].copy()).float().unsqueeze(0) / 255
    _file(directory, entry, False)
    if _stamp(directory, entry, False) != pin.get('latent_stamp'):
        raise ValueError(f"H3 still source {pin['box']!r} changed before loading")
    window = store.load_video_window(directory, entry, resolved['frame'] // 17 * 5, 2)
    if window.ndim != 5 or window.shape[1] != 24 or window.shape[2] != 2:
        raise ValueError(f"H3 still source {pin['box']!r} has an invalid original H3 window")
    return resolved, window


def _port(locator, conditioner):
    port = locator.get('input')
    match = REFERENCE_PORT.fullmatch(port) if isinstance(port, str) else None
    if (locator.get('node') != conditioner or not match or match[1] != match[2] + 's'
            or int(match[3]) >= (9 if match[2] == 'image' else 3)):
        raise ValueError(f'H3 still recipe reference port {port!r} is invalid')
    return port


def _resolve_still_prompt(body, parsed, index, target):
    """Resolve effective input prompt and whether it fell back to the clip's raw video prompt."""
    from . import still_continuity
    raw = body.get('prompt')
    if raw is not None and not isinstance(raw, str):
        raise ValueError('H3 still prompt must be text')
    clip_prompt = parsed.boxes[index].prompt or ''
    if isinstance(raw, str) and raw.strip():
        return raw, raw.strip() == clip_prompt.strip()
    norm = still_continuity._normalize_target(target)
    saved = still_continuity._matching_preview(parsed.boxes[index].previews, norm)
    if saved and isinstance(saved.get('still_prompt'), str) and saved['still_prompt'].strip():
        return saved['still_prompt'], False
    prep = parsed.still_prompt_preparation
    if isinstance(prep, dict):
        box_id = parsed.boxes[index].id
        for record in prep.get('prompts') or ():
            if not isinstance(record, dict) or not isinstance(record.get('prompt'), str) or not record['prompt'].strip():
                continue
            for member in record.get('members') or ():
                if (
                    isinstance(member, dict)
                    and member.get('box') == box_id
                    and still_continuity._normalize_target(member.get('target')) == norm
                ):
                    return record['prompt'], False
    return clip_prompt, True


def _explicit_continuity_off(body, parsed, index, target):
    if body.get('continuity') == 'off':
        return True
    from . import still_continuity
    norm = still_continuity._normalize_target(target)
    saved = still_continuity._matching_preview(parsed.boxes[index].previews, norm)
    return bool(saved and saved.get('still_continuity') == 'off')


_UNSET = object()
_BATCH_SHARED_KEYS = (
    'name', 'timeline', 'settings', 'project_id', 'timeline_node',
    'workflow', 'recipe', 'size', 'continuity',
)
_BATCH_FORBIDDEN_ITEM_KEYS = frozenset({
    'name', 'timeline', 'workflow', 'settings', 'project_id', 'timeline_node',
})
_BATCH_OPTIONAL_OVERRIDE_KEYS = frozenset({
    'continuity', 'size', 'recipe',
})


def _merge_batch_item(body, item):
    forbidden = sorted(_BATCH_FORBIDDEN_ITEM_KEYS & item.keys())
    if forbidden:
        raise ValueError(
            f"H3 batch still item cannot override shared key(s): {', '.join(forbidden)}"
        )
    merged = {k: body[k] for k in _BATCH_SHARED_KEYS if k in body}
    for k, v in item.items():
        if k in _BATCH_OPTIONAL_OVERRIDE_KEYS and v is None:
            continue
        merged[k] = v
    return merged


def _context_frames(body):
    settings = body.get('settings')
    if settings is not None and not isinstance(settings, dict):
        raise ValueError('H3 still settings must be a JSON object')
    raw = (settings or {}).get('context_frames')
    if isinstance(raw, bool):
        raise ValueError('H3 still context_frames must be an integer')
    return int(raw or 39)


def _prepare_one(
    body, parsed, folder, name, *,
    document=None, manifest=_UNSET, saved_takes=_UNSET, box_index_map=None,
    ref_catalog_rows=None,
):
    index = (
        box_index_map.get(body.get('box'))
        if box_index_map is not None
        else next((i for i, box in enumerate(parsed.boxes) if box.id == body.get('box')), None)
    )
    if index is None:
        raise ValueError('H3 still target box is missing')
    target = body.get('target') or {'kind': 'first'}
    if isinstance(target, dict) and target.get('kind') == 'last':
        after = rules.continuing_follower(parsed, index)
        if after is not None:
            raise ValueError(
                f"Clip {index + 1}'s Last frame is disabled because Clip {after + 1} continues it; "
                f"generate Clip {after + 1}'s First frame instead."
            )
        if rules.is_loop_closing(parsed, index):
            first_idx = rules.first_clip_index(parsed)
            first_clip = (first_idx + 1) if first_idx is not None else 1
            raise ValueError(
                f"Clip {index + 1}'s Last frame is disabled by Loop to start (linked to Clip {first_clip}'s First frame); "
                f"edit Clip {first_clip}'s First frame or disable Loop to start."
            )
    raw_prompt, is_video_fallback = _resolve_still_prompt(body, parsed, index, target)
    if not raw_prompt.strip():
        raise ValueError('Enter a frame image prompt or a clip video prompt before generating candidates.')
    context = _context_frames(body)
    frame = _target_frame(parsed, index, target, context)
    played, carried = rules.box_length(parsed, index, context)
    duration_s = round(played / rules.FPS, 1)
    doc = document if document is not None else json.loads(body['timeline'])
    scope_body = dict(body, prompt=raw_prompt)
    reference_text, entities = _frame_reference_scope(scope_body, parsed, index, frame, context, document=doc)
    effective_input_prompt = raw_prompt
    if (
        isinstance(target, dict)
        and target.get('kind') == 'last'
        and is_video_fallback
        and not _explicit_continuity_off(body, parsed, index, target)
    ):
        from . import still_continuity
        projected = still_continuity.project_last_frame_prompt(
            raw_prompt,
            duration_s=duration_s,
            ending_summary=parsed.boxes[index].ending_summary,
            frame=frame,
            played=played,
            carried=carried,
            prompt_spec=parsed.boxes[index].prompt_spec,
        )
        if projected:
            effective_input_prompt = projected
    body = dict(body, prompt=effective_input_prompt, _original_prompt=raw_prompt, _duration_s=duration_s)
    from . import reference_assets
    reference_assets.require_ready(doc, parsed.boxes[index].id, body, parsed=parsed, rows=ref_catalog_rows)
    recipe = body.get('recipe')
    if not isinstance(recipe, dict):
        raise ValueError('H3 still recipe must be a JSON object')
    if recipe.get('version') == 2 and recipe.get('adapter') == 'pixels':
        return _prepare_pixels(
            body, parsed, index, frame, name, reference_text, entities, folder=folder,
            document=doc, manifest=manifest, saved_takes=saved_takes, ref_catalog_rows=ref_catalog_rows,
        )
    if isinstance(body.get('target'), dict) and body['target'].get('kind') == 'patch_frame':
        raise ValueError('Fix Still Frame requires a pixel image generator (such as MiniMax H3 Image Still or a connected still_image workflow).')
    graph = copy.deepcopy(body['workflow']['api'])
    bindings = recipe['bindings']
    output, condition = recipe['output'], bindings['conditioning']['node']
    if recipe.get('version') not in (1, 2) or not _link(output) or condition not in graph:
        raise ValueError('H3 still recipe output or conditioner is missing')
    if graph[condition]['class_type'] != 'MiniMaxH3ReferenceToVideo' or bindings['conditioning'].get('output') != 0:
        raise ValueError('H3 still recipe must bind native Ref2VA conditioning output 0')
    if bindings['prompt'] != {'node': condition, 'input': 'prompt'}:
        raise ValueError('H3 still recipe final prompt must bind the native conditioner prompt')
    native = graph[condition]['inputs']
    native['prompt'] = body['prompt']
    if body.get('seed') is not None:
        locator = bindings['seed']
        if type(body['seed']) is not int or locator['node'] not in graph or locator['input'] not in graph[locator['node']]['inputs']:
            raise ValueError('H3 still seed binding is invalid')
        graph[locator['node']]['inputs'][locator['input']] = body['seed']
    size = body.get('size')
    if size is not None and (not isinstance(size, dict) or set(size) != {'width', 'height'}):
        raise ValueError('H3 still size needs width and height')
    for dimension in ('width', 'height'):
        if size is not None:
            value = timeline_prepare.setting(dimension, size[dimension])
            for locator in bindings['size'][dimension]:
                if locator['node'] not in graph or locator['input'] not in graph[locator['node']]['inputs']:
                    raise ValueError(f'H3 still {dimension} binding is missing')
                graph[locator['node']]['inputs'][locator['input']] = value
    ports = [_port(locator, condition) for locator in bindings['references']]
    if len(set(ports)) != len(ports):
        raise ValueError('H3 still recipe has duplicate reference ports')
    request_context = dict(name=name, timeline=body['timeline'], settings=body.get('settings') or {},
                           box=body['box'], target=body.get('target') or {'kind': 'first'})
    owners, tags = _references(body, parsed, index, frame, graph, native, ports, reference_text)
    native['prompt'] = rules.rewrite(native['prompt'], tags) if tags else native['prompt']
    plan = _continuity_plan(body, parsed, index, folder, manifest=manifest, saved_takes=saved_takes)
    vl_summary = str(body.get('vl_summary') or '').strip() if plan.get('active') else ''
    vl_conflicts = list(body.get('vl_conflicting_phrases') or []) if plan.get('active') else []
    stripped_conflicts = []
    source = None
    mode = None
    guide_source = None
    continuity_refs = []
    continuity_skipped = []
    primary_src = None
    primary_label = None
    if plan.get('active') and plan.get('sources'):
        target_kind = (body.get('target') or {'kind': 'first'}).get('kind', 'first')
        has_prior_same_scene_video = (
            target_kind == 'last'
            and not plan.get('new_scene')
            and any(
                s.get('kind') == 'video_frame'
                and s.get('box') != index
                and s.get('scope', 'full') != 'subject_only'
                for s in plan['sources']
            )
        )
        for idx_src, src in enumerate(plan['sources']):
            if has_prior_same_scene_video and (src.get('same_clip_opening') or (src.get('same_clip') and src.get('frame') == 0)):
                continuity_skipped.append({
                    'box': src['box'], 'box_id': src['box_id'], 'clip': src['clip'],
                    'frame': src['frame'], 'label': src['label'], 'kind': src['kind'],
                    'reason': 'omitted_same_clip_opening',
                })
                continue
            if primary_src is not None:
                continuity_skipped.append({
                    'box': src['box'], 'box_id': src['box_id'], 'clip': src['clip'],
                    'frame': src['frame'], 'label': src['label'], 'kind': src['kind'],
                    'reason': 'single_source_backend',
                })
                continue
            if src['kind'] == 'video_frame' and src.get('pin'):
                cand_pin = copy.deepcopy(src['pin'])
                cand_pin.setdefault('sequence', name)
                try:
                    resolved_pin = resolve_pin(request_context, cand_pin)
                except ValueError:
                    continuity_skipped.append({
                        'box': src['box'], 'box_id': src['box_id'], 'clip': src['clip'],
                        'frame': src['frame'], 'label': src['label'], 'kind': src['kind'],
                        'reason': 'unreadable',
                    })
                    continue
                source = cand_pin
                mode = resolved_pin['conditioning']
                primary_src = src
            elif src['kind'] == 'guide' and isinstance(src.get('file'), dict):
                try:
                    guide_path = Path(file_path(src['file']))
                    guide_sha = hashlib.sha256(guide_path.read_bytes()).hexdigest()
                except (ValueError, OSError):
                    continuity_skipped.append({
                        'box': src['box'], 'box_id': src['box_id'], 'clip': src['clip'],
                        'frame': src['frame'], 'label': src['label'], 'kind': src['kind'],
                        'reason': 'unreadable',
                    })
                    continue
                guide_source = {
                    'box': src['box_id'],
                    'frame': src['frame'],
                    'target': copy.deepcopy(src.get('target') or {'kind': 'first'}),
                    'file': copy.deepcopy(src['file']),
                    'sha256': guide_sha,
                }
                mode = 'accepted_guide'
                primary_src = src
        if primary_src is not None:
            if mode == 'original_latent':
                existing_videos = {port for port in native if port.startswith('ref_videos.')}
                existing_videos.update(owner['port'] for owner in owners if owner['kind'] == 'video')
                video_number = len(existing_videos) + 1
                primary_label = f'<Video {video_number}>'
                primary_slot = f'ref_videos.ref_video_{video_number - 1}'
            else:
                existing_images = {port for port in native if port.startswith('ref_images.')}
                existing_images.update(owner['port'] for owner in owners if owner['kind'] == 'image')
                image_number = len(existing_images) + 1
                primary_label = f'<Picture {image_number}>'
                primary_slot = f'ref_images.ref_image_{image_number - 1}'
            continuity_refs.append({
                'label': primary_label,
                'slot': primary_slot,
                'box': primary_src.get('box'),
                'box_id': primary_src.get('box_id'),
                'clip': primary_src.get('clip'),
                'frame': primary_src.get('frame'),
                'kind': primary_src.get('kind'),
            })
    if primary_src is not None or vl_summary:
        from . import still_continuity
        target_kind = (body.get('target') or {'kind': 'first'}).get('kind', 'first')
        native['prompt'], stripped_conflicts = still_continuity.apply_prompt_continuity(
            native['prompt'],
            plan,
            [(primary_label, primary_src)] if primary_src is not None else [],
            target_kind=target_kind,
            vl_summary=vl_summary,
            conflicting_phrases=vl_conflicts,
            duration_s=body.get('_duration_s'),
        )
    native['source_pin'] = json.dumps({'body': request_context, 'pin': source, 'references': owners,
                                     'guide_source': guide_source})
    graph[condition]['class_type'] = 'H3C_StillConditioning'
    graph = _ancestry(graph, output)
    if any(value == [condition, 1] for node in graph.values() for value in node.get('inputs', {}).values()):
        raise ValueError('H3 still target must use its independent Fizgig latent')
    if _scalar(graph, native.get('length')) != 5:
        raise ValueError('H3 still conditioning must use native Ref2VA length 5')
    digest = hashlib.sha256(json.dumps(graph, sort_keys=True).encode()).hexdigest()
    if 'h3c_still_output' in graph:
        raise ValueError('H3 still recipe collides with the owned output')
    graph['h3c_still_output'] = {'class_type': 'SaveImage', 'inputs': {'images': list(output),
        'filename_prefix': 'h3_previews/still_' + str(uuid.uuid4())}}
    provenance = {key: copy.deepcopy(body.get(key)) for key in ('request_id', 'box', 'target', 'prompt', 'seed', 'source', 'size')}
    if isinstance(body.get('_original_prompt'), str):
        provenance['prompt'] = body['_original_prompt']
    provenance.update(recipe_sha256=digest, conditioning=mode, frame=frame, guide_source=guide_source,
                      effective_prompt=native['prompt'],
                      seed=_scalar(graph, graph[bindings['seed']['node']]['inputs'][bindings['seed']['input']]),
                      width=_scalar(graph, graph[bindings['size']['width'][-1]['node']]['inputs'][bindings['size']['width'][-1]['input']]),
                      height=_scalar(graph, graph[bindings['size']['height'][-1]['node']]['inputs'][bindings['size']['height'][-1]['input']]),
                      references=owners,
                      continuity={
                          'mode': plan.get('mode', 'off'),
                          'applied': bool(continuity_refs or vl_summary),
                          'refs': continuity_refs,
                          'skipped': continuity_skipped,
                          'vl_summary': vl_summary,
                          'stripped_conflicts': stripped_conflicts,
                          'superseded_sheets': [],
                      })
    return {'ok': True, 'prompt_id': str(uuid.uuid4()), 'prompt': graph,
            'outputs': ['h3c_still_output'], 'provenance': provenance}


def prepare(body):
    """Copy the current compiled recipe into one owned IMAGE output; do not submit or evaluate."""
    try:
        parsed, folder, name = _sequence(body)
        return _prepare_one(body, parsed, folder, name)
    except (ValueError, OSError, TypeError, KeyError, IndexError) as error:
        return {'ok': False, 'error': str(error)}


def validate_batch_context(body):
    """Validate shared and per-item batch inputs once before any VL calls or graph builds."""
    try:
        if not isinstance(body, dict):
            raise ValueError('H3 batch still request must be a JSON object')
        items = body.get('items')
        if not isinstance(items, list):
            raise ValueError('H3 batch still request requires an items list')
        parsed, folder, name = _sequence(body)
        workflow = body.get('workflow')
        if not isinstance(workflow, dict) or not isinstance(workflow.get('api'), dict):
            raise ValueError('H3 batch still request requires a workflow with an api graph')
        top_recipe = body.get('recipe')
        if top_recipe is not None and not isinstance(top_recipe, dict):
            raise ValueError('H3 still recipe must be a JSON object')
        context = _context_frames(body)
        document = json.loads(body['timeline']) if body.get('timeline') else {}
        box_index_map = {box.id: i for i, box in enumerate(parsed.boxes)}
        manifest = store.load_manifest(folder) if folder and os.path.isdir(folder) else None
        saved_takes = takes.saved_takes(folder) if folder and os.path.isdir(folder) else None
        from . import reference_assets
        ref_catalog_rows = reference_assets.catalog(document, body, parsed=parsed) if items else None
    except (ValueError, OSError, TypeError, KeyError, IndexError) as error:
        return {'ok': False, 'error': str(error)}

    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            return {'ok': False, 'error': 'H3 batch still item must be a JSON object', 'item_index': idx}
        try:
            item_body = _merge_batch_item(body, item)
            index = box_index_map.get(item_body.get('box'))
            if index is None:
                raise ValueError('H3 still target box is missing')
            target = item_body.get('target') or {'kind': 'first'}
            if isinstance(target, dict) and target.get('kind') == 'last':
                after = rules.continuing_follower(parsed, index)
                if after is not None:
                    raise ValueError(
                        f"Clip {index + 1}'s Last frame is disabled because Clip {after + 1} continues it; "
                        f"generate Clip {after + 1}'s First frame instead."
                    )
                if rules.is_loop_closing(parsed, index):
                    first_idx = rules.first_clip_index(parsed)
                    first_clip = (first_idx + 1) if first_idx is not None else 1
                    raise ValueError(
                        f"Clip {index + 1}'s Last frame is disabled by Loop to start (linked to Clip {first_clip}'s First frame); "
                        f"edit Clip {first_clip}'s First frame or disable Loop to start."
                    )
            raw_prompt, _ = _resolve_still_prompt(item_body, parsed, index, target)
            if not raw_prompt.strip():
                raise ValueError('Enter a frame image prompt or a clip video prompt before generating candidates.')
            _target_frame(parsed, index, target, context)
            reference_assets.require_ready(document, parsed.boxes[index].id, item_body, parsed=parsed, rows=ref_catalog_rows)
            recipe = item_body.get('recipe')
            if not isinstance(recipe, dict):
                raise ValueError('H3 still recipe must be a JSON object')
            if item_body.get('seed') is not None and type(item_body['seed']) is not int:
                raise ValueError('H3 still seed binding is invalid')
            size = item_body.get('size')
            if size is not None and (not isinstance(size, dict) or set(size) != {'width', 'height'}):
                raise ValueError('H3 still size needs width and height')
        except (ValueError, OSError, TypeError, KeyError, IndexError) as error:
            return {
                'ok': False, 'error': str(error), 'item_index': idx,
                'box': item.get('box'), 'target': item.get('target'),
            }

    return {
        'ok': True,
        'state': {
            'parsed': parsed,
            'folder': folder,
            'name': name,
            'document': document,
            'box_index_map': box_index_map,
            'manifest': manifest,
            'saved_takes': saved_takes,
            'ref_catalog_rows': ref_catalog_rows,
        },
    }


def prepare_batch(body, *, state=None):
    """Parse shared timeline/workflow/manifest once and prepare an ordered list of still graphs."""
    if state is None:
        validated = validate_batch_context(body)
        if not validated['ok']:
            return validated
        state = validated['state']

    items = body.get('items') or []
    parsed = state['parsed']
    folder = state['folder']
    name = state['name']
    document = state['document']
    box_index_map = state['box_index_map']
    manifest = state['manifest']
    saved_takes = state['saved_takes']
    ref_catalog_rows = state['ref_catalog_rows']

    results = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            return {'ok': False, 'error': 'H3 batch still item must be a JSON object', 'item_index': idx}
        try:
            item_body = _merge_batch_item(body, item)
            res = _prepare_one(
                item_body, parsed, folder, name,
                document=document, manifest=manifest, saved_takes=saved_takes, box_index_map=box_index_map,
                ref_catalog_rows=ref_catalog_rows,
            )
        except (ValueError, OSError, TypeError, KeyError, IndexError) as error:
            return {
                'ok': False, 'error': str(error), 'item_index': idx,
                'box': item.get('box'), 'target': item.get('target'),
            }
        if not res.get('ok'):
            return {
                'ok': False, 'error': res.get('error', 'H3 still preparation failed'), 'item_index': idx,
                'box': item.get('box'), 'target': item.get('target'),
            }
        results.append(res)
    return {'ok': True, 'items': results}


def _timeline_inputs(body, graph, required):
    workflow = body['workflow']
    selector = workflow.get('timeline_node')
    candidates = [node for node, value in graph.items() if value.get('class_type') == 'H3C_Timeline']
    if selector is None:
        candidates = [node for node in candidates if _scalar(graph, graph[node]['inputs'].get('name')) == body.get('name')]
        if len(candidates) != 1:
            if not required and not candidates:
                return {}
            raise ValueError('H3 still reference Timeline instance is missing or ambiguous')
        selector = candidates[0]
    if selector not in candidates:
        raise ValueError('H3 still reference Timeline instance is missing')
    inputs = graph[selector]['inputs']
    if (_scalar(graph, inputs.get('name')) != body.get('name')
            or _scalar(graph, inputs.get('timeline')) != body.get('timeline')):
        raise ValueError('H3 still reference Timeline identity changed')
    return {key.rsplit('.', 1)[-1]: value for key, value in inputs.items()
            if re.fullmatch(r'(images|videos|audios|video_audios)\.(image|video|audio|video_audio)[1-9]\d*', key)}


def _references(body, parsed, index, frame, graph, native, ports, reference_text=None):
    mentioned = [name for _, name in rules.mentions(native['prompt'] if reference_text is None else reference_text)
                 if not rules.reference_disabled(name, parsed.disabled_refs)]
    if len(mentioned) != len(set(mentioned)):
        mentioned = list(dict.fromkeys(mentioned))
    for port in list(native):
        if REFERENCE_PORT.fullmatch(port):
            del native[port]
    if not mentioned:
        return [], {}
    for slot in list(mentioned):
        if reference_replacements.kind(slot) == 'video_audio':
            video = slot.replace('video_audio', 'video')
            if video not in mentioned:
                mentioned.append(video)
    inputs = _timeline_inputs(body, graph, True)
    reference_replacements.refmods(parsed)
    refmods.resolve(parsed)
    mods = {ref['slot']: ref for ref in parsed.refmods if ref.get('strength', 1) > 0}
    plates = rules.effective_plates(parsed, index, frame)
    owners = []
    replacements = reference_replacements.effective(parsed)
    available = {kind: [port for port in ports if port.startswith('ref_' + kind + 's.')]
                 for kind in ('image', 'video', 'audio', 'video_audio')}
    paired = {}
    for soundtrack in sorted(mentioned, key=rules.slot_number):
        if reference_replacements.kind(soundtrack) != 'video_audio':
            continue
        video = soundtrack.replace('video_audio', 'video')
        for port in available['video']:
            audio_port = 'ref_video_audios.ref_video_audio_' + port.rsplit('_', 1)[-1]
            if audio_port in available['video_audio']:
                paired[video], paired[soundtrack] = port, audio_port
                available['video'].remove(port)
                available['video_audio'].remove(audio_port)
                break
        else:
            raise ValueError(f'H3 still recipe needs paired native video/audio ports for @{video} and @{soundtrack}')
    for slot in sorted(mentioned, key=lambda name: (reference_replacements.kind(name) != 'image', rules.slot_number(name))):
        origin = reference_replacements.origin(slot, replacements)
        ref = mods.get(slot)
        kind = ref['kind'] if ref else reference_replacements.kind(slot)
        owner = {'slot': slot, 'kind': kind}
        if slot in plates and slot not in parsed.reference_replacements:
            kind = owner['kind'] = 'image'
            owner['file'] = plates[slot]['image']
        elif ref:
            owner['refmod'] = copy.deepcopy(ref)
        else:
            file = reference_replacements.file_for(parsed, slot)
            if file is not None:
                reference_replacements.file_path(file, slot)
                owner['file'] = copy.deepcopy(file)
            else:
                link = inputs.get(origin.get('source'))
                if not _link(link):
                    raise ValueError(f'H3 still reference @{slot} is not connected')
                owner['link'] = list(link)
        if slot in paired:
            port = paired[slot]
        else:
            if not available.get(kind):
                raise ValueError(f'H3 still recipe needs a declared native {kind} port for @{slot}')
            port = available[kind].pop(0)
        owner['port'] = port
        if 'link' in owner:
            native[port] = owner['link']
        owners.append(owner)
    tags = {}
    ordered_ports = {}
    for kind, label in (('image', 'Picture'), ('video', 'Video'), ('audio', 'Audio')):
        filled = {port for port in native if port.startswith('ref_' + kind + 's.')}
        filled.update(owner['port'] for owner in owners if owner['kind'] == kind)
        ordered = ordered_ports[kind] = sorted(filled, key=lambda port: int(port.rsplit('_', 1)[-1]))
        if kind != 'audio':
            for owner in owners:
                if owner['kind'] == kind:
                    tags[owner['slot']] = f'<{label} {ordered.index(owner["port"]) + 1}>'
    soundtracks = {port for port in native if port.startswith('ref_video_audios.')}
    soundtracks.update(owner['port'] for owner in owners if owner['kind'] == 'video_audio')
    audio_number = 0
    for video in ordered_ports['video']:
        audio = 'ref_video_audios.ref_video_audio_' + video.rsplit('_', 1)[-1]
        if audio in soundtracks:
            audio_number += 1
            for owner in owners:
                if owner['port'] == audio:
                    tags[owner['slot']] = f'<Audio {audio_number}>'
    for number, port in enumerate(ordered_ports['audio'], audio_number + 1):
        for owner in owners:
            if owner['port'] == port:
                tags[owner['slot']] = f'<Audio {number}>'
    return owners, tags


def result(body):
    """Recover only the receipt's native queue item and its own SaveImage collector."""
    from server import PromptServer
    try:
        if not isinstance(body, dict):
            raise ValueError('H3 still receipt must be an object')
        prompt_id = body['prompt_id']
        if str(uuid.UUID(prompt_id)) != prompt_id:
            raise ValueError('H3 still receipt has an invalid prompt UUID')
        expected = {key: body[key] for key in ('request_id', 'prompt_id', 'provenance')}
        expected['collector'] = 'h3c_still_output'
        queue = PromptServer.instance.prompt_queue
        running, pending = queue.get_current_queue()
        history = queue.get_history(prompt_id=prompt_id)
        rows = [('running', row, None) for row in running if row[1] == prompt_id]
        rows += [('queued', row, None) for row in pending if row[1] == prompt_id]
        if prompt_id in history:
            entry = history[prompt_id]
            rows.append(('history', entry.get('prompt'), entry))
        if not rows:
            return {'ok': True, 'state': 'unknown', 'images': [], 'provenance': body['provenance']}
        if len(rows) != 1:
            raise ValueError('H3 still UUID has conflicting queue evidence')
        state, row, entry = rows[0]
        if (not isinstance(row, (list, tuple)) or len(row) < 5 or row[1] != prompt_id
                or row[3].get('h3c_still') != expected or row[4] != ['h3c_still_output']):
            raise ValueError('H3 still history does not belong to this receipt')
        collector = row[2].get('h3c_still_output', {})
        prefix = collector.get('inputs', {}).get('filename_prefix', '')
        if collector.get('class_type') != 'SaveImage' or not re.fullmatch(r'h3_previews/still_[A-Za-z0-9_-]+', prefix):
            raise ValueError('H3 still history has an invalid collector')
        images = []
        if entry is not None:
            status = entry.get('status') or {}
            events = [message[0] for message in status.get('messages', []) if isinstance(message, (list, tuple)) and message]
            if 'execution_interrupted' in events:
                state = 'cancelled'
            elif 'execution_error' in events or status.get('status_str') == 'error':
                state = 'failed'
            elif status.get('status_str') == 'success' and status.get('completed') is True:
                state = 'complete'
                collected = entry.get('outputs', {}).get('h3c_still_output', {}).get('images')
                if not isinstance(collected, list) or not collected:
                    raise ValueError('H3 still history is missing its collector images')
                target_info = (body.get('provenance') or {}).get('target')
                composite_mask = (
                    isinstance(target_info, dict)
                    and target_info.get('kind') == 'patch_frame'
                    and isinstance(target_info.get('spatial_mask'), dict)
                    and isinstance(target_info.get('source_file'), dict)
                )
                for index, file in enumerate(collected):
                    if not re.fullmatch(re.escape(prefix.split('/')[1]) + r'_\d+_\.png', str(file.get('filename', ''))):
                        raise ValueError('H3 still output is outside its owned collector prefix')
                    raw_bytes = Path(file_path(file)).read_bytes()
                    if composite_mask:
                        raw_bytes = composite_patch_still(
                            raw_bytes,
                            target_info['source_file'],
                            target_info['spatial_mask'],
                            frame=target_info.get('frame'),
                        )
                    images.append({'file': import_image(raw_bytes), 'batch_index': index})
            else:
                state = 'unknown'
        return {'ok': True, 'state': state, 'images': images, 'provenance': copy.deepcopy(body['provenance'])}
    except (ValueError, OSError, TypeError, KeyError, AttributeError) as error:
        return {'ok': False, 'error': str(error)}


_pin_cache = OrderedDict()
_pin_cache_lock = Lock()
_PIN_CACHE_MAX = 512


def pin_image(file):
    """Freeze a local image's bytes, using the existing contained file descriptor resolver."""
    path = reference_replacements.file_path(file, 'image')
    real = os.path.realpath(path)
    stat = os.stat(real)
    key = (real, stat.st_mtime_ns, stat.st_size, stat.st_ctime_ns, stat.st_ino)
    with _pin_cache_lock:
        cached = _pin_cache.get(key)
        if cached is not None:
            _pin_cache.move_to_end(key)
            return {'file': copy.deepcopy(file), 'sha256': cached}
    with Image.open(real) as picture:
        picture.verify()
    digest = hashlib.sha256(Path(real).read_bytes()).hexdigest()
    with _pin_cache_lock:
        _pin_cache[key] = digest
        _pin_cache.move_to_end(key)
        while len(_pin_cache) > _PIN_CACHE_MAX:
            _pin_cache.popitem(last=False)
    return {'file': copy.deepcopy(file), 'sha256': digest}


def load_pixel_source(source):
    """Invocation-only pixels. Never read a video latent or change original image bytes."""
    entry = None
    is_last_png = False
    fps = rules.FPS
    moment_in_video = 0
    if 'pin' in source:
        resolved = resolve_pin(source['body'], source['pin'])
        path, is_last_png, entry, fps, moment_in_video = resolve_pixel_source(resolved, source['pin'])
    else:
        path = reference_replacements.file_path(source['file'], 'image')
    def check():
        if hashlib.sha256(Path(path).read_bytes()).hexdigest() != source['sha256']:
            raise ValueError('Still reference bytes changed after preparation')
    check()
    if 'pin' in source and not is_last_png:
        video_frame = media.window_at_fps(moment_in_video, 1, fps)[0]
        pixels = torch.from_numpy(media.read_frames(path, [video_frame])[video_frame].copy()).float().unsqueeze(0) / 255
    else:
        import numpy as np
        with Image.open(path) as image:
            pixels = torch.from_numpy(np.array(ImageOps.exif_transpose(image).convert('RGB')).copy()).float().unsqueeze(0) / 255
    check()
    size = source.get('size')
    if size and tuple(pixels.shape[1:3]) != (size['height'], size['width']):
        # Keep world geometry intact: fit inside the canvas and pad the margins, never stretch.
        import torch.nn.functional as F
        height,width=pixels.shape[1:3]; scale=min(size['width']/width,size['height']/height)
        h,w=max(1,round(height*scale)),max(1,round(width*scale))
        values=F.interpolate(pixels.movedim(-1,1),size=(h,w),mode='bicubic',align_corners=False).clamp(0,1)
        dw,dh=size['width']-w,size['height']-h
        pixels=F.pad(values,(dw//2,dw-dw//2,dh//2,dh-dh//2),mode='replicate').movedim(1,-1)
    return pixels


def _pixel_references(body, parsed, index, frame, graph):
    refs=[]
    mentioned=list(dict.fromkeys(name for _,name in rules.mentions(body['prompt'])
                                if not rules.reference_disabled(name,parsed.disabled_refs)))
    plates=rules.effective_plates(parsed,index,frame)
    replacements=reference_replacements.effective(parsed)
    reference_replacements.refmods(parsed); refmods.resolve(parsed)
    mods={ref['slot']:ref for ref in parsed.refmods if ref.get('strength',1)>0}
    inputs=_timeline_inputs(body,graph,False)
    ids = [box.id for box in parsed.boxes]
    scope = story_bible.track_scope(parsed)
    for slot in sorted(mentioned,key=rules.slot_number):
        if reference_replacements.kind(slot)!='image':
            continue  # Audio and motion cues do not belong to a single-frame image request.
        owner={'slot':slot,'kind':'image','roles':[slot]}
        for entity in (parsed.bible or {}).get('entities', []):
            if slot in story_bible.pictures_at(entity, ids, index, scope=scope):
                role = {'character': 'identity', 'place': 'location', 'prop': 'prop'}[entity['kind']]
                owner['roles'].append(role + ': ' + entity['name'])
        original = reference_replacements.origin(slot, replacements).get('source', slot)
        picture = next((picture for picture in parsed.pictures if picture['slot'] == original), {})
        if picture.get('title'):
            owner['title'] = picture['title']
        file=plates.get(slot,{}).get('image') if slot not in parsed.reference_replacements else None
        file=file or reference_replacements.file_for(parsed,slot)
        if file:
            owner.update(pin_image(file))
        elif slot in mods:
            pack,_=refmods.backend(); path,meta=refmods.metadata(mods[slot],pack)
            if meta.get('kind')!='image' or meta.get('kind')=='bundle' or mods[slot].get('member',-1)!=-1:
                raise ValueError(f'Still reference {slot} needs an explicit pixel image for this RefMod member')
            preview=refmods.thumbnail(path)
            if not preview:
                raise ValueError(f'Still reference {slot} needs its saved pixel preview')
            file=import_image(Path(preview).read_bytes()); owner.update(pin_image(file))
            owner['refmod']=copy.deepcopy(mods[slot])
        else:
            origin=reference_replacements.origin(slot,replacements).get('source')
            link=inputs.get(origin)
            if not _link(link):
                raise ValueError(f'Still reference @{slot} is not connected')
            _pixel_link(owner, link, graph)
        if owner.get('sha256'):
            stamp = 'sha256:' + owner['sha256']
            shared = image_descriptions.lookup(stamp)
            if shared is not None:
                owner['description'] = shared['text']
            else:
                for name in dict.fromkeys([slot, original]):
                    saved = parsed.reference_descriptions.get(name, {})
                    source = saved.get('source', '')
                    if source.startswith('['):
                        try:
                            scene = json.loads(source)
                            source = scene[-1] if isinstance(scene, list) and len(scene) == 4 and scene[0] == 'idea-scene-v1' else source
                        except ValueError:
                            pass
                    if source == stamp:
                        owner['description'] = saved['text']
                        break
        refs.append(owner)
    return refs


def _pixel_link(owner, link, graph):
    if not _link(link) or link[0] not in graph:
        raise ValueError(f'Still reference @{owner["slot"]} needs a connected IMAGE output')
    producer=graph[link[0]]
    if producer['class_type']=='LoadImage' and link[1]==0:
        annotated=_scalar(graph,(producer.get('inputs') or {}).get('image'))
        path=studio_pictures.resolve_annotated_image_path(annotated)
        if path is None:
            raise ValueError(
                f'Still reference @{owner["slot"]} must be an existing image inside '
                "ComfyUI's input, output, or temp folder"
            )
        file=import_image(Path(path).read_bytes()); owner.update(pin_image(file))
    else:
        ancestry = _ancestry(graph, link)
        owner.update(output=list(link), graph_sha256=hashlib.sha256(
            json.dumps(ancestry, sort_keys=True).encode()).hexdigest())


def _recipe_references(body, reference_text):
    graph=body['workflow']['api']
    ports=body['recipe']['bindings']['references']
    requested = dict.fromkeys(match.lower() for match in re.findall(r'@still[1-9]\d*\b', reference_text, flags=re.I))
    refs=[]
    for number,loc in enumerate(ports,1):
        slot=f'still{number}'
        if loc['node'] not in graph:
            if '@'+slot in requested:
                raise ValueError('Still recipe reference IMAGE port is missing')
            continue
        link=graph[loc['node']]['inputs'].get(loc['input'])
        producer=graph.get(link[0]) if _link(link) else None
        is_map=bool(producer and producer.get('class_type')==scene_map.NODE_CLASS and link[1]==0)
        if not is_map and '@'+slot not in requested:
            continue
        if link is None:
            continue
        ref={'slot':slot,'kind':'image','roles':['additional identity: '+slot],'source_port':copy.deepcopy(loc)}
        _pixel_link(ref,link,graph)
        if is_map:
            ref.update(roles=['blocking map: '+slot],title='Blocking map',
                       scene_map=scene_map.prompt_line('@'+slot,producer.get('inputs',{})))
        refs.append(ref)
    connected={ref['slot'] for ref in refs}
    for slot in requested:
        if slot[1:] not in connected:
            raise ValueError(f'Still reference {slot} is not connected')
    return refs


def _frame_reference_scope(body, parsed, index, frame, context, *, document=None):
    from .still_prompt_preparation import _shots, _visual

    clip = parsed.boxes[index].prompt
    prompt = body['prompt']
    shots, style = _shots(prompt)
    target = body.get('target') or {'kind': 'first'}
    number = target.get('shot', 1)
    if len(shots) > 1 and target['kind'] in ('last', 'patch_frame'):
        played, carried = rules.box_length(parsed, index, context)
        box_obj = parsed.boxes[index]
        timing_prompt = (
            rules.prompt_spec.compile_prompt_spec(box_obj.prompt_spec, carry_ms=round(carried * 1000 / rules.FPS))
            if (box_obj.prompt_spec is not None and carried and prompt == clip)
            else prompt
        )
        frames = rules._shot_frames(timing_prompt, carried, played - (0 if carried else 1))
        number = max((n for n in frames if frames[n] <= frame), key=lambda n: (frames[n], n), default=1)
    shot = shots[0] if len(shots) == 1 else next((shot for shot in shots if shot['number'] == number), None)
    text = '\n'.join(filter(None, (_visual(style), _visual(shot['text']) if shot else '')))
    labels = set(re.findall(r'<Subject [1-9]\d*>', text))
    definitions = story_bible.subject_lines(clip) | story_bible.subject_lines(prompt)
    text += ''.join('\n' + definitions[label][2] for label in sorted(labels & definitions.keys()))
    text = re.sub(r'<image([1-9]\d*)>', lambda m:'@image'+m[1], text, flags=re.I)
    if len(shots) == 1 and prompt == clip:
        return text, None  # A single-shot clip's Cast and schedule already describe this shot.
    box = (document if document is not None else json.loads(body['timeline']))['boxes'][index]
    slots = {slot for kind, slot in rules.mentions(text) if kind == 'image'}
    cast = box.get('cast') or {}
    entities = {cast[label] for label in labels if label in cast}
    place = (box.get('schedule') or {}).get('place')
    if prompt == clip and place:
        entities.add(place)
    ids = [box.id for box in parsed.boxes]
    scope = story_bible.track_scope(parsed)
    for entity in (parsed.bible or {}).get('entities', []):
        if slots.intersection(story_bible.pictures_at(entity, ids, index, scope=scope)) or re.search(
                r'(?<!\w)' + re.escape(entity['name']) + r'(?!\w)', text, re.I):
            entities.add(entity['id'])
    return text, entities


def _continuity_plan(body, parsed, index, folder, *, manifest=_UNSET, saved_takes=_UNSET):
    from . import still_continuity
    target = body.get('target') or {'kind': 'first'}
    if isinstance(target, dict) and target.get('kind') == 'patch_frame':
        return {'active': False, 'mode': 'off', 'sources': [], 'missing': [], 'new_scene': False}
    context = int((body.get('settings') or {}).get('context_frames') or 39)
    if manifest is _UNSET:
        manifest = store.load_manifest(folder) if folder and os.path.isdir(folder) else None
    kwargs = {}
    if saved_takes is not _UNSET:
        kwargs['saved_takes'] = saved_takes
    return still_continuity.resolve(
        parsed, index, target, manifest=manifest, folder=folder,
        continuity=body.get('continuity') or 'auto',
        box_previews=parsed.boxes[index].previews,
        explicit_source=body.get('source'),
        context_frames=context,
        **kwargs,
    )


def resolve_continuity_for_request(body):
    """Resolve continuity plan and sequence folder for async route pre-steps (e.g. optional VL)."""
    parsed, folder, _ = _sequence(body)
    index = next((i for i, box in enumerate(parsed.boxes) if box.id == body.get('box')), None)
    if index is None:
        return None, folder
    return _continuity_plan(body, parsed, index, folder), folder


def _resolve_continuity_context_one(body, parsed, folder, index, *, manifest=_UNSET, saved_takes=_UNSET):
    from . import still_continuity
    plan = _continuity_plan(body, parsed, index, folder, manifest=manifest, saved_takes=saved_takes)
    target = body.get('target') or {'kind': 'first'}
    if isinstance(target, dict) and target.get('kind') == 'last' and (
        rules.continuing_follower(parsed, index) is not None or rules.is_loop_closing(parsed, index)
    ):
        return None, folder, '', ''
    raw_prompt, is_video_fallback = _resolve_still_prompt(body, parsed, index, target)
    target_prompt = raw_prompt or ''
    if (
        isinstance(target, dict)
        and target.get('kind') == 'last'
        and is_video_fallback
        and target_prompt.strip()
        and not _explicit_continuity_off(body, parsed, index, target)
    ):
        context = int((body.get('settings') or {}).get('context_frames') or 39)
        frame = _target_frame(parsed, index, target, context)
        played, carried = rules.box_length(parsed, index, context)
        projected = still_continuity.project_last_frame_prompt(
            target_prompt,
            duration_s=round(played / rules.FPS, 1),
            ending_summary=parsed.boxes[index].ending_summary,
            frame=frame,
            played=played,
            carried=carried,
            prompt_spec=parsed.boxes[index].prompt_spec,
        )
        if projected:
            target_prompt = projected
    prev_prompt = ''
    for src in (plan or {}).get('sources') or ():
        src_box = src.get('box')
        if isinstance(src_box, int) and 0 <= src_box < len(parsed.boxes) and src_box != index:
            prev_prompt = parsed.boxes[src_box].prompt or ''
            break
    return plan, folder, prev_prompt, target_prompt


def resolve_continuity_context(body):
    """Resolve `(plan, folder, previous_prompt, target_prompt)` for surgical VL continuity grounding."""
    parsed, folder, _ = _sequence(body)
    index = next((i for i, box in enumerate(parsed.boxes) if box.id == body.get('box')), None)
    if index is None:
        return None, folder, '', ''
    return _resolve_continuity_context_one(body, parsed, folder, index)


def resolve_continuity_contexts_batch(body, *, state=None):
    """Resolve VL continuity contexts for all eligible items in a batch using one shared timeline/manifest load."""
    items = body.get('items')
    if not isinstance(items, list):
        return []
    if state is not None:
        parsed = state['parsed']
        folder = state['folder']
        box_index_map = state['box_index_map']
        manifest = state['manifest']
        saved_takes = state['saved_takes']
    else:
        parsed, folder, _ = _sequence(body)
        box_index_map = {box.id: i for i, box in enumerate(parsed.boxes)}
        manifest = store.load_manifest(folder) if folder and os.path.isdir(folder) else None
        saved_takes = takes.saved_takes(folder) if folder and os.path.isdir(folder) else None
    contexts = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        item_body = _merge_batch_item(body, item)
        if item_body.get('continuity') == 'off' or item_body.get('vl_summary'):
            continue
        box_idx = box_index_map.get(item_body.get('box'))
        if box_idx is None:
            continue
        plan, ctx_folder, prev_prompt, target_prompt = _resolve_continuity_context_one(
            item_body, parsed, folder, box_idx, manifest=manifest, saved_takes=saved_takes,
        )
        if plan and plan.get('active') and plan.get('sources'):
            contexts.append((idx, plan, ctx_folder, prev_prompt, target_prompt))
    return contexts


def _ref_role_kinds(ref):
    return {str(role).split(':', 1)[0].strip().lower() for role in (ref.get('roles') or ())}


def _explicit_prompt_slots(prompt):
    normalized = re.sub(r'<image([1-9]\d*)>', r'@image\1', prompt or '', flags=re.I)
    slots = {name.lower() for _, name in rules.mentions(normalized)}
    slots.update(match.lower() for match in re.findall(r'@(still[1-9]\d*)\b', normalized, flags=re.I))
    return slots


def _is_superseded_location_sheet(ref, explicit_slots):
    """True for auto-attached pre-viz location/scene_layout sheets superseded by rendered same-scene video."""
    if ref.get('video_memory'):
        return False
    slot = str(ref.get('slot') or '').lower()
    if slot and slot in explicit_slots:
        return False
    kinds = _ref_role_kinds(ref)
    if not (kinds & {'location', 'scene_layout'}):
        return False
    if kinds & {'identity', 'additional identity', 'appearance', 'prop', 'blocking map'}:
        return False
    return True


def _ref_dedup_key(ref):
    return (
        ref.get('sha256'),
        tuple(ref['output']) if isinstance(ref.get('output'), list) else ref.get('output'),
        ref.get('pin', {}).get('moment'),
    )


def _ph3_upsampler_enabled(recipe, graph):
    if not isinstance(recipe, dict) or not isinstance(graph, dict):
        return False
    candidates = set()
    output = recipe.get('output')
    if _link(output):
        candidates.add(output[0])
    bindings = recipe.get('bindings') or {}
    if isinstance(bindings.get('prompt'), dict) and bindings['prompt'].get('node'):
        candidates.add(bindings['prompt']['node'])
    for loc in bindings.get('references') or []:
        if isinstance(loc, dict) and loc.get('node'):
            candidates.add(loc['node'])
    for node_id in candidates:
        node = graph.get(node_id)
        if isinstance(node, dict) and node.get('class_type') == 'H3C_PH3ImageStill':
            try:
                value = _scalar(graph, (node.get('inputs') or {}).get('prompt_upsampler', 'off'))
            except ValueError:
                return True
            if value not in (None, '', 'off'):
                return True
    return False


def _continuity_pixel_ref(src, body, name, folder):
    if src['kind'] == 'guide' and isinstance(src.get('file'), dict):
        pinned = pin_image(src['file'])
        return {
            'kind': 'image',
            'roles': ['video continuity: ' + src['label']],
            'title': f"Clip {src['clip']} · {src['label']}",
            'video_memory': True,
            'continuity_source': copy.deepcopy(src),
            **pinned,
        }
    if src['kind'] == 'video_frame' and isinstance(src.get('pin'), dict):
        pin = copy.deepcopy(src['pin'])
        pin.setdefault('sequence', name)
        pin.setdefault('box', src['box_id'])
        pin.setdefault('moment', src['frame'])
        pin.setdefault('closing', bool(src.get('closing')))
        request_context = dict(
            name=name,
            timeline=body['timeline'],
            settings=body.get('settings') or {},
            box=body.get('box') or src['box_id'],
            target=body.get('target') or {'kind': 'first'},
        )
        resolved = resolve_pin(request_context, pin)
        path, _, _, _, _ = resolve_pixel_source(resolved, pin)
        digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        return {
            'kind': 'image',
            'roles': ['video continuity: ' + src['label']],
            'title': f"Clip {src['clip']} · {src['label']}",
            'video_memory': True,
            'continuity_source': copy.deepcopy(src),
            'pin': pin,
            'body': request_context,
            'sha256': digest,
        }
    raise ValueError('Unsupported still continuity source')


def composite_patch_still(
    generated_bytes: bytes,
    source_file: dict,
    spatial_mask: dict,
    frame: float | None = None,
) -> bytes:
    """Composite a generated `patch_frame` still onto `source_file` using the feathered frame `k` spatial mask.

    Unmasked pixels where alpha <= 0.0 remain bit-identical to `source_file`.
    """
    import io
    import numpy as np
    from . import patches, stacks

    validated_mask = patches._validate_spatial_mask('patch_frame', spatial_mask)
    source_path = reference_replacements.file_path(source_file, 'image')
    with Image.open(source_path) as src_img:
        base_rgb = ImageOps.exif_transpose(src_img).convert('RGB')
    width, height = base_rgb.size
    with Image.open(io.BytesIO(generated_bytes)) as gen_img:
        gen_rgb = ImageOps.exif_transpose(gen_img).convert('RGB')
    if gen_rgb.size != (width, height):
        gen_rgb = gen_rgb.resize((width, height), resample=Image.Resampling.LANCZOS)

    mask_img = stacks.evaluate_spatial_mask_luma(
        validated_mask,
        width,
        height,
        frame=frame,
        apply_feather=True,
        apply_dilation=False,
    )
    alpha = (np.asarray(mask_img, dtype=np.float32) * (1.0 / 255.0))[:, :, None]
    base_arr = np.asarray(base_rgb, dtype=np.uint8)
    gen_arr = np.asarray(gen_rgb, dtype=np.uint8)
    blended_f = base_arr.astype(np.float32) * (1.0 - alpha) + gen_arr.astype(np.float32) * alpha
    out_arr = np.clip(np.rint(blended_f), 0, 255).astype(np.uint8)
    out_arr = np.where(alpha <= 0.0, base_arr, out_arr)
    out_arr = np.where(alpha >= 1.0, gen_arr, out_arr)
    buf = io.BytesIO()
    Image.fromarray(out_arr, mode='RGB').save(buf, format='PNG')
    return buf.getvalue()


def _prepare_pixels(
    body, parsed, index, frame, name, reference_text=None, entities=None, folder=None, *,
    document=None, manifest=_UNSET, saved_takes=_UNSET, ref_catalog_rows=None,
):
    selection = dict(body, prompt=body['prompt'] if reference_text is None else reference_text)
    from . import reference_assets
    document = document if document is not None else json.loads(body['timeline'])
    prepared = reference_assets.references(
        document, parsed.boxes[index].id, dict(body, frame=frame),
        entities=entities, parsed=parsed, rows=ref_catalog_rows,
    )
    identity = reference_assets.identity_slots(document, parsed.boxes[index].id, entities=entities, rows=ref_catalog_rows)
    selection['prompt'] += ' ' + ' '.join('@' + slot for slot in identity)
    refs = prepared + _pixel_references(selection, parsed, index, frame, body['workflow']['api'])
    for ref in refs:
        if ref.get('slot') in identity and 'identity' not in ref['roles']:
            ref['roles'].append('identity')
    recipe = _recipe_references(body, selection['prompt'])
    refs += recipe
    target = body.get('target')
    is_patch_frame = isinstance(target, dict) and target.get('kind') == 'patch_frame'
    patch_mask_ref = None
    if is_patch_frame:
        source_file = target.get('source_file')
        if not isinstance(source_file, dict):
            raise ValueError('H3 still patch_frame target needs a source_file')
        pinned = pin_image(source_file)
        refs.insert(0, {'slot': 'patch_source', 'kind': 'image', 'roles': ['current action state'],
                        'title': 'Original video frame', **pinned})
        size_bindings = ((body.get('recipe') or {}).get('bindings') or {}).get('size') or {}
        need_size = body.get('size') is None and all(size_bindings.get(d) for d in ('width', 'height'))
        raw_spatial_mask = target.get('spatial_mask')
        if need_size or raw_spatial_mask is not None:
            with Image.open(reference_replacements.file_path(source_file, 'image')) as picture:
                raw_w, raw_h = ImageOps.exif_transpose(picture).size
            if need_size:
                body = dict(body, size={
                    'width': max(256, min(8192, round(raw_w / 32) * 32)),
                    'height': max(256, min(8192, round(raw_h / 32) * 32)),
                })
            if raw_spatial_mask is not None:
                import io
                from . import patches, stacks
                validated_mask = patches._validate_spatial_mask(
                    str(target.get('patch') or 'patch_frame'),
                    raw_spatial_mask,
                )
                mask_luma = stacks.evaluate_spatial_mask_luma(
                    validated_mask,
                    raw_w,
                    raw_h,
                    frame=target.get('frame', frame),
                    apply_feather=False,
                    apply_dilation=True,
                )
                buf = io.BytesIO()
                mask_luma.save(buf, format='PNG')
                mask_file = import_mask(buf.getvalue())
                patch_mask_ref = pin_image(mask_file)
                new_target = dict(target, spatial_mask=validated_mask)
                body = dict(body, target=new_target)
    from . import scene_maps
    layout = None if is_patch_frame else scene_maps.still_layout(parsed, index, target)
    if layout is not None:
        slot = f'still{1 + max((int(ref["slot"][5:]) for ref in recipe), default=0)}'
        refs.append({'slot': slot, 'kind': 'image', 'roles': ['blocking map: ' + slot], 'title': 'Scene map',
                     'reference_megapixels': 1.0, 'scene_map': scene_maps.still_line('@' + slot, layout),
                     **pin_image(import_image(scene_maps.still_picture(parsed, index, layout)))})
    # A blocking map the clip does not mention is introduced, as approved assets are; a mention leaves it to the clip.
    lines = []
    for ref in refs:
        line = ref.pop('scene_map', None)
        if line and not re.search(r'@' + ref['slot'] + r'\b', body['prompt'], flags=re.I):
            lines.append(line)
    if lines:
        body = dict(body, prompt=body['prompt'].rstrip() + '\n\n' + '\n'.join(lines))
    if folder is None and name:
        try:
            folder = _contained(os.path.realpath(continuity.sequences_root()), store.validate_name(name))
        except ValueError:
            folder = None
    plan = _continuity_plan(body, parsed, index, folder, manifest=manifest, saved_takes=saved_takes)
    vl_summary = str(body.get('vl_summary') or '').strip() if plan.get('active') else ''
    vl_conflicts = list(body.get('vl_conflicting_phrases') or []) if plan.get('active') else []
    skipped = []
    superseded_sheets = []
    target_kind = (body.get('target') or {'kind': 'first'}).get('kind', 'first')
    if plan.get('active') and plan.get('sources'):
        recipe_cfg = body.get('recipe') or {}
        graph = (body.get('workflow') or {}).get('api') or {}
        upsampler = _ph3_upsampler_enabled(recipe_cfg, graph)
        limit = recipe_cfg.get('reference_limit')
        prepared_candidates = []
        for src in plan['sources']:
            skip_entry = {
                'box': src['box'], 'box_id': src['box_id'], 'clip': src['clip'],
                'frame': src['frame'], 'label': src['label'], 'kind': src['kind'],
            }
            if upsampler:
                skipped.append({**skip_entry, 'reason': 'upsampler_enabled'})
                continue
            try:
                ref = _continuity_pixel_ref(src, body, name, folder)
            except (ValueError, OSError):
                skipped.append({**skip_entry, 'reason': 'unreadable'})
                continue
            prepared_candidates.append((src, skip_entry, ref))

        # Hybrid Q1 rule for cut/standalone `last` targets: when approved Cast + Location sheets (or a rendered
        # same-scene predecessor video anchor) already supply visual identity & setting, omit the clip's own
        # opening guide X from pixel refs so image generators do not copy X's pose/composition. When sheets are
        # absent, keep X as a secondary continuity ref paired with the N-second end-state prompt & VL filter.
        has_location_sheet = any(_ref_role_kinds(r) & {'location', 'scene_layout'} for r in refs)
        has_prior_same_scene_video = (
            not plan.get('new_scene')
            and any(
                src.get('kind') == 'video_frame'
                and src.get('box') != index
                and src.get('scope', 'full') != 'subject_only'
                for src, _, _ in prepared_candidates
            )
        )
        story_box = parsed.story[index] if index < len(parsed.story) else {}
        schedule = story_box.get('schedule') or {}
        bible_by_id = {
            e['id']: e
            for e in (parsed.bible or {}).get('entities', [])
            if isinstance(e, dict) and e.get('id')
        }
        scheduled_chars = [
            eid for eid in (schedule.get('entities') or ())
            if (bible_by_id.get(eid) or {}).get('kind') == 'character'
        ]
        for eid in (story_box.get('cast') or {}).values():
            if (bible_by_id.get(eid) or {}).get('kind') == 'character' and eid not in scheduled_chars:
                scheduled_chars.append(eid)
        if scheduled_chars:
            covered_chars = {
                str(r.get('asset_key', '')).split(':')[1]
                for r in refs
                if str(r.get('asset_key', '')).startswith('entity:') and (_ref_role_kinds(r) & {'identity', 'appearance'})
            }
            has_cast_coverage = (
                all(eid in covered_chars for eid in scheduled_chars)
                if covered_chars
                else any(_ref_role_kinds(r) & {'identity', 'appearance'} for r in refs)
            )
        else:
            has_cast_coverage = True
        omit_same_clip_opening = (
            target_kind == 'last'
            and ((has_location_sheet and has_cast_coverage) or has_prior_same_scene_video)
        )
        if omit_same_clip_opening:
            filtered_candidates = []
            for src, skip_entry, ref in prepared_candidates:
                if src.get('same_clip'):
                    skipped.append({**skip_entry, 'reason': 'omitted_same_clip_opening'})
                else:
                    filtered_candidates.append((src, skip_entry, ref))
            prepared_candidates = filtered_candidates

        # On same-scene cuts with ready rendered video frames, rendered video supersedes redundant pre-viz
        # location/scene_layout sheets (while keeping explicit @mentions, identity/cast, prop, and blocking maps).
        has_same_scene_video = (
            not plan.get('new_scene')
            and (type(limit) is not int or limit > 0)
            and any(
                src.get('kind') == 'video_frame' and src.get('scope', 'full') != 'subject_only'
                for src, _, _ in prepared_candidates
            )
        )
        if has_same_scene_video:
            explicit_slots = _explicit_prompt_slots(body.get('prompt', ''))
            kept_refs, dropped_refs = [], []
            for existing_ref in refs:
                if _is_superseded_location_sheet(existing_ref, explicit_slots):
                    dropped_refs.append(existing_ref)
                else:
                    kept_refs.append(existing_ref)
            if dropped_refs:
                kept_keys = {_ref_dedup_key(r) for r in kept_refs}
                can_fit = (type(limit) is not int) or (limit - len(kept_keys) > 0)
                if can_fit:
                    refs = kept_refs
                    for dropped in dropped_refs:
                        entry = {
                            'roles': list(dropped.get('roles') or []),
                            'reason': 'superseded_by_video_continuity',
                        }
                        if dropped.get('slot'):
                            entry['slot'] = dropped['slot']
                        if dropped.get('asset_key'):
                            entry['asset_key'] = dropped['asset_key']
                        superseded_sheets.append(entry)

        existing_keys = {_ref_dedup_key(ref) for ref in refs}
        remaining = max(0, limit - len(existing_keys)) if type(limit) is int else 2
        added = 0
        for src, skip_entry, ref in prepared_candidates:
            dedup_key = _ref_dedup_key(ref)
            if dedup_key in existing_keys:
                refs.append(ref)
                continue
            if added >= 2:
                skipped.append({**skip_entry, 'reason': 'max_continuity_refs'})
                continue
            if added >= remaining:
                skipped.append({**skip_entry, 'reason': 'capacity'})
                continue
            existing_keys.add(dedup_key)
            refs.append(ref)
            added += 1
    request_payload = dict(body, frame=frame)
    if patch_mask_ref is not None:
        request_payload['_patch_mask_ref'] = patch_mask_ref
    request_payload['_continuity'] = {
        'plan': plan,
        'vl_summary': vl_summary,
        'conflicting_phrases': vl_conflicts,
        'skipped': skipped,
        'superseded_sheets': superseded_sheets,
        'target_kind': target_kind,
        'duration_s': body.get('_duration_s'),
    }
    return image_recipe.prepare(body['recipe'], body['workflow'], request_payload, refs)
