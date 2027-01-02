"""Deterministic CPU cut transitions and J/L audio split edits (`cut-transitions-1`).

Pure Python at import time (no torch/av imports). Frame blending uses NumPy lazily so timeline
parsing and validation remain lightweight and zero-dependency.
"""

from __future__ import annotations

import math

FEATURE = "cut-transitions-1"
TYPES = ("none", "cross_dissolve", "dip_to_black", "dip_to_white", "wipe")
WIPE_DIRECTIONS = ("left", "right", "up", "down")
MIN_FRAMES = 0
MAX_FRAMES = 72
MIN_AUDIO_OFFSET = -72
MAX_AUDIO_OFFSET = 72
MIN_AUDIO_CROSSFADE = 0
MAX_AUDIO_CROSSFADE = 72
MAX_AUDIO_RANGE_PAD = MAX_AUDIO_OFFSET + MAX_AUDIO_CROSSFADE
MAX_VISUAL_RANGE_PAD = MAX_FRAMES + 1


def visual_range_pad(transitions) -> int:
    """Return bounded frame padding around an In/Out range for active visual cut transitions.

    Returns 0 when no active visual cut transition is present; otherwise returns at most
    `MAX_FRAMES + 1` frames (adding 1 frame of headroom so `transition_span` matches the
    full timeline even on short clips and cut-crossing boundaries).
    """
    if not transitions:
        return 0
    max_pad = 0
    for tr in transitions:
        if not is_visual_active(tr):
            continue
        pad = int(tr.get("frames") or 0)
        if pad > max_pad:
            max_pad = pad
    if max_pad <= 0:
        return 0
    return min(MAX_VISUAL_RANGE_PAD, max_pad + 1)


def padded_visual_range(
    in_frame: int,
    out_frame: int,
    total_frames: int,
    *,
    pad: int | None = None,
) -> tuple[int, int]:
    """Compute `[pad_in, pad_out)` around `[in_frame, out_frame)`, bounded by `MAX_VISUAL_RANGE_PAD` and `[0, total_frames]`."""
    eff_pad = MAX_VISUAL_RANGE_PAD if pad is None else max(0, min(int(pad), MAX_VISUAL_RANGE_PAD))
    total = max(0, int(total_frames))
    pad_in = min(total, max(0, int(in_frame) - eff_pad))
    pad_out = min(total, int(out_frame) + eff_pad)
    return pad_in, max(pad_in, pad_out)


def audio_range_pad(transitions) -> int:
    """Return bounded frame padding around an In/Out range for active J/L offsets and audio crossfades.

    Returns 0 when no active audio cut transition is present; otherwise returns at most
    `MAX_AUDIO_OFFSET + MAX_AUDIO_CROSSFADE` frames (adding 1 frame of headroom when needed so
    `resolve_audio_cut`'s `vis - 1` clamp matches the full timeline).
    """
    if not transitions:
        return 0
    max_pad = 0
    for tr in transitions:
        if not is_audio_active(tr):
            continue
        pad = abs(int(tr.get("audio_offset") or 0)) + int(tr.get("audio_crossfade") or 0)
        if pad > max_pad:
            max_pad = pad
    if max_pad <= 0:
        return 0
    return min(MAX_AUDIO_RANGE_PAD, max_pad + 1)


def padded_audio_range(
    in_frame: int,
    out_frame: int,
    total_frames: int,
    *,
    pad: int | None = None,
) -> tuple[int, int]:
    """Compute `[pad_in, pad_out)` around `[in_frame, out_frame)`, bounded by `MAX_AUDIO_RANGE_PAD` and `[0, total_frames]`."""
    eff_pad = MAX_AUDIO_RANGE_PAD if pad is None else max(0, min(int(pad), MAX_AUDIO_RANGE_PAD))
    total = max(0, int(total_frames))
    pad_in = min(total, max(0, int(in_frame) - eff_pad))
    pad_out = min(total, int(out_frame) + eff_pad)
    return pad_in, max(pad_in, pad_out)


def is_visual_active(transition: dict | None) -> bool:
    """True when `transition` is not bypassed and has an active visual transition (`type != 'none'` and `frames > 0`)."""
    if not isinstance(transition, dict) or transition.get("bypass") is True:
        return False
    return transition.get("type", "none") != "none" and int(transition.get("frames") or 0) > 0


def is_audio_active(transition: dict | None) -> bool:
    """True when `transition` is not bypassed and has an active J/L offset or custom audio crossfade."""
    if not isinstance(transition, dict) or transition.get("bypass") is True:
        return False
    return int(transition.get("audio_offset") or 0) != 0 or int(transition.get("audio_crossfade") or 0) > 0


def is_active(transition: dict | None) -> bool:
    return is_visual_active(transition) or is_audio_active(transition)


def normalize_entry(item: dict) -> dict:
    """Return a canonical normalized dict for a validated cut transition entry."""
    tr_type = item.get("type", "none")
    frames = 0 if tr_type == "none" else int(item.get("frames") or 0)
    entry = {
        "before": item["before"],
        "type": tr_type,
        "frames": frames,
        "audio_offset": int(item.get("audio_offset") or 0),
        "audio_crossfade": int(item.get("audio_crossfade") or 0),
    }
    if tr_type == "wipe":
        entry["direction"] = item.get("direction", "left")
    if item.get("bypass") is True:
        entry["bypass"] = True
    return entry


def fingerprint_payload(transitions) -> list[dict]:
    """Canonical sorted list of active cut transitions for cache fingerprinting."""
    if not transitions:
        return []
    active = [normalize_entry(tr) for tr in transitions if is_active(tr)]
    active.sort(key=lambda tr: tr["before"])
    return active


def by_before(transitions) -> dict[str, dict]:
    """Map `before` box ID -> transition dict."""
    if not transitions:
        return {}
    return {tr["before"]: tr for tr in transitions if isinstance(tr, dict) and tr.get("before")}


def parse_cut_transitions(raw, parsed, requires, *, error_fn, previous_index_fn, is_fresh_fn) -> list[dict]:
    """Validate and normalize `timeline["cut_transitions"]` against `parsed` boxes and bridges."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise error_fn("cut_transitions must be a list")
    if not raw:
        return []
    if FEATURE not in requires:
        raise error_fn(f"cut_transitions requires {FEATURE}")

    positions = {box.id: index for index, box in enumerate(parsed.boxes)}
    active_bridges = {
        bridge["before"]
        for bridge in getattr(parsed, "all_bridges", ()) or ()
        if isinstance(bridge, dict) and bridge.get("bypass") is not True
    }

    result = []
    taken = {}
    for index, item in enumerate(raw):
        n = index + 1
        if not isinstance(item, dict):
            raise error_fn(f"cut transition {n} must be an object")
        before = item.get("before")
        if not isinstance(before, str) or not before:
            raise error_fn(f"cut transition {n} needs the id of the box it leads into, as before")
        if before not in positions:
            raise error_fn(f"cut transition {n} leads into box {before!r}, which this Timeline doesn't have")
        position = positions[before]
        previous = previous_index_fn(parsed, position)
        if previous is None:
            raise error_fn(f"cut transition {n} leads into box 1, which has no box before it")
        if not is_fresh_fn(parsed, position):
            raise error_fn(
                f"cut transition {n} leads into box {position + 1}, which continues box {position}: "
                "a cut transition needs a box that starts with Cut or New scene"
            )
        if before in taken:
            raise error_fn(f"cut transitions {taken[before] + 1} and {n} both lead into box {position + 1}")

        tr_type = item.get("type", "none")
        if tr_type not in TYPES:
            raise error_fn(
                f"cut transition {n} type must be one of {', '.join(TYPES)}"
            )

        frames = item.get("frames", 0)
        if type(frames) is not int or not MIN_FRAMES <= frames <= MAX_FRAMES:
            raise error_fn(
                f"cut transition {n} frames must be a whole number from {MIN_FRAMES} to {MAX_FRAMES}"
            )
        if tr_type == "none" and frames != 0:
            raise error_fn(f"cut transition {n} has type 'none' so frames must be 0")

        direction = item.get("direction", "left")
        if "direction" in item and item["direction"] is not None:
            if direction not in WIPE_DIRECTIONS:
                raise error_fn(
                    f"cut transition {n} direction must be one of {', '.join(WIPE_DIRECTIONS)}"
                )
        else:
            direction = "left"

        audio_offset = item.get("audio_offset", 0)
        if type(audio_offset) is not int or not MIN_AUDIO_OFFSET <= audio_offset <= MAX_AUDIO_OFFSET:
            raise error_fn(
                f"cut transition {n} audio_offset must be a whole number from {MIN_AUDIO_OFFSET} to {MAX_AUDIO_OFFSET}"
            )

        audio_crossfade = item.get("audio_crossfade", 0)
        if type(audio_crossfade) is not int or not MIN_AUDIO_CROSSFADE <= audio_crossfade <= MAX_AUDIO_CROSSFADE:
            raise error_fn(
                f"cut transition {n} audio_crossfade must be a whole number from {MIN_AUDIO_CROSSFADE} to {MAX_AUDIO_CROSSFADE}"
            )

        bypass = item.get("bypass", False)
        if type(bypass) is not bool:
            raise error_fn(f"cut transition {n} bypass must be true or false")

        entry = {
            "before": before,
            "type": tr_type,
            "frames": frames,
            "audio_offset": audio_offset,
            "audio_crossfade": audio_crossfade,
        }
        if tr_type == "wipe":
            entry["direction"] = direction
        if "bypass" in item or bypass:
            entry["bypass"] = bypass

        # Bridge conflict rule: cannot run both an active AI bridge and an active visual transition on the same cut.
        if is_visual_active(entry) and before in active_bridges:
            raise error_fn(
                f"cut transition {n} into box {position + 1} conflicts with an active AI bridge on the same cut: "
                "bypass or remove the AI bridge, or bypass the visual transition"
            )

        taken[before] = index
        result.append(entry)

    return result


def transition_span(frames: int, len_a: int, len_b: int) -> tuple[int, int]:
    """Split a zero-time `frames`-long transition into `(left_on_a, right_on_b)` clamped to available clip frames."""
    n = max(0, int(frames or 0))
    la = max(0, int(len_a or 0))
    lb = max(0, int(len_b or 0))
    if n <= 0 or la <= 0 or lb <= 0:
        return 0, 0
    want_left = n // 2
    want_right = n - want_left
    left = min(want_left, la)
    right = min(want_right, lb)
    # If one side was shorter than half, borrow remaining frames from the other side if possible.
    rem = n - (left + right)
    if rem > 0 and left < la:
        add = min(rem, la - left)
        left += add
        rem -= add
    if rem > 0 and right < lb:
        add = min(rem, lb - right)
        right += add
    return left, right


_HLG_A, _HLG_B, _HLG_C = 0.17883277, 0.28466892, 0.55991073
_PQ_M1, _PQ_M2, _PQ_C1, _PQ_C2, _PQ_C3 = 0.1593017578125, 78.84375, 0.8359375, 18.8515625, 18.6875
SDR_WHITE_PQ = 203.0
SDR_WHITE_HLG = (math.exp((0.75 - _HLG_C) / _HLG_A) + _HLG_B) / 12.0


def _to_linear(v, space: str, np):
    v = np.clip(v, 0.0, 1.0)
    if space == "HDR":
        return np.where(v <= 0.5, (v * v) / 3.0, (np.exp((v - _HLG_C) / _HLG_A) + _HLG_B) / 12.0)
    if space == "HDR PQ":
        p = np.power(v, 1.0 / _PQ_M2)
        num = np.maximum(p - _PQ_C1, 0.0)
        den = np.maximum(_PQ_C2 - _PQ_C3 * p, 1e-12)
        return 10000.0 * np.power(num / den, 1.0 / _PQ_M1)
    return np.where(v <= 0.04045, v / 12.92, np.power((v + 0.055) / 1.055, 2.4))


def _from_linear(lin, space: str, np):
    if space == "HDR":
        e = np.maximum(lin, 0.0)
        out = np.where(
            e <= 1.0 / 12.0,
            np.sqrt(3.0 * e),
            _HLG_A * np.log(np.maximum(12.0 * e - _HLG_B, 1e-12)) + _HLG_C,
        )
        return np.clip(out, 0.0, 1.0).astype(np.float32, copy=False)
    if space == "HDR PQ":
        y = np.power(np.clip(lin / 10000.0, 0.0, 1.0), _PQ_M1)
        out = np.power((_PQ_C1 + _PQ_C2 * y) / (1.0 + _PQ_C3 * y), _PQ_M2)
        return np.clip(out, 0.0, 1.0).astype(np.float32, copy=False)
    lin = np.clip(lin, 0.0, 1.0)
    out = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.power(lin, 1.0 / 2.4) - 0.055)
    return np.clip(out, 0.0, 1.0).astype(np.float32, copy=False)


def _white_linear(space: str) -> float:
    if space == "HDR PQ":
        return SDR_WHITE_PQ
    if space == "HDR":
        return SDR_WHITE_HLG
    return 1.0


def blend_frame(frame_a, frame_b, tr_type: str, progress: float, direction: str = "left", space: str = "sRGB"):
    """Blend float32 RGB `[H, W, 3]` frames in `[0, 1]` in linear light for a deterministic cut transition.

    `progress` is in `[0.0, 1.0]` where `0.0` is fully `frame_a` and `1.0` is fully `frame_b`.
    `space` is one of `"sRGB"`, `"HDR"` (HLG), or `"HDR PQ"`.
    """
    import numpy as np

    t = max(0.0, min(1.0, float(progress)))
    a = np.asarray(frame_a, dtype=np.float32)
    b = np.asarray(frame_b, dtype=np.float32)
    if tr_type not in ("cross_dissolve", "dip_to_black", "dip_to_white", "wipe"):
        return np.clip(a if t < 0.5 else b, 0.0, 1.0)

    a_lin = _to_linear(a, space, np)
    b_lin = _to_linear(b, space, np)
    if tr_type == "cross_dissolve":
        out_lin = (1.0 - t) * a_lin + t * b_lin
    elif tr_type == "dip_to_black":
        if t < 0.5:
            out_lin = (1.0 - 2.0 * t) * a_lin
        else:
            out_lin = (2.0 * t - 1.0) * b_lin
    elif tr_type == "dip_to_white":
        white = _white_linear(space)
        if t < 0.5:
            u = 2.0 * t
            out_lin = (1.0 - u) * a_lin + u * white
        else:
            u = 2.0 * (t - 0.5)
            out_lin = (1.0 - u) * white + u * b_lin
    else:  # wipe
        h, w = a.shape[0], a.shape[1]
        feather = 2.0
        if direction == "right":
            pos = t * w
            xs = np.arange(w, dtype=np.float32) + 0.5
            mask = np.clip((pos - xs) / feather + 0.5, 0.0, 1.0)[None, :, None]
        elif direction == "left":
            pos = (1.0 - t) * w
            xs = np.arange(w, dtype=np.float32) + 0.5
            mask = np.clip((xs - pos) / feather + 0.5, 0.0, 1.0)[None, :, None]
        elif direction == "down":
            pos = t * h
            ys = np.arange(h, dtype=np.float32) + 0.5
            mask = np.clip((pos - ys) / feather + 0.5, 0.0, 1.0)[:, None, None]
        elif direction == "up":
            pos = (1.0 - t) * h
            ys = np.arange(h, dtype=np.float32) + 0.5
            mask = np.clip((ys - pos) / feather + 0.5, 0.0, 1.0)[:, None, None]
        else:
            pos = (1.0 - t) * w
            xs = np.arange(w, dtype=np.float32) + 0.5
            mask = np.clip((xs - pos) / feather + 0.5, 0.0, 1.0)[None, :, None]
        out_lin = (1.0 - mask) * a_lin + mask * b_lin
    return _from_linear(out_lin, space, np)


def resolve_audio_cut(
    offset_frames: int,
    crossfade_frames: int,
    prev_visible_samples: int,
    curr_visible_samples: int,
    prev_tail_handle_samples: int,
    curr_head_handle_samples: int,
    sample_rate: int,
    fps: float = 24.0,
) -> dict:
    """Compute clamped audio split-edit sample shift and raised-cosine crossfade width.

    - Negative `offset_frames` (J-cut): incoming clip audio starts early by `|shift|` samples,
      bounded by both `prev_visible_samples` and `curr_head_handle_samples`.
    - Positive `offset_frames` (L-cut): outgoing clip audio trails late by `shift` samples,
      bounded by both `curr_visible_samples` and `prev_tail_handle_samples`.
    - `crossfade_frames`: raised-cosine crossfade width in samples, bounded strictly by real
      available overlap on each side of the shifted cut boundary (`curr_handle + shift` on the
      left and `prev_handle - shift` on the right), borrowing asymmetrically when only one side
      has handle samples.
    """
    sr = max(1, int(sample_rate or 0))
    prev_vis = max(0, int(prev_visible_samples or 0))
    curr_vis = max(0, int(curr_visible_samples or 0))
    prev_handle = max(0, int(prev_tail_handle_samples or 0))
    curr_handle = max(0, int(curr_head_handle_samples or 0))
    if prev_vis <= 0 or curr_vis <= 0:
        return {
            "shift_samples": 0,
            "fade_samples": 0,
            "fade_left_samples": 0,
            "fade_right_samples": 0,
            "used_handle_samples": 0,
        }

    raw_shift = round(int(offset_frames or 0) * sr / float(fps))
    if raw_shift < 0:
        # J-cut: bounded by previous clip's visible span (leaving >=1 sample) and incoming head handle
        max_earlier = min(max(0, prev_vis - 1), curr_handle)
        shift = -min(-raw_shift, max_earlier)
        used_handle = -shift
    elif raw_shift > 0:
        # L-cut: bounded by incoming clip's visible span (leaving >=1 sample) and outgoing tail handle
        max_later = min(max(0, curr_vis - 1), prev_handle)
        shift = min(raw_shift, max_later)
        used_handle = shift
    else:
        shift = 0
        used_handle = 0

    want_fade = max(0, round(int(crossfade_frames or 0) * sr / float(fps)))
    # Real overlap around the shifted cut boundary: left needs incoming audio before cut, right needs outgoing audio after cut
    left_span = max(0, prev_vis + shift)
    right_span = max(0, curr_vis - shift)
    max_left = min(left_span, max(0, curr_handle + shift))
    max_right = min(right_span, max(0, prev_handle - shift))
    fade_samples = min(want_fade, max_left + max_right)
    if fade_samples > 0:
        half_l = fade_samples // 2
        half_r = fade_samples - half_l
        fade_left = min(half_l, max_left)
        fade_right = min(half_r, max_right)
        rem = fade_samples - (fade_left + fade_right)
        if rem > 0 and fade_left < max_left:
            add = min(rem, max_left - fade_left)
            fade_left += add
            rem -= add
        if rem > 0 and fade_right < max_right:
            add = min(rem, max_right - fade_right)
            fade_right += add
        fade_samples = fade_left + fade_right
    else:
        fade_left = 0
        fade_right = 0
        fade_samples = 0
    return {
        "shift_samples": shift,
        "fade_samples": fade_samples,
        "fade_left_samples": fade_left,
        "fade_right_samples": fade_right,
        "used_handle_samples": used_handle,
    }


def raised_cosine_weights(n: int) -> tuple[list[float], list[float]]:
    """Return `(w_out, w_in)` raised-cosine crossfade weights of length `n` summing to 1.0."""
    if n <= 0:
        return [], []
    w_in = [0.5 * (1.0 - math.cos(math.pi * (i + 0.5) / n)) for i in range(n)]
    w_out = [1.0 - w for w in w_in]
    return w_out, w_in
