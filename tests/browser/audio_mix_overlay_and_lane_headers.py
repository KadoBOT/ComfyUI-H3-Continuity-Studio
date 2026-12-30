"""Headless Chromium verification for shared audio mix overlay and sticky Mute/Solo lane headers."""
import http.server
import os
import socketserver
import threading
import urllib.parse
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]

HTML = """<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <style>
    body { margin: 0; background: #111418; color: #e1e2e8; font: 13px system-ui, sans-serif; }
    * { box-sizing: border-box; }
  </style>
</head>
<body>
<script>
  window.fixtureApp = {
    registerExtension() {},
    ui: { settings: { getSettingValue: () => false } },
    extensionManager: { dialog: { confirm: async () => true } },
  };
</script>
<script type="module">
  import { TimelineEditor } from '/web/h3c_timeline_editor.mjs';
  import { Studio } from '/web/h3c_studio.mjs';
  import { TimelineHistory } from '/web/h3c_history.mjs';
  import { parseJSON, stringifyJSON } from '/web/h3c_project.mjs';

  const makePeaks = (seed, len = 128) => Array.from({ length: len }, (_, i) => {
    const v = Math.abs(Math.sin((i + 1) * 0.37 + seed) * Math.cos((i + 3) * 0.19));
    return Number((0.18 + 0.78 * v).toFixed(3));
  });

  const DOC = JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [
      { id: 'c1', frames: 84, exact: true, prompt: 'Wide studio console.', seed: 11, cut: false },
      { id: 'c2', frames: 84, exact: true, prompt: 'Sound designer adjusting faders.', seed: 12, cut: true },
      { id: 'c3', frames: 72, exact: true, prompt: 'Colorist reviewing night exterior.', seed: 13, cut: true },
    ],
    audio_clips: [
      {
        slot: 'audio1',
        title: 'Ambient Score',
        file: { type: 'input', filename: 'ambient.wav' },
        start: 0,
        source_start: 0,
        duration: 8.0,
        source_duration: 16.0,
        peaks: makePeaks(1.1),
        in_full_video: true,
        gain_db: -3.0,
        fade_in_sec: 0.5,
      },
      {
        slot: 'audio2',
        title: 'Dialogue Bed',
        file: { type: 'input', filename: 'dialogue.wav' },
        start: 2.0,
        source_start: 0,
        duration: 5.5,
        source_duration: 12.0,
        peaks: makePeaks(2.7),
        in_full_video: true,
        gain_db: 1.5,
        solo: true,
      },
    ],
  });

  const file = (name) => ({ filename: name, subfolder: 'h3_continuity', type: 'output' });
  const STATUS = {
    ok: true,
    message: '',
    boxes: [
      { id: 'c1', status: 'done', video: { file: file('c1.mp4'), frames: 84, fps: 24 } },
      { id: 'c2', status: 'done', video: { file: file('c2.mp4'), frames: 84, fps: 24 } },
      { id: 'c3', status: 'done', video: { file: file('c3.mp4'), frames: 72, fps: 24 } },
    ],
  };

  let stored = DOC;
  const host = {
    read: () => stored,
    write: (text) => { stored = text; },
    context: () => 39,
    settings: () => ({ width: 1280, height: 720, context_frames: 39 }),
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: (f) => `/view?filename=${encodeURIComponent(f.filename)}`,
    watch: () => ({ running: false }),
    runningBox: () => null,
    title: () => 'Audio Mix Fixture',
    titleOf: (id) => id,
    changed() {},
    story: () => null,
    node: { id: 1, widgets: [], inputs: [] },
    hasVideo: () => true,
    queue: async () => {},
    sequenceName: () => 'audio-mix-fixture',
    prepareStillPrompts: async () => null,
  };
  const editor = new TimelineEditor(host);
  host.editor = editor;
  document.body.append(editor.root);
  host.history = new TimelineHistory({
    read: () => ({ timeline: parseJSON(stored), settings: {} }),
    identity: () => 'audio-mix-fixture',
    apply: (value) => { stored = stringifyJSON(value.timeline); editor.load(); },
    notify: () => {},
    group: () => null,
    flush: () => {},
  });
  host.undoStep = () => host.history.capture();

  const studio = new Studio();
  studio.open(host);
  editor.setStatus(STATUS);
  editor.setPlayhead(60);
  editor.audioLanes.selectAudio('audio1');
  studio.refresh();

  Object.assign(window, {
    editor,
    studio,
    host,
    stored: () => JSON.parse(stored),
  });
  window.ready = true;
</script>
</body>
</html>
"""


class Handler(http.server.SimpleHTTPRequestHandler):
    def translate_path(self, path):
        clean = urllib.parse.urlparse(path).path
        return str(ROOT / clean.lstrip("/"))

    def do_GET(self):
        clean = urllib.parse.urlparse(self.path).path
        if clean in ("/", "/fixture.html"):
            body = HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if clean.startswith("/view"):
            self.send_response(404)
            self.end_headers()
            return
        super().do_GET()

    def guess_type(self, path):
        if str(path).endswith(".mjs"):
            return "application/javascript"
        return super().guess_type(path)

    def log_message(self, *args):
        pass


def rects_overlap(a, b):
    return (
        a["left"] < b["right"] - 0.5
        and a["right"] > b["left"] + 0.5
        and a["top"] < b["bottom"] - 0.5
        and a["bottom"] > b["top"] + 0.5
    )


def main():
    http.server.ThreadingHTTPServer.allow_reuse_address = True
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
    launch_kwargs = {
        "headless": True,
        "args": ["--no-sandbox", "--disable-gpu"],
    }
    if executable:
        launch_kwargs["executable_path"] = executable

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(**launch_kwargs)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(f"http://127.0.0.1:{port}/fixture.html", wait_until="networkidle")
            page.wait_for_function("window.ready === true")

            # --- 1. Compact Timeline checks ---
            page.evaluate("""() => {
              const shell = document.querySelector('.h3cx-studio');
              if (shell) shell.style.setProperty('--h3cx-track-h', '320px');
              document.querySelector('.h3ct-audio-lanes')?.scrollIntoView?.({ block: 'nearest' });
            }""")
            compact_metrics = page.evaluate("""() => {
              const rect = (el) => {
                if (!el) return null;
                const r = el.getBoundingClientRect();
                return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width, height: r.height };
              };
              const lanes = [...document.querySelectorAll('.h3ct-audio-lanes > .h3ct-audio-lane:not(.h3ct-row)')];
              return lanes.map((lane) => {
                const slot = lane.dataset.audioSlot;
                const head = lane.querySelector('.h3ct-audio-lane-head');
                const mute = lane.querySelector('.h3ct-audio-mute');
                const solo = lane.querySelector('.h3ct-audio-solo');
                const clip = lane.querySelector('.h3ct-audio-clip');
                const gainBar = lane.querySelector('.h3ct-audio-gain-bar');
                const fadeIn = lane.querySelector('.h3ct-audio-fade-handle.fade-in');
                const fadeOut = lane.querySelector('.h3ct-audio-fade-handle.fade-out');
                const trimLeft = lane.querySelector('.h3ct-audio-handle.left');
                const fiRect = rect(fadeIn);
                const tlRect = rect(trimLeft);
                const hitFadeIn = fiRect ? document.elementFromPoint(fiRect.left + 6, fiRect.top + 6)?.className ?? '' : '';
                const hitTrimLeft = tlRect ? document.elementFromPoint(tlRect.left + 4, tlRect.bottom - 6)?.className ?? '' : '';
                return {
                  slot,
                  laneRect: rect(lane),
                  headRect: rect(head),
                  muteRect: rect(mute),
                  soloRect: rect(solo),
                  clipRect: rect(clip),
                  gainBarRect: rect(gainBar),
                  fadeInRect: fiRect,
                  fadeOutRect: rect(fadeOut),
                  hitFadeIn,
                  hitTrimLeft,
                };
              });
            }""")
            assert len(compact_metrics) == 2, f"Expected 2 compact audio lanes, got {len(compact_metrics)}"
            for m in compact_metrics:
                assert m["muteRect"]["width"] >= 24 and m["muteRect"]["height"] >= 24, f"Compact Mute < 24px: {m}"
                assert m["soloRect"]["width"] >= 24 and m["soloRect"]["height"] >= 24, f"Compact Solo < 24px: {m}"
                assert m["fadeInRect"]["width"] >= 24 and m["fadeInRect"]["height"] >= 24, f"Compact Fade-in < 24px: {m}"
                assert m["fadeOutRect"]["width"] >= 24 and m["fadeOutRect"]["height"] >= 24, f"Compact Fade-out < 24px: {m}"
                assert m["gainBarRect"]["height"] >= 24, f"Compact Gain bar height < 24px: {m}"
                assert not rects_overlap(m["muteRect"], m["clipRect"]), f"Compact Mute overlaps clip: {m}"
                assert not rects_overlap(m["soloRect"], m["clipRect"]), f"Compact Solo overlaps clip: {m}"
                assert not rects_overlap(m["headRect"], m["fadeInRect"]), f"Compact head overlaps fade-in: {m}"
                if m["slot"] == "audio1":
                    assert "h3ct-audio-fade-handle" in m["hitFadeIn"], f"t=0 fade-in hit intercepted: {m['hitFadeIn']}"
                    assert "h3ct-audio-handle" in m["hitTrimLeft"], f"t=0 left-trim hit intercepted: {m['hitTrimLeft']}"

            # Capture Compact Timeline screenshot
            compact_shot = os.environ.get("COMPACT_SCREENSHOT", "/tmp/audio-mix-compact-timeline.png")
            page.screenshot(path=compact_shot, full_page=False)

            # --- 2. Open Expanded Timeline & verify parity + geometry + drag + undo ---
            page.locator("button.h3cx-expand-track").click()
            page.wait_for_selector(".h3cet-audio-track .h3cet-audio-lane")

            expanded_metrics = page.evaluate("""() => {
              const rect = (el) => {
                if (!el) return null;
                const r = el.getBoundingClientRect();
                return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width, height: r.height };
              };
              const lanes = [...document.querySelectorAll('.h3cet-audio-track .h3cet-audio-lane')];
              return lanes.map((lane) => {
                const slot = lane.dataset.audioSlot;
                const head = document.querySelector(`.h3cet-audio-rail .h3cet-audio-lane-head[data-audio-slot="${slot}"]`);
                const mute = head?.querySelector('.h3ct-audio-mute');
                const solo = head?.querySelector('.h3ct-audio-solo');
                const clip = lane.querySelector('.h3cet-audio-clip');
                const gainBar = lane.querySelector('.h3ct-audio-gain-bar');
                const fadeIn = lane.querySelector('.h3ct-audio-fade-handle.fade-in');
                const fadeOut = lane.querySelector('.h3ct-audio-fade-handle.fade-out');
                const trimLeft = lane.querySelector('.h3cet-audio-handle.left');
                const fiRect = rect(fadeIn);
                const tlRect = rect(trimLeft);
                const hitFadeIn = fiRect ? document.elementFromPoint(fiRect.left + 6, fiRect.top + 6)?.className ?? '' : '';
                const hitTrimLeft = tlRect ? document.elementFromPoint(tlRect.left + 4, tlRect.bottom - 6)?.className ?? '' : '';
                return {
                  slot,
                  hasMuteOrSolo: Boolean(mute && solo),
                  hasGainBar: Boolean(gainBar),
                  hasFadeHandle: Boolean(fadeIn && fadeOut),
                  isDimmed: lane.classList.contains('is-dimmed'),
                  isSolo: lane.classList.contains('is-solo'),
                  headRect: rect(head),
                  muteRect: rect(mute),
                  soloRect: rect(solo),
                  clipRect: rect(clip),
                  gainBarRect: rect(gainBar),
                  fadeInRect: fiRect,
                  fadeOutRect: rect(fadeOut),
                  hitFadeIn,
                  hitTrimLeft,
                };
              });
            }""")
            assert len(expanded_metrics) == 2, f"Expected 2 expanded audio lanes, got {len(expanded_metrics)}"
            for m in expanded_metrics:
                assert m["hasMuteOrSolo"] is True, f"Expanded missing Mute/Solo: {m}"
                assert m["hasGainBar"] is True, f"Expanded missing gain bar: {m}"
                assert m["hasFadeHandle"] is True, f"Expanded missing fade handles: {m}"
                assert m["muteRect"]["width"] >= 24 and m["muteRect"]["height"] >= 24, f"Expanded Mute < 24px: {m}"
                assert m["soloRect"]["width"] >= 24 and m["soloRect"]["height"] >= 24, f"Expanded Solo < 24px: {m}"
                assert m["fadeInRect"]["width"] >= 24 and m["fadeInRect"]["height"] >= 24, f"Expanded Fade-in < 24px: {m}"
                assert m["fadeOutRect"]["width"] >= 24 and m["fadeOutRect"]["height"] >= 24, f"Expanded Fade-out < 24px: {m}"
                assert m["gainBarRect"]["height"] >= 24, f"Expanded Gain bar height < 24px: {m}"
                assert not rects_overlap(m["muteRect"], m["clipRect"]), f"Expanded Mute overlaps clip: {m}"
                assert not rects_overlap(m["soloRect"], m["clipRect"]), f"Expanded Solo overlaps clip: {m}"
                assert not rects_overlap(m["headRect"], m["fadeInRect"]), f"Expanded head overlaps fade-in: {m}"
                if m["slot"] == "audio1":
                    assert m["isDimmed"] is True, "audio1 should be dimmed when audio2 is soloed"
                    assert "h3ct-audio-fade-handle" in m["hitFadeIn"], f"Expanded t=0 fade-in intercepted: {m['hitFadeIn']}"
                    assert "h3cet-audio-handle" in m["hitTrimLeft"], f"Expanded t=0 left-trim intercepted: {m['hitTrimLeft']}"
                if m["slot"] == "audio2":
                    assert m["isSolo"] is True and m["isDimmed"] is False

            # Capture Expanded Timeline screenshot
            expanded_shot = os.environ.get("EXPANDED_SCREENSHOT", "/tmp/audio-mix-expanded-timeline.png")
            page.screenshot(path=expanded_shot, full_page=False)

            # --- 3. Drag gain bar in Expanded Timeline and verify state + inspector + undo ---
            gain_bar = page.locator('.h3cet-audio-clip[data-audio-slot="audio1"] .h3ct-audio-gain-bar')
            box = gain_bar.bounding_box()
            assert box is not None
            page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            page.mouse.down()
            page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2 + 8, steps=4)
            page.mouse.up()

            after_drag = page.evaluate("""() => {
              const clip = window.stored().audio_clips.find((c) => c.slot === 'audio1');
              const input = window.editor.audioLanes.settings.querySelector('[data-mix-input="gain_db"]');
              return { gainDb: clip.gain_db, inputVal: Number(input?.value) };
            }""")
            assert after_drag["gainDb"] < -3.0, f"Expected gain_db to decrease after drag down, got {after_drag}"
            assert abs(after_drag["gainDb"] - after_drag["inputVal"]) < 1e-3, f"Inspector out of sync: {after_drag}"

            # Undo restores -3.0 dB in a single step
            after_undo = page.evaluate("""() => {
              window.host.history.undo();
              const clip = window.stored().audio_clips.find((c) => c.slot === 'audio1');
              return clip.gain_db;
            }""")
            assert after_undo == -3.0, f"Expected single undo to restore -3.0 dB, got {after_undo}"

            print("ALL BROWSER CHECKS PASSED!")
            browser.close()
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
