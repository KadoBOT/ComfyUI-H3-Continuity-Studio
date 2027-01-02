"""Playwright headless verification for scoped mask stroke undo/redo and inline unsaved guard."""
import http.server
import os
import pathlib
import tempfile
import threading

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[2]
_TMP_DIR = pathlib.Path(tempfile.gettempdir())
SCREENSHOT_TOOLBAR = os.environ.get('H3C_SCREENSHOT_MASK_TOOLBAR', str(_TMP_DIR / 'mask_editor_unsaved_undo.png'))
SCREENSHOT_CONFIRM = os.environ.get('H3C_SCREENSHOT_MASK_CONFIRM', str(_TMP_DIR / 'mask_editor_unsaved_confirm.png'))

HTML = r"""<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>Spatial Mask Editor — Continuity Studio</title>
  <style>
    body { margin: 0; background: #111317; color: #e2e2e8; font: 13px Inter, system-ui, sans-serif; }
    * { box-sizing: border-box; }
  </style>
</head>
<body>
<script type="module">
import {TimelineEditor} from '/web/h3c_timeline_editor.mjs';
import {Studio} from '/web/h3c_studio.mjs';
import {TimelineHistory} from '/web/h3c_history.mjs';
import {addPatch} from '/web/h3c_timeline_model.mjs';
import {parseJSON, stringifyJSON} from '/web/h3c_project.mjs';

const INITIAL_DOC = JSON.stringify({
  version: 1,
  prompt: 'Industrial corridor at dusk, tungsten rim lighting.',
  boxes: [
    {id: 'a1', frames: 90, exact: true, prompt: 'Lone actor in industrial corridor.', seed: 7, cut: false, patches: []},
  ],
});

let stored = INITIAL_DOC;
let undoCalls = 0;
let redoCalls = 0;
let uploadCount = 0;

const host = {
  read: () => stored,
  write: (text) => { stored = text; return true; },
  context: () => 39,
  settings: () => ({width: 1280, height: 720, context_frames: 39}),
  connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
  viewUrl: (file) => `/view?filename=${file.filename}`,
  watch: () => ({running: false}),
  runningBox: () => null,
  title: () => 'Corridor scene',
  titleOf: (id) => id,
  changed() {},
  story: () => null,
  node: {id: 1, widgets: [], inputs: []},
  hasVideo: () => true,
  sequenceName: () => 'corridor-scene',
  prepareStillPrompts: async () => null,
  uploadPatchMask: async () => {
    uploadCount += 1;
    return {filename: `mask_saved_${uploadCount}.png`, subfolder: 'h3_previews', type: 'output'};
  },
  project: null,
  newProjectBusy: () => '',
  saved: {cancelPending() {}},
};

const editor = new TimelineEditor(host);
host.editor = editor;
document.body.append(editor.root);

const history = new TimelineHistory({
  read: () => stringifyJSON({timeline: parseJSON(stored), settings: {}}),
  identity: () => 'proj_corridor',
  apply: (value) => {
    const parsed = parseJSON(value);
    stored = stringifyJSON(parsed.timeline);
    editor.load();
  },
  notify: () => {},
  group: () => null,
  flush: () => {},
});
host.history = history;
host.undoStep = () => history.capture();

const studio = new Studio();
host.undo = () => {
  undoCalls += 1;
  studio.hideUndoToast();
  history.undo();
};
host.redo = () => {
  redoCalls += 1;
  studio.hideUndoToast();
  history.redo();
};

studio.open(host);
editor.setStatus({
  ok: true,
  message: '',
  boxes: [{id: 'a1', status: 'done', video: {file: {filename: 'a1.mp4', subfolder: 'h3_continuity', type: 'output'}, frames: 90, fps: 24}}],
});
editor.select(0);
studio.refresh();

// Capture baseline history, then create a new patch so timeline undo would delete it
history.capture();
const p1Id = addPatch(editor.state, 0, {kind: 'ai_chunk', in_frame: 0, out_frame: 40, prompt: 'Remove boom mic'});
editor.commit(false);
const p1 = editor.state.boxes[0].patches.find((p) => p.id === p1Id);
studio.inspect({kind: 'patch', boxId: 'a1', patchId: p1.id, reveal: true});

Object.assign(window, {
  editor,
  studio,
  host,
  addPatch,
  p1,
  counts: () => ({undoCalls, redoCalls, uploadCount, patchCount: editor.state.boxes[0].patches.length}),
  ready: true,
});
</script>
</body>
</html>
"""


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def translate_path(self, path):
        clean = path.split('?', 1)[0]
        return super().translate_path(clean)

    def guess_type(self, path):
        if path.endswith('.mjs'):
            return 'application/javascript'
        return super().guess_type(path)

    def do_GET(self):
        clean = self.path.split('?', 1)[0]
        if clean in ('/', '/index.html'):
            body = HTML.encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if clean.startswith('/view'):
            self.send_response(404)
            self.end_headers()
            return
        return super().do_GET()

    def log_message(self, fmt, *args):
        pass


def main():
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    exe = os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE')
    launch_kwargs = {'headless': True, 'args': ['--no-sandbox']}
    if exe:
        launch_kwargs['executable_path'] = exe

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(**launch_kwargs)
            page = browser.new_page(viewport={'width': 1366, 'height': 840})
            errors = []
            page.on('pageerror', lambda err: errors.append(str(err)))

            page.goto(f'http://127.0.0.1:{port}/index.html', wait_until='domcontentloaded')
            page.wait_for_function('window.ready === true', timeout=10000)

            # Open the Stage mask editor overlay
            page.evaluate('window.studio.patchInspector.openMaskEditor()')
            overlay = page.locator('.h3cp-mask-overlay')
            overlay.wait_for(state='visible', timeout=5000)

            undo_btn = overlay.get_by_role('button', name='Undo')
            redo_btn = overlay.get_by_role('button', name='Redo')
            clear_btn = overlay.get_by_role('button', name='Clear')
            unsaved = overlay.locator('.h3cp-mask-unsaved')
            confirm_strip = overlay.locator('.h3cp-mask-confirm')

            assert undo_btn.is_disabled(), 'Undo must start disabled'
            assert redo_btn.is_disabled(), 'Redo must start disabled'
            assert clear_btn.is_disabled(), 'Clear must start disabled'
            assert not unsaved.is_visible(), 'Unsaved changes indicator must start hidden'
            assert not confirm_strip.is_visible(), 'Confirmation strip must start hidden'

            # Paint a brush stroke by dragging on the Stage canvas
            canvas = overlay.locator('canvas.h3cp-mask-canvas')
            box = canvas.bounding_box()
            assert box and box['width'] > 100 and box['height'] > 100
            page.mouse.move(box['x'] + box['width'] * 0.35, box['y'] + box['height'] * 0.45)
            page.mouse.down()
            page.mouse.move(box['x'] + box['width'] * 0.55, box['y'] + box['height'] * 0.60, steps=6)
            page.mouse.up()

            # Apply a Center preset rectangle as a second stroke
            overlay.get_by_role('button', name='Center').click()

            assert not undo_btn.is_disabled(), 'Undo must be enabled after painting'
            assert redo_btn.is_disabled(), 'Redo must remain disabled before undo'
            assert unsaved.is_visible(), 'Unsaved changes must be visible when dirty'

            page.screenshot(path=SCREENSHOT_TOOLBAR)

            # Ctrl+Z undoes Center preset without running Studio timeline undo or deleting the new patch
            canvas.focus()
            page.keyboard.press('Control+z')
            assert page.evaluate('window.studio.patchInspector._maskStrokes.length') == 1
            assert not redo_btn.is_disabled(), 'Redo must be enabled after Ctrl+Z'
            counts = page.evaluate('window.counts()')
            assert counts['undoCalls'] == 0, f'Expected 0 timeline undo calls, got {counts}'
            assert counts['patchCount'] == 1, 'Newly created patch must not be deleted by Ctrl+Z'

            # Ctrl+Shift+Z redoes the preset stroke
            page.keyboard.press('Control+Shift+z')
            assert page.evaluate('window.studio.patchInspector._maskStrokes.length') == 2
            assert redo_btn.is_disabled()

            # Ctrl+Z twice empties stack, and a 3rd Ctrl+Z on empty stack STILL blocks Studio timeline undo
            page.keyboard.press('Control+z')
            page.keyboard.press('Control+z')
            assert page.evaluate('window.studio.patchInspector._maskStrokes.length') == 0
            assert undo_btn.is_disabled()
            assert not unsaved.is_visible(), 'Undoing back to clean state must hide Unsaved changes'
            page.keyboard.press('Control+z')
            counts = page.evaluate('window.counts()')
            assert counts['undoCalls'] == 0, f'Empty-stack Ctrl+Z leaked to timeline undo: {counts}'
            assert counts['patchCount'] == 1

            # Redo via Ctrl+Y, then test reversible Clear + Undo
            page.keyboard.press('Control+y')
            assert page.evaluate('window.studio.patchInspector._maskStrokes.length') == 1
            clear_btn.click()
            assert page.evaluate("window.studio.patchInspector._maskStrokes.at(-1)?.tool === 'clear'")
            undo_btn.click()
            assert page.evaluate('window.studio.patchInspector._maskStrokes.length') == 1

            # Clicking Done while dirty reveals the inline confirmation strip
            overlay.get_by_role('button', name='Done').click()
            confirm_strip.wait_for(state='visible', timeout=3000)
            assert confirm_strip.get_by_role('button', name='Save and close').is_visible()
            assert confirm_strip.get_by_role('button', name='Discard').is_visible()
            assert confirm_strip.get_by_role('button', name='Keep editing').is_visible()

            page.screenshot(path=SCREENSHOT_CONFIRM)

            # Keep editing dismisses the strip and keeps strokes
            confirm_strip.get_by_role('button', name='Keep editing').click()
            assert not confirm_strip.is_visible()
            assert page.evaluate('window.studio.patchInspector._maskOpen') is True
            assert page.evaluate('window.studio.patchInspector._maskStrokes.length') == 1

            # Escape while dirty opens confirmation strip; Discard closes overlay cleanly
            page.keyboard.press('Escape')
            confirm_strip.wait_for(state='visible', timeout=3000)
            confirm_strip.get_by_role('button', name='Discard').click()
            assert page.evaluate('window.studio.patchInspector._maskOpen') is False

            # Switching patches via Studio.inspect() while dirty prompts and Save and close saves before switching
            page.evaluate("""() => {
              const p2Id = window.addPatch(window.editor.state, 0, {kind: 'ai_chunk', in_frame: 45, out_frame: 85, prompt: 'Second patch'});
              window.editor.commit(false);
              window.p2 = window.editor.state.boxes[0].patches.find((p) => p.id === p2Id);
              window.studio.patchInspector.openMaskEditor();
            }""")
            overlay.wait_for(state='visible', timeout=3000)
            overlay.get_by_role('button', name='Left half').click()
            page.evaluate("window.studio.inspect({kind: 'patch', boxId: 'a1', patchId: window.p2.id, reveal: true})")
            confirm_strip.wait_for(state='visible', timeout=3000)
            assert page.evaluate('window.studio.patchInspector.target.patchId === window.p1.id')
            confirm_strip.get_by_role('button', name='Save and close').click()
            page.wait_for_function('window.studio.patchInspector._maskOpen === false', timeout=5000)
            assert page.evaluate('window.studio.patchInspector.target.patchId === window.p2.id')
            assert page.evaluate('window.counts().uploadCount') == 1

            assert not errors, f'Unexpected page errors: {errors}'
            browser.close()
            print('OK: mask_stroke_undo_and_guard Playwright test passed')
    finally:
        server.shutdown()


if __name__ == '__main__':
    main()
