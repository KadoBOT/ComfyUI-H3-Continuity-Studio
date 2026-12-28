import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom, findAll } from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import { CutTransitionPanel } from '../../web/h3c_bridges.mjs';
import { historyShortcut } from '../../web/h3c_history.mjs';
import { TimelineEditor } from '../../web/h3c_timeline_editor.mjs';
import { ExpandedTimeline } from '../../web/h3c_expanded_timeline.mjs';

function setupDom() {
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
  proto.matches = function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return String(selector).split(',').some((raw) => {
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
  proto.closest = function closest(selector) {
    for (let cur = this; cur; cur = cur.parentNode) {
      if (cur.matches?.(selector)) return cur;
    }
    return null;
  };
  proto.querySelectorAll = function querySelectorAll(selector) {
    const parts = String(selector).split(',').map((p) => p.trim()).filter(Boolean);
    return findAll(this, (node) => node !== this && parts.some((p) => node.matches?.(p)));
  };
  proto.querySelector = function querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; };
  proto.scrollIntoView ??= () => {};
  proto.pause ??= () => {};
  proto.play ??= () => Promise.resolve();
  proto.load ??= () => {};
  const origDispatch = proto.dispatchEvent;
  proto.dispatchEvent = function dispatchEvent(event) {
    if (event && event.target === undefined) event.target = this;
    return origDispatch.call(this, event);
  };
  const patchStyle = (node) => {
    node.style.setProperty ??= function setProperty(k, v) { this[k] = v; };
    node.style.removeProperty ??= function removeProperty(k) { delete this[k]; };
    return node;
  };
  patchStyle(body);
  patchStyle(docEl);
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => patchStyle(origCreate(tag));
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  document.querySelector ??= () => null;
  globalThis.window = globalThis;
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.innerWidth = 1440;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.localStorage = { getItem: () => null, setItem() {} };
  globalThis.getComputedStyle = () => ({ touchAction: '', getPropertyValue: () => '' });
  globalThis.CustomEvent = class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.cancelable = Boolean(init.cancelable);
      this.detail = init.detail;
      this.defaultPrevented = false;
    }
    preventDefault() { this.defaultPrevented = true; }
    stopPropagation() {}
  };
}

function makeHost(initialState) {
  let raw = model.serialize(initialState);
  return {
    read: () => raw,
    write: (next) => { raw = next; },
    context: () => 0,
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: () => '/view',
    changed: () => {},
    loras: () => [],
    images: () => [],
    audios: () => [],
    videos: () => [],
    projectAttached: false,
    undoStep: () => {},
    status: async () => ({ ok: true, boxes: [], bridges: [] }),
  };
}

function makeState() {
  return model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Night city sequence.',
    boxes: [
      { id: 'a', frames: 90, prompt: 'Neon alley.', seed: 1, cut: true, first: '', last: '' },
      { id: 'b', frames: 90, prompt: 'Rainy street.', seed: 2, cut: true, first: '', last: '' },
      { id: 'c', frames: 90, prompt: 'Rooftop.', seed: 3, cut: false, first: '', last: '' },
    ],
  }));
}

test('Sequential timeline renders .h3ct-cut-badge at exact cut frame without TypeError and supports Track Mode', () => {
  setupDom();
  const state = makeState();
  const host = makeHost(state);
  const editor = new TimelineEditor(host);
  document.body.append(editor.root);

  assert.equal(tracks.enabled(editor.state), false);
  model.setCutTransition(editor.state, 1, { type: 'cross_dissolve', frames: 12, audio_offset: -6 });
  assert.doesNotThrow(() => editor.commit());

  const badges = editor.trackEl.querySelectorAll('.h3ct-cut-badge');
  assert.equal(badges.length, 1);
  assert.equal(badges[0].textContent, 'Dissolve 12f · J -6f');
  assert.equal(badges[0].dataset.cutTransitionBox, 'b');
  assert.equal(badges[0].dataset.bypass, '0');
  // Sequential track uses minimum span of 480f (20s); cut before clip 2 is at frame 90 => 90/480 = 18.750%
  assert.equal(badges[0].style.left, '18.750%');

  // Track Mode also computes cutFrame via ti.startById
  tracks.enableTracks(editor.state);
  assert.doesNotThrow(() => editor.renderTrack());
  const overlayNodes = editor.buildBridgeOverlayNodes(270);
  const trackBadge = overlayNodes.find((n) => n.classList?.contains('h3ct-cut-badge'));
  assert.ok(trackBadge);
  assert.match(trackBadge.style.left, /^33\.33\d*%$/);
});

test('Clicking .h3ct-cut-badge from Prompt tab switches to Settings tab, dispatches h3c-show-page, selects/inspects clip, opens cutTransitionDetails, and scrolls it into view', () => {
  setupDom();
  const origRaf = globalThis.requestAnimationFrame;
  globalThis.requestAnimationFrame = (fn) => { fn(); return 1; };
  try {
    const state = makeState();
    model.setCutTransition(state, 1, { type: 'dip_to_black', frames: 18 });
    const host = makeHost(state);
    const editor = new TimelineEditor(host);
    document.body.append(editor.root);
    editor.render();

    editor.select(0);
    editor.setTab('prompt');
    editor.cutTransitionDetails.open = false;

    const showPageEvents = [];
    editor.root.addEventListener('h3c-show-page', (e) => showPageEvents.push(e.detail));

    const inspected = [];
    const origInspect = editor.inspect.bind(editor);
    editor.inspect = (target) => { inspected.push(target); return origInspect(target); };

    let scrolledOpts = null;
    editor.cutTransitionDetails.root.scrollIntoView = (opts) => { scrolledOpts = opts; };

    const badge = editor.trackEl.querySelector('.h3ct-cut-badge');
    assert.ok(badge, 'expected .h3ct-cut-badge on sequential track');
    badge.click();

    assert.equal(editor.activeTab, 'box');
    assert.equal(editor.tabPanels.box.hidden, false);
    assert.equal(editor.selected, 1);
    assert.equal(editor.cutTransitionDetails.open, true);
    assert.equal(showPageEvents.length, 1);
    assert.deepEqual(showPageEvents[0], { page: 'box' });
    assert.ok(inspected.some((item) => item?.kind === 'clip' && item?.box === 'b'));
    assert.deepEqual(scrolledOpts, { block: 'start', behavior: 'smooth' });
  } finally {
    globalThis.requestAnimationFrame = origRaf;
  }
});

test('CutTransitionPanel marks framesInput, audioOffsetInput, and audioCrossfadeInput with markCommittedNumberInput for Studio undo', () => {
  setupDom();
  const state = makeState();
  model.setCutTransition(state, 1, { type: 'cross_dissolve', frames: 12, audio_offset: -6, audio_crossfade: 4 });
  let commitCount = 0;
  const fakeEditor = {
    state,
    selected: 1,
    readOnly: [],
    box: () => state.boxes[1],
    commit: () => { commitCount += 1; },
  };
  const panel = new CutTransitionPanel(fakeEditor);
  panel.render();

  const undoEvent = (target) => ({ ctrlKey: true, metaKey: false, altKey: false, shiftKey: false, repeat: false, isComposing: false, key: 'z', target });

  for (const [input, initial, uncommitted, committed, field] of [
    [panel.framesInput, '12', '2', '24', 'frames'],
    [panel.audioOffsetInput, '-6', '-1', '-12', 'audio_offset'],
    [panel.audioCrossfadeInput, '4', '1', '8', 'audio_crossfade'],
  ]) {
    assert.equal(input.dataset.h3cUndoWhenCommitted, '1');
    assert.equal(input.dataset.h3cCommittedValue, initial);
    assert.equal(historyShortcut(undoEvent(input)), 'undo', `${field} runs Studio undo when committed`);

    // Uncommitted typing preserves native text undo
    input.value = uncommitted;
    assert.equal(historyShortcut(undoEvent(input)), null, `${field} preserves native text undo while uncommitted`);

    // Committing updates state and re-enables Studio undo
    input.value = committed;
    input.dispatchEvent({ type: 'change', target: input, bubbles: true });
    assert.equal(input.dataset.h3cCommittedValue, committed);
    assert.equal(historyShortcut(undoEvent(input)), 'undo', `${field} runs Studio undo right after commit`);
  }
  assert.equal(commitCount, 3);
  const tr = model.cutTransitionOf(state, 1);
  assert.equal(tr.frames, 24);
  assert.equal(tr.audio_offset, -12);
  assert.equal(tr.audio_crossfade, 8);
});

test('Expanded Timeline displays cut transition badges in sequential and Track Mode and edits them via join popover', () => {
  setupDom();
  const state = makeState();
  model.setCutTransition(state, 1, { type: 'cross_dissolve', frames: 12, audio_offset: -6 });
  const host = makeHost(state);
  const editor = new TimelineEditor(host);
  document.body.append(editor.root);

  const expanded = new ExpandedTimeline(editor);
  document.body.append(expanded.root);
  expanded.setActive(true);
  expanded.render();

  // Sequential mode: badge rendered inside .h3cet-seam-col
  const seamCol = expanded.videoGrid.querySelector('.h3cet-seam-col');
  assert.ok(seamCol, 'expected .h3cet-seam-col in sequential Expanded Timeline');
  const badge = seamCol.querySelector('.h3cet-cut-badge');
  assert.ok(badge, 'expected .h3cet-cut-badge inside .h3cet-seam-col');
  assert.equal(badge.textContent, 'Dissolve 12f · J -6f');
  assert.equal(badge.classList.contains('bypassed'), false);
  assert.equal(badge.classList.contains('problem'), false);

  // Open join popover by clicking the cut badge
  badge.click();
  const pop = expanded.root.querySelector('.h3cet-popover[data-popover="join"]');
  assert.ok(pop, 'expected join popover to open');
  const cutSection = pop.querySelector('[data-section="cut-transition"]');
  assert.ok(cutSection, 'expected cut transition section in join popover');

  // Edit type -> wipe, direction -> right, frames -> 24, audio_offset -> 10
  const typeSel = cutSection.querySelector('[data-cut-field="type"]');
  const dirSel = cutSection.querySelector('[data-cut-field="direction"]');
  const framesIn = cutSection.querySelector('[data-cut-field="frames"]');
  const audioOffIn = cutSection.querySelector('[data-cut-field="audio_offset"]');

  typeSel.value = 'wipe';
  typeSel.dispatchEvent({ type: 'change', target: typeSel, bubbles: true });
  assert.equal(dirSel.parentNode.hidden, false);

  dirSel.value = 'right';
  dirSel.dispatchEvent({ type: 'change', target: dirSel, bubbles: true });
  framesIn.value = '24';
  framesIn.dispatchEvent({ type: 'change', target: framesIn, bubbles: true });
  audioOffIn.value = '10';
  audioOffIn.dispatchEvent({ type: 'change', target: audioOffIn, bubbles: true });

  const updated = model.cutTransitionOf(editor.state, 1);
  assert.equal(updated.type, 'wipe');
  assert.equal(updated.direction, 'right');
  assert.equal(updated.frames, 24);
  assert.equal(updated.audio_offset, 10);

  // Bypass toggle reflects on seam badge
  const bypassBtn = cutSection.querySelector('[data-action="bypass-cut-transition"]');
  bypassBtn.click();
  assert.equal(model.cutTransitionOf(editor.state, 1).bypass, true);
  expanded.render();
  const bypassedBadge = expanded.videoGrid.querySelector('.h3cet-cut-badge');
  assert.ok(bypassedBadge.classList.contains('bypassed'));
  assert.equal(bypassedBadge.dataset.bypass, '1');
  assert.match(bypassedBadge.textContent, /\(bypassed\)/);

  // Active AI bridge conflict reflects on badge and popover problem banner
  bypassBtn.click(); // un-bypass
  model.insertBridge(editor.state, 1, 'edit');
  expanded.render();
  const conflictBadge = expanded.videoGrid.querySelector('.h3cet-cut-badge');
  assert.ok(conflictBadge.classList.contains('problem'));

  // Re-open popover to verify conflict message & Bypass AI bridge button
  expanded._closeSubPopover();
  conflictBadge.click();
  const pop2 = expanded.root.querySelector('.h3cet-popover[data-popover="join"]');
  const problemEl = pop2.querySelector('[data-cut-problem="1"]');
  assert.equal(problemEl.hidden, false);
  assert.match(problemEl.textContent, /active AI bridge/i);
  const bypassBridgeBtn = pop2.querySelector('[data-action="bypass-ai-bridge"]');
  assert.equal(bypassBridgeBtn.hidden, false);
  bypassBridgeBtn.click();
  assert.equal(model.bridgeOf(editor.state, 1).bypass, true);
  assert.equal(problemEl.hidden, true);

  // Track Mode displays cut transition badge on the clip seam
  tracks.enableTracks(editor.state);
  expanded.render();
  const trackBadge = expanded.videoGrid.querySelector('.h3cet-cut-badge');
  assert.ok(trackBadge, 'expected .h3cet-cut-badge in Track Mode');
  assert.equal(trackBadge.dataset.cutTransitionFor, 'b');

  // Read-only state disables editing controls while keeping Classic Settings available
  expanded._closeSubPopover();
  let roReasons = ['Rendering'];
  Object.defineProperty(editor, 'readOnly', { configurable: true, get: () => roReasons });
  const pill = expanded.videoGrid.querySelector('.h3cet-join-pill[data-join-for="b"]');
  pill.click();
  const popRo = expanded.root.querySelector('.h3cet-popover[data-popover="join"]');
  assert.equal(popRo.querySelector('[data-cut-field="type"]').disabled, true);
  assert.equal(popRo.querySelector('[data-cut-field="frames"]').disabled, true);
  assert.equal(popRo.querySelector('[data-cut-field="audio_offset"]').disabled, true);
  assert.equal(popRo.querySelector('[data-action="bypass-cut-transition"]').disabled, true);
  assert.equal(popRo.querySelector('[data-action="clear-cut-transition"]').disabled, true);
  const classicBtn = popRo.querySelector('[data-action="open-cut-transition-classic"]');
  assert.equal(classicBtn.disabled, false);

  // Clicking Classic Settings minimizes Expanded Timeline and calls editor.openCutTransitionFor(1)
  const minimizeEvents = [];
  expanded.root.addEventListener('h3c-minimize-expanded', (e) => minimizeEvents.push(e.detail));
  let openedIdx = null;
  editor.openCutTransitionFor = (idx) => { openedIdx = idx; };
  classicBtn.click();
  assert.deepEqual(minimizeEvents, [{ tab: 'box', page: 'box' }]);
  assert.equal(openedIdx, 1);

  // Clear button removes cut transition when not readOnly
  roReasons = [];
  pill.click();
  const popClear = expanded.root.querySelector('.h3cet-popover[data-popover="join"]');
  popClear.querySelector('[data-action="clear-cut-transition"]').click();
  assert.equal(model.cutTransitionOf(editor.state, 1), null);
  expanded.render();
  assert.equal(expanded.videoGrid.querySelector('.h3cet-cut-badge'), null);
});
