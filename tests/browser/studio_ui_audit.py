"""Capture every Magnetic Cut Studio surface with living Story beats, structured prompts and a long outline; no live services."""
from pathlib import Path
from urllib.parse import urlparse, unquote
from playwright.sync_api import sync_playwright
import ast
import base64
import json
import os
import re
import sys

sys.path.insert(0, str(Path(__file__).parent))
from studio_fixture import FIXTURE as BASE

ROOT = Path.cwd().resolve()
OUT = ROOT / '.impeccable' / 'audit'
PIXEL_PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aWWQAAAAASUVORK5CYII=')
tree = ast.parse((ROOT / 'tests/browser/reference_preparation.py').read_text(encoding='utf-8'))
SETUP = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == 'SETUP' for t in n.targets))
FIXTURE = BASE.replace('<head>', '<head><meta charset="utf-8">').replace("title:()=>'Video layers'", "title:()=>'The overpass'")
FIXTURE = FIXTURE.replace('host.sequenceName=', 'host.generationHistory=async()=>({ok:true,generations:[]});host.sequenceName=')
FIXTURE = FIXTURE.replace('const editor=new TimelineEditor(host);', SETUP + 'const editor=new TimelineEditor(host);')
OUT.mkdir(parents=True, exist_ok=True)

BEATS = [
    'Mara crosses the dry field toward the collapsed overpass.',
    'She climbs the fallen deck and finds the crushed bus.',
    'Inside the bus, a child’s drawing of the city before.',
    'Wind rises; the grass bends in waves around the pillars.',
    'She hears a radio crackle from the far end of the deck.',
    'A stranger in a red scarf watches her from the ridge.',
    'They meet halfway along the deck and trade water for a map.',
    'The map shows a second overpass, still standing.',
    'Night falls; they shelter under the deck by a small fire.',
    'Dawn: Mara walks on alone toward the standing overpass.',
]


def prompt(beat):
    return (
        'subject_definitions:\n<Subject 1> is Mara, a traveler in a weathered coat carrying a canvas satchel.\n'
        '@image20 is the environment: a collapsed concrete highway overpass in a sea of tall dry grass.\n'
        f'summary:\n{beat}\n'
        'retention_analysis:\n<Subject 1> keeps her coat, satchel and braid.\n'
        'detailed_description:\nWarm late-afternoon light, shallow depth of field.\n'
        f'[Shot 1] Wide: {beat}\n[Shot 2] Medium on <Subject 1>, wind in the grass.\n'
        'overall_soundscape:\nWind through dry grass, distant creaking metal.\n'
        'non_diegetic_music:\nSparse solo cello.\n'
    )


IDS = ['a1', 'b2', 'c3'] + [f'k{i}' for i in range(4, 11)]
STATE = {
    'version': 1,
    'prompt': 'Painterly anime, muted dusk palette.',
    'story': {
        'title': 'The overpass',
        'premise': 'Mara crosses a collapsed highway overpass and meets a stranger with a map.',
        'rules': 'Keep dusk light warm until Clip 9; night firelight in Clip 9.',
        'template': 'Short dramatic scene',
        'continuity_notes': (
            'Mara: weathered olive coat, canvas satchel, long dark braid.\n'
            'Stranger: red scarf, grey jacket.\n'
            'Place: collapsed overpass, dry grass, crushed bus under the deck.'
        ),
    },
    'boxes': [
        {
            'id': box_id,
            'frames': 48 + 24 * (i % 3),
            'exact': True,
            'beat': BEATS[i],
            'prompt': prompt(BEATS[i]),
            'seed': 610001 + i,
            'cut': i in (0, 5, 8),
            'memory': 'scene',
            'story_outdated': i == 3,
        }
        for i, box_id in enumerate(IDS)
    ],
}

LOAD_JS = r"""(state) => {
 editor.host.write(JSON.stringify(state));
 editor.load();
 editor.select(1);
 editor.inspectClip();
 studio.refresh();
}"""

with sync_playwright() as p:
    executable = os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE')
    chrome = Path('C:/Program Files/Google/Chrome/Application/chrome.exe')
    if not executable and chrome.is_file():
        executable = str(chrome)
    browser = p.chromium.launch(**({'executable_path': executable} if executable else {}), headless=True, args=['--disable-gpu'])
    page = browser.new_page(viewport=dict(width=1440, height=1000))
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
                body='export const api={apiURL:path=>path,addEventListener(){},fetchApi:async()=>({status:200,ok:true,json:async()=>({ok:true,revision:0,value:null,checkpoints:[],templates:[]})})};',
                content_type='text/javascript',
            )
        if path == '/view':
            movie = 'mp4' in request.request.url
            target = ROOT / ('tests/fixtures/video_layers/02a.mp4' if movie else '.tmp/studio-fixture-preview.png')
            if not target.is_file():
                if movie:
                    return request.abort()
                return request.fulfill(body=PIXEL_PNG, content_type='image/png')
            data = target.read_bytes()
            byte_range = request.request.headers.get('range', '') if movie else ''
            match = re.match(r'bytes=(\d+)-(\d*)', byte_range)
            if match:
                start = int(match[1])
                end = min(len(data) - 1, int(match[2]) if match[2] else len(data) - 1)
                return request.fulfill(status=206, body=data[start:end + 1], headers={'Content-Type': 'video/mp4', 'Accept-Ranges': 'bytes', 'Content-Range': f'bytes {start}-{end}/{len(data)}'})
            return request.fulfill(body=data, content_type='video/mp4' if movie else 'image/png')
        target = (ROOT / path.lstrip('/')).resolve()
        if ROOT in target.parents and target.is_file():
            return request.fulfill(body=target.read_bytes(), content_type='text/javascript')
        return request.abort()

    page.route('**/*', route)
    page.goto('https://h3c.test/fixture')
    page.wait_for_function('window.ready===true')
    page.evaluate('showStudio()')
    page.evaluate(LOAD_JS, STATE)

    overflow = {}

    def capture(name, tall=None):
        if tall:
            page.set_viewport_size(dict(width=page.viewport_size['width'], height=tall))
        page.evaluate('document.activeElement?.blur()')
        page.wait_for_timeout(120)
        page.screenshot(path=str(OUT / name), animations='disabled')
        spill = page.evaluate('''() => [...document.querySelectorAll('.h3cx-inspector, .h3m-drawer-body')].flatMap(pane => {
            if (!pane.offsetWidth) return [];
            const edge = pane.getBoundingClientRect().right - (pane.offsetWidth - pane.clientWidth);
            return [...pane.querySelectorAll('*')].filter(n => n.getClientRects().length && n.getBoundingClientRect().right > edge + 1)
              .filter(n => !n.parentElement || n.parentElement.getBoundingClientRect().right <= edge + 1)
              .slice(0, 6).map(n => `${n.tagName.toLowerCase()}.${[...n.classList].join('.')} +${Math.round(n.getBoundingClientRect().right - edge)}px`);
        })''')
        if spill:
            overflow[name] = spill
        for part, selector in (('inspector', '.h3cx-inspector'), ('center', '.h3cx-center')):
            node = page.locator(selector)
            if node.is_visible():
                node.screenshot(path=str(OUT / name.replace('.png', f'-{part}.png')), animations='disabled')
        if tall:
            page.set_viewport_size(dict(width=page.viewport_size['width'], height=1000))

    def tab(name):
        page.evaluate('studio.openDrawer(null); editor.inspectClip();')
        page.locator('.h3cx-inspector [role=tab]').filter(has_text=name).first.click()

    def drawer(key, expand=False):
        page.evaluate(f'studio.openDrawer("{key}", {{expand: {"true" if expand else "false"}}})')

    only = set(sys.argv[1:])
    shots = [
        ('write', lambda: tab('Write'), 1500),
        ('guides', lambda: tab('Guides'), 1500),
        ('takes', lambda: tab('Takes'), None),
        ('continuity', lambda: tab('Continuity'), 1500),
        ('media', lambda: drawer('media'), None),
        ('story', lambda: drawer('story'), 1500),
        ('story-expanded', lambda: drawer('story', expand=True), 1500),
        ('cast', lambda: drawer('cast'), None),
        ('audio', lambda: drawer('audio'), None),
        ('text', lambda: drawer('text'), None),
        ('stills', lambda: drawer('stills'), None),
        ('join', lambda: (page.evaluate('studio.openDrawer(null)'), page.locator('.h3m-seam-pill[data-box-id="b2"]').click()), None),
        ('project', lambda: (page.evaluate('studio.openDrawer(null)'), page.get_by_role('button', name='Project settings', exact=True).click()), None),
    ]
    for name, go, tall in shots:
        if only and name not in only:
            continue
        go()
        capture(f'{name}.png', tall)
        if name == 'project':
            page.keyboard.press('Escape')
    if not only:
        tab('Write')
        page.evaluate('editor.select(1); editor.inspectClip();')
        # Clip AI popover in Write tab
        page.locator('.h3ct-ai-menu > button').click()
        assert page.locator('.h3ct-ai-popover').get_by_role('button', name='Rewrite clip', exact=True).is_visible()
        page.locator('.h3ct-ai-menu > button').click()
        # Native Story drawer outline row click selects clip 4 (k4)
        drawer('story')
        page.locator('.h3sd-beat-num').nth(3).click()
        assert page.evaluate('editor.box().id') == 'k4'
        assert page.locator('.h3cx-inspector .h3ct-title').inner_text().startswith('Clip 4')
        page.evaluate('studio.openDrawer(null)')
    if not only or 'mobile' in only:
        page.set_viewport_size(dict(width=390, height=844))
        page.locator('.h3cx-mobile-nav').get_by_role('button', name='Clip', exact=True).click()
        capture('mobile-clip.png')
    assert not errors, errors
    print(json.dumps(dict(captures=len(list(OUT.glob('*.png'))), overflow=overflow, page_errors=errors), indent=1))
    browser.close()
