import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { findAll, installDom } from './fake_dom.mjs';

const repoRoot = fileURLToPath(new URL('../..', import.meta.url));

function createCaptureEventTarget() {
  const captureMap = new Map();
  const bubbleMap = new Map();
  return {
    addEventListener(type, fn, opts) {
      const capture = typeof opts === 'boolean' ? opts : Boolean(opts?.capture);
      const map = capture ? captureMap : bubbleMap;
      if (!map.has(type)) map.set(type, []);
      const list = map.get(type);
      if (!list.includes(fn)) list.push(fn);
    },
    removeEventListener(type, fn, opts) {
      const capture = typeof opts === 'boolean' ? opts : Boolean(opts?.capture);
      const map = capture ? captureMap : bubbleMap;
      if (!map.has(type)) return;
      map.set(type, map.get(type).filter((item) => item !== fn));
    },
    dispatchCapture(event) {
      for (const fn of [...(captureMap.get(event.type) ?? [])]) {
        if (event._immediateStopped) break;
        fn(event);
      }
    },
    dispatchBubble(event) {
      for (const fn of [...(bubbleMap.get(event.type) ?? [])]) {
        if (event._immediateStopped) break;
        fn(event);
      }
    },
  };
}

function setupStudioDom() {
  installDom();
  const body = document.createElement('body');
  const docEl = document.createElement('html');
  docEl.append(document.head, body);
  document.body = body;
  document.documentElement = docEl;

  const proto = Object.getPrototypeOf(document.createElement('div'));
  Object.defineProperty(proto, 'isConnected', {
    configurable: true,
    get() {
      let cur = this;
      while (cur) {
        if (cur === document.body || cur === document.head || cur === document.documentElement) return true;
        cur = cur.parentNode;
      }
      return false;
    },
  });
  proto.getBoundingClientRect = function getBoundingClientRect() {
    return this._rect ?? { left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100 };
  };
  proto.getClientRects = function getClientRects() {
    return [this.getBoundingClientRect()];
  };
  proto.setCustomValidity = () => {};
  proto.checkValidity = () => true;
  if (!('validity' in proto)) {
    Object.defineProperty(proto, 'validity', { configurable: true, get: () => ({ valid: true }) });
  }
  proto.focus = function focus() { document.activeElement = this; };
  proto.blur = function blur() { if (document.activeElement === this) document.activeElement = document.body; };
  proto.scrollIntoView = () => {};
  proto.setPointerCapture = () => {};
  if (!('nextSibling' in proto)) {
    Object.defineProperty(proto, 'nextSibling', {
      configurable: true,
      get() {
        if (!this.parentNode) return null;
        const list = this.parentNode.childNodes;
        const idx = list.indexOf(this);
        return idx >= 0 ? (list[idx + 1] ?? null) : null;
      },
    });
  }
  proto.insertBefore = function insertBefore(node, ref) {
    node.parentNode?.removeChild(node);
    const idx = ref ? this.childNodes.indexOf(ref) : -1;
    if (idx < 0) this.childNodes.push(node);
    else this.childNodes.splice(idx, 0, node);
    node.parentNode = this;
    return node;
  };
  proto.dispatchEvent = function dispatchEvent(event) {
    if (event && event.target === undefined) event.target = this;
    for (let node = this; node && !event?._stopped; node = event?.bubbles ? node.parentNode : null) {
      if (event) event.currentTarget = node;
      for (const listener of [...(node.listeners.get(event.type) ?? [])]) {
        if (event?._immediateStopped) break;
        listener(event);
      }
    }
    return !event?.defaultPrevented;
  };
  proto.pause = function pause() { this.paused = true; };
  proto.load = () => {};
  proto.play = function play() { this.paused = false; return Promise.resolve(); };
  proto.showModal = function showModal() {
    this.open = true;
    this.setAttribute('open', '');
  };
  proto.close = function closeDialog() {
    this.open = false;
    this.removeAttribute('open');
  };

  proto.matches = function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return String(selector || '').split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
      if (s === 'video:not(.h3cx-live)') return tag === 'video' && !this.classList?.contains('h3cx-live');
      if (s === tag) return true;
      if (s.startsWith('.') && this.classList?.contains(s.slice(1))) return true;
      if (s === '[contenteditable]:not([contenteditable="false"])') {
        const ce = this.getAttribute?.('contenteditable');
        return this.isContentEditable === true || (ce != null && String(ce).toLowerCase() !== 'false');
      }
      const dialogOpen = /^dialog(?:\.([a-z0-9_-]+))?\[open\]$/i.exec(s);
      if (dialogOpen) {
        if (tag !== 'dialog') return false;
        if (dialogOpen[1] && !this.classList?.contains(dialogOpen[1])) return false;
        return Boolean(this.open || this.getAttribute?.('open') !== null);
      }
      return false;
    });
  };
  proto.closest = function closest(selector) {
    for (let cur = this; cur; cur = cur.parentNode) {
      if (cur.matches?.(selector)) return cur;
    }
    return null;
  };
  proto.querySelectorAll = function querySelectorAll(selector) {
    return findAll(this, (node) => node !== this && node.matches?.(selector));
  };
  proto.querySelector = function querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  };

  const patchStyle = (node) => {
    node.style.setProperty = function setProperty(k, v) { this[k] = v; };
    node.style.removeProperty = function removeProperty(k) { delete this[k]; };
    return node;
  };
  patchStyle(body);
  patchStyle(docEl);
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => {
    const node = patchStyle(origCreate(tag));
    if (String(tag).toLowerCase() === 'video' || String(tag).toLowerCase() === 'audio') {
      node.paused = true;
      node.currentTime = 0;
      node.playbackRate = 1;
      node.readyState = 4;
    }
    return node;
  };

  const winBus = createCaptureEventTarget();
  const docBus = createCaptureEventTarget();
  document.addEventListener = docBus.addEventListener;
  document.removeEventListener = docBus.removeEventListener;
  document.querySelectorAll = (sel) => docEl.querySelectorAll(sel);
  document.querySelector = (sel) => docEl.querySelector(sel);

  // Full capture -> target -> bubble event dispatcher across window -> document -> DOM ancestors.
  document.dispatchEvent = (event) => {
    event.target ??= document.activeElement ?? document.body;
    const chain = [];
    for (let cur = event.target; cur; cur = cur.parentNode) chain.push(cur);
    winBus.dispatchCapture(event);
    if (!event._stopped) docBus.dispatchCapture(event);
    for (let i = chain.length - 1; i >= 0 && !event._stopped; i -= 1) {
      for (const fn of [...(chain[i].listeners?.get(event.type) ?? [])]) {
        if (chain[i] === event.target) break;
        void fn;
      }
    }
    if (!event._stopped && event.target?.listeners) {
      for (const fn of [...(event.target.listeners.get(event.type) ?? [])]) {
        if (event._immediateStopped) break;
        fn(event);
      }
    }
    if (event.bubbles) {
      for (let i = 1; i < chain.length && !event._stopped; i += 1) {
        for (const fn of [...(chain[i].listeners?.get(event.type) ?? [])]) {
          if (event._immediateStopped) break;
          fn(event);
        }
      }
      if (!event._stopped) docBus.dispatchBubble(event);
      if (!event._stopped) winBus.dispatchBubble(event);
    }
    return !event.defaultPrevented;
  };

  globalThis.window = globalThis;
  globalThis.addEventListener = winBus.addEventListener;
  globalThis.removeEventListener = winBus.removeEventListener;
  globalThis.innerWidth = 1440;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.localStorage = { getItem: () => null, setItem() {} };
  globalThis.requestAnimationFrame = () => 1;
  globalThis.cancelAnimationFrame = () => {};
  globalThis.CustomEvent = class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.detail = init.detail;
      this.defaultPrevented = false;
    }
    preventDefault() { this.defaultPrevented = true; }
    stopPropagation() { this._stopped = true; }
    stopImmediatePropagation() { this._immediateStopped = true; this._stopped = true; }
  };
  globalThis.getComputedStyle = () => ({ getPropertyValue: () => '', paddingLeft: '0px', paddingRight: '0px', touchAction: '' });
}

function makeKeyEvent(key, target, opts = {}) {
  return {
    type: 'keydown',
    bubbles: true,
    key,
    code: opts.code ?? '',
    target,
    ctrlKey: Boolean(opts.ctrlKey),
    metaKey: Boolean(opts.metaKey),
    altKey: Boolean(opts.altKey),
    shiftKey: Boolean(opts.shiftKey),
    repeat: Boolean(opts.repeat),
    isComposing: Boolean(opts.isComposing),
    defaultPrevented: false,
    _stopped: false,
    _immediateStopped: false,
    preventDefault() { this.defaultPrevented = true; },
    stopPropagation() { this._stopped = true; },
    stopImmediatePropagation() { this._immediateStopped = true; this._stopped = true; },
  };
}

async function makeStudioHarness(doc, { status = null } = {}) {
  setupStudioDom();
  const [{ Studio }, { TimelineEditor }, shortcutsMod] = await Promise.all([
    import('../../web/h3c_studio.mjs'),
    import('../../web/h3c_timeline_editor.mjs'),
    import('../../web/h3c_shortcuts_modal.mjs'),
  ]);
  const undoCalls = [];
  const redoCalls = [];
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 39,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    changed() {},
    undoStep() {},
    undo() { undoCalls.push(1); },
    redo() { redoCalls.push(1); },
    history: { canUndo: true, canRedo: true, entries: [{ label: 'Initial', time: Date.now() }], index: 0, endGroup() {} },
    watch: () => ({ running: false, preview: null }),
    runningBox: () => null,
    title: () => 'Test Project',
    titleOf: (id) => id,
    savedBar: document.createElement('span'),
    preflight: async () => ({ cancelled: false, receipt: null }),
    queue: async () => {},
  };
  const editor = new TimelineEditor(host);
  host.editor = editor;
  if (status) editor.setStatus(status);
  const studio = new Studio();
  studio.host = host;
  studio.root.hidden = false;
  document.body.append(studio.root);
  studio.borrow();
  studio.refresh();
  document.activeElement = studio.root;
  return { studio, editor, host, shortcutsMod, undoCalls, redoCalls };
}

test('source guardrail: h3c_shortcuts_modal.mjs never uses unmerged Canvas names or unregistered /h3c/ routes', () => {
  const src = readFileSync(path.join(repoRoot, 'web', 'h3c_shortcuts_modal.mjs'), 'utf8');
  assert.doesNotMatch(src, /Canvas view/i);
  assert.doesNotMatch(src, /H3 Canvas/i);
  assert.doesNotMatch(src, /\/h3c\//);
});

test('NLE frame-step hotkeys (, / . for ±1f and < / > / Shift+, / Shift+. for ±17f H3 latent grid) step accurately and pause playback', async () => {
  const doc = {
    version: 1,
    boxes: [{ id: 'a', frames: 120, exact: true, cut: true, prompt: 'Clip A.', seed: 1 }],
  };
  const { studio, editor } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      boxes: [{ id: 'a', status: 'done', video: { file: { filename: 'a.mp4' }, frames: 120, fps: 24 } }],
    },
  });

  studio.setView('full');
  const player = studio.sequencePlayer;
  assert.ok(player, 'SequencePlayer mounts for rendered clip sequence');
  player.seek(2.0); // frame 48
  await player.play();
  assert.equal(player.paused, false);

  // `.` steps +1 frame (48 -> 49) and pauses active playback
  studio.key(makeKeyEvent('.', studio.root, { code: 'Period' }));
  assert.equal(player.paused, true);
  assert.equal(studio.currentPlayheadFrame(), 49);

  // `,` steps -1 frame (49 -> 48)
  studio.key(makeKeyEvent(',', studio.root, { code: 'Comma' }));
  assert.equal(studio.currentPlayheadFrame(), 48);

  // `>` (`Shift+.`) steps +17 frames on H3's 5-token latent grid (48 -> 65)
  studio.key(makeKeyEvent('>', studio.root, { shiftKey: true, code: 'Period' }));
  assert.equal(studio.currentPlayheadFrame(), 65);

  // `<` (`Shift+,`) steps -17 frames (65 -> 48)
  studio.key(makeKeyEvent('<', studio.root, { shiftKey: true, code: 'Comma' }));
  assert.equal(studio.currentPlayheadFrame(), 48);

  // Non-US keyboard layout where Shift+Comma reports key: ',' with shiftKey: true
  studio.key(makeKeyEvent('.', studio.root, { shiftKey: true, code: 'Period' }));
  assert.equal(studio.currentPlayheadFrame(), 65);
  studio.key(makeKeyEvent(',', studio.root, { shiftKey: true, code: 'Comma' }));
  assert.equal(studio.currentPlayheadFrame(), 48);

  studio.giveBack();
  editor.destroy();
});

test('Cut-jump ([ / ] and Alt+Arrows) and Home / End navigate clip cuts, active edit-bridge edges, multi-track cutaways, and exact sequence end', async () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 48, exact: true, cut: true, prompt: 'Clip 1.', seed: 1 },
      { id: 'b', frames: 68, exact: true, cut: true, prompt: 'Clip 2.', seed: 2 },
      { id: 'c', frames: 56, exact: true, cut: false, prompt: 'Clip 3.', seed: 3 },
    ],
    bridges: [
      { before: 'b', mode: 'edit', left: 12, right: 16, bypass: false, prompt: 'Smooth bridge' },
      { before: 'c', mode: 'edit', left: 12, right: 12, bypass: true, prompt: 'Bypassed bridge ignored' },
    ],
  };
  const { studio, editor, shortcutsMod } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a.mp4' }, frames: 48, fps: 24 } },
        { id: 'b', status: 'done', video: { file: { filename: 'b.mp4' }, frames: 68, fps: 24 } },
        { id: 'c', status: 'done', video: { file: { filename: 'c.mp4' }, frames: 56, fps: 24 } },
      ],
    },
  });

  // Verify stops include Clip 1 (0), active edit-bridge start (36), Clip 2 seam (48), bridge end (64),
  // Clip 3 seam (116, bypassed bridge excluded!), and sequence end (172).
  const stops = shortcutsMod.collectCutAndBridgeStops(editor.state);
  assert.deepEqual(
    stops.map((s) => [s.frame, s.boxIndex]),
    [[0, 0], [36, 1], [48, 1], [64, 1], [116, 2], [172, 2]],
  );

  editor.setPlayhead(0);
  editor.select(0);

  // Forward `]` jumps cleanly across every cut & bridge boundary and updates selection
  studio.key(makeKeyEvent(']', studio.root, { code: 'BracketRight' }));
  assert.equal(studio.currentPlayheadFrame(), 36);
  assert.equal(editor.selected, 1);

  studio.key(makeKeyEvent(']', studio.root, { code: 'BracketRight' }));
  assert.equal(studio.currentPlayheadFrame(), 48);
  assert.equal(editor.selected, 1);

  studio.key(makeKeyEvent(']', studio.root, { code: 'BracketRight' }));
  assert.equal(studio.currentPlayheadFrame(), 64);
  assert.equal(editor.selected, 1);

  studio.key(makeKeyEvent(']', studio.root, { code: 'BracketRight' }));
  assert.equal(studio.currentPlayheadFrame(), 116);
  assert.equal(editor.selected, 2);

  studio.key(makeKeyEvent(']', studio.root, { code: 'BracketRight' }));
  assert.equal(studio.currentPlayheadFrame(), 172);
  assert.equal(editor.selected, 2);

  // Stepping `-1` frame with `,` right after landing on sequence end (172) lands on 171 (zero off-by-one!)
  studio.key(makeKeyEvent(',', studio.root));
  assert.equal(studio.currentPlayheadFrame(), 171);

  // Backward `[` from mid-Clip 3 (171) jumps to Clip 3 start (116), then bridge end (64), seam (48), bridge start (36), start (0)
  studio.key(makeKeyEvent('[', studio.root, { code: 'BracketLeft' }));
  assert.equal(studio.currentPlayheadFrame(), 116);
  assert.equal(editor.selected, 2);

  studio.key(makeKeyEvent('ArrowLeft', studio.root, { altKey: true }));
  assert.equal(studio.currentPlayheadFrame(), 64);
  assert.equal(editor.selected, 1);

  // `Home` jumps straight to frame 0; `End` jumps straight to exact sequence end (172)
  studio.key(makeKeyEvent('Home', studio.root));
  assert.equal(studio.currentPlayheadFrame(), 0);

  studio.key(makeKeyEvent('End', studio.root));
  assert.equal(studio.currentPlayheadFrame(), 172);

  // Multi-track cutaway stops test
  const tracks = await import('../../web/h3c_tracks.mjs');
  const multiTrackState = {
    version: 1,
    requires: [tracks.FEATURE],
    tracks: [
      { id: 'v1', type: 'video', name: 'Video 1' },
      { id: 'v2', type: 'video', name: 'Video 2' },
    ],
    boxes: [
      { id: 'c1', track: 'v1', start: 0, frames: 96, exact: true, cut: true, prompt: 'Base' },
      { id: 'c2', track: 'v2', start: 24, frames: 36, exact: true, cut: true, prompt: 'Cutaway [24, 60)' },
      { id: 'c3', track: 'v1', start: 96, frames: 48, exact: true, cut: true, prompt: 'Outro' },
    ],
  };
  const mtStops = shortcutsMod.collectCutAndBridgeStops(multiTrackState);
  assert.deepEqual(
    mtStops.map((s) => [s.frame, s.boxIndex]),
    [
      [0, 0],   // Base Clip 1 start
      [24, 1],  // Cutaway Clip 2 start
      [60, 0],  // Cutaway ends -> Base Clip 1 resumes underneath
      [96, 2],  // Clip 3 start
      [144, 2], // Sequence end
    ],
  );

  studio.giveBack();
  editor.destroy();
});

test('P (Audition Incoming Seam Loop) loops [cut - 1.5s, cut + 1.5s] in SequencePlayer, clamps to bounds, and NEVER overwrites [In, Out] marks', async () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 72, exact: true, cut: true, prompt: 'Clip 1 (3.0s).', seed: 1 },
      { id: 'b', frames: 72, exact: true, cut: false, prompt: 'Clip 2 (3.0s, incoming seam at 3.0s).', seed: 2 },
    ],
  };
  const { studio, editor, shortcutsMod } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a.mp4' }, frames: 72, fps: 24 } },
        { id: 'b', status: 'done', video: { file: { filename: 'b.mp4' }, frames: 72, fps: 24 } },
      ],
    },
  });

  // 1) User marks surgical patch [In, Out] = [14, 38] on Clip 1
  editor.setRange(14, 38);
  studio.syncTransport();
  assert.deepEqual(editor.activeRange(), { inFrame: 14, outFrame: 38 });
  const rangeBadgeBefore = studio.transport.rangeTextEl.textContent;
  assert.ok(rangeBadgeBefore.length > 0, 'Transport displays active [In, Out] range badge');

  // 2) While Clip 1 (index 0) is selected, there is NO incoming seam: P is a clean no-op and transport action is disabled
  editor.select(0);
  studio.syncTransport();
  const seamBtn = findAll(studio.transport.root, (n) => n.dataset?.actionId === 'audition-seam')[0];
  assert.ok(seamBtn, 'StageTransport registers Seam loop (P) action button');
  assert.equal(seamBtn.disabled, true, 'Seam loop button is disabled on Clip 1 (no incoming seam)');
  studio.key(makeKeyEvent('p', studio.root, { code: 'KeyP' }));
  assert.deepEqual(editor.activeRange(), { inFrame: 14, outFrame: 38 });

  // 3) Select Clip 2 (index 1, incoming boundary at 72f = 3.0s) -> Seam loop becomes enabled
  editor.select(1);
  studio.syncTransport();
  assert.equal(seamBtn.disabled, false, 'Seam loop button enables when active clip has a rendered incoming seam');

  // 4) Press `P` -> mounts SequencePlayer in full view, loops [1.5s, 4.5s], and preserves [In, Out] = [14, 38]!
  studio.key(makeKeyEvent('p', studio.root, { code: 'KeyP' }));
  assert.equal(studio.view, 'full');
  const player = studio.sequencePlayer;
  assert.ok(player, 'P mounts SequencePlayer');
  assert.equal(player.paused, false, 'SequencePlayer is actively playing');
  assert.deepEqual(player._region, { start: 1.5, end: 4.5, loop: true });
  assert.ok(Math.abs(player.currentTime - 1.5) < 1e-6, 'Playback starts at cut - 1.5s (1.5s)');

  // Verify editor [In, Out] patch marks were NOT clobbered!
  assert.equal(editor.rangeIn, 14);
  assert.equal(editor.rangeOut, 38);
  assert.deepEqual(editor.activeRange(), { inFrame: 14, outFrame: 38 });
  assert.equal(studio.transport.rangeTextEl.textContent, rangeBadgeBefore);

  // Simulate SequencePlayer advancing past 4.5s -> loops back to 1.5s without touching [In, Out]
  const activeVideoSlot = player._activeSlot();
  activeVideoSlot.currentTime = 3.0;
  player._tick(); // Advances segment from Clip 1 into Clip 2 at 3.0s
  const clip2Slot = player._activeSlot();
  clip2Slot.currentTime = 1.52; // outputTime ~ 4.52s >= 4.5s region end
  player._tick();
  assert.equal(player.paused, false, 'Seam loop keeps playing continuously after region wrap');
  assert.ok(Math.abs(player.currentTime - 1.5) < 1e-6, 'Seam loop wraps cleanly back to 1.5s');
  assert.deepEqual(editor.activeRange(), { inFrame: 14, outFrame: 38 }, '[In, Out] remains intact across seam loop wraps');

  // 5) Short clips (< 1.5s on either side) clamp cleanly to [0, totalDuration]
  editor.state.boxes[0].frames = 24; // 1.0s
  editor.state.boxes[1].frames = 18; // 0.75s -> totalDuration = 1.75s, cut at 1.0s
  studio.invalidateSequencePlaylist();
  const clamped = shortcutsMod.computeIncomingSeamRegion(studio, 1);
  assert.equal(clamped.start, 0);
  assert.equal(clamped.end, 1.75);

  // 6) Clicking StageTransport `Seam loop` button dispatches `h3c-audition-seam` and loops the clamped region
  const seenEvents = [];
  studio.transport.root.addEventListener('h3c-audition-seam', (e) => seenEvents.push(e.detail));
  seamBtn.click();
  assert.equal(seenEvents.length, 1);
  assert.deepEqual(studio.sequencePlayer._region, { start: 0, end: 1.75, loop: true });
  assert.deepEqual(editor.activeRange(), { inFrame: 14, outFrame: 38 });

  studio.giveBack();
  editor.destroy();
});

test('All new NLE & palette hotkeys are strictly ignored inside editable fields, Focus pages (transport keys), and other open modal dialogs', async () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 72, exact: true, cut: true, prompt: 'Clip 1.', seed: 1 },
      { id: 'b', frames: 72, exact: true, cut: true, prompt: 'Clip 2.', seed: 2 },
    ],
  };
  const { studio, editor } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a.mp4' }, frames: 72, fps: 24 } },
        { id: 'b', status: 'done', video: { file: { filename: 'b.mp4' }, frames: 72, fps: 24 } },
      ],
    },
  });

  editor.select(1);
  editor.setPlayhead(30);

  const ceRoot = document.createElement('div');
  ceRoot.setAttribute('contenteditable', 'true');
  ceRoot.isContentEditable = true;
  const ceChild = document.createElement('span');
  ceRoot.append(ceChild);

  const editableTargets = [
    Object.assign(document.createElement('input'), { type: 'text' }),
    document.createElement('textarea'),
    document.createElement('select'),
    ceRoot,
    ceChild,
  ];

  const hotkeys = [
    [',', { code: 'Comma' }],
    ['.', { code: 'Period' }],
    ['<', { shiftKey: true, code: 'Comma' }],
    ['>', { shiftKey: true, code: 'Period' }],
    ['[', { code: 'BracketLeft' }],
    [']', { code: 'BracketRight' }],
    ['Home', {}],
    ['End', {}],
    ['p', { code: 'KeyP' }],
    ['?', { shiftKey: true, code: 'Slash' }],
    ['/', { ctrlKey: true, code: 'Slash' }],
  ];

  // 1) Editable inputs/textareas/selects/contenteditable strictly ignore every hotkey
  for (const node of editableTargets) {
    document.activeElement = node;
    for (const [key, opts] of hotkeys) {
      const ev = makeKeyEvent(key, node, opts);
      studio.key(ev);
      assert.equal(ev.defaultPrevented, false, `Editable ${node.tagName} must ignore '${key}'`);
      assert.equal(studio.shortcutsModal.isOpen, false);
      assert.equal(editor.playheadFrame, 30);
      assert.equal(editor.selected, 1);
    }
  }

  // 2) Another open modal dialog (e.g. historyDialog or any third-party <dialog open>) blocks all NLE & palette hotkeys
  document.activeElement = studio.root;
  const otherDialog = document.createElement('dialog');
  otherDialog.showModal();
  document.body.append(otherDialog);
  try {
    for (const [key, opts] of [...hotkeys, ['Escape', {}]]) {
      const ev = makeKeyEvent(key, studio.root, opts);
      studio.key(ev);
      assert.equal(ev.defaultPrevented, false, `Open modal dialog must block '${key}'`);
      assert.equal(studio.shortcutsModal.isOpen, false);
      assert.equal(studio.root.hidden, false, 'Escape while another modal is open must never close Studio');
      assert.equal(editor.playheadFrame, 30);
    }
  } finally {
    otherDialog.close();
    otherDialog.remove();
  }

  // 3) On Focus pages (e.g. Story), transport hotkeys do not move hidden playhead, while `Ctrl+/` opens Command Palette
  studio.openFocus('story');
  for (const [key, opts] of hotkeys.slice(0, 9)) {
    const ev = makeKeyEvent(key, studio.root, opts);
    studio.key(ev);
    assert.equal(ev.defaultPrevented, false, `Transport key '${key}' must not fire on Story focus page`);
    assert.equal(editor.playheadFrame, 30);
  }
  const openPaletteOnStory = makeKeyEvent('/', studio.root, { ctrlKey: true, code: 'Slash' });
  studio.key(openPaletteOnStory);
  assert.equal(openPaletteOnStory.defaultPrevented, true);
  assert.equal(studio.shortcutsModal.isOpen, true);
  studio.shortcutsModal.close();

  studio.giveBack();
  editor.destroy();
});

test('ShortcutsModal (? / Ctrl+/ / Cmd+/ / header button): capture-phase Escape isolation, category grouping, fuzzy search, and click/Enter execution', async () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 72, exact: true, cut: true, prompt: 'Clip 1.', seed: 1 },
      { id: 'b', frames: 72, exact: true, cut: true, prompt: 'Clip 2.', seed: 2 },
    ],
  };
  const { studio, editor, shortcutsMod, undoCalls } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a.mp4' }, frames: 72, fps: 24 } },
        { id: 'b', status: 'done', video: { file: { filename: 'b.mp4' }, frames: 72, fps: 24 } },
      ],
    },
  });

  // 1) Unified Shortcuts & Command Palette trigger is the single `?` button in `projectActions` (no duplicate ⌘/ button!)
  assert.equal(studio.commandPaletteButton, undefined, 'Studio top bar omits duplicate commandPaletteButton');
  assert.equal(studio.exportNleButton, undefined, 'Studio top bar omits duplicate exportNleButton');
  assert.ok(studio.shortcutsButton, 'Studio exposes single ? shortcutsButton');
  assert.equal(studio.projectActions.contains(studio.shortcutsButton), true);
  studio.shortcutsButton.click();
  assert.equal(studio.shortcutsModal.isOpen, true);
  assert.equal(document.activeElement, studio.shortcutsModal.searchInput);
  assert.notEqual(studio.shortcutsModal.bodyEl.getAttribute('role'), 'listbox', 'Body avoids invalid aria-required-children listbox role');
  assert.equal(studio.shortcutsModal.searchInput.type, 'text', 'Uses type="text" with conditional clear button instead of native search ×');
  assert.equal(studio.shortcutsModal.diagnosticsButton, null, 'Unified dialog header omits Download diagnostics button (moved to Project settings)');
  assert.ok(
    shortcutsMod.buildStudioCommands(studio).some((cmd) => cmd.id === 'download-diagnostics'),
    'Command palette preserves Download diagnostics bundle command',
  );
  assert.ok(studio.shortcutsModal.modeGroup, 'Unified dialog preserves WCAG 2.1.4 Shortcut Mode radio group');

  // All 4 required NLE categories render in exact order
  const headings = findAll(studio.shortcutsModal.bodyEl, (n) => n.classList?.contains('h3c-sc-group-title'));
  assert.deepEqual(headings.map((h) => h.textContent), shortcutsMod.SHORTCUT_CATEGORIES);

  // 2) Capture-phase `keydown` isolation: Escape closes ONLY the palette (never Studio or Focus page),
  //    and zero keys leak to post-registered document capture listeners or Studio shortcuts underneath.
  studio.shortcutsModal.close();
  studio.openFocus('story');
  assert.equal(studio.focusPage, 'story');

  // Open via `Ctrl+/`
  studio.key(makeKeyEvent('/', studio.root, { ctrlKey: true, code: 'Slash' }));
  assert.equal(studio.shortcutsModal.isOpen, true);

  const leakedToDocCapture = [];
  const docSpy = (e) => leakedToDocCapture.push(e.key);
  document.addEventListener('keydown', docSpy, true);
  try {
    // Dispatch non-modifier NLE keys while modal is open (even targeting document.body) -> zero leakage!
    for (const k of [' ', 'Delete', 'j', 'k', 'l', 'p', '[', ']']) {
      document.dispatchEvent(makeKeyEvent(k, document.body));
    }
    assert.deepEqual(leakedToDocCapture, [], 'Zero NLE keys leak to document capture listeners while palette is open');
    assert.equal(editor.state.boxes.length, 2, 'Delete while palette is open never deletes clips');
    assert.equal(studio.shortcutsModal.isOpen, true);

    // Dispatch Escape on document.body -> closes ONLY palette, Studio & Story focus page remain open!
    document.dispatchEvent(makeKeyEvent('Escape', document.body));
    assert.equal(studio.shortcutsModal.isOpen, false, 'Escape closes ShortcutsModal');
    assert.equal(studio.root.hidden, false, 'Escape NEVER closes Studio underneath');
    assert.equal(studio.focusPage, 'story', 'Escape NEVER exits Focus page underneath');
    assert.deepEqual(leakedToDocCapture, [], 'Escape is consumed in capture phase without leaking');
  } finally {
    document.removeEventListener('keydown', docSpy, true);
  }

  // 3) Open via `Cmd+/` (macOS metaKey), filter via substring & fuzzy queries, navigate with ArrowDown/ArrowUp, and execute with Enter
  studio.backToViewer();
  editor.select(1);
  editor.setRange(10, 30);
  studio.key(makeKeyEvent('/', studio.root, { metaKey: true, code: 'Slash' }));
  assert.equal(studio.shortcutsModal.isOpen, true);

  // Fuzzy query "audseam" matches "Audition incoming seam loop (±1.5s)"
  studio.shortcutsModal.setQuery('audseam');
  let items = findAll(studio.shortcutsModal.bodyEl, (n) => n.classList?.contains('h3c-sc-item'));
  assert.ok(items.some((b) => b.dataset.commandId === 'audition-incoming-seam'));

  // Exact query "seam loop" highlights `audition-incoming-seam`; pressing Enter closes modal & starts non-destructive seam loop!
  studio.shortcutsModal.setQuery('seam loop');
  assert.equal(studio.shortcutsModal.activeId, 'audition-incoming-seam');
  document.dispatchEvent(makeKeyEvent('Enter', studio.shortcutsModal.searchInput));
  assert.equal(studio.shortcutsModal.isOpen, false);
  assert.deepEqual(studio.sequencePlayer?._region, { start: 1.5, end: 4.5, loop: true });
  assert.deepEqual(editor.activeRange(), { inFrame: 10, outFrame: 30 }, 'Command palette seam loop preserves [In, Out]');

  // 4) ArrowDown / ArrowUp selection + Click-to-execute + Empty-state rendering
  studio.key(makeKeyEvent('/', studio.root, { ctrlKey: true, code: 'Slash' }));
  assert.equal(studio.shortcutsModal.isOpen, true);
  const firstActive = studio.shortcutsModal.activeId;
  document.dispatchEvent(makeKeyEvent('ArrowDown', studio.shortcutsModal.searchInput));
  const secondActive = studio.shortcutsModal.activeId;
  assert.notEqual(secondActive, firstActive, 'ArrowDown advances highlighted command');
  document.dispatchEvent(makeKeyEvent('ArrowUp', studio.shortcutsModal.searchInput));
  assert.equal(studio.shortcutsModal.activeId, firstActive, 'ArrowUp returns to previous command');

  // Empty-state check
  studio.shortcutsModal.setQuery('zzzz_nonexistent_command_99');
  const emptyEl = findAll(studio.shortcutsModal.bodyEl, (n) => n.classList?.contains('h3c-sc-empty'))[0];
  assert.ok(emptyEl, 'Unmatched query renders empty state message');

  // Click-to-execute `Undo timeline edit` directly from the palette
  studio.shortcutsModal.setQuery('undo timeline');
  items = findAll(studio.shortcutsModal.bodyEl, (n) => n.dataset?.commandId === 'undo');
  assert.equal(items.length, 1);
  items[0].click();
  assert.equal(studio.shortcutsModal.isOpen, false, 'Clicking a command closes the palette');
  assert.equal(undoCalls.length, 1, 'Clicking Undo command invokes host.undo()');

  studio.giveBack();
  editor.destroy();
});

test('Pre-registered document capture listener receives zero leaked keys while ShortcutsModal is open, plus backdrop/Ctrl+/ close and Studio.close cleanup', async () => {
  setupStudioDom();
  const leakedToPreDocCapture = [];
  const preDocCapture = (e) => leakedToPreDocCapture.push(e.key);
  // Register BEFORE Studio or ShortcutsModal is even instantiated!
  document.addEventListener('keydown', preDocCapture, true);

  const [{ Studio }, { TimelineEditor }] = await Promise.all([
    import('../../web/h3c_studio.mjs'),
    import('../../web/h3c_timeline_editor.mjs'),
  ]);
  const doc = {
    version: 1,
    boxes: [{ id: 'a', frames: 72, exact: true, cut: true, prompt: 'Clip 1.', seed: 1 }],
  };
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 39,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (f) => `/view?filename=${f.filename}`,
    changed() {},
    undoStep() {},
    history: { canUndo: false, canRedo: false, entries: [], index: 0, endGroup() {} },
    watch: () => ({ running: false, preview: null }),
    runningBox: () => null,
    title: () => 'Capture Test',
    titleOf: (id) => id,
    savedBar: document.createElement('span'),
  };
  const editor = new TimelineEditor(host);
  host.editor = editor;
  const studio = new Studio();
  studio.host = host;
  studio.root.hidden = false;
  document.body.append(studio.root);
  studio.borrow();
  studio.refresh();

  try {
    studio.openShortcuts();
    assert.equal(studio.shortcutsModal.isOpen, true);

    for (const k of ['1', '2', ' ', 'Delete', 'j', 'k', 'l', 's', 'p', '[', ']']) {
      document.dispatchEvent(makeKeyEvent(k, document.body));
    }
    assert.deepEqual(leakedToPreDocCapture, [], 'Window capture listener blocks pre-registered document capture listeners');
    assert.equal(studio.shortcutsModal.isOpen, true);

    // Pressing Escape on document.body closes ONLY ShortcutsModal, zero leak to preDocCapture, Studio stays open
    document.dispatchEvent(makeKeyEvent('Escape', document.body));
    assert.equal(studio.shortcutsModal.isOpen, false);
    assert.equal(studio.root.hidden, false);
    assert.deepEqual(leakedToPreDocCapture, []);

    // Re-open and toggle closed via Ctrl+/
    studio.openShortcuts();
    assert.equal(studio.shortcutsModal.isOpen, true);
    document.dispatchEvent(makeKeyEvent('/', studio.shortcutsModal.searchInput, { ctrlKey: true, code: 'Slash' }));
    assert.equal(studio.shortcutsModal.isOpen, false);
    assert.equal(studio.root.hidden, false);

    // Re-open and close via backdrop click on dialog element itself
    studio.openShortcuts();
    assert.equal(studio.shortcutsModal.isOpen, true);
    studio.shortcutsModal.dialog.dispatchEvent({
      type: 'click',
      bubbles: true,
      target: studio.shortcutsModal.dialog,
      preventDefault() {},
      stopPropagation() {},
    });
    assert.equal(studio.shortcutsModal.isOpen, false);
    assert.equal(studio.root.hidden, false);

    // Re-open and verify disabled commands cannot execute and Studio.close() cleans up modal state
    editor.clearRange();
    studio.openShortcuts({ initialQuery: 'clear marked' });
    const clearBtn = findAll(studio.shortcutsModal.bodyEl, (n) => n.dataset?.commandId === 'clear-range')[0];
    assert.ok(clearBtn);
    assert.equal(clearBtn.disabled, true);
    assert.equal(studio.shortcutsModal.executeCommandById('clear-range'), false);
    assert.equal(studio.shortcutsModal.isOpen, true);

    studio.close();
    assert.equal(studio.shortcutsModal.isOpen, false, 'Studio.close() cleanly closes ShortcutsModal');
    assert.equal(studio.root.hidden, true);
  } finally {
    document.removeEventListener('keydown', preDocCapture, true);
    editor.destroy();
  }
});

test('Inserted bridge seam loop, exported full_video MP4 seam loop fallback, and Expanded Timeline shuttle/seam navigation', async () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 72, exact: true, cut: true, prompt: 'Clip 1 (3.0s).', seed: 1 },
      { id: 'b', frames: 72, exact: true, cut: true, prompt: 'Clip 2 (3.0s).', seed: 2 },
    ],
    bridges: [
      { before: 'b', mode: 'insert', frames: 24, bypass: false, prompt: '1.0s bridge' },
    ],
  };
  const { studio, editor } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a.mp4' }, frames: 72, fps: 24 } },
        { id: 'b', status: 'done', video: { file: { filename: 'b.mp4' }, frames: 72, fps: 24 } },
      ],
      bridges: [
        { box: 'b', status: 'done', edge_stale: false, video: { file: { filename: 'br_b.mp4' }, frames: 24, fps: 24 } },
      ],
    },
  });

  // 1) Rendered 1.0s insert bridge at [3.0s, 4.0s] -> P loops [1.5s, 5.5s] (1.5s lead-in + 1.0s bridge + 1.5s lead-out)
  editor.setRange(8, 25);
  editor.select(1);
  studio.key(makeKeyEvent('p', studio.root, { code: 'KeyP' }));
  assert.deepEqual(studio.sequencePlayer?._region, { start: 1.5, end: 5.5, loop: true });
  assert.deepEqual(editor.activeRange(), { inFrame: 8, outFrame: 25 });

  // 2) Expanded Timeline navigation: `,` / `.` / `<` / `>` / `[` / `]` / `Home` / `End` work in Expanded mode,
  //    and pressing `P` exits Expanded mode to Viewer so the looping seam is visible!
  studio.setTimelineExpanded(true);
  assert.equal(studio.isTimelineExpanded(), true);
  studio.key(makeKeyEvent('Home', studio.root));
  assert.equal(studio.currentPlayheadFrame(), 0);
  studio.key(makeKeyEvent('>', studio.root, { shiftKey: true, code: 'Period' }));
  assert.equal(studio.currentPlayheadFrame(), 17);
  studio.key(makeKeyEvent(']', studio.root, { code: 'BracketRight' }));
  assert.equal(studio.currentPlayheadFrame(), 72);
  assert.equal(editor.selected, 1);

  studio.key(makeKeyEvent('p', studio.root, { code: 'KeyP' }));
  assert.equal(studio.isTimelineExpanded(), false, 'P minimizes Expanded Timeline to show looping seam in Viewer');
  assert.deepEqual(studio.sequencePlayer?._region, { start: 1.5, end: 5.5, loop: true });
  assert.deepEqual(editor.activeRange(), { inFrame: 8, outFrame: 25 });

  // 3) Exported full_video MP4 fallback when individual box video files are omitted
  editor.state.bridges = [];
  editor.setStatus({
    ok: true,
    full_video: { filename: 'master_full.mp4', subfolder: '', type: 'output' },
    full_video_clock: [[0, 144, 0, 1]],
    boxes: [{ id: 'a', status: 'done' }, { id: 'b', status: 'done' }],
  });
  editor.fullLink.setAttribute('href', '/view?filename=master_full.mp4');
  studio.refresh();
  editor.select(1);
  studio.key(makeKeyEvent('p', studio.root, { code: 'KeyP' }));
  const fullVid = studio.activeVideo();
  assert.ok(fullVid, 'Exported full_video mounts <video data-view="full">');
  assert.equal(fullVid.dataset.view, 'full');
  assert.equal(fullVid.paused, false);
  assert.ok(Math.abs(fullVid.currentTime - 1.5) < 1e-6);
  assert.deepEqual(editor.activeRange(), { inFrame: 8, outFrame: 25 });

  studio.giveBack();
  editor.destroy();
});

test('Studio mobile -> desktop resize preserves canonical [..., projectActions, paneToggles] top bar ordering', async () => {
  const doc = {
    version: 1,
    boxes: [{ id: 'a', frames: 73, cut: true, prompt: 'Clip A.', seed: 1 }],
  };
  const { studio, editor } = await makeStudioHarness(doc);

  // Initial desktop order: [..., projectActions, paneToggles] (no duplicate exportNleButton / commandPaletteButton!)
  assert.equal(studio.exportNleButton, undefined);
  assert.equal(studio.commandPaletteButton, undefined);
  assert.equal(studio.bar.children.at(-1), studio.paneToggles);
  assert.equal(studio.bar.children.at(-2), studio.projectActions);

  // Switch to mobile (`projectActions` moves into `mobileMore`), then back to desktop (`bar`)
  studio.mobileMedia.matches = true;
  studio.renderMobile();
  assert.equal(studio.projectActions.parentNode, studio.mobileMore);

  studio.mobileMedia.matches = false;
  studio.renderMobile();
  assert.equal(studio.projectActions.parentNode, studio.bar);
  assert.equal(studio.bar.children.at(-2), studio.projectActions);
  assert.equal(studio.bar.children.at(-1), studio.paneToggles, 'paneToggles remains at far right after mobile->desktop resize');

  studio.giveBack();
  editor.destroy();
});

test('WCAG 2.2 SC 2.1.4: shortcutMode off/modifier gates ALL RC.1 character hotkeys (, . < > [ ] P F Shift+F D) while keeping Alt+Arrows, Home/End, Ctrl+/ active', async () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 72, exact: true, cut: true, prompt: 'Clip 1.', seed: 1 },
      { id: 'b', frames: 72, exact: true, cut: true, prompt: 'Clip 2.', seed: 2 },
    ],
  };
  const { studio, editor } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a.mp4' }, frames: 72, fps: 24 } },
        { id: 'b', status: 'done', video: { file: { filename: 'b.mp4' }, frames: 72, fps: 24 } },
      ],
    },
  });

  studio.setView('full');
  studio.seekTimeline(48);
  editor.select(1);

  // Off mode disables ALL single-char RC.1 hotkeys (including D clip-disable & P seam loop!)
  studio.setShortcutMode('off', { announce: false });
  for (const [k, extra] of [
    ['.', { code: 'Period' }],
    [',', { code: 'Comma' }],
    ['>', { shiftKey: true, code: 'Period' }],
    ['<', { shiftKey: true, code: 'Comma' }],
    ['[', { code: 'BracketLeft' }],
    [']', { code: 'BracketRight' }],
    ['p', { code: 'KeyP' }],
    ['d', { code: 'KeyD' }],
  ]) {
    const ev = makeKeyEvent(k, studio.root, extra);
    studio.key(ev);
    assert.equal(ev.defaultPrevented, false, `Key ${k} must be disabled in shortcutMode="off"`);
  }
  assert.equal(studio.currentPlayheadFrame(), 48, 'Playhead unchanged when character keys are off');
  assert.equal(Boolean(editor.state.boxes[1].disabled), false, 'D must not disable clip when shortcutMode="off"');

  // Modifier keys (Alt+ArrowLeft, Home, End, Ctrl+/) stay active in Off mode!
  studio.key(makeKeyEvent('Home', studio.root));
  assert.equal(studio.currentPlayheadFrame(), 0, 'Home stays active in Off mode');
  studio.key(makeKeyEvent('ArrowRight', studio.root, { altKey: true }));
  assert.equal(studio.currentPlayheadFrame(), 72, 'Alt+ArrowRight stays active in Off mode');
  studio.key(makeKeyEvent('/', studio.root, { ctrlKey: true, code: 'Slash' }));
  assert.equal(studio.shortcutsModal.isOpen, true, 'Ctrl+/ stays active in Off mode');
  studio.shortcutsModal.close();

  // Require Alt+Shift mode blocks bare single keys and accepts Alt+Shift+A for seam loop (no collision with Alt+Shift+P prevMarker!)
  studio.setShortcutMode('modifier', { announce: false });
  const bareP = makeKeyEvent('p', studio.root, { code: 'KeyP' });
  studio.key(bareP);
  assert.equal(bareP.defaultPrevented, false, 'Bare P blocked in modifier mode');

  const altShiftA = makeKeyEvent('A', studio.root, { altKey: true, shiftKey: true, code: 'KeyA' });
  studio.key(altShiftA);
  assert.equal(altShiftA.defaultPrevented, true, 'Alt+Shift+A auditions incoming seam loop in modifier mode');
  assert.deepEqual(studio.sequencePlayer?._region, { start: 1.5, end: 4.5, loop: true });

  const bareD = makeKeyEvent('d', studio.root, { code: 'KeyD' });
  studio.key(bareD);
  assert.equal(bareD.defaultPrevented, false, 'Bare D blocked in modifier mode');
  const altShiftD = makeKeyEvent('D', studio.root, { altKey: true, shiftKey: true, code: 'KeyD' });
  studio.key(altShiftD);
  assert.equal(altShiftD.defaultPrevented, true, 'Alt+Shift+D toggles clip disable in modifier mode');
  assert.equal(editor.state.boxes[1].disabled, true);

  studio.giveBack();
  editor.destroy();
});

test('Keybinding registry: all 4 built-in NLE presets have zero intra-scope conflicts and Escape is never remappable', async () => {
  const {
    DEFAULT_KEYMAP,
    KEYMAP_PRESET_IDS,
    bindingFromKeyboardEvent,
    findBindingConflicts,
    getEffectiveBinding,
    normalizeShortcutPrefs,
    parseKeymapJson,
  } = await import('../../web/h3c_shortcuts.mjs');

  assert.deepEqual([...KEYMAP_PRESET_IDS], ['h3-default', 'davinci-resolve', 'premiere-pro', 'final-cut-pro']);

  for (const presetId of KEYMAP_PRESET_IDS) {
    const prefs = normalizeShortcutPrefs({ mode: 'single', presetId, overrides: {} });
    for (const action of Object.values(DEFAULT_KEYMAP)) {
      const { binding } = getEffectiveBinding(action.id, prefs);
      if (!binding) continue;
      const conflicts = findBindingConflicts(action.id, binding, prefs, action.scope);
      assert.deepEqual(
        conflicts,
        [],
        `Preset "${presetId}" has conflict for "${action.id}" (${action.scope}): ${JSON.stringify(conflicts)}`,
      );
    }
  }

  // Escape is strictly reserved and cannot be captured or overridden via prefs or JSON import
  assert.equal(bindingFromKeyboardEvent({ key: 'Escape', code: 'Escape' }), null);
  assert.equal(bindingFromKeyboardEvent({ key: 'Escape', code: 'Escape', ctrlKey: true }), null);
  const crafted = normalizeShortcutPrefs({
    mode: 'single',
    presetId: 'h3-default',
    overrides: {
      closeStudio: { key: 'q', code: 'KeyQ', mod: true },
      split: { key: 'Escape', code: 'Escape' },
    },
  });
  assert.equal(crafted.overrides.closeStudio, undefined);
  assert.equal(crafted.overrides.split, undefined);
  assert.equal(getEffectiveBinding('closeStudio', crafted).binding.key, 'Escape');

  const parsedEsc = parseKeymapJson(JSON.stringify({
    version: 2,
    presetId: 'h3-default',
    mode: 'single',
    overrides: { closeStudio: { key: 'q', code: 'KeyQ', mod: true } },
  }));
  assert.equal(parsedEsc.ok, true);
  assert.equal(parsedEsc.prefs.overrides.closeStudio, undefined);
});

test('NLE presets: switching presets updates live dispatch, tooltips, modal badges, and v2 persistence', async () => {
  setupStudioDom();
  const store = new Map();
  globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
  };
  const [{ Studio }, { TimelineEditor }, { loadShortcutPrefs }] = await Promise.all([
    import('../../web/h3c_studio.mjs'),
    import('../../web/h3c_timeline_editor.mjs'),
    import('../../web/h3c_shortcuts.mjs'),
  ]);

  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 72, exact: true, cut: true, prompt: 'Clip 1.', seed: 1 },
      { id: 'b', frames: 72, exact: true, cut: true, prompt: 'Clip 2.', seed: 2 },
    ],
  };
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 39,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (f) => `/view?filename=${f.filename}`,
    changed() {},
    undoStep() {},
    history: { canUndo: false, canRedo: false, entries: [], index: 0, endGroup() {} },
    watch: () => ({ running: false, preview: null }),
    runningBox: () => null,
    title: () => 'Preset Test',
    titleOf: (id) => id,
    savedBar: document.createElement('span'),
  };
  const editor = new TimelineEditor(host);
  host.editor = editor;
  const studio = new Studio();
  studio.host = host;
  studio.root.hidden = false;
  document.body.append(studio.root);
  studio.borrow();
  studio.refresh();

  try {
    let splitCalls = 0;
    studio.splitAtPlayhead = () => { splitCalls += 1; };

    // Default H3 preset: S splits, B does not
    studio.key(makeKeyEvent('b', studio.root, { code: 'KeyB' }));
    assert.equal(splitCalls, 0);
    studio.key(makeKeyEvent('s', studio.root, { code: 'KeyS' }));
    assert.equal(splitCalls, 1);

    // Switch to DaVinci Resolve via ShortcutsModal preset dropdown
    studio.openShortcuts();
    assert.ok(studio.shortcutsModal.presetSelect, 'preset select exists');
    studio.shortcutsModal.presetSelect.value = 'davinci-resolve';
    studio.shortcutsModal.presetSelect.dispatchEvent({ type: 'change', target: studio.shortcutsModal.presetSelect });

    assert.equal(studio.getShortcutPrefs().presetId, 'davinci-resolve');
    assert.equal(loadShortcutPrefs().presetId, 'davinci-resolve');
    assert.equal(studio.root.dataset.shortcutPreset, 'davinci-resolve');
    // Modal keycap badge for split reflects 'B'
    const splitKeycap = findAll(studio.shortcutsModal.gridEl, (n) => n.dataset?.keycapAction === 'split')[0];
    assert.ok(splitKeycap);
    assert.equal(splitKeycap.textContent, 'B');
    // Transport seam loop tooltip reflects '/' in Resolve preset
    const seamBtn = studio.transport.actionButtons?.get?.('audition-seam');
    if (seamBtn) assert.match(seamBtn.title, /\(\/\)/);
    studio.shortcutsModal.close();

    // Dispatch in DaVinci Resolve: B splits, old S does NOT split
    splitCalls = 0;
    studio.key(makeKeyEvent('s', studio.root, { code: 'KeyS' }));
    assert.equal(splitCalls, 0, 'Old S must not split under DaVinci Resolve preset');
    studio.key(makeKeyEvent('b', studio.root, { code: 'KeyB' }));
    assert.equal(splitCalls, 1, 'B splits under DaVinci Resolve preset');

    // Switch to Premiere Pro: C splits, Shift+E toggles disable
    studio.setShortcutPreset('premiere-pro', { announce: false });
    splitCalls = 0;
    studio.key(makeKeyEvent('b', studio.root, { code: 'KeyB' }));
    assert.equal(splitCalls, 0);
    studio.key(makeKeyEvent('c', studio.root, { code: 'KeyC' }));
    assert.equal(splitCalls, 1, 'C splits under Premiere Pro preset');
    assert.equal(Boolean(editor.state.boxes[0].disabled), false);
    studio.key(makeKeyEvent('E', studio.root, { shiftKey: true, code: 'KeyE' }));
    assert.equal(editor.state.boxes[0].disabled, true, 'Shift+E toggles disable under Premiere Pro preset');

    // Switch to Final Cut Pro: B splits, V toggles disable, Ctrl+P jumps timecode
    studio.setShortcutPreset('final-cut-pro', { announce: false });
    splitCalls = 0;
    studio.key(makeKeyEvent('b', studio.root, { code: 'KeyB' }));
    assert.equal(splitCalls, 1, 'B splits under Final Cut Pro preset');
    studio.key(makeKeyEvent('v', studio.root, { code: 'KeyV' }));
    assert.equal(Boolean(editor.state.boxes[0].disabled), false, 'V toggles disable under Final Cut Pro preset');
    const ctrlP = makeKeyEvent('p', studio.root, { ctrlKey: true, code: 'KeyP' });
    studio.key(ctrlP);
    assert.equal(ctrlP.defaultPrevented, true, 'Ctrl+P opens timecode jump under Final Cut Pro preset');
    assert.equal(studio.transport.isEditingTimecode(), true);
    studio.transport.closeTimecodeInput();
  } finally {
    studio.giveBack();
    editor.destroy();
  }
});

test('Inline key capture, conflict resolution (Cancel/Reassign/Swap), cross-scope isolation, reset, JSON import/export, and WCAG 2.1.4 on remapped keys', async () => {
  setupStudioDom();
  const store = new Map();
  globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
  };
  const [{ Studio }, { TimelineEditor }, { exportKeymapJson, loadShortcutPrefs, matchesActionShortcut }] = await Promise.all([
    import('../../web/h3c_studio.mjs'),
    import('../../web/h3c_timeline_editor.mjs'),
    import('../../web/h3c_shortcuts.mjs'),
  ]);

  const doc = {
    version: 1,
    boxes: [{ id: 'a', frames: 72, exact: true, cut: true, prompt: 'Clip 1.', seed: 1 }],
  };
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 39,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (f) => `/view?filename=${f.filename}`,
    changed() {},
    undoStep() {},
    history: { canUndo: false, canRedo: false, entries: [], index: 0, endGroup() {} },
    watch: () => ({ running: false, preview: null }),
    runningBox: () => null,
    title: () => 'Remap Test',
    titleOf: (id) => id,
    savedBar: document.createElement('span'),
  };
  const editor = new TimelineEditor(host);
  host.editor = editor;
  const studio = new Studio();
  studio.host = host;
  studio.root.hidden = false;
  document.body.append(studio.root);
  studio.borrow();
  studio.refresh();

  try {
    studio.openShortcuts();
    const modal = studio.shortcutsModal;

    // 1) Start capture on split -> Esc cancels capture WITHOUT closing modal; Tab passes through
    assert.equal(modal.startCapture('split'), true);
    assert.equal(modal.isCapturing(), true);
    assert.match(modal.liveStatusEl.textContent, /Press a new key/i);

    const tabEv = makeKeyEvent('Tab', modal.dialog, { code: 'Tab' });
    document.dispatchEvent(tabEv);
    assert.equal(tabEv.defaultPrevented, false, 'Tab must pass through during capture');
    assert.equal(modal.isCapturing(), true);

    const escEv = makeKeyEvent('Escape', modal.dialog, { code: 'Escape' });
    document.dispatchEvent(escEv);
    assert.equal(modal.isCapturing(), false, 'Esc cancels capture');
    assert.equal(modal.isOpen, true, 'Esc during capture must NOT close modal');
    assert.match(modal.liveStatusEl.textContent, /cancelled/i);

    // 2) Capture a new chord (Ctrl+Shift+B) for split -> saves, persists, shows (Modified) & per-row Reset
    assert.equal(modal.startCapture('split'), true);
    document.dispatchEvent(makeKeyEvent('B', modal.dialog, { ctrlKey: true, shiftKey: true, code: 'KeyB' }));
    assert.equal(modal.isCapturing(), false);
    assert.deepEqual(studio.getShortcutPrefs().overrides.split, { key: 'b', code: 'KeyB', mod: true, shift: true });
    assert.deepEqual(loadShortcutPrefs().overrides.split, { key: 'b', code: 'KeyB', mod: true, shift: true });
    const activeOpt = modal.presetSelect.childNodes.find((o) => o.value === 'h3-default');
    assert.match(activeOpt.textContent, /\(Modified\)/);
    assert.equal(modal.resetPresetButton.disabled, false);
    const resetSplitBtn = findAll(modal.gridEl, (n) => n.dataset?.resetAction === 'split')[0];
    assert.ok(resetSplitBtn, 'Per-row reset button appears for customized action');

    // 3) Backspace unbinds action -> renders Unbound and suppresses key
    assert.equal(modal.startCapture('split'), true);
    document.dispatchEvent(makeKeyEvent('Backspace', modal.dialog, { code: 'Backspace' }));
    assert.equal(studio.getShortcutPrefs().overrides.split, null);
    const unboundKeycap = findAll(modal.gridEl, (n) => n.dataset?.keycapAction === 'split')[0];
    assert.match(unboundKeycap.textContent, /Unbound/);

    // 4) Per-row reset restores split to H3 Default ('S')
    const resetBtnAfterUnbind = findAll(modal.gridEl, (n) => n.dataset?.resetAction === 'split')[0];
    assert.ok(resetBtnAfterUnbind);
    resetBtnAfterUnbind.click();
    assert.equal(studio.getShortcutPrefs().overrides.split, undefined);
    assert.equal(modal.resetPresetButton.disabled, true);

    // 5) Same-scope conflict: bind split to Ctrl+K (openProjectLibrary) -> Cancel, Reassign, Swap
    assert.equal(modal.startCapture('split'), true);
    document.dispatchEvent(makeKeyEvent('k', modal.dialog, { ctrlKey: true, code: 'KeyK' }));
    assert.ok(modal.pendingConflict, 'Conflict banner appears when binding split to Ctrl+K');
    assert.equal(modal.pendingConflict.conflicts[0].actionId, 'openProjectLibrary');
    assert.ok(findAll(modal.gridEl, (n) => n.classList?.contains?.('h3c-sc-conflict')).length === 1);

    // Cancel leaves both unchanged
    modal.resolveConflict('cancel');
    assert.equal(modal.pendingConflict, null);
    assert.equal(studio.getShortcutPrefs().overrides.split, undefined);
    assert.equal(studio.getShortcutPrefs().overrides.openProjectLibrary, undefined);

    // Swap exchanges split ('s') and openProjectLibrary ('Ctrl+K')
    assert.equal(modal.startCapture('split'), true);
    document.dispatchEvent(makeKeyEvent('k', modal.dialog, { ctrlKey: true, code: 'KeyK' }));
    modal.resolveConflict('swap');
    assert.equal(modal.pendingConflict, null);
    assert.deepEqual(studio.getShortcutPrefs().overrides.split, { key: 'k', code: 'KeyK', mod: true });
    assert.deepEqual(studio.getShortcutPrefs().overrides.openProjectLibrary, { key: 's', code: 'KeyS' });

    // Reset all preserves shortcutMode ('modifier')
    studio.setShortcutMode('modifier', { announce: false });
    modal.resetPresetButton.click();
    assert.deepEqual(studio.getShortcutPrefs().overrides, {});
    assert.equal(studio.getShortcutPrefs().mode, 'modifier', 'Reset to preset preserves shortcutMode');
    studio.setShortcutMode('single', { announce: false });

    // Reassign moves Ctrl+K to split and unbinds openProjectLibrary
    assert.equal(modal.startCapture('split'), true);
    document.dispatchEvent(makeKeyEvent('k', modal.dialog, { ctrlKey: true, code: 'KeyK' }));
    modal.resolveConflict('reassign');
    assert.deepEqual(studio.getShortcutPrefs().overrides.split, { key: 'k', code: 'KeyK', mod: true });
    assert.equal(studio.getShortcutPrefs().overrides.openProjectLibrary, null);

    // 6) Cross-scope isolation: Take Compare tab can bind tcSwapAB to Ctrl+K with ZERO conflict against studio!
    modal.setScope('takeCompare');
    assert.equal(modal.scope, 'takeCompare');
    const tcSwapKeycap = findAll(modal.gridEl, (n) => n.dataset?.keycapAction === 'tcSwapAB')[0];
    assert.ok(tcSwapKeycap, 'Take Compare actions render in takeCompare tab');
    assert.equal(modal.startCapture('tcSwapAB'), true);
    document.dispatchEvent(makeKeyEvent('k', modal.dialog, { ctrlKey: true, code: 'KeyK' }));
    assert.equal(modal.pendingConflict, null, 'Cross-scope binding must not conflict with studio scope');
    assert.deepEqual(studio.getShortcutPrefs().overrides.tcSwapAB, { key: 'k', code: 'KeyK', mod: true });
    assert.equal(matchesActionShortcut(makeKeyEvent('k', studio.root, { ctrlKey: true, code: 'KeyK' }), 'tcSwapAB', studio.getShortcutPrefs(), 'takeCompare'), true);

    // 7) JSON export & import (valid and invalid)
    const exported = exportKeymapJson(studio.getShortcutPrefs());
    studio.setShortcutPreset('davinci-resolve', { announce: false });
    assert.equal(studio.getShortcutPrefs().presetId, 'davinci-resolve');
    const badRes = modal.importKeymapText('{not-json');
    assert.equal(badRes.ok, false);
    assert.equal(studio.getShortcutPrefs().presetId, 'davinci-resolve', 'Invalid import must not corrupt current prefs');
    const goodRes = modal.importKeymapText(exported);
    assert.equal(goodRes.ok, true);
    assert.equal(studio.getShortcutPrefs().presetId, 'h3-default');
    assert.deepEqual(studio.getShortcutPrefs().overrides.tcSwapAB, { key: 'k', code: 'KeyK', mod: true });

    // 8) WCAG 2.2 SC 2.1.4 enforcement on remapped single-character keys in BOTH studio and takeCompare scopes
    studio.setShortcutOverride('split', { key: 'x', code: 'KeyX' }, { announce: false });
    studio.setShortcutOverride('tcSwapAB', { key: 'z', code: 'KeyZ' }, { announce: false });
    modal.close();

    // Single mode: bare x / z match
    studio.setShortcutMode('single', { announce: false });
    assert.equal(matchesActionShortcut(makeKeyEvent('x', studio.root, { code: 'KeyX' }), 'split', studio.getShortcutPrefs(), 'studio'), true);
    assert.equal(matchesActionShortcut(makeKeyEvent('z', studio.root, { code: 'KeyZ' }), 'tcSwapAB', studio.getShortcutPrefs(), 'takeCompare'), true);

    // Modifier mode: bare x / z blocked; Alt+Shift+X / Alt+Shift+Z match
    studio.setShortcutMode('modifier', { announce: false });
    assert.equal(matchesActionShortcut(makeKeyEvent('x', studio.root, { code: 'KeyX' }), 'split', studio.getShortcutPrefs(), 'studio'), false);
    assert.equal(matchesActionShortcut(makeKeyEvent('X', studio.root, { altKey: true, shiftKey: true, code: 'KeyX' }), 'split', studio.getShortcutPrefs(), 'studio'), true);
    assert.equal(matchesActionShortcut(makeKeyEvent('z', studio.root, { code: 'KeyZ' }), 'tcSwapAB', studio.getShortcutPrefs(), 'takeCompare'), false);
    assert.equal(matchesActionShortcut(makeKeyEvent('Z', studio.root, { altKey: true, shiftKey: true, code: 'KeyZ' }), 'tcSwapAB', studio.getShortcutPrefs(), 'takeCompare'), true);

    // Off mode: both bare and Alt+Shift blocked
    studio.setShortcutMode('off', { announce: false });
    assert.equal(matchesActionShortcut(makeKeyEvent('x', studio.root, { code: 'KeyX' }), 'split', studio.getShortcutPrefs(), 'studio'), false);
    assert.equal(matchesActionShortcut(makeKeyEvent('X', studio.root, { altKey: true, shiftKey: true, code: 'KeyX' }), 'split', studio.getShortcutPrefs(), 'studio'), false);
    assert.equal(matchesActionShortcut(makeKeyEvent('z', studio.root, { code: 'KeyZ' }), 'tcSwapAB', studio.getShortcutPrefs(), 'takeCompare'), false);
    assert.equal(matchesActionShortcut(makeKeyEvent('Z', studio.root, { altKey: true, shiftKey: true, code: 'KeyZ' }), 'tcSwapAB', studio.getShortcutPrefs(), 'takeCompare'), false);
  } finally {
    studio.giveBack();
    editor.destroy();
  }
});

test('ShortcutsModal registers Add volume keyframe at playhead command, documents Alt/Option+click, and inserts keyframe on selected audio clip', async () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 96, exact: true, cut: false, prompt: 'Clip 1.', seed: 1 },
    ],
    audio_clips: [
      {
        slot: 'audio1',
        title: 'Ambience',
        file: { type: 'input', filename: 'rain.wav' },
        start: 0,
        source_start: 0,
        duration: 4.0,
        source_duration: 10.0,
        in_full_video: true,
        gain_db: -3,
      },
    ],
  };
  const { studio, editor } = await makeStudioHarness(doc, {
    status: {
      ok: true,
      boxes: [
        { id: 'a', status: 'done', video: { file: { filename: 'a.mp4' }, frames: 96, fps: 24 } },
      ],
    },
  });

  studio.setView('full');
  studio.seekTimeline(48); // 2.0 s
  editor.audioLanes.selectAudio('audio1');

  studio.shortcutsModal.open();
  studio.shortcutsModal.setQuery('volume keyframe');
  const items = findAll(studio.shortcutsModal.bodyEl, (n) => n.dataset?.commandId === 'add-audio-volume-keyframe');
  assert.equal(items.length, 1, 'add-audio-volume-keyframe command is listed in ShortcutsModal');
  assert.match(items[0].textContent ?? '', /Add volume keyframe at playhead/, 'command label matches');
  assert.match(items[0].textContent ?? '', /Alt\/Option\+click/i, 'command documents Alt/Option+click curve gesture');
  assert.equal(items[0].disabled, false, 'command enabled when audio clip exists and editor is writable');

  // Executing command inserts keyframe at playhead (2.0s) with base gain (-3 dB)
  items[0].click();
  const clip = editor.state.audio_clips[0];
  assert.equal(clip.volume_keyframes.length, 1);
  assert.equal(clip.volume_keyframes[0].t_sec, 2);
  assert.equal(clip.volume_keyframes[0].gain_db, -3);

  // Disabled when playhead is outside the selected clip span
  const origClipStart = clip.start;
  clip.start = 4.0; // clip is now [4.0s..8.0s], while playhead is at frame 48 (2.0s)
  studio.shortcutsModal.open();
  studio.shortcutsModal.setQuery('volume keyframe');
  const outOfRangeItems = findAll(studio.shortcutsModal.bodyEl, (n) => n.dataset?.commandId === 'add-audio-volume-keyframe');
  assert.equal(outOfRangeItems.length, 1);
  assert.equal(outOfRangeItems[0].disabled, true, 'command disabled when playhead is outside selected audio clip');
  studio.shortcutsModal.close();
  clip.start = origClipStart;

  // Opening/searching ShortcutsModal must NOT call side-effectful promptForm.canLeave()
  let canLeaveCalls = 0;
  let hasDraftsValue = false;
  const origPromptForm = editor.promptForm;
  editor.promptForm = {
    hasDrafts: () => hasDraftsValue,
    canLeave: () => { canLeaveCalls += 1; return !hasDraftsValue; },
  };
  studio.shortcutsModal.open();
  studio.shortcutsModal.setQuery('volume keyframe');
  assert.equal(canLeaveCalls, 0, 'opening/searching ShortcutsModal must not invoke promptForm.canLeave()');
  studio.shortcutsModal.close();

  // Disabled when promptForm.hasDrafts() returns true (without invoking canLeave())
  hasDraftsValue = true;
  studio.shortcutsModal.open();
  studio.shortcutsModal.setQuery('volume keyframe');
  const formDraftItems = findAll(studio.shortcutsModal.bodyEl, (n) => n.dataset?.commandId === 'add-audio-volume-keyframe');
  assert.equal(formDraftItems.length, 1);
  assert.equal(formDraftItems[0].disabled, true, 'command disabled when promptForm.hasDrafts() is true');
  assert.equal(canLeaveCalls, 0, 'checking hasDrafts() must not invoke promptForm.canLeave()');
  studio.shortcutsModal.close();
  editor.promptForm = origPromptForm;

  // Disabled when own-property promptDraftsReady() override returns false
  const hadOwnDraftsReady = Object.hasOwn(editor, 'promptDraftsReady');
  const origDraftsReady = editor.promptDraftsReady;
  editor.promptDraftsReady = () => false;
  studio.shortcutsModal.open();
  studio.shortcutsModal.setQuery('volume keyframe');
  const draftItems = findAll(studio.shortcutsModal.bodyEl, (n) => n.dataset?.commandId === 'add-audio-volume-keyframe');
  assert.equal(draftItems.length, 1);
  assert.equal(draftItems[0].disabled, true, 'command disabled when promptDraftsReady() is false');
  studio.shortcutsModal.close();
  if (hadOwnDraftsReady) editor.promptDraftsReady = origDraftsReady;
  else delete editor.promptDraftsReady;

  // When Expanded Timeline is active, executing command delegates to expandedTimeline.addAudioKeyframeAtPlayhead with explicit playheadFrame
  let expCalled = null;
  const origExpanded = editor.expandedTimeline;
  editor.expandedTimeline = {
    active: true,
    placePlayhead() {},
    addAudioKeyframeAtPlayhead(slot, opts) {
      expCalled = { slot, playheadFrame: opts?.playheadFrame };
      return true;
    },
  };
  studio.seekTimeline(72); // 3.0 s
  studio.shortcutsModal.open();
  studio.shortcutsModal.setQuery('volume keyframe');
  const expItems = findAll(studio.shortcutsModal.bodyEl, (n) => n.dataset?.commandId === 'add-audio-volume-keyframe');
  assert.equal(expItems.length, 1);
  assert.equal(expItems[0].disabled, false);
  expItems[0].click();
  assert.deepEqual(expCalled, { slot: 'audio1', playheadFrame: 72 }, 'Expanded Timeline receives explicit playheadFrame');
  editor.expandedTimeline = origExpanded;

  // Disabled when editor is read-only
  editor.state.requires = ['future-feature'];
  studio.shortcutsModal.open();
  studio.shortcutsModal.setQuery('volume keyframe');
  const roItems = findAll(studio.shortcutsModal.bodyEl, (n) => n.dataset?.commandId === 'add-audio-volume-keyframe');
  assert.equal(roItems.length, 1);
  assert.equal(roItems[0].disabled, true, 'command disabled in read-only mode');
  studio.shortcutsModal.close();

  studio.giveBack();
  editor.destroy();
});

test('PR #733 review: modifier mode across all 4 presets & Take Compare 1/2/3, shifted ?/< / >, dead keys, prototype safety, and formatActionCombos/skipInModifierMode', async () => {
  const {
    DEFAULT_KEYMAP,
    KEYMAP_PRESET_IDS,
    bindingFromKeyboardEvent,
    findBindingConflicts,
    formatActionCombos,
    formatBindingKeys,
    formatShortcutHint,
    getEffectiveBinding,
    matchesActionShortcut,
    normalizeShortcutPrefs,
    parseKeymapJson,
    sanitizeBinding,
  } = await import('../../web/h3c_shortcuts.mjs');

  // 1) All 4 presets have zero intra-scope conflicts in BOTH single and modifier modes
  for (const mode of ['single', 'modifier']) {
    for (const presetId of KEYMAP_PRESET_IDS) {
      const prefs = normalizeShortcutPrefs({ mode, presetId, overrides: {} });
      for (const action of Object.values(DEFAULT_KEYMAP)) {
        const { binding } = getEffectiveBinding(action.id, prefs);
        if (!binding) continue;
        const conflicts = findBindingConflicts(action.id, binding, prefs, action.scope);
        assert.deepEqual(
          conflicts,
          [],
          `Preset "${presetId}" (${mode} mode) has conflict for "${action.id}" (${action.scope}): ${JSON.stringify(conflicts)}`,
        );
      }
    }
  }

  // 2) Take Compare 1/2/3 and NLE presets match in modifier mode (Alt+Shift with shifted ASCII chars)
  const modDefault = normalizeShortcutPrefs({ mode: 'modifier', presetId: 'h3-default', overrides: {} });
  assert.equal(matchesActionShortcut({ key: '!', code: 'Digit1', altKey: true, shiftKey: true }, 'tcModeSide', modDefault, 'takeCompare'), true);
  assert.equal(matchesActionShortcut({ key: '@', code: 'Digit2', altKey: true, shiftKey: true }, 'tcModeWipe', modDefault, 'takeCompare'), true);
  assert.equal(matchesActionShortcut({ key: '#', code: 'Digit3', altKey: true, shiftKey: true }, 'tcModeFlip', modDefault, 'takeCompare'), true);

  const modResolve = normalizeShortcutPrefs({ mode: 'modifier', presetId: 'davinci-resolve', overrides: {} });
  assert.equal(matchesActionShortcut({ key: 'F', code: 'KeyF', altKey: true, shiftKey: true }, 'matchFrame', modResolve, 'studio'), true);
  assert.equal(matchesActionShortcut({ key: 'R', code: 'KeyR', altKey: true, shiftKey: true }, 'frameCapture', modResolve, 'studio'), true);
  assert.equal(matchesActionShortcut({ key: 'A', code: 'KeyA', altKey: true, shiftKey: true }, 'auditionSeam', modResolve, 'studio'), true);
  assert.equal(matchesActionShortcut({ key: '?', code: 'Slash', altKey: true, shiftKey: true }, 'help', modResolve, 'studio'), true);
  assert.equal(matchesActionShortcut({ key: '?', code: 'Slash', altKey: true, shiftKey: true }, 'auditionSeam', modResolve, 'studio'), false);

  const modPremiere = normalizeShortcutPrefs({ mode: 'modifier', presetId: 'premiere-pro', overrides: {} });
  assert.equal(matchesActionShortcut({ key: 'F', code: 'KeyF', altKey: true, shiftKey: true }, 'matchFrame', modPremiere, 'studio'), true);
  assert.equal(matchesActionShortcut({ key: 'R', code: 'KeyR', altKey: true, shiftKey: true }, 'frameCapture', modPremiere, 'studio'), true);
  assert.equal(matchesActionShortcut({ key: 'M', code: 'KeyM', altKey: true, shiftKey: true }, 'marker', modPremiere, 'studio'), true);
  assert.equal(matchesActionShortcut({ key: 'N', code: 'KeyN', altKey: true, shiftKey: true }, 'nextMarker', modPremiere, 'studio'), true);

  const modFcp = normalizeShortcutPrefs({ mode: 'modifier', presetId: 'final-cut-pro', overrides: {} });
  assert.equal(matchesActionShortcut({ key: ':', code: 'Semicolon', altKey: true, shiftKey: true }, 'prevCut', modFcp, 'studio'), true);
  assert.equal(matchesActionShortcut({ key: '"', code: 'Quote', altKey: true, shiftKey: true }, 'nextCut', modFcp, 'studio'), true);

  // findBindingConflicts detects modifier-mode collisions (e.g. Shift+I vs I in modifier mode)
  const modConflicts = findBindingConflicts('split', { key: 'i', code: 'KeyI', shift: true }, modDefault, 'studio');
  assert.equal(modConflicts.some((c) => c.actionId === 'markIn'), true, 'modifier mode detects Shift+I colliding with markIn (I)');

  // 3) Capturing or sanitizing ?, <, > preserves shift:true + allowUnshiftedExactKey:true so bindings stay live
  for (const [key, code] of [['?', 'Slash'], ['<', 'Comma'], ['>', 'Period']]) {
    const captured = bindingFromKeyboardEvent({ key, code, shiftKey: true });
    assert.equal(captured?.key, key);
    assert.equal(captured?.shift, true, `captured "${key}" preserves shift: true`);
    assert.equal(captured?.allowUnshiftedExactKey, true);
    const prefsWithShifted = normalizeShortcutPrefs({ mode: 'single', presetId: 'h3-default', overrides: { split: captured } });
    assert.equal(matchesActionShortcut({ key, code, shiftKey: true }, 'split', prefsWithShifted, 'studio'), true, `shifted "${key}" matches`);
    assert.equal(matchesActionShortcut({ key, code, shiftKey: false }, 'split', prefsWithShifted, 'studio'), true, `unshifted exact "${key}" matches`);
    assert.deepEqual(formatBindingKeys(captured, 'single').keys, [key], `display suppresses redundant Shift+ for "${key}"`);
  }
  const sanitizedQ = sanitizeBinding({ key: '?', code: 'Slash' });
  assert.equal(sanitizedQ?.shift, true);
  assert.equal(sanitizedQ?.allowUnshiftedExactKey, true);

  // 4) Dead/unidentified keys and unknown multi-char strings are rejected
  for (const badKey of ['Dead', 'Unidentified', 'Process', 'Compose', 'AudioVolumeMute', 'BogusKey']) {
    assert.equal(bindingFromKeyboardEvent({ key: badKey, code: 'KeyA' }), null, `bindingFromKeyboardEvent rejects "${badKey}"`);
    assert.equal(sanitizeBinding({ key: badKey }), undefined, `sanitizeBinding rejects "${badKey}"`);
  }
  assert.equal(bindingFromKeyboardEvent({ key: 'Dead', code: 'KeyE', altKey: true }), null, 'macOS Option+Dead rejected');

  // 5) Prototype-key safety on untrusted JSON & corrupt prefs
  const protoJson = parseKeymapJson(JSON.stringify({
    version: 2,
    presetId: 'h3-default',
    mode: 'single',
    overrides: {
      toString: { key: 'x', code: 'KeyX' },
      constructor: { key: 'y', code: 'KeyY' },
      valueOf: null,
    },
  }));
  assert.equal(protoJson.ok, true);
  assert.deepEqual(protoJson.prefs.overrides, {});
  assert.equal(getEffectiveBinding('toString', protoJson.prefs).source, 'missing');
  assert.equal(getEffectiveBinding('constructor', protoJson.prefs).source, 'missing');
  assert.equal(matchesActionShortcut({ key: 'x', code: 'KeyX' }, 'toString', protoJson.prefs, 'studio'), false);
  assert.equal(formatShortcutHint('constructor', protoJson.prefs), '');

  // 6) commandPalette is non-remappable, altBindings are deduped, and skipInModifierMode hides in modifier mode
  const cmdPalAttempt = normalizeShortcutPrefs({
    mode: 'single',
    presetId: 'h3-default',
    overrides: { commandPalette: { key: 'p', code: 'KeyP', mod: true } },
  });
  assert.equal(cmdPalAttempt.overrides.commandPalette, undefined);
  assert.equal(DEFAULT_KEYMAP.commandPalette.remappable, false);

  const dupRedoPrefs = normalizeShortcutPrefs({
    mode: 'single',
    presetId: 'h3-default',
    overrides: { redo: { key: 'y', code: 'KeyY', mod: true } },
  });
  const redoCombos = formatActionCombos('redo', dupRedoPrefs);
  assert.deepEqual(redoCombos.combos, [['Ctrl', 'Y']], 'duplicate Ctrl+Y altBinding is deduplicated');

  const trackLockModCombos = formatActionCombos('toggleTrackLock', modDefault);
  assert.deepEqual(trackLockModCombos.combos, [['Alt', 'L']], 'Alt+Shift+L altBinding hidden in modifier mode');
  assert.equal(formatBindingKeys({ key: 'l', code: 'KeyL', alt: true, shift: true, skipInModifierMode: true }, 'modifier').disabled, true);
});

test('PR #733 review: undo/redo independence, searchTimeline editable guard, Space pass-through decoupling, full 16-action takeCompare dispatch, tooltip propagation, and capture cancel', async () => {
  setupStudioDom();
  const store = new Map();
  globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
  };
  const [{ Studio }, { TimelineEditor }, { ComparePlayer }] = await Promise.all([
    import('../../web/h3c_studio.mjs'),
    import('../../web/h3c_timeline_editor.mjs'),
    import('../../web/h3c_compare_player.mjs'),
  ]);

  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 72, exact: true, cut: true, prompt: 'Clip 1.', seed: 1 },
      { id: 'b', frames: 72, exact: true, cut: true, prompt: 'Clip 2.', seed: 2 },
    ],
  };
  let undoCalls = 0;
  let redoCalls = 0;
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 39,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (f) => `/view?filename=${f.filename}`,
    changed() {},
    undoStep() {},
    undo() { undoCalls += 1; },
    redo() { redoCalls += 1; },
    history: { canUndo: true, canRedo: true, entries: [], index: 0, endGroup() {} },
    watch: () => ({ running: false, preview: null }),
    runningBox: () => null,
    title: () => 'Review Test',
    titleOf: (id) => id,
    savedBar: document.createElement('span'),
  };
  const editor = new TimelineEditor(host);
  host.editor = editor;
  const studio = new Studio();
  studio.host = host;
  studio.root.hidden = false;
  document.body.append(studio.root);
  studio.borrow();
  studio.refresh();

  try {
    // 1) Customizing undo leaves default redo intact, and Ctrl+Z can be bound to another action (split)
    let splitCalls = 0;
    studio.splitAtPlayhead = () => { splitCalls += 1; };
    studio.setShortcutOverride('undo', { key: 'u', code: 'KeyU', mod: true }, { announce: false });
    studio.setShortcutOverride('split', { key: 'z', code: 'KeyZ', mod: true }, { announce: false });

    studio.key(makeKeyEvent('y', studio.root, { ctrlKey: true, code: 'KeyY' }));
    assert.equal(redoCalls, 1, 'default Ctrl+Y redo still works when only undo is customized');
    studio.key(makeKeyEvent('u', studio.root, { ctrlKey: true, code: 'KeyU' }));
    assert.equal(undoCalls, 1, 'custom Ctrl+U undo fires');
    studio.key(makeKeyEvent('z', studio.root, { ctrlKey: true, code: 'KeyZ' }));
    assert.equal(splitCalls, 1, 'Ctrl+Z fires remapped split instead of being swallowed by early return');

    // Inside editable input, Ctrl+Z stops propagation and does NOT fire remapped split
    const textInput = document.createElement('input');
    textInput.type = 'text';
    studio.root.append(textInput);
    const editCtrlZ = makeKeyEvent('z', textInput, { ctrlKey: true, code: 'KeyZ' });
    studio.key(editCtrlZ);
    assert.equal(splitCalls, 1, 'Ctrl+Z inside editable input does not fire remapped split');
    assert.equal(editCtrlZ._stopped, true, 'Ctrl+Z inside editable input still stops propagation');

    // 2) Remapped single-key searchTimeline does NOT fire while typing in editable input
    let searchFocused = 0;
    const origFocusSearch = editor.timelineIndex.focusSearch.bind(editor.timelineIndex);
    editor.timelineIndex.focusSearch = () => { searchFocused += 1; };
    studio.setShortcutOverride('searchTimeline', { key: '/', code: 'Slash' }, { announce: false });
    studio.key(makeKeyEvent('/', textInput, { code: 'Slash' }));
    assert.equal(searchFocused, 0, 'remapped plain-key searchTimeline must not steal focus from editable input');
    studio.key(makeKeyEvent('/', studio.root, { code: 'Slash' }));
    assert.equal(searchFocused, 1, 'remapped plain-key searchTimeline fires outside editable input');
    editor.timelineIndex.focusSearch = origFocusSearch;

    // 3) Native Space pass-through is coupled to unmodified Space, not togglePlayback
    const btn = document.createElement('button');
    studio.root.append(btn);
    studio.setShortcutOverride('split', { key: ' ', code: 'Space' }, { announce: false });
    studio.setShortcutOverride('togglePlayback', { key: 'Enter', code: 'Enter' }, { announce: false });
    let playCalls = 0;
    studio.togglePlayback = () => { playCalls += 1; };
    const spaceOnBtn = makeKeyEvent(' ', btn, { code: 'Space' });
    studio.key(spaceOnBtn);
    assert.equal(splitCalls, 1, 'Space on native button passes through even when split is bound to Space');
    assert.equal(spaceOnBtn.defaultPrevented, false);
    studio.key(makeKeyEvent('Enter', btn, { code: 'Enter' }));
    assert.equal(playCalls, 1, 'togglePlayback remapped to Enter is not blocked by shouldNativeSpacePassThrough');

    // Reset overrides before testing compare & tooltips
    studio.resetShortcutsToPreset({ announce: false });

    // 4) Tooltip propagation to Compact Inspector, Expanded Timeline, Transport Clear Range, and ComparePlayer
    studio.setShortcutPreset('premiere-pro', { announce: false });
    assert.match(studio.transport.clearRangeButton.title, /Ctrl\+Shift\+X/, 'clearRangeButton tooltip updates for Premiere Pro');
    assert.match(editor.clipEnabledRow.title, /Shift\+E/, 'Compact Inspector tooltip updates for Premiere Pro');
    if (editor.expandedTimeline?._ctxDisableBtn) {
      assert.match(editor.expandedTimeline._ctxDisableBtn.title, /Shift\+E/, 'Expanded Timeline disable button tooltip updates for Premiere Pro');
    }

    const cmp = new ComparePlayer({
      srcA: 'a.mp4',
      srcB: 'b.mp4',
      leadIn: { available: true, url: 'prev.mp4', durationSec: 1.0, clipNumber: 1 },
      shortcutPrefs: studio.getShortcutPrefs(),
    });
    studio.comparePlayer = cmp;
    studio.setShortcutOverride('tcSwapAB', { key: 'w', code: 'KeyW' }, { announce: false });
    studio.setShortcutOverride('tcToggleMute', { key: 'u', code: 'KeyU' }, { announce: false });
    studio.setShortcutOverride('tcTogglePlay', { key: 'k', code: 'KeyK' }, { announce: false });
    assert.match(cmp.swapButton.title, /\(W\)/, 'ComparePlayer swapButton tooltip updates on override');
    assert.match(cmp.audioMuteButton.title, /\(U\)/, 'ComparePlayer audioMuteButton tooltip updates on override');
    assert.match(cmp.playButton.title, /\(K\)/, 'ComparePlayer playButton tooltip updates on override');

    // 5) All 16 takeCompare actions dispatch through studio.key() in compare view before studio scope
    studio.resetShortcutsToPreset({ announce: false });
    studio.setShortcutPreset('h3-default', { announce: false });
    studio.view = 'compare';
    studio.focusPage = null;
    const calls = [];
    studio.togglePlayback = () => calls.push('tcTogglePlay');
    studio.stepFrames = (n) => calls.push(`step:${n}`);
    studio.toggleLoop = () => calls.push('tcToggleLoop');
    studio.shuttle = (dir) => calls.push(`shuttle:${dir}`);
    editor.setRangeIn = () => calls.push('tcMarkIn');
    editor.setRangeOut = () => calls.push('tcMarkOut');
    editor.clearRange = () => calls.push('tcClearRange');
    cmp.setLayout = (l) => calls.push(`layout:${l}`);
    cmp.flipAB = () => calls.push('tcFlipAB');
    cmp.toggleSwap = () => calls.push('tcSwapAB');
    cmp.toggleLeadIn = () => calls.push('tcToggleLeadIn');
    cmp.setAudioSource = (s) => calls.push(`audio:${s}`);

    // L triggers tcToggleLoop (NOT studio shuttleForward!)
    studio.key(makeKeyEvent('l', studio.root, { code: 'KeyL' }));
    studio.key(makeKeyEvent(' ', studio.root, { code: 'Space' }));
    studio.key(makeKeyEvent(',', studio.root, { code: 'Comma' }));
    studio.key(makeKeyEvent('.', studio.root, { code: 'Period' }));
    studio.key(makeKeyEvent('<', studio.root, { shiftKey: true, code: 'Comma' }));
    studio.key(makeKeyEvent('>', studio.root, { shiftKey: true, code: 'Period' }));
    studio.key(makeKeyEvent('1', studio.root, { code: 'Digit1' }));
    studio.key(makeKeyEvent('2', studio.root, { code: 'Digit2' }));
    studio.key(makeKeyEvent('3', studio.root, { code: 'Digit3' }));
    studio.key(makeKeyEvent('f', studio.root, { code: 'KeyF' }));
    studio.key(makeKeyEvent('s', studio.root, { code: 'KeyS' }));
    studio.key(makeKeyEvent('p', studio.root, { code: 'KeyP' }));
    studio.key(makeKeyEvent('m', studio.root, { code: 'KeyM' }));
    studio.key(makeKeyEvent('i', studio.root, { code: 'KeyI' }));
    studio.key(makeKeyEvent('o', studio.root, { code: 'KeyO' }));
    studio.key(makeKeyEvent('x', studio.root, { altKey: true, code: 'KeyX' }));

    assert.deepEqual(calls, [
      'tcToggleLoop',
      'tcTogglePlay',
      'step:-1',
      'step:1',
      'step:-17',
      'step:17',
      'layout:side-by-side',
      'layout:wipe',
      'layout:flip',
      'tcFlipAB',
      'tcSwapAB',
      'tcToggleLeadIn',
      'audio:mute',
      'tcMarkIn',
      'tcMarkOut',
      'tcClearRange',
    ]);

    // Help (?) still opens ShortcutsModal while in compare view
    studio.key(makeKeyEvent('?', studio.root, { shiftKey: true, code: 'Slash' }));
    assert.equal(studio.shortcutsModal.isOpen, true, 'help (?) stays active in compare view');

    // 6) Clicking empty dialog space or focusing searchInput cancels active key capture
    const modal = studio.shortcutsModal;
    assert.equal(modal.startCapture('split'), true);
    assert.equal(modal.isCapturing(), true);
    modal.searchInput.dispatchEvent({ type: 'focus', target: modal.searchInput });
    assert.equal(modal.isCapturing(), false, 'focusing searchInput cancels capture');

    assert.equal(modal.startCapture('split'), true);
    assert.equal(modal.isCapturing(), true);
    modal.dialog.dispatchEvent({ type: 'click', target: modal.bodyEl, preventDefault() {}, stopPropagation() {} });
    assert.equal(modal.isCapturing(), false, 'clicking empty modal space cancels capture');
    modal.close();
    cmp.destroy();
  } finally {
    studio.giveBack();
    editor.destroy();
  }
});

test('PR #733 Round 2 review: takeCompare beats Ctrl+K/F/Z/Y, Space pass-through guards all actions, custom Ctrl+Y beats default redo, and getShortcutPrefs is memoized', async () => {
  setupStudioDom();
  const store = new Map();
  globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
  };
  const [{ Studio }, { TimelineEditor }, { ComparePlayer }] = await Promise.all([
    import('../../web/h3c_studio.mjs'),
    import('../../web/h3c_timeline_editor.mjs'),
    import('../../web/h3c_compare_player.mjs'),
  ]);

  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 72, exact: true, cut: true, prompt: 'Clip 1.', seed: 1 },
    ],
  };
  const events = [];
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 39,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (f) => `/view?filename=${f.filename}`,
    changed() {},
    undoStep() {},
    undo() { events.push('undo'); },
    redo() { events.push('redo'); },
    history: { canUndo: true, canRedo: true, entries: [], index: 0, endGroup() {} },
    watch: () => ({ running: false, preview: null }),
    runningBox: () => null,
    title: () => 'Round 2 Test',
    titleOf: (id) => id,
    savedBar: document.createElement('span'),
  };
  const editor = new TimelineEditor(host);
  host.editor = editor;
  const studio = new Studio();
  studio.host = host;
  studio.root.hidden = false;
  document.body.append(studio.root);
  studio.borrow();
  studio.refresh();

  try {
    // 1) Studio.getShortcutPrefs() is memoized and avoids redundant StageTransport label rewrites
    const prefsA = studio.getShortcutPrefs();
    const prefsB = studio.getShortcutPrefs();
    assert.strictEqual(prefsA, prefsB, 'getShortcutPrefs returns the same memoized object across calls');
    let transportSetCalls = 0;
    const origSetPrefs = studio.transport.setShortcutPrefs.bind(studio.transport);
    studio.transport.setShortcutPrefs = (p) => {
      transportSetCalls += 1;
      return origSetPrefs(p);
    };
    studio.transport.update({ frame: 1, shortcutPrefs: studio.getShortcutPrefs() });
    studio.transport.update({ frame: 2, shortcutPrefs: studio.getShortcutPrefs() });
    assert.equal(transportSetCalls, 0, 'StageTransport.update skips setShortcutPrefs when prefs reference is unchanged');
    studio.setShortcutPreset('davinci-resolve', { announce: false });
    assert.ok(transportSetCalls >= 1, 'StageTransport updates when shortcutPrefs actually changes');
    studio.transport.setShortcutPrefs = origSetPrefs;
    studio.setShortcutPreset('h3-default', { announce: false });

    // 2) Cross-scope remaps in takeCompare (Ctrl+K, Ctrl+F, Ctrl+Z, Ctrl+Y) beat Studio scope
    const cmp = new ComparePlayer({
      srcA: 'a.mp4',
      srcB: 'b.mp4',
      shortcutPrefs: studio.getShortcutPrefs(),
    });
    cmp.flipAB = () => events.push('tcFlipAB');
    cmp.toggleSwap = () => events.push('tcSwapAB');
    cmp.toggleLeadIn = () => events.push('tcToggleLeadIn');
    cmp.setAudioSource = (s) => events.push(`tcAudio:${s}`);
    studio.comparePlayer = cmp;
    studio.view = 'compare';
    studio.focusPage = null;

    editor.timelineIndex.focusSearch = () => events.push('searchTimeline');
    studio.openLibrary = () => events.push('openProjectLibrary');

    studio.setShortcutOverride('tcFlipAB', { key: 'k', code: 'KeyK', mod: true }, { announce: false });
    studio.setShortcutOverride('tcSwapAB', { key: 'f', code: 'KeyF', mod: true }, { announce: false });
    studio.setShortcutOverride('tcToggleLeadIn', { key: 'z', code: 'KeyZ', mod: true }, { announce: false });
    studio.setShortcutOverride('tcToggleMute', { key: 'y', code: 'KeyY', mod: true }, { announce: false });

    studio.key(makeKeyEvent('k', studio.root, { ctrlKey: true, code: 'KeyK' }));
    studio.key(makeKeyEvent('f', studio.root, { ctrlKey: true, code: 'KeyF' }));
    studio.key(makeKeyEvent('z', studio.root, { ctrlKey: true, code: 'KeyZ' }));
    studio.key(makeKeyEvent('y', studio.root, { ctrlKey: true, code: 'KeyY' }));
    assert.deepEqual(events, ['tcFlipAB', 'tcSwapAB', 'tcToggleLeadIn', 'tcAudio:mute']);

    // 3) Binding searchTimeline, openProjectLibrary, undo, or redo to bare Space still honors shouldNativeSpacePassThrough
    studio.view = 'viewer';
    studio.comparePlayer = null;
    events.length = 0;
    const btn = document.createElement('button');
    studio.root.append(btn);
    for (const actionId of ['searchTimeline', 'openProjectLibrary', 'undo', 'redo']) {
      studio.resetShortcutsToPreset({ announce: false });
      studio.setShortcutOverride(actionId, { key: ' ', code: 'Space' }, { announce: false });
      const spaceEvt = makeKeyEvent(' ', btn, { code: 'Space' });
      studio.key(spaceEvt);
      assert.equal(spaceEvt.defaultPrevented, false, `Space on button passes through when ${actionId} is bound to Space`);
      assert.equal(events.length, 0, `${actionId} bound to Space does not fire on native button`);
    }

    // 4) Custom Ctrl+Y bindings (undo or another studio action like split) are not shadowed by default redo's Ctrl+Y fallback
    studio.resetShortcutsToPreset({ announce: false });
    studio.splitAtPlayhead = () => events.push('split');
    studio.setShortcutOverride('undo', { key: 'y', code: 'KeyY', mod: true }, { announce: false });
    studio.key(makeKeyEvent('y', studio.root, { ctrlKey: true, code: 'KeyY' }));
    assert.deepEqual(events, ['undo'], 'custom Ctrl+Y undo fires ahead of default redo historyShortcut fallback');

    events.length = 0;
    studio.resetShortcutsToPreset({ announce: false });
    studio.setShortcutOverride('split', { key: 'y', code: 'KeyY', mod: true }, { announce: false });
    studio.key(makeKeyEvent('y', studio.root, { ctrlKey: true, code: 'KeyY' }));
    assert.deepEqual(events, ['split'], 'custom Ctrl+Y split fires instead of being shadowed by default redo altBinding');

    // Default Ctrl+Shift+Z redo still works when split claims Ctrl+Y
    events.length = 0;
    studio.key(makeKeyEvent('z', studio.root, { ctrlKey: true, shiftKey: true, code: 'KeyZ' }));
    assert.deepEqual(events, ['redo'], 'default Ctrl+Shift+Z redo still works when another action claims Ctrl+Y');

    cmp.destroy();
  } finally {
    studio.giveBack();
    editor.destroy();
  }
});

test('Registry-to-Command Palette parity: every studio DEFAULT_KEYMAP action has an executable palette command, zero default conflicts across presets/modes, and preserves legacy user overrides', async () => {
  const [
    {
      DEFAULT_KEYMAP,
      KEYMAP_PRESETS,
      SHORTCUTS_PREFS_KEY,
      findBindingConflicts,
      formatActionCombos,
      getEffectiveBinding,
      loadShortcutPrefs,
    },
    { buildStudioCommands },
  ] = await Promise.all([
    import('../../web/h3c_shortcuts.mjs'),
    import('../../web/h3c_shortcuts_modal.mjs'),
  ]);

  const studioActions = Object.values(DEFAULT_KEYMAP).filter((entry) => entry.scope === 'studio');
  const commands = buildStudioCommands(null);
  const byAction = new Map(commands.filter((cmd) => cmd.action).map((cmd) => [cmd.action, cmd]));

  const expectedNewActions = [
    'toggleVideoScopes',
    'openColorGrading',
    'toggleColorBypass',
    'copyColorGrade',
    'pasteColorGrade',
    'resetColorGrade',
    'toggleMediaPool',
    'toggleGenerationHistory',
    'toggleChecklist',
    'toggleTrimMode',
    'toggleTrackLock',
  ];
  for (const actionId of expectedNewActions) {
    assert.ok(DEFAULT_KEYMAP[actionId], `DEFAULT_KEYMAP registers ${actionId}`);
    assert.equal(DEFAULT_KEYMAP[actionId].remappable, true, `${actionId} is remappable`);
  }

  // Parity assertion: fails if any studio-scoped DEFAULT_KEYMAP action lacks a Command Palette entry
  const missing = [];
  for (const entry of studioActions) {
    const cmd = byAction.get(entry.id);
    if (!cmd) {
      missing.push(entry.id);
      continue;
    }
    assert.equal(typeof cmd.run, 'function', `Command Palette entry for "${entry.id}" has an executable run() handler`);
    assert.ok(String(cmd.label || '').trim().length > 0, `Command Palette entry for "${entry.id}" has a non-empty label`);
    assert.ok(String(cmd.description || '').trim().length > 0, `Command Palette entry for "${entry.id}" has a non-empty description`);
    assert.deepEqual(
      cmd.shortcuts,
      formatActionCombos(entry.id, 'single').combos,
      `Command Palette entry for "${entry.id}" exposes live default shortcut hints`,
    );
  }
  assert.deepEqual(missing, [], `Every studio-scoped DEFAULT_KEYMAP action must appear in buildStudioCommands() (missing: ${missing.join(', ')})`);

  // Zero intra-scope conflicts across all built-in presets in both 'single' and 'modifier' modes
  for (const presetId of Object.keys(KEYMAP_PRESETS)) {
    for (const mode of ['single', 'modifier']) {
      const prefs = { version: 2, presetId, mode, overrides: {} };
      for (const entry of studioActions) {
        const { binding } = getEffectiveBinding(entry.id, prefs);
        if (!binding) continue;
        const conflicts = findBindingConflicts(entry.id, binding, prefs, 'studio');
        assert.deepEqual(
          conflicts,
          [],
          `Zero conflicts for ${entry.id} in preset="${presetId}" mode="${mode}" (got: ${conflicts.map((c) => c.actionId).join(', ')})`,
        );
      }
    }
  }

  // Existing user-customized keybindings under h3cx-shortcuts-prefs migrate cleanly without resetting overrides
  const legacyStorage = {
    getItem: (k) => (k === SHORTCUTS_PREFS_KEY
      ? JSON.stringify({
        version: 2,
        mode: 'single',
        presetId: 'davinci-resolve',
        overrides: {
          split: { key: 'x', code: 'KeyX' },
          markIn: { key: 'q', code: 'KeyQ' },
        },
      })
      : null),
  };
  const migrated = loadShortcutPrefs(legacyStorage);
  assert.equal(migrated.presetId, 'davinci-resolve');
  assert.equal(migrated.overrides.split?.key, 'x', 'existing split override preserved');
  assert.equal(migrated.overrides.markIn?.key, 'q', 'existing markIn override preserved');
  assert.equal(getEffectiveBinding('toggleVideoScopes', migrated).binding?.key, 'w', 'new action gets default binding alongside legacy overrides');
});

test('Command Palette search, dynamic state labels, guardrails, and top-bar Undo History vs Generation History labels', async () => {
  setupStudioDom();
  const store = new Map();
  globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
  };
  const [{ Studio }, { TimelineEditor }, { buildStudioCommands, filterStudioCommands }] = await Promise.all([
    import('../../web/h3c_studio.mjs'),
    import('../../web/h3c_timeline_editor.mjs'),
    import('../../web/h3c_shortcuts_modal.mjs'),
  ]);

  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 72, exact: true, cut: true, prompt: 'Clip 1.', seed: 1, track: 'V1' },
      { id: 'b', frames: 72, exact: true, cut: true, prompt: 'Clip 2.', seed: 2, track: 'V1' },
    ],
    tracks: [
      { id: 'V1', kind: 'video', name: 'V1', locked: false, muted: false },
    ],
  };
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 39,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (f) => `/view?filename=${f.filename}`,
    changed() {},
    undoStep() {},
    undo() {},
    redo() {},
    history: { canUndo: true, canRedo: true, entries: [{ label: 'Initial', time: Date.now() }], index: 0, endGroup() {} },
    watch: () => ({ running: false, preview: null }),
    runningBox: () => null,
    title: () => 'Unified Palette Test',
    titleOf: (id) => id,
    savedBar: document.createElement('span'),
  };
  const editor = new TimelineEditor(host);
  host.editor = editor;
  const studio = new Studio();
  studio.host = host;
  studio.root.hidden = false;
  document.body.append(studio.root);
  studio.borrow();
  studio.refresh();

  try {
    // 1) Top-bar clarity: Undo History in projectActions and Generation History in paneToggles
    assert.ok(studio.projectActions.contains(studio.historyButton), 'Undo History button lives in projectActions');
    assert.ok(studio.paneToggles.contains(studio.genHistoryToggle), 'Generation History toggle lives in paneToggles');
    assert.equal(studio.historyButton.getAttribute('aria-label'), 'Undo History');
    assert.equal(studio.historyButton.title, 'Undo History');
    assert.equal(studio.genHistoryToggle.getAttribute('aria-label'), 'Generation History');
    assert.equal(studio.genHistoryToggle.title, 'Generation History');
    assert.equal(studio.historyDialog.getAttribute('aria-label'), 'Undo History');
    const historyTitleEl = studio.historyDialog.querySelector('.h3c-dialog-title');
    assert.equal(historyTitleEl?.textContent, 'Undo History');

    // Mock SequencePlayer scopes API
    let scopesOpen = false;
    studio.sequencePlayer = {
      get scopesOpen() { return scopesOpen; },
      toggleScopes() { scopesOpen = !scopesOpen; return scopesOpen; },
    };

    // Enable Expanded Timeline so Trim Mode is executable
    editor.expandedTimeline.active = true;

    const findBest = (query) => {
      const cmds = buildStudioCommands(studio);
      const { items, bestId } = filterStudioCommands(cmds, query);
      return { cmds, items, best: items.find((i) => i.command.id === bestId) ?? null };
    };

    // 2) Searching for each required term returns the matching executable command
    for (const [query, expectedId] of [
      ['Trim Mode', 'toggle-trim-mode'],
      ['Video Scopes', 'toggle-video-scopes'],
      ['Color Grading', 'open-color-grading'],
      ['Bypass', 'toggle-color-bypass'],
      ['Media Pool', 'toggle-media-pool'],
      ['Generation History', 'toggle-generation-history'],
      ['Checklist', 'toggle-checklist'],
      ['Undo History', 'open-history'],
    ]) {
      const { best } = findBest(query);
      assert.equal(best?.command.id, expectedId, `Searching "${query}" selects "${expectedId}"`);
      assert.equal(best?.enabled, true, `"${expectedId}" is enabled`);
    }

    // Legacy keywords 'history' and 'timeline' still find Undo History
    const histSearch = findBest('timeline history');
    assert.ok(histSearch.items.some((i) => i.command.id === 'open-history'), 'searching "timeline history" still matches open-history');

    // 3) Dynamic state labels & execution
    const scopesBefore = findBest('Video Scopes').best;
    assert.match(scopesBefore.command.label, /Show Video Scopes/);
    scopesBefore.command.run(studio);
    assert.equal(scopesOpen, true);
    assert.match(findBest('Video Scopes').best.command.label, /Hide Video Scopes \(Open\)/);

    const trimBefore = findBest('Trim Mode').best;
    assert.match(trimBefore.command.label, /Enable Trim Mode/);
    trimBefore.command.run(studio);
    assert.equal(editor.expandedTimeline.isTrimMode(), true);
    assert.match(findBest('Trim Mode').best.command.label, /Disable Trim Mode/);

    const mediaBefore = findBest('Media Pool').best;
    const prevMediaOpen = Boolean(studio.mediaPoolVisible);
    mediaBefore.command.run(studio);
    assert.equal(studio.mediaPoolVisible, !prevMediaOpen);
    assert.match(
      findBest('Media Pool').best.command.label,
      studio.mediaPoolVisible ? /Hide Media Pool \(Open\)/ : /Show Media Pool/,
    );

    const genHistBefore = findBest('Generation History').best;
    assert.match(genHistBefore.command.label, /Show Generation History/);
    genHistBefore.command.run(studio);
    assert.equal(studio.genHistoryDrawer.isOpen, true);
    assert.match(findBest('Generation History').best.command.label, /Hide Generation History \(Open\)/);
    studio.genHistoryDrawer.close({ restoreFocus: false });

    const checklistBefore = findBest('Checklist').best;
    const wasChecklistHidden = Boolean(studio.onboardingChecklistEl.hidden);
    checklistBefore.command.run(studio);
    assert.equal(studio.onboardingChecklistEl.hidden, !wasChecklistHidden);

    // 4) Guardrails: Trim Mode disabled outside Expanded Timeline and on read-only timelines
    editor.expandedTimeline.active = false;
    const trimCollapsed = buildStudioCommands(studio).find((c) => c.id === 'toggle-trim-mode');
    assert.equal(trimCollapsed.isEnabled(), false, 'toggleTrimMode disabled outside Expanded Timeline');

    editor.expandedTimeline.active = true;
    editor.state.requires = ['future-feature-v99'];
    assert.equal(
      buildStudioCommands(studio).find((c) => c.id === 'toggle-trim-mode').isEnabled(),
      false,
      'toggleTrimMode disabled on read-only timeline',
    );

    // Color mutation commands disabled on read-only timelines
    for (const cmdId of ['toggle-color-bypass', 'paste-color-grade', 'reset-color-grade']) {
      assert.equal(
        buildStudioCommands(studio).find((c) => c.id === cmdId).isEnabled(),
        false,
        `${cmdId} disabled on read-only timeline`,
      );
    }

    // Color mutation commands disabled on locked tracks
    delete editor.state.requires;
    editor.colorInspector.copyCurrentGrade();
    editor.state.tracks[0].locked = true;
    for (const cmdId of ['toggle-color-bypass', 'paste-color-grade', 'reset-color-grade']) {
      assert.equal(
        buildStudioCommands(studio).find((c) => c.id === cmdId).isEnabled(),
        false,
        `${cmdId} disabled on locked track`,
      );
    }
    editor.state.tracks[0].locked = false;
    assert.equal(
      buildStudioCommands(studio).find((c) => c.id === 'paste-color-grade').isEnabled(),
      true,
      'paste-color-grade enabled when writable, unlocked, and grade copied',
    );
    editor.expandedTimeline.active = false;
  } finally {
    studio.giveBack();
    editor.destroy();
  }
});

test('Keyboard shortcuts for Video Scopes, Color Grading, and workspace drawers work in single/modifier modes and stay off in off mode & editable fields', async () => {
  setupStudioDom();
  const store = new Map();
  globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
  };
  const [{ Studio }, { TimelineEditor }] = await Promise.all([
    import('../../web/h3c_studio.mjs'),
    import('../../web/h3c_timeline_editor.mjs'),
  ]);

  const doc = {
    version: 1,
    boxes: [
      { id: 'a', frames: 72, exact: true, cut: true, prompt: 'Clip 1.', seed: 1, track: 'V1' },
    ],
    tracks: [
      { id: 'V1', kind: 'video', name: 'V1', locked: false, muted: false },
    ],
  };
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 39,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (f) => `/view?filename=${f.filename}`,
    changed() {},
    undoStep() {},
    undo() {},
    redo() {},
    history: { canUndo: true, canRedo: true, entries: [], index: 0, endGroup() {} },
    watch: () => ({ running: false, preview: null }),
    runningBox: () => null,
    title: () => 'Shortcut Dispatch Test',
    titleOf: (id) => id,
    savedBar: document.createElement('span'),
  };
  const editor = new TimelineEditor(host);
  host.editor = editor;
  const studio = new Studio();
  studio.host = host;
  studio.root.hidden = false;
  document.body.append(studio.root);
  studio.borrow();
  studio.refresh();

  try {
    const calls = [];
    studio.sequencePlayer = {
      scopesOpen: false,
      toggleScopes() { this.scopesOpen = !this.scopesOpen; calls.push('toggleVideoScopes'); return this.scopesOpen; },
    };
    const origSetTab = editor.setTab.bind(editor);
    editor.setTab = (key, opts) => { if (key === 'color') calls.push('openColorGrading'); return origSetTab(key, opts); };
    const origToggleBypass = editor.colorInspector._toggleBypass.bind(editor.colorInspector);
    editor.colorInspector._toggleBypass = () => { calls.push('toggleColorBypass'); return origToggleBypass(); };
    const origCopy = editor.colorInspector.copyCurrentGrade.bind(editor.colorInspector);
    editor.colorInspector.copyCurrentGrade = () => { calls.push('copyColorGrade'); return origCopy(); };
    const origPaste = editor.colorInspector.pasteCopiedGrade.bind(editor.colorInspector);
    editor.colorInspector.pasteCopiedGrade = () => { calls.push('pasteColorGrade'); return origPaste(); };
    const origReset = editor.colorInspector.resetCurrentGrade.bind(editor.colorInspector);
    editor.colorInspector.resetCurrentGrade = () => { calls.push('resetColorGrade'); return origReset(); };
    const origMediaPool = studio.setMediaPoolVisible.bind(studio);
    studio.setMediaPoolVisible = (v, opts) => { calls.push('toggleMediaPool'); return origMediaPool(v, opts); };
    const origGenHistory = studio.toggleGenerationHistory.bind(studio);
    studio.toggleGenerationHistory = () => {
      calls.push('toggleGenerationHistory');
      const res = origGenHistory();
      // Close drawer after recording toggle so its search input does not steal focus for subsequent shortcut tests.
      studio.genHistoryDrawer?.close({ restoreFocus: false });
      studio.root?.focus?.();
      return res;
    };
    const origChecklist = studio.toggleOnboardingChecklistVisibility.bind(studio);
    studio.toggleOnboardingChecklistVisibility = () => { calls.push('toggleChecklist'); return origChecklist(); };

    const singleEvents = [
      () => makeKeyEvent('w', studio.root, { code: 'KeyW' }),
      () => makeKeyEvent('C', studio.root, { shiftKey: true, code: 'KeyC' }),
      () => makeKeyEvent('B', studio.root, { shiftKey: true, code: 'KeyB' }),
      () => makeKeyEvent('Y', studio.root, { shiftKey: true, code: 'KeyY' }),
      () => makeKeyEvent('V', studio.root, { shiftKey: true, code: 'KeyV' }),
      () => makeKeyEvent('R', studio.root, { shiftKey: true, code: 'KeyR' }),
      () => makeKeyEvent('P', studio.root, { shiftKey: true, code: 'KeyP' }),
      () => makeKeyEvent('H', studio.root, { shiftKey: true, code: 'KeyH' }),
      () => makeKeyEvent('O', studio.root, { shiftKey: true, code: 'KeyO' }),
    ];
    const modifierEvents = [
      () => makeKeyEvent('W', studio.root, { altKey: true, shiftKey: true, code: 'KeyW' }),
      () => makeKeyEvent('!', studio.root, { altKey: true, shiftKey: true, code: 'Digit1' }),
      () => makeKeyEvent('@', studio.root, { altKey: true, shiftKey: true, code: 'Digit2' }),
      () => makeKeyEvent('#', studio.root, { altKey: true, shiftKey: true, code: 'Digit3' }),
      () => makeKeyEvent('$', studio.root, { altKey: true, shiftKey: true, code: 'Digit4' }),
      () => makeKeyEvent('%', studio.root, { altKey: true, shiftKey: true, code: 'Digit5' }),
      () => makeKeyEvent('Q', studio.root, { altKey: true, shiftKey: true, code: 'KeyQ' }),
      () => makeKeyEvent('H', studio.root, { altKey: true, shiftKey: true, code: 'KeyH' }),
      () => makeKeyEvent('Z', studio.root, { altKey: true, shiftKey: true, code: 'KeyZ' }),
    ];
    const expectedOrder = [
      'toggleVideoScopes',
      'openColorGrading',
      'toggleColorBypass',
      'copyColorGrade',
      'pasteColorGrade',
      'resetColorGrade',
      'toggleMediaPool',
      'toggleGenerationHistory',
      'toggleChecklist',
    ];

    // 1) 'single' mode
    studio.setShortcutMode('single', { announce: false });
    calls.length = 0;
    for (const makeEvt of singleEvents) studio.key(makeEvt());
    assert.deepEqual(calls, expectedOrder, 'all 9 default shortcuts fire in single mode');
    studio.genHistoryDrawer?.close({ restoreFocus: false });

    // 2) 'modifier' mode
    studio.setShortcutMode('modifier', { announce: false });
    calls.length = 0;
    for (const makeEvt of singleEvents) studio.key(makeEvt());
    assert.deepEqual(calls, [], 'single-mode keys do not fire in modifier mode');
    for (const makeEvt of modifierEvents) studio.key(makeEvt());
    assert.deepEqual(calls, expectedOrder, 'all 9 default shortcuts fire in modifier mode');
    studio.genHistoryDrawer?.close({ restoreFocus: false });

    // 3) 'off' mode
    studio.setShortcutMode('off', { announce: false });
    calls.length = 0;
    for (const makeEvt of singleEvents) studio.key(makeEvt());
    for (const makeEvt of modifierEvents) studio.key(makeEvt());
    assert.deepEqual(calls, [], 'none of the 9 character shortcuts fire in off mode');

    // 4) Editable field guard in 'single' mode
    studio.setShortcutMode('single', { announce: false });
    const textInput = document.createElement('input');
    textInput.type = 'text';
    studio.root.append(textInput);
    calls.length = 0;
    for (const makeEvt of singleEvents) {
      const evt = makeEvt();
      evt.target = textInput;
      studio.key(evt);
    }
    assert.deepEqual(calls, [], 'none of the 9 shortcuts fire inside editable fields');

    // 5) Locked track blocks color grade mutation shortcuts
    editor.colorInspector.copyCurrentGrade();
    editor.state.tracks[0].locked = true;
    calls.length = 0;
    studio.key(makeKeyEvent('B', studio.root, { shiftKey: true, code: 'KeyB' }));
    studio.key(makeKeyEvent('V', studio.root, { shiftKey: true, code: 'KeyV' }));
    studio.key(makeKeyEvent('R', studio.root, { shiftKey: true, code: 'KeyR' }));
    assert.deepEqual(calls, [], 'color mutation shortcuts do not fire on locked track');
  } finally {
    studio.giveBack();
    editor.destroy();
  }
});

