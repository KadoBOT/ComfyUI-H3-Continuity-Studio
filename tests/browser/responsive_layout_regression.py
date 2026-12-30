"""Headless Chromium regression tests for:
1. Studio mobile->desktop resize round-trips (390x844 <-> 1024x768 & 1280x720) keeping pane .hidden synced and .h3ccmp-stage intact.
2. Expanded Timeline toolbar bounds at 1280x720 (is-compact, scrollWidth <= clientWidth, + Clip inside viewport).
3. Expanded Timeline ruler label spacing on a non-integer 265-frame (11.04s at 24 fps) sequence (ticks through 11s, zero overlapping labels).
"""
from pathlib import Path
from urllib.parse import urlparse, unquote
from playwright.sync_api import sync_playwright
import os

ROOT = Path(__file__).resolve().parents[2]
SCREENSHOT_DIR = Path(os.environ['H3C_SCREENSHOT_DIR']) if os.environ.get('H3C_SCREENSHOT_DIR') else None
if SCREENSHOT_DIR is not None:
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)

FIXTURE = r'''<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{margin:0;background:#15171b;color:#ddd;font:14px Arial}*{box-sizing:border-box}</style></head><body><script>window.fixtureApp={registerExtension(){},ui:{settings:{getSettingValue:()=>false}},extensionManager:{dialog:{confirm:async()=>true}}};</script><script type="module">
import {TimelineEditor} from '/web/h3c_timeline_editor.mjs';
import {Studio} from '/web/h3c_studio.mjs';
import {TimelineHistory} from '/web/h3c_history.mjs';
import {parseJSON,stringifyJSON} from '/web/h3c_project.mjs';

// 90 + 90 + 85 = 265 frames at 24 fps (11.04166...s)
const DOC = JSON.stringify({
  version: 1,
  prompt: '',
  boxes: [
    { id: 'a1', frames: 90, exact: true, prompt: 'Wide on the neon alley.', seed: 7, cut: false },
    { id: 'b2', frames: 90, exact: true, prompt: 'Close on the rain-soaked window.', seed: 11, cut: true },
    { id: 'c3', frames: 85, exact: true, prompt: 'Slow push toward the doorway.', seed: 19, cut: true },
  ],
});

const file = (name) => ({ filename: name, subfolder: 'h3_continuity', type: 'output' });
const STATUS = {
  ok: true,
  message: '',
  boxes: [
    { id: 'a1', status: 'done', video: { file: file('a1.mp4'), frames: 90, fps: 24 } },
    { id: 'b2', status: 'done', video: { file: file('b2.mp4'), frames: 90, fps: 24 } },
    { id: 'c3', status: 'done', video: { file: file('c3.mp4'), frames: 85, fps: 24 } },
  ],
  layers_remaining: 0,
};

window.mountStudio = () => {
  let stored = DOC;
  const host = {
    read: () => stored,
    write: (text) => { stored = text; },
    context: () => 39,
    settings: () => ({ width: 512, height: 512, context_frames: 39 }),
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: (f) => `/view?filename=${f.filename}`,
    watch: () => ({ running: false }),
    runningBox: () => null,
    title: () => 'Responsive Regression',
    titleOf: (id) => id,
    changed() {},
    story: () => null,
    node: { id: 1, widgets: [], inputs: [] },
    hasVideo: () => true,
    queue: async () => {},
    sequenceName: () => 'responsive-regression',
    prepareStillPrompts: async () => null,
  };
  const editor = new TimelineEditor(host);
  host.editor = editor;
  document.body.append(editor.root);
  host.history = new TimelineHistory({
    read: () => ({ timeline: parseJSON(stored), settings: {} }),
    identity: () => 'responsive-regression',
    apply: (value) => { stored = stringifyJSON(value.timeline); editor.load(); },
    notify: () => {},
    group: () => null,
    flush: () => {},
  });
  host.undoStep = () => host.history.capture();
  const studio = new Studio();
  studio.open(host);
  editor.setStatus(STATUS);
  editor.select(0);
  editor.inspectClip();
  studio.setReferencesVisible(true);
  studio.setInspectorVisible(true);
  studio.refresh();
  studio.showCompare('/view?filename=a1.mp4', '/view?filename=b2.mp4', { boxId: 'a1' });
  Object.assign(window, { editor, studio, host });
  return true;
};
window.ready = true;
</script></body></html>'''

MIME = {
    '.mjs': 'application/javascript; charset=utf-8',
    '.js': 'application/javascript; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.html': 'text/html; charset=utf-8',
    '.svg': 'image/svg+xml',
    '.png': 'image/png',
    '.json': 'application/json',
}

SETTLE_JS = '() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))'


def attach_routes(page):
    def handle(route):
        url = urlparse(route.request.url)
        path = unquote(url.path)
        if path == '/fixture':
            route.fulfill(status=200, content_type='text/html; charset=utf-8', body=FIXTURE)
            return
        if path == '/scripts/app.js':
            route.fulfill(status=200, content_type='application/javascript', body='export const app = window.fixtureApp;')
            return
        if path == '/scripts/api.js':
            route.fulfill(status=200, content_type='application/javascript', body='export const api = { fetchApi: async () => new Response("{}", {status:200}), apiURL: (p) => p, addEventListener(){}, removeEventListener(){} };')
            return
        if path.startswith('/web/'):
            target = (ROOT / path.lstrip('/')).resolve()
            if target.is_file() and ROOT in target.parents:
                route.fulfill(
                    status=200,
                    content_type=MIME.get(target.suffix, 'application/octet-stream'),
                    body=target.read_bytes(),
                )
                return
        if path.startswith('/view'):
            route.fulfill(status=200, content_type='application/octet-stream', body=b'')
            return
        route.fulfill(status=200, content_type='application/json', body='{"ok":true}')

    page.route('**/*', handle)


MEASURE_STUDIO_JS = """() => {
  const main = document.querySelector('.h3cx-main');
  const stage = document.querySelector('.h3ccmp-stage');
  const lib = window.studio.library;
  const insp = window.studio.inspector;
  const cols = getComputedStyle(main).gridTemplateColumns.trim().split(/\\s+/).filter(Boolean);
  const panes = [...main.children].filter((el) => {
    if (el.hidden) return false;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.position === 'absolute' || cs.position === 'fixed') return false;
    return el.getBoundingClientRect().width > 0 || el.getBoundingClientRect().height > 0;
  });
  const paneRects = panes.map((el) => {
    const r = el.getBoundingClientRect();
    return { cls: el.className, top: Math.round(r.top), left: Math.round(r.left), width: Math.round(r.width), height: Math.round(r.height) };
  });
  const sr = stage ? stage.getBoundingClientRect() : null;
  return {
    mobile: window.studio.mobileMedia.matches,
    referencesVisible: window.studio.referencesVisible,
    inspectorVisible: window.studio.inspectorVisible,
    libraryHidden: lib.hidden,
    inspectorHidden: insp.hidden,
    refClassHidden: window.studio.root.classList.contains('h3cx-references-hidden'),
    inspClassHidden: window.studio.root.classList.contains('h3cx-inspector-hidden'),
    gridColCount: cols.length,
    visiblePaneCount: paneRects.length,
    paneRects,
    stageWidth: sr ? Math.round(sr.width) : 0,
    stageHeight: sr ? Math.round(sr.height) : 0,
  };
}"""


def verify_desktop_layout(page, label, screenshot_name=None):
    m = page.evaluate(MEASURE_STUDIO_JS)
    assert m['mobile'] is False, f'{label}: expected desktop mode, got {m}'
    assert m['libraryHidden'] is (not m['referencesVisible']), f'{label}: library.hidden mismatch: {m}'
    assert m['inspectorHidden'] is (not m['inspectorVisible']), f'{label}: inspector.hidden mismatch: {m}'
    assert m['refClassHidden'] is (not m['referencesVisible']), f'{label}: references-hidden class mismatch: {m}'
    assert m['inspClassHidden'] is (not m['inspectorVisible']), f'{label}: inspector-hidden class mismatch: {m}'
    assert m['visiblePaneCount'] == m['gridColCount'], f'{label}: visible panes != grid columns: {m}'
    tops = {p['top'] for p in m['paneRects']}
    assert len(tops) == 1, f'{label}: panes wrapped onto multiple grid rows: {m}'
    assert m['stageHeight'] > 200, f'{label}: .h3ccmp-stage collapsed (height={m["stageHeight"]}): {m}'
    if screenshot_name and SCREENSHOT_DIR is not None:
        page.screenshot(path=str(SCREENSHOT_DIR / screenshot_name))
    return m


def main():
    executable = os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE')
    if not executable and Path('/usr/bin/google-chrome').is_file():
        executable = '/usr/bin/google-chrome'
    with sync_playwright() as p:
        launch_kwargs = {'headless': True, 'args': ['--no-sandbox', '--disable-gpu']}
        if executable:
            launch_kwargs['executable_path'] = executable
        browser = p.chromium.launch(**launch_kwargs)
        page = browser.new_page(viewport={'width': 1024, 'height': 768}, device_scale_factor=1)
        page.set_default_timeout(10000)
        page_errors = []
        page.on('pageerror', lambda err: page_errors.append(str(err)))
        attach_routes(page)
        page.goto('https://h3c.test/fixture')
        page.wait_for_function('window.ready === true')
        page.evaluate('() => window.mountStudio()')
        page.evaluate(SETTLE_JS)
        page.wait_for_timeout(150)

        # 1. Baseline 1024x768 -> 390x844 (mobile) -> 1024x768 -> 390x844 -> 1280x720
        verify_desktop_layout(page, 'initial 1024x768')

        page.set_viewport_size({'width': 390, 'height': 844})
        page.evaluate(SETTLE_JS)
        page.wait_for_timeout(150)
        mobile_state = page.evaluate(MEASURE_STUDIO_JS)
        assert mobile_state['mobile'] is True, f'390x844 should enter mobile mode: {mobile_state}'
        assert mobile_state['libraryHidden'] is False and mobile_state['inspectorHidden'] is False, (
            f'390x844 should keep library/inspector unhidden in DOM for mobile drawer routing: {mobile_state}'
        )

        page.set_viewport_size({'width': 1024, 'height': 768})
        page.evaluate(SETTLE_JS)
        page.wait_for_timeout(150)
        m_1024 = verify_desktop_layout(page, 'roundtrip 390x844->1024x768', 'studio_roundtrip_1024x768.png')

        page.set_viewport_size({'width': 390, 'height': 844})
        page.evaluate(SETTLE_JS)
        page.wait_for_timeout(150)

        page.set_viewport_size({'width': 1280, 'height': 720})
        page.evaluate(SETTLE_JS)
        page.wait_for_timeout(150)
        m_1280 = verify_desktop_layout(page, 'roundtrip 390x844->1280x720', 'studio_roundtrip_1280x720.png')

        # 2. Expanded Timeline at 1280x720: is-compact, 0px overflow, + Clip in viewport
        page.evaluate('() => { window.studio.setTimelineExpanded(true); window.editor.select(0); }')
        page.evaluate(SETTLE_JS)
        page.wait_for_timeout(150)

        bar_metrics = page.evaluate("""() => {
          const bar = document.querySelector('.h3cet-bar');
          const addBtn = [...document.querySelectorAll('.h3cet-ctx button')].find((b) => b.textContent.trim() === '+ Clip');
          const moreBtn = document.querySelector('.h3cet-ctx button[data-action="ctx-more"]');
          const ar = addBtn?.getBoundingClientRect();
          const mr = moreBtn?.getBoundingClientRect();
          return {
            isCompact: bar?.classList.contains('is-compact') ?? false,
            clientWidth: bar?.clientWidth ?? -1,
            scrollWidth: bar?.scrollWidth ?? -1,
            overflow: bar ? bar.scrollWidth - bar.clientWidth : -1,
            moreVisible: Boolean(mr && mr.width > 0 && !moreBtn.hidden),
            addClipVisible: Boolean(ar && ar.width > 0 && !addBtn.hidden),
            addClipLeft: ar ? ar.left : -1,
            addClipRight: ar ? ar.right : -1,
            viewportWidth: window.innerWidth,
          };
        }""")
        assert bar_metrics['isCompact'] is True, f'1280x720 .h3cet-bar must enable is-compact: {bar_metrics}'
        assert bar_metrics['scrollWidth'] <= bar_metrics['clientWidth'], f'1280x720 .h3cet-bar overflowed: {bar_metrics}'
        assert bar_metrics['moreVisible'] is True, f'1280x720 More button must be visible: {bar_metrics}'
        assert bar_metrics['addClipVisible'] is True, f'1280x720 + Clip button must be visible: {bar_metrics}'
        assert bar_metrics['addClipLeft'] >= 0 and bar_metrics['addClipRight'] <= bar_metrics['viewportWidth'], (
            f'1280x720 + Clip clipped outside viewport: {bar_metrics}'
        )
        if SCREENSHOT_DIR is not None:
            page.screenshot(path=str(SCREENSHOT_DIR / 'expanded_timeline_1280x720.png'))

        # 3. 265-frame (11.04s at 24 fps) ruler ticks: labels through 11s with zero overlapping bounding boxes
        page.evaluate('() => { window.editor.zoom = 4; window.editor.expandedTimeline.render(); }')
        page.evaluate(SETTLE_JS)
        page.wait_for_timeout(100)

        ruler_metrics = page.evaluate("""() => {
          const totalFrames = window.editor.expandedTimeline._spans?.totalFrames ?? 0;
          const labels = [...document.querySelectorAll('.h3cet-tick:not([hidden]) .h3cet-tick-lbl:not([hidden])')]
            .map((el) => {
              const r = el.getBoundingClientRect();
              return { text: el.textContent.trim(), left: r.left, right: r.right, width: r.width };
            })
            .filter((item) => item.width > 0)
            .sort((a, b) => a.left - b.left);
          const overlaps = [];
          for (let i = 1; i < labels.length; i += 1) {
            if (labels[i - 1].right > labels[i].left) {
              overlaps.push([labels[i - 1], labels[i]]);
            }
          }
          return { totalFrames, texts: labels.map((l) => l.text), overlaps };
        }""")
        assert ruler_metrics['totalFrames'] == 265, f'Expected 265 total frames: {ruler_metrics}'
        assert ruler_metrics['texts'] == [f'{s}s' for s in range(12)], (
            f'Expected 0s..11s ticks without 12s, got: {ruler_metrics}'
        )
        assert ruler_metrics['overlaps'] == [], f'Ruler tick labels overlapped: {ruler_metrics}'
        if SCREENSHOT_DIR is not None:
            page.screenshot(path=str(SCREENSHOT_DIR / 'expanded_timeline_ruler_265f.png'))

        assert not page_errors, f'Unexpected page errors: {page_errors}'
        browser.close()
        print('PASS responsive_layout_regression:', {
            'roundtrip_1024': {'stageHeight': m_1024['stageHeight'], 'cols': m_1024['gridColCount']},
            'roundtrip_1280': {'stageHeight': m_1280['stageHeight'], 'cols': m_1280['gridColCount']},
            'toolbar_1280': bar_metrics,
            'ruler_265f': {'count': len(ruler_metrics['texts']), 'last': ruler_metrics['texts'][-1]},
        })


if __name__ == '__main__':
    main()
