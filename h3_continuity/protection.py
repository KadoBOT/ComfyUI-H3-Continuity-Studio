"""Native H3 continuation protection; public techniques credited in the long-chain guide."""

import copy
import math
import os
import threading
import weakref
from dataclasses import is_dataclass, replace
from typing import NamedTuple

import torch
import torch.nn.functional as F

from . import anchor_bank, continuity_resolution, disk_cache, latents, store, take_resolution, timeline, timing, validation
from .vram_guards import pause_malloc_graph

_pause_malloc_graph = pause_malloc_graph

METHOD = 'h3c-continuity-protection-v1'
WHO = 'H3 Continuity Protection'
RECEIPT_KEY = '_h3c_protection_receipt'
PRE_AUG_DENOISE_MASK_KEY = 'h3c_pre_aug_denoise_mask'
# H3 blocks that Geiru Context Suite reports as carrying brightness; its finding, not our measurement.
LIGHTING_BLOCKS = '31-33, 36-44, 47'
FEATURE_GUARD_BLOCKS = (26, 29, 32, 35, 38, 41, 44, 47)
FEATURE_GUARD_RATE = 0.045
FEATURE_GUARD_MIN_RETAIN = 0.85
FEATURE_GUARD_SEAM_TAPER = 0.65
DEFAULT_FEATURE_GUARD = 0.55
DEFAULT_TAIL_NOISE_AUG = 0.0
MAX_TAIL_NOISE_AUG = 0.30
TAIL_NOISE_STEP_CAP = 0.45
TAIL_NOISE_OLDEST_MULT = 1.80
TAIL_NOISE_SEAM_MULT = 0.20
DEFAULT_STRENGTH = 0.70
REF_STRENGTH_MULTIPLIER = 1.5
SHORT_REF_TOKENS = 2
SHORT_REF_MEAN_CAP = 0.25
TAIL_ANCHOR_TOKENS = 12
CARRIED_TAIL_TOKENS = 5
SEAM_FEATHER_TOKENS = 8
SEAM_RAMP_TOKENS = 2
ROOT_PULL_MAX_STD = 0.25
CROSS_CUT_ROOT_DAMP = 0.55
MEAN_TAIL_FLOOR = 0.85
PHASE1_STD_HEADROOM = 1.15
HF3_OVERSHOOT_RATIO = 1.00
HF3_SOFT_KNEE_HEADROOM = 0.06
HF5_OVERSHOOT_RATIO = 1.02
HF5_SOFT_KNEE_HEADROOM = 0.08
FRAMING_TAIL_TIEBREAK = 0.02
PHOTO_RIDGE_LAMBDA = 0.015
PHOTO_MAX_RGB_STEP = 0.12
PHOTO_GATE_FULL = 0.22
PHOTO_GATE_ZERO = 0.42
PHOTO_MIN_RGB_STD = 0.10
PHOTO_SHADOW_ALPHA = 0.35
PHOTO_SHADOW_MARGIN = 0.04
PHOTO_SHADOW_MAX_DY = 0.06
PHOTO_SHADOW_Y_MID = -0.50
PHOTO_SHADOW_MIN_GATE = 0.25
MODES = ('full', 'photometric', 'contrast_only', 'wavelet_ot')
CONTEXT_WINDOWS_POLICIES = ('auto', 'error')
DEFAULT_CONTEXT_WINDOW_FRAMES = 124
DEFAULT_CONTEXT_WINDOW_OVERLAP = 39

# Exact 24ch -> 3D linear RGB projection matching comfy/latent_formats.py MiniMaxH3Video ([-1, +1] range).
_H3_LATENT_RGB_FACTORS = torch.tensor([
    [-0.018555,  0.024344, -0.017536],
    [ 0.150164,  0.137244,  0.129221],
    [ 0.027367, -0.050369, -0.208606],
    [-0.000793, -0.164622, -0.323161],
    [-0.048556,  0.013970, -0.074286],
    [ 0.011740,  0.014172, -0.006906],
    [ 0.061517,  0.061212,  0.110025],
    [ 0.035321,  0.086879,  0.110059],
    [-0.017426,  0.002997,  0.035356],
    [ 0.531539,  0.548819,  0.624404],
    [-0.024968, -0.040234, -0.034302],
    [-0.032549, -0.029096, -0.017221],
    [ 0.022609,  0.020286,  0.050661],
    [-0.084001, -0.038131, -0.020805],
    [-0.018830,  0.010412,  0.061120],
    [ 0.020777,  0.011196, -0.030994],
    [-0.008390, -0.012201, -0.025687],
    [-0.013281, -0.002924,  0.006331],
    [ 0.000260,  0.001833, -0.011038],
    [ 0.105471,  0.100482,  0.132106],
    [ 0.016529,  0.015213,  0.009999],
    [-0.014015, -0.017438, -0.019134],
    [-0.033787, -0.009984, -0.019725],
    [ 0.004224,  0.017284,  0.027196],
], dtype=torch.float32)  # [24, 3]
_H3_LATENT_RGB_BIAS = torch.tensor([0.057426, -0.022078, -0.071449], dtype=torch.float32)  # [3]
_H3_RGB_RIDGE_PINV = torch.linalg.solve(
    _H3_LATENT_RGB_FACTORS.T @ _H3_LATENT_RGB_FACTORS + PHOTO_RIDGE_LAMBDA * torch.eye(3, dtype=torch.float32),
    _H3_LATENT_RGB_FACTORS.T,
)  # [3, 24]


class _PhotoDeviceConsts(NamedTuple):
    a: torch.Tensor           # [24, 3]
    bias: torch.Tensor        # [3]
    pinv: torch.Tensor        # [3, 24]
    y_weights: torch.Tensor   # [3]
    gray_ridge: torch.Tensor  # [24]
    ridge_y: torch.Tensor     # [3]
    q_15_20_80: torch.Tensor  # [3]
    q_20_80: torch.Tensor     # [2]


_PHOTO_DEVICE_CONSTS_CACHE: dict[torch.device, _PhotoDeviceConsts] = {}
_PHOTO_DEVICE_CONSTS_LOCK = threading.Lock()


def _photo_device_consts(device) -> _PhotoDeviceConsts:
    """Return cached immutable float32 photometric projection constants resident on `device`."""
    dev = device if isinstance(device, torch.device) else torch.device(device)
    if dev.type == "cuda" and dev.index is None:
        dev = torch.device("cuda", torch.cuda.current_device())
    cached = _PHOTO_DEVICE_CONSTS_CACHE.get(dev)
    if cached is not None:
        return cached
    with _PHOTO_DEVICE_CONSTS_LOCK:
        cached = _PHOTO_DEVICE_CONSTS_CACHE.get(dev)
        if cached is not None:
            return cached
        with torch.inference_mode(False), torch.no_grad():
            a = _H3_LATENT_RGB_FACTORS.detach().to(device=dev, dtype=torch.float32)
            bias = _H3_LATENT_RGB_BIAS.detach().to(device=dev, dtype=torch.float32)
            pinv = _H3_RGB_RIDGE_PINV.detach().to(device=dev, dtype=torch.float32)
            y_weights = torch.tensor([0.299, 0.587, 0.114], device=dev, dtype=torch.float32)
            gray_ridge = pinv.sum(dim=0)
            ridge_y = (pinv @ a) @ y_weights
            q_15_20_80 = torch.tensor([0.15, 0.20, 0.80], device=dev, dtype=torch.float32)
            q_20_80 = torch.tensor([0.20, 0.80], device=dev, dtype=torch.float32)
            cached = _PhotoDeviceConsts(
                a=a,
                bias=bias,
                pinv=pinv,
                y_weights=y_weights,
                gray_ridge=gray_ridge,
                ridge_y=ridge_y,
                q_15_20_80=q_15_20_80,
                q_20_80=q_20_80,
            )
            _PHOTO_DEVICE_CONSTS_CACHE[dev] = cached
        return cached


class PhaseStats(NamedTuple):
    mean: torch.Tensor
    std: torch.Tensor
    hf3_rms: torch.Tensor
    hf5_rms: torch.Tensor | None
    rgb_p95: torch.Tensor | None
    y_p15: torch.Tensor | None
    rgb_mid: torch.Tensor | None = None


def parse_blocks(text):
    blocks = set()
    for part in str(text or '').replace(';', ',').split(','):
        ends = [end.strip() for end in part.split('-')]
        if ends == ['']:
            continue
        if len(ends) > 2 or not all(end.isdigit() for end in ends):
            raise ValueError(f"{WHO}: cannot read attention blocks '{part.strip()}'; "
                             f'use numbers and ranges such as {LIGHTING_BLOCKS}.')
        blocks.update(range(min(map(int, ends)), max(map(int, ends)) + 1))
    return frozenset(blocks)


def balanced_attention(q, k, v, anchor, context, balance):
    """Re-split only the attention shared by anchor and context keys; q, k, v are [1, heads, rows, dim].

    With anchor share a and context share c of one query's attention, the anchor takes
    (a + c) * balance * a / (balance * a + c) and the context keeps the rest of a + c. Every other key
    keeps its exact share. Two marker value channels read a and c out of the ordinary attention pass.
    """
    attend = torch.nn.functional.scaled_dot_product_attention
    heads, rows, dim = q.shape[1:]
    marks = v.new_zeros(k.shape[2], 8)
    marks[anchor, 0] = 1
    marks[context, 1] = 1
    out = torch.empty(q.shape[0], rows, heads * dim, dtype=q.dtype, device=q.device)
    wide = torch.promote_types(q.dtype, torch.float32)   # shares need more than half precision
    step = max(1, heads // 4)   # heads are independent; groups bound the extra memory
    for h in range(0, heads, step):
        qs, ks, vs = (t[:, h:h + step] for t in (q, k, v))
        full = attend(qs, ks, torch.cat((vs, marks.expand(*vs.shape[:2], -1, -1)), dim=-1))
        a, c = full[..., dim:dim + 1].to(wide), full[..., dim + 1:dim + 2].to(wide)
        gain = (a + c) * balance * a / (balance * a + c).clamp_min(1e-12) - a
        moved = (attend(qs, ks[:, :, anchor], vs[:, :, anchor]).to(wide)
                 - attend(qs, ks[:, :, context], vs[:, :, context]).to(wide))
        part = (full[..., :dim].to(wide) + gain * moved).to(q.dtype)
        out[:, :, h * dim:(h + step) * dim] = part.transpose(1, 2).reshape(q.shape[0], rows, -1)
    return out


def attention_override(previous, receipt, tokens, held, balance, blocks):
    """Core optimized_attention_override: balance our own rows on the chosen blocks, otherwise defer."""
    def override(func, q, k, v, heads, mask=None, skip_reshape=False, **kwargs):
        options = kwargs.get('transformer_options') or {}
        layout = options.get('minimax_h3_layout')
        span = next(((a, z) for a, z, kind in getattr(layout, 'segments', ()) if kind == 'video'), None)
        frames = layout.signature[1] if span else 0
        # The late capstone is one extra held latent after the clip's own tokens.
        if (not receipt.windowed and options.get('context_window') is None
                and span and skip_reshape and mask is None and not kwargs.get('skip_output_reshape')
                and options.get('block_index') in blocks and k.shape[-2] == layout.seq_len
                and frames in (tokens, tokens + 1)):
            rows = (span[1] - span[0]) // frames

            def index(slots):
                return torch.cat([torch.arange(span[0] + s * rows, span[0] + (s + 1) * rows) for s in slots]).to(k.device)

            receipt.balanced += 1
            receipt.balanced_blocks.add(options['block_index'])
            with pause_malloc_graph():
                return balanced_attention(q, k, v, index([0] + [tokens] * (frames > tokens)), index(held), balance)
        if previous:
            return previous(func, q, k, v, heads, mask=mask, skip_reshape=skip_reshape, **kwargs)
        return func(q, k, v, heads, mask=mask, skip_reshape=skip_reshape, **kwargs)
    override.h3c_balance = balance
    return override


_PREFIXLESS_MODES = frozenset(('patch_prefixless', 'generative_extend_head'))


def _is_prefixless_mode(segment):
    info = getattr(segment, 'protection_source', None) or {}
    return info.get('mode') in _PREFIXLESS_MODES or info.get('has_prefix_pin') is False


_is_prefixless_patch = _is_prefixless_mode


def effective_protection_source(segment):
    return anchor_bank.resolve_segment_protection_source(segment)


def effective_protection_mode(segment, mode='full'):
    info = effective_protection_source(segment) or {}
    if mode == 'full' and info.get('cross_scene'):
        return 'photometric'
    return mode


def passthrough_reason(segment):
    record = getattr(segment, 'timeline', None) or {}
    if 'flatten' in record:
        return 'GPU flatten: latents already encoded.'
    if record.get('audio_only') or record.get('patch_kind') == 'audio_patch':
        return 'Audio-only patch: video tokens are frozen.'
    if 'replacement' in record:
        return 'Bridge, replacement or layer: no protected continuing chain.'
    info = effective_protection_source(segment) or {}
    # Chunk patches (`"patch" in record`), bridges (`"bridge" in record`), and layers (`"layer" in record`)
    # stay protected whenever a clean native scene/clip anchor is resolved.
    if 'bridge' in record or 'layer' in record:
        if info.get('status') == 'skip' or not info:
            return info.get('reason') or 'Bridge, replacement or layer: no protected continuing chain.'
        return None
    if info.get('status') == 'skip':
        return info.get('reason') or 'No protected continuing chain.'
    if (getattr(segment, 'carried_video', False) is None
            and info.get('mode') != 'cut_memory'
            and not _is_prefixless_patch(segment)):
        return 'Fresh clip: no carried chain.'
    return None


def _is_appearance_reset(box):
    return bool(box.plate_changes or (box.new_scene and not box.cut))


_selected_memory_target = anchor_bank._selected_memory_target


def _resolve_root(parsed, index, seen=None, *, entries=None):
    """Find the earliest clean scene/location root index whose visual tone/lighting owns box `index`, or None.

    Uses `anchor_bank.LocationAnchorBank` so `Scene A -> Scene B -> Scene A` (`box.cut and box.new_scene`)
    returns anchor back to Scene A's canonical first clean establishment take when matched by `schedule.place`
    (within active/compatible `look_at`), shared environment/location `@imageN` plate reference, or explicit
    cross-scene memory pin, while same-scene `memory='selected'` cuts follow their explicit target across
    intervening flashbacks or resets, and brand-new unseen locations still return `None` (`passthrough`).
    """
    if seen is not None and index in seen:
        return None
    return anchor_bank.resolve_location_root(parsed, index, entries=entries)


def _entry_is_imported(parsed, box_index, source, *, pinned=False):
    return take_resolution.entry_is_imported(parsed, box_index, source, pinned=pinned)


def _resolve_box_source(parsed, box_index, entries, folder, manifest_holder, take_index=None):
    """Resolve `(source, src_dir, is_imported, is_pinned)` for `box_index`."""
    return take_resolution.resolve_box_source(
        parsed, box_index, entries, folder, manifest_holder, take_index=take_index
    )


def _valid_fallback_candidate(parsed, cand, entries, is_done, is_cut, folder, manifest_holder, take_index=None):
    source, src_dir, is_imported, is_pinned = _resolve_box_source(
        parsed, cand, entries, folder, manifest_holder, take_index=take_index
    )
    if source is None or is_imported:
        return None
    if not is_pinned and store.box_of(source) != parsed.boxes[cand].id:
        return None
    if not is_pinned and not is_cut and not is_done(cand, source):
        return None
    if src_dir is not None and not store.has_segment_latents(src_dir, source):
        return None
    return cand, source, src_dir


def _fallback_native_root(parsed, root, index, chain, entries, is_done, is_cut, folder, manifest_holder,
                          take_index=None):
    """Scan forward from an imported/latentless `root` along its same-scene track segment to pick
    the earliest rendered native clip strictly before `index`, falling back to `index`'s own
    continuation chain (`chain[:-1]`) when no candidate is found on `root`'s track."""
    indices = timeline.track_indices(parsed, root)
    if root in indices:
        root_pos = indices.index(root)
        index_start = timeline.box_start(parsed, index) if parsed.tracks is not None else index
        for cand in indices[root_pos + 1:]:
            if cand == index:
                break
            cand_pos = timeline.box_start(parsed, cand) if parsed.tracks is not None else cand
            if cand_pos >= index_start:
                break
            cand_box = parsed.boxes[cand]
            if ((cand_box.cut and cand_box.new_scene)
                    or _is_appearance_reset(cand_box)
                    or _selected_memory_target(parsed, cand) is not None):
                break
            found = _valid_fallback_candidate(
                parsed, cand, entries, is_done, is_cut, folder, manifest_holder, take_index=take_index
            )
            if found is not None:
                return found
    if not is_cut and len(chain) >= 2:
        chain_start = chain.index(root) + 1 if root in chain else 0
        for cand in chain[chain_start:-1]:
            found = _valid_fallback_candidate(
                parsed, cand, entries, is_done, is_cut, folder, manifest_holder, take_index=take_index
            )
            if found is not None:
                return found
    return None


def source_info(parsed, index, entries, is_done, guides, ending, *, folder=None, manifest=None, take_index=None):
    """Defer optional source failures: ordinary Timeline graphs need no protection anchor."""
    from . import stacks
    if anchor_bank.is_in_chain_appearance_reset(parsed, index):
        return dict(status='skip', reason='Appearance change: resets protection root for subsequent clips.')
    chain = timeline.continuation_chain(parsed, index)
    is_cut = len(chain) < 2
    root = _resolve_root(parsed, index, entries=entries)
    if root is None:
        if _is_appearance_reset(parsed.boxes[index]):
            return dict(status='skip', reason='Appearance change: resets protection root for subsequent clips.')
        return dict(status='skip', reason='Fresh clip or track gap: no carried chain.')
    manifest_holder = [manifest]
    source, src_dir, is_imported, is_pinned = _resolve_box_source(
        parsed, root, entries, folder, manifest_holder, take_index=take_index
    )
    same_shot = (not is_cut and root in chain)
    if is_pinned:
        if source is None or (not is_imported and src_dir is not None and not store.has_segment_latents(src_dir, source)):
            return dict(status='error', reason='The chain source needs rendering before protection can run.')
    else:
        cross_cut_ready = (not is_cut and is_done(root, source)) or (
            is_cut or (src_dir is not None and store.has_segment_latents(src_dir, source))
        )
        if (not is_imported and (
                not source or store.box_of(source) != parsed.boxes[root].id
                or (same_shot and not is_done(root, source))
                or (not same_shot and (
                    not cross_cut_ready
                    or (src_dir is not None and not store.has_segment_latents(src_dir, source))
                )))):
            return dict(status='error', reason='The chain source needs rendering before protection can run.')
    if is_imported or (src_dir is not None and not store.has_segment_latents(src_dir, source)):
        fallback = _fallback_native_root(
            parsed, root, index, chain, entries, is_done, is_cut, folder, manifest_holder, take_index=take_index
        )
        if fallback is None:
            return dict(status='skip', reason='Imported clip root has no native H3 latents; protection skipped.')
        root, source, src_dir = fallback
        same_shot = (not is_cut and root in chain)
    freeze = stacks._box_freeze(parsed, root)
    freeze_source_frame = int(freeze['source_frame']) if isinstance(freeze, dict) else None
    mode = 'cut_memory' if is_cut else 'continuation'
    if is_cut:
        reason = 'Cut memory clip: anchor statistical protection active.'
    elif freeze_source_frame is not None:
        reason = 'Freeze-frame root has a single frozen anchor frame.'
    elif ending:
        reason = 'A following clip holds the ending.'
    elif timeline.is_loop_closing(parsed, index):
        reason = 'Loop to start owns the target ending pose.'
    elif guides or (timeline.continuing_follower(parsed, index) is None and parsed.boxes[index].last):
        reason = 'An authored frame guide owns the target pose.'
    else:
        reason = ''
    is_reversed = stacks._box_reverse(parsed, root)
    info = dict(status='ready', mode=mode, same_shot=same_shot,
                source=copy.deepcopy(source), context_noise=parsed.context_noise, capstone_suppressed=reason,
                reverse=is_reversed)
    if freeze_source_frame is not None:
        info['freeze_source_frame'] = freeze_source_frame
    else:
        trim_in, trim_end, base_frames = stacks._box_trim(parsed, root)
        info.update(trim_in=trim_in, trim_end=trim_end, base_frames=base_frames)
    ext_dir = take_resolution.external_source_dir(src_dir, folder)
    if ext_dir is not None:
        info['source_dir'] = ext_dir
    return info


def _has_spatial_mask(segment):
    info = getattr(segment, 'protection_source', None) or {}
    record = getattr(segment, 'timeline', None) or {}
    return bool(info.get('has_spatial_mask') or record.get('has_spatial_mask'))


def layer_source_info(parsed, index, entries, is_done=None, *, folder=None, manifest=None):
    """Build `protection_source` for a Video Layer rooted at its host clip's canonical scene root."""
    return anchor_bank.layer_source_info(parsed, index, entries, is_done=is_done, folder=folder, manifest=manifest)


def bridge_source_info(parsed, bridge_or_after, entries, is_done=None, *, folder=None, manifest=None,
                       has_carried_video=None):
    """Build `protection_source` for a Bridge (`insert`, `flf2va`, `edit`) rooted at `before`'s canonical scene root."""
    return anchor_bank.bridge_source_info(
        parsed, bridge_or_after, entries, is_done=is_done,
        folder=folder, manifest=manifest, has_carried_video=has_carried_video,
    )


def patch_source_info(parsed, index, base_entry, *, base_dir=None, folder=None, has_prefix_pin=True,
                      has_suffix_pin=False, has_spatial_mask=False):
    """Build `protection_source` for a chunk patch rooted directly at its host clip's own `seg_NNNN` latent."""
    if not has_prefix_pin and not has_suffix_pin and not has_spatial_mask:
        return dict(status='skip', reason='Near-start chunk patch has no frozen prefix, suffix, or spatial mask.')
    if not isinstance(base_entry, dict):
        return dict(status='error', reason='The base clip needs rendering before protection can run.')
    check_dir = base_dir if base_dir is not None else folder
    if (base_entry.get('imported') or (base_entry.get('timeline') or {}).get('imported')
            or base_entry.get('has_latents') is False
            or (check_dir is not None and not store.has_segment_latents(check_dir, base_entry))):
        return dict(status='skip', reason='Imported clip has no native H3 latents; protection skipped.')
    if has_suffix_pin:
        reason = 'Chunk patch holds the ending.'
    elif not has_prefix_pin and has_spatial_mask:
        reason = 'Spatial-mask chunk patch owns the layout.'
    else:
        reason = ''
    mode = 'continuation' if has_prefix_pin else 'patch_prefixless'
    info = dict(status='ready', mode=mode, same_shot=True, source=copy.deepcopy(base_entry),
                context_noise=False, capstone_suppressed=reason)
    if not has_prefix_pin:
        info['has_prefix_pin'] = False
    if has_spatial_mask:
        info['has_spatial_mask'] = True
    ext_dir = take_resolution.external_source_dir(base_dir, folder)
    if ext_dir is not None:
        info['source_dir'] = ext_dir
    return info


def generative_extend_source_info(parsed, index, prior_entry, direction, base_info=None, *,
                                  prior_dir=None, folder=None):
    """Build `protection_source` for a Generative Extend run (`head` or `tail`).

    Preserves a ready upstream scene root from `base_info` (e.g. continuing clips), falling back to
    `prior_entry` as a `same_shot=True` anchor when `base_info` returns `status='skip'` (such as
    Box 1 or a new-scene root). For `direction == 'head'`, marks the source as suffix-pinned
    (`mode='generative_extend_head'`, `has_prefix_pin=False`) with late capstone suppression.
    For `direction == 'tail'` on a same-scene cut (`mode='cut_memory'`), switches to
    `mode='continuation'` since the tail extension carries prefix video from `prior_entry`.
    """
    ge_dir = str(direction or '').strip().lower()
    if ge_dir not in ('head', 'tail'):
        raise ValueError(f"{WHO}: invalid generative extend direction {direction!r}; expected 'head' or 'tail'.")
    if isinstance(base_info, dict) and base_info.get('status') == 'ready':
        info = copy.deepcopy(base_info)
    elif isinstance(base_info, dict) and base_info.get('status') == 'error':
        return copy.deepcopy(base_info)
    else:
        if not isinstance(prior_entry, dict):
            return dict(status='skip', reason='Generative extend has no saved native take to anchor protection.')
        check_dir = prior_dir if prior_dir is not None else folder
        if (prior_entry.get('imported')
                or (prior_entry.get('timeline') or {}).get('imported')
                or prior_entry.get('has_latents') is False
                or (check_dir is not None and not store.has_segment_latents(check_dir, prior_entry))):
            return dict(status='skip', reason='Imported clip has no native H3 latents; protection skipped.')
        info = dict(
            status='ready',
            mode='continuation',
            same_shot=True,
            source=copy.deepcopy(prior_entry),
            context_noise=False if ge_dir == 'head' else bool(getattr(parsed, 'context_noise', False)),
            capstone_suppressed='',
        )
        ext_dir = take_resolution.external_source_dir(prior_dir, folder)
        if ext_dir is not None:
            info['source_dir'] = ext_dir
    if ge_dir == 'head':
        was_cut_memory = info.get('mode') == 'cut_memory'
        info['mode'] = 'generative_extend_head'
        info['has_prefix_pin'] = False
        info['context_noise'] = False
        if not info.get('capstone_suppressed') or (
            was_cut_memory and info.get('capstone_suppressed') == 'Cut memory clip: anchor statistical protection active.'
        ):
            info['capstone_suppressed'] = 'Generative head extend holds the ending.'
    elif ge_dir == 'tail' and info.get('mode') == 'cut_memory':
        info['mode'] = 'continuation'
        if info.get('capstone_suppressed') == 'Cut memory clip: anchor statistical protection active.':
            info['capstone_suppressed'] = ''
    return info


def _identity(entry):
    return take_resolution.take_identity(entry)


def _json_canonical(value):
    """Normalize JSON-compatible primitives/containers so live and disk-roundtripped dicts compare identically."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f'{WHO}: non-finite float value {value!r} is not serializable.')
        return value
    if isinstance(value, (list, tuple)):
        return [_json_canonical(item) for item in value]
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if not isinstance(k, str):
                raise TypeError(f'{WHO}: expected string key in descriptor dict, got {type(k).__qualname__}.')
            out[k] = _json_canonical(v)
        return out
    raise TypeError(f'{WHO}: unsupported value type {type(value).__qualname__} for cache serialization.')


def _is_valid_source_dir(folder, candidate):
    """Allow only `folder` itself or a subdirectory strictly inside `<folder>/takes`."""
    return take_resolution.is_valid_source_dir(folder, candidate)


def _current_source(segment, descriptor=None):
    info = segment.protection_source or {}
    if info.get('status') != 'ready':
        raise ValueError(f"{WHO}: source unavailable. {info.get('reason', 'Use a native Timeline segment.')}")
    expected = info['source']
    folder = segment.sequence.folder
    resolved = take_resolution.verify_current_take(folder, expected, hinted_dir=info.get('source_dir'))
    if resolved is None:
        raise ValueError(f'{WHO}: source take changed; prepare the Timeline again.')
    current, src_dir = resolved
    if (current.get('latent_height'), current.get('latent_width')) != tuple(d * 16 for d in segment.latent_size):
        raise ValueError(f'{WHO}: source resolution differs; render the chain at the same resolution.')
    try:
        stamp = store.latent_stamp(src_dir, current)
    except OSError as error:
        raise ValueError(f'{WHO}: source latent is unavailable: {error}') from None
    if descriptor is not None:
        expected_stamp = descriptor.get('source_stamp')
        if not isinstance(expected_stamp, (list, tuple)) or list(stamp) != list(expected_stamp):
            raise ValueError(f'{WHO}: source latent changed; prepare the Timeline again.')
    return current, stamp, src_dir


def _visible_trim(segment, source):
    """Return `(has_trim_meta, is_trimmed, trim_in, trim_end, vis_start, vis_end)` in clip-local frames."""
    from . import stacks
    info = getattr(segment, 'protection_source', None) or {}
    played = store.played_frames(source)
    if ('trim_in' not in info and 'trim_end' not in info) or stacks._patch_origin_frame(source) > 0:
        return False, False, 0, played, 0, played
    trim_in = max(0, int(info.get('trim_in') or 0))
    base_frames = int(info['base_frames']) if info.get('base_frames') is not None else played
    trim_end = base_frames if info.get('trim_end') is None else max(0, int(info['trim_end']))
    is_trimmed = trim_in > 0 or trim_end < base_frames
    if played <= 0:
        return True, is_trimmed, trim_in, trim_end, 0, 0
    vis_start = max(0, min(trim_in, played - 1))
    vis_end = max(vis_start + 1, min(trim_end, played))
    return True, is_trimmed, trim_in, trim_end, vis_start, vis_end


def _freeze_anchor_slot(segment, source, total_tok):
    """Return `(freeze_source_frame, token_slot)` for a freeze-frame root, or `(None, None)`."""
    from . import stacks
    info = getattr(segment, 'protection_source', None) or {}
    raw_frame = info.get('freeze_source_frame')
    if raw_frame is None:
        return None, None
    freeze_frame = max(0, int(raw_frame))
    if source.get('latent_is_full_clip'):
        patch_origin = 0
        patch_window = source.get('patch_window') or (source.get('timeline') or {}).get('patch_window')
        if isinstance(patch_window, dict) and patch_window.get('is_full_clip') is False:
            src_ctx = max(0, int(patch_window.get('context_frames', 0) or 0))
            total_l = int(patch_window.get('total_l') or 0) or timing.frames_for_tokens(total_tok)
            played = max(0, total_l - src_ctx)
        else:
            src_ctx = max(0, int(source.get('context_frames', 0) or 0))
            played = store.played_frames(source)
    else:
        src_ctx = max(0, int(source.get('context_frames', 0) or 0))
        patch_origin = stacks._patch_origin_frame(source)
        played = store.played_frames(source)
    local_frame = max(0, freeze_frame - patch_origin)
    if played > 0:
        local_frame = min(local_frame, played - 1)
    abs_frame = max(0, src_ctx + local_frame)
    max_slot = max(0, total_tok - 1)
    slot = next(
        (t for t in range(total_tok) if timing.frames_for_tokens(t + 1) > abs_frame),
        max_slot,
    )
    return freeze_frame, max(0, min(slot, max_slot))


def load_anchors(segment):
    source, stamp, folder = _current_source(segment)
    src_ctx = int(source.get('context_frames', 0) or 0)
    played = store.played_frames(source)
    total_tok = store.video_tokens(folder, source)
    reason = (segment.protection_source or {}).get('capstone_suppressed', '')
    freeze_frame, freeze_slot = _freeze_anchor_slot(segment, source, total_tok)
    has_trim_meta = False
    trim_in = 0
    trim_end = played
    is_reversed = False
    if freeze_frame is not None:
        front_slot = freeze_slot
        cap_slot = None
        reason = reason or 'Freeze-frame root has a single frozen anchor frame.'
    else:
        has_trim_meta, is_trimmed, trim_in, trim_end, vis_start, vis_end = _visible_trim(segment, source)
        is_reversed = bool((getattr(segment, 'protection_source', None) or {}).get('reverse', False))
        max_k = max(0, (total_tok - 1) // 5)
        if is_trimmed:
            seg_start = src_ctx + vis_start
            seg_end = src_ctx + vis_end
            k_end = min(max_k, max(0, (seg_end - 1) // 17))
            if 17 * k_end < seg_start:
                tok_order = range(total_tok - 1, -1, -1) if is_reversed else range(total_tok)
                front_slot = next(
                    (t for t in tok_order
                     if timing.frames_for_tokens(t) >= seg_start and timing.frames_for_tokens(t) < seg_end),
                    None,
                )
                if front_slot is None:
                    if is_reversed:
                        front_slot = next(
                            (t for t in range(total_tok - 1, -1, -1)
                             if timing.frames_for_tokens(t) < seg_end and timing.frames_for_tokens(t + 1) > seg_start),
                            max(0, total_tok - 1),
                        )
                    else:
                        front_slot = next(
                            (t for t in range(total_tok) if timing.frames_for_tokens(t + 1) > seg_start),
                            max(0, total_tok - 1),
                        )
                cap_slot = None
                reason = reason or 'Trimmed root span has no aligned capstone frame.'
            else:
                k_start = min(k_end, -(-seg_start // 17))
                front_slot = 5 * k_start
                cap_slot = 5 * k_end
                if is_reversed:
                    front_slot, cap_slot = cap_slot, front_slot
        else:
            delivered = src_ctx + played
            k_end = min(max_k, max(0, (delivered - 1) // 17))
            k_start = min(k_end, -(-src_ctx // 17)) if src_ctx > 0 else 0
            front_slot = 5 * k_start
            cap_slot = 5 * k_end
            if is_reversed:
                front_slot, cap_slot = cap_slot, front_slot
    front = store.load_video_window(folder, source, front_slot, 1)
    back = None if (reason or cap_slot is None) else store.load_video_window(folder, source, cap_slot, 1)
    shape = (1, 24, 1, *segment.latent_size)
    if any(tuple(v.shape) != shape or not v.is_floating_point() for v in (front, back) if v is not None):
        raise ValueError(f'{WHO}: source does not contain a compatible H3 video anchor.')
    from .disk_cache import content_digest
    if freeze_frame is not None:
        digest_payload = (front, back, ('freeze', freeze_frame))
    elif has_trim_meta:
        digest_payload = (front, back, (trim_in, trim_end))
    else:
        digest_payload = (front, back)
    if is_reversed:
        digest_payload = (*digest_payload, True)
    descriptor = dict(method=METHOD, mode=(segment.protection_source or {}).get('mode', 'continuation'),
                      source_box=store.box_of(source), source_index=source.get('index'),
                      source_stem=source['stem'], source_created=source.get('created'),
                      source_layout=(source.get('timeline') or {}).get('layout'), source_stamp=stamp,
                      source_digest=content_digest(digest_payload).hex(), context_frames=segment.context_frames,
                      capstone_suppressed=reason)
    if freeze_frame is not None:
        descriptor['freeze_source_frame'] = freeze_frame
    elif has_trim_meta:
        descriptor['trim_in'] = trim_in
        descriptor['trim_end'] = trim_end
    if _is_prefixless_patch(segment):
        descriptor['has_prefix_pin'] = False
    if is_reversed:
        descriptor['reverse'] = True
    if _has_spatial_mask(segment):
        descriptor['spatial_mask'] = True
    _current_source(segment, descriptor)
    return front, back, descriptor


def _framing_signature_rgb8(video_lat):
    """Project [1, 24, T, H, W] video latent to [T, 3, 8, 8] low-frequency 8x8 linear RGB maps (CPU, zero-VAE)."""
    z = video_lat[:1].detach().float().cpu()  # [1, 24, T, H, W]
    t, h, w = int(z.shape[2]), int(z.shape[3]), int(z.shape[4])
    rgb = torch.einsum('bcthw,cd->btdhw', z, _H3_LATENT_RGB_FACTORS) + _H3_LATENT_RGB_BIAS.view(1, 1, 3, 1, 1)
    return F.adaptive_avg_pool2d(rgb.reshape(t, 3, h, w), (8, 8))


def _is_spatially_flat_rgb8(rgb8):
    return float(rgb8.std(dim=(-2, -1), unbiased=False).max().item()) < 1e-3


def _select_framing_window(full_anc, carried_video, tail_tokens, *, seam_map=None,
                           prefer_start=False, tiebreak_rel=None):
    """Return best starting relative offset inside `full_anc` matching `carried_video`'s seam framing."""
    total = int(full_anc.shape[2])
    tail_rel = max(0, total - tail_tokens)
    if tiebreak_rel is not None:
        default_rel = max(0, min(tail_rel, int(tiebreak_rel)))
    else:
        default_rel = 0 if prefer_start else tail_rel
    if total <= tail_tokens:
        return default_rel
    if seam_map is None:
        if (carried_video is None or carried_video.ndim != 5
                or int(carried_video.shape[1]) != 24 or int(carried_video.shape[2]) <= 0):
            return default_rel
        seam_map = _framing_signature_rgb8(carried_video[:1, :, -1:])  # [1, 3, 8, 8]
    if seam_map.numel() == 0 or _is_spatially_flat_rgb8(seam_map):
        return default_rel
    seam_sig = seam_map.reshape(-1)  # [192]
    seam_norm = seam_sig.norm().clamp_min(1e-6)
    root_sigs = _framing_signature_rgb8(full_anc).reshape(total, -1)  # [total, 192]
    root_norms = root_sigs.norm(dim=-1).clamp_min(1e-6)
    cos = (root_sigs @ seam_sig) / (root_norms * seam_norm)
    l1 = (root_sigs - seam_sig.unsqueeze(0)).abs().mean(dim=-1)
    tok_scores = (cos - 0.35 * l1).tolist()

    candidates = list(range(0, tail_rel + 1, 5))
    if tail_rel not in candidates:
        candidates.append(tail_rel)
    if default_rel not in candidates:
        candidates.append(default_rel)
    best_rel = default_rel
    best_score = -1e9
    for rel in candidates:
        win_score = max(tok_scores[rel:rel + tail_tokens])
        if rel == default_rel:
            win_score += FRAMING_TAIL_TIEBREAK
        if win_score > best_score:
            best_score = win_score
            best_rel = rel
    return best_rel


def load_anchor_clip(segment, descriptor=None):
    """Load the clean anchor clip's target video latent tokens and absolute starting token index.

    For direct same-shot continuations, selects the framing-matched `TAIL_ANCHOR_TOKENS` window from
    the clean root clip via zero-VAE 8x8 RGB similarity (with deterministic fallback/tie-break to the
    exit tail); cuts and post-cut continuations use the full played anchor.
    """
    source, _, folder = _current_source(segment, descriptor)
    total_tok = store.video_tokens(folder, source)
    freeze_frame, freeze_slot = _freeze_anchor_slot(segment, source, total_tok)
    if freeze_frame is not None:
        anc_video = store.load_video_window(folder, source, freeze_slot, 1)
        if tuple(anc_video.shape) != (1, 24, 1, *segment.latent_size) or not anc_video.is_floating_point():
            raise ValueError(f'{WHO}: source does not contain a compatible H3 video anchor.')
        return anc_video, freeze_slot
    src_ctx = int(source.get('context_frames', 0) or 0)
    played = store.played_frames(source)
    _, is_trimmed, _, _, vis_start, vis_end = _visible_trim(segment, source)
    if is_trimmed:
        seg_start = src_ctx + vis_start
        seg_end = src_ctx + vis_end
        if vis_end < played:
            end_tok = max((t for t in range(1, total_tok + 1) if timing.frames_for_tokens(t) <= seg_end), default=1)
        else:
            end_tok = next((t for t in range(1, total_tok + 1) if timing.frames_for_tokens(t) >= seg_end), total_tok)
        end_tok = max(1, min(total_tok, end_tok))
        if vis_start > 0:
            grid_start = 5 * (-(-seg_start // 17))
            if grid_start < end_tok:
                anc_start = grid_start
            else:
                tok_start = next((t for t in range(0, end_tok) if timing.frames_for_tokens(t) >= seg_start), end_tok - 1)
                anc_start = min(tok_start, end_tok - 1)
        else:
            anc_start = timing.tokens_for_frames(src_ctx) if src_ctx else 0
            anc_start = min(anc_start, end_tok - 1)
        end_tok = max(anc_start + 1, min(total_tok, end_tok))
    else:
        anc_start = timing.tokens_for_frames(src_ctx) if src_ctx else 0
        delivered = src_ctx + played
        delivered_tok = next((t for t in range(1, total_tok + 1) if timing.frames_for_tokens(t) >= delivered), total_tok)
        end_tok = max(anc_start + 1, min(total_tok, delivered_tok))
    is_reversed = bool((segment.protection_source or {}).get('reverse', False))
    if (segment.protection_source or {}).get('same_shot'):
        tail_tokens = min(end_tok - anc_start, TAIL_ANCHOR_TOKENS)
        tail_start = anc_start if is_reversed else (end_tok - tail_tokens)
        carried = getattr(segment, 'carried_video', None)
        is_prefixless = carried is None and _is_prefixless_patch(segment)
        if is_prefixless:
            ending = getattr(segment, 'ending_video', None)
            can_match = (end_tok - anc_start > tail_tokens and ending is not None
                         and ending.ndim == 5 and int(ending.shape[1]) == 24 and int(ending.shape[2]) > 0)
            seam_map = _framing_signature_rgb8(ending[:1, :, :1]) if can_match else None
            if seam_map is not None and not _is_spatially_flat_rgb8(seam_map):
                full_anc = store.load_video_window(folder, source, anc_start, end_tok - anc_start)
                if full_anc.ndim != 5 or full_anc.shape[:2] != (1, 24) or tuple(full_anc.shape[3:]) != segment.latent_size:
                    raise ValueError(f'{WHO}: source does not contain a compatible H3 video anchor.')
                best_rel = _select_framing_window(full_anc, ending, tail_tokens, seam_map=seam_map, tiebreak_rel=0)
                return full_anc[:, :, best_rel:best_rel + tail_tokens], anc_start + best_rel
            end_tok = anc_start + tail_tokens
        else:
            can_match = (end_tok - anc_start > tail_tokens and carried is not None
                         and carried.ndim == 5 and int(carried.shape[1]) == 24 and int(carried.shape[2]) > 0)
            seam_map = _framing_signature_rgb8(carried[:1, :, -1:]) if can_match else None
            if seam_map is not None and not _is_spatially_flat_rgb8(seam_map):
                full_anc = store.load_video_window(folder, source, anc_start, end_tok - anc_start)
                if full_anc.ndim != 5 or full_anc.shape[:2] != (1, 24) or tuple(full_anc.shape[3:]) != segment.latent_size:
                    raise ValueError(f'{WHO}: source does not contain a compatible H3 video anchor.')
                best_rel = _select_framing_window(
                    full_anc, carried, tail_tokens, seam_map=seam_map, prefer_start=is_reversed
                )
                return full_anc[:, :, best_rel:best_rel + tail_tokens], anc_start + best_rel
            anc_start = tail_start
            end_tok = tail_start + tail_tokens
    anc_video = store.load_video_window(folder, source, anc_start, end_tok - anc_start)
    if anc_video.ndim != 5 or anc_video.shape[:2] != (1, 24) or tuple(anc_video.shape[3:]) != segment.latent_size:
        raise ValueError(f'{WHO}: source does not contain a compatible H3 video anchor.')
    return anc_video, anc_start


def prepare_latent(latent, segment, front=None):
    if (segment.protection_source or {}).get('context_noise'):
        raise ValueError(f'{WHO}: turn off the old Context noise control before using sampler-level protection.')
    video, audio = latents.split_h3_latent(latent, WHO)
    if (timing.frames_for_tokens(video.shape[2]) != segment.frames or tuple(video.shape[3:]) != segment.latent_size
            or audio.shape[:3] != (video.shape[0], 32, 2)
            or audio.shape[-1] != timing.ticks_for_frames(segment.frames)):
        raise ValueError(f'{WHO}: latent geometry does not match the native segment.')
    if front is not None and tuple(front.shape) != (1, 24, 1, *video.shape[3:]):
        raise ValueError(f'{WHO}: anchor shape does not match this latent.')

    from comfy.nested_tensor import NestedTensor
    prefixless = False
    if segment.carried_video is None:
        if (segment.protection_source or {}).get('mode') == 'cut_memory':
            masks = latent.get('noise_mask')
            if masks is not None:
                if not getattr(masks, 'is_nested', False) or len(masks.tensors) != 2:
                    raise ValueError(f'{WHO}: expected the native Timeline AV noise mask.')
                vm, am = masks.tensors
                end_tok = segment.ending_video.shape[2] if segment.ending_video is not None else 0
                end_start = video.shape[2] - end_tok
                if (tuple(vm.shape[2:]) != tuple(video.shape[2:]) or vm.shape[0] != video.shape[0]
                        or vm.shape[1] not in (1, 24) or not bool((vm[:, :, :end_start] == 1).all())
                        or (end_start < video.shape[2] and not bool((vm[:, :, end_start:] == 0).all()))):
                    raise ValueError(f'{WHO}: expected the native Timeline video noise mask.')
                if segment.ending_video is not None:
                    try:
                        matches_end = torch.equal(
                            video[:, :, -end_tok:],
                            segment.ending_video.to(video).expand_as(video[:, :, -end_tok:]),
                        )
                    except RuntimeError:
                        matches_end = False
                    if not matches_end:
                        raise ValueError(f'{WHO}: ending video does not match the native segment.')
                prepared = dict(latent, samples=NestedTensor((video.clone(), audio.clone())),
                                noise_mask=NestedTensor((vm.clone(), am.clone())))
                return prepared, None
            prepared = dict(latent, samples=NestedTensor((video.clone(), audio.clone())))
            return prepared, None
        if not _is_prefixless_patch(segment):
            raise ValueError(f'{WHO}: carried video does not match the native segment.')
        prefixless = True
        count = 0
    else:
        is_patch = 'patch' in (getattr(segment, 'timeline', None) or {})
        count = segment.carried_video.shape[2] if is_patch else timing.tokens_for_frames(segment.context_frames)
        if count <= 0 or count >= video.shape[2]:
            raise ValueError(f'{WHO}: carried length does not match this latent.')

    def same(actual, expected, label):
        try:
            matches = expected is not None and torch.equal(actual, expected.to(actual).expand_as(actual))
        except RuntimeError:
            matches = False
        if not matches:
            raise ValueError(f'{WHO}: {label} does not match the native segment.')

    soft_cfg = getattr(segment, 'soft_prefix', None)
    soft_sigma = float(getattr(soft_cfg, 'sigma', 0.0) or 0.0) if soft_cfg is not None else 0.0
    soft_eff_tail = int(getattr(soft_cfg, 'effective_tail_tokens', 0) or 0) if soft_cfg is not None else 0
    soft_micro_reg = float(getattr(soft_cfg, 'micro_reg_noise', 0.0) or 0.0) if soft_cfg is not None else 0.0
    soft_active = soft_cfg is not None and (soft_sigma > 0.0 or soft_micro_reg > 0.0) and 0 < soft_eff_tail <= count
    clean_prefix_end = count - soft_eff_tail if soft_active else count

    if not prefixless:
        if soft_active and soft_micro_reg > 0.0:
            if clean_prefix_end > 0:
                same(video[:, :, :clean_prefix_end], segment.carried_video[:, :, :clean_prefix_end], 'carried video')
        else:
            same(video[:, :, :count], segment.carried_video, 'carried video')
    if segment.carried_audio is not None:
        start = segment.carried_audio_start
        same(audio[..., start:start + segment.carried_audio.shape[-1]], segment.carried_audio, 'carried audio')
    if segment.ending_video is not None:
        if segment.ending_video.ndim != 5 or not (0 < segment.ending_video.shape[2] < video.shape[2] - count):
            raise ValueError(f'{WHO}: ending length does not match this latent.')
        same(video[:, :, -segment.ending_video.shape[2]:], segment.ending_video, 'ending video')
    if segment.ending_audio is not None:
        if segment.ending_video is None:
            raise ValueError(f'{WHO}: ending audio requires ending video.')
        start = timing.audio_tail_start(segment.frames, audio.shape[-1],
                                        timing.frames_for_tokens(segment.ending_video.shape[2]))
        same(audio[..., start:start + segment.ending_audio.shape[-1]], segment.ending_audio, 'ending audio')
    masks = latent.get('noise_mask')
    if not getattr(masks, 'is_nested', False) or len(masks.tensors) != 2:
        raise ValueError(f'{WHO}: expected the native Timeline AV noise mask.')
    vm, am = masks.tensors
    end_start = video.shape[2] - (segment.ending_video.shape[2] if segment.ending_video is not None else 0)
    edit_vm = vm[:, :, count:end_start]
    if _has_spatial_mask(segment):
        edit_mask_ok = bool(((edit_vm == 0) | (edit_vm == 1)).all())
    else:
        edit_mask_ok = bool((edit_vm == 1).all())
    if soft_active and soft_sigma > 0.0:
        clean_mask_ok = (clean_prefix_end == 0) or bool((vm[:, :, :clean_prefix_end] == 0).all())
        tail_vm = vm[:, :, clean_prefix_end:count]
        prefix_mask_ok = clean_mask_ok and bool(((tail_vm > 0.0) & (tail_vm <= soft_sigma + 1e-6)).all())
    else:
        prefix_mask_ok = (count == 0) or bool((vm[:, :, :count] == 0).all())
    if (tuple(vm.shape[2:]) != tuple(video.shape[2:]) or vm.shape[0] != video.shape[0] or vm.shape[1] not in (1, 24)
            or not prefix_mask_ok or not edit_mask_ok
            or (end_start < video.shape[2] and not bool((vm[:, :, end_start:] == 0).all()))):
        raise ValueError(f'{WHO}: expected the native Timeline video noise mask.')
    if count == 0:
        originals = None
    elif soft_active and soft_micro_reg > 0.0:
        originals = segment.carried_video.to(video).expand_as(video[:, :, :count]).clone()
    else:
        originals = video[:, :, :count].clone()
    prepared = dict(latent, samples=NestedTensor((video.clone(), audio.clone())),
                    noise_mask=NestedTensor((vm.clone(), am.clone())))
    return prepared, originals


def _split_hf(z, kernel_size=3):
    """kxk replicate-padded spatial high-pass decomposition for [B, C, T, H, W] float32 tensors."""
    b, c, t, h, w = z.shape
    k = int(kernel_size)
    p = k // 2
    flat = z.permute(0, 2, 1, 3, 4).reshape(b * t, c, h, w)
    low = F.avg_pool2d(F.pad(flat, (p, p, p, p), mode='replicate'), kernel_size=k, stride=1, padding=0)
    low = low.reshape(b, t, c, h, w).permute(0, 2, 1, 3, 4)
    return low, z - low


def _flat_mask_from_smooth(smooth, spatial_mask=None):
    """Gradient-based edge-preserving flat mask [B, 1, T, H, W]: 1.0 on flats/smooth gradients, 0.25 on edges."""
    b, _, t, _, _ = smooth.shape
    gx = F.pad(smooth[:, :, :, :, 1:] - smooth[:, :, :, :, :-1], (0, 1))
    gy = F.pad(smooth[:, :, :, 1:, :] - smooth[:, :, :, :-1, :], (0, 0, 0, 1))
    grad = torch.sqrt((gx * gx + gy * gy).mean(dim=1, keepdim=True) + 1e-8)
    if spatial_mask is None:
        g_med = grad.flatten(3).median(dim=-1).values.view(b, 1, t, 1, 1).clamp_min(1e-4)
    else:
        m = _spatial_bool_mask(spatial_mask, smooth)
        masked_grad = torch.where(m, grad, torch.full_like(grad, float('nan')))
        g_med = torch.nan_to_num(
            masked_grad.flatten(3).nanmedian(dim=-1).values,
            nan=1e-4,
        ).view(b, 1, t, 1, 1).clamp_min(1e-4)
    return 0.25 + 0.75 * torch.exp(-1.0 * (grad / g_med - 1.25).clamp_min(0.0))


def _spatial_bool_mask(spatial_mask, target):
    """Normalize binary 5D spatial mask to boolean [B, 1, T, H, W] matching `target`."""
    if spatial_mask.dtype == torch.bool:
        m = spatial_mask if spatial_mask.device == target.device else spatial_mask.to(device=target.device)
    else:
        m = (spatial_mask if spatial_mask.device == target.device else spatial_mask.to(device=target.device)) > 0.5
    if m.shape[1] > 1:
        m = m.any(dim=1, keepdim=True)
    if m.shape[0] == 1 and target.shape[0] > 1:
        m = m.expand(target.shape[0], -1, -1, -1, -1)
    if m.shape[2] == 1 and target.shape[2] > 1:
        m = m.expand(-1, -1, target.shape[2], -1, -1)
    return m


def _compute_rgb_photometric_stats_tensors(x_f, consts, spatial_mask=None, m_f_in=None):
    """Device-resident branchless helper returning (rgb_mid[3], y_p15[1], rgb_std[], y_map[B,1,T,H,W], has_active[])."""
    b, _, t_len, h, w = x_f.shape
    flat = x_f.permute(0, 2, 3, 4, 1).reshape(-1, 24)
    rgb = flat @ consts.a + consts.bias  # [N, 3]
    y_flat = rgb @ consts.y_weights  # [N]
    y_map = y_flat.view(b, t_len, h, w).unsqueeze(1)  # [B, 1, T, H, W]
    if spatial_mask is not None:
        m_flat = spatial_mask.permute(0, 2, 3, 4, 1).reshape(-1)
        m_f = m_f_in.permute(0, 2, 3, 4, 1).reshape(-1) if m_f_in is not None else m_flat.float()
        inv_m = ~m_flat
        active_count = m_f.sum()
        has_active = active_count > 0.0
        safe_count = active_count.clamp_min(1.0)
        rgb_clean = rgb.masked_fill(inv_m.unsqueeze(-1), 0.0)
        rgb_mean = rgb_clean.sum(dim=0) / safe_count  # [3]
        rgb_diff = (rgb_clean - rgb_mean) * m_f.unsqueeze(-1)
        rgb_var = (rgb_diff * rgb_diff).sum(dim=0) / safe_count  # [3]
        rgb_std_t = torch.where(
            has_active,
            torch.sqrt(rgb_var.clamp_min(0.0)).mean(),
            active_count.new_zeros(()),
        )
        y_masked = y_flat.masked_fill(inv_m, float('nan'))
        qs = torch.nanquantile(y_masked, consts.q_15_20_80)  # [3]
        y_p15 = torch.where(has_active, qs[0:1], qs.new_zeros((1,)))
        mid_mask = m_flat & (y_flat >= qs[1] - 1e-6) & (y_flat <= qs[2] + 1e-6)
        mid_f = mid_mask.float()
        mid_count = mid_f.sum()
        mid_rgb = (rgb_clean * mid_f.unsqueeze(-1)).sum(dim=0) / mid_count.clamp_min(1.0)
        rgb_mid = torch.where(mid_count > 0.0, mid_rgb, rgb_mean)
        rgb_mid = torch.where(has_active, rgb_mid, torch.zeros_like(rgb_mid))
        return rgb_mid, y_p15, rgb_std_t, y_map, has_active

    qs = torch.quantile(y_flat, consts.q_15_20_80)  # [3]
    y_p15 = qs[0:1]
    mid_mask = (y_flat >= qs[1] - 1e-6) & (y_flat <= qs[2] + 1e-6)
    mid_f = mid_mask.float()
    mid_count = mid_f.sum()
    mid_rgb = (rgb * mid_f.unsqueeze(-1)).sum(dim=0) / mid_count.clamp_min(1.0)
    rgb_mid = torch.where(mid_count > 0.0, mid_rgb, rgb.mean(dim=0))
    rgb_std_t = rgb.std(dim=0, unbiased=False).mean()
    has_active = torch.ones((), device=x_f.device, dtype=torch.bool)
    return rgb_mid, y_p15, rgb_std_t, y_map, has_active


def _compute_rgb_photometric_stats(z, spatial_mask=None):
    """Project 24ch H3 video latent into [-1, +1] linear RGB subspace -> (rgb_mid[3], y_p15[1], rgb_std).

    `rgb_mid` is the mean linear RGB over the trimmed [p20, p80] luminance band, so highlights
    (>p80, e.g. bright windows) and deep shadows (<p20) do not bias the midtone anchor.
    """
    if z is None or z.ndim != 5 or int(z.shape[1]) != 24 or z.numel() == 0:
        return None, None, 0.0
    x_f = z if z.dtype == torch.float32 else z.float()
    consts = _photo_device_consts(x_f.device)
    m_sp = _spatial_bool_mask(spatial_mask, x_f) if spatial_mask is not None else None
    rgb_mid, y_p15, rgb_std_t, _, has_active = _compute_rgb_photometric_stats_tensors(
        x_f, consts, spatial_mask=m_sp
    )
    if m_sp is not None and not bool(has_active.item()):
        return None, None, 0.0
    return rgb_mid, y_p15, float(rgb_std_t.item())


def _compute_per_token_rgb_mid_tensors(x_f, consts, spatial_mask=None, m_f_in=None):
    """Device-resident branchless helper returning (rgb_mid[T,3], rgb_std[], y_tok[T,N_tok], tok_has_active[T], m_tok)."""
    t_len = int(x_f.shape[2])
    # [B, C, T, H, W] -> [T, B*H*W, 24]
    tok_flat = x_f.permute(2, 0, 3, 4, 1).reshape(t_len, -1, 24)
    rgb = tok_flat @ consts.a + consts.bias  # [T, N_tok, 3]
    y_tok = rgb @ consts.y_weights  # [T, N_tok]
    if spatial_mask is not None:
        m_tok = spatial_mask.permute(2, 0, 3, 4, 1).reshape(t_len, -1)
        m_f = m_f_in.permute(2, 0, 3, 4, 1).reshape(t_len, -1) if m_f_in is not None else m_tok.float()
        inv_m = ~m_tok
        m_f3 = m_f.unsqueeze(-1)  # [T, N_tok, 1]
        tok_count = m_f.sum(dim=-1, keepdim=True)  # [T, 1]
        tok_has_active_2d = tok_count > 0.0  # [T, 1]
        total_count = tok_count.sum()
        safe_total = total_count.clamp_min(1.0)
        rgb_clean = rgb.masked_fill(inv_m.unsqueeze(-1), 0.0)
        rgb_mean = rgb_clean.sum(dim=(0, 1)) / safe_total  # [3]
        rgb_diff = (rgb_clean - rgb_mean) * m_f3
        rgb_var = (rgb_diff * rgb_diff).sum(dim=(0, 1)) / safe_total  # [3]
        rgb_std_t = torch.where(
            total_count > 0.0,
            torch.sqrt(rgb_var.clamp_min(0.0)).mean(),
            total_count.new_zeros(()),
        )
        y_masked = y_tok.masked_fill(inv_m, float('nan'))
        qs = torch.nanquantile(y_masked, consts.q_20_80, dim=-1)  # [2, T]
        mid_mask = m_tok & (y_tok >= qs[0].unsqueeze(-1) - 1e-6) & (y_tok <= qs[1].unsqueeze(-1) + 1e-6)  # [T, N_tok]
        mid_f = mid_mask.float()
        mid_count = mid_f.sum(dim=-1, keepdim=True)  # [T, 1]
        mid_rgb = (rgb_clean * mid_f.unsqueeze(-1)).sum(dim=1) / mid_count.clamp_min(1.0)  # [T, 3]
        fallback_rgb = rgb_clean.sum(dim=1) / tok_count.clamp_min(1.0)  # [T, 3]
        rgb_mid = torch.where(mid_count > 0.0, mid_rgb, fallback_rgb)
        rgb_mid = torch.where(tok_has_active_2d, rgb_mid, torch.zeros_like(rgb_mid))
        return rgb_mid, rgb_std_t, y_tok, tok_has_active_2d.squeeze(-1), m_tok

    rgb_std_t = rgb.reshape(-1, 3).std(dim=0, unbiased=False).mean()
    qs = torch.quantile(y_tok, consts.q_20_80, dim=-1)  # [2, T]
    mid_mask = (y_tok >= qs[0].unsqueeze(-1) - 1e-6) & (y_tok <= qs[1].unsqueeze(-1) + 1e-6)  # [T, N_tok]
    mid_f = mid_mask.float()
    count = mid_f.sum(dim=-1, keepdim=True)  # [T, 1]
    rgb_mid = (rgb * mid_f.unsqueeze(-1)).sum(dim=1) / count.clamp_min(1.0)
    rgb_mid = torch.where(count > 0.0, rgb_mid, rgb.mean(dim=1))
    tok_has_active = torch.ones((t_len,), device=x_f.device, dtype=torch.bool)
    return rgb_mid, rgb_std_t, y_tok, tok_has_active, None


def _compute_per_token_rgb_mid(x_sub, spatial_mask=None):
    """Compute per-token trimmed [p20, p80] midtone linear RGB ([T, 3]) and global rgb_std."""
    x_f = x_sub if x_sub.dtype == torch.float32 else x_sub.float()
    consts = _photo_device_consts(x_f.device)
    m_sp = _spatial_bool_mask(spatial_mask, x_f) if spatial_mask is not None else None
    rgb_mid, rgb_std_t, _, _, _ = _compute_per_token_rgb_mid_tensors(x_f, consts, spatial_mask=m_sp)
    return rgb_mid, float(rgb_std_t.item())


def _compute_per_token_rgb_photometric_targets(x_sub, spatial_mask):
    """Compute per-token trimmed [p20, p80] rgb_mid ([T, 3]) and y_p15 ([T]) strictly inside `spatial_mask`."""
    t_len = int(x_sub.shape[2])
    if t_len == 0:
        return (
            torch.zeros((0, 3), device=x_sub.device, dtype=torch.float32),
            torch.zeros((0,), device=x_sub.device, dtype=torch.float32),
        )
    x_f = x_sub if x_sub.dtype == torch.float32 else x_sub.float()
    consts = _photo_device_consts(x_f.device)
    tok_flat = x_f.permute(2, 0, 3, 4, 1).reshape(t_len, -1, 24)
    rgb = tok_flat @ consts.a + consts.bias  # [T, N_tok, 3]
    y = rgb @ consts.y_weights  # [T, N_tok]
    m_tok = _spatial_bool_mask(spatial_mask, x_f).permute(2, 0, 3, 4, 1).reshape(t_len, -1)
    tok_count = m_tok.float().sum(dim=-1, keepdim=True)  # [T, 1]
    tok_has_active = tok_count > 0.0  # [T, 1]
    rgb_clean = rgb.masked_fill(~m_tok.unsqueeze(-1), 0.0)
    y_masked = y.masked_fill(~m_tok, float('nan'))
    qs = torch.nanquantile(y_masked, consts.q_15_20_80, dim=-1)  # [3, T]
    y_p15 = torch.where(
        tok_has_active.squeeze(-1),
        qs[0],
        torch.zeros((t_len,), device=x_f.device, dtype=torch.float32),
    )
    mid_mask = m_tok & (y >= qs[1].unsqueeze(-1) - 1e-6) & (y <= qs[2].unsqueeze(-1) + 1e-6)  # [T, N_tok]
    mid_f = mid_mask.float()
    mid_count = mid_f.sum(dim=-1, keepdim=True)  # [T, 1]
    mid_rgb = (rgb_clean * mid_f.unsqueeze(-1)).sum(dim=1) / mid_count.clamp_min(1.0)  # [T, 3]
    fallback_rgb = rgb_clean.sum(dim=1) / tok_count.clamp_min(1.0)  # [T, 3]
    rgb_mid = torch.where(mid_count > 0.0, mid_rgb, fallback_rgb)
    rgb_mid = torch.where(tok_has_active, rgb_mid, torch.zeros_like(rgb_mid))
    return rgb_mid, y_p15


def _compute_phase_rgb_photometric_targets(video, spatial_mask, abs_offset=0):
    """Precompute per-phase (rgb_mid, y_p15) photometric targets strictly inside `spatial_mask`."""
    if video is None or video.ndim != 5 or int(video.shape[1]) != 24 or video.shape[2] == 0:
        return {}
    z = video.float()
    m = _spatial_bool_mask(spatial_mask, z)
    t = z.shape[2]
    p0 = [k for k in range(t) if (abs_offset + k) % 5 == 0]
    p1 = [k for k in range(t) if (abs_offset + k) % 5 != 0]
    targets = {}
    for phase, idx in ((0, p0), (1, p1)):
        if not idx:
            continue
        cur_active = m[:, :, idx]
        if not bool(cur_active.any()):
            continue
        targets[phase] = _compute_per_token_rgb_photometric_targets(z[:, :, idx], cur_active)
    return targets


def _apply_rgb_photometric_anchor(x_sub, root_mid, root_y_p15, alpha, *,
                                  ramp_sub=None, shadow_alpha=PHOTO_SHADOW_ALPHA, spatial_mask=None,
                                  spatial_mask_verified=False):
    """Anchor 3D linear RGB subspace ([-1, +1]) to trimmed [p20, p80] midtone and post-lift y_p15 shadow floor.

    Uses the Tikhonov ridge pseudoinverse so all 21 orthogonal geometry/texture/motion channels remain
    strictly untouched, applies a spatially uniform shift across (H, W), and gates smoothly to 0 across
    genuine scene/lighting shifts [0.22, 0.42]. Supports both global [3]/[1] and per-token [T, 3]/[T] targets.
    """
    if (root_mid is None or alpha <= 1e-5 or x_sub.ndim != 5
            or int(x_sub.shape[1]) != 24 or x_sub.shape[2] == 0):
        return x_sub
    b, _, t_len, h, w = x_sub.shape
    x_f = x_sub if x_sub.dtype == torch.float32 else x_sub.float()
    consts = _photo_device_consts(x_f.device)
    m_sp = _spatial_bool_mask(spatial_mask, x_f) if spatial_mask is not None else None
    m_f = m_sp.float() if m_sp is not None else None
    gate_span = max(1e-5, PHOTO_GATE_ZERO - PHOTO_GATE_FULL)
    per_token = root_mid.ndim == 2 and int(root_mid.shape[0]) == t_len and int(root_mid.shape[1]) == 3

    if per_token:
        curr_mid, rgb_std_t, y_tok, tok_has_active, m_tok = _compute_per_token_rgb_mid_tensors(
            x_f, consts, spatial_mask=m_sp, m_f_in=m_f
        )
        std_ok = rgb_std_t >= PHOTO_MIN_RGB_STD  # [] bool
        tok_active = tok_has_active & std_ok  # [T] bool
        target_mid = (
            root_mid if (root_mid.device == x_f.device and root_mid.dtype == torch.float32)
            else root_mid.to(device=x_f.device, dtype=torch.float32)
        )  # [T, 3]
        d_rgb = target_mid - curr_mid  # [T, 3]
        norm_d = d_rgb.norm(dim=-1)  # [T]
        gate = ((PHOTO_GATE_ZERO - norm_d) / gate_span).clamp(0.0, 1.0)  # [T]
        gate = torch.where(tok_active, gate, torch.zeros_like(gate))
        eff_alpha = float(alpha) * gate  # [T]

        active_shift = tok_active & (norm_d >= 1e-4) & (eff_alpha > 1e-5)  # [T] bool
        d_clamped = torch.where(
            active_shift.unsqueeze(-1),
            d_rgb.clamp(-PHOTO_MAX_RGB_STEP, PHOTO_MAX_RGB_STEP) * eff_alpha.unsqueeze(-1),
            torch.zeros_like(d_rgb),
        )  # [T, 3]
        dz = (d_clamped @ consts.pinv).transpose(0, 1).view(1, 24, t_len, 1, 1)
        step_dz = dz * ramp_sub if ramp_sub is not None else dz
        if m_f is not None:
            step_dz = step_dz * m_f
        out = x_f + step_dz

        if root_y_p15 is not None and shadow_alpha > 1e-4:
            dy_mid_vec = d_clamped @ consts.ridge_y  # [T]
            if (ramp_sub is None or (
                ramp_sub.ndim == 5 and ramp_sub.shape[0] == 1 and ramp_sub.shape[1] == 1
                and ramp_sub.shape[3] == 1 and ramp_sub.shape[4] == 1
            )):
                dy_tok = (
                    dy_mid_vec.unsqueeze(-1) * ramp_sub.view(-1, 1)
                    if ramp_sub is not None else dy_mid_vec.unsqueeze(-1)
                )
                y_post_tok = y_tok + dy_tok
                y_post = y_post_tok.view(t_len, b, 1, h, w).permute(1, 2, 0, 3, 4)
            else:
                y_map = y_tok.view(t_len, b, 1, h, w).permute(1, 2, 0, 3, 4)
                dy_mid_step = dy_mid_vec.view(1, 1, t_len, 1, 1) * ramp_sub
                if m_f is not None:
                    dy_mid_step = dy_mid_step * m_f
                y_post = y_map + dy_mid_step
                y_post_tok = y_post.permute(2, 0, 1, 3, 4).reshape(t_len, -1)
            if m_tok is not None:
                y_masked = y_post_tok.masked_fill(~m_tok, float('nan'))
                post_y_p15 = torch.nanquantile(y_masked, 0.15, dim=-1)
                post_y_p15 = torch.where(tok_has_active, post_y_p15, torch.zeros_like(post_y_p15))
            else:
                post_y_p15 = torch.quantile(y_post_tok, 0.15, dim=-1)  # [T]
            r_y15_src = (
                root_y_p15 if (root_y_p15.device == out.device and root_y_p15.dtype == torch.float32)
                else root_y_p15.to(device=out.device, dtype=torch.float32)
            )
            r_y15 = r_y15_src.flatten()
            if r_y15.numel() == 1:
                r_y15 = r_y15.expand(t_len)
            else:
                r_y15 = r_y15[:t_len]
            crush = (r_y15 - post_y_p15 - PHOTO_SHADOW_MARGIN).clamp_min(0.0)
            active_shadow = tok_active & (gate > PHOTO_SHADOW_MIN_GATE) & (crush > 0.0)
            dy = torch.where(
                active_shadow,
                (crush * float(shadow_alpha) * gate).clamp(max=PHOTO_SHADOW_MAX_DY),
                torch.zeros_like(crush),
            )  # [T]
            denom = (PHOTO_SHADOW_Y_MID - post_y_p15).clamp_min(0.50).view(1, 1, t_len, 1, 1)
            w_dark = ((PHOTO_SHADOW_Y_MID - y_post) / denom).clamp(0.0, 1.0)
            dz_gray = consts.gray_ridge.view(1, 24, 1, 1, 1) * dy.view(1, 1, t_len, 1, 1)
            delta_dark = dz_gray * w_dark
            step_dark = delta_dark * ramp_sub if ramp_sub is not None else delta_dark
            if m_f is not None:
                step_dark = step_dark * m_f
            out = out + step_dark

        out_typed = out if x_sub.dtype == torch.float32 else out.to(dtype=x_sub.dtype)
        tok_gate_mask = (gate > 0.0).view(1, 1, t_len, 1, 1)
        if m_sp is not None:
            return torch.where(m_sp & tok_gate_mask, out_typed, x_sub)
        return torch.where(tok_gate_mask, out_typed, x_sub)

    curr_mid, _, rgb_std_t, y_map, has_active = _compute_rgb_photometric_stats_tensors(
        x_f, consts, spatial_mask=m_sp, m_f_in=m_f
    )
    target_mid = (
        root_mid if (root_mid.device == x_f.device and root_mid.dtype == torch.float32)
        else root_mid.to(device=x_f.device, dtype=torch.float32)
    ).flatten()[:3]
    d_rgb = target_mid - curr_mid
    norm_d = d_rgb.norm()
    valid_global = has_active & (rgb_std_t >= PHOTO_MIN_RGB_STD) & (norm_d < PHOTO_GATE_ZERO)
    gate = ((PHOTO_GATE_ZERO - norm_d) / gate_span).clamp(0.0, 1.0)
    gate = torch.where(valid_global, gate, gate.new_zeros(()))
    eff_alpha = float(alpha) * gate

    active_shift = valid_global & (norm_d >= 1e-4) & (eff_alpha > 1e-5)
    d_clamped = torch.where(
        active_shift,
        d_rgb.clamp(-PHOTO_MAX_RGB_STEP, PHOTO_MAX_RGB_STEP) * eff_alpha,
        d_rgb.new_zeros((3,)),
    )  # [3]
    dz = (d_clamped @ consts.pinv).view(1, 24, 1, 1, 1)
    step_dz = dz * ramp_sub if ramp_sub is not None else dz
    if m_f is not None:
        step_dz = step_dz * m_f
    out = x_f + step_dz

    if root_y_p15 is not None and shadow_alpha > 1e-4:
        dy_mid = (d_clamped * consts.ridge_y).sum().view(1, 1, 1, 1, 1)
        dy_mid_step = dy_mid * ramp_sub if ramp_sub is not None else dy_mid
        if m_f is not None:
            dy_mid_step = dy_mid_step * m_f
        y_post = y_map + dy_mid_step
        if m_sp is not None:
            y_masked = y_post.masked_fill(~m_sp, float('nan')).reshape(-1)
            post_y_p15 = torch.nanquantile(y_masked, 0.15)
            post_y_p15 = torch.where(has_active, post_y_p15, post_y_p15.new_zeros(()))
        else:
            post_y_p15 = torch.quantile(y_post.reshape(-1), 0.15)
        r_y15_src = (
            root_y_p15 if (root_y_p15.device == out.device and root_y_p15.dtype == torch.float32)
            else root_y_p15.to(device=out.device, dtype=torch.float32)
        )
        r_y15 = r_y15_src.flatten()[0]
        crush = (r_y15 - post_y_p15 - PHOTO_SHADOW_MARGIN).clamp_min(0.0)
        active_shadow = valid_global & (gate > PHOTO_SHADOW_MIN_GATE) & (crush > 0.0)
        dy = torch.where(
            active_shadow,
            (crush * float(shadow_alpha) * gate).clamp(max=PHOTO_SHADOW_MAX_DY),
            crush.new_zeros(()),
        )
        denom = (PHOTO_SHADOW_Y_MID - post_y_p15).clamp_min(0.50)
        w_dark = ((PHOTO_SHADOW_Y_MID - y_post) / denom).clamp(0.0, 1.0)
        dz_gray = (dy * consts.gray_ridge).view(1, 24, 1, 1, 1)
        delta_dark = dz_gray * w_dark
        step_dark = delta_dark * ramp_sub if ramp_sub is not None else delta_dark
        if m_f is not None:
            step_dark = step_dark * m_f
        out = out + step_dark

    out_typed = out if x_sub.dtype == torch.float32 else out.to(dtype=x_sub.dtype)
    if m_sp is not None:
        return torch.where(m_sp & valid_global, out_typed, x_sub)
    return torch.where(valid_global, out_typed, x_sub)


def _weighted_hf_rms(high, flat_mask):
    w_den = flat_mask.sum(dim=(2, 3, 4), keepdim=True).clamp_min(1e-6)
    return torch.sqrt(((high * high) * flat_mask).sum(dim=(2, 3, 4), keepdim=True) / w_den).clamp_min(1e-5)


def _soft_knee_hf_damp(x, anc_hf, flat_mask, *, kernel_size, overshoot_ratio, knee_headroom, spatial_mask=None):
    """One-sided C1 tanh soft-knee HF overshoot damper weighted by flat_mask with exact per-frame mean preservation."""
    _, high = _split_hf(x, kernel_size=kernel_size)
    eff_flat = flat_mask * spatial_mask if spatial_mask is not None else flat_mask
    cur_hf = _weighted_hf_rms(high, eff_flat)
    cap = anc_hf * float(overshoot_ratio)
    excess = (cur_hf - cap).clamp_min(0.0)
    hcap = (cap * float(knee_headroom)).clamp_min(1e-5)
    target_hf = cap + hcap * torch.tanh(excess / hcap)
    raw_scale = (target_hf / cur_hf).clamp(0.0, 1.0)
    spatial_scale = 1.0 - (1.0 - raw_scale) * eff_flat
    delta = high * (spatial_scale - 1.0)
    if spatial_mask is not None:
        delta = delta * spatial_mask
        tok_count = spatial_mask.sum(dim=(3, 4), keepdim=True).clamp_min(1.0)
        delta_mean = delta.sum(dim=(3, 4), keepdim=True) / tok_count
        return x + (delta - delta_mean) * spatial_mask
    return x + delta - delta.mean(dim=(3, 4), keepdim=True)


def _tensor_stats(z, spatial_mask=None):
    if spatial_mask is None:
        mean = z.mean(dim=(2, 3, 4), keepdim=True)
        std = z.std(dim=(2, 3, 4), unbiased=False, keepdim=True).clamp_min(1e-5)
        low3, high3 = _split_hf(z, kernel_size=3)
        flat_mask = _flat_mask_from_smooth(low3)
        hf3_rms = _weighted_hf_rms(high3, flat_mask)
        if min(int(z.shape[3]), int(z.shape[4])) >= 5:
            _, high5 = _split_hf(z, kernel_size=5)
            hf5_rms = _weighted_hf_rms(high5, flat_mask)
        else:
            hf5_rms = None
        rgb_mid, y_p15, _ = _compute_rgb_photometric_stats(z)
        return PhaseStats(mean, std, hf3_rms, hf5_rms, None, y_p15, rgb_mid)

    m = _spatial_bool_mask(spatial_mask, z)
    if not bool(m.any()):
        return None
    m_f = m.to(dtype=torch.float32)
    count = m_f.sum(dim=(2, 3, 4), keepdim=True).clamp_min(1.0)
    mean = (z * m_f).sum(dim=(2, 3, 4), keepdim=True) / count
    diff = (z - mean) * m_f
    std = torch.sqrt(((diff * diff).sum(dim=(2, 3, 4), keepdim=True) / count).clamp_min(0.0)).clamp_min(1e-5)
    low3, high3 = _split_hf(z, kernel_size=3)
    flat_mask = _flat_mask_from_smooth(low3, spatial_mask=m)
    eff_flat = flat_mask * m_f
    hf3_rms = _weighted_hf_rms(high3, eff_flat)
    if min(int(z.shape[3]), int(z.shape[4])) >= 5:
        _, high5 = _split_hf(z, kernel_size=5)
        hf5_rms = _weighted_hf_rms(high5, eff_flat)
    else:
        hf5_rms = None
    rgb_mid, y_p15, _ = _compute_rgb_photometric_stats(z, spatial_mask=m)
    return PhaseStats(mean, std, hf3_rms, hf5_rms, None, y_p15, rgb_mid)


def compute_phase_stats(video, abs_offset=0, spatial_mask=None):
    """Compute separate phase-0 (t%5==0, 1-frame) and phase-1 (t%5!=0, 4-frame) channel stats."""
    z = video.float()
    t = z.shape[2]
    p0 = [k for k in range(t) if (abs_offset + k) % 5 == 0]
    p1 = [k for k in range(t) if (abs_offset + k) % 5 != 0]
    if spatial_mask is None:
        all_stats = _tensor_stats(z)
        return {
            0: _tensor_stats(z[:, :, p0]) if p0 else all_stats,
            1: _tensor_stats(z[:, :, p1]) if p1 else all_stats,
            'all': all_stats,
        }
    m = _spatial_bool_mask(spatial_mask, z)
    all_stats = _tensor_stats(z, spatial_mask=m)
    if all_stats is None:
        all_stats = _tensor_stats(z)
    p0_stats = _tensor_stats(z[:, :, p0], spatial_mask=m[:, :, p0]) if p0 else None
    p1_stats = _tensor_stats(z[:, :, p1], spatial_mask=m[:, :, p1]) if p1 else None
    return {
        0: p0_stats if p0_stats is not None else all_stats,
        1: p1_stats if p1_stats is not None else all_stats,
        'all': all_stats,
    }


def compute_carried_tail_stats(carried_video):
    """Phase-0 / phase-1 stats at the immediate exit of `carried_video` ([B, C, T_ctx, H, W]).

    Uses the final token of each phase within the trailing 5-token cycle (`CARRIED_TAIL_TOKENS`) so
    opening generated token `ctx_tok` meets the exact exit luminance/exposure of the previous clip.
    """
    z = carried_video[:1].float()
    t = z.shape[2]
    start = max(0, t - CARRIED_TAIL_TOKENS)
    tail = z[:, :, start:]
    t_tail = tail.shape[2]
    p0 = [k for k in range(t_tail) if (start + k) % 5 == 0]
    p1 = [k for k in range(t_tail) if (start + k) % 5 != 0]
    last_stats = _tensor_stats(tail[:, :, -1:])
    return {
        0: _tensor_stats(tail[:, :, p0[-1:]]) if p0 else last_stats,
        1: _tensor_stats(tail[:, :, p1[-1:]]) if p1 else last_stats,
        'all': _tensor_stats(tail),
    }


def compute_ending_head_stats(ending_video, abs_offset=0):
    """Phase-0 / phase-1 stats at the immediate entry of `ending_video` ([B, C, T_end, H, W]).

    Uses the first token of each phase within the leading 5-token cycle (`CARRIED_TAIL_TOKENS`)
    aligned to absolute offset `abs_offset` (`gen_end`) so closing generated tokens meet the exact
    entry luminance/exposure of the frozen ending.
    """
    z = ending_video[:1].float()
    head = z[:, :, :CARRIED_TAIL_TOKENS]
    t_head = head.shape[2]
    p0 = [k for k in range(t_head) if (abs_offset + k) % 5 == 0]
    p1 = [k for k in range(t_head) if (abs_offset + k) % 5 != 0]
    first_stats = _tensor_stats(head[:, :, :1])
    return {
        0: _tensor_stats(head[:, :, p0[:1]]) if p0 else first_stats,
        1: _tensor_stats(head[:, :, p1[:1]]) if p1 else first_stats,
        'all': _tensor_stats(head),
    }


def _stats_on_device(stats, device, cache):
    key = str(device)
    if key not in cache:
        cache[key] = {
            p: PhaseStats(*(t.to(device=device, dtype=torch.float32) if t is not None else None for t in vals))
            for p, vals in stats.items()
        }
    return cache[key]


def _spatial_mask_on_device(spatial_mask, ctx_tok, gen_end, target, cache=None):
    """Cache sliced boolean spatial mask [B, 1, T_edit, H, W] on `target.device`."""
    if spatial_mask is None:
        return None
    base_key = (str(target.device), int(ctx_tok), int(gen_end))
    base_mask = cache.get(base_key) if cache is not None else None
    if base_mask is None:
        sl = spatial_mask[:, :, ctx_tok:gen_end]
        if sl.dtype == torch.bool:
            base_mask = sl if sl.device == target.device else sl.to(device=target.device)
        else:
            base_mask = (sl if sl.device == target.device else sl.to(device=target.device)) > 0.5
        if base_mask.shape[1] > 1:
            base_mask = base_mask.any(dim=1, keepdim=True)
        if cache is not None:
            cache[base_key] = base_mask
    if base_mask.shape[0] == 1 and target.shape[0] > 1:
        if cache is None:
            return base_mask.expand(target.shape[0], -1, -1, -1, -1)
        exp_key = (str(target.device), int(ctx_tok), int(gen_end), int(target.shape[0]))
        cached = cache.get(exp_key)
        if cached is None:
            cached = base_mask.expand(target.shape[0], -1, -1, -1, -1)
            cache[exp_key] = cached
        return cached
    return base_mask


def _spatial_base_on_device(spatial_base, ctx_tok, gen_end, target, core, *, internal=False, cache=None):
    """Cache sliced & optionally process_in-converted spatial base latent per device, dtype, and scale."""
    if spatial_base is None:
        return None
    key = (str(target.device), target.dtype, bool(internal), int(ctx_tok), int(gen_end))
    base = cache.get(key) if cache is not None else None
    if base is None:
        sl = spatial_base[:, :, ctx_tok:gen_end]
        if internal:
            sl = core.latent_format.process_in(sl)
        base = sl if (sl.device == target.device and sl.dtype == target.dtype) else sl.to(
            device=target.device, dtype=target.dtype
        )
        if cache is not None:
            cache[key] = base
    target_shape = target[:, :, ctx_tok:gen_end].shape
    if base.shape != target_shape:
        return base.expand(target_shape)
    return base


def _smooth_temporal_mean(tok_mean):
    """3-tap [0.25, 0.50, 0.25] replicate-padded temporal smoothing on [B, C, T, 1, 1] token means."""
    if tok_mean.shape[2] <= 1:
        return tok_mean
    flat = tok_mean.squeeze(-1).squeeze(-1)
    padded = F.pad(flat, (1, 1), mode='replicate')
    smoothed = 0.25 * padded[:, :, :-2] + 0.50 * padded[:, :, 1:-1] + 0.25 * padded[:, :, 2:]
    return smoothed.unsqueeze(-1).unsqueeze(-1)


def _soft_clamp_delta(delta, cap):
    """Smoothly bound |delta| to `cap` via cap * tanh(delta / cap)."""
    cap = cap.clamp_min(1e-5)
    return cap * torch.tanh(delta / cap)


def _smooth_temporal_mean_masked(tok_mean, tok_has_active, fallback_mean):
    """Mask-aware 3-tap [0.25, 0.50, 0.25] temporal smoothing that ignores empty tokens."""
    if tok_mean.shape[2] <= 1:
        return tok_mean
    w = tok_has_active.to(dtype=tok_mean.dtype).squeeze(-1).squeeze(-1)
    flat = tok_mean.squeeze(-1).squeeze(-1) * w
    padded_v = F.pad(flat, (1, 1), mode='replicate')
    padded_w = F.pad(w, (1, 1), mode='replicate')
    num = 0.25 * padded_v[:, :, :-2] + 0.50 * padded_v[:, :, 1:-1] + 0.25 * padded_v[:, :, 2:]
    den = 0.25 * padded_w[:, :, :-2] + 0.50 * padded_w[:, :, 1:-1] + 0.25 * padded_w[:, :, 2:]
    smoothed = (num / den.clamp_min(1e-6)).unsqueeze(-1).unsqueeze(-1)
    return torch.where(den.unsqueeze(-1).unsqueeze(-1) > 0, smoothed, fallback_mean)


def _stabilize_video(video, stats, *, abs_offset=0, strength=1.0, match_mean=True,
                     mean_strength=None, tail_stats=None, end_stats=None, same_shot=True,
                     seam_feather=0, end_feather=0, seam_ramp=0, end_ramp=0,
                     local_mean=False, phase1_std_headroom=1.0, photometric=False,
                     spatial_mask=None, spatial_mask_verified=False,
                     spatial_base=None, spatial_photo_targets=None):
    """Phase-aware per-channel upper-clamped std, seam-feathered mean/photometric anchor, and dual-scale HF damping."""
    orig_dtype = video.dtype
    z = video.float()
    t = z.shape[2]
    detail_w = float(strength)
    mean_w = detail_w if mean_strength is None else float(mean_strength)
    if detail_w <= 0.0 and ((not match_mean and not photometric) or mean_w <= 0.0):
        return video
    active = None
    if spatial_mask is not None:
        active = _spatial_bool_mask(spatial_mask, z)
        if not spatial_mask_verified and not bool(active.any()):
            return video
    base_z = None
    if spatial_base is not None and active is not None:
        base_z = spatial_base.to(device=z.device, dtype=torch.float32)
        if base_z.shape[0] == 1 and z.shape[0] > 1:
            base_z = base_z.expand(z.shape[0], -1, -1, -1, -1)
    p0 = [k for k in range(t) if (abs_offset + k) % 5 == 0]
    p1 = [k for k in range(t) if (abs_offset + k) % 5 != 0]
    out = z.clone()

    for phase, idx in ((0, p0), (1, p1)):
        if not idx:
            continue
        ph_stats = stats[phase]
        anc_mean, anc_std, anc_hf3 = ph_stats[0], ph_stats[1], ph_stats[2]
        anc_hf5 = ph_stats[3] if len(ph_stats) > 3 else None
        cur = z[:, :, idx]
        cur_active = active[:, :, idx] if active is not None else None
        base_cur = base_z[:, :, idx] if base_z is not None else None
        base_mean = None
        if cur_active is not None:
            if not bool(cur_active.any()):
                continue
            cur_m = cur_active.to(dtype=torch.float32)
            tok_count = cur_m.sum(dim=(3, 4), keepdim=True)
            tok_has_active = tok_count > 0
            phase_count = cur_m.sum(dim=(2, 3, 4), keepdim=True).clamp_min(1.0)
            phase_mean = (cur * cur_m).sum(dim=(2, 3, 4), keepdim=True) / phase_count
            if local_mean:
                tok_mean = torch.where(
                    tok_has_active,
                    (cur * cur_m).sum(dim=(3, 4), keepdim=True) / tok_count.clamp_min(1.0),
                    phase_mean,
                )
                cur_mean = (
                    _smooth_temporal_mean_masked(tok_mean, tok_has_active, phase_mean)
                    if (phase == 1 and cur.shape[2] >= 2) else tok_mean
                )
            else:
                cur_mean = phase_mean
            if base_cur is not None:
                base_phase_mean = (base_cur * cur_m).sum(dim=(2, 3, 4), keepdim=True) / phase_count
                if local_mean:
                    base_tok_mean = torch.where(
                        tok_has_active,
                        (base_cur * cur_m).sum(dim=(3, 4), keepdim=True) / tok_count.clamp_min(1.0),
                        base_phase_mean,
                    )
                    base_mean = (
                        _smooth_temporal_mean_masked(base_tok_mean, tok_has_active, base_phase_mean)
                        if (phase == 1 and base_cur.shape[2] >= 2) else base_tok_mean
                    )
                else:
                    base_mean = base_phase_mean
            centered = (cur - cur_mean) * cur_m
            cur_var = (centered * centered).sum(dim=(2, 3, 4), keepdim=True) / phase_count
            cur_std = torch.sqrt(cur_var.clamp_min(0.0)).clamp_min(1e-5)
        else:
            cur_m = None
            if local_mean:
                tok_mean = cur.mean(dim=(3, 4), keepdim=True)
                cur_mean = _smooth_temporal_mean(tok_mean) if (phase == 1 and cur.shape[2] >= 2) else tok_mean
            else:
                cur_mean = cur.mean(dim=(2, 3, 4), keepdim=True)
            centered = cur - cur_mean
            cur_std = centered.std(dim=(2, 3, 4), unbiased=False, keepdim=True).clamp_min(1e-5)
        std_cap = anc_std * (float(phase1_std_headroom) if phase == 1 else 1.0)
        target_std = torch.minimum(cur_std, std_cap)
        std_aligned = centered * (target_std / cur_std)

        if cur_active is not None:
            base_ctx = (base_cur - base_mean) if base_cur is not None else (cur - cur_mean)
            hf_in = torch.where(cur_active, std_aligned, base_ctx)
        else:
            hf_in = std_aligned
        low3, _ = _split_hf(hf_in, kernel_size=3)
        flat_mask = _flat_mask_from_smooth(low3, spatial_mask=cur_active)
        detail_aligned = _soft_knee_hf_damp(
            hf_in, anc_hf3, flat_mask,
            kernel_size=3, overshoot_ratio=HF3_OVERSHOOT_RATIO, knee_headroom=HF3_SOFT_KNEE_HEADROOM,
            spatial_mask=cur_m)
        if anc_hf5 is not None and min(int(std_aligned.shape[3]), int(std_aligned.shape[4])) >= 5:
            detail_aligned = _soft_knee_hf_damp(
                detail_aligned, anc_hf5, flat_mask,
                kernel_size=5, overshoot_ratio=HF5_OVERSHOOT_RATIO, knee_headroom=HF5_SOFT_KNEE_HEADROOM,
                spatial_mask=cur_m)
        if cur_m is not None:
            detail_aligned = detail_aligned * cur_m

        idx_t = torch.tensor(idx, device=z.device, dtype=torch.float32).view(1, 1, -1, 1, 1)
        open_ramp = torch.ones_like(idx_t)
        if seam_ramp > 0:
            open_ramp = torch.minimum(open_ramp, ((idx_t + 1.0) / float(seam_ramp + 1)).clamp(0.0, 1.0))
        dist_end = float(t - 1) - idx_t
        end_fade = torch.ones_like(idx_t)
        if end_ramp > 0:
            end_fade = ((dist_end + 1.0) / float(end_ramp + 1)).clamp(0.0, 1.0)
        detail_ramp = torch.minimum(open_ramp, end_fade)

        centered_out = centered + (detail_w * detail_ramp) * (detail_aligned - centered)

        if match_mean and mean_w > 0.0:
            if tail_stats is not None:
                tail_mean = tail_stats[phase][0]
                if end_stats is not None and (not same_shot or t < seam_feather + end_feather):
                    end_mean = end_stats[phase][0]
                    if t <= 1:
                        alpha_bridge = torch.full_like(idx_t, 0.5)
                    else:
                        frac_bridge = (idx_t / float(t - 1)).clamp(0.0, 1.0)
                        alpha_bridge = 0.5 * (1.0 - torch.cos(math.pi * frac_bridge))
                    target_mean = tail_mean + alpha_bridge * (end_mean - tail_mean)
                    mean_ramp = torch.ones_like(idx_t)
                else:
                    if same_shot:
                        cap = anc_std * ROOT_PULL_MAX_STD
                        far_mean = tail_mean + _soft_clamp_delta(anc_mean - tail_mean, cap)
                        if seam_feather > 0:
                            frac = (idx_t / float(seam_feather)).clamp(0.0, 1.0)
                            alpha = 0.5 * (1.0 - torch.cos(math.pi * frac))
                            target_mean = tail_mean + alpha * (far_mean - tail_mean)
                        else:
                            target_mean = far_mean
                    else:
                        # Post-cut continuation: anchor mean strictly to carried tail; root owns std/HF only.
                        target_mean = tail_mean
                    if end_stats is not None and end_feather > 0:
                        end_mean = end_stats[phase][0]
                        frac_end = (dist_end / float(end_feather)).clamp(0.0, 1.0)
                        alpha_end = 0.5 * (1.0 - torch.cos(math.pi * frac_end))
                        target_mean = end_mean + alpha_end * (target_mean - end_mean)
                        # target_mean converges to end_mean at dist_end==0; keep mean_ramp continuous across exit.
                        mean_ramp = torch.ones_like(idx_t)
                    else:
                        # target_mean already matches tail_mean at idx=0 and feathers smoothly; only fade near a frozen ending.
                        mean_ramp = end_fade
            elif end_stats is not None and end_feather > 0:
                end_mean = end_stats[phase][0]
                if same_shot:
                    eff_end_feather = min(int(end_feather), max(1, t - 1))
                    if t <= 1:
                        alpha_end = torch.full_like(idx_t, 0.5)
                    else:
                        frac_end = (dist_end / float(eff_end_feather)).clamp(0.0, 1.0)
                        alpha_end = 0.5 * (1.0 - torch.cos(math.pi * frac_end))
                    target_mean = end_mean + alpha_end * (anc_mean - end_mean)
                else:
                    # Post-cut suffix-pinned run: anchor mean strictly to pinned ending; root owns std/HF only.
                    target_mean = end_mean
                mean_ramp = open_ramp
            elif base_mean is not None:
                target_mean = base_mean
                mean_ramp = torch.ones_like(idx_t)
            else:
                target_mean = anc_mean
                mean_ramp = detail_ramp if same_shot else (detail_ramp * CROSS_CUT_ROOT_DAMP)
            mean_out = cur_mean + (mean_w * mean_ramp) * (target_mean - cur_mean)
        else:
            mean_out = cur_mean

        phase_out = centered_out + mean_out
        if photometric and mean_w > 0.0 and int(z.shape[1]) == 24:
            root_mid = ph_stats[6] if len(ph_stats) > 6 else (ph_stats[4] if len(ph_stats) > 4 else None)
            root_y15 = ph_stats[5] if len(ph_stats) > 5 else None
            end_mid = end_y15 = None
            if end_stats is not None:
                end_ph = end_stats[phase]
                end_mid = end_ph[6] if len(end_ph) > 6 else (end_ph[4] if len(end_ph) > 4 else None)
                end_y15 = end_ph[5] if len(end_ph) > 5 else None
            if tail_stats is not None:
                tail_ph = tail_stats[phase]
                tail_mid = tail_ph[6] if len(tail_ph) > 6 else (tail_ph[4] if len(tail_ph) > 4 else None)
                tail_y15 = tail_ph[5] if len(tail_ph) > 5 else None
                if (end_mid is not None and tail_mid is not None
                        and (not same_shot or t < seam_feather + end_feather)):
                    if t <= 1:
                        alpha_b = torch.full((idx_t.numel(),), 0.5, device=z.device, dtype=torch.float32)
                    else:
                        frac_b = (idx_t.flatten() / float(t - 1)).clamp(0.0, 1.0)
                        alpha_b = 0.5 * (1.0 - torch.cos(math.pi * frac_b))
                    tail_m = tail_mid.to(device=z.device, dtype=torch.float32).flatten()[:3]
                    end_m = end_mid.to(device=z.device, dtype=torch.float32).flatten()[:3]
                    t_mid = tail_m.unsqueeze(0) + alpha_b.unsqueeze(-1) * (end_m - tail_m).unsqueeze(0)
                    if tail_y15 is not None and end_y15 is not None:
                        t_y0 = tail_y15.to(device=z.device, dtype=torch.float32).flatten()[0]
                        e_y0 = end_y15.to(device=z.device, dtype=torch.float32).flatten()[0]
                        t_y15 = t_y0 + alpha_b * (e_y0 - t_y0)
                    else:
                        t_y15 = end_y15 if end_y15 is not None else tail_y15
                    photo_ramp = torch.ones_like(idx_t)
                else:
                    if same_shot and root_mid is not None and tail_mid is not None:
                        cap = torch.tensor(PHOTO_MAX_RGB_STEP, device=z.device, dtype=torch.float32)
                        far_mid = tail_mid + _soft_clamp_delta(root_mid - tail_mid, cap)
                        far_y15 = (
                            tail_y15 + _soft_clamp_delta(root_y15 - tail_y15, cap)
                            if (root_y15 is not None and tail_y15 is not None) else root_y15
                        )
                        if seam_feather > 0:
                            frac = (idx_t.flatten() / float(seam_feather)).clamp(0.0, 1.0)
                            alpha_f = 0.5 * (1.0 - torch.cos(math.pi * frac))
                            t_mid = tail_mid.unsqueeze(0) + alpha_f.unsqueeze(-1) * (far_mid - tail_mid).unsqueeze(0)
                            t_y15 = (
                                tail_y15.flatten()[0] + alpha_f * (far_y15.flatten()[0] - tail_y15.flatten()[0])
                                if (far_y15 is not None and tail_y15 is not None) else far_y15
                            )
                        else:
                            t_mid = far_mid
                            t_y15 = far_y15
                    else:
                        # Post-cut continuation: anchor photometric target strictly to carried tail.
                        t_mid = tail_mid
                        t_y15 = tail_y15
                    if end_mid is not None and t_mid is not None and end_feather > 0:
                        frac_end = (dist_end.flatten() / float(end_feather)).clamp(0.0, 1.0)
                        alpha_end = 0.5 * (1.0 - torch.cos(math.pi * frac_end))
                        end_m = end_mid.to(device=z.device, dtype=torch.float32).flatten()[:3].unsqueeze(0)
                        base_m = (
                            t_mid.to(device=z.device, dtype=torch.float32)
                            if t_mid.ndim == 2 else
                            t_mid.to(device=z.device, dtype=torch.float32).flatten()[:3].unsqueeze(0)
                        )
                        t_mid = end_m + alpha_end.unsqueeze(-1) * (base_m - end_m)
                        if t_y15 is not None and end_y15 is not None:
                            e_y0 = end_y15.to(device=z.device, dtype=torch.float32).flatten()[0]
                            base_y = t_y15.to(device=z.device, dtype=torch.float32).flatten()
                            t_y15 = e_y0 + alpha_end * (base_y - e_y0)
                        elif end_y15 is not None:
                            t_y15 = end_y15
                        photo_ramp = torch.ones_like(idx_t)
                    else:
                        photo_ramp = end_fade
            elif end_mid is not None and end_feather > 0:
                if same_shot and root_mid is not None:
                    if t <= 1:
                        alpha_end = torch.full((idx_t.numel(),), 0.5, device=z.device, dtype=torch.float32)
                    else:
                        eff_end_feather = min(int(end_feather), max(1, t - 1))
                        frac_end = (dist_end.flatten() / float(eff_end_feather)).clamp(0.0, 1.0)
                        alpha_end = 0.5 * (1.0 - torch.cos(math.pi * frac_end))
                    root_m = root_mid.to(device=z.device, dtype=torch.float32).flatten()[:3].unsqueeze(0)
                    end_m = end_mid.to(device=z.device, dtype=torch.float32).flatten()[:3].unsqueeze(0)
                    t_mid = end_m + alpha_end.unsqueeze(-1) * (root_m - end_m)
                    if root_y15 is not None and end_y15 is not None:
                        r_y0 = root_y15.to(device=z.device, dtype=torch.float32).flatten()[0]
                        e_y0 = end_y15.to(device=z.device, dtype=torch.float32).flatten()[0]
                        t_y15 = e_y0 + alpha_end * (r_y0 - e_y0)
                    else:
                        t_y15 = end_y15 if end_y15 is not None else root_y15
                else:
                    # Post-cut suffix-pinned run (or absent root photometric stats): anchor strictly to pinned ending.
                    t_mid = end_mid
                    t_y15 = end_y15
                photo_ramp = open_ramp
            elif base_cur is not None and cur_active is not None:
                if spatial_photo_targets is not None and phase in spatial_photo_targets:
                    t_mid, t_y15 = spatial_photo_targets[phase]
                else:
                    t_mid, t_y15 = _compute_per_token_rgb_photometric_targets(base_cur, cur_active)
                photo_ramp = torch.ones_like(idx_t)
            else:
                t_mid = root_mid
                t_y15 = root_y15
                photo_ramp = detail_ramp if same_shot else (detail_ramp * CROSS_CUT_ROOT_DAMP)
            phase_out = _apply_rgb_photometric_anchor(
                phase_out, t_mid, t_y15, alpha=mean_w, ramp_sub=photo_ramp,
                shadow_alpha=PHOTO_SHADOW_ALPHA * min(1.0, mean_w), spatial_mask=cur_active,
                spatial_mask_verified=(cur_active is not None))

        out[:, :, idx] = torch.where(cur_active, phase_out, cur) if cur_active is not None else phase_out

    result = out.to(dtype=orig_dtype)
    if active is not None:
        result = torch.where(active, result, video)
    return result


def _schedule_weight(strength, u):
    """Hold full detail/std stabilization through u=0.75 progress, tapering smoothly to 0.5*strength at u=1.0."""
    if strength <= 0:
        return 0.0
    if u <= 0.75:
        return float(strength)
    frac = min(1.0, max(0.0, (u - 0.75) / 0.25))
    return float(strength) * (1.0 - 0.5 * frac)


def _mean_schedule_weight(strength, u):
    """Hold full mean stabilization through u=0.75, tapering only to MEAN_TAIL_FLOOR*strength at u=1.0."""
    if strength <= 0:
        return 0.0
    if u <= 0.75:
        return float(strength)
    frac = min(1.0, max(0.0, (u - 0.75) / 0.25))
    return float(strength) * (1.0 - (1.0 - MEAN_TAIL_FLOOR) * frac)


def _schedule_weights(strength, u):
    """Return (mean_weight, detail_weight) at normalized progress u in [0, 1]."""
    return _mean_schedule_weight(strength, u), _schedule_weight(strength, u)


class ProtectionReceipt:
    """Execution witness for protected sampling, supporting verified H3C_DiskCache serialization."""
    def __init__(self):
        self.lock = threading.Lock()
        self.complete = False
        self.accepted = set()
        self.descriptor = None
        self.prepared = None
        self.from_cache = False
        self.schedule = None
        self.calls = 0
        self.post_cfg_calls = 0
        self.balanced = 0
        self.balanced_blocks = set()
        self.feature_guard_calls = 0
        self.tail_noise_calls = 0
        self.windowed = False


def cache_descriptor(
    segment,
    *,
    strength=DEFAULT_STRENGTH,
    mode='full',
    attention_balance=1.0,
    attention_blocks=LIGHTING_BLOCKS,
    feature_guard=DEFAULT_FEATURE_GUARD,
    tail_noise_aug=DEFAULT_TAIL_NOISE_AUG,
    seam_adapter_strength=0.0,
    on_context_windows='auto',
    context_windows_state='none',
):
    """Build a deterministic JSON-serializable H3C_DiskCache descriptor for an active protection node."""
    policy = 'auto' if on_context_windows is None else str(on_context_windows)
    if policy not in CONTEXT_WINDOWS_POLICIES:
        raise ValueError(f'{WHO}: unsupported on_context_windows policy {policy!r}; expected one of {CONTEXT_WINDOWS_POLICIES}.')
    if mode not in MODES:
        raise ValueError(f'{WHO}: unsupported protection mode {mode!r}; expected one of {MODES}.')
    def _checked_float(val, label, lo, hi):
        if isinstance(val, bool):
            raise ValueError(f'{WHO}: {label} must be a number, not bool.')
        f = float(val)
        if not math.isfinite(f) or not lo <= f <= hi:
            raise ValueError(f'{WHO}: {label} must be between {lo:g} and {hi:g}.')
        return f

    strength = _checked_float(strength, 'strength', 0.0, 1.0)
    attention_balance = _checked_float(attention_balance, 'attention_balance', 0.0, 1000.0)
    blocks = sorted(parse_blocks(attention_blocks))
    feature_guard = _checked_float(feature_guard, 'feature_guard', 0.0, 1.0)
    tail_noise_aug = _checked_float(tail_noise_aug, 'tail_noise_aug', 0.0, MAX_TAIL_NOISE_AUG)
    seam_adapter_strength = _checked_float(seam_adapter_strength, 'seam_adapter_strength', 0.0, 1.0)

    resolved_source = effective_protection_source(segment)
    if not isinstance(resolved_source, dict) or resolved_source.get('status') != 'ready':
        reason = resolved_source.get('reason') if isinstance(resolved_source, dict) else None
        raise ValueError(f"{WHO}: source unavailable. {reason or 'Use a native Timeline segment.'}")
    if resolved_source.get('context_noise'):
        raise ValueError(f'{WHO}: turn off the old Context noise control before using sampler-level protection.')
    if not is_dataclass(segment) or isinstance(segment, type):
        raise ValueError(f'{WHO}: segment must be a native SegmentPlan.')
    owned = replace(segment, timeline=copy.deepcopy(segment.timeline),
                    protection_source=copy.deepcopy(resolved_source))
    eff_mode = effective_protection_mode(owned, mode)
    front, _, anchor_desc = load_anchors(owned)
    if 'source' in (owned.protection_source or {}):
        anchor_video, anchor_offset = load_anchor_clip(owned, anchor_desc)
    else:
        anchor_video, anchor_offset = front, 0

    seam_adapter_stamp = None
    if seam_adapter_strength > 0.0 and getattr(owned, 'carried_video', None) is not None:
        seam_adapter_stamp = disk_cache.weight_fingerprint_for_path(continuity_resolution.seam_adapter_path())

    soft_cfg = getattr(owned, 'soft_prefix', None)
    soft_desc = None
    if soft_cfg is not None:
        soft_desc = {
            'sigma': round(float(getattr(soft_cfg, 'sigma', 0.0) or 0.0), 6),
            'effective_tail_tokens': int(getattr(soft_cfg, 'effective_tail_tokens', 0) or 0),
            'clean_anchor_tokens': int(getattr(soft_cfg, 'clean_anchor_tokens', 0) or 0),
            'micro_reg_noise': round(float(getattr(soft_cfg, 'micro_reg_noise', 0.0) or 0.0), 6),
        }

    desc_out = {
        'method': METHOD,
        'requested_mode': mode,
        'protection_mode': eff_mode,
        'strength': round(strength, 6),
        'attention_balance': round(attention_balance, 6),
        'attention_blocks': blocks,
        'feature_guard': round(feature_guard, 6),
        'tail_noise_aug': round(tail_noise_aug, 6),
        'seam_adapter_strength': round(seam_adapter_strength, 6),
        'seam_adapter_stamp': seam_adapter_stamp,
        'on_context_windows': policy,
        'context_windows_state': str(context_windows_state),
        'same_shot': bool((owned.protection_source or {}).get('same_shot', True)),
        'has_spatial_mask': bool(_has_spatial_mask(owned)),
        'anchor': anchor_desc,
        'anchor_offset': int(anchor_offset),
        'anchor_clip_digest': disk_cache.content_digest(anchor_video).hex() if anchor_video is not None else None,
    }
    if str(context_windows_state) == 'windowed_multi_window':
        desc_out['windowed_x0_stabilization'] = bool(strength > 0.0)
    if eff_mode == 'wavelet_ot' and _has_spatial_mask(owned):
        desc_out['spatial_mask_fallback'] = 'photometric'
    if _is_prefixless_patch(owned):
        desc_out['has_prefix_pin'] = False
    if soft_desc is not None:
        desc_out['soft_prefix'] = soft_desc
    return _json_canonical(desc_out)


def serialize_receipt(receipt, samples):
    """Serialize a completed, sample-verified ProtectionReceipt for H3C_DiskCache persistence."""
    if not isinstance(receipt, ProtectionReceipt):
        raise disk_cache.Uncacheable('continuity protection receipt is invalid')
    if not receipt.complete or not isinstance(receipt.descriptor, dict) or not isinstance(receipt.prepared, dict):
        raise disk_cache.Uncacheable('continuity protection requires a completed sampling receipt')
    digest = disk_cache.content_digest(samples)
    if digest not in receipt.accepted:
        raise disk_cache.Uncacheable('continuity protection receipt does not match sampled latent')
    try:
        return _json_canonical({
            'version': 1,
            'method': METHOD,
            'accepted_digest': digest.hex(),
            'descriptor': receipt.descriptor,
            'prepared': receipt.prepared,
        })
    except (TypeError, ValueError) as err:
        raise disk_cache.Uncacheable(f'continuity protection receipt is not serializable: {err}') from None


def deserialize_receipt(payload):
    """Reconstruct a cached ProtectionReceipt from H3C_DiskCache metadata."""
    if not isinstance(payload, dict):
        raise ValueError(f'{WHO}: cached protection receipt must be a JSON object.')
    version = payload.get('version')
    if isinstance(version, bool) or version != 1:
        raise ValueError(f'{WHO}: unsupported cached protection receipt version {version!r}.')
    if payload.get('method') != METHOD:
        raise ValueError(f'{WHO}: unsupported cached protection receipt method {payload.get("method")!r}.')
    descriptor = payload.get('descriptor')
    if not isinstance(descriptor, dict) or descriptor.get('method') != METHOD:
        raise ValueError(f'{WHO}: cached protection receipt has invalid descriptor.')
    accepted_hex = payload.get('accepted_digest')
    if not isinstance(accepted_hex, str) or len(accepted_hex) != 64:
        raise ValueError(f'{WHO}: cached protection receipt has invalid accepted_digest.')
    try:
        accepted_bytes = bytes.fromhex(accepted_hex)
    except ValueError as err:
        raise ValueError(f'{WHO}: cached protection receipt has invalid hex digest: {err}') from None
    if len(accepted_bytes) != 32 or accepted_hex != accepted_bytes.hex():
        raise ValueError(f'{WHO}: cached protection receipt accepted_digest must be 64 lowercase hex chars.')
    prepared = payload.get('prepared')
    if not isinstance(prepared, dict):
        raise ValueError(f'{WHO}: cached protection receipt is missing prepared metadata.')
    rec = ProtectionReceipt()
    rec.from_cache = True
    rec.complete = True
    rec.accepted = {accepted_bytes}
    rec.descriptor = _json_canonical(descriptor)
    rec.prepared = _json_canonical(prepared)
    return rec


def _window_prefix_pairs(context_window, prefix_steps, window_t):
    """Return [(local_pos, global_idx), ...] for window tokens with global_idx < prefix_steps, or None if invalid."""
    if getattr(context_window, 'causal_anchor_index', None) is not None:
        return None
    idx_list = getattr(context_window, 'index_list', None)
    if not isinstance(idx_list, (list, tuple)) or len(idx_list) != int(window_t):
        return None
    p_steps = int(prefix_steps)
    pairs = []
    for local_pos, global_idx in enumerate(idx_list):
        if not isinstance(global_idx, int) or isinstance(global_idx, bool) or global_idx < 0:
            return None
        if global_idx < p_steps:
            pairs.append((local_pos, global_idx))
    return pairs


class _PreAugTransformerOptions(dict):
    """Shallow copy of transformer_options carrying h3c_pre_aug_denoise_mask without mutating caller's dict.

    Temporarily mirrors runtime minimax_h3_layout writes to the parent dict during execution (restored in
    finally) so outer DIFFUSION_MODEL wrappers (e.g. seam-scoped LoRA wired before protection) still see it.
    """

    def __init__(self, parent, pre_aug_mask):
        super().__init__(parent or {})
        self._parent = parent if isinstance(parent, dict) else None
        self._had_layout = False
        self._prev_layout = None
        self._mirrored_layout = False
        super().__setitem__(PRE_AUG_DENOISE_MASK_KEY, pre_aug_mask)

    def _mirror_layout(self, value):
        if self._parent is not None:
            if not self._mirrored_layout:
                self._had_layout = 'minimax_h3_layout' in self._parent
                self._prev_layout = self._parent.get('minimax_h3_layout')
                self._mirrored_layout = True
            self._parent['minimax_h3_layout'] = value

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        if key == 'minimax_h3_layout':
            self._mirror_layout(value)

    def update(self, *args, **kwargs):
        updates = dict(*args, **kwargs)
        super().update(updates)
        if 'minimax_h3_layout' in updates:
            self._mirror_layout(updates['minimax_h3_layout'])

    def restore_parent(self):
        if self._mirrored_layout and self._parent is not None:
            if self._had_layout:
                self._parent['minimax_h3_layout'] = self._prev_layout
            else:
                self._parent.pop('minimax_h3_layout', None)
            self._mirrored_layout = False


def tail_noise_aug_schedule(p_steps, tail_noise_aug, *, device=None, dtype=torch.float32):
    """Cosine taper from 1.80x oldest prefix step down to 0.20x seam-adjacent step (mean=1.0, capped at 0.45)."""
    n = max(1, int(p_steps))
    nom = max(0.0, float(tail_noise_aug))
    if n == 1:
        weights = torch.ones(1, device=device, dtype=dtype)
    else:
        u = torch.linspace(0.0, 1.0, steps=n, device=device, dtype=dtype)
        span_mult = TAIL_NOISE_OLDEST_MULT - TAIL_NOISE_SEAM_MULT
        weights = TAIL_NOISE_SEAM_MULT + span_mult * 0.5 * (1.0 + torch.cos(math.pi * u))
    return (weights * nom).clamp(max=TAIL_NOISE_STEP_CAP)


def _apply_tail_noise_aug(video_x, denoise_mask, clean_prefix, prefix_steps, sigma_v,
                          tail_noise_aug, seed, noise_cache, context_window=None):
    """Apply tapered Flow-Matching noise augmentation to carried prefix tokens with honest denoise_mask timestep."""
    if (tail_noise_aug <= 0.0 or prefix_steps <= 0 or denoise_mask is None
            or not torch.is_tensor(denoise_mask) or denoise_mask.ndim != 5 or sigma_v <= 1e-5):
        return video_x, denoise_mask, False
    total_prefix = min(int(prefix_steps), int(clean_prefix.shape[2]))
    if total_prefix <= 0:
        return video_x, denoise_mask, False

    if context_window is not None:
        if int(denoise_mask.shape[2]) != int(video_x.shape[2]):
            return video_x, denoise_mask, False
        pairs = _window_prefix_pairs(context_window, int(prefix_steps), int(video_x.shape[2]))
        if not pairs:
            return video_x, denoise_mask, False
        pairs = [(lp, gp) for lp, gp in pairs if gp < total_prefix]
        if not pairs:
            return video_x, denoise_mask, False
        local_positions = [lp for lp, _ in pairs]
        global_positions = [gp for _, gp in pairs]
        n_sel = len(local_positions)
        full_sigma = tail_noise_aug_schedule(int(prefix_steps), tail_noise_aug, device=video_x.device, dtype=torch.float32)
        global_idx_v = torch.tensor(global_positions, device=video_x.device, dtype=torch.long)
        per_step_sigma = full_sigma[global_idx_v]
        eff_sigma_t = per_step_sigma.clamp(max=float(sigma_v)).view(1, 1, n_sel, 1, 1)
        if float(eff_sigma_t.max().item()) <= 1e-4:
            return video_x, denoise_mask, False

        loc_idx_mask = torch.tensor(local_positions, device=denoise_mask.device, dtype=torch.long)
        prefix_mask = denoise_mask.index_select(2, loc_idx_mask)
        eff_m_t = (eff_sigma_t / float(sigma_v)).clamp(max=1.0).to(device=prefix_mask.device, dtype=prefix_mask.dtype)
        needs_aug = (prefix_mask < 0.5) & (prefix_mask < (eff_m_t - 1e-4))
        if not bool(needs_aug.any()):
            return video_x, denoise_mask, False

        global_idx_clean = torch.tensor(global_positions, device=clean_prefix.device, dtype=torch.long)
        clean_slice = clean_prefix.index_select(2, global_idx_clean).to(device=video_x.device, dtype=torch.float32)
        step_salt = int(round(float(sigma_v) * 10000.0))
        seed_val = int(seed or 0)
        full_shape = (int(clean_prefix.shape[0]), int(clean_prefix.shape[1]), total_prefix,
                      int(clean_prefix.shape[3]), int(clean_prefix.shape[4]))
        cache_key = (seed_val, step_salt, full_shape)
        eps_full_cpu = noise_cache.get(cache_key)
        if eps_full_cpu is None:
            gen = torch.Generator('cpu').manual_seed((seed_val * 1000003 + 1337 + step_salt * 9973) & 0x7FFFFFFF)
            eps_full_cpu = torch.randn(full_shape, generator=gen, dtype=torch.float32)
            if len(noise_cache) >= 32:
                noise_cache.clear()
            noise_cache[cache_key] = eps_full_cpu
        global_idx_cpu = torch.tensor(global_positions, dtype=torch.long)
        eps = eps_full_cpu.index_select(2, global_idx_cpu).to(device=video_x.device, dtype=torch.float32)

        aug_prefix = ((1.0 - eff_sigma_t) * clean_slice + eff_sigma_t * eps).to(video_x.dtype)
        video_mod = video_x.clone()
        loc_idx_v = torch.tensor(local_positions, device=video_x.device, dtype=torch.long)
        v_sel = video_mod.index_select(2, loc_idx_v)
        aug_v = needs_aug.to(device=video_x.device).expand_as(v_sel)
        video_mod[:, :, loc_idx_v] = torch.where(aug_v, aug_prefix.expand_as(v_sel), v_sel)

        eff_mask = denoise_mask.clone()
        eff_mask[:, :, loc_idx_mask] = torch.where(
            needs_aug, torch.maximum(prefix_mask, eff_m_t.expand_as(prefix_mask)), prefix_mask)
        return video_mod, eff_mask, True

    span = min(total_prefix, int(video_x.shape[2]))
    if span <= 0:
        return video_x, denoise_mask, False
    per_step_sigma = tail_noise_aug_schedule(span, tail_noise_aug, device=video_x.device, dtype=torch.float32)
    eff_sigma_t = per_step_sigma.clamp(max=float(sigma_v)).view(1, 1, span, 1, 1)
    if float(eff_sigma_t.max().item()) <= 1e-4:
        return video_x, denoise_mask, False

    prefix_mask = denoise_mask[:, :, :span]
    eff_m_t = (eff_sigma_t / float(sigma_v)).clamp(max=1.0).to(device=prefix_mask.device, dtype=prefix_mask.dtype)
    needs_aug = (prefix_mask < 0.5) & (prefix_mask < (eff_m_t - 1e-4))
    if not bool(needs_aug.any()):
        return video_x, denoise_mask, False

    clean_slice = clean_prefix[:, :, :span].to(device=video_x.device, dtype=torch.float32)
    step_salt = int(round(float(sigma_v) * 10000.0))
    seed_val = int(seed or 0)
    cache_key = (seed_val, step_salt, tuple(clean_slice.shape))
    eps_cpu = noise_cache.get(cache_key)
    if eps_cpu is None:
        gen = torch.Generator('cpu').manual_seed((seed_val * 1000003 + 1337 + step_salt * 9973) & 0x7FFFFFFF)
        eps_cpu = torch.randn(clean_slice.shape, generator=gen, dtype=torch.float32)
        if len(noise_cache) >= 32:
            noise_cache.clear()
        noise_cache[cache_key] = eps_cpu
    eps = eps_cpu.to(device=video_x.device, dtype=torch.float32)

    aug_prefix = ((1.0 - eff_sigma_t) * clean_slice + eff_sigma_t * eps).to(video_x.dtype)
    video_mod = video_x.clone()
    aug_v = needs_aug.to(device=video_x.device).expand_as(video_mod[:, :, :span])
    video_mod[:, :, :span] = torch.where(aug_v, aug_prefix.expand_as(video_mod[:, :, :span]), video_mod[:, :, :span])

    eff_mask = denoise_mask.clone()
    eff_mask[:, :, :span] = torch.where(needs_aug, torch.maximum(prefix_mask, eff_m_t.expand_as(prefix_mask)), prefix_mask)
    return video_mod, eff_mask, True


def _damp_context_tokens_hf(h, layout, prefix_steps, strength, context_window=None):
    """Gentle 3x3 spatial HF damping on inherited prefix hidden tokens inside mid-late DiT blocks.

    Preserves exact per-frame spatial mean and leaves text, audio, generated video, and ending tokens untouched.
    """
    if h is None or not torch.is_tensor(h) or h.ndim != 2 or strength <= 0.0 or prefix_steps <= 0:
        return h, False
    sig = getattr(layout, 'signature', None)
    segs = getattr(layout, 'segments', None)
    if not sig or len(sig) < 4 or not segs:
        return h, False
    latent_t, lat_h, lat_w = int(sig[1]), int(sig[2]), int(sig[3])
    hp, wp = lat_h // 2, lat_w // 2
    frame_tokens = hp * wp
    if frame_tokens <= 0 or hp < 2 or wp < 2:
        return h, False
    video_seg = next((s for s in segs if s[2] == 'video'), None)
    if video_seg is None:
        return h, False
    va, vb, _ = video_seg
    if vb - va != latent_t * frame_tokens:
        return h, False

    if context_window is not None:
        pairs = _window_prefix_pairs(context_window, prefix_steps, latent_t)
        if not pairs:
            return h, False
        local_positions = [lp for lp, _ in pairs]
        global_positions = [gp for _, gp in pairs]
        total_prefix = int(prefix_steps)
    else:
        span = min(int(prefix_steps), latent_t)
        if span <= 0:
            return h, False
        local_positions = list(range(span))
        global_positions = local_positions
        total_prefix = span

    n_sel = len(local_positions)
    contiguous_prefix = (local_positions == list(range(n_sel)))
    if contiguous_prefix:
        s0 = va
        s1 = va + n_sel * frame_tokens
        if s1 > h.shape[0]:
            return h, False
    elif vb > h.shape[0]:
        return h, False

    with torch.no_grad():
        d_dim = int(h.shape[1])
        if contiguous_prefix:
            ctx = h[s0:s1].float().reshape(n_sel, hp, wp, d_dim).permute(0, 3, 1, 2).contiguous()
        else:
            loc_idx = torch.tensor(local_positions, device=h.device, dtype=torch.long)
            video_h = h[va:vb].reshape(latent_t, frame_tokens, d_dim)
            ctx = video_h[loc_idx].float().reshape(n_sel, hp, wp, d_dim).permute(0, 3, 1, 2).contiguous()
        smooth = F.avg_pool2d(F.pad(ctx, (1, 1, 1, 1), mode='replicate'), kernel_size=3, stride=1)
        fine = ctx - smooth
        if total_prefix == 1:
            taper = torch.full((n_sel,), 0.5, device=h.device, dtype=torch.float32)
        else:
            u = torch.tensor(global_positions, device=h.device, dtype=torch.float32) / float(total_prefix - 1)
            taper = 1.0 - FEATURE_GUARD_SEAM_TAPER * u
        hf_retain = (1.0 - (FEATURE_GUARD_RATE * float(strength)) * taper).clamp(FEATURE_GUARD_MIN_RETAIN, 1.0)
        hf_retain = hf_retain.view(n_sel, 1, 1, 1)
        delta = fine * (hf_retain - 1.0)
        updated = (ctx + delta - delta.mean(dim=(2, 3), keepdim=True)).permute(0, 2, 3, 1).reshape(n_sel * frame_tokens, d_dim)
        if contiguous_prefix:
            if h.requires_grad:
                out = h.clone()
                out[s0:s1] = updated.to(h.dtype)
                return out, True
            h[s0:s1].copy_(updated.to(h.dtype))
            return h, True
        out = h.clone() if h.requires_grad else h
        updated_frames = updated.reshape(n_sel, frame_tokens, d_dim).to(h.dtype)
        for i, lp in enumerate(local_positions):
            t0 = va + lp * frame_tokens
            out[t0:t0 + frame_tokens].copy_(updated_frames[i])
        return out, True


class _FeatureGuardBlockPatch:
    """ComfyUI double_block replace patch for Veda-compatible prefix hidden-token HF damping."""
    _h3c_feature_guard = True

    def __init__(self, block_index, prefix_steps, strength, receipt, previous=None):
        self.block_index = int(block_index)
        self.prefix_steps = int(prefix_steps)
        self.strength = float(strength)
        self.receipt = receipt
        self.previous = previous

    def __call__(self, args, extra_args):
        topts = args.get('transformer_options') or {}
        if self.receipt.schedule is not None and self.strength > 0.0:
            h_in = args.get('img')
            layout = args.get('layout')
            if layout is not None and torch.is_tensor(h_in):
                with pause_malloc_graph():
                    h_out, applied = _damp_context_tokens_hf(
                        h_in, layout, self.prefix_steps, self.strength,
                        context_window=topts.get('context_window'),
                    )
                if applied:
                    self.receipt.feature_guard_calls += 1
                    if h_out is not h_in:
                        args = dict(args, img=h_out)
        if self.previous is not None:
            return self.previous(args, extra_args)
        return extra_args['original_block'](args)


def _streams(value, shapes):
    from comfy.utils import unpack_latents
    return list(value.tensors) if getattr(value, 'is_nested', False) else list(unpack_latents(value, shapes))


def _restored(value, shapes, segment, originals, core, *, internal=False,
              spatial_mask=None, spatial_base=None,
              spatial_mask_cache=None, spatial_base_cache=None):
    from comfy.nested_tensor import NestedTensor
    from comfy.utils import pack_latents
    parts = _streams(value, shapes)
    video, audio = (v.clone() for v in parts)
    if video.shape[2] != timing.tokens_for_frames(segment.frames) or tuple(video.shape[3:]) != segment.latent_size:
        raise ValueError(f'{WHO}: sampler output shape changed; cannot restore carried frames.')

    def converted(tensor, target, *, sound=False):
        if internal:
            tensor = core.latent_format.process_in(tensor)
            if sound:
                tensor = tensor * core.audio_scale()
        return tensor.to(target)

    if originals is not None:
        video[:, :, :originals.shape[2]] = converted(originals, video)
    if segment.ending_video is not None:
        video[:, :, -segment.ending_video.shape[2]:] = converted(segment.ending_video, video)
    if spatial_mask is not None and spatial_base is not None:
        ctx_tok = originals.shape[2] if originals is not None else 0
        end_tok = segment.ending_video.shape[2] if segment.ending_video is not None else 0
        gen_end = video.shape[2] - end_tok
        if ctx_tok < gen_end:
            edit_mask = _spatial_mask_on_device(
                spatial_mask, ctx_tok, gen_end, video, cache=spatial_mask_cache,
            )
            base_slice = _spatial_base_on_device(
                spatial_base, ctx_tok, gen_end, video, core,
                internal=internal, cache=spatial_base_cache,
            )
            video[:, :, ctx_tok:gen_end] = torch.where(edit_mask, video[:, :, ctx_tok:gen_end], base_slice)
    if segment.carried_audio is not None:
        start = segment.carried_audio_start
        audio[..., start:start + segment.carried_audio.shape[-1]] = converted(segment.carried_audio, audio, sound=True)
    if segment.ending_audio is not None and segment.ending_video is not None:
        start = timing.audio_tail_start(segment.frames, audio.shape[-1],
                                        timing.frames_for_tokens(segment.ending_video.shape[2]))
        audio[..., start:start + segment.ending_audio.shape[-1]] = converted(segment.ending_audio, audio, sound=True)
    result = NestedTensor((video, audio))
    return result if getattr(value, 'is_nested', False) else pack_latents(result.tensors)[0]


def _sample_digest(value, shapes):
    from comfy.nested_tensor import NestedTensor
    from .disk_cache import content_digest
    return content_digest(NestedTensor(_streams(value, shapes)))


def patch_model(model, prepared, segment, originals, capstone, descriptor, balance=1.0, blocks=frozenset(),
                *, anchor_video=None, anchor_offset=0, strength=DEFAULT_STRENGTH, mode='full',
                feature_guard=DEFAULT_FEATURE_GUARD, feature_guard_blocks=FEATURE_GUARD_BLOCKS,
                tail_noise_aug=DEFAULT_TAIL_NOISE_AUG, seam_adapter_strength=0.0,
                on_context_windows='error', windowed=False):
    import comfy.model_base
    import comfy.patcher_extension as pe
    import comfy.utils
    import comfy.sampler_helpers
    from .disk_cache import content_digest
    core = model.model
    if (not isinstance(core, comfy.model_base.MiniMaxH3) or isinstance(core, comfy.model_base.MiniMaxH3Image)
            or not hasattr(core, '_denoise_mask_values')):
        raise ValueError(f'{WHO}: a current native MiniMax H3 AV model with partial masks is required.')
    cw_policy = 'error' if on_context_windows is None else on_context_windows
    if cw_policy not in CONTEXT_WINDOWS_POLICIES:
        raise ValueError(f'{WHO}: unsupported on_context_windows policy {cw_policy!r}; '
                         f'expected one of {CONTEXT_WINDOWS_POLICIES}.')
    windowed = bool(windowed)
    if model.model_options.get('context_handler') is not None and not windowed:
        raise ValueError(f'{WHO}: Context Windows are not supported (on_context_windows="{cw_policy}"); '
                         f'use a non-windowed continuing clip or set on_context_windows="auto".')
    if model.model_options.get('h3c_protection'):
        raise ValueError(f'{WHO}: this model is already protected; connect only one protection node.')
    if mode not in MODES:
        raise ValueError(f'{WHO}: unsupported protection mode {mode!r}; expected one of {MODES}.')
    mode = effective_protection_mode(segment, mode)
    strength = float(strength)
    if not math.isfinite(strength) or not 0.0 <= strength <= 1.0:
        raise ValueError(f'{WHO}: strength must be between 0.0 and 1.0.')
    feature_guard = float(feature_guard)
    if not math.isfinite(feature_guard) or not 0.0 <= feature_guard <= 1.0:
        raise ValueError(f'{WHO}: feature_guard must be between 0.0 and 1.0.')
    tail_noise_aug = float(tail_noise_aug)
    if not math.isfinite(tail_noise_aug) or not 0.0 <= tail_noise_aug <= MAX_TAIL_NOISE_AUG:
        raise ValueError(f'{WHO}: tail_noise_aug must be between 0.0 and {MAX_TAIL_NOISE_AUG:g}.')
    seam_adapter_strength = float(seam_adapter_strength)
    if not math.isfinite(seam_adapter_strength) or not 0.0 <= seam_adapter_strength <= 1.0:
        raise ValueError(f'{WHO}: seam_adapter_strength must be between 0.0 and 1.0.')
    match_mean = (mode == 'full')
    photometric = (mode == 'photometric')
    wavelet_mode = (mode == 'wavelet_ot')

    m = model.clone()
    m.model_options['h3c_protection'] = True
    receipt = ProtectionReceipt()
    previous = m.model_options.get('model_function_wrapper')

    masks = prepared.get('noise_mask')
    has_spatial_mask = _has_spatial_mask(segment)
    if masks is not None:
        video_mask = masks.tensors[0]
        held = ([s for s in range(1, originals.shape[2]) if float(video_mask[0, 0, s].max()) < .5]
                if originals is not None else [])
    else:
        held = []
    spatial_video_mask = masks.tensors[0].clone() if (has_spatial_mask and masks is not None) else None
    spatial_base_video = prepared['samples'].tensors[0].clone() if (has_spatial_mask and masks is not None) else None
    if spatial_video_mask is not None:
        _ctx_tok = originals.shape[2] if originals is not None else 0
        _end_tok = segment.ending_video.shape[2] if segment.ending_video is not None else 0
        _gen_end = spatial_video_mask.shape[2] - _end_tok
        spatial_edit_has_active = bool(
            _ctx_tok < _gen_end and (spatial_video_mask[:, :, _ctx_tok:_gen_end] > 0.5).any()
        )
    else:
        spatial_edit_has_active = True

    balancing = (not windowed) and balance != 1 and bool(blocks) and bool(held)
    if balancing:
        invalid = blocks - set(range(len(core.diffusion_model.blocks)))
        if invalid:
            raise ValueError(f'{WHO}: attention blocks {sorted(invalid)} do not exist in this model.')
        t_opts = m.model_options.setdefault('transformer_options', {})
        t_opts['optimized_attention_override'] = attention_override(
            t_opts.get('optimized_attention_override'), receipt, prepared['samples'].tensors[0].shape[2],
            held, float(balance), blocks)

    active_fg_blocks = ()
    if feature_guard > 0.0 and originals is not None:
        dm_blocks = getattr(core.diffusion_model, 'blocks', None)
        block_count = len(dm_blocks) if hasattr(dm_blocks, '__len__') else 0
        active_fg_blocks = tuple(sorted({int(b) for b in (feature_guard_blocks or ()) if 0 <= int(b) < block_count}))
        if active_fg_blocks:
            dit_existing = (m.model_options.get('transformer_options') or {}).get('patches_replace', {}).get('dit', {})
            for b_idx in active_fg_blocks:
                prev = dit_existing.get(('double_block', b_idx))
                while prev is not None and getattr(prev, '_h3c_feature_guard', False):
                    prev = getattr(prev, 'previous', None)
                patch = _FeatureGuardBlockPatch(b_idx, originals.shape[2], feature_guard, receipt, previous=prev)
                m.set_model_patch_replace(patch, 'dit', 'double_block', b_idx)

    soft_cfg = getattr(segment, 'soft_prefix', None)
    subspace_receipt = None
    subspace_blocks = ()
    if soft_cfg is not None and originals is not None:
        from . import soft_prefix_subspace
        dm_blocks = getattr(core.diffusion_model, 'blocks', None)
        block_count = len(dm_blocks) if hasattr(dm_blocks, '__len__') else None
        subspace_blocks = soft_prefix_subspace.parse_subspace_blocks(None, max_blocks=block_count)
        if subspace_blocks:
            clean_tok = int(getattr(soft_cfg, 'clean_anchor_tokens', originals.shape[2]))
            end_tok_sp = int(segment.ending_video.shape[2]) if segment.ending_video is not None else 0
            m, subspace_receipt = soft_prefix_subspace.apply_subspace_drift_damper(
                m,
                blocks=subspace_blocks,
                prefix_tokens=int(originals.shape[2]),
                clean_prefix_tokens=clean_tok,
                ending_tokens=end_tok_sp,
                total_tokens=int(prepared['samples'].tensors[0].shape[2]),
            )

    expected_samples, expected_shapes = comfy.utils.pack_latents(prepared['samples'].tensors)
    expected_input = _sample_digest(expected_samples, expected_shapes)
    if masks is not None:
        expected_mask = content_digest(comfy.utils.pack_latents([
            comfy.sampler_helpers.prepare_mask(mask, shape, torch.device('cpu'))
            for mask, shape in zip(masks.tensors, expected_shapes)])[0].float())
    else:
        expected_mask = None

    configured_balancing = balance != 1 and bool(blocks) and bool(held)
    prepared_meta = {
        'method': METHOD,
        'base_descriptor': descriptor,
        'anchor_offset': int(anchor_offset),
        'protection_mode': mode,
        'strength': round(float(strength), 6),
        'configured_attention_balance': round(float(balance), 6) if configured_balancing else None,
        'configured_attention_blocks': sorted(blocks) if configured_balancing else None,
        'feature_guard': round(float(feature_guard), 6),
        'feature_guard_blocks': list(active_fg_blocks) if active_fg_blocks else None,
        'tail_noise_aug': round(float(tail_noise_aug), 6),
        'seam_adapter_strength': round(float(seam_adapter_strength), 6) if (seam_adapter_strength > 0.0 and originals is not None) else 0.0,
        'has_originals': originals is not None,
        'has_spatial_mask': bool(has_spatial_mask),
        'spatial_edit_has_active': bool(spatial_edit_has_active),
        'windowed_at_prepare': bool(windowed),
        'cw_policy': str(cw_policy),
        'input_digest': expected_input.hex(),
        'mask_digest': expected_mask.hex() if expected_mask is not None else None,
    }
    if soft_cfg is not None:
        prepared_meta['soft_prefix_sigma'] = round(float(getattr(soft_cfg, 'sigma', 0.0) or 0.0), 6)
        if subspace_blocks:
            prepared_meta['subspace_damper_blocks'] = list(subspace_blocks)
    receipt.prepared = _json_canonical(prepared_meta)

    anc_tensor = anchor_video if anchor_video is not None else capstone
    anc_stats = None
    wavelet_anc_stats = None
    if anc_tensor is not None:
        anc_in = core.latent_format.process_in(anc_tensor.float())
        if wavelet_mode:
            from . import wavelet_ot
            wavelet_anc_stats = wavelet_ot.compute_wavelet_phase_stats(anc_in, abs_offset=anchor_offset)
        else:
            anc_stats = compute_phase_stats(anc_in, abs_offset=anchor_offset)
    tail_stats = None
    wavelet_tail_stats = None
    if originals is not None:
        orig_in = core.latent_format.process_in(originals[:1].float())
        if wavelet_mode:
            from . import wavelet_ot
            wavelet_tail_stats = wavelet_ot.compute_carried_tail_wavelet_stats(orig_in)
        else:
            tail_stats = compute_carried_tail_stats(orig_in)
    end_stats = None
    wavelet_end_stats = None
    if segment.ending_video is not None and segment.ending_video.shape[2] > 0:
        end_in = core.latent_format.process_in(segment.ending_video[:1].float())
        end_offset = int(prepared['samples'].tensors[0].shape[2]) - int(segment.ending_video.shape[2])
        if wavelet_mode:
            from . import wavelet_ot
            wavelet_end_stats = wavelet_ot.compute_ending_head_wavelet_stats(end_in, abs_offset=end_offset)
        else:
            end_stats = compute_ending_head_stats(end_in, abs_offset=end_offset)
    expected_video_t = int(prepared['samples'].tensors[0].shape[2])
    spatial_base_edit_in = None
    spatial_anc_stats = None
    spatial_photo_targets = None
    if (spatial_video_mask is not None and spatial_base_video is not None
            and spatial_edit_has_active and _ctx_tok < _gen_end):
        spatial_base_edit_in = core.latent_format.process_in(
            spatial_base_video[:1, :, _ctx_tok:_gen_end].float()
        ).detach().cpu().contiguous()
        edit_mask_init = spatial_video_mask[:1, :, _ctx_tok:_gen_end]
        spatial_anc_stats = compute_phase_stats(
            spatial_base_edit_in,
            abs_offset=_ctx_tok,
            spatial_mask=edit_mask_init,
        )
        if photometric or wavelet_mode:
            spatial_photo_targets = _compute_phase_rgb_photometric_targets(
                spatial_base_edit_in,
                edit_mask_init,
                abs_offset=_ctx_tok,
            )
    same_shot = bool((segment.protection_source or {}).get('same_shot', True))
    dev_stats_cache = {}
    dev_spatial_stats_cache = {}
    dev_spatial_base_cache = {}
    dev_spatial_photo_cache = {}
    dev_tail_cache = {}
    dev_end_cache = {}
    dev_spatial_mask_cache = {}
    dev_spatial_restore_base_cache = {}
    ref_cache = {}
    noise_cache = {}
    use_post_cfg = hasattr(m, 'set_model_sampler_post_cfg_function')
    active_shapes = [None]
    active_seed = [None]
    clean_prefix_cpu = (
        core.latent_format.process_in(originals[:1].float()).detach().cpu().contiguous()
        if (tail_noise_aug > 0.0 and originals is not None) else None
    )

    def call_model(apply_model, args):
        receipt.balanced_blocks.clear()
        result = previous(apply_model, args) if previous else apply_model(args['input'], args['timestep'], **args['c'])
        missing = blocks - receipt.balanced_blocks if (balancing and not receipt.windowed) else set()
        if missing:
            raise ValueError(f'{WHO}: attention balance never ran on selected blocks {sorted(missing)}; '
                             'another attention patch may be bypassing native attention.')
        return result

    def _stabilize_packed(packed, sigma, shapes):
        has_anc = (wavelet_anc_stats is not None) if (wavelet_mode and spatial_anc_stats is None) else (
            spatial_anc_stats is not None or anc_stats is not None
        )
        if not has_anc or strength <= 0 or receipt.schedule is None:
            return packed
        if spatial_video_mask is not None and not spatial_edit_has_active:
            return packed
        sched = receipt.schedule
        n_steps = max(1, len(sched) - 1)
        step_idx = min(range(n_steps), key=lambda k: abs(sched[k] - sigma))
        u = step_idx / max(1, n_steps - 1) if n_steps > 1 else 0.0
        mean_w, detail_w = _schedule_weights(strength, u)
        if detail_w <= 0 and ((not match_mean and not photometric and not wavelet_mode) or mean_w <= 0):
            return packed
        if shapes is None or len(shapes) != 2:
            raise ValueError(f'{WHO}: missing native packed AV shapes for stabilization.')
        is_nested = getattr(packed, 'is_nested', False)
        video_x0, audio_x0 = _streams(packed, shapes)
        ctx_tok = originals.shape[2] if originals is not None else 0
        end_tok = segment.ending_video.shape[2] if segment.ending_video is not None else 0
        gen_end = video_x0.shape[2] - end_tok
        if ctx_tok < gen_end:
            with pause_malloc_graph():
                edit_spatial_mask = (
                    _spatial_mask_on_device(
                        spatial_video_mask, ctx_tok, gen_end, video_x0, dev_spatial_mask_cache
                    ) if spatial_video_mask is not None else None
                )
                if wavelet_mode and spatial_anc_stats is None and edit_spatial_mask is None:
                    from . import wavelet_ot
                    dev_st = wavelet_ot.stats_on_device(wavelet_anc_stats, video_x0.device, dev_stats_cache)
                    dev_tail = (wavelet_ot.stats_on_device(wavelet_tail_stats, video_x0.device, dev_tail_cache)
                                if wavelet_tail_stats is not None else None)
                    dev_end = (wavelet_ot.stats_on_device(wavelet_end_stats, video_x0.device, dev_end_cache)
                               if wavelet_end_stats is not None else None)
                    gen = wavelet_ot.stabilize_wavelet_ot(
                        video_x0[:, :, ctx_tok:gen_end], dev_st, abs_offset=ctx_tok,
                        strength=detail_w, color_strength=mean_w,
                        tail_stats=dev_tail, end_stats=dev_end, same_shot=same_shot,
                        seam_feather=SEAM_FEATHER_TOKENS if ctx_tok > 0 else 0,
                        end_feather=SEAM_FEATHER_TOKENS if end_tok > 0 else 0,
                        seam_ramp=SEAM_RAMP_TOKENS if ctx_tok > 0 else 0,
                        end_ramp=SEAM_RAMP_TOKENS if end_tok > 0 else 0,
                    )
                else:
                    use_photometric = photometric or (wavelet_mode and spatial_anc_stats is not None)
                    if spatial_anc_stats is not None:
                        dev_st = _stats_on_device(spatial_anc_stats, video_x0.device, dev_spatial_stats_cache)
                        dev_key = str(video_x0.device)
                        if dev_key not in dev_spatial_base_cache:
                            dev_spatial_base_cache[dev_key] = spatial_base_edit_in.to(
                                device=video_x0.device, dtype=torch.float32
                            )
                        dev_spatial_base = dev_spatial_base_cache[dev_key]
                        if use_photometric and spatial_photo_targets is not None:
                            if dev_key not in dev_spatial_photo_cache:
                                dev_spatial_photo_cache[dev_key] = {
                                    p: (
                                        tm.to(device=video_x0.device, dtype=torch.float32),
                                        ty.to(device=video_x0.device, dtype=torch.float32),
                                    )
                                    for p, (tm, ty) in spatial_photo_targets.items()
                                }
                            dev_spatial_photo = dev_spatial_photo_cache[dev_key]
                        else:
                            dev_spatial_photo = None
                        dev_tail = None
                        dev_end = None
                    else:
                        dev_st = _stats_on_device(anc_stats, video_x0.device, dev_stats_cache)
                        dev_spatial_base = None
                        dev_spatial_photo = None
                        dev_tail = _stats_on_device(tail_stats, video_x0.device, dev_tail_cache) if tail_stats is not None else None
                        dev_end = _stats_on_device(end_stats, video_x0.device, dev_end_cache) if end_stats is not None else None
                    gen = _stabilize_video(
                        video_x0[:, :, ctx_tok:gen_end], dev_st, abs_offset=ctx_tok,
                        strength=detail_w, mean_strength=mean_w, match_mean=match_mean,
                        tail_stats=dev_tail, end_stats=dev_end, same_shot=same_shot,
                        seam_feather=SEAM_FEATHER_TOKENS if ctx_tok > 0 else 0,
                        end_feather=SEAM_FEATHER_TOKENS if end_tok > 0 else 0,
                        seam_ramp=SEAM_RAMP_TOKENS if ctx_tok > 0 else 0,
                        end_ramp=SEAM_RAMP_TOKENS if end_tok > 0 else 0,
                        local_mean=True, phase1_std_headroom=PHASE1_STD_HEADROOM,
                        photometric=use_photometric, spatial_mask=edit_spatial_mask,
                        spatial_mask_verified=(edit_spatial_mask is not None),
                        spatial_base=dev_spatial_base,
                        spatial_photo_targets=dev_spatial_photo,
                    )
                parts = ([video_x0[:, :, :ctx_tok]] if ctx_tok > 0 else []) + [gen] + (
                    [video_x0[:, :, gen_end:]] if end_tok > 0 else [])
                video_out = parts[0] if len(parts) == 1 else torch.cat(parts, dim=2)
                if is_nested:
                    from comfy.nested_tensor import NestedTensor
                    return NestedTensor((video_out, audio_x0))
                return comfy.utils.pack_latents((video_out, audio_x0))[0]
        return packed

    def post_cfg(args):
        denoised = args['denoised']
        if receipt.schedule is None:
            return denoised
        sigma_val = args.get('sigma')
        if sigma_val is None:
            return denoised
        shapes = active_shapes[0] or getattr(args.get('model'), 'latent_shapes', None)
        if getattr(denoised, 'is_nested', False):
            tensors = getattr(denoised, 'tensors', None)
            if (not tensors or len(tensors) != 2 or not torch.is_tensor(tensors[0])
                    or tensors[0].ndim < 3 or int(tensors[0].shape[2]) != expected_video_t):
                return denoised
        else:
            if not torch.is_tensor(denoised) or denoised.ndim < 1:
                return denoised
            if (shapes is None or len(shapes) != 2 or len(shapes[0]) < 3
                    or int(shapes[0][2]) != expected_video_t):
                return denoised
            expected_per_batch = sum(math.prod(int(d) for d in s[1:]) for s in shapes)
            if math.prod(int(d) for d in denoised.shape[1:]) != expected_per_batch:
                return denoised
        sigma = float(sigma_val.detach().float().flatten()[0])
        receipt.post_cfg_calls += 1
        return _stabilize_packed(denoised, sigma, shapes)

    def evaluate(apply_model, args):
        c = args['c']
        c_options = c.get('transformer_options') or {}
        if c_options.get('context_window') is not None and not receipt.windowed:
            raise ValueError(f'{WHO}: Context Windows are not supported.')
        if receipt.schedule is None:
            raise ValueError(f'{WHO}: sample this model through the protected sampler path.')
        values = args['timestep'].detach().float().flatten()
        sigma = float(values[0])
        if not bool(torch.isfinite(values).all()) or not bool((values == values[0]).all()) or not 0 <= sigma <= receipt.schedule[0]:
            raise ValueError(f'{WHO}: ambiguous model timestep for the sampling schedule.')
        receipt.calls += 1

        shapes = c.get('latent_shapes')
        conditions = dict(c, transformer_options=dict(c_options))

        has_anc = (wavelet_anc_stats is not None) if wavelet_mode else (anc_stats is not None)
        if (has_anc and strength > 0 and spatial_edit_has_active
                and 'minimax_payload' in conditions):
            payload = conditions['minimax_payload']
            refs = payload.get('refs') or ()
            kfs = payload.get('keyframes') or ()
            cond_lats = payload.get('cond_video_latents')
            kf_count = sum(1 for kf in kfs if kf.get('latent') is not None)
            ref_entries = [r for r in refs if 'latent' in r]
            if cond_lats and len(cond_lats) == kf_count + len(ref_entries):
                # Target only H3 Continuity visual-memory refs; leave user @video* refs, stills and keyframes untouched.
                video_indices = [kf_count + i for i, r in enumerate(ref_entries)
                                 if r.get('h3c_memory') and r.get('kind') in ('video', 'video_audio')]
                if video_indices:
                    new_cond_lats = list(cond_lats)
                    eff_ref_w = min(1.0, strength * REF_STRENGTH_MULTIPLIER)
                    short_mean_w = min(SHORT_REF_MEAN_CAP, strength * 0.35)
                    changed = False
                    for idx in video_indices:
                        ref_t = new_cond_lats[idx]
                        if isinstance(ref_t, torch.Tensor) and ref_t.ndim == 5 and ref_t.shape[1] == 24:
                            ref_key = (id(ref_t), tuple(ref_t.shape), str(ref_t.device), ref_t.dtype, same_shot)
                            cached_entry = ref_cache.get(ref_key)
                            if cached_entry is not None and cached_entry[0]() is ref_t:
                                stab_out = cached_entry[1]
                            else:
                                with pause_malloc_graph():
                                    ref_mean_w = short_mean_w if ref_t.shape[2] <= SHORT_REF_TOKENS else eff_ref_w
                                    ref_in = core.latent_format.process_in(ref_t.float())
                                    if wavelet_mode:
                                        from . import wavelet_ot
                                        dev_st = wavelet_ot.stats_on_device(wavelet_anc_stats, ref_t.device, dev_stats_cache)
                                        ref_stab = wavelet_ot.stabilize_wavelet_ot(
                                            ref_in, dev_st, abs_offset=0,
                                            strength=eff_ref_w, color_strength=ref_mean_w,
                                            same_shot=same_shot,
                                        )
                                    else:
                                        dev_st = _stats_on_device(anc_stats, ref_t.device, dev_stats_cache)
                                        ref_stab = _stabilize_video(
                                            ref_in, dev_st, abs_offset=0,
                                            strength=eff_ref_w, mean_strength=ref_mean_w, match_mean=match_mean,
                                            same_shot=same_shot,
                                            phase1_std_headroom=PHASE1_STD_HEADROOM,
                                            photometric=photometric,
                                        )
                                    stab_out = core.latent_format.process_out(ref_stab).to(dtype=ref_t.dtype)
                                    if len(ref_cache) >= 16:
                                        for dead_k in [k for k, (wref, _) in ref_cache.items() if wref() is None]:
                                            ref_cache.pop(dead_k, None)
                                        if len(ref_cache) >= 16:
                                            ref_cache.clear()
                                    ref_cache[ref_key] = (weakref.ref(ref_t), stab_out)
                            new_cond_lats[idx] = stab_out
                            changed = True
                    if changed:
                        new_payload = dict(payload)
                        new_payload['cond_video_latents'] = new_cond_lats
                        conditions['minimax_payload'] = new_payload

        packed = call_model(apply_model, dict(args, c=conditions))

        if not use_post_cfg and not receipt.windowed:
            cond_or_uncond = args.get('cond_or_uncond') or [0]
            if 1 not in cond_or_uncond:
                packed = _stabilize_packed(packed, sigma, shapes)
        return packed

    def sample(executor, noise, latent_image, sampler, sigmas, denoise_mask=None, callback=None,
               disable_pbar=False, seed=None, latent_shapes=None):
        if not receipt.lock.acquire(blocking=False):
            raise ValueError(f'{WHO}: this prepared model is already sampling.')
        receipt.complete, receipt.accepted, receipt.descriptor = False, set(), None
        receipt.calls = receipt.post_cfg_calls = receipt.balanced = 0
        receipt.feature_guard_calls = receipt.tail_noise_calls = 0
        receipt.windowed = False
        receipt.schedule = None
        ref_cache.clear()
        noise_cache.clear()
        dev_stats_cache.clear()
        dev_spatial_stats_cache.clear()
        dev_spatial_base_cache.clear()
        dev_spatial_photo_cache.clear()
        dev_tail_cache.clear()
        dev_end_cache.clear()
        dev_spatial_mask_cache.clear()
        dev_spatial_restore_base_cache.clear()
        last_restored = None
        guider = getattr(executor, 'class_obj', None)
        orig_guider_options = None
        orig_guider_patcher = None
        try:
            guider_opts = getattr(guider, 'model_options', None)
            orig_patcher = getattr(guider, 'model_patcher', None)
            patcher_opts = getattr(orig_patcher, 'model_options', None)
            cw_opts = None
            if isinstance(guider_opts, dict) and guider_opts.get('context_handler') is not None:
                cw_opts = guider_opts
            elif isinstance(patcher_opts, dict) and patcher_opts.get('context_handler') is not None:
                cw_opts = patcher_opts
            if cw_opts is not None:
                if cw_policy == 'error':
                    raise ValueError(f'{WHO}: Context Windows are not supported (on_context_windows="error"); '
                                     f'use a non-windowed continuing clip or set on_context_windows="auto".')
                fits_one, _, _ = _context_windows_fit_options(cw_opts, segment)
                if fits_one:
                    if isinstance(guider_opts, dict):
                        orig_guider_options = guider_opts
                        guider.model_options = _strip_context_windows_options(guider_opts)
                    if orig_patcher is not None and hasattr(orig_patcher, 'clone'):
                        orig_guider_patcher = orig_patcher
                        guider.model_patcher = _strip_context_windows(orig_patcher)
                    receipt.windowed = False
                else:
                    receipt.windowed = True
            else:
                receipt.windowed = windowed
            schedule = sigmas.detach().double().cpu().flatten().tolist()
            if (len(schedule) < 2 or schedule[-1] != 0 or not all(math.isfinite(s) for s in schedule)
                    or not all(a > b >= 0 for a, b in zip(schedule, schedule[1:]))):
                raise ValueError(f'{WHO}: needs a finite descending sigma schedule ending at zero.')
            if latent_shapes is None or len(latent_shapes) != 2:
                raise ValueError(f'{WHO}: needs native packed AV sampling.')
            if _sample_digest(latent_image, latent_shapes) != expected_input:
                raise ValueError(f'{WHO}: sampler did not receive the prepared input latent.')
            if expected_mask is None:
                if denoise_mask is not None:
                    raise ValueError(f'{WHO}: unexpected noise mask on cut-memory clip.')
            elif denoise_mask is None or content_digest(denoise_mask) != expected_mask:
                raise ValueError(f'{WHO}: sampler did not receive the prepared noise mask.')
            _current_source(segment, descriptor)
            receipt.schedule = schedule
            active_shapes[0] = latent_shapes
            active_seed[0] = int(seed) if seed is not None else 0

            def restored_callback(step, x0, x, total):
                nonlocal last_restored
                restored = _restored(
                    x0, latent_shapes, segment, originals, core, internal=True,
                    spatial_mask=spatial_video_mask, spatial_base=spatial_base_video,
                    spatial_mask_cache=dev_spatial_mask_cache,
                    spatial_base_cache=dev_spatial_restore_base_cache,
                )
                last_restored = restored
                if callback:
                    callback(step, restored, x, total)

            result = executor(noise, latent_image, sampler, sigmas, denoise_mask, restored_callback,
                              disable_pbar, seed, latent_shapes=latent_shapes)
            result = _restored(
                result, latent_shapes, segment, originals, core,
                spatial_mask=spatial_video_mask, spatial_base=spatial_base_video,
                spatial_mask_cache=dev_spatial_mask_cache,
                spatial_base_cache=dev_spatial_restore_base_cache,
            )
            if seam_adapter_strength > 0.0 and originals is not None:
                from comfy.nested_tensor import NestedTensor
                from comfy.utils import pack_latents
                from . import learned_continuity
                vid_s, aud_s = _streams(result, latent_shapes)
                end_tok = int(segment.ending_video.shape[2]) if segment.ending_video is not None else 0
                vid_s = learned_continuity.smooth_continuation_seam(
                    vid_s,
                    int(originals.shape[2]),
                    ending_tokens=end_tok,
                    strength=seam_adapter_strength,
                )
                if spatial_video_mask is not None and spatial_base_video is not None:
                    ctx_tok = int(originals.shape[2])
                    gen_end = vid_s.shape[2] - end_tok
                    if ctx_tok < gen_end:
                        edit_mask = _spatial_mask_on_device(
                            spatial_video_mask, ctx_tok, gen_end, vid_s, dev_spatial_mask_cache
                        )
                        base_slice = _spatial_base_on_device(
                            spatial_base_video, ctx_tok, gen_end, vid_s, core,
                            internal=False, cache=dev_spatial_restore_base_cache,
                        )
                        vid_s[:, :, ctx_tok:gen_end] = torch.where(
                            edit_mask, vid_s[:, :, ctx_tok:gen_end], base_slice
                        )
                wrapped = NestedTensor((vid_s, aud_s))
                result = wrapped if getattr(result, 'is_nested', False) else pack_latents(wrapped.tensors)[0]
            if not receipt.calls:
                raise ValueError(f'{WHO}: the protected model was not evaluated by the sampler.')
            if balancing and not receipt.windowed and not receipt.balanced:
                raise ValueError(f'{WHO}: attention balance never ran; another attention patch replaces native H3 '
                                 'attention on these blocks. Set attention_balance to 1 or remove that patch.')
            receipt.accepted = {_sample_digest(result, latent_shapes)}
            if last_restored is not None:
                receipt.accepted.add(_sample_digest(core.process_latent_out(last_restored.cpu()), latent_shapes))
            is_windowed = bool(receipt.windowed)
            final_descriptor = dict(
                descriptor,
                strength=strength,
                protection_mode=mode,
                anchor_offset=int(anchor_offset),
                sampling_steps=len(schedule) - 1,
                attention_balance=float(balance) if (balancing and not is_windowed) else None,
                attention_blocks=sorted(blocks) if (balancing and not is_windowed) else None,
                feature_guard=float(feature_guard) if receipt.feature_guard_calls > 0 else 0.0,
                feature_guard_calls=int(receipt.feature_guard_calls),
                feature_guard_blocks=list(active_fg_blocks) if receipt.feature_guard_calls > 0 else None,
                tail_noise_aug=float(tail_noise_aug) if receipt.tail_noise_calls > 0 else 0.0,
                tail_noise_calls=int(receipt.tail_noise_calls),
                seam_adapter_strength=float(seam_adapter_strength) if (seam_adapter_strength > 0.0 and originals is not None) else 0.0,
                windowed_protection=is_windowed,
            )
            if has_spatial_mask:
                final_descriptor['spatial_mask'] = True
                if not spatial_edit_has_active:
                    final_descriptor['spatial_mask_empty'] = True
                elif spatial_anc_stats is not None:
                    final_descriptor['spatial_mask_reference'] = 'host_base'
                    if wavelet_mode:
                        final_descriptor['spatial_mask_fallback'] = 'photometric'
            if soft_cfg is not None:
                final_descriptor['soft_prefix_sigma'] = round(float(getattr(soft_cfg, 'sigma', 0.0) or 0.0), 6)
                if subspace_receipt is not None:
                    final_descriptor['subspace_damper_calls'] = int(subspace_receipt.block_calls)
                    final_descriptor['subspace_damper_blocks'] = sorted(subspace_receipt.damped_blocks) if subspace_receipt.damped_blocks else list(subspace_blocks)
            receipt.descriptor = final_descriptor
            receipt.complete = True
            return result
        finally:
            if orig_guider_options is not None and guider is not None:
                guider.model_options = orig_guider_options
            if orig_guider_patcher is not None and guider is not None:
                guider.model_patcher = orig_guider_patcher
            active_shapes[0] = None
            active_seed[0] = None
            receipt.schedule = None
            last_restored = None
            ref_cache.clear()
            noise_cache.clear()
            dev_stats_cache.clear()
            dev_spatial_stats_cache.clear()
            dev_spatial_base_cache.clear()
            dev_spatial_photo_cache.clear()
            dev_tail_cache.clear()
            dev_end_cache.clear()
            dev_spatial_mask_cache.clear()
            dev_spatial_restore_base_cache.clear()
            receipt.lock.release()

    if clean_prefix_cpu is not None:
        prefix_steps = int(originals.shape[2])

        def diffusion_wrapper(executor, x, timestep, context, transformer_options={},
                              minimax_payload=None, denoise_mask=None, audio_denoise_mask=None, **kwargs):
            eff_x = x
            eff_mask = denoise_mask
            eff_t_opts = transformer_options
            if (receipt.schedule is not None and denoise_mask is not None
                    and isinstance(x, (list, tuple)) and len(x) >= 2):
                with pause_malloc_graph():
                    sigma_v = float(timestep.detach().float().flatten()[0].item()) / 1000.0
                    v_mod, m_mod, applied = _apply_tail_noise_aug(
                        x[0], denoise_mask, clean_prefix_cpu, prefix_steps, sigma_v,
                        tail_noise_aug, active_seed[0], noise_cache,
                        context_window=(transformer_options or {}).get('context_window'))
                if applied:
                    receipt.tail_noise_calls += 1
                    eff_x = [v_mod, *x[1:]]
                    eff_mask = m_mod
                    eff_t_opts = _PreAugTransformerOptions(transformer_options, denoise_mask)
            try:
                return executor(eff_x, timestep, context, eff_t_opts,
                                minimax_payload=minimax_payload, denoise_mask=eff_mask,
                                audio_denoise_mask=audio_denoise_mask, **kwargs)
            finally:
                if isinstance(eff_t_opts, _PreAugTransformerOptions):
                    eff_t_opts.restore_parent()

        pe.add_wrapper_with_key(pe.WrappersMP.DIFFUSION_MODEL, METHOD, diffusion_wrapper,
                                m.model_options, is_model_options=True)

    m.set_model_unet_function_wrapper(evaluate)
    if use_post_cfg:
        m.set_model_sampler_post_cfg_function(post_cfg, disable_cfg1_optimization=False)
    # Run restoration outside existing wrappers, so Save sees the final restored result.
    pe.add_wrapper_with_key(pe.WrappersMP.OUTER_SAMPLE, METHOD, sample, m.model_options, is_model_options=True)
    return m, receipt


def _validate_cached_receipt(segment, receipt, cached_receipt, latent):
    if (not cached_receipt.complete or not isinstance(cached_receipt.descriptor, dict)
            or 'samples' not in latent
            or disk_cache.content_digest(latent['samples']) not in cached_receipt.accepted):
        raise ValueError(f'{WHO}: this output has no matching completed sampling receipt; sample again.')
    if 'source' in (getattr(segment, 'protection_source', None) or {}):
        _current_source(segment, cached_receipt.descriptor)
    prep = receipt.prepared
    if not isinstance(prep, dict):
        raise ValueError(f'{WHO}: segment has no active prepared protection parameters; sample again.')
    if not isinstance(cached_receipt.prepared, dict) or cached_receipt.prepared != prep:
        raise ValueError(f'{WHO}: cached output does not match current segment or protection settings; sample again.')
    desc = _json_canonical(cached_receipt.descriptor)
    is_windowed = bool(desc.get('windowed_protection', False))
    if prep.get('windowed_at_prepare') and not is_windowed:
        raise ValueError(f'{WHO}: cached output was not sampled in windowed protection mode; sample again.')
    if is_windowed:
        if prep.get('cw_policy') != 'auto':
            raise ValueError(f'{WHO}: cached windowed output does not match current segment settings; sample again.')
        if prep.get('windowed_at_prepare') and not continuity_resolution.segment_has_windowed_protection_work(
            segment, strength=prep.get('strength', 0.0)
        ):
            raise ValueError(f'{WHO}: cached windowed output does not match current segment settings; sample again.')
    expected_strength = prep['strength']
    expected_balance = None if is_windowed else prep['configured_attention_balance']
    expected_blocks = None if is_windowed else prep['configured_attention_blocks']
    desc_strength = desc.get('strength')
    desc_balance = desc.get('attention_balance')
    desc_seam = desc.get('seam_adapter_strength', 0.0)
    try:
        strength_ok = desc_strength is not None and round(float(desc_strength), 6) == expected_strength
        balance_ok = (None if desc_balance is None else round(float(desc_balance), 6)) == expected_balance
        seam_ok = round(float(desc_seam), 6) == prep['seam_adapter_strength']
    except (TypeError, ValueError):
        strength_ok = False
        balance_ok = False
        seam_ok = False
    if (desc.get('method') != METHOD
            or desc.get('protection_mode') != prep['protection_mode']
            or not strength_ok
            or desc.get('anchor_offset') != prep['anchor_offset']
            or not balance_ok
            or desc.get('attention_blocks') != expected_blocks
            or not seam_ok):
        raise ValueError(f'{WHO}: cached output does not match current protection settings; sample again.')
    if bool(desc.get('spatial_mask', False)) != bool(prep.get('has_spatial_mask', False)):
        raise ValueError(f'{WHO}: cached output spatial mask state does not match current segment; sample again.')
    if prep.get('has_spatial_mask') and (bool(desc.get('spatial_mask_empty', False)) != (not prep.get('spatial_edit_has_active', True))):
        raise ValueError(f'{WHO}: cached output spatial mask activity does not match current segment; sample again.')
    expected_spatial_fallback = (
        'photometric'
        if (prep.get('protection_mode') == 'wavelet_ot'
            and prep.get('has_spatial_mask')
            and prep.get('spatial_edit_has_active', True))
        else None
    )
    if desc.get('spatial_mask_fallback') != expected_spatial_fallback:
        raise ValueError(f'{WHO}: cached output spatial mask fallback does not match current segment; sample again.')
    base_desc = prep.get('base_descriptor') or {}
    for k, v in base_desc.items():
        if desc.get(k) != v:
            raise ValueError(f'{WHO}: cached output anchor metadata ({k}) does not match current segment; sample again.')
    return copy.deepcopy(cached_receipt.descriptor)


def validate_save(segment, latent):
    receipt = segment.protection_receipt
    if receipt is None and RECEIPT_KEY not in latent:
        return None
    latent_receipt = latent.get(RECEIPT_KEY)
    if not isinstance(receipt, ProtectionReceipt) or not isinstance(latent_receipt, ProtectionReceipt):
        raise ValueError(f'{WHO}: connect this node\'s returned segment and sampler output to Save Segment.')
    if latent_receipt is receipt:
        if not receipt.complete or disk_cache.content_digest(latent['samples']) not in receipt.accepted:
            raise ValueError(f'{WHO}: this output has no matching completed sampling receipt; sample again.')
        return copy.deepcopy(receipt.descriptor)
    if not getattr(latent_receipt, 'from_cache', False):
        raise ValueError(f'{WHO}: connect this node\'s returned segment and sampler output to Save Segment.')
    return _validate_cached_receipt(segment, receipt, latent_receipt, latent)


from comfy_api.latest import io
from .nodes import CATEGORY, SegmentType


def _context_windows_fit_options(options, segment):
    """Return (fits_one_window, window_count, window_length_frames) for model_options carrying context_handler."""
    frames = getattr(segment, 'frames', None)
    if not isinstance(frames, int) or isinstance(frames, bool) or frames <= 0:
        return False, 2, DEFAULT_CONTEXT_WINDOW_FRAMES
    options = options or {}
    h3c_cw = options.get('h3c_context_windows')
    if isinstance(h3c_cw, dict):
        length = h3c_cw.get('context_length')
        overlap = h3c_cw.get('context_overlap', DEFAULT_CONTEXT_WINDOW_OVERLAP)
        if isinstance(length, int) and not isinstance(length, bool) and length > 0:
            if not isinstance(overlap, int) or isinstance(overlap, bool) or overlap <= 0:
                overlap = DEFAULT_CONTEXT_WINDOW_OVERLAP
            snapped_len, snapped_ov = timing.window_settings(length, overlap)
            count = timing.window_count(frames, snapped_len, snapped_ov)
            return count <= 1, count, snapped_len

    handler = options.get('context_handler')
    h_len = getattr(handler, 'context_length', None)
    if isinstance(h_len, int) and not isinstance(h_len, bool) and h_len > 0:
        if hasattr(handler, 'context_schedule'):
            # ComfyUI IndexListContextHandler stores context_length/overlap in latent video tokens.
            total_tokens = timing.tokens_for_frames(timing.window_frames(frames))
            if total_tokens <= h_len:
                return True, 1, timing.frames_for_tokens(h_len)
            h_ov = getattr(handler, 'context_overlap', 0)
            if not isinstance(h_ov, int) or isinstance(h_ov, bool) or h_ov < 0:
                h_ov = 0
            stride = max(1, h_len - h_ov)
            count = 1 + -(-(total_tokens - h_len) // stride)
            return False, count, timing.frames_for_tokens(h_len)
        h_ov = getattr(handler, 'context_overlap', DEFAULT_CONTEXT_WINDOW_OVERLAP)
        if not isinstance(h_ov, int) or isinstance(h_ov, bool) or h_ov <= 0:
            h_ov = DEFAULT_CONTEXT_WINDOW_OVERLAP
        snapped_len, snapped_ov = timing.window_settings(h_len, h_ov)
        count = timing.window_count(frames, snapped_len, snapped_ov)
        return count <= 1, count, snapped_len

    snapped_len, snapped_ov = timing.window_settings(DEFAULT_CONTEXT_WINDOW_FRAMES, DEFAULT_CONTEXT_WINDOW_OVERLAP)
    count = timing.window_count(frames, snapped_len, snapped_ov)
    return count <= 1, count, snapped_len


def _context_windows_fit(model, segment):
    """Return (fits_one_window, window_count, window_length_frames) for a model carrying context_handler."""
    return _context_windows_fit_options(getattr(model, 'model_options', None), segment)


def _strip_context_windows_options(options):
    """Return a shallow-cloned model_options dict with context_handler and CW sampling wrappers removed."""
    cleaned = dict(options or {})
    cleaned.pop('context_handler', None)
    cleaned.pop('h3c_context_windows', None)
    t_opts = cleaned.get('transformer_options')
    if isinstance(t_opts, dict):
        wrappers = t_opts.get('wrappers')
        if isinstance(wrappers, dict):
            cw_keys = (
                ('sampler_sample', 'ContextWindows_sampler_sample'),
                ('prepare_sampling', 'ContextWindows_prepare_sampling'),
            )
            if any(isinstance(wrappers.get(wtype), dict) and wkey in wrappers[wtype] for wtype, wkey in cw_keys):
                new_t_opts = dict(t_opts)
                new_wrappers = dict(wrappers)
                for wtype, wkey in cw_keys:
                    bucket = new_wrappers.get(wtype)
                    if isinstance(bucket, dict) and wkey in bucket:
                        bucket_copy = dict(bucket)
                        bucket_copy.pop(wkey, None)
                        new_wrappers[wtype] = bucket_copy
                new_t_opts['wrappers'] = new_wrappers
                cleaned['transformer_options'] = new_t_opts
    return cleaned


def _strip_context_windows(model):
    """Clone model and remove context_handler metadata without mutating the incoming model_options."""
    cloned = model.clone()
    cloned.model_options = _strip_context_windows_options(getattr(cloned, 'model_options', None))
    if hasattr(cloned, 'remove_wrappers_with_key'):
        import comfy.patcher_extension as pe
        cloned.remove_wrappers_with_key(pe.WrappersMP.SAMPLER_SAMPLE, 'ContextWindows_sampler_sample')
        cloned.remove_wrappers_with_key(pe.WrappersMP.PREPARE_SAMPLING, 'ContextWindows_prepare_sampling')
    return cloned


class H3C_ContinuityProtection(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(node_id='H3C_ContinuityProtection', display_name=WHO, category=CATEGORY,
                         description='Sampler-level protection against darkening, color burn, saturation creep and '
                                     'edge halos across continuations and visual-memory cuts. Connect model to the '
                                     'guider, latent to the sampler and the returned segment to Save Segment. Turn off '
                                     'old Context noise. Compatible with H3 Disk Cache. Coordinates with '
                                     'Context Windows on mixed-length timelines.',
                         inputs=[io.Model.Input('model'), io.Latent.Input('latent'), SegmentType.Input('segment'),
                                 io.Boolean.Input('enabled', default=True),
                                 io.Float.Input('strength', default=DEFAULT_STRENGTH, min=0.0, max=1.0, step=0.05,
                                                optional=True,
                                                tooltip='Stabilization strength toward the clean scene anchor across '
                                                        'sampling steps (default 0.70; 0 disables latent stabilization).'),
                                 io.Combo.Input('mode', options=list(MODES), default='full', optional=True,
                                                tooltip="'full' (default) aligns 24-channel mean, contrast, and dual-scale HF. "
                                                        "'photometric' anchors only the 3D linear RGB highlight/shadow subspace "
                                                        "(leaving 21 geometry/motion channels untouched, auto-gating on scene shifts). "
                                                        "'contrast_only' caps contrast/HF overshoot without pulling exposure. "
                                                        "'wavelet_ot' stabilizes 2-level Haar LL2 midtones [p10..p85] via 3D RGB "
                                                        "Sliced-Wasserstein OT, radial corner vignette equalization, and anisotropic HH1 crackle damping."),
                                 io.Float.Input('attention_balance', default=1.0, min=0.0, max=1000.0, step=0.1,
                                                optional=True, advanced=True,
                                                tooltip='Experimental (native attention only). 1 = unchanged.'),
                                 io.String.Input('attention_blocks', default=LIGHTING_BLOCKS, optional=True,
                                                 advanced=True,
                                                 tooltip='Transformer blocks (0-49) attention_balance applies to.'),
                                 io.Float.Input('feature_guard', default=DEFAULT_FEATURE_GUARD, min=0.0, max=1.0,
                                                step=0.05, optional=True, advanced=True,
                                                tooltip='Veda-compatible DiT mid-late double_block spatial HF damping on '
                                                        'carried prefix hidden tokens only (default 0.55; 0 = off).'),
                                 io.Float.Input('tail_noise_aug', default=DEFAULT_TAIL_NOISE_AUG, min=0.0,
                                                max=MAX_TAIL_NOISE_AUG, step=0.01, optional=True, advanced=True,
                                                tooltip='Opt-in zero-VAE in-loop tapered Flow-Matching noise augmentation '
                                                        'on carried prefix tokens (0 = off; try 0.04-0.10 on long chains).'),
                                 io.Float.Input('seam_adapter_strength', default=0.0, min=0.0, max=1.0,
                                                step=0.05, optional=True, advanced=True,
                                                tooltip='Opt-in bundled H3SeamTransitionAdapter post-sampling seam '
                                                        'smoother across post-carry tokens (0 = off; carryErr == 0.0).'),
                                 io.Combo.Input('on_context_windows', options=list(CONTEXT_WINDOWS_POLICIES),
                                                default='auto', optional=True, advanced=True,
                                                tooltip="Policy when Context Windows are attached (upstream or "
                                                        "downstream): 'auto' (default) strips unused context windows "
                                                        "on single-window clips so full protection runs and switches "
                                                        "to windowed protection (full-tensor x0 and visual-memory "
                                                        "reference stabilization, feature_guard, tail_noise_aug, "
                                                        "seam_adapter, exact restoration; attention_balance skipped) "
                                                        "on multi-window clips; 'error' raises ValueError.")],
                         outputs=[io.Model.Output(display_name='model'), io.Latent.Output(display_name='latent'),
                                  SegmentType.Output(display_name='segment'), io.String.Output(display_name='info')])

    @classmethod
    def validate_inputs(cls, strength=None, mode=None, attention_balance=None, attention_blocks=None,
                        feature_guard=None, tail_noise_aug=None, seam_adapter_strength=None,
                        on_context_windows=None, **kwargs):
        checks = [
            validation.validate_float_range(strength, label='strength', min_value=0.0, max_value=1.0, node=WHO),
            validation.validate_choice(mode, MODES, label='mode', node=WHO),
            validation.validate_float_range(attention_balance, label='attention_balance', min_value=0.0,
                                            max_value=1000.0, node=WHO),
            validation.validate_float_range(feature_guard, label='feature_guard', min_value=0.0, max_value=1.0,
                                            node=WHO),
            validation.validate_float_range(tail_noise_aug, label='tail_noise_aug', min_value=0.0,
                                            max_value=MAX_TAIL_NOISE_AUG, node=WHO),
            validation.validate_float_range(seam_adapter_strength, label='seam_adapter_strength', min_value=0.0,
                                            max_value=1.0, node=WHO),
            validation.validate_choice(on_context_windows, CONTEXT_WINDOWS_POLICIES,
                                       label='on_context_windows', node=WHO),
        ]
        if attention_blocks is not None:
            if not isinstance(attention_blocks, str):
                checks.append(f"{WHO}: attention_blocks must be a string.")
            else:
                checks.append(validation.validate_callable(parse_blocks, attention_blocks))
        return validation.first_error(*checks)

    @classmethod
    def fingerprint_inputs(cls, enabled=True, seam_adapter_strength=0.0, **kwargs):
        return disk_cache.bundled_weight_fingerprint(
            "seam_adapter",
            continuity_resolution.seam_adapter_path,
            continuity_resolution.seam_adapter_filename,
            seam_adapter_strength,
            enabled=enabled,
        )

    @classmethod
    def execute(cls, model, latent, segment, enabled=True, strength=DEFAULT_STRENGTH, mode='full',
                attention_balance=1.0, attention_blocks=LIGHTING_BLOCKS,
                feature_guard=DEFAULT_FEATURE_GUARD, tail_noise_aug=DEFAULT_TAIL_NOISE_AUG,
                seam_adapter_strength=0.0, on_context_windows='auto'):
        policy = 'auto' if on_context_windows is None else on_context_windows
        if policy not in CONTEXT_WINDOWS_POLICIES:
            raise ValueError(f'{WHO}: unsupported on_context_windows policy {policy!r}; '
                             f'expected one of {CONTEXT_WINDOWS_POLICIES}.')
        reason = 'Disabled.' if not enabled else passthrough_reason(segment)
        if reason:
            return io.NodeOutput(model, latent, segment, f'{WHO}: passed through. {reason}')
        stripped_windows = False
        windowed_mode = False
        cw_windows = 1
        cw_length = DEFAULT_CONTEXT_WINDOW_FRAMES
        model_opts = getattr(model, 'model_options', None)
        if isinstance(model_opts, dict) and model_opts.get('context_handler') is not None:
            if policy == 'error':
                raise ValueError(f'{WHO}: Context Windows are not supported (on_context_windows="error"); '
                                 f'use a non-windowed continuing clip or set on_context_windows="auto".')
            fits_one, cw_windows, cw_length = _context_windows_fit(model, segment)
            if fits_one:
                model = _strip_context_windows(model)
                stripped_windows = True
            else:
                has_windowed_work = continuity_resolution.segment_has_windowed_protection_work(
                    segment, strength=strength
                )
                if not has_windowed_work:
                    frames = getattr(segment, 'frames', None)
                    return io.NodeOutput(
                        model, latent, segment,
                        f'{WHO}: passed through with warning — Context Windows active on a multi-window '
                        f'cut-memory clip ({frames} frames, {cw_windows} windows of {cw_length} frames) '
                        f'with strength=0.0 and no carried/ending/spatial-mask regions requiring restoration. '
                        f'Disk sampling cache preserved.',
                    )
                windowed_mode = True
        blocks = parse_blocks(attention_blocks)
        resolved_source = effective_protection_source(segment)
        owned = replace(segment, timeline=copy.deepcopy(segment.timeline),
                        protection_source=copy.deepcopy(resolved_source))
        eff_mode = effective_protection_mode(owned, mode)
        front, capstone, descriptor = load_anchors(owned)
        if 'source' in (owned.protection_source or {}):
            anchor_video, anchor_offset = load_anchor_clip(owned, descriptor)
        else:
            anchor_video, anchor_offset = front, 0
        prepared, originals = prepare_latent(latent, owned, front)
        model, owned.protection_receipt = patch_model(
            model, prepared, owned, originals, capstone, descriptor,
            attention_balance, blocks,
            anchor_video=anchor_video, anchor_offset=anchor_offset,
            strength=strength, mode=eff_mode,
            feature_guard=feature_guard, tail_noise_aug=tail_noise_aug,
            seam_adapter_strength=seam_adapter_strength,
            on_context_windows=policy, windowed=windowed_mode)
        prepared[RECEIPT_KEY] = owned.protection_receipt
        record = owned.timeline or {}
        desc_mode = descriptor.get('mode')
        if 'bridge' in record:
            mode_note = 'cross-scene bridge' if (owned.protection_source or {}).get('cross_scene') else 'bridge'
        elif 'layer' in record:
            mode_note = 'video layer'
        elif desc_mode == 'cut_memory':
            mode_note = 'cut memory'
        elif desc_mode == 'generative_extend_head':
            mode_note = 'generative head extend'
        elif desc_mode == 'patch_prefixless' or _is_prefixless_patch(owned):
            mode_note = 'prefixless patch'
        else:
            mode_note = 'continuation'
        source_label = descriptor.get('source_index')
        if source_label is None:
            source_label = descriptor.get('source_box') or 'anchor'
        if windowed_mode:
            frames = getattr(owned, 'frames', None)
            active_parts = []
            if float(strength) > 0.0:
                active_parts.append('full-tensor x0 & reference stabilization')
            if originals is not None:
                active_parts.append('window-aware prefix hooks and exact restoration')
            elif (owned.carried_audio is not None or owned.ending_video is not None
                  or owned.ending_audio is not None or _has_spatial_mask(owned)):
                active_parts.append('exact ending/spatial-mask restoration')
            active_note = (', '.join(active_parts) + ' active.') if active_parts else 'active.'
            message = (f'{WHO}: prepared windowed protection ({mode_note}, anchor box {source_label}, '
                       f'mode {eff_mode}, strength {float(strength):.2f}, '
                       f'{frames}-frame clip, {cw_windows} windows of {cw_length} frames); '
                       f'attention balance skipped, {active_note} '
                       f'Disk sampling cache supported.')
        else:
            message = (f'{WHO}: prepared ({mode_note}, anchor box {source_label}, '
                       f'mode {eff_mode}, strength {float(strength):.2f}); sampler-level stabilization active. '
                       f'Disk sampling cache supported.')
        if stripped_windows:
            message += ' Stripped unused Context Windows handler (clip fits in 1 window).'
        if _has_spatial_mask(owned):
            vm_edit = prepared['noise_mask'].tensors[0]
            ctx_tok = originals.shape[2] if originals is not None else 0
            end_tok = owned.ending_video.shape[2] if owned.ending_video is not None else 0
            gen_end = vm_edit.shape[2] - end_tok
            if ctx_tok < gen_end and not bool((vm_edit[:, :, ctx_tok:gen_end] > 0.5).any()):
                message += ' Spatial mask empty: stabilization bypassed, frozen pixels preserved.'
            elif eff_mode == 'wavelet_ot':
                message += (
                    ' Spatial mask active: wavelet_ot spatial fallback using host-base photometric anchoring '
                    'on active pixels, frozen pixels preserved.'
                )
            else:
                message += ' Spatial mask active: stabilizing active pixels only, frozen pixels preserved.'
        t_opts = model.model_options.get('transformer_options', {})
        if hasattr(t_opts.get('optimized_attention_override'), 'h3c_balance'):
            message += f' Attention balance {attention_balance:g} on {len(blocks)} blocks.'
        dit_patches = (t_opts.get('patches_replace') or {}).get('dit') or {}
        fg_count = sum(1 for p in dit_patches.values() if getattr(p, '_h3c_feature_guard', False))
        if fg_count > 0:
            message += f' Feature guard {float(feature_guard):.2f} on {fg_count} blocks.'
        sp_count = sum(1 for p in dit_patches.values() if getattr(p, '_h3c_subspace_damper', False))
        if sp_count > 0:
            message += f' Subspace drift damper active on {sp_count} blocks.'
        if (t_opts.get('wrappers') or {}).get('diffusion_model', {}).get(METHOD):
            message += f' Tail noise aug {float(tail_noise_aug):.2f}.'
        if float(seam_adapter_strength) > 0.0 and originals is not None:
            message += f' Seam adapter {float(seam_adapter_strength):.2f}.'
        return io.NodeOutput(model, prepared, owned, message)
