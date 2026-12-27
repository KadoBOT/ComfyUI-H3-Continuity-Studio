"""Native H3 continuation protection; public techniques credited in the long-chain guide."""

import copy
import math
import threading
from dataclasses import replace
from typing import NamedTuple

import torch
import torch.nn.functional as F

from . import latents, store, timeline, timing

METHOD = 'h3c-continuity-protection-v1'
WHO = 'H3 Continuity Protection'
RECEIPT_KEY = '_h3c_protection_receipt'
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
DUAL_RGB_GATE_FULL = 0.45
DUAL_RGB_GATE_ZERO = 0.90
DUAL_LATENT_GATE_FULL = 1.5
DUAL_LATENT_GATE_ZERO = 3.0
MODES = ('full', 'photometric', 'contrast_only')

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
        if (span and skip_reshape and mask is None and not kwargs.get('skip_output_reshape')
                and options.get('block_index') in blocks and k.shape[-2] == layout.seq_len
                and frames in (tokens, tokens + 1)):
            rows = (span[1] - span[0]) // frames

            def index(slots):
                return torch.cat([torch.arange(span[0] + s * rows, span[0] + (s + 1) * rows) for s in slots]).to(k.device)

            receipt.balanced += 1
            receipt.balanced_blocks.add(options['block_index'])
            return balanced_attention(q, k, v, index([0] + [tokens] * (frames > tokens)), index(held), balance)
        if previous:
            return previous(func, q, k, v, heads, mask=mask, skip_reshape=skip_reshape, **kwargs)
        return func(q, k, v, heads, mask=mask, skip_reshape=skip_reshape, **kwargs)
    override.h3c_balance = balance
    return override


def passthrough_reason(segment):
    info = getattr(segment, 'protection_source', None) or {}
    record = getattr(segment, 'timeline', None) or {}
    if 'flatten' in record:
        return 'GPU flatten: latents already encoded.'
    if record.get('audio_only') or record.get('patch_kind') == 'audio_patch':
        return 'Audio-only patch: video tokens are frozen.'
    # Bridges, replacements, and layers stay protected whenever Timeline attaches a ready protection_source.
    if any(kind in record for kind in ('bridge', 'replacement', 'layer')) and not info:
        return 'Bridge, replacement or layer: no protected continuing chain.'
    if info.get('status') == 'skip':
        return info.get('reason') or 'No protected continuing chain.'
    if getattr(segment, 'carried_video', False) is None and info.get('mode') != 'cut_memory':
        return 'Fresh clip: no carried chain.'
    return None


def _is_appearance_reset(box):
    return bool(box.plate_changes or (box.new_scene and not box.cut))


def _selected_memory_target(parsed, index):
    box = parsed.boxes[index]
    if not box.cut or box.new_scene or box.memory != 'selected':
        return None
    for item in box.memories:
        if not isinstance(item, dict):
            continue
        candidates = [i for i, source in enumerate(parsed.boxes) if source.id == item.get('box')]
        if len(candidates) != 1:
            continue
        source = candidates[0]
        frame = item.get('frame', 0)
        if type(frame) is not int or frame < 0:
            continue
        if (source >= index if parsed.tracks is None else
                timeline.box_start(parsed, source) * timeline.FPS + frame >= timeline.box_start(parsed, index) * timeline.FPS):
            continue
        return source
    return None


def _resolve_root(parsed, index, seen=None):
    """Find the earliest clean scene root index whose visual tone/lighting owns box `index`, or None.

    A `new_scene=True` cut always starts a fresh lighting/exposure root (never inheriting mean/color
    across scene/lighting changes via `cast`, `selected`, or `scene` visual memory). A `new_scene=False`
    cut with `memory='selected'` follows its first valid earlier explicit memory reference across
    intervening flashbacks or resets, while an in-chain `plate_changes` (or `new_scene` without `cut`)
    resets the root to that box for subsequent clips.
    """
    seen = set() if seen is None else set(seen)
    if index in seen:
        return None
    seen.add(index)
    box = parsed.boxes[index]
    chain = timeline.continuation_chain(parsed, index)
    if len(chain) >= 2:
        resets = [i for i in chain if _is_appearance_reset(parsed.boxes[i])]
        if resets:
            latest = resets[-1]
            return None if latest == index else latest
        root = _resolve_root(parsed, chain[0], seen)
        return chain[0] if root is None else root
    if not box.cut or box.memory == 'off' or box.new_scene:
        return None
    target = _selected_memory_target(parsed, index)
    if target is not None:
        if _is_appearance_reset(parsed.boxes[target]):
            return target
        root = _resolve_root(parsed, target, seen)
        return target if root is None else root
    indices = timeline.track_indices(parsed, index)
    pos = indices.index(index)
    start_pos = max(p for p, i in enumerate(indices[:pos + 1])
                    if p == 0 or (parsed.boxes[i].cut and parsed.boxes[i].new_scene)
                    or _is_appearance_reset(parsed.boxes[i])
                    or _selected_memory_target(parsed, i) is not None)
    start = indices[start_pos]
    if start == index:
        return None
    if _is_appearance_reset(parsed.boxes[start]):
        return start
    root = _resolve_root(parsed, start, seen)
    return start if root is None else root


def source_info(parsed, index, entries, is_done, guides, ending, *, folder=None):
    """Defer optional source failures: ordinary Timeline graphs need no protection anchor."""
    if _is_appearance_reset(parsed.boxes[index]):
        return dict(status='skip', reason='Appearance change: resets protection root for subsequent clips.')
    chain = timeline.continuation_chain(parsed, index)
    is_cut = len(chain) < 2
    root = _resolve_root(parsed, index)
    if root is None:
        return dict(status='skip', reason='Fresh clip or track gap: no carried chain.')
    source = entries.get(root + 1)
    is_imported = bool(
        source and (source.get('imported') or (source.get('timeline') or {}).get('imported')
                    or source.get('has_latents') is False)
    )
    if (not source or store.box_of(source) != parsed.boxes[root].id
            or (not is_cut and not is_done(root, source))
            or (is_cut and not is_imported and folder is not None and not store.has_segment_latents(folder, source))):
        return dict(status='error', reason='The chain source needs rendering before protection can run.')
    if is_imported or (folder is not None and not store.has_segment_latents(folder, source)):
        return dict(status='skip', reason='Imported clip root has no native H3 latents; protection skipped.')
    mode = 'cut_memory' if is_cut else 'continuation'
    if is_cut:
        reason = 'Cut memory clip: anchor statistical protection active.'
    elif ending:
        reason = 'A following clip holds the ending.'
    elif timeline.is_loop_closing(parsed, index):
        reason = 'Loop to start owns the target ending pose.'
    elif guides or (timeline.continuing_follower(parsed, index) is None and parsed.boxes[index].last):
        reason = 'An authored frame guide owns the target pose.'
    else:
        reason = ''
    return dict(status='ready', mode=mode, same_shot=(not is_cut and root in chain),
                source=copy.deepcopy(source), context_noise=parsed.context_noise, capstone_suppressed=reason)


def patch_source_info(parsed, index, base_entry, *, base_dir=None, folder=None, has_prefix_pin=True, has_suffix_pin=False):
    """Build `protection_source` for a chunk patch rooted directly at its host clip's own `seg_NNNN` latent."""
    import os
    if not has_prefix_pin:
        return dict(status='skip', reason='Near-start chunk patch has no frozen prefix.')
    if not isinstance(base_entry, dict):
        return dict(status='error', reason='The base clip needs rendering before protection can run.')
    check_dir = base_dir if base_dir is not None else folder
    if (base_entry.get('imported') or (base_entry.get('timeline') or {}).get('imported')
            or base_entry.get('has_latents') is False
            or (check_dir is not None and not store.has_segment_latents(check_dir, base_entry))):
        return dict(status='skip', reason='Imported clip has no native H3 latents; protection skipped.')
    reason = 'Chunk patch holds the ending.' if has_suffix_pin else ''
    info = dict(status='ready', mode='continuation', same_shot=True, source=copy.deepcopy(base_entry),
                context_noise=False, capstone_suppressed=reason)
    if base_dir is not None and (
        folder is None or os.path.normcase(os.path.abspath(base_dir)) != os.path.normcase(os.path.abspath(folder))
    ):
        info['source_dir'] = base_dir
    return info


def _scene_anchor_index(parsed, index):
    """Return the clean scene root index for box `index` (itself when it starts a fresh scene/root)."""
    root = _resolve_root(parsed, index)
    return index if root is None else root


def _entry_has_native_latents(entry, folder=None):
    if not isinstance(entry, dict):
        return False
    if (entry.get('imported') or (entry.get('timeline') or {}).get('imported')
            or entry.get('has_latents') is False):
        return False
    if folder is not None and not store.has_segment_latents(folder, entry):
        return False
    return True


def _resolve_endpoint_anchor(parsed, index, entries, *, endpoint_entry=None, endpoint_dir=None, folder=None):
    root_idx = _scene_anchor_index(parsed, index)
    if root_idx == index and isinstance(endpoint_entry, dict):
        src = endpoint_entry
        src_dir = endpoint_dir if endpoint_dir is not None else folder
    else:
        src = entries.get(root_idx + 1)
        src_dir = folder
    if src is None or store.box_of(src) != parsed.boxes[root_idx].id:
        return root_idx, None, src_dir
    if not _entry_has_native_latents(src, src_dir):
        return root_idx, None, src_dir
    return root_idx, src, src_dir


def bridge_source_info(parsed, before_idx, after_idx, entries, *, before_entry=None, after_entry=None,
                       before_dir=None, after_dir=None, folder=None, carried=True):
    """Build dual-endpoint `protection_source` for a bridge or replacement between `before_idx` and `after_idx`."""
    import os
    if before_idx is None or after_idx is None:
        return dict(status='skip', reason='Bridge endpoints unavailable; protection skipped.')
    if before_entry is not None and not _entry_has_native_latents(
        before_entry, before_dir if before_dir is not None else folder
    ):
        return dict(status='skip', reason='Outgoing clip has no native H3 latents; protection skipped.')
    if after_entry is not None and not _entry_has_native_latents(
        after_entry, after_dir if after_dir is not None else folder
    ):
        return dict(status='skip', reason='Incoming clip has no native H3 latents; protection skipped.')
    before_root, before_src, before_src_dir = _resolve_endpoint_anchor(
        parsed, before_idx, entries, endpoint_entry=before_entry, endpoint_dir=before_dir, folder=folder,
    )
    after_root, after_src, after_src_dir = _resolve_endpoint_anchor(
        parsed, after_idx, entries, endpoint_entry=after_entry, endpoint_dir=after_dir, folder=folder,
    )
    if before_src is None or after_src is None:
        return dict(status='skip', reason='Endpoint anchor has no native H3 latents; protection skipped.')
    same_scene = (before_root == after_root)
    same_shot = bool(carried and same_scene and not parsed.boxes[after_idx].cut)
    info = dict(
        status='ready',
        mode='continuation' if carried else 'cut_memory',
        dual_endpoint=True,
        same_scene=same_scene,
        same_shot=same_shot,
        source=copy.deepcopy(before_src),
        after_source=copy.deepcopy(after_src),
        context_noise=False,
        capstone_suppressed='A following clip holds the ending.',
    )
    if before_src_dir is not None and (
        folder is None or os.path.normcase(os.path.abspath(before_src_dir)) != os.path.normcase(os.path.abspath(folder))
    ):
        info['source_dir'] = before_src_dir
    if after_src_dir is not None and (
        folder is None or os.path.normcase(os.path.abspath(after_src_dir)) != os.path.normcase(os.path.abspath(folder))
    ):
        info['after_source_dir'] = after_src_dir
    return info


def layer_source_info(parsed, index, memories, entries, *, folder=None):
    """Build `cut_memory` `protection_source` for a video layer backed by protected `visual_memory`."""
    if not memories:
        return dict(status='skip', reason='Fresh video layer without visual memory: protection skipped.')
    for record in memories:
        mem_num = record.get('index')
        if not isinstance(mem_num, int) or not (1 <= mem_num <= len(parsed.boxes)):
            continue
        mem_idx = mem_num - 1
        root_idx = _scene_anchor_index(parsed, mem_idx)
        src = entries.get(root_idx + 1)
        if src is None or store.box_of(src) != parsed.boxes[root_idx].id:
            continue
        if _entry_has_native_latents(src, folder):
            return dict(
                status='ready',
                mode='cut_memory',
                same_shot=False,
                source=copy.deepcopy(src),
                context_noise=False,
                capstone_suppressed='Cut memory video layer: anchor statistical protection active.',
            )
    return dict(status='skip', reason='Referenced visual memory has no native H3 latents; protection skipped.')


def _identity(entry):
    return {key: entry.get(key) for key in ('index', 'stem', 'created', 'frames', 'context_frames', 'played',
                                           'latent_width', 'latent_height', 'timeline')}


def _resolve_verified_source(segment, expected, *, expected_stamp=None, source_dir=None):
    folder = segment.sequence.folder
    manifest = store.load_manifest(folder)
    src_dir = folder
    current = next((e for e in manifest['segments'] if store.box_of(e) == store.box_of(expected)), None)
    if (current is None or _identity(current) != _identity(expected)) and expected.get('created'):
        from . import stacks
        found = stacks._find_take_by_created(folder, manifest, expected.get('created'))
        if found is not None and _identity(found[1]) == _identity(expected):
            src_dir, current = found
    if (current is None or _identity(current) != _identity(expected)) and source_dir is not None:
        if store.has_segment_latents(source_dir, expected):
            src_dir, current = source_dir, expected
    if current is None or _identity(current) != _identity(expected):
        raise ValueError(f'{WHO}: source take changed; prepare the Timeline again.')
    if (current.get('latent_height'), current.get('latent_width')) != tuple(d * 16 for d in segment.latent_size):
        raise ValueError(f'{WHO}: source resolution differs; render the chain at the same resolution.')
    try:
        stamp = store.latent_stamp(src_dir, current)
    except OSError as error:
        raise ValueError(f'{WHO}: source latent is unavailable: {error}') from None
    if expected_stamp is not None and stamp != expected_stamp:
        raise ValueError(f'{WHO}: source latent changed; prepare the Timeline again.')
    return current, stamp, src_dir


def _current_source(segment, descriptor=None):
    info = segment.protection_source or {}
    if info.get('status') != 'ready':
        raise ValueError(f"{WHO}: source unavailable. {info.get('reason', 'Use a native Timeline segment.')}")
    current, stamp, src_dir = _resolve_verified_source(
        segment,
        info['source'],
        expected_stamp=descriptor['source_stamp'] if descriptor is not None else None,
        source_dir=info.get('source_dir'),
    )
    after_expected = info.get('after_source')
    if (descriptor is not None and after_expected is not None
            and descriptor.get('after_source_stamp') is not None
            and _identity(after_expected) != _identity(info['source'])):
        _resolve_verified_source(
            segment,
            after_expected,
            expected_stamp=descriptor['after_source_stamp'],
            source_dir=info.get('after_source_dir'),
        )
    return current, stamp, src_dir


def load_anchors(segment):
    source, stamp, folder = _current_source(segment)
    info = segment.protection_source or {}
    delivered = source.get('context_frames', 0) + store.played_frames(source)
    cap_slot = 5 * ((delivered - 1) // 17)
    front = store.load_video_window(folder, source, 0, 1)
    reason = info['capstone_suppressed']
    back = None if reason else store.load_video_window(folder, source, cap_slot, 1)
    shape = (1, 24, 1, *segment.latent_size)
    if any(tuple(v.shape) != shape or not v.is_floating_point() for v in (front, back) if v is not None):
        raise ValueError(f'{WHO}: source does not contain a compatible H3 video anchor.')
    from .disk_cache import content_digest
    descriptor = dict(method=METHOD, mode=info.get('mode', 'continuation'),
                      source_box=store.box_of(source), source_index=source.get('index'),
                      source_stem=source['stem'], source_created=source.get('created'),
                      source_layout=(source.get('timeline') or {}).get('layout'), source_stamp=stamp,
                      source_digest=content_digest((front, back)).hex(), context_frames=segment.context_frames,
                      capstone_suppressed=reason)
    if info.get('dual_endpoint'):
        descriptor['dual_endpoint'] = True
        descriptor['same_scene'] = bool(info.get('same_scene', False))
        after_expected = info.get('after_source')
        if after_expected is not None and _identity(after_expected) != _identity(info['source']):
            after_src, after_stamp, _ = _resolve_verified_source(
                segment, after_expected, source_dir=info.get('after_source_dir'),
            )
            descriptor['after_source_box'] = store.box_of(after_src)
            descriptor['after_source_index'] = after_src.get('index')
            descriptor['after_source_stem'] = after_src['stem']
            descriptor['after_source_created'] = after_src.get('created')
            descriptor['after_source_stamp'] = after_stamp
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


def _select_framing_window(full_anc, carried_video, tail_tokens, *, seam_map=None):
    """Return best starting relative offset inside `full_anc` matching `carried_video`'s seam framing."""
    total = int(full_anc.shape[2])
    tail_rel = max(0, total - tail_tokens)
    if total <= tail_tokens:
        return tail_rel
    if seam_map is None:
        if (carried_video is None or carried_video.ndim != 5
                or int(carried_video.shape[1]) != 24 or int(carried_video.shape[2]) <= 0):
            return tail_rel
        seam_map = _framing_signature_rgb8(carried_video[:1, :, -1:])  # [1, 3, 8, 8]
    if seam_map.numel() == 0 or _is_spatially_flat_rgb8(seam_map):
        return tail_rel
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
    best_rel = tail_rel
    best_score = -1e9
    for rel in candidates:
        win_score = max(tok_scores[rel:rel + tail_tokens])
        if rel == tail_rel:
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
    src_ctx = source.get('context_frames', 0)
    anc_start = timing.tokens_for_frames(src_ctx) if src_ctx else 0
    delivered = src_ctx + store.played_frames(source)
    total_tok = store.video_tokens(folder, source)
    delivered_tok = next((t for t in range(1, total_tok + 1) if timing.frames_for_tokens(t) >= delivered), total_tok)
    end_tok = max(anc_start + 1, min(total_tok, delivered_tok))
    if (segment.protection_source or {}).get('same_shot'):
        tail_tokens = min(end_tok - anc_start, TAIL_ANCHOR_TOKENS)
        tail_start = end_tok - tail_tokens
        carried = getattr(segment, 'carried_video', None)
        can_match = (end_tok - anc_start > tail_tokens and carried is not None
                     and carried.ndim == 5 and int(carried.shape[1]) == 24 and int(carried.shape[2]) > 0)
        seam_map = _framing_signature_rgb8(carried[:1, :, -1:]) if can_match else None
        if seam_map is not None and not _is_spatially_flat_rgb8(seam_map):
            full_anc = store.load_video_window(folder, source, anc_start, end_tok - anc_start)
            if full_anc.ndim != 5 or full_anc.shape[:2] != (1, 24) or tuple(full_anc.shape[3:]) != segment.latent_size:
                raise ValueError(f'{WHO}: source does not contain a compatible H3 video anchor.')
            best_rel = _select_framing_window(full_anc, carried, tail_tokens, seam_map=seam_map)
            return full_anc[:, :, best_rel:best_rel + tail_tokens], anc_start + best_rel
        anc_start = tail_start
    anc_video = store.load_video_window(folder, source, anc_start, end_tok - anc_start)
    if anc_video.ndim != 5 or anc_video.shape[:2] != (1, 24) or tuple(anc_video.shape[3:]) != segment.latent_size:
        raise ValueError(f'{WHO}: source does not contain a compatible H3 video anchor.')
    return anc_video, anc_start


def load_after_anchor_clip(segment, descriptor=None):
    """Load the played video latent tokens of `after_source` for cross-scene dual-endpoint protection."""
    info = segment.protection_source or {}
    after_expected = info.get('after_source')
    if after_expected is None:
        return None, 0
    after_src, _, folder = _resolve_verified_source(
        segment,
        after_expected,
        expected_stamp=descriptor.get('after_source_stamp') if descriptor is not None else None,
        source_dir=info.get('after_source_dir'),
    )
    src_ctx = after_src.get('context_frames', 0)
    anc_start = timing.tokens_for_frames(src_ctx) if src_ctx else 0
    delivered = src_ctx + store.played_frames(after_src)
    total_tok = store.video_tokens(folder, after_src)
    delivered_tok = next((t for t in range(1, total_tok + 1) if timing.frames_for_tokens(t) >= delivered), total_tok)
    end_tok = max(anc_start + 1, min(total_tok, delivered_tok))
    anc_video = store.load_video_window(folder, after_src, anc_start, end_tok - anc_start)
    if anc_video.ndim != 5 or anc_video.shape[:2] != (1, 24) or tuple(anc_video.shape[3:]) != segment.latent_size:
        raise ValueError(f'{WHO}: incoming source does not contain a compatible H3 video anchor.')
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
    if segment.carried_video is None:
        if (segment.protection_source or {}).get('mode') != 'cut_memory':
            raise ValueError(f'{WHO}: carried video does not match the native segment.')
        prepared = dict(latent, samples=NestedTensor((video.clone(), audio.clone())))
        return prepared, None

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

    same(video[:, :, :count], segment.carried_video, 'carried video')
    if segment.carried_audio is not None:
        start = segment.carried_audio_start
        same(audio[..., start:start + segment.carried_audio.shape[-1]], segment.carried_audio, 'carried audio')
    if segment.ending_video is not None:
        same(video[:, :, -segment.ending_video.shape[2]:], segment.ending_video, 'ending video')
    if segment.ending_audio is not None:
        start = timing.audio_tail_start(segment.frames, audio.shape[-1],
                                        timing.frames_for_tokens(segment.ending_video.shape[2]))
        same(audio[..., start:start + segment.ending_audio.shape[-1]], segment.ending_audio, 'ending audio')
    masks = latent.get('noise_mask')
    if not getattr(masks, 'is_nested', False) or len(masks.tensors) != 2:
        raise ValueError(f'{WHO}: expected the native Timeline AV noise mask.')
    vm, am = masks.tensors
    end_start = video.shape[2] - (segment.ending_video.shape[2] if segment.ending_video is not None else 0)
    if (tuple(vm.shape[2:]) != tuple(video.shape[2:]) or vm.shape[0] != video.shape[0] or vm.shape[1] not in (1, 24)
            or not bool((vm[:, :, :count] == 0).all()) or not bool((vm[:, :, count:end_start] == 1).all())
            or (end_start < video.shape[2] and not bool((vm[:, :, end_start:] == 0).all()))):
        raise ValueError(f'{WHO}: expected the native Timeline video noise mask.')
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


def _flat_mask_from_smooth(smooth):
    """Gradient-based edge-preserving flat mask [B, 1, T, H, W]: 1.0 on flats/smooth gradients, 0.25 on edges."""
    b, _, t, _, _ = smooth.shape
    gx = F.pad(smooth[:, :, :, :, 1:] - smooth[:, :, :, :, :-1], (0, 1))
    gy = F.pad(smooth[:, :, :, 1:, :] - smooth[:, :, :, :-1, :], (0, 0, 0, 1))
    grad = torch.sqrt((gx * gx + gy * gy).mean(dim=1, keepdim=True) + 1e-8)
    g_med = grad.flatten(3).median(dim=-1).values.view(b, 1, t, 1, 1).clamp_min(1e-4)
    return 0.25 + 0.75 * torch.exp(-1.0 * (grad / g_med - 1.25).clamp_min(0.0))


def _compute_rgb_photometric_stats(z):
    """Project 24ch H3 video latent into [-1, +1] linear RGB subspace -> (rgb_mid[3], y_p15[1], rgb_std).

    `rgb_mid` is the mean linear RGB over the trimmed [p20, p80] luminance band, so highlights
    (>p80, e.g. bright windows) and deep shadows (<p20) do not bias the midtone anchor.
    """
    if z is None or z.ndim != 5 or int(z.shape[1]) != 24 or z.numel() == 0:
        return None, None, 0.0
    a = _H3_LATENT_RGB_FACTORS.to(device=z.device, dtype=torch.float32)
    bias = _H3_LATENT_RGB_BIAS.to(device=z.device, dtype=torch.float32)
    flat = z.float().permute(0, 2, 3, 4, 1).reshape(-1, 24)
    rgb = flat @ a + bias
    y = 0.299 * rgb[:, 0] + 0.587 * rgb[:, 1] + 0.114 * rgb[:, 2]
    q = torch.tensor([0.15, 0.20, 0.80], device=y.device, dtype=torch.float32)
    qs = torch.quantile(y, q)
    y_p15 = qs[0:1]
    mid_mask = (y >= qs[1] - 1e-6) & (y <= qs[2] + 1e-6)
    rgb_mid = rgb[mid_mask].mean(dim=0) if bool(mid_mask.any()) else rgb.mean(dim=0)
    rgb_std = float(rgb.std(dim=0, unbiased=False).mean().item())
    return rgb_mid, y_p15, rgb_std


def _compute_per_token_rgb_mid(x_sub):
    """Compute per-token trimmed [p20, p80] midtone linear RGB ([T, 3]) and global rgb_std."""
    a = _H3_LATENT_RGB_FACTORS.to(device=x_sub.device, dtype=torch.float32)
    bias = _H3_LATENT_RGB_BIAS.to(device=x_sub.device, dtype=torch.float32)
    t_len = int(x_sub.shape[2])
    # [B, C, T, H, W] -> [T, B*H*W, 24]
    tok_flat = x_sub.float().permute(2, 0, 3, 4, 1).reshape(t_len, -1, 24)
    rgb = tok_flat @ a + bias  # [T, N_tok, 3]
    rgb_std = float(rgb.reshape(-1, 3).std(dim=0, unbiased=False).mean().item())
    y = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]  # [T, N_tok]
    q = torch.tensor([0.20, 0.80], device=y.device, dtype=torch.float32)
    qs = torch.quantile(y, q, dim=-1)  # [2, T]
    mid_mask = (y >= qs[0].unsqueeze(-1) - 1e-6) & (y <= qs[1].unsqueeze(-1) + 1e-6)  # [T, N_tok]
    count = mid_mask.sum(dim=-1, keepdim=True)  # [T, 1]
    rgb_mid = (rgb * mid_mask.unsqueeze(-1)).sum(dim=1) / count.clamp_min(1)
    rgb_mid = torch.where(count > 0, rgb_mid, rgb.mean(dim=1))
    return rgb_mid, rgb_std


def _apply_rgb_photometric_anchor(x_sub, root_mid, root_y_p15, alpha, *,
                                  ramp_sub=None, shadow_alpha=PHOTO_SHADOW_ALPHA):
    """Anchor 3D linear RGB subspace ([-1, +1]) to trimmed [p20, p80] midtone and post-lift y_p15 shadow floor.

    Uses the Tikhonov ridge pseudoinverse so all 21 orthogonal geometry/texture/motion channels remain
    strictly untouched, applies a spatially uniform shift across (H, W), and gates smoothly to 0 across
    genuine scene/lighting shifts [0.22, 0.42]. Supports both global [3]/[1] and per-token [T, 3]/[T] targets.
    """
    if (root_mid is None or alpha <= 1e-5 or x_sub.ndim != 5
            or int(x_sub.shape[1]) != 24 or x_sub.shape[2] == 0):
        return x_sub
    t_len = int(x_sub.shape[2])
    per_token = root_mid.ndim == 2 and int(root_mid.shape[0]) == t_len and int(root_mid.shape[1]) == 3
    if per_token:
        curr_mid, rgb_std = _compute_per_token_rgb_mid(x_sub)
        if rgb_std < PHOTO_MIN_RGB_STD:
            return x_sub
        target_mid = root_mid.to(device=x_sub.device, dtype=torch.float32)  # [T, 3]
        d_rgb = target_mid - curr_mid  # [T, 3]
        norm_d = d_rgb.norm(dim=-1)  # [T]
        gate = ((PHOTO_GATE_ZERO - norm_d) / max(1e-5, PHOTO_GATE_ZERO - PHOTO_GATE_FULL)).clamp(0.0, 1.0)  # [T]
        if bool((gate <= 0.0).all()):
            return x_sub
        eff_alpha = float(alpha) * gate  # [T]
        pinv = _H3_RGB_RIDGE_PINV.to(device=x_sub.device, dtype=torch.float32)

        out = x_sub.float()
        active_shift = (norm_d >= 1e-4) & (eff_alpha > 1e-5)
        if bool(active_shift.any()):
            d_clamped = torch.where(
                active_shift.unsqueeze(-1),
                d_rgb.clamp(-PHOTO_MAX_RGB_STEP, PHOTO_MAX_RGB_STEP) * eff_alpha.unsqueeze(-1),
                torch.zeros_like(d_rgb),
            )  # [T, 3]
            dz = (d_clamped @ pinv).transpose(0, 1).view(1, 24, t_len, 1, 1)
            out = out + (dz * ramp_sub if ramp_sub is not None else dz)

        if root_y_p15 is not None and shadow_alpha > 1e-4 and bool((gate > PHOTO_SHADOW_MIN_GATE).any()):
            a = _H3_LATENT_RGB_FACTORS.to(device=out.device, dtype=torch.float32)
            bias = _H3_LATENT_RGB_BIAS.to(device=out.device, dtype=torch.float32)
            rgb_map = torch.einsum('bcthw,cd->bdthw', out, a) + bias.view(1, 3, 1, 1, 1)
            y_map = 0.299 * rgb_map[:, 0:1] + 0.587 * rgb_map[:, 1:2] + 0.114 * rgb_map[:, 2:3]
            post_y_p15 = torch.quantile(
                y_map.permute(2, 0, 1, 3, 4).reshape(t_len, -1), 0.15, dim=-1
            )  # [T]
            r_y15 = root_y_p15.to(device=out.device, dtype=torch.float32).flatten()
            if r_y15.numel() == 1:
                r_y15 = r_y15.expand(t_len)
            else:
                r_y15 = r_y15[:t_len]
            crush = (r_y15 - post_y_p15 - PHOTO_SHADOW_MARGIN).clamp_min(0.0)
            active_shadow = (gate > PHOTO_SHADOW_MIN_GATE) & (crush > 0.0)
            if bool(active_shadow.any()):
                dy = torch.where(
                    active_shadow,
                    (crush * float(shadow_alpha) * gate).clamp(max=PHOTO_SHADOW_MAX_DY),
                    torch.zeros_like(crush),
                )  # [T]
                denom = (PHOTO_SHADOW_Y_MID - post_y_p15).clamp_min(0.50).view(1, 1, t_len, 1, 1)
                w_dark = ((PHOTO_SHADOW_Y_MID - y_map) / denom).clamp(0.0, 1.0)
                dz_gray = (dy.unsqueeze(-1).expand(-1, 3) @ pinv).transpose(0, 1).view(1, 24, t_len, 1, 1)
                delta_dark = dz_gray * w_dark
                out = out + (delta_dark * ramp_sub if ramp_sub is not None else delta_dark)
        return out.to(dtype=x_sub.dtype)

    curr_mid, _, rgb_std = _compute_rgb_photometric_stats(x_sub)
    if curr_mid is None or rgb_std < PHOTO_MIN_RGB_STD:
        return x_sub
    target_mid = root_mid.to(device=x_sub.device, dtype=torch.float32).flatten()[:3]
    d_rgb = target_mid - curr_mid
    norm_d = float(d_rgb.norm().item())
    if norm_d >= PHOTO_GATE_ZERO:
        return x_sub
    gate = (1.0 if norm_d <= PHOTO_GATE_FULL
            else max(0.0, 1.0 - (norm_d - PHOTO_GATE_FULL) / max(1e-5, PHOTO_GATE_ZERO - PHOTO_GATE_FULL)))
    eff_alpha = float(alpha) * gate
    pinv = _H3_RGB_RIDGE_PINV.to(device=x_sub.device, dtype=torch.float32)

    out = x_sub.float()
    if norm_d >= 1e-4 and eff_alpha > 1e-5:
        d_clamped = d_rgb.clamp(-PHOTO_MAX_RGB_STEP, PHOTO_MAX_RGB_STEP) * eff_alpha
        dz = (d_clamped @ pinv).view(1, 24, 1, 1, 1)
        out = out + (dz * ramp_sub if ramp_sub is not None else dz)

    if root_y_p15 is not None and shadow_alpha > 1e-4 and gate > PHOTO_SHADOW_MIN_GATE:
        a = _H3_LATENT_RGB_FACTORS.to(device=out.device, dtype=torch.float32)
        bias = _H3_LATENT_RGB_BIAS.to(device=out.device, dtype=torch.float32)
        rgb_map = torch.einsum('bcthw,cd->bdthw', out, a) + bias.view(1, 3, 1, 1, 1)
        y_map = 0.299 * rgb_map[:, 0:1] + 0.587 * rgb_map[:, 1:2] + 0.114 * rgb_map[:, 2:3]
        post_y_p15 = float(torch.quantile(y_map.flatten(), 0.15).item())
        r_y15 = float(root_y_p15.flatten()[0].item())
        crush = r_y15 - post_y_p15 - PHOTO_SHADOW_MARGIN
        if crush > 0.0:
            dy = min(PHOTO_SHADOW_MAX_DY, crush * float(shadow_alpha) * gate)
            w_dark = ((PHOTO_SHADOW_Y_MID - y_map) / max(0.50, PHOTO_SHADOW_Y_MID - post_y_p15)).clamp(0.0, 1.0)
            dz_gray = (torch.tensor([dy, dy, dy], device=out.device, dtype=torch.float32) @ pinv).view(1, 24, 1, 1, 1)
            delta_dark = dz_gray * w_dark
            out = out + (delta_dark * ramp_sub if ramp_sub is not None else delta_dark)
    return out.to(dtype=x_sub.dtype)


def _weighted_hf_rms(high, flat_mask):
    w_den = flat_mask.sum(dim=(2, 3, 4), keepdim=True).clamp_min(1e-6)
    return torch.sqrt(((high * high) * flat_mask).sum(dim=(2, 3, 4), keepdim=True) / w_den).clamp_min(1e-5)


def _soft_knee_hf_damp(x, anc_hf, flat_mask, *, kernel_size, overshoot_ratio, knee_headroom):
    """One-sided C1 tanh soft-knee HF overshoot damper weighted by flat_mask with exact per-frame mean preservation."""
    _, high = _split_hf(x, kernel_size=kernel_size)
    cur_hf = _weighted_hf_rms(high, flat_mask)
    cap = anc_hf * float(overshoot_ratio)
    excess = (cur_hf - cap).clamp_min(0.0)
    hcap = (cap * float(knee_headroom)).clamp_min(1e-5)
    target_hf = cap + hcap * torch.tanh(excess / hcap)
    raw_scale = (target_hf / cur_hf).clamp(0.0, 1.0)
    spatial_scale = 1.0 - (1.0 - raw_scale) * flat_mask
    delta = high * (spatial_scale - 1.0)
    return x + delta - delta.mean(dim=(3, 4), keepdim=True)


def _tensor_stats(z):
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


def compute_phase_stats(video, abs_offset=0):
    """Compute separate phase-0 (t%5==0, 1-frame) and phase-1 (t%5!=0, 4-frame) channel stats."""
    z = video.float()
    t = z.shape[2]
    p0 = [k for k in range(t) if (abs_offset + k) % 5 == 0]
    p1 = [k for k in range(t) if (abs_offset + k) % 5 != 0]
    all_stats = _tensor_stats(z)
    return {
        0: _tensor_stats(z[:, :, p0]) if p0 else all_stats,
        1: _tensor_stats(z[:, :, p1]) if p1 else all_stats,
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


compute_ending_entrance_stats = compute_ending_head_stats


def _phase_rgb_mid(ph):
    """Return trimmed midtone linear RGB from PhaseStats, falling back to legacy rgb_p95 slot."""
    if len(ph) > 6 and ph[6] is not None:
        return ph[6]
    return ph[4] if len(ph) > 4 else None


def _dual_endpoint_gate(start_ph, end_ph, std_ref):
    """Smooth [0, 1] gate that disables mean/photometric interpolation when endpoint exposures diverge sharply."""
    s_rgb = _phase_rgb_mid(start_ph)
    e_rgb = _phase_rgb_mid(end_ph)
    if s_rgb is not None and e_rgb is not None:
        dist = float((e_rgb.flatten()[:3] - s_rgb.flatten()[:3]).norm().item())
        if dist <= DUAL_RGB_GATE_FULL:
            return 1.0
        if dist >= DUAL_RGB_GATE_ZERO:
            return 0.0
        return max(0.0, 1.0 - (dist - DUAL_RGB_GATE_FULL) / max(1e-5, DUAL_RGB_GATE_ZERO - DUAL_RGB_GATE_FULL))
    norm_lat = float(((end_ph[0] - start_ph[0]).abs() / std_ref.clamp_min(1e-3)).mean().item())
    if norm_lat <= DUAL_LATENT_GATE_FULL:
        return 1.0
    if norm_lat >= DUAL_LATENT_GATE_ZERO:
        return 0.0
    return max(0.0, 1.0 - (norm_lat - DUAL_LATENT_GATE_FULL) / max(1e-5, DUAL_LATENT_GATE_ZERO - DUAL_LATENT_GATE_FULL))



def _stats_on_device(stats, device, cache):
    key = str(device)
    if key not in cache:
        cache[key] = {
            p: PhaseStats(*(t.to(device=device, dtype=torch.float32) if t is not None else None for t in vals))
            for p, vals in stats.items()
        }
    return cache[key]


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


def _stabilize_video(video, stats, *, abs_offset=0, strength=1.0, match_mean=True,
                     mean_strength=None, tail_stats=None, end_stats=None,
                     ending_stats=None, after_stats=None, same_shot=True,
                     seam_feather=0, end_feather=0, seam_ramp=0, end_ramp=0,
                     local_mean=False, phase1_std_headroom=1.0, photometric=False):
    """Phase-aware per-channel upper-clamped std, seam-feathered or dual-endpoint mean/photometric anchor, and dual-scale HF damping."""
    orig_dtype = video.dtype
    z = video.float()
    t = z.shape[2]
    detail_w = float(strength)
    mean_w = detail_w if mean_strength is None else float(mean_strength)
    if detail_w <= 0.0 and ((not match_mean and not photometric) or mean_w <= 0.0):
        return video
    p0 = [k for k in range(t) if (abs_offset + k) % 5 == 0]
    p1 = [k for k in range(t) if (abs_offset + k) % 5 != 0]
    out = z.clone()
    is_dual = (ending_stats is not None) or (after_stats is not None)

    for phase, idx in ((0, p0), (1, p1)):
        if not idx:
            continue
        ph_stats = stats[phase]
        anc_mean, anc_std, anc_hf3 = ph_stats[0], ph_stats[1], ph_stats[2]
        anc_hf5 = ph_stats[3] if len(ph_stats) > 3 else None
        after_ph = after_stats[phase] if after_stats is not None else None
        if after_ph is not None:
            anc_std_cap = torch.maximum(anc_std, after_ph[1])
            anc_hf3_cap = torch.maximum(anc_hf3, after_ph[2])
            after_hf5 = after_ph[3] if len(after_ph) > 3 else None
            anc_hf5_cap = (torch.maximum(anc_hf5, after_hf5)
                           if (anc_hf5 is not None and after_hf5 is not None) else anc_hf5)
        else:
            anc_std_cap, anc_hf3_cap, anc_hf5_cap = anc_std, anc_hf3, anc_hf5
        cur = z[:, :, idx]
        if local_mean:
            tok_mean = cur.mean(dim=(3, 4), keepdim=True)
            cur_mean = _smooth_temporal_mean(tok_mean) if (phase == 1 and cur.shape[2] >= 2) else tok_mean
        else:
            cur_mean = cur.mean(dim=(2, 3, 4), keepdim=True)
        centered = cur - cur_mean
        cur_std = centered.std(dim=(2, 3, 4), unbiased=False, keepdim=True).clamp_min(1e-5)
        std_cap = anc_std_cap * (float(phase1_std_headroom) if phase == 1 else 1.0)
        target_std = torch.minimum(cur_std, std_cap)
        std_aligned = centered * (target_std / cur_std)

        low3, _ = _split_hf(std_aligned, kernel_size=3)
        flat_mask = _flat_mask_from_smooth(low3)
        detail_aligned = _soft_knee_hf_damp(
            std_aligned, anc_hf3_cap, flat_mask,
            kernel_size=3, overshoot_ratio=HF3_OVERSHOOT_RATIO, knee_headroom=HF3_SOFT_KNEE_HEADROOM)
        if anc_hf5_cap is not None and min(int(std_aligned.shape[3]), int(std_aligned.shape[4])) >= 5:
            detail_aligned = _soft_knee_hf_damp(
                detail_aligned, anc_hf5_cap, flat_mask,
                kernel_size=5, overshoot_ratio=HF5_OVERSHOOT_RATIO, knee_headroom=HF5_SOFT_KNEE_HEADROOM)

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

        w_end = None
        endpoint_gate = 1.0
        start_ph = None
        end_ph = None
        if is_dual:
            u_tok = (idx_t + 1.0) / float(t + 1)
            w_end = 0.5 * (1.0 - torch.cos(math.pi * u_tok))
            start_ph = tail_stats[phase] if tail_stats is not None else ph_stats
            end_ph = ending_stats[phase] if ending_stats is not None else after_ph
            if end_ph is not None:
                endpoint_gate = _dual_endpoint_gate(start_ph, end_ph, anc_std_cap)

        if match_mean and mean_w > 0.0:
            if is_dual and end_ph is not None:
                start_mean = start_ph[0]
                end_mean = end_ph[0]
                target_mean = start_mean + w_end * (end_mean - start_mean)
                mean_ramp = (torch.ones_like(idx_t) if tail_stats is not None else detail_ramp) * endpoint_gate
            elif tail_stats is not None:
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
                eff_end_feather = min(int(end_feather), max(1, t - 1))
                if t <= 1:
                    alpha_end = torch.full_like(idx_t, 0.5)
                else:
                    frac_end = (dist_end / float(eff_end_feather)).clamp(0.0, 1.0)
                    alpha_end = 0.5 * (1.0 - torch.cos(math.pi * frac_end))
                target_mean = end_mean + alpha_end * (anc_mean - end_mean)
                mean_ramp = open_ramp
            else:
                target_mean = anc_mean
                mean_ramp = detail_ramp
            mean_out = cur_mean + (mean_w * mean_ramp) * (target_mean - cur_mean)
        else:
            mean_out = cur_mean

        phase_out = centered_out + mean_out
        if photometric and mean_w > 0.0 and int(z.shape[1]) == 24:
            if is_dual and end_ph is not None:
                s_mid = _phase_rgb_mid(start_ph)
                s_y15 = start_ph[5] if len(start_ph) > 5 else None
                e_mid = _phase_rgb_mid(end_ph)
                e_y15 = end_ph[5] if len(end_ph) > 5 else None
                if s_mid is not None and e_mid is not None and endpoint_gate > 1e-4:
                    eff_alpha = mean_w * endpoint_gate
                    eff_shadow = PHOTO_SHADOW_ALPHA * min(1.0, mean_w) * endpoint_gate
                    w_flat = w_end.flatten()
                    t_mid = s_mid.unsqueeze(0) + w_flat.unsqueeze(-1) * (e_mid - s_mid).unsqueeze(0)
                    t_y15 = (
                        s_y15.flatten()[0] + w_flat * (e_y15.flatten()[0] - s_y15.flatten()[0])
                        if (s_y15 is not None and e_y15 is not None) else None
                    )
                    photo_ramp = torch.ones_like(idx_t) if tail_stats is not None else detail_ramp
                    phase_out = _apply_rgb_photometric_anchor(
                        phase_out, t_mid, t_y15,
                        alpha=eff_alpha, ramp_sub=photo_ramp,
                        shadow_alpha=eff_shadow)
            else:
                root_mid = _phase_rgb_mid(ph_stats)
                root_y15 = ph_stats[5] if len(ph_stats) > 5 else None
                end_mid = end_y15 = None
                if end_stats is not None:
                    end_st_ph = end_stats[phase]
                    end_mid = _phase_rgb_mid(end_st_ph)
                    end_y15 = end_st_ph[5] if len(end_st_ph) > 5 else None
                if tail_stats is not None:
                    tail_ph = tail_stats[phase]
                    tail_mid = _phase_rgb_mid(tail_ph)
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
                elif end_mid is not None and root_mid is not None and end_feather > 0:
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
                    photo_ramp = open_ramp
                else:
                    t_mid = root_mid
                    t_y15 = root_y15
                    photo_ramp = detail_ramp
                phase_out = _apply_rgb_photometric_anchor(
                    phase_out, t_mid, t_y15, alpha=mean_w, ramp_sub=photo_ramp,
                    shadow_alpha=PHOTO_SHADOW_ALPHA * min(1.0, mean_w))

        out[:, :, idx] = phase_out

    return out.to(dtype=orig_dtype)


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
    """An opaque execution witness: never a cacheable or persisted prepared setting."""
    def __init__(self):
        self.lock = threading.Lock()
        self.complete = False
        self.accepted = set()
        self.descriptor = None
        self.schedule = None
        self.calls = 0
        self.post_cfg_calls = 0
        self.balanced = 0
        self.balanced_blocks = set()
        self.feature_guard_calls = 0
        self.tail_noise_calls = 0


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
                          tail_noise_aug, seed, noise_cache):
    """Apply tapered Flow-Matching noise augmentation to carried prefix tokens with honest denoise_mask timestep."""
    if tail_noise_aug <= 0.0 or prefix_steps <= 0 or denoise_mask is None or sigma_v <= 1e-5:
        return video_x, denoise_mask, False
    span = min(int(prefix_steps), int(video_x.shape[2]), int(clean_prefix.shape[2]))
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


def _damp_context_tokens_hf(h, layout, prefix_steps, strength):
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
    span = min(int(prefix_steps), latent_t)
    if span <= 0:
        return h, False
    s0 = va
    s1 = va + span * frame_tokens
    if s1 > h.shape[0]:
        return h, False

    with torch.no_grad():
        d_dim = int(h.shape[1])
        ctx = h[s0:s1].float().reshape(span, hp, wp, d_dim).permute(0, 3, 1, 2).contiguous()
        smooth = F.avg_pool2d(F.pad(ctx, (1, 1, 1, 1), mode='replicate'), kernel_size=3, stride=1)
        fine = ctx - smooth
        if span == 1:
            taper = torch.tensor([0.5], device=h.device, dtype=torch.float32)
        else:
            u = torch.linspace(0.0, 1.0, steps=span, device=h.device, dtype=torch.float32)
            taper = 1.0 - FEATURE_GUARD_SEAM_TAPER * u
        hf_retain = (1.0 - (FEATURE_GUARD_RATE * float(strength)) * taper).clamp(FEATURE_GUARD_MIN_RETAIN, 1.0)
        hf_retain = hf_retain.view(span, 1, 1, 1)
        delta = fine * (hf_retain - 1.0)
        updated = (ctx + delta - delta.mean(dim=(2, 3), keepdim=True)).permute(0, 2, 3, 1).reshape(span * frame_tokens, d_dim)
        if h.requires_grad:
            out = h.clone()
            out[s0:s1] = updated.to(h.dtype)
            return out, True
        h[s0:s1].copy_(updated.to(h.dtype))
        return h, True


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
        if (self.receipt.schedule is not None and self.strength > 0.0
                and topts.get('context_window') is None):
            h_in = args.get('img')
            layout = args.get('layout')
            if layout is not None and torch.is_tensor(h_in):
                h_out, applied = _damp_context_tokens_hf(h_in, layout, self.prefix_steps, self.strength)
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


def _restored(value, shapes, segment, originals, core, *, internal=False):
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
    if segment.carried_audio is not None:
        start = segment.carried_audio_start
        audio[..., start:start + segment.carried_audio.shape[-1]] = converted(segment.carried_audio, audio, sound=True)
    if segment.ending_audio is not None:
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
                *, anchor_video=None, anchor_offset=0, after_anchor_video=None, after_anchor_offset=0,
                strength=DEFAULT_STRENGTH, mode='full',
                feature_guard=DEFAULT_FEATURE_GUARD, feature_guard_blocks=FEATURE_GUARD_BLOCKS,
                tail_noise_aug=DEFAULT_TAIL_NOISE_AUG):
    import comfy.model_base
    import comfy.patcher_extension as pe
    import comfy.utils
    import comfy.sampler_helpers
    from .disk_cache import content_digest
    core = model.model
    if (not isinstance(core, comfy.model_base.MiniMaxH3) or isinstance(core, comfy.model_base.MiniMaxH3Image)
            or not hasattr(core, '_denoise_mask_values')):
        raise ValueError(f'{WHO}: a current native MiniMax H3 AV model with partial masks is required.')
    if model.model_options.get('context_handler') is not None:
        raise ValueError(f'{WHO}: Context Windows are not supported; use a non-windowed continuing clip.')
    if model.model_options.get('h3c_protection'):
        raise ValueError(f'{WHO}: this model is already protected; connect only one protection node.')
    if mode not in MODES:
        raise ValueError(f'{WHO}: unsupported protection mode {mode!r}; expected one of {MODES}.')
    strength = float(strength)
    if not math.isfinite(strength) or not 0.0 <= strength <= 1.0:
        raise ValueError(f'{WHO}: strength must be between 0.0 and 1.0.')
    feature_guard = float(feature_guard)
    if not math.isfinite(feature_guard) or not 0.0 <= feature_guard <= 1.0:
        raise ValueError(f'{WHO}: feature_guard must be between 0.0 and 1.0.')
    tail_noise_aug = float(tail_noise_aug)
    if not math.isfinite(tail_noise_aug) or not 0.0 <= tail_noise_aug <= MAX_TAIL_NOISE_AUG:
        raise ValueError(f'{WHO}: tail_noise_aug must be between 0.0 and {MAX_TAIL_NOISE_AUG:g}.')
    match_mean = (mode == 'full')
    photometric = (mode == 'photometric')

    m = model.clone()
    m.model_options['h3c_protection'] = True
    receipt = ProtectionReceipt()
    previous = m.model_options.get('model_function_wrapper')

    masks = prepared.get('noise_mask')
    if masks is not None:
        video_mask = masks.tensors[0]
        held = ([s for s in range(1, originals.shape[2]) if float(video_mask[0, 0, s].max()) < .5]
                if originals is not None else [])
    else:
        held = []

    balancing = balance != 1 and bool(blocks) and bool(held)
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

    expected_samples, expected_shapes = comfy.utils.pack_latents(prepared['samples'].tensors)
    expected_input = _sample_digest(expected_samples, expected_shapes)
    if masks is not None:
        expected_mask = content_digest(comfy.utils.pack_latents([
            comfy.sampler_helpers.prepare_mask(mask, shape, torch.device('cpu'))
            for mask, shape in zip(masks.tensors, expected_shapes)])[0].float())
    else:
        expected_mask = None

    anc_tensor = anchor_video if anchor_video is not None else capstone
    anc_stats = None
    if anc_tensor is not None:
        anc_in = core.latent_format.process_in(anc_tensor.float())
        anc_stats = compute_phase_stats(anc_in, abs_offset=anchor_offset)
    after_anc_stats = None
    if after_anchor_video is not None:
        after_in = core.latent_format.process_in(after_anchor_video.float())
        after_anc_stats = compute_phase_stats(after_in, abs_offset=after_anchor_offset)
    tail_stats = None
    if originals is not None:
        orig_in = core.latent_format.process_in(originals[:1].float())
        tail_stats = compute_carried_tail_stats(orig_in)
    is_dual_endpoint = bool((segment.protection_source or {}).get('dual_endpoint'))
    end_stats = None
    ending_stats = None
    if segment.ending_video is not None and segment.ending_video.shape[2] > 0:
        end_in = core.latent_format.process_in(segment.ending_video[:1].float())
        end_offset = max(0, int(prepared['samples'].tensors[0].shape[2]) - int(segment.ending_video.shape[2]))
        computed_end = compute_ending_head_stats(end_in, abs_offset=end_offset)
        if is_dual_endpoint:
            ending_stats = computed_end
        else:
            end_stats = computed_end
    same_shot = bool((segment.protection_source or {}).get('same_shot', True))
    dev_stats_cache = {}
    dev_after_cache = {}
    dev_tail_cache = {}
    dev_end_cache = {}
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
        missing = blocks - receipt.balanced_blocks if balancing else set()
        if missing:
            raise ValueError(f'{WHO}: attention balance never ran on selected blocks {sorted(missing)}; '
                             'another attention patch may be bypassing native attention.')
        return result

    def _stabilize_packed(packed, sigma, shapes):
        if anc_stats is None or strength <= 0 or receipt.schedule is None:
            return packed
        sched = receipt.schedule
        n_steps = max(1, len(sched) - 1)
        step_idx = min(range(n_steps), key=lambda k: abs(sched[k] - sigma))
        u = step_idx / max(1, n_steps - 1) if n_steps > 1 else 0.0
        mean_w, detail_w = _schedule_weights(strength, u)
        if detail_w <= 0 and ((not match_mean and not photometric) or mean_w <= 0):
            return packed
        if shapes is None or len(shapes) != 2:
            raise ValueError(f'{WHO}: missing native packed AV shapes for stabilization.')
        is_nested = getattr(packed, 'is_nested', False)
        video_x0, audio_x0 = _streams(packed, shapes)
        ctx_tok = originals.shape[2] if originals is not None else 0
        end_tok = segment.ending_video.shape[2] if segment.ending_video is not None else 0
        gen_end = video_x0.shape[2] - end_tok
        if ctx_tok < gen_end:
            dev_st = _stats_on_device(anc_stats, video_x0.device, dev_stats_cache)
            dev_after = (_stats_on_device(after_anc_stats, video_x0.device, dev_after_cache)
                         if after_anc_stats is not None else None)
            dev_tail = _stats_on_device(tail_stats, video_x0.device, dev_tail_cache) if tail_stats is not None else None
            dev_end = _stats_on_device(end_stats, video_x0.device, dev_end_cache) if end_stats is not None else None
            dev_ending = (_stats_on_device(ending_stats, video_x0.device, dev_end_cache)
                          if ending_stats is not None else None)
            gen = _stabilize_video(
                video_x0[:, :, ctx_tok:gen_end], dev_st, abs_offset=ctx_tok,
                strength=detail_w, mean_strength=mean_w, match_mean=match_mean,
                tail_stats=dev_tail, end_stats=dev_end,
                ending_stats=dev_ending, after_stats=dev_after,
                same_shot=same_shot,
                seam_feather=SEAM_FEATHER_TOKENS if ctx_tok > 0 else 0,
                end_feather=SEAM_FEATHER_TOKENS if end_tok > 0 else 0,
                seam_ramp=SEAM_RAMP_TOKENS if ctx_tok > 0 else 0,
                end_ramp=SEAM_RAMP_TOKENS if end_tok > 0 else 0,
                local_mean=True, phase1_std_headroom=PHASE1_STD_HEADROOM,
                photometric=photometric,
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
        if receipt.schedule is None:
            return args['denoised']
        sigma_val = args.get('sigma')
        if sigma_val is None:
            return args['denoised']
        sigma = float(sigma_val.detach().float().flatten()[0])
        shapes = active_shapes[0] or getattr(args.get('model'), 'latent_shapes', None)
        receipt.post_cfg_calls += 1
        return _stabilize_packed(args['denoised'], sigma, shapes)

    def evaluate(apply_model, args):
        c = args['c']
        c_options = c.get('transformer_options') or {}
        if c_options.get('context_window') is not None:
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

        if anc_stats is not None and strength > 0 and 'minimax_payload' in conditions:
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
                    cache_key = tuple((idx, id(cond_lats[idx]), tuple(cond_lats[idx].shape)) for idx in video_indices)
                    if cache_key not in ref_cache:
                        new_cond_lats = list(cond_lats)
                        eff_ref_w = min(1.0, strength * REF_STRENGTH_MULTIPLIER)
                        short_mean_w = min(SHORT_REF_MEAN_CAP, strength * 0.35)
                        for idx in video_indices:
                            ref_t = new_cond_lats[idx]
                            if isinstance(ref_t, torch.Tensor) and ref_t.ndim == 5 and ref_t.shape[1] == 24:
                                dev_st = _stats_on_device(anc_stats, ref_t.device, dev_stats_cache)
                                ref_mean_w = short_mean_w if ref_t.shape[2] <= SHORT_REF_TOKENS else eff_ref_w
                                ref_in = core.latent_format.process_in(ref_t.float())
                                ref_stab = _stabilize_video(
                                    ref_in, dev_st, abs_offset=0,
                                    strength=eff_ref_w, mean_strength=ref_mean_w, match_mean=match_mean,
                                    phase1_std_headroom=PHASE1_STD_HEADROOM,
                                    photometric=photometric,
                                )
                                new_cond_lats[idx] = core.latent_format.process_out(ref_stab).to(dtype=ref_t.dtype)
                        ref_cache[cache_key] = new_cond_lats
                    new_payload = dict(payload)
                    new_payload['cond_video_latents'] = ref_cache[cache_key]
                    conditions['minimax_payload'] = new_payload

        packed = call_model(apply_model, dict(args, c=conditions))

        if not use_post_cfg:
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
        receipt.schedule = None
        ref_cache.clear()
        noise_cache.clear()
        dev_stats_cache.clear()
        dev_after_cache.clear()
        dev_tail_cache.clear()
        dev_end_cache.clear()
        last_restored = None
        try:
            if getattr(executor.class_obj, 'model_options', {}).get('context_handler') is not None:
                raise ValueError(f'{WHO}: Context Windows are not supported.')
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
                restored = _restored(x0, latent_shapes, segment, originals, core, internal=True)
                last_restored = restored
                if callback:
                    callback(step, restored, x, total)

            result = executor(noise, latent_image, sampler, sigmas, denoise_mask, restored_callback,
                              disable_pbar, seed, latent_shapes=latent_shapes)
            result = _restored(result, latent_shapes, segment, originals, core)
            if not receipt.calls:
                raise ValueError(f'{WHO}: the protected model was not evaluated by the sampler.')
            if balancing and not receipt.balanced:
                raise ValueError(f'{WHO}: attention balance never ran; another attention patch replaces native H3 '
                                 'attention on these blocks. Set attention_balance to 1 or remove that patch.')
            receipt.accepted = {_sample_digest(result, latent_shapes)}
            if last_restored is not None:
                receipt.accepted.add(_sample_digest(core.process_latent_out(last_restored.cpu()), latent_shapes))
            receipt.descriptor = dict(descriptor, strength=strength, protection_mode=mode,
                                      anchor_offset=int(anchor_offset),
                                      sampling_steps=len(schedule) - 1,
                                      attention_balance=float(balance) if balancing else None,
                                      attention_blocks=sorted(blocks) if balancing else None,
                                      feature_guard=float(feature_guard) if receipt.feature_guard_calls > 0 else 0.0,
                                      feature_guard_blocks=list(active_fg_blocks) if receipt.feature_guard_calls > 0 else None,
                                      tail_noise_aug=float(tail_noise_aug) if receipt.tail_noise_calls > 0 else 0.0)
            receipt.complete = True
            return result
        finally:
            active_shapes[0] = None
            active_seed[0] = None
            receipt.schedule = None
            last_restored = None
            ref_cache.clear()
            noise_cache.clear()
            dev_stats_cache.clear()
            dev_after_cache.clear()
            dev_tail_cache.clear()
            dev_end_cache.clear()
            receipt.lock.release()

    if clean_prefix_cpu is not None:
        prefix_steps = int(originals.shape[2])

        def diffusion_wrapper(executor, x, timestep, context, transformer_options={},
                              minimax_payload=None, denoise_mask=None, audio_denoise_mask=None, **kwargs):
            eff_x = x
            eff_mask = denoise_mask
            if (receipt.schedule is not None and denoise_mask is not None
                    and isinstance(x, (list, tuple)) and len(x) >= 2):
                sigma_v = float(timestep.detach().float().flatten()[0].item()) / 1000.0
                v_mod, m_mod, applied = _apply_tail_noise_aug(
                    x[0], denoise_mask, clean_prefix_cpu, prefix_steps, sigma_v,
                    tail_noise_aug, active_seed[0], noise_cache)
                if applied:
                    receipt.tail_noise_calls += 1
                    eff_x = [v_mod, *x[1:]]
                    eff_mask = m_mod
            return executor(eff_x, timestep, context, transformer_options,
                            minimax_payload=minimax_payload, denoise_mask=eff_mask,
                            audio_denoise_mask=audio_denoise_mask, **kwargs)

        pe.add_wrapper_with_key(pe.WrappersMP.DIFFUSION_MODEL, METHOD, diffusion_wrapper,
                                m.model_options, is_model_options=True)

    m.set_model_unet_function_wrapper(evaluate)
    if use_post_cfg:
        m.set_model_sampler_post_cfg_function(post_cfg, disable_cfg1_optimization=False)
    # Run restoration outside existing wrappers, so Save sees the final restored result.
    pe.add_wrapper_with_key(pe.WrappersMP.OUTER_SAMPLE, METHOD, sample, m.model_options, is_model_options=True)
    return m, receipt


def validate_save(segment, latent):
    receipt = segment.protection_receipt
    if receipt is None and RECEIPT_KEY not in latent:
        return None
    if not isinstance(receipt, ProtectionReceipt) or latent.get(RECEIPT_KEY) is not receipt:
        raise ValueError(f'{WHO}: connect this node\'s returned segment and sampler output to Save Segment.')
    from .disk_cache import content_digest
    if not receipt.complete or content_digest(latent['samples']) not in receipt.accepted:
        raise ValueError(f'{WHO}: this output has no matching completed sampling receipt; sample again.')
    return copy.deepcopy(receipt.descriptor)


from comfy_api.latest import io
from .nodes import CATEGORY, SegmentType


class H3C_ContinuityProtection(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(node_id='H3C_ContinuityProtection', display_name=WHO, category=CATEGORY,
                         description='Sampler-level protection against darkening, color burn, saturation creep and '
                                     'edge halos across continuations and visual-memory cuts. Connect model to the '
                                     'guider, latent to the sampler and the returned segment to Save Segment. Turn off '
                                     'old Context noise. Protected sampling bypasses disk cache. No Context Windows.',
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
                                                        "'contrast_only' caps contrast/HF overshoot without pulling exposure."),
                                 io.Float.Input('attention_balance', default=1.0, min=0.0, max=1000.0, step=0.1,
                                                optional=True,
                                                tooltip='Experimental (native attention only). 1 = unchanged.'),
                                 io.String.Input('attention_blocks', default=LIGHTING_BLOCKS, optional=True,
                                                 tooltip='Transformer blocks (0-49) attention_balance applies to.'),
                                 io.Float.Input('feature_guard', default=DEFAULT_FEATURE_GUARD, min=0.0, max=1.0,
                                                step=0.05, optional=True,
                                                tooltip='Veda-compatible DiT mid-late double_block spatial HF damping on '
                                                        'carried prefix hidden tokens only (default 0.55; 0 = off).'),
                                 io.Float.Input('tail_noise_aug', default=DEFAULT_TAIL_NOISE_AUG, min=0.0,
                                                max=MAX_TAIL_NOISE_AUG, step=0.01, optional=True,
                                                tooltip='Opt-in zero-VAE in-loop tapered Flow-Matching noise augmentation '
                                                        'on carried prefix tokens (0 = off; try 0.04-0.10 on long chains).')],
                         outputs=[io.Model.Output(display_name='model'), io.Latent.Output(display_name='latent'),
                                  SegmentType.Output(display_name='segment'), io.String.Output(display_name='info')])

    @classmethod
    def execute(cls, model, latent, segment, enabled=True, strength=DEFAULT_STRENGTH, mode='full',
                attention_balance=1.0, attention_blocks=LIGHTING_BLOCKS,
                feature_guard=DEFAULT_FEATURE_GUARD, tail_noise_aug=DEFAULT_TAIL_NOISE_AUG):
        reason = 'Disabled.' if not enabled else passthrough_reason(segment)
        if reason:
            return io.NodeOutput(model, latent, segment, f'{WHO}: passed through. {reason}')
        blocks = parse_blocks(attention_blocks)
        owned = replace(segment, timeline=copy.deepcopy(segment.timeline),
                        protection_source=copy.deepcopy(segment.protection_source))
        front, capstone, descriptor = load_anchors(owned)
        owned_info = owned.protection_source or {}
        if 'source' in owned_info:
            anchor_video, anchor_offset = load_anchor_clip(owned, descriptor)
        else:
            anchor_video, anchor_offset = front, 0
        after_anchor_video, after_anchor_offset = None, 0
        if ('after_source' in owned_info and 'source' in owned_info
                and _identity(owned_info['after_source']) != _identity(owned_info['source'])):
            after_anchor_video, after_anchor_offset = load_after_anchor_clip(owned, descriptor)
        prepared, originals = prepare_latent(latent, owned, front)
        model, owned.protection_receipt = patch_model(
            model, prepared, owned, originals, capstone, descriptor,
            attention_balance, blocks,
            anchor_video=anchor_video, anchor_offset=anchor_offset,
            after_anchor_video=after_anchor_video, after_anchor_offset=after_anchor_offset,
            strength=strength, mode=mode,
            feature_guard=feature_guard, tail_noise_aug=tail_noise_aug)
        prepared[RECEIPT_KEY] = owned.protection_receipt
        if descriptor.get('dual_endpoint'):
            mode_note = 'dual-endpoint'
        elif descriptor.get('mode') == 'cut_memory':
            mode_note = 'cut memory'
        else:
            mode_note = 'continuation'
        source_label = descriptor.get('source_index')
        if source_label is None:
            source_label = descriptor.get('source_box') or 'anchor'
        message = (f'{WHO}: prepared ({mode_note}, anchor box {source_label}, '
                   f'mode {mode}, strength {float(strength):.2f}); sampler-level stabilization active. '
                   f'Disk sampling cache bypassed.')
        t_opts = model.model_options.get('transformer_options', {})
        if hasattr(t_opts.get('optimized_attention_override'), 'h3c_balance'):
            message += f' Attention balance {attention_balance:g} on {len(blocks)} blocks.'
        dit_patches = (t_opts.get('patches_replace') or {}).get('dit') or {}
        fg_count = sum(1 for p in dit_patches.values() if getattr(p, '_h3c_feature_guard', False))
        if fg_count > 0:
            message += f' Feature guard {float(feature_guard):.2f} on {fg_count} blocks.'
        if (t_opts.get('wrappers') or {}).get('diffusion_model', {}).get(METHOD):
            message += f' Tail noise aug {float(tail_noise_aug):.2f}.'
        return io.NodeOutput(model, prepared, owned, message)
