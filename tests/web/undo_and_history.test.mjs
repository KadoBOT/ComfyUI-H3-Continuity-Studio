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

  // While PatchInspector mask editor is open: Studio.key must never invoke host.undo() or host.redo().
  calls.length = 0;
  stubStudio.patchInspector = {_maskOpen: true};
  const evMaskUndo = keyEvent(select, {key: 'z'});
  stubStudio.key(evMaskUndo);
  assert.equal(evMaskUndo.defaultPrevented, true);
  assert.equal(evMaskUndo.stopped, true);
  const evMaskRedo = keyEvent(select, {key: 'z', shiftKey: true});
  stubStudio.key(evMaskRedo);
  assert.equal(evMaskRedo.defaultPrevented, true);
  assert.equal(evMaskRedo.stopped, true);
  const evMaskRedoY = keyEvent(select, {key: 'y'});
  stubStudio.key(evMaskRedoY);
  assert.equal(evMaskRedoY.defaultPrevented, true);
  assert.equal(evMaskRedoY.stopped, true);
  assert.deepEqual(calls, []);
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

test('TimelineHost undo/redo reconciles clear, same-seed switch, relink, multi-step jump, skips metadata edits, and reports busy/missing takes', async () => {
  const {TakesClient} = await import('../../web/h3c_takes.mjs');
  const {importVideoBatch} = await import('../../web/h3c_video_import.mjs');
  const initialDoc = {
    version: 1,
    prompt: 'base',
    boxes: [
      {id: 'a', frames: 107, prompt: 'First', seed: 42, cut: true},
      {id: 'b', frames: 107, prompt: 'Second', seed: 99, cut: true, imported: true, import_name: 'v1.mp4', exact: true},
    ],
  };
  const widget = {name: 'timeline', value: JSON.stringify(initialDoc)};
  const nameWidget = {name: 'name', value: 'seq_undo'};
  const pidWidget = {name: 'project_id', value: 'p_undo'};
  const node = {
    id: 7,
    type: 'H3C_Timeline',
    widgets: [nameWidget, widget, pidWidget],
    inputs: [],
    properties: {h3c_project_id: 'p_undo'},
    setDirtyCanvas() {},
  };

  const reconcileCalls = [];
  let reconcileResponder = async (body) => ({
    ok: true,
    reconciled: true,
    missing: [],
    active_takes: {...host.activeTakes, ...body.active_takes},
  });
  const notices = [];
  const host = Object.create(TimelineHost.prototype);
  const state = structuredClone(initialDoc);
  Object.assign(host, {
    node,
    widget,
    projectIdWidget: pidWidget,
    removed: false,
    project: null,
    activeTakes: null,
    _reconcileTicket: 0,
    takesClient: new TakesClient(async (url, body) => {
      if (url === '/h3c/timeline/takes/reconcile') {
        reconcileCalls.push(structuredClone(body));
        return reconcileResponder(body);
      }
      return {ok: true};
    }),
    editor: {
      state,
      selected: 0,
      selectedShot: 1,
      followNote: '',
      root: document.createElement('div'),
      box() { return this.state.boxes[this.selected]; },
      load() { this.state = JSON.parse(widget.value); },
      renderHint() { notices.push(this.followNote); },
      flushTyping() {},
    },
    changed() {},
    async refresh() {},
    showUndoTakeNotice(text, opts) {
      notices.push({text, opts});
      TimelineHost.prototype.showUndoTakeNotice.call(this, text, opts);
    },
  });
  host.history = new TimelineHistory({
    read: () => host.historyState(),
    identity: () => 'seq_undo/p_undo',
    apply: (value) => host.restoreHistory(value),
    notify: () => {},
    group: () => null,
    flush: () => {},
    fresh: true,
  });

  // Initial status populates live activeTakes and backfills entry 0 without adding an undo step.
  host.syncActiveTakesFromStatus({
    ok: true,
    active_takes: {a: '2026-12-05T10:00:00', b: '2026-12-05T10:01:00'},
  });
  assert.equal(host.history.entries.length, 1);
  assert.deepEqual(host.history.value.active_takes, {a: '2026-12-05T10:00:00', b: '2026-12-05T10:01:00'});

  // 1. Pure metadata edit (prompt) -> Undo/Redo sends ZERO reconciliation requests.
  const docPrompt = JSON.parse(widget.value);
  docPrompt.boxes[0].prompt = 'Edited prompt';
  host.writeTimeline(JSON.stringify(docPrompt));
  assert.equal(host.history.entries.length, 2);
  host.undo();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(reconcileCalls.length, 0);
  host.redo();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(reconcileCalls.length, 0);

  // 2. Clearing a normal rendered clip records an undo entry; Undo restores it, Redo vacates it.
  host.setActiveTake('a', null);
  host.history.capture();
  assert.equal(host.history.entries.length, 3);
  host.undo();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(reconcileCalls.length, 1);
  assert.deepEqual(reconcileCalls[0], {active_takes: {a: '2026-12-05T10:00:00'}});
  host.redo();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(reconcileCalls.length, 2);
  assert.deepEqual(reconcileCalls[1], {active_takes: {a: null}});

  // 3. Same-seed take switch on clip a -> Undo swaps back, Redo swaps forward.
  host.setActiveTake('a', '2026-12-05T10:10:00');
  host.history.capture();
  host.setActiveTake('a', '2026-12-05T10:20:00');
  host.history.capture();
  reconcileCalls.length = 0;
  host.undo();
  await new Promise((r) => setTimeout(r, 10));
  assert.deepEqual(reconcileCalls, [{active_takes: {a: '2026-12-05T10:10:00'}}]);
  host.redo();
  await new Promise((r) => setTimeout(r, 10));
  assert.deepEqual(reconcileCalls[1], {active_takes: {a: '2026-12-05T10:20:00'}});

  // 4. Relinking imported video clip b with same seed -> updates activeTakes and Undo restores earlier segment.
  const relinkState = JSON.parse(widget.value);
  const relinkRes = await importVideoBatch([{name: 'v2.mp4', type: 'video/mp4'}], {
    state: relinkState,
    relinkIndex: 1,
    host: {
      setActiveTake: (k, c) => host.setActiveTake(k, c),
      async importVideo(_file, {boxId, seed}) {
        assert.equal(boxId, 'b');
        assert.equal(seed, 99);
        return {ok: true, box_id: 'b', frames: 120, entry: {created: '2026-12-05T10:30:00', source_name: 'v2.mp4'}};
      },
    },
  });
  assert.deepEqual(relinkRes.imported, [1]);
  host.writeTimeline(JSON.stringify(relinkState));
  assert.equal(host.activeTakes.b, '2026-12-05T10:30:00');

  // 5. Multi-step jump across 5 history entries reconciles final active_takes in ONE server request.
  reconcileCalls.length = 0;
  assert.equal(host.history.index, 5);
  host.jumpHistory(0);
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(reconcileCalls.length, 1);
  assert.deepEqual(reconcileCalls[0], {
    active_takes: {a: '2026-12-05T10:00:00', b: '2026-12-05T10:01:00'},
  });

  // 6. Busy render rejection surfaces non-destructive user notice.
  reconcileResponder = async () => ({ok: false, busy: true, error: "Wait until this sequence's runs finish."});
  notices.length = 0;
  host.jumpHistory(5);
  await new Promise((r) => setTimeout(r, 10));
  assert.ok(notices.some((n) => typeof n === 'string' && /left untouched/i.test(n) && /Wait until/.test(n)));

  // 7. Missing deleted take reports the missing take clearly while syncing remaining valid takes.
  host.setActiveTake('a', null);
  reconcileResponder = async () => ({
    ok: true,
    reconciled: true,
    missing: [{key: 'a', kind: 'box', id: 'a', created: '2026-12-05T10:00:00'}],
    active_takes: {a: null, b: '2026-12-05T10:01:00'},
  });
  notices.length = 0;
  host.jumpHistory(0);
  await new Promise((r) => setTimeout(r, 10));
  assert.ok(notices.some((n) => typeof n === 'string' && /2026-12-05T10:00:00/.test(n) && /no longer on disk/.test(n)));
});

test('syncActiveTakesFromStatus patches re-rendered takes so unrelated Undo keeps Take B active with zero reconcile calls', async () => {
  const {TakesClient} = await import('../../web/h3c_takes.mjs');
  const initialDoc = {
    version: 1,
    prompt: 'base',
    boxes: [
      {id: 'a', frames: 107, prompt: 'Clip 1', seed: 11, cut: true},
      {id: 'b', frames: 107, prompt: 'Clip 2', seed: 22, cut: true},
    ],
  };
  const widget = {name: 'timeline', value: JSON.stringify(initialDoc)};
  const nameWidget = {name: 'name', value: 'seq_rerender'};
  const pidWidget = {name: 'project_id', value: 'p_rerender'};
  const node = {
    id: 8,
    type: 'H3C_Timeline',
    widgets: [nameWidget, widget, pidWidget],
    inputs: [],
    properties: {h3c_project_id: 'p_rerender'},
    setDirtyCanvas() {},
  };
  const reconcileCalls = [];
  const host = Object.create(TimelineHost.prototype);
  Object.assign(host, {
    node,
    widget,
    projectIdWidget: pidWidget,
    removed: false,
    project: null,
    activeTakes: null,
    _desiredActiveTakes: null,
    _desiredVersion: 0,
    _reconcileLoop: null,
    _reconcileTicket: 0,
    takesClient: new TakesClient(async (url, body) => {
      if (url === '/h3c/timeline/takes/reconcile') reconcileCalls.push(structuredClone(body));
      return {ok: true, reconciled: true, missing: [], active_takes: {...host.activeTakes, ...body.active_takes}};
    }),
    editor: {
      state: structuredClone(initialDoc),
      selected: 0,
      selectedShot: 1,
      followNote: '',
      root: document.createElement('div'),
      box() { return this.state.boxes[this.selected]; },
      load() { this.state = JSON.parse(widget.value); },
      renderHint() {},
      flushTyping() {},
    },
    changed() {},
    async refresh() {},
  });
  host.history = new TimelineHistory({
    read: () => host.historyState(),
    identity: () => 'seq_rerender/p_rerender',
    apply: (value) => host.restoreHistory(value),
    notify: () => {},
    group: () => null,
    flush: () => {},
    fresh: true,
  });

  // Initial status: Clip 1 has Take A.
  host.syncActiveTakesFromStatus({ok: true, active_takes: {a: '2026-12-05T10:00:00', b: '2026-12-05T10:01:00'}});
  assert.deepEqual(host.history.value.active_takes, {a: '2026-12-05T10:00:00', b: '2026-12-05T10:01:00'});

  // Re-render Clip 1 -> server status now reports Take B. Current history entry must patch to Take B!
  host.syncActiveTakesFromStatus({ok: true, active_takes: {a: '2026-12-05T10:05:00', b: '2026-12-05T10:01:00'}});
  assert.equal(host.history.entries.length, 1);
  assert.deepEqual(host.history.value.active_takes, {a: '2026-12-05T10:05:00', b: '2026-12-05T10:01:00'});

  // Make an unrelated edit to Clip 2's prompt and press Undo.
  const edited = JSON.parse(widget.value);
  edited.boxes[1].prompt = 'Clip 2 edited';
  host.writeTimeline(JSON.stringify(edited));
  assert.equal(host.history.entries.length, 2);

  host.undo();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(JSON.parse(widget.value).boxes[1].prompt, 'Clip 2');
  assert.equal(host.activeTakes.a, '2026-12-05T10:05:00');
  assert.equal(reconcileCalls.length, 0, 'unrelated Undo after re-render must send zero reconcile requests');
});

test('TimelineHost single-flight reconcile coalesces rapid Undo-to-Redo and Undo x3 bursts with at most 1 in-flight request', async () => {
  const {TakesClient, reconcileMissingNote} = await import('../../web/h3c_takes.mjs');
  const initialDoc = {
    version: 1,
    prompt: 'base',
    requires: ['video-layers-1'],
    boxes: [
      {
        id: 'a',
        frames: 107,
        prompt: 'Clip 1',
        seed: 11,
        cut: true,
        layers: [{id: 'la', prompt: 'Layer A', seed: 12}],
        switch: {fade: 0, cuts: [{at: 40, to: 'la'}]},
      },
    ],
  };
  const widget = {name: 'timeline', value: JSON.stringify(initialDoc)};
  const nameWidget = {name: 'name', value: 'seq_burst'};
  const pidWidget = {name: 'project_id', value: 'p_burst'};
  const node = {
    id: 9,
    type: 'H3C_Timeline',
    widgets: [nameWidget, widget, pidWidget],
    inputs: [],
    properties: {h3c_project_id: 'p_burst'},
    setDirtyCanvas() {},
  };

  let diskState = {a: 'T0', 'layer:la': 'L0'};
  let inFlight = 0;
  let maxInFlight = 0;
  const pendingRequests = [];
  const reconcileBodies = [];

  const host = Object.create(TimelineHost.prototype);
  Object.assign(host, {
    node,
    widget,
    projectIdWidget: pidWidget,
    removed: false,
    project: null,
    activeTakes: null,
    _desiredActiveTakes: null,
    _desiredVersion: 0,
    _reconcileLoop: null,
    _reconcileTicket: 0,
    takesClient: new TakesClient((url, body) => {
      assert.equal(url, '/h3c/timeline/takes/reconcile');
      inFlight += 1;
      maxInFlight = Math.max(maxInFlight, inFlight);
      reconcileBodies.push(structuredClone(body.active_takes));
      return new Promise((resolve) => {
        pendingRequests.push(() => {
          diskState = {...diskState, ...body.active_takes};
          inFlight -= 1;
          resolve({ok: true, reconciled: true, missing: [], active_takes: {...diskState}});
        });
      });
    }),
    editor: {
      state: structuredClone(initialDoc),
      selected: 0,
      selectedShot: 1,
      followNote: '',
      root: document.createElement('div'),
      box() { return this.state.boxes[this.selected]; },
      load() { this.state = JSON.parse(widget.value); },
      renderHint() {},
      flushTyping() {},
    },
    changed() {},
    async refresh() {},
  });
  host.history = new TimelineHistory({
    read: () => host.historyState(),
    identity: () => 'seq_burst/p_burst',
    apply: (value) => host.restoreHistory(value),
    notify: () => {},
    group: () => null,
    flush: () => {},
    fresh: true,
  });

  // Initial status captures both box a and layer:la.
  host.syncActiveTakesFromStatus({ok: true, active_takes: {...diskState}});
  assert.deepEqual(host.history.value.active_takes, {a: 'T0', 'layer:la': 'L0'});

  // Build 3 distinct take history entries: T0 -> T1 -> T2 -> T3 (with layer take change on T3).
  for (const [boxTake, layerTake] of [['T1', 'L0'], ['T2', 'L0'], ['T3', 'L1']]) {
    diskState = {a: boxTake, 'layer:la': layerTake};
    host.setActiveTake('a', boxTake);
    host.setActiveTake('layer:la', layerTake);
    host.history.capture();
  }
  assert.equal(host.history.entries.length, 4);
  assert.equal(host.history.index, 3);

  // 1. Rapid Undo-to-Redo while first reconcile is still in flight.
  host.undo(); // wants T2, L0
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(pendingRequests.length, 1);
  assert.deepEqual(reconcileBodies[0], {a: 'T2', 'layer:la': 'L0'});

  // Status poll arriving while reconcile loop is active must be ignored!
  host.syncActiveTakesFromStatus({ok: true, active_takes: {a: 'STALE', 'layer:la': 'STALE'}});
  assert.notEqual(host.activeTakes.a, 'STALE');

  // Press Redo BEFORE the first request resolves!
  host.redo(); // wants T3, L1 again
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(pendingRequests.length, 1, 'must not send a second concurrent reconcile while first is in flight');

  // Resolve first request (disk is now T2/L0); loop must automatically send follow-up to T3/L1.
  pendingRequests.shift()();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(pendingRequests.length, 1, 'follow-up reconcile must be sent after first resolves');
  assert.deepEqual(reconcileBodies[1], {a: 'T3', 'layer:la': 'L1'});

  pendingRequests.shift()();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(pendingRequests.length, 0);
  assert.equal(maxInFlight, 1, 'at most one reconcile request may be in flight at any time');
  assert.deepEqual(diskState, {a: 'T3', 'layer:la': 'L1'});
  assert.deepEqual(host.activeTakes, {a: 'T3', 'layer:la': 'L1'});

  // 2. Rapid Undo x3 (T3 -> T2 -> T1 -> T0): T1 is coalesced; disk converges to T0/L0.
  reconcileBodies.length = 0;
  host.undo(); // -> T2, L0 (starts request 1)
  await new Promise((r) => setTimeout(r, 0));
  host.undo(); // -> T1, L0 (coalesced)
  host.undo(); // -> T0, L0 (overwrites desired target)
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(pendingRequests.length, 1);
  assert.deepEqual(reconcileBodies[0], {a: 'T2', 'layer:la': 'L0'});

  pendingRequests.shift()();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(pendingRequests.length, 1);
  assert.deepEqual(reconcileBodies[1], {a: 'T0'}, 'intermediate T1 must be coalesced into final T0 (layer:la already L0)');

  pendingRequests.shift()();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(pendingRequests.length, 0);
  assert.equal(maxInFlight, 1);
  assert.deepEqual(diskState, {a: 'T0', 'layer:la': 'L0'});
  assert.deepEqual(host.activeTakes, {a: 'T0', 'layer:la': 'L0'});

  // 3. reconcileMissingNote formats deleted layer takes clearly.
  const missingLayerMsg = reconcileMissingNote(initialDoc, [
    {key: 'layer:la', kind: 'layer', id: 'la', created: '2026-12-05T10:15:00'},
  ]);
  assert.match(missingLayerMsg, /clip 1 layer la take 12-05 10:15 \(2026-12-05T10:15:00\)/);
});
