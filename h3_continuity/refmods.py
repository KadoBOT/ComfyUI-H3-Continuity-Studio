"""Optional integration with the installed H3 RefMod numbered encoder."""

import json
import math
import os
import sys
import threading
from collections import OrderedDict

from PIL import Image, UnidentifiedImageError

_META_CACHE = OrderedDict()
_META_CACHE_LOCK = threading.Lock()
_META_CACHE_MAX = 256


def _safe_stat(path):
    try:
        st = os.stat(path)
        return (path, st.st_mtime_ns, st.st_size, st.st_ctime_ns, st.st_ino)
    except OSError:
        return None


def _hashable(value):
    if value is None or isinstance(value, (bool, int, float, str, bytes)):
        return value
    if isinstance(value, (list, tuple)):
        return tuple(_hashable(item) for item in value)
    return json.dumps(value, sort_keys=True, default=repr)


def _read_meta_cached(path, pack):
    disk = tuple(item for item in (
        _safe_stat(path),
        _safe_stat(path + ".safetensors"),
        _safe_stat(path + ".json"),
    ) if item is not None)
    stamp = pack._file_stamp(path) if hasattr(pack, "_file_stamp") else None
    if not disk and stamp is None:
        return pack.read_refmod_meta(path), stamp
    reader = getattr(pack.read_refmod_meta, "__func__", pack.read_refmod_meta)
    key = (id(pack), id(reader), path, disk, _hashable(stamp))
    with _META_CACHE_LOCK:
        if key in _META_CACHE:
            _META_CACHE.move_to_end(key)
            return _META_CACHE[key], stamp
    meta = pack.read_refmod_meta(path)
    with _META_CACHE_LOCK:
        _META_CACHE[key] = meta
        _META_CACHE.move_to_end(key)
        while len(_META_CACHE) > _META_CACHE_MAX:
            _META_CACHE.popitem(last=False)
    return meta, stamp


def backend():
    import nodes
    loader = nodes.NODE_CLASS_MAPPINGS.get("MiniMaxH3RefModsLoader")
    encoder = nodes.NODE_CLASS_MAPPINGS.get("MiniMaxH3RefModTextEncode")
    if loader is None or encoder is None:
        raise ValueError("H3 Timeline: install ComfyUI-MiniMaxH3Mod with the numbered RefMod encoder")
    return sys.modules[loader.__module__], sys.modules[encoder.__module__]


def _validate_mod_name(name):
    if not isinstance(name, str) or not name or "\x00" in name:
        raise ValueError("H3 Timeline: invalid RefMod name")
    if name.startswith(("/", "\\")) or os.path.isabs(name):
        raise ValueError(f"H3 Timeline: invalid RefMod name {name!r}")
    if len(name) >= 2 and name[1] == ":" and name[0].isalpha():
        raise ValueError(f"H3 Timeline: invalid RefMod name {name!r}")
    parts = name.replace("\\", "/").split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"H3 Timeline: invalid RefMod name {name!r}")
    return name


def find_mod_path(name, pack, *, require_listed=True):
    name = _validate_mod_name(name)
    if require_listed:
        list_names = getattr(pack, "_list_mod_names", None)
        if not callable(list_names):
            raise ValueError("H3 Timeline: RefMod backend does not support listing mods")
        if name not in set(list_names()):
            raise ValueError(f"H3 Timeline: unknown RefMod {name!r}")
    path = pack._find_mod_path(name)
    if not isinstance(path, str) or not path:
        raise ValueError(f"H3 Timeline: unknown RefMod {name!r}")
    return path


def metadata(ref, pack, *, _with_stamp=False):
    path = find_mod_path(ref["name"], pack, require_listed=hasattr(pack, "_list_mod_names"))
    meta, stamp = _read_meta_cached(path, pack)
    member = ref.get("member", -1)
    if not isinstance(meta, dict):
        raise ValueError(f"H3 Timeline: RefMod {ref['name']} has no metadata")
    if meta.get("kind") == "bundle":
        members = pack.bundle_members(meta)
        if not 0 <= member < len(members):
            raise ValueError(f"H3 Timeline: choose a member of RefMod {ref['name']}")
        meta = members[member]
    elif member != -1:
        raise ValueError(f"H3 Timeline: RefMod {ref['name']} is no longer a bundle; select it again")
    if meta.get("kind") not in ("image", "video", "audio"):
        raise ValueError(f"H3 Timeline: unsupported RefMod type in {ref['name']}")
    return (path, meta, stamp) if _with_stamp else (path, meta)


def resolve(timeline, images=(), audios=()):
    active = [ref for ref in timeline.refmods if ref["slot"] not in timeline.disabled_refs and ref.get("strength", 1) > 0]
    if not active:
        return
    pack, _ = backend()
    for ref in active:
        if ref["slot"] in images or ref["slot"] in audios:
            raise ValueError(f"H3 Timeline: {ref['slot']} has both an input and a RefMod; disconnect the input or remove the RefMod")
        path, meta, stamp = metadata(ref, pack, _with_stamp=True)
        ref["kind"] = meta["kind"]
        if (meta["kind"] == "audio") != ref["slot"].startswith("audio"):
            raise ValueError(f"H3 Timeline: RefMod {ref['name']} has changed type; select a matching slot")
        ref["title"] = meta.get("name") or ref["name"]
        ref["saved_description"] = str(meta.get("description") or "")
        ref["stamp"] = stamp if stamp is not None else pack._file_stamp(path)
    if hasattr(timeline, "clear_cache"):
        timeline.clear_cache()


def thumbnail(path):
    # Only explicit neighboring previews; browsing the library never decodes latents.
    if not isinstance(path, str) or not path:
        return None
    safetensors_path = os.path.realpath(path + ".safetensors")
    if not os.path.isfile(safetensors_path) or not os.path.normcase(safetensors_path).endswith(".safetensors"):
        return None
    expected_dir = os.path.normcase(os.path.dirname(safetensors_path))
    expected_stem = os.path.basename(safetensors_path)[:-len(".safetensors")]
    if not expected_stem:
        return None
    for suffix in (".preview.png", ".png", ".jpg", ".jpeg", ".webp"):
        candidate = os.path.realpath(path + suffix)
        if not os.path.isfile(candidate):
            continue
        if (
            os.path.normcase(os.path.dirname(candidate)) != expected_dir
            or os.path.normcase(os.path.basename(candidate)) != os.path.normcase(expected_stem + suffix)
        ):
            continue
        try:
            with Image.open(candidate) as image:
                image.verify()
            return candidate
        except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
            pass
    return None


def library():
    pack, _ = backend()
    entries = []
    for name in pack._list_mod_names():
        path = pack._find_mod_path(name)
        meta = pack.read_refmod_meta(path)
        if not isinstance(meta, dict):
            continue
        members = enumerate(pack.bundle_members(meta)) if meta.get("kind") == "bundle" else [(-1, meta)]
        preview = thumbnail(path)
        for member, item in members:
            entries.append({"name": name, "member": member, "kind": item["kind"],
                            "title": item.get("name") or name, "description": item.get("description") or "",
                            "thumbnail": bool(preview)})
    return entries


def load(refs):
    pack, _ = backend()
    loaded = []
    for ref in refs:
        member = ref.get("member", -1)
        if member < 0:
            mod = pack._load_mod(ref["name"])
        else:
            components = pack._load_components(ref["name"], 1, {"components_1": "Audio" if ref["kind"] == "audio" else "Visual"})
            mod = next(mod for mod, _ in components if mod.bundle_index == member)
        loaded.append((mod, ref.get("strength", 1)))
    return loaded


class ReferenceClip:
    """Append saved-reference presentation to the core node's ordinary references."""

    def __init__(self, clip, items):
        self.clip, self.items = clip, items

    def tokenize(self, prompt, minimax_ref_items=None, images=None):
        items = list(minimax_ref_items or []) or [{"type": "image", "data": image} for image in (images or [])]
        return self.clip.tokenize(prompt, minimax_ref_items=items + self.items)

    def encode_from_tokens_scheduled(self, tokens):
        result = self.clip.encode_from_tokens_scheduled(tokens)
        if any("minimax_token_tags" not in meta for _, meta in result):
            raise ValueError("H3 Timeline: saved references need an H3-compatible CLIP returning minimax_token_tags")
        return result


def prepare_references(prompt, mods, vae, reference_fps=24.0):
    """Present loaded RefMods as (items, blocks), whether or not the installed backend exports the helper.

    ComfyUI-MiniMaxH3Mod 0.2.x keeps this logic inside MiniMaxH3RefModTextEncode.encode(), so the same
    steps run here: skip zero strength, decode the weakened latent the DiT receives, sample video at 2 fps."""
    native = getattr(prompt, "prepare_references", None)
    if native is not None:
        return native(mods, vae)
    active = []
    for mod, strength in mods:
        if not math.isfinite(strength) or not 0 <= strength <= 1:
            raise ValueError("H3 Timeline: RefMod strength must be between 0 and 1")
        if strength > 0:
            active.append((mod, strength))
    if vae is None and any(mod.kind != "audio" for mod, _ in active):
        raise ValueError("H3 Timeline: connect the H3 video VAE to use visual RefMods")
    items, blocks = [], []
    for mod, strength in active:
        block = mod.ref_block(strength)
        block["refmod"] = True
        kind = block["kind"]
        item = {"type": kind}
        if kind != "audio":
            pixels = vae.decode(block["latent"])
            if pixels.ndim == 5 and pixels.shape[0] == 1:
                pixels = pixels[0]
            if pixels.ndim != 4 or pixels.shape[-1] != 3 or pixels.shape[0] < 1:
                raise ValueError(f"H3 Timeline: the H3 video VAE must decode RefMods to frames of height, width and 3 channels; got {tuple(pixels.shape)}")
            if kind == "image":
                item["data"] = pixels[:1].cpu().clone()
            else:
                times = [i / 2 for i in range(math.ceil(pixels.shape[0] * 2 / reference_fps))]
                indices = [min(round(t * reference_fps), pixels.shape[0] - 1) for t in times]
                item["data"] = pixels[indices].cpu()
                item["timestamps"] = times
        items.append(item)
        blocks.append(block)
    return items, blocks


def prepare(clip, vae, refs):
    _, prompt = backend()
    items, blocks = prepare_references(prompt, load(refs), vae)
    return ReferenceClip(clip, items), blocks
