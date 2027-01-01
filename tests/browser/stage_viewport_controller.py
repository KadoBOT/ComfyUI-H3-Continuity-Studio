"""Headless Playwright verification for shared StageViewportController across Sequence, Compare, and Single-Clip Take modes."""
from pathlib import Path
from urllib.parse import urlparse, unquote
import os
import re
import sys

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).parent))
from studio_fixture import FIXTURE as BASE

ROOT = Path.cwd().resolve()
SHOT_DIR = Path(os.environ.get('STAGE_VIEWPORT_SHOT_DIR', '/tmp'))
SHOT_DIR.mkdir(parents=True, exist_ok=True)

FIXTURE = (
    BASE.replace('<head>', '<head><meta charset="utf-8">')
    .replace(
        "const editor=new TimelineEditor(host);",
        "host.timelineSize=()=>[1280,720];const editor=new TimelineEditor(host);",
    )
)

VIEWPORTS = [
    ('1440x900', 1440, 900),
    ('1280x720', 1280, 720),
    ('390x844', 390, 844),
]


def assert_zoom_select_clean(page, expected_labels):
    info = page.evaluate("""() => {
      const sel = document.querySelector('.h3csp-zoom-select');
      if (!sel) return null;
      const opts = [...sel.options].map(o => ({ value: o.value, text: o.textContent, hidden: o.hidden }));
      return {
        ariaLabel: sel.getAttribute('aria-label'),
        value: sel.value,
        opts,
      };
    }""")
    assert info is not None, 'Missing .h3csp-zoom-select'
    assert info['ariaLabel'] == 'Viewer zoom', f"Unexpected zoom aria-label: {info['ariaLabel']}"
    texts = [o['text'] for o in info['opts']]
    assert texts == expected_labels, f'Expected zoom options {expected_labels}, got {texts}'
    assert all(t.strip() for t in texts), f'Blank option found in zoom select: {info}'
    guide_aria = page.evaluate("() => document.querySelector('.h3csp-guide-select')?.getAttribute('aria-label')")
    assert guide_aria == 'Framing guides', f'Unexpected guide aria-label: {guide_aria}'


def main():
    video_fixture = ROOT / 'tests/fixtures/video_layers/02a.mp4'
    assert video_fixture.is_file(), f'Missing fixture video: {video_fixture}'
    video_bytes = video_fixture.read_bytes()

    with sync_playwright() as p:
        exe = os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or '/usr/bin/google-chrome'
        browser = p.chromium.launch(
            executable_path=exe if Path(exe).is_file() else None,
            headless=True,
            args=['--no-sandbox', '--disable-gpu'],
        )
        context = browser.new_context(viewport={'width': 1440, 'height': 900})
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))

        def route(request):
            path = unquote(urlparse(request.request.url).path)
            if path == '/fixture':
                return request.fulfill(body=FIXTURE, content_type='text/html')
            if path == '/scripts/app.js':
                return request.fulfill(body='export const app=window.fixtureApp;', content_type='text/javascript')
            if path == '/scripts/api.js':
                return request.fulfill(
                    body='export const api={apiURL:path=>path,addEventListener(){},fetchApi:async()=>({status:200,ok:true,json:async()=>({revision:0,value:null})})};',
                    content_type='text/javascript',
                )
            if path == '/view' or path.endswith('.mp4'):
                byte_range = request.request.headers.get('range', '')
                match = re.match(r'bytes=(\d+)-(\d*)', byte_range)
                if match:
                    start = int(match[1])
                    end = min(len(video_bytes) - 1, int(match[2]) if match[2] else len(video_bytes) - 1)
                    return request.fulfill(
                        status=206,
                        body=video_bytes[start:end + 1],
                        headers={
                            'Content-Type': 'video/mp4',
                            'Accept-Ranges': 'bytes',
                            'Content-Range': f'bytes {start}-{end}/{len(video_bytes)}',
                        },
                    )
                return request.fulfill(body=video_bytes, content_type='video/mp4')
            target = (ROOT / path.lstrip('/')).resolve()
            if ROOT in target.parents and target.is_file():
                return request.fulfill(body=target.read_bytes(), content_type='text/javascript')
            return request.abort()

        page.route('**/*', route)
        page.goto('https://h3c.test/fixture')
        page.wait_for_function('window.ready===true')
        page.evaluate("""() => {
          showStudio();
          editor.host.write(JSON.stringify({
            version: 1,
            prompt: 'Test sequence',
            boxes: [
              { id: 'c1', frames: 48, exact: true, cut: true, prompt: 'Shot 1', seed: 101 },
              { id: 'c2', frames: 48, exact: true, cut: true, prompt: 'Shot 2', seed: 102 },
            ],
          }));
          editor.load();
          editor.setStatus({
            ok: true,
            message: 'done',
            boxes: [
              { id: 'c1', status: 'done', video: { file: { filename: 'c1.mp4', subfolder: '', type: 'output' }, frames: 48, fps: 24 } },
              { id: 'c2', status: 'done', video: { file: { filename: 'c2.mp4', subfolder: '', type: 'output' }, frames: 48, fps: 24 } },
            ],
          });
          studio.refresh();
        }""")

        preset_labels = ['Fit (100%)', '50%', '150%', '200%', '400%']

        for label, vw, vh in VIEWPORTS:
            page.set_viewport_size({'width': vw, 'height': vh})
            page.wait_for_timeout(120)

            # 1) Sequence mode: set 200% zoom and Rule of Thirds
            page.evaluate("""() => {
              const pl = studio.currentSequencePlaylist();
              studio.showSequence(pl);
              studio.sequencePlayer.setViewerZoom(2);
              studio.sequencePlayer.setViewerGuide('thirds');
            }""")
            page.wait_for_timeout(150)
            assert_zoom_select_clean(page, preset_labels)
            seq_guides = page.evaluate("""() => {
              const svg = document.querySelector('.h3csp-guides');
              return { hidden: svg?.hasAttribute('hidden'), children: svg?.children.length ?? 0 };
            }""")
            assert seq_guides['hidden'] is False and seq_guides['children'] == 4, f'[{label}] Sequence guides invalid: {seq_guides}'
            if label == '1440x900':
                page.screenshot(path=str(SHOT_DIR / 'stage_viewport_sequence_1440.png'), animations='disabled')

            # 2) Switch to Compare mode (Wipe): must inherit 200% zoom and Rule of Thirds
            page.evaluate("""() => {
              studio.showCompare('/view?filename=c1.mp4', '/view?filename=c2.mp4', { boxId: 'c1' });
              studio.comparePlayer.setLayout('wipe');
              studio.comparePlayer.setWipe(50);
            }""")
            page.wait_for_timeout(150)
            assert_zoom_select_clean(page, preset_labels)
            cmp_state = page.evaluate("""() => ({
              zoom: studio.comparePlayer.viewerZoom,
              guide: studio.comparePlayer.viewerGuide,
              tA: studio.comparePlayer.viewportA.style.transform,
              tB: studio.comparePlayer.viewportB.style.transform,
            })""")
            assert cmp_state['zoom'] == 2 and cmp_state['guide'] == 'thirds', f'[{label}] Compare did not inherit prefs: {cmp_state}'
            assert cmp_state['tA'] == cmp_state['tB'] and 'scale(2)' in cmp_state['tA'], f'[{label}] Compare viewports out of sync: {cmp_state}'

            # Drag stage to pan both panes in lockstep
            stage_box = page.locator('.h3ccmp-stage').bounding_box()
            assert stage_box and stage_box['width'] > 0
            start_x = stage_box['x'] + stage_box['width'] * 0.25
            start_y = stage_box['y'] + stage_box['height'] * 0.5
            page.mouse.move(start_x, start_y)
            page.mouse.down()
            page.mouse.move(start_x + 40, start_y + 20, steps=4)
            page.mouse.up()
            page.wait_for_timeout(80)
            panned = page.evaluate("""() => ({
              panX: studio.comparePlayer.panX,
              panY: studio.comparePlayer.panY,
              wipe: studio.comparePlayer.wipe,
              tA: studio.comparePlayer.viewportA.style.transform,
              tB: studio.comparePlayer.viewportB.style.transform,
            })""")
            assert panned['tA'] == panned['tB'], f'[{label}] Compare pan transforms diverged: {panned}'
            assert abs(panned['wipe'] - 50) < 0.5, f'[{label}] Stage pan moved wipe divider: {panned}'

            # Drag split-wipe divider and verify wipe moves without altering pan
            div_box = page.locator('.h3ccmp-divider').bounding_box()
            assert div_box and div_box['width'] > 0
            dx = div_box['x'] + div_box['width'] / 2
            dy = div_box['y'] + div_box['height'] / 2
            page.mouse.move(dx, dy)
            page.mouse.down()
            page.mouse.move(dx + 60, dy, steps=4)
            page.mouse.up()
            page.wait_for_timeout(80)
            after_div = page.evaluate("""() => ({
              panX: studio.comparePlayer.panX,
              panY: studio.comparePlayer.panY,
              wipe: studio.comparePlayer.wipe,
            })""")
            assert after_div['wipe'] > 55, f'[{label}] Divider drag did not move wipe: {after_div}'
            assert abs(after_div['panX'] - panned['panX']) < 0.5, f'[{label}] Divider drag altered panX: {after_div}'
            assert abs(after_div['panY'] - panned['panY']) < 0.5, f'[{label}] Divider drag altered panY: {after_div}'

            if label == '1440x900':
                page.screenshot(path=str(SHOT_DIR / 'stage_viewport_compare_wipe_1440.png'), animations='disabled')

            # Switch Compare to Side-by-side and verify per-pane SVG guides
            page.evaluate("() => studio.comparePlayer.setLayout('side-by-side')")
            page.wait_for_timeout(150)
            sbs = page.evaluate("""() => ({
              vbA: studio.comparePlayer.guidesSvgA.getAttribute('viewBox'),
              vbB: studio.comparePlayer.guidesSvgB.getAttribute('viewBox'),
              lenA: studio.comparePlayer.guidesSvgA.children.length,
              lenB: studio.comparePlayer.guidesSvgB.children.length,
            })""")
            assert sbs['lenA'] == 4 and sbs['lenB'] == 4 and sbs['vbA'] and sbs['vbB'], f'[{label}] Side-by-side guides invalid: {sbs}'
            if label == '1280x720':
                page.screenshot(path=str(SHOT_DIR / 'stage_viewport_compare_sbs_1280.png'), animations='disabled')

            # 3) Switch to Single-clip Take mode (showVideo): inherits zoom & guide, supports dblclick reset
            page.evaluate("() => studio.showVideo('/view?filename=c1.mp4', { view: 'take', box: 'c1' })")
            page.wait_for_timeout(150)
            assert_zoom_select_clean(page, preset_labels)
            take_state = page.evaluate("""() => ({
              zoom: studio.videoStage.viewerZoom,
              guide: studio.videoStage.viewerGuide,
              guidesLen: studio.videoStage._guidesSvg.children.length,
              guidesHidden: studio.videoStage._guidesSvg.hasAttribute('hidden'),
            })""")
            assert take_state['zoom'] == 2 and take_state['guide'] == 'thirds', f'[{label}] Take did not inherit prefs: {take_state}'
            assert take_state['guidesHidden'] is False and take_state['guidesLen'] == 4, f'[{label}] Take guides invalid: {take_state}'

            # Check control bar fits without clipping on the zoom/guide selects
            ctrl_ok = page.evaluate("""() => {
              const bar = document.querySelector('.h3csv-controls');
              const z = document.querySelector('.h3csp-zoom-select');
              const g = document.querySelector('.h3csp-guide-select');
              const br = bar.getBoundingClientRect();
              const zr = z.getBoundingClientRect();
              const gr = g.getBoundingClientRect();
              return zr.right <= br.right + 1 && gr.right <= br.right + 1 && zr.left >= br.left - 1;
            }""")
            assert ctrl_ok, f'[{label}] Single-clip control bar overflowed'

            if label == '390x844':
                page.screenshot(path=str(SHOT_DIR / 'stage_viewport_take_390.png'), animations='disabled')

            # Double-click resets single-clip zoom to Fit
            take_box = page.locator('.h3csv-stage').bounding_box()
            page.mouse.dblclick(take_box['x'] + take_box['width'] / 2, take_box['y'] + take_box['height'] / 2)
            page.wait_for_timeout(80)
            reset_zoom = page.evaluate("() => studio.videoStage.viewerZoom")
            assert reset_zoom == 'fit', f'[{label}] Dblclick did not reset Take zoom to fit: {reset_zoom}'

        assert not errors, f'Page errors encountered: {errors}'
        browser.close()
        print('PASS: StageViewportController Playwright checks passed across 1440x900, 1280x720, and 390x844!')


if __name__ == '__main__':
    main()
