"""Side-by-side comparison MP4: clips in a row on one clock, each labeled, each clip's audio as its own track."""

import argparse
import os
import subprocess
import sys
from pathlib import Path


def detect_font(platform_name=None, env=None):
    """Return a usable system TrueType/OpenType font path for ffmpeg drawtext, or None to fall back to fontconfig."""
    plat = sys.platform if platform_name is None else platform_name
    environ = os.environ if env is None else env
    candidates = []
    if plat.startswith("win"):
        windir = environ.get("WINDIR") or environ.get("SystemRoot")
        if windir:
            fonts_dir = Path(windir) / "Fonts"
            candidates.extend([fonts_dir / "arial.ttf", fonts_dir / "segoeui.ttf", fonts_dir / "calibri.ttf"])
    elif plat == "darwin":
        candidates.extend([
            Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
            Path("/System/Library/Fonts/Helvetica.ttc"),
            Path("/Library/Fonts/Arial.ttf"),
        ])
    else:
        candidates.extend([
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
            Path("/usr/share/fonts/truetype/freefont/FreeSans.ttf"),
            Path("/usr/share/fonts/TTF/DejaVuSans.ttf"),
            Path("/usr/share/fonts/noto/NotoSans-Regular.ttf"),
        ])
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def _escape_drawtext_path(path):
    """Escape a font file path for ffmpeg's drawtext filter."""
    return str(path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def _escape_drawtext_text(text):
    """Escape label text for ffmpeg's drawtext filter."""
    return str(text).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def _has_audio(clip, ffprobe="ffprobe"):
    result = subprocess.run([ffprobe, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                             "-of", "csv=p=0", clip], capture_output=True, text=True, check=True)
    return bool(result.stdout.strip())


def command(clips, labels, output, height=544, ffmpeg="ffmpeg", font=None):
    inputs = [arg for clip in clips for arg in ("-i", clip)]
    resolved_font = detect_font() if font is None else (font or None)
    font_clause = f"fontfile='{_escape_drawtext_path(resolved_font)}':" if resolved_font else ""
    filters = [f"[{i}:v]scale=-2:{height},setsar=1,drawtext={font_clause}text='{_escape_drawtext_text(label)}':x=16:y=16:"
               f"fontsize=28:fontcolor=white:box=1:boxcolor=black@0.6:boxborderw=6[v{i}]"
               for i, label in enumerate(labels)]
    names = "".join(f"[v{i}]" for i in range(len(clips)))
    filters.append(f"{names}hstack=inputs={len(clips)}[v]" if len(clips) > 1 else "[v0]null[v]")
    maps, metadata, track = ["-map", "[v]"], [], 0
    for i, (clip, label) in enumerate(zip(clips, labels)):
        if _has_audio(clip):
            maps += ["-map", f"{i}:a"]
            metadata += [f"-metadata:s:a:{track}", f"title={label}", f"-metadata:s:a:{track}", f"handler_name={label}"]
            track += 1
    return [ffmpeg, "-y", *inputs, "-filter_complex", ";".join(filters), *maps,
            "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
            *metadata, output]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Compose labeled side-by-side comparison MP4.")
    parser.add_argument("--font", default=None, help="Path to a font file for drawtext (default: auto-detect or fontconfig)")
    parser.add_argument("--height", type=int, default=544, help="Target video height in pixels")
    parser.add_argument("output", help="Output MP4 path")
    parser.add_argument("clips", nargs="+", help="label=path pairs for each input clip")
    args = parser.parse_args(argv)
    pairs = [arg.split("=", 1) for arg in args.clips]
    subprocess.run(command([path for _, path in pairs], [label for label, _ in pairs], args.output,
                           height=args.height, font=args.font), check=True)
    print(args.output)


if __name__ == "__main__":
    main()
