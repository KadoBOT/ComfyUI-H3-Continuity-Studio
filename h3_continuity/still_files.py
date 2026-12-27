"""Leaf still-image file path, import, pin, and scene-anchor validation helpers.

Extracted from ``stills.py`` and ``still_scene.py`` so ``shot_preview``,
``still_continuity``, ``reference_assets``, and ``timeline_core.parse`` can
resolve saved preview files and validate scene anchors without importing
``stills.py``.
"""

import copy
import hashlib
import io
import os
import re
import stat as stat_mod
from collections import OrderedDict
from pathlib import Path
from threading import Lock

import folder_paths
from PIL import Image, ImageOps, UnidentifiedImageError

from . import reference_replacements
from .timeline_core import primitives as rules

_imports = OrderedDict()
_imports_lock = Lock()

_pin_cache = OrderedDict()
_pin_cache_lock = Lock()
_PIN_CACHE_MAX = 512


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


def _contained(root, *parts):
    root = os.path.realpath(root)
    path = os.path.realpath(os.path.join(root, *parts))
    if not folder_paths.is_within_directory(root, path):
        raise ValueError('H3 still source must stay inside its sequence folder')
    return path


def _is_reparse_or_link(st):
    return stat_mod.S_ISLNK(st.st_mode) or getattr(st, 'st_reparse_tag', 0) != 0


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


def validate_scene_anchors(value):
    if not isinstance(value, dict) or value.get('version') != 1 or not isinstance(value.get('anchors'), list):
        raise ValueError('Timeline scene anchor contract is invalid')
    scenes = set()
    for anchor in value['anchors']:
        if (not isinstance(anchor, dict) or not isinstance(anchor.get('box'), str) or not isinstance(anchor.get('scene'), str)
                or not re.fullmatch('[a-f0-9]{64}', str(anchor.get('sha256', ''))) or type(anchor.get('revision')) is not int
                or anchor['revision'] < 1 or not isinstance(anchor.get('target'), dict)
                or anchor['target'].get('kind') not in ('first', 'last', 'shot')):
            raise ValueError('Timeline scene anchor identity or hash is invalid')
        rules.preview_file(anchor.get('file'))
        if anchor['scene'] in scenes:
            raise ValueError('Timeline has duplicate scene anchors')
        scenes.add(anchor['scene'])
    return value


def scene_start(parsed, index):
    while index > 0 and not parsed.boxes[index].new_scene:
        index -= 1
    return parsed.boxes[index].id
