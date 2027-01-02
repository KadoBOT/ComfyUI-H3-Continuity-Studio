import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';
import { buttonNamed, findAll, installDom } from './fake_dom.mjs';

function setupContinuityDom() {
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
        if (cur === document.body || cur === document.head || cur === document.documentElement) return true;
        cur = cur.parentNode;
      }
      return false;
    },
  });

  proto.showModal = function showModal() {
    this.open = true;
  };
  proto.close = function close(returnValue) {
    if (returnValue !== undefined) this.returnValue = String(returnValue);
    if (!this.open) return;
    this.open = false;
    this.dispatchEvent({ type: 'close', bubbles: false, preventDefault() {}, stopPropagation() {} });
  };
  proto.focus = function focus() {
    document.activeElement = this;
  };
  proto.blur = function blur() {
    if (document.activeElement === this) document.activeElement = document.body;
  };
  proto.getBoundingClientRect = () => ({ left: 0, top: 0, right: 960, bottom: 120, width: 960, height: 120 });
  proto.getClientRects = () => [proto.getBoundingClientRect()];
  proto.setCustomValidity = () => {};
  proto.checkValidity = () => true;
  proto.scrollIntoView = () => {};
  proto.pause = () => {};
  proto.load = () => {};
  proto.play = () => Promise.resolve();
  if (!('validity' in proto)) {
    Object.defineProperty(proto, 'validity', { configurable: true, get: () => ({ valid: true }) });
  }
  proto.querySelectorAll = function querySelectorAll(selector) {
    return findAll(this, (node) => node !== this && Boolean(node.matches?.(selector)));
  };
  proto.querySelector = function querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  };
  proto.matches = function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return String(selector || '').split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
      if (s === 'dialog.h3cr-lightbox[open]') {
        return tag === 'dialog' && this.classList?.contains('h3cr-lightbox') && Boolean(this.open);
      }
      if (s === 'video:not(.h3cx-live)') {
        return tag === 'video' && !this.classList?.contains('h3cx-live');
      }
      if (s.startsWith('[data-key="') && s.endsWith('"]')) {
        return this.dataset?.key === s.slice(11, -2);
      }
      if (s.startsWith('.')) return Boolean(this.classList?.contains(s.slice(1)));
      return s === tag;
    });
  };
  proto.closest = function closest(selector) {
    for (let cur = this; cur; cur = cur.parentNode) {
      if (cur.matches?.(selector)) return cur;
    }
    return null;
  };

  // Full W3C capture -> target -> bubble event dispatch across window, document, html, body, and elements.
  const attachEventRegistry = (target) => {
    target._typedListeners = new Map();
    target.addEventListener = function addEventListener(type, listener, options = false) {
      const capture = typeof options === 'boolean' ? options : Boolean(options?.capture);
      if (!this._typedListeners.has(type)) this._typedListeners.set(type, []);
      const list = this._typedListeners.get(type);
      if (!list.some((entry) => entry.listener === listener && entry.capture === capture)) {
        list.push({ listener, capture });
      }
    };
    target.removeEventListener = function removeEventListener(type, listener, options = false) {
      if (!this._typedListeners?.has(type)) return;
      const capture = typeof options === 'boolean' ? options : Boolean(options?.capture);
      this._typedListeners.set(
        type,
        this._typedListeners.get(type).filter((entry) => !(entry.listener === listener && entry.capture === capture)),
      );
    };
  };

  proto.addEventListener = function addEventListener(type, listener, options = false) {
    const capture = typeof options === 'boolean' ? options : Boolean(options?.capture);
    this._typedListeners ??= new Map();
    if (!this._typedListeners.has(type)) this._typedListeners.set(type, []);
    const list = this._typedListeners.get(type);
    if (!list.some((entry) => entry.listener === listener && entry.capture === capture)) {
      list.push({ listener, capture });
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

  const runDispatch = (dispatchTarget, rawEvent) => {
    let stopped = false;
    let immediateStopped = false;
    let defaultPrevented = Boolean(rawEvent.defaultPrevented);
    const origPrevent = rawEvent.preventDefault?.bind(rawEvent);
    const origStop = rawEvent.stopPropagation?.bind(rawEvent);
    const origImmediate = rawEvent.stopImmediatePropagation?.bind(rawEvent);

    const targetNode = rawEvent.target ?? dispatchTarget;
    Object.defineProperty(rawEvent, 'target', { configurable: true, value: targetNode });
    Object.defineProperty(rawEvent, 'defaultPrevented', {
      configurable: true,
      get: () => defaultPrevented,
    });
    rawEvent.preventDefault = () => {
      defaultPrevented = true;
      origPrevent?.();
    };
    rawEvent.stopPropagation = () => {
      stopped = true;
      origStop?.();
    };
    rawEvent.stopImmediatePropagation = () => {
      stopped = true;
      immediateStopped = true;
      origImmediate?.();
    };

    const chain = [];
    if (dispatchTarget === globalThis.window) {
      chain.push(globalThis.window, document);
      const ancestors = [];
      for (let cur = targetNode; cur && cur !== document && cur !== globalThis.window; cur = cur.parentNode) {
        ancestors.unshift(cur);
      }
      chain.push(...ancestors);
    } else if (dispatchTarget === document) {
      chain.push(document);
      const ancestors = [];
      for (let cur = targetNode; cur && cur !== document && cur !== globalThis.window; cur = cur.parentNode) {
        ancestors.unshift(cur);
      }
      chain.push(...ancestors);
    } else {
      const ancestors = [];
      for (let cur = targetNode; cur; cur = cur.parentNode) {
        ancestors.unshift(cur);
      }
      if (targetNode?.isConnected) {
        chain.push(globalThis.window, document, ...ancestors);
      } else {
        chain.push(...ancestors);
      }
    }

    const invoke = (node, phaseCapture) => {
      const list = [...(node?._typedListeners?.get(rawEvent.type) ?? [])];
      for (const entry of list) {
        if (Boolean(entry.capture) !== phaseCapture) continue;
        Object.defineProperty(rawEvent, 'currentTarget', { configurable: true, value: node });
        entry.listener.call(node, rawEvent);
        if (immediateStopped) break;
      }
    };

    const targetIndex = chain.lastIndexOf(targetNode);
    const captureEnd = targetIndex >= 0 ? targetIndex : chain.length;
    for (let i = 0; i < captureEnd && !stopped; i += 1) {
      invoke(chain[i], true);
    }
    if (!stopped && targetIndex >= 0) {
      invoke(targetNode, true);
      if (!immediateStopped) invoke(targetNode, false);
    }
    if (rawEvent.bubbles && !stopped && targetIndex > 0) {
      for (let i = targetIndex - 1; i >= 0 && !stopped; i -= 1) {
        invoke(chain[i], false);
      }
    }
    return !defaultPrevented;
  };

  proto.dispatchEvent = function dispatchEvent(event) {
    return runDispatch(this, event);
  };

  const patchStyle = (node) => {
    if (node.style) {
      node.style.setProperty = function setProperty(k, v) { this[k] = v; };
      node.style.removeProperty = function removeProperty(k) { delete this[k]; };
    }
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

  attachEventRegistry(document);
  document.dispatchEvent = (event) => runDispatch(document, event);
  document.querySelector = (sel) => docEl.querySelector(sel);
  document.querySelectorAll = (sel) => docEl.querySelectorAll(sel);

  const win = {
    document,
    matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
    requestAnimationFrame: (fn) => setTimeout(fn, 0),
    cancelAnimationFrame: (id) => clearTimeout(id),
    getComputedStyle: () => ({ getPropertyValue: () => '' }),
  };
  attachEventRegistry(win);
  win.dispatchEvent = (event) => runDispatch(win, event);
  globalThis.window = win;
  globalThis.matchMedia = win.matchMedia;
  globalThis.innerWidth = 1440;
  globalThis.innerHeight = 900;
  globalThis.requestAnimationFrame = win.requestAnimationFrame;
  globalThis.cancelAnimationFrame = win.cancelAnimationFrame;
  globalThis.getComputedStyle = win.getComputedStyle;
  globalThis.MutationObserver ??= class {
    observe() {}
    disconnect() {}
  };
  globalThis.ResizeObserver ??= class {
    observe() {}
    disconnect() {}
  };

  return { body, docEl, win };
}

setupContinuityDom();

const {
  STYLE_ID,
  ContinuitySheetModal,
  buildContinuitySheetModel,
  escapeHtml,
  exportStoryboardReportHtml,
  filterContinuitySheetModel,
  formatSequenceTimecode,
  renderStoryboardReportHtml,
  sanitizeReportImageSrc,
} = await import('../../web/h3c_continuity_sheet.mjs?v=5d8d5cea5989');
const { CheckPanel } = await import('../../web/h3c_check.mjs?v=a1d6ae763a7f');
const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs?v=88090f7b05e6');
const { Studio } = await import('../../web/h3c_studio.mjs?v=529111afa0b3');

const thumbFile = (filename, v = '2026-12-26T05:00:00') => ({
  filename,
  subfolder: 'h3_continuity/seq_demo',
  type: 'output',
  v,
});

function sampleMultiSceneDoc() {
  return {
    version: 1,
    story: { title: 'Neon Rain Cut' },
    bible: {
      next: 5,
      style: 'Anamorphic 35mm night thriller.',
      entities: [
        {
          id: 'e1',
          name: 'Mara',
          kind: 'character',
          pictures: ['image1'],
          looks: [{ name: 'Raincoat soaked', from: 'c5', pictures: ['image5'] }],
        },
        { id: 'e2', name: 'Kira', kind: 'character', pictures: ['image2'] },
        { id: 'e3', name: 'Diner Booth', kind: 'place', pictures: ['image3'] },
        { id: 'e4', name: 'Alley Rooftop', kind: 'place', pictures: ['image4'] },
      ],
    },
    bridges: [
      { before: 'c4', mode: 'edit', left: 14, right: 15, prompt: 'Whip-pan across neon window.' },
    ],
    boxes: [
      {
        id: 'c1',
        frames: 73,
        cut: true,
        memory: 'off',
        schedule: { place: 'e3', entities: ['e1'] },
        prompt: 'detailed_description:\n[Shot 1] Mara sits at the neon diner counter stirring coffee.',
      },
      {
        id: 'c2',
        frames: 68,
        cut: false,
        memory: 'off',
        schedule: { place: 'e3', entities: ['e1', 'e2'] },
        prompt: '[Shot 1] Kira slides into the opposite booth seat.',
      },
      {
        id: 'c3',
        frames: 90,
        trim_in: 10,
        trim_out: 70, // visible: 60f
        cut: true,
        memory: 'off', // Disconnected same-scene cut!
        schedule: { place: 'e3', entities: ['e2'] },
        prompt: '[Shot 1] Close-up on Kira glancing toward the street.',
      },
      {
        id: 'c4',
        frames: 56,
        cut: true,
        memory: 'cast',
        schedule: { place: 'e3', entities: ['e1'] },
        prompt: '[Shot 1] Whip-pan to Mara standing up from the booth.',
      },
      {
        id: 'c5',
        frames: 73,
        cut: true,
        new_scene: true,
        memory: 'cast',
        schedule: { place: 'e4', entities: ['e1'] },
        prompt: '[Shot 1] Exterior rooftop in heavy rain; Mara steps onto gravel.',
      },
      {
        id: 'c6',
        frames: 85,
        cut: false,
        memory: 'scene',
        previews: [
          { target: { kind: 'first' }, frame: 0, guide: thumbFile('guide_c6_first.png') },
        ],
        schedule: { place: 'e4', entities: ['e1', 'e2'] },
        prompt: '',
      },
    ],
  };
}

function sampleMultiSceneStatus() {
  return {
    ok: true,
    boxes: [
      {
        id: 'c1',
        status: 'done',
        video: { file: thumbFile('seg_001.mp4'), frames: 73, fps: 24 },
        first_thumb: thumbFile('seg_001_first.png'),
        thumb: thumbFile('seg_001_last.png'),
        check: {
          checked: '2026-12-26T05:10:00',
          model: 'qwen-vl',
          problems: [],
          drift: null,
          continuity: { vignette: 0.04, crackle: 0.001, warnings: [] },
        },
      },
      {
        id: 'c2',
        status: 'done',
        video: { file: thumbFile('seg_002.mp4'), frames: 68, fps: 24 },
        first_thumb: thumbFile('seg_002_first.png'),
        thumb: thumbFile('seg_002_last.png'),
        seam_warnings: [
          { kind: 'mixed_protection', message: 'Box 2 was rendered without continuity protection.' },
        ],
        check: {
          checked: '2026-12-26T05:11:00',
          model: 'qwen-vl',
          problems: [{ about: 'e1', shot: 1, what: 'Collar flipped inward' }],
          holds: [{ start_ms: 0, frames: 3, join: true }],
          drift: { box: 'c1', words: 'warmer and 14% darker', delta_e: 9.6 },
          continuity: {
            adjacent_luma_step: -5.4,
            vignette: 0.19,
            vignette_step: 0.09,
            warnings: ['exposure jumped 5.4 L* darker from box 1'],
          },
        },
      },
      {
        id: 'c3',
        status: 'done',
        video: { file: thumbFile('seg_003.mp4'), frames: 90, fps: 24 },
        first_thumb: thumbFile('seg_003_first.png'),
        thumb: thumbFile('seg_003_last.png'),
      },
      {
        id: 'c4',
        status: 'done',
        video: { file: thumbFile('seg_004.mp4'), frames: 56, fps: 24 },
        first_thumb: thumbFile('seg_004_first.png'),
        thumb: thumbFile('seg_004_last.png'),
        check: {
          checked: '2026-12-26T05:12:00',
          model: 'qwen-vl',
          problems: [],
          drift: { box: 'c1', words: '' },
          continuity: { adjacent_luma_step: 0.6, vignette: 0.05, vignette_step: 0.01, warnings: [] },
        },
      },
      {
        id: 'c5',
        status: 'done',
        video: { file: thumbFile('seg_005.mp4'), frames: 73, fps: 24 },
        first_thumb: thumbFile('seg_005_first.png'),
        thumb: thumbFile('seg_005_last.png'),
      },
      {
        id: 'c6',
        status: 'pending',
      },
    ],
    bridges: [
      { box: 'c4', mode: 'edit', status: 'done', video: { file: thumbFile('bridge_c4.mp4'), frames: 29, fps: 24 } },
    ],
  };
}

function makeEditorHarness(doc = sampleMultiSceneDoc(), status = sampleMultiSceneStatus()) {
  const seeks = [];
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 22,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (file) => `/view?filename=${encodeURIComponent(file.filename)}`,
    changed() {},
    hasVideo: () => true,
    feeding: () => false,
    undoStep() {},
    runStoryCheck: async () => {},
  };
  const editor = new TimelineEditor(host);
  host.editor = editor;
  if (status) editor.setStatus(status);
  editor.root.addEventListener('h3c-seek', (ev) => {
    seeks.push(ev.detail?.frame);
  });
  return { editor, host, seeks };
}

test('formatSequenceTimecode formats exact 24fps and custom-fps HH:MM:SS:FF sequence timecodes', () => {
  assert.equal(formatSequenceTimecode(0, 24), '00:00:00:00');
  assert.equal(formatSequenceTimecode(23, 24), '00:00:00:23');
  assert.equal(formatSequenceTimecode(24, 24), '00:00:01:00');
  assert.equal(formatSequenceTimecode(73, 24), '00:00:03:01');
  assert.equal(formatSequenceTimecode(1445, 24), '00:01:00:05');
  assert.equal(formatSequenceTimecode(86400, 24), '01:00:00:00');
  assert.equal(formatSequenceTimecode(-15, 24), '00:00:00:00');
  assert.equal(formatSequenceTimecode(90, 30), '00:00:03:00');
});

test('buildContinuitySheetModel groups Scene Chapters, resolves _first/_last thumbnails + fallbacks, timecodes, Join/Memory/Cast, and Continuity Health telemetry', () => {
  setupContinuityDom();
  const { editor } = makeEditorHarness();
  editor.select(4); // Clip 5 (Scene 2 root)

  const sheet = buildContinuitySheetModel(editor);
  assert.equal(sheet.projectTitle, 'Neon Rain Cut');
  assert.equal(sheet.totalClips, 6);
  assert.equal(sheet.totalScenes, 2);
  assert.equal(sheet.currentSceneNumber, 2);
  // Total frames: 73 + 68 + 60 (trimmed 10..70) + 56 + 73 + 85 = 415f -> 17s 7f -> 00:00:17:07
  assert.equal(sheet.totalFrames, 415);
  assert.equal(sheet.totalTimecode, '00:00:17:07');

  const [scene1, scene2] = sheet.scenes;
  assert.equal(scene1.title, 'Scene 1 · Diner Booth');
  assert.equal(scene1.clips.length, 4);
  assert.equal(scene1.rootClip.id, 'c1');
  assert.equal(scene1.startTimecode, '00:00:00:00');
  assert.equal(scene1.endTimecode, '00:00:10:17'); // 73+68+60+56 = 257f = 10*24 + 17

  // Clip 1: New scene, rendered _first.png & _last.png, Clean
  const c1 = scene1.clips[0];
  assert.equal(c1.join.label, 'New scene');
  assert.equal(c1.incomingThumb.kind, 'rendered');
  assert.equal(c1.incomingThumb.url, '/view?filename=seg_001_first.png');
  assert.equal(c1.outgoingThumb.url, '/view?filename=seg_001_last.png');
  assert.equal(c1.isFlagged, false);
  assert.deepEqual(c1.castPills.map((p) => p.name), ['Diner Booth', 'Mara']);

  // Clip 2: Continue, carried memory, flagged ΔL*, ΔE/drift, vignette, seam warning, vision problem, hold
  const c2 = scene1.clips[1];
  assert.equal(c2.startTimecode, '00:00:03:01');
  assert.equal(c2.join.label, 'Continue');
  assert.equal(c2.memory.label, 'Off · carried');
  assert.equal(c2.isFlagged, true);
  assert.equal(c2.telemetry.deltaL, -5.4);
  assert.equal(c2.telemetry.deltaLFlagged, true);
  assert.equal(c2.telemetry.deltaLText, 'ΔL* -5.4');
  assert.equal(c2.telemetry.deltaE, 9.6);
  assert.equal(c2.telemetry.driftFlagged, true);
  assert.match(c2.telemetry.driftText, /ΔE 9\.6 · warmer and 14% darker/);
  assert.equal(c2.telemetry.vignetteFlagged, true);
  assert.equal(c2.telemetry.vignetteText, 'Vignette 19% (+9%)');
  assert.ok(c2.telemetry.seamWarnings.some((w) => /without continuity protection/.test(w)));
  assert.ok(c2.telemetry.visionProblems.some((w) => /Mara: Collar flipped inward \(shot 1\)\./.test(w)));
  assert.ok(c2.telemetry.holdWarnings.some((w) => /3 frames at the join/.test(w)));

  // Clip 3: Trimmed 60f, same-scene Cut with memory Off -> flagged disconnected join even before Vision QC!
  const c3 = scene1.clips[2];
  assert.equal(c3.visibleFrames, 60);
  assert.equal(c3.startFrame, 141); // 73 + 68
  assert.equal(c3.startTimecode, '00:00:05:21');
  assert.equal(c3.join.label, 'Cut');
  assert.equal(c3.join.disconnected, true);
  assert.equal(c3.isFlagged, true);
  assert.ok(c3.telemetry.allWarnings.some((w) => /Disconnected same-scene cut/i.test(w)));

  // Clip 4: Active edit Join Bridge + memory Cast -> clean!
  const c4 = scene1.clips[3];
  assert.equal(c4.join.label, 'Bridge');
  assert.equal(c4.memory.label, 'Cast');
  assert.equal(c4.isFlagged, false);
  assert.match(c4.promptSummary, /\[Shot 1\] Whip-pan to Mara standing up/);

  // Scene 2: Clip 5 (New scene + mid-film Look "Raincoat soaked") & Clip 6 (unrendered guide + placeholder fallback)
  assert.equal(scene2.title, 'Scene 2 · Alley Rooftop');
  assert.equal(scene2.rootClip.id, 'c5');
  const c5 = scene2.clips[0];
  assert.equal(c5.join.label, 'New scene');
  assert.ok(c5.castPills.some((p) => p.name === 'Mara' && p.lookLabel === 'Raincoat soaked'));

  const c6 = scene2.clips[1];
  assert.equal(c6.isRendered, false);
  assert.equal(c6.incomingThumb.kind, 'guide');
  assert.equal(c6.incomingThumb.url, '/view?filename=guide_c6_first.png');
  assert.equal(c6.outgoingThumb.kind, 'unrendered');
  assert.equal(c6.outgoingThumb.url, '');
  assert.match(c6.outgoingThumb.fallbackText, /Unrendered outgoing frame/);
});

test('CheckPanel mounts Continuity sheet button cleanly away from Retake and opens modal with Filter Pills, Pinned Scene Root Rail, and 1-Click Jump to Clip', () => {
  setupContinuityDom();
  const { editor, seeks } = makeEditorHarness();
  editor.select(1); // Select Clip 2 (rendered, has check issues -> CheckPanel visible with Retake)
  editor.checks.render();

  const checkHeadButtons = findAll(editor.checks.root.firstElementChild, (n) => n.tagName === 'BUTTON');
  assert.deepEqual(checkHeadButtons.map((b) => b.textContent), ['Continuity sheet', 'Check']);
  assert.equal(editor.checks.retakeButton.hidden, false);

  // Open Continuity Contact Sheet via CheckPanel button
  editor.checks.sheetButton.click();
  const modal = editor.checks.continuitySheet;
  assert.equal(modal.isOpen, true);
  assert.equal(modal.dialog.open, true);
  assert.ok(document.getElementById(STYLE_ID), 'injects unique h3c-continuity-sheet-style');

  // All 6 clips rendered initially across 2 Scene Chapters
  let cards = findAll(modal.dialog, (n) => n.classList?.contains('h3ccs-card'));
  assert.equal(cards.length, 6);
  assert.equal(findAll(modal.dialog, (n) => n.classList?.contains('h3ccs-root-rail')).length, 0);

  // Toggle "Pin Scene Root Anchor" ON: mounts 2 sticky scene-root rails + 4 inline downstream drift strips (c2,c3,c4,c6)
  const pinBtn = buttonNamed(modal.dialog, 'Pin Scene Root Anchor');
  assert.equal(pinBtn.getAttribute('aria-pressed'), 'false');
  pinBtn.click();
  assert.equal(pinBtn.getAttribute('aria-pressed'), 'true');

  const rails = findAll(modal.dialog, (n) => n.classList?.contains('h3ccs-root-rail'));
  assert.equal(rails.length, 2);
  assert.equal(rails[0].dataset.rootClipId, 'c1');
  assert.equal(rails[1].dataset.rootClipId, 'c5');

  const strips = findAll(modal.dialog, (n) => n.classList?.contains('h3ccs-drift-strip'));
  assert.equal(strips.length, 4);
  assert.deepEqual(strips.map((s) => s.dataset.anchorClipNumber), ['1', '1', '1', '5']);

  // Filter: Flagged / Disconnected Joins Only (Clips 2 and 3 in Scene 1) — still pins Scene 1 Root Clip 1!
  const flaggedPill = buttonNamed(modal.dialog, 'Flagged / Disconnected Joins Only');
  flaggedPill.click();
  assert.equal(flaggedPill.getAttribute('aria-pressed'), 'true');
  cards = findAll(modal.dialog, (n) => n.classList?.contains('h3ccs-card'));
  assert.deepEqual(cards.map((c) => c.dataset.boxId), ['c2', 'c3']);
  const pinnedRailsWhileFiltered = findAll(modal.dialog, (n) => n.classList?.contains('h3ccs-root-rail'));
  assert.equal(pinnedRailsWhileFiltered.length, 1);
  assert.equal(pinnedRailsWhileFiltered[0].dataset.rootClipId, 'c1');

  // Filter: Current Scene Only (Clip 2 is selected -> Scene 1's 4 clips)
  buttonNamed(modal.dialog, 'Current Scene Only').click();
  cards = findAll(modal.dialog, (n) => n.classList?.contains('h3ccs-card'));
  assert.deepEqual(cards.map((c) => c.dataset.boxId), ['c1', 'c2', 'c3', 'c4']);

  // Filter back to All Clips and test runtime <img> error fallback + 1-Click Jump to Clip on Clip 5 (startFrame 257)
  buttonNamed(modal.dialog, 'All Clips').click();
  const anyImg = findAll(modal.dialog, (n) => n.classList?.contains('h3ccs-thumb-img'))[0];
  assert.ok(anyImg);
  const imgStage = anyImg.parentNode;
  anyImg.dispatchEvent({ type: 'error', bubbles: false });
  assert.ok(imgStage.firstElementChild?.classList?.contains('h3ccs-thumb-fallback'));

  const c5Card = findAll(modal.dialog, (n) => n.dataset?.boxId === 'c5')[0];
  const jumpBtn = buttonNamed(c5Card, 'Jump to Clip');
  jumpBtn.click();

  assert.equal(modal.isOpen, false);
  assert.equal(modal.dialog.open, false);
  assert.equal(editor.selected, 4);
  assert.equal(editor.playheadFrame, 257);
  assert.deepEqual(seeks, [257]);
});

test('40-clip long-chain scene pins Root Clip 1 beside downstream Clip 40 cleanly', () => {
  const boxes = Array.from({ length: 40 }, (_, idx) => ({
    id: `long_${idx + 1}`,
    frames: idx === 0 ? 73 : 68,
    cut: idx === 0,
    prompt: `Long take segment ${idx + 1}.`,
  }));
  const status = {
    ok: true,
    boxes: boxes.map((b, idx) => ({
      id: b.id,
      status: 'done',
      first_thumb: thumbFile(`seg_${idx + 1}_first.png`),
      thumb: thumbFile(`seg_${idx + 1}_last.png`),
      ...(idx === 39 ? {
        check: {
          checked: '2026-12-26T06:00:00',
          model: 'qwen-vl',
          problems: [],
          drift: { box: 'long_1', words: 'cooler and 18% darker', delta_e: 11.2 },
          continuity: { adjacent_luma_step: -4.9, vignette: 0.21, warnings: ['exposure jumped 4.9 L* darker from box 39'] },
        },
      } : {}),
    })),
  };

  const sheet = buildContinuitySheetModel({ state: { boxes }, status });
  assert.equal(sheet.totalScenes, 1);
  assert.equal(sheet.totalClips, 40);
  assert.equal(sheet.scenes[0].rootClip.clipNumber, 1);
  assert.equal(sheet.clips[39].sceneRootClipNumber, 1);
  assert.equal(sheet.clips[39].isFlagged, true);

  const filtered = filterContinuitySheetModel(sheet, { filter: 'flagged' });
  assert.equal(filtered.shownClips, 1);
  assert.equal(filtered.scenes[0].clips[0].clipNumber, 40);
  assert.equal(filtered.scenes[0].rootClip.clipNumber, 1);
});

test('independent timeline-tracks-1 timecodes, @image reference endpoint fallbacks, and clean zero-flagged empty state', () => {
  setupContinuityDom();
  const state = {
    tracks: [{ id: 'v1', name: 'V1', type: 'video' }, { id: 'v2', name: 'V2', type: 'video' }],
    boxes: [
      { id: 't1', track: 'v1', start: 0, frames: 73, cut: true, first: 'image1', prompt: 'Base shot @image1.' },
      { id: 't2', track: 'v2', start: 48, frames: 56, cut: true, memory: 'scene', prompt: 'Cutaway shot at 2 seconds.' },
    ],
  };
  const connectedImages = [{ name: 'image1', preview: '/view?filename=ref_hero.png' }];
  const status = {
    ok: true,
    boxes: [
      { id: 't1', status: 'pending' },
      { id: 't2', status: 'done', first_thumb: thumbFile('t2_first.png'), thumb: thumbFile('t2_last.png') },
    ],
  };

  const sheet = buildContinuitySheetModel({ state, status, connectedImages });
  assert.equal(sheet.clips[0].incomingThumb.kind, 'reference');
  assert.equal(sheet.clips[0].incomingThumb.url, '/view?filename=ref_hero.png');
  assert.equal(sheet.clips[1].startFrame, 48);
  assert.equal(sheet.clips[1].startTimecode, '00:00:02:00');
  assert.equal(sheet.flaggedCount, 0);

  const modal = new ContinuitySheetModal({
    state,
    status,
    selected: 0,
    stale: false,
    statusOf: (b) => status.boxes.find((item) => item.id === b.id),
    host: { connected: () => ({ images: connectedImages, audios: [] }), context: () => 22, viewUrl: (f) => `/view?filename=${f.filename}` },
  });
  modal.open();
  buttonNamed(modal.dialog, 'Flagged / Disconnected Joins Only').click();
  const emptyEl = findAll(modal.dialog, (n) => n.classList?.contains('h3ccs-empty'))[0];
  assert.ok(emptyEl);
  assert.match(emptyEl.textContent, /No flagged clips or disconnected joins/);
  modal.close();
});

test('Export Storyboard & Continuity Report (.html) embeds base64 thumbnails, includes @media print CSS, restores button focus, and blocks all XSS vectors', async () => {
  setupContinuityDom();
  const xssDoc = {
    version: 1,
    story: { title: '"><script>alert("title")</script>' },
    bible: {
      entities: [
        { id: 'e_xss', name: '<img src=x onerror=alert("cast")>', kind: 'character', pictures: ['image1'] },
      ],
    },
    boxes: [
      {
        id: 'b"><svg onload=alert(1)>',
        frames: 73,
        cut: true,
        schedule: { entities: ['e_xss'] },
        prompt: '</style><script>alert("prompt")</script>',
      },
      {
        id: 'b2',
        frames: 68,
        cut: false,
        prompt: 'Downstream shot.',
      },
    ],
  };
  const xssStatus = {
    ok: true,
    boxes: [
      {
        id: xssDoc.boxes[0].id,
        status: 'done',
        first_thumb: 'javascript:alert("xss_url")',
        thumb: thumbFile('valid_root_last.png'),
        seam_warnings: [{ message: '<script>alert("seam")</script>' }],
        check: {
          checked: '2026-12-26T05:30:00',
          model: 'qwen-vl',
          problems: [{ about: 'e_xss', shot: 1, what: '<b onmouseover=alert(2)>bad</b>' }],
          drift: { box: xssDoc.boxes[0].id, words: '"><script>alert("drift")</script>' },
          continuity: { warnings: ['<iframe src="javascript:alert(3)"></iframe>'] },
        },
      },
      {
        id: 'b2',
        status: 'pending',
      },
    ],
  };

  assert.equal(sanitizeReportImageSrc('javascript:alert(1)'), '');
  assert.equal(sanitizeReportImageSrc('data:text/html;base64,PHNjcmlwdD4='), '');
  assert.equal(sanitizeReportImageSrc('//evil.example/x.png'), '');
  assert.equal(sanitizeReportImageSrc('/view?filename=ok.png'), '/view?filename=ok.png');
  assert.equal(escapeHtml('<script>"\'&'), '&lt;script&gt;&quot;&#39;&amp;');

  const { editor } = makeEditorHarness(xssDoc, xssStatus);
  // Override viewUrl so raw string passes through to test URL sanitizer directly
  editor.host.viewUrl = (f) => (typeof f === 'string' ? f : `/view?filename=${encodeURIComponent(f.filename)}`);

  const modal = editor.checks.continuitySheet;
  modal.open(editor.checks.sheetButton);
  modal.setPinSceneRoot(true);

  const clickedDownloads = [];
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => {
    const node = origCreate(tag);
    if (String(tag).toLowerCase() === 'a') {
      node.click = function recordClick() {
        clickedDownloads.push({ download: this.download, href: this.href });
      };
    }
    return node;
  };

  const fakePngBytes = new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10]);
  modal.exportBtn.focus();
  const exported = await modal.exportReport({
    generatedAt: '2026-12-26 06:30:00',
    fetchImpl: async (url) => {
      if (String(url).includes('valid_root_last.png')) {
        return {
          ok: true,
          headers: { get: () => 'image/png' },
          arrayBuffer: async () => fakePngBytes.buffer,
        };
      }
      throw new Error('offline');
    },
  });

  document.createElement = origCreate;

  assert.ok(exported);
  assert.equal(exported.embeddedCount, 1);
  assert.equal(clickedDownloads.length, 1);
  assert.match(clickedDownloads[0].download, /-storyboard-continuity-report\.html$/);
  // Focus restored cleanly to exportBtn (not dropped to document.body!)
  assert.equal(document.activeElement, modal.exportBtn);
  assert.equal(modal.exportBtn.disabled, false);

  const { html } = exported;
  assert.match(html, /<!DOCTYPE html>/);
  assert.match(html, /@media print/);
  assert.match(html, /page-break-inside:\s*avoid/);
  assert.match(html, /data:image\/png;base64,iVBORw0KGgo=/);
  assert.match(html, /Pinned Scene Root Anchor/);

  // Zero unescaped XSS tags or executable javascript: attributes
  assert.equal(html.includes('<script>'), false);
  assert.equal(html.includes('<svg onload'), false);
  assert.equal(html.includes('<img src=x onerror'), false);
  assert.equal(html.includes('<iframe'), false);
  assert.equal(/src\s*=\s*["']?javascript:/i.test(html), false);
  assert.equal(html.includes('xss_url'), false);
  assert.ok(html.includes('&lt;script&gt;alert(&quot;prompt&quot;)&lt;/script&gt;'));
});

test('window and document capture-phase Escape & document.body shortcut isolation closes ONLY Contact Sheet and never closes H3 Studio underneath', () => {
  setupContinuityDom();
  const doc = sampleMultiSceneDoc();
  const status = sampleMultiSceneStatus();
  let undoCount = 0;

  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 22,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    changed() {},
    hasVideo: () => true,
    feeding: () => false,
    undoStep() {},
    undo: () => { undoCount += 1; },
    redo: () => {},
    history: { entries: [], index: 0, endGroup() {}, canUndo: () => true, canRedo: () => false },
    savedBar: document.createElement('div'),
    title: () => 'Neon Rain Cut',
    watch: () => ({ running: false, turn: false }),
    runningBox: () => null,
    titleOf: (id) => String(id),
    progress: () => '',
    story: () => null,
    takes: async () => ({ ok: true, busy: false, box: { in_use: null, takes: [] }, bridge: null, patch: { in_use: null, takes: [] } }),
    bible: async () => ({ ok: true, entities: doc.bible.entities, subjects: [] }),
    runStoryCheck: async () => {},
  };

  const editor = new TimelineEditor(host);
  host.editor = editor;
  editor.setStatus(status);

  const studio = new Studio();
  studio.host = host;
  studio.root.hidden = false;
  document.body.append(studio.root);
  studio.borrow();

  const sheet = editor.checks.continuitySheet;
  sheet.open(editor.checks.sheetButton);
  assert.equal(sheet.isOpen, true);
  assert.equal(studio.root.hidden, false);

  // Simulate user clicking non-focusable area dropping activeElement/target to document.body (#106)
  document.activeElement = document.body;

  // 1) Ctrl+Z and Space on document.body while Contact Sheet is open MUST NOT trigger Studio undo or playback
  document.dispatchEvent({
    type: 'keydown',
    key: 'z',
    ctrlKey: true,
    bubbles: true,
    target: document.body,
  });
  document.dispatchEvent({
    type: 'keydown',
    key: ' ',
    code: 'Space',
    bubbles: true,
    target: document.body,
  });
  assert.equal(undoCount, 0);
  assert.equal(sheet.isOpen, true);
  assert.equal(studio.root.hidden, false);

  // 2) Escape dispatched on document with target: document.body closes ONLY Contact Sheet, leaving Studio open!
  document.dispatchEvent({
    type: 'keydown',
    key: 'Escape',
    bubbles: true,
    target: document.body,
  });
  assert.equal(sheet.isOpen, false);
  assert.equal(sheet.dialog.open, false);
  assert.equal(studio.root.hidden, false, 'Studio workspace must remain open underneath');

  // 3) Re-open and verify window capture-phase Escape AND native <dialog> cancel event also isolate cleanly
  sheet.open(editor.checks.sheetButton);
  assert.equal(sheet.isOpen, true);
  window.dispatchEvent({
    type: 'keydown',
    key: 'Escape',
    bubbles: true,
    target: document.body,
  });
  assert.equal(sheet.isOpen, false);
  assert.equal(studio.root.hidden, false);

  sheet.open(editor.checks.sheetButton);
  assert.equal(sheet.isOpen, true);
  sheet.dialog.dispatchEvent({
    type: 'cancel',
    bubbles: false,
    target: sheet.dialog,
  });
  assert.equal(sheet.isOpen, false);
  assert.equal(studio.root.hidden, false);
});

test('source guardrails: zero innerHTML assignments and zero forbidden legacy view strings', () => {
  const srcPath = fileURLToPath(new URL('../../web/h3c_continuity_sheet.mjs', import.meta.url));
  const source = fs.readFileSync(srcPath, 'utf8');
  const forbidden = new RegExp(`${['Canvas', 'view'].join('\\s+')}|${['H3', 'Canvas'].join('\\s+')}`, 'i');
  assert.equal(/\.innerHTML\b/.test(source), false, 'must not use innerHTML');
  assert.equal(forbidden.test(source), false, 'must remain free of legacy view strings');
});

test('ContinuitySheetModal Identity Consistency Matrix displays cast/location drift, CUSUM onset, 1-click anchor pinning, graceful 404 fallback, and clear missing-still copy', async () => {
  setupContinuityDom();
  let undoCount = 0;
  let commitCount = 0;
  const state = {
    version: 1,
    boxes: [
      { id: 'c1', frames: 73, cut: true, prompt: 'Mara enters diner.', memory: 'scene' },
      { id: 'c2', frames: 68, cut: false, prompt: 'Mara speaks.', memory: 'scene' },
      { id: 'c3', frames: 68, cut: false, prompt: 'Mara turns away.', memory: 'scene' },
    ],
  };
  const status = {
    ok: true,
    boxes: [
      { id: 'c1', status: 'done', video: { file: 'c1.mp4', frames: 73, fps: 24 } },
      { id: 'c2', status: 'done', video: { file: 'c2.mp4', frames: 68, fps: 24 } },
      { id: 'c3', status: 'next' },
    ],
  };
  const toasts = [];
  const editor = {
    state,
    status,
    selected: 0,
    readOnly: [],
    statusOf: (box) => status.boxes.find((b) => b.id === box.id) ?? null,
    host: {
      project: { name: 'demo' },
      context: () => 39,
      connected: () => ({ images: [] }),
      undoStep: () => { undoCount += 1; },
      showUndoToast: (msg) => { toasts.push(msg); },
    },
    commit: () => { commitCount += 1; },
  };

  // Rendered clip missing extracted boundary stills uses clear "No extracted boundary still" copy, while unrendered keeps "Unrendered"
  const sheetModel = buildContinuitySheetModel(editor);
  assert.match(sheetModel.clips[0].incomingThumb.fallbackText, /No extracted boundary still/i);
  assert.match(sheetModel.clips[2].incomingThumb.fallbackText, /Unrendered incoming frame/);

  // 1) Graceful 404 fallback when server endpoint is unavailable
  const modal404 = new ContinuitySheetModal(editor, {
    fetchImpl: async () => ({ ok: false, status: 404, json: async () => ({}) }),
  });
  modal404.open();
  assert.equal(modal404.dialog.getAttribute('data-h3c-surface'), '');
  modal404.setViewMode('matrix');
  await modal404.loadIdentityMatrix();
  assert.match(modal404.bodyEl.textContent, /not available/i);
  modal404.close({ restoreFocus: false });

  // 2) Populated Identity Matrix with cast cluster, CUSUM drift onset, alerts, and 1-click anchor pin
  const modalOk = new ContinuitySheetModal(editor, {
    fetchImpl: async () => ({
      ok: true,
      status: 200,
      json: async () => ({
        ok: true,
        drifted: true,
        drift_onset_index: 2,
        flagged_indices: [2],
        cast_clusters: {
          mara: {
            cluster_kind: 'cast',
            cluster_id: 'Mara',
            clip_indices: [0, 1, 2],
            root_fidelity: [1.0, 0.92, 0.61],
            adjacent_fidelity: [1.0, 0.92, 0.66],
            quality_health: [0.98, 0.95, 0.84],
            cusum_curve: [0.0, 0.04, 0.42],
            drifted: true,
            drift_onset_index: 2,
            flagged_clip_indices: [2],
          },
        },
        alerts: [{ cluster_id: 'Mara', drift_kind: 'gradual_generational_drift', drift_onset_index: 2, message: 'Cast identity drifted at Clip 3.' }],
        recommendations: [
          {
            box_id: 'c3',
            box_index: 2,
            drift_kinds: ['gradual_generational_drift'],
            memories: [{ box: 'c1', frame: 24, label: 'Mara root look' }],
          },
        ],
      }),
    }),
  });
  modalOk.open();
  modalOk.setViewMode('matrix');
  await modalOk.loadIdentityMatrix();

  assert.match(modalOk.bodyEl.textContent, /Identity Consistency Matrix/);
  assert.match(modalOk.bodyEl.textContent, /Drift onset · Clip 3/);
  assert.match(modalOk.bodyEl.textContent, /Cast identity drifted at Clip 3/);

  const pinBtn = findAll(modalOk.bodyEl, (n) => n.dataset?.action === 'apply-identity-anchors')[0];
  assert.ok(pinBtn, 'Renders 1-click Pin Anchors button');
  pinBtn.click();
  assert.equal(undoCount, 2);
  assert.equal(commitCount, 1);
  assert.equal(toasts.length, 1);
  assert.match(toasts[0], /1 visual memory anchor.*Clip 3/);
  assert.equal(state.boxes[2].memory, 'selected');
  assert.deepEqual(state.boxes[2].memories, [{ box: 'c1', frame: 24, label: 'Mara root look' }]);
  assert.equal(pinBtn.textContent, 'Pinned');
  modalOk.close({ restoreFocus: false });
});

function buildManyClipSheetModel(clipCount) {
  const boxes = Array.from({ length: clipCount }, (_, idx) => ({
    id: `perf_${idx + 1}`,
    frames: idx === 0 ? 73 : 68,
    cut: idx === 0,
    prompt: `Clip ${idx + 1} continuity frame.`,
  }));
  const status = {
    ok: true,
    boxes: boxes.map((box, idx) => ({
      id: box.id,
      status: 'done',
      first_thumb: thumbFile(`perf_${String(idx + 1).padStart(3, '0')}_first.png`),
      thumb: thumbFile(`perf_${String(idx + 1).padStart(3, '0')}_last.png`),
    })),
  };
  return buildContinuitySheetModel({ state: { boxes }, status });
}

test('exportStoryboardReportHtml enforces bounded concurrency, preserves identical HTML/embeddedCount on out-of-order completion, and clamps invalid concurrency values', async () => {
  const sheetModel = buildManyClipSheetModel(10); // 20 unique URLs
  const fixedTimestamp = '2026-12-30 12:00:00';

  const makeMockFetch = ({ reverseDelay = false } = {}) => {
    let inFlight = 0;
    let maxInFlight = 0;
    let callCount = 0;
    const fetchImpl = async (url) => {
      callCount += 1;
      inFlight += 1;
      if (inFlight > maxInFlight) maxInFlight = inFlight;
      const idx = callCount;
      const delayMs = reverseDelay ? Math.max(1, 22 - idx) : 10;
      await new Promise((resolve) => setTimeout(resolve, delayMs));
      inFlight -= 1;
      // Distinct bytes per URL so any mis-keyed map entry would alter the output HTML.
      const bytes = new Uint8Array([137, 80, 78, 71, ...Array.from(String(url).slice(-8), (ch) => ch.charCodeAt(0))]);
      return {
        ok: true,
        headers: { get: () => 'image/png; charset=binary' },
        arrayBuffer: async () => bytes.buffer,
      };
    };
    return { fetchImpl, stats: () => ({ maxInFlight, callCount }) };
  };

  // Serial baseline (concurrency: 1)
  const serialMock = makeMockFetch();
  const serialResult = await exportStoryboardReportHtml(sheetModel, {
    download: false,
    generatedAt: fixedTimestamp,
    concurrency: 1,
    fetchImpl: serialMock.fetchImpl,
  });
  assert.equal(serialMock.stats().maxInFlight, 1);
  assert.equal(serialMock.stats().callCount, 20);
  assert.equal(serialResult.embeddedCount, 20);

  // Bounded concurrency (concurrency: 4) with reverse delays forcing out-of-order completion
  const boundedMock = makeMockFetch({ reverseDelay: true });
  const boundedResult = await exportStoryboardReportHtml(sheetModel, {
    download: false,
    generatedAt: fixedTimestamp,
    concurrency: 4,
    fetchImpl: boundedMock.fetchImpl,
  });
  assert.equal(boundedMock.stats().callCount, 20);
  assert.equal(boundedMock.stats().maxInFlight, 4);
  assert.equal(boundedResult.embeddedCount, serialResult.embeddedCount);
  assert.equal(boundedResult.html, serialResult.html);

  // Invalid concurrency values (0, negative, NaN) clamp cleanly to default cap of 6
  for (const invalidConcurrency of [0, -3, Number.NaN]) {
    const mock = makeMockFetch();
    const res = await exportStoryboardReportHtml(sheetModel, {
      download: false,
      generatedAt: fixedTimestamp,
      concurrency: invalidConcurrency,
      fetchImpl: mock.fetchImpl,
    });
    assert.equal(mock.stats().maxInFlight, 6, `invalid concurrency ${String(invalidConcurrency)} should clamp to 6`);
    assert.equal(res.embeddedCount, 20);
    assert.equal(res.html, serialResult.html);
  }
});

test('exportStoryboardReportHtml handles data URLs, duplicates, failed/non-OK/empty fetches, embedImages=false, missing fetchImpl, and empty URL sets', async () => {
  const inlineDataUrl = 'data:image/png;base64,iVBORw0KGgo=';
  const sheetModel = {
    projectTitle: 'Edge Cases',
    fps: 24,
    totalClips: 3,
    totalScenes: 1,
    totalFrames: 200,
    totalTimecode: '00:00:08:08',
    renderedCount: 2,
    flaggedCount: 0,
    currentSceneNumber: 1,
    clips: [
      {
        id: 'c1',
        clipNumber: 1,
        sceneNumber: 1,
        sceneRootClipNumber: 1,
        isSceneRoot: true,
        isRendered: true,
        isFlagged: false,
        startFrame: 0,
        visibleFrames: 73,
        startTimecode: '00:00:00:00',
        durationText: '3.0s',
        join: { label: 'New scene', disconnected: false },
        memory: { label: 'Off' },
        castPills: [],
        promptSummary: 'Inline data + valid PNG',
        telemetry: { allWarnings: [], seamWarnings: [], visionProblems: [], holdWarnings: [] },
        incomingThumb: { kind: 'rendered', url: inlineDataUrl, fallbackText: '' },
        outgoingThumb: { kind: 'rendered', url: '/view?filename=ok.png', fallbackText: '' },
      },
      {
        id: 'c2',
        clipNumber: 2,
        sceneNumber: 1,
        sceneRootClipNumber: 1,
        isSceneRoot: false,
        isRendered: true,
        isFlagged: false,
        startFrame: 73,
        visibleFrames: 68,
        startTimecode: '00:00:03:01',
        durationText: '2.8s',
        join: { label: 'Continue', disconnected: false },
        memory: { label: 'Off' },
        castPills: [],
        promptSummary: 'Duplicate valid PNG + rejecting URL',
        telemetry: { allWarnings: [], seamWarnings: [], visionProblems: [], holdWarnings: [] },
        incomingThumb: { kind: 'rendered', url: '/view?filename=ok.png', fallbackText: '' },
        outgoingThumb: { kind: 'rendered', url: '/view?filename=reject.png', fallbackText: '' },
      },
      {
        id: 'c3',
        clipNumber: 3,
        sceneNumber: 1,
        sceneRootClipNumber: 1,
        isSceneRoot: false,
        isRendered: false,
        isFlagged: false,
        startFrame: 141,
        visibleFrames: 59,
        startTimecode: '00:00:05:21',
        durationText: '2.5s',
        join: { label: 'Continue', disconnected: false },
        memory: { label: 'Off' },
        castPills: [],
        promptSummary: 'Non-OK + empty buffer',
        telemetry: { allWarnings: [], seamWarnings: [], visionProblems: [], holdWarnings: [] },
        incomingThumb: { kind: 'rendered', url: '/view?filename=not_found.png', fallbackText: '' },
        outgoingThumb: { kind: 'rendered', url: '/view?filename=empty.png', fallbackText: '' },
      },
    ],
    scenes: [],
  };
  sheetModel.scenes = [{
    sceneNumber: 1,
    title: 'Scene 1',
    startTimecode: '00:00:00:00',
    endTimecode: '00:00:08:08',
    rootClip: sheetModel.clips[0],
    clips: sheetModel.clips,
  }];

  const fetchedUrls = [];
  const validBytes = new Uint8Array([1, 2, 3, 4]);
  const res = await exportStoryboardReportHtml(sheetModel, {
    download: false,
    generatedAt: '2026-12-30 12:00:00',
    concurrency: 3,
    fetchImpl: async (url) => {
      fetchedUrls.push(url);
      if (url.includes('ok.png')) {
        return { ok: true, headers: { get: () => 'image/webp' }, arrayBuffer: async () => validBytes.buffer };
      }
      if (url.includes('reject.png')) {
        throw new Error('network error');
      }
      if (url.includes('not_found.png')) {
        return { ok: false, status: 404, headers: { get: () => 'text/plain' }, arrayBuffer: async () => validBytes.buffer };
      }
      if (url.includes('empty.png')) {
        return { ok: true, headers: { get: () => 'image/png' }, arrayBuffer: async () => new Uint8Array(0).buffer };
      }
      throw new Error(`unexpected url ${url}`);
    },
  });

  // Deduplicated: ok.png fetched once, data:image/ never fetched
  assert.deepEqual(
    fetchedUrls.slice().sort(),
    ['/view?filename=empty.png', '/view?filename=not_found.png', '/view?filename=ok.png', '/view?filename=reject.png'],
  );
  // 2 embedded data URIs: inlineDataUrl + ok.png; failed/non-OK/empty fall back to their resolved URLs
  assert.equal(res.embeddedCount, 2);
  assert.ok(res.html.includes('data:image/webp;base64,AQIDBA=='));
  assert.ok(res.html.includes('/view?filename=reject.png'));
  assert.ok(res.html.includes('/view?filename=not_found.png'));
  assert.ok(res.html.includes('/view?filename=empty.png'));

  // embedImages: false and missing fetchImpl skip fetching altogether
  let calledWhenDisabled = 0;
  const noEmbedRes = await exportStoryboardReportHtml(sheetModel, {
    download: false,
    embedImages: false,
    fetchImpl: async () => { calledWhenDisabled += 1; throw new Error('should not fetch'); },
  });
  assert.equal(calledWhenDisabled, 0);
  assert.equal(noEmbedRes.embeddedCount, 1); // only pre-existing data:image/ URL

  const noFetchRes = await exportStoryboardReportHtml(sheetModel, {
    download: false,
    embedImages: true,
    fetchImpl: null,
  });
  assert.equal(noFetchRes.embeddedCount, 1);

  // Empty URL set completes cleanly
  const emptyModel = buildContinuitySheetModel({
    state: { boxes: [{ id: 'u1', frames: 73, cut: true, prompt: 'Unrendered clip' }] },
    status: { ok: true, boxes: [{ id: 'u1', status: 'pending' }] },
  });
  let calledOnEmpty = 0;
  const emptyRes = await exportStoryboardReportHtml(emptyModel, {
    download: false,
    fetchImpl: async () => { calledOnEmpty += 1; throw new Error('should not fetch'); },
  });
  assert.equal(calledOnEmpty, 0);
  assert.equal(emptyRes.embeddedCount, 0);
});

test('exportStoryboardReportHtml beats serial latency on 50 clips (100 unique URLs) with bounded default concurrency', async () => {
  const sheetModel = buildManyClipSheetModel(50); // 100 unique URLs
  const mockLatencyMs = 15;
  let inFlight = 0;
  let maxInFlight = 0;
  let fetched = 0;
  const pngBytes = new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10]);

  const startMs = performance.now();
  const result = await exportStoryboardReportHtml(sheetModel, {
    download: false,
    generatedAt: '2026-12-30 12:00:00',
    fetchImpl: async () => {
      fetched += 1;
      inFlight += 1;
      if (inFlight > maxInFlight) maxInFlight = inFlight;
      await new Promise((resolve) => setTimeout(resolve, mockLatencyMs));
      inFlight -= 1;
      return {
        ok: true,
        headers: { get: () => 'image/png' },
        arrayBuffer: async () => pngBytes.buffer,
      };
    },
  });
  const elapsedMs = performance.now() - startMs;

  assert.equal(fetched, 100);
  assert.equal(result.embeddedCount, 100);
  assert.equal(maxInFlight, 6);
  // Serial 100 * 15ms >= 1500ms; default concurrency 6 takes ~17 * 15ms (~260ms).
  assert.ok(elapsedMs < 900, `expected concurrent export (<900ms) to beat serial ~1500ms, got ${elapsedMs.toFixed(1)}ms`);
});

test('ContinuitySheetModal renders inline Retry button on matrix error and recovers on click', async () => {
  setupContinuityDom();
  const state = {
    version: 1,
    boxes: [
      { id: 'c1', frames: 73, cut: true, prompt: 'Shot 1.' },
      { id: 'c2', frames: 68, cut: false, prompt: 'Shot 2.' },
    ],
  };
  const status = {
    ok: true,
    boxes: [
      { id: 'c1', status: 'done', video: { file: 'c1.mp4', frames: 73, fps: 24 } },
      { id: 'c2', status: 'done', video: { file: 'c2.mp4', frames: 68, fps: 24 } },
    ],
  };
  const editor = {
    state,
    status,
    selected: 0,
    readOnly: [],
    statusOf: (box) => status.boxes.find((b) => b.id === box.id) ?? null,
    host: { project: { name: 'retry-proj' }, context: () => 39, connected: () => ({ images: [] }) },
  };

  let calls = 0;
  let resolveSecond = null;
  const modal = new ContinuitySheetModal(editor, {
    fetchImpl: async (url) => {
      assert.equal(url, '/h3c/timeline/identity-matrix');
      calls += 1;
      if (calls === 1) {
        return { ok: false, status: 500, json: async () => ({ ok: false, error: 'Identity analyzer timed out.' }) };
      }
      await new Promise((resolve) => { resolveSecond = resolve; });
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          drifted: false,
          drift_onset_index: null,
          flagged_indices: [],
          cast_clusters: {
            mara: {
              cluster_kind: 'cast',
              cluster_id: 'Mara',
              clip_indices: [0, 1],
              root_fidelity: [1.0, 0.96],
              adjacent_fidelity: [1.0, 0.96],
              quality_health: [0.98, 0.97],
              cusum_curve: [0.0, 0.01],
              drifted: false,
            },
          },
          alerts: [],
          recommendations: [],
        }),
      };
    },
  });

  modal.open();
  modal.viewMode = 'matrix';
  await modal.loadIdentityMatrix();

  assert.equal(calls, 1);
  assert.match(modal.bodyEl.textContent, /Identity analyzer timed out\./);
  const retryBtn = findAll(modal.bodyEl, (n) => n.tagName === 'BUTTON' && n.dataset?.action === 'retry-identity-matrix')[0];
  assert.ok(retryBtn, 'renders inline Retry button inside error box');
  assert.equal(retryBtn.textContent, 'Retry');
  assert.equal(retryBtn.classList.contains('h3ccs-btn'), true);

  let defaultPrevented = false;
  let propagationStopped = false;
  document.activeElement = retryBtn;
  retryBtn.dispatchEvent({
    type: 'click',
    bubbles: true,
    preventDefault() { defaultPrevented = true; },
    stopPropagation() { propagationStopped = true; },
  });
  assert.equal(defaultPrevented, true);
  assert.equal(propagationStopped, true);
  assert.equal(document.activeElement, modal.dialog, 'activating focused Retry moves focus to dialog instead of document.body');
  assert.equal(modal.identityMatrixLoading, true);
  assert.equal(calls, 2);

  resolveSecond();
  await new Promise((r) => setTimeout(r, 10));

  assert.equal(modal.identityMatrixLoading, false);
  assert.equal(modal.identityMatrixError, '');
  assert.ok(modal.identityMatrix);
  assert.match(modal.bodyEl.textContent, /Consistent/);
  modal.close({ restoreFocus: false });
});

test('ContinuitySheetModal drops out-of-order, post-switch, and post-close identity matrix responses without clobbering state or loading', async () => {
  setupContinuityDom();
  const state = {
    version: 1,
    boxes: [
      { id: 'c1', frames: 73, cut: true, prompt: 'Shot 1.' },
      { id: 'c2', frames: 68, cut: false, prompt: 'Shot 2.' },
    ],
  };
  const status = {
    ok: true,
    boxes: [
      { id: 'c1', status: 'done' },
      { id: 'c2', status: 'done' },
    ],
  };
  let currentProjectId = 'proj-a';
  let currentSequenceName = 'seq-a';
  const editor = {
    state,
    status,
    selected: 0,
    readOnly: [],
    statusOf: (box) => status.boxes.find((b) => b.id === box.id) ?? null,
    // Matches production editor.host adapter shape (projectId & sequenceName functions, no story.title)
    host: {
      projectId: () => currentProjectId,
      sequenceName: () => currentSequenceName,
      context: () => 39,
      connected: () => ({ images: [] }),
    },
  };

  const pending = [];
  const modal = new ContinuitySheetModal(editor, {
    fetchImpl: () => new Promise((resolve, reject) => {
      pending.push({ resolve, reject });
    }),
  });

  modal.open();
  modal.viewMode = 'matrix';

  // 1) Out-of-order concurrent requests: req1 rejects after req2 starts; req2 stays loading and wins
  const p1 = modal.loadIdentityMatrix();
  const p2 = modal.loadIdentityMatrix();
  assert.equal(pending.length, 2);
  assert.equal(modal.identityMatrixLoading, true);

  pending[0].reject(new Error('stale network failure'));
  await p1;
  assert.equal(modal.identityMatrixLoading, true, 'older rejection must not clear loading for newer request');
  assert.equal(modal.identityMatrixError, '', 'older rejection must not write stale error');

  pending[1].resolve({
    ok: true,
    status: 200,
    json: async () => ({
      ok: true,
      drifted: false,
      clips: [{ id: 'c1' }, { id: 'c2' }],
      cast_clusters: {},
      alerts: [],
      recommendations: [],
    }),
  });
  await p2;
  assert.equal(modal.identityMatrixLoading, false);
  assert.equal(modal.identityMatrixError, '');
  assert.equal(modal.identityMatrix?.drifted, false);

  // 2) Project switch while latest request is in flight: late Project A response is dropped AND loading is unwedged
  const p3 = modal.loadIdentityMatrix();
  assert.equal(pending.length, 3);
  assert.equal(modal.identityMatrixLoading, true);

  currentProjectId = 'proj-b';
  currentSequenceName = 'seq-b';
  pending[2].resolve({
    ok: true,
    status: 200,
    json: async () => ({
      ok: true,
      drifted: true,
      clips: [{ id: 'stale-a' }],
      cast_clusters: {},
      alerts: [],
      recommendations: [],
    }),
  });
  await p3;
  assert.equal(modal.identityMatrix, null, 'stale Project A response must not leak into Project B');
  assert.equal(modal.identityMatrixError, '');
  assert.equal(modal.identityMatrixLoading, false, 'in-flight project switch on latest token must not wedge loading=true');
  const refreshBtn = findAll(modal.bodyEl, (n) => n.dataset?.action === 'refresh-identity-matrix')[0];
  assert.equal(refreshBtn?.disabled, false, 'Refresh Matrix button is re-enabled after unwedging');

  // 3) Re-opening in viewMode === 'matrix' after mid-load close() auto-loads instead of showing false empty state
  const p4 = modal.loadIdentityMatrix();
  assert.equal(pending.length, 4);
  assert.equal(modal.identityMatrixLoading, true);
  modal.close({ restoreFocus: false });
  assert.equal(modal.identityMatrixLoading, false);

  pending[3].resolve({
    ok: true,
    status: 200,
    json: async () => ({
      ok: true,
      drifted: true,
      clips: [{ id: 'after-close' }],
    }),
  });
  await p4;
  assert.equal(modal.identityMatrix, null, 'response arriving after close must be dropped');
  assert.equal(modal.identityMatrixError, '');

  // Reopen while still in viewMode === 'matrix' -> automatically kicks off a fresh matrix load
  modal.open();
  assert.equal(pending.length, 5, 'reopening in matrix mode with empty cache auto-triggers loadIdentityMatrix()');
  assert.equal(modal.identityMatrixLoading, true);
  pending[4].resolve({
    ok: true,
    status: 200,
    json: async () => ({
      ok: true,
      drifted: false,
      clips: [{ id: 'proj-b-1' }],
      cast_clusters: {},
      alerts: [],
      recommendations: [],
    }),
  });
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(modal.identityMatrixLoading, false);
  assert.equal(modal.identityMatrix?.clips?.[0]?.id, 'proj-b-1');

  // 4) Switching projects while modal is closed and reopening in matrix mode clears old cache and auto-loads new project
  modal.close({ restoreFocus: false });
  currentProjectId = 'proj-c';
  currentSequenceName = 'seq-c';
  modal.open();
  assert.equal(modal.identityMatrix, null);
  assert.equal(pending.length, 6, 'reopening on new project in matrix mode auto-loads new project matrix');
  assert.equal(modal.identityMatrixLoading, true);

  // 5) resetForProject() closes without restoring focus, clears cached matrix/error/loading, and resets viewMode
  const opener = document.createElement('button');
  modal.opener = opener;
  document.activeElement = modal.closeBtn;
  modal.resetForProject();
  assert.equal(modal.isOpen, false);
  assert.equal(modal.viewMode, 'sheet');
  assert.equal(modal.identityMatrix, null);
  assert.equal(modal.identityMatrixError, '');
  assert.equal(modal.identityMatrixLoading, false);
  assert.notEqual(document.activeElement, opener, 'resetForProject must not restore focus to old opener');
});

test('buildContinuitySheetModel exposes non-enumerable trackIndex and indexes multi-track status and Bible entity matchers', () => {
  const state = {
    version: 1,
    tracks: [
      { id: 'v1', name: 'V1', type: 'video', order: 0 },
      { id: 'v2', name: 'V2', type: 'video', order: 1 },
    ],
    bible: {
      entities: [
        { id: 'ent_aria', name: 'Aria', kind: 'character', aliases: ['Detective Aria'], pictures: ['image1'] },
        { id: 'ent_roof', name: 'Neon Rooftop', kind: 'place', aliases: ['Rooftop'], pictures: [] },
      ],
    },
    bridges: [{ before: 'b3', mode: 'insert', bypass: false }],
    boxes: [
      { id: 'b1', track: 'v1', start: 0, frames: 56, cut: true, new_scene: true, prompt: 'Detective Aria arrives at the Rooftop.' },
      { id: 'b2', track: 'v2', start: 0, frames: 56, cut: true, prompt: 'Close-up of @image1 in rain.' },
      { id: 'b3', track: 'v1', start: 56, frames: 51, cut: false, prompt: 'Aria steps forward.' },
    ],
  };
  const status = {
    boxes: [
      { id: 'b3', status: 'done', video: 'b3.mp4', first_thumb: 'b3_f.png', thumb: 'b3_l.png' },
      { id: 'b1', status: 'done', video: 'b1.mp4', first_thumb: 'b1_f.png', thumb: 'b1_l.png' },
      { id: 'b2', status: 'outdated', video: 'b2.mp4', first_thumb: 'b2_f.png', thumb: 'b2_l.png' },
    ],
    bridges: [{ box: 'b3', status: 'problem', note: 'Bridge mismatch' }],
  };

  const sheet = buildContinuitySheetModel({ state, status, context: 39, selectedIndex: 0 });
  assert.ok(sheet.trackIndex && sheet.trackIndex.enabled === true, 'buildContinuitySheetModel must expose trackIndex for downstream reuse');
  assert.equal(Object.keys(sheet).includes('trackIndex'), false, 'trackIndex must be non-enumerable to preserve serialized sheet shape');
  assert.equal(sheet.totalFrames, 107);
  assert.deepEqual(sheet.clips[0].castPills.map((p) => p.id), ['ent_aria', 'ent_roof']);
  assert.deepEqual(sheet.clips[1].castPills.map((p) => p.id), ['ent_aria']);
  assert.deepEqual(sheet.clips[2].castPills.map((p) => p.id), ['ent_aria']);
  assert.equal(sheet.clips[0].renderStatus, 'done');
  assert.equal(sheet.clips[1].renderStatus, 'outdated');
  assert.equal(sheet.clips[2].join.kind, 'bridge');
  assert.ok(sheet.clips[2].telemetry.timelineWarnings.some((w) => w.includes('Bridge mismatch')));
});

test('buildContinuitySheetModel propagates clip color and colorName and Continuity Sheet views preserve color metadata', () => {
  setupContinuityDom();
  const state = {
    version: 1,
    boxes: [
      { id: 'c1', frames: 48, exact: true, seed: 1, cut: true, new_scene: true, color: '#4ea1f3', prompt: 'Blue opening shot.' },
      { id: 'c2', frames: 48, exact: true, seed: 2, cut: false, color: '#52C48A', prompt: 'Green reaction shot.' },
      { id: 'c3', frames: 48, exact: true, seed: 3, cut: false, prompt: 'Unlabeled shot.' },
    ],
  };
  const { editor } = makeEditorHarness(state);
  const sheet = buildContinuitySheetModel(editor);
  assert.equal(sheet.clips.length, 3);
  assert.equal(sheet.clips[0].color, '#4EA1F3');
  assert.equal(sheet.clips[0].colorName, 'Blue');
  assert.equal(sheet.clips[1].color, '#52C48A');
  assert.equal(sheet.clips[1].colorName, 'Green');
  assert.equal(sheet.clips[2].color, '');
  assert.equal(sheet.clips[2].colorName, '');

  // HTML report export preserves color data attributes and CSS variable
  const html = renderStoryboardReportHtml(sheet);
  assert.match(html, /data-clip-id="c1"[^>]*data-clip-color="#4EA1F3"[^>]*data-clip-color-name="Blue"/);
  assert.match(html, /data-clip-id="c2"[^>]*data-clip-color="#52C48A"[^>]*data-clip-color-name="Green"/);
  assert.doesNotMatch(html, /data-clip-id="c3"[^>]*data-clip-color=/);

  // ContinuitySheetModal card preserves color metadata
  const modal = new ContinuitySheetModal(editor);
  modal.open();
  const cards = findAll(modal.dialog, (n) => n.classList?.contains('h3ccs-card'));
  assert.equal(cards.length, 3);
  assert.equal(cards[0].dataset.clipColor, '#4EA1F3');
  assert.equal(cards[0].dataset.clipColorName, 'Blue');
  assert.equal(cards[0].style['--h3c-clip-color'] || cards[0].style.getPropertyValue?.('--h3c-clip-color'), '#4EA1F3');
  assert.equal(cards[1].dataset.clipColor, '#52C48A');
  assert.equal(cards[1].dataset.clipColorName, 'Green');
  assert.equal(cards[2].dataset.clipColor, undefined);
  modal.close({ restoreFocus: false });
});

test('renderStoryboardReportHtml and ContinuitySheetModal reject untrusted/malformed clip.color to prevent CSS injection', () => {
  setupContinuityDom();
  const state = {
    version: 1,
    boxes: [
      { id: 'c1', frames: 48, exact: true, seed: 1, cut: true, new_scene: true, color: '#4EA1F3', prompt: 'Shot 1.' },
      { id: 'c2', frames: 48, exact: true, seed: 2, cut: false, prompt: 'Shot 2.' },
    ],
  };
  const { editor } = makeEditorHarness(state);
  const sheet = buildContinuitySheetModel(editor);

  // Inject synthetic untrusted CSS payload directly into sheetModel
  sheet.clips[0].color = '#4EA1F3; background-image: url(https://evil.example/leak)';
  sheet.clips[0].colorName = 'Injected';
  sheet.clips[1].color = '#52c48a'; // valid lowercase hex should still normalize cleanly
  sheet.clips[1].colorName = '';

  const html = renderStoryboardReportHtml(sheet);
  assert.doesNotMatch(html, /background-image|evil\.example/, 'Untrusted CSS payload must never appear in exported HTML');
  assert.doesNotMatch(html, /data-clip-id="c1"[^>]*data-clip-color=/, 'Malformed clip.color omits data-clip-color');
  assert.doesNotMatch(html, /data-clip-id="c1"[^>]*--h3c-clip-color/, 'Malformed clip.color omits inline style');
  assert.match(html, /data-clip-id="c2"[^>]*data-clip-color="#52C48A"[^>]*data-clip-color-name="Green"[^>]*style="--h3c-clip-color:#52C48A"/);

  // ContinuitySheetModal._renderClipCard must also reject malformed clip.color and normalize valid hex
  const modal = new ContinuitySheetModal(editor);
  const badCard = modal._renderClipCard(sheet.clips[0], sheet.scenes[0].rootClip);
  assert.equal(badCard.dataset.clipColor, undefined, 'Modal card omits data-clip-color for malformed color');
  assert.equal(badCard.style['--h3c-clip-color'] || badCard.style.getPropertyValue?.('--h3c-clip-color') || '', '');

  const goodCard = modal._renderClipCard(sheet.clips[1], sheet.scenes[0].rootClip);
  assert.equal(goodCard.dataset.clipColor, '#52C48A', 'Modal card normalizes valid lowercase hex');
  assert.equal(goodCard.dataset.clipColorName, 'Green');
});


