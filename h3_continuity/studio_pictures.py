"""Studio pictures: files the user uploaded into the Timeline, loaded with ComfyUI's own Load Image code."""
import ntpath
import os

from . import scene_maps, timeline as rules

_ANNOTATED_FOLDERS = (
    ("[output]", "output"),
    ("[input]", "input"),
    ("[temp]", "temp"),
)


def _annotated_folder_type(name: str) -> tuple[str, str]:
    """Return (relative_name, folder_type) matching ComfyUI's folder_paths.annotated_filepath."""
    for suffix, folder_type in _ANNOTATED_FOLDERS:
        if name.endswith(suffix):
            return name[:-(len(suffix) + 1)], folder_type
    return name, "input"


def _folder_directory(folder_paths_mod, folder_type: str) -> str | None:
    getter = getattr(folder_paths_mod, f"get_{folder_type}_directory", None)
    if callable(getter):
        return getter()
    by_type = getattr(folder_paths_mod, "get_directory_by_type", None)
    if callable(by_type):
        return by_type(folder_type)
    return None


def resolve_annotated_image_path(annotated, *, allowed_types=("input", "output", "temp")) -> str | None:
    """Resolve a ComfyUI annotated image name and enforce containment inside its selected base directory."""
    if not isinstance(annotated, str) or "\x00" in annotated:
        return None
    raw = annotated.strip()
    if not raw:
        return None
    rel, folder_type = _annotated_folder_type(raw)
    if folder_type not in allowed_types:
        return None
    if not rel or os.path.isabs(rel) or ntpath.isabs(rel) or bool(ntpath.splitdrive(rel)[0]):
        return None

    import folder_paths

    base_dir = _folder_directory(folder_paths, folder_type)
    if not isinstance(base_dir, str) or not base_dir or "\x00" in base_dir:
        return None
    try:
        candidate = folder_paths.get_annotated_filepath(raw)
    except (TypeError, ValueError, OSError):
        return None
    if not isinstance(candidate, str) or not candidate or "\x00" in candidate:
        return None

    allowed_root = os.path.realpath(base_dir)
    real_target = os.path.realpath(candidate)
    try:
        if os.path.commonpath([allowed_root, real_target]) != allowed_root:
            return None
    except ValueError:
        return None
    if real_target == allowed_root:
        return None
    return real_target if os.path.isfile(real_target) else None


def used(timeline, index):
    """The Studio pictures box `index` sends to H3, in slot order: its mentions and its first and last frames.
    `box_slots` already leaves disabled pictures out."""
    slots = rules.box_slots(timeline, index)
    names = {*slots.references, slots.first, slots.last}
    return sorted((picture for picture in timeline.pictures if picture["slot"] in names
                   and picture['slot'] not in timeline.reference_replacements),
                  key=lambda picture: rules.slot_number(picture["slot"]))


def path(file):
    """The file's path inside its ComfyUI folder, or None when the file is missing."""
    import folder_paths
    rules.picture_file(file)
    root = os.path.realpath(folder_paths.get_directory_by_type(file["type"]))
    found = os.path.realpath(os.path.join(root, file.get("subfolder", ""), file["filename"]))
    if not folder_paths.is_within_directory(root, found):
        raise ValueError("H3 Timeline: a Studio picture must stay inside its ComfyUI folder")
    return found if os.path.isfile(found) else None


def load(timeline, index, loaded):
    """{slot: IMAGE} of the Studio pictures box `index` uses; `loaded` keeps each file read once per run."""
    import nodes
    pictures = used(timeline, index)
    for picture in pictures:
        slot, file = picture["slot"], picture["file"]
        if slot in loaded:
            continue
        if picture.get("scene_map"):
            scene_maps.ensure(picture)
        if path(file) is None:
            raise ValueError(f"H3 Timeline: box {index + 1} uses @{slot} ({file['filename']}), but the file is missing "
                             f"from ComfyUI's {file['type']} folder")
        name = "/".join(part for part in (file.get("subfolder", ""), file["filename"]) if part)
        loaded[slot] = nodes.LoadImage().load_image(f"{name} [{file['type']}]")[0]
    return {picture["slot"]: loaded[picture["slot"]] for picture in pictures}


def load_slots(timeline, slots, loaded, *, label="patch"):
    """{slot: IMAGE} for enabled, non-replaced Studio pictures whose slot is in `slots`."""
    import nodes
    wanted = set(slots)
    pictures = sorted(
        (
            picture for picture in timeline.pictures
            if picture["slot"] in wanted
            and not rules.reference_disabled(picture["slot"], timeline.disabled_refs)
            and picture["slot"] not in timeline.reference_replacements
        ),
        key=lambda picture: rules.slot_number(picture["slot"]),
    )
    for picture in pictures:
        slot, file = picture["slot"], picture["file"]
        if slot in loaded:
            continue
        if picture.get("scene_map"):
            scene_maps.ensure(picture)
        if path(file) is None:
            raise ValueError(
                f"H3 Timeline: {label} uses @{slot} ({file['filename']}), but the file is missing "
                f"from ComfyUI's {file['type']} folder"
            )
        name = "/".join(part for part in (file.get("subfolder", ""), file["filename"]) if part)
        loaded[slot] = nodes.LoadImage().load_image(f"{name} [{file['type']}]")[0]
    return {picture["slot"]: loaded[picture["slot"]] for picture in pictures}


def fingerprint(timeline):
    """(slot, path, mtime, size) of each enabled Studio picture for ComfyUI's cache key; a missing file has None."""
    stamps = []
    for picture in timeline.pictures:
        if picture["slot"] in timeline.disabled_refs or picture['slot'] in timeline.reference_replacements:
            continue
        if picture.get("scene_map"):
            try:
                scene_maps.ensure(picture)
            except ValueError:
                pass  # load() raises with the clip and file named; the fingerprint only records the file is missing.
        found = path(picture["file"])
        stat = os.stat(found) if found else None
        stamps.append((picture["slot"], found, stat.st_mtime_ns if stat else None, stat.st_size if stat else None))
    return stamps
