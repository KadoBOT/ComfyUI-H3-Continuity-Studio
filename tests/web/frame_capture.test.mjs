import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { findAll, installDom } from './fake_dom.mjs';
import {
  STYLE_ID,
  FrameCaptureController,
  resolveActivePatchesAtFrame,
  resolveGuideCaptureTargets,
  resolveSequenceMatchFrame,
  extractAndPinPlayheadFrame,
  executeMatchFrame,
  grabFrameToPictures,
  pinFrameToCastEntity,
  setFrameAsClipGuide,
  openKeyframeFixPatchAtFrame,
} from '../../web/h3c_frame_capture.mjs';
import { buildSequencePlaylist } from '../../web/h3c_sequence_player.mjs';

function setupStudioDom() {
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
  Object.defineProperty(proto, 'nextSibling', {
    configurable: true,
    get() {
      const list = this.parentNode?.childNodes;
      if (!list) return null;
      const i = list.indexOf(this);
      return i >= 0 && i + 1 < list.length ? list[i + 1] : null;
    },
  });
  proto.insertBefore ??= function insertBefore(node, ref) {
    node.parentNode?.removeChild(node);
    const idx = ref ? this.childNodes.indexOf(ref) : -1;
    if (idx < 0) this.childNodes.push(node);
    else this.childNodes.splice(idx, 0, node);
    node.parentNode = this;
    return node;
  };

  // W3C capture + target + bubble event dispatch so capture-phase Escape isolation is genuinely verified!
  proto.addEventListener = function addEventListener(type, listener, options = false) {
    const capture = typeof options === 'boolean' ? options : Boolean(options?.capture);
    this._typedListeners ??= new Map();
    if (!this._typedListeners.has(type)) this._typedListeners.set(type, []);
    const list = this._typedListeners.get(type);
    if (!list.some((entry) => entry.listener === listener && entry.capture === capture)) {
      list.push({ listener, capture, once: Boolean(options?.once) });
    }
  };
  proto.removeEventListener = function removeEventListener(type, listener, options = false) {
    if (!this._typedListeners?.has(type)) return;
    const capture = typeof options === 'boolean' ? options : Boolean(options?.capture);
    this._typedListeners.set(
      type,
      this._typedListeners.get(type).filter((entry) => !(entry.listener === listener && entry.capture === capture)),
    );
  };
  proto.dispatchEvent = function dispatchEvent(event) {
    event.target ??= this;
    let stopped = false;
    let immediateStopped = false;
    const origStop = event.stopPropagation?.bind(event);
    const origImmediate = event.stopImmediatePropagation?.bind(event);
    const origPrevent = event.preventDefault?.bind(event);
    event.defaultPrevented = Boolean(event.defaultPrevented);
    event.preventDefault = () => {
      event.defaultPrevented = true;
      origPrevent?.();
    };
    event.stopPropagation = () => {
      stopped = true;
      origStop?.();
    };
    event.stopImmediatePropagation = () => {
      stopped = true;
      immediateStopped = true;
      origImmediate?.();
    };

    const path = [];
    for (let cur = this; cur; cur = cur.parentNode) path.push(cur);
    const ancestors = path.slice(1).reverse();

    const invokeOn = (node, wantCapture) => {
      const entries = [...(node._typedListeners?.get(event.type) ?? [])];
      for (const entry of entries) {
        if (Boolean(entry.capture) !== wantCapture) continue;
        if (entry.once) node.removeEventListener(event.type, entry.listener, entry.capture);
        event.currentTarget = node;
        entry.listener(event);
        if (immediateStopped) break;
      }
    };

    for (const anc of ancestors) {
      invokeOn(anc, true);
      if (stopped) return !event.defaultPrevented;
    }
    invokeOn(this, true);
    if (stopped) return !event.defaultPrevented;
    invokeOn(this, false);
    if (stopped || !event.bubbles) return !event.defaultPrevented;
    for (const anc of path.slice(1)) {
      invokeOn(anc, false);
      if (stopped) break;
    }
    return !event.defaultPrevented;
  };

  proto.getBoundingClientRect ??= () => ({ left: 400, top: 620, right: 490, bottom: 650, width: 90, height: 30 });
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.focus = function focus() { document.activeElement = this; };
  proto.blur = function blur() { if (document.activeElement === this) document.activeElement = null; };
  proto.matches ??= function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return selector.split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
      if (s === 'video:not(.h3cx-live)') return tag === 'video' && !this.classList?.contains('h3cx-live');
      if (s === tag) return true;
      if (s.startsWith('.') && this.classList?.contains(s.slice(1))) return true;
      return false;
    });
  };
  proto.closest ??= function closest(selector) {
    for (let cur = this; cur; cur = cur.parentNode) {
      if (cur.matches?.(selector)) return cur;
    }
    return null;
  };
  proto.querySelectorAll = function querySelectorAll(selector) {
    const matchOne = (node, s) => {
      if (s === 'video:not(.h3cx-live)') return node.tagName === 'VIDEO' && !node.classList?.contains('h3cx-live');
      if (s === 'dialog.h3cr-lightbox[open]') {
        return node.tagName === 'DIALOG' && node.classList?.contains('h3cr-lightbox') && Boolean(node.open);
      }
      if (s.startsWith('.')) return Boolean(node.classList?.contains(s.slice(1)));
      if (s.startsWith('[') && s.endsWith(']')) {
        const inner = s.slice(1, -1);
        const eq = inner.indexOf('=');
        if (eq < 0) return node.getAttribute?.(inner) != null;
        const k = inner.slice(0, eq).trim();
        const v = inner.slice(eq + 1).trim().replace(/^["']|["']$/g, '');
        return node.getAttribute?.(k) === v;
      }
      return node.tagName?.toLowerCase() === s.toLowerCase();
    };
    const parts = selector.split(',').map((p) => p.trim()).filter(Boolean);
    return findAll(this, (node) => node !== this && parts.some((p) => matchOne(node, p)));
  };
  proto.querySelector = function querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  };
  proto.pause = function pause() { this.paused = true; };
  proto.play = function play() { this.paused = false; return Promise.resolve(); };
  proto.load ??= () => {};
  proto.showModal ??= function showModal() { this.open = true; };
  proto.close ??= function close() { this.open = false; };
  proto.scrollIntoView ??= () => {};
  proto.setPointerCapture ??= () => {};
  proto.releasePointerCapture ??= () => {};
  proto.click = function click() {
    if (!this.disabled) {
      this.dispatchEvent({
        type: 'click',
        target: this,
        bubbles: true,
        button: 0,
        preventDefault() {},
        stopPropagation() {},
      });
    }
  };

  const patchStyle = (node) => {
    node.style.setProperty = function setProperty(k, v) { this[k] = v; };
    node.style.removeProperty = function removeProperty(k) { delete this[k]; };
    return node;
  };
  patchStyle(body);
  patchStyle(docEl);
  docEl.append(document.head, body);

  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => {
    const node = patchStyle(origCreate(tag));
    if (String(tag).toLowerCase() === 'video') {
      node.paused = true;
      node.currentTime = 0;
      node.duration = 20;
      node.readyState = 2;
      node.playbackRate = 1;
    }
    return node;
  };

  const docListeners = new Map();
  document.addEventListener = (type, fn, opts = false) => {
    const capture = typeof opts === 'boolean' ? opts : Boolean(opts?.capture);
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push({ fn, capture });
  };
  document.removeEventListener = (type, fn, opts = false) => {
    const capture = typeof opts === 'boolean' ? opts : Boolean(opts?.capture);
    docListeners.set(
      type,
      (docListeners.get(type) ?? []).filter((e) => !(e.fn === fn && e.capture === capture)),
    );
  };
  document.querySelector = (sel) => docEl.querySelector(sel);
  document.querySelectorAll = (sel) => docEl.querySelectorAll(sel);

  const winListeners = new Map();
  globalThis.window = globalThis;
  globalThis.addEventListener = (type, fn, opts = false) => {
    const capture = typeof opts === 'boolean' ? opts : Boolean(opts?.capture);
    if (!winListeners.has(type)) winListeners.set(type, []);
    winListeners.get(type).push({ fn, capture });
  };
  globalThis.removeEventListener = (type, fn, opts = false) => {
    const capture = typeof opts === 'boolean' ? opts : Boolean(opts?.capture);
    winListeners.set(
      type,
      (winListeners.get(type) ?? []).filter((e) => !(e.fn === fn && e.capture === capture)),
    );
  };
  document.dispatchGlobalKeydown = (target, event) => {
    event.target = target;
    let stopped = false;
    let immediate = false;
    event.defaultPrevented = false;
    event.preventDefault = () => { event.defaultPrevented = true; };
    event.stopPropagation = () => { stopped = true; };
    event.stopImmediatePropagation = () => { stopped = true; immediate = true; };
    for (const entry of [...(winListeners.get('keydown') ?? [])]) {
      if (!entry.capture) continue;
      entry.fn(event);
      if (immediate) break;
    }
    if (stopped) return !event.defaultPrevented;
    for (const entry of [...(docListeners.get('keydown') ?? [])]) {
      if (!entry.capture) continue;
      entry.fn(event);
      if (immediate) break;
    }
    if (stopped) return !event.defaultPrevented;
    return target.dispatchEvent(event);
  };
  globalThis.innerWidth = 1440;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.localStorage = { getItem: () => null, setItem() {} };
  globalThis.CustomEvent = class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.detail = init.detail;
    }
    preventDefault() { this.defaultPrevented = true; }
    stopPropagation() {}
  };
  globalThis.getComputedStyle = () => ({ getPropertyValue: () => '', paddingLeft: '0px', paddingRight: '0px' });
  globalThis.requestAnimationFrame = () => 1;
  globalThis.cancelAnimationFrame = () => {};
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

async function makeStudioHarness(doc, {
  status = null,
  bibleImpl = null,
  useHostExtract = true,
  useHostPin = true,
} = {}) {
  setupStudioDom();
  const [{ Studio }, { TimelineEditor }] = await Promise.all([
    import('../../web/h3c_studio.mjs'),
    import('../../web/h3c_timeline_editor.mjs'),
  ]);

  const calls = {
    extractFrame: [],
    pinGuide: [],
    bible: [],
    queued: [],
    undoSteps: 0,
    writes: 0,
  };

  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(value) { this.text = value; calls.writes += 1; },
    context: () => 39,
    connected() {
      return {
        images: [
          { name: 'image1', kind: 'image', title: 'Wired Hero' },
          ...((host.editor?.state?.pictures ?? []).map((p) => ({
            name: p.slot,
            kind: 'image',
            title: p.title || p.file?.filename || p.slot,
            file: p.file?.filename,
            mediaFile: p.file,
            preview: `/view?filename=${encodeURIComponent(p.file?.filename ?? '')}`,
            studio: true,
          }))),
        ],
        audios: [],
        videos: [],
        video_audios: [],
      };
    },
    viewUrl: (file) => `/view?filename=${encodeURIComponent(file?.filename ?? '')}&subfolder=${encodeURIComponent(file?.subfolder ?? '')}&type=${encodeURIComponent(file?.type ?? 'output')}`,
    changed() {},
    undoStep() { calls.undoSteps += 1; },
    refresh() {},
    sequenceName: () => 'capture-seq',
    hasVideo: () => true,
    history: { canUndo: false, canRedo: false, entries: [], index: 0, endGroup() {} },
    watch: () => ({ running: false, preview: null }),
    runningBox: () => null,
    title: () => 'Capture Test Project',
    titleOf: (id) => id,
    savedBar: document.createElement('span'),
    storyClient: {
      getTemplates: async () => ({ ok: true, templates: [] }),
      loadSettings: async () => ({
        ok: true,
        active_backend: 'comfy_node',
        settings: { preferred_backend: 'comfy_node', chunk_media_mode: 'auto' },
        hosts: [],
        has_key: false,
      }),
      saveSettings: async (payload) => ({ ok: true, settings: payload }),
    },
    story: () => null,
    preflight: async () => ({ cancelled: false, receipt: null }),
    queue: async (...args) => { calls.queued.push(args); },
    takes: async () => ({ ok: true, busy: false, box: { in_use: null, takes: [] }, bridge: null, patch: { in_use: null, takes: [] } }),
    bible: async (body) => {
      calls.bible.push(body);
      if (bibleImpl) return bibleImpl(body);
      if (body.action === 'status') return { ok: true, entities: body.timeline?.bible?.entities ?? [], subjects: [] };
      if (body.action === 'apply') return { ok: true, bible: body.bible, prompts: {}, casts: {}, schedules: {} };
      return { ok: true };
    },
    ...(useHostExtract ? {
      extractPatchFrame: async (body) => {
        calls.extractFrame.push(body);
        return {
          ok: true,
          file: { filename: `import_${body.box}_f${body.frame}.png`, subfolder: 'h3_previews', type: 'output' },
          frame: body.frame,
          width: 1280,
          height: 720,
        };
      },
    } : {}),
    ...(useHostPin ? {
      pinGuide: async (file) => {
        calls.pinGuide.push(file);
        return {
          ok: true,
          file: structuredClone(file),
          sha256: createHash('sha256').update(String(file.filename ?? '')).digest('hex'),
        };
      },
    } : {}),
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
  return { studio, editor, host, calls };
}

// ============================================================================
// Part A: Pure NLE `resolveSequenceMatchFrame` Engine Tests
// ============================================================================

test('resolveSequenceMatchFrame maps sequence time through trim_in/trim_out and loop_to_start 1f closing trim', () => {
  const state = {
    boxes: [
      { id: 'b1', frames: 73, trim_in: 10, trim_out: 60, cut: true, prompt: 'A' }, // visible: 50f (source 10..59)
      { id: 'b2', frames: 56, trim_in: 6, trim_out: 46, cut: true, loop_to_start: true, prompt: 'B' }, // visible: 40f -> 39f with loop trim (source 6..44)
    ],
  };

  // Frame 0 of output -> Clip 1 sourceFrame 10 (trim_in)
  const m0 = resolveSequenceMatchFrame(state, { outputTimeSec: 0 / 24 });
  assert.equal(m0.kind, 'clip');
  assert.equal(m0.boxId, 'b1');
  assert.equal(m0.clipNumber, 1);
  assert.equal(m0.visibleFrame, 0);
  assert.equal(m0.sourceFrame, 10);
  assert.equal(m0.timelineFrame, 0);

  // Frame 49 of output -> last visible frame of Clip 1 (sourceFrame 59)
  const m49 = resolveSequenceMatchFrame(state, { outputFrame: 49 });
  assert.equal(m49.boxId, 'b1');
  assert.equal(m49.visibleFrame, 49);
  assert.equal(m49.sourceFrame, 59);
  assert.equal(m49.timelineFrame, 49);

  // Frame 50 of output -> first visible frame of Clip 2 (sourceFrame 6)
  const m50 = resolveSequenceMatchFrame(state, { outputTimeSec: 50 / 24 });
  assert.equal(m50.boxId, 'b2');
  assert.equal(m50.clipNumber, 2);
  assert.equal(m50.visibleFrame, 0);
  assert.equal(m50.sourceFrame, 6);
  assert.equal(m50.timelineFrame, 50);

  // Right-trim active on b2 pauses the 1f loop trim so no double trim happens -> 50 + 40 = 90 frames (0..89)
  const mTrimmedLoopEnd = resolveSequenceMatchFrame(state, { outputFrame: 999 });
  assert.equal(mTrimmedLoopEnd.boxId, 'b2');
  assert.equal(mTrimmedLoopEnd.outputFrame, 89);
  assert.equal(mTrimmedLoopEnd.visibleFrame, 39);
  assert.equal(mTrimmedLoopEnd.sourceFrame, 45);

  // Without right-trim on b2 (56f untrimmed tail), loop_to_start trims 1 duplicate closing frame -> 50 + 55 = 105 frames (0..104)
  const untrimmedLoopState = {
    boxes: [
      state.boxes[0],
      { id: 'b2', frames: 56, trim_in: 6, cut: true, loop_to_start: true, prompt: 'B' }, // visible 50f -> 49f after 1f loop trim (source 6..54)
    ],
  };
  const mEnd = resolveSequenceMatchFrame(untrimmedLoopState, { outputFrame: 999 });
  assert.equal(mEnd.boxId, 'b2');
  assert.equal(mEnd.outputFrame, 98);
  assert.equal(mEnd.visibleFrame, 48);
  assert.equal(mEnd.sourceFrame, 54);
});

test('resolveSequenceMatchFrame disambiguates inserted insert/flf2va bridges vs following clip frame 0 and skips pending/stale bridges', () => {
  const state = {
    boxes: [
      { id: 'b1', frames: 39, cut: true, prompt: 'Clip 1' }, // H3 17*2+5 = 39f
      { id: 'b2', frames: 56, trim_in: 5, cut: true, prompt: 'Clip 2' }, // H3 17*3+5 = 56f
    ],
    bridges: [
      { before: 'b2', mode: 'flf2va', frames: 22 },
    ],
  };
  const doneStatus = {
    ok: true,
    boxes: [
      { id: 'b1', status: 'done', video: { file: { filename: 'b1.mp4' } } },
      { id: 'b2', status: 'done', video: { file: { filename: 'b2.mp4' } } },
    ],
    bridges: [
      { box: 'b2', status: 'done', video: { file: { filename: 'br_b2.mp4' }, frames: 22 } },
    ],
  };

  // Output frame 38 -> Clip 1 f38 (last frame before seam 39)
  const beforeSeam = resolveSequenceMatchFrame(state, { status: doneStatus, outputFrame: 38 });
  assert.equal(beforeSeam.kind, 'clip');
  assert.equal(beforeSeam.boxId, 'b1');
  assert.equal(beforeSeam.sourceFrame, 38);

  // Output frame 39..60 -> Inserted FLF2VA Bridge f0..f21 (timelineFrame holds at seam 39!)
  const midBridge = resolveSequenceMatchFrame(state, { status: doneStatus, outputTimeSec: 51 / 24 });
  assert.equal(midBridge.kind, 'bridge');
  assert.equal(midBridge.bridgeBeforeId, 'b2');
  assert.equal(midBridge.bridgeMode, 'flf2va');
  assert.equal(midBridge.sourceFrame, 12);
  assert.equal(midBridge.bridgeFrames, 22);
  assert.equal(midBridge.timelineFrame, 39);

  // Output frame 61 -> Clip 2 frame 0 (sourceFrame = trim_in = 5, also at timelineFrame 39!)
  const afterBridge = resolveSequenceMatchFrame(state, { status: doneStatus, outputFrame: 61 });
  assert.equal(afterBridge.kind, 'clip');
  assert.equal(afterBridge.boxId, 'b2');
  assert.equal(afterBridge.visibleFrame, 0);
  assert.equal(afterBridge.sourceFrame, 5);
  assert.equal(afterBridge.timelineFrame, 39);

  // When bridge status is pending or edge_stale, SequencePlayer plays Clip 2 directly at outputFrame 39!
  const staleStatus = {
    ...doneStatus,
    bridges: [{ box: 'b2', status: 'done', edge_stale: true, video: { file: { filename: 'br_b2.mp4' }, frames: 22 } }],
  };
  const noBridge = resolveSequenceMatchFrame(state, { status: staleStatus, outputFrame: 39 });
  assert.equal(noBridge.kind, 'clip');
  assert.equal(noBridge.boxId, 'b2');
  assert.equal(noBridge.sourceFrame, 5);
});

test('resolveSequenceMatchFrame maps zero-time edit bridges across [seam - left, seam + right) with exact underlying clip frames', () => {
  const state = {
    boxes: [
      { id: 'b1', frames: 60, trim_in: 10, trim_out: 50, cut: true, prompt: 'Left' }, // visible [0, 40), source 10..49
      { id: 'b2', frames: 60, trim_in: 4, trim_out: 54, cut: true, prompt: 'Right' }, // visible [40, 90), source 4..53
    ],
    bridges: [
      { before: 'b2', mode: 'edit', left: 12, right: 10 }, // [28, 50), 22 frames total
    ],
  };

  // Before edit bridge (outputFrame 27 -> Clip 1 source 37)
  const m27 = resolveSequenceMatchFrame(state, { outputFrame: 27 });
  assert.equal(m27.kind, 'clip');
  assert.equal(m27.boxId, 'b1');
  assert.equal(m27.sourceFrame, 37);

  // Left half of edit bridge (outputFrame 31 -> bridge f3, underlying b1 source 10 + 31 = 41)
  const mLeft = resolveSequenceMatchFrame(state, { outputFrame: 31 });
  assert.equal(mLeft.kind, 'bridge');
  assert.equal(mLeft.bridgeMode, 'edit');
  assert.equal(mLeft.bridgeBeforeId, 'b2');
  assert.equal(mLeft.sourceFrame, 3);
  assert.equal(mLeft.timelineFrame, 31);
  assert.equal(mLeft.underlyingBoxId, 'b1');
  assert.equal(mLeft.underlyingClipFrame, 41);

  // Right half of edit bridge (outputFrame 43 -> bridge f15, underlying b2 source 4 + (43 - 40) = 7)
  const mRight = resolveSequenceMatchFrame(state, { outputFrame: 43 });
  assert.equal(mRight.kind, 'bridge');
  assert.equal(mRight.bridgeMode, 'edit');
  assert.equal(mRight.sourceFrame, 15);
  assert.equal(mRight.timelineFrame, 43);
  assert.equal(mRight.underlyingBoxId, 'b2');
  assert.equal(mRight.underlyingClipFrame, 7);

  // After edit bridge (outputFrame 50 -> Clip 2 visibleFrame 10, sourceFrame 14)
  const m50 = resolveSequenceMatchFrame(state, { outputFrame: 50 });
  assert.equal(m50.kind, 'clip');
  assert.equal(m50.boxId, 'b2');
  assert.equal(m50.visibleFrame, 10);
  assert.equal(m50.sourceFrame, 14);
});

test('resolveSequenceMatchFrame resolves multi-track cutaways, overlap_switches, gaps, and active/bypassed/stale patches', () => {
  const state = {
    tracks: [
      { id: 'v1', type: 'video', name: 'A-Roll' },
      { id: 'v2', type: 'video', name: 'B-Roll Cutaway' },
    ],
    boxes: [
      {
        id: 'a1',
        track: 'v1',
        start: 0,
        frames: 110,
        trim_in: 10,
        trim_out: 110, // visible [0, 100), source 10..109
        cut: true,
        prompt: 'A-roll interview',
        patches: [
          { id: 'p_aud', kind: 'audio_patch', in_frame: 15, out_frame: 95, audio_mode: 'duck', gain_db: -12 },
          { id: 'p_ai', kind: 'ai_chunk', in_frame: 80, out_frame: 97, prompt: 'Smile nod' },
          { id: 'p_byp', kind: 'keyframe_chunk', in_frame: 80, out_frame: 97, guide_frame: 85, bypass: true },
        ],
      },
      {
        id: 'cutaway',
        track: 'v2',
        start: 30,
        frames: 45,
        trim_in: 5,
        trim_out: 45, // visible [30, 70), source 5..44
        cut: true,
        prompt: 'B-roll hands',
      },
      {
        id: 'after_gap',
        track: 'v1',
        start: 115,
        frames: 30,
        cut: true,
        prompt: 'Closing shot after 15f gap',
      },
    ],
    // Switch back from cutaway to a1 early at frame 55 instead of 70!
    overlap_switches: [
      { id: 'sw1', from: 'cutaway', to: 'a1', at: 55, fade: 4, sound: 'screen' },
    ],
  };

  // Frame 20 -> A-roll covered only by audio_patch p_aud (sourceFrame 30)
  const m20 = resolveSequenceMatchFrame(state, { outputFrame: 20 });
  assert.equal(m20.kind, 'patch');
  assert.equal(m20.boxId, 'a1');
  assert.equal(m20.patchId, 'p_aud');
  assert.equal(m20.patchKind, 'audio_patch');
  assert.equal(m20.sourceFrame, 30);

  // Frame 40 -> B-roll cutaway on v2 (sourceFrame = 5 + (40 - 30) = 15)
  const m40 = resolveSequenceMatchFrame(state, { outputFrame: 40 });
  assert.equal(m40.kind, 'clip');
  assert.equal(m40.boxId, 'cutaway');
  assert.equal(m40.sourceFrame, 15);

  // Frame 60 -> overlap_switch sw1 switched back to A-roll at f55! A-roll sourceFrame = 10 + 60 = 70
  const m60 = resolveSequenceMatchFrame(state, { outputFrame: 60 });
  assert.equal(m60.boxId, 'a1');
  assert.equal(m60.sourceFrame, 70);
  assert.equal(m60.patchId, 'p_aud');

  // Frame 75 -> A-roll sourceFrame = 85 -> covered by p_aud AND p_ai (visual patch p_ai wins; bypassed p_byp ignored!)
  const m75 = resolveSequenceMatchFrame(state, { outputFrame: 75 });
  assert.equal(m75.kind, 'patch');
  assert.equal(m75.boxId, 'a1');
  assert.equal(m75.patchId, 'p_ai');
  assert.equal(m75.patchKind, 'ai_chunk');
  assert.equal(m75.sourceFrame, 85);
  assert.equal(m75.patchFrame, 5);
  assert.equal(m75.activePatches.length, 2);

  // If status marks p_ai stale, p_ai is skipped and p_aud becomes primary
  const stalePatchRes = resolveActivePatchesAtFrame(state.boxes[0], 85, {
    status: { ok: true },
    statusBox: { created: 'T2', patches: [{ id: 'p_ai', status: 'stale', stale: true }] },
  });
  assert.equal(stalePatchRes.primaryPatch?.id, 'p_aud');

  // Frame 105 -> Multi-track gap [100, 115)
  const mGap = resolveSequenceMatchFrame(state, { outputFrame: 105 });
  assert.equal(mGap.kind, 'gap');
  assert.equal(mGap.boxId, null);
  assert.equal(mGap.timelineFrame, 105);

  // Single-clip take view: stacked vs raw unstacked take
  const rawTake = resolveSequenceMatchFrame(state, {
    view: 'take',
    activeBoxId: 'a1',
    stacked: false,
    outputTimeSec: 4 / 24, // inside trimmed-out head (< trim_in 10)!
  });
  assert.equal(rawTake.sourceFrame, 4);
  assert.equal(rawTake.visibleFrame, 0);

  const stackedTake = resolveSequenceMatchFrame(state, {
    view: 'take',
    activeBoxId: 'a1',
    stacked: true,
    outputTimeSec: 4 / 24, // frame 4 of stacked video = sourceFrame 10 + 4 = 14!
  });
  assert.equal(stackedTake.sourceFrame, 14);
  assert.equal(stackedTake.visibleFrame, 4);
});

// ============================================================================
// Part B: Full Studio DOM, All 5 Capture/Match Actions, Escape Isolation & XSS
// ============================================================================

test('Studio mounts Capture action in StageTransport & SequencePlayer, injects unique STYLE_ID, and Match Frame jumps to Clip, Patch, or Bridge', async () => {
  const doc = {
    version: 1,
    prompt: '',
    boxes: [
      { id: 'b1', frames: 73, cut: true, prompt: 'Opening street.', seed: 1 }, // H3 17*4+5 = 73f
      {
        id: 'b2',
        frames: 90, // H3 17*5+5 = 90f
        trim_in: 12,
        trim_out: 72, // visible 60f (timeline 73..132, source 12..71)
        cut: true,
        prompt: 'Hero enters cafe.',
        seed: 2,
        patches: [
          { id: 'p_fix', kind: 'ai_chunk', in_frame: 30, out_frame: 50, prompt: 'Warm neon reflection' },
        ],
      },
    ],
    bridges: [
      { before: 'b2', mode: 'flf2va', frames: 20 },
    ],
  };
  const status = {
    ok: true,
    boxes: [
      { id: 'b1', status: 'done', created: 'T1', video: { file: { filename: 'seg_1.mp4', v: 'T1' }, frames: 73, fps: 24 } },
      { id: 'b2', status: 'done', created: 'T2', video: { file: { filename: 'seg_2.mp4', v: 'T2' }, frames: 90, fps: 24 } },
    ],
    bridges: [
      { box: 'b2', status: 'done', video: { file: { filename: 'bridge_b2.mp4', v: 'B1' }, frames: 20, fps: 24 } },
    ],
  };

  const { studio, editor } = await makeStudioHarness(doc, { status });

  // 1. Unique STYLE_ID and StageTransport Capture button
  assert.equal(STYLE_ID, 'h3c-frame-capture-style');
  assert.ok(document.getElementById('h3c-frame-capture-style'), 'must inject unique #h3c-frame-capture-style');
  const transportCaptureBtn = findAll(
    studio.transport.root,
    (n) => n.tagName === 'BUTTON' && n.dataset?.actionId === 'frame-capture',
  )[0];
  assert.ok(transportCaptureBtn, 'StageTransport must mount frame-capture button');
  assert.equal(transportCaptureBtn.disabled, false);

  // 2. Open Full Sequence Player and verify SequencePlayer also mounts its .h3csp-capture button
  studio.openFullView();
  assert.ok(studio.sequencePlayer, 'SequencePlayer must mount in Full video view');
  const seqCaptureBtn = findAll(
    studio.sequencePlayer.root,
    (n) => n.tagName === 'BUTTON' && n.classList?.contains('h3csp-capture'),
  )[0];
  assert.ok(seqCaptureBtn, 'SequencePlayer control bar must expose .h3csp-capture button');

  // 3. Scrub SequencePlayer into inserted FLF2VA bridge (outputFrame = 73 + 9 = 82 -> Bridge before Clip 2, local f9)
  studio.sequencePlayer.seek(82 / 24);
  seqCaptureBtn.click();
  const pop1 = findAll(studio.root, (n) => n.classList?.contains('h3cfc-popover'))[0];
  assert.ok(pop1, 'Clicking SequencePlayer capture button opens Frame Capture popover');
  assert.match(pop1.textContent, /Bridge → Clip 2 · local f9/);

  const matchBridgeBtn = findAll(pop1, (n) => n.dataset?.captureAction === 'match-frame')[0];
  matchBridgeBtn.click();
  assert.equal(studio.view, 'bridge', 'Match Frame on inserted bridge switches Studio viewer to bridge take');
  assert.equal(studio.bridgeBox, 'b2');
  assert.equal(editor.selected, 1);
  const bridgeVideo = studio.activeVideo();
  assert.ok(bridgeVideo);
  assert.ok(Math.abs(bridgeVideo.currentTime - 9 / 24) < 1e-4, 'seeks bridge take <video> to exact local bridge frame');

  // 4. Scrub Full Sequence into Clip 2's active patch p_fix:
  // outputFrame = 73 (b1) + 20 (bridge) + 23 (b2 visibleOffset 23 -> sourceFrame 12 + 23 = 35 inside [30, 50)) = 116
  studio.openFullView();
  studio.sequencePlayer.seek(116 / 24);
  // Press Shift+F on Studio root -> instant NLE Match Frame jump to Clip 2 take at sourceFrame 35 + opens PatchInspector on p_fix!
  studio.root.dispatchEvent({
    type: 'keydown',
    key: 'F',
    shiftKey: true,
    bubbles: true,
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(studio.view, 'take', 'Shift+F Match Frame switches Studio from Full Sequence to underlying Clip Take');
  assert.equal(editor.selected, 1);
  assert.equal(studio.inspectorTarget.kind, 'patch', 'Match Frame on patched frame opens PatchInspector');
  assert.equal(studio.inspectorTarget.patchId, 'p_fix');
  const clipVideo = studio.activeVideo();
  assert.ok(clipVideo);
  assert.ok(Math.abs(clipVideo.currentTime - 35 / 24) < 1e-4, 'seeks unstacked Clip 2 <video> to exact source frame f35');
});

test('1-Click Capture Actions: Grab to Pictures (@imageN), Pin to Cast (Look & Portrait + rollback), Set Clip Guide, and Open keyframe_chunk Fix Still Frame Patch', async () => {
  const doc = {
    version: 1,
    prompt: 'Mentioning @image17 already in shared prompt.',
    bible: {
      next: 3,
      entities: [
        { id: 'e1', kind: 'character', name: 'Lead Detective', pictures: ['image1'], description: 'Detective in trenchcoat', looks: [] },
        { id: 'e2', kind: 'character', name: 'Cafe Barista <img src=x onerror=alert(1)>', pictures: [], description: 'Barista in apron', looks: [] },
      ],
    },
    boxes: [
      {
        id: 'b1',
        frames: 85,
        trim_in: 5,
        cut: true,
        prompt: 'Barista hands over espresso.',
        seed: 11,
        schedule: { entities: ['e2'], place: null },
      },
      {
        id: 'b2',
        frames: 68,
        cut: false, // continues b1 initially
        prompt: 'Detective sips espresso outside in rain.',
        seed: 22,
        schedule: { entities: ['e1'], place: null },
      },
      {
        id: 'b3',
        frames: 68,
        cut: true,
        prompt: 'Unrendered third clip.',
        seed: 33,
      },
    ],
  };
  const status = {
    ok: true,
    boxes: [
      { id: 'b1', status: 'done', created: 'T1', video: { file: { filename: 'b1.mp4', v: 'T1' }, frames: 85, fps: 24 } },
      { id: 'b2', status: 'done', created: 'T2', video: { file: { filename: 'b2.mp4', v: 'T2' }, frames: 68, fps: 24 } },
      { id: 'b3', status: 'next' },
    ],
  };

  let failNextBible = false;
  const { studio, editor, calls } = await makeStudioHarness(doc, {
    status,
    bibleImpl: async (body) => {
      if (body.action === 'apply' && failNextBible) {
        return { ok: false, error: 'Simulated Cast conflict' };
      }
      if (body.action === 'apply') {
        return { ok: true, bible: body.bible, prompts: {}, casts: {}, schedules: {} };
      }
      return { ok: true, entities: body.timeline?.bible?.entities ?? [], subjects: [] };
    },
  });

  // Pause Full Sequence on Clip 1 at visibleFrame 25 -> sourceFrame = 5 (trim_in) + 25 = 30
  studio.openFullView();
  studio.sequencePlayer.seek(25 / 24);

  // Open popover with plain 'f' key
  studio.root.dispatchEvent({
    type: 'keydown',
    key: 'f',
    shiftKey: false,
    bubbles: true,
    preventDefault() {},
    stopPropagation() {},
  });
  let pop = findAll(studio.root, (n) => n.classList?.contains('h3cfc-popover'))[0];
  assert.ok(pop, 'Pressing F opens Match & Capture popover');
  assert.match(pop.textContent, /Clip 1 · source f30/);

  // XSS check on malicious entity name in Cast <select>
  const castSelect = findAll(pop, (n) => n.dataset?.captureSelect === 'cast-entity')[0];
  assert.ok(castSelect);
  assert.equal(castSelect.options[0].value, 'e2', 'On-set entity e2 is sorted first automatically');
  assert.match(castSelect.options[0].textContent, /★ Cafe Barista <img src=x onerror=alert\(1\)>/);
  assert.equal(findAll(castSelect, (n) => n.tagName === 'IMG').length, 0, 'Zero injected DOM elements from entity name');

  // Action 2: Grab Frame to Project Pictures (@image18 because @image17 is already named in shared prompt!)
  const grabBtn = findAll(pop, (n) => n.dataset?.captureAction === 'grab-picture')[0];
  grabBtn.click();
  await tick();
  await tick();
  assert.equal(calls.extractFrame.length, 1);
  assert.deepEqual(
    { box: calls.extractFrame[0].box, frame: calls.extractFrame[0].frame },
    { box: 'b1', frame: 30 },
  );
  assert.equal(calls.pinGuide.length, 1);
  assert.equal(editor.state.pictures?.length, 1);
  assert.equal(editor.state.pictures[0].slot, 'image18', 'Skips @image17 named in prompt and allocates @image18');
  assert.equal(editor.state.pictures[0].title, 'Clip 1 · f30');

  // Action 3a: Pin Frame to Cast Entity as Updated Mid-Film Look from Next Clip (Clip 2+)
  const pinCastBtn = findAll(pop, (n) => n.dataset?.captureAction === 'pin-cast')[0];
  pinCastBtn.click();
  await tick();
  await tick();
  const barista = editor.state.bible.entities.find((e) => e.id === 'e2');
  assert.equal(editor.state.pictures.length, 2);
  assert.equal(editor.state.pictures[1].slot, 'image19');
  assert.deepEqual(barista.pictures, [], 'Base portrait stays untouched when pinning mid-film look');
  assert.equal(barista.looks.length, 1);
  assert.equal(barista.looks[0].from, 'b2', 'Updated look starts at next clip (b2) for downstream continuity');
  assert.deepEqual(barista.looks[0].pictures, ['image19']);
  assert.deepEqual(barista.pins, [{ box: 'b1', frame: 30 }], 'Records exact visual-memory pin on character');

  // Action 3b: Pin Base Portrait on e1 + verify atomic picture rollback when bible RPC rejects!
  failNextBible = true;
  const matchAtClip1 = resolveSequenceMatchFrame(editor.state, { status, outputFrame: 25 });
  await assert.rejects(
    () => pinFrameToCastEntity(editor, matchAtClip1, { entityId: 'e1', mode: 'portrait' }),
    /Simulated Cast conflict/,
  );
  assert.equal(editor.state.pictures.length, 2, 'Failed Cast apply rolls back temporary @image20 slot cleanly');

  failNextBible = false;
  const portraitRes = await pinFrameToCastEntity(editor, matchAtClip1, { entityId: 'e1', mode: 'portrait' });
  assert.equal(portraitRes.slot, 'image20');
  const detective = editor.state.bible.entities.find((e) => e.id === 'e1');
  assert.deepEqual(detective.pictures, ['image1', 'image20']);

  // Action 4: Set Captured Frame as Next Clip's First Frame Guide (`b2` First guide + scene anchor!)
  const guideRes = await setFrameAsClipGuide(editor, matchAtClip1, { destination: 'next_first' });
  assert.equal(guideRes.targetBoxId, 'b2');
  assert.deepEqual(guideRes.target, { kind: 'first' });
  const b2FirstPreview = (editor.state.boxes[1].previews ?? []).find((p) => p.target?.kind === 'first');
  assert.ok(b2FirstPreview?.guide?.filename, 'Wires captured frame into Clip 2 First frame guide');
  assert.equal(editor.state.boxes[1].cut, true, 'Accepting First guide on rendered boundary converts b2 to explicit cut');
  assert.ok(
    (editor.state.continuity?.anchors ?? []).some((a) => a.box === 'b2' && a.sha256 === guideRes.sha256),
    'Records verified sha256 scene anchor for downstream continuity',
  );

  // Verify continuous-follower delegation in resolveGuideCaptureTargets when b2 continues b1
  const contDoc = {
    boxes: [
      { id: 'c1', frames: 68, cut: true, prompt: 'A' },
      { id: 'c2', frames: 68, cut: false, prompt: 'B' },
    ],
  };
  const contTargets = resolveGuideCaptureTargets(contDoc, 0);
  const lastDelegated = contTargets.find((t) => t.id === 'current_last');
  assert.equal(lastDelegated.boxId, 'c2');
  assert.deepEqual(lastDelegated.target, { kind: 'first' });

  // Action 5: Open `keyframe_chunk` "Fix Still Frame" Patch Here (with NO prior [In, Out] range marked and ZERO GPU queue!)
  editor.clearRange();
  const kfBtn = findAll(pop, (n) => n.dataset?.captureAction === 'open-keyframe-patch')[0];
  assert.ok(kfBtn && !kfBtn.disabled);
  kfBtn.click();
  await tick();

  assert.equal(calls.queued.length, 0, 'Opening keyframe_chunk must NEVER auto-queue GPU jobs');
  const createdKf = (editor.state.boxes[0].patches ?? []).find((p) => p.kind === 'keyframe_chunk');
  assert.ok(createdKf, 'Creates surgical keyframe_chunk patch on Clip 1');
  assert.equal(createdKf.guide_frame, 30, 'Anchors guide_frame at exact paused sourceFrame 30');
  assert.equal(createdKf.out_frame - createdKf.in_frame, 17, 'Defaults to surgical 17-frame H3 latent window');
  assert.ok(createdKf.in_frame <= 30 && createdKf.out_frame > 30);
  assert.equal(studio.inspectorTarget.kind, 'patch', 'Opens PatchInspector on the new keyframe_chunk');
  assert.equal(studio.inspectorTarget.patchId, createdKf.id);

  // Calling openKeyframeFixPatchAtFrame again at the same frame reuses existing patch without duplicating
  const reused = openKeyframeFixPatchAtFrame(editor, matchAtClip1);
  assert.equal(reused.existing, true);
  assert.equal(reused.patchId, createdKf.id);
  assert.equal(editor.state.boxes[0].patches.filter((p) => p.kind === 'keyframe_chunk').length, 1);
});

test('Capture-phase Escape closes ONLY the Frame Capture popover without closing Studio, F is ignored in inputs, and unrendered clips disable capture mutations', async () => {
  const doc = {
    version: 1,
    boxes: [
      { id: 'b1', frames: 56, cut: true, prompt: 'Rendered.', seed: 1 },
      { id: 'b2', frames: 56, cut: true, prompt: 'Unrendered.', seed: 2 },
    ],
  };
  const status = {
    ok: true,
    boxes: [
      { id: 'b1', status: 'done', video: { file: { filename: 'b1.mp4', v: 'T1' }, frames: 56, fps: 24 } },
      { id: 'b2', status: 'next' },
    ],
  };
  const { studio, editor } = await makeStudioHarness(doc, { status, useHostExtract: false, useHostPin: false });

  // 1. Typing 'f' inside an input must NOT open the popover
  const textInput = document.createElement('input');
  studio.root.append(textInput);
  textInput.focus();
  textInput.dispatchEvent({
    type: 'keydown',
    key: 'f',
    bubbles: true,
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(findAll(studio.root, (n) => n.classList?.contains('h3cfc-popover')).length, 0);
  textInput.blur();

  // 2. Open popover via StageTransport Capture button:
  //    - Delete/Backspace/S inside popover must NOT mutate/delete/split clips underneath!
  //    - Escape on popover OR Escape on document.body (real-browser focus drop) closes ONLY popover, keeping Studio open!
  const captureBtn = findAll(studio.transport.root, (n) => n.dataset?.actionId === 'frame-capture')[0];
  captureBtn.click();
  const pop = findAll(studio.root, (n) => n.classList?.contains('h3cfc-popover'))[0];
  assert.ok(pop, 'Popover is open');
  assert.equal(studio.root.hidden, false);

  const boxCountBefore = editor.state.boxes.length;
  pop.dispatchEvent({ type: 'keydown', key: 'Delete', bubbles: true });
  pop.dispatchEvent({ type: 'keydown', key: 's', bubbles: true });
  document.dispatchGlobalKeydown(document.body, { type: 'keydown', key: 'Delete', bubbles: true });
  assert.equal(editor.state.boxes.length, boxCountBefore, 'Delete/S while popover is open must never delete or split clips behind it');

  // Real-browser Escape when focus dropped to document.body (before Studio's document capture listener!)
  document.dispatchGlobalKeydown(document.body, { type: 'keydown', key: 'Escape', bubbles: true });
  assert.equal(findAll(studio.root, (n) => n.classList?.contains('h3cfc-popover')).length, 0, 'document.body Escape closes popover');
  assert.equal(studio.root.hidden, false, 'window capture-phase Escape isolation keeps Studio open even from document.body!');
  assert.equal(document.activeElement, captureBtn, 'Restores focus to trigger button');

  // 3. Move playhead onto unrendered Clip 2 (timeline frame 65) with no video mounted:
  //    - Transport Capture button is strictly gated on hasVideo (disabled when no video frame exists at playhead!)
  //    - Match Frame (Shift+F) remains accessible whenever a clip exists, and opening the popover programmatically still enables match-frame while disabling capture mutations
  studio.setScreen();
  editor.setPlayhead(65);
  studio.syncTransport();
  assert.equal(captureBtn.disabled, true, 'Capture button disabled on unrendered clip with no video');
  studio.transport.frameCapture.open(captureBtn);
  const popUnrendered = findAll(studio.root, (n) => n.classList?.contains('h3cfc-popover'))[0];
  assert.ok(popUnrendered);
  assert.match(popUnrendered.textContent, /Clip 2 · source f9 · unrendered/);
  assert.equal(findAll(popUnrendered, (n) => n.dataset?.captureAction === 'match-frame')[0].disabled, false);
  assert.equal(findAll(popUnrendered, (n) => n.dataset?.captureAction === 'grab-picture')[0].disabled, true);
  assert.equal(findAll(popUnrendered, (n) => n.dataset?.captureAction === 'open-keyframe-patch')[0].disabled, true);
  assert.equal(findAll(popUnrendered, (n) => n.dataset?.captureAction === 'set-guide')[0].disabled, true);
  studio.transport.frameCapture.close({ restoreFocus: false });
  assert.equal(studio.runMatchFrame(), true, 'Match Frame (Shift+F) stays accessible on unrendered clip');

  // 4. Verify direct fetch fallback to POST /h3c/patches/extract-frame and POST /h3c/stills/pin when host helpers are absent
  const fetchCalls = [];
  const mockFetch = async (url, opts) => {
    fetchCalls.push([url, JSON.parse(opts.body)]);
    if (url === '/h3c/patches/extract-frame') {
      return {
        ok: true,
        json: async () => ({
          ok: true,
          file: { filename: 'import_fetched.png', subfolder: 'h3_previews', type: 'output' },
          frame: 12,
          width: 960,
          height: 544,
        }),
      };
    }
    if (url === '/h3c/stills/pin') {
      return {
        ok: true,
        json: async () => ({
          ok: true,
          file: { filename: 'import_fetched.png', subfolder: 'h3_previews', type: 'output' },
          sha256: 'fetched_sha256_digest',
        }),
      };
    }
    throw new Error(`Unexpected URL ${url}`);
  };

  const mClip1 = resolveSequenceMatchFrame(editor.state, { status, timelineFrame: 12 });
  const extracted = await extractAndPinPlayheadFrame(editor, mClip1, { fetchImpl: mockFetch });
  assert.equal(fetchCalls.length, 2);
  assert.equal(fetchCalls[0][0], '/h3c/patches/extract-frame');
  assert.equal(fetchCalls[0][1].box, 'b1');
  assert.equal(fetchCalls[0][1].frame, 12);
  assert.equal(fetchCalls[1][0], '/h3c/stills/pin');
  assert.equal(extracted.sha256, 'fetched_sha256_digest');

  // Cleanup standalone FrameCaptureController test + hidden-Studio listener cleanup check
  studio.root.hidden = true;
  assert.equal(studio.transport.frameCapture.isOpen, false, 'Hidden Studio ancestor marks popover closed');
  studio.transport.frameCapture.sync();
  assert.equal(findAll(studio.root, (n) => n.classList?.contains('h3cfc-popover')).length, 0, 'sync() cleans up stale popover when Studio hides');

  const standalone = new FrameCaptureController({ getEditor: () => editor, fetchImpl: mockFetch });
  standalone.open(captureBtn);
  assert.equal(standalone.isOpen, false, 'Trigger inside hidden Studio is treated as closed');
  studio.root.hidden = false;
  standalone.open(captureBtn);
  assert.equal(standalone.isOpen, true);
  standalone.destroy();
  assert.equal(standalone.isOpen, false);
});
