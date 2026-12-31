"""Capture every Studio surface with a linked Story, structured prompts and a long outline; no live services."""
from pathlib import Path
from urllib.parse import urlparse, unquote
from playwright.sync_api import sync_playwright
import ast
import json
import os
import re
import sys

sys.path.insert(0, str(Path(__file__).parent))
from studio_fixture import FIXTURE as BASE

ROOT = Path.cwd().resolve()
OUT = ROOT / '.impeccable' / 'audit'
tree = ast.parse((ROOT / 'tests/browser/reference_preparation.py').read_text())
SETUP = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == 'SETUP' for t in n.targets))
FIXTURE = BASE.replace('<head>', '<head><meta charset="utf-8">').replace("title:()=>'Video layers'", "title:()=>'The overpass'")
FIXTURE = FIXTURE.replace('host.sequenceName=', 'host.generationHistory=async()=>({ok:true,generations:[]});host.sequenceName=')
FIXTURE = FIXTURE.replace('const editor=new TimelineEditor(host);', SETUP + 'const editor=new TimelineEditor(host);')
OUT.mkdir(parents=True, exist_ok=True)

BEATS = ['Mara crosses the dry field toward the collapsed overpass.', 'She climbs the fallen deck and finds the crushed bus.',
         'Inside the bus, a child’s drawing of the city before.', 'Wind rises; the grass bends in waves around the pillars.',
         'She hears a radio crackle from the far end of the deck.', 'A stranger in a red scarf watches her from the ridge.',
         'They meet halfway along the deck and trade water for a map.', 'The map shows a second overpass, still standing.',
         'Night falls; they shelter under the deck by a small fire.', 'Dawn: Mara walks on alone toward the standing overpass.']


def prompt(i, beat):
    return (f"subject_definitions:\n<Subject 1> is Mara, a traveler in a weathered coat carrying a canvas satchel.\n"
            f"@image20 is the environment: a collapsed concrete highway overpass in a sea of tall dry grass.\n"
            f"summary:\n{beat}\n"
            f"retention_analysis:\n<Subject 1> keeps her coat, satchel and braid.\n"
            f"detailed_description:\nWarm late-afternoon light, 35mm, shallow depth of field.\n"
            f"[Shot 1] Wide: {beat}\n[Shot 2] Medium on <Subject 1>, wind in the grass.\n"
            f"overall_soundscape:\nWind through dry grass, distant creaking metal.\n"
            f"non_diegetic_music:\nSparse solo cello.\n")


IDS = ['a1', 'b2', 'c3'] + [f'k{i}' for i in range(4, 11)]
STATE = {'version': 1, 'prompt': 'Painterly anime, muted dusk palette.', 'boxes': [
    {'id': box_id, 'frames': 48 + 24 * (i % 3), 'exact': True, 'prompt': prompt(i, BEATS[i]), 'seed': 610001 + i,
     'cut': i in (0, 5, 8), 'memory': 'scene'} for i, box_id in enumerate(IDS)]}
STORY = {'title': 'The overpass', 'outline': [{'box': box_id, 'beat': BEATS[i]} for i, box_id in enumerate(IDS)],
         'sheet': 'Mara: weathered olive coat, canvas satchel, long dark braid.\nStranger: red scarf, grey jacket.\n'
                  'Place: collapsed overpass, dry grass, crushed bus under the deck.',
         'suggestions': [{'what': 'Stranger', 'boxes': ['k6', 'k7'], 'description': 'Red scarf, grey jacket.', 'why': 'Appears in two clips.'}],
         'notes': ['Clip 9 is a night scene; keep the fire as the only light.']}

STORY_JS = r"""async ([state, story]) => {
 const next = structuredClone(state);
 next.story = {
   title: story.title,
   premise: story.sheet,
   rules: story.notes.join(' '),
   template: '',
   idea_images: [],
   continuity_notes: story.notes.join('\n'),
 };
 next.boxes.forEach((b, i) => { b.beat = story.outline[i]?.beat ?? ''; });
 editor.host.storyClient = {
   getTemplates: async () => ({folder: '/templates', templates: [], examples: []}),
   loadSettings: async () => ({active_backend: 'comfy_node', settings: {preferred_backend: 'auto', base_url: '', model: ''}}),
 };
 editor.host.write(JSON.stringify(next)); editor.load();
 studio.showStory(editor.host);
 editor.select(1); editor.inspectClip(); studio.refresh();
}"""

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or
        'C:/Program Files/Google/Chrome/Application/chrome.exe', headless=True, args=['--disable-gpu'])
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
            return request.fulfill(body='export const api={apiURL:path=>path,addEventListener(){},fetchApi:async()=>({status:200,ok:true,json:async()=>({revision:0,value:null})})};', content_type='text/javascript')
        if path == '/view':
            movie = 'mp4' in request.request.url
            target = ROOT / ('tests/fixtures/video_layers/02a.mp4' if movie else '.tmp/studio-fixture-preview.png')
            if not target.is_file():
                return request.abort()
            data = target.read_bytes()
            byte_range = request.request.headers.get('range', '') if movie else ''
            match = re.match(r'bytes=(\d+)-(\d*)', byte_range)
            if match:
                start = int(match[1]); end = min(len(data) - 1, int(match[2]) if match[2] else len(data) - 1)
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
    page.evaluate(STORY_JS, [STATE, STORY])

    overflow = {}

    def capture(name, tall=None):
        if tall:
            page.set_viewport_size(dict(width=page.viewport_size['width'], height=tall))
        page.evaluate('document.activeElement?.blur()')
        page.wait_for_timeout(150)
        page.screenshot(path=str(OUT / name), animations='disabled')
        spill = page.evaluate('''() => [...document.querySelectorAll('.h3cx-inspector, .h3cx-focus-body')].flatMap(pane => {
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
        page.locator('.h3cx-inspector [role=tab]').filter(has_text=name).first.click()

    def run_accessibility_regressions():
        # 1. 1280x720 default track clamp, viewer height >= 360px, and manual splitter drag
        page.set_viewport_size(dict(width=1280, height=720))
        page.evaluate('studio.backToViewer?.(); studio.setTimelineExpanded(false); studio.layout.track = null; studio.applyLayout();')
        page.wait_for_timeout(150)
        layout_1280 = page.evaluate('''() => {
            const track = document.querySelector('.h3cx-track')?.getBoundingClientRect();
            const screen = document.querySelector('.h3cx-screen')?.getBoundingClientRect();
            return { trackH: track?.height ?? 0, screenH: screen?.height ?? 0 };
        }''')
        assert layout_1280['trackH'] <= 220.5, f"Expected .h3cx-track <= 220px at 1280x720, got {layout_1280}"
        assert layout_1280['screenH'] >= 360, f"Expected .h3cx-screen >= 360px at 1280x720, got {layout_1280}"

        splitter = page.locator('.h3cx-split-track').bounding_box()
        assert splitter is not None, 'Horizontal track splitter should be visible'
        sx = splitter['x'] + splitter['width'] / 2
        sy = splitter['y'] + splitter['height'] / 2
        page.mouse.move(sx, sy)
        page.mouse.down()
        page.mouse.move(sx, sy - 80, steps=6)
        page.mouse.up()
        page.wait_for_timeout(100)
        dragged = page.evaluate('''() => ({
            prop: document.querySelector('.h3cx-studio')?.style.getPropertyValue('--h3cx-track-h') || '',
            trackH: document.querySelector('.h3cx-track')?.getBoundingClientRect().height ?? 0,
        })''')
        assert dragged['prop'].endswith('px') and dragged['trackH'] >= layout_1280['trackH'] + 40, f"Splitter drag did not resize track: {dragged}"
        page.locator('.h3cx-split-track').dblclick()
        page.wait_for_timeout(100)

        # 2. Expanded Timeline target sizes >= 24x24px at 1440x900 and 1280x720
        page.evaluate('studio.setTimelineExpanded(true)')
        page.wait_for_timeout(200)
        for vw, vh in ((1440, 900), (1280, 720)):
            page.set_viewport_size(dict(width=vw, height=vh))
            page.wait_for_timeout(150)
            small_controls = page.evaluate('''() => {
                const root = document.querySelector('.h3cet-root');
                if (!root) return ['missing .h3cet-root'];
                const sel = 'button, input, select, textarea, a[href], [role="button"], [tabindex]:not([tabindex="-1"])';
                const bad = [];
                for (const el of root.querySelectorAll(sel)) {
                    const style = getComputedStyle(el);
                    if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) continue;
                    const rect = el.getBoundingClientRect();
                    if (rect.width === 0 || rect.height === 0) continue;
                    if (rect.width < 23.5 || rect.height < 23.5) {
                        bad.push(`${el.tagName.toLowerCase()}.${[...el.classList].join('.')} (${rect.width.toFixed(1)}x${rect.height.toFixed(1)})`);
                    }
                }
                return bad;
            }''')
            assert not small_controls, f"Controls below 24x24px at {vw}x{vh}: {small_controls}"

        # 3. Computed WCAG 2.2 AA contrast >= 4.5:1 for muted Expanded Timeline tokens
        contrast_results = page.evaluate('''() => {
            const parseRgba = (str) => {
                const m = String(str || '').match(/rgba?\\((\\d+),\\s*(\\d+),\\s*(\\d+)(?:,\\s*([\\d.]+))?\\)/);
                if (!m) return null;
                return { r: +m[1], g: +m[2], b: +m[3], a: m[4] === undefined ? 1 : +m[4] };
            };
            const relLum = ({ r, g, b }) => {
                const ch = [r, g, b].map((v) => {
                    const s = v / 255;
                    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
                });
                return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2];
            };
            const effectiveBg = (node) => {
                for (let cur = node; cur; cur = cur.parentElement) {
                    const c = parseRgba(getComputedStyle(cur).backgroundColor);
                    if (c && c.a > 0.85) return c;
                }
                return { r: 16, g: 19, b: 26, a: 1 };
            };
            const out = [];
            for (const sel of ['.h3cet-empty-lane-hint', '.h3cet-footer-hints', '.h3cet-rail-sub']) {
                const el = document.querySelector(sel);
                if (!el) { out.push({ sel, missing: true }); continue; }
                const fg = parseRgba(getComputedStyle(el).color);
                const bg = effectiveBg(el);
                const l1 = relLum(fg), l2 = relLum(bg);
                const ratio = (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
                out.push({ sel, ratio: Number(ratio.toFixed(2)) });
            }
            return out;
        }''')
        for item in contrast_results:
            assert not item.get('missing'), f"Missing contrast target: {item}"
            assert item['ratio'] >= 4.5, f"Contrast below 4.5:1: {item}"

        # 4 & 5. Floating Composer aria-modal, More drawer labels, Tab trap, and Escape focus restoration
        page.set_viewport_size(dict(width=1440, height=900))
        page.wait_for_timeout(120)
        prompt_cell = page.locator('.h3cet-prompt-cell').nth(1)
        prompt_cell.focus()
        prompt_cell.click()
        page.wait_for_timeout(120)
        composer = page.locator('.h3cet-composer')
        assert composer.is_visible(), 'Floating Composer should open when clicking a prompt cell'
        assert composer.get_attribute('role') == 'dialog'
        assert composer.get_attribute('aria-modal') == 'true'

        composer.locator('button', has_text='More').first.click()
        page.wait_for_timeout(100)
        drawer_labels = page.evaluate('''() => {
            const drawer = document.querySelector('[data-more-drawer]');
            if (!drawer) return null;
            const labelOf = (el) => {
                if (!el) return '';
                const aria = (el.getAttribute('aria-label') || '').trim();
                if (aria) return aria;
                if (el.id) {
                    const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
                    if (lbl) return lbl.textContent.trim();
                }
                const wrap = el.closest('label');
                return wrap ? wrap.textContent.trim() : '';
            };
            const seed = drawer.querySelector('[data-more-seed]');
            const note = drawer.querySelector('[data-more-join-note]');
            const frames = drawer.querySelector('[data-set-frames]');
            return {
                seed: labelOf(seed),
                note: labelOf(note),
                frames: labelOf(frames),
                framesPlaceholder: frames?.getAttribute('placeholder') || '',
            };
        }''')
        assert drawer_labels and drawer_labels['seed'] and drawer_labels['note'] and drawer_labels['frames'], f"Missing drawer labels: {drawer_labels}"
        assert drawer_labels['framesPlaceholder'], f"Frames input missing placeholder: {drawer_labels}"

        # Tab trap: Tab and Shift+Tab must keep focus inside .h3cet-composer
        for _ in range(35):
            page.keyboard.press('Tab')
            inside = page.evaluate('Boolean(document.querySelector(".h3cet-composer")?.contains(document.activeElement))')
            assert inside, 'Tab escaped .h3cet-composer'
        for _ in range(5):
            page.keyboard.press('Shift+Tab')
            inside = page.evaluate('Boolean(document.querySelector(".h3cet-composer")?.contains(document.activeElement))')
            assert inside, 'Shift+Tab escaped .h3cet-composer'

        # Escape restores focus to the triggering prompt cell (not BODY)
        page.keyboard.press('Escape')
        page.wait_for_timeout(100)
        assert not composer.is_visible(), 'Escape should close Floating Composer'
        restored_cell = page.evaluate('Boolean(document.activeElement?.classList?.contains("h3cet-prompt-cell"))')
        assert restored_cell, f"Expected focus on .h3cet-prompt-cell after Escape, got {page.evaluate('document.activeElement?.tagName + \".\" + document.activeElement?.className')}"

        # 6. .h3cx-focus overlay and 390x844 mobile .h3cx-inspector drawer focus handoff & restore
        page.evaluate('studio.setTimelineExpanded(false)')
        page.wait_for_timeout(120)
        story_tab = page.locator('#h3cx-tab-story')
        story_tab.focus()
        story_tab.click()
        page.wait_for_timeout(100)
        assert page.evaluate('Boolean(document.querySelector(".h3cx-focus")?.contains(document.activeElement))'), 'Opening Story focus overlay should move focus into .h3cx-focus'
        page.keyboard.press('Escape')
        page.wait_for_timeout(100)
        assert page.evaluate('document.activeElement?.id === "h3cx-tab-story"'), 'Closing Story focus overlay should restore focus to #h3cx-tab-story'

        page.set_viewport_size(dict(width=390, height=844))
        page.wait_for_timeout(150)
        clip_btn = page.locator('.h3cx-mobile-nav button', has_text='Clip').first
        clip_btn.focus()
        clip_btn.click()
        page.wait_for_timeout(120)
        assert page.evaluate('Boolean(document.querySelector(".h3cx-inspector")?.contains(document.activeElement))'), 'Opening mobile Clip drawer should move focus into .h3cx-inspector'
        page.keyboard.press('Escape')
        page.wait_for_timeout(120)
        assert page.evaluate('document.activeElement?.textContent?.trim() === "Clip"'), 'Closing mobile Clip drawer should restore focus to the Clip trigger button'
        page.set_viewport_size(dict(width=1440, height=1000))
        page.wait_for_timeout(100)

        # 7. Target sizes >= 24x24px for Clip Inspector, Bulk Inspector, Paste Dialog, Export Dialog, and Scene Map
        def check_min_targets(root_selector, label, control_selector='button, input, select, textarea, a[href], [role="button"], [tabindex]:not([tabindex="-1"])'):
            res = page.evaluate('''([rootSel, ctrlSel]) => {
                const root = document.querySelector(rootSel);
                if (!root) return { missing: true, count: 0, bad: [] };
                const bad = [];
                let count = 0;
                for (const el of root.querySelectorAll(ctrlSel)) {
                    const style = getComputedStyle(el);
                    if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) continue;
                    const rect = el.getBoundingClientRect();
                    if (rect.width === 0 || rect.height === 0) continue;
                    count += 1;
                    if (rect.width < 23.5 || rect.height < 23.5) {
                        bad.push(`${el.tagName.toLowerCase()}${el.type ? `[type=${el.type}]` : ''}.${[...el.classList].join('.')} (${rect.width.toFixed(1)}x${rect.height.toFixed(1)})`);
                    }
                }
                return { missing: false, count, bad };
            }''', [root_selector, control_selector])
            assert not res['missing'], f"{label}: missing container {root_selector}"
            assert res['count'] > 0, f"{label}: expected visible controls in {root_selector}"
            assert not res['bad'], f"{label} controls below 24x24px: {res['bad']}"
            return res['count']

        page.evaluate('studio.setPage("viewer"); studio.backToViewer?.(); editor.select(5); editor.inspectClip(); studio.refresh();')
        tab('Clip')
        page.evaluate('''() => {
            const d = document.querySelector(".h3cx-inspector .h3ct-revise-details");
            if (d) d.open = true;
            editor.joinSettings.set(true);
            editor.sceneField.hidden = false;
        }''')
        page.wait_for_timeout(120)
        clip_cb_count = check_min_targets('.h3cx-inspector', 'Clip Inspector checkboxes', 'input[type="checkbox"]')
        assert clip_cb_count >= 3, f"Expected >= 3 Clip Inspector checkboxes (New scene + AI revise), got {clip_cb_count}"
        page.evaluate('''() => {
            const d = document.querySelector(".h3cx-inspector .h3ct-revise-details");
            if (d) d.open = false;
            editor.renderPanel();
        }''')

        # Bulk Inspector (select clips 1 and 2, including mixed/indeterminate checkbox states)
        page.evaluate('''() => {
            editor.select(1);
            editor.selectedIds = new Set([editor.state.boxes[0].id, editor.state.boxes[1].id]);
            editor.renderPanel();
        }''')
        page.wait_for_timeout(120)
        bulk_cb_count = check_min_targets('.h3ct-bulk-panel', 'Bulk Inspector checkboxes', 'input[type="checkbox"]')

        # Paste Attributes Dialog (checkboxes + .h3cb-paste-link buttons)
        page.evaluate('''() => {
            editor.copyAttributes();
            window._pastePromise = editor.pasteAttributes();
        }''')
        page.wait_for_timeout(120)
        paste_ctrl_count = check_min_targets('.h3cb-paste-dialog[open]', 'Paste Attributes Dialog', 'input[type="checkbox"], button.h3cb-paste-link')
        page.keyboard.press('Escape')
        page.wait_for_timeout(100)
        page.evaluate('editor.clearSelection(); editor.select(1); editor.renderPanel();')
        page.wait_for_timeout(100)

        # Export Dialog checkboxes
        page.evaluate('studio.openExportDialog();')
        page.wait_for_timeout(120)
        export_cb_count = check_min_targets('.h3cx-export-dialog[open]', 'Export Dialog checkboxes', 'input[type="checkbox"]')
        page.evaluate('studio.closeExportDialog();')
        page.wait_for_timeout(100)

        # Scene Map Editor checkboxes (Legend + selected marker In legend)
        page.evaluate('''async () => {
            const { SceneMapEditor } = await import('/web/h3c_scene_map_editor.mjs');
            const host = document.createElement('div');
            host.id = 'h3c-audit-scene-map';
            host.style.cssText = 'position:fixed;inset:20px;z-index:2000;background:#15171c;';
            document.body.append(host);
            const mapEd = new SceneMapEditor({
                layout: JSON.stringify({
                    version: 1,
                    markers: [{ id: 'm1', label: 'Mara', icon: 'dot', color: '#e0352b', x: 0.5, y: 0.5, size: 1, legend: true }],
                    camera: { x: 0.2, y: 0.8, tx: 0.5, ty: 0.5, fov: 50, height: 1.6, label: 'Cam' },
                    legend: { show: true, position: 'top-left' },
                    scale: 1,
                }),
                image: '',
                onLayout: () => {},
                onImage: () => {},
                linked: () => false,
                api: { apiURL: p => p, fetchApi: async () => ({ ok: true, json: async () => [] }) },
            });
            host.append(mapEd.root);
            mapEd.select({ kind: 'marker', index: 0 });
            window._auditMapEd = mapEd;
        }''')
        page.wait_for_timeout(120)
        scene_map_cb_count = check_min_targets('#h3c-audit-scene-map .h3csm', 'Scene Map checkboxes', 'input[type="checkbox"]')
        assert scene_map_cb_count >= 2, f"Expected >= 2 Scene Map checkboxes (Legend + In legend), got {scene_map_cb_count}"
        page.evaluate('window._auditMapEd?.destroy?.(); document.getElementById("h3c-audit-scene-map")?.remove(); delete window._auditMapEd;')
        page.wait_for_timeout(100)

        return dict(
            layout_1280=layout_1280,
            contrast=contrast_results,
            drawer_labels=drawer_labels,
            target_counts=dict(
                clip_inspector_checkboxes=clip_cb_count,
                bulk_inspector_checkboxes=bulk_cb_count,
                paste_dialog_controls=paste_ctrl_count,
                export_dialog_checkboxes=export_cb_count,
                scene_map_checkboxes=scene_map_cb_count,
            ),
        )

    only = set(sys.argv[1:])
    a11y_report = None
    if not only or 'a11y' in only:
        a11y_report = run_accessibility_regressions()
    shots = [
        ('prompt', lambda: tab('Clip'), 1700),
        ('shots', lambda: tab('Still shots'), 1700),
        ('takes', lambda: tab('Takes'), None),
        ('settings', lambda: tab('Continuity'), 1700),
        ('story', lambda: page.get_by_role('tab', name='Story', exact=True).click(), 1700),
        ('story-outline', lambda: (page.get_by_role('tab', name='Story', exact=True).click(),
                                   page.locator('.h3cx-subtabs [role=tab]').filter(has_text='Outline').click()), None),
        ('story-continuity', lambda: (page.get_by_role('tab', name='Story', exact=True).click(),
                                      page.locator('.h3cx-subtabs [role=tab]').filter(has_text='Continuity').click()), None),
        ('story-saved', lambda: (page.get_by_role('tab', name='Story', exact=True).click(),
                                 page.locator('.h3cx-subtabs [role=tab]').filter(has_text='Checkpoints').click()), None),
        ('cast', lambda: page.get_by_role('tab', name='Cast', exact=True).click(), None),
        ('references', lambda: page.get_by_role('tab', name='References', exact=True).click(), None),
        ('references-characters', lambda: (page.get_by_role('tab', name='References', exact=True).click(),
                                           page.locator('.h3cr-tabs [role=tab]').filter(has_text='Characters').click()), None),
        ('project', lambda: page.get_by_role('button', name='Project settings', exact=True).click(), 1500),
    ]
    for name, go, tall in shots:
        if only and name not in only:
            continue
        go()
        capture(f'{name}.png', tall)
        if name.split('-')[0] in ('story', 'cast', 'references', 'project'):
            page.evaluate('studio.setPage("viewer");studio.backToViewer?.()')
    if not only:
        page.evaluate('studio.setPage("viewer");studio.backToViewer?.()')
        tab('Clip')
        revise = page.locator('.h3cx-inspector .h3ct-revise-details > summary')
        assert revise.is_visible(), 'Revise clip with AI sits in the clip prompt tab'
        page.get_by_role('tab', name='Story', exact=True).click()
        assert page.locator('.h3cx-story').get_by_role('button', name='Expand all clips', exact=True).is_visible()
        page.locator('.h3cx-subtabs [role=tab]').filter(has_text='Outline').click()
        page.locator('#h3cx-story-pane-outline button.h3cx-beat-num').nth(3).click()
        assert page.evaluate('editor.box().id') == 'k4'
        assert page.locator('.h3cx-inspector-title').inner_text() == 'Clip 4'
        page.evaluate('studio.setPage("viewer");studio.backToViewer?.()')
    if not only or 'mobile' in only:
        page.set_viewport_size(dict(width=390, height=844))
        page.get_by_role('button', name='Clip', exact=True).click()
        capture('mobile-clip.png')
    if not only or 'mobile' in only or 'shortcuts' in only:
        def inspect_shortcuts(scroll_top=0):
            return page.evaluate('''(scrollTop) => {
                const dlg = document.querySelector('dialog.h3cx-shortcuts');
                if (!dlg || !dlg.open) return { open: false };
                const header = dlg.querySelector('.h3cx-shortcuts-header');
                const body = dlg.querySelector('.h3cx-shortcuts-body');
                const grid = dlg.querySelector('.h3cx-shortcuts-grid');
                if (!header || !body || !grid) return { open: true, missingStructure: true };
                body.scrollTop = scrollTop;
                const rect = dlg.getBoundingClientRect();
                const headerRect = header.getBoundingClientRect();
                const bodyRect = body.getBoundingClientRect();
                const rows = [...dlg.querySelectorAll('.h3cx-shortcuts-row')];
                let clippedRows = 0;
                const orphanRows = [];
                const splitCombos = [];
                const misalignedSections = [];
                let minDescWidth = Infinity;
                for (const section of dlg.querySelectorAll('.h3cx-shortcuts-section')) {
                    const descLefts = [];
                    for (const row of section.querySelectorAll('.h3cx-shortcuts-row')) {
                        const rr = row.getBoundingClientRect();
                        if (rr.bottom > bodyRect.bottom + 1 || rr.top < bodyRect.top - 1) clippedRows += 1;
                        const dt = row.querySelector('.h3cx-shortcuts-keys');
                        const dd = row.querySelector('.h3cx-shortcuts-desc');
                        if (dd) {
                            const ddr = dd.getBoundingClientRect();
                            if (dt && window.innerWidth > 560) {
                                const dtr = dt.getBoundingClientRect();
                                if (ddr.top >= dtr.bottom - 1) {
                                    orphanRows.push(dd.innerText.trim());
                                }
                            }
                            descLefts.push(Math.round(ddr.left));
                            if (ddr.width < minDescWidth) minDescWidth = ddr.width;
                        }
                        for (const combo of row.querySelectorAll('.h3cx-shortcuts-combo')) {
                            const kbds = [...combo.querySelectorAll('kbd')];
                            if (kbds.length > 1) {
                                const tops = kbds.map(k => Math.round(k.getBoundingClientRect().top));
                                if (Math.max(...tops) - Math.min(...tops) > 4) {
                                    splitCombos.push(combo.innerText.trim());
                                }
                            }
                        }
                    }
                    if (descLefts.length > 1 && Math.max(...descLefts) - Math.min(...descLefts) > 1) {
                        misalignedSections.push({
                            cat: section.querySelector('.h3cx-shortcuts-cat')?.innerText?.trim() || '',
                            lefts: [...new Set(descLefts)],
                        });
                    }
                }
                const cols = getComputedStyle(grid).gridTemplateColumns.trim().split(/\\s+/).filter(Boolean).length;
                const dlgStyle = getComputedStyle(dlg);
                const bodyStyle = getComputedStyle(body);
                return {
                    open: true,
                    scrollWidth: dlg.scrollWidth,
                    clientWidth: dlg.clientWidth,
                    scrollHeight: dlg.scrollHeight,
                    clientHeight: dlg.clientHeight,
                    dlgScrollTop: Math.round(dlg.scrollTop),
                    dlgOverflowY: dlgStyle.overflowY,
                    bodyOverflowY: bodyStyle.overflowY,
                    bodyScrollWidth: body.scrollWidth,
                    bodyClientWidth: body.clientWidth,
                    bodyScrollHeight: body.scrollHeight,
                    bodyClientHeight: body.clientHeight,
                    bodyScrollTop: Math.round(body.scrollTop),
                    rectWidth: Math.round(rect.width * 10) / 10,
                    rectHeight: Math.round(rect.height * 10) / 10,
                    rectRight: Math.round(rect.right * 10) / 10,
                    headerTop: Math.round(headerRect.top * 10) / 10,
                    headerBottom: Math.round(headerRect.bottom * 10) / 10,
                    headerHeight: Math.round(headerRect.height * 10) / 10,
                    cols,
                    clippedRows,
                    orphanRows,
                    splitCombos,
                    misalignedSections,
                    minDescWidth: Number.isFinite(minDescWidth) ? Math.round(minDescWidth * 10) / 10 : null,
                };
            }''', scroll_top)

        page.set_viewport_size(dict(width=320, height=640))
        page.evaluate('studio.setShortcutMode("single", { announce: false }); studio.openShortcutsDialog()')
        page.wait_for_timeout(120)
        for mode in ('single', 'modifier'):
            page.evaluate('(m) => studio.setShortcutMode(m, { announce: false })', mode)
            page.wait_for_timeout(80)
            shortcuts_320 = inspect_shortcuts(0)
            assert shortcuts_320.get('open') and not shortcuts_320.get('missingStructure'), (
                f"Expected dialog.h3cx-shortcuts structure at 320x640 ({mode}): {shortcuts_320}"
            )
            assert shortcuts_320['scrollWidth'] <= shortcuts_320['clientWidth'], (
                f"dialog.h3cx-shortcuts horizontal overflow at 320x640 ({mode}): {shortcuts_320}"
            )
            assert shortcuts_320['bodyScrollWidth'] <= shortcuts_320['bodyClientWidth'], (
                f".h3cx-shortcuts-body horizontal overflow at 320x640 ({mode}): {shortcuts_320}"
            )
            assert shortcuts_320['rectRight'] <= 321, f"dialog.h3cx-shortcuts exceeds 320px viewport ({mode}): {shortcuts_320}"
            assert not shortcuts_320['splitCombos'], f"Multi-key combo split at 320x640 ({mode}): {shortcuts_320}"

        page.evaluate('studio.setShortcutMode("single", { announce: false })')
        page.set_viewport_size(dict(width=1440, height=900))
        page.wait_for_timeout(120)
        shortcuts_1440 = inspect_shortcuts(0)
        shortcuts_1440_scrolled = inspect_shortcuts(120)
        assert shortcuts_1440['cols'] >= 2, f"Expected multi-column shortcuts grid at 1440x900: {shortcuts_1440}"
        assert shortcuts_1440['scrollWidth'] <= shortcuts_1440['clientWidth'], (
            f"dialog.h3cx-shortcuts horizontal overflow at 1440x900: {shortcuts_1440}"
        )
        assert shortcuts_1440['bodyScrollWidth'] <= shortcuts_1440['bodyClientWidth'], (
            f".h3cx-shortcuts-body horizontal overflow at 1440x900: {shortcuts_1440}"
        )
        assert shortcuts_1440_scrolled['bodyScrollTop'] > 0, (
            f"Expected .h3cx-shortcuts-body to scroll unified command palette at 1440x900: {shortcuts_1440_scrolled}"
        )
        assert abs(shortcuts_1440_scrolled['headerTop'] - shortcuts_1440['headerTop']) <= 1 and abs(
            shortcuts_1440_scrolled['headerBottom'] - shortcuts_1440['headerBottom']
        ) <= 1, f"Expected pinned .h3cx-shortcuts-header at 1440x900: top={shortcuts_1440} scrolled={shortcuts_1440_scrolled}"
        assert not shortcuts_1440['orphanRows'], f"Wrapped orphan descriptions at 1440x900: {shortcuts_1440}"
        assert not shortcuts_1440['splitCombos'], f"Split key combos at 1440x900: {shortcuts_1440}"
        assert not shortcuts_1440['misalignedSections'], f"Misaligned description columns at 1440x900: {shortcuts_1440}"

        for vp_w, vp_h in ((1280, 720), (1024, 768)):
            page.set_viewport_size(dict(width=vp_w, height=vp_h))
            page.wait_for_timeout(120)
            top_state = inspect_shortcuts(0)
            scrolled_state = inspect_shortcuts(120)
            assert top_state['bodyScrollHeight'] > top_state['bodyClientHeight'], (
                f"Expected scrollable .h3cx-shortcuts-body at {vp_w}x{vp_h}: {top_state}"
            )
            assert scrolled_state['bodyScrollTop'] > 0, (
                f"Expected .h3cx-shortcuts-body to scroll at {vp_w}x{vp_h}: {scrolled_state}"
            )
            assert abs(scrolled_state['headerTop'] - top_state['headerTop']) <= 1 and abs(
                scrolled_state['headerBottom'] - top_state['headerBottom']
            ) <= 1, f"Expected pinned .h3cx-shortcuts-header at {vp_w}x{vp_h}: top={top_state} scrolled={scrolled_state}"
            assert not top_state['orphanRows'], f"Wrapped orphan descriptions at {vp_w}x{vp_h}: {top_state}"
            assert not top_state['splitCombos'], f"Split key combos at {vp_w}x{vp_h}: {top_state}"
            assert not top_state['misalignedSections'], f"Misaligned description columns at {vp_w}x{vp_h}: {top_state}"

        # Keyboard-only scrolling (WCAG 2.2 SC 2.1.1): Tab reaches .h3cx-shortcuts-body and ArrowDown/PageDown scrolls it
        page.set_viewport_size(dict(width=1280, height=720))
        page.wait_for_timeout(100)
        inspect_shortcuts(0)
        page.evaluate('document.querySelector("dialog.h3cx-shortcuts button")?.focus()')
        reached_body = False
        for _ in range(8):
            page.keyboard.press('Tab')
            if page.evaluate('Boolean(document.activeElement?.classList?.contains("h3cx-shortcuts-body"))'):
                reached_body = True
                break
        assert reached_body, 'Expected Tab to reach focusable .h3cx-shortcuts-body inside shortcuts dialog'
        page.keyboard.press('ArrowDown')
        page.wait_for_timeout(80)
        after_arrow = page.evaluate('Math.round(document.querySelector(".h3cx-shortcuts-body").scrollTop)')
        assert after_arrow > 0, f"Expected ArrowDown to scroll focused .h3cx-shortcuts-body, got scrollTop={after_arrow}"
        page.keyboard.press('PageDown')
        page.wait_for_timeout(80)
        after_pagedown = page.evaluate('Math.round(document.querySelector(".h3cx-shortcuts-body").scrollTop)')
        assert after_pagedown > after_arrow, (
            f"Expected PageDown to scroll focused .h3cx-shortcuts-body further: arrow={after_arrow}, pagedown={after_pagedown}"
        )

        # Narrow 2-column & stacked mobile widths (840x768, 481x720, 390x844): aligned columns, non-starved descriptions, compact header
        for vp_w, vp_h, min_expected_desc in ((840, 768, 160), (481, 720, 180), (390, 844, 180)):
            page.set_viewport_size(dict(width=vp_w, height=vp_h))
            page.wait_for_timeout(120)
            narrow_state = inspect_shortcuts(0)
            assert narrow_state['scrollWidth'] <= narrow_state['clientWidth'], (
                f"dialog.h3cx-shortcuts horizontal overflow at {vp_w}x{vp_h}: {narrow_state}"
            )
            assert narrow_state['bodyScrollWidth'] <= narrow_state['bodyClientWidth'], (
                f".h3cx-shortcuts-body horizontal overflow at {vp_w}x{vp_h}: {narrow_state}"
            )
            assert not narrow_state['orphanRows'], f"Wrapped orphan descriptions at {vp_w}x{vp_h}: {narrow_state}"
            assert not narrow_state['splitCombos'], f"Split key combos at {vp_w}x{vp_h}: {narrow_state}"
            assert not narrow_state['misalignedSections'], f"Misaligned description columns at {vp_w}x{vp_h}: {narrow_state}"
            assert (narrow_state['minDescWidth'] or 0) >= min_expected_desc, (
                f"Description column starved at {vp_w}x{vp_h}: {narrow_state}"
            )
            if vp_w <= 560:
                assert narrow_state['headerHeight'] <= 240, (
                    f"Shortcuts header too tall on narrow viewport {vp_w}x{vp_h}: {narrow_state}"
                )

        # Short-landscape viewports (<= 500px tightens header; <= 440px unpins to whole-dialog scroll)
        page.set_viewport_size(dict(width=800, height=480))
        page.wait_for_timeout(120)
        short_480 = inspect_shortcuts(0)
        assert short_480['bodyClientHeight'] >= 200, f"Expected generous body height at 800x480: {short_480}"
        page.set_viewport_size(dict(width=640, height=360))
        page.wait_for_timeout(120)
        short_360 = inspect_shortcuts(0)
        assert short_360['dlgOverflowY'] == 'auto' and short_360['bodyOverflowY'] == 'visible', (
            f"Expected unpinned whole-dialog scroll at 640x360: {short_360}"
        )
        assert short_360['scrollHeight'] > short_360['clientHeight'], (
            f"Expected scrollable dialog at 640x360: {short_360}"
        )

        # Theme token isolation: light ComfyUI --input-text must not darken dialog title on dark --h3c-surface
        theme_check = page.evaluate('''() => {
            const root = document.documentElement;
            const prev = root.style.getPropertyValue('--input-text');
            root.style.setProperty('--input-text', '#111111');
            const dlg = document.querySelector('dialog.h3cx-shortcuts');
            const title = dlg?.querySelector('#h3cx-shortcuts-title');
            const color = title ? getComputedStyle(title).color : '';
            if (prev) root.style.setProperty('--input-text', prev);
            else root.style.removeProperty('--input-text');
            return { color };
        }''')
        assert theme_check['color'] != 'rgb(17, 17, 17)', (
            f"Shortcuts title must use --h3c-text instead of ComfyUI --input-text: {theme_check}"
        )

        page.set_viewport_size(dict(width=1024, height=768))
        page.evaluate('studio.setShortcutMode("modifier", { announce: false })')
        page.wait_for_timeout(80)
        shortcuts_1024_mod = inspect_shortcuts(0)
        assert shortcuts_1024_mod['bodyScrollWidth'] <= shortcuts_1024_mod['bodyClientWidth'], (
            f".h3cx-shortcuts-body horizontal overflow at 1024x768 (modifier): {shortcuts_1024_mod}"
        )
        assert not shortcuts_1024_mod['orphanRows'], f"Wrapped orphan descriptions at 1024x768 (modifier): {shortcuts_1024_mod}"
        assert not shortcuts_1024_mod['splitCombos'], f"Split key combos at 1024x768 (modifier): {shortcuts_1024_mod}"
        assert not shortcuts_1024_mod['misalignedSections'], f"Misaligned description columns at 1024x768 (modifier): {shortcuts_1024_mod}"

        page.evaluate('studio.setShortcutMode("single", { announce: false })')
        page.set_viewport_size(dict(width=1280, height=800))
        page.wait_for_timeout(120)
        shortcuts_1280 = inspect_shortcuts(0)
        assert shortcuts_1280['cols'] >= 2, f"Expected multi-column shortcuts grid at 1280x800, got {shortcuts_1280}"
        page.evaluate('studio.closeShortcutsDialog()')
        page.wait_for_timeout(80)
    print(json.dumps(dict(captures=len(list(OUT.glob('*.png'))), overflow=overflow, page_errors=errors, a11y=a11y_report), indent=1))
    browser.close()
