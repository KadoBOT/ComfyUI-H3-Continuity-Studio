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
globalThis.innerWidth ??= 1280;
globalThis.innerHeight ??= 800;
const origCreateElement = document.createElement.bind(document);
document.createElement = function (...args) {
  const el = origCreateElement(...args);
  if (el.style && typeof el.style.removeProperty !== 'function') {
    el.style.removeProperty = (k) => { delete el.style[k]; };
    el.style.setProperty ??= (k, v) => { el.style[k] = v; };
  }
  return el;
};
const proto = Object.getPrototypeOf(document.createElement('div'));
proto.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
if (!('validity' in proto)) Object.defineProperty(proto, 'validity', {get: () => ({valid: true})});
proto.querySelectorAll ??= () => [];
proto.querySelector ??= () => null;
proto.setCustomValidity ??= () => {};
proto.focus ??= () => {};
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
    if (specifier.endsWith('/scripts/app.js')) return {shortCircuit: true, url: 'h3c-undo-mock://app.js'};
    if (specifier.endsWith('/scripts/api.js')) return {shortCircuit: true, url: 'h3c-undo-mock://api.js'};
    return nextResolve(specifier, context);
  },
  load(url, context, nextLoad) {
    if (url === 'h3c-undo-mock://app.js') {
      return {
        shortCircuit: true,
        format: 'module',
        source: `export const app = { rootGraph: null, graph: null, canvas: { pause_rendering: false, setDirty() {} }, ui: { settings: { getSettingValue() { return true; }, setSettingValue() {} } }, registerExtension() {}, graphToPrompt: async () => ({output: {}, workflow: {nodes: []}}) };`,
      };
    }
    if (url === 'h3c-undo-mock://api.js') {
      return {
        shortCircuit: true,
        format: 'module',
        source: `export const api = { clientId: 'test', apiURL(p) { return p; }, addEventListener() {}, removeEventListener() {}, async fetchApi() { return { ok: true, status: 200, json: async () => ({ok: true}), text: async () => '{"ok":true}' }; } };`,
      };
    }
    return nextLoad(url, context);
  },
});

const {historyShortcut, TimelineHistory} = await import('../../web/h3c_history.mjs');
const {Studio} = await import('../../web/h3c_studio.mjs');
const {TimelineHost} = await import('../../web/h3c_timeline.js');

function keyEvent(target, {key = 'z', ctrlKey = true, metaKey = false, shiftKey = false, altKey = false} = {}) {
  let prevented = false;
  let stopped = false;
  return {
    key,
    ctrlKey,
    metaKey,
    shiftKey,
    altKey,
    repeat: false,
    isComposing: false,
    target,
    get defaultPrevented() { return prevented; },
    get stopped() { return stopped; },
    preventDefault() { prevented = true; },
    stopPropagation() { stopped = true; },
  };
}

test('historyShortcut triggers Studio undo/redo on non-text controls and committed number inputs, but preserves native text undo in text fields', () => {
  const select = document.createElement('select');
  assert.equal(historyShortcut(keyEvent(select, {key: 'z'})), 'undo');
  assert.equal(historyShortcut(keyEvent(select, {key: 'z', shiftKey: true})), 'redo');
  assert.equal(historyShortcut(keyEvent(select, {key: 'y'})), 'redo');

  const checkbox = document.createElement('input');
  checkbox.type = 'checkbox';
  assert.equal(historyShortcut(keyEvent(checkbox, {key: 'z'})), 'undo');

  const range = document.createElement('input');
  range.type = 'range';
  assert.equal(historyShortcut(keyEvent(range, {key: 'z'})), 'undo');

  const text = document.createElement('input');
  text.type = 'text';
  assert.equal(historyShortcut(keyEvent(text, {key: 'z'})), null);

  const area = document.createElement('textarea');
  assert.equal(historyShortcut(keyEvent(area, {key: 'z'})), null);

  // Committed frames number input triggers Studio undo; mid-typing draft keeps native input undo.
  const frames = document.createElement('input');
  frames.type = 'number';
  frames.dataset.h3cUndoWhenCommitted = '1';
  frames.dataset.h3cCommittedValue = '158';
  frames.value = '158';
  assert.equal(historyShortcut(keyEvent(frames, {key: 'z'})), 'undo');
  frames.value = '15';
  assert.equal(historyShortcut(keyEvent(frames, {key: 'z'})), null);
});

test('Studio.key stops Ctrl+Z / Ctrl+Y from bubbling to ComfyUI canvas even when focus is inside a text input', () => {
  const calls = [];
  const stubStudio = Object.create(Studio.prototype);
  Object.assign(stubStudio, {
    libraryManager: null,
    newProjectDialog: null,
    historyDialog: null,
    projectErrorDialog: null,
    host: {
      undo() { calls.push('undo'); },
      redo() { calls.push('redo'); },
    },
  });

  // Inside textarea: native text undo (not prevented), but MUST stopPropagation so ComfyUI canvas never undoes.
  const area = document.createElement('textarea');
  const evText = keyEvent(area, {key: 'z'});
  stubStudio.key(evText);
  assert.equal(evText.defaultPrevented, false);
  assert.equal(evText.stopped, true);
  assert.deepEqual(calls, []);

  const evRedoText = keyEvent(area, {key: 'y'});
  stubStudio.key(evRedoText);
  assert.equal(evRedoText.defaultPrevented, false);
  assert.equal(evRedoText.stopped, true);
  assert.deepEqual(calls, []);

  // On select or committed number input: triggers Studio undo + preventDefault + stopPropagation.
  const select = document.createElement('select');
  const evSelect = keyEvent(select, {key: 'z'});
  stubStudio.key(evSelect);
  assert.equal(evSelect.defaultPrevented, true);
  assert.equal(evSelect.stopped, true);
  assert.deepEqual(calls, ['undo']);
});

test('applyLoadedProject with resetHistory does not leave stale workflow JSON in Studio undo history', () => {
  const staleDoc = {version: 1, prompt: 'stale workflow', boxes: [{id: 'b1', frames: 107, prompt: 'Old', seed: 1, cut: true}]};
  const freshDoc = {version: 1, prompt: 'saved on disk', boxes: [{id: 'b1', frames: 158, prompt: 'Current', seed: 2, cut: true}]};
  const widget = {name: 'timeline', value: JSON.stringify(staleDoc)};
  const nameWidget = {name: 'name', value: 'seq_test'};
  const pidWidget = {name: 'project_id', value: 'p1'};
  const node = {
    id: 1,
    type: 'H3C_Timeline',
    widgets: [nameWidget, widget, pidWidget],
    inputs: [],
    properties: {h3c_project_id: 'p1', h3c_project_revision: 1},
    setDirtyCanvas() {},
  };
  const host = Object.create(TimelineHost.prototype);
  let notifyCount = 0;
  Object.assign(host, {
    node,
    widget,
    projectIdWidget: pidWidget,
    removed: false,
    projectStore: {bind() {}, lastLoaded: null},
    editor: {
      selected: 0,
      box: () => ({id: 'b1'}),
      load() { host.history.capture(true); },
      takes: null,
    },
    schedule() {},
    handleComfyError(_where, err) { throw err; },
  });
  host.history = new TimelineHistory({
    read: () => host.historyState(),
    identity: () => `${host.sequenceName()}/${host.node.properties?.h3c_project_id ?? ''}`,
    apply: () => {},
    notify: () => { notifyCount += 1; },
    group: () => null,
    flush: () => {},
    fresh: true,
  });

  // Initial load from disk (resetHistory: true) must reset history so Undo cannot jump back to staleDoc.
  host.applyLoadedProject(
    {id: 'p1', sequence: 'seq_test', revision: 5, disk_sig: 'sig5', timeline: freshDoc},
    {preserveSelection: true, resetHistory: true},
  );
  assert.equal(host.history.canUndo, false);
  assert.equal(host.history.entries.length, 1);
  assert.equal(host.history.value.timeline.boxes[0].frames, 158);
  assert.ok(notifyCount > 0);
});
