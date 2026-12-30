"""Frame, token and audio-clock arithmetic for MiniMax H3 (24 fps, 17k+5 frame grid)."""

from fractions import Fraction

FPS = 24
AUDIO_TICKS_PER_SECOND = 40
FRAME_PER_TOKEN = (1, 4, 4, 4, 4)
CONTEXT_OPTIONS = ("22", "39", "90", "141")
GRID_STEP = 17


def frames_for_tokens(tokens):
    return sum(FRAME_PER_TOKEN[k % 5] for k in range(tokens))


def tokens_for_frames(frames):
    if frames < 5 or frames % 17 != 5:
        raise ValueError(f"{frames} frames is not on the H3 17k+5 frame grid")
    return (frames - 5) // 17 * 5 + 2


def ticks_for_frames(frames):
    return round(frames * AUDIO_TICKS_PER_SECOND / FPS)


def cumulative_ticks_for_frames(cumulative_frames):
    """Exact 40 Hz audio tick boundary for a cumulative scene frame count."""
    return round(Fraction(cumulative_frames * AUDIO_TICKS_PER_SECOND, FPS))


def seam_overlap_ticks(cumulative_frames, cur_frames, context_frames, *, prev_stitched_ticks=None, cur_ticks=None):
    """Exact 40 Hz audio overlap ticks at a continuation seam so cumulative audio stays locked to rational video time.

    `cumulative_frames` is the total scene video frames before appending the current clip's new frames
    (`cur_frames - context_frames`). When `prev_stitched_ticks` is omitted, assumes prior stitched audio
    already sits at `cumulative_ticks_for_frames(cumulative_frames)`.
    """
    if context_frames <= 0:
        return 0
    prev_ticks = (
        cumulative_ticks_for_frames(cumulative_frames)
        if prev_stitched_ticks is None
        else int(prev_stitched_ticks)
    )
    clip_ticks = ticks_for_frames(cur_frames) if cur_ticks is None else int(cur_ticks)
    next_frames = cumulative_frames + max(0, cur_frames - context_frames)
    target_total = cumulative_ticks_for_frames(next_frames)
    return prev_ticks + clip_ticks - target_total


def audio_tail_start(source_frames, source_ticks, context_frames):
    """First audio tick of the source's last `context_frames` frames, kept inside the source audio."""
    start = round((source_frames - context_frames) * AUDIO_TICKS_PER_SECOND / FPS)
    return max(0, min(start, source_ticks - ticks_for_frames(context_frames)))


def effective_audio_context(context_frames, carry_audio, audio_context_frames=0):
    if type(audio_context_frames) is not int or audio_context_frames < 0:
        raise ValueError('audio_context_frames must be a nonnegative integer; 0 follows video context')
    return min(context_frames, audio_context_frames or context_frames) if carry_audio else 0


def audio_context_window(source_frames, source_ticks, context_frames, audio_context_frames=0, *,
                         cumulative_frames=None, target_frames=None, target_ticks=None):
    """(source start, target start, copied ticks), a suffix of our existing aligned audio block.

    When `cumulative_frames` (> 0) is provided, aligns the carried overlap to the exact rational
    24 fps -> 40 Hz cumulative scene tick boundary so multi-segment chains do not drift.
    """
    if cumulative_frames is not None and cumulative_frames > 0:
        if context_frames <= 0:
            return source_ticks, 0, 0
        if target_frames is not None:
            full = seam_overlap_ticks(cumulative_frames, target_frames, context_frames, cur_ticks=target_ticks)
        else:
            full = (
                cumulative_ticks_for_frames(cumulative_frames)
                - cumulative_ticks_for_frames(max(0, cumulative_frames - context_frames))
            )
        if full <= 0 or (target_ticks is not None and full > target_ticks):
            raise ValueError(
                f'aligned audio overlap {full} ticks is out of range for target_ticks={target_ticks}'
            )
        min_required = min(full, ticks_for_frames(context_frames))
        if source_ticks < min_required:
            raise ValueError(
                f'the previous segment has only {source_ticks} audio ticks, fewer than the aligned {min_required}'
            )
        seam_end = full
        eff_ctx = effective_audio_context(context_frames, True, audio_context_frames)
        if not audio_context_frames or eff_ctx >= context_frames:
            ticks = min(seam_end, source_ticks)
        else:
            ticks = min(seam_end, source_ticks, ticks_for_frames(eff_ctx))
        target_start = seam_end - ticks
        source_start = source_ticks - ticks
        return source_start, target_start, ticks

    full = ticks_for_frames(context_frames)
    ticks = ticks_for_frames(effective_audio_context(context_frames, True, audio_context_frames))
    if source_ticks < full:
        raise ValueError(f'the previous segment has only {source_ticks} audio ticks, fewer than the aligned {full}')
    target_start = full - ticks
    source_start = audio_tail_start(source_frames, source_ticks, context_frames) + target_start
    return source_start, target_start, ticks


def sample_at_frame(frame, sample_rate):
    return round(frame * sample_rate / FPS)


def frames_at_fps(frames, fps):
    return round(frames * fps / FPS)


def seconds(frames):
    return frames / FPS


def window_frames(frames, minimum=22):
    """Nearest context-window length on the 17k+5 grid, at least `minimum`."""
    return max(minimum, GRID_STEP * round((frames - 5) / GRID_STEP) + 5)


def window_settings(length, overlap):
    """(length, overlap) in frames, both on the 17k+5 grid with the overlap shorter than the window, so every
    static window after the first starts on a chunk boundary."""
    length = window_frames(length)
    overlap = min(window_frames(overlap, minimum=5), length - GRID_STEP)
    return length, overlap


def window_count(total_frames, length, overlap):
    """Static context windows that cover `total_frames` (one when the box fits a single window)."""
    length, overlap = window_settings(length, overlap)
    total = tokens_for_frames(window_frames(total_frames))
    span = tokens_for_frames(length)
    stride = span - tokens_for_frames(overlap)
    return 1 if total <= span else 1 + -(-(total - span) // stride)
