"""Saved image guides and appearance plates for H3 renders. The user supplies every picture; nothing here generates one."""

import re

from . import conditioning, stills, studio_pictures, timed_text, timeline as rules


def load_image(image):
    import nodes
    relative = rules.preview_file(image)
    stills.file_path(image)
    return nodes.LoadImage().load_image(relative + " [output]")[0]


def resolve_patch_guide_path(image) -> str:
    """Resolve a keyframe patch guide still descriptor to a verified local path inside output/h3_previews or ComfyUI folders."""
    if not isinstance(image, dict):
        raise ValueError("H3 Timeline: keyframe guide image must be a file descriptor object")
    raw_subfolder = image.get("subfolder")
    if (
        image.get("type") == "output"
        and isinstance(raw_subfolder, str)
        and not raw_subfolder.startswith(("/", "\\"))
        and raw_subfolder.strip("/\\") == "h3_previews"
    ):
        return stills.file_path({**image, "subfolder": "h3_previews"})
    rules.picture_file(image)
    subfolder = image.get("subfolder", "")
    parts = [part for part in re.split(r"[\\/]", subfolder) if part]
    if (
        subfolder.startswith(("/", "\\"))
        or ":" in subfolder
        or "\x00" in subfolder
        or ".." in parts
    ):
        raise ValueError("H3 Timeline: keyframe guide image subfolder must stay inside its ComfyUI folder")
    found = studio_pictures.path(image)
    if found is None:
        raise ValueError(
            f"H3 Timeline: keyframe guide image {image['filename']!r} is missing "
            f"from ComfyUI's {image['type']} folder"
        )
    return found


def load_patch_guide_image(image):
    """Load a keyframe patch's guide still from either `output/h3_previews/*.png` or a Studio `pictures/` file."""
    if not isinstance(image, dict):
        raise ValueError("H3 Timeline: keyframe guide image must be a file descriptor object")
    raw_subfolder = image.get("subfolder")
    if (
        image.get("type") == "output"
        and isinstance(raw_subfolder, str)
        and not raw_subfolder.startswith(("/", "\\"))
        and raw_subfolder.strip("/\\") == "h3_previews"
    ):
        return load_image({**image, "subfolder": "h3_previews"})
    rules.picture_file(image)
    subfolder = image.get("subfolder", "")
    parts = [part for part in re.split(r"[\\/]", subfolder) if part]
    if (
        subfolder.startswith(("/", "\\"))
        or ":" in subfolder
        or "\x00" in subfolder
        or ".." in parts
    ):
        raise ValueError("H3 Timeline: keyframe guide image subfolder must stay inside its ComfyUI folder")
    if studio_pictures.path(image) is None:
        raise ValueError(
            f"H3 Timeline: keyframe guide image {image['filename']!r} is missing "
            f"from ComfyUI's {image['type']} folder"
        )
    import nodes
    name = "/".join((*parts, image["filename"]))
    return nodes.LoadImage().load_image(f"{name} [{image['type']}]")[0]


def resolve_patch_mask_path(image) -> str:
    """Resolve a patch spatial_mask PNG descriptor to a verified local path inside output/h3_previews or ComfyUI folders."""
    if not isinstance(image, dict):
        raise ValueError("H3 Timeline: spatial mask file must be a file descriptor object")
    raw_subfolder = image.get("subfolder")
    if (
        image.get("type") == "output"
        and isinstance(raw_subfolder, str)
        and not raw_subfolder.startswith(("/", "\\"))
        and raw_subfolder.strip("/\\") == "h3_previews"
    ):
        return stills.file_path({**image, "subfolder": "h3_previews"})
    rules.picture_file(image)
    subfolder = image.get("subfolder", "")
    parts = [part for part in re.split(r"[\\/]", subfolder) if part]
    if (
        subfolder.startswith(("/", "\\"))
        or ":" in subfolder
        or "\x00" in subfolder
        or ".." in parts
    ):
        raise ValueError("H3 Timeline: spatial mask subfolder must stay inside its ComfyUI folder")
    if not str(image.get("filename", "")).lower().endswith(".png"):
        raise ValueError("H3 Timeline: spatial mask must be a PNG image")
    found = studio_pictures.path(image)
    if found is None:
        raise ValueError(
            f"H3 Timeline: spatial mask {image['filename']!r} is missing "
            f"from ComfyUI's {image['type']} folder"
        )
    return found


def plate_images(timeline, index, images, frame=0, context=39):
    slots = rules.box_slots(timeline, index, context)
    replacements = rules.effective_plates(timeline, index, frame)
    result = dict(images)
    for slot, plate in replacements.items():
        if slot in slots.references and slot not in (slots.first, slots.last):
            timed_text.check_anchor(plate["image"], rules.frame_text(timeline, index, frame, context), f"plate {plate['id']}")
            result[slot] = load_image(plate["image"])
    return result


def add_guides(positive, latent, vae, guides):
    core = conditioning._core()
    for frame, image in guides:
        pixels = load_image(image)
        # An accepted preview takes precedence over a manual guide at this same frame.
        positive = [[embedding, {**meta, "minimax_keyframes": [
            kf for kf in meta.get("minimax_keyframes", []) if kf["resolved_frame_index"] != frame]}]
            for embedding, meta in positive]
        positive = core.MiniMaxH3AddGuide.execute(positive, latent, frame, vae=vae, image=pixels).args[0]
    return positive
