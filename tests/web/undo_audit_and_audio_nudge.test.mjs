import test from 'node:test';
import assert from 'node:assert/strict';
import {registerHooks} from 'node:module';
import {installDom} from './fake_dom.mjs';

installDom();
document.addEventListener ??= () => {};
document.removeEventListener ??= () => {};
globalThis.window ??= globalThis;
globalThis.window.addEventListener ??= () => {};
globalThis.window.removeEventListener ??= () => {};
globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
globalThis.ResizeObserver ??= class { observe() {} disconnect() {} };
globalThis.requestAnimationFrame ??= (fn) => { fn(); return 1; };
globalThis.cancelAnimationFrame ??= () => {};
globalThis.innerWidth ??= 1280;
globalThis.innerHeight ??= 800;
globalThis.getComputedStyle ??= () => ({touchAction: '', getPropertyValue: () => ''});

const origCreateElement = document.createElement.bind(document);
document.createElement = function (...args) {
  const el = origCreateElement(...args);
  if (el.style && typeof el.style.removeProperty !== 'function') {
    el.style.removeProperty = (k) => { delete el.style[k]; };
    el.style.setProperty ??= (k, v) => { el.style[k] = v; };
  }
  if (el.tagName === 'DIALOG') {
    el.open = false;
    el.showModal = () => { el.open = true; };
    el.close = () => { el.open = false; };
  }
  return el;
};

const proto = Object.getPrototypeOf(document.createElement('div'));
proto.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
if (!('validity' in proto)) Object.defineProperty(proto, 'validity', {get: () => ({valid: true})});
proto.querySelector ??= () => null;
proto.querySelectorAll ??= () => [];
proto.checkValidity ??= () => true;
proto.setCustomValidity ??= () => {};
proto.focus ??= () => {};
proto.blur ??= () => {};
proto.pause ??= () => {};
proto.setPointerCapture ??= () => {};
proto.releasePointerCapture ??= () => {};
document.body ??= document.createElement('body');
proto.closest ??= function (selector) {
  const parts = selector.split(',').map((s) => s.trim()).filter(Boolean);
  let cur = this;
  while (cur && typeof cur === 'object') {
    const tag = String(cur.tagName || '').toLowerCase();
    for (const part of parts) {
      if (part === tag) return cur;
      if (part.startsWith('[contenteditable') && cur.isContentEditable) return cur;
    }
    cur = cur.parentNode;
  }
  return null;
};

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier.endsWith('/scripts/app.js')) return {shortCircuit: true, url: 'h3c-nle-mock://app.js'};
    if (specifier.endsWith('/scripts/api.js')) return {shortCircuit: true, url: 'h3c-nle-mock://api.js'};
    return nextResolve(specifier, context);
  },
  load(url, context, nextLoad) {
    if (url === 'h3c-nle-mock://app.js') {
      return {
        shortCircuit: true,
        format: 'module',
        source: `export const app = { rootGraph: null, graph: null, canvas: { pause_rendering: false, setDirty() {} }, ui: { settings: { getSettingValue() { return true; }, setSettingValue() {} } }, registerExtension() {}, graphToPrompt: async () => ({output: {}, workflow: {nodes: []}}) };`,
      };
    }
    if (url === 'h3c-nle-mock://api.js') {
      return {
        shortCircuit: true,
        format: 'module',
        source: `export const api = { clientId: 'test', apiURL(p) { return p; }, addEventListener() {}, removeEventListener() {}, async fetchApi() { return { ok: true, status: 200, json: async () => ({ok: true}), text: async () => '{"ok":true}' }; } };`,
      };
    }
    return nextLoad(url, context);
  },
});

const {historyShortcut, markCommittedNumberInput} = await import('../../web/h3c_history.mjs');
const {AudioLanes} = await import('../../web/h3c_audio_lanes.mjs');
const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
const {PatchInspector} = await import('../../web/h3c_patch_inspector.mjs');

function findAll(root, pred, out = []) {
  if (!root || typeof root !== 'object') return out;
  if (pred(root)) out.push(root);
  for (const child of root.children ?? []) findAll(child, pred, out);
  return out;
}

function keyEvent(target, {key = 'z', code = '', ctrlKey = false, metaKey = false, shiftKey = false, altKey = false, repeat = false, isComposing = false} = {}) {
  let prevented = false;
  let stopped = false;
  return {
    key,
    code,
    ctrlKey,
    metaKey,
    shiftKey,
    altKey,
    repeat,
    isComposing,
    target,
    get defaultPrevented() { return prevented; },
    get stopped() { return stopped; },
    preventDefault() { prevented = true; },
    stopPropagation() { stopped = true; },
  };
}

function makeFakeAudioEditor() {
  const undoSteps = [];
  const commits = [];
  const state = {
    version: 1,
    prompt: '',
    boxes: [
      {id: 'b1', frames: 120, prompt: 'First', seed: 1, cut: true},
      {id: 'b2', frames: 120, prompt: 'Second', seed: 2, cut: false},
    ],
    audio_clips: [
      {slot: 'audio4', file: {filename: 'song.wav'}, title: 'Song', start: 1, source_start: 0, duration: 4, source_duration: 10, peaks: [0.5, 0.8]},
    ],
    timed_text: {
      version: 1,
      source_name: 'subs.json',
      source_sha256: 'a'.repeat(64),
      enabled: true,
      sync_audio: false,
      audio_slot: 'audio4',
      start: 0,
      source_start: 0,
      duration: 2,
      direction: '',
      cues: [{id: 'c1', start: 0, end: 1, text: 'Hello'}],
    },
  };
  const editor = {
    state,
    selected: 0,
    host: {
      connected: () => ({audios: [], images: []}),
      context: () => 39,
      viewUrl: (f) => `/view/${f?.filename ?? ''}`,
      write: () => {},
      undoStep: () => undoSteps.push('undoStep'),
      confirmAudioUnlock: async () => true,
    },
    commit() { commits.push('commit'); undoSteps.push('commit'); },
    typed() {},
    inspect() {},
    inspectClip() {},
  };
  return {editor, state, undoSteps, commits};
}

test('committed number inputs allow Studio Ctrl/Cmd+Z undo and Ctrl/Cmd+Y redo, while uncommitted drafts keep native text undo', () => {
  const num = document.createElement('input');
  num.type = 'number';
  num.value = '42';
  markCommittedNumberInput(num);
  assert.equal(historyShortcut(keyEvent(num, {key: 'z', ctrlKey: true})), 'undo');
  assert.equal(historyShortcut(keyEvent(num, {key: 'z', metaKey: true})), 'undo');
  assert.equal(historyShortcut(keyEvent(num, {key: 'y', ctrlKey: true})), 'redo');
  assert.equal(historyShortcut(keyEvent(num, {key: 'z', metaKey: true, shiftKey: true})), 'redo');

  // Mid-typing draft: value differs from committed value -> native text undo (null)
  num.value = '4';
  assert.equal(historyShortcut(keyEvent(num, {key: 'z', ctrlKey: true})), null);
  assert.equal(historyShortcut(keyEvent(num, {key: 'y', ctrlKey: true})), null);

  // After commit:
  num.value = '48';
  markCommittedNumberInput(num);
  assert.equal(historyShortcut(keyEvent(num, {key: 'z', ctrlKey: true})), 'undo');
});

test('AudioLanes: plain ArrowLeft/ArrowRight does not hijack playhead; Alt+ArrowLeft/ArrowRight nudges by 1 frame with undoStep', () => {
  const {editor, state, undoSteps} = makeFakeAudioEditor();
  const lanes = new AudioLanes(editor);
  lanes.render(240, 900);

  const clipEl = findAll(lanes.lanes, (n) => n.classList?.contains?.('h3ct-audio-clip'))[0];
  assert.ok(clipEl, 'audio clip element should be rendered');
  const selectBtn = findAll(clipEl, (n) => n.classList?.contains?.('h3ct-audio-select'))[0];
  assert.ok(selectBtn, 'audio clip select trigger should be rendered');

  const initialStart = state.audio_clips[0].start;
  // Plain ArrowRight: must NOT move clip.start and must NOT preventDefault/stopPropagation
  const plainRight = keyEvent(selectBtn, {key: 'ArrowRight'});
  selectBtn.dispatchEvent({type: 'keydown', ...plainRight, preventDefault: plainRight.preventDefault, stopPropagation: plainRight.stopPropagation});
  assert.equal(state.audio_clips[0].start, initialStart);
  assert.equal(plainRight.defaultPrevented, false);
  assert.equal(plainRight.stopped, false);
  assert.deepEqual(undoSteps, []);

  // Alt+ArrowRight: nudges clip.start by +1/24s and wraps commit with undoStep
  const altRight = keyEvent(selectBtn, {key: 'ArrowRight', altKey: true});
  selectBtn.dispatchEvent({type: 'keydown', ...altRight, preventDefault: altRight.preventDefault, stopPropagation: altRight.stopPropagation});
  assert.ok(Math.abs(state.audio_clips[0].start - (initialStart + 1 / 24)) < 1e-6);
  assert.equal(altRight.defaultPrevented, true);
  assert.equal(altRight.stopped, true);
  assert.deepEqual(undoSteps, ['undoStep', 'commit', 'undoStep']);
});

test('AudioLanes: timing inputs, fit, lock, drag, and timed-text edits track committed values and call undoStep', async () => {
  const {editor, state, undoSteps} = makeFakeAudioEditor();
  const lanes = new AudioLanes(editor);
  lanes.selected = 'audio4';
  lanes.render(240, 900);

  // Audio timing + mixing number inputs are marked committed and allow Ctrl+Z after change
  const audioNumInputs = findAll(lanes.settings, (n) => n.tagName === 'INPUT' && n.type === 'number');
  assert.equal(audioNumInputs.length, 6);
  for (const inp of audioNumInputs) {
    assert.equal(historyShortcut(keyEvent(inp, {key: 'z', ctrlKey: true})), 'undo');
  }
  undoSteps.length = 0;
  audioNumInputs[0].value = '2.5';
  assert.equal(historyShortcut(keyEvent(audioNumInputs[0], {key: 'z', ctrlKey: true})), null);
  audioNumInputs[0].dispatchEvent({type: 'change'});
  assert.equal(state.audio_clips[0].start, 2.5);
  assert.equal(historyShortcut(keyEvent(audioNumInputs[0], {key: 'z', ctrlKey: true})), 'undo');
  assert.deepEqual(undoSteps, ['undoStep', 'commit', 'undoStep']);

  // Timed text number inputs are marked committed and call undoStep on change
  const textNumInputs = findAll(lanes.textSettings, (n) => n.tagName === 'INPUT' && n.type === 'number');
  assert.equal(textNumInputs.length, 3);
  undoSteps.length = 0;
  textNumInputs[0].value = '1.25';
  textNumInputs[0].dispatchEvent({type: 'change'});
  assert.equal(state.timed_text.start, 1.25);
  assert.equal(historyShortcut(keyEvent(textNumInputs[0], {key: 'z', ctrlKey: true})), 'undo');
  assert.deepEqual(undoSteps, ['undoStep', 'commit', 'undoStep']);

  // Fit to video button calls undoStep before & after commit
  const fitBtn = findAll(lanes.settings, (n) => n.tagName === 'BUTTON' && n.textContent === 'Fit to video')[0];
  assert.ok(fitBtn);
  undoSteps.length = 0;
  fitBtn.dispatchEvent({type: 'click'});
  assert.deepEqual(undoSteps, ['undoStep', 'commit', 'undoStep']);

  // Lock checkbox calls undoStep before & after commit
  const lockCb = findAll(lanes.settings, (n) => n.tagName === 'INPUT' && n.getAttribute('aria-label') === 'Locked to the sequence clock')[0];
  assert.ok(lockCb);
  undoSteps.length = 0;
  lockCb.checked = true;
  lockCb.dispatchEvent({type: 'change'});
  assert.deepEqual(undoSteps, ['undoStep', 'commit', 'undoStep']);

  // Drag audio clip calls undoStep before drag and after commit on pointerup
  undoSteps.length = 0;
  const clipEl = findAll(lanes.lanes, (n) => n.classList?.contains?.('h3ct-audio-clip'))[0];
  clipEl.dispatchEvent({type: 'pointerdown', button: 0, clientX: 100, pointerId: 1, shiftKey: false, preventDefault() {}, stopPropagation() {}});
  lanes.root.dispatchEvent({type: 'pointermove', clientX: 190, pointerId: 1});
  lanes.root.dispatchEvent({type: 'pointerup', clientX: 190, pointerId: 1});
  assert.deepEqual(undoSteps, ['undoStep', 'commit', 'undoStep']);

  // Remove audio button calls undoStep before & after commit
  const removeBtn = findAll(lanes.settings, (n) => n.tagName === 'BUTTON' && n.textContent === 'Remove audio')[0];
  assert.ok(removeBtn);
  undoSteps.length = 0;
  removeBtn.dispatchEvent({type: 'click'});
  assert.equal(state.audio_clips.length, 0);
  assert.deepEqual(undoSteps, ['undoStep', 'commit', 'undoStep']);
});

test('TimelineEditor.resizeStart calls host.undoStep before and after commit', () => {
  const undoSteps = [];
  const editor = Object.create(TimelineEditor.prototype);
  const trackEl = document.createElement('div');
  Object.defineProperty(editor, 'readOnly', {value: [], configurable: true});
  Object.assign(editor, {
    state: {version: 1, prompt: '', boxes: [{id: 'b1', frames: 120, prompt: 'A', seed: 1, cut: true}]},
    selected: 0,
    trackEl,
    host: {
      context: () => 39,
      undoStep: () => undoSteps.push('undoStep'),
    },
    defaultSpan: () => 240,
    nearestSnapPoint: () => null,
    renderPanel() {},
    inspectClip() {},
    renderTrack() {},
    renderPanelInfo() {},
    renderHead() {},
    commit() { undoSteps.push('commit'); },
    capture(_ev, onMove, onEnd) {
      onMove({clientX: 250, shiftKey: true});
      onEnd();
    },
  });

  editor.resizeStart({button: 0, clientX: 100, preventDefault() {}, stopPropagation() {}}, 0);
  assert.notEqual(editor.state.boxes[0].frames, 120);
  assert.deepEqual(undoSteps, ['undoStep', 'commit', 'undoStep']);
});

test('PatchInspector number inputs track committed values for Ctrl/Cmd+Z undo', () => {
  const inspector = new PatchInspector();
  assert.equal(historyShortcut(keyEvent(inspector.fadeInInput, {key: 'z', ctrlKey: true})), 'undo');
  assert.equal(historyShortcut(keyEvent(inspector.fadeOutInput, {key: 'z', ctrlKey: true})), 'undo');

  const updates = [];
  inspector._update = (patch) => updates.push(patch);
  inspector.fadeInInput.value = '8';
  assert.equal(historyShortcut(keyEvent(inspector.fadeInInput, {key: 'z', ctrlKey: true})), null);
  inspector.fadeInInput.dispatchEvent({type: 'change'});
  assert.deepEqual(updates, [{fade_in: 8}]);
  assert.equal(historyShortcut(keyEvent(inspector.fadeInInput, {key: 'z', ctrlKey: true})), 'undo');
});
