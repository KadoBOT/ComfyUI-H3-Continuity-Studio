"""Headless Playwright regression test for LibraryManager dialog focus preservation and polite live region."""
import http.server
import os
import pathlib
import threading

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCREENSHOT_PATH = os.environ.get('H3C_SCREENSHOT_LIBRARY', '')

HTML = r"""<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>Library Manager Focus & Live Region Regression</title>
  <style>
    body { margin: 0; background: #111317; color: #e2e2e8; font: 14px system-ui, sans-serif; padding: 24px; }
  </style>
</head>
<body>
  <button id="open-lib" type="button">Open Library</button>
<script type="module">
import {LibraryManager} from '/web/h3c_library_manager.mjs';

let pendingLoad = null;
let pendingCreate = null;
let pendingFolderDelete = null;
let failCreate = true;
let failFolderDelete = true;

let folders = [
  {name: 'General', count: 2, total: 2},
  {name: 'Album', count: 0, total: 0},
];
const projects = [
  {
    id: 'p1',
    title: 'City Overpass Dusk',
    display_title: 'City Overpass Dusk',
    sequence: 'city_overpass',
    boxes: 12,
    rendered: 12,
    duration_s: 24,
    updated: Math.floor(Date.now() / 1000) - 120,
    created: Math.floor(Date.now() / 1000) - 3600,
    folder: 'General',
    pinned: true,
    archived: false,
    trashed_at: null,
    origin: 'studio',
    status: 'saved',
  },
  {
    id: 'p2',
    title: 'Harbor Fog Sequence',
    display_title: 'Harbor Fog Sequence',
    sequence: 'harbor_fog',
    boxes: 8,
    rendered: 5,
    duration_s: 16,
    updated: Math.floor(Date.now() / 1000) - 900,
    created: Math.floor(Date.now() / 1000) - 7200,
    folder: 'General',
    pinned: false,
    archived: false,
    trashed_at: null,
    origin: 'studio',
    status: 'saved',
  },
];

const manager = new LibraryManager({
  mount: document.body,
  request: async (path, body) => {
    if (path.startsWith('/h3c/library/projects?')) {
      await new Promise((resolve) => { pendingLoad = resolve; });
      const qs = new URLSearchParams(path.split('?')[1] ?? '');
      const includeProjects = qs.get('include_projects') === '1';
      return {
        ok: true,
        folders,
        projects: includeProjects ? projects : [],
        counts: {active: 2, pinned: 1, archived: 0, trash: 0, duplicates: 0, empty: 0, all: 2},
        default_folder: 'General',
      };
    }
    if (path === '/h3c/library/folders' && body?.action === 'delete') {
      await new Promise((resolve) => { pendingFolderDelete = resolve; });
      if (failFolderDelete) throw new Error('Folder delete failed');
      folders = folders.filter((f) => f.name !== body.name);
      return {ok: true};
    }
    return {ok: true};
  },
  currentId: () => 'p1',
  canOpen: () => true,
  createProject: async () => {
    await new Promise((resolve) => { pendingCreate = resolve; });
    if (failCreate) throw new Error('Create failed');
  },
  openProject: async () => {},
  onCurrentRemoved: async () => {},
  onMutated: () => {},
  searchDebounceMs: 0,
});

document.getElementById('open-lib').addEventListener('click', () => manager.open());

Object.assign(window, {
  manager,
  hasPendingLoad: () => Boolean(pendingLoad),
  resolveLoad: () => { const fn = pendingLoad; pendingLoad = null; fn?.(); },
  resolveCreate: () => { const fn = pendingCreate; pendingCreate = null; fn?.(); },
  resolveFolderDelete: () => { const fn = pendingFolderDelete; pendingFolderDelete = null; fn?.(); },
  setFailCreate: (v) => { failCreate = Boolean(v); },
  setFailFolderDelete: (v) => { failFolderDelete = Boolean(v); },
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
        if self.path in ('/', '/index.html'):
            data = HTML.encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        super().do_GET()

    def log_message(self, format, *args):
        pass


def main():
    class _ThreadingServer(http.server.ThreadingHTTPServer):
        allow_reuse_address = True
        daemon_threads = True

    server = _ThreadingServer(('127.0.0.1', 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    executable = os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None
    launch_kwargs = {'headless': True, 'args': ['--no-sandbox']}
    if executable:
        launch_kwargs['executable_path'] = executable

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(**launch_kwargs)
            page = browser.new_page(viewport={'width': 1100, 'height': 820})
            page.goto(f'http://127.0.0.1:{port}/', wait_until='domcontentloaded')
            page.wait_for_function('() => window.ready === true')

            # 1. Open dialog -> live region announces "Loading projects…" while pending
            page.click('#open-lib')
            page.wait_for_selector('.h3cl-dialog[open]')
            live_while_loading = page.evaluate("""() => {
                const dialog = document.querySelector('.h3cl-dialog');
                const polite = dialog.querySelector('[data-h3c-live="polite"]');
                return {
                    exists: Boolean(polite),
                    role: polite?.getAttribute('role'),
                    ariaLive: polite?.getAttribute('aria-live'),
                    ariaAtomic: polite?.getAttribute('aria-atomic'),
                    text: polite?.textContent ?? '',
                };
            }""")
            assert live_while_loading['exists'], f'Missing polite live region: {live_while_loading}'
            assert live_while_loading['role'] == 'status', live_while_loading
            assert live_while_loading['ariaLive'] == 'polite', live_while_loading
            assert live_while_loading['ariaAtomic'] == 'true', live_while_loading
            assert live_while_loading['text'] == 'Loading projects…', live_while_loading

            # Finish initial load -> live region clears
            page.evaluate('() => window.resolveLoad()')
            page.wait_for_selector('.h3cl-folder-group[data-folder="General"]')
            live_after_load = page.evaluate(
                '() => document.querySelector(".h3cl-dialog [data-h3c-live=polite]")?.textContent ?? ""'
            )
            assert live_after_load == '', f'Expected cleared live region, got {live_after_load!r}'

            # 2. Expand folder -> live region announces "Loading General projects…"
            page.click('.h3cl-folder-group[data-folder="General"] .h3cl-folder-toggle')
            live_folder = page.evaluate(
                '() => document.querySelector(".h3cl-dialog [data-h3c-live=polite]")?.textContent ?? ""'
            )
            assert live_folder == 'Loading General projects…', f'Expected folder loading announcement, got {live_folder!r}'
            page.evaluate('() => window.resolveLoad()')
            page.wait_for_selector('.h3cl-row[data-id="p1"]')
            assert page.evaluate(
                '() => document.querySelector(".h3cl-dialog [data-h3c-live=polite]")?.textContent ?? ""'
            ) == ''

            # 3. Focus + click "+ New project" -> focus stays inside .h3cl-dialog (not BODY) while busy
            new_btn = page.locator('.h3cl-head .h3cl-btn-primary')
            new_btn.focus()
            new_btn.click()
            busy_focus = page.evaluate("""() => {
                const dialog = document.querySelector('.h3cl-dialog');
                const active = document.activeElement;
                return {
                    busy: window.manager.mutationLock.busy,
                    tag: active?.tagName,
                    isBody: active === document.body,
                    isDialog: active === dialog,
                    inDialog: Boolean(active && dialog.contains(active)),
                };
            }""")
            assert busy_focus['busy'] is True, busy_focus
            assert busy_focus['isBody'] is False, f'Focus dropped to BODY: {busy_focus}'
            assert busy_focus['isDialog'] is True and busy_focus['inDialog'] is True, busy_focus

            # Resolve with error -> focus restores to "+ New project"
            page.evaluate('() => window.resolveCreate()')
            page.wait_for_function('() => !window.manager.mutationLock.busy')
            restored_new = page.evaluate("""() => ({
                isNewBtn: document.activeElement === window.manager.newProjectButton,
                disabled: window.manager.newProjectButton.disabled,
            })""")
            assert restored_new['isNewBtn'] is True and restored_new['disabled'] is False, restored_new

            # 4. Confirm bar delete folder -> focus parks on .h3cl-banner-confirm while busy
            page.click('.h3cl-folder-group[data-folder="Album"] .h3cl-btn-danger-quiet')
            page.wait_for_selector('.h3cl-banner-confirm:not([hidden])')
            confirm_btn = page.locator('.h3cl-banner-confirm .h3cl-btn-danger')
            confirm_btn.focus()
            confirm_btn.click()

            confirm_busy_focus = page.evaluate("""() => {
                const dialog = document.querySelector('.h3cl-dialog');
                const confirmBar = document.querySelector('.h3cl-banner-confirm');
                const active = document.activeElement;
                return {
                    busy: window.manager.mutationLock.busy,
                    isBody: active === document.body,
                    isConfirmBar: active === confirmBar,
                    inDialog: Boolean(active && dialog.contains(active)),
                };
            }""")
            assert confirm_busy_focus['busy'] is True, confirm_busy_focus
            assert confirm_busy_focus['isBody'] is False, confirm_busy_focus
            assert confirm_busy_focus['isConfirmBar'] is True and confirm_busy_focus['inDialog'] is True, confirm_busy_focus

            # Capture screenshot only when explicitly requested via H3C_SCREENSHOT_LIBRARY
            if SCREENSHOT_PATH:
                page.screenshot(path=SCREENSHOT_PATH)

            # Resolve folder delete with error -> focus restores to confirm button inside confirmBar
            page.evaluate('() => window.resolveFolderDelete()')
            page.wait_for_function('() => !window.manager.mutationLock.busy')
            restored_confirm = page.evaluate(
                '() => document.activeElement === document.querySelector(".h3cl-banner-confirm .h3cl-btn-danger")'
            )
            assert restored_confirm is True, 'Expected focus to restore to Delete folder confirm button on error'

            # Resolve folder delete with success -> confirmBar closes and focus restores to searchInput fallback
            page.evaluate('() => window.setFailFolderDelete(false)')
            confirm_btn.click()
            page.evaluate('() => window.resolveFolderDelete()')
            page.wait_for_function('() => window.hasPendingLoad()')
            page.evaluate('() => window.resolveLoad()')
            page.wait_for_function('() => !window.manager.mutationLock.busy && window.manager.confirmBar.hidden === true')
            assert page.evaluate('() => document.activeElement === window.manager.searchInput') is True

            browser.close()
    finally:
        server.shutdown()
        server.server_close()

    print('PASS: library_manager_focus_and_live_region')


if __name__ == '__main__':
    main()
