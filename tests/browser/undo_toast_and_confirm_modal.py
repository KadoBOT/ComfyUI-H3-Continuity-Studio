"""Playwright headless verification for Studio Undo toast and shared confirmation modal."""
import http.server
import os
import pathlib
import tempfile
import threading

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[2]
_TMP_DIR = pathlib.Path(tempfile.gettempdir())
SCREENSHOT_TOAST = os.environ.get('H3C_SCREENSHOT_TOAST', str(_TMP_DIR / 'studio_undo_toast.png'))
SCREENSHOT_MODAL = os.environ.get('H3C_SCREENSHOT_MODAL', str(_TMP_DIR / 'studio_delete_story_modal.png'))

HTML = r"""<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>The overpass — Continuity Studio</title>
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
import {parseJSON, stringifyJSON} from '/web/h3c_project.mjs';

const LAYER = {
  id: 'b2v1', seed: 5101, prompt: 'Close on her hands gripping the wet guardrail.',
  first: '', last: '', previews: [], memory: 'off', memories: [], dialogue: 'cues',
};
const INITIAL_DOC = JSON.stringify({
  version: 1,
  prompt: 'Concrete highway overpass at dusk, sodium vapor streetlights, 35mm anamorphic lens.',
  requires: ['video-layers-1'],
  boxes: [
    {id: 'a1', frames: 48, exact: true, prompt: 'Wide shot of the concrete overpass at dusk.', seed: 7, cut: false},
    {id: 'b2', frames: 90, exact: true, prompt: 'Medium wide on the lone figure near the guardrail.', seed: 1, cut: true,
      layers: [LAYER], switch: {cuts: [{at: 27, to: 'b2v1'}], fade: 6, sound: 'screen'}},
    {id: 'c3', frames: 48, exact: true, prompt: 'Headlights streak along the wet asphalt below.', seed: 2, cut: false},
  ],
});

let stored = INITIAL_DOC;
const deletedProjects = [];
const host = {
  read: () => stored,
  write: (text) => { stored = text; return true; },
  context: () => 39,
  settings: () => ({width: 1280, height: 720, context_frames: 39}),
  connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
  viewUrl: (file) => `/view?filename=${file.filename}`,
  watch: () => ({running: false}),
  runningBox: () => null,
  title: () => 'The overpass',
  titleOf: (id) => id,
  changed() {},
  story: () => null,
  node: {id: 1, widgets: [], inputs: []},
  hasVideo: () => true,
  sequenceName: () => 'the-overpass',
  prepareStillPrompts: async () => null,
  project: null,
  newProjectBusy: () => '',
  saved: {cancelPending() {}},
  projectStore: {
    projectId: 'proj_overpass',
    listCheckpoints: async () => ({checkpoints: []}),
    deleteProject: async (id) => { deletedProjects.push(id); },
  },
  handleCurrentProjectRemoved: async () => {},
};

const editor = new TimelineEditor(host);
host.editor = editor;
document.body.append(editor.root);

const history = new TimelineHistory({
  read: () => stringifyJSON({timeline: parseJSON(stored), settings: {}}),
  identity: () => 'proj_overpass',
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
  studio.hideUndoToast();
  history.undo();
};
host.showUndoToast = (message, options = {}) => {
  studio.showUndoToast(message, {onUndo: () => host.undo(), ...options});
};

studio.open(host);
editor.select(1);
editor.inspectClip();
studio.refresh();
await studio.refreshProjectActions();

Object.assign(window, {
  editor,
  studio,
  host,
  stored: () => JSON.parse(stored),
  deletedProjects,
  ready: true,
});
</script>
</body>
</html>
"""


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def guess_type(self, path):
        if str(path).endswith('.mjs'):
            return 'application/javascript'
        return super().guess_type(path)

    def do_GET(self):
        clean_path = self.path.split('?', 1)[0]
        if clean_path == '/' or clean_path == '/test.html':
            body = HTML.encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.path = clean_path
        super().do_GET()

    def log_message(self, format, *args):
        pass


def main():
    httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    executable = os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE', '/usr/bin/google-chrome')
    native_dialogs = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path=executable if os.path.exists(executable) else None,
                headless=True,
                args=['--no-sandbox', '--disable-gpu'],
            )
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            page.on('dialog', lambda d: (native_dialogs.append(d.message), d.dismiss()))
            page.goto(f'http://127.0.0.1:{port}/test.html', wait_until='domcontentloaded')
            page.wait_for_function('window.ready === true', timeout=15000)

            # 1. Delete multi-layer Clip 2 -> immediate delete + Undo toast
            page.evaluate('window.editor.select(1); window.editor.remove();')
            toast = page.locator('.h3cx-toasts .h3cx-undo-toast')
            toast.wait_for(state='visible', timeout=5000)
            assert toast.get_attribute('role') == 'status'
            assert toast.get_attribute('aria-live') == 'polite'
            text = toast.locator('.h3cx-undo-toast-text').inner_text()
            assert text == 'Deleted clip 2 and its 2 videos', f'Unexpected toast text: {text!r}'
            assert len(native_dialogs) == 0, f'Unexpected native dialog: {native_dialogs}'
            assert page.evaluate('window.stored().boxes.length') == 2

            # Capture screenshot with Undo toast visible
            page.screenshot(path=SCREENSHOT_TOAST)

            # Hover pauses timer (test with short 120ms autoHide)
            page.evaluate('window.studio.showUndoToast("Deleted clip 2 and its 2 videos", {autoHideMs: 120})')
            toast.hover()
            page.wait_for_timeout(220)
            assert toast.is_visible(), 'Undo toast must stay visible while pointer is hovering'

            # Focus pauses timer even after pointer moves away
            undo_btn = toast.locator('.h3cx-undo-toast-action')
            undo_btn.focus()
            page.mouse.move(10, 10)
            page.wait_for_timeout(220)
            assert toast.is_visible(), 'Undo toast must stay visible while focused'

            # Click Undo -> restores Clip 2 and its 2 videos
            undo_btn.click()
            toast.wait_for(state='hidden', timeout=3000)
            restored = page.evaluate('window.stored().boxes')
            assert len(restored) == 3, f'Expected 3 clips after Undo, got {len(restored)}'
            assert restored[1]['id'] == 'b2' and len(restored[1].get('layers', [])) == 1

            # 2. Open Project settings -> Delete story -> styled accessible confirmation modal
            page.evaluate('window.studio.openFocus("project")')
            delete_btn = page.locator('.h3cx-project-files button', has_text='Delete story')
            delete_btn.wait_for(state='visible', timeout=5000)
            delete_btn.click()

            dialog = page.locator('dialog.h3cx-confirm-dialog[open]')
            dialog.wait_for(state='visible', timeout=5000)
            assert dialog.get_attribute('role') == 'alertdialog'
            assert dialog.get_attribute('aria-modal') == 'true'
            assert 'Delete saved story?' in dialog.inner_text()
            assert 'Rendered media files on disk are kept.' in dialog.inner_text()
            assert len(native_dialogs) == 0

            # Capture screenshot of dark confirmation modal
            page.screenshot(path=SCREENSHOT_MODAL)

            # Focus trapping: Tab stays inside dialog
            for _ in range(5):
                page.keyboard.press('Tab')
                inside = page.evaluate('document.querySelector("dialog.h3cx-confirm-dialog[open]").contains(document.activeElement)')
                assert inside, 'Focus escaped confirmation modal during Tab cycling'

            # Escape cancels and restores focus to Delete story trigger button
            page.keyboard.press('Escape')
            dialog.wait_for(state='hidden', timeout=3000)
            assert page.evaluate('window.deletedProjects.length') == 0
            focused_text = page.evaluate('document.activeElement?.textContent')
            assert focused_text == 'Delete story', f'Focus not restored to trigger button, got {focused_text!r}'

            # Confirm Delete story actually deletes
            delete_btn.click()
            dialog.wait_for(state='visible', timeout=5000)
            dialog.locator('button.h3cx-confirm-danger', has_text='Delete story').click()
            dialog.wait_for(state='hidden', timeout=3000)
            assert page.evaluate('window.deletedProjects') == ['proj_overpass']

            browser.close()
    finally:
        httpd.shutdown()

    print('PASS: Undo toast and confirmation modal browser verification succeeded.')


if __name__ == '__main__':
    main()
