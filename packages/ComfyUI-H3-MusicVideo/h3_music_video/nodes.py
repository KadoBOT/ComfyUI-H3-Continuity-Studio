"""Tier-0 ComfyUI V3 nodes for ComfyUI-H3-MusicVideo (`H3MV_*`)."""

import json
import math

from comfy_api.latest import io

CATEGORY = "H3 Music Video"
FPS = 24.0
GRID = 17


def snap_h3_frames(frames: float, fresh: bool) -> int:
    """Nearest valid H3 box length: `17k + 5` for fresh/cut boxes, `17k` for continuations (k >= 1)."""
    offset = 5 if fresh else 0
    return GRID * max(1, round((frames - offset) / GRID)) + offset


def build_beat_grid(
    bpm: float,
    duration_seconds: float,
    beats_per_bar: int = 4,
    bars_per_clip: int = 2,
    offset_seconds: float = 0.0,
    cut_every_clips: int = 2,
) -> dict:
    """Build a 24 fps H3 musical grid (`17k+5` cuts / `17k` continuations) snapped near bar boundaries."""
    if bpm <= 0 or not math.isfinite(bpm):
        raise ValueError("H3MV Beat Grid: bpm must be a positive number")
    if duration_seconds <= 0 or not math.isfinite(duration_seconds):
        raise ValueError("H3MV Beat Grid: duration_seconds must be a positive number")
    beats_per_bar = max(1, int(beats_per_bar))
    bars_per_clip = max(1, int(bars_per_clip))
    cut_every_clips = max(1, int(cut_every_clips))

    seconds_per_beat = 60.0 / bpm
    seconds_per_bar = seconds_per_beat * beats_per_bar
    total_frames = max(22, round(duration_seconds * FPS))

    beats = []
    t = max(0.0, float(offset_seconds))
    beat_index = 0
    while t <= duration_seconds + 1e-6:
        beats.append({
            "beat": beat_index + 1,
            "bar": (beat_index // beats_per_bar) + 1,
            "beat_in_bar": (beat_index % beats_per_bar) + 1,
            "seconds": round(t, 4),
            "frame": round(t * FPS),
        })
        beat_index += 1
        t = offset_seconds + beat_index * seconds_per_beat

    clips = []
    cursor = 0
    clip_idx = 0
    target_clip_frames = seconds_per_bar * bars_per_clip * FPS
    while cursor < total_frames:
        fresh = clip_idx == 0 or (clip_idx % cut_every_clips == 0)
        remaining = total_frames - cursor
        desired = min(target_clip_frames, remaining)
        frames = snap_h3_frames(desired, fresh)
        if cursor + frames > total_frames and remaining >= (22 if fresh else 17):
            # Pull down to the largest grid length that fits before song end.
            offset = 5 if fresh else 0
            k = max(1, (remaining - offset) // GRID)
            frames = GRID * k + offset
        clips.append({
            "id": f"b{clip_idx + 1:03d}",
            "start_frame": cursor,
            "frames": frames,
            "cut": fresh,
            "start_seconds": round(cursor / FPS, 4),
            "duration_seconds": round(frames / FPS, 4),
        })
        cursor += frames
        clip_idx += 1

    return {
        "fps": FPS,
        "bpm": bpm,
        "beats_per_bar": beats_per_bar,
        "bars_per_clip": bars_per_clip,
        "offset_seconds": offset_seconds,
        "duration_seconds": duration_seconds,
        "total_frames": cursor,
        "beats": beats,
        "clips": clips,
    }


class H3MV_BeatGrid(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3MV_BeatGrid",
            display_name="H3MV Beat Grid",
            category=CATEGORY,
            description="Computes a 24 fps H3 musical beat/bar grid aligned to 17k+5 cut and 17k continuation lengths.",
            inputs=[
                io.Float.Input("bpm", default=120.0, min=20.0, max=300.0, step=0.1),
                io.Float.Input("duration_seconds", default=30.0, min=1.0, max=1200.0, step=0.1),
                io.Int.Input("beats_per_bar", default=4, min=1, max=16),
                io.Int.Input("bars_per_clip", default=2, min=1, max=16),
                io.Float.Input("offset_seconds", default=0.0, min=0.0, max=60.0, step=0.01),
                io.Int.Input("cut_every_clips", default=2, min=1, max=32),
            ],
            outputs=[
                io.String.Output(display_name="beat_grid_json"),
                io.String.Output(display_name="summary"),
            ],
        )

    @classmethod
    def execute(
        cls,
        bpm: float,
        duration_seconds: float,
        beats_per_bar: int = 4,
        bars_per_clip: int = 2,
        offset_seconds: float = 0.0,
        cut_every_clips: int = 2,
    ) -> io.NodeOutput:
        grid = build_beat_grid(
            bpm=bpm,
            duration_seconds=duration_seconds,
            beats_per_bar=beats_per_bar,
            bars_per_clip=bars_per_clip,
            offset_seconds=offset_seconds,
            cut_every_clips=cut_every_clips,
        )
        summary = (
            f"{bpm:.1f} BPM · {len(grid['beats'])} beats · {len(grid['clips'])} H3 clips "
            f"({grid['total_frames']} frames / {grid['total_frames'] / FPS:.2f} s @ 24 fps)"
        )
        return io.NodeOutput(json.dumps(grid, indent=2), summary)


class H3MV_LyricsTag(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3MV_LyricsTag",
            display_name="H3MV Lyrics Tag",
            category=CATEGORY,
            description="Wraps artist lyrics in <|lyrics_start|>...<|lyrics_end|> for on-screen singing shots, or omits them on rear/instrumental shots.",
            inputs=[
                io.String.Input("prompt", default="", multiline=True),
                io.String.Input("lyrics", default="", multiline=True),
                io.Boolean.Input("vocals_on_screen", default=True),
            ],
            outputs=[
                io.String.Output(display_name="prompt"),
            ],
        )

    @classmethod
    def execute(cls, prompt: str = "", lyrics: str = "", vocals_on_screen: bool = True) -> io.NodeOutput:
        base = (prompt or "").strip()
        words = " ".join((lyrics or "").split())
        if not vocals_on_screen or not words:
            return io.NodeOutput(base)
        tagged = f"<|lyrics_start|>{words}<|lyrics_end|>"
        if tagged in base:
            return io.NodeOutput(base)
        return io.NodeOutput(f"{base} {tagged}".strip() if base else tagged)
