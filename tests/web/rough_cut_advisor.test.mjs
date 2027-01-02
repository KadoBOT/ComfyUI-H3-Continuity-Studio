import assert from 'node:assert/strict';
import test from 'node:test';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import { homedir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { findAll, installDom } from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs?v=7b0681b2664b';
import { EditHistory } from '../../web/h3c_history.mjs?v=357d9cc23bca';
import { TimelineEditor } from '../../web/h3c_timeline_editor.mjs?v=ab59070837af';
import { Studio } from '../../web/h3c_studio.mjs?v=122ceac9261a';
import {
  STYLE_ID,
  analyzeSequencePacing,
  applyRoughCutTrims,
  openRoughCutAdvisorModal,
  summarizeSelectedTrims,
} from '../../web/h3c_rough_cut_advisor.mjs?v=fc747f42de46';

const ROOT = fileURLToPath(new URL('../..', import.meta.url));

function resolvePythonBin() {
  if (process.env.H3_PYTHON && fs.existsSync(process.env.H3_PYTHON)) return process.env.H3_PYTHON;
  const portable = path.join(homedir(), 'ComfyUI', 'ComfyUI_windows_portable', 'python_embeded', 'python.exe');
  if (fs.existsSync(portable)) return portable;
  const dPortable = 'D:\\Projects\\ComfyUI_windows_portable\\python_embeded\\python.exe';
  if (fs.existsSync(dPortable)) return dPortable;
  for (const candidate of ['python3', 'python']) {
    const probe = spawnSync(candidate, ['-c', 'import sys; assert sys.version_info >= (3, 10)'], { encoding: 'utf8' });
    if (probe.status === 0) return candidate;
  }
  return 'python';
}

function setupModalDom() {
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
  proto.showModal = function showModal() { this.open = true; };
  proto.close = function close(value) {
    if (value !== undefined) this.returnValue = String(value);
    if (!this.open) return;
    this.open = false;
    this.dispatchEvent({ type: 'close', bubbles: false, preventDefault() {}, stopPropagation() {}, stopImmediatePropagation() {} });
  };
  proto.focus = function focus() { document.activeElement = this; };
  proto.blur = function blur() { if (document.activeElement === this) document.activeElement = null; };
  proto.getBoundingClientRect = () => ({ left: 0, top: 0, right: 900, bottom: 600, width: 900, height: 600 });
  proto.getClientRects = () => [proto.getBoundingClientRect()];
  proto.setCustomValidity = () => {};
  proto.checkValidity = () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.scrollIntoView = () => {};
  proto.pause = () => {};
  proto.play = () => Promise.resolve();
  proto.load = () => {};
  proto.insertBefore = function insertBefore(node, ref) {
    node.remove();
    const at = ref ? this.childNodes.indexOf(ref) : -1;
    if (at >= 0) this.childNodes.splice(at, 0, node);
    else this.childNodes.push(node);
    node.parentNode = this;
    return node;
  };
  proto.click = function click() {
    if (this.disabled) return;
    if (this.tagName === 'INPUT' && this.type === 'checkbox') {
      this.checked = !this.checked;
      this.dispatchEvent({ type: 'change', target: this, bubbles: true, preventDefault() {}, stopPropagation() {} });
    }
    this.dispatchEvent({ type: 'click', target: this, bubbles: true, button: 0, preventDefault() {}, stopPropagation() {} });
  };
  proto.matches = function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return String(selector || '').split(',').some((raw) => {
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
      for (const cls of classes) if (!this.classList?.contains(cls)) return false;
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
    const parts = String(selector || '').split(',').map((p) => p.trim()).filter(Boolean);
    return findAll(this, (node) => node !== this && parts.some((p) => node.matches?.(p)));
  };
  proto.querySelector = function querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; };

  const patchStyle = (node) => {
    node.style.setProperty = function setProperty(k, v) { this[k] = v; };
    node.style.removeProperty = function removeProperty(k) { delete this[k]; };
    return node;
  };
  patchStyle(body);
  patchStyle(docEl);
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => patchStyle(origCreate(tag));
  document.getElementById = (id) => findAll(document.head, (n) => n.id === id)[0]
    ?? findAll(document.body, (n) => n.id === id)[0]
    ?? null;

  // W3C capture + bubble event targets on independent window and document objects!
  const makeListenerStore = () => {
    const capture = new Map();
    const bubble = new Map();
    return {
      capture,
      bubble,
      add(type, fn, opts) {
        const useCap = typeof opts === 'boolean' ? opts : Boolean(opts?.capture);
        const map = useCap ? capture : bubble;
        if (!map.has(type)) map.set(type, []);
        const arr = map.get(type);
        if (!arr.includes(fn)) arr.push(fn);
      },
      remove(type, fn, opts) {
        const useCap = typeof opts === 'boolean' ? opts : Boolean(opts?.capture);
        const map = useCap ? capture : bubble;
        map.set(type, (map.get(type) ?? []).filter((item) => item !== fn));
      },
      count(type) {
        return (capture.get(type)?.length ?? 0) + (bubble.get(type)?.length ?? 0);
      },
    };
  };

  const winStore = makeListenerStore();
  const docStore = makeListenerStore();

  document.addEventListener = (t, fn, opts) => docStore.add(t, fn, opts);
  document.removeEventListener = (t, fn, opts) => docStore.remove(t, fn, opts);

  const winObj = {
    innerWidth: 1440,
    innerHeight: 900,
    addEventListener: (t, fn, opts) => winStore.add(t, fn, opts),
    removeEventListener: (t, fn, opts) => winStore.remove(t, fn, opts),
    matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
  };
  globalThis.window = winObj;
  globalThis.innerWidth = 1440;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = winObj.matchMedia;
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  const ls = new Map();
  globalThis.localStorage = {
    getItem: (k) => ls.get(k) ?? null,
    setItem: (k, v) => ls.set(k, String(v)),
  };
  globalThis.CustomEvent = class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.cancelable = Boolean(init.cancelable);
      this.detail = init.detail;
      this.defaultPrevented = false;
    }
    preventDefault() { this.defaultPrevented = true; }
    stopPropagation() { this._stopped = true; }
    stopImmediatePropagation() { this._stopped = true; this._immediateStopped = true; }
  };
  globalThis.getComputedStyle = () => ({ getPropertyValue: () => '', paddingLeft: '0px', paddingRight: '0px' });

  // Full W3C capture (window -> document -> ancestors -> target) + bubble dispatch helper!
  const dispatchW3CKey = (target, init = {}) => {
    const ev = {
      type: 'keydown',
      key: init.key ?? '',
      ctrlKey: Boolean(init.ctrlKey),
      metaKey: Boolean(init.metaKey),
      shiftKey: Boolean(init.shiftKey),
      altKey: Boolean(init.altKey),
      repeat: Boolean(init.repeat),
      bubbles: init.bubbles !== false,
      target,
      defaultPrevented: false,
      _stopped: false,
      _immediateStopped: false,
      preventDefault() { this.defaultPrevented = true; },
      stopPropagation() { this._stopped = true; },
      stopImmediatePropagation() { this._stopped = true; this._immediateStopped = true; },
    };

    const chain = [];
    for (let cur = target; cur; cur = cur.parentNode) chain.unshift(cur);

    const runList = (list) => {
      for (const fn of [...(list ?? [])]) {
        fn(ev);
        if (ev._immediateStopped) return;
      }
    };

    // Capture phase: window -> document
    runList(winStore.capture.get('keydown'));
    if (ev._stopped) return ev;
    runList(docStore.capture.get('keydown'));
    if (ev._stopped) return ev;

    // Target + Bubble phase through DOM elements -> document -> window
    for (let i = chain.length - 1; i >= 0; i -= 1) {
      const node = chain[i];
      runList(node.listeners?.get('keydown'));
      if (ev._stopped || !ev.bubbles) return ev;
    }
    runList(docStore.bubble.get('keydown'));
    if (ev._stopped) return ev;
    runList(winStore.bubble.get('keydown'));
    return ev;
  };

  return { body, winStore, docStore, dispatchW3CKey };
}

test('1:1 Python <-> JS parity on multi-scene sequence with seam_freeze, holds, dialogue pad, bridges, patches & outliers', () => {
  const fixtureState = {
    version: 1,
    prompt: 'Tense interrogation.',
    audio_clips: [
      { slot: 'audio1', start: 0.0, source_start: 5.0, duration: 20.0 },
    ],
    timed_text: {
      version: 1,
      enabled: true,
      sync_audio: true,
      audio_slot: 'audio1',
      start: 0.0,
      source_start: 0.0,
      duration: 20.0,
      cues: [],
      words: [
        // Clip 1 [0..90f = 0..3.75s]: first word at 5.75s -> movie 0.75s (18f), last word at 7.25s -> movie 2.25s (54f)
        { id: 'w1', start: 5.75, end: 6.2, text: 'Where' },
        { id: 'w2', start: 6.3, end: 7.25, text: 'is-it?' },
      ],
    },
    bridges: [
      { before: 'c5', mode: 'insert', frames: 20, bypass: false },
    ],
    boxes: [
      { id: 'c1', frames: 90, exact: true, cut: true, new_scene: true, prompt: 'Detective asks' },
      // c2 continues c1 and is rendered -> wait: let's test c2 as cut with seam_freeze + active patch!
      {
        id: 'c2',
        frames: 73,
        cut: true,
        prompt: 'Suspect flinches',
        patches: [{ id: 'p1', kind: 'ai_chunk', in_frame: 6, out_frame: 66, bypass: false }],
      },
      // c3 + c4 continuing chain where c4 is rendered (locks c3 tail!)
      { id: 'c3', frames: 73, cut: true, prompt: 'Camera tracks across table' },
      { id: 'c4', frames: 68, cut: false, prompt: 'Continuous push in' },
      // c5 has active incoming bridge + silent dragging outlier (> 2.2x scene median 73f -> 175f)
      { id: 'c5', frames: 175, cut: true, prompt: 'Long silent clock shot' },
    ],
  };

  const fixtureStatus = {
    ok: true,
    boxes: [
      {
        id: 'c1',
        status: 'done',
        check: {
          seam_freeze: { frozen: true, head_duplicate: true },
          speed_ratio: { ratio: 0.4, flagged: true },
          holds: [{ start_ms: 2300, frames: 34, join: false }],
        },
      },
      {
        id: 'c2',
        status: 'done',
        check: {
          seam_freeze: true,
          holds: [{ start_frame: 0, frames: 12 }, { start_frame: 55, frames: 18 }],
        },
      },
      {
        id: 'c3',
        status: 'done',
        video: { file: 'c3.mp4', frames: 73 },
        check: { holds: [{ start_frame: 35, frames: 38 }] },
      },
      {
        id: 'c4',
        status: 'done',
        video: { file: 'c4.mp4', frames: 68 },
      },
      {
        id: 'c5',
        status: 'done',
        check: {},
      },
    ],
  };

  const jsAnalysis = analyzeSequencePacing(fixtureState, fixtureStatus, {
    contextFrames: 22,
    speechPadFrames: 4,
  });
  const jsSubSum = summarizeSelectedTrims(jsAnalysis, ['c1', 'c5']);
  const jsApplied = applyRoughCutTrims(fixtureState, jsAnalysis.opportunities);

  const pyScript = [
    'import importlib.util, json, os, sys',
    'mod_path = os.path.join(os.getcwd(), "h3_continuity", "pacing_rough_cut.py")',
    'spec = importlib.util.spec_from_file_location("pacing_rough_cut", mod_path)',
    'mod = importlib.util.module_from_spec(spec)',
    'sys.modules["pacing_rough_cut"] = mod',
    'spec.loader.exec_module(mod)',
    'payload = json.loads(sys.stdin.read())',
    'a = mod.analyze_sequence_pacing(payload["state"], payload["status"], context_frames=22, speech_pad_frames=4)',
    's = mod.summarize_selected_trims(a, ["c1", "c5"])',
    'ap = mod.apply_rough_cut_trims(payload["state"], a["opportunities"])',
    'print(json.dumps({"analysis": a, "summary": s, "applied": ap}))',
  ].join('\n');

  const pyRes = spawnSync(resolvePythonBin(), ['-c', pyScript], {
    cwd: ROOT,
    input: JSON.stringify({ state: fixtureState, status: fixtureStatus }),
    encoding: 'utf8',
  });
  assert.equal(pyRes.status, 0, `Python parity check failed: ${pyRes.stderr}`);
  const pyOut = JSON.parse(pyRes.stdout);

  assert.deepEqual(jsAnalysis, pyOut.analysis, 'JS and Python analyzeSequencePacing must match 1:1');
  assert.deepEqual(jsSubSum, pyOut.summary, 'JS and Python summarizeSelectedTrims must match 1:1');
  assert.deepEqual(jsApplied, pyOut.applied, 'JS and Python applyRoughCutTrims must match 1:1');

  // Verify key domain invariants on the parity output:
  const c1 = jsAnalysis.clips[0];
  assert.equal(c1.suggested_trim_in, 14, 'c1 head trim stops 4f before word at frame 18');
  assert.equal(c1.suggested_trim_out, 58, 'c1 tail trim stops 4f after word at frame 54');
  const c2 = jsAnalysis.clips[1];
  assert.equal(c2.suggested_trim_in, 6, 'c2 head trim clamped to active patch in_frame=6');
  assert.equal(c2.suggested_trim_out, 66, 'c2 tail trim clamped to active patch out_frame=66');
  const c3 = jsAnalysis.clips[2];
  assert.equal(c3.tail_blocked_reason, 'rendered_downstream_continuation', 'c3 tail protected by rendered continuing c4');
  assert.equal(c3.tail_trim_frames, 0);
  const c5 = jsAnalysis.clips[4];
  assert.equal(c5.head_blocked_reason, 'active_incoming_bridge', 'c5 head protected by active bridge');
  assert.equal(c5.is_pacing_outlier, true, 'c5 flagged as >2.2x scene median outlier');
  assert.ok(c5.tail_trim_frames > 0, 'silent outlier c5 receives gentle tail trim');

  // Verify zero carryConflict or dropConflict on the tightened timeline!
  for (let i = 0; i < jsApplied.timeline.boxes.length; i += 1) {
    assert.equal(model.carryConflict(jsApplied.timeline, i, 22), '');
    assert.equal(model.dropConflict(jsApplied.timeline, i, 22), '');
  }
});

test('Interactive Rough-Cut Advisor modal: KPIs, SVG rhythm chart, audition h3c-play-region & 1-click single-undo tighten', async () => {
  const { body } = setupModalDom();

  const initialDoc = {
    version: 1,
    prompt: 'Action chase.',
    timed_text: [
      // Clip 1 [0..90f = 0..3.75s]: word at [0.50s..1.50s] = [12f..36f]; malicious XSS payload in text!
      { start: 0.5, end: 1.5, text: '<img src=x onerror=alert(1)>Go!' },
    ],
    boxes: [
      { id: 'b1', frames: 90, exact: true, cut: true, new_scene: true, prompt: 'Shout and run', seed: 1 },
      { id: 'b2', frames: 90, exact: true, cut: true, prompt: 'Jump fence', seed: 2 },
      { id: 'b3', frames: 73, cut: true, prompt: 'Land clean', seed: 3 },
    ],
  };

  const history = new EditHistory({ timeline: structuredClone(initialDoc) });
  let editor;
  const host = {
    text: JSON.stringify(initialDoc),
    read() { return this.text; },
    write(val) { this.text = val; },
    context: () => 22,
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: (f) => `/view?filename=${encodeURIComponent(f?.filename || 'clip.mp4')}`,
    undoStep() { history.endGroup(); },
    changed() {
      history.record({ timeline: JSON.parse(this.text) }, 'Tighten rough cut', history.group);
    },
    hasVideo: () => true,
  };
  editor = new TimelineEditor(host);
  editor.status = {
    ok: true,
    boxes: [
      { id: 'b1', status: 'done', check: { seam_freeze: true, holds: [{ start_frame: 40, frames: 50 }] } },
      { id: 'b2', status: 'done', check: { seam_freeze: true, holds: [{ start_frame: 0, frames: 10 }, { start_frame: 55, frames: 35 }] } },
      { id: 'b3', status: 'done', check: {} },
    ],
  };
  editor.statusById = new Map(editor.status.boxes.map((b) => [b.id, b]));
  editor.stale = false;

  // Verify ExpandedTimeline top bar no longer mounts the standalone Rough-Cut button (moved to shared Assistants menu)
  const et = editor.expandedTimeline;
  body.append(et.root);
  et.setActive(true);
  const toolbarBtn = findAll(et.controlBar, (n) => n.dataset?.action === 'open-rough-cut-advisor')[0];
  assert.equal(toolbarBtn, undefined, 'ExpandedTimeline controlBar omits standalone Rough-Cut button');

  // Verify Compact Timeline direct launch via editor.openRoughCutAdvisor({ opener }) + focus restoration
  const compactOpener = document.createElement('button');
  body.append(compactOpener);
  const compactPromise = editor.openRoughCutAdvisor({ opener: compactOpener });
  const compactDialog = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3crc-dialog'))[0];
  assert.ok(compactDialog && compactDialog.open, 'Rough-Cut Advisor opens directly from Compact Timeline');
  const closeBtn = findAll(compactDialog, (n) => n.classList?.contains('h3crc-close') || n.dataset?.action === 'cancel-rough-cut')[0];
  assert.ok(closeBtn, 'Rough-Cut Advisor has close button');
  closeBtn.click();
  const compactRes = await compactPromise;
  assert.equal(compactRes?.action, 'cancel', 'Cancel dismisses Rough-Cut Advisor without applying');
  assert.equal(document.activeElement, compactOpener, 'Close restores focus to Compact Timeline opener');

  const playEvents = [];
  body.addEventListener('h3c-play-region', (ev) => playEvents.push(ev.detail));

  const modalPromise = et.openRoughCutAdvisor();
  const dialog = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3crc-dialog'))[0];
  assert.ok(dialog && dialog.open, 'Rough-Cut Advisor <dialog> opens via showModal');
  assert.ok(document.getElementById(STYLE_ID), 'Unique STYLE_ID injected');

  // Verify SVG Shot Rhythm Bar Chart & Tempo Curve
  const svg = dialog.querySelector('svg.h3crc-rhythm-svg');
  assert.ok(svg, 'Shot Rhythm SVG bar chart rendered');
  const bars = findAll(svg, (n) => n.getAttribute?.('data-clip-bar') != null);
  assert.equal(bars.length, 3, 'One rhythm bar per clip');
  assert.ok(findAll(svg, (n) => n.tagName === 'POLYLINE').length === 1, 'Scene tempo curve polyline rendered');

  // Verify XSS safety: 0 injected <img> or <script> tags anywhere in modal
  assert.equal(findAll(dialog, (n) => n.tagName === 'IMG' || n.tagName === 'SCRIPT').length, 0);

  // Verify Audition Before vs Audition Tightened dispatches exact h3c-play-region intervals
  const beforeBtn = findAll(dialog, (n) => n.dataset?.action === 'audition-before' && n.dataset?.boxId === 'b1')[0];
  const tightBtn = findAll(dialog, (n) => n.dataset?.action === 'audition-tightened' && n.dataset?.boxId === 'b1')[0];
  assert.ok(beforeBtn && tightBtn);

  beforeBtn.click();
  tightBtn.click();
  assert.equal(playEvents.length, 2);
  assert.equal(playEvents[0].mode, 'before');
  assert.equal(playEvents[0].start, 0);
  assert.equal(playEvents[0].end, 3.75);
  assert.equal(playEvents[1].mode, 'tightened');
  assert.ok(playEvents[1].start > playEvents[0].start, 'Tightened start skips frozen pre-speech lead-in');
  assert.ok(playEvents[1].end < playEvents[0].end, 'Tightened end trims post-dialogue dead air');

  // Toggle card 2 off, then back on, verifying live KPI update
  const toggles = findAll(dialog, (n) => n.classList?.contains('h3crc-card-toggle'));
  assert.equal(toggles.length, 2, 'Two clips (b1 and b2) have trim opportunities');
  const applyBtn = findAll(dialog, (n) => n.dataset?.action === 'apply-rough-cut')[0];
  assert.match(applyBtn.textContent, /\(2\)/);

  toggles[1].click(); // uncheck second card
  assert.match(applyBtn.textContent, /\(1\)/);
  toggles[1].click(); // re-check second card
  assert.match(applyBtn.textContent, /\(2\)/);

  // 1-Click Apply Selected Trims -> single undoable history transaction!
  assert.equal(history.entries.length, 1);
  applyBtn.click();
  const result = await modalPromise;

  assert.equal(result.action, 'apply');
  assert.equal(result.applied.length, 2);
  assert.ok(result.frames_saved > 0);
  assert.equal(history.entries.length, 2, 'Applying multiple clip trims records exactly ONE undoable history step');
  assert.ok(editor.state.boxes[0].trim_in > 0 && editor.state.boxes[0].trim_out < 90);
  assert.ok(editor.state.boxes[1].trim_in > 0 && editor.state.boxes[1].trim_out < 90);

  // Single Undo reverts ALL applied trims in one step!
  const restored = history.jump(history.index - 1);
  assert.equal(restored.timeline.boxes[0].trim_in, undefined);
  assert.equal(restored.timeline.boxes[0].trim_out, undefined);
  assert.equal(restored.timeline.boxes[1].trim_in, undefined);
  assert.equal(restored.timeline.boxes[1].trim_out, undefined);
});

test('W3C window -> document capture-phase Escape & document.body shortcut isolation inside Studio + ExpandedTimeline', async () => {
  const { body, winStore, docStore, dispatchW3CKey } = setupModalDom();

  // Pre-register a document capture listener BEFORE Studio or Modal opens!
  const leakedDocCaptureKeys = [];
  document.addEventListener('keydown', (e) => {
    leakedDocCaptureKeys.push(e.key);
  }, true);

  const state = {
    version: 1,
    prompt: 'Night scene.',
    boxes: [
      { id: 'c1', frames: 90, exact: true, cut: true, new_scene: true, prompt: 'Shot 1', seed: 1 },
      { id: 'c2', frames: 73, cut: true, prompt: 'Shot 2', seed: 2 },
    ],
  };
  let editor;
  const editorHost = {
    text: JSON.stringify(state),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 22,
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: () => '/view',
    changed() { if (editor) editor.stale = false; },
    undoStep() {},
    async queue() {},
  };
  editor = new TimelineEditor(editorHost);
  const studioHost = {
    editor,
    savedBar: document.createElement('div'),
    watch: () => ({ running: false }),
    runningBox: () => null,
    titleOf: () => '',
  };
  const studio = new Studio();
  body.append(studio.root);
  studio.host = studioHost;
  studio.root.hidden = false;
  studio.borrow();
  studio.expandTrackBtn.click();
  assert.equal(studio.root.hidden, false);
  assert.equal(editor.expandedTimeline.active, true);

  const winCapBefore = winStore.count('keydown');
  const docCapBefore = docStore.count('keydown');

  const modalPromise = editor.expandedTimeline.openRoughCutAdvisor();
  const dialog = findAll(studio.root, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3crc-dialog'))[0];
  assert.ok(dialog && dialog.open, 'Dialog mounted inside Studio root');

  // Dispatch background Studio shortcut keys on document.body while modal is open
  for (const keyInit of [
    { key: ' ' },
    { key: 'Backspace' },
    { key: 'Delete' },
    { key: 'z', ctrlKey: true },
    { key: 'k' },
    { key: 's' },
  ]) {
    const ev = dispatchW3CKey(document.body, keyInit);
    assert.equal(ev.defaultPrevented, true, `${keyInit.key} on document.body prevented`);
  }
  assert.equal(leakedDocCaptureKeys.length, 0, 'Zero background keys leaked to pre-registered document capture listener');

  // Dispatch Escape: must close ONLY Rough-Cut Advisor modal, keeping ExpandedTimeline & Studio open!
  const escEv = dispatchW3CKey(document.body, { key: 'Escape' });
  assert.equal(escEv.defaultPrevented, true);
  const outcome = await modalPromise;

  assert.equal(outcome.action, 'cancel');
  assert.equal(leakedDocCaptureKeys.length, 0, 'Escape preempted in window capture before document capture');
  assert.equal(studio.root.hidden, false, 'Studio remained open underneath');
  assert.equal(editor.expandedTimeline.active, true, 'ExpandedTimeline remained active underneath');
  assert.equal(winStore.count('keydown'), winCapBefore, 'Zero leaked window keydown listeners after close');
  assert.equal(docStore.count('keydown'), docCapBefore, 'Zero leaked document keydown listeners after close');

  // Also verify launching via studio.openRoughCutAdvisor() in BOTH Expanded and Compact timelines restores focus to Assistants button with 0 leaked capture listeners
  for (const expanded of [true, false]) {
    studio.setTimelineExpanded(expanded);
    const wBefore = winStore.count('keydown');
    const dBefore = docStore.count('keydown');
    const studioModalPromise = studio.openRoughCutAdvisor();
    const studioDialog = findAll(studio.root, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3crc-dialog'))[0];
    assert.ok(studioDialog && studioDialog.open, `studio.openRoughCutAdvisor opens in ${expanded ? 'Expanded' : 'Compact'} mode`);
    const studioEsc = dispatchW3CKey(document.body, { key: 'Escape' });
    assert.equal(studioEsc.defaultPrevented, true);
    const studioOutcome = await studioModalPromise;
    assert.equal(studioOutcome.action, 'cancel');
    assert.equal(document.activeElement, studio.assistantsMenuButton, `Escape restores focus to Assistants button in ${expanded ? 'Expanded' : 'Compact'} mode`);
    assert.equal(winStore.count('keydown'), wBefore, `Zero leaked window keydown listeners (${expanded ? 'Expanded' : 'Compact'})`);
    assert.equal(docStore.count('keydown'), dBefore, `Zero leaked document keydown listeners (${expanded ? 'Expanded' : 'Compact'})`);
  }
});

test('Modal live Speech Pad input recalculation, Clear/Select all, protected outliers, inline video preview & destroy cleanup', async () => {
  const { body, winStore, docStore } = setupModalDom();

  const state = {
    version: 1,
    prompt: 'Two-shot dialogue.',
    timed_text: [
      // Clip 1 [0..90f]: spoken word [0.75s..1.50s] = [18f..36f]
      { start: 0.75, end: 1.5, text: 'Hold there' },
      // Clip 4 [202f..377f = 8.417s..15.708s]: monologue fills entire >2.2x outlier clip (175f / 73f = 2.40x)
      { start: 8.5, end: 15.6, text: 'Full-clip protected monologue across long outlier shot' },
    ],
    boxes: [
      { id: 'm1', frames: 90, exact: true, cut: true, new_scene: true, prompt: 'Speaker 1', seed: 1 },
      { id: 'm2', frames: 56, cut: true, prompt: 'Reaction 1', seed: 2 },
      { id: 'm3', frames: 56, cut: true, prompt: 'Reaction 2', seed: 3 },
      { id: 'm4', frames: 175, cut: true, prompt: 'Long monologue', seed: 4 },
    ],
  };

  let editor;
  const host = {
    text: JSON.stringify(state),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 22,
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: (f) => `/view?filename=${encodeURIComponent(f?.filename || 'm1.mp4')}`,
    changed() {},
    undoStep() {},
  };
  editor = new TimelineEditor(host);
  editor.status = {
    ok: true,
    boxes: [
      { id: 'm1', status: 'done', video: { file: { filename: 'm1.mp4' } }, check: { seam_freeze: true, holds: [{ start_frame: 40, frames: 50 }] } },
      { id: 'm2', status: 'done', check: {} },
      { id: 'm3', status: 'done', check: {} },
      { id: 'm4', status: 'done', check: {} },
    ],
  };
  editor.statusById = new Map(editor.status.boxes.map((b) => [b.id, b]));
  editor.stale = false;

  body.append(editor.expandedTimeline.root);
  editor.expandedTimeline.setActive(true);
  const winBefore = winStore.count('keydown');
  const docBefore = docStore.count('keydown');

  const modalPromise = editor.expandedTimeline.openRoughCutAdvisor();
  const dialog = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3crc-dialog'))[0];
  assert.ok(dialog && dialog.open);

  // Protected outlier note rendered for m4
  const notesBox = dialog.querySelector('.h3crc-notes-box');
  assert.ok(notesBox && !notesBox.hidden, 'Protected outlier note box visible');
  assert.match(notesBox.textContent, /Clip 4/);

  // Inline video preview mounts when boxStatus.video.file exists
  const tightBtn = findAll(dialog, (n) => n.dataset?.action === 'audition-tightened' && n.dataset?.boxId === 'm1')[0];
  tightBtn.click();
  const inlineVid = findAll(dialog, (n) => n.tagName === 'VIDEO')[0];
  assert.ok(inlineVid && inlineVid.src.includes('m1.mp4'), 'Inline video preview created with clip take URL');

  // Change Speech pad input from 4 -> 10 frames and verify live recalculation!
  const deltaBefore = dialog.querySelector('.h3crc-delta-pill').textContent;
  const padInput = dialog.querySelector('input.h3crc-pad-input');
  padInput.value = '10';
  padInput.dispatchEvent({ type: 'change', target: padInput, bubbles: true, preventDefault() {}, stopPropagation() {} });
  const deltaAfter = dialog.querySelector('.h3crc-delta-pill').textContent;
  assert.notEqual(deltaAfter, deltaBefore, 'Increasing speech pad shrinks trimmed frames live');

  // Clear all & Select all buttons
  const clrBtn = findAll(dialog, (n) => n.dataset?.action === 'clear-all-trims')[0];
  const selBtn = findAll(dialog, (n) => n.dataset?.action === 'select-all-trims')[0];
  const applyBtn = findAll(dialog, (n) => n.dataset?.action === 'apply-rough-cut')[0];
  clrBtn.click();
  assert.equal(applyBtn.disabled, true);
  selBtn.click();
  assert.equal(applyBtn.disabled, false);

  // ExpandedTimeline.destroy() cleanly closes open modal & removes capture listeners
  editor.expandedTimeline.destroy();
  const res = await modalPromise;
  assert.equal(res.action, 'cancel');
  assert.equal(winStore.count('keydown'), winBefore);
  assert.equal(docStore.count('keydown'), docBefore);
});

test('1:1 Python <-> JS parity on box_windows.by_box, inserted bridge speech clock & tracks unrendered continuation', () => {
  const tracksAndWindowsState = {
    version: 1,
    requires: ['timeline-tracks-1', 'box-audio-windows-1', 'clip-edits-1'],
    tracks: [{ id: 'v1', type: 'video', name: 'V1' }],
    audio_clips: [
      {
        slot: 'audio1',
        start: 0.0,
        source_start: 10.0,
        duration: 12.0,
        box_windows: {
          version: 1,
          source: { source: 'audio1' },
          placement: { start: 0.0, source_start: 10.0, duration: 12.0 },
          by_box: {
            k1: { offset: 0.25, source_start: 10.25, duration: 3.5 },
            k3: { offset: 0.0, source_start: 15.0, duration: 3.75 },
          },
        },
      },
    ],
    timed_text: {
      version: 1,
      enabled: true,
      sync_audio: true,
      audio_slot: 'audio1',
      start: 0.0,
      source_start: 0.0,
      duration: 12.0,
      cues: [],
      words: [
        // k1 (trim_in=12 -> 0.50s, visible [0..78f = 3.25s]): source 11.25..12.25 -> 0.75s..1.75s into visible -> local [30..54]
        { id: 'w1', start: 11.25, end: 12.25, text: 'TrackLead' },
        // k3 (after 24f insert bridge, Timeline start 158f = 6.5833s, Movie start 182f): source 15.75..17.00 -> local [18..48]
        { id: 'w2', start: 15.75, end: 17.0, text: 'AfterInsertBridge' },
      ],
    },
    bridges: [
      { before: 'k3', mode: 'insert', frames: 24, bypass: false },
    ],
    boxes: [
      // k1 -> k2 is an unrendered continue chain on track v1!
      { id: 'k1', track: 'v1', start: 12, trim_in: 12, frames: 90, exact: true, cut: true, new_scene: true },
      { id: 'k2', track: 'v1', start: 90, frames: 68, cut: false },
      { id: 'k3', track: 'v1', start: 158, frames: 90, exact: true, cut: true },
    ],
  };

  const tracksStatus = {
    ok: true,
    boxes: [
      { id: 'k1', status: 'done', check: { seam_freeze: true, holds: [{ start_frame: 0, frames: 24 }, { start_frame: 50, frames: 28 }] } },
      { id: 'k2', status: 'pending' },
      { id: 'k3', status: 'done', check: { holds: [{ start_frame: 44, frames: 46 }] } },
    ],
  };

  const jsAnalysis = analyzeSequencePacing(tracksAndWindowsState, tracksStatus, { contextFrames: 22, speechPadFrames: 4 });
  const jsApplied = applyRoughCutTrims(tracksAndWindowsState, jsAnalysis.opportunities);
  // Also test sequential manual trims where step 1 severs track adjacency before step 2!
  const manualSeqTrims = [
    { box_id: 'k1', trim_out: 70 },
    { box_id: 'k2', trim_out: 55 },
  ];
  const jsManualSeq = applyRoughCutTrims(tracksAndWindowsState, manualSeqTrims);

  const pyScript = [
    'import importlib.util, json, os, sys',
    'mod_path = os.path.join(os.getcwd(), "h3_continuity", "pacing_rough_cut.py")',
    'spec = importlib.util.spec_from_file_location("pacing_rough_cut", mod_path)',
    'mod = importlib.util.module_from_spec(spec)',
    'sys.modules["pacing_rough_cut"] = mod',
    'spec.loader.exec_module(mod)',
    'payload = json.loads(sys.stdin.read())',
    'a = mod.analyze_sequence_pacing(payload["state"], payload["status"], context_frames=22, speech_pad_frames=4)',
    'ap = mod.apply_rough_cut_trims(payload["state"], a["opportunities"])',
    'ms = mod.apply_rough_cut_trims(payload["state"], payload["manual"])',
    'print(json.dumps({"analysis": a, "applied": ap, "manual": ms}))',
  ].join('\n');

  const pyRes = spawnSync(resolvePythonBin(), ['-c', pyScript], {
    cwd: ROOT,
    input: JSON.stringify({ state: tracksAndWindowsState, status: tracksStatus, manual: manualSeqTrims }),
    encoding: 'utf8',
  });
  assert.equal(pyRes.status, 0, `Python parity check failed: ${pyRes.stderr}`);
  const pyOut = JSON.parse(pyRes.stdout);

  assert.deepEqual(jsAnalysis, pyOut.analysis, 'JS and Python analyzeSequencePacing match 1:1 on box_windows.by_box + tracks + insert bridge');
  assert.deepEqual(jsApplied, pyOut.applied, 'JS and Python applyRoughCutTrims match 1:1 on tracks opportunities');
  assert.deepEqual(jsManualSeq, pyOut.manual, 'JS and Python applyRoughCutTrims match 1:1 on sequential adjacency-changing track edits');

  const k1 = jsAnalysis.clips[0];
  assert.equal(k1.first_speech_frame, 30);
  assert.equal(k1.suggested_trim_in, 26);
  assert.equal(k1.tail_blocked_reason, 'tracks_downstream_continuation', 'k1 tail locked so non-ripple track trim never breaks k2 continue');
  assert.equal(k1.tail_trim_frames, 0);
  assert.equal(model.isFresh(jsApplied.timeline, 1), false, 'k2 remains seamlessly continuing after applying k1 head trim');

  const k3 = jsAnalysis.clips[2];
  assert.equal(k3.first_speech_frame, 18, 'k3 speech not shifted by 24f inserted bridge');
  assert.equal(k3.last_speech_frame, 48);
  assert.equal(k3.suggested_trim_out, 52);
});

test('Real-browser Studio + ExpandedTimeline audition on unrendered clip keeps ExpandedTimeline open; compact Studio avoids duplicate playback', async () => {
  const { body } = setupModalDom();

  const state = {
    version: 1,
    prompt: 'Two cuts.',
    timed_text: [
      { start: 0.6, end: 1.4, text: 'Hello world' },
    ],
    boxes: [
      // c1 is unrendered (no video.file -> canInline === false), has pre/post speech dead air!
      { id: 'c1', frames: 90, exact: true, cut: true, new_scene: true, prompt: 'Unrendered cut', seed: 1 },
      { id: 'c2', frames: 73, cut: true, prompt: 'Rendered cut', seed: 2 },
    ],
  };
  let editor;
  const editorHost = {
    text: JSON.stringify(state),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 22,
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: (f) => `/view?filename=${encodeURIComponent(f?.filename || 'c2.mp4')}`,
    changed() { if (editor) editor.stale = false; },
    undoStep() {},
    async queue() {},
  };
  editor = new TimelineEditor(editorHost);
  const studioHost = {
    editor,
    savedBar: document.createElement('div'),
    watch: () => ({ running: false }),
    runningBox: () => null,
    titleOf: () => '',
  };
  const studio = new Studio();
  body.append(studio.root);
  studio.host = studioHost;
  studio.root.hidden = false;
  studio.borrow();
  studio.expandTrackBtn.click();
  assert.equal(editor.expandedTimeline.active, true);

  const studioRegions = [];
  studio.root.addEventListener('h3c-play-region', (ev) => studioRegions.push(ev.detail));

  // 1. Open modal from ExpandedTimeline and click Audition Before & Tightened on UNRENDERED clip c1 (canInline === false)
  const modalPromise = editor.expandedTimeline.openRoughCutAdvisor();
  const dialog = findAll(studio.root, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3crc-dialog'))[0];
  assert.ok(dialog && dialog.open);

  const beforeBtn = findAll(dialog, (n) => n.dataset?.action === 'audition-before' && n.dataset?.boxId === 'c1')[0];
  const tightBtn = findAll(dialog, (n) => n.dataset?.action === 'audition-tightened' && n.dataset?.boxId === 'c1')[0];
  beforeBtn.click();
  tightBtn.click();

  assert.equal(studioRegions.length, 2);
  assert.equal(studioRegions[0].inline, true, 'detail.inline is true while ExpandedTimeline is active even when canInline is false');
  assert.equal(studioRegions[1].inline, true);
  assert.equal(editor.expandedTimeline.active, true, 'ExpandedTimeline stays active behind modal during unrendered clip audition');
  assert.equal(studio.root.classList.contains('h3cx-timeline-expanded'), true);

  findAll(dialog, (n) => n.dataset?.action === 'close-rough-cut')[0].click();
  await modalPromise;

  // 2. Compact Studio (!expandedTimeline.active) with explicit status prop (no editor.statusById) & canInline === true:
  // resolves video.file via status fallback and does NOT bubble duplicate h3c-play-region into studio.root!
  studio.setTimelineExpanded(false);
  assert.equal(editor.expandedTimeline.active, false);
  let studioPlayCalls = 0;
  const origPlayRegion = studio.playRegion.bind(studio);
  studio.playRegion = (...args) => { studioPlayCalls += 1; return origPlayRegion(...args); };

  const compactStatus = {
    ok: true,
    boxes: [
      { id: 'c1', status: 'done', video: { file: { filename: 'c1_from_status_prop.mp4' } } },
      { id: 'c2', status: 'done' },
    ],
  };
  const compactAuditions = [];
  const compactPromise = openRoughCutAdvisorModal({
    editor,
    status: compactStatus,
    mount: studio.root,
    onAudition: (d) => compactAuditions.push(d),
  });
  const compactDialog = findAll(studio.root, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3crc-dialog'))[0];
  findAll(compactDialog, (n) => n.dataset?.action === 'audition-tightened' && n.dataset?.boxId === 'c1')[0].click();

  const vid = findAll(compactDialog, (n) => n.tagName === 'VIDEO')[0];
  assert.ok(vid && vid.src.includes('c1_from_status_prop.mp4'), 'Fallback status resolves video.file for inline preview');
  assert.equal(compactAuditions.length, 1);
  assert.equal(studioPlayCalls, 0, 'Compact Studio background playRegion is not triggered alongside inline modal video');

  findAll(compactDialog, (n) => n.dataset?.action === 'cancel-rough-cut')[0].click();
  await compactPromise;
});

test('1:1 Python <-> JS parity on disabled, 0.5x/2.0x retimed, reversed & combined track-mode timelines', async () => {
  const runPyParity = (payload) => {
    const pyScript = [
      'import importlib.util, json, os, sys',
      'from types import SimpleNamespace',
      'mod_path = os.path.join(os.getcwd(), "h3_continuity", "pacing_rough_cut.py")',
      'spec = importlib.util.spec_from_file_location("pacing_rough_cut", mod_path)',
      'mod = importlib.util.module_from_spec(spec)',
      'sys.modules["pacing_rough_cut"] = mod',
      'spec.loader.exec_module(mod)',
      'payload = json.loads(sys.stdin.read())',
      'a = mod.analyze_sequence_pacing(payload["state"], payload.get("status"), context_frames=22, speech_pad_frames=4)',
      's = mod.summarize_selected_trims(a, None)',
      'ap = mod.apply_rough_cut_trims(payload["state"], a["opportunities"])',
      'out = {"analysis": a, "summary": s, "applied": ap}',
      'if "manual" in payload:',
      '    out["manual"] = mod.apply_rough_cut_trims(payload["state"], payload["manual"])',
      'if payload.get("check_dataclass"):',
      '    st = payload["state"]',
      '    dc = SimpleNamespace(',
      '        prompt=st.get("prompt", ""),',
      '        boxes=[SimpleNamespace(id=b["id"], frames=b["frames"], prompt=b.get("prompt", ""), prompt_spec=None, cut=b.get("cut", False), new_scene=b.get("new_scene", False), exact=b.get("exact", False), loop_to_start=b.get("loop_to_start", False)) for b in st["boxes"]],',
      '        trim_in=tuple(b.get("trim_in", 0) for b in st["boxes"]),',
      '        trim_out=tuple(b.get("trim_out") for b in st["boxes"]),',
      '        freeze=tuple(b.get("freeze") for b in st["boxes"]),',
      '        patches=tuple(b.get("patches", []) for b in st["boxes"]),',
      '        imported=tuple(bool(b.get("imported")) for b in st["boxes"]),',
      '        disabled=tuple(bool(b.get("disabled")) for b in st["boxes"]),',
      '        speed=tuple(b.get("speed", 1.0) for b in st["boxes"]),',
      '        reverse=tuple(bool(b.get("reverse")) for b in st["boxes"]),',
      '        placements={b["id"]: {"track": b["track"], "start": b["start"]} for b in st["boxes"] if "track" in b and "start" in b},',
      '        tracks=st.get("tracks"),',
      '        audio_clips=st.get("audio_clips"),',
      '        timed_text=st.get("timed_text"),',
      '        text_lanes=st.get("text_lanes"),',
      '    )',
      '    out["dataclass_analysis"] = mod.analyze_sequence_pacing(dc, payload.get("status"), context_frames=22, speech_pad_frames=4)',
      'print(json.dumps(out))',
    ].join('\n');
    const pyRes = spawnSync(resolvePythonBin(), ['-c', pyScript], {
      cwd: ROOT,
      input: JSON.stringify(payload),
      encoding: 'utf8',
    });
    assert.equal(pyRes.status, 0, `Python parity check failed: ${pyRes.stderr}`);
    return JSON.parse(pyRes.stdout);
  };

  // 1. Legacy timeline: disabled clip (excluded from stats/medians/box_windows/trims, preserves 240f linear gap),
  //    disabled-adjacent bridge (ignored), 2.0x retimed clip (1.0x box_windows), 0.5x retimed clip,
  //    reversed clip with opening freeze + pre/post speech + patch, and freeze clip ignoring speed/reverse.
  const legacyState = {
    version: 1,
    prompt: 'Mixed non-linear cut.',
    bridges: [
      { before: 'fast2x', mode: 'insert', frames: 24, bypass: false },
    ],
    audio_clips: [
      {
        slot: 'audio1',
        start: 0.0,
        source_start: 0.0,
        duration: 20.0,
        box_windows: {
          version: 1,
          by_box: {
            // Disabled clip window must be ignored completely!
            dis1: { offset: 0.0, source_start: 0.0, duration: 5.0 },
            // fast2x: 100f exact @ 2.0x -> 50f visible (2.0833s).
            // Canonical 1.0x visible-second semantics: word at [0.5s..1.0s] plays at visible [12f..24f]!
            fast2x: { offset: 0.0, source_start: 0.0, duration: 2.0833 },
            // rev1: 90f exact, reverse=true -> 90f visible.
            // Source word at [1.75s..2.75s] = src [42..66] -> reversed playback [90-66..90-42] = [24..48]!
            rev1: { offset: 0.0, source_start: 10.0, duration: 3.75 },
          },
        },
      },
    ],
    timed_text: {
      version: 1,
      enabled: true,
      sync_audio: true,
      audio_slot: 'audio1',
      start: 0.0,
      source_start: 0.0,
      duration: 20.0,
      cues: [],
      words: [
        // On fast2x: 1.0x soundtrack [0.5..1.0s] -> visible playback [12..24f]
        { id: 'wf1', start: 0.5, end: 1.0, text: 'Quick' },
        // On rev1: audio src 11.75..12.75 -> clip src 1.75..2.75s (frames 42..66) -> reversed playback [24..48f]
        { id: 'wr1', start: 11.75, end: 12.75, text: 'Backwards' },
      ],
    },
    boxes: [
      { id: 'dis1', frames: 240, exact: true, cut: true, new_scene: true, disabled: true, prompt: 'Disabled take' },
      { id: 'fast2x', frames: 100, exact: true, cut: true, speed: 2.0, prompt: '2x fast clip' },
      { id: 'slow05', frames: 40, exact: true, cut: true, speed: 0.5, prompt: '0.5x slow clip' },
      {
        id: 'rev1',
        frames: 90,
        exact: true,
        cut: true,
        reverse: true,
        patches: [{ id: 'pr1', kind: 'ai_chunk', in_frame: 30, out_frame: 74, bypass: false }],
        prompt: 'Reversed clip with patch',
      },
      {
        id: 'frz1',
        frames: 90,
        exact: true,
        cut: true,
        speed: 2.0,
        reverse: true,
        freeze: { source_take: 't1', source_frame: 0, frames: 48 },
        prompt: 'Freeze clip ignores speed and reverse',
      },
    ],
  };

  // Add timeline-clock speech for slow05 (cursor [240+50=290..370f]):
  // Word at playback [20..40f] inside slow05 -> timeline [310..330f]
  legacyState.text_lanes = [
    {
      id: 'lane_slow',
      attachment: {
        enabled: true,
        start: 0.0,
        source_start: 0.0,
        duration: 20.0,
        words: [{ id: 'ws1', start: 310 / 24, end: 330 / 24, text: 'SlowMo' }],
      },
    },
  ];

  const legacyStatus = {
    ok: true,
    boxes: [
      { id: 'dis1', status: 'done', check: { seam_freeze: true, holds: [{ start_frame: 0, frames: 40 }] } },
      { id: 'fast2x', status: 'done', check: { seam_freeze: true, holds: [{ start_frame: 0, frames: 10 }, { start_frame: 24, frames: 26 }] } },
      { id: 'slow05', status: 'done', check: { seam_freeze: true, holds: [{ start_frame: 0, frames: 20 }, { start_frame: 40, frames: 40 }] } },
      { id: 'rev1', status: 'done', check: { seam_freeze: true, holds: [{ start_frame: 0, frames: 20 }, { start_frame: 54, frames: 36 }] } },
      { id: 'frz1', status: 'done', check: { seam_freeze: true, holds: [{ start_frame: 0, frames: 20 }] } },
    ],
  };

  const jsLegacy = analyzeSequencePacing(legacyState, legacyStatus, { contextFrames: 22, speechPadFrames: 4 });
  const jsLegacySum = summarizeSelectedTrims(jsLegacy, null);
  const jsLegacyApplied = applyRoughCutTrims(legacyState, jsLegacy.opportunities);
  const pyLegacy = runPyParity({ state: legacyState, status: legacyStatus, check_dataclass: true });

  assert.deepEqual(jsLegacy, pyLegacy.analysis, 'JS and Python analyzeSequencePacing match 1:1 on disabled/retimed/reversed');
  assert.deepEqual(jsLegacySum, pyLegacy.summary, 'JS and Python summarizeSelectedTrims match 1:1 on disabled/retimed/reversed');
  assert.deepEqual(jsLegacyApplied, pyLegacy.applied, 'JS and Python applyRoughCutTrims match 1:1 on disabled/retimed/reversed');
  assert.deepEqual(pyLegacy.dataclass_analysis, pyLegacy.analysis, 'Python Timeline dataclass preserves disabled, speed, and reverse');

  // Verify disabled clip dis1 is excluded from metrics & trims while preserving its 240f linear gap:
  const byId = Object.fromEntries(jsLegacy.clips.map((c) => [c.box_id, c]));
  assert.equal(byId.dis1.disabled, true);
  assert.equal(byId.dis1.current_visible_frames, 0);
  assert.equal(byId.dis1.frames_saved, 0);
  assert.equal(byId.dis1.head_blocked_reason, 'disabled_clip');
  assert.equal(jsLegacy.pacing_metrics.clip_count, 4, 'disabled clip excluded from clip_count');
  assert.equal(byId.fast2x.movie_start_frame, 240, 'disabled linear clip preserves its 240f gap');
  assert.equal(byId.fast2x.head_blocked_reason, null, 'disabled-adjacent bridge does not block fast2x opening trim');
  assert.equal(jsLegacy.total_frames, 240 + 50 + 80 + 90 + 48, 'total_frames preserves disabled gap + enabled durations');

  // Verify 2.0x clip: 100f -> 50f visible; 1.0x box_windows speech at playback [12..24] with 4f pad -> head trims 8f play (16f src), tail trims 22f play (44f src)
  assert.equal(byId.fast2x.current_visible_frames, 50);
  assert.equal(byId.fast2x.first_speech_frame, 24);
  assert.equal(byId.fast2x.last_speech_frame, 48);
  assert.equal(byId.fast2x.suggested_trim_in, 16, '2.0x head trim scales 8f playback -> 16f source, leaving 4f playback pad');
  assert.equal(byId.fast2x.suggested_trim_out, 56, '2.0x tail trim scales 22f playback -> 44f source, leaving 4f playback pad');
  assert.equal(byId.fast2x.suggested_visible_frames, 20);
  assert.equal(byId.fast2x.frames_saved, 30);

  // Verify pre-trimmed 2x clip with box_windows offset=0 is NOT truncated by trim_in > 0 or squashed by speed:
  const preTrim2xState = {
    version: 1,
    boxes: [
      { id: 'pt2x', frames: 100, exact: true, trim_in: 20, cut: true, new_scene: true, speed: 2.0 },
    ],
    audio_clips: [
      {
        slot: 'audio1',
        start: 0.0,
        source_start: 0.0,
        duration: 5.0,
        box_windows: { version: 1, by_box: { pt2x: { offset: 0.0, source_start: 0.0, duration: 1.667 } } },
      },
    ],
    timed_text: {
      version: 1,
      enabled: true,
      sync_audio: true,
      audio_slot: 'audio1',
      start: 0.0,
      source_start: 0.0,
      duration: 5.0,
      cues: [],
      words: [{ id: 'wpt', start: 0.5, end: 1.5, text: 'Protected' }],
    },
  };
  const preTrim2xStatus = {
    ok: true,
    boxes: [{ id: 'pt2x', status: 'done', check: { holds: [{ start_frame: 20, frames: 20 }] } }],
  };
  const jsPt2x = analyzeSequencePacing(preTrim2xState, preTrim2xStatus, { contextFrames: 22, speechPadFrames: 4 });
  const pyPt2x = runPyParity({ state: preTrim2xState, status: preTrim2xStatus });
  assert.deepEqual(jsPt2x, pyPt2x.analysis, 'Pre-trimmed 2x box_windows matches 1:1');
  assert.equal(jsPt2x.clips[0].has_speech, true, 'offset:0 box_window preserved when trim_in > 0');
  assert.equal(jsPt2x.clips[0].tail_trim_frames, 0, '1.0x soundtrack speech protects tail from trimming through dialogue');

  // Verify 0.5x clip: 40f -> 80f visible; speech at playback [20..40] with 4f pad -> head trims 16f play (8f src), tail trims 36f play (18f src)
  assert.equal(byId.slow05.current_visible_frames, 80);
  assert.equal(byId.slow05.suggested_trim_in, 8, '0.5x head trim scales 16f playback -> 8f source');
  assert.equal(byId.slow05.suggested_trim_out, 22, '0.5x tail trim scales 36f playback -> 18f source');
  assert.equal(byId.slow05.suggested_visible_frames, 28);
  assert.equal(byId.slow05.frames_saved, 52);

  // Verify reversed clip rev1: opening trim reduces trim_out (clamped by patch out_frame=74),
  // trailing trim increases trim_in (clamped by patch in_frame=30)!
  assert.equal(byId.rev1.suggested_trim_out, 74, 'reversed opening trim reduces trim_out and respects patch out_frame=74');
  assert.equal(byId.rev1.suggested_trim_in, 30, 'reversed trailing trim increases trim_in and respects patch in_frame=30');
  assert.equal(byId.rev1.head_trim_frames, 16);
  assert.equal(byId.rev1.tail_trim_frames, 30);
  assert.equal(byId.rev1.suggested_visible_frames, 44);
  assert.equal(byId.rev1.frames_saved, 46);

  // Verify freeze clip ignores speed=2.0 & reverse=true:
  assert.equal(byId.frz1.current_visible_frames, 48);
  assert.equal(byId.frz1.head_blocked_reason, 'freeze_clip');
  assert.equal(byId.frz1.frames_saved, 0);

  // 2. Combined track-mode timeline: speed=2.0 clip, reversed clip (with loop_to_start), disabled clip at start=500.
  const trackState = {
    version: 1,
    tracks: [
      { id: 'v1', type: 'video', name: 'V1' },
      { id: 'v2', type: 'video', name: 'V2' },
    ],
    boxes: [
      { id: 'ts_fast', track: 'v1', start: 0, frames: 120, exact: true, cut: true, new_scene: true, speed: 2.0 },
      { id: 'ts_rev', track: 'v1', start: 60, frames: 90, exact: true, cut: true, reverse: true, loop_to_start: true },
      { id: 'ts_dis', track: 'v2', start: 500, frames: 120, exact: true, cut: true, disabled: true },
    ],
  };
  const trackStatus = {
    ok: true,
    boxes: [
      { id: 'ts_fast', status: 'done', check: { seam_freeze: true, holds: [{ start_frame: 0, frames: 10 }] } },
      { id: 'ts_rev', status: 'done', check: { seam_freeze: true, holds: [{ start_frame: 0, frames: 10 }] } },
      { id: 'ts_dis', status: 'done', check: { seam_freeze: true, holds: [{ start_frame: 0, frames: 20 }] } },
    ],
  };
  const manualTrackTrims = [
    { box_id: 'ts_fast', trim_in: 20, trim_out: 100 },
    { box_id: 'ts_rev', trim_out: 80 },
  ];

  const jsTrack = analyzeSequencePacing(trackState, trackStatus, { contextFrames: 22, speechPadFrames: 4 });
  const jsTrackSum = summarizeSelectedTrims(jsTrack, null);
  const jsTrackApplied = applyRoughCutTrims(trackState, jsTrack.opportunities);
  const jsTrackManual = applyRoughCutTrims(trackState, manualTrackTrims);
  const pyTrack = runPyParity({ state: trackState, status: trackStatus, manual: manualTrackTrims });

  assert.deepEqual(jsTrack, pyTrack.analysis, 'JS and Python analyzeSequencePacing match 1:1 on retimed/reversed/disabled tracks');
  assert.deepEqual(jsTrackSum, pyTrack.summary, 'JS and Python summarizeSelectedTrims match 1:1 on retimed/reversed/disabled tracks');
  assert.deepEqual(jsTrackApplied, pyTrack.applied, 'JS and Python applyRoughCutTrims match 1:1 on track opportunities');
  assert.deepEqual(jsTrackManual, pyTrack.manual, 'JS and Python applyRoughCutTrims match 1:1 on speed=2.0 [20,100] & reversed track trims');

  // Applying analyzeSequencePacing's returned opportunities directly advances box.start on retimed & reversed tracks clips:
  const appliedOppsById = Object.fromEntries(jsTrackApplied.applied.map((a) => [a.box_id, a]));
  assert.equal(appliedOppsById.ts_fast.start, 10, 'ts_fast opportunity advances box.start by +10f');
  assert.equal(appliedOppsById.ts_fast.visible_frames, 50);
  assert.equal(appliedOppsById.ts_rev.start, 70, 'ts_rev opportunity advances box.start by +10f');
  assert.equal(appliedOppsById.ts_rev.visible_frames, 80);

  // Dual-edge trim on speed=2.0 [20, 100] -> visible_frames=40, start=10 in both engines
  assert.equal(jsTrackManual.applied[0].visible_frames, 40);
  assert.equal(jsTrackManual.applied[0].start, 10);
  // Reversed single-edge opening trim (trim_out: 80) advances start by +10 (60 -> 70), visible_frames=80
  assert.equal(jsTrackManual.applied[1].visible_frames, 80);
  assert.equal(jsTrackManual.applied[1].start, 70);
  // Canonical lastClipIndex includes disabled trailing ts_dis -> ts_rev is not loop_to_start_anchor
  assert.equal(jsTrack.clips[1].tail_blocked_reason, null);
  // Disabled clip at start=500 does not inflate total_frames or tightened_total_frames
  assert.equal(jsTrack.total_frames, 150);
  assert.equal(jsTrackSum.total_frames, 150);

  // 3. UI polish: disabled clip labeled "Disabled" in SVG chart, reversed delta pill shows out -10f
  const { body } = setupModalDom();
  const modalP = openRoughCutAdvisorModal({ state: trackState, status: trackStatus, mount: body });
  const dlg = findAll(body, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3crc-dialog'))[0];
  assert.ok(dlg && dlg.open);
  const disBar = findAll(dlg, (n) => n.getAttribute?.('data-clip-bar') === '3')[0];
  assert.ok(disBar);
  const disTitle = disBar.childNodes.find((c) => c.tagName === 'TITLE');
  assert.ok(disTitle && disTitle.textContent.includes('Disabled'), 'Disabled clip SVG title says Disabled');
  assert.ok(!disTitle.textContent.includes('0x median'), 'Disabled clip SVG title omits 0x median');
  const deltaPills = findAll(dlg, (n) => n.classList?.contains('h3crc-delta-pill'));
  assert.ok(deltaPills.some((p) => p.textContent.includes('out -10f')), 'Reversed opportunity delta pill shows out -10f');
  dlg.close('cancel');
  await modalP;

  // 4. All-disabled timeline edge case
  const allDisabled = {
    version: 1,
    boxes: [{ id: 'only_dis', frames: 90, exact: true, cut: true, disabled: true }],
  };
  const jsAllDis = analyzeSequencePacing(allDisabled);
  const pyAllDis = runPyParity({ state: allDisabled });
  assert.deepEqual(jsAllDis, pyAllDis.analysis, 'All-disabled timeline matches 1:1');
  assert.deepEqual(summarizeSelectedTrims(jsAllDis, null), pyAllDis.summary, 'All-disabled summary matches 1:1');
  assert.equal(jsAllDis.total_frames, 0);
  assert.equal(jsAllDis.pacing_metrics.clip_count, 0);
  assert.equal(jsAllDis.pacing_metrics.shot_count, 0);
});

test('Source hygiene: zero innerHTML usage and zero forbidden legacy strings', () => {
  const jsSrc = fs.readFileSync(path.join(ROOT, 'web', 'h3c_rough_cut_advisor.mjs'), 'utf8');
  const pySrc = fs.readFileSync(path.join(ROOT, 'h3_continuity', 'pacing_rough_cut.py'), 'utf8');
  assert.ok(!/\binnerHTML\b|\bouterHTML\b|\binsertAdjacentHTML\b/.test(jsSrc), 'Strictly XSS-safe DOM construction');
  for (const forbidden of ['Canvas ' + 'view', 'H3 ' + 'Canvas']) {
    assert.ok(!jsSrc.includes(forbidden), `JS must not contain ${forbidden}`);
    assert.ok(!pySrc.includes(forbidden), `Python must not contain ${forbidden}`);
  }
});
