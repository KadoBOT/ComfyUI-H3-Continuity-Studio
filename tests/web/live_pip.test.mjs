import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom, findAll } from './fake_dom.mjs';
import { Studio } from '../../web/h3c_studio.mjs';

function setupStudioDom({ width = 1440, height = 900 } = {}) {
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
  proto.getBoundingClientRect = function getBoundingClientRect() {
    if (this.classList?.contains?.('h3cx-studio')) {
      return { left: 0, top: 0, right: width, bottom: height, width, height };
    }
    if (this.classList?.contains?.('h3cx-live-pip')) {
      const left = Number.parseFloat(this.style?.left) || (width - 376);
      const top = Number.parseFloat(this.style?.top) || (height - 240);
      return { left, top, right: left + 360, bottom: top + 220, width: 360, height: 220 };
    }
    return { left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100 };
  };
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.blur ??= function blur() { if (document.activeElement === this) document.activeElement = null; };
  proto.matches = function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return String(selector).split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
      if (s === tag) return true;
      if (s.startsWith('.') && this.classList?.contains(s.slice(1))) return true;
      if (s.includes('.')) {
        const [t, ...cls] = s.split('.');
        if (t && t !== tag) return false;
        return cls.every((c) => this.classList?.contains(c));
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
    const parts = String(selector).split(',').map((p) => p.trim()).filter(Boolean);
    return findAll(this, (node) => node !== this && parts.some((p) => node.matches?.(p)));
  };
  proto.querySelector = function querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; };
  const origDispatch = proto.dispatchEvent;
  proto.dispatchEvent = function dispatchEvent(event) {
    if (event && event.target === undefined) event.target = this;
    return origDispatch.call(this, event);
  };
  proto.scrollIntoView ??= () => {};
  proto.close ??= function close() { this.open = false; };
  proto.showModal ??= function showModal() { this.open = true; };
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

  const winListeners = new Map();
  globalThis.window = globalThis;
  globalThis.addEventListener = (type, fn) => {
    if (!winListeners.has(type)) winListeners.set(type, []);
    winListeners.get(type).push(fn);
  };
  globalThis.removeEventListener = (type, fn) => {
    winListeners.set(type, (winListeners.get(type) ?? []).filter((f) => f !== fn));
  };
  globalThis.dispatchWindowEvent = (type, event = {}) => {
    for (const fn of [...(winListeners.get(type) ?? [])]) fn({ type, ...event });
  };
  globalThis.innerWidth = width;
  globalThis.innerHeight = height;
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.localStorage = { getItem: () => null, setItem() {} };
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
  globalThis.getComputedStyle = () => ({ getPropertyValue: () => '', paddingLeft: '0px', paddingRight: '0px' });
}

function makeHarness({ width = 1440, height = 900 } = {}) {
  setupStudioDom({ width, height });
  let expandedActive = false;
  const expandedLiveCalls = [];
  const stopCalls = [];
  let watch = { running: false, turn: false, step: 0, total: 0, remaining: 0, preview: null };
  let runningBridge = null;
  let runningBox = null;
  let runningLayer = null;
  let batchState = null;

  const boxes = Array.from({ length: 14 }, (_, i) => ({
    id: `c${i + 1}`,
    frames: 48,
    exact: true,
    cut: i > 0,
    prompt: `Clip ${i + 1}.`,
  }));

  const editor = {
    state: {
      version: 1,
      prompt: '',
      boxes,
      bridges: [{ before: 'c3', mode: 'flf2va', frames: 37, prompt: 'Bridge to 3.' }],
    },
    selected: 12, // Clip 13
    playheadFrame: 0,
    zoom: 1,
    readOnly: [],
    status: {
      ok: true,
      boxes: boxes.map((b) => ({ id: b.id, status: 'done', video: { file: { filename: `${b.id}.mp4` }, frames: 48 } })),
      bridges: [{ box: 'c3', mode: 'flf2va', status: 'next' }],
    },
    fullLink: Object.assign(document.createElement('a'), { hidden: true }),
    fullDownloadLink: Object.assign(document.createElement('a'), { download: '' }),
    laneEl: document.createElement('div'),
    pictures: { root: { open: false } },
    refmodsEl: { open: false },
    box() { return this.state.boxes[this.selected]; },
    select(index) { this.selected = index; },
    statusOf(b) { return this.status.boxes.find((x) => x.id === b?.id) ?? null; },
    bridgeStatusOf(id) { return this.status.bridges.find((x) => x.box === id) ?? null; },
    pickedLayer() { return null; },
    pickedLabel() { return ''; },
    cast: { pinTargets: () => [], refresh() {}, preparation: { root: { open: false }, refresh() {} } },
    takes: { list: null },
    host: { projectAttached: false },
    activeRange() { return null; },
    setPlayhead(f) { this.playheadFrame = f; },
    setLaneView({ zoom = 1 } = {}) { this.zoom = zoom; },
    flushHiddenViews() {},
    renderHint() {},
    renderTrack() {},
    renderPanelInfo() {},
    commit() {},
    regions() { return { lane: this.laneEl }; },
    expandedTimeline: {
      get active() { return expandedActive; },
      setActive(on) { expandedActive = Boolean(on); },
      setZoom() {},
      render() {},
      computeDefaultZoom() { return 2; },
      setLivePreview(payload) { expandedLiveCalls.push(payload); },
    },
  };

  const host = {
    editor,
    watch: () => watch,
    runningBridge: () => runningBridge,
    runningBox: () => runningBox,
    runningLayer: () => runningLayer,
    batchState: () => batchState,
    viewUrl: (f) => `/view/${f.filename}`,
    title: () => 'PiP Test Project',
    story: () => null,
    titleOf: () => '',
    undoStep() {},
    stop: async (opts) => { stopCalls.push(opts); },
    history: { canUndo: false, canRedo: false, list: () => [], endGroup() {} },
    saved: { syncPolling() {} },
  };

  const studio = new Studio();
  document.body.append(studio.root);
  studio.host = host;
  studio.root.hidden = false;

  return {
    studio,
    editor,
    host,
    expandedLiveCalls,
    stopCalls,
    setWatch(next) { watch = next; },
    setRunning({ box = null, bridge = null, layer = null, batch = null } = {}) {
      runningBox = box;
      runningBridge = bridge;
      runningLayer = layer;
      batchState = batch;
    },
  };
}

test('Studio Live PiP pins via h3c-live-pip, reports pipPinned to Expanded, and persists across Expanded -> Story -> Cast -> References', () => {
  const h = makeHarness();
  const { studio, expandedLiveCalls } = h;

  h.setRunning({ box: 13 });
  h.setWatch({
    running: true,
    turn: false,
    step: 5,
    total: 8,
    remaining: 1,
    preview: { source: 'kj', mime: 'image/webp', data: 'Q0xJUDEz', step: 5, total: 8, msPerStep: 400 },
  });

  studio.setTimelineExpanded(true);
  studio.refresh();
  assert.equal(studio.livePip.hidden, true, 'PiP starts hidden until pinned');
  assert.equal(expandedLiveCalls.at(-1).pipPinned, false);

  // Pin via h3c-live-pip custom event (contract with Expanded Timeline)
  studio.root.dispatchEvent(new CustomEvent('h3c-live-pip', { bubbles: true, cancelable: true, detail: { action: 'pin' } }));
  assert.equal(studio._livePipPinned, true);
  assert.equal(studio.livePip.hidden, false, 'PiP is visible in Expanded Timeline once pinned');
  assert.equal(expandedLiveCalls.at(-1).pipPinned, true, 'Expanded Timeline receives pipPinned: true immediately');
  assert.match(studio.livePipLabel.textContent, /Live · clip 13 · step 5 of 8/);
  const img = studio.livePipStage.querySelector('img');
  assert.ok(img);
  assert.equal(img.getAttribute('src'), 'data:image/webp;base64,Q0xJUDEz');
  assert.equal(studio.livePipProgressFill.style.width, '63%');

  // Persists across Story -> Cast -> References -> Project focus pages
  for (const page of ['story', 'cast', 'assets', 'project']) {
    studio.openFocus(page, { link: false, refreshCast: false });
    assert.equal(studio.focusPage, page);
    assert.equal(studio.livePip.hidden, false, `PiP must stay visible on ${page}`);
    assert.equal(studio._livePipPinned, true);
  }

  // Toggle unpins cleanly and notifies Expanded
  studio.setTimelineExpanded(true);
  studio.root.dispatchEvent(new CustomEvent('h3c-live-pip', { bubbles: true, detail: { action: 'toggle' } }));
  assert.equal(studio._livePipPinned, false);
  assert.equal(studio.livePip.hidden, true);
  assert.equal(expandedLiveCalls.at(-1).pipPinned, false);
});

test('Studio Live PiP auto-follows Clip 13 -> inter-step waiting -> Bridge 3 -> Clip 14 without reload flicker or unpinning', () => {
  const h = makeHarness();
  const { studio } = h;

  studio.openFocus('story', { link: false, refreshCast: false });
  studio.setLivePipPinned(true);

  // Step 1: Clip 13 rendering (image/webp)
  h.setRunning({ box: 13, batch: { id: 'b1', state: 'running', current_step: { kind: 'box', id: 'c13', number: 13 } } });
  h.setWatch({
    running: true,
    turn: false,
    step: 8,
    total: 8,
    remaining: 3,
    preview: { source: 'kj', mime: 'image/webp', data: 'RlJBTUUxMw==', step: 8, total: 8 },
  });
  studio.refresh();
  const img1 = studio.livePipStage.querySelector('img');
  assert.ok(img1);
  assert.match(studio.livePipLabel.textContent, /Live · clip 13 · step 8 of 8/);
  assert.equal(studio.livePip.classList.contains('is-live'), true);

  // Same frame re-sync reuses the exact DOM node without mutating src (zero reload flicker)
  let setAttrCount = 0;
  const origSetAttr = img1.setAttribute.bind(img1);
  img1.setAttribute = (k, v) => { if (k === 'src') setAttrCount += 1; origSetAttr(k, v); };
  studio.refresh();
  assert.equal(studio.livePipStage.querySelector('img'), img1);
  assert.equal(setAttrCount, 0, 'identical src must not trigger redundant src attribute write');

  // Inter-step brief idle while batch is still active -> stays pinned, shows waiting pill + Stop button
  h.setWatch({ running: false, turn: false, step: 0, total: 0, remaining: 2, preview: null });
  studio.refresh();
  assert.equal(studio._livePipPinned, true, 'must stay pinned between batch steps');
  assert.equal(studio.livePip.hidden, false);
  assert.equal(studio.livePip.classList.contains('is-idle'), true);
  assert.match(studio.livePipLabel.textContent, /Waiting for next render/);
  assert.equal(studio.livePipStopBtn.hidden, false, 'Stop button stays visible while batch is active');

  // Step 2: Bridge before Clip 3 starts rendering (video/mp4 preview)
  h.setRunning({ bridge: 'c3', batch: { id: 'b1', state: 'running', current_step: { kind: 'bridge', id: 'c3', number: 3 } } });
  h.setWatch({
    running: true,
    turn: false,
    step: 7,
    total: 20,
    remaining: 2,
    preview: { source: 'kj', mime: 'video/mp4', data: 'QlJJREdFMw==', step: 7, total: 20 },
  });
  studio.refresh();
  const vid = studio.livePipStage.querySelector('video');
  assert.ok(vid, 'switches cleanly to <video> for video/mp4 preview');
  assert.equal(vid.getAttribute('src'), 'data:video/mp4;base64,QlJJREdFMw==');
  assert.match(studio.livePipLabel.textContent, /Live · bridge before clip 3 · step 7 of 20/);
  assert.equal(studio.livePipProgressFill.style.width, '35%');

  // Step 3: Clip 14 starts rendering (image/webp)
  h.setRunning({ box: 14, batch: { id: 'b1', state: 'running', current_step: { kind: 'box', id: 'c14', number: 14 } } });
  h.setWatch({
    running: true,
    turn: false,
    step: 2,
    total: 10,
    remaining: 1,
    preview: { source: 'kj', mime: 'image/webp', data: 'RlJBTUUxNA==', step: 2, total: 10 },
  });
  studio.refresh();
  const img2 = studio.livePipStage.querySelector('img');
  assert.ok(img2);
  assert.equal(img2.getAttribute('src'), 'data:image/webp;base64,RlJBTUUxNA==');
  assert.match(studio.livePipLabel.textContent, /Live · clip 14 · step 2 of 10/);
});

test('Studio Live PiP suppresses duplicate over full Viewer showing same render, reappears on other clips/screens, supports Viewer jump, drag/clamp, Stop, and auto-closes on Studio.close()', () => {
  const h = makeHarness({ width: 1200, height: 800 });
  const { studio, editor, stopCalls } = h;

  // Clip 13 is selected in Viewer AND Clip 13 is actively rendering with preview
  editor.selected = 12;
  h.setRunning({ box: 13 });
  h.setWatch({
    running: true,
    turn: false,
    step: 4,
    total: 10,
    remaining: 1,
    preview: { source: 'kj', mime: 'image/webp', data: 'U0FNRQ==', step: 4, total: 10 },
  });
  studio.refresh();
  assert.equal(studio.stagePipButton.hidden, false, 'Viewer live stage exposes Pin PiP button');
  assert.equal(studio.livePipButton.hidden, false, 'Activity bar exposes Pin PiP button');

  // Pinning while Viewer already shows Clip 13 full-size keeps _livePipPinned=true but hides duplicate PiP
  studio.stagePipButton.click();
  assert.equal(studio._livePipPinned, true);
  assert.equal(studio.livePip.hidden, true, 'must not duplicate PiP over full Viewer showing the exact same live render');
  assert.equal(studio.stagePipButton.getAttribute('aria-pressed'), 'true');

  // Selecting Clip 1 in Viewer immediately pops PiP into view for Clip 13!
  editor.selected = 0;
  studio.refresh();
  assert.equal(studio.livePip.hidden, false, 'PiP appears when Viewer switches to a different clip');

  // Clicking Viewer jump button on PiP returns to Clip 13 in Viewer and hides duplicate PiP (still pinned!)
  studio.livePipViewerBtn.click();
  assert.equal(editor.selected, 12, 'Viewer button selects the active rendering clip');
  assert.equal(studio.livePip.hidden, true, 'duplicate PiP hides again once Viewer shows Clip 13');
  assert.equal(studio._livePipPinned, true, 'Viewer jump keeps PiP pinned for next navigation');

  // Moving to Cast shows PiP again
  studio.openFocus('cast', { link: false, refreshCast: false });
  assert.equal(studio.livePip.hidden, false);

  // Dragging header moves PiP and clamps strictly within Studio bounds (1200x800, pip 360x220 -> maxLeft 832, maxTop 572)
  studio.livePipHead.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 1, clientX: 850, clientY: 600, target: studio.livePipHead, preventDefault() {} });
  globalThis.dispatchWindowEvent('pointermove', { pointerId: 1, clientX: -500, clientY: -200 });
  assert.equal(studio.livePip.style.left, '8px', 'left clamped to >= 8px');
  assert.equal(studio.livePip.style.top, '8px', 'top clamped to >= 8px');
  globalThis.dispatchWindowEvent('pointermove', { pointerId: 1, clientX: 5000, clientY: 5000 });
  assert.equal(studio.livePip.style.left, '832px', 'left clamped to studioW - pipW - 8');
  assert.equal(studio.livePip.style.top, '572px', 'top clamped to studioH - pipH - 8');
  globalThis.dispatchWindowEvent('pointerup', { pointerId: 1 });
  assert.equal(studio.livePip.classList.contains('is-dragging'), false);

  // Stop button calls host.stop()
  studio.livePipStopBtn.click();
  assert.equal(stopCalls.length, 1);

  // Studio.close() auto-closes and unpins PiP cleanly
  studio.close();
  assert.equal(studio._livePipPinned, false, 'Studio.close() resets _livePipPinned');
  assert.equal(studio.livePip.hidden, true, 'Studio.close() hides PiP');
  assert.equal(studio._livePipPos, null, 'Studio.close() resets dragged position');
});

test('Studio Live PiP isolates core Blob URLs from Viewer clip switches and jumps to rendering bridges in Viewer', () => {
  const h = makeHarness();
  const { studio, editor } = h;

  const created = [];
  const revoked = [];
  const origCreate = URL.createObjectURL;
  const origRevoke = URL.revokeObjectURL;
  URL.createObjectURL = (blob) => {
    const u = `blob:live-${created.length + 1}`;
    created.push({ blob, u });
    return u;
  };
  URL.revokeObjectURL = (u) => revoked.push(u);

  try {
    const coreBlob = { type: 'image/jpeg', size: 128 };
    h.setRunning({ bridge: 'c3' });
    h.setWatch({
      running: true,
      turn: false,
      step: 3,
      total: 12,
      remaining: 1,
      preview: { source: 'core', mime: 'image/jpeg', blob: coreBlob, step: 3, total: 12 },
    });

    // User is on Clip 1 in Viewer (NOT Clip 3), pins PiP -> Viewer calls endLive() while PiP keeps its own live blob URL intact!
    editor.selected = 0;
    studio.setLivePipPinned(true);
    studio.refresh();
    assert.equal(studio.livePip.hidden, false);
    const img = studio.livePipStage.querySelector('img');
    assert.ok(img);
    const pipSrc = img.getAttribute('src');
    assert.match(pipSrc, /^blob:live-/);
    assert.equal(revoked.includes(pipSrc), false, 'Viewer endLive() must not revoke active PiP live blob URL');

    // Clicking Viewer button on PiP jumps straight to Bridge 3 in Viewer and suppresses duplicate PiP
    studio.livePipViewerBtn.click();
    assert.equal(editor.selected, 2, 'selects Clip 3 for Bridge 3');
    assert.equal(studio.view, 'bridge');
    assert.equal(studio.bridgeBox, 'c3');
    assert.equal(studio.livePip.hidden, true, 'hides duplicate PiP once Viewer shows Bridge 3 live');

    // Closing Studio revokes the PiP live blob URL cleanly
    studio.close();
    assert.equal(revoked.includes(pipSrc), true, 'Studio.close() revokes live blob URL cleanly');
  } finally {
    URL.createObjectURL = origCreate;
    URL.revokeObjectURL = origRevoke;
  }
});
