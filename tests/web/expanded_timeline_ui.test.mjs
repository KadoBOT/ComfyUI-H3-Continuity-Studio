import test from 'node:test';
import assert from 'node:assert/strict';
import { findAll, installDom } from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import { createEmptyPromptSpec } from '../../web/h3c_prompt_spec.mjs';
import { icon } from '../../web/h3c_icons.mjs';
import { Studio } from '../../web/h3c_studio.mjs';
import { TimelineEditor } from '../../web/h3c_timeline_editor.mjs';
import { collectTextLanes } from '../../web/h3c_expanded_timeline.mjs';
import { getActiveModalLayers } from '../../web/h3c_focus_trap.mjs';
import { historyShortcut } from '../../web/h3c_history.mjs';

function setupStudioDom({ savedLayout = null } = {}) {
  installDom();
  const body = document.createElement('body');
  const docEl = document.createElement('html');
  document.body = body;
  document.documentElement = docEl;
  const proto = Object.getPrototypeOf(document.createElement('div'));
  Object.defineProperty(proto, 'isConnected', {
    configurable: true,
    get() {
      let cur = this;
      while (cur) {
        if (cur === document.body || cur === document.head) return true;
        cur = cur.parentNode;
      }
      return false;
    },
  });
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 1200, bottom: 700, width: 1200, height: 700 });
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.blur ??= function blur() { if (document.activeElement === this) document.activeElement = null; };
  proto.insertBefore ??= function insertBefore(node, ref) {
    node.remove();
    const at = ref ? this.childNodes.indexOf(ref) : -1;
    if (at >= 0) this.childNodes.splice(at, 0, node);
    else this.childNodes.push(node);
    node.parentNode = this;
    return node;
  };
  proto.click = function click() {
    if (!this.disabled) {
      this.dispatchEvent({ type: 'click', target: this, bubbles: true, button: 0, preventDefault() {}, stopPropagation() {} });
    }
  };
  proto.matches ??= function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return selector.split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
      let rest = s;
      const attrs = [];
      rest = rest.replace(/\[([^\]=]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\]/g, (_, name, v1, v2, v3) => {
        attrs.push([name.trim(), v1 ?? v2 ?? v3 ?? null]);
        return '';
      });
      const classes = [];
      rest = rest.replace(/\.([a-zA-Z0-9_-]+)/g, (_, cls) => {
        classes.push(cls);
        return '';
      });
      const wantTag = rest.trim().toLowerCase();
      if (wantTag && wantTag !== '*' && wantTag !== tag) return false;
      for (const cls of classes) {
        if (!this.classList?.contains(cls)) return false;
      }
      for (const [name, expected] of attrs) {
        const actual = this.getAttribute?.(name);
        if (actual == null) return false;
        if (expected !== null && actual !== expected) return false;
      }
      return Boolean(wantTag || classes.length || attrs.length);
    });
  };
  proto.closest ??= function closest(selector) {
    for (let cur = this; cur; cur = cur.parentNode) {
      if (cur.matches?.(selector)) return cur;
    }
    return null;
  };
  proto.querySelectorAll ??= function querySelectorAll(selector) {
    const parts = selector.split(',').map((p) => p.trim()).filter(Boolean);
    return findAll(this, (node) => node !== this && parts.some((p) => node.matches?.(p)));
  };
  proto.querySelector ??= function querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; };
  proto.scrollIntoView ??= () => {};
  proto.pause ??= () => {};
  proto.play ??= () => Promise.resolve();
  proto.load ??= () => {};
  const patchStyle = (node) => {
    node.style.setProperty = function setProperty(k, v) { this[k] = v; };
    node.style.removeProperty = function removeProperty(k) { delete this[k]; };
    return node;
  };
  patchStyle(body);
  patchStyle(docEl);
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => patchStyle(origCreate(tag));
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.window = globalThis;
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.innerWidth = 1440;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  const store = new Map(savedLayout ? [['h3cx-layout', JSON.stringify(savedLayout)]] : []);
  globalThis.localStorage = {
    getItem: (k) => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, String(v)),
  };
  globalThis.CustomEvent ??= class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.detail = init.detail;
    }
    preventDefault() {}
    stopPropagation() {}
  };
  globalThis.getComputedStyle = () => ({ getPropertyValue: () => '', paddingLeft: '0px', paddingRight: '0px' });
  return { store };
}

function makeStudioHost(boxes = null) {
  const state = {
    version: 1,
    prompt: 'Neo-noir night.',
    boxes: boxes ?? [
      { id: 'c1', frames: 90, prompt: 'Alley rain.', seed: 1, cut: true, first: '', last: '', memory: 'scene' },
      { id: 'c2', frames: 85, prompt: 'Sprint.', seed: 2, cut: false, first: '', last: '', memory: 'scene' },
    ],
  };
  let editor;
  const editorHost = {
    text: JSON.stringify(state),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 39,
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: () => '/view',
    changed() { if (editor) editor.stale = false; },
    undoStep() {},
    async queue() {},
    projectAttached: false,
  };
  editor = new TimelineEditor(editorHost);
  const vp = editor.expandedTimeline.viewportEl;
  const origSetZoom = editor.expandedTimeline.setZoom.bind(editor.expandedTimeline);
  editor.expandedTimeline.setZoom = (z, opts) => {
    origSetZoom(z, opts);
    vp.scrollWidth = Math.round(1200 * z);
  };
  vp.clientWidth = 1400;
  vp.scrollWidth = 1400;
  vp.scrollLeft = 0;
  editor.laneEl.scrollWidth = 900;
  editor.laneEl.scrollLeft = 0;

  return {
    editor,
    savedBar: document.createElement('div'),
    watch: () => ({ running: false }),
    runningBox: () => null,
    titleOf: () => '',
  };
}

function makeRichStudioHost() {
  const spec1 = createEmptyPromptSpec();
  spec1.summary = 'Nadia ducks into the rain alley.';
  spec1.shots[0].composition.shot_size = 'Medium wide';
  spec1.shots[0].camera_chain.movement = 'push in';
  spec1.shots[0].action_chain.primary_action = '<Subject 1> crouches behind wet steel barrels.';
  spec1.overall_soundscape = 'Steady neon rain.';

  const spec2 = createEmptyPromptSpec();
  spec2.summary = 'Sprint and whispered warning.';
  spec2.shots = [
    {
      ...createEmptyPromptSpec().shots[0],
      number: 1,
      start_ms: 0,
      transition: '',
      composition: { framing_id: '', shot_size: 'Wide shot', framing: '' },
      camera_chain: { movement_id: '', variant_id: '', position: '', movement: 'side tracking', direction: '', speed: '', amplitude: '', subject_followed: '', secondary_movement_id: '', secondary_variant_id: '', secondary_movement: '', secondary_direction: '', focus: '', depth_of_field: '' },
      action_chain: { initial_state: '', primary_action: '<Subject 1> sprints across puddles.', additional_actions: [] },
      dialogue: [],
      scene_sound: 'Splashing boots.',
    },
    {
      ...createEmptyPromptSpec().shots[0],
      number: 2,
      start_ms: 1900,
      transition: 'cut',
      composition: { framing_id: '', shot_size: 'Close-up', framing: 'Tight' },
      camera_chain: { movement_id: '', variant_id: '', position: '', movement: 'handheld', direction: '', speed: '', amplitude: '', subject_followed: '', secondary_movement_id: '', secondary_variant_id: '', secondary_movement: '', secondary_direction: '', focus: '', depth_of_field: '' },
      action_chain: { initial_state: '', primary_action: '<Subject 1> freezes beneath the archway.', additional_actions: [] },
      dialogue: [{ speakers: ['S1'], identity: '<Subject 1>', language: 'English', text: 'Move now!' }],
      scene_sound: 'Sharp breath.',
    },
  ];
  spec2.overall_soundscape = 'Driving rain.';

  const state = {
    version: 1,
    prompt: 'Neo-noir night.',
    bible: {
      version: 1,
      next: 3,
      entities: [
        { id: 'e1', kind: 'character', name: 'Nadia', description: 'Runner', pictures: ['image17'] },
        { id: 'e2', kind: 'prop', name: 'Keycard', description: 'Brass card', pictures: ['image18'] },
      ],
    },
    pictures: [
      { slot: 'image17', file: { filename: 'nadia.png' } },
      { slot: 'image18', file: { filename: 'card.png' } },
      { slot: 'image20', file: { filename: 'alley.png' } },
    ],
    markers: [
      { id: 'm1', frame: 36, label: 'Beat drop', color: '#e8bc54' },
    ],
    boxes: [
      {
        id: 'c1', frames: 73, seed: 101, cut: true, new_scene: true, first: '', last: '', memory: 'off',
        cast: { '<Subject 1>': 'e1' }, schedule: { entities: ['e1'] },
        beat: 'Nadia hides from the patrol.',
        prompt_spec: spec1,
      },
      {
        id: 'c2', frames: 68, seed: 102, cut: false, first: '', last: '', memory: 'scene',
        schedule: { entities: ['e1'] },
        beat: 'She darts under the archway.',
        prompt_spec: spec2,
      },
      {
        id: 'c3', frames: 73, seed: 103, cut: true, new_scene: true, first: '', last: '', memory: 'cast',
        cast: { '<Subject 1>': 'e1' }, schedule: { entities: ['e1'] },
        beat: 'Turnstile close-up.',
        prompt: 'Legacy raw neon turnstile dolly across @image20.',
        layers: [{ id: 'c3v2', prompt: 'Alt ECU hand swipe.', seed: 302, memory: 'off', first: '', last: '' }],
        switch: { cuts: [{ at: 36, to: 'c3v2' }], fade: 6, sound: 'screen' },
      },
      {
        id: 'c4', frames: 73, seed: 104, cut: true, first: '', last: '', memory: 'selected',
        memories: [{ box: 'c1', frame: 34, label: 'Alley neon glow' }],
        beat: 'Train vanishes into tunnel.',
        prompt: '',
      },
    ],
    bridges: [
      { before: 'c3', mode: 'flf2va', frames: 36, camera: { movement: 'Whip-pan' }, prompt: 'Whip-pan into subway hall.' },
    ],
    audio_clips: [
      {
        slot: 'audio4', title: 'Night Pulse', start: 0, source_start: 0, duration: 15,
        source_duration: 30, peaks: [0.2, 0.6, 0.9, 0.4, 0.7], in_full_video: true,
        file: { filename: 'pulse.wav' },
      },
      {
        slot: 'audio5', title: 'Door Hiss', start: 0, source_start: 0, duration: 10, source_duration: 10,
        peaks: [0.3, 0.8, 0.5],
        box_windows: {
          version: 1,
          source: { type: 'file', file: { filename: 'hiss.wav' } },
          placement: { start: 0, source_start: 0, duration: 10 },
          by_box: { c4: { offset: 0, source_start: 1, duration: 2 } },
        },
        file: { filename: 'hiss.wav' },
      },
    ],
  };

  let editor;
  const editorHost = {
    text: JSON.stringify(state),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 39,
    connected: () => ({
      images: [
        { name: 'image17', title: 'Nadia portrait', preview: '/view?f=nadia.png' },
        { name: 'image18', title: 'Keycard plate', preview: '/view?f=card.png' },
        { name: 'image20', title: 'Alley plate', preview: '/view?f=alley.png' },
      ],
      audios: [{ name: 'audio4', title: 'Night Pulse' }, { name: 'audio5', title: 'Door Hiss' }],
      videos: [],
      video_audios: [],
    }),
    viewUrl: (file) => `/view?filename=${file?.filename ?? 'x.png'}`,
    changed() { if (editor) editor.stale = false; },
    undoStep() {},
    async queue() {},
    async takes() { return { ok: true, box: { in_use: null, takes: [] } }; },
    projectAttached: false,
  };
  editor = new TimelineEditor(editorHost);
  editor.expandedTimeline.viewportEl.clientWidth = 1400;
  editor.status = {
    ok: true,
    boxes: [
      { id: 'c1', status: 'done', thumb: { filename: 'c1.png' }, video: { file: { filename: 'c1.mp4' } } },
      { id: 'c2', status: 'done', thumb: { filename: 'c2.png' }, video: { file: { filename: 'c2.mp4' } } },
      { id: 'c3', status: 'next' },
      { id: 'c4', status: 'pending' },
    ],
    bridges: [{ box: 'c3', status: 'done', thumb: { filename: 'br3.png' }, video: { file: { filename: 'br3.mp4' } } }],
    video_export: { can_build: true, mode: 'full', ready: true },
  };
  editor.statusById = new Map(editor.status.boxes.map((b) => [b.id, b]));
  editor.bridgeById = new Map(editor.status.bridges.map((b) => [b.box, b]));
  return {
    editor,
    savedBar: document.createElement('div'),
    watch: () => ({ running: false }),
    runningBox: () => null,
    titleOf: () => '',
  };
}

test('default layout starts Compact and Expanded CSS covers the full screen above both sidebars', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);

  assert.equal(studio.layout.expanded, false);
  assert.equal(studio.layout.expandedZoom, null);
  assert.equal(studio.root.classList.contains('h3cx-timeline-expanded'), false);
  assert.equal(studio.track.parentNode === studio.root, true);

  const btn = studio.expandTrackBtn;
  assert.ok(btn);
  assert.equal(btn.getAttribute('aria-label'), 'Expand timeline');
  assert.equal(btn.getAttribute('aria-pressed'), 'false');
  assert.doesNotMatch(btn.textContent, /\b(compact|expanded)\b/i);
  assert.equal(btn.children[0].firstChild.getAttribute('d'), icon('maximize').firstChild.getAttribute('d'));

  const css = document.getElementById('h3cx-style')?.textContent ?? '';
  assert.match(css, /\.h3cx-studio\.h3cx-timeline-expanded\s+\.h3cx-main/, 'Expanded view hides .h3cx-main (left & right sidebars + viewer)');
  assert.match(css, /\.h3cx-studio\.h3cx-timeline-expanded\s*>\s*\.h3cx-track/, 'Expanded track fills full Studio width & remaining height');

  const host = makeStudioHost();
  const etCss = document.getElementById('h3cet-style')?.textContent ?? '';
  assert.match(etCss, /\.h3cet-rail\s*\{[^}]*width:\s*68px/, 'Expanded rail matches regular timeline 68px width');
  assert.match(etCss, /\.h3cet-empty-lanes\s*\{[^}]*flex:\s*1 1 auto/, 'Empty addable timeline lanes fill remaining viewport height');
  assert.match(etCss, /\.h3cet-prompt-slot\s*\{[^}]*flex:\s*0 0 auto/, 'Prompt lane never expands vertically to fill viewport');
  assert.match(etCss, /\.h3cet-composer\s*\{[^}]*width:\s*min\(580px/, 'Unified floating composer is 580px wide');
  host.editor.destroy();
});

test('Full-screen Expand/Minimize, separate remembered expandedZoom + smart default when unset, Focus/Mobile/giveBack round-trip', () => {
  const { store } = setupStudioDom({ savedLayout: { zoom: 3, expanded: false } });
  const studio = new Studio();
  document.body.append(studio.root);

  // 14 clips with NO saved expandedZoom -> auto-computes smart zoom instead of inheriting compact zoom (3) or crushing to 1!
  const manyBoxes = Array.from({ length: 14 }, (_, i) => ({
    id: `c${i + 1}`, frames: 90, prompt: `Clip ${i + 1}`, seed: i + 1, cut: i > 0, first: '', last: '', memory: 'off',
  }));
  const host = makeStudioHost(manyBoxes);
  const editor = host.editor;
  studio.host = host;
  studio.borrow();

  // Compact starts with saved compact zoom = 3
  assert.equal(studio.layout.zoom, 3);
  assert.equal(studio.layout.expandedZoom, null);
  assert.equal(editor.zoom, 3);

  // Expand -> full-screen (track stays direct child of studio.root, .h3cx-timeline-expanded active) & smart auto zoom
  studio.expandTrackBtn.click();
  assert.equal(studio.layout.expanded, true);
  assert.equal(studio.root.classList.contains('h3cx-timeline-expanded'), true);
  assert.equal(studio.track.parentNode === studio.root, true);
  assert.equal(studio.expandTrackBtn.getAttribute('aria-label'), 'Minimize timeline');
  assert.equal(studio.expandTrackBtn.children[0].firstChild.getAttribute('d'), icon('minimize').firstChild.getAttribute('d'));
  assert.equal(editor.expandedTimeline.active, true);
  assert.ok(editor.zoom > 1.4 && editor.zoom < 2.6, `Expected smart auto zoom for 14 clips, got ${editor.zoom}`);
  assert.equal(studio.layout.expandedZoom, null, 'Auto zoom does not overwrite user preference until user explicitly zooms');

  // User explicitly zooms to 2.25 in Expanded -> persisted separately as expandedZoom; compact zoom stays 3!
  studio.setZoom(2.25);
  assert.equal(studio.layout.expandedZoom, 2.25);
  assert.equal(studio.layout.zoom, 3);
  assert.equal(JSON.parse(store.get('h3cx-layout')).expandedZoom, 2.25);
  assert.equal(editor.zoom, 2.25);

  // Minimize -> restores compact zoom 3 & flushes hidden compact/inspector views!
  studio.expandTrackBtn.click();
  assert.equal(studio.layout.expanded, false);
  assert.equal(studio.root.classList.contains('h3cx-timeline-expanded'), false);
  assert.equal(editor.expandedTimeline.active, false);
  assert.equal(editor.zoom, 3);

  // Re-expand -> restores user's latest remembered expandedZoom (2.25)!
  studio.expandTrackBtn.click();
  assert.equal(editor.zoom, 2.25);

  // Focus page (Story) temporarily exits full-screen expanded; clicking Expand returns directly to Expanded
  studio.openFocus('story');
  assert.equal(studio.root.classList.contains('h3cx-timeline-expanded'), false);
  assert.equal(editor.expandedTimeline.active, false);
  assert.equal(studio.layout.expanded, true);
  studio.expandTrackBtn.click();
  assert.equal(studio.focusPage, null);
  assert.equal(studio.root.classList.contains('h3cx-timeline-expanded'), true);
  assert.equal(editor.expandedTimeline.active, true);

  // Mobile restores compact; desktop restores expanded
  studio.mobileMedia.matches = true;
  studio.layoutChanged();
  assert.equal(studio.root.classList.contains('h3cx-timeline-expanded'), false);
  studio.mobileMedia.matches = false;
  studio.layoutChanged();
  assert.equal(studio.root.classList.contains('h3cx-timeline-expanded'), true);

  // giveBack cleanly exits expanded mode
  studio.giveBack();
  assert.equal(studio.root.classList.contains('h3cx-timeline-expanded'), false);
  assert.equal(editor.expandedTimeline.active, false);
  editor.destroy();
});

test('No redundant Refs lane, collapsible Above/Below Visual Memory bands (0px when idle), and DOM stability on click & zoom', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);

  const et = editor.expandedTimeline;

  // 1. No redundant Refs lane exists
  assert.equal(findAll(et.root, (n) => n.classList?.contains('h3cet-ref-row')).length, 0, 'Redundant Refs lane is removed');
  assert.equal(et.refRow, undefined);

  // 2. Clip 1 selected (no backward links) -> BOTH Above & Below memory bands are hidden (0px dead space!)
  editor.select(0);
  assert.equal(et.topMemRow.hidden, true, 'Top visual memory band hidden when Clip 1 has no scene links');
  assert.equal(et.botMemRow.hidden, true, 'Bottom visual memory band hidden when Clip 1 has no cast/pinned links');

  // Record exact DOM references before clicking & zooming to prove ZERO DOM destruction!
  const origCard1 = findAll(et.videoGrid, (n) => n.dataset?.clipId === 'c1')[0];
  const origImg1 = findAll(origCard1, (n) => n.tagName === 'IMG')[0];
  const origPrompt1 = findAll(et.promptGrid, (n) => n.dataset?.promptClip === 'c1')[0];
  const origWave1 = findAll(et.audioTrack, (n) => n.classList?.contains('h3cet-audio-wave'))[0];

  // 3. Click Clip 2 (memory='scene' -> unified top Memory band opens, botMemRow stays hidden) + single coalesced render!
  assert.equal(findAll(et.topMemRow, (n) => n.classList?.contains('h3cet-rail-name'))[0]?.textContent, 'Memory');
  let renderCount = 0;
  const origRender = et.render.bind(et);
  et.render = (...args) => { renderCount += 1; return origRender(...args); };
  editor.select(1);
  assert.equal(renderCount, 1, 'Selecting a clip triggers exactly 1 coalesced expandedTimeline.render()');
  assert.equal(et.topMemRow.hidden, false, 'Unified top Memory band opens for Scene memory');
  assert.equal(et.botMemRow.hidden, true, 'Bottom band stays permanently hidden (0px) so nothing crosses Bridges');
  assert.equal(findAll(et.topMemSvg, (n) => n.dataset?.memKind === 'scene').length, 1);

  // 4. Select Clip 3 (memory='cast' -> Cast link routes into unified top Memory band; botMemRow stays hidden!)
  editor.select(2);
  assert.equal(et.topMemRow.hidden, false, 'Unified top Memory band renders Cast memory above Video');
  assert.equal(et.botMemRow.hidden, true, 'Bottom band stays hidden for Cast memory');
  assert.equal(findAll(et.topMemSvg, (n) => n.dataset?.memKind === 'cast').length, 1);

  // 5. Select Clip 4 (same-scene cut + memory='selected' -> automatic Cut prev shot (inner tier 0) + Pinned moment (outer tier 1) unified above!)
  editor.select(3);
  assert.equal(et.topMemRow.hidden, false, 'Unified top Memory band opens for Cut prev shot + Pinned moment');
  assert.equal(et.botMemRow.hidden, true, 'Bottom band stays hidden when Pinned moment is active');
  const tailPath = findAll(et.topMemSvg, (n) => n.dataset?.memKind === 'scene_tail')[0];
  const pinPath = findAll(et.topMemSvg, (n) => n.dataset?.memKind === 'selected')[0];
  assert.ok(tailPath && pinPath, 'Both automatic cut carry-over (scene_tail) and selected render in unified topMemSvg');
  assert.ok(Number(tailPath.getAttribute('data-tier')) < Number(pinPath.getAttribute('data-tier')),
    'Automatic Cut prev shot occupies inner tier closer to clip top than outer pinned moment arc');
  const cutPrevPill = findAll(et.topMemSvg, (n) => n.classList?.contains('h3cet-bus-pill') && n.style.display !== 'none' && n.textContent.includes('Cut prev shot'))[0];
  assert.ok(cutPrevPill, 'Automatic same-scene cut carry-over on memory="selected" labels pill "Cut prev shot" instead of "End of prev"');

  // 6. Connections: Off collapses BOTH bands immediately
  et._connButtons.off.click();
  assert.equal(et.topMemRow.hidden, true);
  assert.equal(et.botMemRow.hidden, true);
  et._connButtons.selection.click();

  // 7. Zooming in/out preserves exact DOM nodes (zero <img> / card / waveform recreation!) and runs 1 zoomOnly render
  renderCount = 0;
  studio.setZoom(2);
  assert.equal(renderCount, 1, 'setZoom triggers exactly 1 render call');
  et.render = origRender;

  assert.equal(findAll(et.videoGrid, (n) => n.dataset?.clipId === 'c1')[0] === origCard1, true, 'Video card DOM node preserved across selection & zoom');
  assert.equal(findAll(origCard1, (n) => n.tagName === 'IMG')[0] === origImg1, true, '<img> thumbnail node preserved across selection & zoom');
  assert.equal(findAll(et.promptGrid, (n) => n.dataset?.promptClip === 'c1')[0] === origPrompt1, true, 'Prompt card DOM node preserved across selection & zoom');
  assert.equal(findAll(et.audioTrack, (n) => n.classList?.contains('h3cet-audio-wave'))[0] === origWave1, true, 'Audio waveform SVG preserved across selection & zoom');
  assert.equal(findAll(origWave1, (n) => n.tagName === 'PATH').length, 1, 'Audio waveform uses single <path> instead of 96 <rect> nodes');
  assert.equal(findAll(origWave1, (n) => n.tagName === 'RECT').length, 0);

  editor.destroy();
});

test('Compact Prompt Lane stays calm at rest; clicking opens Unified Floating Composer (One box / Sections / inline More / Remedies / Takes) & Escape hierarchy', async () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);

  const et = editor.expandedTimeline;

  // 1. At rest (no prompt clicked): Prompt Lane has NO inline textareas or chip docks — just compact preview cards!
  assert.equal(findAll(et.promptGrid, (n) => n.tagName === 'TEXTAREA').length, 0, 'Prompt Lane cards do not show inline editors in advance');
  assert.equal(et._composerEl, null, 'Floating Composer is closed until a prompt card is clicked');

  // 1:1 horizontal alignment across Video & Prompt columns (4 clips + 1 bridge = 5 columns)
  const vCols = findAll(et.videoGrid, (n) => n.classList?.contains('h3cet-clip-col') || n.classList?.contains('h3cet-bridge-col'));
  const pCols = findAll(et.promptGrid, (n) => n.classList?.contains('h3cet-prompt-cell'));
  assert.equal(vCols.length, 5);
  assert.equal(pCols.length, 5);
  for (let i = 0; i < vCols.length; i += 1) {
    assert.equal(pCols[i].style.width, vCols[i].style.width);
  }

  // 2. Click Clip 1 Prompt card -> opens unified Floating Composer in One box mode (NO 4-tab bar!)
  const p1 = findAll(et.promptGrid, (n) => n.dataset?.promptClip === 'c1')[0];
  p1.click();
  assert.ok(et._composerEl, 'Floating Composer opens on Prompt card click');
  assert.equal(et._composerEl.dataset.composerClip, 'c1');
  assert.equal(et._composerEl.dataset.composerMode, 'one-box');
  assert.equal(et._composerEl.dataset.composerMore, '0');
  assert.equal(findAll(et._composerEl, (n) => n.getAttribute?.('role') === 'tab').length, 0, 'Old 4-tab modal is replaced by Unified Floating Composer');

  // Edit prompt inside One box borderless textarea -> updates prompt_spec, editor.promptEl, AND Prompt Lane preview live!
  const ta1 = findAll(et._composerEl, (n) => n.dataset?.laneTa === 'c1')[0];
  assert.ok(ta1);
  ta1.value = '<Subject 1> darts behind rusted barrels.';
  ta1.dispatchEvent({ type: 'input', target: ta1, bubbles: true });
  assert.equal(editor.state.boxes[0].prompt_spec.shots[0].action_chain.primary_action, '<Subject 1> darts behind rusted barrels.');
  assert.ok(editor.state.boxes[0].prompt.includes('darts behind rusted barrels'));
  assert.equal(editor._rawPromptDirty, true);
  assert.ok(p1.textContent.includes('darts behind rusted barrels'));

  // Plug & Mute 40x40 refs right on the composer top strip
  const nadiaRef = findAll(et._composerEl, (n) => n.dataset?.refThumbKey === 'entity:e1')[0];
  assert.ok(nadiaRef);
  nadiaRef.click();
  findAll(et.root, (n) => n.dataset?.action === 'ref-mute')[0].click();
  assert.ok(editor.state.disabled_refs.includes('image17'));
  findAll(et._composerEl, (n) => n.dataset?.refThumbKey === 'entity:e1')[0].click();
  findAll(et.root, (n) => n.dataset?.action === 'ref-mute')[0].click();
  assert.equal(editor.state.disabled_refs.includes('image17'), false);

  let addedCast = null;
  editor.cast.addToClip = (boxId, entityId) => { addedCast = { boxId, entityId }; };
  findAll(et._composerEl, (n) => n.dataset?.plugClip === 'c1')[0].click();
  findAll(et.root, (n) => n.dataset?.plugKey === 'entity:e2')[0].click();
  assert.deepEqual(addedCast, { boxId: 'c1', entityId: 'e2' });

  // Bottom inline borderless chip row: inline length ([3.5] s), Camera, 1..6 takes, warm off-white Generate / Try again pill
  findAll(et._composerEl, (n) => n.dataset?.camClip === 'c1')[0].click();
  findAll(et.root, (n) => n.dataset?.camFraming === 'size-insert')[0].click();
  assert.equal(editor.state.boxes[0].prompt_spec.shots[0].composition.framing_id, 'size-insert');

  const durIn1 = findAll(et._composerEl, (n) => n.dataset?.durInput === 'c1')[0];
  assert.ok(durIn1, 'Inline length input is present on chip row');
  durIn1.value = '3.8';
  durIn1.dispatchEvent({ type: 'change', target: durIn1 });
  assert.equal(editor.state.boxes[0].frames, 90, 'Inline length snaps to H3 frame grid (90f)');

  const batchSel = findAll(et._composerEl, (n) => n.dataset?.batchClip === 'c1')[0];
  batchSel.value = '3';
  batchSel.dispatchEvent({ type: 'change', target: batchSel });
  assert.equal(editor.countInput.value, '3');

  let queuedCall = null;
  editor.queueBox = async (cnt, opts) => { queuedCall = { cnt, opts }; return { queued: cnt, requested: cnt }; };
  const go1 = findAll(et._composerEl, (n) => n.dataset?.goClip === 'c1')[0];
  assert.ok(go1.textContent.includes('Try again'), `Rendered clip 1 pill shows Try again, got ${go1.textContent}`);
  go1.click();
  await Promise.resolve();
  assert.deepEqual(queuedCall, { cnt: 3, opts: { rebuild: false } });
  assert.equal(editor.countInput.value, '1');

  // 3. Toggle to Grouped Sections mode: single Section [Summary v] · N of 6 written grouped dropdown + Advanced switch
  findAll(et._composerEl, (n) => n.dataset?.action === 'toggle-sections')[0].click();
  assert.equal(et._composerEl.dataset.composerMode, 'sections');
  const secCountText = findAll(et._composerEl, (n) => n.dataset?.secCount === 'c1')[0]?.textContent ?? '';
  assert.match(secCountText, /\d+ of 6 written/, 'Sections header shows N of 6 written');
  const advSwitch = findAll(et._composerEl, (n) => n.dataset?.action === 'toggle-advanced')[0];
  assert.equal(advSwitch.getAttribute('role'), 'switch');
  assert.equal(advSwitch.getAttribute('aria-checked'), 'false');
  advSwitch.click();
  assert.equal(editor.state.boxes[0].prompt_spec.advanced, true, 'Advanced switch persists spec.advanced');
  assert.ok(findAll(et._composerEl, (n) => n.dataset?.secStyle === 'c1').length === 1, 'Advanced reveals Clip style override in Summary');

  // Grouped Section dropdown menu (The clip / Its shots / Its sound)
  findAll(et._composerEl, (n) => n.dataset?.action === 'section-picker')[0].click();
  const groupHeads = findAll(et.root, (n) => n.classList?.contains('h3cet-menu-head')).map((n) => n.textContent);
  assert.deepEqual(groupHeads, ['The clip', 'Its shots', 'Its sound']);
  findAll(et.root, (n) => n.dataset?.secOption === 'summary')[0].click();
  const sumTa = findAll(et._composerEl, (n) => n.dataset?.secSummary === 'c1')[0];
  sumTa.value = 'Rainy alley hideout.';
  sumTa.dispatchEvent({ type: 'input', target: sumTa });
  assert.equal(editor.state.boxes[0].prompt_spec.summary, 'Rainy alley hideout.');

  // Toggle back to One box
  findAll(et._composerEl, (n) => n.dataset?.action === 'toggle-sections')[0].click();
  assert.equal(et._composerEl.dataset.composerMode, 'one-box');

  // 4. Expand inline More drawer below hairline divider (Seed, Roll, Last Frame disabled guard, Plugged in list, Something's not right)
  const moreBtn = findAll(et._composerEl, (n) => n.dataset?.action === 'toggle-more')[0];
  assert.equal(moreBtn.getAttribute('aria-expanded'), 'false');
  moreBtn.click();
  assert.equal(et._composerEl.dataset.composerMore, '1');
  assert.equal(findAll(et._composerEl, (n) => n.dataset?.action === 'toggle-more')[0].getAttribute('aria-expanded'), 'true');
  const lastSel1 = findAll(et._composerEl, (n) => n.dataset?.moreLast === 'c1')[0];
  assert.equal(lastSel1.disabled, true, 'Ends on picture stays disabled when next clip continues');
  const oldSeed = editor.state.boxes[0].seed;
  findAll(et._composerEl, (n) => n.dataset?.moreRollSeed === 'c1')[0].click();
  assert.notEqual(editor.state.boxes[0].seed, oldSeed);
  const plugListText = findAll(et._composerEl, (n) => n.dataset?.pluggedList === 'c1')[0]?.textContent ?? '';
  assert.ok(plugListText.includes('Nadia') && plugListText.includes('In this clip'), 'Plugged in list shows entity + Role label');

  // "Generate one in Classic" opens Classic on Still target
  let minimizedDetail = null;
  studio.root.addEventListener('h3c-minimize-expanded', (e) => { minimizedDetail = e.detail; });
  const genFirstStill = findAll(et._composerEl, (n) => n.dataset?.action === 'gen-still-first')[0];
  assert.ok(genFirstStill && genFirstStill.textContent === 'Generate one in Classic');
  genFirstStill.click();
  assert.equal(minimizedDetail?.stillBoxId, 'c1');
  assert.equal(minimizedDetail?.stillKind, 'first');
  studio.setTimelineExpanded(true);

  // Reopen Clip 1, test Something's not right 1-click remedies & plain-English Remembers + "Use the end of the clip before instead"
  // Add a 3rd same-scene clip continuing after Clip 2 so Clip 3 has sceneHasPriorContinuation === true
  editor.state.boxes[2].new_scene = false;
  editor.state.boxes[2].memory = 'scene';
  editor.commit();
  et.openClipComposer(2, null, null, { openMore: true });
  const tailLink = findAll(et._composerEl, (n) => n.dataset?.action === 'memory-tail')[0];
  assert.ok(tailLink && tailLink.textContent.includes('Use the end of the clip before instead'));
  tailLink.click();
  assert.equal(editor.state.boxes[2].memory, 'scene_tail', '1-click tail link switches memory to scene_tail');

  // Something's not right remedies on Clip 3: (1) set memory='off' -> remedy 1 enables 'scene'; (2) remedy 2 rolls seed + queues new take
  editor.state.boxes[2].memory = 'off';
  editor.commit();
  const fixMem = findAll(et._composerEl, (n) => n.dataset?.fix === 'memory')[0];
  assert.ok(fixMem && !fixMem.disabled);
  fixMem.click();
  assert.equal(editor.state.boxes[2].memory, 'scene', 'Remedy 1 enables scene memory');

  const seedBeforeFix = editor.state.boxes[2].seed;
  queuedCall = null;
  const fixAgain = findAll(et._composerEl, (n) => n.dataset?.fix === 'again')[0];
  assert.ok(fixAgain && !fixAgain.disabled);
  fixAgain.click();
  await Promise.resolve();
  assert.notEqual(editor.state.boxes[2].seed, seedBeforeFix, 'Remedy 2 rolls a fresh seed');
  assert.deepEqual(queuedCall, { cnt: 1, opts: { rebuild: false } });

  // Inline Take stepper + .h3cet-decide banner inside Composer (NO separate Takes tab!)
  editor.takes.list = {
    box: 'c1',
    found: {
      ok: true,
      box: {
        in_use: { seed: 101, created: '2026-01-01T00:00:00Z' },
        takes: [{ folder: 't2', seed: 999, usable: true, video: { filename: 'c1_t2.mp4' }, thumb: { filename: 'c1.png' } }],
        warnings: [],
      },
    },
  };
  et.openClipComposer(0);
  const takeMenuBtn = findAll(et._composerEl, (n) => n.dataset?.action === 'take-menu')[0];
  assert.ok(takeMenuBtn && takeMenuBtn.textContent === 'Take 1 of 2');
  findAll(et._composerEl, (n) => n.dataset?.action === 'take-next')[0].click();
  const decide = findAll(et._composerEl, (n) => n.classList?.contains('h3cet-decide'))[0];
  assert.ok(decide && decide.textContent.includes('Watching take 2'), 'Inline .h3cet-decide banner appears when viewing non-active take');
  findAll(decide, (n) => n.dataset?.action === 'back-take')[0].click();
  assert.equal(findAll(et._composerEl, (n) => n.classList?.contains('h3cet-decide')).length, 0);

  // 5. Escape hierarchy: sub-popover closes FIRST -> Floating Composer closes SECOND -> Studio stays open!
  let studioClosed = false;
  studio.close = () => { studioClosed = true; };
  findAll(et._composerEl, (n) => n.dataset?.camClip === 'c1')[0].click();
  assert.ok(et._activePopover, 'Camera sub-popover open');
  studio.key({ key: 'Escape', target: studio.root, preventDefault() {}, stopPropagation() {} });
  assert.equal(et._activePopover, null, '1st Escape closes sub-popover');
  assert.ok(et._composerEl, 'Floating Composer remains open after 1st Escape');
  assert.equal(studioClosed, false);

  studio.key({ key: 'Escape', target: studio.root, preventDefault() {}, stopPropagation() {} });
  assert.equal(et._composerEl, null, '2nd Escape closes Floating Composer');
  assert.equal(studioClosed, false);

  // 6. Bridge Prompt card opens Bridge Floating Composer
  const brPrompt = findAll(et.promptGrid, (n) => n.dataset?.promptBridge === 'c3')[0];
  brPrompt.click();
  assert.equal(et._composerEl.dataset.composerBridge, 'c3');
  const brTa = findAll(et._composerEl, (n) => n.dataset?.bridgePrompt === 'c3')[0];
  brTa.value = 'Fast whip-pan blur into neon station.';
  brTa.dispatchEvent({ type: 'input', target: brTa });
  assert.equal(editor.state.bridges[0].prompt, 'Fast whip-pan blur into neon station.');

  editor.destroy();
});

test('Summarized-view parity in Expanded View: seam Join pills, Markers, Edits strip, opt-in Text lane, Reorder, Inline Video playback, End-cap & readOnly', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);

  const et = editor.expandedTimeline;

  // 1. Ruler renders Timeline Markers (M)
  const markers = findAll(et.rulerTrack, (n) => n.dataset?.markerId === 'm1');
  assert.equal(markers.length, 1, 'Timeline marker rendered on expanded ruler');
  let seeked = null;
  studio.root.addEventListener('h3c-seek', (e) => { seeked = e.detail?.frame; });
  markers[0].click();
  assert.equal(seeked, 36);

  // 2. Join Pills sit directly on seams between Video cards
  const joinPill2 = findAll(et.videoGrid, (n) => n.dataset?.joinFor === 'c2')[0];
  assert.ok(joinPill2 && joinPill2.textContent.includes('Extend'));
  joinPill2.click();
  findAll(et.root, (n) => n.dataset?.joinKind === 'cut')[0].click();
  assert.equal(editor.state.boxes[1].cut, true);

  // 3. Inline video playback mounts <video> right inside Clip 1's card (no hidden player audio!)
  const play1 = findAll(et.videoGrid, (n) => n.getAttribute?.('aria-label') === 'Play Clip 1')[0];
  play1.click();
  assert.equal(et._playingBoxId, 'c1');
  assert.ok(et._inlineVideoEl && et._inlineVideoEl.tagName === 'VIDEO');
  play1.click(); // clicking again pauses/stops inline video
  assert.equal(et._playingBoxId, null);

  // 4. Opt-in Edits strip (clip-edits-1) is hidden at 0px when clip has no patches, opens when clip has patches
  editor.select(0);
  assert.equal(et.editsRow.hidden, true);
  editor.state.boxes[0].patches = [{ id: 'p1', kind: 'ai_chunk', in_frame: 0, out_frame: 34, bypass: false }];
  et.render();
  assert.equal(et.editsRow.hidden, false);
  assert.equal(findAll(et.editsTrack, (n) => n.dataset?.patchId === 'p1').length, 1);

  // 5. Opt-in Timed Text lane is hidden at 0px when empty, opens when timed_text cues exist
  assert.equal(et.textRow.hidden, true);
  editor.state.timed_text = { cues: [{ start: 0.5, end: 2.0, text: 'Rain falls over the alley' }] };
  et.render();
  assert.equal(et.textRow.hidden, false);
  assert.equal(findAll(et.textTrack, (n) => n.classList?.contains('h3cet-text-cue')).length, 1);

  // 6. End-cap quick-add appends a clip with chosen join kind
  const beforeCount = editor.state.boxes.length;
  const endCap = findAll(et.videoGrid, (n) => n.dataset?.action === 'end-cap-add')[0];
  assert.ok(endCap);
  endCap.click();
  findAll(et.root, (n) => n.dataset?.addJoin === 'new_scene')[0].click();
  assert.equal(editor.state.boxes.length, beforeCount + 1);
  assert.equal(model.joinKind(editor.state.boxes.at(-1)), 'new_scene');

  // 7. Reorder buttons in contextual bar move clips
  const lastId = editor.state.boxes.at(-1).id;
  editor.select(editor.state.boxes.length - 1);
  const moveLeft = findAll(et.ctxBar, (n) => n.dataset?.action === 'move-left')[0];
  assert.ok(moveLeft && !moveLeft.disabled);
  moveLeft.click();
  assert.equal(editor.state.boxes[editor.state.boxes.length - 2].id, lastId);

  // 8. readOnly disables prompt inputs, chips & end-cap
  editor.state.requires = ['future-feature-99'];
  et.render();
  assert.equal(findAll(et.videoGrid, (n) => n.dataset?.action === 'end-cap-add').length, 0);
  findAll(et.promptGrid, (n) => n.dataset?.promptClip === 'c1')[0].click();
  assert.equal(findAll(et._composerEl, (n) => n.dataset?.laneTa === 'c1')[0].disabled, true);
  assert.equal(findAll(et._composerEl, (n) => n.dataset?.goClip === 'c1')[0].disabled, true);

  editor.destroy();
});

test('Regression suite: typing-pause focus preservation, clip-card retarget, monotonic 15-clip zoom, legacy raw Sections, trimmed frames + pin seconds, resize clamp & hidden-view flush', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);
  const et = editor.expandedTimeline;

  // 1. Typing-pause commit(false) preserves exact Floating Composer textarea DOM node & focus
  findAll(et.promptGrid, (n) => n.dataset?.promptClip === 'c1')[0].click();
  const taBefore = findAll(et._composerEl, (n) => n.dataset?.laneTa === 'c1')[0];
  taBefore.focus();
  taBefore.value = '<Subject 1> leans forward.';
  taBefore.dispatchEvent({ type: 'input', target: taBefore, bubbles: true });
  editor.commit(false); // simulates 400ms TYPING_PAUSE commit
  const taAfter = findAll(et._composerEl, (n) => n.dataset?.laneTa === 'c1')[0];
  assert.equal(taAfter === taBefore, true, 'Typing-pause commit(false) must NOT destroy/recreate focused textarea');
  assert.equal(document.activeElement === taBefore, true, 'Textarea stays focused across typing-pause commit');

  // 2. Clicking another Video clip card retargets open Floating Composer to the clicked clip (no stale edit target!)
  findAll(et.videoGrid, (n) => n.dataset?.clipId === 'c2')[0].click();
  assert.ok(et._composerEl);
  assert.equal(et._composerEl.dataset.composerClip, 'c2', 'Composer retargets to clicked video card');

  // 3. Clicking inside Visual Camera Picker (.h3cam) does NOT dismiss Floating Composer
  const fakeCamModal = document.createElement('div');
  fakeCamModal.className = 'h3cam';
  const fakeBtn = document.createElement('button');
  fakeCamModal.append(fakeBtn);
  document.body.append(fakeCamModal);
  et._onDocClick({ target: fakeBtn });
  assert.ok(et._composerEl, 'Clicking inside .h3cam modal keeps Floating Composer open');
  fakeCamModal.remove();

  // 4. Dragged Floating Composer genuinely re-clamps inside viewport bounds via onViewportResize() & render({ zoomOnly: true })
  et._composerDraggedPos = { left: 2000, top: 2000 };
  et.root.getBoundingClientRect = () => ({ left: 0, top: 0, right: 900, bottom: 520, width: 900, height: 520 });
  et._composerEl.getBoundingClientRect = () => ({ left: 0, top: 0, right: 560, bottom: 320, width: 560, height: 320 });
  et.onViewportResize();
  assert.ok(et._composerDraggedPos.left <= 900 - 560 - 8 && et._composerDraggedPos.top <= 520 - 320 - 8,
    `onViewportResize() must clamp dragged composer into shrunk bounds: ${JSON.stringify(et._composerDraggedPos)}`);
  assert.equal(et._composerEl.style.left, `${Math.round(et._composerDraggedPos.left)}px`);
  assert.equal(et._composerEl.style.top, `${Math.round(et._composerDraggedPos.top)}px`);
  // Vertical-only shrink via render({ zoomOnly: true }) also clamps top cleanly
  et.root.getBoundingClientRect = () => ({ left: 0, top: 0, right: 900, bottom: 400, width: 900, height: 400 });
  et.render({ zoomOnly: true });
  assert.ok(et._composerDraggedPos.top <= 400 - 320 - 8,
    `render({ zoomOnly: true }) must clamp dragged composer vertically: ${JSON.stringify(et._composerDraggedPos)}`);
  delete et.root.getBoundingClientRect;
  delete et._composerEl.getBoundingClientRect;

  // 5. Legacy H3 raw prompt populates Sections mode (Summary) instead of blank fields
  delete editor.state.boxes[2].prompt_spec;
  editor.state.boxes[2].prompt = 'summary:\nNeon turnstile pursuit.\n\nintegrated_multimodal_description:\n[Shot 1]\nShe vaults the barrier.';
  editor.commit();
  et.openClipComposer(2, null, null, { openSections: true });
  et._composerSection = 'summary';
  et._renderComposer();
  const sumTa = findAll(et._composerEl, (n) => n.dataset?.secSummary === 'c3')[0];
  assert.equal(sumTa.value, 'Neon turnstile pursuit.', 'Legacy raw prompt summary populates Sections mode');

  // 6. Inline More drawer shows box.frames (not visibleFrames) on trimmed clip + Reset trim + inline Pinned Moments below chip row
  editor.state.boxes[1].trim_in = 16;
  editor.commit();
  et._composerSections = false;
  et.openClipComposer(1, null, null, { openMore: true });
  const frIn = findAll(et._composerEl, (n) => n.dataset?.setFrames === 'c2')[0];
  assert.equal(frIn.value, String(editor.state.boxes[1].frames), 'Trimmed clip More drawer shows box.frames, not visibleFrames');
  const resetTrim = findAll(et._composerEl, (n) => n.dataset?.resetTrim === 'c2')[0];
  assert.ok(resetTrim, 'Trimmed clip exposes Reset trim button');
  resetTrim.click();
  assert.equal(editor.state.boxes[1].trim_in, undefined, 'Reset trim clears trim_in');

  // Inline Pinned Moments directly below chip row (no More drawer needed!) with custom seconds
  editor.state.boxes[3].memories = [];
  editor.commit();
  et.openClipComposer(3);
  assert.equal(et._composerMore, false, 'More drawer stays closed while inline Pinned Moments is visible for moments I choose');
  const pinSec = findAll(et._composerEl, (n) => n.dataset?.pinSec === 'c4')[0];
  assert.ok(pinSec, 'Inline Pinned Moments renders directly below chip row');
  pinSec.value = '1.5';
  const pinLbl = findAll(et._composerEl, (n) => n.dataset?.pinLabel === 'c4')[0];
  pinLbl.value = 'blue coat';
  const pinBtn = findAll(et._composerEl, (n) => n.dataset?.action === 'add-moment')[0];
  pinBtn.click();
  assert.deepEqual(editor.state.boxes[3].memories[0], { box: 'c1', frame: 36, label: 'blue coat' });
  et.closeComposer();

  // 7. Hidden renderRefmods & cast.changed flush cleanly when opening Focus/References or minimizing
  let refmodsFlushed = 0;
  let castChangedFlushed = 0;
  const origRefmods = editor.renderRefmods.bind(editor);
  editor.renderRefmods = () => { refmodsFlushed += 1; return origRefmods(); };
  editor.cast.changed = () => { castChangedFlushed += 1; };
  editor.render(); // marks _refmodsDirty while expanded
  editor.commit(); // marks _castChangedDirty while expanded
  assert.equal(refmodsFlushed, 0);
  assert.equal(castChangedFlushed, 0);
  studio.openFocus('assets');
  assert.ok(refmodsFlushed >= 1, 'renderRefmods flushes before References focus opens');
  assert.ok(castChangedFlushed >= 1, 'cast.changed flushes when exiting Expanded View');
  studio.backToViewer();
  assert.equal(studio.isTimelineExpanded(), false, 'backToViewer exits Expanded View cleanly');
  studio.setTimelineExpanded(true);
  assert.equal(studio.isTimelineExpanded(), true);

  // 8. Monotonic smooth zoom scaling on 15 clips (zero jump, zero dead zone!) + auto-zoom updates when expandedZoom is unset
  studio.layout.expandedZoom = null;
  editor.state.boxes = Array.from({ length: 15 }, (_, i) => ({
    id: `m${i + 1}`, frames: 85, cut: i > 0, new_scene: i === 0, seed: 500 + i, first: '', last: '', memory: 'off', prompt: '',
  }));
  editor.state.bridges = [];
  editor.commit();
  assert.ok(et.zoom > 1.5, `Auto-zoom recomputed cleanly on 15-clip load, got ${et.zoom}`);
  const widths = [];
  for (const z of [1.0, 1.15, 1.3, 1.5, 1.75, 2.0]) {
    studio.setZoom(z);
    widths.push(et._layout.widths.m1);
  }
  for (let i = 1; i < widths.length; i += 1) {
    assert.ok(widths[i] > widths[i - 1], `Zoom must scale strictly monotonically without dead zone: ${JSON.stringify(widths)}`);
  }

  editor.destroy();
});

test('Expanded Timeline edge drags use model.trimClip, abort cleanly on pointercancel/deactivate/destroy, and Settings enforces model.setExact & FLF2VA guards', () => {
  setupStudioDom();
  const winListeners = new Map();
  const addWin = (type, fn) => {
    if (!winListeners.has(type)) winListeners.set(type, new Set());
    winListeners.get(type).add(fn);
  };
  const remWin = (type, fn) => { winListeners.get(type)?.delete(fn); };
  const fireWin = (type, evt = {}) => {
    for (const fn of [...(winListeners.get(type) ?? [])]) fn(evt);
  };
  globalThis.window.addEventListener = addWin;
  globalThis.window.removeEventListener = remWin;

  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);
  const et = editor.expandedTimeline;

  // 1. Edge drag trim-left & trim-right in tracks mode go through model.trimClip (advances box.start, clamps to neighbor, sets clip-edits-1)
  tracks.enableTracks(editor.state);
  // Clip 1: frames=73 (0..73), Clip 2: frames=68 (73..141), Clip 3: frames=73 (160..233), Clip 4: frames=73 (260..333)
  editor.state.boxes[0].start = 0;
  editor.state.boxes[1].start = 73;
  editor.state.boxes[2].start = 160;
  editor.state.boxes[3].start = 260;
  editor.commit();

  // Trim-left on rendered Clip 2 (idx 1)
  const c2Card = findAll(et.videoGrid, (n) => n.dataset?.clipId === 'c2')[0];
  const leftHandle = findAll(c2Card, (n) => n.dataset?.trimEdge === 'left')[0];
  const durEl = findAll(c2Card, (n) => n.classList?.contains('h3cet-clip-dur'))[0];
  assert.ok(leftHandle && durEl, 'Rendered clip exposes left trim handle');

  // 1a. pointercancel ABORTS partial trim without mutating state and restores durEl text
  const origDurText = durEl.textContent;
  leftHandle.dispatchEvent({ type: 'pointerdown', button: 0, clientX: 100, preventDefault() {}, stopPropagation() {} });
  fireWin('pointermove', { clientX: 140 });
  assert.notEqual(durEl.textContent, origDurText, 'Live drag preview updates durEl');
  fireWin('pointercancel', { clientX: 140 });
  assert.equal(durEl.textContent, origDurText, 'pointercancel restores durEl text');
  assert.equal(editor.state.boxes[1].trim_in, undefined, 'pointercancel does NOT commit partial trim_in');
  assert.equal(editor.state.boxes[1].start, 73, 'pointercancel does NOT shift box.start');
  assert.equal(winListeners.get('pointermove')?.size ?? 0, 0, 'pointercancel removes window listeners');

  // 1b. setActive(false) mid-drag ABORTS partial trim cleanly
  leftHandle.dispatchEvent({ type: 'pointerdown', button: 0, clientX: 100, preventDefault() {}, stopPropagation() {} });
  fireWin('pointermove', { clientX: 140 });
  et.setActive(false);
  assert.equal(durEl.textContent, origDurText, 'setActive(false) restores durEl');
  assert.equal(editor.state.boxes[1].trim_in, undefined, 'setActive(false) aborts drag without committing');
  assert.equal(editor.state.boxes[1].start, 73);
  et.setActive(true);

  // 1c. pointerup COMMITS trim-left through model.trimClip -> advances box.start by Δtrim_in and adds clip-edits-1 to requires
  const c2CardLive = findAll(et.videoGrid, (n) => n.dataset?.clipId === 'c2')[0];
  const leftLive = findAll(c2CardLive, (n) => n.dataset?.trimEdge === 'left')[0];
  leftLive.dispatchEvent({ type: 'pointerdown', button: 0, clientX: 100, preventDefault() {}, stopPropagation() {} });
  fireWin('pointermove', { clientX: 136 });
  fireWin('pointerup', { clientX: 136 });
  const trimmedIn = editor.state.boxes[1].trim_in;
  assert.ok(Number.isInteger(trimmedIn) && trimmedIn > 0, `trim-left committed positive trim_in, got ${trimmedIn}`);
  assert.equal(editor.state.boxes[1].start, 73 + trimmedIn, 'tracks mode trim-left advances box.start by trim_in via model.trimClip');
  assert.ok(JSON.parse(editor.host.read()).requires.includes('clip-edits-1'), 'Serialized doc includes clip-edits-1 after trim');

  // 1c2. pointerup COMMITS trim-right through model.trimClip
  const c2CardForRight = findAll(et.videoGrid, (n) => n.dataset?.clipId === 'c2')[0];
  const rightLive = findAll(c2CardForRight, (n) => n.dataset?.trimEdge === 'right')[0];
  rightLive.dispatchEvent({ type: 'pointerdown', button: 0, clientX: 200, preventDefault() {}, stopPropagation() {} });
  fireWin('pointermove', { clientX: 164 });
  fireWin('pointerup', { clientX: 164 });
  assert.ok(Number.isInteger(editor.state.boxes[1].trim_out) && editor.state.boxes[1].trim_out < 68,
    `trim-right committed reduced trim_out, got ${editor.state.boxes[1].trim_out}`);

  // 1d. Reset trim in Settings calls model.trimClip({ trim_in: null, trim_out: null }) -> clamps safely if neighbor moved closer, or restores full length cleanly!
  // Move c3 to right next to c2's current trimmed end so Reset trim must NOT overlap c3!
  const c2CurEnd = editor.state.boxes[1].start + model.visibleFrames(editor.state, 1);
  editor.state.boxes[2].start = c2CurEnd + 4;
  editor.commit();
  et.openClipComposer(1, null, null, { openMore: true });
  const resetBtn = findAll(et._composerEl, (n) => n.dataset?.resetTrim === 'c2')[0];
  assert.ok(resetBtn);
  resetBtn.click();
  assert.equal(editor.state.boxes[1].trim_in, undefined, 'Reset trim clears trim_in');
  assert.equal(editor.state.boxes[1].start, 73, 'Reset trim restores box.start to 73 via model.trimClip');
  assert.ok(editor.state.boxes[1].start + model.visibleFrames(editor.state, 1) <= editor.state.boxes[2].start,
    'Reset trim via model.trimClip clamps trim_out so it NEVER overlaps adjacent Clip 3 on the same track');
  et.closeComposer();

  // 1e. destroy() mid-drag on unrendered clip resize ABORTS without mutating box.frames
  const c4Card = findAll(et.videoGrid, (n) => n.dataset?.clipId === 'c4')[0];
  const resizeHandle = findAll(c4Card, (n) => n.dataset?.resizeEdge === 'right')[0];
  const c4Dur = findAll(c4Card, (n) => n.classList?.contains('h3cet-clip-dur'))[0];
  const origC4Frames = editor.state.boxes[3].frames;
  const origC4DurText = c4Dur.textContent;
  resizeHandle.dispatchEvent({ type: 'pointerdown', button: 0, clientX: 200, preventDefault() {}, stopPropagation() {} });
  fireWin('pointermove', { clientX: 280 });
  et.destroy();
  assert.equal(c4Dur.textContent, origC4DurText, 'destroy() restores durEl');
  assert.equal(editor.state.boxes[3].frames, origC4Frames, 'destroy() aborts resize without mutating box.frames');

  // Re-mount clean studio for Exact + FLF2VA Settings tests
  studio.root.remove();
  const studio2 = new Studio();
  document.body.append(studio2.root);
  const host2 = makeRichStudioHost();
  const editor2 = host2.editor;
  studio2.host = host2;
  studio2.borrow();
  studio2.setTimelineExpanded(true);
  const et2 = editor2.expandedTimeline;

  // 2. More drawer Exact checkbox uses model.setExact (commits/rebases renderable clip edits, respects continuing follower, deletes box.exact when off)
  model.trimClip(editor2.state, 0, { trim_in: 12, trim_out: 72 });
  editor2.commit();
  et2.openClipComposer(0, null, null, { openMore: true });
  const exactIn = findAll(et2._composerEl, (n) => n.dataset?.moreExact === 'c1')[0];
  assert.ok(exactIn);
  exactIn.checked = true;
  exactIn.dispatchEvent({ type: 'change', target: exactIn, bubbles: true });
  assert.equal(editor2.state.boxes[0].exact, true);
  assert.equal(editor2.state.boxes[0].trim_in, undefined, 'model.setExact commits/rebases renderable clip edits on trimmed clip');
  assert.equal(editor2.state.boxes[0].frames, 56, 'model.setExact snaps continuing-follower clip to valid H3 grid 56');
  // Now set an off-grid frame length while Exact is on, then uncheck Exact -> deletes box.exact & snaps via normalize
  model.setFrames(editor2.state, 0, 60, 39);
  editor2.commit();
  assert.equal(editor2.state.boxes[0].frames, 60);

  const exactIn2 = findAll(et2._composerEl, (n) => n.dataset?.moreExact === 'c1')[0];
  exactIn2.checked = false;
  exactIn2.dispatchEvent({ type: 'change', target: exactIn2, bubbles: true });
  assert.equal(editor2.state.boxes[0].exact, undefined, 'Unchecking Exact deletes box.exact via model.setExact (not false)');
  assert.equal(editor2.state.boxes[0].frames, 56, 'Unchecking Exact snaps back to valid fresh H3 grid via normalize');

  // 3. Settings FLF2VA + RefMods matches TimelineEditor conversion & guard rules
  // 3a. Fresh Clip 1 without First frame -> disabled with reason
  const flfFresh = findAll(et2._composerEl, (n) => n.dataset?.moreFlfRefmods === 'c1')[0];
  assert.ok(flfFresh, 'FLF2VA checkbox rendered for main clip');
  assert.equal(flfFresh.disabled, true, 'Fresh clip without First frame disables FLF2VA + RefMods');
  const flfReason = findAll(et2._composerEl, (n) => n.dataset?.flfReason === 'c1')[0];
  assert.ok(flfReason && flfReason.textContent.includes('First frame'));

  // 3b. Adding First frame enables FLF2VA + RefMods; toggling ON sets true, toggling OFF deletes property
  editor2.state.boxes[0].first = 'image17';
  editor2.commit();
  const flfReady = findAll(et2._composerEl, (n) => n.dataset?.moreFlfRefmods === 'c1')[0];
  assert.equal(flfReady.disabled, false, 'Fresh clip with First frame enables FLF2VA + RefMods');
  flfReady.checked = true;
  flfReady.dispatchEvent({ type: 'change', target: flfReady, bubbles: true });
  assert.equal(editor2.state.boxes[0].flf_refmods, true);

  // 3c. Mentioning raw @video1 while flf_refmods is already ON keeps checkbox enabled so user can turn it OFF (matching TimelineEditor!)
  editor2.state.boxes[0].prompt_spec.shots[0].action_chain.primary_action = 'Watch @video1 move.';
  editor2.commit();
  const flfBlockedWhileOn = findAll(et2._composerEl, (n) => n.dataset?.moreFlfRefmods === 'c1')[0];
  assert.equal(flfBlockedWhileOn.checked, true);
  assert.equal(flfBlockedWhileOn.disabled, false, 'Already-enabled FLF2VA stays enabled when blocked so user can disable it');
  assert.ok(findAll(et2._composerEl, (n) => n.dataset?.flfReason === 'c1')[0]?.textContent.includes('@video1'));

  flfBlockedWhileOn.checked = false;
  flfBlockedWhileOn.dispatchEvent({ type: 'change', target: flfBlockedWhileOn, bubbles: true });
  assert.equal(editor2.state.boxes[0].flf_refmods, undefined, 'Turning off FLF2VA deletes box.flf_refmods');
  const flfBlockedNowOff = findAll(et2._composerEl, (n) => n.dataset?.moreFlfRefmods === 'c1')[0];
  assert.equal(flfBlockedNowOff.disabled, true, 'Once turned off with @video1 present, FLF2VA cannot be re-enabled');

  // 3d. Continuous Clip 2 (not fresh, no First frame, no @videoN) CAN enable FLF2VA + RefMods AND hides Starts on picture select
  et2.openClipComposer(1, null, null, { openMore: true });
  assert.equal(findAll(et2._composerEl, (n) => n.dataset?.moreFirst === 'c2').length, 0,
    'Continuous clip hides Starts on picture selector in More drawer (matching TimelineEditor)');
  const flfCont = findAll(et2._composerEl, (n) => n.dataset?.moreFlfRefmods === 'c2')[0];
  assert.equal(flfCont.disabled, false, 'Continuous clip without First frame can enable FLF2VA + RefMods');
  flfCont.checked = true;
  flfCont.dispatchEvent({ type: 'change', target: flfCont, bubbles: true });
  assert.equal(editor2.state.boxes[1].flf_refmods, true);

  // 3d2. Live connected() + flfConversion re-check in flfIn change handler, plus refmod filtering & disconnected slot preservation
  delete editor2.state.boxes[1].flf_refmods;
  const origConnected = editor2.host.connected;
  let connectedReads = 0;
  editor2.host.connected = () => {
    connectedReads += 1;
    return {
      ...origConnected(),
      images: [
        ...origConnected().images,
        { name: 'image19', title: 'cached_refmod', refmod: true },
      ],
    };
  };
  editor2.commit();
  // Starts on picture picker on Clip 1 excludes refmod slots and preserves disconnected assigned slot
  editor2.state.boxes[0].first = 'image99';
  et2.openClipComposer(0, null, null, { openMore: true });
  const firstSel = findAll(et2._composerEl, (n) => n.dataset?.moreFirst === 'c1')[0];
  const firstOpts = firstSel.children.map((o) => o.value);
  assert.equal(firstOpts.includes('image19'), false, 'Cached refmod image slots are excluded from Starts/Ends on picture pickers');
  assert.equal(firstOpts.includes('image99'), true, 'Disconnected assigned slot is preserved as an option instead of silently blanking');
  assert.equal(firstSel.value, 'image99');

  // Open Clip 2 More drawer while valid -> checkbox enabled; mutate prompt to add raw @video1 without re-rendering -> live check reads connected() and blocks!
  et2.openClipComposer(1, null, null, { openMore: true });
  const flfLive = findAll(et2._composerEl, (n) => n.dataset?.moreFlfRefmods === 'c2')[0];
  assert.equal(flfLive.disabled, false);
  const readsBeforeClick = connectedReads;
  editor2.state.boxes[1].prompt_spec.shots[0].action_chain.primary_action = 'Watch @video1 move.';
  editor2.state.boxes[1].prompt = 'Watch @video1 move.';
  flfLive.checked = true;
  flfLive.dispatchEvent({ type: 'change', target: flfLive, bubbles: true });
  assert.ok(connectedReads > readsBeforeClick, 'flfIn change handler queries fresh host.connected() rather than stale snapshot');
  assert.equal(editor2.state.boxes[1].flf_refmods, undefined, 'Live flfConversion re-check blocks enabling FLF2VA when @video1 is present');
  assert.equal(flfLive.checked, false);
  editor2.host.connected = origConnected;

  // 3e. Alternate video layer hides FLF2VA + RefMods (matching TimelineEditor)
  et2.openClipComposer(2, 'c3v2', null, { openMore: true });
  assert.equal(findAll(et2._composerEl, (n) => n.dataset?.moreFlfRefmods === 'c3').length, 0,
    'FLF2VA + RefMods is hidden on alternate video layers');

  // 4. Unrendered clip resize starts from visibleFrames on trimmed clips AND clamps to neighbor in tracks mode
  tracks.enableTracks(editor2.state);
  // Make Clip 4 (idx 3, unrendered) trimmed: frames=90, trim_in=10, trim_out=60 -> visible=50, start=260; append Clip 5 at start=330
  editor2.state.boxes[3].frames = 90;
  editor2.state.boxes[3].trim_in = 10;
  editor2.state.boxes[3].trim_out = 60;
  editor2.state.boxes[3].start = 260;
  editor2.state.boxes.push({
    id: 'c5', track: editor2.state.boxes[3].track, start: 330, frames: 73, cut: true, new_scene: true, seed: 105,
    first: '', last: '', memory: 'off', prompt: '',
  });
  editor2.commit();
  const c4Card2 = findAll(et2.videoGrid, (n) => n.dataset?.clipId === 'c4')[0];
  const c4Resize = findAll(c4Card2, (n) => n.dataset?.resizeEdge === 'right')[0];
  const c4Dur2 = findAll(c4Card2, (n) => n.classList?.contains('h3cet-clip-dur'))[0];
  c4Resize.dispatchEvent({ type: 'pointerdown', button: 0, clientX: 200, preventDefault() {}, stopPropagation() {} });
  // Dragging far right (+300px) must clamp cleanly below c5.start (330 - 260 = 70 -> fresh H3 grid 56f, NOT overlapping c5!)
  fireWin('pointermove', { clientX: 500 });
  assert.equal(c4Dur2.textContent, `${model.seconds(56)} s`, 'Tracks-mode unrendered resize clamps preview to non-overlapping grid step before neighbor');
  fireWin('pointerup', { clientX: 500 });
  assert.equal(editor2.state.boxes[3].frames, 56);
  assert.ok(editor2.state.boxes[3].start + model.visibleFrames(editor2.state, 3) <= editor2.state.boxes[4].start,
    'Tracks-mode unrendered resize never overlaps following clip on same track');

  editor2.destroy();
});

test('Empty addable timeline lanes (+ Video/Audio/Text lane), drag-and-drop, sticky Add lane footer, guards, and persistent static DOM', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);
  const et = editor.expandedTimeline;

  // 1. Empty addable lanes + sticky Add lane footer exist statically in DOM
  assert.ok(et.emptyLanesEl && et.emptyLanesEl.parentNode === et.canvasEl);
  assert.ok(et.footerBar && et.footerBar.parentNode === et.root);
  for (const type of ['video', 'audio', 'text']) {
    assert.equal(findAll(et.emptyLanesEl, (n) => n.dataset?.addLane === type).length, 1, `Empty + ${type} lane row exists`);
    assert.equal(findAll(et.footerBar, (n) => n.dataset?.laneType === type).length, 1, `Footer ${type} add-lane button exists`);
  }

  // Record static references to verify 0 recreation on selection & zoom
  const origEmptyEl = et.emptyLanesEl;
  const origFooterEl = et.footerBar;
  const origVideoRow = findAll(et.emptyLanesEl, (n) => n.dataset?.addLane === 'video')[0];
  editor.select(1);
  studio.setZoom(2);
  assert.equal(et.emptyLanesEl === origEmptyEl, true);
  assert.equal(et.footerBar === origFooterEl, true);
  assert.equal(findAll(et.emptyLanesEl, (n) => n.dataset?.addLane === 'video')[0] === origVideoRow, true);

  // 2. Clicking empty lane rows & footer buttons delegates to editor.trackEditor.addLane(type) with readOnly & promptDraftsReady guards
  const addedLanes = [];
  const origAddLane = editor.trackEditor.addLane.bind(editor.trackEditor);
  editor.trackEditor.addLane = (type) => { addedLanes.push(type); return origAddLane(type); };

  findAll(et.emptyLanesEl, (n) => n.dataset?.addLaneBtn === 'video')[0].click();
  assert.deepEqual(addedLanes, ['video']);
  assert.equal(tracks.enabled(editor.state), true, 'Adding a video lane enables tracks mode cleanly');
  assert.ok(et._footerStatus.textContent.includes('2 video lanes'), `Footer status reflects added lane: ${et._footerStatus.textContent}`);

  findAll(et.footerBar, (n) => n.dataset?.laneType === 'audio')[0].click();
  findAll(et.emptyLanesEl, (n) => n.dataset?.addLaneBtn === 'text')[0].click();
  assert.deepEqual(addedLanes, ['video', 'audio', 'text']);

  // promptDraftsReady() === false blocks adding lanes
  editor.promptDraftsReady = () => false;
  findAll(et.emptyLanesEl, (n) => n.dataset?.addLaneBtn === 'video')[0].click();
  assert.deepEqual(addedLanes, ['video', 'audio', 'text'], 'promptDraftsReady() === false guards addLane');
  editor.promptDraftsReady = () => true;

  // 3. Drag-and-drop video, audio, and Whisper JSON files onto empty lane rows
  const importedVids = [];
  const importedAuds = [];
  const importedTexts = [];
  editor.host.importVideo = async () => ({ ok: true });
  editor.importVideoFiles = (files) => importedVids.push(...files);
  editor.audioLanes.addFile = (file) => importedAuds.push(file);
  editor.audioLanes.importText = (file) => importedTexts.push(file);

  const dropFile = (row, file) => row.dispatchEvent({
    type: 'drop',
    target: row,
    dataTransfer: { files: [file], types: ['Files'] },
    preventDefault() {},
    stopPropagation() {},
  });
  dropFile(findAll(et.emptyLanesEl, (n) => n.dataset?.addLane === 'video')[0], { name: 'clip.mp4', type: 'video/mp4' });
  dropFile(findAll(et.emptyLanesEl, (n) => n.dataset?.addLane === 'audio')[0], { name: 'song.wav', type: 'audio/wav' });
  dropFile(findAll(et.emptyLanesEl, (n) => n.dataset?.addLane === 'text')[0], { name: 'lyrics.json', type: 'application/json' });
  assert.equal(importedVids.length, 1, 'Video drop on empty video lane imports video');
  assert.equal(importedAuds.length, 1, 'Audio drop on empty audio lane imports audio');
  assert.equal(importedTexts.length, 1, 'JSON drop on empty text lane imports timed text');

  // 4. readOnly disables all empty lane & footer buttons and blocks addLane / drop
  editor.state.requires = ['future-feature-99'];
  et.render();
  for (const btn of [...et._emptyLaneButtons, ...et._footerLaneButtons]) {
    assert.equal(btn.disabled, true, 'readOnly disables empty lane and footer Add lane buttons');
  }
  findAll(et.emptyLanesEl, (n) => n.dataset?.addLane === 'video')[0].click();
  assert.deepEqual(addedLanes, ['video', 'audio', 'text'], 'readOnly blocks clicking empty lane row');

  editor.destroy();
});

test('Review regressions: multi-track real drops, legacy raw Dialogue section, active-shot Camera, unique memory clip count, Try again seed roll/rollback, inline Take confirm & layer Remembers', async () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);
  const et = editor.expandedTimeline;

  // 1. Legacy raw prompt edited in Sections -> Dialogue MUST preserve summary & shots via rawToPromptSpec (never wipe prompt!)
  delete editor.state.boxes[2].prompt_spec;
  editor.state.boxes[2].prompt = 'summary:\nTurnstile sprint.\n\nintegrated_multimodal_description:\n[Shot 1]\nShe leaps the gate.';
  editor.commit();
  et.openClipComposer(2, null, null, { openSections: true });
  et._composerSection = 'dialogue';
  et._renderComposer();
  const dlgTa = findAll(et._composerEl, (n) => n.dataset?.secDialogue === 'c3')[0];
  assert.ok(dlgTa);
  dlgTa.value = 'Hold the train!';
  dlgTa.dispatchEvent({ type: 'input', target: dlgTa });
  assert.equal(editor.state.boxes[2].prompt_spec?.summary, 'Turnstile sprint.', 'Editing Dialogue preserves legacy summary');
  assert.equal(editor.state.boxes[2].prompt_spec?.shots?.[0]?.action_chain?.primary_action, 'She leaps the gate.', 'Editing Dialogue preserves legacy shot action');
  assert.equal(editor.state.boxes[2].prompt_spec?.shots?.[0]?.dialogue?.[0]?.text, 'Hold the train!');
  assert.ok(editor.state.boxes[2].prompt.includes('She leaps the gate.') && editor.state.boxes[2].prompt.includes('Hold the train!'), 'Compiled prompt retains legacy shot action and adds dialogue');

  // 2. Multi-shot Camera chip follows active shot (Shot 1 -> side tracking, Shot 2 -> handheld)
  et._composerSections = false;
  et.openClipComposer(1);
  const camVal1 = findAll(et._composerEl, (n) => n.dataset?.camClip === 'c2')[0]?.textContent ?? '';
  assert.ok(camVal1.includes('side tracking'), `Shot 1 camera chip expected side tracking, got ${camVal1}`);
  findAll(et._composerEl, (n) => n.dataset?.shotTag === '1')[0].click();
  const camVal2 = findAll(et._composerEl, (n) => n.dataset?.camClip === 'c2')[0]?.textContent ?? '';
  assert.ok(camVal2.includes('handheld'), `Shot 2 camera chip must switch to handheld, got ${camVal2}`);

  // 3. What it remembers counts DISTINCT earlier clips (Clip 2 has only Clip 1 -> "1 earlier clip", NOT "2 earlier clips"!)
  et.openClipComposer(1, null, null, { openMore: true });
  const moreText = findAll(et._composerEl, (n) => n.dataset?.moreDrawer === 'c2')[0]?.textContent ?? '';
  assert.ok(moreText.includes('1 earlier clip in this scene'), `Expected unique clip count 1, got: ${moreText}`);
  assert.equal(moreText.includes('2 earlier clips'), false);

  // 4. Try again on a rendered done clip rolls a new seed, AND restores previous seed when queueBox returns queued === 0
  const origSeed = editor.state.boxes[1].seed;
  editor.queueBox = async () => ({ queued: 0, requested: 1 });
  findAll(et._composerEl, (n) => n.dataset?.goClip === 'c2')[0].click();
  await Promise.resolve();
  assert.equal(editor.state.boxes[1].seed, origSeed, 'Cancelled/zero-queued Try again restores prior seed');

  let seenSeedDuringQueue = null;
  editor.queueBox = async (cnt) => {
    seenSeedDuringQueue = editor.state.boxes[1].seed;
    return { queued: cnt, requested: cnt };
  };
  findAll(et._composerEl, (n) => n.dataset?.goClip === 'c2')[0].click();
  await Promise.resolve();
  assert.notEqual(seenSeedDuringQueue, origSeed, 'Try again on done fixed-seed clip rolls a fresh seed before queueing');

  // 5. Alternate video layer 3b exposes Remembers visual diagram chip bound to layer.memory
  et.openClipComposer(2, 'c3v2', null, { openMore: true });
  const layerMemBtn = findAll(et._composerEl, (n) => n.dataset?.memClip === 'c3')[0];
  assert.ok(layerMemBtn, 'Alternate video layer exposes Remembers chip');
  layerMemBtn.click();
  const sceneRow = findAll(et._activePopover.el, (n) => n.dataset?.memOption === 'scene')[0];
  assert.ok(sceneRow && findAll(sceneRow, (n) => n.tagName === 'SVG').length >= 1,
    'Remembers popover renders visual mode rows with mini SVG schematics');
  sceneRow.click();
  assert.equal(editor.state.boxes[2].layers[0].memory, 'scene');

  // 6. Open in Classic dispatches page: 'box' so Classic Inspector opens visibly on that clip
  let classicDetail = null;
  studio.root.addEventListener('h3c-minimize-expanded', (e) => { classicDetail = e.detail; });
  findAll(et._composerEl, (n) => n.dataset?.action === 'all-settings')[0].click();
  assert.deepEqual(classicDetail, { tab: 'box', page: 'box' });
  studio.setTimelineExpanded(true);

  // 7. Inline Take decision confirmation (Delete dry-run + Use with warnings) + previewed take inline video playback
  await new Promise((r) => setTimeout(r, 5));
  const takeCalls = [];
  editor.host.takes = async (op, body) => {
    takeCalls.push({ op, body });
    if (op === 'delete' && !body.apply) return { ok: true, count: 1, bytes: 2048 * 1024 };
    if (op === 'delete' && body.apply) return { ok: true, count: 1, bytes: 2048 * 1024 };
    if (op === 'use') return { ok: true };
    return { ok: true, box: { in_use: { seed: 101, created: '2026-01-01T00:00:00Z' }, takes: [], warnings: [] } };
  };
  editor.takes.list = {
    box: 'c1',
    found: {
      ok: true,
      box: {
        in_use: { seed: 101, created: '2026-01-01T00:00:00Z' },
        takes: [{ folder: 't2', seed: 999, usable: true, video: { filename: 'c1_t2.mp4' }, thumb: { filename: 'c1.png' } }],
        warnings: ['Next clip continues from this clip.'],
      },
    },
  };
  editor.takes.asked = { box: 'c1', signature: '' };
  et.openClipComposer(0);
  findAll(et._composerEl, (n) => n.dataset?.action === 'take-next')[0].click();
  assert.equal(et.takeBanner.hidden, true, 'Duplicate top take banner stays hidden while composer shows .h3cet-decide on same clip');
  // Inline playback while previewing take 2 plays c1_t2.mp4 (not active c1.mp4)
  const play1 = findAll(et.videoGrid, (n) => n.getAttribute?.('aria-label') === 'Play Clip 1')[0];
  play1.click();
  assert.ok(et._inlineVideoEl?.src?.includes('c1_t2.mp4'), `Expected previewed take video c1_t2.mp4, got ${et._inlineVideoEl?.src}`);
  play1.click();

  // Clicking Delete take 2 surfaces inline confirmation inside .h3cet-decide (does NOT silently hide it in Classic!)
  findAll(et._composerEl, (n) => n.dataset?.action === 'delete-take')[0].click();
  await new Promise((r) => setTimeout(r, 10));
  const confirmDel = findAll(et._composerEl, (n) => n.dataset?.action === 'confirm-take')[0];
  assert.ok(confirmDel, 'Delete take dry-run surfaces inline confirm button inside .h3cet-decide');
  confirmDel.click();
  await new Promise((r) => setTimeout(r, 10));
  assert.ok(takeCalls.some((c) => c.op === 'delete' && c.body.apply === true && c.body.take === 't2'),
    'Confirming inline delete executes apply: true deletion');

  // Clicking Use take 2 when warnings exist surfaces inline warning confirmation inside .h3cet-decide
  editor.takes.list = {
    box: 'c1',
    found: {
      ok: true,
      box: {
        in_use: { seed: 101, created: '2026-01-01T00:00:00Z' },
        takes: [{ folder: 't3', seed: 888, usable: true, video: { filename: 'c1_t3.mp4' }, thumb: { filename: 'c1.png' } }],
        warnings: ['Next clip continues from this clip.'],
      },
    },
  };
  et._renderComposer();
  findAll(et._composerEl, (n) => n.dataset?.action === 'take-next')[0].click();
  findAll(et._composerEl, (n) => n.dataset?.action === 'use-take')[0].click();
  await new Promise((r) => setTimeout(r, 10));
  const confirmUse = findAll(et._composerEl, (n) => n.dataset?.action === 'confirm-take')[0];
  assert.ok(confirmUse && et._composerEl.textContent.includes('Next clip continues'), 'Use with warnings confirms inline inside .h3cet-decide');
  findAll(et._composerEl, (n) => n.dataset?.action === 'cancel-take-confirm')[0].click();
  assert.equal(findAll(et._composerEl, (n) => n.dataset?.action === 'confirm-take').length, 0);
  et.closeComposer();

  // 8. Real multi-track drop on + Audio / + Text / + Video lanes (NO mocking audioLanes.addFile / importText!)
  tracks.enableTracks(editor.state);
  editor.commit();
  editor.host.importVideo = async () => ({ ok: true });
  editor.host.uploadAudio = async () => ({ file: { filename: 'track2.wav' }, duration: 4, peaks: [0.4, 0.8] });
  const vidDropCalls = [];
  editor.importVideoFiles = (files, opts) => vidDropCalls.push({ files, opts });

  const dropOn = (type, file) => findAll(et.emptyLanesEl, (n) => n.dataset?.addLane === type)[0].dispatchEvent({
    type: 'drop',
    target: et.emptyLanesEl,
    dataTransfer: { files: [file], types: ['Files'] },
    preventDefault() {},
    stopPropagation() {},
  });

  dropOn('video', { name: 'broll.mp4', type: 'video/mp4' });
  assert.equal(vidDropCalls.length, 1);
  assert.ok(vidDropCalls[0].opts?.trackId, 'Video drop on + Video lane in tracks mode creates and targets a new video trackId');

  const waitUntil = async (pred, timeoutMs = 2000) => {
    const deadline = Date.now() + timeoutMs;
    while (!pred() && Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 5));
    }
  };

  const audioCountBefore = editor.state.audio_clips.length;
  dropOn('audio', { name: 'track2.wav', type: 'audio/wav' });
  await waitUntil(() => !editor.audioLanes.busy && !editor.audioLanes.addButton.disabled);
  assert.equal(editor.audioLanes.message.textContent, '', 'Real AudioLanes drop in tracks mode succeeds without track error');
  assert.equal(editor.state.audio_clips.length, audioCountBefore + 1);

  const whisperBytes = new TextEncoder().encode(JSON.stringify({ segments: [{ start: 0, end: 1.5, text: 'Hello' }] })).buffer;
  dropOn('text', { name: 'sub.json', type: 'application/json', arrayBuffer: async () => whisperBytes });
  await waitUntil(() => !editor.audioLanes.textButton.disabled);
  assert.equal(editor.audioLanes.textMessage.textContent, '', 'Real Text drop in tracks mode succeeds without missing-track error');
  assert.equal(editor.state.text_lanes?.length, 1);

  // Verify Timed Text upload accept/labels and real .srt / .vtt drops onto empty Text lane
  assert.ok(editor.audioLanes.textUpload.accept.includes('.srt'));
  assert.ok(editor.audioLanes.textUpload.accept.includes('.vtt'));
  assert.ok(editor.audioLanes.textUpload.accept.includes('.json'));
  assert.match(editor.audioLanes.textButton.title, /SRT/i);
  assert.match(editor.audioLanes.textButton.title, /WebVTT/i);

  const srtBytes = new TextEncoder().encode('1\n00:00:00,500 --> 00:00:02,000\nOpening Title\n').buffer;
  dropOn('text', { name: 'captions.srt', type: 'application/x-subrip', arrayBuffer: async () => srtBytes });
  await waitUntil(() => !editor.audioLanes.textButton.disabled);
  assert.equal(editor.audioLanes.textMessage.textContent, '', 'Real SRT drop on + Text lane succeeds');
  assert.equal(editor.state.text_lanes?.length, 2);
  assert.equal(editor.state.text_lanes[1].attachment.cues[0].text, 'Opening Title');

  const vttBytes = new TextEncoder().encode('WEBVTT\n\n00:01.000 --> 00:02.500\n<v Elena><i>Scene Two</i></v>\n').buffer;
  dropOn('text', { name: 'captions.vtt', type: 'text/vtt', arrayBuffer: async () => vttBytes });
  await waitUntil(() => !editor.audioLanes.textButton.disabled);
  assert.equal(editor.audioLanes.textMessage.textContent, '', 'Real WebVTT drop on + Text lane succeeds');
  assert.equal(editor.state.text_lanes?.length, 3);
  assert.equal(editor.state.text_lanes[2].attachment.cues[0].text, 'Scene Two');

  editor.destroy();
});

test('Live denoising preview (clips, inserting & edit bridges, video/mp4, Stop -> h3c-stop-render) and rendered bridge cards/composer/Join Popover/Spacebar', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  let stopCalls = 0;
  let undoSteps = 0;
  editor.host.stop = () => { stopCalls += 1; return Promise.resolve(); };
  editor.host.undoStep = () => { undoSteps += 1; };
  editor.host.hasVideo = () => true;
  editor.host.viewUrl = (file) => `/view?filename=${encodeURIComponent(file?.filename ?? file ?? '')}`;
  host.stop = () => { stopCalls += 1; return Promise.resolve(); };
  host.batchState = () => null;
  let bridgeSt = {
    status: 'done',
    ok: true,
    edge_stale: false,
    video: { file: { filename: 'br_c3.mp4' } },
    thumb: { filename: 'br_c3.png' },
    first_thumb: { filename: 'br_c3_first.png' },
  };
  editor.bridgeStatusOf = (before) => (before === 'c3' ? bridgeSt : null);
  editor.bridgeProblem = () => null;
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);
  const et = editor.expandedTimeline;

  // 1. Rendered bridge card renders in dedicated nested Bridges lane (with shaded spacer in Video lane)
  assert.equal(et.bridgesRow.hidden, false, 'Nested Bridges lane auto-shows when bridges exist');
  const spacer = findAll(et.videoGrid, (n) => n.dataset?.bridgeSpacer === 'c3')[0];
  assert.ok(spacer, 'Video lane renders shaded time-spacer for inserting bridge');
  const brCard = findAll(et.bridgesGrid, (n) => n.dataset?.bridgeBefore === 'c3')[0];
  assert.ok(brCard, 'Inserting bridge before c3 renders a bridge card in nested Bridges lane');
  const brImg = findAll(brCard, (n) => n.tagName === 'IMG')[0];
  assert.equal(brImg?.src || brImg?.dataset?.src || brImg?.getAttribute('src'), '/view?filename=br_c3.png');
  assert.ok(findAll(brCard, (n) => n.classList?.contains('h3cet-dot')).length === 1, 'Bridge card displays status dot');
  const brPlay = findAll(brCard, (n) => n.classList?.contains('h3cet-hover-play'))[0];
  assert.ok(brPlay, 'Rendered bridge card exposes hover Play button');

  // first_thumb fallback when thumb absent & stale/outdated _bridgeStructKey rebuild
  const prevStructKey = et._bridgeStructKey;
  bridgeSt = { ...bridgeSt, status: 'outdated', edge_stale: true, thumb: null };
  et.render();
  assert.notEqual(et._bridgeStructKey, prevStructKey, '_bridgeStructKey tracks bridge status/edge_stale/thumb changes');
  const brCardStale = findAll(et.bridgesGrid, (n) => n.dataset?.bridgeBefore === 'c3')[0];
  const brImgStale = findAll(brCardStale, (n) => n.tagName === 'IMG')[0];
  assert.equal(brImgStale?.src || brImgStale?.dataset?.src || brImgStale?.getAttribute('src'), '/view?filename=br_c3_first.png',
    'Bridge card falls back to first_thumb when thumb is absent');
  assert.ok(brCardStale.textContent.includes('Stale'), 'Bridge card surfaces stale badge');

  // Restore clean bridge status and test clicking hover Play while another clip (c1) is selected
  bridgeSt = { ...bridgeSt, status: 'done', edge_stale: false, thumb: { filename: 'br_c3.png' } };
  editor.select(0);
  et.render();
  const brCardClean = findAll(et.bridgesGrid, (n) => n.dataset?.bridgeBefore === 'c3')[0];
  const brPlayClean = findAll(brCardClean, (n) => n.dataset?.action === 'play-bridge-inline')[0];
  brPlayClean.click();
  assert.equal(et.selectedBridgeBefore(), 'c3', 'Selecting/playing bridge while switching from Clip 1 preserves _selectedBridgeBefore');
  assert.ok(et._inlineVideoEl?.src?.includes('br_c3.mp4'), `Bridge hover Play plays br_c3.mp4 inline, got ${et._inlineVideoEl?.src}`);
  et.stopInlinePlayback();
  assert.equal(et._inlineVideoEl, null, 'stopInlinePlayback stops active inline video');

  // 2. Spacebar on focused clip select button, focused bridge select button (switching from Clip 1!), and sublayer select button triggers playback
  editor.select(0);
  const brCardKey = findAll(et.bridgesGrid, (n) => n.dataset?.bridgeBefore === 'c3')[0];
  const brSelectKey = findAll(brCardKey, (n) => n.classList?.contains('h3cet-bridge-select'))[0];
  brSelectKey.dispatchEvent({ type: 'keydown', key: ' ', target: brSelectKey, preventDefault() {}, stopPropagation() {} });
  assert.equal(et.selectedBridgeBefore(), 'c3', 'Spacebar on bridge card selects bridge before playing');
  assert.ok(et._inlineVideoEl?.src?.includes('br_c3.mp4'), 'Spacebar on bridge card starts inline bridge playback');
  brSelectKey.dispatchEvent({ type: 'keydown', key: ' ', target: brSelectKey, preventDefault() {}, stopPropagation() {} });
  assert.equal(et._inlineVideoEl, null, 'Second Spacebar toggles bridge playback off');

  const c1Card = findAll(et.videoGrid, (n) => n.dataset?.clipId === 'c1')[0];
  const c1Select = findAll(c1Card, (n) => n.classList?.contains('h3cet-clip-select'))[0];
  c1Select.dispatchEvent({ type: 'keydown', key: ' ', target: c1Select, preventDefault() {}, stopPropagation() {} });
  assert.ok(et._inlineVideoEl?.src?.includes('c1.mp4'), 'Spacebar on clip card plays clip inline');
  et.stopInlinePlayback();

  const subCard = findAll(et.videoGrid, (n) => n.dataset?.layerId === 'c3v2')[0];
  assert.ok(subCard, 'Alternate video layer subcard renders for c3v2');
  const origStatusOf = editor.videoStatusOf.bind(editor);
  editor.videoStatusOf = (box, id) => (id === 'c3v2'
    ? { status: 'done', video: { file: { filename: 'c3v2.mp4' } }, thumb: { filename: 'c3v2.png' } }
    : origStatusOf(box, id));
  et._videoStructKey = '';
  et.render();
  const subCardReady = findAll(et.videoGrid, (n) => n.dataset?.layerId === 'c3v2')[0];
  const subSelectReady = findAll(subCardReady, (n) => n.classList?.contains('h3cet-sublayer-select'))[0];
  subSelectReady.dispatchEvent({ type: 'keydown', key: ' ', target: subSelectReady, preventDefault() {}, stopPropagation() {} });
  assert.ok(et._inlineVideoEl?.src?.includes('c3v2.mp4'), 'Spacebar on sublayer card plays alternate layer video');
  et.stopInlinePlayback();

  // 3. Live denoising preview: pre-step-1 (url: null), step JPEG (DOM reuse), video/mp4 mime, Stop -> h3c-stop-render, clear
  et.openBridgeComposer('c3');
  const compTitle = findAll(et._composerEl, (n) => n.classList?.contains('h3cet-comp-title'))[0];
  assert.ok(compTitle, 'Bridge Composer renders title header');
  assert.doesNotMatch(compTitle.textContent, /\bFLF2VA\b/, 'Bridge Composer header must not render raw FLF2VA token');
  assert.match(compTitle.textContent, /Bridge before Clip 3 · (?:First-to-Last Insert|In-Place Replace \(0s\)|Continuation Insert)/);
  const brCardC3 = findAll(et.bridgesGrid, (n) => n.dataset?.bridgeBefore === 'c3')[0];
  assert.ok(brCardC3, 'Bridge card before c3 exists');
  const brModeSpan = findAll(brCardC3, (n) => n.classList?.contains('h3cet-bridge-tag'))[0]?.childNodes?.[1];
  assert.ok(brModeSpan?.title && !/\bFLF2VA\b/.test(brModeSpan.title), 'Bridge card mode badge has plain-language title tooltip');
  const brSelectBtn = findAll(brCardC3, (n) => n.classList?.contains('h3cet-bridge-select'))[0];
  assert.match(brSelectBtn?.getAttribute('aria-label') || '', /Select (?:First-to-Last Insert|In-Place Replace \(0s\)|Continuation Insert) bridge before Clip 3/);
  const brPromptMeta = findAll(et.promptGrid, (n) => n.dataset?.promptBridge === 'c3')[0];
  const brPromptMetaSpan = brPromptMeta ? findAll(brPromptMeta, (n) => n.classList?.contains('h3cet-p-foot-meta'))[0] : null;
  if (brPromptMetaSpan) {
    assert.ok(brPromptMetaSpan.title && !/\bFLF2VA\b/.test(brPromptMetaSpan.title), 'Compact bridge prompt meta has plain-language title tooltip');
  }
  et.setLivePreview({ kind: 'bridge', id: 'c3', url: null, label: 'Rendering bridge before clip 3…', canStop: true });
  assert.equal(et.liveBanner.hidden, false, 'Live banner visible even before step 1 (url: null)');
  assert.ok(et._liveBannerMsg.textContent.includes('Rendering bridge'));
  const ov = findAll(et.bridgesGrid, (n) => n.dataset?.liveOverlay === 'bridge:c3')[0];
  assert.ok(ov, 'Bridge card in nested Bridges lane mounts .h3cet-live-overlay while rendering');
  const compLive = et._composerEl.querySelector('[data-comp-live]');
  assert.equal(compLive.hidden, false, 'Bridge Composer displays live denoising section');

  et.setLivePreview({ kind: 'bridge', id: 'c3', url: 'data:image/jpeg;base64,AAA', mime: 'image/jpeg', label: 'Step 2 / 20', canStop: true });
  const imgBanner1 = findAll(et._liveBannerMedia, (n) => n.tagName === 'IMG')[0];
  const imgCard1 = findAll(ov, (n) => n.tagName === 'IMG')[0];
  const imgComp1 = findAll(compLive, (n) => n.tagName === 'IMG')[0];
  assert.equal(imgBanner1?.getAttribute('src'), 'data:image/jpeg;base64,AAA');
  assert.equal(imgCard1?.getAttribute('src'), 'data:image/jpeg;base64,AAA');
  assert.equal(imgComp1?.getAttribute('src'), 'data:image/jpeg;base64,AAA');

  // Next step updates src in place without recreating <img> DOM nodes
  et.setLivePreview({ kind: 'bridge', id: 'c3', url: 'data:image/jpeg;base64,BBB', mime: 'image/jpeg', label: 'Step 3 / 20', canStop: true });
  assert.equal(findAll(et._liveBannerMedia, (n) => n.tagName === 'IMG')[0], imgBanner1, 'Live banner reuses <img> across steps');
  assert.equal(imgBanner1.getAttribute('src'), 'data:image/jpeg;base64,BBB');
  assert.equal(findAll(compLive, (n) => n.tagName === 'IMG')[0], imgComp1, 'Composer reuses <img> across steps');

  // Stop button dispatches h3c-stop-render -> Studio calls host.stop()
  const beforeStops = stopCalls;
  et._liveBannerStop.click();
  assert.equal(stopCalls, beforeStops + 1, 'Stop button dispatches h3c-stop-render and stops active render');

  // Clip video/mp4 live preview swaps to <video> and preserves src without reload
  et.openClipComposer(0);
  et.setLivePreview({ kind: 'clip', id: 'c1', url: '/view?filename=live_c1.mp4', mime: 'video/mp4', label: 'Clip 1 · 5/20', canStop: true });
  const liveVid1 = findAll(et._liveBannerMedia, (n) => n.tagName === 'VIDEO')[0];
  assert.ok(liveVid1 && liveVid1.getAttribute('src') === '/view?filename=live_c1.mp4', 'video/mp4 live preview renders <video>');
  et.setLivePreview({ kind: 'clip', id: 'c1', url: '/view?filename=live_c1.mp4', mime: 'video/mp4', label: 'Clip 1 · 6/20', canStop: true });
  assert.equal(findAll(et._liveBannerMedia, (n) => n.tagName === 'VIDEO')[0], liveVid1, 'Same relative video URL reuses <video>');

  // Clear live preview hides banner, overlay, and composer live box
  et.setLivePreview(null);
  assert.equal(et.liveBanner.hidden, true);
  assert.equal(findAll(et.bridgesGrid, (n) => n.dataset?.liveOverlay).length, 0);
  assert.equal(findAll(et.videoGrid, (n) => n.dataset?.liveOverlay).length, 0);
  assert.equal(et._composerEl.querySelector('[data-comp-live]').hidden, true);

  // 4. Bridge Composer: inline <video> preview (inserting, edit, bypassed), Viewer handoff, Bypass delete+undoStep, Remove undoStep, Generate guards
  et.openBridgeComposer('c3');
  const brPrevVid = findAll(et._composerEl, (n) => n.dataset?.bridgePreviewVideo === 'c3')[0];
  assert.ok(brPrevVid && brPrevVid.src.includes('br_c3.mp4'), 'Bridge Composer shows inline <video> preview for inserting bridge');

  // Bypass toggle sets br.bypass, then deletes br.bypass with paired undoStep
  const brObj = editor.state.boxes && editor.state.bridges.find((b) => b.before === 'c3');
  const bypassBtn = findAll(et._composerEl, (n) => n.dataset?.action === 'toggle-bridge-bypass')[0];
  const undoBeforeBypass = undoSteps;
  bypassBtn.click();
  assert.equal(brObj.bypass, true);
  assert.ok(undoSteps >= undoBeforeBypass + 2, 'Bypass toggle records paired undoStep');
  assert.ok(findAll(et._composerEl, (n) => n.dataset?.bridgePreviewVideo === 'c3')[0], 'Bypassed bridge still shows inline <video> preview');
  assert.equal(et._composerEl.querySelector('[data-go-bridge]').disabled, true, 'Generate bridge disabled when bypassed');
  findAll(et._composerEl, (n) => n.dataset?.action === 'toggle-bridge-bypass')[0].click();
  assert.equal('bypass' in brObj, false, 'Un-bypassing deletes br.bypass cleanly');

  // Zero-time edit mode bridge STILL shows inline <video> preview and live preview cleanly
  brObj.mode = 'edit';
  et._renderComposer();
  assert.ok(findAll(et._composerEl, (n) => n.dataset?.bridgePreviewVideo === 'c3')[0], 'Zero-time edit bridge shows inline <video> preview');
  et.setLivePreview({ kind: 'bridge', id: 'c3', url: 'data:image/jpeg;base64,CCC', mime: 'image/jpeg', label: 'Edit bridge 1/10', canStop: true });
  assert.equal(et._composerEl.querySelector('[data-comp-live]').hidden, false, 'Zero-time edit bridge shows live denoising preview in composer');
  et.setLivePreview(null);

  // Join Popover exposes Play bridge button for rendered bridge (minimizes to Bridge Viewer)
  et.closeComposer();
  et._toggleJoinPopover(2, brCardClean);
  const joinPlayBtn = findAll(et._activePopover.el, (n) => n.dataset?.action === 'play-bridge')[0];
  assert.ok(joinPlayBtn, 'Join Popover exposes Play bridge button when bridge has a rendered video');
  joinPlayBtn.click();
  assert.equal(studio.isTimelineExpanded(), false, 'Join Popover Play bridge minimizes Expanded View');
  assert.equal(studio.bridgeBox, 'c3', 'Join Popover Play bridge opens Bridge Viewer for c3');
  studio.setTimelineExpanded(true);

  // Generate bridge guard checks edge_stale & bridgeProblem
  et.openBridgeComposer('c3');
  bridgeSt = { ...bridgeSt, edge_stale: true };
  et._renderComposer();
  assert.equal(et._composerEl.querySelector('[data-go-bridge]').disabled, true, 'Generate bridge disabled when edges changed');
  bridgeSt = { ...bridgeSt, edge_stale: false };
  editor.bridgeProblem = () => 'Missing neighbor video';
  et._renderComposer();
  assert.equal(et._composerEl.querySelector('[data-go-bridge]').disabled, true, 'Generate bridge disabled when bridgeProblem reports issue');
  editor.bridgeProblem = () => null;
  et._renderComposer();

  // Viewer button minimizes Expanded and opens Studio Bridge Viewer for before='c3'
  const watchViewerBtn = findAll(et._composerEl, (n) => n.dataset?.action === 'watch-bridge-viewer')[0];
  assert.ok(watchViewerBtn, 'Bridge Composer exposes Watch in Viewer button');
  watchViewerBtn.click();
  assert.equal(studio.isTimelineExpanded(), false, 'Bridge Viewer button minimizes Expanded View');
  assert.equal(studio.bridgeBox, 'c3', 'Studio opens Bridge Viewer for c3');

  // Re-expand and verify Remove bridge calls paired undoStep
  studio.setTimelineExpanded(true);
  et.openBridgeComposer('c3');
  const undoBeforeRemove = undoSteps;
  findAll(et._composerEl, (n) => n.dataset?.action === 'remove-bridge')[0].click();
  assert.ok(undoSteps >= undoBeforeRemove + 2, 'Remove bridge records paired undoStep');
  assert.equal((editor.state.bridges ?? []).some((b) => b.before === 'c3'), false);

  editor.destroy();
});

test('CSS narrow/tablet wrapping, multi-line Dialogue, subject_state fallback, trimmed durIn, status poll preservation, ctxBar retarget, syncQueuingState & syncLiveFromEditor', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);
  const et = editor.expandedTimeline;

  // 1. Injected CSS fixes: wrapping chips row, cam min-width, <=960px bar/ctx wrap, legend wrap without overflow:hidden
  const css = document.getElementById('h3cet-style')?.textContent ?? '';
  assert.match(css, /\.h3cet-chips-row\s*\{[^}]*flex-wrap:\s*wrap/i, '.h3cet-chips-row wraps instead of overflowing');
  assert.match(css, /\.h3cet-chip-cam\s*\{[^}]*min-width:\s*72px/i, '.h3cet-chip-cam keeps readable min-width');
  assert.match(css, /@media\s*\(max-width:\s*960px\)[\s\S]*\.h3cet-bar\s*\{[^}]*flex-wrap:\s*wrap/i, '<=960px wraps control bar');
  assert.match(css, /\.h3cet-legend\s*\{[^}]*flex-wrap:\s*wrap/i, '.h3cet-legend wraps cleanly at 601-899px');
  assert.doesNotMatch(css, /\.h3cet-legend\s*\{[^}]*overflow:\s*hidden/i, '.h3cet-legend no longer clips wrapped items');

  // 2. Sections -> Dialogue preserves multiple lines, allows adding/removing lines, and clearing line 0 does NOT wipe line 1
  editor.state.boxes[1].prompt_spec.shots[1].dialogue = [
    { speakers: ['S1'], identity: '<Subject 1>', language: 'English', text: 'First line.' },
    { speakers: ['S2'], identity: '<Subject 2>', language: 'English', text: 'Second line.' },
  ];
  editor.commit();
  et.openClipComposer(1, null, null, { openSections: true });
  et._composerSection = 'dialogue';
  et._activeShotIdx = 1;
  et._renderComposer();

  let dlgTas = findAll(et._composerEl, (n) => n.dataset?.secDialogueIdx != null);
  assert.equal(dlgTas.length, 2, 'Sections -> Dialogue renders all dialogue lines');
  assert.equal(dlgTas[0].value, 'First line.');
  assert.equal(dlgTas[1].value, 'Second line.');

  // Clearing line 0 keeps line 1 intact, AND retyping line 0 restores both without clobbering line 1!
  dlgTas[0].value = '';
  dlgTas[0].fire('input');
  assert.equal(editor.state.boxes[1].prompt_spec.shots[1].dialogue.length, 1, 'Empty line 0 is omitted from normalized spec while line 1 survives');
  assert.equal(editor.state.boxes[1].prompt_spec.shots[1].dialogue[0].text, 'Second line.');
  dlgTas[0].value = 'Replaced first.';
  dlgTas[0].fire('input');
  assert.equal(editor.state.boxes[1].prompt_spec.shots[1].dialogue.length, 2, 'Retyping cleared line 0 preserves line 1');
  assert.equal(editor.state.boxes[1].prompt_spec.shots[1].dialogue[0].text, 'Replaced first.');
  assert.equal(editor.state.boxes[1].prompt_spec.shots[1].dialogue[1].text, 'Second line.');

  // + Add dialogue line adds a 3rd editable textarea immediately; typing into it saves 3 lines; per-line × removes only line 0
  findAll(et._composerEl, (n) => n.dataset?.action === 'add-dialogue-line')[0].click();
  dlgTas = findAll(et._composerEl, (n) => n.dataset?.secDialogueIdx != null);
  assert.equal(dlgTas.length, 3, '+ Add dialogue line appends a 3rd editable row');
  dlgTas[2].value = 'Third line.';
  dlgTas[2].fire('input');
  assert.equal(editor.state.boxes[1].prompt_spec.shots[1].dialogue.length, 3);
  findAll(et._composerEl, (n) => n.dataset?.removeDialogueLine === '0')[0].click();
  assert.equal(editor.state.boxes[1].prompt_spec.shots[1].dialogue.length, 2);
  assert.equal(editor.state.boxes[1].prompt_spec.shots[1].dialogue[0].text, 'Second line.');
  assert.equal(editor.state.boxes[1].prompt_spec.shots[1].dialogue[1].text, 'Third line.');

  // 3. One-box & Shots subject_state.summary fallback: editing/clearing never duplicates or resurrects old summary
  editor.state.boxes[0].prompt_spec.shots[0].action_chain.primary_action = '';
  editor.state.boxes[0].prompt_spec.shots[0].subject_state = { summary: 'Fallback posture note.' };
  editor.commit();
  et._composerSections = false;
  et.openClipComposer(0);
  const oneTa = findAll(et._composerEl, (n) => n.dataset?.laneTa === 'c1')[0];
  assert.equal(oneTa.value, 'Fallback posture note.');
  oneTa.value = 'Fresh action text.';
  oneTa.fire('input');
  assert.equal(editor.state.boxes[0].prompt_spec.shots[0].action_chain.primary_action, 'Fresh action text.');
  assert.equal(editor.state.boxes[0].prompt_spec.shots[0].subject_state.summary, '', 'Editing fallback clears subject_state.summary');
  oneTa.value = '';
  oneTa.fire('input');
  assert.equal(editor.state.boxes[0].prompt_spec.shots[0].subject_state.summary, '', 'Clearing does not resurrect fallback summary');

  // 4. Trimmed clip durIn adjusts trim_out via model.trimClip without altering box.frames
  editor.state.boxes[0].trim_in = 12;
  const origFrames = editor.state.boxes[0].frames; // 73
  editor.commit();
  et.openClipComposer(0);
  const durIn = et._composerEl.querySelector('[data-dur-input="c1"]');
  durIn.value = '2.0'; // 48 visible frames -> trim_out = 12 + 48 = 60
  durIn.fire('change');
  assert.equal(editor.state.boxes[0].frames, origFrames, 'Trimmed clip durIn leaves box.frames untouched');
  assert.equal(editor.state.boxes[0].trim_in, 12);
  assert.equal(editor.state.boxes[0].trim_out, 60, 'Trimmed clip durIn updates trim_out non-destructively');

  // 5. Status poll preserves composer DOM when <button> focused OR sub-popover is open
  et.openClipComposer(0);
  const origCompBody = et._composerEl.querySelector('.h3cet-comp-body');
  const camBtn = et._composerEl.querySelector('[data-cam-clip="c1"]');
  camBtn.focus();
  et.render({ fromStatusPoll: true });
  assert.equal(et._composerEl.querySelector('.h3cet-comp-body'), origCompBody, 'fromStatusPoll preserves composer DOM when button is focused');
  camBtn.blur();
  camBtn.click(); // opens camera sub-popover
  assert.ok(et._activePopover?.el?.isConnected);
  et.render({ fromStatusPoll: true });
  assert.equal(et._composerEl.querySelector('.h3cet-comp-body'), origCompBody, 'fromStatusPoll preserves composer DOM while sub-popover is open');
  et._closeSubPopover();

  // 6. syncQueuingState toggles disabled on Generate & Bake buttons cleanly
  editor.queuing = true;
  et.syncQueuingState();
  assert.equal(et._composerEl.querySelector('[data-go-clip]').disabled, true, 'syncQueuingState disables Generate while queuing');
  editor.queuing = false;
  et.syncQueuingState();
  assert.equal(et._composerEl.querySelector('[data-go-clip]').disabled, false, 'syncQueuingState re-enables Generate when idle');

  // 7. ctxBar Duplicate & + Video retarget open Floating Composer
  const prevConfirm = globalThis.confirm;
  globalThis.confirm = () => true;
  try {
    et.openClipComposer(0);
    const dupBtn = findAll(et.ctxBar, (n) => n.textContent === 'Duplicate')[0];
    dupBtn.click();
    const dupId = editor.state.boxes[1].id;
    assert.equal(et._composerTarget?.boxId, dupId, 'Duplicate retargets open composer to duplicated clip');
    const addVidBtn = findAll(et.ctxBar, (n) => n.textContent === '+ Video')[0];
    addVidBtn.click();
    assert.ok(et._composerTarget?.layerId, '+ Video retargets open composer to new alternate video layer');
  } finally {
    globalThis.confirm = prevConfirm;
  }

  // 8. syncLiveFromEditor syncs Style (in Advanced Summary), Soundscape, Music, Scene Sound inputs
  editor.state.boxes[0].prompt_spec.advanced = true;
  et.openClipComposer(0, null, null, { openSections: true });
  et._composerSection = 'summary';
  et._renderComposer();
  editor.state.boxes[0].prompt_spec.style = 'Bleach bypass 35mm';
  et.syncLiveFromEditor();
  assert.equal(et._composerEl.querySelector('[data-sec-style]').value, 'Bleach bypass 35mm');
  et._composerSection = 'sound';
  et._renderComposer();
  editor.state.boxes[0].prompt_spec.overall_soundscape = 'Distant thunder';
  editor.state.boxes[0].prompt_spec.non_diegetic_music = 'Analog synth pulse';
  editor.state.boxes[0].prompt_spec.shots[0].scene_sound = 'Dripping pipe';
  et.syncLiveFromEditor();
  assert.equal(et._composerEl.querySelector('[data-sec-soundscape]').value, 'Distant thunder');
  assert.equal(et._composerEl.querySelector('[data-sec-music]').value, 'Analog synth pulse');
  assert.equal(et._composerEl.querySelector('[data-sec-scene-sound]').value, 'Dripping pipe');

  editor.destroy();
});

test('Multi-track V1/V2 rows & linear gap playhead, trimmed inline playback, timed text sync_audio, audio popover <audio>, bridge scrub & hygiene', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  let undoSteps = 0;
  editor.host.undoStep = () => { undoSteps += 1; };
  editor.host.viewUrl = (file) => `/view?filename=${encodeURIComponent(file?.filename ?? file ?? '')}`;
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);
  const et = editor.expandedTimeline;

  // 1. Multi-track V1/V2 overlapping clips render in separate rows at chronological X, and gap playhead maps linearly
  tracks.enableTracks(editor.state);
  const v2 = tracks.addTrack(editor.state, 'video');
  editor.state.boxes[0].start = 0;   // 0..73
  editor.state.boxes[1].start = 120; // gap 73..120!
  editor.state.boxes[2].start = 200;
  editor.state.boxes[3].start = 280;
  editor.state.boxes.push({
    id: 'v2clip', track: v2, start: 40, frames: 60, cut: true, seed: 555,
    prompt: 'Overlapping B-roll on V2.', first: '', last: '', memory: 'off',
  });
  editor.commit();

  const vRows = findAll(et.videoGrid, (n) => n.classList?.contains('h3cet-vtrack-row'));
  const pRows = findAll(et.promptGrid, (n) => n.classList?.contains('h3cet-ptrack-row'));
  assert.equal(vRows.length, 2, 'Video grid renders separate track rows for V1 and V2');
  assert.equal(pRows.length, 2, 'Prompt grid renders matching track rows for V1 and V2');
  assert.ok(et._layout.geom.v2clip.x > et._layout.geom.c1.x && et._layout.geom.v2clip.x < et._layout.geom.c2.x,
    'Overlapping V2 clip is placed chronologically between c1 and c2 instead of stacked at end');

  // Linear playhead mapping across gap 73..120 never jumps to totalWidth
  const xStartGap = et._baseFrameToTrackX(73);
  const xMidGap = et._baseFrameToTrackX(96);
  const xEndGap = et._baseFrameToTrackX(120);
  assert.ok(xMidGap > xStartGap && xMidGap < xEndGap,
    `Gap playhead X must increase smoothly (${xStartGap} < ${xMidGap} < ${xEndGap})`);
  assert.ok(xMidGap < et._layout.contentW * 0.6, 'Gap playhead does not jump to end of timeline');

  // Clicking + Video empty lane adds a visible empty V3 row immediately
  findAll(et.emptyLanesEl, (n) => n.dataset?.addLane === 'video')[0].click();
  assert.equal(findAll(et.videoGrid, (n) => n.classList?.contains('h3cet-vtrack-row')).length, 3,
    'Adding an empty video track renders its row immediately');

  // 2. Trimmed clip inline playback respects [trim_in, trim_out] & updates playhead on timeupdate
  editor.state.boxes[0].trim_in = 24;  // 1.0s
  editor.state.boxes[0].trim_out = 48; // 2.0s
  editor.commit();
  et._playClip(et._spans.boxSpans.c1);
  const vid = et._inlineVideoEl;
  assert.ok(vid, 'Inline video created for trimmed clip');
  vid.dispatchEvent({ type: 'loadedmetadata' });
  assert.equal(vid.currentTime, 1, 'Trimmed clip starts playback at trim_in (1.0s) after metadata loads');
  vid.currentTime = 2.1;
  vid.dispatchEvent({ type: 'timeupdate' });
  assert.equal(vid.currentTime, 1, 'timeupdate past trim_out loops cleanly back to trim_in');
  et.stopInlinePlayback();

  // 3. Timed text sync_audio offset shifts cue position & clicking selects text track in audioLanes
  const t1 = tracks.addTrack(editor.state, 'text');
  editor.state.audio_clips[0].start = 2;
  editor.state.audio_clips[0].source_start = 0.5; // offset = +1.5s
  editor.state.text_lanes = [{
    id: 'tl1', title: 'Lyrics', sync_audio: true, audio_slot: 'audio4', track: t1,
    cues: [{ start: 1.0, end: 2.0, text: 'Synced line' }],
  }];
  editor.commit();
  const cueEl = findAll(et.textTrack, (n) => n.classList?.contains('h3cet-text-cue'))[0];
  assert.ok(cueEl && cueEl.title.includes('2.5–3.5 s'), `Timed text cue applies sync_audio offset (+1.5s -> 2.5–3.5 s), got ${cueEl?.title}`);
  cueEl.click();
  assert.equal(editor.audioLanes.selectedTextTrack, t1, 'Clicking text cue selects its text track in audioLanes');
  // Clicking text cue minimized Expanded View to Text inspector; re-expand for remaining assertions
  studio.setTimelineExpanded(true);

  // 4. Audio popover exposes inline <audio controls> player & paired undoStep on in_full_video toggle
  const audBar = findAll(et.audioTrack, (n) => n.classList?.contains('h3cet-audio-clip'))[0];
  assert.ok(audBar, 'Audio clip bar renders in Audio lane');
  audBar.click();
  const audPlayer = findAll(et._activePopover.el, (n) => n.tagName === 'AUDIO')[0];
  assert.ok(audPlayer && audPlayer.src.includes('pulse.wav'), 'Audio popover includes inline <audio controls> preview');
  const fullBtn = findAll(et._activePopover.el, (n) => n.tagName === 'BUTTON' && n.textContent.includes('full video'))[0];
  const undoBeforeAudio = undoSteps;
  fullBtn.click();
  assert.equal(editor.state.audio_clips[0].in_full_video, false);
  assert.ok(undoSteps >= undoBeforeAudio + 2, 'Audio popover in_full_video toggle records paired undoStep');
  et._closeSubPopover();

  // 5. Bridge ruler scrub moves playhead smoothly across inserting bridge + Ctrl+click closes composer + multi-select ctxBar + hygiene
  delete editor.state.tracks;
  editor.state.boxes = editor.state.boxes.slice(0, 4);
  for (const b of editor.state.boxes) { delete b.track; delete b.start; }
  editor.state.bridges = [{ before: 'c3', mode: 'flf2va', frames: 36, prompt: 'Bridge' }];
  editor.commit();
  const brGeom = et._layout.geom['bridge:c3'];
  const brLeft = brGeom.x;
  const brWidth = brGeom.w;
  const midInfo = et._trackXToSeekInfo(brLeft + brWidth * 0.5 + 10);
  assert.equal(midInfo.bridgeBefore, 'c3');
  assert.ok(midInfo.bridgeFrac > 0.3 && midInfo.bridgeFrac < 0.7, `Bridge scrub computes fractional bridge progress, got ${midInfo.bridgeFrac}`);
  et._bridgeScrub = { before: midInfo.bridgeBefore, frac: midInfo.bridgeFrac };
  et.placePlayhead(midInfo.frame);
  const phLeft = parseFloat(et.playheadCap.style.left);
  assert.ok(phLeft > brLeft + 10 && phLeft < brLeft + brWidth + 10, `Playhead positions inside bridge card during scrub, got ${phLeft}`);

  // Ctrl+click on prompt card adds to multi-selection and closes composer; multi-select ctxBar shows count
  et.openClipComposer(0);
  const pCard2 = findAll(et.promptGrid, (n) => n.dataset?.promptClip === 'c2')[0];
  pCard2.dispatchEvent({ type: 'click', target: pCard2, ctrlKey: true, button: 0, preventDefault() {}, stopPropagation() {} });
  assert.equal(et._composerEl, null, 'Ctrl+click on prompt card closes open composer instead of opening it');
  assert.ok(et.ctxBar.textContent.includes('2 clips'), 'Multi-select ctxBar shows selected clip count');
  assert.ok(et.ctxBar.textContent.includes('Delete (2)'), 'Multi-select ctxBar shows Delete (N)');

  // setActive(false) clears stale _previewTake & _composerAdvancedPins; isCalmDeselected tracks calm state
  et._previewTake = { boxId: 'c1', folder: 't2' };
  et._composerAdvancedPins.set('c1', true);
  et.setActive(false);
  assert.equal(et._previewTake, null, 'setActive(false) clears _previewTake');
  assert.equal(et._composerAdvancedPins.size, 0, 'setActive(false) clears _composerAdvancedPins');
  et.setActive(true);
  et._calmDeselected = true;
  assert.equal(et.isCalmDeselected(), true);

  // End-cap addWithJoin uses selected clip rather than always last clip, with paired undoStep
  et._calmDeselected = false;
  editor.select(1);
  const undoBeforeAdd = undoSteps;
  const origBoxCount = editor.state.boxes.length;
  const endCapBtn = findAll(et.videoGrid, (n) => n.classList?.contains('h3cet-end-cap'))[0];
  assert.ok(endCapBtn, 'End-cap quick-add button renders at end of Video rail');
  endCapBtn.click();
  const cutChoice = findAll(et._activePopover.el, (n) => n.classList?.contains('h3cet-pop-item') && n.textContent.includes('Cut'))[0];
  assert.ok(cutChoice, 'End-cap popover exposes Cut quick-add option');
  cutChoice.click();
  assert.equal(editor.state.boxes.length, origBoxCount + 1);
  assert.ok(undoSteps >= undoBeforeAdd + 2, 'End-cap quick-add records paired undoStep');

  editor.destroy();
});

test('Features 1-4: pill ellipsis & clickable wire pills, live hover-enlarge + PiP pin, nested Bridges lane (all modes + live edit preview), and bidirectional drag-to-connect visual memory', () => {
  setupStudioDom();
  const winListeners = new Map();
  globalThis.window.addEventListener = (type, fn) => {
    if (!winListeners.has(type)) winListeners.set(type, new Set());
    winListeners.get(type).add(fn);
  };
  globalThis.window.removeEventListener = (type, fn) => { winListeners.get(type)?.delete(fn); };
  const fireWin = (type, evt = {}) => {
    for (const fn of [...(winListeners.get(type) ?? [])]) fn(evt);
  };

  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  let undoSteps = 0;
  let stopCalls = 0;
  editor.host.undoStep = () => { undoSteps += 1; };
  editor.host.stop = () => { stopCalls += 1; return Promise.resolve(); };
  host.stop = () => { stopCalls += 1; return Promise.resolve(); };
  host.batchState = () => null;
  editor.bridgeStatusOf = (before) => ({
    status: 'done',
    ok: true,
    edge_stale: false,
    video: { file: { filename: `br_${before}.mp4` } },
    thumb: { filename: `br_${before}.png` },
  });
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);
  const et = editor.expandedTimeline;

  // --- Feature 1: Pill Overflow / Ellipsis + Unified Top Memory Band + Clean Join Pills + Clickable Wire Pills ---
  const css = document.getElementById('h3cet-style')?.textContent ?? '';
  assert.match(css, /\.h3cet-mem-badge\s*\{[^}]*text-overflow:\s*ellipsis/i, '.h3cet-mem-badge uses ellipsis');
  assert.match(css, /\.h3cet-mem-badge\s*\{[^}]*max-width:\s*56%/i, '.h3cet-mem-badge constrains width in clip header');
  assert.match(css, /\.h3cet-join-pill\s*\{[^}]*text-overflow:\s*ellipsis/i, '.h3cet-join-pill uses ellipsis');
  assert.match(css, /\.h3cet-mem-port\s*\{[^}]*top:\s*-7px/i, '.h3cet-mem-port sits on TOP edge of clip cards');
  assert.ok(et.legendBar.textContent.includes('Memory') && !et.legendBar.textContent.includes('Below'),
    'Legend bar shows unified Memory group without Above/Below split');

  // Give entity e1 a very long name so the SVG wire pill label tests truncation & width sizing + full <title> tooltip
  editor.state.bible.entities[0].name = 'Upper Mirror Causeway Architectural Overlook';
  editor.commit();
  editor.select(2); // Clip 3 has memory='cast' -> links to Clip 1 in unified topMemSvg with long entity name
  const c1MemBadge = findAll(et.videoGrid, (n) => n.classList?.contains('h3cet-mem-badge'))[0];
  assert.ok(c1MemBadge && !c1MemBadge.hidden && c1MemBadge.title.includes('Upper Mirror Causeway'),
    'Clip header memBadge sets full untruncated title tooltip');
  assert.equal(et.botMemRow.hidden, true, 'botMemRow stays hidden; Cast routes into unified topMemSvg');
  const busPillG = findAll(et.topMemSvg, (n) => n.classList?.contains('h3cet-bus-pill') && n.style.display !== 'none')[0];
  assert.ok(busPillG, 'Unified top Memory band renders visible Cast bus pill');
  const pillTextNode = findAll(busPillG, (n) => n.tagName === 'TEXT')[0];
  const pillTitleNode = findAll(busPillG, (n) => n.tagName === 'TITLE')[0];
  const pillRectNode = findAll(busPillG, (n) => n.tagName === 'RECT')[0];
  assert.ok(pillTextNode.textContent.endsWith('…'), `Long SVG pill label truncates cleanly with ellipsis: ${pillTextNode.textContent}`);
  assert.ok(pillTitleNode.textContent.includes('Upper Mirror Causeway'), 'SVG pill <title> retains full untruncated label');
  assert.ok(Number(pillRectNode.getAttribute('width')) >= 180, 'SVG pill width expands generously for long text');

  // Bridged seam join pill shows crisp label ("New scene") without awkward "· bridge" truncation, plus bridge pip & tooltip
  const joinPill3 = findAll(et.videoGrid, (n) => n.dataset?.joinFor === 'c3')[0];
  assert.ok(joinPill3, 'Bridged seam renders join pill');
  assert.equal(joinPill3.textContent.trim(), 'New scene', 'Join pill keeps crisp label instead of "New scene · bridge"');
  assert.equal(joinPill3.classList.contains('has-bridge'), true, 'Bridged join pill marks .has-bridge');
  assert.ok(joinPill3.title.includes('bridge below'), `Bridged join pill tooltip describes bridge below: ${joinPill3.title}`);

  // Clicking a memory wire pill opens that clip's Composer AND its visual Remembers diagram menu!
  busPillG.dispatchEvent({ type: 'click', target: busPillG, bubbles: true, stopPropagation() {} });
  assert.equal(et._composerTarget?.boxId, 'c3', 'Clicking wire pill opens source clip composer');
  assert.equal(et._activePopover?.el?.dataset?.popover, 'memory-mode', 'Clicking wire pill opens visual Remembers diagram menu');
  assert.equal(findAll(et._activePopover.el, (n) => n.dataset?.memOption).length, 5, 'Visual Remembers menu renders all 5 modes');
  et.closePopover();
  et.closeComposer();

  // --- Feature 2: Live Hover-Enlarge Popover + Click-to-Pin Studio PiP ---
  const pipActions = [];
  studio.root.addEventListener('h3c-live-pip', (e) => pipActions.push(e.detail?.action));

  et.setLivePreview({ kind: 'clip', id: 'c1', url: 'data:image/jpeg;base64,AAA', mime: 'image/jpeg', label: 'Live · clip 1 · step 3 of 8', canStop: true, pipPinned: false });
  const cardOv = findAll(et.videoGrid, (n) => n.dataset?.liveOverlay === 'c1')[0];
  assert.ok(cardOv, 'Clip card renders live overlay');

  // Hovering live overlay opens floating .h3cet-live-hover popover with full-res <img> + Pin PiP + Stop
  cardOv.dispatchEvent({ type: 'pointerenter', bubbles: false });
  assert.ok(et._liveHoverEl && !et._liveHoverEl.hidden, 'Hovering live card overlay opens floating Live Hover Popover');
  const hoverImg = findAll(et._liveHoverEl, (n) => n.tagName === 'IMG')[0];
  assert.equal(hoverImg?.getAttribute('src'), 'data:image/jpeg;base64,AAA');
  // Next live step updates hover popover <img> in place (zero DOM recreation)
  et.setLivePreview({ kind: 'clip', id: 'c1', url: 'data:image/jpeg;base64,BBB', mime: 'image/jpeg', label: 'Live · clip 1 · step 4 of 8', canStop: true, pipPinned: false });
  assert.equal(findAll(et._liveHoverEl, (n) => n.tagName === 'IMG')[0], hoverImg, 'Hover popover reuses <img> across steps');
  assert.equal(hoverImg.getAttribute('src'), 'data:image/jpeg;base64,BBB');

  // Clicking Stop inside hover popover calls host.stop() and does NOT pin PiP
  const stopBeforeHover = stopCalls;
  findAll(et._liveHoverEl, (n) => n.dataset?.action === 'stop-render')[0].click();
  assert.equal(stopCalls, stopBeforeHover + 1, 'Hover popover Stop triggers h3c-stop-render -> host.stop()');
  assert.equal(pipActions.length, 0);

  // Clicking live overlay dispatches h3c-live-pip { action: 'pin' } and hides hover popover
  cardOv.click();
  assert.equal(pipActions.at(-1), 'pin', 'Clicking live card overlay dispatches h3c-live-pip pin');
  assert.equal(et._liveHoverEl.hidden, true, 'Hover popover hides on pin');

  // When pipPinned: true, liveBanner reflects pinned state and suppresses hover popover
  et.setLivePreview({ kind: 'clip', id: 'c1', url: 'data:image/jpeg;base64,CCC', mime: 'image/jpeg', label: 'Live · clip 1 · step 5 of 8', canStop: true, pipPinned: true });
  assert.equal(et._liveBannerPip.textContent, 'PiP pinned');
  assert.equal(et._liveBannerPip.getAttribute('aria-pressed'), 'true');
  et.liveBanner.dispatchEvent({ type: 'pointerenter', bubbles: false });
  assert.equal(et._liveHoverEl.hidden, true, 'Hover popover stays suppressed while Studio PiP is already pinned');
  et._liveBannerPip.click();
  assert.equal(pipActions.at(-1), 'toggle', 'Live banner PiP button dispatches toggle');
  et.setLivePreview(null);

  // --- Feature 3: Dedicated Nested Bridges Sub-Lane (insert/flf2va, zero-time edit + live preview, bypassed, empty auto-hide) ---
  editor.state.boxes[1].cut = true;
  editor.state.boxes[2].cut = true;
  editor.state.boxes[3].cut = true;
  editor.state.bridges = [
    { before: 'c2', mode: 'flf2va', frames: 36, camera: { movement: 'Dolly' }, prompt: 'FLF bridge' },
    { before: 'c3', mode: 'edit', frames: 29, left: 14, right: 15, prompt: 'Zero-time edit cut' },
    { before: 'c4', mode: 'insert', frames: 36, bypass: true, prompt: 'Bypassed bridge' },
  ];
  editor.commit();

  assert.equal(et.bridgesRow.hidden, false);
  assert.ok(et.bridgesRailSub.textContent.includes('2 · 1 off'), `Bridges rail shows active/off counts, got ${et.bridgesRailSub.textContent}`);
  assert.equal(findAll(et.videoGrid, (n) => n.dataset?.bridgeSpacer).length, 1, 'Only active inserting bridge renders Video spacer');
  assert.equal(findAll(et.bridgesGrid, (n) => n.classList?.contains('h3cet-bridge-card')).length, 3,
    'Nested Bridges lane renders ALL 3 bridges (flf2va, edit, bypassed)');

  const editCard = findAll(et.bridgesGrid, (n) => n.dataset?.bridgeBefore === 'c3')[0];
  assert.ok(editCard.classList.contains('is-edit'), 'Zero-time edit bridge card has .is-edit class');
  assert.ok(editCard.textContent.includes('←14f | 15f→'), 'Zero-time edit bridge card shows left/right frame brackets');
  const bypassedCard = findAll(et.bridgesGrid, (n) => n.dataset?.bridgeBefore === 'c4')[0];
  assert.ok(bypassedCard.classList.contains('is-bypassed') && bypassedCard.textContent.includes('Bypassed'),
    'Bypassed bridge card renders dashed dimmed state with Bypassed badge');

  // Live denoising preview AND inline playback work directly on zero-time edit bridge card!
  et.setLivePreview({ kind: 'bridge', id: 'c3', url: 'data:image/jpeg;base64,EDIT1', mime: 'image/jpeg', label: 'Bridge before clip 3 · 4/20', canStop: true });
  const editOv = findAll(editCard, (n) => n.dataset?.liveOverlay === 'bridge:c3')[0];
  assert.ok(editOv, 'Zero-time edit bridge card in nested Bridges lane receives live denoising preview overlay');
  et.setLivePreview(null);
  const editSelect = findAll(editCard, (n) => n.classList?.contains('h3cet-bridge-select'))[0];
  editSelect.dispatchEvent({ type: 'keydown', key: ' ', target: editSelect, preventDefault() {}, stopPropagation() {} });
  assert.ok(et._inlineVideoEl?.src?.includes('br_c3.mp4'), 'Spacebar plays zero-time edit bridge inline inside nested Bridges lane');
  et.stopInlinePlayback();

  // Clicking Video-lane bridge spacer opens Bridge Composer for that bridge
  findAll(et.videoGrid, (n) => n.dataset?.bridgeSpacerFor === 'c2')[0].click();
  assert.equal(et._composerTarget?.kind, 'bridge');
  assert.equal(et._composerTarget?.before, 'c2');
  et.closeComposer();

  // Removing all bridges auto-hides the nested Bridges lane
  editor.state.bridges = [];
  editor.commit();
  assert.equal(et.bridgesRow.hidden, true, 'Nested Bridges lane auto-hides cleanly when 0 bridges exist');

  // --- Feature 4: Excalidraw Bidirectional Drag-to-Connect Visual Memory ---
  const c1Card = findAll(et.videoGrid, (n) => n.dataset?.clipId === 'c1')[0];
  const c4Card = findAll(et.videoGrid, (n) => n.dataset?.clipId === 'c4')[0];
  c1Card.getBoundingClientRect = () => ({ left: 80, top: 100, right: 240, bottom: 220, width: 160, height: 120 });
  c4Card.getBoundingClientRect = () => ({ left: 620, top: 100, right: 780, bottom: 220, width: 160, height: 120 });

  const port4 = findAll(c4Card, (n) => n.dataset?.memPort === 'c4')[0];
  assert.ok(port4, 'Clip card renders .h3cet-mem-port drag connector');

  // Drag BACKWARD from Clip 4 top port -> Clip 1 card (resolves earlierIdx=0, laterIdx=3, arches upward above clips!)
  port4.dispatchEvent({ type: 'pointerdown', button: 0, clientX: 700, clientY: 100, target: port4, preventDefault() {}, stopPropagation() {} });
  assert.equal(et.root.classList.contains('is-mem-dragging'), true, 'Dragging port enters live wire-drag mode');
  fireWin('pointermove', { clientX: 160, clientY: 160, target: c1Card });
  const dragPill = findAll(et.root, (n) => n.classList?.contains('h3cet-mem-drag-pill'))[0];
  assert.equal(dragPill?.textContent, 'Clip 4 ← remembers ← Clip 1', 'Drag pill resolves direction automatically');
  assert.ok(parseFloat(dragPill.style.top) < 100, `Live drag wire pill arches upward above clip top (100), got ${dragPill.style.top}`);
  assert.equal(c1Card.classList.contains('is-mem-drop-target'), true, 'Hovered target clip highlights');

  // Escape aborts drag cleanly with zero mutation
  fireWin('keydown', { key: 'Escape', preventDefault() {}, stopPropagation() {} });
  assert.equal(et.root.classList.contains('is-mem-dragging'), false, 'Escape aborts wire-drag cleanly');
  assert.equal(et._memConnectPop, null);

  // Drag FORWARD from Clip 1 port -> Clip 4 card (also resolves earlierIdx=0, laterIdx=3!) and confirm Pinned moment
  const port1 = findAll(c1Card, (n) => n.dataset?.memPort === 'c1')[0];
  port1.dispatchEvent({ type: 'pointerdown', button: 0, clientX: 160, clientY: 220, target: port1, preventDefault() {}, stopPropagation() {} });
  fireWin('pointermove', { clientX: 700, clientY: 160, target: c4Card });
  fireWin('pointerup', { clientX: 700, clientY: 160, target: c4Card });
  assert.ok(et._memConnectPop?.element, 'Dropping on valid clip opens Visual Memory Connect Popover');
  assert.equal(et._memConnectPop.element.dataset.earlierIdx, '0');
  assert.equal(et._memConnectPop.element.dataset.laterIdx, '3');

  // Select Pinned moment -> Middle preset -> Link memory
  const selModeRow = findAll(et._memConnectPop.element, (n) => n.dataset?.memoryMode === 'selected')[0];
  assert.ok(selModeRow, 'Connect popover renders Pinned moment diagram row');
  selModeRow.click();
  const midPreset = findAll(et._memConnectPop.element, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Middle'))[0];
  midPreset?.click();
  const applyBtn = findAll(et._memConnectPop.element, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Link memory'))[0];
  assert.ok(applyBtn, 'Pinned moment shows Link memory confirm button');
  const undoBeforeLink = undoSteps;
  applyBtn.click();
  assert.equal(editor.state.boxes[3].memory, 'selected');
  assert.ok(editor.state.boxes[3].memories.some((m) => m.box === 'c1' && m.frame === 36),
    `applyMemoryConnection saved Middle frame pin on c4: ${JSON.stringify(editor.state.boxes[3].memories)}`);
  assert.ok(undoSteps >= undoBeforeLink + 2, 'Memory wire link records paired undoStep');
  assert.equal(et._memConnectPop, null, 'Connect popover closes after apply');

  delete c1Card.getBoundingClientRect;
  delete c4Card.getBoundingClientRect;
  editor.destroy();
});

test('ExpandedTimeline stacks multiple text lanes separately, ignores duplicate legacy timed_text, selects track on click, and repositions all lanes on zoom', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  studio.host = host;
  studio.borrow();

  // Pure helper: dual timed_text + text_lanes does not duplicate cues; order follows state.tracks
  tracks.enableTracks(editor.state);
  const t1 = tracks.addTrack(editor.state, 'text');
  const t2 = tracks.addTrack(editor.state, 'text');
  const tr1 = editor.state.tracks.find((t) => t.id === t1);
  const tr2 = editor.state.tracks.find((t) => t.id === t2);
  tr1.name = 'English';
  tr2.name = 'Português';
  editor.state.timed_text = { cues: [{ start: 0.5, end: 3.0, text: 'Legacy duplicate' }] };
  editor.state.text_lanes = [
    {
      track: t2,
      attachment: {
        start: 0, source_start: 0,
        cues: [
          { start: 0.5, end: 3.5, text: 'Eram quase onze da noite' },
          { start: 4.0, end: 7.0, text: 'A rua estava deserta' },
        ],
      },
    },
    {
      track: t1,
      attachment: {
        start: 0, source_start: 0,
        cues: [
          { start: 0.5, end: 3.5, text: 'It was almost eleven at night' },
          { start: 4.0, end: 7.0, text: 'The street was empty' },
        ],
      },
    },
  ];
  const lanes = collectTextLanes(editor.state);
  assert.equal(lanes.length, 2, 'collectTextLanes must separate 2 text lanes and ignore duplicate legacy timed_text');
  assert.equal(lanes[0].trackId, t1, 'Lane order follows state.tracks');
  assert.equal(lanes[0].name, 'English');
  assert.equal(lanes[1].trackId, t2);
  assert.equal(lanes[1].name, 'Português');

  // Legacy-only timed_text (no populated text_lanes) still produces one Text lane
  const legacyOnly = collectTextLanes({ timed_text: { cues: [{ start: 0.2, end: 1.4, text: 'Solo line' }] } });
  assert.equal(legacyOnly.length, 1);
  assert.equal(legacyOnly[0].name, 'Text');
  assert.equal(legacyOnly[0].cues[0].text, 'Solo line');

  // Render Expanded Timeline and verify stacked .h3cet-text-lane rows + aligned rail items
  editor.commit();
  studio.setTimelineExpanded(true);
  const et = editor.expandedTimeline;
  assert.equal(et.textRow.hidden, false);

  const laneEls = findAll(et.textTrack, (n) => n.classList?.contains('h3cet-text-lane'));
  assert.equal(laneEls.length, 2, 'Two text lanes render as two distinct .h3cet-text-lane rows');
  assert.equal(laneEls[0].dataset.textTrack, t1);
  assert.equal(laneEls[1].dataset.textTrack, t2);
  const lane1Cues = findAll(laneEls[0], (n) => n.classList?.contains('h3cet-text-cue'));
  const lane2Cues = findAll(laneEls[1], (n) => n.classList?.contains('h3cet-text-cue'));
  assert.deepEqual(lane1Cues.map((c) => c.textContent), ['It was almost eleven at night', 'The street was empty']);
  assert.deepEqual(lane2Cues.map((c) => c.textContent), ['Eram quase onze da noite', 'A rua estava deserta']);
  assert.equal(findAll(et.textTrack, (n) => n.classList?.contains('h3cet-text-cue')).length, 4);

  const railItems = findAll(et.textRail, (n) => n.classList?.contains('h3cet-text-rail-item'));
  assert.equal(railItems.length, 2, 'Left rail renders one aligned label per stacked text lane');
  assert.deepEqual(railItems.map((r) => r.textContent), ['English', 'Português']);

  // Zooming repositions cues in BOTH lanes even after a redundant re-render (replaceChanged DOM reuse)
  et.render();
  const beforeL1 = parseFloat(lane1Cues[1].style.left);
  const beforeL2 = parseFloat(lane2Cues[1].style.left);
  studio.setZoom(3);
  const afterL1 = parseFloat(lane1Cues[1].style.left);
  const afterL2 = parseFloat(lane2Cues[1].style.left);
  assert.ok(afterL1 > beforeL1, `Lane 1 cue shifts right on zoom (${beforeL1} -> ${afterL1})`);
  assert.ok(afterL2 > beforeL2, `Lane 2 cue shifts right on zoom (${beforeL2} -> ${afterL2})`);

  // Clicking lane 2 rail label selects track t2 and minimizes to Text inspector
  railItems[1].click();
  assert.equal(editor.audioLanes.selectedTextTrack, t2, 'Clicking lane 2 rail label selects track t2');
  assert.equal(studio.isTimelineExpanded(), false, 'Clicking lane 2 rail label minimizes to Text inspector');
  assert.equal(studio.inspectorTarget.kind, 'text');

  // Re-expand and verify clicking a lane 2 cue also selects track t2
  studio.setTimelineExpanded(true);
  editor.audioLanes.selectedTextTrack = t1;
  const freshLane2Cue = findAll(et.textTrack, (n) => n.classList?.contains('h3cet-text-lane'))[1]
    .children[0];
  freshLane2Cue.click();
  assert.equal(editor.audioLanes.selectedTextTrack, t2, 'Clicking lane 2 cue selects track t2');

  editor.destroy();
});

test('ExpandedTimeline._scrubStart caches rulerTrack bounds, coalesces pointermove via rAF, preserves bridge metadata, and commits scrubbing: false', () => {
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);

  const et = editor.expandedTimeline;
  assert.ok(et._layout, 'expanded timeline layout must be ready');

  // Track window pointer listeners manually in fake_dom environment
  const winListeners = new Map();
  const origAdd = globalThis.window.addEventListener;
  const origRemove = globalThis.window.removeEventListener;
  globalThis.window.addEventListener = (type, fn) => {
    if (!winListeners.has(type)) winListeners.set(type, new Set());
    winListeners.get(type).add(fn);
  };
  globalThis.window.removeEventListener = (type, fn) => {
    winListeners.get(type)?.delete(fn);
  };
  const fireWin = (type, evt) => {
    for (const fn of [...(winListeners.get(type) ?? [])]) fn(evt);
  };

  let rectCalls = 0;
  et.rulerTrack.getBoundingClientRect = () => {
    rectCalls += 1;
    return { left: 80, top: 0, right: 880, bottom: 24, width: 800, height: 24 };
  };

  const rafQueue = [];
  const origRaf = globalThis.requestAnimationFrame;
  const origCancelRaf = globalThis.cancelAnimationFrame;
  globalThis.requestAnimationFrame = (cb) => { rafQueue.push(cb); return rafQueue.length; };
  globalThis.cancelAnimationFrame = (id) => { rafQueue[id - 1] = null; };

  const events = [];
  et.root.addEventListener('h3c-seek', (e) => events.push({ ...e.detail }));

  try {
    // 1. pointerdown reads rulerTrack bounds once and dispatches scrubbing: true
    et._scrubStart({ button: 0, clientX: 120, preventDefault() {} });
    assert.equal(rectCalls, 1, 'pointerdown reads rulerTrack.getBoundingClientRect() once');
    assert.equal(events.length, 1);
    assert.equal(events[0].scrubbing, true);

    // 2. 10 rapid pointermove events: zero getBoundingClientRect() calls, 1 coalesced rAF
    for (let i = 1; i <= 10; i += 1) {
      fireWin('pointermove', { clientX: 120 + i * 25 });
    }
    assert.equal(rectCalls, 1, '10 pointermoves must call rulerTrack.getBoundingClientRect() zero times');
    assert.equal(events.length, 1, 'pointermoves before rAF must not dispatch synchronous h3c-seek');
    assert.equal(rafQueue.length, 1, '10 pointermoves coalesce into 1 scheduled rAF');

    rafQueue.shift()();
    assert.equal(events.length, 2);
    assert.equal(events[1].scrubbing, true);

    // 3. Releasing via pointerup emits scrubbing: false commit and cleans up listeners
    fireWin('pointerup', { clientX: 400 });
    assert.equal(events.length, 3);
    assert.equal(events[2].scrubbing, false);
    assert.equal(rectCalls, 1);
    assert.equal(winListeners.get('pointermove')?.size ?? 0, 0, 'pointermove listener removed on pointerup');

    // 4. Bridge scrub metadata (sec, bridgeBefore, bridgeFrac) preserved on both move and commit
    const origTrackXToSeekInfo = et._trackXToSeekInfo.bind(et);
    et._trackXToSeekInfo = (x) => ({
      frame: 48,
      sec: 2.5,
      bridgeBefore: 'c2',
      bridgeFrac: Math.min(1, Math.max(0, x / 500)),
    });
    events.length = 0;
    et._scrubStart({ button: 0, clientX: 180, preventDefault() {} });
    fireWin('pointermove', { clientX: 280 });
    assert.equal(rafQueue.length, 1);
    rafQueue.shift()();
    fireWin('pointercancel', {});
    assert.equal(events.length, 3);
    assert.equal(events[1].scrubbing, true);
    assert.equal(events[1].bridgeBefore, 'c2');
    assert.equal(events[1].sec, 2.5);
    assert.ok(Number.isFinite(events[1].bridgeFrac));
    assert.equal(events[2].scrubbing, false);
    assert.equal(events[2].bridgeBefore, 'c2');
    assert.equal(events[2].sec, 2.5);
    assert.equal(events[2].bridgeFrac, events[1].bridgeFrac);
    et._trackXToSeekInfo = origTrackXToSeekInfo;
  } finally {
    et._endScrub?.({ commit: false });
    globalThis.window.addEventListener = origAdd;
    globalThis.window.removeEventListener = origRemove;
    globalThis.requestAnimationFrame = origRaf;
    globalThis.cancelAnimationFrame = origCancelRaf;
    editor.destroy();
  }
});

test('ExpandedTimeline propagates playbackRate on open, live updates, inline clip/bridge/composer videos, and trimmed loop boundaries', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  // Provide rendered videos for clip c1 (trimmed) and bridge before c3
  editor.state.boxes[0].trim_in = 12;
  editor.state.boxes[0].trim_out = 60;
  editor.statusOf = (box) => ({ video: { file: { filename: `${box.id}.mp4`, type: 'output' } } });
  editor.bridgeStatusOf = (before) => (before === 'c3'
    ? { video: { file: { filename: 'bridge_c3.mp4', type: 'output' } } }
    : null);
  studio.host = host;
  studio.borrow();

  try {
    // 1. Set 2x in compact mode, then open Expanded Timeline -> rate syncs into expandedTimeline
    assert.equal(studio.setPlaybackRate(2), 2);
    studio.setTimelineExpanded(true);
    const et = editor.expandedTimeline;
    assert.equal(et.playbackRate, 2, 'applyTimelineExpanded syncs Studio playbackRate into ExpandedTimeline');

    // Clamp checks on ExpandedTimeline.setPlaybackRate
    assert.equal(et.setPlaybackRate(0.1), 0.25);
    assert.equal(et.setPlaybackRate(10), 4);
    assert.equal(et.setPlaybackRate(null), 1);
    assert.equal(et.setPlaybackRate(''), 1);
    assert.equal(et.setPlaybackRate(NaN), 1);
    assert.equal(studio.setPlaybackRate(2), 2);

    // 2. Starting inline clip playback applies defaultPlaybackRate and playbackRate = 2
    editor.select(0);
    assert.equal(et.toggleSelectedPlayback(), true);
    const clipVid = et._inlineVideoEl;
    assert.ok(clipVid, 'inline clip video should be mounted');
    assert.equal(clipVid.defaultPlaybackRate, 2);
    assert.equal(clipVid.playbackRate, 2);

    // 3. Live rate change via Studio.setPlaybackRate updates active inline video immediately
    studio.setPlaybackRate(0.5);
    assert.equal(et.playbackRate, 0.5);
    assert.equal(clipVid.defaultPlaybackRate, 0.5);
    assert.equal(clipVid.playbackRate, 0.5);
    assert.equal(studio.transport.rateSelect.value, '0.5');

    // 4. Trimmed clip loop boundaries stay respected at rates > 1x
    studio.setPlaybackRate(2);
    assert.equal(clipVid.playbackRate, 2);
    clipVid.currentTime = 60 / model.FPS; // at trim_out
    clipVid.dispatchEvent({ type: 'timeupdate', target: clipVid });
    assert.equal(clipVid.currentTime, 12 / model.FPS, 'trimmed clip loops back to trim_in at 2x');
    assert.equal(clipVid.playbackRate, 2, 'playbackRate remains 2 after trim loop');

    et.stopInlinePlayback();
    assert.equal(et.isInlinePlaying(), false);

    // 5. Inline bridge playback applies active rate and updates live
    const brSpan = et._spans?.bridgeSpans?.c3;
    const brEntry = et._bridgeNodes.get('c3');
    assert.ok(brSpan && brEntry, 'bridge c3 span and node should exist');
    et._playBridge(brSpan, brEntry.card, brEntry.thumb);
    const bridgeVid = et._inlineVideoEl;
    assert.ok(bridgeVid, 'inline bridge video should be mounted');
    assert.equal(bridgeVid.defaultPlaybackRate, 2);
    assert.equal(bridgeVid.playbackRate, 2);
    studio.setPlaybackRate(1.5);
    assert.equal(bridgeVid.defaultPlaybackRate, 1.5);
    assert.equal(bridgeVid.playbackRate, 1.5);
    et.stopInlinePlayback();

    // 6. Composer bridge preview video applies active rate on creation and live updates
    et.openBridgeComposer('c3', brSpan.boxIndex, brEntry.card);
    const compVid = et._composerEl?.querySelector?.('[data-bridge-preview-video="c3"]');
    assert.ok(compVid, 'composer bridge preview video should be created');
    assert.equal(compVid.defaultPlaybackRate, 1.5);
    assert.equal(compVid.playbackRate, 1.5);
    studio.setPlaybackRate(0.75);
    assert.equal(compVid.defaultPlaybackRate, 0.75);
    assert.equal(compVid.playbackRate, 0.75);
    et.closeComposer();
  } finally {
    studio.shuttle(0);
    editor.destroy();
  }
});

test('Studio.shuttle handles J/K/L directly in Expanded Timeline without collapsing, updates badges, and resets on rate change or stop', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  editor.statusOf = (box) => ({ video: { file: { filename: `${box.id}.mp4`, type: 'output' } } });
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);

  const et = editor.expandedTimeline;
  try {
    studio.setPlaybackRate(1.5);
    assert.equal(studio.isTimelineExpanded(), true);

    // 1. Forward shuttle (L): starts inline playback and cycles 1x -> 2x -> 4x without collapsing
    studio.shuttle(1);
    assert.equal(studio.isTimelineExpanded(), true, 'L must not collapse Expanded Timeline');
    assert.equal(et.isInlinePlaying(), true, 'L starts inline playback when idle');
    assert.equal(studio.shuttleSpeed, 1);
    assert.equal(et._inlineVideoEl.defaultPlaybackRate, 1, 'L sets defaultPlaybackRate alongside playbackRate');
    assert.equal(et._inlineVideoEl.playbackRate, 1);
    assert.equal(et.playbackRate, 1.5, 'et.playbackRate stays at baseRate during shuttle');
    assert.equal(studio.transport.fwdSpeedEl.hidden, true);

    studio.shuttle(1);
    assert.equal(studio.isTimelineExpanded(), true);
    assert.equal(studio.shuttleSpeed, 2);
    assert.equal(et._inlineVideoEl.defaultPlaybackRate, 2);
    assert.equal(et._inlineVideoEl.playbackRate, 2);
    assert.equal(et.playbackRate, 1.5);
    assert.equal(studio.transport.fwdSpeedEl.hidden, false);
    assert.equal(studio.transport.fwdSpeedEl.textContent, '2×');

    studio.shuttle(1);
    assert.equal(studio.isTimelineExpanded(), true);
    assert.equal(studio.shuttleSpeed, 4);
    assert.equal(et._inlineVideoEl.defaultPlaybackRate, 4);
    assert.equal(et._inlineVideoEl.playbackRate, 4);
    assert.equal(studio.transport.fwdSpeedEl.textContent, '4×');

    // Layout update (applyTimelineExpanded) while already expanded must not clobber active 4x shuttle
    studio.applyTimelineExpanded();
    assert.equal(studio.shuttleSpeed, 4);
    assert.equal(et._inlineVideoEl.defaultPlaybackRate, 4, 'applyTimelineExpanded must not reset active shuttle defaultPlaybackRate');
    assert.equal(et._inlineVideoEl.playbackRate, 4, 'applyTimelineExpanded must not reset active shuttle playbackRate');

    // 2. Selecting a fixed playback speed while at 4x shuttle clears shuttle badge and updates inline rate
    studio.setPlaybackRate(0.5);
    assert.equal(studio.isTimelineExpanded(), true);
    assert.equal(studio.shuttleSpeed, 1);
    assert.equal(et._inlineVideoEl.defaultPlaybackRate, 0.5);
    assert.equal(et._inlineVideoEl.playbackRate, 0.5);
    assert.equal(studio.transport.fwdSpeedEl.hidden, true);
    assert.equal(studio.transport.rateSelect.value, '0.5');

    // Ramp back to 2x shuttle, then stop inline playback directly -> shuttleSpeed resets and badges clear
    studio.shuttle(1);
    assert.equal(studio.shuttleSpeed, 2);
    assert.equal(studio.transport.fwdSpeedEl.hidden, false);
    et.stopInlinePlayback();
    assert.equal(et.isInlinePlaying(), false);
    assert.equal(studio.shuttleSpeed, 0, 'stopping inline playback resets shuttleSpeed');
    assert.equal(et.playbackRate, 0.5, 'base playback rate is preserved');
    assert.equal(studio.transport.fwdSpeedEl.hidden, true);

    // 3. Reverse shuttle (J): pauses inline playback and steps playhead backward at -1x -> -2x -> -4x
    studio.shuttle(1);
    assert.equal(et.isInlinePlaying(), true);
    editor.setPlayhead(10);

    studio.shuttle(-1);
    assert.equal(studio.isTimelineExpanded(), true, 'J must not collapse Expanded Timeline');
    assert.equal(et.isInlinePlaying(), false, 'J stops inline video playback');
    assert.equal(studio.shuttleSpeed, -1);
    assert.equal(editor.playheadFrame, 9);
    assert.equal(studio.transport.revSpeedEl.hidden, false);
    assert.equal(studio.transport.revSpeedEl.textContent, '1×');

    studio.shuttle(-1);
    assert.equal(studio.shuttleSpeed, -2);
    assert.equal(editor.playheadFrame, 8);
    assert.equal(studio.transport.revSpeedEl.textContent, '2×');

    studio.shuttle(-1);
    assert.equal(studio.shuttleSpeed, -4);
    assert.equal(editor.playheadFrame, 6, '-4x reverse shuttle steps 2 frames per tick to avoid 16ms clamping cap');
    assert.equal(studio.transport.revSpeedEl.textContent, '4×');

    // 4. Stop shuttle (K): stops reverse shuttle, clears badges, preserves user's chosen rateSelect
    studio.shuttle(0);
    assert.equal(studio.isTimelineExpanded(), true, 'K must not collapse Expanded Timeline');
    assert.equal(studio.shuttleSpeed, 0);
    assert.equal(studio._reverseTimer, null);
    assert.equal(studio.transport.revSpeedEl.hidden, true);
    assert.equal(studio.transport.fwdSpeedEl.hidden, true);
    assert.equal(studio.transport.rateSelect.value, '0.5');

    // 5. Reverse shuttle stops cleanly when reaching frame 0
    editor.setPlayhead(1);
    studio.shuttle(-1);
    assert.equal(editor.playheadFrame, 0);
    assert.equal(studio.shuttleSpeed, 0, 'reverse shuttle resets shuttleSpeed at frame 0');
    assert.equal(studio._reverseTimer, null);
    assert.equal(studio.transport.revSpeedEl.hidden, true);

    // 6. Composer bridge preview video is supported by startInlinePlayback() when no bridge card is mounted
    editor.bridgeStatusOf = (before) => (before === 'c3'
      ? { video: { file: { filename: 'bridge_c3.mp4', type: 'output' } } }
      : null);
    const brSpan = et._spans?.bridgeSpans?.c3;
    const brEntry = et._bridgeNodes.get('c3');
    et.openBridgeComposer('c3', brSpan.boxIndex, brEntry.card);
    et._selectedBridgeBefore = 'c3';
    et._bridgeNodes.delete('c3');
    const compVid = et._composerEl?.querySelector?.('[data-bridge-preview-video="c3"]');
    assert.ok(compVid, 'composer bridge preview video exists');
    compVid.paused = true;
    compVid.play = () => { compVid.paused = false; return Promise.resolve(); };
    compVid.pause = () => { compVid.paused = true; };
    studio.shuttle(1);
    assert.equal(compVid.paused, false, 'L starts composer bridge preview video');
    assert.equal(studio.shuttleSpeed, 1);
    assert.equal(compVid.defaultPlaybackRate, 1);
    assert.equal(compVid.playbackRate, 1);
    studio.shuttle(1);
    assert.equal(studio.shuttleSpeed, 2);
    assert.equal(compVid.defaultPlaybackRate, 2);
    assert.equal(compVid.playbackRate, 2);
    studio.shuttle(0);
    assert.equal(compVid.paused, true, 'K pauses composer bridge preview video');
    assert.equal(studio.shuttleSpeed, 0);
    et.closeComposer();
    et._selectedBridgeBefore = null;

    // 7. Throwing playbackRate setters (Safari/codec safety) do not break setPlaybackRate or shuttle
    const throwingVid = {
      set defaultPlaybackRate(_v) { throw new Error('NotSupportedError'); },
      set playbackRate(_v) { throw new Error('NotSupportedError'); },
      play() { return Promise.resolve(); },
      pause() {},
    };
    et._inlineVideoEl = throwingVid;
    et._playingKey = 'c1';
    assert.doesNotThrow(() => studio.setPlaybackRate(2));
    assert.doesNotThrow(() => studio.shuttle(1));
    et._inlineVideoEl = null;
    et._playingKey = null;
    studio.shuttle(0);

    // 8. Unrendered clips: L does not collapse, J still steps playhead backward while staying expanded
    editor.statusOf = () => null;
    editor.bridgeStatusOf = () => null;
    studio.shuttle(1);
    assert.equal(studio.isTimelineExpanded(), true, 'L with no playable video must stay expanded');
    assert.equal(studio.shuttleSpeed, 0);

    editor.setPlayhead(5);
    studio.shuttle(-1);
    assert.equal(studio.isTimelineExpanded(), true, 'J with no playable video must stay expanded');
    assert.equal(editor.playheadFrame, 4, 'J still steps playhead backward when clips exist');
    assert.equal(studio.shuttleSpeed, -1);
    studio.shuttle(0);
  } finally {
    studio.shuttle(0);
    editor.destroy();
  }
});

test('Minimizing Expanded Timeline during active forward shuttle (2x/4x) resets shuttleSpeed, clears compact Viewer badge, and resets next L press to 1x', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  editor.statusOf = (box) => ({ video: { file: { filename: `${box.id}.mp4`, type: 'output' } } });
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);

  const et = editor.expandedTimeline;
  try {
    studio.setPlaybackRate(1.5);

    // Ramp forward shuttle in Expanded Timeline to 2x
    studio.shuttle(1);
    studio.shuttle(1);
    assert.equal(studio.isTimelineExpanded(), true);
    assert.equal(et.isInlinePlaying(), true);
    assert.equal(studio.shuttleSpeed, 2);
    assert.equal(studio.transport.fwdSpeedEl.hidden, false);
    assert.equal(studio.transport.fwdSpeedEl.textContent, '2×');
    assert.equal(studio.transport.fwdButton.getAttribute('aria-pressed'), 'true');

    // Minimize Expanded Timeline while at 2x forward shuttle
    studio.setTimelineExpanded(false);
    assert.equal(studio.isTimelineExpanded(), false);
    assert.equal(et.isInlinePlaying(), false, 'collapsing stops inline playback');
    assert.equal(studio.shuttleSpeed, 0, 'collapsing during forward shuttle resets shuttleSpeed to 0');
    assert.equal(et.playbackRate, 1.5, 'base playbackRate is preserved');
    assert.equal(studio.transport.fwdSpeedEl.hidden, true, 'compact Viewer fwd badge is cleared');
    assert.equal(studio.transport.fwdButton.getAttribute('aria-pressed'), 'false', 'compact Viewer fwdButton aria-pressed is false');

    // Next single L press in compact Viewer starts at 1x, NOT 4x
    const compactVid = {
      paused: true,
      currentTime: 0,
      duration: 10,
      defaultPlaybackRate: 1,
      playbackRate: 1,
      play() { this.paused = false; return Promise.resolve(); },
      pause() { this.paused = true; },
    };
    studio.activePlayer = () => ({ kind: 'video', video: compactVid });
    studio.shuttle(1);
    assert.equal(studio.shuttleSpeed, 1, 'next single L press in compact Viewer starts at 1x rather than jumping to 4x');
    assert.equal(compactVid.playbackRate, 1);
    assert.equal(studio.transport.fwdSpeedEl.hidden, true);
    assert.equal(studio.transport.fwdButton.getAttribute('aria-pressed'), 'false');

    // Also verify collapsing from 4x forward shuttle and re-expanding
    studio.shuttle(0);
    studio.setTimelineExpanded(true);
    studio.shuttle(1);
    studio.shuttle(1);
    studio.shuttle(1);
    assert.equal(studio.shuttleSpeed, 4);
    assert.equal(studio.transport.fwdSpeedEl.textContent, '4×');
    studio.setTimelineExpanded(false);
    assert.equal(studio.shuttleSpeed, 0, 'collapsing from 4x forward shuttle resets shuttleSpeed to 0');
    assert.equal(studio.transport.fwdSpeedEl.hidden, true);
    assert.equal(studio.transport.fwdButton.getAttribute('aria-pressed'), 'false');
  } finally {
    studio.shuttle(0);
    editor.destroy();
  }
});

test('Expanding Timeline pauses active ComparePlayer, restores compact 2x shuttle rate, and syncs transport on compact -2x reverse shuttle', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  editor.statusOf = (box) => ({ video: { file: { filename: `${box.id}.mp4`, type: 'output' } } });
  studio.host = host;
  studio.borrow();

  try {
    studio.setPlaybackRate(1.5);

    // 1. Expanding from active ComparePlayer playback pauses ComparePlayer, restores playbackRate, and syncs transport
    let comparePausedCalls = 0;
    const fakeCompare = {
      paused: false,
      currentTime: 1,
      duration: 5,
      playbackRate: 2,
      pause() {
        comparePausedCalls += 1;
        this.paused = true;
      },
      play() {
        this.paused = false;
        return Promise.resolve();
      },
    };
    studio.activePlayer = () => ({ kind: 'compare', player: fakeCompare });
    studio.shuttleSpeed = 2;
    studio.syncTransport();
    assert.equal(studio.transport.playing, true);
    assert.equal(studio.transport.playButton.getAttribute('aria-pressed'), 'true');
    assert.equal(studio.transport.playButton.title, 'Pause (Space)');
    assert.equal(studio.transport.fwdSpeedEl.hidden, false);
    assert.equal(studio.transport.fwdSpeedEl.textContent, '2×');
    assert.equal(studio.transport.fwdButton.getAttribute('aria-pressed'), 'true');

    studio.setTimelineExpanded(true);
    assert.equal(studio.isTimelineExpanded(), true);
    assert.equal(comparePausedCalls, 1, 'ComparePlayer.pause() must be called when expanding Timeline');
    assert.equal(fakeCompare.paused, true);
    assert.equal(fakeCompare.playbackRate, 1.5, 'ComparePlayer.playbackRate restored to baseRate');
    assert.equal(studio.shuttleSpeed, 0);
    assert.equal(studio.transport.playing, false, 'syncTransport updates playing to false');
    assert.equal(studio.transport.playButton.getAttribute('aria-pressed'), 'false');
    assert.equal(studio.transport.playButton.title, 'Play (Space)');
    assert.equal(studio.transport.fwdSpeedEl.hidden, true);
    assert.equal(studio.transport.fwdButton.getAttribute('aria-pressed'), 'false');

    // 2. Expanding from compact 2x forward shuttle restores video defaultPlaybackRate & playbackRate without relying on async pause event
    studio.setTimelineExpanded(false);
    let vidPauseCalls = 0;
    const compactVid = {
      paused: true,
      currentTime: 0,
      duration: 10,
      defaultPlaybackRate: 1.5,
      playbackRate: 1.5,
      play() { this.paused = false; return Promise.resolve(); },
      pause() { vidPauseCalls += 1; this.paused = true; },
    };
    studio.activePlayer = () => ({ kind: 'video', video: compactVid });
    studio.shuttle(1);
    studio.shuttle(1);
    assert.equal(studio.shuttleSpeed, 2);
    assert.equal(compactVid.playbackRate, 2);
    assert.equal(studio.transport.fwdSpeedEl.hidden, false);
    assert.equal(studio.transport.fwdButton.getAttribute('aria-pressed'), 'true');

    studio.setTimelineExpanded(true);
    assert.equal(vidPauseCalls, 1, 'compact video paused on expand');
    assert.equal(compactVid.defaultPlaybackRate, 1.5, 'compact video defaultPlaybackRate restored to baseRate');
    assert.equal(compactVid.playbackRate, 1.5, 'compact video playbackRate restored to baseRate');
    assert.equal(studio.shuttleSpeed, 0);
    assert.equal(studio.transport.fwdSpeedEl.hidden, true);
    assert.equal(studio.transport.fwdButton.getAttribute('aria-pressed'), 'false');

    // 3. Expanding from compact -2x reverse shuttle stops reverse timer and clears revSpeedEl / aria-pressed via syncTransport()
    studio.setTimelineExpanded(false);
    compactVid.currentTime = 4;
    studio.shuttle(-1);
    studio.shuttle(-1);
    assert.equal(studio.shuttleSpeed, -2);
    assert.equal(studio.transport.revSpeedEl.hidden, false);
    assert.equal(studio.transport.revSpeedEl.textContent, '2×');
    assert.equal(studio.transport.revButton.getAttribute('aria-pressed'), 'true');
    assert.equal(studio.transport.playing, true);
    assert.equal(studio.transport.playButton.getAttribute('aria-pressed'), 'true');

    studio.setTimelineExpanded(true);
    assert.equal(studio._reverseTimer, null, 'reverse timer cleared on expand');
    assert.equal(studio.shuttleSpeed, 0);
    assert.equal(studio.transport.revSpeedEl.hidden, true, 'revSpeedEl hidden after expanding from compact reverse shuttle');
    assert.equal(studio.transport.revButton.getAttribute('aria-pressed'), 'false', 'revButton aria-pressed cleared');
    assert.equal(studio.transport.playing, false, 'playing restored to false');
    assert.equal(studio.transport.playButton.getAttribute('aria-pressed'), 'false', 'play button aria-pressed restored to false');
  } finally {
    studio.shuttle(0);
    editor.destroy();
  }
});

test('Bridge Composer preview video syncs transport on play/pause/ended and cleans up active 2x/4x shuttle on closeComposer() and composer replacement', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  editor.statusOf = (box) => ({ video: { file: { filename: `${box.id}.mp4`, type: 'output' } } });
  editor.bridgeStatusOf = (before) => (before === 'c3'
    ? { video: { file: { filename: 'bridge_c3.mp4', type: 'output' } } }
    : null);
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);

  const et = editor.expandedTimeline;
  const wireMockCompVid = (vid) => {
    vid.paused = true;
    vid.ended = false;
    vid.pauseCalls = 0;
    vid.play = () => { vid.paused = false; vid.ended = false; return Promise.resolve(); };
    vid.pause = () => { vid.pauseCalls += 1; vid.paused = true; };
    return vid;
  };

  try {
    studio.setPlaybackRate(1.25);
    const brSpan = et._spans?.bridgeSpans?.c3;
    const brEntry = et._bridgeNodes.get('c3');
    assert.ok(brSpan && brEntry, 'bridge c3 span and node exist');

    // Open Bridge Composer without manually setting _selectedBridgeBefore (e.g. via Clip Composer's "Edit bridge" button)
    et._selectedBridgeBefore = null;
    et._bridgeNodes.delete('c3');
    et.openBridgeComposer('c3', brSpan.boxIndex, brEntry.card);
    assert.equal(et._selectedBridgeBefore, 'c3', 'openBridgeComposer sets _selectedBridgeBefore');

    const compVid = wireMockCompVid(et._composerEl?.querySelector?.('[data-bridge-preview-video="c3"]'));
    assert.ok(compVid, 'composer bridge preview video exists');

    // 1. Native pause during 2x shuttle resets shuttleSpeed, restores playbackRate, clears badge, and next L starts at 1x
    studio.shuttle(1);
    studio.shuttle(1);
    assert.equal(studio.shuttleSpeed, 2);
    assert.equal(compVid.playbackRate, 2);
    assert.equal(studio.transport.fwdSpeedEl.hidden, false);
    assert.equal(studio.transport.fwdSpeedEl.textContent, '2×');
    assert.equal(studio.transport.fwdButton.getAttribute('aria-pressed'), 'true');

    compVid.paused = true;
    compVid.dispatchEvent({ type: 'pause', target: compVid });
    assert.equal(studio.shuttleSpeed, 0, 'native pause resets shuttleSpeed');
    assert.equal(compVid.playbackRate, 1.25, 'native pause restores compVid.playbackRate to baseRate');
    assert.equal(compVid.defaultPlaybackRate, 1.25, 'native pause restores compVid.defaultPlaybackRate to baseRate');
    assert.equal(studio.transport.fwdSpeedEl.hidden, true);
    assert.equal(studio.transport.fwdButton.getAttribute('aria-pressed'), 'false');

    // Next L press starts at 1x (not 4x)
    studio.shuttle(1);
    assert.equal(studio.shuttleSpeed, 1, 'next L press after native pause starts at 1x');
    assert.equal(compVid.playbackRate, 1);

    // 2. Native ended during 4x shuttle resets shuttleSpeed, restores playbackRate, and clears badge
    studio.shuttle(1);
    studio.shuttle(1);
    assert.equal(studio.shuttleSpeed, 4);
    assert.equal(compVid.playbackRate, 4);
    assert.equal(studio.transport.fwdSpeedEl.textContent, '4×');

    compVid.paused = true;
    compVid.ended = true;
    compVid.dispatchEvent({ type: 'ended', target: compVid });
    assert.equal(studio.shuttleSpeed, 0, 'ended resets shuttleSpeed');
    assert.equal(compVid.playbackRate, 1.25, 'ended restores compVid.playbackRate to baseRate');
    assert.equal(compVid.defaultPlaybackRate, 1.25);
    assert.equal(studio.transport.fwdSpeedEl.hidden, true);
    assert.equal(studio.transport.fwdButton.getAttribute('aria-pressed'), 'false');

    // 3. Native play event while reverse shuttle is active stops reverse shuttle
    editor.setPlayhead(10);
    studio.shuttle(-1);
    studio.shuttle(-1);
    assert.equal(studio.shuttleSpeed, -2);
    compVid.paused = false;
    compVid.ended = false;
    compVid.dispatchEvent({ type: 'play', target: compVid });
    assert.equal(studio._reverseTimer, null, 'native play stops active reverse shuttle');
    assert.equal(studio.shuttleSpeed, 0);
    assert.equal(studio.transport.revSpeedEl.hidden, true);
    assert.equal(studio.transport.playing, true);
    assert.equal(studio.transport.playButton.getAttribute('aria-pressed'), 'true');

    // 4. closeComposer() during 2x/4x shuttle pauses compVid and clears shuttle state & badges
    studio.shuttle(1);
    studio.shuttle(1);
    assert.equal(studio.shuttleSpeed, 2);
    assert.equal(studio.transport.fwdSpeedEl.hidden, false);
    const pauseCountBeforeClose = compVid.pauseCalls;
    et.closeComposer();
    assert.equal(compVid.pauseCalls, pauseCountBeforeClose + 1, 'closeComposer pauses playing compVid');
    assert.equal(compVid.paused, true);
    assert.equal(et.isInlinePlaying(), false);
    assert.equal(studio.shuttleSpeed, 0, 'closeComposer resets shuttleSpeed');
    assert.equal(studio.transport.fwdSpeedEl.hidden, true);
    assert.equal(studio.transport.fwdButton.getAttribute('aria-pressed'), 'false');

    // 5. Replacing a playing compVid inside _renderComposer() (re-render or switch to Clip Composer) pauses it and clears shuttle
    et.openBridgeComposer('c3', brSpan.boxIndex, brEntry.card);
    const compVid2 = wireMockCompVid(et._composerEl?.querySelector?.('[data-bridge-preview-video="c3"]'));
    studio.shuttle(1);
    studio.shuttle(1);
    studio.shuttle(1);
    assert.equal(studio.shuttleSpeed, 4);
    assert.equal(studio.transport.fwdSpeedEl.textContent, '4×');

    et._renderComposer();
    assert.equal(compVid2.pauseCalls, 1, '_renderComposer pauses replaced compVid');
    assert.equal(compVid2.paused, true);
    assert.equal(studio.shuttleSpeed, 0, '_renderComposer resets shuttleSpeed when replacing playing compVid');
    assert.equal(studio.transport.fwdSpeedEl.hidden, true);
    assert.equal(studio.transport.fwdButton.getAttribute('aria-pressed'), 'false');

    // Also test switching from Bridge Composer to Clip Composer while compVid is playing at 2x
    const compVid3 = wireMockCompVid(et._composerEl?.querySelector?.('[data-bridge-preview-video="c3"]'));
    studio.shuttle(1);
    studio.shuttle(1);
    assert.equal(studio.shuttleSpeed, 2);
    et.openClipComposer(0);
    assert.equal(compVid3.pauseCalls, 1, 'switching to Clip Composer pauses playing compVid');
    assert.equal(studio.shuttleSpeed, 0);
    assert.equal(studio.transport.fwdSpeedEl.hidden, true);
    assert.equal(studio.transport.fwdButton.getAttribute('aria-pressed'), 'false');
    et.closeComposer();
  } finally {
    studio.shuttle(0);
    editor.destroy();
  }
});

test('Bridge Composer playing preview prevents dual playback on L shuttle and card play buttons with _bridgeNodes intact', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  editor.statusOf = (box) => ({ video: { file: { filename: `${box.id}.mp4`, type: 'output' } } });
  editor.bridgeStatusOf = (before) => (before === 'c3'
    ? { video: { file: { filename: 'bridge_c3.mp4', type: 'output' } } }
    : null);
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);

  const et = editor.expandedTimeline;
  const wireMockCompVid = (vid) => {
    vid.paused = true;
    vid.ended = false;
    vid.pauseCalls = 0;
    vid.play = () => { vid.paused = false; vid.ended = false; return Promise.resolve(); };
    vid.pause = () => { vid.pauseCalls += 1; vid.paused = true; };
    return vid;
  };

  try {
    studio.setPlaybackRate(1.25);
    const brSpan = et._spans?.bridgeSpans?.c3;
    const brEntry = et._bridgeNodes.get('c3');
    const clipSpan = et._spans?.boxSpans?.c1;
    const clipEntry = et._videoNodes.get('c1');
    assert.ok(brSpan && brEntry, 'bridge c3 span and node exist');
    assert.ok(clipSpan && clipEntry, 'clip c1 span and node exist');

    // Keep 'c3' in et._bridgeNodes (the normal rendered state)
    et.openBridgeComposer('c3', brSpan.boxIndex, brEntry.card);
    assert.equal(et._bridgeNodes.has('c3'), true, 'bridge c3 remains in _bridgeNodes');
    assert.equal(et._selectedBridgeBefore, 'c3');

    const compVid = wireMockCompVid(et._composerEl?.querySelector?.('[data-bridge-preview-video="c3"]'));
    assert.ok(compVid, 'composer bridge preview video exists');

    // 1. Native play on compVid followed by L presses reuses compVid and never starts _playBridge concurrently
    compVid.play();
    compVid.dispatchEvent({ type: 'play', target: compVid });
    studio.shuttle(1);
    assert.equal(et._inlineVideoEl, null, 'first L press does not create obscured bridge card _inlineVideoEl');
    assert.equal(compVid.paused, false, 'compVid remains playing');
    assert.equal(studio.shuttleSpeed, 1);
    assert.equal(compVid.playbackRate, 1);

    studio.shuttle(1);
    assert.equal(et._inlineVideoEl, null, 'second L press still does not create _inlineVideoEl');
    assert.equal(compVid.paused, false);
    assert.equal(studio.shuttleSpeed, 2);
    assert.equal(compVid.playbackRate, 2);
    assert.equal(studio.transport.fwdSpeedEl.textContent, '2×');

    // 2. Clicking a clip card play button while compVid is playing at 2x pauses compVid and clears shuttle badge
    const pausesBeforeClip = compVid.pauseCalls;
    et._playClip(clipSpan, clipEntry.card, clipEntry.thumb);
    assert.equal(compVid.pauseCalls, pausesBeforeClip + 1, '_playClip pauses playing compVid');
    assert.equal(compVid.paused, true, 'compVid is paused when clip card plays');
    assert.ok(et._inlineVideoEl, 'clip card inline video is playing');
    assert.equal(et._inlineVideoEl.playbackRate, 1.25, 'clip card plays at base playback rate');
    assert.equal(studio.shuttleSpeed, 0, 'stale 2x shuttle state cleared when switching to clip card');
    assert.equal(studio.transport.fwdSpeedEl.hidden, true);

    // 3. Starting compVid natively while clip card _inlineVideoEl is playing stops _inlineVideoEl
    compVid.play();
    compVid.dispatchEvent({ type: 'play', target: compVid });
    assert.equal(et._inlineVideoEl, null, 'native play on compVid stops active card _inlineVideoEl');
    assert.equal(compVid.paused, false);

    // 4. Clicking bridge card play button while compVid is playing pauses compVid so only bridge card plays
    const pausesBeforeBridge = compVid.pauseCalls;
    et._playBridge(brSpan, brEntry.card, brEntry.thumb);
    assert.equal(compVid.pauseCalls, pausesBeforeBridge + 1, '_playBridge pauses playing compVid');
    assert.equal(compVid.paused, true, 'compVid is paused when bridge card plays');
    assert.ok(et._inlineVideoEl, 'bridge card inline video is playing');
    assert.equal(et._playingKey, brSpan.id || 'bridge:c3');
  } finally {
    studio.shuttle(0);
    editor.destroy();
  }
});

test('Speed chip popover, clickable retime badge, and non-destructive retimed durIn trim', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  studio.host = host;
  studio.borrow();
  studio.root.hidden = false;
  studio.setTimelineExpanded(true);
  const et = editor.expandedTimeline;
  try {
    let undoSteps = 0;
    const origUndoStep = editor.host.undoStep;
    editor.host.undoStep = (...args) => {
      undoSteps += 1;
      return origUndoStep?.(...args);
    };

    // 1. Default unretimed clip shows 1× Speed chip and opens anchored Speed & reverse popover
    et.openClipComposer(1); // c2
    const c2Rendered = model.renderedFrames(editor.state, 1);
    const c2OrigFrames = editor.state.boxes[1].frames;
    const speedChip0 = et._composerEl.querySelector('[data-speed-clip="c2"]');
    assert.ok(speedChip0, 'Speed chip is rendered next to duration chip');
    assert.equal(speedChip0.textContent.trim(), '1×');
    assert.equal(speedChip0.classList.contains('is-retimed'), false);
    assert.equal(speedChip0.disabled, false);

    speedChip0.click();
    const pop = et.root.querySelector('[data-popover="speed-reverse"]');
    assert.ok(pop, 'Speed & reverse popover opens from Speed chip');
    assert.equal(pop.getAttribute('role'), 'dialog', 'Speed & reverse popover uses dialog role, not menu');
    assert.equal(pop.getAttribute('aria-modal'), 'true', 'Speed & reverse popover sets aria-modal="true"');
    assert.equal(speedChip0.getAttribute('aria-haspopup'), 'dialog', 'Speed chip declares aria-haspopup="dialog"');
    assert.equal(speedChip0.getAttribute('aria-expanded'), 'true', 'Speed chip declares aria-expanded="true" while open');

    // Stacked focus trap: popover layer is pushed above _composerFocus so composer does not steal focus
    const layersWhileOpen = getActiveModalLayers();
    assert.ok(layersWhileOpen.length >= 2, 'Speed & reverse popover pushes a stacked modal focus trap');
    assert.ok(layersWhileOpen.at(-1).getContainer() === pop, 'Speed & reverse popover focus trap is topmost');

    const customIn = pop.querySelector('[data-speed-input="c2"]');
    const revIn = pop.querySelector('[data-speed-reverse="c2"]');
    const pitchIn = pop.querySelector('[data-speed-pitch="c2"]');
    const resetBtn = pop.querySelector('[data-speed-reset="c2"]');
    const readout = pop.querySelector('[data-speed-readout="c2"]');
    const preset1x = pop.querySelector('[data-speed-preset="1"]');
    assert.equal(preset1x.getAttribute('aria-pressed'), 'true', 'Active preset uses aria-pressed="true"');
    assert.equal(preset1x.getAttribute('role'), null, 'Preset button keeps native button role');
    assert.equal(customIn.getAttribute('role'), null, 'Numeric speed input keeps native number/spinbutton role');
    assert.equal(revIn.getAttribute('role'), null, 'Reverse checkbox keeps native checkbox role');
    assert.equal(pitchIn.getAttribute('role'), null, 'Preserve pitch checkbox keeps native checkbox role');
    assert.notEqual(customIn.tabIndex, -1, 'Numeric speed input remains in Tab order');
    assert.notEqual(revIn.tabIndex, -1, 'Reverse checkbox remains in Tab order');
    assert.equal(customIn.dataset.h3cCommittedValue, '1.00', 'Initial speed input is marked committed for Ctrl+Z undo');
    assert.equal(
      historyShortcut({ ctrlKey: true, metaKey: false, altKey: false, shiftKey: false, repeat: false, isComposing: false, key: 'z', target: customIn }),
      'undo',
      'Ctrl+Z runs Studio undo when speed input value is committed',
    );
    assert.equal(pitchIn.disabled, true, 'Preserve pitch is disabled when speed is 1×');
    assert.equal(resetBtn.disabled, true, 'Reset retime is disabled when unretimed');
    assert.equal(readout.textContent, `Source ${model.seconds(c2Rendered)} s → On screen ${model.seconds(c2Rendered)} s`);

    // 2. Selecting 2× preset updates model, clip badge, Speed chip, duration readout, and undo history without changing box.frames
    const undoBefore = undoSteps;
    pop.querySelector('[data-speed-preset="2"]').click();
    assert.equal(editor.state.boxes[1].speed, 2);
    assert.equal(editor.state.boxes[1].frames, c2OrigFrames, 'Speed preset does not mutate box.frames');
    assert.ok(undoSteps > undoBefore, 'Speed preset records undoStep');
    assert.equal(pop.querySelector('[data-speed-preset="2"]').getAttribute('aria-pressed'), 'true');
    assert.equal(preset1x.getAttribute('aria-pressed'), 'false');
    assert.equal(pitchIn.disabled, false, 'Preserve pitch enables when speed != 1×');
    assert.equal(resetBtn.disabled, false, 'Reset retime enables when retimed');
    assert.equal(
      readout.textContent,
      `Source ${model.seconds(c2Rendered)} s → On screen ${model.seconds(model.retimedFrames(c2Rendered, 2))} s`,
    );

    const speedChip2x = et._composerEl.querySelector('[data-speed-clip="c2"]');
    assert.equal(speedChip2x.textContent.trim(), '2×');
    assert.equal(speedChip2x.classList.contains('is-retimed'), true);

    // Toggle Preserve pitch off & Reverse on
    pitchIn.checked = false;
    pitchIn.fire('change');
    assert.equal(editor.state.boxes[1].audio_pitch_preserve, false);

    revIn.checked = true;
    revIn.fire('change');
    assert.equal(editor.state.boxes[1].reverse, true);
    assert.equal(et._composerEl.querySelector('[data-speed-clip="c2"]').textContent.trim(), '↺ 2×');

    // Custom speed input: uncommitted edit preserves native undo; committed edit enables Studio Ctrl+Z undo
    customIn.focus();
    customIn.value = '0.5';
    assert.equal(
      historyShortcut({ ctrlKey: true, metaKey: false, altKey: false, shiftKey: false, repeat: false, isComposing: false, key: 'z', target: customIn }),
      null,
      'Uncommitted speed input edit lets native text undo handle Ctrl+Z',
    );
    customIn.fire('change');
    assert.equal(editor.state.boxes[1].speed, 0.5);
    assert.equal(customIn.value, '0.50');
    assert.equal(customIn.dataset.h3cCommittedValue, '0.50');
    assert.equal(
      historyShortcut({ ctrlKey: true, metaKey: false, altKey: false, shiftKey: false, repeat: false, isComposing: false, key: 'z', target: customIn }),
      'undo',
      'Committed speed input edit routes Ctrl+Z to Studio undo',
    );
    assert.equal(et._composerEl.querySelector('[data-speed-clip="c2"]').textContent.trim(), '↺ 0.5×');

    // External state change (Undo/Redo) refreshes open Speed & reverse popover in place
    model.setClipRetime(editor.state, 1, { speed: 1, reverse: false, audio_pitch_preserve: true });
    editor.render();
    assert.equal(customIn.value, '1.00', 'Open popover speed input syncs on Undo/Redo refresh');
    assert.equal(revIn.checked, false, 'Open popover Reverse checkbox syncs on Undo/Redo refresh');
    assert.equal(pitchIn.disabled, true, 'Open popover Preserve pitch disables on Undo/Redo back to 1×');
    assert.equal(resetBtn.disabled, true, 'Open popover Reset retime disables on Undo/Redo back to 1×');
    assert.equal(preset1x.getAttribute('aria-pressed'), 'true', 'Open popover preset highlight syncs on Undo/Redo');

    // Restore 0.5× reversed varispeed state for subsequent durIn trim assertions
    model.setClipRetime(editor.state, 1, { speed: 0.5, reverse: true, audio_pitch_preserve: false });
    editor.render();
    assert.equal(customIn.value, '0.50');
    assert.equal(revIn.checked, true);

    // Escape closes popover and restores focus to live Speed chip
    pop.dispatchEvent({ type: 'keydown', key: 'Escape', target: pop, preventDefault() {}, stopPropagation() {} });
    assert.equal(et.root.querySelector('[data-popover="speed-reverse"]'), null, 'Escape closes Speed & reverse popover');
    assert.ok(document.activeElement === et._composerEl.querySelector('[data-speed-clip="c2"]'), 'Escape restores focus to live Speed chip');
    assert.ok(getActiveModalLayers().at(-1)?.getContainer() === et._composerEl, 'Composer focus trap returns to top after popover closes');

    // 3. Editing durIn on reversed retimed clip trims trim_in backward from trim_out without deleting speed/reverse/pitch
    const durInRev = et._composerEl.querySelector('[data-dur-input="c2"]');
    assert.equal(durInRev.max, model.seconds(model.maxVisibleFramesByTrim(editor.state, 1)));
    durInRev.value = '2.0'; // 48 vis frames * 0.5 = 24 source frames -> trim_in = c2Rendered - 24
    durInRev.fire('change');
    assert.equal(editor.state.boxes[1].frames, c2OrigFrames, 'Retimed durIn leaves box.frames intact');
    assert.equal(editor.state.boxes[1].speed, 0.5, 'Retimed durIn preserves speed');
    assert.equal(editor.state.boxes[1].reverse, true, 'Retimed durIn preserves reverse');
    assert.equal(editor.state.boxes[1].audio_pitch_preserve, false, 'Retimed durIn preserves audio_pitch_preserve');
    assert.equal(editor.state.boxes[1].trim_in, c2Rendered - 24, 'Reversed retimed durIn adjusts trim_in backward from trim_out');

    // Forward retimed durIn adjusts trim_out proportionally
    model.setClipRetime(editor.state, 1, { speed: 2, reverse: false, audio_pitch_preserve: false });
    model.trimClip(editor.state, 1, { trim_in: null, trim_out: null });
    editor.commit();
    const durInFwd = et._composerEl.querySelector('[data-dur-input="c2"]');
    durInFwd.value = '1.0'; // 24 vis frames * 2 = 48 source frames -> trim_out = 48
    durInFwd.fire('change');
    assert.equal(editor.state.boxes[1].frames, c2OrigFrames);
    assert.equal(editor.state.boxes[1].speed, 2);
    assert.equal(editor.state.boxes[1].audio_pitch_preserve, false);
    assert.equal(editor.state.boxes[1].trim_out, 48, 'Forward retimed durIn adjusts trim_out proportionally');

    // 4. Clicking clip card purple retime badge selects clip, opens Floating Composer, and opens Speed & reverse popover
    et.closeComposer();
    const badgeBtn = et.root.querySelector('button[data-retime-badge="c2"]');
    assert.ok(badgeBtn, 'Editable retimed clip card renders interactive button badge');
    badgeBtn.click();
    assert.equal(editor.selected, 1);
    assert.equal(et._composerTarget?.boxId, 'c2');
    const popFromBadge = et.root.querySelector('[data-popover="speed-reverse"]');
    assert.ok(popFromBadge, 'Clicking clip card retime badge opens Speed & reverse popover');

    // Reset retime clears badge and speed fields
    popFromBadge.querySelector('[data-speed-reset="c2"]').click();
    assert.equal(model.isClipRetimed(editor.state.boxes[1]), false);
    assert.equal(et.root.querySelector('[data-retime-badge="c2"]'), null);
    et._closeSubPopover();

    // 5. Imported clip allows retiming while Rendered frames in More remains disabled
    editor.state.boxes[0].imported = true;
    editor.commit();
    et.openClipComposer(0, null, null, { openMore: true });
    const impSpeedChip = et._composerEl.querySelector('[data-speed-clip="c1"]');
    assert.equal(impSpeedChip.disabled, false, 'Imported clip allows retiming via Speed chip');
    assert.equal(et._composerEl.querySelector('[data-set-frames="c1"]').disabled, true, 'Imported clip keeps Rendered frames disabled');
    impSpeedChip.click();
    et.root.querySelector('[data-popover="speed-reverse"]').querySelector('[data-speed-preset="1.5"]').click();
    assert.equal(editor.state.boxes[0].speed, 1.5);
    et._closeSubPopover();

    // 6. Freeze clip disables Speed chip
    editor.state.boxes[0].imported = false;
    editor.state.boxes[0].freeze = { source_take: 't1', source_frame: 0, frames: 48 };
    editor.commit();
    et.openClipComposer(0);
    const freezeSpeedChip = et._composerEl.querySelector('[data-speed-clip="c1"]');
    assert.equal(freezeSpeedChip.disabled, true, 'Freeze clip disables Speed chip');
    assert.match(freezeSpeedChip.title, /freeze/i);

    // 7. Read-only timeline disables Speed chip and renders non-interactive span retime badge
    model.setClipRetime(editor.state, 1, { speed: 2 });
    editor.state.requires = ['clip-edits-1', 'future-feature-99'];
    editor.render();
    et.openClipComposer(1);
    const roSpeedChip = et._composerEl.querySelector('[data-speed-clip="c2"]');
    assert.equal(roSpeedChip.disabled, true, 'Read-only timeline disables Speed chip');
    assert.match(roSpeedChip.title, /read-only/i);
    const roBadge = et.root.querySelector('[data-retime-badge="c2"]');
    assert.ok(roBadge, 'Read-only timeline still displays retime badge');
    assert.equal(roBadge.tagName, 'SPAN', 'Read-only timeline renders non-interactive span badge');
  } finally {
    et.closeComposer();
    studio.root.hidden = true;
    editor.destroy();
  }
});

test('Expanded timeline ruler stops whole-second ticks at Math.floor(totalFrames / FPS) for non-integer durations (265 frames -> 11s)', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  editor.state.boxes = [
    { id: 'c1', frames: 90, exact: true, prompt: 'First shot.', seed: 1, cut: false },
    { id: 'c2', frames: 90, exact: true, prompt: 'Second shot.', seed: 2, cut: true },
    { id: 'c3', frames: 85, exact: true, prompt: 'Third shot.', seed: 3, cut: true },
  ];
  editor.state.bridges = [];
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);

  const et = editor.expandedTimeline;
  // Wide zoom so step === 1 (every whole second gets a major label)
  et.viewportEl.clientWidth = 1280;
  editor.zoom = 4;
  et.render();

  assert.equal(et._spans.totalFrames, 265);
  const visibleLabels = et._tickPool
    .filter((rec) => !rec.tick.hidden && !rec.lbl.hidden)
    .map((rec) => rec.lbl.textContent);
  assert.deepEqual(
    visibleLabels,
    ['0s', '1s', '2s', '3s', '4s', '5s', '6s', '7s', '8s', '9s', '10s', '11s'],
    '265 frames at 24 fps (11.04s) should render whole-second labels through 11s with no clamped 12s tick',
  );
  editor.destroy();
});

function installDocumentClickBubbling() {
  const docListeners = new Map();
  document.addEventListener = (type, fn) => {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  };
  document.removeEventListener = (type, fn) => {
    docListeners.set(type, (docListeners.get(type) ?? []).filter((item) => item !== fn));
  };
  // Simulate real browser click dispatch: capture propagation path before handlers run so
  // synchronous DOM detachment (.replaceChildren) still bubbles through original ancestors + document.
  const browserClick = (target) => {
    const path = [];
    for (let cur = target; cur; cur = cur.parentNode) path.push(cur);
    path.push(document);
    let stopped = false;
    const event = {
      type: 'click',
      target,
      bubbles: true,
      button: 0,
      defaultPrevented: false,
      preventDefault() { this.defaultPrevented = true; },
      stopPropagation() { stopped = true; },
      composedPath() { return [...path]; },
    };
    for (const node of path) {
      if (stopped) break;
      const list = node === document
        ? [...(docListeners.get('click') ?? [])]
        : [...(node.listeners?.get('click') ?? [])];
      for (const fn of list) fn(event);
    }
    return { event, stopped };
  };
  return { browserClick, docListeners };
}

test('Expanded timeline Visual Camera Picker stays open with Floating Composer across tab, movement card, variant/speed/amplitude clicks, and _renderControlBar', () => {
  setupStudioDom();
  const { browserClick } = installDocumentClickBubbling();
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  // Include an audio clip + active range so render() exercises _renderControlBar, _renderRuler, and _renderAudioTrack
  editor.state.audio_clips = [
    { slot: 'audio1', title: 'Score', start: 0, duration: 2.0, source_start: 0, source_duration: 4.0 },
  ];
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);
  editor.setRangeIn(0);
  editor.setRangeOut(48);

  const et = editor.expandedTimeline;
  try {
    // 1. Open Floating Composer on Clip 1 and launch Visual Camera Picker via Camera popover -> Visual Picker…
    et.openClipComposer(0);
    assert.ok(et._composerEl, 'Floating Composer should be open');
    const camChip = et._composerEl.querySelector('[data-cam-clip="c1"]');
    assert.ok(camChip, 'Camera chip should render inside Floating Composer');
    browserClick(camChip);

    const visualPickerBtn = findAll(et._activePopover?.el, (n) => n.tagName === 'BUTTON' && /Visual Picker/.test(n.textContent))[0];
    assert.ok(visualPickerBtn, 'Visual Picker… button should render in camera popover');
    browserClick(visualPickerBtn);

    const modal = editor.promptForm?.cameraPicker;
    assert.ok(modal?.isOpen?.(), 'CameraPickerModal should open from Expanded Timeline');
    assert.ok(et._composerEl, 'Floating Composer should remain open when opening CameraPickerModal');

    // Clicking the already-active Framing tab should NOT unnecessarily re-render and replace dialog
    const dialogBeforeSameTab = modal._dialogEl;
    const framingTab = modal._modeTabs.get('framing');
    assert.ok(framingTab, 'Framing mode tab should exist');
    browserClick(framingTab);
    assert.equal(modal._dialogEl, dialogBeforeSameTab, 'Clicking active Framing tab should not duplicate-render');

    // 2. Click "Movement & Shots" tab (detaches clicked tab via replaceChildren) -> BOTH modal & composer remain open
    const movementTab = modal._modeTabs.get('movement');
    assert.ok(movementTab, 'Movement & Shots mode tab should exist');
    const tabClick = browserClick(movementTab);
    assert.equal(tabClick.stopped, true, 'CameraPickerModal root should stop click propagation');
    assert.equal(modal.isOpen(), true, 'CameraPickerModal must stay open after clicking Movement & Shots');
    assert.equal(modal.mode, 'movement', 'CameraPickerModal should switch to movement mode');
    assert.ok(et._composerEl, 'Floating Composer must stay open after clicking Movement & Shots');
    assert.equal(movementTab.isConnected, false, 'Clicked mode tab was detached by re-render');

    // 3. Click a different movement card with multiple variants (move-pan) -> BOTH remain open
    const moveCard = findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset?.id === 'move-pan')[0];
    assert.ok(moveCard, 'Should find move-pan movement card');
    browserClick(moveCard);
    assert.equal(modal.isOpen(), true, 'CameraPickerModal must stay open after clicking movement card');
    assert.equal(modal.stagedMovementId, 'move-pan', 'Clicking move-pan should stage move-pan');
    assert.ok(et._composerEl, 'Floating Composer must stay open after clicking movement card');

    // 4. Click variant chip, speed chip, and amplitude chip (each rebuilds footer via replaceChildren) -> BOTH remain open
    const variantChips = findAll(modal.root, (n) => n.classList?.contains('h3cam-vchip') && n.dataset?.slot === '1');
    if (variantChips.length > 1) {
      const targetVar = variantChips.find((c) => c.getAttribute('aria-pressed') !== 'true') ?? variantChips[0];
      browserClick(targetVar);
      assert.equal(modal.isOpen(), true, 'CameraPickerModal must stay open after clicking variant chip');
      assert.ok(et._composerEl, 'Floating Composer must stay open after clicking variant chip');
    }

    const speedChip = findAll(modal.root, (n) => n.classList?.contains('h3cam-vchip') && n.getAttribute('aria-label') === 'Camera speed Slow')[0];
    assert.ok(speedChip, 'Camera speed Slow chip should render');
    browserClick(speedChip);
    assert.equal(modal.isOpen(), true, 'CameraPickerModal must stay open after clicking speed chip');
    assert.equal(modal.stagedSpeed, 'Slow');
    assert.ok(et._composerEl, 'Floating Composer must stay open after clicking speed chip');

    const ampChip = findAll(modal.root, (n) => n.classList?.contains('h3cam-vchip') && n.getAttribute('aria-label') === 'Camera amplitude Large')[0];
    assert.ok(ampChip, 'Camera amplitude Large chip should render');
    browserClick(ampChip);
    assert.equal(modal.isOpen(), true, 'CameraPickerModal must stay open after clicking amplitude chip');
    assert.equal(modal.stagedAmplitude, 'Large');
    assert.ok(et._composerEl, 'Floating Composer must stay open after clicking amplitude chip');

    // 5. Even if _onDocClick receives a detached target whose composedPath contains .h3cam (or while modal is open), it must NOT close Floating Composer
    const detachedBtn = document.createElement('button');
    et._onDocClick({
      target: detachedBtn,
      composedPath: () => [detachedBtn, modal.root, document.body, document],
    });
    assert.ok(et._composerEl, '_onDocClick must not dismiss Floating Composer when composedPath contains .h3cam');
    assert.equal(modal.isOpen(), true, 'CameraPickerModal must remain open after _onDocClick');

    // 6. Calling _renderControlBar() AND full et.render() while CameraPickerModal is open must NOT close CameraPickerModal
    et._renderControlBar(editor.state, 0, editor.state.boxes[0]);
    assert.equal(modal.isOpen(), true, '_renderControlBar() must NOT close open CameraPickerModal');
    assert.ok(et._composerEl, '_renderControlBar() must preserve Floating Composer');

    et.render();
    assert.equal(modal.isOpen(), true, 'Full ExpandedTimeline.render() (with range + audio track) must NOT close open CameraPickerModal');
    assert.ok(et._composerEl, 'Full ExpandedTimeline.render() must preserve Floating Composer');

    // 7. Clicking Apply commits the staged movement + speed + amplitude, closes modal, and keeps Floating Composer open
    const applyBtn = findAll(modal.root, (n) => n.tagName === 'BUTTON' && /^Apply to Shot 1/.test(n.textContent))[0];
    assert.ok(applyBtn && !applyBtn.disabled, 'Apply button should be enabled');
    browserClick(applyBtn);
    assert.equal(modal.isOpen(), false, 'Apply should close CameraPickerModal');
    assert.ok(et._composerEl, 'Floating Composer should remain open after applying camera selection');
    assert.equal(editor.state.boxes[0].prompt_spec.shots[0].camera_chain.speed, 'slow');
    assert.equal(editor.state.boxes[0].prompt_spec.shots[0].camera_chain.amplitude, 'large');
  } finally {
    editor.promptForm?.cameraPicker?.close?.();
    et.closeComposer();
    studio.root.hidden = true;
    editor.destroy();
  }
});

test('Expanded timeline opens Visual Camera Picker when editor.promptForm has not yet been constructed (raw mode / sidebar unopened)', () => {
  setupStudioDom();
  const { browserClick } = installDocumentClickBubbling();
  const studio = new Studio();
  document.body.append(studio.root);
  // All clips start as raw text prompts (no prompt_spec), so TimelineEditor stays in Raw mode with promptForm == null
  const host = makeStudioHost([
    { id: 'r1', frames: 90, prompt: 'Neon rain alley raw prompt.', seed: 11, cut: true, first: '', last: '', memory: 'off' },
    { id: 'r2', frames: 85, prompt: 'Rooftop chase raw prompt.', seed: 12, cut: false, first: '', last: '', memory: 'scene' },
  ]);
  const editor = host.editor;
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);

  const et = editor.expandedTimeline;
  try {
    assert.equal(editor.rawPrompt, true, 'Raw-only clip should start in Raw mode');
    assert.equal(editor.promptForm ?? null, null, 'editor.promptForm should not be constructed yet before opening Sections or Visual Picker');

    et.openClipComposer(0);
    assert.ok(et._composerEl, 'Floating Composer should open for raw clip');
    const camChip = et._composerEl.querySelector('[data-cam-clip="r1"]');
    assert.ok(camChip, 'Camera chip should render on raw clip composer');
    browserClick(camChip);

    const visualPickerBtn = findAll(et._activePopover?.el, (n) => n.tagName === 'BUTTON' && /Visual Picker/.test(n.textContent))[0];
    assert.ok(visualPickerBtn, 'Visual Picker… button should render for raw clip');
    browserClick(visualPickerBtn);

    assert.ok(editor.promptForm, 'ensurePromptForm() should construct editor.promptForm on demand');
    const modal = editor.promptForm.cameraPicker;
    assert.ok(modal?.isOpen?.(), 'CameraPickerModal should open for raw clip even when promptForm was previously null');
    assert.ok(et._composerEl, 'Floating Composer should remain open for raw clip');

    // Switch to Movement & Shots, select a movement, and Apply -> writes camera cues cleanly into raw prompt!
    browserClick(modal._modeTabs.get('movement'));
    assert.equal(modal.isOpen(), true, 'CameraPickerModal stays open after switching to Movement & Shots on raw clip');
    const panCard = findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset?.id === 'move-pan')[0]
      ?? findAll(modal.root, (n) => n.classList?.contains('h3cam-card') && n.dataset?.id)[0];
    assert.ok(panCard, 'Should find movement card in modal');
    browserClick(panCard);
    assert.equal(modal.isOpen(), true, 'CameraPickerModal stays open after selecting movement on raw clip');

    const applyBtn = findAll(modal.root, (n) => n.tagName === 'BUTTON' && /^Apply to Shot 1/.test(n.textContent))[0];
    assert.ok(applyBtn && !applyBtn.disabled, 'Apply button should be enabled on raw clip');
    browserClick(applyBtn);
    assert.equal(modal.isOpen(), false, 'Apply should succeed and close CameraPickerModal on raw clip');
    assert.match(editor.state.boxes[0].prompt, /Camera movement:/i, 'Raw clip prompt should receive camera movement cue');
    assert.ok(et._composerEl, 'Floating Composer should stay open after applying camera cue on raw clip');
  } finally {
    editor.promptForm?.cameraPicker?.close?.();
    et.closeComposer();
    studio.root.hidden = true;
    editor.destroy();
  }
});

test('Clip color serialization, malformed hex fallback, split inheritance, Expanded Timeline card styling, and menu pickers', () => {
  setupStudioDom();

  // 1. Model serialization, malformed hex fallback, and split inheritance
  const raw = JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [
      { id: 'c1', frames: 49, prompt: 'First', seed: 1, cut: false, color: '#4ea1f3' },
      { id: 'c2', frames: 25, prompt: 'Second', seed: 2, cut: true, color: 'not-a-color' },
    ],
  });
  const parsed = model.parseState(raw);
  assert.equal(parsed.boxes[0].color, '#4EA1F3');
  assert.equal(parsed.boxes[1].color, undefined, 'Malformed hex must fall back to no color without crashing');
  const roundTripped = JSON.parse(model.serialize(parsed));
  assert.equal(roundTripped.boxes[0].color, '#4EA1F3');
  assert.equal(Object.hasOwn(roundTripped.boxes[1], 'color'), false);

  // Split inherits clip color via cloneClipMeta
  const splitRes = model.splitClipAt(parsed, 0, 24);
  assert.ok(splitRes, 'splitClipAt should succeed');
  assert.equal(parsed.boxes[0].color, '#4EA1F3');
  assert.equal(parsed.boxes[1].color, '#4EA1F3', 'Split right clip must inherit clip color');

  // 2. Expanded Timeline card attributes, _openCtxMoreMenu swatch row, and card contextmenu
  const boxes = [
    { id: 'c1', frames: 25, prompt: 'First', seed: 1, cut: false, color: '#4EA1F3', memory: 'scene' },
    { id: 'c2', frames: 25, prompt: 'Second', seed: 2, cut: true, disabled: true, color: '#E0605A' },
  ];
  const host = makeStudioHost(boxes);
  const editor = host.editor;
  const studio = new Studio();
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);
  const et = editor.expandedTimeline;
  try {
    const cards = findAll(et.root, (n) => n.classList?.contains('h3cet-clip-card'));
    assert.equal(cards.length, 2);
    assert.equal(cards[0].dataset.clipColor, '#4EA1F3');
    assert.equal(cards[0].style['--h3c-clip-color'] || cards[0].style.getPropertyValue?.('--h3c-clip-color'), '#4EA1F3');
    assert.equal(cards[1].dataset.clipColor, '#E0605A');
    assert.equal(cards[1].classList.contains('is-disabled'), true);

    // _openCtxMoreMenu renders compact Color label swatch row and applies color
    editor.select(0);
    et._openCtxMoreMenu();
    const morePop = et._activePopover?.el;
    assert.ok(morePop, '_openCtxMoreMenu should mount popover');
    const yellowBtn = findAll(morePop, (n) => n.dataset?.clipColor === '#F0C674')[0];
    assert.ok(yellowBtn, 'Color swatch should render in _openCtxMoreMenu');
    yellowBtn.click();
    assert.equal(editor.state.boxes[0].color, '#F0C674');

    // Clip card contextmenu opens color picker and clears color
    const updatedCards = findAll(et.root, (n) => n.classList?.contains('h3cet-clip-card'));
    assert.equal(updatedCards[0].dataset.clipColor, '#F0C674');
    updatedCards[0].dispatchEvent({ type: 'contextmenu', clientX: 80, clientY: 90, preventDefault() {}, stopPropagation() {} });
    const ctxPop = et._activePopover?.el;
    assert.ok(ctxPop && ctxPop.dataset?.clipCtxMenu === '1', 'Card contextmenu should open clip color menu');
    const clearBtn = findAll(ctxPop, (n) => n.dataset?.action === 'clear-clip-color')[0];
    assert.ok(clearBtn && !clearBtn.disabled);
    clearBtn.click();
    assert.equal(editor.state.boxes[0].color, undefined);

    // Read-only disables all swatches in contextmenu
    editor.state.requires = ['future-feature-1'];
    editor.render();
    const roCards = findAll(et.root, (n) => n.classList?.contains('h3cet-clip-card'));
    roCards[1].dispatchEvent({ type: 'contextmenu', clientX: 80, clientY: 90, preventDefault() {}, stopPropagation() {} });
    const roPop = et._activePopover?.el;
    assert.ok(roPop);
    const roSwatches = findAll(roPop, (n) => n.dataset?.clipColor);
    assert.equal(roSwatches.every((s) => s.disabled === true), true);
  } finally {
    et._closeSubPopover?.({ restoreFocus: false });
    studio.root.hidden = true;
    editor.destroy();
  }
});

test('Composer splits parameter chips from action bar, standardizes 28px chips, 24px targets, and separates empty lane hints', () => {
  setupStudioDom();
  const studio = new Studio();
  document.body.append(studio.root);
  const host = makeRichStudioHost();
  const editor = host.editor;
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);
  const et = editor.expandedTimeline;

  try {
    const css = document.getElementById('h3cet-style')?.textContent ?? '';
    assert.match(css, /\.h3cet-comp-controls\s*\{[^}]*flex-direction:\s*column/i, 'Composer controls stack chips row above action bar');
    assert.match(css, /\.h3cet-comp-actions\s*\{[^}]*justify-content:\s*space-between[^}]*border-top:/i, 'Action bar sits below hairline divider');
    assert.match(css, /\.h3cet-root\s+\.h3cet-chip-speed\s*\{[^}]*min-height:\s*max\(28px/i, 'Default speed chip matches 28px chip height');
    assert.match(css, /\.h3cet-root\s+\.h3cet-chip-speed\.is-retimed\s*\{[^}]*min-height:\s*max\(28px/i, 'Retimed speed chip matches 28px chip height');
    assert.match(css, /\.h3cet-root\s+\.h3cet-link\s*\{[^}]*display:\s*inline-flex[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)/i, '.h3cet-link meets 24px min-height');
    assert.match(css, /\.h3cet-root\s+\.h3cet-shot-tag\s*\{[^}]*display:\s*inline-flex[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)/i, '.h3cet-shot-tag meets 24px min-height');
    assert.match(css, /\.h3cet-root\s+\.h3cet-chip-length\s+input\s*\{[^}]*min-width:\s*24px/i, 'Length input meets 24px min-width');
    assert.match(css, /\.h3cet-empty-lane-sticky\s*\{[^}]*gap:\s*10px/i, 'Empty lane sticky container uses explicit flex gap');
    assert.match(css, /\.h3cet-root\s+\.h3cet-empty-lane-btn\s*\{[^}]*flex-shrink:\s*0/i, 'Empty lane button sets flex-shrink: 0');
    assert.match(css, /\.h3cet-empty-lane-hint\s*\{[^}]*overflow:\s*hidden[^}]*text-overflow:\s*ellipsis/i, 'Empty lane hint protects against overflow');

    et.openClipComposer(1);
    assert.ok(et._composerEl, 'Floating Composer opens for Clip 2');
    const controls = findAll(et._composerEl, (n) => n.classList?.contains('h3cet-comp-controls'))[0];
    const chipsRow = findAll(controls, (n) => n.classList?.contains('h3cet-chips-row'))[0];
    const actionsBar = findAll(controls, (n) => n.classList?.contains('h3cet-comp-actions'))[0];
    assert.ok(controls && chipsRow && actionsBar, 'Composer renders stacked chips row and action bar');
    assert.ok(findAll(chipsRow, (n) => n.dataset?.durInput === 'c2').length === 1, 'Length input is in chips row');
    assert.ok(findAll(chipsRow, (n) => n.dataset?.speedClip === 'c2').length === 1, 'Speed chip is in chips row');
    assert.ok(findAll(chipsRow, (n) => n.dataset?.camClip === 'c2').length === 1, 'Camera chip is in chips row');
    assert.ok(findAll(chipsRow, (n) => n.dataset?.memClip === 'c2').length === 1, 'Memory chip is in chips row');
    assert.ok(findAll(chipsRow, (n) => n.dataset?.batchClip === 'c2').length === 1, 'Take count chip is in chips row');
    assert.equal(findAll(chipsRow, (n) => n.dataset?.action === 'toggle-more').length, 0, 'More button moved out of chips row');
    assert.equal(findAll(chipsRow, (n) => n.dataset?.goClip === 'c2').length, 0, 'Generate/Try again button moved out of chips row');
    assert.equal(findAll(actionsBar, (n) => n.dataset?.action === 'toggle-more').length, 1, 'More button sits in action bar');
    assert.equal(findAll(actionsBar, (n) => n.dataset?.goClip === 'c2').length, 1, 'Generate/Try again button sits in action bar');
  } finally {
    et.closeComposer();
    studio.root.hidden = true;
    editor.destroy();
  }
});

test('Floating Composer More drawer mounts Color label swatches, syncs aria-pressed & header dot, and respects read-only/draft/track locks', () => {
  setupStudioDom();
  const boxes = [
    { id: 'c1', frames: 25, prompt: 'First', seed: 1, cut: true, color: '#4EA1F3' },
    { id: 'c2', frames: 25, prompt: 'Second', seed: 2, cut: false },
  ];
  const host = makeStudioHost(boxes);
  const editor = host.editor;
  const studio = new Studio();
  studio.host = host;
  studio.borrow();
  studio.setTimelineExpanded(true);
  const et = editor.expandedTimeline;

  try {
    // Open Floating Composer on Clip 1 (Blue) and expand More drawer
    et.openClipComposer(0);
    const headerDot = findAll(et._composerEl, (n) => n.classList?.contains('h3cet-comp-color-dot'))[0];
    assert.ok(headerDot, 'Floating Composer header shows clip color dot when labeled');
    assert.equal(headerDot.dataset.clipColor, '#4EA1F3');

    const moreBtn = findAll(et._composerEl, (n) => n.dataset?.action === 'toggle-more')[0];
    assert.ok(moreBtn, 'More toggle button exists in Floating Composer');
    moreBtn.click();

    const moreDrawer = findAll(et._composerEl, (n) => n.dataset?.moreDrawer === 'c1')[0];
    assert.ok(moreDrawer, 'More drawer expands in Floating Composer');
    const colorBlock = findAll(moreDrawer, (n) => n.dataset?.colorMenuBlock === '1')[0];
    assert.ok(colorBlock, 'More drawer mounts _buildColorSwatchBlock');
    const swatches = findAll(colorBlock, (n) => n.classList?.contains('h3cet-color-swatch'));
    assert.equal(swatches.length, 8, 'More drawer renders all 8 preset color swatches');
    const blueSwatch = swatches.find((s) => s.dataset.clipColor === '#4EA1F3');
    const greenSwatch = swatches.find((s) => s.dataset.clipColor === '#52C48A');
    assert.equal(blueSwatch.getAttribute('aria-pressed'), 'true', 'Active color swatch has aria-pressed=true');
    assert.equal(greenSwatch.getAttribute('aria-pressed'), 'false');

    // Clicking Green updates clip color via editor.setClipsColor without redundant _renderComposer rebuilds and preserves focus
    const renderSeqBeforeGreen = et._composerRenderSeq ?? 0;
    greenSwatch.click();
    assert.equal(editor.state.boxes[0].color, '#52C48A');
    assert.equal((et._composerRenderSeq ?? 0) - renderSeqBeforeGreen, 1, 'Selecting a swatch rebuilds composer at most once');
    const updatedGreen = findAll(et._composerEl, (n) => n.classList?.contains('h3cet-color-swatch') && n.dataset?.clipColor === '#52C48A')[0];
    assert.equal(updatedGreen.getAttribute('aria-pressed'), 'true', 'Green swatch syncs aria-pressed=true after click');
    assert.equal(document.activeElement, updatedGreen, 'Keyboard focus is preserved on the applied color swatch');
    const updatedDot = findAll(et._composerEl, (n) => n.classList?.contains('h3cet-comp-color-dot'))[0];
    assert.equal(updatedDot?.dataset.clipColor, '#52C48A', 'Header dot updates to Green');
    const card0 = findAll(et.root, (n) => n.classList?.contains('h3cet-clip-card'))[0];
    assert.equal(card0.dataset.clipColor, '#52C48A', 'Expanded Timeline card stripe syncs to Green');

    // Clicking Clear removes clip color, disables Clear button, and moves focus to an enabled swatch
    const clearBtn = findAll(et._composerEl, (n) => n.dataset?.action === 'clear-clip-color')[0];
    assert.ok(clearBtn && !clearBtn.disabled);
    const renderSeqBeforeClear = et._composerRenderSeq ?? 0;
    clearBtn.click();
    assert.equal(editor.state.boxes[0].color, undefined);
    assert.equal((et._composerRenderSeq ?? 0) - renderSeqBeforeClear, 1, 'Clearing color rebuilds composer at most once');
    const clearAfter = findAll(et._composerEl, (n) => n.dataset?.action === 'clear-clip-color')[0];
    assert.equal(clearAfter.disabled, true, 'Clear button disables when clip has no color');
    assert.equal(findAll(et._composerEl, (n) => n.classList?.contains('h3cet-comp-color-dot')).length, 0);
    const firstSwatchAfterClear = findAll(et._composerEl, (n) => n.classList?.contains('h3cet-color-swatch'))[0];
    assert.equal(document.activeElement, firstSwatchAfterClear, 'Focus moves to first enabled swatch after Clear disables itself');

    // promptDraftsReady() === false disables all color swatches in More drawer
    editor.setClipsColor([0], '#4EA1F3');
    editor.promptDraftsReady = () => false;
    et._renderComposer();
    const draftSwatches = findAll(et._composerEl, (n) => n.classList?.contains('h3cet-color-swatch'));
    assert.ok(draftSwatches.every((s) => s.disabled), 'promptDraftsReady=false disables all More drawer color swatches');
    assert.equal(findAll(et._composerEl, (n) => n.dataset?.action === 'clear-clip-color')[0].disabled, true);

    // Locked track (isBoxOnLockedTrack) disables all color swatches & Clear in More drawer
    editor.promptDraftsReady = () => true;
    editor.state.tracks = [{ id: 'v1', type: 'video', name: 'Video 1', locked: true }];
    editor.state.boxes[0].track = 'v1';
    et._renderComposer();
    const trackLockedSwatches = findAll(et._composerEl, (n) => n.classList?.contains('h3cet-color-swatch'));
    assert.ok(trackLockedSwatches.every((s) => s.disabled), 'Locked track disables all More drawer color swatches');
    assert.equal(findAll(et._composerEl, (n) => n.dataset?.action === 'clear-clip-color')[0].disabled, true);
    assert.match(trackLockedSwatches[0].title ?? '', /Video 1 is locked/i);
    trackLockedSwatches.find((s) => s.dataset.clipColor === '#E0605A').click();
    assert.equal(editor.state.boxes[0].color, '#4EA1F3', 'Locked track prevents changing clip color');

    // Read-only disables all color swatches and Clear in More drawer
    editor.state.tracks[0].locked = false;
    editor.state.requires = ['future-unsupported-feature-1'];
    editor.render();
    et._renderComposer();
    const roSwatches = findAll(et._composerEl, (n) => n.classList?.contains('h3cet-color-swatch'));
    assert.ok(roSwatches.every((s) => s.disabled), 'Read-only disables all More drawer color swatches');
    assert.equal(findAll(et._composerEl, (n) => n.dataset?.action === 'clear-clip-color')[0].disabled, true);
  } finally {
    et.closeComposer();
    studio.root.hidden = true;
    editor.destroy();
  }
});




