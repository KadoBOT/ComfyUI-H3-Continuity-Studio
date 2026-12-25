"""Generate Google Gemini TTS voiceover WAVs from docs/tutorial-video/SCRIPT.md.

Usage:
  uv run --with google-genai python docs/tutorial-video/edit/voiceover.py [--sections sec_00 sec_01 ...] [--force]

Requires GEMINI_API_KEY or GOOGLE_API_KEY in the environment (exits with code 2 if unset).
Outputs 48 kHz WAVs to .tmp/tutorial-video/tts/sec_00.wav .. sec_07.wav and manifest.json.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = ROOT / "docs" / "tutorial-video" / "SCRIPT.md"
TTS_DIR = ROOT / ".tmp" / "tutorial-video" / "tts"
MODEL = "gemini-3.8-flash-tts"
DEFAULT_VOICE = "Kore"
MAX_CHUNK_CHARS = 520
PAUSE_BETWEEN_PARAGRAPHS_S = 0.28


def parse_script(path: Path) -> list[dict]:
    """Parse Section 0..7 blocks, chapter titles, voice styles, and verbatim narration."""
    text = path.read_text(encoding="utf-8")
    section_re = re.compile(r"^## Section (\d+)\s+—\s+(.+)$", re.MULTILINE)
    matches = list(section_re.finditer(text))
    sections: list[dict] = []
    for idx, m in enumerate(matches):
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        body = text[start:end]

        cid_m = re.search(r"-\s+\*\*Chapter ID:\*\*\s+`([^`]+)`", body)
        title_m = re.search(r"-\s+\*\*Chapter Title:\*\*\s+`([^`]+)`", body)
        style_m = re.search(r"-\s+\*\*Voice Style:\*\*\s+`([^`]+)`", body)
        nar_m = re.search(r"### Narration\s*\n(.*?)(?=\n---|\n## |\Z)", body, re.DOTALL)
        if not nar_m:
            raise ValueError(f"Missing '### Narration' in Section {m.group(1)}")

        narration = nar_m.group(1).strip()
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", narration) if p.strip()]
        # Clean inline markdown backticks so TTS reads cleanly without literal punctuation artifacts
        clean_paragraphs = [re.sub(r"`([^`]+)`", r"\1", p) for p in paragraphs]
        sections.append({
            "index": int(m.group(1)),
            "id": cid_m.group(1) if cid_m else f"sec_{int(m.group(1)):02d}",
            "heading": m.group(2).strip(),
            "chapter_title": title_m.group(1) if title_m else m.group(2).strip(),
            "style": style_m.group(1) if style_m else "clear, steady technical tutorial narrator",
            "paragraphs": clean_paragraphs,
        })
    return sections


def split_chunks(paragraphs: list[str], max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    """Group or split paragraphs into clean TTS chunks under max_chars."""
    chunks: list[str] = []
    for para in paragraphs:
        if len(para) <= max_chars:
            chunks.append(para)
            continue
        sentences = re.split(r"(?<=[.!?])\s+", para)
        buf = ""
        for sent in sentences:
            if not buf:
                buf = sent
            elif len(buf) + 1 + len(sent) <= max_chars:
                buf = f"{buf} {sent}"
            else:
                chunks.append(buf)
                buf = sent
        if buf:
            chunks.append(buf)
    return chunks


def _decode_audio_bytes(raw_data) -> bytes:
    if isinstance(raw_data, (bytes, bytearray)):
        return bytes(raw_data)
    if isinstance(raw_data, str):
        return base64.b64decode(raw_data)
    raise TypeError(f"Unsupported output_audio.data type: {type(raw_data)!r}")


def _write_raw_audio(audio_bytes: bytes, mime_type: str | None, dest_wav: Path) -> None:
    """Validate WAV RIFF header or wrap L16 PCM into a clean WAV file."""
    mime = (mime_type or "").lower()
    if audio_bytes[:4] == b"RIFF" and audio_bytes[8:12] == b"WAVE":
        dest_wav.write_bytes(audio_bytes)
        return
    if "l16" in mime or "pcm" in mime or audio_bytes[:4] != b"RIFF":
        rate_m = re.search(r"rate=(\d+)", mime)
        rate = int(rate_m.group(1)) if rate_m else 24000
        ch_m = re.search(r"channels=(\d+)", mime)
        channels = int(ch_m.group(1)) if ch_m else 1
        with wave.open(str(dest_wav), "wb") as wf:
            wf.setnchannels(channels)
            wf.setsampwidth(2)
            wf.setframerate(rate)
            wf.writeframes(audio_bytes)
        return
    raise ValueError(f"Unrecognized TTS audio format mime={mime!r}, header={audio_bytes[:12]!r}")


def synthesize_chunk(client, text: str, style: str, voice: str, out_wav: Path) -> str:
    """Call Gemini 3.8 Flash TTS via Interactions API with retry/backoff."""
    last_err: Exception | None = None
    for attempt in range(1, 5):
        try:
            interaction = client.interactions.create(
                model=MODEL,
                input=[{
                    "type": "user_input",
                    "content": [{
                        "type": "text",
                        "text": text,
                        "annotations": [{
                            "type": "speech_metadata",
                            "style": style,
                        }],
                    }],
                }],
                response_format={"type": "audio"},
                generation_config={
                    "speech_config": [
                        {"voice": voice},
                    ],
                },
            )
            audio = getattr(interaction, "output_audio", None)
            if audio is None or not getattr(audio, "data", None):
                raise RuntimeError("Interaction succeeded without output_audio.data")
            mime = getattr(audio, "mime_type", None) or ""
            raw = _decode_audio_bytes(audio.data)
            _write_raw_audio(raw, mime, out_wav)
            return mime
        except Exception as exc:
            last_err = exc
            if attempt == 4:
                break
            delay = 2.0 * (2 ** (attempt - 1))
            print(f"  [retry {attempt}/3 after {delay:.1f}s] {type(exc).__name__}: {exc}", flush=True)
            time.sleep(delay)
    raise RuntimeError(f"TTS synthesis failed after retries: {last_err}") from last_err


def probe_duration(path: Path) -> float:
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(res.stdout.strip())


def concat_and_normalize(chunk_wavs: list[Path], final_wav: Path) -> None:
    """Concatenate chunk WAVs with natural inter-paragraph pauses and resample to 48 kHz mono WAV."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        silence_wav = tmp / "pause.wav"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=mono",
             "-t", f"{PAUSE_BETWEEN_PARAGRAPHS_S:.3f}", "-c:a", "pcm_s16le", str(silence_wav)],
            check=True,
        )
        norm_chunks: list[Path] = []
        for idx, src in enumerate(chunk_wavs):
            dst = tmp / f"c_{idx:03d}.wav"
            # Trim subtle trailing digital silence (>0.25s) while preserving natural ending decay
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-i", str(src),
                 "-af", "aresample=48000,aformat=sample_fmts=s16:channel_layouts=mono",
                 "-c:a", "pcm_s16le", str(dst)],
                check=True,
            )
            norm_chunks.append(dst)

        list_file = tmp / "concat.txt"
        lines: list[str] = []
        for i, p in enumerate(norm_chunks):
            lines.append(f"file '{p.as_posix()}'")
            if i < len(norm_chunks) - 1:
                lines.append(f"file '{silence_wav.as_posix()}'")
        list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

        raw_joined = tmp / "joined.wav"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(list_file),
             "-c:a", "pcm_s16le", str(raw_joined)],
            check=True,
        )
        # Mild highpass + loudness normalize per section so every section sits evenly before final mix
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(raw_joined),
             "-af", "highpass=f=75,loudnorm=I=-16:TP=-1.5:LRA=9,aresample=48000",
             "-c:a", "pcm_s16le", str(final_wav)],
            check=True,
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate Gemini TTS voiceover audio for Tutorial v3.")
    parser.add_argument("--sections", nargs="*", help="Optional section IDs to generate (e.g. sec_00 sec_01).")
    parser.add_argument("--voice", default=DEFAULT_VOICE, help=f"Gemini TTS voice name (default: {DEFAULT_VOICE}).")
    parser.add_argument("--force", action="store_true", help="Re-generate even if section WAV already exists.")
    args = parser.parse_args()

    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key or not api_key.strip():
        print(
            "ERROR: GEMINI_API_KEY or GOOGLE_API_KEY is not set in the environment.\n"
            "Set GEMINI_API_KEY before running voiceover.py (non-Google TTS fallback is disallowed).",
            file=sys.stderr,
        )
        return 2

    from google import genai  # imported after key check so missing-key failure is immediate

    sections = parse_script(SCRIPT_PATH)
    if not sections:
        print(f"ERROR: No sections parsed from {SCRIPT_PATH}", file=sys.stderr)
        return 1

    TTS_DIR.mkdir(parents=True, exist_ok=True)
    chunks_root = TTS_DIR / "chunks"
    chunks_root.mkdir(parents=True, exist_ok=True)
    manifest_path = TTS_DIR / "manifest.json"
    existing_manifest = {}
    if manifest_path.is_file():
        try:
            existing_manifest = {s["id"]: s for s in json.loads(manifest_path.read_text(encoding="utf-8")).get("sections", [])}
        except Exception:
            existing_manifest = {}

    client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
    selected = set(args.sections) if args.sections else None

    out_sections: list[dict] = []
    for sec in sections:
        sid = sec["id"]
        out_wav = TTS_DIR / f"{sid}.wav"
        chunks = split_chunks(sec["paragraphs"])
        word_count = sum(len(p.split()) for p in sec["paragraphs"])

        if selected and sid not in selected:
            if out_wav.is_file():
                dur = probe_duration(out_wav)
                prev = existing_manifest.get(sid, {})
                out_sections.append({
                    "id": sid,
                    "index": sec["index"],
                    "chapter_title": sec["chapter_title"],
                    "heading": sec["heading"],
                    "wav": str(out_wav.relative_to(ROOT)),
                    "duration_s": round(dur, 3),
                    "words": word_count,
                    "chunks": len(chunks),
                    "mime_types": prev.get("mime_types", []),
                })
            continue

        if out_wav.is_file() and not args.force:
            dur = probe_duration(out_wav)
            print(f"[{sid}] cached ({dur:.2f}s, {word_count} words) -> {out_wav.name}", flush=True)
            prev = existing_manifest.get(sid, {})
            out_sections.append({
                "id": sid,
                "index": sec["index"],
                "chapter_title": sec["chapter_title"],
                "heading": sec["heading"],
                "wav": str(out_wav.relative_to(ROOT)),
                "duration_s": round(dur, 3),
                "words": word_count,
                "chunks": len(chunks),
                "mime_types": prev.get("mime_types", []),
            })
            continue

        print(f"[{sid}] synthesizing {len(chunks)} chunk(s), {word_count} words ({sec['chapter_title']})...", flush=True)
        chunk_wavs: list[Path] = []
        mimes: list[str] = []
        for cidx, chunk_text in enumerate(chunks):
            c_wav = chunks_root / f"{sid}_c{cidx:02d}.wav"
            if c_wav.is_file() and not args.force:
                mimes.append("cached")
            else:
                mime = synthesize_chunk(client, chunk_text, sec["style"], args.voice, c_wav)
                mimes.append(mime or "unknown")
                print(f"  chunk {cidx + 1}/{len(chunks)} ok (mime={mime!r}, {probe_duration(c_wav):.2f}s)", flush=True)
            chunk_wavs.append(c_wav)

        concat_and_normalize(chunk_wavs, out_wav)
        dur = probe_duration(out_wav)
        print(f"[{sid}] ready: {dur:.2f}s -> {out_wav}", flush=True)
        out_sections.append({
            "id": sid,
            "index": sec["index"],
            "chapter_title": sec["chapter_title"],
            "heading": sec["heading"],
            "wav": str(out_wav.relative_to(ROOT)),
            "duration_s": round(dur, 3),
            "words": word_count,
            "chunks": len(chunks),
            "mime_types": mimes,
        })

    out_sections.sort(key=lambda s: s["index"])
    manifest = {
        "model": MODEL,
        "voice": args.voice,
        "sample_rate": 48000,
        "total_duration_s": round(sum(s["duration_s"] for s in out_sections), 3),
        "total_words": sum(s["words"] for s in out_sections),
        "sections": out_sections,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Manifest written: {manifest_path} (total {manifest['total_duration_s']:.2f}s across {len(out_sections)} sections)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
