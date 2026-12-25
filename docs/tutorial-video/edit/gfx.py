"""Drawing helpers for H3 Continuity Studio v3 tutorial: darkroom palette, dot grid, kinetic type, chips, and video stream."""
from __future__ import annotations

import math
import subprocess
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H, FPS = 1920, 1080, 24
BG = (8, 11, 16)
INK = (245, 241, 233)
MUTED = (146, 157, 170)
AMBER = (255, 183, 77)
BLUE = (128, 162, 255)
TEAL = (64, 220, 200)
CORAL = (255, 110, 94)
VIOLET = (186, 146, 255)
GREEN = (140, 222, 128)
GOLD = (240, 212, 140)
PINK = (255, 150, 196)
FONT = "C:/Windows/Fonts/bahnschrift.ttf"
MONO = "C:/Windows/Fonts/consola.ttf"


@lru_cache(None)
def font(size: int, style: str = "Regular"):
    f = ImageFont.truetype(FONT, size)
    try:
        f.set_variation_by_name(style)
    except Exception:
        pass
    return f


@lru_cache(None)
def mono(size: int):
    return ImageFont.truetype(MONO, size)


def clamp(x: float, a: float = 0.0, b: float = 1.0) -> float:
    return a if x < a else b if x > b else x


def prog(t: float, a: float, b: float) -> float:
    if b <= a:
        return 1.0 if t >= b else 0.0
    return clamp((t - a) / (b - a))


def out_expo(x: float) -> float:
    return 1.0 if x >= 1 else 1 - 2 ** (-10 * x)


def out_cubic(x: float) -> float:
    return 1 - (1 - x) ** 3


def in_cubic(x: float) -> float:
    return x ** 3


def out_back(x: float, s: float = 1.70158) -> float:
    x -= 1
    return 1 + (s + 1) * x ** 3 + s * x ** 2


def rgba(color, alpha: float):
    return (*color, int(255 * clamp(alpha)))


@lru_cache(maxsize=64)
def rounded_mask(w: int, h: int, r: int):
    m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w - 1, h - 1), r, fill=255)
    return m


@lru_cache(maxsize=24)
def shadow_mask(w: int, h: int, r: int):
    pad = 48
    m = Image.new("L", (w + 2 * pad, h + 2 * pad), 0)
    ImageDraw.Draw(m).rounded_rectangle((pad, pad + 14, pad + w, pad + h + 14), r, fill=190)
    return m.filter(ImageFilter.GaussianBlur(24))


def scaled(mask, alpha: float):
    return mask if alpha >= 1 else mask.point(lambda v: int(v * alpha))


def panel(surface, img, x, y, w, h, r=20, alpha=1.0, border=None, border_alpha=1.0, shadow=True):
    w, h, x, y = max(4, round(w)), max(4, round(h)), round(x), round(y)
    if alpha <= 0.01:
        return
    if shadow and w > 120:
        sm = shadow_mask(w, h, r)
        surface.paste((0, 0, 0, 255), (x - 48, y - 48, x - 48 + sm.width, y - 48 + sm.height), scaled(sm, alpha))
    tile = img.resize((w, h), Image.LANCZOS if w * h > 200000 else Image.BILINEAR)
    surface.paste(tile, (x, y), scaled(rounded_mask(w, h, r), alpha))
    if border:
        ov = Image.new("RGBA", (w + 8, h + 8), (0, 0, 0, 0))
        ImageDraw.Draw(ov).rounded_rectangle(
            (2, 2, w + 5, h + 5), r + 2, outline=rgba(border, alpha * border_alpha), width=3
        )
        surface.alpha_composite(ov, (max(0, x - 4), max(0, y - 4)))


def text_width(s: str, f, tracking: float = 0) -> float:
    return sum(f.getlength(c) for c in s) + tracking * max(0, len(s) - 1)


def draw_text(draw, s, f, x, baseline, color, alpha=1.0, align="l", tracking=0):
    if alpha <= 0.01 or not s:
        return 0
    width = text_width(s, f, tracking)
    if align == "m":
        x -= width / 2
    elif align == "r":
        x -= width
    if tracking == 0:
        draw.text((x, baseline), s, font=f, fill=rgba(color, alpha), anchor="ls")
        return width
    for c in s:
        draw.text((x, baseline), c, font=f, fill=rgba(color, alpha), anchor="ls")
        x += f.getlength(c) + tracking
    return width


def kinetic(draw, s, f, x, baseline, color, t, start, per=0.03, dur=0.65, dy=54, align="m", tracking=0, alpha=1.0, exit_p=0.0):
    width = text_width(s, f, tracking)
    if align == "m":
        x -= width / 2
    elif align == "r":
        x -= width
    i = 0
    for c in s:
        if c != " ":
            p = out_expo(prog(t, start + i * per, start + i * per + dur))
            i += 1
            a = alpha * p * (1 - exit_p)
            if a > 0.01:
                draw.text((x, baseline + (1 - p) * dy - exit_p * dy * 0.6), c, font=f, fill=rgba(color, a), anchor="ls")
        x += f.getlength(c) + tracking
    return width


def chip(draw, label, x, y, color, alpha=1.0, size=24, style="SemiBold", fill_alpha=0.18, tracking=2, scale=1.0, text_color=None):
    if alpha <= 0.01:
        return 0
    f = font(max(8, round(size * scale)), style)
    tw = text_width(label, f, tracking * scale)
    pad_x, h = 18 * scale, (size + 22) * scale
    draw.rounded_rectangle(
        (x, y, x + tw + 2 * pad_x, y + h),
        h / 2,
        fill=rgba(color, alpha * fill_alpha),
        outline=rgba(color, alpha * 0.9),
        width=2,
    )
    draw_text(draw, label, f, x + pad_x, y + h / 2 + size * scale * 0.36, text_color or color, alpha, tracking=tracking * scale)
    return tw + 2 * pad_x


def chip_width(label: str, size: int = 24, style: str = "SemiBold", tracking: float = 2) -> float:
    return text_width(label, font(size, style), tracking) + 36


@lru_cache(None)
def background():
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    d = np.sqrt(((xx - W * 0.5) / W) ** 2 + ((yy - H * 0.42) / H) ** 2)
    glow = np.clip(1 - d * 1.6, 0, 1) ** 2
    base = np.array(BG, np.float32)[None, None, :] + glow[..., None] * np.array([14, 18, 26], np.float32)
    return Image.fromarray(base.clip(0, 255).astype(np.uint8)).convert("RGBA")


def grid(draw, t: float, alpha: float = 1.0):
    step = 56
    off_x, off_y = (t * 14) % step, (t * 6) % step
    for gy in range(-1, H // step + 2):
        for gx in range(-1, W // step + 2):
            x, y = gx * step + off_x, gy * step + off_y
            a = alpha * 0.20 * clamp(1 - math.hypot((x - W / 2) / W, (y - H / 2) / H) * 1.5)
            if a > 0.01:
                draw.ellipse((x - 1.6, y - 1.6, x + 1.6, y + 1.6), fill=rgba((150, 170, 200), a))


def backdrop(t: float):
    surface = background().copy()
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    grid(ImageDraw.Draw(layer), t)
    surface.alpha_composite(layer)
    return surface


def lower_third_pill(draw, chapter_label: str, subtitle: str, color, alpha: float):
    """Crisp translucent bottom-left chapter indicator pill."""
    if alpha <= 0.01:
        return
    f1 = font(18, "SemiBold")
    f2 = font(22, "Regular")
    w1 = text_width(chapter_label, f1, 1.5)
    w2 = text_width(subtitle, f2, 0)
    box_w = max(w1, w2) + 46
    x, y = 38, H - 96
    draw.rounded_rectangle(
        (x, y, x + box_w, y + 68),
        14,
        fill=(10, 13, 20, int(220 * alpha)),
        outline=rgba(color, 0.8 * alpha),
        width=2,
    )
    draw.rounded_rectangle((x + 12, y + 14, x + 17, y + 54), 2, fill=rgba(color, alpha))
    draw_text(draw, chapter_label, f1, x + 28, y + 30, color, alpha, tracking=1.5)
    draw_text(draw, subtitle, f2, x + 28, y + 56, INK, alpha)


def media_duration(path: Path) -> float:
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(res.stdout.strip())


class Stream:
    """Decode frames of a video from `start` seconds at `speed`x, scaled & cropped to W x H."""

    def __init__(self, path: Path | str, start: float = 0.0, speed: float = 1.0):
        vf = (
            f"setpts=(PTS-STARTPTS)/{speed:.6f},"
            f"fps={FPS},"
            f"scale={W}:{H}:force_original_aspect_ratio=increase,"
            f"crop={W}:{H}"
        )
        self.proc = subprocess.Popen(
            ["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-i", str(path), "-an", "-vf", vf,
             "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            stdout=subprocess.PIPE,
        )
        self.last = None

    def next(self):
        raw = self.proc.stdout.read(W * H * 3)
        if len(raw) == W * H * 3:
            self.last = Image.frombuffer("RGB", (W, H), raw, "raw", "RGB", 0, 1)
        return self.last if self.last is not None else Image.new("RGB", (W, H), BG)

    def close(self):
        try:
            if self.proc.stdout:
                self.proc.stdout.close()
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait()
        except Exception:
            pass
