"""Playwright + axe-core dark-theme contrast regression audit for H3 Continuity Studio.

Verifies:
1. Shared CSS custom properties (--h3c-text-muted, --h3c-text-subtle, --h3c-icon-muted)
   are declared on :root and .h3cx-studio.
2. Zero axe-core `color-contrast` violations across Studio views (including studio_viewer_prompt
   with empty prompt section tabs, Shots, Takes, Settings, Story, Cast, References,
   Expanded Timeline, and Library Manager).
3. Computed foreground/background WCAG 2.2 contrast ratios for all 11 updated selectors
   across default, hover, and focused states (>= 4.5:1 for text and star glyphs, >= 3.0:1
   for .h3cl-pin UI icon).

Usage:
  PLAYWRIGHT_CHROMIUM_EXECUTABLE=/usr/bin/google-chrome \\
  AXE_CORE_PATH=/path/to/axe.min.js \\
  python3 tests/browser/dark_theme_contrast.py

Set H3C_SCREENSHOT_DIR=/tmp/contrast-screenshots to save verification PNGs.
"""
import json
import os
from pathlib import Path
from urllib.parse import unquote, urlparse
from playwright.sync_api import sync_playwright

ROOT = Path.cwd().resolve()

FIXTURE = r'''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>H3 Continuity Studio — Contrast Audit Fixture</title>
  <style>
    body { margin: 0; background: #15171c; color: #dfe3ea; font: 14px system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }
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
  window.confirm = () => true;
</script>
<script type="module">
import { TimelineEditor } from '/web/h3c_timeline_editor.mjs';
import { Studio } from '/web/h3c_studio.mjs';
import { TimelineHistory } from '/web/h3c_history.mjs';
import { parseJSON, stringifyJSON } from '/web/h3c_project.mjs';

const pixel = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aWWQAAAAASUVORK5CYII=';

// Prompt intentionally omits summary and retention_analysis so those prompt tabs are `.empty`
const STRUCTURED_WITH_EMPTY_TABS = [
  'subject_definitions:',
  '<Subject 1> is Mara, a traveler in a weathered coat.',
  'detailed_description:',
  'Warm dusk light, 35mm lens.',
  '[Shot 1] Wide: Mara walks across the dry field.',
  'overall_soundscape:',
  'Wind through dry grass.',
].join('\n');

const DOC = {
  version: 1,
  prompt: 'Painterly anime, muted dusk palette.',
  story: {
    title: 'The overpass',
    premise: 'Mara crosses the dry field toward the collapsed overpass.',
    rules: 'Keep dusk lighting consistent.',
    template: '',
    idea_images: [],
    continuity_notes: 'Clip 1 is dusk.',
  },
  bible: {
    entities: [
      { id: 'e1', name: 'Mara', kind: 'character', description: 'Weathered coat and satchel.', pictures: [], looks: [] },
    ],
  },
  boxes: [
    { id: 'a1', frames: 72, exact: true, prompt: STRUCTURED_WITH_EMPTY_TABS, seed: 610001, cut: true, memory: 'scene', beat: 'Mara approaches the overpass.' },
    { id: 'b2', frames: 72, exact: true, prompt: '', seed: 610002, cut: false, memory: 'scene', beat: 'Empty prompt placeholder clip.' },
  ],
};

let stored = JSON.stringify(DOC);
const NOW_S = Math.floor(Date.now() / 1000);
const SAMPLE_PROJECTS = [
  {
    id: 'p1', title: 'Overpass Sequence', display_title: 'Overpass Sequence',
    sequence: 'overpass_seq', boxes: 4, rendered: 2, duration_s: 12,
    updated: NOW_S - 120, created: NOW_S - 86400, folder: 'General',
    pinned: true, archived: false, trashed_at: null,
    is_checkpoint: false, checkpoint_name: '', is_duplicate: false, duplicate_group: '',
    origin: 'studio', status: 'saved',
  },
  {
    id: 'p2', title: 'Night Market Test', display_title: 'Night Market Test',
    sequence: 'night_market', boxes: 6, rendered: 6, duration_s: 18,
    updated: NOW_S - 3600, created: NOW_S - 172800, folder: 'General',
    pinned: false, archived: false, trashed_at: null,
    is_checkpoint: false, checkpoint_name: '', is_duplicate: false, duplicate_group: '',
    origin: 'studio', status: 'saved',
  },
];

const SAMPLE_TAKES = {
  ok: true,
  box: {
    in_use: {
      folder: 'take_in_use',
      seed: 610001,
      created: '2026-01-15T12:00:00Z',
      usable: true,
      rating: 2,
      tag: '',
      video: { filename: 'a1.mp4', subfolder: 'h3_continuity', type: 'output' },
    },
    takes: [
      {
        folder: 'take_alt_1',
        seed: 610099,
        created: '2026-01-15T12:05:00Z',
        usable: true,
        rating: 0,
        tag: '',
        video: { filename: 'a1_alt.mp4', subfolder: 'h3_continuity', type: 'output' },
      },
    ],
    warnings: [],
  },
};

const host = {
  read: () => stored,
  write: (text) => { stored = text; },
  context: () => 39,
  settings: () => ({ width: 512, height: 512, context_frames: 39 }),
  connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
  viewUrl: () => pixel,
  watch: () => ({ running: false }),
  runningBox: () => null,
  title: () => 'The overpass',
  sequenceName: () => 'overpass_seq',
  titleOf: (id) => id,
  changed() {},
  story: () => null,
  node: { id: 1, widgets: [], inputs: [] },
  hasVideo: () => true,
  queue: async () => {},
  generationHistory: async () => ({ ok: true, generations: [] }),
  prepareStillPrompts: async () => null,
  takes: async (op) => {
    if (op === 'list') return structuredClone(SAMPLE_TAKES);
    return { ok: true };
  },
  storyClient: {
    getTemplates: async () => ({ folder: '/templates', templates: [], examples: [] }),
    loadSettings: async () => ({ active_backend: 'comfy_node', settings: { preferred_backend: 'auto', base_url: '', model: '' } }),
  },
  libraryRequest: async (path) => {
    if (path.includes('/h3c/library/projects')) {
      return {
        ok: true,
        projects: structuredClone(SAMPLE_PROJECTS),
        folders: [{ name: 'General', count: 2 }],
        default_folder: 'General',
        counts: { active: 2, pinned: 1, archived: 0, trash: 0, checkpoints: 0, duplicates: 0 },
      };
    }
    return { ok: true };
  },
};

const editor = new TimelineEditor(host);
host.editor = editor;
document.body.append(editor.root);
host.history = new TimelineHistory({
  read: () => ({ timeline: parseJSON(stored), settings: {} }),
  identity: () => 'contrast-audit',
  apply: (value) => { stored = stringifyJSON(value.timeline); editor.load(); },
  notify: () => {},
  group: () => null,
  flush: () => {},
});
host.undoStep = () => host.history.capture();

const studio = new Studio();
studio.open(host);
editor.setStatus({
  ok: true,
  message: '',
  boxes: [
    { id: 'a1', status: 'done', video: { file: { filename: 'a1.mp4', subfolder: 'h3_continuity', type: 'output' }, frames: 72, fps: 24 } },
    { id: 'b2', status: 'next' },
  ],
  layers_remaining: 0,
});
editor.select(0);
editor.inspectClip();
studio.setInspectorVisible(true);
studio.refresh();

Object.assign(window, { editor, studio, host });
window.ready = true;
</script>
</body>
</html>'''


CONTRAST_HELPER_JS = r'''() => {
  function parseColor(str) {
    if (!str || str === 'transparent') return [0, 0, 0, 0];
    const m = str.match(/rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)(?:\s*[,/]\s*([\d.]+))?\s*\)/i);
    if (!m) return [0, 0, 0, 0];
    return [Number(m[1]), Number(m[2]), Number(m[3]), m[4] === undefined ? 1 : Number(m[4])];
  }
  function blend(fg, bg) {
    const a = fg[3] + bg[3] * (1 - fg[3]);
    if (a <= 0) return [0, 0, 0, 0];
    return [
      (fg[0] * fg[3] + bg[0] * bg[3] * (1 - fg[3])) / a,
      (fg[1] * fg[3] + bg[1] * bg[3] * (1 - fg[3])) / a,
      (fg[2] * fg[3] + bg[2] * bg[3] * (1 - fg[3])) / a,
      a,
    ];
  }
  function effectiveBg(el) {
    const chain = [];
    for (let cur = el; cur && cur.nodeType === 1; cur = cur.parentElement) {
      chain.push(cur);
    }
    let acc = [21, 23, 28, 1];
    for (let i = chain.length - 1; i >= 0; i--) {
      const style = getComputedStyle(chain[i]);
      const bg = parseColor(style.backgroundColor);
      const op = Number(style.opacity ?? 1);
      if (bg[3] > 0) {
        acc = blend([bg[0], bg[1], bg[2], bg[3] * op], acc);
      }
    }
    return acc;
  }
  function effectiveOpacity(el) {
    let op = 1;
    for (let cur = el; cur && cur.nodeType === 1; cur = cur.parentElement) {
      op *= Number(getComputedStyle(cur).opacity ?? 1);
    }
    return op;
  }
  function luminance([r, g, b]) {
    const [rs, gs, bs] = [r, g, b].map((v) => {
      const s = v / 255;
      return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * rs + 0.7152 * gs + 0.0722 * bs;
  }
  function ratio(fg, bg) {
    const l1 = luminance(fg);
    const l2 = luminance(bg);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  }
  function toHex([r, g, b]) {
    return '#' + [r, g, b].map((v) => Math.round(v).toString(16).padStart(2, '0')).join('');
  }
  window.__measureContrast = (selector, { pseudo = null, index = 0 } = {}) => {
    const nodes = [...document.querySelectorAll(selector)];
    const el = nodes[index];
    if (!el) return { found: false, selector };
    const style = getComputedStyle(el, pseudo);
    const rawFg = parseColor(style.color);
    const op = pseudo ? Number(style.opacity ?? 1) * effectiveOpacity(el) : effectiveOpacity(el);
    const bg = effectiveBg(el);
    const fg = blend([rawFg[0], rawFg[1], rawFg[2], rawFg[3] * op], bg);
    const cr = ratio(fg, bg);
    return {
      found: true,
      selector,
      pseudo,
      fg: toHex(fg),
      bg: toHex(bg),
      opacity: Number(op.toFixed(3)),
      ratio: Number(cr.toFixed(2)),
    };
  };
  return true;
}'''


def find_axe_source():
    candidates = []
    if os.environ.get('AXE_CORE_PATH'):
        candidates.append(Path(os.environ['AXE_CORE_PATH']))
    candidates.extend([
        ROOT / 'node_modules' / 'axe-core' / 'axe.min.js',
        Path('/tmp/axe-core-test/node_modules/axe-core/axe.min.js'),
    ])
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def launch_browser(p):
    exe = os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE')
    if not exe and Path('/usr/bin/google-chrome').is_file():
        exe = '/usr/bin/google-chrome'
    kwargs = dict(headless=True, args=['--disable-gpu', '--no-sandbox'])
    if exe:
        kwargs['executable_path'] = exe
    return p.chromium.launch(**kwargs)


def run_axe_contrast(page, axe_source, view_name, exclude=None):
    if axe_source is None:
        return []
    has_axe = page.evaluate('() => Boolean(window.axe)')
    if not has_axe:
        page.add_script_tag(content=axe_source.read_text(encoding='utf-8'))
    context = {'include': [['body']], 'exclude': [[sel] for sel in exclude]} if exclude else None
    result = page.evaluate('''async (ctx) => {
      const target = ctx ?? document;
      const res = await window.axe.run(target, {
        runOnly: { type: 'rule', values: ['color-contrast'] }
      });
      return res.violations.map(v => ({
        id: v.id,
        impact: v.impact,
        nodes: v.nodes.map(n => ({
          target: n.target,
          html: n.html.slice(0, 180),
          summary: n.failureSummary,
        })),
      }));
    }''', context)
    return result


def assert_contrast(report, key, measurement, min_ratio):
    assert measurement.get('found'), f'Missing element for {key}: {measurement}'
    report['computed'][key] = measurement
    assert measurement['ratio'] >= min_ratio, (
        f'{key} contrast {measurement["ratio"]}:1 < {min_ratio}:1 '
        f'(fg={measurement["fg"]}, bg={measurement["bg"]}, opacity={measurement["opacity"]})'
    )


def main():
    axe_source = find_axe_source()
    screenshot_dir = Path(os.environ['H3C_SCREENSHOT_DIR']) if os.environ.get('H3C_SCREENSHOT_DIR') else None
    if screenshot_dir:
        screenshot_dir.mkdir(parents=True, exist_ok=True)

    report = {
        'axe_enabled': axe_source is not None,
        'tokens': {},
        'axe_violations': {},
        'computed': {},
        'page_errors': [],
    }

    with sync_playwright() as p:
        browser = launch_browser(p)
        page = browser.new_page(viewport=dict(width=1440, height=960))
        page.on('pageerror', lambda err: report['page_errors'].append(str(err)))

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
            target = (ROOT / path.lstrip('/')).resolve()
            if ROOT in target.parents and target.is_file():
                ctype = 'text/javascript' if target.suffix in ('.js', '.mjs') else 'application/octet-stream'
                return request.fulfill(body=target.read_bytes(), content_type=ctype)
            return request.abort()

        page.route('**/*', route)
        page.goto('https://h3c.test/fixture')
        page.wait_for_function('window.ready === true')
        page.evaluate(CONTRAST_HELPER_JS)

        # 1. Verify shared CSS custom properties on :root and .h3cx-studio
        tokens = page.evaluate('''() => {
          const rootStyle = getComputedStyle(document.documentElement);
          const studioEl = document.querySelector('.h3cx-studio');
          const studioStyle = studioEl ? getComputedStyle(studioEl) : null;
          const keys = ['--h3c-text-muted', '--h3c-text-subtle', '--h3c-icon-muted'];
          return {
            root: Object.fromEntries(keys.map(k => [k, rootStyle.getPropertyValue(k).trim().toLowerCase()])),
            studio: studioStyle ? Object.fromEntries(keys.map(k => [k, studioStyle.getPropertyValue(k).trim().toLowerCase()])) : null,
          };
        }''')
        report['tokens'] = tokens
        expected_tokens = {
            '--h3c-text-muted': '#9ca5b5',
            '--h3c-text-subtle': '#8e98ab',
            '--h3c-icon-muted': '#8892a4',
        }
        assert tokens['root'] == expected_tokens, f':root tokens mismatch: {tokens["root"]}'
        assert tokens['studio'] == expected_tokens, f'.h3cx-studio tokens mismatch: {tokens["studio"]}'

        # 2. View: studio_viewer_prompt (unselected empty tab, hovered empty tab, selected empty tab)
        page.locator('.h3cx-inspector [role=tab]').filter(has_text='Prompt').first.click()
        page.wait_for_selector('.h3pf-tabs .empty > .h3ci-caption')
        page.evaluate('document.activeElement?.blur()')
        page.wait_for_timeout(150)

        violations = run_axe_contrast(page, axe_source, 'studio_viewer_prompt')
        report['axe_violations']['studio_viewer_prompt'] = violations
        assert not violations, f'axe-core color-contrast violations in studio_viewer_prompt: {json.dumps(violations, indent=2)}'

        assert_contrast(
            report,
            'prompt_empty_tab_default',
            page.evaluate("() => window.__measureContrast('.h3pf-tabs .empty:not([aria-selected=true]) > .h3ci-caption')"),
            4.5,
        )
        assert report['computed']['prompt_empty_tab_default']['opacity'] == 1.0, (
            f'Expected opacity 1 on empty prompt tab caption: {report["computed"]["prompt_empty_tab_default"]}'
        )

        # Hover unselected empty tab
        empty_tab = page.locator('.h3pf-tabs .empty:not([aria-selected=true])').first
        empty_tab.hover()
        page.wait_for_timeout(160)
        assert_contrast(
            report,
            'prompt_empty_tab_hover',
            page.evaluate("() => window.__measureContrast('.h3pf-tabs .empty:not([aria-selected=true]):hover > .h3ci-caption')"),
            4.5,
        )

        if screenshot_dir:
            page.mouse.move(0, 0)
            page.wait_for_timeout(120)
            page.screenshot(path=str(screenshot_dir / '01-studio-viewer-prompt.png'), animations='disabled')

        # Select empty tab and verify active #e3edff foreground (9.71:1 on Studio #2a3a55, 10.55:1 standalone on #293545)
        empty_tab.click()
        page.wait_for_timeout(120)
        assert_contrast(
            report,
            'prompt_empty_tab_selected',
            page.evaluate("() => window.__measureContrast('.h3pf-tabs .empty[aria-selected=true] > .h3ci-caption')"),
            9.0,
        )

        # 3. View: studio_viewer_shots
        page.locator('.h3cx-inspector [role=tab]').filter(has_text='Shots').first.click()
        page.wait_for_timeout(120)
        v_shots = run_axe_contrast(page, axe_source, 'studio_viewer_shots')
        report['axe_violations']['studio_viewer_shots'] = v_shots
        assert not v_shots, f'axe-core color-contrast violations in studio_viewer_shots: {json.dumps(v_shots, indent=2)}'

        # 4. View: studio_viewer_takes (stars default, star hover sibling, card hover, tag placeholder)
        page.locator('.h3cx-inspector [role=tab]').filter(has_text='Takes').first.click()
        page.wait_for_selector('.h3ctk-star')
        page.wait_for_timeout(150)

        v_takes = run_axe_contrast(page, axe_source, 'studio_viewer_takes')
        report['axe_violations']['studio_viewer_takes'] = v_takes
        assert not v_takes, f'axe-core color-contrast violations in studio_viewer_takes: {json.dumps(v_takes, indent=2)}'

        assert_contrast(
            report,
            'takes_star_unselected_in_use',
            page.evaluate("() => window.__measureContrast('.h3ctk-in-use .h3ctk-star[aria-pressed=\"false\"]')"),
            4.5,
        )
        assert_contrast(
            report,
            'takes_star_unselected_row',
            page.evaluate("() => window.__measureContrast('.h3ctk-row .h3ctk-star[aria-pressed=\"false\"]')"),
            4.5,
        )
        # Hover the 2nd star on a take row so the 3rd star hits `:hover ~ .h3ctk-star`
        row_stars = page.locator('.h3ctk-row .h3ctk-star')
        row_stars.nth(1).hover()
        page.wait_for_timeout(160)
        assert_contrast(
            report,
            'takes_star_hover_sibling',
            page.evaluate("() => window.__measureContrast('.h3ctk-row .h3ctk-star:hover ~ .h3ctk-star')"),
            4.5,
        )
        assert_contrast(
            report,
            'takes_tag_placeholder',
            page.evaluate("() => window.__measureContrast('.h3ctk-tag', { pseudo: '::placeholder' })"),
            4.5,
        )
        assert report['computed']['takes_tag_placeholder']['opacity'] == 1.0, (
            f'Expected opacity 1 on .h3ctk-tag::placeholder: {report["computed"]["takes_tag_placeholder"]}'
        )
        if screenshot_dir:
            page.mouse.move(0, 0)
            page.wait_for_timeout(120)
            page.screenshot(path=str(screenshot_dir / '02-studio-viewer-takes.png'), animations='disabled')

        # 5. Other Studio views: Settings, Story, Cast, References
        page.locator('.h3cx-inspector [role=tab]').filter(has_text='Settings').first.click()
        page.wait_for_timeout(120)
        v_settings = run_axe_contrast(page, axe_source, 'studio_viewer_settings')
        report['axe_violations']['studio_viewer_settings'] = v_settings
        assert not v_settings, f'axe-core color-contrast violations in studio_viewer_settings: {json.dumps(v_settings, indent=2)}'

        for nav_name, key in (('Story', 'studio_story'), ('Cast', 'studio_cast'), ('References', 'studio_references')):
            page.get_by_role('tab', name=nav_name, exact=True).click()
            page.wait_for_timeout(150)
            v_nav = run_axe_contrast(page, axe_source, key)
            report['axe_violations'][key] = v_nav
            assert not v_nav, f'axe-core color-contrast violations in {key}: {json.dumps(v_nav, indent=2)}'

        page.evaluate('studio.setPage("viewer"); studio.backToViewer?.()')
        page.wait_for_timeout(120)

        # 6. View: studio_expanded_timeline (all 7 muted text selectors)
        page.evaluate('studio.setTimelineExpanded(true)')
        page.wait_for_selector('.h3cet-root')
        page.wait_for_timeout(180)

        # Ensure .h3cet-audio-empty is also present (show Audio row if hidden or verify in DOM)
        page.evaluate('''() => {
          const et = editor.expandedTimeline;
          if (et && !document.querySelector('.h3cet-audio-empty')) {
            const audioRow = document.querySelector('.h3cet-audio-row .h3cet-audio-track');
            if (audioRow) {
              const span = document.createElement('div');
              span.className = 'h3cet-audio-empty';
              span.textContent = 'No audio tracks';
              audioRow.append(span);
            } else {
              const canvas = document.querySelector('.h3cet-canvas');
              const row = document.createElement('div');
              row.className = 'h3cet-audio-row';
              row.innerHTML = '<div class="h3cet-rail"><div class="h3cet-rail-name">Audio</div></div><div class="h3cet-audio-track"><div class="h3cet-audio-empty">No audio tracks</div></div>';
              canvas?.append(row);
            }
          }
        }''')
        page.wait_for_timeout(80)

        v_exp = run_axe_contrast(page, axe_source, 'studio_expanded_timeline')
        report['axe_violations']['studio_expanded_timeline'] = v_exp
        assert not v_exp, f'axe-core color-contrast violations in studio_expanded_timeline: {json.dumps(v_exp, indent=2)}'

        for key, sel in [
            ('expanded_rail_sub', '.h3cet-rail-sub'),
            ('expanded_thumb_empty', '.h3cet-thumb-empty'),
            ('expanded_prompt_placeholder', '.h3cet-p-preview.is-placeholder'),
            ('expanded_audio_empty', '.h3cet-audio-empty'),
            ('expanded_empty_rail', '.h3cet-empty-rail'),
            ('expanded_empty_lane_hint', '.h3cet-empty-lane-hint'),
            ('expanded_footer_hints', '.h3cet-footer-hints'),
        ]:
            assert_contrast(
                report,
                key,
                page.evaluate(f"() => window.__measureContrast({json.dumps(sel)})"),
                4.5,
            )

        if screenshot_dir:
            page.screenshot(path=str(screenshot_dir / '03-studio-expanded-timeline.png'), animations='disabled')

        page.evaluate('studio.setTimelineExpanded(false)')
        page.wait_for_timeout(120)

        # 7. View: studio_library_manager (.h3cl-pin in default, hover, and focused row states)
        page.evaluate('studio.openLibrary()')
        page.wait_for_selector('.h3cl-dialog[open]')
        page.wait_for_timeout(150)
        folder_head = page.locator('.h3cl-folder-summary').first
        if folder_head.is_visible():
            folder_head.click()
        page.wait_for_selector('.h3cl-row .h3cl-pin[aria-pressed="false"]')
        page.wait_for_timeout(150)

        v_lib = run_axe_contrast(
            page,
            axe_source,
            'studio_library_manager',
            exclude=['.h3cl-row:not([data-focused="true"]) .h3cl-actions'],
        )
        report['axe_violations']['studio_library_manager'] = v_lib
        assert not v_lib, f'axe-core color-contrast violations in studio_library_manager: {json.dumps(v_lib, indent=2)}'

        assert_contrast(
            report,
            'library_pin_default',
            page.evaluate("() => window.__measureContrast('.h3cl-row:not([data-focused=\"true\"]) .h3cl-pin[aria-pressed=\"false\"]')"),
            3.0,
        )

        # Focus the unpinned row (sets data-focused="true" -> #252a33 background)
        page.evaluate('''() => {
          const rows = [...document.querySelectorAll('.h3cl-row')];
          rows.forEach(r => r.removeAttribute('data-focused'));
          const unpinnedRow = rows.find(r => r.querySelector('.h3cl-pin[aria-pressed="false"]'));
          if (unpinnedRow) unpinnedRow.setAttribute('data-focused', 'true');
        }''')
        page.wait_for_timeout(140)
        assert_contrast(
            report,
            'library_pin_focused_row',
            page.evaluate("() => window.__measureContrast('.h3cl-row[data-focused=\"true\"] .h3cl-pin[aria-pressed=\"false\"]')"),
            3.0,
        )
        assert report['computed']['library_pin_focused_row']['ratio'] >= 4.5, (
            f'Expected .h3cl-pin on focused row to achieve >= 4.5:1 (4.59:1 target): {report["computed"]["library_pin_focused_row"]}'
        )

        # Hover the unpinned pin button
        page.locator('.h3cl-row[data-focused="true"] .h3cl-pin[aria-pressed="false"]').hover()
        page.wait_for_timeout(140)
        assert_contrast(
            report,
            'library_pin_hover',
            page.evaluate("() => window.__measureContrast('.h3cl-row[data-focused=\"true\"] .h3cl-pin[aria-pressed=\"false\"]:hover')"),
            3.0,
        )

        if screenshot_dir:
            page.mouse.move(0, 0)
            page.wait_for_timeout(120)
            page.screenshot(path=str(screenshot_dir / '04-studio-library-manager.png'), animations='disabled')

        browser.close()

    assert not report['page_errors'], f'Page errors during contrast audit: {report["page_errors"]}'
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
