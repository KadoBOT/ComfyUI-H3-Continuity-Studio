"""Assemble H3 Continuity Studio 3.0 tutorial video with chapters and Gemini TTS voiceover.

Usage:
  python docs/tutorial-video/edit/tutorial_v3.py [--still SEC_IDX ...]

Reads:
  - .tmp/tutorial-video/tts/manifest.json & sec_00.wav .. sec_07.wav
  - .tmp/tutorial-video/raw/sec_01_workflow.webm .. sec_07_mcp_and_wizard.webm
  - Optional pre-rendered showcase films from D:/Projects/ComfyUI_windows_portable/ComfyUI/output/h3_sequences/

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
OUT_MP4 = TMP_DIR / "H3-Continuity-Studio-v3-Tutorial.mp4"
TIMING_OUT = TMP_DIR / "timing_manifest.json"

COMFY_SEQ = Path("D:/Projects/ComfyUI_windows_portable/ComfyUI/output/h3_sequences")
BOWL_FILM = COMFY_SEQ / "one_more_bowl" / "tracks@e195e32a043535a99e976262f47b54a5980bbee1.mp4"
MOON_FILM = COMFY_SEQ / "paper_moon_tutorial" / "paper_moon_tutorial_full.mp4"

SECTION_META = {
    "sec_00": {"color": gfx.AMBER, "label": "OVERVIEW", "sub": "Short MiniMax H3 clips joined into continuous films"},
    "sec_01": {"color": gfx.BLUE, "label": "CHAPTER 1", "sub": "Install & 25-node reference workflow with TinyVAE + FaceRefiner"},
    "sec_02": {"color": gfx.TEAL, "label": "CHAPTER 2", "sub": "Canvas board, Classic Studio, Expanded Timeline & Camera Picker"},
    "sec_03": {"color": gfx.GOLD, "label": "CHAPTER 3", "sub": "Story Writer, AI Cast Director, @imageN Refs & Scene Maps"},
    "sec_04": {"color": gfx.VIOLET, "label": "CHAPTER 4", "sub": "Continue, Cut, New Scene, Visual Memory & Join Bridges"},
    "sec_05": {"color": gfx.CORAL, "label": "CHAPTER 5", "sub": "Expanded Timeline, Multi-Video Layers, Audio & Timed Text"},
    "sec_06": {"color": gfx.GREEN, "label": "CHAPTER 6", "sub": "Surgical Patches, Takes, H3C_DiskCache & Long-Chain Protection"},
    "sec_07": {"color": gfx.PINK, "label": "CHAPTER 7", "sub": "65 MCP Tools (h3c-mcp), 8 Skills & GitHub Pages Feature Wizard"},
}


class Segment:
    def __init__(self, dur: float):
        self.dur = float(dur)

    def open(self):
        pass

    def close(self):
        pass

    def frame(self, t: float) -> Image.Image:
        raise NotImplementedError


class CardSegment(Segment):
    def __init__(self, dur: float, draw_fn):
        super().__init__(dur)
        self.draw_fn = draw_fn

    def frame(self, t: float) -> Image.Image:
        canvas = gfx.backdrop(t)
        ov = Image.new("RGBA", (gfx.W, gfx.H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        self.draw_fn(canvas, d, t, self.dur)
        canvas.alpha_composite(ov)
        return canvas.convert("RGB")


class VideoSegment(Segment):
    def __init__(
        self,
        path: Path,
        dur: float,
        src_start: float = 0.0,
        speed: float = 1.0,
        pill: tuple[str, str, tuple[int, int, int]] | None = None,
        overlay_fn=None,
    ):
        super().__init__(dur)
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
            if self.pill and t < 5.8:
                a = min(gfx.prog(t, 0.25, 0.7), 1.0 - gfx.prog(t, 5.0, 5.75))
                gfx.lower_third_pill(d, self.pill[0], self.pill[1], self.pill[2], a)
            if self.overlay_fn:
                self.overlay_fn(img, d, t, self.dur)
            img.alpha_composite(ov)
        return img.convert("RGB")


def make_title_slate(dur: float) -> Segment:
    def draw(canvas, d, t, total):
        leave = gfx.in_cubic(gfx.prog(t, total - 0.45, total))
        line = gfx.out_expo(gfx.prog(t, 0.35, 1.05)) * (1 - leave)
        d.rectangle((gfx.W / 2 - 420 * line, 566, gfx.W / 2 + 420 * line, 570), fill=gfx.rgba(gfx.AMBER, line))
        gfx.draw_text(
            d, "H3 CONTINUITY STUDIO 3.0", gfx.font(28, "SemiBold"), gfx.W / 2, 430,
            gfx.AMBER, gfx.out_expo(gfx.prog(t, 0.0, 0.45)) * (1 - leave), align="m", tracking=8,
        )
        gfx.kinetic(d, "Long films from short clips", gfx.font(98, "Bold"), gfx.W / 2, 530, gfx.INK, t, 0.1, per=0.024, dy=52, exit_p=leave)
        gfx.draw_text(
            d, "Canvas  \u00b7  Classic Studio  \u00b7  Expanded Timeline  \u00b7  25 Custom Nodes  \u00b7  MCP",
            gfx.font(34, "SemiLight"), gfx.W / 2, 638, gfx.MUTED,
            gfx.out_expo(gfx.prog(t, 0.75, 1.35)) * (1 - leave), align="m",
        )
    return CardSegment(dur, draw)


def make_chapter_card(num: int, title: str, sub: str, color, dur: float = 2.6) -> Segment:
    def draw(canvas, d, t, total):
        leave = gfx.in_cubic(gfx.prog(t, total - 0.4, total))
        line = gfx.out_expo(gfx.prog(t, 0.1, 0.75)) * (1 - leave)
        d.rectangle((gfx.W / 2 - 320 * line, 558, gfx.W / 2 + 320 * line, 562), fill=gfx.rgba(color, line))
        gfx.draw_text(
            d, f"CHAPTER {num}", gfx.font(28, "SemiBold"), gfx.W / 2, 438,
            color, gfx.out_expo(gfx.prog(t, 0.0, 0.45)) * (1 - leave), align="m", tracking=8,
        )
        gfx.kinetic(d, title, gfx.font(74, "Bold"), gfx.W / 2, 524, gfx.INK, t, 0.12, per=0.02, dy=42, exit_p=leave)
        gfx.draw_text(
            d, sub, gfx.font(32, "SemiLight"), gfx.W / 2, 632, gfx.MUTED,
            gfx.out_expo(gfx.prog(t, 0.45, 0.95)) * (1 - leave), align="m",
        )
    return CardSegment(dur, draw)


def make_install_terminal(dur: float = 12.0) -> Segment:
    steps = [
        ("> cd ComfyUI\\custom_nodes", 0.4, 1.5),
        ("> git clone https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio", 1.8, 4.4),
        ("> cd ComfyUI-H3-Continuity-Studio", 4.8, 5.8),
        ("> ..\\..\\..\\python_embeded\\python.exe -m pip install -r requirements.txt", 6.2, 9.2),
    ]

    def draw(canvas, d, t, total):
        leave = gfx.in_cubic(gfx.prog(t, total - 0.4, total))
        gfx.kinetic(d, "Install one copy into custom_nodes", gfx.font(60, "Bold"), gfx.W / 2, 190, gfx.INK, t, 0.0, per=0.02, dy=36, exit_p=leave)
        a = gfx.out_expo(gfx.prog(t, 0.15, 0.6)) * (1 - leave)
        x, y, w, h = 150, 260, 1620, 480
        d.rounded_rectangle((x, y, x + w, y + h), 18, fill=(12, 15, 22, int(242 * a)), outline=gfx.rgba((70, 82, 98), a), width=2)
        for i, c in enumerate((gfx.CORAL, gfx.GOLD, gfx.GREEN)):
            d.ellipse((x + 24 + i * 26, y + 20, x + 40 + i * 26, y + 36), fill=gfx.rgba(c, a))
        for i, (cmd, t0, t1) in enumerate(steps):
            typed = cmd[: int(len(cmd) * gfx.prog(t, t0, t1))]
            gfx.draw_text(d, typed, gfx.mono(27), x + 36, y + 104 + i * 72, gfx.INK, a)
        gfx.draw_text(d, "Restart ComfyUI  \u2022  Load examples/h3c_reference_all_nodes_studio.json", gfx.mono(26), x + 36, y + 404, gfx.GREEN, a * gfx.prog(t, 9.5, 10.1))
    return CardSegment(dur, draw)


def make_outro_card(dur: float = 7.0) -> Segment:
    def draw(canvas, d, t, total):
        line = gfx.out_expo(gfx.prog(t, 0.15, 0.9))
        d.rectangle((gfx.W / 2 - 420 * line, 468, gfx.W / 2 + 420 * line, 472), fill=gfx.rgba(gfx.TEAL, line))
        gfx.kinetic(d, "H3 CONTINUITY STUDIO 3.0", gfx.font(88, "Bold"), gfx.W / 2, 434, gfx.INK, t, 0.08, per=0.025, dy=52, tracking=4)
        labels = ["Canvas", "Classic", "Expanded", "25 Nodes", "Joins & Memory", "65 MCP Tools"]
        colors = (gfx.AMBER, gfx.BLUE, gfx.TEAL, gfx.GOLD, gfx.VIOLET, gfx.PINK)
        size, gap = 28, 18
        widths = [gfx.chip_width(s, size, "SemiBold", 1) for s in labels]
        x = (gfx.W - sum(widths) - gap * (len(labels) - 1)) / 2
        for i, label in enumerate(labels):
            p = gfx.out_back(gfx.prog(t, 0.55 + i * 0.1, 1.05 + i * 0.1))
            if p > 0.02:
                gfx.chip(d, label, x, 526 + (1 - gfx.clamp(p)) * 28, colors[i], alpha=gfx.clamp(p), size=size, style="SemiBold", fill_alpha=0.16, tracking=1)
            x += widths[i] + gap
        gfx.draw_text(d, "kadobot.github.io/ComfyUI-H3-Continuity-Studio/wizard/", gfx.font(36, "SemiBold"), gfx.W / 2, 696, gfx.INK, gfx.out_expo(gfx.prog(t, 1.3, 1.9)), align="m")
        gfx.draw_text(d, "github.com/KadoBOT/ComfyUI-H3-Continuity-Studio", gfx.font(28, "Regular"), gfx.W / 2, 756, gfx.MUTED, gfx.out_expo(gfx.prog(t, 1.6, 2.2)), align="m")
    return CardSegment(dur, draw)


def _fit_capture(raw_name: str, target_dur: float, pill: tuple[str, str, tuple[int, int, int]]) -> VideoSegment:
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
    src_start = ready_at if (ready_at > 0.0 and src_dur - ready_at >= 3.0) else (0.8 if src_dur > 6.0 else 0.0)
    usable = max(1.0, src_dur - src_start)
    speed = usable / max(1.0, target_dur)
    return VideoSegment(path, target_dur, src_start=src_start, speed=speed, pill=pill)


def build_plan(manifest: dict) -> tuple[list[dict], list[dict]]:
    """Build per-section visual segment lists synced to TTS durations."""
    chapters: list[dict] = []
    all_segments: list[Segment] = []
    tts_events: list[dict] = []
    film_audio_events: list[dict] = []

    t_cursor = 0.0
    for sec in manifest["sections"]:
        sid = sec["id"]
        idx = sec["index"]
        tts_dur = float(sec["duration_s"])
        tts_wav = REPO / sec["wav"]
        meta = SECTION_META[sid]
        title = sec["chapter_title"]

        # Start narration 0.35s into each chapter so no >3s silence can ever exist at chapter boundaries
        tts_offset = 0.35
        sec_dur = round(max(4.0, tts_offset + tts_dur + 0.55), 3)
        tts_events.append({"id": sid, "start": round(t_cursor + tts_offset, 3), "dur": tts_dur, "wav": str(tts_wav)})

        segs: list[Segment] = []
        if sid == "sec_00":
            slate_dur = 4.2
            rem = sec_dur - slate_dur
            bowl_dur = round(rem * 0.48, 3)
            moon_dur = round(rem - bowl_dur, 3)
            segs.append(make_title_slate(slate_dur))
            if BOWL_FILM.is_file():
                segs.append(VideoSegment(BOWL_FILM, bowl_dur, src_start=3.2, speed=12.0 / max(1.0, bowl_dur), pill=("SHOWCASE", "One More Bowl — Multi-lane cutaway & dialogue", gfx.AMBER)))
                film_audio_events.append({"start": round(t_cursor + slate_dur, 3), "src_start": 3.2, "dur": min(bowl_dur, 10.0), "path": str(BOWL_FILM), "gain": 0.14})
            else:
                segs.append(make_chapter_card(0, "Overview", meta["sub"], meta["color"], bowl_dur))
            if MOON_FILM.is_file():
                segs.append(VideoSegment(MOON_FILM, moon_dur, src_start=38.0, speed=10.0 / max(1.0, moon_dur), pill=("SHOWCASE", "Paper Moon — Skylight bridge & visual memory", gfx.TEAL)))
                film_audio_events.append({"start": round(t_cursor + slate_dur + bowl_dur, 3), "src_start": 38.0, "dur": min(moon_dur, 10.0), "path": str(MOON_FILM), "gain": 0.14})
            else:
                segs.append(make_chapter_card(0, "H3 Continuity Studio 3.0", meta["sub"], meta["color"], moon_dur))

        elif sid == "sec_01":
            card_dur = 2.6
            term_dur = 14.5
            wf_dur = round(max(4.0, sec_dur - card_dur - term_dur), 3)
            segs.append(make_chapter_card(idx, title, meta["sub"], meta["color"], card_dur))
            segs.append(make_install_terminal(term_dur))
            segs.append(_fit_capture("sec_01_workflow", wf_dur, (meta["label"], meta["sub"], meta["color"])))

        elif sid == "sec_02":
            card_dur = 2.6
            vid_dur = round(sec_dur - card_dur, 3)
            segs.append(make_chapter_card(idx, title, meta["sub"], meta["color"], card_dur))
            segs.append(_fit_capture("sec_02_studio_start", vid_dur, (meta["label"], meta["sub"], meta["color"])))

        elif sid == "sec_03":
            card_dur = 2.6
            vid_dur = round(sec_dur - card_dur, 3)
            segs.append(make_chapter_card(idx, title, meta["sub"], meta["color"], card_dur))
            segs.append(_fit_capture("sec_03_story_cast_stills", vid_dur, (meta["label"], meta["sub"], meta["color"])))

        elif sid == "sec_04":
            card_dur = 2.6
            vid_dur = round(sec_dur - card_dur, 3)
            segs.append(make_chapter_card(idx, title, meta["sub"], meta["color"], card_dur))
            segs.append(_fit_capture("sec_04_continuity_bridges", vid_dur, (meta["label"], meta["sub"], meta["color"])))

        elif sid == "sec_05":
            card_dur = 2.6
            vid_dur = round(sec_dur - card_dur, 3)
            segs.append(make_chapter_card(idx, title, meta["sub"], meta["color"], card_dur))
            segs.append(_fit_capture("sec_05_expanded_audio_text", vid_dur, (meta["label"], meta["sub"], meta["color"])))

        elif sid == "sec_06":
            card_dur = 2.6
            vid_dur = round(sec_dur - card_dur, 3)
            segs.append(make_chapter_card(idx, title, meta["sub"], meta["color"], card_dur))
            segs.append(_fit_capture("sec_06_surgical_takes_cache", vid_dur, (meta["label"], meta["sub"], meta["color"])))

        elif sid == "sec_07":
            card_dur = 2.6
            outro_dur = 6.5
            vid_dur = round(max(4.0, sec_dur - card_dur - outro_dur), 3)
            segs.append(make_chapter_card(idx, title, meta["sub"], meta["color"], card_dur))
            segs.append(_fit_capture("sec_07_mcp_and_wizard", vid_dur, (meta["label"], meta["sub"], meta["color"])))
            segs.append(make_outro_card(outro_dur))

        actual_sec_dur = round(sum(s.dur for s in segs), 3)
        chapters.append({
            "id": sid,
            "index": idx,
            "title": title,
            "start": round(t_cursor, 3),
            "end": round(t_cursor + actual_sec_dur, 3),
            "duration": actual_sec_dur,
            "tts_duration": tts_dur,
        })
        all_segments.extend(segs)
        t_cursor += actual_sec_dur

    return all_segments, {"chapters": chapters, "tts": tts_events, "film_audio": film_audio_events, "total_duration": round(t_cursor, 3)}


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
        print(f"  [render seg {idx + 1}/{len(segments)}] {type(seg).__name__} ({seg.dur:.2f}s, {n_frames}f)", flush=True)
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

    raw_video_mp4 = TMP_DIR / "video_only.mp4"
    if not args.skip_video_encode or not raw_video_mp4.is_file():
        render_video(segments, raw_video_mp4)
    mux_audio_and_chapters(raw_video_mp4, timing, OUT_MP4)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
