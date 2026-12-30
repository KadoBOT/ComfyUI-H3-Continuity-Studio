"""Playwright forced-colors and dark-mode clip-border regression test for H3 Continuity Studio.

Verifies:
1. Normal dark mode: `.h3c-meter-clip` border contrast >= 3.0:1 (and >= 3.5:1) against
   both `#111318` (`.h3c-meter`) and `#1b2029` (`.h3c-meter-clip`).
2. `forced_colors="active"` shared CSS custom properties on `:root` (`web/h3c_theme.mjs`).
3. `forced_colors="active"` Studio transport audio meter:
   - `.h3c-meter-track` has a visible border distinct from its track background.
   - `.h3c-meter-peak-bar`, `.h3c-meter-rms-bar`, and `.h3c-meter-hold` have non-transparent
     visible fills distinct from `.h3c-meter-track`.
   - `.h3c-meter-clip.is-clipped` renders with distinct background, text color, and 2px border
     compared to unclipped `.h3c-meter-clip`.
4. `forced_colors="active"` Timeline marker popover:
   - `.h3ct-marker-pop-swatch::before` preserves its configured `--swatch-color` value.
   - `.h3ct-marker-pop-swatch[aria-pressed="true"]` shows a distinct 2px `Highlight` border
     and outline separation from unpressed swatches.
5. `forced_colors="active"` Feature Wizard:
   - `.h3w-tab[aria-selected="true"]`, `.h3w-chip[aria-pressed="true"]`,
     `.h3w-step-btn[aria-current="step"]`, `.h3w-choice[aria-pressed="true"]`,
     `.h3w-item-row[aria-current="true"]`, and `.h3w-table tr.is-highlighted td`
     differ visually from inactive controls in border width, background, or foreground color.

Usage:
  PLAYWRIGHT_CHROMIUM_EXECUTABLE=/usr/bin/google-chrome \
  uv run --with playwright python tests/browser/forced_colors.py

Set H3C_SCREENSHOT_DIR=/tmp/forced-colors-screenshots to save verification PNGs.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import unquote, urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]

STUDIO_FIXTURE = r'''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>H3 Continuity Studio — Forced-Colors Audit Fixture</title>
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

const DOC = {
  version: 1,
  prompt: 'Painterly anime, muted dusk palette.',
  boxes: [
    { id: 'a1', frames: 72, exact: true, prompt: 'Mara crosses the overpass at dusk.', seed: 610001, cut: true, memory: 'scene' },
    { id: 'b2', frames: 72, exact: true, prompt: 'Close-up of Mara looking back.', seed: 610002, cut: false, memory: 'scene' },
  ],
  markers: [
    { id: 'm1', frame: 24, label: 'Beat cue', color: '#4EA1F3', notes: 'Audio swell' },
  ],
};

let stored = JSON.stringify(DOC);
const host = {
  read: () => stored,
  write: (text) => { stored = text; },
  context: () => 39,
  settings: () => ({ width: 512, height: 512, context_frames: 39 }),
  connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
  viewUrl: () => pixel,
  watch: () => ({ running: false }),
  runningBox: () => null,
  title: () => 'Forced-Colors Audit',
  sequenceName: () => 'forced_colors_seq',
  titleOf: (id) => id,
  changed() {},
  story: () => null,
  node: { id: 1, widgets: [], inputs: [] },
  hasVideo: () => true,
  queue: async () => {},
  generationHistory: async () => ({ ok: true, generations: [] }),
  hasStillImageInput: () => true,
  prepareStillPrompts: async () => null,
  takes: async () => ({ ok: true, box: { in_use: null, takes: [], warnings: [] } }),
  storyClient: {
    getTemplates: async () => ({ folder: '/templates', templates: [], examples: [] }),
    loadSettings: async () => ({ active_backend: 'comfy_node', settings: { preferred_backend: 'auto', base_url: '', model: '' } }),
  },
  libraryRequest: async () => ({ ok: true, projects: [], folders: [], counts: {} }),
};

const editor = new TimelineEditor(host);
host.editor = editor;
document.body.append(editor.root);
host.history = new TimelineHistory({
  read: () => ({ timeline: parseJSON(stored), settings: {} }),
  identity: () => 'forced-colors-audit',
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
  <title>H3 Continuity Studio — Feature Wizard Forced-Colors Audit</title>
  <link rel="stylesheet" href="/guide/assets/wizard/wizard.css">
  <style>
    body { margin: 0; padding: 16px; background: #ffffff; color: #141821; font: 14px system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }
  </style>
</head>
<body>
  <div id="h3-wizard-root"></div>
  <script type="module" src="/guide/assets/wizard/wizard.js"></script>
</body>
</html>'''


def launch_browser(p):
    exe = os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE')
    if not exe and Path('/usr/bin/google-chrome').is_file():
        exe = '/usr/bin/google-chrome'
    kwargs = dict(headless=True, args=['--disable-gpu', '--no-sandbox'])
    if exe:
        kwargs['executable_path'] = exe
    return p.chromium.launch(**kwargs)


def parse_rgb(color_str: str) -> tuple[int, int, int, float]:
    if not color_str or color_str == 'transparent':
        return (0, 0, 0, 0.0)
    import re
    m = re.match(r'rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)(?:\s*[,/]\s*([\d.]+))?\s*\)', color_str, re.I)
    if not m:
        return (0, 0, 0, 0.0)
    return (
        round(float(m.group(1))),
        round(float(m.group(2))),
        round(float(m.group(3))),
        1.0 if m.group(4) is None else float(m.group(4)),
    )


def hex_to_rgb(hex_str: str) -> tuple[int, int, int]:
    clean = hex_str.strip().lstrip('#')
    return (int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16))


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    def lin(v: int) -> float:
        s = v / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4
    return 0.2126 * lin(rgb[0]) + 0.7152 * lin(rgb[1]) + 0.0722 * lin(rgb[2])


def contrast_ratio(fg: tuple[int, int, int], bg: tuple[int, int, int]) -> float:
    l1 = relative_luminance(fg)
    l2 = relative_luminance(bg)
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


def is_transparent(color_str: str) -> bool:
    _, _, _, a = parse_rgb(color_str)
    return a == 0.0


def main() -> None:
    screenshot_dir = Path(os.environ['H3C_SCREENSHOT_DIR']) if os.environ.get('H3C_SCREENSHOT_DIR') else None
    if screenshot_dir:
        screenshot_dir.mkdir(parents=True, exist_ok=True)

    report: dict = {'dark_mode': {}, 'forced_colors_studio': {}, 'forced_colors_wizard': {}, 'page_errors': []}

    with sync_playwright() as p:
        browser = launch_browser(p)
        context = browser.new_context(viewport={'width': 1366, 'height': 860})
        page = context.new_page()
        page.on('pageerror', lambda err: report['page_errors'].append(str(err)))

        def handle(route):
            url = urlparse(route.request.url)
            if url.path == '/studio-fixture':
                route.fulfill(status=200, content_type='text/html; charset=utf-8', body=STUDIO_FIXTURE)
                return
            if url.path == '/wizard-fixture':
                route.fulfill(status=200, content_type='text/html; charset=utf-8', body=WIZARD_FIXTURE)
                return
            if url.path.startswith('/web/') or url.path.startswith('/guide/'):
                rel = unquote(url.path.lstrip('/'))
                file_path = ROOT / rel
                if file_path.is_file():
                    suffix = file_path.suffix.lower()
                    ctype = {
                        '.mjs': 'application/javascript; charset=utf-8',
                        '.js': 'application/javascript; charset=utf-8',
                        '.css': 'text/css; charset=utf-8',
                        '.json': 'application/json; charset=utf-8',
                        '.svg': 'image/svg+xml',
                    }.get(suffix, 'application/octet-stream')
                    route.fulfill(status=200, content_type=ctype, body=file_path.read_bytes())
                    return
            route.fulfill(status=404, content_type='text/plain', body='not found')

        page.route('https://h3c.test/**', handle)
        page.goto('https://h3c.test/studio-fixture')
        page.wait_for_function('() => window.ready === true')
        page.wait_for_selector('.h3c-transport')

        # Activate live audio meter levels in normal dark mode
        page.evaluate('''() => {
          window.studio.transport.setAudioMeterAvailable(true);
          window.studio.transport.updateAudioLevel({
            leftPeakDb: -6,
            rightPeakDb: -12,
            leftRmsDb: -14,
            rightRmsDb: -20,
            leftClip: false,
            rightClip: false,
            clipped: false,
            active: true,
          });
        }''')
        page.wait_for_timeout(120)

        # 1. Normal dark mode: .h3c-meter-clip border contrast against #111318 and #1b2029
        dark_clip = page.evaluate('''() => {
          const clip = document.querySelector('.h3c-meter-clip');
          const meter = document.querySelector('.h3c-meter');
          const cs = getComputedStyle(clip);
          const ms = getComputedStyle(meter);
          return {
            borderWidth: parseFloat(cs.borderTopWidth),
            borderColor: cs.borderTopColor,
            clipBg: cs.backgroundColor,
            meterBg: ms.backgroundColor,
          };
        }''')
        border_rgb = parse_rgb(dark_clip['borderColor'])[:3]
        meter_bg_rgb = parse_rgb(dark_clip['meterBg'])[:3]
        clip_bg_rgb = parse_rgb(dark_clip['clipBg'])[:3]
        ratio_vs_meter = round(contrast_ratio(border_rgb, meter_bg_rgb), 2)
        ratio_vs_clip_bg = round(contrast_ratio(border_rgb, clip_bg_rgb), 2)
        ratio_vs_111318 = round(contrast_ratio(border_rgb, hex_to_rgb('#111318')), 2)
        ratio_vs_1b2029 = round(contrast_ratio(border_rgb, hex_to_rgb('#1b2029')), 2)
        report['dark_mode']['meter_clip_border'] = {
            **dark_clip,
            'ratio_vs_meter': ratio_vs_meter,
            'ratio_vs_clip_bg': ratio_vs_clip_bg,
            'ratio_vs_111318': ratio_vs_111318,
            'ratio_vs_1b2029': ratio_vs_1b2029,
        }
        assert dark_clip['borderWidth'] >= 1.0, f'Expected >=1px border on .h3c-meter-clip: {dark_clip}'
        assert ratio_vs_111318 >= 3.5, f'.h3c-meter-clip border vs #111318 contrast {ratio_vs_111318}:1 < 3.5:1'
        assert ratio_vs_1b2029 >= 3.5, f'.h3c-meter-clip border vs #1b2029 contrast {ratio_vs_1b2029}:1 < 3.5:1'

        if screenshot_dir:
            page.screenshot(path=str(screenshot_dir / '01-studio-dark-mode.png'), animations='disabled')

        # 2. Switch to forced-colors: active and verify shared tokens + transport meter + marker popover
        page.emulate_media(forced_colors='active')
        page.wait_for_timeout(120)

        tokens = page.evaluate('''() => {
          const rs = getComputedStyle(document.documentElement);
          return {
            borderControl: rs.getPropertyValue('--h3c-border-control').trim(),
            stateActiveBorder: rs.getPropertyValue('--h3c-state-active-border').trim(),
            forcedActiveBg: rs.getPropertyValue('--h3c-forced-active-bg').trim(),
            forcedActiveText: rs.getPropertyValue('--h3c-forced-active-text').trim(),
            forcedGraphic: rs.getPropertyValue('--h3c-forced-graphic').trim(),
            forcedBorder: rs.getPropertyValue('--h3c-forced-border').trim(),
          };
        }''')
        report['forced_colors_studio']['tokens'] = tokens
        assert tokens['borderControl'].lower() == 'buttonborder', f'Unexpected --h3c-border-control: {tokens}'
        assert tokens['stateActiveBorder'].lower() == 'highlight', f'Unexpected --h3c-state-active-border: {tokens}'
        assert tokens['forcedActiveBg'].lower() == 'highlight', f'Unexpected --h3c-forced-active-bg: {tokens}'
        assert tokens['forcedActiveText'].lower() == 'highlighttext', f'Unexpected --h3c-forced-active-text: {tokens}'
        assert tokens['forcedGraphic'].lower() == 'canvastext', f'Unexpected --h3c-forced-graphic: {tokens}'
        assert tokens['forcedBorder'].lower() == 'buttonborder', f'Unexpected --h3c-forced-border: {tokens}'

        # Measure meter bars, track, hold, and unclipped clip button
        meter_unclipped = page.evaluate('''() => {
          const track = document.querySelector('.h3c-meter-track');
          const peak = document.querySelector('.h3c-meter-peak-bar');
          const rms = document.querySelector('.h3c-meter-rms-bar');
          const hold = document.querySelector('.h3c-meter-hold');
          const clip = document.querySelector('.h3c-meter-clip');
          const ts = getComputedStyle(track);
          const ps = getComputedStyle(peak);
          const rs = getComputedStyle(rms);
          const hs = getComputedStyle(hold);
          const cs = getComputedStyle(clip);
          return {
            track: { bg: ts.backgroundColor, borderWidth: parseFloat(ts.borderTopWidth), borderColor: ts.borderTopColor },
            peak: { bg: ps.backgroundColor, opacity: parseFloat(ps.opacity), width: peak.getBoundingClientRect().width },
            rms: { bg: rs.backgroundColor, opacity: parseFloat(rs.opacity), width: rms.getBoundingClientRect().width },
            hold: { bg: hs.backgroundColor, width: hold.getBoundingClientRect().width },
            clipUnclipped: { bg: cs.backgroundColor, color: cs.color, borderWidth: parseFloat(cs.borderTopWidth), borderColor: cs.borderTopColor },
          };
        }''')

        # Latch clipped state and measure .is-clipped
        page.evaluate('''() => {
          window.studio.transport.updateAudioLevel({
            leftPeakDb: 0,
            rightPeakDb: -6,
            leftRmsDb: -3,
            rightRmsDb: -10,
            leftClip: true,
            rightClip: false,
            clipped: true,
            active: true,
          });
        }''')
        page.wait_for_timeout(120)

        clip_latched = page.evaluate('''() => {
          const clip = document.querySelector('.h3c-meter-clip.is-clipped');
          if (!clip) return null;
          const cs = getComputedStyle(clip);
          return {
            bg: cs.backgroundColor,
            color: cs.color,
            borderWidth: parseFloat(cs.borderTopWidth),
            borderColor: cs.borderTopColor,
          };
        }''')
        report['forced_colors_studio']['meter'] = {**meter_unclipped, 'clipLatched': clip_latched}

        track_bg = meter_unclipped['track']['bg']
        assert meter_unclipped['track']['borderWidth'] >= 1.0, f'Meter track missing border in forced-colors: {meter_unclipped["track"]}'
        assert meter_unclipped['track']['borderColor'] != track_bg, f'Meter track border blends with track bg: {meter_unclipped["track"]}'

        for part_name in ('peak', 'rms', 'hold'):
            part = meter_unclipped[part_name]
            assert part['width'] > 0, f'Meter {part_name} has 0 width: {part}'
            assert not is_transparent(part['bg']), f'Meter {part_name} collapsed to transparent in forced-colors: {part}'
            assert part['bg'] != track_bg, f'Meter {part_name} blends into track bg ({track_bg}): {part}'

        assert clip_latched is not None, 'Expected .h3c-meter-clip.is-clipped element'
        unclipped = meter_unclipped['clipUnclipped']
        assert clip_latched['borderWidth'] >= 2.0 and clip_latched['borderWidth'] > unclipped['borderWidth'], (
            f'Expected clipped button border width > unclipped: latched={clip_latched}, unclipped={unclipped}'
        )
        assert clip_latched['bg'] != unclipped['bg'] or clip_latched['color'] != unclipped['color'], (
            f'Expected clipped button colors to differ from unclipped: latched={clip_latched}, unclipped={unclipped}'
        )

        # 3. Open marker popover and verify swatches preserve --swatch-color and pressed selection ring
        page.evaluate("() => window.editor.openMarkerPopover('m1')")
        page.wait_for_selector('.h3ct-marker-pop .h3ct-marker-pop-swatch')
        page.wait_for_timeout(100)

        swatch_info = page.evaluate('''() => {
          const swatches = [...document.querySelectorAll('.h3ct-marker-pop-swatch')];
          return swatches.map((btn) => {
            const bs = getComputedStyle(btn);
            const ps = getComputedStyle(btn, '::before');
            return {
              colorAttr: btn.dataset.color || '',
              pressed: btn.getAttribute('aria-pressed') === 'true',
              borderWidth: parseFloat(bs.borderTopWidth),
              borderColor: bs.borderTopColor,
              outlineWidth: parseFloat(bs.outlineWidth),
              outlineColor: bs.outlineColor,
              beforeBg: ps.backgroundColor,
              beforeForcedAdjust: ps.forcedColorAdjust,
            };
          });
        }''')
        report['forced_colors_studio']['marker_swatches'] = swatch_info
        assert len(swatch_info) >= 2, f'Expected >= 2 marker swatches, got {len(swatch_info)}'
        pressed_swatches = [s for s in swatch_info if s['pressed']]
        unpressed_swatches = [s for s in swatch_info if not s['pressed']]
        assert len(pressed_swatches) == 1, f'Expected 1 pressed swatch, got {len(pressed_swatches)}'
        assert len(unpressed_swatches) >= 1, 'Expected >= 1 unpressed swatch'

        for s in swatch_info:
            expected_rgb = hex_to_rgb(s['colorAttr'])
            actual_rgb = parse_rgb(s['beforeBg'])[:3]
            assert actual_rgb == expected_rgb, (
                f'Swatch {s["colorAttr"]} did not preserve its color in forced-colors: '
                f'expected {expected_rgb}, got {actual_rgb} ({s["beforeBg"]})'
            )

        pressed = pressed_swatches[0]
        unpressed = unpressed_swatches[0]
        assert pressed['borderWidth'] >= 2.0, f'Pressed swatch borderWidth < 2px: {pressed}'
        assert not is_transparent(pressed['borderColor']), f'Pressed swatch borderColor is transparent: {pressed}'
        assert pressed['borderColor'] != unpressed['borderColor'] or pressed['outlineWidth'] > unpressed['outlineWidth'], (
            f'Pressed swatch not visually distinct from unpressed: pressed={pressed}, unpressed={unpressed}'
        )

        if screenshot_dir:
            page.screenshot(path=str(screenshot_dir / '02-studio-forced-colors-meter-and-marker.png'), animations='disabled')

        # 4. Feature Wizard under forced-colors: active
        page.goto('https://h3c.test/wizard-fixture')
        page.wait_for_selector('#h3-wizard-root .h3w-topbar')
        page.wait_for_timeout(120)

        def style_snapshot(selector: str) -> dict:
            return page.evaluate('''(sel) => {
              const el = document.querySelector(sel);
              if (!el) return null;
              const s = getComputedStyle(el);
              return {
                bg: s.backgroundColor,
                color: s.color,
                borderWidth: parseFloat(s.borderTopWidth),
                borderColor: s.borderTopColor,
                outlineWidth: parseFloat(s.outlineWidth),
                textDecoration: s.textDecorationLine,
              };
            }''', selector)

        def assert_distinct_active(name: str, active_sel: str, inactive_sel: str) -> None:
            active = style_snapshot(active_sel)
            inactive = style_snapshot(inactive_sel)
            report['forced_colors_wizard'][name] = {'active': active, 'inactive': inactive}
            assert active is not None, f'Missing active element for {name}: {active_sel}'
            assert inactive is not None, f'Missing inactive element for {name}: {inactive_sel}'
            differs = (
                active['borderWidth'] != inactive['borderWidth']
                or active['bg'] != inactive['bg']
                or active['color'] != inactive['color']
                or active['borderColor'] != inactive['borderColor']
                or active['outlineWidth'] != inactive['outlineWidth']
            )
            assert differs, f'{name} active state is visually identical to inactive under forced-colors: {active} vs {inactive}'
            assert active['borderWidth'] >= 2.0, f'{name} active borderWidth < 2px: {active}'

        # Tab 1: Guided Path — tabs, step buttons, choices
        assert_distinct_active(
            'tab',
            '#h3-wizard-root .h3w-tab[aria-selected="true"]',
            '#h3-wizard-root .h3w-tab[aria-selected="false"]',
        )
        assert_distinct_active(
            'step_btn',
            '#h3-wizard-root .h3w-step-btn[aria-current="step"]',
            '#h3-wizard-root .h3w-step-btn:not([aria-current="step"])',
        )
        assert_distinct_active(
            'choice',
            '#h3-wizard-root .h3w-choice[aria-pressed="true"]',
            '#h3-wizard-root .h3w-choice[aria-pressed="false"]',
        )
        if screenshot_dir:
            page.screenshot(path=str(screenshot_dir / '03-wizard-forced-colors-guided.png'), animations='disabled')

        # Tab 2: Nodes Explorer — filter chips and active item row
        page.locator('#h3-wizard-root #h3w-tab-nodes').click()
        page.wait_for_selector('#h3-wizard-root .h3w-chip[aria-pressed="true"]')
        page.wait_for_timeout(100)
        assert_distinct_active(
            'chip',
            '#h3-wizard-root .h3w-chip[aria-pressed="true"]',
            '#h3-wizard-root .h3w-chip[aria-pressed="false"]',
        )
        assert_distinct_active(
            'item_row',
            '#h3-wizard-root .h3w-item-row[aria-current="true"]',
            '#h3-wizard-root .h3w-item-row:not([aria-current="true"])',
        )
        if screenshot_dir:
            page.screenshot(path=str(screenshot_dir / '04-wizard-forced-colors-nodes.png'), animations='disabled')

        # Tab 3: Matrix — click first scenario chip and verify highlighted table row
        page.locator('#h3-wizard-root #h3w-tab-matrix').click()
        page.wait_for_selector('#h3-wizard-root button.h3w-chip[data-scenario-id]')
        page.locator('#h3-wizard-root button.h3w-chip[data-scenario-id]').first.click()
        page.wait_for_selector('#h3-wizard-root .h3w-table tr.is-highlighted td')
        page.wait_for_timeout(100)
        assert_distinct_active(
            'table_highlighted_row',
            '#h3-wizard-root .h3w-table tr.is-highlighted td',
            '#h3-wizard-root .h3w-table tbody tr:not(.is-highlighted) td',
        )
        if screenshot_dir:
            page.screenshot(path=str(screenshot_dir / '05-wizard-forced-colors-matrix.png'), animations='disabled')

        browser.close()

    assert not report['page_errors'], f'Page errors during forced-colors audit: {report["page_errors"]}'
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
