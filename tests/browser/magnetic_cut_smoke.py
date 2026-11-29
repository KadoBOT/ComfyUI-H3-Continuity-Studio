"""Offline Playwright desktop & mobile smoke test for the Magnetic Cut Studio workspace.

Verifies real Chromium rendering at desktop (1440x900, 1280x720) and mobile (390x844, 844x390)
against mocked ComfyUI APIs — zero live server, zero GPU, zero external requests.
"""
import json
import os
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

from playwright.sync_api import sync_playwright

ROOT = Path.cwd().resolve()
OUT = ROOT / '.tmp'
OUT.mkdir(exist_ok=True)

FIXTURE = r'''<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{margin:0;background:#151518;color:#EAEAEF;font:14px system-ui,sans-serif}*{box-sizing:border-box}</style>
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
import {TimelineEditor} from '/web/h3c_timeline_editor.mjs';
import {Studio} from '/web/h3c_studio.mjs';
import {TimelineHistory} from '/web/h3c_history.mjs';
import {parseJSON, stringifyJSON} from '/web/h3c_project.mjs';
import {SHOT_FIELDS} from '/web/h3c_prompt_fields.mjs';

const PIXEL = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aWWQAAAAASUVORK5CYII=';
const INITIAL_PROMPT = [
  'subject_definitions:',
  '<Subject 1> is Mara in a weathered olive coat.',
  '',
  'detailed_description:',
  '[Shot 1] Wide dusk street under an elevated train.',
  'Shot size: Wide shot',
  'Camera position: Low angle',
  '',
  'overall_soundscape: Wind through wires.',
].join('\n');

const DOC = JSON.stringify({
  version: 1,
  prompt: 'Painterly 35mm dusk drama',
  story: {
    title: 'Magnetic Smoke',
    premise: 'Mara crosses a rainy platform to meet an old friend.',
    rules: 'Keep practical streetlamp lighting.',
    template: 'Short scene',
    continuity_notes: 'Mara keeps her olive coat and canvas satchel.',
  },
  audio_clips: [
    {
      slot: 'audio1',
      name: 'rain.wav',
      start: 0,
      source_start: 0,
      duration: 6,
      gain: 1,
      peaks: [0.2, 0.5, 0.8, 0.4, 0.6, 0.3, 0.7, 0.5],
      file: {filename: 'rain.wav', subfolder: '', type: 'input'},
    },
  ],
  boxes: [
    {
      id: 'a1', frames: 71, exact: true, seed: 101, cut: false,
      beat: 'Mara steps onto the rain-slick platform.',
      prompt: INITIAL_PROMPT,
      story_outdated: false,
      prompt_origin: 'manual',
    },
    {
      id: 'b2', frames: 71, exact: true, seed: 102, cut: true,
      beat: 'A train rumbles past; she spots the lantern.',
      prompt: 'detailed_description:\n[Shot 1] Medium shot on Mara turning toward the tracks.',
      story_outdated: true,
      prompt_origin: 'ai',
    },
    {
      id: 'c3', frames: 71, exact: true, seed: 103, cut: true,
      beat: 'She opens the satchel as the train clears.',
      prompt: 'detailed_description:\n[Shot 1] Close on her hands unbuckling the satchel.',
      story_outdated: false,
      prompt_origin: 'ai',
    },
  ],
});

const file = (name) => ({filename: name, subfolder: 'h3_continuity', type: 'output'});
const STATUS = {
  ok: true,
  message: '',
  boxes: [
    {id: 'a1', status: 'done', video: {file: file('a1.mp4'), frames: 71, fps: 24}},
    {id: 'b2', status: 'done', video: {file: file('b2.mp4'), frames: 71, fps: 24}},
    {id: 'c3', status: 'next'},
  ],
};

window.SHOT_FIELD_COUNT = SHOT_FIELDS.length;
window.showStudio = () => {
  let stored = DOC;
  const checkpoints = [
    {id: 'cp1', label: 'Before re-cut', created_at: '2026-11-29T10:00:00Z', clips: 3},
  ];
  const savedProjects = [
    {id: 'p1', title: 'Magnetic Smoke', sequence: 'magnetic_smoke', boxes: 3, updated: Math.floor(Date.now() / 1000) - 90},
    {id: 'p2', title: 'Harbor Fog', sequence: 'harbor_fog', boxes: 2, updated: Math.floor(Date.now() / 1000) - 7200},
  ];
  let activeProjectId = 'p1';
  let activeTitle = 'Magnetic Smoke';
  let activeSequence = 'magnetic_smoke';
  const host = {
    read: () => stored,
    write: (text) => { stored = text; },
    context: () => 39,
    settings: () => ({width: 512, height: 512, context_frames: 39}),
    connected: () => ({
      images: [{name: 'image1', title: 'Mara coat', description: 'Olive coat', file: {filename: 'mara.png', subfolder: '', type: 'input'}}],
      audios: [{name: 'audio1', title: 'Rain ambience', file: {filename: 'rain.wav', subfolder: '', type: 'input'}}],
      videos: [],
      video_audios: [],
    }),
    viewUrl: () => PIXEL,
    watch: () => ({running: false}),
    runningBox: () => null,
    title: () => activeTitle,
    sequenceName: () => activeSequence,
    titleOf: (id) => id,
    changed() {},
    story: () => null,
    node: {id: 1, widgets: [], inputs: []},
    hasVideo: () => true,
    queue: async () => {},
    prepareStillPrompts: async () => null,
    saved: {flush: async () => {}},
    projectStore: {
      get projectId() { return activeProjectId; },
      listProjects: async () => ({projects: savedProjects.map(p => ({...p}))}),
      loadProject: async () => ({project: {id: activeProjectId, revision: 1}, checkpoints}),
      deleteProject: async (id) => {
        const idx = savedProjects.findIndex(p => p.id === id);
        if (idx >= 0) savedProjects.splice(idx, 1);
        return {ok: true, id};
      },
      migrateLegacy: async () => ({imported: []}),
      listCheckpoints: async () => ({ok: true, checkpoints}),
      saveCheckpoint: async (label) => {
        const next = {id: 'cp2', label: label || 'Checkpoint', created_at: '2026-11-29T11:00:00Z', clips: 3};
        checkpoints.unshift(next);
        return {ok: true, checkpoint: next};
      },
      restoreCheckpoint: async () => ({ok: true}),
    },
    switchProject: async (id) => {
      const target = savedProjects.find(p => p.id === id);
      if (target) {
        activeProjectId = target.id;
        activeTitle = target.title || target.sequence;
        activeSequence = target.sequence;
        studio.onProjectSwitched();
      }
      return target;
    },
    createNewProject: async (title) => {
      const next = {id: 'p_new', title: title || 'Untitled story', sequence: 'story_new', boxes: 0, updated: Math.floor(Date.now() / 1000)};
      savedProjects.unshift(next);
      activeProjectId = next.id;
      activeTitle = title || next.sequence;
      activeSequence = next.sequence;
      studio.onProjectSwitched();
      return next;
    },
    storyClient: {
      getSettings: async () => ({
        ok: true,
        active_backend: 'comfy_node',
        settings: {preferred_backend: 'comfy_node', base_url: '', model: '', pictures: true, thinking: 'off'},
      }),
      saveSettings: async (settings) => ({ok: true, active_backend: settings.preferred_backend || 'comfy_node', settings}),
    },
  };
  const editor = new TimelineEditor(host);
  host.editor = editor;
  document.body.append(editor.root);
  host.history = new TimelineHistory({
    read: () => ({timeline: parseJSON(stored), settings: {}}),
    identity: () => 'magnetic-smoke',
    apply: (value) => { stored = stringifyJSON(value.timeline); editor.load(); },
    notify: () => {},
    group: () => null,
    flush: () => editor.flushTyping(),
  });
  host.undoStep = () => host.history.capture();
  const studio = new Studio();
  studio.open(host);
  editor.setStatus(STATUS);
  editor.select(0);
  editor.inspectClip();
  studio.refresh();
  Object.assign(window, {editor, studio, host, stored: () => JSON.parse(stored)});
  return true;
};
window.ready = true;
</script>
</body>
</html>'''


def launch_browser(p):
    executable = os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE')
    chrome = Path('C:/Program Files/Google/Chrome/Application/chrome.exe')
    if not executable and chrome.is_file():
        executable = str(chrome)
    return p.chromium.launch(
        **({'executable_path': executable} if executable else {}),
        headless=True,
        args=['--disable-gpu'],
    )


def install_routes(page):
    def route(request):
        path = unquote(urlparse(request.request.url).path)
        if path == '/fixture':
            return request.fulfill(body=FIXTURE, content_type='text/html')
        if path == '/scripts/app.js':
            return request.fulfill(body='export const app=window.fixtureApp;', content_type='text/javascript')
        if path == '/scripts/api.js':
            body = (
                'export const api={apiURL:p=>p,addEventListener(){},'
                'fetchApi:async(url)=>{'
                'if(url.includes("/h3c/story/settings"))return {status:200,ok:true,json:async()=>({ok:true,active_backend:"comfy_node",settings:{preferred_backend:"comfy_node",pictures:true,thinking:"off"}})};'
                'return {status:200,ok:true,json:async()=>({ok:true,revision:0,value:null,checkpoints:[],templates:[]})};'
                '}};'
            )
            return request.fulfill(body=body, content_type='text/javascript')
        target = (ROOT / path.lstrip('/')).resolve()
        if ROOT in target.parents and target.is_file():
            ctype = 'text/javascript' if target.suffix in ('.js', '.mjs') else 'application/octet-stream'
            return request.fulfill(body=target.read_bytes(), content_type=ctype)
        return request.abort()

    page.route('**/*', route)


def check_desktop(browser, width, height):
    page = browser.new_page(viewport={'width': width, 'height': height}, device_scale_factor=1)
    page_errors = []
    console_errors = []
    page.on('pageerror', lambda err: page_errors.append(str(err)))
    page.on('console', lambda msg: console_errors.append(msg.text) if msg.type == 'error' else None)
    page.set_default_timeout(10000)

    try:
        install_routes(page)
        page.goto('https://h3c.test/fixture')
        page.wait_for_function('window.ready === true')
        page.evaluate('showStudio()')
        page.wait_for_timeout(100)

        # 1. Zero horizontal overflow
        overflow = page.evaluate('() => ({scrollWidth: document.documentElement.scrollWidth, innerWidth: window.innerWidth})')
        assert overflow['scrollWidth'] <= overflow['innerWidth'], f'Desktop {width}x{height} horizontal overflow: {overflow}'

        # 2. Computed WCAG contrast checks for --h3m-ink-dim (#8C8C9E) on #1E1E22 and #151518 (>= 5.0:1)
        #    plus badge contrast check (.h3m-clip-story-badge >= 4.5:1)
        contrast = page.evaluate('''() => {
          const parseHex = (hex) => {
            const h = hex.trim().replace('#', '');
            return [0, 2, 4].map(i => parseInt(h.slice(i, i + 2), 16));
          };
          const parseRgb = (rgb) => {
            const m = rgb.match(/rgba?\\((\\d+),\\s*(\\d+),\\s*(\\d+)/);
            return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null;
          };
          const lum = ([r, g, b]) => {
            const c = [r, g, b].map(v => {
              const s = v / 255;
              return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
            });
            return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
          };
          const ratio = (c1, c2) => {
            const l1 = lum(c1), l2 = lum(c2);
            return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
          };
          const cs = getComputedStyle(document.documentElement);
          const inkDim = parseHex(cs.getPropertyValue('--h3m-ink-dim'));
          const surface = parseHex(cs.getPropertyValue('--h3m-surface'));
          const canvas = parseHex(cs.getPropertyValue('--h3m-canvas'));
          const badge = document.querySelector('.h3m-clip-story-badge');
          let badgeRatio = null;
          if (badge) {
            const bcs = getComputedStyle(badge);
            badgeRatio = ratio(parseRgb(bcs.color), parseRgb(bcs.backgroundColor));
          }
          return {
            inkDimOnSurface: Number(ratio(inkDim, surface).toFixed(2)),
            inkDimOnCanvas: Number(ratio(inkDim, canvas).toFixed(2)),
            badgeRatio: badgeRatio ? Number(badgeRatio.toFixed(2)) : null,
          };
        }''')
        assert contrast['inkDimOnSurface'] >= 5.0, f'inkDim on surface contrast < 5.0: {contrast}'
        assert contrast['inkDimOnCanvas'] >= 5.0, f'inkDim on canvas contrast < 5.0: {contrast}'
        assert contrast['badgeRatio'] is not None and contrast['badgeRatio'] >= 4.5, f'Story badge contrast < 4.5: {contrast}'

        # 3. Left Rail collapsed by default (width <= 60px) and drawer hidden
        rail_box = page.locator('.h3m-rail').bounding_box()
        assert rail_box is not None and rail_box['width'] <= 60, f'Expected rail <= 60px, got {rail_box}'
        assert page.locator('.h3m-drawer').is_hidden(), 'Drawer must be collapsed on initial load'

        # 4. Toggle all 6 Rail drawers while confirming Stage remains visible (width > 300)
        for key in ('media', 'story', 'cast', 'audio', 'text', 'stills'):
            btn = page.locator(f'.h3m-rail-btn[data-rail="{key}"]')
            btn.click()
            assert page.locator('.h3m-drawer').is_visible(), f'Drawer {key} did not open'
            stage_box = page.locator('.h3cx-stage').bounding_box()
            assert stage_box is not None and stage_box['width'] > 300 and stage_box['height'] > 100, (
                f'Stage shrunk or hidden with {key} drawer open at {width}x{height}: {stage_box}'
            )
            # Close drawer by clicking same rail button again
            btn.click()
            assert page.locator('.h3m-drawer').is_hidden(), f'Drawer {key} did not collapse'

        # 5. Flat 4-tab Clip Inspector
        tabs = page.locator('.h3cx-inspector .h3ct-panel-tabs [role="tab"]')
        tab_labels = [tabs.nth(i).inner_text().strip() for i in range(tabs.count())]
        assert tab_labels == ['Write', 'Guides', 'Takes', 'Continuity'], f'Unexpected inspector tabs: {tab_labels}'

        # 6. Expand Tier 1 + Tier 2 disclosure & verify all 5 Advanced MiniMax-H3 groups + 37 SHOT_FIELDS
        tier1 = page.locator('.h3pf-structured')
        assert not tier1.evaluate('el => el.open'), 'Tier 1 must start collapsed by default'
        tier1.locator('> summary').click()
        assert tier1.evaluate('el => el.open'), 'Tier 1 did not open'

        tier2 = page.locator('.h3pf-advanced')
        assert not tier2.evaluate('el => el.open'), 'Tier 2 must start collapsed by default'
        tier2.locator('> summary').click()
        assert tier2.evaluate('el => el.open'), 'Tier 2 did not open'

        group_keys = page.evaluate('() => [...document.querySelectorAll(".h3pf-adv-group")].map(d => d.dataset.group)')
        assert group_keys == [
            'action_timing', 'camera_optics', 'effects_lighting', 'acting_performance', 'continuity_analysis'
        ], f'Expected 5 advanced groups, got {group_keys}'

        # Open all 5 groups and confirm every field renders and Shot size/Camera position preserved
        for gk in group_keys:
            page.locator(f'.h3pf-adv-group[data-group="{gk}"] > summary').click()
        assert page.get_by_label('Shot 1 Shot size', exact=True).input_value() == 'Wide shot'
        assert page.get_by_label('Shot 1 Camera position', exact=True).input_value() == 'Low angle'
        assert page.locator('.h3pf-adv-group[data-group="continuity_analysis"]').get_by_role('button', name='Add summary', exact=True).is_visible()
        assert page.locator('.h3pf-adv-group[data-group="continuity_analysis"]').get_by_role('button', name='Add retention', exact=True).is_visible()
        rendered_shot_inputs = page.evaluate('''() => {
          const labels = [...document.querySelectorAll('.h3pf [aria-label^="Shot 1 "]')].map(el => el.getAttribute('aria-label'));
          return labels.length;
        }''')
        # 36 non-dialogue SHOT_FIELDS + Shot 1 description + Shot 1 dialogue (enabled when typed) => at least 37 Shot 1 controls
        assert rendered_shot_inputs >= 37, f'Expected >= 37 Shot 1 fields across 2-tier disclosure, got {rendered_shot_inputs}'

        # 7. ComboField custom text freedom + filtering + keyboard pick + Escape isolation
        style_input = page.get_by_label('Shot 1 Style', exact=True)
        style_input.scroll_into_view_if_needed()
        style_input.click()
        style_input.fill('hand-painted gouache with @image1 texture')
        style_input.press('Escape')
        assert page.locator('.h3cx-studio').is_visible(), 'Escape inside ComboField must not close Studio'
        assert style_input.input_value() == 'hand-painted gouache with @image1 texture'
        assert 'Style: hand-painted gouache with @image1 texture' in page.evaluate('stored().boxes[0].prompt')

        # Now filter and pick a preset by keyboard (ArrowDown + Enter)
        cam_input = page.get_by_label('Shot 1 Camera movement', exact=True)
        cam_input.scroll_into_view_if_needed()
        cam_input.click()
        cam_input.fill('push')
        cam_listbox_id = cam_input.get_attribute('aria-controls')
        assert page.locator(f'#{cam_listbox_id}').is_visible(), 'ComboField preset listbox did not open while filtering'
        cam_input.press('ArrowDown')
        cam_input.press('Enter')
        assert cam_input.input_value() == 'Slow push in', (
            f'Expected preset value "Slow push in", got {cam_input.input_value()!r}'
        )
        assert 'Slow push in' in page.evaluate('stored().boxes[0].prompt'), (
            f'Expected "Slow push in" to persist in stored().boxes[0].prompt, got {page.evaluate("stored().boxes[0].prompt")!r}'
        )
        assert page.locator(f'#{cam_listbox_id}').is_hidden(), 'ComboField listbox did not close after Enter pick'

        # 8. [+ Track ▾] menu visibility & unclipped check
        add_track_btn = page.locator('.h3m-add-track-btn')
        add_track_btn.click()
        track_menu = page.locator('.h3m-track-menu')
        assert track_menu.is_visible(), '[+ Track] menu did not open'
        menu_check = page.evaluate('''() => {
          const menu = document.querySelector('.h3m-track-menu');
          const m = menu.getBoundingClientRect();
          const items = [...menu.querySelectorAll('button')].map(b => {
            const r = b.getBoundingClientRect();
            return {
              text: b.textContent.trim(),
              width: r.width,
              height: r.height,
              inViewport: r.top >= 0 && r.left >= 0 && r.bottom <= window.innerHeight && r.right <= window.innerWidth,
            };
          });
          // Verify no ancestor with overflow != visible clips the menu vertically
          let clippedBy = null;
          let node = menu.parentElement;
          while (node && node !== document.body) {
            const cs = getComputedStyle(node);
            if (cs.overflowY === 'hidden' || cs.overflowY === 'clip' || cs.overflowY === 'auto' || cs.overflowY === 'scroll') {
              const nr = node.getBoundingClientRect();
              if (m.top < nr.top - 1 || m.bottom > nr.bottom + 1) {
                clippedBy = node.className || node.tagName;
                break;
              }
            }
            node = node.parentElement;
          }
          return {menu: {top: m.top, bottom: m.bottom, width: m.width, height: m.height}, items, clippedBy};
        }''')
        assert menu_check['clippedBy'] is None, f'[+ Track] menu is clipped by ancestor: {menu_check}'
        assert len(menu_check['items']) == 3 and all(i['inViewport'] and i['height'] >= 28 for i in menu_check['items']), (
            f'[+ Track] menu items not cleanly visible: {menu_check}'
        )
        # Close menu
        add_track_btn.click()
        assert track_menu.is_hidden()

        # 9. Zero-width Seam pill alignment against clip 2 + audio lane, and Seam pill click -> Join & Bridge inspector
        seam_geometry = page.evaluate('''() => {
          const anchor = document.querySelector('.h3m-seam-anchor[data-box-id="b2"]');
          const clip2 = document.querySelector('.h3ct-box[aria-label="Clip 2"], .h3ct-track-clip[aria-label="Clip 2"]');
          const audioClip = document.querySelector('.h3ct-audio-lane');
          if (!anchor || !clip2) return {missing: true};
          const a = anchor.getBoundingClientRect();
          const c = clip2.getBoundingClientRect();
          const track = clip2.parentElement.getBoundingClientRect();
          const audioRect = audioClip ? audioClip.getBoundingClientRect() : null;
          return {
            anchorWidth: a.width,
            boundaryDeltaPx: Math.abs(a.left - c.left),
            trackLeft: track.left,
            audioLeft: audioRect ? audioRect.left : null,
            audioDeltaPx: audioRect ? Math.abs(track.left - audioRect.left) : null,
          };
        }''')
        assert not seam_geometry.get('missing'), f'Seam anchor or clip 2 missing: {seam_geometry}'
        assert seam_geometry['anchorWidth'] == 0, f'Seam anchor must have 0px width, got {seam_geometry}'
        assert seam_geometry['boundaryDeltaPx'] <= 1.5, f'Seam anchor misaligned with clip 2: {seam_geometry}'
        assert seam_geometry['audioDeltaPx'] is not None, f'Audio lane missing for seam alignment check: {seam_geometry}'
        assert seam_geometry['audioDeltaPx'] <= 2.0, f'Audio lane misaligned with video track: {seam_geometry}'

        page.locator('.h3m-seam-pill[data-box-id="b2"]').click()
        assert page.locator('.h3ct-join-panel').is_visible(), 'Clicking Seam pill did not open Join & Bridge inspector'
        assert page.get_by_label('How this clip joins the clip before', exact=True).is_visible()
        assert page.get_by_label('Join note', exact=True).is_visible()

        # 10. Header Story/Project switcher opens unclipped, shows Active + inactive rows, and is mutually exclusive with Checkpoints
        project_trigger = page.locator('.h3m-project-trigger')
        project_trigger.click()
        project_popover = page.locator('.h3m-project-popover')
        assert project_popover.is_visible(), 'Header project switcher popover did not open'
        project_popover_check = page.evaluate('''() => {
          const pop = document.querySelector('.h3m-project-popover');
          const r = pop.getBoundingClientRect();
          const cs = getComputedStyle(pop);
          let clippedBy = null;
          let node = pop.parentElement;
          while (node && node !== document.body) {
            const ncs = getComputedStyle(node);
            if (['hidden', 'clip', 'auto', 'scroll'].includes(ncs.overflowY) || ['hidden', 'clip'].includes(ncs.overflowX)) {
              const nr = node.getBoundingClientRect();
              if (r.top < nr.top - 1 || r.bottom > nr.bottom + 1 || r.left < nr.left - 1 || r.right > nr.right + 1) {
                clippedBy = node.className || node.tagName;
                break;
              }
            }
            node = node.parentElement;
          }
          return {
            inViewport: r.top >= 0 && r.left >= 0 && r.bottom <= window.innerHeight && r.right <= window.innerWidth,
            clippedBy,
            borderTopWidth: cs.borderTopWidth,
            boxShadow: cs.boxShadow,
            rows: pop.querySelectorAll('.h3m-project-row').length,
            activeBadges: pop.querySelectorAll('.h3m-project-active-badge').length,
            scrollWidth: document.documentElement.scrollWidth,
            innerWidth: window.innerWidth,
          };
        }''')
        assert project_popover_check['inViewport'], f'Project popover outside viewport: {project_popover_check}'
        assert project_popover_check['clippedBy'] is None, f'Project popover clipped: {project_popover_check}'
        assert project_popover_check['borderTopWidth'] == '0px', f'Project popover must not use ghost-card border+shadow: {project_popover_check}'
        assert project_popover_check['rows'] == 2 and project_popover_check['activeBadges'] == 1, f'Unexpected project list: {project_popover_check}'
        assert project_popover_check['scrollWidth'] <= project_popover_check['innerWidth'], f'Horizontal overflow with project popover open: {project_popover_check}'

        # 10b. [Saved · Checkpoints ▾] popover opens cleanly and closes project switcher
        page.locator('.h3m-saved-trigger').click()
        assert project_popover.is_hidden(), 'Opening Checkpoints popover must close Project switcher'
        assert page.locator('.h3m-saved-popover').is_visible(), 'Checkpoints popover did not open'
        assert page.locator('.h3m-saved-popover').get_by_role('button', name='Save checkpoint…', exact=True).is_visible()
        page.locator('.h3m-saved-trigger').click()
        assert page.locator('.h3m-saved-popover').is_hidden()

        # 11. Project settings sheet opens cleanly
        page.get_by_role('button', name='Project settings', exact=True).click()
        assert page.locator('dialog.h3m-sheet[open]').is_visible(), 'Project settings sheet did not open'
        page.keyboard.press('Escape')
        assert page.locator('dialog.h3m-sheet[open]').count() == 0, 'Project settings sheet did not close on Escape'

        page.screenshot(path=str(OUT / f'magnetic-cut-desktop-{width}x{height}.png'), animations='disabled')
        assert not page_errors, f'Desktop {width}x{height} page errors: {page_errors}'
        assert not console_errors, f'Desktop {width}x{height} console errors: {console_errors}'
        return {
            'viewport': f'{width}x{height}',
            'contrast': contrast,
            'rail_width': rail_box['width'],
            'seam_geometry': seam_geometry,
            'rendered_shot_inputs': rendered_shot_inputs,
            'status': 'pass',
        }
    finally:
        page.close()


def check_mobile(browser, width, height):
    page = browser.new_page(viewport={'width': width, 'height': height}, device_scale_factor=1)
    page_errors = []
    console_errors = []
    page.on('pageerror', lambda err: page_errors.append(str(err)))
    page.on('console', lambda msg: console_errors.append(msg.text) if msg.type == 'error' else None)
    page.set_default_timeout(10000)

    try:
        install_routes(page)
        page.goto('https://h3c.test/fixture')
        page.wait_for_function('window.ready === true')
        page.evaluate('showStudio()')
        page.wait_for_timeout(100)

        # 1. 5-tab mobile bottom nav visible with exact labels
        nav = page.locator('.h3cx-mobile-nav')
        assert nav.is_visible(), f'Mobile 5-tab nav not visible at {width}x{height}'
        nav_buttons = nav.locator('button')
        nav_labels = [nav_buttons.nth(i).inner_text().strip() for i in range(nav_buttons.count())]
        assert nav_labels == ['Viewer', 'Clip', 'Media', 'Timeline', 'More'], f'Unexpected mobile nav tabs: {nav_labels}'

        # 2. Walk every mobile tab: verify zero horizontal overflow and >= 44px touch targets on visible buttons
        page_reports = {}
        for tab_name in ('Viewer', 'Clip', 'Media', 'Timeline', 'More'):
            nav.get_by_role('button', name=tab_name, exact=True).click()
            page.wait_for_timeout(80)
            metrics = page.evaluate('''() => {
              const scrollWidth = document.documentElement.scrollWidth;
              const innerWidth = window.innerWidth;
              const smallButtons = [];
              for (const btn of document.querySelectorAll('.h3cx-studio button')) {
                if (btn.closest('[hidden]')) continue;
                if (btn.getAttribute('aria-hidden') === 'true') continue;
                // Guide markers (4px top bar) and Seam pills (28px visual + 44px ::after hit zone) are exempt
                if (btn.classList.contains('h3m-guide-bar') || btn.classList.contains('h3m-seam-pill')) continue;
                const r = btn.getBoundingClientRect();
                if (r.width === 0 || r.height === 0) continue;
                if (r.height < 43.5) {
                  smallButtons.push({
                    text: (btn.innerText || btn.getAttribute('aria-label') || btn.className).trim().slice(0, 40),
                    className: btn.className,
                    width: Number(r.width.toFixed(1)),
                    height: Number(r.height.toFixed(1)),
                  });
                }
              }
              return {scrollWidth, innerWidth, smallButtons};
            }''')
            assert metrics['scrollWidth'] <= metrics['innerWidth'], (
                f'Mobile {width}x{height} tab {tab_name} horizontal overflow: {metrics}'
            )
            assert not metrics['smallButtons'], (
                f'Mobile {width}x{height} tab {tab_name} has buttons < 44px: {metrics["smallButtons"]}'
            )
            page_reports[tab_name] = {'overflow': False, 'small_buttons': 0}

        # Verify More tab gives reachability to Story, Cast, Audio, Text, Stills, and Project settings
        more_pane = page.locator('.h3cx-mobile-more')
        assert more_pane.is_visible()
        for needed in ('Story', 'Cast', 'Audio', 'Text', 'Stills', 'Project settings'):
            assert more_pane.get_by_role('button', name=needed, exact=True).is_visible(), (
                f'Mobile More pane missing {needed} button at {width}x{height}'
            )

        # Verify mobile header Story/Project switcher opens unclipped with >= 44px touch targets and zero overflow
        page.locator('.h3m-project-trigger').click()
        page.wait_for_timeout(80)
        mobile_pop = page.evaluate('''() => {
          const pop = document.querySelector('.h3m-project-popover');
          const r = pop.getBoundingClientRect();
          const small = [];
          for (const btn of pop.querySelectorAll('button')) {
            if (btn.closest('[hidden]')) continue;
            const br = btn.getBoundingClientRect();
            if (br.width > 0 && br.height > 0 && br.height < 43.5) {
              small.push({text: btn.innerText.trim(), height: Number(br.height.toFixed(1))});
            }
          }
          return {
            visible: !pop.hidden && r.width > 0 && r.height > 0,
            inViewport: r.left >= 0 && r.right <= window.innerWidth + 1 && r.top >= 0 && r.bottom <= window.innerHeight + 1,
            scrollWidth: document.documentElement.scrollWidth,
            innerWidth: window.innerWidth,
            small,
          };
        }''')
        assert mobile_pop['visible'] and mobile_pop['inViewport'], f'Mobile {width}x{height} project popover clipped: {mobile_pop}'
        assert mobile_pop['scrollWidth'] <= mobile_pop['innerWidth'], f'Mobile {width}x{height} project popover overflow: {mobile_pop}'
        assert not mobile_pop['small'], f'Mobile {width}x{height} project popover buttons < 44px: {mobile_pop}'
        page.keyboard.press('Escape')
        assert page.locator('.h3m-project-popover').is_hidden(), 'Mobile project popover did not close on Escape'

        page.screenshot(path=str(OUT / f'magnetic-cut-mobile-{width}x{height}.png'), animations='disabled')
        assert not page_errors, f'Mobile {width}x{height} page errors: {page_errors}'
        assert not console_errors, f'Mobile {width}x{height} console errors: {console_errors}'
        return {
            'viewport': f'{width}x{height}',
            'tabs': nav_labels,
            'pages': page_reports,
            'status': 'pass',
        }
    finally:
        page.close()


def main():
    results = []
    with sync_playwright() as p:
        browser = launch_browser(p)
        try:
            for w, h in ((1440, 900), (1280, 720)):
                results.append(check_desktop(browser, w, h))
            for w, h in ((390, 844), (844, 390)):
                results.append(check_mobile(browser, w, h))
        finally:
            browser.close()
    print(json.dumps(results, indent=2))
    print('pass')


if __name__ == '__main__':
    try:
        main()
    except AssertionError as exc:
        print(f'FAIL: {exc}', file=sys.stderr)
        sys.exit(1)
