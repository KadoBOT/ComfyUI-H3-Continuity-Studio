"""Assemble H3 Continuity Studio 3.0 tutorial video with chapters and Gemini TTS voiceover.

Usage:
  python docs/tutorial-video/edit/tutorial_v3.py [--skip-video-encode]

Reads:
  - .tmp/tutorial-video/tts/manifest.json & sec_00.wav .. sec_07.wav
  - .tmp/tutorial-video/raw/sec_01_workflow.webm .. sec_07_mcp_and_wizard.webm
  - .tmp/tutorial-video/raw/demo_project.json (live-rendered 3-shot Lantern Pier film)

Outputs:
  - .tmp/tutorial-video/H3-Continuity-Studio-v3-Tutorial.mp4
  - .tmp/tutorial-video/timing_manifest.json
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))
import gfx  # noqa: E402

TMP_DIR = REPO / ".tmp" / "tutorial-video"
TTS_DIR = TMP_DIR / "tts"
RAW_DIR = TMP_DIR / "raw"
DEMO_STATE_PATH = RAW_DIR / "demo_project.json"
OUT_MP4 = TMP_DIR / "H3-Continuity-Studio-v3-Tutorial.mp4"
TIMING_OUT = TMP_DIR / "timing_manifest.json"

SECTION_META = {
    "sec_00": {"color": gfx.AMBER, "label": "OVERVIEW", "sub": "Short MiniMax H3 clips joined into continuous films"},
    "sec_01": {"color": gfx.BLUE, "label": "CHAPTER 1", "sub": "Blank ComfyUI node graph to 25-node reference workflow"},
    "sec_02": {"color": gfx.TEAL, "label": "CHAPTER 2", "sub": "New empty project, settings, Story Writer, Cast & stills"},
    "sec_03": {"color": gfx.GOLD, "label": "CHAPTER 3", "sub": "Building clips, Camera Picker & live GPU movie render"},
    "sec_04": {"color": gfx.VIOLET, "label": "CHAPTER 4", "sub": "Continue, Cut, New Scene, Visual Memory & Join Bridges"},
    "sec_05": {"color": gfx.CORAL, "label": "CHAPTER 5", "sub": "Expanded Timeline, Video 2 cutaway, Audio & Timed Text"},
    "sec_06": {"color": gfx.GREEN, "label": "CHAPTER 6", "sub": "Surgical [In, Out] patches, Takes, Cache & Batch Runner"},
    "sec_07": {"color": gfx.PINK, "label": "CHAPTER 7", "sub": "Live h3c-mcp automation & GitHub Pages Feature Wizard"},
}


class Segment:
    def __init__(self, dur: float, in_studio: bool = False):
        self.dur = float(dur)
        self.in_studio = bool(in_studio)

    def open(self):
        pass

    def close(self):
        pass

    def frame(self, t: float) -> Image.Image:
        raise NotImplementedError


class CardSegment(Segment):
    def __init__(self, dur: float, draw_fn, in_studio: bool = False):
        super().__init__(dur, in_studio=in_studio)
        self.draw_fn = draw_fn

    def frame(self, t: float) -> Image.Image:
        surface = gfx.backdrop(t)
        ov = Image.new("RGBA", (gfx.W, gfx.H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        self.draw_fn(surface, d, t, self.dur)
        surface.alpha_composite(ov)
        return surface.convert("RGB")


class VideoSegment(Segment):
    def __init__(
        self,
        path: Path,
        dur: float,
        src_start: float = 0.0,
        speed: float = 1.0,
        pill: tuple[str, str, tuple[int, int, int]] | None = None,
        overlay_fn=None,
        in_studio: bool = False,
    ):
        super().__init__(dur, in_studio=in_studio)
        self.path = path
        self.src_start = src_start
        self.speed = speed
        self.pill = pill
        self.overlay_fn = overlay_fn
        self.stream: gfx.Stream | None = None

    def open(self):
        self.stream = gfx.Stream(self.path, start=self.src_start, speed=self.speed)

    def close(self):
        if self.stream:
            self.stream.close()
            self.stream = None

    def frame(self, t: float) -> Image.Image:
        img = self.stream.next().convert("RGBA")
        if self.pill or self.overlay_fn:
            ov = Image.new("RGBA", (gfx.W, gfx.H), (0, 0, 0, 0))
            d = ImageDraw.Draw(ov)
            if self.pill and t < 5.5:
                a = min(gfx.prog(t, 0.15, 0.55), 1.0 - gfx.prog(t, 4.7, 5.45))
                gfx.lower_third_pill(d, self.pill[0], self.pill[1], self.pill[2], a)
            if self.overlay_fn:
                self.overlay_fn(img, d, t, self.dur)
            img.alpha_composite(ov)
        return img.convert("RGB")


def make_title_slate(dur: float) -> Segment:
    def draw(surface, d, t, total):
        leave = gfx.in_cubic(gfx.prog(t, total - 0.35, total))
        line = gfx.out_expo(gfx.prog(t, 0.25, 0.85)) * (1 - leave)
        d.rectangle((gfx.W / 2 - 420 * line, 566, gfx.W / 2 + 420 * line, 570), fill=gfx.rgba(gfx.AMBER, line))
        gfx.draw_text(
            d, "H3 CONTINUITY STUDIO 3.0", gfx.font(28, "SemiBold"), gfx.W / 2, 430,
            gfx.AMBER, gfx.out_expo(gfx.prog(t, 0.0, 0.35)) * (1 - leave), align="m", tracking=8,
        )
        gfx.kinetic(d, "Long films from short clips", gfx.font(96, "Bold"), gfx.W / 2, 530, gfx.INK, t, 0.05, per=0.02, dy=48, exit_p=leave)
        gfx.draw_text(
            d, "Classic Studio  \u00b7  Expanded Timeline  \u00b7  25 Custom Nodes  \u00b7  MCP",
            gfx.font(34, "SemiLight"), gfx.W / 2, 638, gfx.MUTED,
            gfx.out_expo(gfx.prog(t, 0.5, 1.0)) * (1 - leave), align="m",
        )
    return CardSegment(dur, draw, in_studio=False)


def make_chapter_card(num: int, title: str, sub: str, color, dur: float = 1.8) -> Segment:
    def draw(surface, d, t, total):
        leave = gfx.in_cubic(gfx.prog(t, total - 0.3, total))
        line = gfx.out_expo(gfx.prog(t, 0.08, 0.55)) * (1 - leave)
        d.rectangle((gfx.W / 2 - 320 * line, 558, gfx.W / 2 + 320 * line, 562), fill=gfx.rgba(color, line))
        gfx.draw_text(
            d, f"CHAPTER {num}", gfx.font(28, "SemiBold"), gfx.W / 2, 438,
            color, gfx.out_expo(gfx.prog(t, 0.0, 0.35)) * (1 - leave), align="m", tracking=8,
        )
        gfx.kinetic(d, title, gfx.font(70, "Bold"), gfx.W / 2, 524, gfx.INK, t, 0.08, per=0.016, dy=38, exit_p=leave)
        gfx.draw_text(
            d, sub, gfx.font(30, "SemiLight"), gfx.W / 2, 632, gfx.MUTED,
            gfx.out_expo(gfx.prog(t, 0.3, 0.75)) * (1 - leave), align="m",
        )
    return CardSegment(dur, draw, in_studio=False)


def make_outro_overlay(img, d, t: float, total: float):
    """Crisp translucent outro summary banner over the final seconds of sec_07."""
    start = max(0.0, total - 5.2)
    if t < start:
        return
    a = gfx.out_expo(gfx.prog(t, start, start + 0.55))
    x, y, w, h = 210, gfx.H - 186, gfx.W - 420, 142
    d.rounded_rectangle(
        (x, y, x + w, y + h), 18,
        fill=(10, 13, 20, int(232 * a)),
        outline=gfx.rgba(gfx.TEAL, 0.85 * a), width=2,
    )
    gfx.draw_text(d, "H3 CONTINUITY STUDIO 3.0", gfx.font(24, "SemiBold"), gfx.W / 2, y + 46, gfx.AMBER, a, align="m", tracking=5)
    gfx.draw_text(
        d, "kadobot.github.io/ComfyUI-H3-Continuity-Studio/wizard/  \u2022  github.com/KadoBOT/ComfyUI-H3-Continuity-Studio",
        gfx.font(24, "Regular"), gfx.W / 2, y + 92, gfx.INK, a, align="m",
    )
    gfx.draw_text(
        d, "Classic Studio  \u00b7  Expanded Timeline  \u00b7  25 Custom Nodes  \u00b7  65 MCP Tools",
        gfx.font(20, "SemiLight"), gfx.W / 2, y + 124, gfx.MUTED, a, align="m",
    )


def _fit_capture(
    raw_name: str,
    target_dur: float,
    pill: tuple[str, str, tuple[int, int, int]],
    *,
    in_studio: bool = True,
    overlay_fn=None,
) -> VideoSegment:
    path = RAW_DIR / f"{raw_name}.webm"
    if not path.is_file():
        raise FileNotFoundError(f"Missing Playwright capture: {path}")
    src_dur = gfx.media_duration(path)
    meta_path = RAW_DIR / f"{raw_name}.meta.json"
    ready_at = 0.0
    if meta_path.is_file():
        try:
            ready_at = float(json.loads(meta_path.read_text(encoding="utf-8")).get("ready_at", 0.0))
        except Exception:
            ready_at = 0.0
    src_start = ready_at if (ready_at > 0.0 and src_dur - ready_at >= 3.0) else (0.5 if src_dur > 5.0 else 0.0)
    usable = max(1.0, src_dur - src_start)
    speed = usable / max(1.0, target_dur)
    return VideoSegment(path, target_dur, src_start=src_start, speed=speed, pill=pill, overlay_fn=overlay_fn, in_studio=in_studio)


def _resolve_demo_video() -> Path | None:
    if DEMO_STATE_PATH.is_file():
        try:
            info = json.loads(DEMO_STATE_PATH.read_text(encoding="utf-8"))
            p = info.get("full_video_path")
            if p and Path(p).is_file():
                return Path(p)
        except Exception:
            pass
    return None


def build_plan(manifest: dict) -> tuple[list[Segment], dict]:
    """Build per-section visual segment lists synced to TTS durations."""
    chapters: list[dict] = []
    all_segments: list[Segment] = []
    tts_events: list[dict] = []
    film_audio_events: list[dict] = []

    demo_mp4 = _resolve_demo_video()
    t_cursor = 0.0
    for sec in manifest["sections"]:
        sid = sec["id"]
        idx = sec["index"]
        tts_dur = float(sec["duration_s"])
        tts_wav = REPO / sec["wav"]
        meta = SECTION_META[sid]
        title = sec["chapter_title"]

        tts_offset = 0.35
        sec_dur = round(max(4.0, tts_offset + tts_dur + 0.55), 3)
        tts_events.append({"id": sid, "start": round(t_cursor + tts_offset, 3), "dur": tts_dur, "wav": str(tts_wav)})

        segs: list[Segment] = []
        if sid == "sec_00":
            slate_dur = 2.6
            rem = round(max(3.0, sec_dur - slate_dur), 3)
            segs.append(make_title_slate(slate_dur))
            if demo_mp4 is not None:
                demo_dur = gfx.media_duration(demo_mp4)
                segs.append(VideoSegment(
                    demo_mp4, rem, src_start=0.0, speed=max(0.4, demo_dur / max(1.0, rem)),
                    pill=("LIVE DEMO FILM", "Lantern Pier — Built & rendered from zero inside Studio", gfx.AMBER),
                    in_studio=False,
                ))
                film_audio_events.append({
                    "start": round(t_cursor + slate_dur, 3),
                    "src_start": 0.0,
                    "dur": min(rem, demo_dur),
                    "path": str(demo_mp4),
                    "gain": 0.12,
                })
            else:
                segs.append(make_chapter_card(0, "Overview", meta["sub"], meta["color"], rem))

        elif sid == "sec_01":
            card_dur = 1.8
            wf_dur = round(max(4.0, sec_dur - card_dur), 3)
            segs.append(make_chapter_card(idx, title, meta["sub"], meta["color"], card_dur))
            segs.append(_fit_capture("sec_01_workflow", wf_dur, (meta["label"], meta["sub"], meta["color"]), in_studio=False))

        elif sid == "sec_02":
            # Full-frame Studio from frame 1 (no black card interruption)
            segs.append(_fit_capture("sec_02_studio_start", sec_dur, (meta["label"], meta["sub"], meta["color"]), in_studio=True))

        elif sid == "sec_03":
            pb = RAW_DIR / "sec_03_playback.webm"
            if pb.is_file():
                d1 = round(sec_dur * 0.84, 3)
                d2 = round(sec_dur - d1, 3)
                segs.append(_fit_capture("sec_03_clips_and_live_render", d1, (meta["label"], meta["sub"], meta["color"]), in_studio=True))
                segs.append(_fit_capture("sec_03_playback", d2, (meta["label"], "Playing freshly GPU-rendered Lantern Pier film", meta["color"]), in_studio=True))
            else:
                segs.append(_fit_capture("sec_03_clips_and_live_render", sec_dur, (meta["label"], meta["sub"], meta["color"]), in_studio=True))

        elif sid == "sec_04":
            segs.append(_fit_capture("sec_04_continuity_bridges", sec_dur, (meta["label"], meta["sub"], meta["color"]), in_studio=True))

        elif sid == "sec_05":
            segs.append(_fit_capture("sec_05_expanded_audio_text", sec_dur, (meta["label"], meta["sub"], meta["color"]), in_studio=True))

        elif sid == "sec_06":
            segs.append(_fit_capture("sec_06_surgical_takes_cache", sec_dur, (meta["label"], meta["sub"], meta["color"]), in_studio=True))

        elif sid == "sec_07":
            # Split between live Studio+MCP interaction and concise Wizard tour
            mcp_path = RAW_DIR / "sec_07_mcp_studio.webm"
            wiz_path = RAW_DIR / "sec_07_wizard.webm"
            if mcp_path.is_file() and wiz_path.is_file():
                mcp_dur = round(sec_dur * 0.72, 3)
                wiz_dur = round(sec_dur - mcp_dur, 3)
                segs.append(_fit_capture("sec_07_mcp_studio", mcp_dur, (meta["label"], "Live h3c-mcp mutating our Studio project", meta["color"]), in_studio=True))
                segs.append(_fit_capture("sec_07_wizard", wiz_dur, (meta["label"], "Interactive Feature Wizard (GitHub Pages)", meta["color"]), in_studio=False, overlay_fn=make_outro_overlay))
            else:
                segs.append(_fit_capture("sec_07_mcp_and_wizard", sec_dur, (meta["label"], meta["sub"], meta["color"]), in_studio=False, overlay_fn=make_outro_overlay))

        actual_sec_dur = round(sum(s.dur for s in segs), 3)
        chapters.append({
            "id": sid,
            "index": idx,
            "title": title,
            "start": round(t_cursor, 3),
            "end": round(t_cursor + actual_sec_dur, 3),
            "duration": actual_sec_dur,
            "tts_duration": tts_dur,
            "in_studio_duration": round(sum(s.dur for s in segs if s.in_studio), 3),
        })
        all_segments.extend(segs)
        t_cursor += actual_sec_dur

    total_dur = round(t_cursor, 3)
    in_studio_total = round(sum(s.dur for s in all_segments if s.in_studio), 3)
    in_studio_pct = round(100.0 * in_studio_total / max(0.001, total_dur), 2)
    return all_segments, {
        "chapters": chapters,
        "tts": tts_events,
        "film_audio": film_audio_events,
        "total_duration": total_dur,
        "in_studio_duration": in_studio_total,
        "in_studio_pct": in_studio_pct,
    }


def write_ffmetadata(chapters: list[dict], path: Path) -> None:
    lines = [";FFMETADATA1", "title=H3 Continuity Studio 3.0 Complete Tutorial", "artist=H3 Continuity Studio"]
    for ch in chapters:
        start_ms = int(round(ch["start"] * 1000))
        end_ms = int(round(ch["end"] * 1000))
        title = ch["title"].replace("=", "\\=").replace(";", "\\;").replace("#", "\\#").replace("\\", "\\\\")
        lines.extend(["", "[CHAPTER]", "TIMEBASE=1/1000", f"START={start_ms}", f"END={end_ms}", f"title={title}"])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def render_video(segments: list[Segment], raw_video_mp4: Path) -> None:
    cmd = [
        "ffmpeg", "-v", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{gfx.W}x{gfx.H}", "-r", str(gfx.FPS), "-i", "-",
        "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", str(raw_video_mp4),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    total_frames = 0
    for idx, seg in enumerate(segments):
        n_frames = max(1, round(seg.dur * gfx.FPS))
        print(f"  [render seg {idx + 1}/{len(segments)}] {type(seg).__name__} ({seg.dur:.2f}s, {n_frames}f, in_studio={seg.in_studio})", flush=True)
        seg.open()
        try:
            for f_i in range(n_frames):
                t = f_i / gfx.FPS
                frame = seg.frame(t)
                proc.stdin.write(frame.tobytes())
                total_frames += 1
        finally:
            seg.close()
    proc.stdin.close()
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"ffmpeg video encode failed with exit code {rc}")
    print(f"[video] encoded {total_frames} frames ({total_frames / gfx.FPS:.2f}s) -> {raw_video_mp4}", flush=True)


def mux_audio_and_chapters(raw_video_mp4: Path, timing: dict, out_mp4: Path) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        ffmeta = tmp / "chapters.ffmeta"
        write_ffmetadata(timing["chapters"], ffmeta)

        inputs: list[str] = ["-i", str(raw_video_mp4), "-f", "ffmetadata", "-i", str(ffmeta)]
        filter_parts: list[str] = []
        mix_labels: list[str] = []
        in_idx = 2

        for k, ev in enumerate(timing["tts"]):
            inputs.extend(["-i", ev["wav"]])
            ms = int(round(ev["start"] * 1000))
            filter_parts.append(
                f"[{in_idx}:a]aresample=48000,aformat=channel_layouts=stereo,adelay={ms}|{ms}[tts{k}]"
            )
            mix_labels.append(f"[tts{k}]")
            in_idx += 1

        for k, ev in enumerate(timing["film_audio"]):
            inputs.extend(["-i", ev["path"]])
            ms = int(round(ev["start"] * 1000))
            dur = ev["dur"]
            gain = ev["gain"]
            filter_parts.append(
                f"[{in_idx}:a]atrim=start={ev['src_start']:.3f}:duration={dur:.3f},asetpts=PTS-STARTPTS,"
                f"afade=t=in:d=0.25,afade=t=out:st={max(0.0, dur - 0.5):.3f}:d=0.5,"
                f"volume={gain:.3f},aresample=48000,aformat=channel_layouts=stereo,adelay={ms}|{ms}[fa{k}]"
            )
            mix_labels.append(f"[fa{k}]")
            in_idx += 1

        total_dur = timing["total_duration"]
        filter_parts.append(
            f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:normalize=0:duration=longest,"
            f"apad=whole_dur={total_dur:.3f},atrim=0:{total_dur:.3f},"
            f"loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[aout]"
        )

        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-y",
                *inputs,
                "-filter_complex", ";".join(filter_parts),
                "-map", "0:v", "-map", "[aout]", "-map_metadata", "1", "-map_chapters", "1",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                "-shortest", "-movflags", "+faststart", str(out_mp4),
            ],
            check=True,
        )
        print(f"[mux] final video -> {out_mp4}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Assemble H3 Continuity Studio 3.0 Tutorial MP4.")
    parser.add_argument("--skip-video-encode", action="store_true", help="Reuse .tmp/tutorial-video/video_only.mp4 and re-mux audio+chapters.")
    args = parser.parse_args()

    manifest_path = TTS_DIR / "manifest.json"
    if not manifest_path.is_file():
        print(f"ERROR: Missing TTS manifest at {manifest_path}. Run voiceover.py first.", file=sys.stderr)
        return 2

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    segments, timing = build_plan(manifest)
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    TIMING_OUT.write_text(json.dumps(timing, indent=2) + "\n", encoding="utf-8")
    print(f"[plan] total={timing['total_duration']:.2f}s, in_studio={timing['in_studio_duration']:.2f}s ({timing['in_studio_pct']:.1f}%)", flush=True)

    raw_video_mp4 = TMP_DIR / "video_only.mp4"
    if not args.skip_video_encode or not raw_video_mp4.is_file():
        render_video(segments, raw_video_mp4)
    mux_audio_and_chapters(raw_video_mp4, timing, OUT_MP4)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
