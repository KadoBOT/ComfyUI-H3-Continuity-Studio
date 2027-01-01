"""Real-Chromium Playwright E2E test for Phase 35: Expanded Timeline View & Unified Prompt Lane.

Tests real Studio + TimelineEditor + ExpandedTimeline modules served directly from repo at both
1440x900 and 1280x800 viewports. Set H3C_SCREENSHOT_DIR to capture inspection screenshots outside the repo.
"""
import base64
import json
import os
from pathlib import Path
from urllib.parse import unquote, urlparse
from playwright.sync_api import sync_playwright

ROOT = Path.cwd().resolve()

# Minimal valid 1s 64x36 H.264 MP4 served for *.mp4 URLs so real <video> playback succeeds in Chromium.
TINY_MP4 = base64.b64decode(
    "AAAAIGZ0eXBpc29tAAACAGlzb21pc28yYXZjMW1wNDEAAAOlbW9vdgAAAGxtdmhkAAAAAAAAAAAAAAAAAAAD6AAAA+gAAQAA"
    "AQAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAgAAAs90cmFrAAAAXHRraGQAAAADAAAAAAAAAAAAAAABAAAAAAAAA+gAAAAAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAA"
    "AAAAAAABAAAAAAAAAAAAAAAAAABAAAAAAEAAAAAkAAAAAAAkZWR0cwAAABxlbHN0AAAAAAAAAAEAAAPoAAAIAAABAAAAAAJH"
    "bWRpYQAAACBtZGhkAAAAAAAAAAAAAAAAAAAwAAAAMABVxAAAAAAALWhkbHIAAAAAAAAAAHZpZGUAAAAAAAAAAAAAAABWaWRl"
    "b0hhbmRsZXIAAAAB8m1pbmYAAAAUdm1oZAAAAAEAAAAAAAAAAAAAACRkaW5mAAAAHGRyZWYAAAAAAAAAAQAAAAx1cmwgAAAA"
    "AQAAAbJzdGJsAAAAwnN0c2QAAAAAAAAAAQAAALJhdmMxAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAAAAEAAJABIAAAASAAAAAAA"
    "AAABFUxhdmM2My4yNC4xMDAgbGlieDI2NAAAAAAAAAAAAAAAGP//AAAAOGF2Y0MBZAAK/+EAGmdkAAqscgREf58BEAAAAwAQ"
    "AAADAYDxIlhGAQAHaOhDgTSyLP34+AAAAAAQcGFzcAAAAAEAAAABAAAAFGJ0cnQAAAAAAAAbIAAAAAAAAAAYc3R0cwAAAAAA"
    "AAABAAAADAAABAAAAAAUc3RzcwAAAAAAAAABAAAAAQAAAEhjdHRzAAAAAAAAAAcAAAABAAAIAAAAAAEAACgAAAAAAQAAEAAA"
    "AAADAAAAAAAAAAQAAAQAAAAAAQAADAAAAAABAAAEAAAAABxzdHNjAAAAAAAAAAEAAAABAAAADAAAAAEAAABEc3RzegAAAAAA"
    "AAAAAAAADAAAAtEAAAANAAAADAAAAA0AAAANAAAADQAAAA0AAAANAAAADQAAAA0AAAASAAAADQAAABRzdGNvAAAAAAAAAAEA"
    "AAPVAAAAYnVkdGEAAABabWV0YQAAAAAAAAAhaGRscgAAAAAAAAAAbWRpcmFwcGwAAAAAAAAAAAAAAAAtaWxzdAAAACWpdG9v"
    "AAAAHWRhdGEAAAABAAAAAExhdmY2My4xNi4xMDAAAAAIZnJlZQAAA2xtZGF0AAACsAYF//+s3EXpvebZSLeWLNgg2SPu73gy"
    "NjQgLSBjb3JlIDE2NSByMzIyMyAwNDgwY2IwIC0gSC4yNjQvTVBFRy00IEFWQyBjb2RlYyAtIENvcHlsZWZ0IDIwMDMtMjAy"
    "NSAtIGh0dHA6Ly93d3cudmlkZW9sYW4ub3JnL3gyNjQuaHRtbCAtIG9wdGlvbnM6IGNhYmFjPTEgcmVmPTE2IGRlYmxvY2s9"
    "MTowOjAgYW5hbHlzZT0weDM6MHgxMzMgbWU9dW1oIHN1Ym1lPTEwIHBzeT0xIHBzeV9yZD0xLjAwOjAuMDAgbWl4ZWRfcmVm"
    "PTEgbWVfcmFuZ2U9MjQgY2hyb21hX21lPTEgdHJlbGxpcz0yIDh4OGRjdD0xIGNxbT0wIGRlYWR6b25lPTIxLDExIGZhc3Rf"
    "cHNraXA9MSBjaHJvbWFfcXBfb2Zmc2V0PS0yIHRocmVhZHM9MSBsb29rYWhlYWRfdGhyZWFkcz0xIHNsaWNlZF90aHJlYWRz"
    "PTAgbnI9MCBkZWNpbWF0ZT0xIGludGVybGFjZWQ9MCBibHVyYXlfY29tcGF0PTAgY29uc3RyYWluZWRfaW50cmE9MCBiZnJh"
    "bWVzPTggYl9weXJhbWlkPTIgYl9hZGFwdD0yIGJfYmlhcz0wIGRpcmVjdD0zIHdlaWdodGI9MSBvcGVuX2dvcD0wIHdlaWdo"
    "dHA9MiBrZXlpbnQ9MjUwIGtleWludF9taW49MTIgc2NlbmVjdXQ9NDAgaW50cmFfcmVmcmVzaD0wIHJjX2xvb2thaGVhZD02"
    "MCByYz1jcmYgbWJ0cmVlPTEgY3JmPTQ1LjAgcWNvbXA9MC42MCBxcG1pbj0wIHFwbWF4PTY5IHFwc3RlcD00IGlwX3JhdGlv"
    "PTEuNDAgYXE9MToxLjAwAIAAAAAZZYiBAAI//m9fMsBrWX4dSkT2DLoTuRaJ0wAAAAlBmgktiHf/ETAAAAAIQZ4QhxD/ZEEA"
    "AAAJAZ4YJohn/3nAAAAACQGeGEaIZ/95wQAAAAkBnhhmiGf/ecEAAAAJAZ4YrUhn/3nBAAAACQGeGM1IZ/95wQAAAAkBnhjt"
    "SGf/ecAAAAAJAZ4ZDUhn/3nAAAAADkGaGWk1AgLRMpgQzxmxAAAACQGeIUXIZ/95wA=="
)

LIVE_BRIDGE_PREVIEW_B64 = base64.b64encode(
    (
        '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180" viewBox="0 0 320 180">'
        '<rect width="320" height="180" fill="#2a1d4a"/>'
        '<text x="160" y="96" text-anchor="middle" fill="#eef4ff" font-family="system-ui,sans-serif" font-size="16" font-weight="600">Live Bridge Denoising</text>'
        '</svg>'
    ).encode('utf-8')
).decode('ascii')

FIXTURE = r'''<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
  body { margin: 0; background: #15171b; color: #ddd; font: 14px system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }
  * { box-sizing: border-box; }
</style></head><body>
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
import { createEmptyPromptSpec } from '/web/h3c_prompt_spec.mjs';

const svgData = (bg1, bg2, accent, label) => 'data:image/svg+xml;utf8,' + encodeURIComponent(
  `<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180" viewBox="0 0 320 180">`
  + `<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="${bg1}"/><stop offset="100%" stop-color="${bg2}"/></linearGradient></defs>`
  + `<rect width="320" height="180" fill="url(#g)"/>`
  + `<circle cx="240" cy="60" r="46" fill="${accent}" opacity="0.22"/>`
  + `<rect x="100" y="132" width="120" height="6" rx="3" fill="${accent}" opacity="0.55"/>`
  + `<text x="160" y="162" text-anchor="middle" fill="#d8e0ef" font-family="system-ui,sans-serif" font-size="14" font-weight="600">${label}</text>`
  + `</svg>`
);

const THUMBS = {
  'c1.png': svgData('#101d2e', '#1e3547', '#45b8a8', 'Rain Alley'),
  'c2.png': svgData('#1c182c', '#2b2444', '#b48ef0', 'Archway Sprint'),
  'c3.png': svgData('#182430', '#2b3b4e', '#f1c25b', 'Brass Keycard'),
  'c3v2.png': svgData('#2a2216', '#40341e', '#f1c25b', '3b · Hand ECU'),
  'br4.png': svgData('#161b33', '#27305a', '#7f94f0', 'Whip-pan Bridge'),
  'c4.png': svgData('#132229', '#1e383f', '#56cc8a', 'Subway Turnstile'),
  'c5.png': svgData('#141c2b', '#1c2a42', '#6fa3ef', 'Tunnel Train'),
  'nadia.png': svgData('#1c2a3a', '#2e475e', '#45b8a8', 'N'),
  'keycard.png': svgData('#2b2416', '#4a3d20', '#e0a83a', 'K'),
  'alley.png': svgData('#101924', '#1b2b3d', '#6fa3ef', 'A'),
};

function makeShot(overrides = {}) {
  const base = createEmptyPromptSpec().shots[0];
  return {
    ...base,
    ...overrides,
    composition: { ...base.composition, ...(overrides.composition || {}) },
    camera_chain: { ...base.camera_chain, ...(overrides.camera_chain || {}) },
    action_chain: { ...base.action_chain, ...(overrides.action_chain || {}) },
  };
}

const s1 = createEmptyPromptSpec();
s1.summary = 'Nadia ducks behind wet steel barrels in the neon alley.';
s1.shots = [makeShot({
  composition: { shot_size: 'Medium wide', framing: 'Low 3/4' },
  camera_chain: { movement: 'push in' },
  action_chain: { primary_action: '<Subject 1> crouches behind rain-slick barrels as patrol headlights sweep the brick wall.' },
  scene_sound: 'Steady rain on corrugated steel.',
})];
s1.overall_soundscape = 'Heavy city rain and distant siren hum.';

const s2 = createEmptyPromptSpec();
s2.summary = 'Sprint across puddles and whispered warning beneath archway.';
s2.shots = [
  makeShot({
    number: 1, start_ms: 0, transition: '',
    composition: { shot_size: 'Wide shot', framing: 'Tracking' },
    camera_chain: { movement: 'side tracking' },
    action_chain: { primary_action: '<Subject 1> sprints across neon-lit puddles toward the stone arch.' },
    scene_sound: 'Boots splashing through water.',
  }),
  makeShot({
    number: 2, start_ms: 1900, transition: 'cut',
    composition: { shot_size: 'Close-up', framing: 'Tight' },
    camera_chain: { movement: 'handheld' },
    action_chain: { primary_action: '<Subject 1> skids behind the pillar, glancing back toward the alley.' },
    dialogue: [{ speakers: ['S1'], identity: '<Subject 1>', language: 'English', text: 'Move—now!' }],
    scene_sound: 'Sharp ragged breath.',
  }),
];
s2.overall_soundscape = 'Driving rain and echoing footsteps.';

const s3 = createEmptyPromptSpec();
s3.summary = 'Nadia pulls the scratched brass keycard at the steel service door.';
s3.shots = [makeShot({
  composition: { shot_size: 'Medium shot', framing: 'Eye level' },
  camera_chain: { movement: 'dolly in' },
  action_chain: { primary_action: '<Subject 1> reaches into her damp bomber pocket and pulls out <Subject 2>.' },
  scene_sound: 'Metallic click of card reader.',
})];
s3.overall_soundscape = 'Buzzing sodium lamp and muffled subway rumble.';

const s3b = createEmptyPromptSpec();
s3b.summary = 'Tight ECU insert on Nadia swiping the brass keycard.';
s3b.shots = [makeShot({
  composition: { shot_size: 'Extreme close-up', framing: 'Macro insert' },
  camera_chain: { movement: 'static shot' },
  action_chain: { primary_action: 'Close on wet fingers sliding the scratched brass keycard through the glowing reader.' },
})];

const s4 = createEmptyPromptSpec();
s4.summary = 'Nadia vaults the subway turnstile onto the dimly lit platform.';
s4.shots = [makeShot({
  composition: { shot_size: 'Wide shot', framing: 'Dynamic' },
  camera_chain: { movement: 'follow tracking' },
  action_chain: { primary_action: '<Subject 1> vaults cleanly over the stainless turnstile as train chimes echo.' },
  scene_sound: 'Turnstile clack and platform warning chime.',
})];
s4.overall_soundscape = 'Subway tunnel wind and approaching train roar.';

const s5 = createEmptyPromptSpec();
s5.summary = 'Train doors hiss shut and pull away into the dark tunnel.';
s5.shots = [makeShot({
  composition: { shot_size: 'Medium wide', framing: 'Over shoulder' },
  camera_chain: { movement: 'pull out' },
  action_chain: { primary_action: 'Train doors slide shut behind <Subject 1> as red tail lights vanish down the tracks.' },
  scene_sound: 'Pneumatic door hiss and accelerating rail hum.',
})];
s5.overall_soundscape = 'Rhythmic rail clatter fading into tunnel echo.';

const DOC = JSON.stringify({
  version: 1,
  prompt: 'Neo-noir midnight cinematography, wet asphalt reflections.',
  bible: {
    version: 1,
    next: 3,
    entities: [
      { id: 'e1', kind: 'character', name: 'Nadia', description: 'Runner in navy bomber', pictures: ['image17'] },
      { id: 'e2', kind: 'prop', name: 'Keycard', description: 'Scratched brass card', pictures: ['image18'] },
    ],
  },
  pictures: [
    { slot: 'image17', file: { filename: 'nadia.png' } },
    { slot: 'image18', file: { filename: 'keycard.png' } },
    { slot: 'image20', file: { filename: 'alley.png' } },
  ],
  boxes: [
    {
      id: 'c1', frames: 90, cut: true, new_scene: true, seed: 101, first: '', last: '', memory: 'off',
      cast: { '<Subject 1>': 'e1' }, schedule: { entities: ['e1'] },
      beat: 'Nadia hides behind alley barrels.',
      prompt_spec: s1,
    },
    {
      id: 'c2', frames: 85, cut: false, seed: 102, first: '', last: '', memory: 'scene',
      schedule: { entities: ['e1'] },
      beat: 'She sprints under the stone arch.',
      prompt_spec: s2,
    },
    {
      id: 'c3', frames: 90, cut: true, seed: 103, first: '', last: '', memory: 'cast',
      cast: { '<Subject 1>': 'e1', '<Subject 2>': 'e2' }, schedule: { entities: ['e1', 'e2'] },
      beat: 'Nadia swipes the brass keycard.',
      prompt_spec: s3,
      layers: [{ id: 'c3v2', seed: 302, first: '', last: '', memory: 'off', prompt_spec: s3b }],
      switch: { cuts: [{ at: 45, to: 'c3v2' }], fade: 6, sound: 'screen' },
    },
    {
      id: 'c4', frames: 90, cut: true, new_scene: true, seed: 104, first: '', last: '', memory: 'selected',
      memories: [
        { box: 'c1', frame: 34, label: 'navy bomber & wet hair' },
        { box: 'c3', frame: 68, label: 'scratched brass keycard' },
      ],
      schedule: { entities: ['e1'] },
      beat: 'Nadia vaults the subway turnstile.',
      prompt_spec: s4,
    },
    {
      id: 'c5', frames: 85, cut: false, seed: 105, first: '', last: '', memory: 'scene',
      schedule: { entities: ['e1'] },
      beat: 'Train vanishes into the dark tunnel.',
      prompt_spec: s5,
    },
  ],
  bridges: [
    { before: 'c4', mode: 'flf2va', frames: 37, camera: { movement: 'Whip-pan' }, prompt: 'Whip-pan blur from alley door into subway hall.' },
  ],
  audio_clips: [
    {
      slot: 'audio4', title: 'Night Pulse', start: 0, source_start: 0, duration: 22, source_duration: 40,
      peaks: [0.22, 0.45, 0.72, 0.88, 0.64, 0.52, 0.78, 0.94, 0.61, 0.39, 0.75, 0.84, 0.48, 0.62, 0.9, 0.55],
      in_full_video: true,
      file: { filename: 'night_pulse.wav' },
    },
  ],
});

const file = (name) => ({ filename: name, subfolder: 'h3_continuity', type: 'output' });
const STATUS = {
  ok: true,
  message: '',
  boxes: [
    { id: 'c1', status: 'done', thumb: file('c1.png'), video: { file: file('c1.mp4'), frames: 90, fps: 24 } },
    { id: 'c2', status: 'done', thumb: file('c2.png'), video: { file: file('c2.mp4'), frames: 85, fps: 24 } },
    {
      id: 'c3', status: 'done', thumb: file('c3.png'), video: { file: file('c3.mp4'), frames: 90, fps: 24 },
      stack: { file: file('stack@c3.mp4'), frames: 90, fps: 24 },
      videos: [{ id: 'c3v2', status: 'done', thumb: file('c3v2.png'), video: { file: file('c3v2.mp4'), frames: 90, fps: 24 } }],
    },
    { id: 'c4', status: 'next', thumb: file('c4.png') },
    { id: 'c5', status: 'pending', thumb: file('c5.png') },
  ],
  bridges: [
    { box: 'c4', status: 'done', thumb: file('br4.png'), video: { file: file('br4.mp4'), frames: 37, fps: 24 } },
  ],
  video_export: { can_build: true, mode: 'full', ready: true },
};

window.mountStudio = (opts = {}) => {
  if (opts.clearLayout !== false) localStorage.removeItem('h3cx-layout');
  let stored = DOC;
  const queued = [];
  let stopCalls = 0;
  let editor = null;
  let watchState = { running: false };
  let activeRendering = null;
  const statusObj = structuredClone(STATUS);
  if (opts.c4Done) {
    statusObj.boxes[3] = { id: 'c4', status: 'done', thumb: file('c4.png'), video: { file: file('c4.mp4'), frames: 90, fps: 24 } };
  }
  const host = {
    read: () => stored,
    write: (text) => { stored = text; },
    context: () => 39,
    settings: () => ({ width: 512, height: 512, context_frames: 39 }),
    connected: () => ({
      images: [
        { name: 'image17', title: 'Nadia portrait', preview: THUMBS['nadia.png'] },
        { name: 'image18', title: 'Brass keycard', preview: THUMBS['keycard.png'] },
        { name: 'image20', title: 'Wet alley plate', preview: THUMBS['alley.png'] },
      ],
      audios: [{ name: 'audio4', title: 'Night Pulse' }],
      videos: [],
      video_audios: [],
    }),
    viewUrl: (f) => {
      const name = f?.filename || '';
      if (name.endsWith('.mp4')) return `/media/${encodeURIComponent(name)}`;
      return THUMBS[name] || THUMBS['c1.png'];
    },
    watch: () => watchState,
    setWatch: (next) => { watchState = next || { running: false }; },
    setActiveRendering: (rendering) => { activeRendering = rendering || null; },
    runningBox: () => (activeRendering && activeRendering.kind !== 'bridge' && Number.isInteger(activeRendering.index) ? activeRendering.index : null),
    runningBridge: () => (activeRendering?.kind === 'bridge' ? activeRendering.id : null),
    runningLayer: () => (activeRendering?.kind === 'layer' ? activeRendering.id : null),
    stop: async () => { stopCalls += 1; return { ok: true }; },
    stopCalls: () => stopCalls,
    title: () => 'Night Run',
    titleOf: (id) => id,
    changed() {
      if (editor) editor.stale = false;
      host.history?.capture?.();
    },
    undoStep() {
      host.history?.capture?.();
    },
    undo() {
      return host.history?.undo?.() ?? false;
    },
    redo() {
      return host.history?.redo?.() ?? false;
    },
    story: () => null,
    node: { id: 1, widgets: [], inputs: [] },
    hasVideo: () => true,
    queue: async (...args) => { queued.push(args); return { ok: true }; },
    takes: async () => ({ ok: true, box: { in_use: null, takes: [] } }),
  };
  editor = new TimelineEditor(host);
  host.editor = editor;
  document.body.append(editor.root);
  host.history = new TimelineHistory({
    read: () => ({ timeline: parseJSON(stored), settings: {} }),
    identity: () => 'expanded-timeline-e2e',
    apply: (value) => { stored = stringifyJSON(value.timeline); editor.load(); editor.stale = false; },
    notify: () => {},
    group: () => null,
    flush: () => editor.flushTyping(),
  });
  const studio = new Studio();
  studio.open(host);
  editor.setStatus(statusObj);
  editor.select(Number.isInteger(opts.selectIndex) ? opts.selectIndex : 3);
  if (opts.inspectOnMount !== false) {
    editor.inspectClip();
    if (opts.openInspector !== false && window.innerWidth >= 900) studio.setInspectorVisible(true);
  }
  studio.refresh();
  Object.assign(window, { editor, studio, host, stored: () => JSON.parse(stored), queued, STATUS });
  return true;
};
window.ready = true;
</script></body></html>'''


def attach_routes(page):
    def route(req):
        path = unquote(urlparse(req.request.url).path)
        if path == '/fixture':
            return req.fulfill(body=FIXTURE.encode('utf-8'), content_type='text/html; charset=utf-8')
        if path == '/scripts/app.js':
            return req.fulfill(body='export const app = window.fixtureApp;', content_type='text/javascript; charset=utf-8')
        if path == '/scripts/api.js':
            return req.fulfill(
                body='export const api = { apiURL: p => p, addEventListener() {}, fetchApi: async () => ({ status: 200, ok: true, json: async () => ({ revision: 0, value: null, ok: true, items: [], folders: [], checkpoints: [], projects: [] }) }) };',
                content_type='text/javascript; charset=utf-8',
            )
        if path.startswith('/media/') and path.endswith('.mp4'):
            return req.fulfill(body=TINY_MP4, content_type='video/mp4')
        if path.startswith('/h3c/'):
            return req.fulfill(body=b'{"ok":true,"checkpoints":[],"projects":[],"folders":[],"items":[]}', content_type='application/json')
        target = (ROOT / path.lstrip('/')).resolve()
        if ROOT in target.parents and target.is_file():
            ctype = 'text/javascript; charset=utf-8' if target.suffix in ('.js', '.mjs') else 'application/octet-stream'
            return req.fulfill(body=target.read_bytes(), content_type=ctype)
        return req.abort()
    page.route('**/*', route)


def run_viewport(browser, width, height, screenshot_dir=None):
    page = browser.new_page(viewport={'width': width, 'height': height}, device_scale_factor=1)
    page.set_default_timeout(10000)
    page_errors = []
    console_errors = []
    page.on('pageerror', lambda err: page_errors.append(str(err)))
    page.on('console', lambda msg: console_errors.append(msg.text) if msg.type == 'error' else None)

    attach_routes(page)
    page.goto('https://h3c.test/fixture')
    page.wait_for_function('window.ready === true')
    page.evaluate('window.mountStudio()')
    settle = lambda: page.evaluate('() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))')
    settle()

    # 1. Default starts Compact with icon-only Expand button (no Compact/Expanded copy),
    # ruler + video clips visible above the fold, and no leaked inspector-toggle / mobile Edit clip buttons.
    assert page.evaluate('studio.layout.expanded') is False
    assert page.locator('.h3cx-player').is_visible()
    classic_check = page.evaluate("""() => {
      const vis = (sel) => {
        const el = document.querySelector(sel);
        if (!el || el.hidden) return false;
        const cs = getComputedStyle(el);
        if (cs.display === 'none' || cs.visibility === 'hidden') return false;
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
      };
      const lane = document.querySelector('.h3ct-lane')?.getBoundingClientRect();
      const ruler = document.querySelector('.h3ct-ruler')?.getBoundingClientRect();
      const track = document.querySelector('.h3ct-track')?.getBoundingClientRect();
      const visFrac = (c, p) => (!c || !p || c.height <= 0) ? 0 : Math.max(0, Math.min(c.bottom, p.bottom) - Math.max(c.top, p.top)) / c.height;
      return {
        inspToggleVis: vis('.h3cx-inspector-toggle'),
        mobileEditVis: vis('.h3cx-mobile-edit-clip'),
        rulerVis: visFrac(ruler, lane),
        trackVis: visFrac(track, lane),
      };
    }""")
    assert classic_check['inspToggleVis'] is True, f'{width}x{height} desktop inspector-toggle must be visible: {classic_check}'
    assert classic_check['mobileEditVis'] is False, f'{width}x{height} desktop leaked mobile Edit clip: {classic_check}'
    assert classic_check['rulerVis'] > 0.5 and classic_check['trackVis'] > 0.5, f'{width}x{height} Classic clips hidden below fold: {classic_check}'
    assert page.locator('button.h3cx-minimize-track').is_visible(), f'{width}x{height} retracted minimize-track must be visible'
    expand_btn = page.locator('button.h3cx-expand-track')
    assert expand_btn.get_attribute('aria-label') == 'Expand timeline'
    assert 'compact' not in expand_btn.inner_text().lower()
    assert 'expanded' not in expand_btn.inner_text().lower()

    # 2. Expand into Full-Screen Expanded Timeline (above both left & right sidebars!)
    expand_btn.click()
    settle()
    assert page.evaluate('studio.layout.expanded') is True
    assert not page.locator('button.h3cx-minimize-track').is_visible(), 'minimize-track must stay hidden in Expanded mode'
    assert not page.locator('.h3cx-inspector-toggle').is_visible(), 'inspector-toggle must stay hidden in Expanded mode'
    assert not page.locator('.h3cx-main').is_visible(), 'Left/right sidebars and viewer must be hidden beneath full-screen expanded view'
    assert not page.locator('.h3cx-library').is_visible()
    assert not page.locator('.h3cx-inspector').is_visible()
    track_box = page.locator('footer.h3cx-track').bounding_box()
    assert track_box is not None and track_box['width'] >= width - 2, f'Expanded track should take full screen width: {track_box}'
    assert expand_btn.get_attribute('aria-label') == 'Minimize timeline'

    # 3. No redundant Refs lane; zero horizontal overflow; 1:1 Video <-> Prompt column alignment; compact Prompt lane with empty space below!
    assert page.locator('.h3cet-ref-row').count() == 0, 'Redundant Refs lane must not exist'
    metrics = page.evaluate("""() => {
      const vp = document.querySelector('.h3cet-viewport');
      const canvas = document.querySelector('.h3cet-canvas');
      const legend = document.querySelector('.h3cet-legend');
      const promptSlot = document.querySelector('.h3cet-prompt-slot');
      const emptyLanes = document.querySelector('.h3cet-empty-lanes');
      const footer = document.querySelector('.h3cet-footer');
      const rail = document.querySelector('.h3cet-rail');
      const emptyRail = document.querySelector('.h3cet-empty-rail');
      const vCols = [...document.querySelectorAll('.h3cet-clip-col, .h3cet-bridge-col')].map(n => n.getBoundingClientRect());
      const pCols = [...document.querySelectorAll('.h3cet-prompt-cell')].map(n => n.getBoundingClientRect());
      const maxDx = vCols.reduce((m, r, i) => Math.max(m, Math.abs(r.left - pCols[i].left)), 0);
      const maxDw = vCols.reduce((m, r, i) => Math.max(m, Math.abs(r.width - pCols[i].width)), 0);
      return {
        pageOverflow: document.documentElement.scrollWidth - window.innerWidth,
        legendOverflow: legend.scrollWidth - legend.clientWidth,
        vpOverflow: vp.scrollWidth - vp.clientWidth,
        vpHeight: vp.clientHeight,
        canvasHeight: canvas.getBoundingClientRect().height,
        promptHeight: promptSlot.getBoundingClientRect().height,
        emptyLanesHeight: emptyLanes.getBoundingClientRect().height,
        footerHeight: footer.getBoundingClientRect().height,
        railWidth: rail.getBoundingClientRect().width,
        emptyRailWidth: emptyRail.getBoundingClientRect().width,
        vCount: vCols.length,
        pCount: pCols.length,
        maxDx,
        maxDw,
      };
    }""")
    assert metrics['pageOverflow'] <= 1, f'{width}x{height} page overflow: {metrics}'
    assert metrics['legendOverflow'] <= 1, f'{width}x{height} legend overflow: {metrics}'
    assert metrics['vpOverflow'] <= 1, f'{width}x{height} fit viewport overflow: {metrics}'
    assert metrics['vCount'] == 6 and metrics['pCount'] == 6, metrics
    assert metrics['maxDx'] <= 1.0 and metrics['maxDw'] <= 1.0, f'1:1 alignment drift: {metrics}'
    assert metrics['promptHeight'] <= 115, f'Prompt lane must stay compact (not stretch vertically!): {metrics}'
    assert abs(metrics['railWidth'] - 68) <= 1 and abs(metrics['emptyRailWidth'] - 68) <= 1, f'Sticky left rail must be 68px: {metrics}'
    assert metrics['canvasHeight'] >= metrics['vpHeight'] - 2, f'Empty addable lanes must fill remaining viewport height (no dead black void): {metrics}'
    assert metrics['emptyLanesHeight'] >= 120, f'Empty addable lanes area too small: {metrics}'
    assert metrics['footerHeight'] >= 28, f'Sticky Add lane footer must be visible: {metrics}'
    for lane_type in ('video', 'audio', 'text'):
        assert page.locator(f'.h3cet-empty-lane[data-add-lane="{lane_type}"]').is_visible()
        assert page.locator(f'.h3cet-footer [data-lane-type="{lane_type}"]').is_visible()

    # 4. Unified Top Visual Memory Band directly above Video (0px when idle; bottom band stays permanently hidden!)
    # Select Clip 1 (0 backward links) -> BOTH bands hidden (0px!)
    page.locator('.h3cet-clip-card[data-clip-id="c1"]').click()
    settle()
    assert not page.locator('.h3cet-mem-row.is-above').is_visible()
    assert not page.locator('.h3cet-mem-row.is-below').is_visible()
    if screenshot_dir and width == 1440:
        page.screenshot(path=str(Path(screenshot_dir) / '01-expanded-empty-lanes.png'))

    # Select Clip 4 (new_scene + memory='selected' with 2 pinned moments) -> Unified top Memory band opens with 2 non-overlapping pills; bottom band stays 0px hidden!
    page.locator('.h3cet-clip-card[data-clip-id="c4"]').click()
    settle()
    assert page.locator('.h3cet-mem-row.is-above').is_visible()
    assert not page.locator('.h3cet-mem-row.is-below').is_visible()
    assert page.locator('.h3cet-mem-row.is-above .h3cet-rail').inner_text().strip() == 'Memory'
    mem_pills_c4 = page.locator('.h3cet-mem-row.is-above [data-bus-pill] text').all_text_contents()
    assert len(mem_pills_c4) == 2, f'Expected 2 pinned moment pills in top Memory band on c4, got {mem_pills_c4}'
    assert any('Pinned moment · Clip 1 (1.4 s)' in t for t in mem_pills_c4), mem_pills_c4
    assert any('Pinned moment · Clip 3 (2.8 s)' in t for t in mem_pills_c4), mem_pills_c4
    pill_rects = page.evaluate("""() => [...document.querySelectorAll('.h3cet-mem-row.is-above [data-bus-pill] rect:not(.h3cet-bus-pill-hit)')].map(r => {
      const b = r.getBoundingClientRect();
      return { top: b.top, bottom: b.bottom };
    })""")
    assert pill_rects[0]['bottom'] <= pill_rects[1]['top'] + 1 or pill_rects[1]['bottom'] <= pill_rects[0]['top'] + 1, f'Overlapping top pills: {pill_rects}'

    # Select Clip 3 (same-scene cut + memory='cast') -> BOTH Cut prev shot (inner tier) + Cast memory (outer tier) stack cleanly ABOVE Video; bottom band stays hidden!
    page.locator('.h3cet-clip-card[data-clip-id="c3"]').click()
    settle()
    assert page.locator('.h3cet-mem-row.is-above').is_visible()
    assert not page.locator('.h3cet-mem-row.is-below').is_visible()
    top_pills_c3 = page.locator('.h3cet-mem-row.is-above [data-bus-pill] text').all_text_contents()
    assert any('Cut prev shot · Clip 2' in t for t in top_pills_c3), top_pills_c3
    assert not any('End of prev' in t for t in top_pills_c3), f'Same-scene cut carry-over on cast clip must not be mislabeled End of prev: {top_pills_c3}'
    assert any('Cast memory · Clip 1 (Nadia)' in t for t in top_pills_c3), top_pills_c3
    assert page.locator('.h3cet-clip-card[data-clip-id="c2"] .h3cet-mem-badge').inner_text().strip() == 'Cut prev'
    c3_pill_rects = page.evaluate("""() => [...document.querySelectorAll('.h3cet-mem-row.is-above [data-bus-pill]')].map(g => {
      const b = g.querySelector('rect').getBoundingClientRect();
      return { text: g.querySelector('text')?.textContent || '', top: b.top, bottom: b.bottom };
    })""")
    assert len(c3_pill_rects) == 2, c3_pill_rects
    assert c3_pill_rects[0]['bottom'] <= c3_pill_rects[1]['top'] + 1 or c3_pill_rects[1]['bottom'] <= c3_pill_rects[0]['top'] + 1, f'Overlapping c3 top pills: {c3_pill_rects}'
    cut_pill = next(p for p in c3_pill_rects if 'Cut prev shot' in p['text'])
    cast_pill = next(p for p in c3_pill_rects if 'Cast memory' in p['text'])
    assert cut_pill['top'] > cast_pill['top'], f'Cut prev shot should sit on inner tier below Cast outer tier: {c3_pill_rects}'
    if screenshot_dir and width == 1440:
        page.screenshot(path=str(Path(screenshot_dir) / '02-expanded-c3-above-below.png'))

    # 5. Performance check: click selection & zoom preserve exact card DOM nodes and stay fast!
    perf = page.evaluate("""() => {
      const c1 = document.querySelector('.h3cet-clip-card[data-clip-id="c1"]');
      const img1 = c1.querySelector('img');
      const t0 = performance.now();
      document.querySelector('.h3cet-clip-card[data-clip-id="c2"]').click();
      document.querySelector('.h3cet-clip-card[data-clip-id="c4"]').click();
      document.querySelector('.h3cet-clip-card[data-clip-id="c3"]').click();
      const clickMs = performance.now() - t0;
      const tz0 = performance.now();
      studio.setZoom(1.5);
      studio.setZoom(2.0);
      studio.setZoom(1.0);
      const zoomMs = performance.now() - tz0;
      // After pool warm-up, subsequent clip clicks and zoom changes must cause ZERO childList adds/removes (avoids ComfyUI :has() full-page restyle!)
      let clickMuts = 0, zoomMuts = 0;
      const obs = new MutationObserver((list) => {
        for (const m of list) if (m.type === 'childList') clickMuts += m.addedNodes.length + m.removedNodes.length;
      });
      obs.observe(document.body, { childList: true, subtree: true });
      document.querySelector('.h3cet-clip-card[data-clip-id="c1"]').click();
      document.querySelector('.h3cet-clip-card[data-clip-id="c2"]').click();
      document.querySelector('.h3cet-clip-card[data-clip-id="c4"]').click();
      document.querySelector('.h3cet-clip-card[data-clip-id="c3"]').click();
      for (const m of obs.takeRecords()) if (m.type === 'childList') clickMuts += m.addedNodes.length + m.removedNodes.length;
      obs.disconnect();
      const obsZ = new MutationObserver((list) => {
        for (const m of list) if (m.type === 'childList') zoomMuts += m.addedNodes.length + m.removedNodes.length;
      });
      obsZ.observe(document.body, { childList: true, subtree: true });
      studio.setZoom(1.5);
      studio.setZoom(2.0);
      studio.setZoom(1.0);
      for (const m of obsZ.takeRecords()) if (m.type === 'childList') zoomMuts += m.addedNodes.length + m.removedNodes.length;
      obsZ.disconnect();
      return {
        sameCard: document.querySelector('.h3cet-clip-card[data-clip-id="c1"]') === c1,
        sameImg: document.querySelector('.h3cet-clip-card[data-clip-id="c1"] img') === img1,
        clickMs,
        zoomMs,
        clickMuts,
        zoomMuts,
        savedExpandedZoom: JSON.parse(localStorage.getItem('h3cx-layout') || '{}').expandedZoom,
      };
    }""")
    assert perf['sameCard'] and perf['sameImg'], f'DOM nodes should not be destroyed on click/zoom: {perf}'
    assert perf['clickMuts'] == 0 and perf['zoomMuts'] == 0, f'Click/zoom must trigger 0 childList DOM mutations after pool warm-up: {perf}'
    assert perf['savedExpandedZoom'] == 1, f'Latest expanded zoom must persist: {perf}'
    assert perf['clickMs'] < 250 and perf['zoomMs'] < 250, f'Expanded click/zoom too slow: {perf}'

    # 6. Prompt Lane stays calm at rest -> clicking Prompt opens Unified Floating Composer!
    assert page.locator('.h3cet-prompt-grid textarea').count() == 0
    assert page.locator('.h3cet-composer').count() == 0

    page.locator('.h3cet-prompt-cell[data-prompt-clip="c2"]').click()
    settle()
    comp = page.locator('.h3cet-composer')
    assert comp.is_visible()
    cbox = comp.bounding_box()
    assert cbox['width'] <= 582, f'Composer width should be ~580px: {cbox}'
    assert cbox['x'] >= 0 and cbox['y'] >= 0 and cbox['x'] + cbox['width'] <= width + 1 and cbox['y'] + cbox['height'] <= height + 1, f'Composer clipped: {cbox}'
    assert page.locator('.h3cet-composer [role="tab"]').count() == 0, 'Old 4-tab modal bar should be gone'
    cam_chip_check = page.evaluate("""() => {
      const comp = document.querySelector('.h3cet-composer');
      const v = comp.querySelector('[data-cam-clip="c2"] .h3cet-chip-v');
      const row = comp.querySelector('.h3cet-chips-row');
      const actions = comp.querySelector('.h3cet-comp-actions');
      const chipHeights = [...row.children].map((el) => Math.round(el.getBoundingClientRect().height));
      const link = comp.querySelector('button.h3cet-link');
      const shotHeights = [...comp.querySelectorAll('button.h3cet-shot-tag')].map((el) => Math.round(el.getBoundingClientRect().height));
      const lenIn = comp.querySelector('.h3cet-chip-length input');
      const emptyLanes = [...document.querySelectorAll('.h3cet-empty-lane')].map((lane) => {
        const b = lane.querySelector('.h3cet-empty-lane-btn')?.getBoundingClientRect();
        const h = lane.querySelector('.h3cet-empty-lane-hint')?.getBoundingClientRect();
        return { type: lane.dataset.addLane, gap: (b && h) ? Math.round((h.left - b.right) * 10) / 10 : -1 };
      });
      return {
        text: v?.textContent,
        truncated: v ? v.scrollWidth - v.clientWidth : -1,
        chipHeights,
        actionsBelowRow: Boolean(actions && row && actions.getBoundingClientRect().top >= row.getBoundingClientRect().bottom),
        linkH: link ? Math.round(link.getBoundingClientRect().height) : 0,
        shotHeights,
        lenInW: lenIn ? Math.round(lenIn.getBoundingClientRect().width) : 0,
        emptyLanes,
      };
    }""")
    assert cam_chip_check['text'] == 'side tracking' and cam_chip_check['truncated'] <= 0, f'Camera chip truncated: {cam_chip_check}'
    assert cam_chip_check['actionsBelowRow'] is True, f'Action bar should sit below chips row: {cam_chip_check}'
    assert all(h == 28 for h in cam_chip_check['chipHeights']), f'Composer chips should be uniform 28px tall: {cam_chip_check}'
    assert cam_chip_check['linkH'] >= 24 and all(h >= 24 for h in cam_chip_check['shotHeights']) and cam_chip_check['lenInW'] >= 24, f'Composer targets < 24px: {cam_chip_check}'
    assert all(l['gap'] >= 8 for l in cam_chip_check['emptyLanes']), f'Empty lane button/hint overlapped: {cam_chip_check}'
    if screenshot_dir and width == 1440:
        page.screenshot(path=str(Path(screenshot_dir) / '03-expanded-composer-one-box.png'))

    # Edit Shot 2 in One box mode + verify Camera chip switches to Shot 2's camera ('handheld'), live persistence, and typing-pause focus retention (>500ms!)
    page.locator('.h3cet-composer [data-shot-tag="1"]').click()
    settle()
    assert page.locator('.h3cet-composer [data-cam-clip="c2"] .h3cet-chip-v').inner_text() == 'handheld', 'Camera chip must track active shot'
    ta = page.locator('.h3cet-composer textarea[data-lane-ta="c2"]')
    ta.click()
    ta.fill('<Subject 1> dives behind the shadowed stone pillar.')
    page.wait_for_timeout(520)  # wait past TYPING_PAUSE (400ms) commit(false)
    focus_ok = page.evaluate("""() => {
      const el = document.querySelector('.h3cet-composer textarea[data-lane-ta="c2"]');
      return document.activeElement === el;
    }""")
    assert focus_ok is True, 'Typing-pause commit(false) must preserve textarea focus inside Floating Composer'
    assert page.evaluate('stored().boxes[1].prompt_spec.shots[1].action_chain.primary_action') == '<Subject 1> dives behind the shadowed stone pillar.'

    # Clicking another clip card while composer is open retargets composer to that clip; dragging header never dismisses it!
    page.locator('.h3cet-clip-card[data-clip-id="c1"]').click()
    settle()
    assert page.evaluate('document.querySelector(".h3cet-composer")?.dataset?.composerClip') == 'c1'
    hbox = page.locator('.h3cet-composer .h3cet-comp-head').bounding_box()
    before_drag = page.locator('.h3cet-composer').bounding_box()
    page.mouse.move(hbox['x'] + hbox['width'] * 0.45, hbox['y'] + hbox['height'] / 2)
    page.mouse.down()
    page.mouse.move(hbox['x'] + hbox['width'] * 0.45 + 140, hbox['y'] + hbox['height'] / 2 + 24, steps=4)
    page.mouse.up()
    settle()
    after_drag = page.locator('.h3cet-composer').bounding_box()
    assert after_drag is not None and after_drag['x'] > before_drag['x'] + 20, f'Composer drag failed or closed on drop: {before_drag} -> {after_drag}'
    # Shrinking the viewport must genuinely re-clamp BOTH the dragged Floating Composer and an open sub-popover (including vertical-only shrink!)
    page.evaluate("""() => {
      const et = editor.expandedTimeline;
      et._composerDraggedPos = { left: 2000, top: 2000 };
      et._positionComposer();
    }""")
    page.locator('.h3cet-composer [data-cam-clip="c1"]').click()
    settle()
    pre_resize = page.locator('.h3cet-composer').bounding_box()
    page.set_viewport_size({'width': 980, 'height': 620})
    settle()
    clamped_box = page.locator('.h3cet-composer').bounding_box()
    clamped_pop = page.locator('.h3cet-popover').bounding_box()
    assert clamped_box is not None and clamped_pop is not None, 'Composer or sub-popover disappeared on viewport resize'
    assert clamped_box['x'] < pre_resize['x'] - 10 and clamped_box['y'] < pre_resize['y'] - 10, (
        f'Expected ResizeObserver/onViewportResize to pull dragged composer inward: {pre_resize} -> {clamped_box}'
    )
    assert clamped_box['x'] >= 0 and clamped_box['y'] >= 0, f'Clamped composer negative coords: {clamped_box}'
    assert clamped_box['x'] + clamped_box['width'] <= 981 and clamped_box['y'] + clamped_box['height'] <= 621, (
        f'Dragged composer overflowed resized 980x620 viewport: {clamped_box}'
    )
    assert clamped_pop['y'] >= 0 and clamped_pop['y'] + clamped_pop['height'] <= 621, (
        f'Open sub-popover overflowed resized 980x620 viewport: {clamped_pop}'
    )
    # Vertical-only shrink (width unchanged, staying above the 500px mobile landscape breakpoint!) must re-clamp both dragged composer & open sub-popover
    page.set_viewport_size({'width': 980, 'height': 520})
    settle()
    v_comp = page.locator('.h3cet-composer').bounding_box()
    v_pop = page.locator('.h3cet-popover').bounding_box()
    assert v_comp is not None and v_comp['y'] + v_comp['height'] <= 521, f'Composer overflowed vertical-only 980x520 resize: {v_comp}'
    assert v_pop is not None and v_pop['y'] >= 0 and v_pop['y'] + v_pop['height'] <= 521, f'Sub-popover overflowed vertical-only 980x520 resize: {v_pop}'
    page.set_viewport_size({'width': width, 'height': height})
    page.keyboard.press('Escape')
    settle()
    page.keyboard.press('Escape')
    settle()
    # Return to Clip 2 for remaining Sections & inline More checks
    page.locator('.h3cet-prompt-cell[data-prompt-clip="c2"]').click()
    settle()

    # Real-Chromium edge-drag trim on c1 while Floating Composer is open on c2:
    # 1) committed left-trim drag must NOT close or hijack c2 composer; 2) 0-delta click on handle must NOT switch selection;
    # 3) single Undo/Redo cleanly reverts & restores the trim!
    lh = page.locator('.h3cet-clip-card[data-clip-id="c1"] .h3cet-edge-handle.left').bounding_box()
    page.mouse.move(lh['x'] + lh['width'] / 2, lh['y'] + lh['height'] / 2)
    page.mouse.down()
    page.mouse.move(lh['x'] + 38, lh['y'] + lh['height'] / 2, steps=5)
    page.mouse.up()
    settle()
    trimmed_in = page.evaluate('stored().boxes[0].trim_in')
    assert isinstance(trimmed_in, int) and trimmed_in > 0, f'Real-Chromium edge trim failed: {trimmed_in}'
    assert page.evaluate('document.querySelector(".h3cet-composer")?.dataset?.composerClip') == 'c2', 'Edge trim must not close or hijack open composer'
    lh_zero = page.locator('.h3cet-clip-card[data-clip-id="c1"] .h3cet-edge-handle.left').bounding_box()
    page.mouse.move(lh_zero['x'] + lh_zero['width'] / 2, lh_zero['y'] + lh_zero['height'] / 2)
    page.mouse.down()
    page.mouse.up()
    settle()
    assert page.evaluate('document.querySelector(".h3cet-composer")?.dataset?.composerClip') == 'c2', '0-delta edge handle click must not hijack composer'
    assert page.evaluate('editor.selected') == 1, '0-delta edge handle click must not steal clip selection'
    page.evaluate('host.history.undo()')
    settle()
    assert page.evaluate('stored().boxes[0].trim_in') is None, 'Single undo must revert edge-drag trim'
    page.evaluate('host.history.redo()')
    settle()
    assert page.evaluate('stored().boxes[0].trim_in') == trimmed_in, 'Single redo must restore edge-drag trim'
    page.evaluate('host.history.undo()')
    settle()

    page.locator('.h3cet-composer [data-shot-tag="1"]').click()
    settle()

    # Expand inline More drawer below hairline divider -> screenshot + verify Seed, How it starts, Plugged in, unique memory count & Something's not right
    page.locator('.h3cet-composer [data-action="toggle-more"]').click()
    settle()
    assert page.locator('.h3cet-more-box').is_visible()
    assert page.locator('.h3cet-fix').is_visible()
    more_text = page.locator('.h3cet-more-box').inner_text()
    assert '1 earlier clip in this scene' in more_text and '2 earlier clips' not in more_text, f'Expected distinct clip count 1: {more_text}'
    more_box = page.locator('.h3cet-composer').bounding_box()
    assert more_box['y'] + more_box['height'] <= height + 1, f'Expanded More composer overflowed viewport: {more_box}'
    if screenshot_dir and width == 1440:
        page.screenshot(path=str(Path(screenshot_dir) / '04-expanded-composer-more.png'))

    # Camera chip & inline length input ([3.5] s) on the borderless chip row
    page.locator('.h3cet-composer [data-cam-clip="c2"]').click()
    settle()
    page.locator('[data-cam-framing="size-insert"]').click()
    settle()
    assert page.evaluate('stored().boxes[1].prompt_spec.shots[1].composition.framing_id') == 'size-insert'

    dur_in = page.locator('.h3cet-composer input[data-dur-input="c2"]')
    dur_in.fill('4.3')
    dur_in.press('Enter')
    settle()
    assert page.evaluate('stored().boxes[1].frames') == 102, f'Expected 4.3s -> 102f, got {page.evaluate("stored().boxes[1].frames")}'

    # Collapse More, switch to Grouped Sections mode -> screenshot with grouped Section dropdown + edit Dialogue!
    page.locator('.h3cet-composer [data-action="toggle-more"]').click()
    settle()
    page.locator('.h3cet-composer [data-action="toggle-sections"]').click()
    settle()
    assert page.locator('.h3cet-sec-bar').is_visible()
    page.locator('.h3cet-composer [data-action="section-picker"]').click()
    settle()
    sec_pos = page.evaluate("""() => {
      const comp = document.querySelector('.h3cet-composer').getBoundingClientRect();
      const pick = document.querySelector('[data-action="section-picker"]').getBoundingClientRect();
      const pop = document.querySelector('.h3cet-sec-menu').getBoundingClientRect();
      return { compX: comp.x, pickX: pick.x, pickBottom: pick.bottom, popX: pop.x, popY: pop.y, popBottom: pop.bottom };
    }""")
    assert abs(sec_pos['popX'] - sec_pos['pickX']) <= 2 and sec_pos['popX'] >= sec_pos['compX'], f'Section menu should left-align cleanly inside composer: {sec_pos}'
    if width == 1440:
        assert sec_pos['popY'] >= sec_pos['pickBottom'] - 1, f'Section menu should open below picker at 1440x900 without covering header: {sec_pos}'
    if screenshot_dir and width == 1440:
        page.screenshot(path=str(Path(screenshot_dir) / '05-expanded-composer-sections.png'))
    page.locator('.h3cet-sec-menu [data-sec-option="dialogue"]').click()
    settle()
    dlg_ta = page.locator('.h3cet-composer textarea[data-sec-dialogue="c2"]')
    assert dlg_ta.input_value() == 'Move—now!'
    dlg_ta.fill('Run—fast!')
    page.wait_for_timeout(240)
    assert page.evaluate('stored().boxes[1].prompt_spec.shots[1].dialogue[0].text') == 'Run—fast!'

    # Escape closes Floating Composer without closing Studio
    page.keyboard.press('Escape')
    settle()
    assert page.locator('.h3cet-composer').count() == 0
    assert page.locator('.h3cx-studio').is_visible()

    # Clicking '+ Video lane' empty lane row enables tracks mode and adds a second video lane, and real drops onto + Audio / + Text lanes succeed cleanly!
    page.locator('.h3cet-empty-lane[data-add-lane="video"] button').click()
    settle()
    assert page.evaluate('stored().tracks?.filter(t => t.type === "video").length') == 2
    assert '2 video lanes' in page.locator('.h3cet-footer-status').inner_text()
    drop_check = page.evaluate("""async () => {
      editor.host.uploadAudio = async () => ({ file: { filename: 'bg2.wav' }, duration: 4, peaks: [0.3, 0.7] });
      const audRow = document.querySelector('.h3cet-empty-lane[data-add-lane="audio"]');
      const txtRow = document.querySelector('.h3cet-empty-lane[data-add-lane="text"]');
      const dtA = new DataTransfer();
      dtA.items.add(new File(['abc'], 'bg2.wav', { type: 'audio/wav' }));
      audRow.dispatchEvent(new DragEvent('drop', { dataTransfer: dtA, bubbles: true, cancelable: true }));
      await new Promise(r => setTimeout(r, 60));
      const dtT = new DataTransfer();
      dtT.items.add(new File([JSON.stringify({ segments: [{ start: 0, end: 1.5, text: 'Run' }] })], 'subs.json', { type: 'application/json' }));
      txtRow.dispatchEvent(new DragEvent('drop', { dataTransfer: dtT, bubbles: true, cancelable: true }));
      await new Promise(r => setTimeout(r, 60));
      return {
        audioErr: editor.audioLanes.message.textContent,
        textErr: editor.audioLanes.textMessage.textContent,
        audioClips: stored().audio_clips?.length,
        textLanes: stored().text_lanes?.length,
      };
    }""")
    assert drop_check['audioErr'] == '' and drop_check['textErr'] == '', f'Multi-track drop error: {drop_check}'
    assert drop_check['audioClips'] == 2 and drop_check['textLanes'] == 1, f'Multi-track drop did not persist: {drop_check}'
    # Undo all multi-track drops + added lanes cleanly back to linear state
    for _ in range(6):
        if not page.evaluate('Boolean(stored().tracks)'):
            break
        page.evaluate('host.history.undo()')
        settle()
    assert not page.evaluate('Boolean(stored().tracks)'), 'Undo should restore pre-tracks state cleanly'

    # Inline .h3cet-decide Delete take dry-run confirmation works end-to-end in real Chromium!
    decide_check = page.evaluate("""async () => {
      let appliedDelete = false;
      const origTakes = editor.host.takes;
      editor.host.takes = async (op, body) => {
        if (op === 'delete' && !body.apply) return { ok: true, count: 1, bytes: 1048576 };
        if (op === 'delete' && body.apply) { appliedDelete = true; return { ok: true, count: 1, bytes: 1048576 }; }
        return { ok: true, box: { in_use: { seed: 101, created: '2026-01-01T00:00:00Z' }, takes: [], warnings: [] } };
      };
      editor.takes.list = {
        box: 'c1',
        found: {
          ok: true,
          box: {
            in_use: { seed: 101, created: '2026-01-01T00:00:00Z' },
            takes: [{ folder: 't2', seed: 999, usable: true, video: { filename: 'c1.mp4' }, thumb: { filename: 'c1.png' } }],
            warnings: [],
          },
        },
      };
      editor.takes.asked = { box: 'c1', signature: '' };
      editor.expandedTimeline.openClipComposer(0);
      document.querySelector('.h3cet-composer [data-action="take-next"]').click();
      document.querySelector('.h3cet-composer [data-action="delete-take"]').click();
      await new Promise(r => setTimeout(r, 40));
      const confirmBtn = document.querySelector('.h3cet-composer [data-action="confirm-take"]');
      const hasConfirm = Boolean(confirmBtn);
      if (confirmBtn) confirmBtn.click();
      await new Promise(r => setTimeout(r, 40));
      editor.expandedTimeline.closeComposer();
      editor.host.takes = origTakes;
      return { hasConfirm, appliedDelete };
    }""")
    assert decide_check == {'hasConfirm': True, 'appliedDelete': True}, f'Inline take delete confirmation failed: {decide_check}'

    # 7. Join popover on seam + Add clip + Undo/Redo + Minimize restores Compact with Viewer & Sidebars!
    page.locator('.h3cet-join-pill[data-join-for="c2"]').click()
    settle()
    page.locator('[data-join-kind="cut"]').click()
    settle()
    assert page.evaluate('stored().boxes[1].cut') is True

    before_count = page.evaluate('stored().boxes.length')
    page.locator('.h3cet-ctx button', has_text='+ Clip').click()
    settle()
    assert page.evaluate('stored().boxes.length') == before_count + 1
    page.evaluate('host.history.undo()')
    settle()
    assert page.evaluate('stored().boxes.length') == before_count
    page.evaluate('host.history.redo()')
    settle()
    assert page.evaluate('stored().boxes.length') == before_count + 1

    expand_btn.click()
    settle()
    assert page.evaluate('studio.layout.expanded') is False
    assert page.locator('.h3cx-player').is_visible()
    assert page.locator('.h3cx-inspector').is_visible()
    assert not page.locator('.h3cet-root').is_visible()
    assert expand_btn.get_attribute('aria-label') == 'Expand timeline'

    assert not page_errors, f'{width}x{height} page errors: {page_errors}'
    assert not console_errors, f'{width}x{height} console errors: {console_errors}'
    page.close()


def run_mobile_and_narrow_regression(browser):
    settle_fn = '() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))'

    # 1. Cold mobile open (390x844, 375x812 portrait & 844x390 landscape) with desktop expanded:true + expandedZoom:2.5 genuinely preserved.
    for mw, mh in [(390, 844), (375, 812), (844, 390)]:
        page = browser.new_page(viewport={'width': mw, 'height': mh}, device_scale_factor=1)
        page.set_default_timeout(10000)
        errs = []
        console_errs = []
        page.on('pageerror', lambda e: errs.append(str(e)))
        page.on('console', lambda m: console_errs.append(m.text) if m.type == 'error' else None)
        attach_routes(page)
        page.goto('https://h3c.test/fixture')
        page.wait_for_function('window.ready === true')
        page.evaluate("() => localStorage.setItem('h3cx-layout', JSON.stringify({expanded: true, expandedZoom: 2.5, zoom: 1}))")
        page.evaluate('() => window.mountStudio({ clearLayout: false, selectIndex: 2 })')
        page.evaluate(settle_fn)
        page.wait_for_timeout(120)

        for label, tab in [('Viewer', 'viewer'), ('Clip', 'clip'), ('Slots', 'references'), ('Timeline', 'timeline'), ('More', 'more')]:
            page.locator('.h3cx-mobile-nav button', has_text=label).click()
            page.evaluate(settle_fn)
            page.wait_for_timeout(80)
            m = page.evaluate("""() => {
              const root = document.querySelector('.h3cx-studio');
              const vis = (sel) => {
                const el = document.querySelector(sel);
                if (!el || el.hidden) return false;
                const cs = getComputedStyle(el);
                if (cs.display === 'none' || cs.visibility === 'hidden') return false;
                const r = el.getBoundingClientRect();
                return r.width > 0 && r.height > 0;
              };
              const lane = document.querySelector('.h3ct-lane');
              const lr = lane?.getBoundingClientRect();
              const navTop = document.querySelector('.h3cx-mobile-nav')?.getBoundingClientRect()?.top ?? window.innerHeight;
              const visRect = lr ? { top: Math.max(0, lr.top), bottom: Math.min(navTop, lr.bottom) } : null;
              const visFrac = (c, p) => (!c || !p || c.height <= 0) ? 0 : Math.max(0, Math.min(c.bottom, p.bottom) - Math.max(c.top, p.top)) / c.height;
              const rr = document.querySelector('.h3ct-ruler')?.getBoundingClientRect();
              const vr = document.querySelector('.h3ct-track')?.getBoundingClientRect();
              const stills = [...document.querySelectorAll('.h3ct-stills button')].map(b => Math.round(b.getBoundingClientRect().width));
              const stackOverlaps = [];
              const stack = document.querySelector('.h3ct-stack');
              if (stack) {
                const nodes = [...stack.querySelectorAll('.h3ct-stack-heading, .h3ct-swap-chip, .h3ct-still, .h3ct-button')]
                  .filter(n => !n.hidden && getComputedStyle(n).display !== 'none' && n.getBoundingClientRect().width > 0)
                  .map(n => ({ t: n.textContent.trim().slice(0, 20), r: n.getBoundingClientRect() }));
                for (let i = 0; i < nodes.length; i++) {
                  for (let j = i + 1; j < nodes.length; j++) {
                    const a = nodes[i].r, b = nodes[j].r;
                    if (a.left < b.right - 2 && b.left < a.right - 2 && a.top < b.bottom - 2 && b.top < a.bottom - 2) {
                      stackOverlaps.push([nodes[i].t, nodes[j].t]);
                    }
                  }
                }
              }
              return {
                ox: document.documentElement.scrollWidth - window.innerWidth,
                expCls: root.classList.contains('h3cx-timeline-expanded'),
                expBtn: vis('.h3cx-expand-track'),
                expNav: vis('.h3cx-expanded-nav'),
                expRoot: vis('.h3cet-root'),
                libToggle: vis('.h3cx-library-toggle'),
                inspToggle: vis('.h3cx-inspector-toggle'),
                compactLane: vis('.h3ct-lane'),
                laneH: lr ? Math.round(lr.height) : 0,
                rulerVis: visFrac(rr, visRect),
                vidTrackVis: visFrac(vr, visRect),
                minStillW: stills.length ? Math.min(...stills) : 0,
                stackOverlaps,
                zoom: document.querySelector('.h3cx-zoom output')?.textContent || '',
              };
            }""")
            assert m['ox'] == 0, f'{mw}x{mh} {tab} horizontal overflow: {m}'
            assert not m['expCls'] and not m['expBtn'] and not m['expNav'] and not m['expRoot'], f'{mw}x{mh} {tab} leaked expanded UI: {m}'
            assert not m['libToggle'] and not m['inspToggle'], f'{mw}x{mh} {tab} leaked desktop header toggles: {m}'
            assert m['zoom'] == '100%', f'{mw}x{mh} {tab} leaked desktop expandedZoom: {m}'
            if tab == 'timeline':
                min_lane = 170 if mh <= 500 else 220
                assert m['compactLane'] and m['laneH'] >= min_lane, f'{mw}x{mh} mobile timeline lane too small: {m}'
                assert m['rulerVis'] > 0.5 and m['vidTrackVis'] > 0.5, f'{mw}x{mh} mobile ruler/clips not visible in viewport: {m}'
                assert m['minStillW'] >= 30, f'{mw}x{mh} mobile still tiles crushed: {m}'
                assert not m['stackOverlaps'], f'{mw}x{mh} CLIP 3 VIDEOS overlapping elements: {m}'

        # Tapping a clip in mobile Timeline stays on Timeline; clicking Edit clip opens Clip Inspector!
        page.locator('.h3cx-mobile-nav button', has_text='Timeline').click()
        page.evaluate(settle_fn)
        page.locator('.h3ct-box').first.click()
        page.evaluate(settle_fn)
        assert page.evaluate('document.querySelector(".h3cx-studio").dataset.mobilePage') == 'timeline', f'{mw}x{mh} clip tap ejected from mobile Timeline'
        assert page.evaluate('editor.selected') == 0
        edit_clip_btn = page.locator('.h3cx-track-toolbar .h3cx-mobile-edit-clip')
        assert edit_clip_btn.is_visible(), f'{mw}x{mh} mobile Edit clip button missing'
        edit_clip_btn.click()
        page.evaluate(settle_fn)
        assert page.evaluate('document.querySelector(".h3cx-studio").dataset.mobilePage') == 'clip', f'{mw}x{mh} Edit clip button did not open Clip Inspector'
        assert not errs and not console_errs, f'{mw}x{mh} mobile errors: {errs} {console_errs}'
        page.close()

    # 2. Tablet (768x1024): Default Classic shows ruler+clips above fold, .h3cx-split-h visible, no leaked Edit clip;
    # Expanded .h3cet-bar & .h3cet-legend have 0px overflow.
    page = browser.new_page(viewport={'width': 768, 'height': 1024}, device_scale_factor=1)
    page.set_default_timeout(10000)
    errs, console_errs = [], []
    page.on('pageerror', lambda e: errs.append(str(e)))
    page.on('console', lambda m: console_errs.append(m.text) if m.type == 'error' else None)
    attach_routes(page)
    page.goto('https://h3c.test/fixture')
    page.wait_for_function('window.ready === true')
    page.evaluate('() => window.mountStudio({ openInspector: false })')
    page.evaluate(settle_fn)
    page.wait_for_timeout(120)
    tab_classic = page.evaluate("""() => {
      const vis = (sel) => {
        const el = document.querySelector(sel);
        if (!el || el.hidden) return false;
        const cs = getComputedStyle(el);
        return cs.display !== 'none' && cs.visibility !== 'hidden' && el.getBoundingClientRect().width > 0 && el.getBoundingClientRect().height > 0;
      };
      const lr = document.querySelector('.h3ct-lane')?.getBoundingClientRect();
      const rr = document.querySelector('.h3ct-ruler')?.getBoundingClientRect();
      const vr = document.querySelector('.h3ct-track')?.getBoundingClientRect();
      const visFrac = (c, p) => (!c || !p || c.height <= 0) ? 0 : Math.max(0, Math.min(c.bottom, p.bottom) - Math.max(c.top, p.top)) / c.height;
      return {
        ox: document.documentElement.scrollWidth - window.innerWidth,
        splitH: vis('.h3cx-split-h'),
        mobileEdit: vis('.h3cx-mobile-edit-clip'),
        rulerVis: visFrac(rr, lr),
        vidTrackVis: visFrac(vr, lr),
      };
    }""")
    assert tab_classic['ox'] == 0 and tab_classic['splitH'] and not tab_classic['mobileEdit'], f'768x1024 Classic regression: {tab_classic}'
    assert tab_classic['rulerVis'] > 0.5 and tab_classic['vidTrackVis'] > 0.5, f'768x1024 Classic clips hidden below fold: {tab_classic}'
    page.locator('.h3cx-expand-track').click()
    page.evaluate(settle_fn)
    page.wait_for_timeout(150)
    tab_exp = page.evaluate("""() => {
      const bar = document.querySelector('.h3cet-bar');
      const leg = document.querySelector('.h3cet-legend');
      const edit = document.querySelector('.h3cx-mobile-edit-clip');
      return {
        ox: document.documentElement.scrollWidth - window.innerWidth,
        barOvf: bar ? bar.scrollWidth - bar.clientWidth : -1,
        legOvf: leg ? leg.scrollWidth - leg.clientWidth : -1,
        mobileEditVis: Boolean(edit && getComputedStyle(edit).display !== 'none' && edit.getBoundingClientRect().width > 0),
      };
    }""")
    assert tab_exp == {'ox': 0, 'barOvf': 0, 'legOvf': 0, 'mobileEditVis': False}, f'768x1024 Expanded overflow/leak: {tab_exp}'
    assert not errs and not console_errs, f'768x1024 errors: {errs} {console_errs}'
    page.close()

    # 3. Narrow desktop (640x800): Expanded bar wraps with 0px overflow; resizing down to Mobile cleanly exits Expanded & closes Composer.
    page = browser.new_page(viewport={'width': 640, 'height': 800}, device_scale_factor=1)
    errs = []
    page.on('pageerror', lambda e: errs.append(str(e)))
    attach_routes(page)
    page.goto('https://h3c.test/fixture')
    page.wait_for_function('window.ready === true')
    page.evaluate('() => window.mountStudio()')
    page.wait_for_timeout(120)
    page.locator('.h3cx-expand-track').click()
    page.wait_for_timeout(150)
    bar_ovf = page.evaluate("""() => {
      const b = document.querySelector('.h3cet-bar');
      return b ? (b.scrollWidth - b.clientWidth) : -1;
    }""")
    assert bar_ovf == 0, f'640x800 .h3cet-bar clipped/overflowed by {bar_ovf}px'
    page.locator('.h3cet-prompt-cell[data-prompt-clip="c2"]').click()
    page.wait_for_timeout(120)
    assert page.locator('.h3cet-composer').is_visible()
    page.set_viewport_size({'width': 390, 'height': 844})
    page.wait_for_timeout(180)
    assert page.locator('.h3cet-composer').count() == 0, 'Composer must close when shrinking into mobile'
    assert not page.evaluate('document.querySelector(".h3cx-studio").classList.contains("h3cx-timeline-expanded")')
    page.evaluate("() => window.studio.setMobilePage('timeline')")
    page.wait_for_timeout(120)
    assert page.locator('.h3ct-lane').is_visible(), 'Compact lane must restore on mobile after desktop expanded'
    page.set_viewport_size({'width': 1440, 'height': 900})
    page.wait_for_timeout(180)
    assert page.evaluate('document.querySelector(".h3cx-studio").classList.contains("h3cx-timeline-expanded")')
    assert not errs, f'640->mobile->desktop page errors: {errs}'
    page.close()

    # 4. Compact & boundary desktop widths (1024px, 1200px, 1280px): Expanded .h3cet-bar stays single-row with 0px overflow,
    # + Clip is unclipped, .h3cti-toggle ("Index") never overflows or overlaps .h3cet-ctx, and More collapses cleanly at <= 1320px.
    page = browser.new_page(viewport={'width': 1024, 'height': 768}, device_scale_factor=1)
    page.set_default_timeout(10000)
    errs, console_errs = [], []
    page.on('pageerror', lambda e: errs.append(str(e)))
    page.on('console', lambda m: console_errs.append(m.text) if m.type == 'error' else None)
    attach_routes(page)
    page.goto('https://h3c.test/fixture')
    page.wait_for_function('window.ready === true')
    page.evaluate('() => window.mountStudio({ openInspector: false })')
    page.evaluate(settle_fn)
    page.locator('.h3cx-expand-track').click()
    page.evaluate(settle_fn)
    page.wait_for_timeout(150)

    measure_bar_js = """() => {
      const bar = document.querySelector('.h3cet-bar');
      const ctx = document.querySelector('.h3cet-ctx');
      const tog = bar?.querySelector('.h3cti-toggle');
      const addBtn = [...document.querySelectorAll('.h3cet-ctx button')].find((b) => b.textContent.trim() === '+ Clip');
      const moreBtn = document.querySelector('.h3cet-ctx button[data-action="ctx-more"]');
      const editBtn = document.querySelector('.h3cet-ctx button[data-action="open-composer"]');
      const moveLeft = document.querySelector('.h3cet-ctx button[data-action="move-left"]');
      const addVid = [...document.querySelectorAll('.h3cet-ctx button')].find((b) => b.textContent.trim() === '+ Video');
      const desel = [...document.querySelectorAll('.h3cet-ctx button')].find((b) => b.textContent.trim() === 'Deselect');
      const clipTag = document.querySelector('.h3cet-ctx .h3cet-clip-tag');
      const vis = (el) => Boolean(el && !el.hidden && getComputedStyle(el).display !== 'none' && el.getBoundingClientRect().width > 0);
      const secondaryInlineVis = ['copy-attributes', 'paste-attributes', 'render-selected', 'duplicate', 'delete']
        .some((a) => vis(document.querySelector(`.h3cet-ctx button[data-action="${a}"]`)));
      const br = bar?.getBoundingClientRect();
      const ar = addBtn?.getBoundingClientRect();
      const tr = tog?.getBoundingClientRect();
      const cr = ctx?.getBoundingClientRect();
      return {
        ox: document.documentElement.scrollWidth - window.innerWidth,
        barOvf: bar ? bar.scrollWidth - bar.clientWidth : -1,
        barHeight: br ? Math.round(br.height) : -1,
        addClipLeft: ar ? ar.left : -1,
        addClipRight: ar ? ar.right : -1,
        addClipInViewport: Boolean(ar && ar.left >= 0 && ar.right <= window.innerWidth),
        primaryVis: vis(clipTag) && vis(editBtn) && vis(moveLeft) && vis(addVid) && vis(desel) && vis(addBtn),
        moreVis: vis(moreBtn),
        secondaryInlineVis,
        togOvf: tog ? tog.scrollWidth - tog.clientWidth : -1,
        togRight: tr ? tr.right : -1,
        ctxLeft: cr ? cr.left : -1,
      };
    }"""

    compact_bar = page.evaluate(measure_bar_js)
    assert compact_bar['ox'] == 0, f'1024x768 document overflow: {compact_bar}'
    assert compact_bar['barOvf'] == 0, f'1024x768 .h3cet-bar overflowed: {compact_bar}'
    assert compact_bar['barHeight'] <= 48, f'1024x768 .h3cet-bar wrapped to multiple rows: {compact_bar}'
    assert compact_bar['addClipInViewport'], f'1024x768 + Clip clipped outside viewport: {compact_bar}'
    assert compact_bar['primaryVis'] and compact_bar['moreVis'] and not compact_bar['secondaryInlineVis'], f'1024x768 toolbar layout mismatch: {compact_bar}'
    assert compact_bar['togOvf'] <= 0, f'1024x768 .h3cti-toggle overflowed: {compact_bar}'
    assert compact_bar['togRight'] <= compact_bar['ctxLeft'] + 0.5, f'1024x768 .h3cti-toggle overlapped .h3cet-ctx: {compact_bar}'

    # Open More menu, verify all 5 secondary actions and Escape focus restoration
    more_btn = page.locator('.h3cet-ctx button[data-action="ctx-more"]')
    more_btn.click()
    page.evaluate(settle_fn)
    menu = page.locator('.h3cet-popover.h3cet-ctx-more-menu')
    assert menu.is_visible(), '1024x768 More popover did not open'
    menu_actions = page.evaluate("""() => [...document.querySelectorAll('.h3cet-ctx-more-menu button[role="menuitem"]')].map((b) => ({
      action: b.dataset.action,
      text: b.textContent.trim(),
      disabled: b.disabled,
    }))""")
    assert [m['action'] for m in menu_actions] == ['copy-attributes', 'paste-attributes', 'render-selected', 'toggle-disable', 'duplicate', 'delete'], f'Unexpected More menu items: {menu_actions}'
    by_action = {m['action']: m for m in menu_actions}
    assert by_action['toggle-disable']['disabled'] is False and by_action['copy-attributes']['disabled'] is False and by_action['paste-attributes']['disabled'] is True, f'Expected Disable & Copy enabled and Paste disabled before copy: {menu_actions}'

    # Escape closes popover and restores focus to More trigger
    page.keyboard.press('Escape')
    page.evaluate(settle_fn)
    assert menu.count() == 0, 'Escape did not close More popover'
    assert page.evaluate('document.activeElement?.dataset?.action') == 'ctx-more', 'Escape did not restore focus to More button'

    # Copy Attrs via More menu enables Paste Attrs on next open
    more_btn.click()
    page.evaluate(settle_fn)
    page.locator('.h3cet-ctx-more-menu button[data-action="copy-attributes"]').click()
    page.evaluate(settle_fn)
    more_btn.click()
    page.evaluate(settle_fn)
    assert page.locator('.h3cet-ctx-more-menu button[data-action="paste-attributes"]').is_enabled(), 'Paste Attrs should be enabled after Copy Attrs'

    # Duplicate and Delete via More menu work end-to-end
    before_count = page.evaluate('editor.state.boxes.length')
    page.locator('.h3cet-ctx-more-menu button[data-action="duplicate"]').click()
    page.evaluate(settle_fn)
    assert page.evaluate('editor.state.boxes.length') == before_count + 1, 'Duplicate from More menu failed'
    more_btn.click()
    page.evaluate(settle_fn)
    page.locator('.h3cet-ctx-more-menu button[data-action="delete"]').click()
    page.evaluate(settle_fn)
    assert page.evaluate('editor.state.boxes.length') == before_count, 'Delete from More menu failed'

    # Verify .h3cti-toggle never overflows or overlaps .h3cet-ctx across 1024px, 1200px, 1280px (compact), and 1440px (wide)
    for vw, vh, expect_compact in [(1024, 768, True), (1200, 768, True), (1280, 800, True), (1440, 900, False)]:
        page.set_viewport_size({'width': vw, 'height': vh})
        page.evaluate('() => { editor.select(0); }')
        page.evaluate(settle_fn)
        page.wait_for_timeout(120)
        for sel_mode in ('single', 'multi'):
            if sel_mode == 'multi':
                page.evaluate('() => { editor.setSelectedIds(editor.state.boxes.slice(0, 2).map((b) => b.id)); }')
                page.evaluate(settle_fn)
            m = page.evaluate(measure_bar_js)
            assert m['ox'] == 0, f'{vw}x{vh} {sel_mode} document overflowed: {m}'
            assert m['barHeight'] <= 48, f'{vw}x{vh} {sel_mode} bar wrapped: {m}'
            assert m['togOvf'] <= 0, f'{vw}x{vh} {sel_mode} .h3cti-toggle overflowed: {m}'
            assert m['togRight'] <= m['ctxLeft'] + 0.5, f'{vw}x{vh} {sel_mode} .h3cti-toggle overlapped .h3cet-ctx: {m}'
            assert m['moreVis'] is expect_compact and m['secondaryInlineVis'] is (not expect_compact), (
                f'{vw}x{vh} {sel_mode} compact={expect_compact} mismatch: {m}'
            )
            assert m['barOvf'] == 0, f'{vw}x{vh} {sel_mode} bar overflowed: {m}'
            assert m['addClipInViewport'], f'{vw}x{vh} {sel_mode} + Clip clipped: {m}'

    # With Takes stepper visible on Clip 1, 1280x800 collapses secondary actions into More so + Clip is never clipped,
    # while 1440x900 keeps Takes stepper and all inline actions on one row with 0px overflow.
    page.evaluate("""() => {
      editor.takes.list = {
        box: editor.state.boxes[0].id,
        found: {
          ok: true,
          box: {
            in_use: { seed: 101, created: '2026-01-01T00:00:00Z' },
            takes: [
              { folder: 't2', seed: 999, usable: true, video: { filename: 'c1.mp4' }, thumb: { filename: 'c1.png' } },
              { folder: 't3', seed: 888, usable: true, video: { filename: 'c1.mp4' }, thumb: { filename: 'c1.png' } },
            ],
            warnings: [],
          },
        },
      };
      editor.takes.asked = { box: editor.state.boxes[0].id, signature: '' };
      editor.select(0);
      editor.expandedTimeline.render();
    }""")
    for vw, vh, expect_compact in [(1280, 800, True), (1440, 900, False)]:
        page.set_viewport_size({'width': vw, 'height': vh})
        page.evaluate(settle_fn)
        page.wait_for_timeout(120)
        m = page.evaluate(measure_bar_js)
        take_vis = page.evaluate('() => { const g = document.querySelector(\'.h3cet-stepper[aria-label="Clip takes"]\'); return Boolean(g && !g.hidden && g.getBoundingClientRect().width > 0); }')
        assert take_vis, f'{vw}x{vh} takes stepper should be visible'
        assert m['ox'] == 0, f'{vw}x{vh} takes document overflowed: {m}'
        assert m['barOvf'] == 0, f'{vw}x{vh} takes bar overflowed: {m}'
        assert m['barHeight'] <= 48, f'{vw}x{vh} takes bar wrapped: {m}'
        assert m['addClipInViewport'], f'{vw}x{vh} takes + Clip clipped: {m}'
        assert m['togOvf'] <= 0, f'{vw}x{vh} takes .h3cti-toggle overflowed: {m}'
        assert m['togRight'] <= m['ctxLeft'] + 0.5, f'{vw}x{vh} takes .h3cti-toggle overlapped .h3cet-ctx: {m}'
        assert m['moreVis'] is expect_compact and m['secondaryInlineVis'] is (not expect_compact), (
            f'{vw}x{vh} takes compact={expect_compact} mismatch: {m}'
        )

    assert not errs and not console_errs, f'1024/1200/1280 errors: {errs} {console_errs}'
    page.close()


def run_viewer_bridges_and_p1_regressions(browser):
    page = browser.new_page(viewport={'width': 1440, 'height': 900}, device_scale_factor=1)
    page.set_default_timeout(10000)
    page_errors, console_errors = [], []
    page.on('pageerror', lambda err: page_errors.append(str(err)))
    page.on('console', lambda msg: console_errors.append(msg.text) if msg.type == 'error' else None)
    attach_routes(page)
    page.goto('https://h3c.test/fixture')
    page.wait_for_function('window.ready === true')
    page.evaluate('() => window.mountStudio({ c4Done: true, selectIndex: 3 })')
    settle = lambda: page.evaluate('() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))')
    settle()

    # 1. Viewer routing (P0): direct top-bar Viewer tab from Expanded, Expanded -> Story -> #h3cx-tab-viewer, and Escape at rest.
    page.locator('button.h3cx-expand-track').click()
    settle()
    assert page.locator('.h3cx-bar #h3cx-tab-viewer').is_visible()
    page.locator('.h3cx-bar #h3cx-tab-viewer').click()
    settle()
    assert page.evaluate('studio.layout.expanded') is False
    assert page.locator('.h3cx-player').is_visible()
    assert not page.locator('.h3cet-root').is_visible()

    page.locator('button.h3cx-expand-track').click()
    settle()
    page.locator('.h3cx-bar #h3cx-tab-story').click()
    settle()
    page.locator('#h3cx-tab-viewer').click()
    settle()
    assert page.evaluate('studio.layout.expanded') is False
    assert page.locator('.h3cx-player').is_visible()
    assert not page.locator('.h3cet-root').is_visible()

    page.locator('button.h3cx-expand-track').click()
    settle()
    page.keyboard.press('Escape')
    settle()
    assert page.locator('.h3cx-studio').is_visible(), 'Escape at rest in Expanded must minimize, not close Studio'
    assert page.evaluate('studio.layout.expanded') is False
    assert page.locator('.h3cx-player').is_visible()

    # 2. Classic real pointer click on .h3ct-bridge-mark (not occluded by .h3ct-seam-handle, no .h3cx-studio scroll!)
    mark = page.locator('.h3ct-bridge-mark').first
    mark.click()
    settle()
    mark_check = page.evaluate("""() => ({
      activeTab: document.querySelector('[data-page="box"] .h3ct-panel-tabs [aria-selected="true"]')?.textContent?.trim(),
      bridgeOpen: Boolean(editor.bridgeDetails?.open),
      studioScrollTop: document.querySelector('.h3cx-studio').scrollTop,
      barTop: Math.round(document.querySelector('.h3cx-bar').getBoundingClientRect().top),
    })""")
    assert mark_check == {'activeTab': 'Continuity', 'bridgeOpen': True, 'studioScrollTop': 0, 'barTop': 0}, mark_check

    # Classic BridgePanel Play opens Viewer & starts playback
    page.locator('.h3cb-root').get_by_role('button', name='Play', exact=True).click()
    page.wait_for_timeout(240)
    play_check = page.evaluate("""() => {
      const vid = document.querySelector('.h3cx-screen video');
      const brBtn = studio.bridgeViewButton;
      return {
        view: studio.view,
        src: vid?.getAttribute('src') || '',
        paused: vid ? vid.paused : true,
        brBtnVis: Boolean(brBtn && !brBtn.hidden),
        brBtnPressed: brBtn?.getAttribute('aria-pressed'),
      };
    }""")
    assert play_check['view'] == 'bridge' and play_check['src'].endswith('/br4.mp4'), play_check
    assert play_check['paused'] is False, f'BridgePanel Play did not start playback: {play_check}'
    assert play_check['brBtnVis'] and play_check['brBtnPressed'] == 'true', play_check
    page.evaluate('() => document.querySelector(".h3cx-screen video")?.pause?.()')

    # 3. Bridge LIVE Denoising Preview + Stop (BEFORE rendered) in BOTH Classic Viewer AND Expanded Timeline
    page.evaluate("""(b64) => {
      host.setActiveRendering({ kind: 'bridge', id: 'c4', index: 4, mode: 'flf2va' });
      host.setWatch({
        running: true, turn: false, step: 7, total: 20,
        preview: { source: 'kj', mime: 'image/svg+xml', data: b64, step: 7, total: 20 },
      });
      studio.refresh();
    }""", LIVE_BRIDGE_PREVIEW_B64)
    settle()
    classic_live = page.evaluate("""() => {
      const img = document.querySelector('.h3cx-screen img.h3cx-live, .h3cx-screen img');
      const stopBtn = document.querySelector('button.h3cx-stop');
      return {
        hasLiveImg: Boolean(img && img.src.startsWith('data:image/svg+xml')),
        badge: document.querySelector('.h3cx-badge')?.textContent?.trim() || '',
        stopVis: Boolean(stopBtn && !stopBtn.hidden && stopBtn.getBoundingClientRect().width > 0),
      };
    }""")
    assert classic_live['hasLiveImg'] and 'bridge before clip 4' in classic_live['badge'].lower() and classic_live['stopVis'], classic_live
    page.locator('button.h3cx-stop').click()
    settle()
    assert page.evaluate('host.stopCalls()') == 1

    # Switch to Expanded Timeline while live bridge render is active -> banner + card overlay + Bridge Composer live preview + Stop
    page.locator('button.h3cx-expand-track').click()
    settle()
    page.evaluate('() => studio.refresh()')
    settle()
    exp_live = page.evaluate("""() => {
      const banner = document.querySelector('.h3cet-live-banner');
      const ov = document.querySelector('.h3cet-bridge-card .h3cet-live-overlay');
      return {
        bannerVis: Boolean(banner && !banner.hidden && banner.getBoundingClientRect().height > 0),
        bannerImg: Boolean(banner?.querySelector('img')),
        bannerText: banner?.textContent?.trim() || '',
        bannerStop: Boolean(banner?.querySelector('button')),
        ovVis: Boolean(ov && !ov.hidden && ov.getBoundingClientRect().height > 0),
        ovImg: Boolean(ov?.querySelector('img')),
        ovStop: Boolean(ov?.querySelector('button')),
      };
    }""")
    assert exp_live['bannerVis'] and exp_live['bannerImg'] and exp_live['bannerStop'], exp_live
    assert 'bridge before clip 4' in exp_live['bannerText'].lower(), exp_live
    assert exp_live['ovVis'] and exp_live['ovImg'] and exp_live['ovStop'], exp_live
    page.locator('.h3cet-live-banner button[data-action="stop-render"]').click()
    settle()
    assert page.evaluate('host.stopCalls()') == 2

    # Return to idle
    page.evaluate("""() => {
      host.setActiveRendering(null);
      host.setWatch({ running: false });
      studio.refresh();
    }""")
    settle()

    # 4. Rendered bridge preview in Expanded: card thumb + inline Play + Watch in Viewer, Bridge Composer video/Viewer/Play join, Join Popover Play bridge, Spacebar on clip & bridge cards!
    card_check = page.evaluate("""() => {
      const card = document.querySelector('.h3cet-bridge-card');
      return {
        hasImg: Boolean(card?.querySelector('img')),
        hasPlay: Boolean(card?.querySelector('[data-action="play-bridge-inline"]')),
        hasWatch: Boolean(card?.querySelector('[data-action="watch-bridge-viewer"]')),
      };
    }""")
    assert card_check == {'hasImg': True, 'hasPlay': True, 'hasWatch': True}, card_check

    page.locator('.h3cet-bridge-card .h3cet-bridge-select').first.focus()
    page.keyboard.press('Space')
    page.wait_for_timeout(240)
    br_space = page.evaluate("""() => {
      const v = document.querySelector('.h3cet-bridge-card video');
      return { hasVideo: Boolean(v), paused: v ? v.paused : true };
    }""")
    assert br_space == {'hasVideo': True, 'paused': False}, f'Space on focused bridge card failed: {br_space}'
    page.keyboard.press('Space')
    settle()

    page.locator('.h3cet-clip-card[data-clip-id="c1"] .h3cet-clip-select').focus()
    page.keyboard.press('Space')
    page.wait_for_timeout(240)
    clip_space = page.evaluate("""() => {
      const v = document.querySelector('.h3cet-clip-card[data-clip-id="c1"] video');
      return { hasVideo: Boolean(v), paused: v ? v.paused : true };
    }""")
    assert clip_space == {'hasVideo': True, 'paused': False}, f'Space on focused clip card failed: {clip_space}'
    page.keyboard.press('Space')
    settle()

    page.locator('.h3cet-bridge-card').first.click()
    settle()
    br_comp = page.evaluate("""() => {
      const comp = document.querySelector('.h3cet-composer');
      const v = comp?.querySelector('video');
      return {
        hasVideo: Boolean(v && v.controls && v.getAttribute('src')?.endsWith('/br4.mp4')),
        hasViewer: Boolean(comp?.querySelector('[data-action="watch-bridge-viewer"]')),
        hasPlayJoin: Boolean(comp?.querySelector('[data-action="play-bridge-join"]')),
      };
    }""")
    assert br_comp == {'hasVideo': True, 'hasViewer': True, 'hasPlayJoin': True}, br_comp
    page.keyboard.press('Escape')
    settle()

    page.locator('.h3cet-join-pill[data-join-for="c4"]').click()
    settle()
    assert page.locator('.h3cet-popover [data-action="play-bridge"]').is_visible()
    page.keyboard.press('Escape')
    settle()

    # 5. Additional P1 checks: Composer 6-takes + long Remembers zero overflow & uncrushed Camera chip; Audio & Edit range deep links.
    page.locator('.h3cet-prompt-cell[data-prompt-clip="c2"]').click()
    settle()
    page.evaluate("""() => {
      editor.state.boxes[1].memory = 'scene_tail';
      const st = structuredClone(STATUS);
      st.boxes[1] = { id: 'c2', status: 'next' };
      st.boxes[3] = { id: 'c4', status: 'done', thumb: { filename: 'c4.png', subfolder: 'h3_continuity', type: 'output' }, video: { file: { filename: 'c4.mp4', subfolder: 'h3_continuity', type: 'output' }, frames: 90, fps: 24 } };
      editor.setStatus(st);
      editor.commit();
    }""")
    settle()
    page.locator('.h3cet-composer select').last.select_option('6')
    settle()
    chips_check = page.evaluate("""() => {
      const comp = document.querySelector('.h3cet-composer');
      const row = comp.querySelector('.h3cet-chips-row');
      const cam = comp.querySelector('[data-cam-clip]');
      const go = comp.querySelector('.h3cet-p-go');
      const cr = comp.getBoundingClientRect();
      const gr = go.getBoundingClientRect();
      return {
        rowOvf: row.scrollWidth - row.clientWidth,
        camW: Math.round(cam.getBoundingClientRect().width),
        goRightDelta: Math.round(gr.right - cr.right),
      };
    }""")
    assert chips_check['rowOvf'] <= 0 and chips_check['camW'] >= 60 and chips_check['goRightDelta'] <= 1, f'Composer chips layout regression: {chips_check}'
    page.keyboard.press('Escape')
    settle()

    # Open full Audio settings -> minimizes & opens Audio Inspector (not Clip!)
    page.locator('.h3cet-audio-clip .h3cet-audio-select').first.click(position={'x': 28, 'y': 40})
    settle()
    page.locator('.h3cet-popover button', has_text='Audio settings').first.click()
    settle()
    audio_link = page.evaluate("""() => ({
      expanded: studio.isTimelineExpanded(),
      kind: studio.inspectorTarget?.kind,
      audioHidden: document.querySelector('.h3cx-page[data-page="audio"]')?.hidden,
    })""")
    assert audio_link == {'expanded': False, 'kind': 'audio', 'audioHidden': False}, audio_link

    # Edit range from Expanded -> minimizes & opens Patch Inspector (not Clip!)
    page.locator('button.h3cx-expand-track').click()
    settle()
    page.evaluate('() => { editor.setPlayhead(10); studio.syncTransport(); }')
    page.locator('.h3c-transport button.h3c-tr-in').click()
    page.evaluate('() => { editor.setPlayhead(50); studio.syncTransport(); }')
    page.locator('.h3c-transport button.h3c-tr-out').click()
    settle()
    page.locator('.h3c-transport button.h3c-tr-edit-chunk').click()
    settle()
    patch_link = page.evaluate("""() => ({
      expanded: studio.isTimelineExpanded(),
      kind: studio.inspectorTarget?.kind,
      patchHidden: document.querySelector('.h3cx-page[data-page="patch"]')?.hidden,
      mainVis: getComputedStyle(document.querySelector('.h3cx-main')).display !== 'none',
    })""")
    assert patch_link == {'expanded': False, 'kind': 'patch', 'patchHidden': False, 'mainVis': True}, patch_link

    assert not page_errors, f'viewer/bridges/p1 page errors: {page_errors}'
    assert not console_errors, f'viewer/bridges/p1 console errors: {console_errors}'
    page.close()


def run_features_1_4_regressions(browser, screenshot_dir=None):
    page = browser.new_page(viewport={'width': 1440, 'height': 900}, device_scale_factor=1)
    page.set_default_timeout(10000)
    page_errors, console_errors = [], []
    page.on('pageerror', lambda err: page_errors.append(str(err)))
    page.on('console', lambda msg: console_errors.append(msg.text) if msg.type == 'error' else None)
    attach_routes(page)
    page.goto('https://h3c.test/fixture')
    page.wait_for_function('window.ready === true')
    page.evaluate('() => window.mountStudio({ c4Done: true, selectIndex: 2 })')
    settle = lambda: page.evaluate('() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))')
    settle()

    # Add a long cast entity name (Feature 1) + a zero-time edit bridge before c3 alongside the flf2va bridge before c4 (Feature 3).
    page.evaluate("""() => {
      const e1 = editor.state.bible.entities.find(e => e.id === 'e1');
      if (e1) e1.name = 'Upper Mirror Causeway';
      editor.state.bridges = [
        { before: 'c3', mode: 'edit', left: 18, right: 19, camera: { movement: 'Push past' }, seam_mode: 'foreground_pass', audio_mode: 'keep_original', prompt: 'Foreground pass into doorway.' },
        { before: 'c4', mode: 'flf2va', frames: 37, camera: { movement: 'Whip-pan' }, prompt: 'Whip-pan blur from alley door into subway hall.' },
      ];
      const st = structuredClone(STATUS);
      st.boxes[3] = { id: 'c4', status: 'done', thumb: { filename: 'c4.png', subfolder: 'h3_continuity', type: 'output' }, video: { file: { filename: 'c4.mp4', subfolder: 'h3_continuity', type: 'output' }, frames: 90, fps: 24 } };
      st.bridges = [
        { box: 'c3', mode: 'edit', left: 18, right: 19, status: 'done', thumb: { filename: 'br4.png', subfolder: 'h3_continuity', type: 'output' }, video: { file: { filename: 'br3.mp4', subfolder: 'h3_continuity', type: 'output' }, frames: 37, fps: 24 } },
        { box: 'c4', mode: 'flf2va', status: 'done', thumb: { filename: 'br4.png', subfolder: 'h3_continuity', type: 'output' }, video: { file: { filename: 'br4.mp4', subfolder: 'h3_continuity', type: 'output' }, frames: 37, fps: 24 } },
      ];
      editor.setStatus(st);
      editor.commit();
    }""")
    settle()

    page.locator('button.h3cx-expand-track').click()
    settle()
    page.locator('.h3cet-clip-card[data-clip-id="c3"]').click()
    settle()

    # Feature 1 + Unified top Memory lane + Crisp bridged join pills
    f1 = page.evaluate("""() => {
      const b1 = document.querySelector('.h3cet-clip-card[data-clip-id="c1"] .h3cet-mem-badge');
      const c1 = document.querySelector('.h3cet-clip-card[data-clip-id="c1"]');
      const b1r = b1?.getBoundingClientRect();
      const c1r = c1?.getBoundingClientRect();
      const b1cs = b1 ? getComputedStyle(b1) : null;
      const topRow = document.querySelector('.h3cet-mem-row.is-above');
      const botRow = document.querySelector('.h3cet-mem-row.is-below');
      const bridgesRow = document.querySelector('.h3cet-bridges-row');
      const topSvg = topRow?.querySelector('svg');
      const topSvgR = topSvg?.getBoundingClientRect();
      const bridgesR = bridgesRow?.getBoundingClientRect();
      const svgPills = [...document.querySelectorAll('.h3cet-mem-row.is-above [data-bus-pill]')].map(g => {
        const rr = g.querySelector('rect')?.getBoundingClientRect();
        const tr = g.querySelector('text')?.getBoundingClientRect();
        return {
          text: g.querySelector('text')?.textContent || '',
          title: g.querySelector('title')?.textContent || '',
          top: rr ? Math.round(rr.top) : 0,
          bottom: rr ? Math.round(rr.bottom) : 0,
          fits: Boolean(rr && tr && tr.left >= rr.left - 0.5 && tr.right <= rr.right + 0.5),
        };
      });
      // Stems reach cleanly onto clip card top border without crossing into Bridges row
      const stemBottoms = [...(topSvg?.querySelectorAll('path') || [])].map(p => p.getBoundingClientRect().bottom);
      const maxStemBottom = stemBottoms.length ? Math.max(...stemBottoms) : 0;
      const joinPills = [...document.querySelectorAll('.h3cet-join-pill')].map(p => ({
        forBox: p.dataset.joinFor,
        text: p.textContent.trim().replace(/\\s+/g, ' '),
        hasBridgeCls: p.classList.contains('has-bridge'),
        hasBridgeDot: Boolean(p.querySelector('.h3cet-join-br-dot')),
      }));
      return {
        badgeEllipsis: b1cs?.textOverflow,
        badgeOverflow: b1cs?.overflowX,
        badgeTitle: b1?.title || '',
        badgeInsideCard: Boolean(b1r && c1r && b1r.width > 0 && b1r.right <= c1r.right + 1 && b1r.left >= c1r.left - 1),
        topRailLabel: topRow?.querySelector('.h3cet-rail')?.textContent?.trim() || '',
        botHidden: Boolean(!botRow || botRow.hidden || getComputedStyle(botRow).display === 'none' || botRow.getBoundingClientRect().height === 0),
        stemsTouchClipTop: Boolean(c1r && maxStemBottom >= c1r.top - 4 && maxStemBottom <= c1r.top + 14),
        stemsNeverCrossBridges: Boolean(!bridgesR || maxStemBottom < bridgesR.top),
        svgPills,
        joinPills,
      };
    }""")
    assert f1['badgeEllipsis'] == 'ellipsis' and f1['badgeOverflow'] == 'hidden' and f1['badgeInsideCard'], f1
    assert 'Upper Mirror Causeway' in f1['badgeTitle'], f1
    assert f1['topRailLabel'] == 'Memory' and f1['botHidden'] is True, f1
    assert f1['stemsTouchClipTop'] and f1['stemsNeverCrossBridges'], f1
    assert len(f1['svgPills']) == 2 and all(p['fits'] for p in f1['svgPills']), f'SVG wire pill text overflowed rect: {f1}'
    assert f1['svgPills'][0]['bottom'] <= f1['svgPills'][1]['top'] + 1 or f1['svgPills'][1]['bottom'] <= f1['svgPills'][0]['top'] + 1, f'Overlapping top wire pills: {f1}'
    assert any('Upper Mirror Causeway' in p['title'] for p in f1['svgPills']), f1
    c3_join = next(p for p in f1['joinPills'] if p['forBox'] == 'c3')
    c4_join = next(p for p in f1['joinPills'] if p['forBox'] == 'c4')
    assert c3_join['text'] == 'Cut' and c3_join['hasBridgeCls'] and c3_join['hasBridgeDot'], c3_join
    assert c4_join['text'] == 'New scene' and '·' not in c4_join['text'] and c4_join['hasBridgeCls'], c4_join
    if screenshot_dir:
        page.screenshot(path=str(Path(screenshot_dir) / '01_unified_top_memory_and_bridges.png'))

    # Feature 3: Dedicated Nested Bridges Sub-Lane (Option A)
    f3 = page.evaluate("""() => {
      const vr = document.querySelector('.h3cet-video-row')?.getBoundingClientRect();
      const br = document.querySelector('.h3cet-bridges-row')?.getBoundingClientRect();
      const sp = document.querySelector('.h3cet-bridge-spacer-box, .h3cet-bridge-spacer')?.getBoundingClientRect();
      const cards = [...document.querySelectorAll('.h3cet-bridges-row .h3cet-bridge-card')].map(c => {
        const r = c.getBoundingClientRect();
        return {
          before: c.dataset.bridgeBefore || c.dataset.bridgeId || '',
          mode: c.dataset.bridgeMode || '',
          text: c.textContent.trim().replace(/\\s+/g, ' '),
          hasImg: Boolean(c.querySelector('img')),
          hasPlay: Boolean(c.querySelector('[data-action="play-bridge-inline"]')),
          hasWatch: Boolean(c.querySelector('[data-action="watch-bridge-viewer"]')),
          left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width,
        };
      });
      let overlaps = 0;
      for (let i = 0; i < cards.length; i++) {
        for (let j = i + 1; j < cards.length; j++) {
          const a = cards[i], b = cards[j];
          if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) overlaps += 1;
        }
      }
      const flf = cards.find(c => c.before === 'c4' || c.mode === 'flf2va');
      const edit = cards.find(c => c.before === 'c3' || c.mode === 'edit');
      const spCenter = sp ? (sp.left + sp.right) / 2 : -999;
      const flfCenter = flf ? (flf.left + flf.right) / 2 : 999;
      return {
        underVideo: Boolean(vr && br && Math.abs(br.top - vr.bottom) <= 2),
        hasSpacer: Boolean(sp && sp.width > 0),
        spacerAligned: Math.abs(spCenter - flfCenter) <= 8,
        flf,
        edit,
        overlaps,
      };
    }""")
    assert f3['underVideo'] and f3['hasSpacer'] and f3['spacerAligned'] and f3['overlaps'] == 0, f3
    assert f3['flf'] and f3['flf']['hasImg'] and f3['flf']['hasPlay'] and f3['flf']['hasWatch'], f3
    assert f3['edit'] and f3['edit']['hasImg'] and f3['edit']['hasPlay'] and f3['edit']['hasWatch'], f3
    assert '18f' in f3['edit']['text'] and '19f' in f3['edit']['text'], f3

    # Feature 2: Live Hover-Enlarge + Persistent Auto-Following Studio PiP (+ live overlay on zero-time edit bridge!)
    page.evaluate("""(b64) => {
      host.setActiveRendering({ kind: 'box', id: 'c2', index: 2 });
      host.setWatch({
        running: true, turn: false, step: 6, total: 20,
        preview: { source: 'kj', mime: 'image/svg+xml', data: b64, step: 6, total: 20 },
      });
      studio.refresh();
    }""", LIVE_BRIDGE_PREVIEW_B64)
    settle()

    page.locator('.h3cet-clip-card[data-clip-id="c2"] .h3cet-live-overlay').hover()
    settle()
    hover_box = page.evaluate("""() => {
      const h = document.querySelector('.h3cet-live-hover');
      const r = h?.getBoundingClientRect();
      return {
        vis: Boolean(h && !h.hidden && r && r.width >= 340),
        hasImg: Boolean(h?.querySelector('img')),
        hasPin: Boolean([...(h?.querySelectorAll('button') || [])].some(b => /Pin PiP/i.test(b.textContent))),
        hasStop: Boolean([...(h?.querySelectorAll('button') || [])].some(b => /^Stop$/i.test(b.textContent.trim()))),
      };
    }""")
    assert hover_box == {'vis': True, 'hasImg': True, 'hasPin': True, 'hasStop': True}, hover_box

    page.locator('.h3cet-live-hover button', has_text='Pin PiP').click()
    settle()
    assert page.locator('.h3cx-live-pip').is_visible()
    assert page.locator('.h3cx-live-pip img').count() == 1

    # Persists across Expanded -> Story -> Cast -> References
    page.locator('.h3cx-bar #h3cx-tab-story').click()
    settle()
    assert page.locator('.h3cx-live-pip').is_visible()
    page.locator('#h3cx-tab-cast').click()
    settle()
    assert page.locator('.h3cx-live-pip').is_visible()
    page.locator('#h3cx-tab-assets').click()
    settle()
    assert page.locator('.h3cx-live-pip').is_visible()

    # Auto-follows when live render advances from Clip 2 -> zero-time edit bridge before c3
    page.evaluate("""(b64) => {
      host.setActiveRendering({ kind: 'bridge', id: 'c3', index: 3, mode: 'edit' });
      host.setWatch({
        running: true, turn: false, step: 12, total: 20,
        preview: { source: 'kj', mime: 'image/svg+xml', data: b64, step: 12, total: 20 },
      });
      studio.refresh();
    }""", LIVE_BRIDGE_PREVIEW_B64)
    settle()
    assert 'bridge before clip 3' in page.locator('.h3cx-live-pip-label').inner_text().lower()

    # Suppresses duplicate when full Viewer shows that exact live bridge; reappears on switching back to Expanded!
    page.locator('#h3cx-tab-viewer').click()
    settle()
    page.evaluate('() => { editor.select(2); studio.refresh(); }')
    settle()
    assert not page.locator('.h3cx-live-pip').is_visible(), 'PiP must suppress duplicate when Viewer shows same live render'
    assert page.evaluate('Boolean(studio._livePipPinned)') is True

    page.locator('button.h3cx-expand-track').click()
    settle()
    assert page.locator('.h3cx-live-pip').is_visible(), 'PiP must reappear on switching away from Viewer'
    # Zero-time edit bridge card in bridgesRow also displays live denoising overlay + Stop!
    edit_live = page.evaluate("""() => {
      const card = document.querySelector('.h3cet-bridges-row .h3cet-bridge-card[data-bridge-before="c3"]');
      const ov = card?.querySelector('.h3cet-live-overlay');
      return {
        ovVis: Boolean(ov && !ov.hidden && ov.getBoundingClientRect().height > 0),
        hasImg: Boolean(ov?.querySelector('img')),
        hasStop: Boolean(ov?.querySelector('button')),
      };
    }""")
    assert edit_live == {'ovVis': True, 'hasImg': True, 'hasStop': True}, edit_live

    # Dragging PiP header moves it clamped inside .h3cx-studio
    pip_before = page.locator('.h3cx-live-pip').bounding_box()
    head_box = page.locator('.h3cx-live-pip-head').bounding_box()
    page.mouse.move(head_box['x'] + 50, head_box['y'] + head_box['height'] / 2)
    page.mouse.down()
    page.mouse.move(head_box['x'] - 240, head_box['y'] - 160, steps=5)
    page.mouse.up()
    settle()
    pip_after = page.locator('.h3cx-live-pip').bounding_box()
    assert pip_after['x'] < pip_before['x'] - 40 and pip_after['y'] < pip_before['y'] - 40, (pip_before, pip_after)
    assert pip_after['x'] >= 0 and pip_after['y'] >= 0 and pip_after['x'] + pip_after['width'] <= 1441 and pip_after['y'] + pip_after['height'] <= 901, pip_after

    # Clicking Stop in PiP invokes host.stop(), and Studio.close() unpins & hides PiP
    stops_before = page.evaluate('host.stopCalls()')
    page.locator('.h3cx-live-pip-stop').click()
    settle()
    assert page.evaluate('host.stopCalls()') == stops_before + 1
    page.evaluate('() => studio.close()')
    settle()
    assert page.evaluate('Boolean(document.querySelector(".h3cx-live-pip")?.hidden) && !studio._livePipPinned') is True

    # Reopen in Expanded idle for Feature 4
    page.evaluate("""() => {
      host.setActiveRendering(null);
      host.setWatch({ running: false });
      studio.open(host);
      studio.setTimelineExpanded(true);
      studio.refresh();
    }""")
    settle()

    # Feature 4: Top-edge Excalidraw Drag-to-Connect Visual Memory + Upward Drag Arch + Visual Mode Diagrams
    c5 = page.locator('.h3cet-clip-card[data-clip-id="c5"]')
    c1 = page.locator('.h3cet-clip-card[data-clip-id="c1"]')
    c5.hover()
    settle()
    port5 = c5.locator('.h3cet-mem-port')
    assert port5.is_visible()
    p5 = port5.bounding_box()
    c5b = c5.bounding_box()
    c1b = c1.bounding_box()
    assert abs((p5['y'] + p5['height'] / 2) - c5b['y']) <= 6, f'.h3cet-mem-port must sit on TOP edge of clip card: port={p5}, card={c5b}'
    page.mouse.move(p5['x'] + p5['width'] / 2, p5['y'] + p5['height'] / 2)
    page.mouse.down()
    page.mouse.move(c1b['x'] + c1b['width'] / 2, c1b['y'] + 8, steps=8)
    settle()
    drag_arch = page.evaluate("""() => {
      const svg = document.querySelector('.h3cet-root.is-mem-dragging .h3cet-drag-svg, .h3cet-root.is-mem-dragging svg');
      const path = svg?.querySelector('path');
      const pr = path?.getBoundingClientRect();
      const c1Top = document.querySelector('.h3cet-clip-card[data-clip-id="c1"]')?.getBoundingClientRect()?.top ?? 0;
      const pill = document.querySelector('.h3cet-root.is-mem-dragging .h3cet-drag-pill, .h3cet-root.is-mem-dragging [data-drag-pill]');
      const pillR = pill?.getBoundingClientRect();
      return {
        hasPath: Boolean(path),
        archesUpward: Boolean(pr && pr.top < c1Top - 10),
        pillVis: Boolean(pillR && pillR.width > 0 && pillR.top >= 0 && pillR.bottom <= c1Top + 16),
        pillText: pill?.textContent?.trim() || '',
      };
    }""")
    assert drag_arch['hasPath'] and drag_arch['archesUpward'], f'Drag wire should arch cleanly upward above clip top: {drag_arch}'
    if screenshot_dir:
        page.screenshot(path=str(Path(screenshot_dir) / '02_top_edge_upward_drag_wire.png'))
    page.mouse.up()
    settle()

    pop_check = page.evaluate("""() => {
      const pop = document.querySelector('.h3cmd-popover');
      const rows = pop ? [...pop.querySelectorAll('.h3cmd-row')] : [];
      return {
        open: Boolean(pop),
        rows: rows.length,
        svgs: pop ? pop.querySelectorAll('.h3cmd-row svg').length : 0,
      };
    }""")
    assert pop_check['open'] and pop_check['rows'] >= 4 and pop_check['svgs'] == pop_check['rows'], pop_check
    page.locator('.h3cmd-popover .h3cmd-row', has_text='Pinned moment').click()
    settle()
    page.locator('.h3cmd-popover button', has_text='Link memory').click()
    settle()
    assert page.evaluate('stored().boxes[4].memory') == 'selected'
    assert page.evaluate('stored().boxes[4].memories.some(m => m.box === "c1")') is True
    assert page.locator('.h3cmd-popover').count() == 0

    # Forward mouse drag (Clip 1 -> Clip 4): auto-resolves header "Clip 4 remembers Clip 1"
    c1.hover()
    settle()
    p1 = c1.locator('.h3cet-mem-port').bounding_box()
    c4b = page.locator('.h3cet-clip-card[data-clip-id="c4"]').bounding_box()
    page.mouse.move(p1['x'] + p1['width'] / 2, p1['y'] + p1['height'] / 2)
    page.mouse.down()
    page.mouse.move(c4b['x'] + c4b['width'] / 2, c4b['y'] + c4b['height'] / 2, steps=8)
    page.mouse.up()
    settle()
    assert 'Clip 4 remembers Clip 1' in page.locator('.h3cmd-popover').inner_text()
    page.keyboard.press('Escape')
    settle()

    # Clip Composer Remembers menu renders all 5 visual mode SVG diagrams without clipping
    page.locator('.h3cet-prompt-cell[data-prompt-clip="c2"]').click()
    settle()
    page.locator('.h3cet-composer [data-mem-clip="c2"]').click()
    settle()
    menu_check = page.evaluate("""() => {
      const m = document.querySelector('.h3cet-mem-menu');
      const r = m?.getBoundingClientRect();
      return {
        open: Boolean(m),
        rows: m ? m.querySelectorAll('.h3cmd-row').length : 0,
        svgs: m ? m.querySelectorAll('.h3cmd-row svg').length : 0,
        ox: m ? m.scrollWidth - m.clientWidth : -1,
        fits: Boolean(r && r.left >= 0 && r.top >= 0 && r.right <= window.innerWidth + 1 && r.bottom <= window.innerHeight + 1),
      };
    }""")
    assert menu_check == {'open': True, 'rows': 5, 'svgs': 5, 'ox': 0, 'fits': True}, menu_check
    page.keyboard.press('Escape')
    page.keyboard.press('Escape')
    settle()

    # Feature 3 zero-bridges auto-hide
    page.evaluate('() => { editor.state.bridges = []; editor.commit(); }')
    settle()
    assert not page.locator('.h3cet-bridges-row').is_visible(), 'bridgesRow must hide when 0 bridges exist'

    assert not page_errors, f'features 1-4 page errors: {page_errors}'
    assert not console_errors, f'features 1-4 console errors: {console_errors}'
    page.close()


def run_chrome_sidebar_minimize_and_text_lane_regressions(browser, screenshot_dir=None):
    settle_fn = '() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))'

    # 1. Desktop (1440x900): Unified top bar height, Inspector close/toggle, Retracted timeline minimize/restore,
    #    bottom toast non-occlusion, and 2 non-overlapping text lanes in Expanded Timeline.
    page = browser.new_page(viewport={'width': 1440, 'height': 900}, device_scale_factor=1)
    page.set_default_timeout(10000)
    errs, console_errs = [], []
    page.on('pageerror', lambda e: errs.append(str(e)))
    page.on('console', lambda m: console_errs.append(m.text) if m.type == 'error' else None)
    attach_routes(page)
    page.goto('https://h3c.test/fixture')
    page.wait_for_function('window.ready === true')
    page.evaluate('() => window.mountStudio()')
    page.evaluate(settle_fn)

    # Top bar single-row check + workspace tabs mounted inside header.h3cx-bar
    bar_metrics = page.evaluate("""() => {
      const bar = document.querySelector('header.h3cx-bar');
      const nav = document.querySelector('header.h3cx-bar nav.h3cx-library-nav');
      const stage = document.querySelector('.h3cx-stage');
      return {
        barH: bar ? Math.round(bar.getBoundingClientRect().height) : 0,
        navInBar: Boolean(nav),
        stageTop: stage ? Math.round(stage.getBoundingClientRect().top) : 0,
      };
    }""")
    assert bar_metrics['navInBar'] and bar_metrics['barH'] <= 52, f'Unified top bar check failed: {bar_metrics}'
    if screenshot_dir:
        page.screenshot(path=str(Path(screenshot_dir) / '03_desktop_unified_chrome.png'))

    # Bottom floating sync toast does not push stage or overlap inspector close button
    stage_top_before = bar_metrics['stageTop']
    page.evaluate('() => studio.showSyncNotice("Updated externally (5 clips) — synced.", { autoHideMs: 0 })')
    page.evaluate(settle_fn)
    toast_check = page.evaluate("""() => {
      const stage = document.querySelector('.h3cx-stage').getBoundingClientRect();
      const toast = document.querySelector('.h3cx-sync-notice').getBoundingClientRect();
      const inspClose = document.querySelector('.h3cx-inspector-close').getBoundingClientRect();
      const overlaps = (a, b) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
      return {
        stageTop: Math.round(stage.top),
        toastVis: toast.width > 0 && toast.height > 0,
        overlapsInspClose: overlaps(toast, inspClose),
      };
    }""")
    assert toast_check['toastVis'] and toast_check['stageTop'] == stage_top_before and not toast_check['overlapsInspClose'], toast_check
    page.locator('.h3cx-sync-notice-dismiss').click()
    page.evaluate(settle_fn)

    # Close Inspector via explicit X button & minimize retracted timeline -> full-height/width Viewer
    page.locator('.h3cx-inspector-close').click()
    page.evaluate(settle_fn)
    assert not page.locator('.h3cx-inspector').is_visible()
    page.locator('.h3cx-minimize-track').click()
    page.evaluate(settle_fn)
    assert not page.locator('footer.h3cx-track').is_visible()
    assert not page.locator('.h3cx-split-h').is_visible()
    if screenshot_dir:
        page.screenshot(path=str(Path(screenshot_dir) / '04_desktop_minimized_timeline_and_inspector.png'))
    # Restore timeline & inspector via top-bar toggles
    page.locator('.h3cx-timeline-toggle').click()
    page.locator('.h3cx-inspector-toggle').click()
    page.evaluate(settle_fn)
    assert page.locator('footer.h3cx-track').is_visible()
    assert page.locator('.h3cx-inspector').is_visible()

    # Expanded Timeline with 2 simultaneous text lanes (EN + PT): distinct non-overlapping vertical rows!
    page.evaluate("""() => {
      const st = editor.state;
      st.tracks = [
        { id: 'v1', type: 'video', name: 'Video 1' },
        { id: 't1', type: 'text', name: 'English' },
        { id: 't2', type: 'text', name: 'Português' },
      ];
      let cursor = 0;
      for (const b of st.boxes) { b.track = 'v1'; b.start = cursor; cursor += b.frames; }
      st.text_lanes = [
        { track: 't1', attachment: { start: 0, source_start: 0, cues: [
          { start: 0.4, end: 2.8, text: 'It was almost eleven at night when I got off the bus' },
          { start: 3.2, end: 5.8, text: 'The street was completely empty under a streetlight' },
        ] } },
        { track: 't2', attachment: { start: 0, source_start: 0, cues: [
          { start: 0.4, end: 2.8, text: 'Eram quase onze da noite quando desci do ônibus' },
          { start: 3.2, end: 5.8, text: 'A rua estava completamente deserta sob o poste' },
        ] } },
      ];
      editor.commit();
    }""")
    page.locator('button.h3cx-expand-track').click()
    page.evaluate(settle_fn)
    text_lanes_check = page.evaluate("""() => {
      const lanes = [...document.querySelectorAll('.h3cet-text-track .h3cet-text-lane')];
      const cues = lanes.map(l => [...l.querySelectorAll('.h3cet-text-cue')].map(c => c.getBoundingClientRect()));
      const rails = [...document.querySelectorAll('.h3cet-text-rail .h3cet-text-rail-item')].map(r => r.textContent.trim());
      return {
        laneCount: lanes.length,
        rails,
        l0Bottom: cues[0]?.[0]?.bottom ?? 0,
        l1Top: cues[1]?.[0]?.top ?? 0,
      };
    }""")
    assert text_lanes_check['laneCount'] == 2 and text_lanes_check['rails'] == ['English', 'Português'], text_lanes_check
    assert text_lanes_check['l0Bottom'] <= text_lanes_check['l1Top'] + 0.5, f'Text lanes overlapped vertically: {text_lanes_check}'
    if screenshot_dir:
        page.screenshot(path=str(Path(screenshot_dir) / '05_expanded_two_text_lanes.png'))
    assert not errs and not console_errs, f'desktop chrome/text errors: {errs} {console_errs}'
    page.close()

    # 2. Tablet (768x1024): Single-row top bar, Inspector starts closed, opens via top-bar toggle, and closes via explicit X button
    page = browser.new_page(viewport={'width': 768, 'height': 1024}, device_scale_factor=1)
    attach_routes(page)
    page.goto('https://h3c.test/fixture')
    page.wait_for_function('window.ready === true')
    page.evaluate('() => window.mountStudio()')
    page.evaluate(settle_fn)
    tab_bar_h = page.evaluate('() => Math.round(document.querySelector("header.h3cx-bar").getBoundingClientRect().height)')
    assert tab_bar_h <= 52, f'768px tablet top bar wrapped onto multiple rows: {tab_bar_h}px'
    assert not page.locator('.h3cx-inspector').is_visible(), 'Tablet should start with Inspector closed'
    page.locator('.h3cx-inspector-toggle').click()
    page.evaluate(settle_fn)
    assert page.locator('.h3cx-inspector').is_visible()
    assert page.locator('.h3cx-inspector-close').is_visible()
    if screenshot_dir:
        page.screenshot(path=str(Path(screenshot_dir) / '06_tablet_inspector_close.png'))
    page.locator('.h3cx-inspector-close').click()
    page.evaluate(settle_fn)
    assert not page.locator('.h3cx-inspector').is_visible()
    # Verify bottom-left toast clears right-docked Live PiP at 768x1024 (<=1320px media query)
    pip_toast_gap = page.evaluate("""() => {
      studio.setLivePipPinned(true);
      studio.showSyncNotice('Updated externally — synced with plenty of status detail.');
      const toast = document.querySelector('.h3cx-toasts .h3cx-sync-notice').getBoundingClientRect();
      const pip = document.querySelector('.h3cx-live-pip').getBoundingClientRect();
      studio.hideSyncNotice();
      studio.setLivePipPinned(false);
      return { toastLeft: Math.round(toast.left), toastRight: Math.round(toast.right), pipLeft: Math.round(pip.left) };
    }""")
    assert pip_toast_gap['toastRight'] <= pip_toast_gap['pipLeft'], f'768px toast overlapped Live PiP: {pip_toast_gap}'
    page.close()

    # 3. Mobile portrait (390x844): Retracted Track Mode timeline scrolled horizontally ->
    #    sticky ruler/stills/track headers stay at left edge above playhead, single-row toolbar & transport!
    page = browser.new_page(viewport={'width': 390, 'height': 844}, device_scale_factor=1, has_touch=True)
    attach_routes(page)
    page.goto('https://h3c.test/fixture')
    page.wait_for_function('window.ready === true')
    page.evaluate("""() => {
      window.mountStudio();
      const st = editor.state;
      st.tracks = [
        { id: 'v1', type: 'video', name: 'Video 1' },
        { id: 't1', type: 'text', name: 'Text 1' },
        { id: 'a1', type: 'audio', name: 'Audio 1' },
      ];
      let cursor = 0;
      for (const b of st.boxes) { b.track = 'v1'; b.start = cursor; cursor += b.frames; }
      editor.commit();
      studio.setMobilePage('timeline');
    }""")
    page.evaluate(settle_fn)
    page.evaluate("""() => {
      const lane = document.querySelector('.h3cx-track .h3ct-lane');
      if (lane) lane.scrollLeft = 90;
    }""")
    page.evaluate(settle_fn)
    mob = page.evaluate("""() => {
      const lane = document.querySelector('.h3cx-track .h3ct-lane');
      const lr = lane.getBoundingClientRect();
      const rh = document.querySelector('.h3ct-ruler-head').getBoundingClientRect();
      const sh = document.querySelector('.h3ct-stills-head').getBoundingClientRect();
      const th = document.querySelector('.h3ct-track-head').getBoundingClientRect();
      const tb = document.querySelector('.h3cx-track-toolbar').getBoundingClientRect();
      const tr = document.querySelector('.h3c-transport').getBoundingClientRect();
      const hint = document.querySelector('.h3cx-track > .h3ct-hint');
      return {
        scrollLeft: lane.scrollLeft,
        rhPinDelta: Math.abs(rh.left - lr.left),
        shPinDelta: Math.abs(sh.left - lr.left),
        thPinDelta: Math.abs(th.left - lr.left),
        rhW: Math.round(rh.width),
        shW: Math.round(sh.width),
        thW: Math.round(th.width),
        toolbarH: Math.round(tb.height),
        transportH: Math.round(tr.height),
        hintHidden: !hint || getComputedStyle(hint).display === 'none',
      };
    }""")
    assert mob['scrollLeft'] > 0, mob
    assert mob['rhPinDelta'] <= 2 and mob['shPinDelta'] <= 2 and mob['thPinDelta'] <= 2, f'Sticky headers did not pin at left edge: {mob}'
    assert mob['rhW'] == mob['shW'] == mob['thW'], f'Left gutter widths misaligned: {mob}'
    assert mob['toolbarH'] <= 48 and mob['transportH'] <= 48, f'Mobile timeline bars wrapped onto multiple rows: {mob}'
    assert mob['hintHidden'], f'Non-problem hint should stay hidden on mobile: {mob}'
    if screenshot_dir:
        page.screenshot(path=str(Path(screenshot_dir) / '07_mobile_timeline_scrolled_sticky.png'))
    page.close()


def run_speed_chip_and_retimed_trim_regressions(browser, screenshot_dir=None):
    settle_fn = '() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))'
    page = browser.new_page(viewport={'width': 1280, 'height': 800}, device_scale_factor=1)
    page.set_default_timeout(10000)
    page_errors, console_errors = [], []
    page.on('pageerror', lambda e: page_errors.append(str(e)))
    page.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
    attach_routes(page)
    page.goto('https://h3c.test/fixture')
    page.wait_for_function('window.ready === true')
    page.evaluate('() => window.mountStudio()')
    page.evaluate(settle_fn)
    page.locator('button.h3cx-expand-track').click()
    page.evaluate(settle_fn)

    # 1. Open Floating Composer for Clip 2 (c2) and verify single-line chips row at 1280x800
    page.locator('.h3cet-prompt-cell[data-prompt-clip="c2"]').click()
    page.evaluate(settle_fn)
    row_check = page.evaluate("""() => {
      const row = document.querySelector('.h3cet-composer .h3cet-chips-row');
      const chips = [...row.children].filter(el => !el.classList.contains('h3cet-grow'));
      const tops = chips.map(c => Math.round(c.getBoundingClientRect().top));
      const speedBtn = row.querySelector('[data-speed-clip="c2"]');
      return {
        chipCount: chips.length,
        maxTopDiff: Math.max(...tops) - Math.min(...tops),
        speedText: speedBtn?.textContent?.trim(),
        speedRetimed: speedBtn?.classList?.contains('is-retimed'),
      };
    }""")
    assert row_check['speedText'] == '1×' and not row_check['speedRetimed'], row_check
    assert row_check['maxTopDiff'] <= 8, f'Chips row wrapped at 1280x800: {row_check}'

    # 2. Click Speed chip -> opens anchored Speed & reverse popover; select 2× preset
    width_before = page.locator('.h3cet-clip-card[data-clip-id="c2"]').bounding_box()['width']
    orig_frames = page.evaluate('stored().boxes[1].frames')
    page.locator('.h3cet-composer [data-speed-clip="c2"]').click()
    page.evaluate(settle_fn)
    pop = page.locator('.h3cet-popover[data-popover="speed-reverse"]')
    assert pop.is_visible()
    assert pop.locator('[data-speed-pitch="c2"]').is_disabled()
    assert pop.locator('[data-speed-reset="c2"]').is_disabled()

    pop.locator('[data-speed-preset="2"]').click()
    page.evaluate(settle_fn)
    after_2x = page.evaluate("""() => {
      const pop = document.querySelector('.h3cet-popover[data-popover="speed-reverse"]');
      const pr = pop?.getBoundingClientRect();
      const card = document.querySelector('.h3cet-clip-card[data-clip-id="c2"]');
      const badge = card?.querySelector('button[data-retime-badge="c2"]');
      const rightHandle = card?.querySelector('.h3cet-edge-handle.right');
      const speedBtn = document.querySelector('.h3cet-composer [data-speed-clip="c2"]');
      const speedIn = pop?.querySelector('[data-speed-input="c2"]');
      const revIn = pop?.querySelector('[data-speed-reverse="c2"]');
      const pitchIn = pop?.querySelector('[data-speed-pitch="c2"]');
      const resetBtn = pop?.querySelector('[data-speed-reset="c2"]');
      const presets = [...(pop?.querySelectorAll('.h3cet-speed-preset') ?? [])];
      const rectOf = (el) => {
        if (!el) return null;
        const r = el.getBoundingClientRect();
        return { left: r.left, right: r.right, top: r.top, bottom: r.bottom, w: r.width, h: r.height };
      };
      const br = rectOf(badge);
      const hr = rectOf(rightHandle);
      const badgeOverlapsHandle = Boolean(
        br && hr && br.left < hr.right && br.right > hr.left && br.top < hr.bottom && br.bottom > hr.top
      );
      return {
        speed: stored().boxes[1].speed,
        frames: stored().boxes[1].frames,
        badgeText: badge?.textContent?.trim(),
        speedBtnText: speedBtn?.textContent?.trim(),
        speedBtnRetimed: speedBtn?.classList?.contains('is-retimed'),
        readout: pop?.querySelector('[data-speed-readout="c2"]')?.textContent?.trim(),
        pitchDisabled: pitchIn?.disabled,
        resetDisabled: resetBtn?.disabled,
        popRole: pop?.getAttribute('role'),
        popModal: pop?.getAttribute('aria-modal'),
        speedBtnHasPopup: speedBtn?.getAttribute('aria-haspopup'),
        speedInRole: speedIn?.getAttribute('role'),
        revInRole: revIn?.getAttribute('role'),
        pitchInRole: pitchIn?.getAttribute('role'),
        activeInPop: Boolean(pop && pop.contains(document.activeElement)),
        popFits: Boolean(pr && pr.left >= 0 && pr.top >= 0 && pr.right <= window.innerWidth + 1 && pr.bottom <= window.innerHeight + 1),
        popOverflowX: pop ? pop.scrollWidth - pop.clientWidth : -1,
        badgeRect: br,
        badgeOverlapsHandle,
        speedBtnRect: rectOf(speedBtn),
        resetBtnRect: rectOf(resetBtn),
        speedWrapRect: rectOf(pop?.querySelector('.h3cet-speed-input-wrap')),
        minPresetW: Math.min(...presets.map(p => p.getBoundingClientRect().width)),
        minPresetH: Math.min(...presets.map(p => p.getBoundingClientRect().height)),
      };
    }""")
    width_after = page.locator('.h3cet-clip-card[data-clip-id="c2"]').bounding_box()['width']
    assert after_2x['speed'] == 2 and after_2x['frames'] == orig_frames, after_2x
    assert after_2x['badgeText'] == '2×' and after_2x['speedBtnText'] == '2×' and after_2x['speedBtnRetimed'], after_2x
    assert after_2x['readout'] == 'Source 3.5 s → On screen 1.8 s', after_2x
    assert not after_2x['pitchDisabled'] and not after_2x['resetDisabled'], after_2x
    assert after_2x['popRole'] == 'dialog' and after_2x['popModal'] == 'true', after_2x
    assert after_2x['speedBtnHasPopup'] == 'dialog', after_2x
    assert after_2x['speedInRole'] is None and after_2x['revInRole'] is None and after_2x['pitchInRole'] is None, after_2x
    assert after_2x['activeInPop'], f'Composer focus trap stole focus from Speed & reverse popover: {after_2x}'
    assert after_2x['popFits'] and after_2x['popOverflowX'] <= 1, after_2x
    assert not after_2x['badgeOverlapsHandle'], f'Retime badge overlaps right trim handle: {after_2x}'
    assert after_2x['badgeRect']['w'] >= 23.5 and after_2x['badgeRect']['h'] >= 23.5, after_2x
    assert after_2x['speedBtnRect']['w'] >= 23.5 and after_2x['speedBtnRect']['h'] >= 23.5, after_2x
    assert after_2x['resetBtnRect']['w'] >= 23.5 and after_2x['resetBtnRect']['h'] >= 23.5, after_2x
    assert after_2x['speedWrapRect']['h'] >= 23.5, after_2x
    assert after_2x['minPresetW'] >= 23.5 and after_2x['minPresetH'] >= 23.5, after_2x
    assert width_after < width_before, f'Expected 2x clip width ({width_after}) < 1x width ({width_before})'

    # 2b. Real-browser focus retention, Tab navigation, ArrowUp stepping in speedIn, and Ctrl+Z undo + live popover sync
    speed_in = pop.locator('[data-speed-input="c2"]')
    speed_in.click()
    page.evaluate(settle_fn)
    assert page.evaluate('document.activeElement?.dataset?.speedInput === "c2"'), 'speedIn must retain focus in real Chromium'
    page.keyboard.press('ArrowUp')
    page.evaluate(settle_fn)
    assert float(speed_in.input_value()) > 2.0, f'ArrowUp should step speedIn natively, got {speed_in.input_value()}'
    speed_in.fill('1.5')
    page.keyboard.press('Enter')
    page.evaluate(settle_fn)
    assert page.evaluate('stored().boxes[1].speed') == 1.5
    assert speed_in.input_value() == '1.50'

    # Tab moves from speedIn to Reverse checkbox without closing popover or escaping to composer
    page.keyboard.press('Tab')
    page.evaluate(settle_fn)
    assert pop.is_visible(), 'Tab must not close Speed & reverse dialog popover'
    assert page.evaluate('document.activeElement?.dataset?.speedReverse === "c2"'), (
        f'Expected Tab from speedIn to focus Reverse checkbox, got {page.evaluate("document.activeElement?.outerHTML")}'
    )

    # Focus committed speedIn and press Ctrl+Z -> runs Studio Undo and syncs open popover live
    # (ArrowUp stepped 2.00 -> 2.05 before fill('1.5'), so undo twice back to 2.00, then redo/undo once)
    speed_in.focus()
    page.evaluate(settle_fn)
    page.keyboard.press('Control+z')
    page.evaluate(settle_fn)
    if page.evaluate('stored().boxes[1].speed') != 2:
        page.keyboard.press('Control+z')
        page.evaluate(settle_fn)
    after_undo = page.evaluate("""() => {
      const pop = document.querySelector('.h3cet-popover[data-popover="speed-reverse"]');
      return {
        speed: stored().boxes[1].speed,
        inputVal: pop?.querySelector('[data-speed-input="c2"]')?.value,
        preset2Active: pop?.querySelector('[data-speed-preset="2"]')?.getAttribute('aria-pressed'),
        readout: pop?.querySelector('[data-speed-readout="c2"]')?.textContent?.trim(),
      };
    }""")
    assert after_undo['speed'] == 2 and after_undo['inputVal'] == '2.00' and after_undo['preset2Active'] == 'true', after_undo

    # Redo (Ctrl+Y) from focused speedIn also updates the open popover live, then Undo back to 2×
    page.keyboard.press('Control+y')
    page.evaluate(settle_fn)
    assert page.evaluate('stored().boxes[1].speed') != 2
    assert float(speed_in.input_value()) == page.evaluate('stored().boxes[1].speed')
    page.keyboard.press('Control+z')
    page.evaluate(settle_fn)
    assert page.evaluate('stored().boxes[1].speed') == 2 and speed_in.input_value() == '2.00'

    if screenshot_dir:
        page.screenshot(path=str(Path(screenshot_dir) / 'speed_chip_popover_1280x800.png'))

    # 3. Escape closes popover and restores focus to live Speed chip
    page.keyboard.press('Escape')
    page.evaluate(settle_fn)
    assert page.locator('.h3cet-popover[data-popover="speed-reverse"]').count() == 0
    focused_attr = page.evaluate('document.activeElement?.dataset?.speedClip ?? null')
    assert focused_attr == 'c2', f'Expected Escape to restore focus to Speed chip, got {focused_attr}'

    # 4. Close composer, click clip card purple 2× badge -> opens Floating Composer + Speed & reverse popover
    page.keyboard.press('Escape')
    page.evaluate(settle_fn)
    assert page.locator('.h3cet-composer').count() == 0
    page.locator('.h3cet-clip-card[data-clip-id="c2"] button[data-retime-badge="c2"]').click()
    page.evaluate(settle_fn)
    assert page.locator('.h3cet-composer[data-composer-clip="c2"]').is_visible()
    assert page.locator('.h3cet-popover[data-popover="speed-reverse"]').is_visible()

    # Toggle Preserve pitch off & Reverse on, then close popover
    page.locator('[data-speed-pitch="c2"]').uncheck()
    page.locator('[data-speed-reverse="c2"]').check()
    page.evaluate(settle_fn)
    assert page.evaluate('stored().boxes[1].reverse') is True
    assert page.evaluate('stored().boxes[1].audio_pitch_preserve') is False
    assert page.locator('.h3cet-composer [data-speed-clip="c2"]').inner_text().strip() == '↺ 2×'
    page.keyboard.press('Escape')
    page.evaluate(settle_fn)

    # 5. Edit durIn on reversed 2× clip -> trims trim_in backward non-destructively without losing speed/reverse/pitch
    dur_in = page.locator('.h3cet-composer input[data-dur-input="c2"]')
    dur_in.fill('1.0')
    dur_in.dispatch_event('change')
    page.evaluate(settle_fn)
    after_trim = page.evaluate("""() => ({
      frames: stored().boxes[1].frames,
      speed: stored().boxes[1].speed,
      reverse: stored().boxes[1].reverse,
      pitch: stored().boxes[1].audio_pitch_preserve,
      trim_in: stored().boxes[1].trim_in,
      trim_out: stored().boxes[1].trim_out,
    })""")
    assert after_trim['frames'] == orig_frames, after_trim
    assert after_trim['speed'] == 2 and after_trim['reverse'] is True and after_trim['pitch'] is False, after_trim
    assert after_trim['trim_in'] == orig_frames - 48 and after_trim['trim_out'] is None, after_trim

    # 6. Narrow viewport wraps chips row cleanly and Speed & reverse popover does not clip < 412px
    page.set_viewport_size({'width': 768, 'height': 900})
    page.evaluate(settle_fn)
    narrow_check = page.evaluate("""() => {
      const comp = document.querySelector('.h3cet-composer');
      const row = comp?.querySelector('.h3cet-chips-row');
      return {
        compOverflowX: comp ? comp.scrollWidth - comp.clientWidth : -1,
        rowOverflowX: row ? row.scrollWidth - row.clientWidth : -1,
      };
    }""")
    assert narrow_check['compOverflowX'] <= 1 and narrow_check['rowOverflowX'] <= 1, narrow_check

    # Test < 412px container width (380px): Speed & reverse popover wraps cleanly with zero clipping
    page.evaluate("""() => {
      const root = document.querySelector('.h3cet-root');
      root.style.maxWidth = '380px';
      editor.expandedTimeline.openClipComposer(1);
    }""")
    page.evaluate(settle_fn)
    page.locator('.h3cet-composer [data-speed-clip="c2"]').click()
    page.evaluate(settle_fn)
    mobile_pop = page.evaluate("""() => {
      const root = document.querySelector('.h3cet-root');
      const rr = root?.getBoundingClientRect();
      const pop = document.querySelector('.h3cet-popover[data-popover="speed-reverse"]');
      const r = pop?.getBoundingClientRect();
      return {
        visible: Boolean(pop && r && r.width > 0),
        left: r?.left ?? -1,
        right: r?.right ?? -1,
        width: r?.width ?? -1,
        rootLeft: rr?.left ?? -1,
        rootRight: rr?.right ?? -1,
        overflowX: pop ? pop.scrollWidth - pop.clientWidth : -1,
      };
    }""")
    assert (
        mobile_pop['visible']
        and mobile_pop['left'] >= mobile_pop['rootLeft'] - 1
        and mobile_pop['right'] <= mobile_pop['rootRight'] + 1
        and mobile_pop['overflowX'] <= 1
    ), mobile_pop
    page.keyboard.press('Escape')
    page.evaluate("() => { document.querySelector('.h3cet-root').style.maxWidth = ''; }")
    page.evaluate(settle_fn)

    # 7. Freeze clip and read-only timeline disable Speed chip and keep retime badge non-interactive
    page.evaluate("""() => {
      editor.state.boxes[0].freeze = { source_take: 't1', source_frame: 0, frames: 48 };
      editor.commit();
      editor.expandedTimeline.openClipComposer(0);
    }""")
    page.evaluate(settle_fn)
    assert page.locator('.h3cet-composer [data-speed-clip="c1"]').is_disabled()

    page.evaluate("""() => {
      editor.state.requires = ['clip-edits-1', 'future-feature-99'];
      editor.render();
      editor.expandedTimeline.openClipComposer(1);
    }""")
    page.evaluate(settle_fn)
    ro_check = page.evaluate("""() => {
      const speedBtn = document.querySelector('.h3cet-composer [data-speed-clip="c2"]');
      const badge = document.querySelector('.h3cet-clip-card[data-clip-id="c2"] [data-retime-badge="c2"]');
      return {
        speedDisabled: Boolean(speedBtn?.disabled),
        badgeTag: badge?.tagName,
      };
    }""")
    assert ro_check['speedDisabled'] and ro_check['badgeTag'] == 'SPAN', ro_check

    assert not page_errors, f'speed chip page errors: {page_errors}'
    assert not console_errors, f'speed chip console errors: {console_errors}'
    page.close()


def run_camera_picker_modal_regression(browser):
    """Verify Visual Camera Picker opened from Expanded Timeline stays open with Floating Composer across
    Movement & Shots tab switches, movement cards, variant/speed/amplitude chips, _renderControlBar, and raw clips."""
    settle_fn = '() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))'
    page = browser.new_page(viewport={'width': 1440, 'height': 900}, device_scale_factor=1)
    page.set_default_timeout(10000)
    page_errors, console_errors = [], []
    page.on('pageerror', lambda err: page_errors.append(str(err)))
    page.on('console', lambda msg: console_errors.append(msg.text) if msg.type == 'error' else None)
    attach_routes(page)
    page.goto('https://h3c.test/fixture')
    page.wait_for_function('window.ready === true')
    page.evaluate('() => window.mountStudio()')
    page.evaluate(settle_fn)
    page.locator('button.h3cx-expand-track').click()
    page.evaluate(settle_fn)

    # 1. Open Floating Composer on Clip 1, click Camera chip -> Visual Picker…
    page.locator('.h3cet-prompt-cell[data-prompt-clip="c1"]').click()
    page.evaluate(settle_fn)
    assert page.locator('.h3cet-composer[data-composer-clip="c1"]').is_visible()

    page.locator('.h3cet-composer [data-cam-clip="c1"]').click()
    page.evaluate(settle_fn)
    page.locator('.h3cet-popover button', has_text='Visual Picker').click()
    page.evaluate(settle_fn)
    assert page.locator('.h3cam').is_visible(), 'CameraPickerModal should be visible'
    assert page.locator('.h3cet-composer').is_visible(), 'Floating Composer should remain visible'

    # 2. Click "Movement & Shots" tab -> BOTH .h3cam and .h3cet-composer remain open
    page.locator('.h3cam .h3cam-mode-btn', has_text='Movement & Shots').click()
    page.evaluate(settle_fn)
    assert page.locator('.h3cam').is_visible(), 'CameraPickerModal must stay open after clicking Movement & Shots'
    assert page.locator('.h3cet-composer').is_visible(), 'Floating Composer must stay open after clicking Movement & Shots'

    # 3. Click a movement card (move-pan) -> BOTH remain open
    page.locator('.h3cam .h3cam-card[data-id="move-pan"]').first.click()
    page.evaluate(settle_fn)
    assert page.locator('.h3cam').is_visible(), 'CameraPickerModal must stay open after clicking movement card'
    assert page.locator('.h3cet-composer').is_visible(), 'Floating Composer must stay open after clicking movement card'

    # 4. Click variant, speed, and amplitude chips -> BOTH remain open
    var_btn = page.locator('.h3cam .h3cam-vchip[data-slot="1"]').nth(1)
    if var_btn.count() > 0:
        var_btn.click()
        page.evaluate(settle_fn)
        assert page.locator('.h3cam').is_visible() and page.locator('.h3cet-composer').is_visible()

    page.locator('.h3cam .h3cam-vchip[aria-label="Camera speed Slow"]').click()
    page.evaluate(settle_fn)
    assert page.locator('.h3cam').is_visible() and page.locator('.h3cet-composer').is_visible()

    page.locator('.h3cam .h3cam-vchip[aria-label="Camera amplitude Large"]').click()
    page.evaluate(settle_fn)
    assert page.locator('.h3cam').is_visible() and page.locator('.h3cet-composer').is_visible()

    # 5. Control bar / timeline re-render while modal is open must NOT close .h3cam
    page.evaluate("""() => {
      editor.expandedTimeline._renderControlBar(editor.state, 0, editor.state.boxes[0]);
      editor.expandedTimeline.render();
    }""")
    page.evaluate(settle_fn)
    assert page.locator('.h3cam').is_visible(), '_renderControlBar/render must not close CameraPickerModal'
    assert page.locator('.h3cet-composer').is_visible(), '_renderControlBar/render must preserve Floating Composer'

    # 6. Apply closes modal cleanly and updates Clip 1 while keeping Floating Composer open
    page.locator('.h3cam .h3cam-actions button.h3ct-primary').click()
    page.evaluate(settle_fn)
    assert page.locator('.h3cam').count() == 0, 'Apply should close CameraPickerModal'
    assert page.locator('.h3cet-composer').is_visible(), 'Floating Composer should stay open after Apply'
    applied_chain = page.evaluate('stored().boxes[0].prompt_spec.shots[0].camera_chain')
    assert applied_chain['movement_id'] == 'move-pan', applied_chain
    assert applied_chain['speed'] == 'slow' and applied_chain['amplitude'] == 'large', applied_chain

    # 7. Raw mode clip with unconstructed editor.promptForm opens Visual Camera Picker cleanly
    page.evaluate("""() => {
      editor.promptForm?.dispose?.();
      editor.promptForm = null;
      const b = editor.state.boxes[0];
      delete b.prompt_spec;
      b.prompt = 'Raw neon rain alley clip.';
      editor.rawPrompt = true;
      editor.commit();
      editor.expandedTimeline.openClipComposer(0);
    }""")
    page.evaluate(settle_fn)
    assert page.evaluate('editor.promptForm == null')
    page.locator('.h3cet-composer [data-cam-clip="c1"]').click()
    page.evaluate(settle_fn)
    page.locator('.h3cet-popover button', has_text='Visual Picker').click()
    page.evaluate(settle_fn)
    assert page.locator('.h3cam').is_visible(), 'CameraPickerModal must open on raw clip when promptForm was null'
    assert page.locator('.h3cet-composer').is_visible(), 'Floating Composer must remain open on raw clip'
    page.locator('.h3cam .h3cam-mode-btn', has_text='Movement & Shots').click()
    page.evaluate(settle_fn)
    assert page.locator('.h3cam').is_visible() and page.locator('.h3cet-composer').is_visible()
    page.locator('.h3cam .h3cam-card[data-id="move-pan"]').first.click()
    page.evaluate(settle_fn)
    page.locator('.h3cam .h3cam-actions button.h3ct-primary').click()
    page.evaluate(settle_fn)
    assert page.locator('.h3cam').count() == 0
    assert 'Camera movement:' in page.evaluate('stored().boxes[0].prompt')
    assert page.locator('.h3cet-composer').is_visible()

    assert not page_errors, f'camera picker page errors: {page_errors}'
    assert not console_errors, f'camera picker console errors: {console_errors}'
    page.close()


def main():
    screenshot_dir = os.environ.get('H3C_SCREENSHOT_DIR')
    if screenshot_dir:
        Path(screenshot_dir).mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        executable = os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE')
        chrome = Path('C:/Program Files/Google/Chrome/Application/chrome.exe')
        if not executable and chrome.is_file():
            executable = str(chrome)
        browser = p.chromium.launch(
            **({'executable_path': executable} if executable else {}),
            headless=True,
            args=['--disable-gpu', '--autoplay-policy=no-user-gesture-required'],
        )
        try:
            for w, h in [(1440, 900), (1280, 800)]:
                run_viewport(browser, w, h, screenshot_dir=screenshot_dir)
                print(f'pass {w}x{h}')
            run_mobile_and_narrow_regression(browser)
            print('pass mobile+tablet+narrow')
            run_viewer_bridges_and_p1_regressions(browser)
            print('pass viewer+bridges+p1')
            run_features_1_4_regressions(browser, screenshot_dir=screenshot_dir)
            print('pass features1-4')
            run_chrome_sidebar_minimize_and_text_lane_regressions(browser, screenshot_dir=screenshot_dir)
            print('pass chrome+sidebar+minimize+text+mobile')
            run_speed_chip_and_retimed_trim_regressions(browser, screenshot_dir=screenshot_dir)
            print('pass speed-chip+retimed-trim')
            run_camera_picker_modal_regression(browser)
            print('pass camera-picker-modal')
        finally:
            browser.close()
    print('pass')


if __name__ == '__main__':
    main()
