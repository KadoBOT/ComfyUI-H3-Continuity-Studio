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
  hasStillImageInput: () => true,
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


WIZARD_FIXTURE = r'''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>H3 Continuity Studio — Feature Wizard Contrast Audit</title>
  <link rel="stylesheet" href="/guide/assets/wizard/wizard.css">
  <style>
    body { margin: 0; padding: 16px; background: #ffffff; color: #141821; font: 14px system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }
    [data-md-color-scheme="slate"] body, body[data-md-color-scheme="slate"] { background: #11141a; color: #e8ecf4; }
  </style>
</head>
<body>
  <div id="h3-wizard-root"></div>
  <script type="module" src="/guide/assets/wizard/wizard.js"></script>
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
  window.__measureBorderContrast = (selector, { index = 0, visibleOnly = true } = {}) => {
    let nodes = [...document.querySelectorAll(selector)];
    if (visibleOnly) {
      nodes = nodes.filter((n) => {
        const r = n.getBoundingClientRect();
        const s = getComputedStyle(n);
        return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
      });
    }
    const el = nodes[index];
    if (!el) return { found: false, selector };
    const style = getComputedStyle(el);
    const borderWidth = parseFloat(style.borderTopWidth || '0');
    const rawBorder = parseColor(style.borderTopColor);
    const op = effectiveOpacity(el);
    const outerBg = el.parentElement ? effectiveBg(el.parentElement) : [21, 23, 28, 1];
    const innerBg = effectiveBg(el);
    const borderColor = blend([rawBorder[0], rawBorder[1], rawBorder[2], rawBorder[3] * op], outerBg);
    const outerRatio = ratio(borderColor, outerBg);
    const innerRatio = ratio(borderColor, innerBg);
    return {
      found: true,
      selector,
      count: nodes.length,
      borderWidth,
      fg: toHex(borderColor),
      bg: toHex(outerBg),
      innerBg: toHex(innerBg),
      opacity: Number(op.toFixed(3)),
      outerRatio: Number(outerRatio.toFixed(2)),
      innerRatio: Number(innerRatio.toFixed(2)),
      ratio: Number(Math.min(outerRatio, innerRatio).toFixed(2)),
    };
  };
  return true;
}'''


def find_axe_source():
    candidates = []
    if os.environ.get('AXE_CORE_PATH'):
        candidates.append(Path(os.environ['AXE_CORE_PATH']))
    try:
        import axe_playwright_python  # type: ignore
        candidates.append(Path(axe_playwright_python.__file__).parent / 'axe.min.js')
    except ImportError:
        pass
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


def run_axe_contrast(page, axe_source, view_name, exclude=None, rules=None, include_selector=None):
    if axe_source is None:
        return []
    has_axe = page.evaluate('() => Boolean(window.axe)')
    if not has_axe:
        page.add_script_tag(content=axe_source.read_text(encoding='utf-8'))
    if include_selector:
        context = {'include': [[include_selector]]}
        if exclude:
            context['exclude'] = [[sel] for sel in exclude]
    else:
        context = {'include': [['body']], 'exclude': [[sel] for sel in exclude]} if exclude else None
    rule_ids = list(rules) if rules else ['color-contrast']
    result = page.evaluate('''async ({ ctx, ruleIds }) => {
      const target = ctx ?? document;
      const res = await window.axe.run(target, {
        runOnly: { type: 'rule', values: ruleIds }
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
    }''', {'ctx': context, 'ruleIds': rule_ids})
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
            if path == '/wizard-fixture':
                return request.fulfill(body=WIZARD_FIXTURE, content_type='text/html')
            if path == '/scripts/app.js':
                return request.fulfill(body='export const app=window.fixtureApp;', content_type='text/javascript')
            if path == '/scripts/api.js':
                return request.fulfill(
                    body='export const api={apiURL:path=>path,addEventListener(){},fetchApi:async()=>({status:200,ok:true,json:async()=>({revision:0,value:null})})};',
                    content_type='text/javascript',
                )
            target = (ROOT / path.lstrip('/')).resolve()
            if ROOT in target.parents and target.is_file():
                ctype_map = {
                    '.js': 'text/javascript; charset=utf-8',
                    '.mjs': 'text/javascript; charset=utf-8',
                    '.css': 'text/css; charset=utf-8',
                    '.json': 'application/json; charset=utf-8',
                    '.svg': 'image/svg+xml',
                }
                ctype = ctype_map.get(target.suffix, 'application/octet-stream')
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
          const keys = [
            '--h3c-text-muted',
            '--h3c-text-subtle',
            '--h3c-icon-muted',
            '--h3c-placeholder',
            '--h3c-action-muted',
            '--h3c-border-control',
            '--h3c-state-active-border',
          ];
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
            '--h3c-placeholder': '#9ca5b5',
            '--h3c-action-muted': '#939cab',
            '--h3c-border-control': '#6b768c',
            '--h3c-state-active-border': '#5b84c9',
        }
        assert tokens['root'] == expected_tokens, f':root tokens mismatch: {tokens["root"]}'
        assert tokens['studio'] == expected_tokens, f'.h3cx-studio tokens mismatch: {tokens["studio"]}'

        # 1b. Verify non-text contrast (>= 3.0:1) on pressed icon-only pane toggles and transport rate select
        page.evaluate('''() => {
          studio.setReferencesVisible?.(true, { user: true });
          studio.setTimelineVisible?.(true);
          studio.setInspectorVisible?.(true);
          studio.refresh?.();
        }''')
        page.wait_for_timeout(250)
        for toggle_key, toggle_sel in [
            ('nontext_library_toggle_pressed', '.h3cx-studio .h3cx-library-toggle[aria-pressed="true"]'),
            ('nontext_timeline_toggle_pressed', '.h3cx-studio .h3cx-timeline-toggle[aria-pressed="true"]'),
            ('nontext_inspector_toggle_pressed', '.h3cx-studio .h3cx-inspector-toggle[aria-pressed="true"]'),
        ]:
            m = page.evaluate(f"() => window.__measureBorderContrast({json.dumps(toggle_sel)})")
            assert m.get('borderWidth', 0) >= 1, f'{toggle_key} missing visible border: {m}'
            assert_contrast(report, toggle_key, m, 3.0)

        # Hovering a pressed icon-only toggle must preserve its active border contrast (>= 3.0:1)
        page.locator('.h3cx-studio .h3cx-library-toggle[aria-pressed="true"]').first.hover()
        page.wait_for_timeout(160)
        m_toggle_hover = page.evaluate("() => window.__measureBorderContrast('.h3cx-studio .h3cx-library-toggle[aria-pressed=\"true\"]')")
        assert m_toggle_hover.get('borderWidth', 0) >= 1, f'nontext_library_toggle_pressed_hover missing border: {m_toggle_hover}'
        assert_contrast(report, 'nontext_library_toggle_pressed_hover', m_toggle_hover, 3.0)

        m_rate = page.evaluate("() => window.__measureBorderContrast('.h3cx-studio .h3c-transport .h3c-tr-rate')")
        assert m_rate.get('borderWidth', 0) >= 1, f'nontext_transport_rate_select missing border: {m_rate}'
        assert_contrast(report, 'nontext_transport_rate_select', m_rate, 3.0)

        # Hovering .h3c-tr-rate must keep border contrast >= 3.0:1
        page.locator('.h3cx-studio .h3c-transport .h3c-tr-rate').first.hover()
        page.wait_for_timeout(160)
        m_rate_hover = page.evaluate("() => window.__measureBorderContrast('.h3cx-studio .h3c-transport .h3c-tr-rate')")
        assert m_rate_hover.get('borderWidth', 0) >= 1, f'nontext_transport_rate_select_hover missing border: {m_rate_hover}'
        assert_contrast(report, 'nontext_transport_rate_select_hover', m_rate_hover, 3.0)
        page.mouse.move(0, 0)

        # 2. View: studio_viewer_prompt (unselected empty tab, hovered empty tab, selected empty tab)
        page.locator('.h3cx-inspector [role=tab]').filter(has_text='Clip').first.click()
        page.wait_for_timeout(120)
        structure_btn = page.locator('.h3cx-inspector .h3ct-structure-btn').first
        if structure_btn.is_visible():
            structure_btn.click()
            page.wait_for_timeout(120)
        page.wait_for_selector('.h3pf-tabs .empty > .h3ci-caption')
        page.evaluate('document.activeElement?.blur()')
        page.wait_for_timeout(150)

        # Non-text contrast on Clip tab inputs and pressed prompt-mode toggle
        for key, sel in [
            ('nontext_prompt_mode_pressed', '.h3ct-prompt-tabs .h3ct-prompt-mode .h3ci-button[aria-pressed="true"]'),
            ('nontext_h3ct_text', '.h3cx-inspector .h3ct-text'),
            ('nontext_h3ct_number', '.h3cx-inspector .h3ct-number'),
            ('nontext_h3ct_note', '.h3cx-inspector .h3ct-note'),
        ]:
            m = page.evaluate(f"() => window.__measureBorderContrast({json.dumps(sel)})")
            if m.get('found'):
                assert m.get('borderWidth', 0) >= 1, f'{key} missing border: {m}'
                assert_contrast(report, key, m, 3.0)
        assert 'nontext_prompt_mode_pressed' in report['computed'], 'Expected pressed prompt-mode button in Clip inspector'
        assert 'nontext_h3ct_text' in report['computed'], 'Expected .h3ct-text input in Clip inspector'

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
        page.locator('.h3cx-inspector [role=tab]').filter(has_text='Still shots').first.click()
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

        # 5. Other Studio views: Continuity, Story, Cast, References
        page.locator('.h3cx-inspector [role=tab]').filter(has_text='Continuity').first.click()
        page.wait_for_timeout(120)
        v_settings = run_axe_contrast(page, axe_source, 'studio_viewer_settings')
        report['axe_violations']['studio_viewer_settings'] = v_settings
        assert not v_settings, f'axe-core color-contrast violations in studio_viewer_settings: {json.dumps(v_settings, indent=2)}'

        # Verify .h3ct-select border contrast in Continuity tab (excluding borderless generate-pill count select)
        m_h3ct_select = page.evaluate("() => window.__measureBorderContrast('.h3cx-inspector .h3ct-select:not(.h3ctk-count)')")
        assert m_h3ct_select.get('found') and m_h3ct_select.get('borderWidth', 0) >= 1, f'Missing bordered .h3ct-select in Continuity tab: {m_h3ct_select}'
        assert_contrast(report, 'nontext_h3ct_select', m_h3ct_select, 3.0)

        # Verify :focus-visible outline remains unobstructed (>= 2px) on updated Studio input and pressed toggle
        for focus_label, focus_sel in [
            ('Studio select', '.h3cx-inspector .h3ct-select:not(.h3ctk-count)'),
            ('pressed pane toggle', '.h3cx-studio .h3cx-library-toggle[aria-pressed="true"]'),
        ]:
            page.locator(focus_sel).first.focus()
            page.keyboard.press('Tab')
            page.keyboard.press('Shift+Tab')
            focus_info = page.evaluate('''() => {
              const el = document.activeElement;
              if (!el) return null;
              const s = getComputedStyle(el);
              return { tag: el.tagName, cls: el.className, pressed: el.getAttribute('aria-pressed'), outlineStyle: s.outlineStyle, outlineWidth: parseFloat(s.outlineWidth || '0') };
            }''')
            assert focus_info and focus_info['outlineStyle'] != 'none' and focus_info['outlineWidth'] >= 2, (
                f'Expected visible >=2px :focus-visible outline on {focus_label}: {focus_info}'
            )

        # Verify compact timeline dark input placeholders (.h3ct-text, .h3ct-number, .h3ct-note)
        for ph_key, ph_sel in [
            ('placeholder_h3ct_text', '.h3cx-studio .h3ct-text[placeholder]'),
            ('placeholder_h3ct_number', '.h3cx-studio .h3ct-number[placeholder]'),
            ('placeholder_h3ct_note', '.h3cx-studio .h3ct-note[placeholder]'),
        ]:
            m = page.evaluate(f"() => window.__measureContrast({json.dumps(ph_sel)}, {{ pseudo: '::placeholder' }})")
            if m.get('found'):
                assert_contrast(report, ph_key, m, 4.5)
                assert m['fg'] == '#9ca5b5' and m['opacity'] == 1.0, f'{ph_key} mismatch: {m}'

        for nav_name, key in (('Story', 'studio_story'), ('Cast', 'studio_cast'), ('References', 'studio_references')):
            page.get_by_role('tab', name=nav_name, exact=True).click()
            page.wait_for_timeout(150)
            v_nav = run_axe_contrast(page, axe_source, key)
            report['axe_violations'][key] = v_nav
            assert not v_nav, f'axe-core color-contrast violations in {key}: {json.dumps(v_nav, indent=2)}'
            if nav_name == 'Story':
                m_story_field = page.evaluate(
                    "() => window.__measureBorderContrast('.h3cx-field textarea, .h3cx-field select, .h3cx-field input[type=\"text\"], .h3cx-field input[type=\"number\"]')"
                )
                if m_story_field.get('found'):
                    assert m_story_field.get('borderWidth', 0) >= 1, f'nontext_story_field missing border: {m_story_field}'
                    assert_contrast(report, 'nontext_story_field', m_story_field, 3.0)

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

        m_exp_mode = page.evaluate("() => window.__measureBorderContrast('.h3cet-root .h3cet-prompt-mode')")
        assert m_exp_mode.get('found') and m_exp_mode.get('borderWidth', 0) >= 1, f'Missing bordered .h3cet-prompt-mode in Expanded Timeline: {m_exp_mode}'
        assert_contrast(report, 'nontext_expanded_prompt_mode', m_exp_mode, 3.0)

        if screenshot_dir:
            page.screenshot(path=str(screenshot_dir / '03-studio-expanded-timeline.png'), animations='disabled')

        # Verify .h3cet-pop-input placeholder inside Expanded Timeline
        page.evaluate('''() => {
          const root = document.querySelector('.h3cet-root');
          if (root && !root.querySelector('.h3cet-pop-input')) {
            const inp = document.createElement('input');
            inp.className = 'h3cet-pop-input';
            inp.placeholder = 'Seed';
            inp.dataset.h3cAuditProbe = '1';
            root.append(inp);
          }
        }''')
        pop_ph = page.evaluate("() => window.__measureContrast('.h3cet-root .h3cet-pop-input', { pseudo: '::placeholder' })")
        assert_contrast(report, 'placeholder_h3cet_pop_input', pop_ph, 4.5)
        assert pop_ph['fg'] == '#9ca5b5' and pop_ph['opacity'] == 1.0, f'placeholder_h3cet_pop_input mismatch: {pop_ph}'
        page.evaluate("() => document.querySelectorAll('[data-h3c-audit-probe]').forEach(n => n.remove())")

        page.evaluate('studio.setTimelineExpanded(false)')
        page.wait_for_timeout(120)

        # 7. View: studio_library_manager (folder + flat mode, resting actions, placeholders, danger button, pin)
        page.evaluate('studio.openLibrary()')
        page.wait_for_selector('.h3cl-dialog[open]')
        page.wait_for_timeout(150)
        folder_head = page.locator('.h3cl-folder-summary').first
        if folder_head.is_visible() and not page.locator('.h3cl-row').first.is_visible():
            folder_head.click()
        page.wait_for_selector('.h3cl-row .h3cl-pin[aria-pressed="false"]')
        page.wait_for_timeout(150)

        # Unfocus rows so resting .h3cl-actions are audited directly by axe-core (no exclusions)
        page.evaluate('''() => {
          document.querySelectorAll('.h3cl-row').forEach(r => r.removeAttribute('data-focused'));
          document.activeElement?.blur();
        }''')
        page.mouse.move(0, 0)
        page.wait_for_timeout(140)

        v_lib_folder = run_axe_contrast(page, axe_source, 'studio_library_manager_folder')
        report['axe_violations']['studio_library_manager_folder'] = v_lib_folder
        assert not v_lib_folder, f'axe-core color-contrast violations in studio_library_manager (folder): {json.dumps(v_lib_folder, indent=2)}'

        # Verify resting .h3cl-actions .h3cl-btn-quiet contrast (>= 4.5:1, opacity 1)
        assert_contrast(
            report,
            'library_action_quiet_rest',
            page.evaluate("() => window.__measureContrast('.h3cl-row:not([data-focused=\"true\"]) .h3cl-actions .h3cl-btn-quiet')"),
            4.5,
        )
        assert report['computed']['library_action_quiet_rest']['opacity'] == 1.0, (
            f'Expected opacity 1 on resting .h3cl-actions .h3cl-btn-quiet: {report["computed"]["library_action_quiet_rest"]}'
        )

        # Verify .h3cl-search placeholder resolves to #9ca5b5 at opacity 1
        search_ph = page.evaluate("() => window.__measureContrast('.h3cl-dialog .h3cl-search', { pseudo: '::placeholder' })")
        assert_contrast(report, 'placeholder_h3cl_search', search_ph, 4.5)
        assert search_ph['fg'] == '#9ca5b5' and search_ph['opacity'] == 1.0, f'placeholder_h3cl_search mismatch: {search_ph}'

        # Verify .h3cl-btn-danger at rest (#b83b3b, 5.63:1) and on hover (#a33232, 6.86:1)
        page.evaluate('''() => {
          const dlg = document.querySelector('.h3cl-dialog');
          const btn = document.createElement('button');
          btn.className = 'h3cl-btn h3cl-btn-danger';
          btn.textContent = 'Delete permanently';
          btn.dataset.h3cAuditProbe = '1';
          dlg.append(btn);
        }''')
        assert_contrast(
            report,
            'library_btn_danger_rest',
            page.evaluate("() => window.__measureContrast('.h3cl-dialog .h3cl-btn-danger[data-h3c-audit-probe]')"),
            5.5,
        )
        page.locator('.h3cl-dialog .h3cl-btn-danger[data-h3c-audit-probe]').hover()
        page.wait_for_timeout(120)
        assert_contrast(
            report,
            'library_btn_danger_hover',
            page.evaluate("() => window.__measureContrast('.h3cl-dialog .h3cl-btn-danger[data-h3c-audit-probe]:hover')"),
            6.5,
        )
        page.evaluate("() => document.querySelectorAll('[data-h3c-audit-probe]').forEach(n => n.remove())")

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
            'library_action_quiet_focused_row',
            page.evaluate("() => window.__measureContrast('.h3cl-row[data-focused=\"true\"] .h3cl-actions .h3cl-btn-quiet')"),
            10.0,
        )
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

        # Verify .h3cl-folder-input and .h3cl-rename-input placeholders resolve to #9ca5b5 at opacity 1
        page.locator('.h3cl-dialog button').filter(has_text='+ Folder').first.click()
        page.wait_for_selector('.h3cl-folder-input')
        folder_ph = page.evaluate("() => window.__measureContrast('.h3cl-dialog .h3cl-folder-input', { pseudo: '::placeholder' })")
        assert_contrast(report, 'placeholder_h3cl_folder_input', folder_ph, 4.5)
        assert folder_ph['fg'] == '#9ca5b5' and folder_ph['opacity'] == 1.0, f'placeholder_h3cl_folder_input mismatch: {folder_ph}'
        page.locator('.h3cl-banner-folder button').filter(has_text='Cancel').first.click()
        page.wait_for_timeout(100)

        page.locator('.h3cl-row .h3cl-actions button').filter(has_text='Rename').first.click()
        page.wait_for_selector('.h3cl-rename-input', state='attached')
        rename_ph = page.evaluate('''() => {
          const inp = document.querySelector('.h3cl-dialog .h3cl-rename-input');
          if (!inp) return { found: false };
          const prev = inp.getAttribute('placeholder');
          if (prev == null) inp.setAttribute('placeholder', 'Project name');
          const m = window.__measureContrast('.h3cl-dialog .h3cl-rename-input', { pseudo: '::placeholder' });
          if (prev == null) inp.removeAttribute('placeholder');
          return m;
        }''')
        assert_contrast(report, 'placeholder_h3cl_rename_input', rename_ph, 4.5)
        assert rename_ph['fg'] == '#9ca5b5' and rename_ph['opacity'] == 1.0, f'placeholder_h3cl_rename_input mismatch: {rename_ph}'
        page.keyboard.press('Escape')
        page.wait_for_timeout(100)

        # Switch to flat mode via search query and run axe-core on resting actions
        page.locator('.h3cl-dialog .h3cl-search').fill('a')
        page.wait_for_selector('.h3cl-list > .h3cl-row .h3cl-actions .h3cl-btn-quiet')
        page.evaluate('document.querySelectorAll(".h3cl-row").forEach(r => r.removeAttribute("data-focused")); document.activeElement?.blur();')
        page.mouse.move(0, 0)
        page.wait_for_timeout(140)
        v_lib_flat = run_axe_contrast(page, axe_source, 'studio_library_manager_flat')
        report['axe_violations']['studio_library_manager_flat'] = v_lib_flat
        assert not v_lib_flat, f'axe-core color-contrast violations in studio_library_manager (flat): {json.dumps(v_lib_flat, indent=2)}'

        # 8. View: Dataset Export Dialog (.h3cd-field input::placeholder and .h3cd-btn-primary:hover)
        page.evaluate('''async () => {
          const { DatasetExportDialog } = await import('/web/h3c_dataset_export_dialog.mjs');
          window.__exportDialog = new DatasetExportDialog();
          window.__exportDialog.open({ mode: 'project', label: 'The overpass', onExport: async () => ({ ok: true }) });
        }''')
        page.wait_for_selector('.h3cd-dialog[open]')
        page.wait_for_timeout(140)
        v_export = run_axe_contrast(page, axe_source, 'dataset_export_dialog')
        report['axe_violations']['dataset_export_dialog'] = v_export
        assert not v_export, f'axe-core color-contrast violations in dataset_export_dialog: {json.dumps(v_export, indent=2)}'

        export_ph = page.evaluate("() => window.__measureContrast('.h3cd-dialog .h3cd-field input[placeholder]', { pseudo: '::placeholder' })")
        assert_contrast(report, 'placeholder_h3cd_field_input', export_ph, 4.5)
        assert export_ph['fg'] == '#9ca5b5' and export_ph['opacity'] == 1.0, f'placeholder_h3cd_field_input mismatch: {export_ph}'

        page.locator('.h3cd-dialog .h3cd-btn-primary').hover()
        page.wait_for_timeout(120)
        assert_contrast(
            report,
            'dataset_export_primary_hover',
            page.evaluate("() => window.__measureContrast('.h3cd-dialog .h3cd-btn-primary:hover:not(:disabled)')"),
            5.5,
        )
        if screenshot_dir:
            page.screenshot(path=str(screenshot_dir / '05-dataset-export-dialog.png'), animations='disabled')
        page.evaluate('window.__exportDialog?.close?.()')
        page.wait_for_timeout(100)

        # 9. View: Still Batch Dialog (.h3csb-badge.disabled >= 6.0:1 and zero axe violations)
        page.evaluate('''async () => {
          const { ensureThemeStyle } = await import('/web/h3c_theme.mjs');
          ensureThemeStyle();
          await import('/web/h3c_still_batch.mjs');
          const dlg = document.createElement('dialog');
          dlg.className = 'h3c-dialog h3csb-dialog';
          dlg.setAttribute('data-h3c-surface', '');
          dlg.dataset.h3cAuditProbe = '1';
          dlg.innerHTML = '<div class="h3c-dialog-head h3csb-head"><h2 class="h3c-dialog-title">Batch generate stills</h2>'
            + '<button type="button" class="h3c-dialog-close" aria-label="Close">×</button></div>'
            + '<div class="h3c-dialog-body h3csb-body"><div class="h3csb-list"><div class="h3csb-row">'
            + '<div class="h3csb-row-main"><div class="h3csb-row-title">Clip 2 · Last</div></div>'
            + '<div class="h3csb-badges"><span class="h3csb-badge disabled">Disabled</span></div></div></div></div>';
          document.body.append(dlg);
          dlg.showModal();
        }''')
        page.wait_for_selector('.h3csb-dialog[open]')
        page.wait_for_timeout(120)
        v_sb = run_axe_contrast(page, axe_source, 'still_batch_dialog')
        report['axe_violations']['still_batch_dialog'] = v_sb
        assert not v_sb, f'axe-core color-contrast violations in still_batch_dialog: {json.dumps(v_sb, indent=2)}'
        assert_contrast(
            report,
            'still_batch_badge_disabled',
            page.evaluate("() => window.__measureContrast('.h3csb-dialog .h3csb-badge.disabled')"),
            6.0,
        )
        if screenshot_dir:
            page.screenshot(path=str(screenshot_dir / '06-still-batch-dialog.png'), animations='disabled')
        page.evaluate("() => document.querySelectorAll('[data-h3c-audit-probe]').forEach(n => { n.close?.(); n.remove(); })")

        # 9b. View: Starter + Tools button and menu badge border/text contrast (>= 3.0:1 border, >= 4.5:1 text)
        page.evaluate('''() => {
          const prevStill = window.editor.host.hasStillImageInput;
          const prevStory = window.editor.state.story;
          const prevBible = window.editor.state.bible;
          const prevBeats = window.editor.state.boxes.map((b) => b.beat);
          window.__restoreToolsProbe = () => {
            window.editor.host.hasStillImageInput = prevStill;
            window.editor.state.story = prevStory;
            window.editor.state.bible = prevBible;
            window.editor.state.boxes.forEach((b, i) => { b.beat = prevBeats[i]; });
            window.studio.closeToolsMenu?.();
            window.studio.refresh();
          };
          window.editor.host.hasStillImageInput = () => false;
          delete window.editor.state.story;
          delete window.editor.state.bible;
          window.editor.state.boxes.forEach((b) => { delete b.beat; });
          window.studio.refresh();
          window.studio.openToolsMenu();
        }''')
        page.wait_for_selector('.h3cx-tools-btn')
        page.wait_for_timeout(80)
        assert_contrast(
            report,
            'nontext_tools_btn_border',
            page.evaluate("() => window.__measureBorderContrast('.h3cx-tools-btn')"),
            3.0,
        )
        assert_contrast(
            report,
            'nontext_tools_badge_border',
            page.evaluate("() => window.__measureBorderContrast('.h3cx-tools-item-badge')"),
            3.0,
        )
        assert_contrast(
            report,
            'tools_badge_text',
            page.evaluate("() => window.__measureContrast('.h3cx-tools-item-badge')"),
            4.5,
        )
        page.evaluate('window.__restoreToolsProbe?.(); delete window.__restoreToolsProbe;')
        page.wait_for_timeout(80)

        # 9c. Consolidated RC.1 Surfaces (Unified Shortcuts/Command Palette, Seam Inspector,
        # Take Compare, ExportDialog NLE Interchange tab, Frame Capture popover, Continuity Sheet
        # + Identity Matrix, Rough-Cut Advisor, Checkpoint Diff Inspector)
        # 9c.1 Unified Shortcuts & Command Palette (? / Ctrl+/)
        page.evaluate('studio.openShortcutsDialog()')
        page.wait_for_selector('dialog.h3cx-shortcuts[open]')
        page.wait_for_timeout(120)
        sc_meta = page.evaluate('''() => {
          const dlg = document.querySelector('dialog.h3cx-shortcuts');
          const search = dlg?.querySelector('.h3c-sc-search');
          const diag = dlg?.querySelector('.h3cx-diagnostics-btn');
          const body = dlg?.querySelector('.h3c-sc-body');
          return {
            surface: dlg?.hasAttribute('data-h3c-surface') ?? false,
            searchType: search?.type || '',
            diagVisible: Boolean(diag && !diag.hidden),
            bodyRole: body?.getAttribute('role') || '',
          };
        }''')
        assert sc_meta['surface'] is True, sc_meta
        assert sc_meta['searchType'] == 'text', sc_meta
        assert sc_meta['diagVisible'] is True, sc_meta
        assert sc_meta['bodyRole'] != 'listbox', sc_meta
        v_sc = run_axe_contrast(
            page,
            axe_source,
            'rc1_shortcuts_palette',
            rules=['color-contrast', 'aria-required-children'],
            include_selector='dialog.h3cx-shortcuts',
        )
        report['axe_violations']['rc1_shortcuts_palette'] = v_sc
        assert not v_sc, f'axe-core violations in unified Shortcuts/Command Palette: {json.dumps(v_sc, indent=2)}'
        page.evaluate('studio.closeShortcutsDialog()')
        page.wait_for_timeout(80)

        # 9c.2 Native <dialog> Seam Inspector
        page.evaluate('''async () => {
          const { SeamInspectorModal } = await import('/web/h3c_seam_inspector.mjs');
          const makeFrame = (r, g, b) => {
            const w = 16, h = 16;
            const data = new Uint8ClampedArray(w * h * 4);
            for (let i = 0; i < data.length; i += 4) {
              data[i] = r; data[i + 1] = g; data[i + 2] = b; data[i + 3] = 255;
            }
            return { width: w, height: h, data };
          };
          window.__seamModal = new SeamInspectorModal(window.editor, {
            mount: document.body,
            frameLoader: async (desc) => makeFrame(desc?.side === 'a' ? 110 : 145, 95, 130),
          });
          window.__seamModal.open({ index: 1 });
        }''')
        page.wait_for_selector('dialog.h3csi-dialog[open]')
        page.wait_for_timeout(160)
        seam_meta = page.evaluate('''() => {
          const dlg = document.querySelector('dialog.h3csi-dialog');
          const sel = dlg?.querySelector('select');
          return {
            tag: dlg?.tagName || '',
            surface: dlg?.hasAttribute('data-h3c-surface') ?? false,
            selectColorScheme: sel ? getComputedStyle(sel).colorScheme : '',
          };
        }''')
        assert seam_meta['tag'] == 'DIALOG' and seam_meta['surface'] is True, seam_meta
        v_seam = run_axe_contrast(page, axe_source, 'rc1_seam_inspector', include_selector='dialog.h3csi-dialog')
        report['axe_violations']['rc1_seam_inspector'] = v_seam
        assert not v_seam, f'axe-core contrast violations in SeamInspectorModal: {json.dumps(v_seam, indent=2)}'
        page.keyboard.press('Escape')
        page.wait_for_timeout(100)
        assert page.locator('dialog.h3csi-dialog[open]').count() == 0, 'Escape must close SeamInspectorModal'

        # 9c.3 Unified TakeCompareModal (no Tab hijack, >= 4.5:1 stars, zero axe violations)
        page.evaluate('''async () => {
          window.editor.setTab('takes');
          window.editor.takes.render();
          await new Promise((r) => setTimeout(r, 80));
          const sec = window.editor.takes.boxSection;
          const take = sec?.drawnPart?.takes?.[0];
          window.__tcModal = window.editor.takes.compare(sec, take);
        }''')
        page.wait_for_selector('dialog.h3ctcmp-dialog[open]')
        page.wait_for_timeout(140)
        tc_check = page.evaluate('''() => {
          const dlg = document.querySelector('dialog.h3ctcmp-dialog');
          const star = dlg?.querySelector('.h3ctcmp-star');
          return {
            surface: dlg?.hasAttribute('data-h3c-surface') ?? false,
            starFound: Boolean(star),
          };
        }''')
        assert tc_check['surface'] is True and tc_check['starFound'] is True, tc_check
        assert_contrast(
            report,
            'rc1_take_compare_star',
            page.evaluate("() => window.__measureContrast('dialog.h3ctcmp-dialog .h3ctcmp-star:not(.is-on)')"),
            4.5,
        )
        # Switch to flip mode and prove Tab moves focus (NEVER flips) while F flips A <-> B
        page.evaluate('window.__tcModal.setMode("flip")')
        page.wait_for_timeout(60)
        side_before = page.evaluate('window.__tcModal.flipSide')
        page.keyboard.press('Tab')
        page.wait_for_timeout(40)
        assert page.evaluate('window.__tcModal.flipSide') == side_before, 'Tab must NEVER hijack focus to flip A/B'
        page.keyboard.press('f')
        page.wait_for_timeout(40)
        assert page.evaluate('window.__tcModal.flipSide') != side_before, 'F must flip A/B in TakeCompareModal'
        v_tc = run_axe_contrast(page, axe_source, 'rc1_take_compare', include_selector='dialog.h3ctcmp-dialog')
        report['axe_violations']['rc1_take_compare'] = v_tc
        assert not v_tc, f'axe-core contrast violations in TakeCompareModal: {json.dumps(v_tc, indent=2)}'
        page.evaluate('window.__tcModal?.close?.()')
        page.wait_for_timeout(80)

        # 9c.4 ExportDialog -> NLE Interchange Tab (.otio + .zip bundle folded in)
        page.evaluate('studio.openExportDialog({ focusSection: "interchange" })')
        page.wait_for_selector('dialog.h3cx-export-dialog[open]')
        page.wait_for_timeout(140)
        nle_meta = page.evaluate('''() => {
          const dlg = document.querySelector('dialog.h3cx-export-dialog');
          const opts = [...dlg.querySelectorAll('select option')].map(o => o.value);
          return {
            surface: dlg?.hasAttribute('data-h3c-surface') ?? false,
            hasOtio: opts.includes('otio'),
            hasBundle: opts.includes('zip'),
          };
        }''')
        assert nle_meta['surface'] and nle_meta['hasOtio'] and nle_meta['hasBundle'], nle_meta
        v_nle = run_axe_contrast(page, axe_source, 'rc1_export_nle_tab', include_selector='dialog.h3cx-export-dialog')
        report['axe_violations']['rc1_export_nle_tab'] = v_nle
        assert not v_nle, f'axe-core contrast violations in ExportDialog NLE tab: {json.dumps(v_nle, indent=2)}'
        page.evaluate('studio.closeExportDialog()')
        page.wait_for_timeout(80)

        # 9c.5 Frame Capture Popover
        page.evaluate('''() => {
          studio.transport.frameCaptureButton.disabled = false;
          studio.transport.frameCapture.open(studio.transport.frameCaptureButton);
        }''')
        page.wait_for_selector('.h3cfc-popover', state='visible')
        page.wait_for_timeout(100)
        assert page.evaluate('document.querySelector(".h3cfc-popover")?.hasAttribute("data-h3c-surface")') is True
        v_fc = run_axe_contrast(page, axe_source, 'rc1_frame_capture_popover', include_selector='.h3cfc-popover')
        report['axe_violations']['rc1_frame_capture_popover'] = v_fc
        assert not v_fc, f'axe-core contrast violations in FrameCapturePopover: {json.dumps(v_fc, indent=2)}'
        page.keyboard.press('Escape')
        page.wait_for_timeout(80)

        # 9c.6 Continuity Sheet Modal + Identity Consistency Matrix
        page.evaluate('''async () => {
          const { ContinuitySheetModal } = await import('/web/h3c_continuity_sheet.mjs');
          const mockFetch = async () => ({
            ok: true,
            status: 200,
            json: async () => ({
              ok: true,
              drifted: true,
              drift_onset_index: 1,
              drift_onset_box_id: 'b2',
              flagged_indices: [1],
              flagged_box_ids: ['b2'],
              cast_clusters: {
                mara: {
                  cluster_id: 'Mara',
                  drifted: true,
                  drift_onset_index: 1,
                  flagged_clip_indices: [1],
                  clip_indices: [0, 1],
                  root_fidelity: [0.96, 0.72],
                  adjacent_fidelity: [1.0, 0.74],
                  quality_health: [0.94, 0.88],
                  cusum_curve: [0.02, 0.24],
                },
              },
              alerts: [{ cluster_id: 'Mara', drift_onset_index: 1, message: 'Character identity drift at Clip 2' }],
              recommendations: [{
                box_id: 'b2',
                box_index: 1,
                drifted: true,
                drift_kinds: ['cast_drift'],
                recommended_memory: 'selected',
                memories: [{ box: 'a1', frame: 0, label: 'Mara anchor' }],
              }],
            }),
          });
          window.__sheetModal = new ContinuitySheetModal(window.editor, { fetchImpl: mockFetch });
          window.__sheetModal.open();
        }''')
        page.wait_for_selector('dialog.h3ccs-dialog[open]')
        page.wait_for_timeout(140)
        v_cs = run_axe_contrast(page, axe_source, 'rc1_continuity_sheet', include_selector='dialog.h3ccs-dialog')
        report['axe_violations']['rc1_continuity_sheet'] = v_cs
        assert not v_cs, f'axe-core contrast violations in ContinuitySheetModal: {json.dumps(v_cs, indent=2)}'
        # Switch to Identity Consistency Matrix view and audit the live rendered KPIs, cluster table, and Pin Anchors CTA
        page.evaluate('window.__sheetModal.setViewMode("matrix")')
        page.wait_for_selector('dialog.h3ccs-dialog .h3ccs-matrix-table', state='visible')
        page.wait_for_timeout(120)
        v_cs_id = run_axe_contrast(page, axe_source, 'rc1_continuity_identity_matrix', include_selector='dialog.h3ccs-dialog')
        report['axe_violations']['rc1_continuity_identity_matrix'] = v_cs_id
        assert not v_cs_id, f'axe-core contrast violations in Continuity Identity Matrix: {json.dumps(v_cs_id, indent=2)}'
        page.evaluate('window.__sheetModal?.close?.()')
        page.wait_for_timeout(80)

        # 9c.7 Rough-Cut Pacing & Trim Advisor + Checkpoint Diff Inspector
        page.evaluate('''async () => {
          const { openRoughCutAdvisorModal } = await import('/web/h3c_rough_cut_advisor.mjs');
          window.__rcModal = openRoughCutAdvisorModal({ editor: window.editor, mount: document.body });
        }''')
        page.wait_for_selector('dialog.h3crc-dialog[open]')
        page.wait_for_timeout(120)
        rc_title = page.locator('dialog.h3crc-dialog .h3crc-title').inner_text().strip()
        assert rc_title == 'Rough-Cut Pacing & Trim Advisor', f'Unexpected Rough-Cut title: {rc_title!r}'
        assert page.evaluate('document.querySelector("dialog.h3crc-dialog")?.hasAttribute("data-h3c-surface")') is True
        v_rc = run_axe_contrast(page, axe_source, 'rc1_rough_cut_advisor', include_selector='dialog.h3crc-dialog')
        report['axe_violations']['rc1_rough_cut_advisor'] = v_rc
        assert not v_rc, f'axe-core contrast violations in RoughCutAdvisorModal: {json.dumps(v_rc, indent=2)}'
        page.evaluate('window.__rcModal?.close?.()')
        page.wait_for_timeout(80)

        page.evaluate('''async () => {
          const { openCheckpointDiffModal } = await import('/web/h3c_checkpoint_diff.mjs');
          const snap = structuredClone(window.editor.state);
          snap.boxes[0].prompt = snap.boxes[0].prompt.replace('Warm dusk light', 'Cold dawn mist');
          snap.boxes[0].frames = 96;
          window.__cdModal = openCheckpointDiffModal({
            studio: window.studio,
            host: window.editor.host,
            snapshotLabel: 'Pre-grade pass',
            snapshotTimeline: snap,
            mount: document.body,
          });
        }''')
        page.wait_for_selector('dialog.h3ccd-dialog[open]')
        page.wait_for_timeout(120)
        assert page.evaluate('document.querySelector("dialog.h3ccd-dialog")?.hasAttribute("data-h3c-surface")') is True
        v_cd = run_axe_contrast(page, axe_source, 'rc1_checkpoint_diff', include_selector='dialog.h3ccd-dialog')
        report['axe_violations']['rc1_checkpoint_diff'] = v_cd
        assert not v_cd, f'axe-core contrast violations in CheckpointDiffInspector: {json.dumps(v_cd, indent=2)}'
        page.evaluate('window.__cdModal?.close?.()')
        page.wait_for_timeout(80)

        # 10. Verify forced-colors: active media override maps tokens to system colors on both :root and .h3cx-studio
        page.emulate_media(forced_colors='active')
        page.wait_for_timeout(80)
        forced_tokens = page.evaluate('''() => {
          const rs = getComputedStyle(document.documentElement);
          const studioEl = document.querySelector('.h3cx-studio');
          const ss = studioEl ? getComputedStyle(studioEl) : null;
          return {
            placeholder: rs.getPropertyValue('--h3c-placeholder').trim(),
            actionMuted: rs.getPropertyValue('--h3c-action-muted').trim(),
            rootBorderControl: rs.getPropertyValue('--h3c-border-control').trim(),
            rootStateActiveBorder: rs.getPropertyValue('--h3c-state-active-border').trim(),
            studioBorderControl: ss ? ss.getPropertyValue('--h3c-border-control').trim() : '',
            studioStateActiveBorder: ss ? ss.getPropertyValue('--h3c-state-active-border').trim() : '',
          };
        }''')
        report['forced_colors_tokens'] = forced_tokens
        assert forced_tokens['placeholder'].lower() == 'graytext', f'forced-colors --h3c-placeholder mismatch: {forced_tokens}'
        assert forced_tokens['actionMuted'].lower() == 'buttontext', f'forced-colors --h3c-action-muted mismatch: {forced_tokens}'
        assert forced_tokens['rootBorderControl'].lower() == 'buttonborder', f'forced-colors :root --h3c-border-control mismatch: {forced_tokens}'
        assert forced_tokens['rootStateActiveBorder'].lower() == 'highlight', f'forced-colors :root --h3c-state-active-border mismatch: {forced_tokens}'
        assert forced_tokens['studioBorderControl'].lower() == 'buttonborder', f'forced-colors .h3cx-studio --h3c-border-control mismatch: {forced_tokens}'
        assert forced_tokens['studioStateActiveBorder'].lower() == 'highlight', f'forced-colors .h3cx-studio --h3c-state-active-border mismatch: {forced_tokens}'
        page.emulate_media(forced_colors='none')

        # 11. View: Feature Wizard inputs (.h3w-input, .h3w-select) in light and slate themes (>= 3.0:1 border contrast)
        page.goto('https://h3c.test/wizard-fixture')
        page.wait_for_selector('#h3-wizard-root .h3w-topbar')
        page.evaluate(CONTRAST_HELPER_JS)

        for scheme in ('light', 'slate'):
            page.evaluate(f'''() => {{
              if ({json.dumps(scheme)} === 'slate') {{
                document.documentElement.setAttribute('data-md-color-scheme', 'slate');
              }} else {{
                document.documentElement.removeAttribute('data-md-color-scheme');
              }}
            }}''')
            page.wait_for_timeout(80)

            # Nodes tab: node search input
            page.locator('#h3-wizard-root #h3w-tab-nodes').click()
            page.wait_for_selector('#h3-wizard-root .h3w-input')
            page.wait_for_timeout(80)
            nodes_inputs = page.evaluate('''() => {
              const els = [...document.querySelectorAll('#h3-wizard-root .h3w-input, #h3-wizard-root .h3w-select')];
              return els.map((_, idx) => window.__measureBorderContrast('#h3-wizard-root .h3w-input, #h3-wizard-root .h3w-select', { index: idx }));
            }''')
            assert len(nodes_inputs) >= 1, f'Expected >= 1 Feature Wizard input on Nodes tab ({scheme})'
            for idx, m in enumerate(nodes_inputs):
                assert m.get('borderWidth', 0) >= 1, f'Wizard {scheme} nodes input {idx} missing border: {m}'
                assert_contrast(report, f'nontext_wizard_{scheme}_nodes_input_{idx}', m, 3.0)

            # MCP tab: Studio URL, Checkout path, Workspace root, Tool search / selects
            page.locator('#h3-wizard-root #h3w-tab-mcp').click()
            page.wait_for_selector('#h3-wizard-root .h3w-input')
            page.wait_for_timeout(80)
            mcp_inputs = page.evaluate('''() => {
              const els = [...document.querySelectorAll('#h3-wizard-root .h3w-input, #h3-wizard-root .h3w-select')];
              return els.map((_, idx) => window.__measureBorderContrast('#h3-wizard-root .h3w-input, #h3-wizard-root .h3w-select', { index: idx }));
            }''')
            assert len(mcp_inputs) >= 4, f'Expected >= 4 Feature Wizard inputs on MCP tab ({scheme}), got {len(mcp_inputs)}'
            for idx, m in enumerate(mcp_inputs):
                assert m.get('borderWidth', 0) >= 1, f'Wizard {scheme} mcp input {idx} missing border: {m}'
                assert_contrast(report, f'nontext_wizard_{scheme}_mcp_input_{idx}', m, 3.0)

            if screenshot_dir:
                page.screenshot(path=str(screenshot_dir / f'07-feature-wizard-mcp-{scheme}.png'), animations='disabled')

        browser.close()

    assert not report['page_errors'], f'Page errors during contrast audit: {report["page_errors"]}'
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
