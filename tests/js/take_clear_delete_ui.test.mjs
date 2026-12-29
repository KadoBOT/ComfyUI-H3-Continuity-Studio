import {test} from 'node:test';
import assert from 'node:assert/strict';
import {TakesClient, TakesPanel, reconcileMissingNote} from '../../web/h3c_takes.mjs';

function installMiniDom() {
  class FakeClassList {
    constructor(el) { this._el = el; this._set = new Set(); }
    _sync(str) { this._set = new Set(String(str || '').trim().split(/\s+/).filter(Boolean)); }
    _str() { return [...this._set].join(' '); }
    add(...names) { for (const n of names) if (n) this._set.add(n); this._el._className = this._str(); }
    remove(...names) { for (const n of names) this._set.delete(n); this._el._className = this._str(); }
    contains(name) { return this._set.has(name); }
    toggle(name, force) {
      const next = force === undefined ? !this._set.has(name) : Boolean(force);
      if (next) this._set.add(name); else this._set.delete(name);
      this._el._className = this._str();
      return next;
    }
  }
  class FakeNode {
    constructor(tag) {
      this.tagName = String(tag).toUpperCase();
      this.nodeType = 1;
      this.children = [];
      this.childNodes = this.children;
      this.parentNode = null;
      this.attributes = new Map();
      this.hidden = false;
      this.disabled = false;
      this.value = '';
      this.type = '';
      this.title = '';
      this._textContent = '';
      this._className = '';
      this._listeners = new Map();
      this.classList = new FakeClassList(this);
    }
    get className() { return this._className; }
    set className(val) { this._className = String(val ?? ''); this.classList._sync(this._className); }
    get textContent() {
      if (this.children.length) return this.children.map((c) => c.textContent ?? '').join('');
      return this._textContent;
    }
    set textContent(val) { this.children.length = 0; this._textContent = String(val ?? ''); }
    setAttribute(k, v) { this.attributes.set(k, String(v)); if (k === 'id') this.id = String(v); }
    getAttribute(k) { return this.attributes.get(k) ?? null; }
    append(...nodes) {
      for (const n of nodes) {
        const node = typeof n === 'string' ? {nodeType: 3, data: n, textContent: n, parentNode: this} : n;
        if (!node) continue;
        node.parentNode = this;
        this.children.push(node);
      }
    }
    replaceChildren(...nodes) {
      for (const c of this.children) c.parentNode = null;
      this.children.length = 0;
      this._textContent = '';
      this.append(...nodes);
    }
    after(...nodes) {
      for (const n of nodes) {
        const from = n.parentNode?.children;
        if (from?.includes(n)) from.splice(from.indexOf(n), 1);
        n.parentNode = this.parentNode;
      }
      const siblings = this.parentNode.children;
      siblings.splice(siblings.indexOf(this) + 1, 0, ...nodes);
    }
    addEventListener(type, fn) {
      const list = this._listeners.get(type) ?? [];
      list.push(fn);
      this._listeners.set(type, list);
    }
    dispatchEvent(event) {
      let cur = this;
      while (cur) {
        for (const fn of cur._listeners?.get(event.type) ?? []) fn(event);
        cur = event.bubbles ? cur.parentNode : null;
      }
      return true;
    }
    click() {
      if (this.disabled) return;
      this.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
    }
    isEqualNode(other) {
      if (!other || this.nodeType !== other.nodeType || this.tagName !== other.tagName) return false;
      if (this.textContent !== other.textContent || this.disabled !== other.disabled || this.title !== other.title) return false;
      if (this.children.length !== other.children.length) return false;
      return this.children.every((c, i) => c.isEqualNode(other.children[i]));
    }
    querySelectorAll(tag) {
      const out = [];
      const walk = (node) => {
        for (const c of node.children ?? []) {
          if (c.nodeType !== 1) continue;
          if (c.tagName === tag.toUpperCase()) out.push(c);
          walk(c);
        }
      };
      walk(this);
      return out;
    }
  }
  const head = new FakeNode('head');
  const body = new FakeNode('body');
  const byId = new Map();
  globalThis.document = {
    head,
    body,
    createElement: (tag) => new FakeNode(tag),
    createTextNode: (text) => ({
      nodeType: 3, data: String(text), textContent: String(text), parentNode: null,
      isEqualNode(other) { return Boolean(other && other.nodeType === 3 && other.data === this.data); },
    }),
    getElementById: (id) => byId.get(id) ?? null,
  };
  const origAppend = head.append.bind(head);
  head.append = (...nodes) => {
    for (const n of nodes) if (n?.id) byId.set(n.id, n);
    return origAppend(...nodes);
  };
  if (typeof globalThis.CustomEvent !== 'function') {
    globalThis.CustomEvent = class CustomEvent {
      constructor(type, init = {}) { this.type = type; this.bubbles = Boolean(init.bubbles); this.detail = init.detail; }
    };
  }
}

function makePanel({projectAttached = false, takesHandler, boxOverrides = {}} = {}) {
  installMiniDom();
  const events = [];
  const commits = [];
  const refreshes = [];
  const undoSteps = [];
  const boxObj = {id: 'b1', seed: 42, ...boxOverrides};
  const editor = {
    selected: 0,
    activeTab: 'takes',
    stale: false,
    status: {ok: true, boxes: [{id: 'b1'}]},
    state: {boxes: [boxObj]},
    box: () => boxObj,
    commit: () => commits.push(structuredClone(boxObj)),
    host: {
      projectAttached,
      undoStep: () => undoSteps.push(true),
      refresh: () => refreshes.push(true),
      takes: takesHandler,
    },
  };
  const panel = new TakesPanel(editor);
  const hostEl = document.createElement('div');
  hostEl.append(panel.root, panel.bridgeRoot);
  hostEl.addEventListener('h3c-takes-changing', () => events.push('changing'));
  hostEl.addEventListener('h3c-takes-changed', () => events.push('changed'));
  return {panel, editor, boxObj, events, commits, refreshes, undoSteps};
}

function buttonByText(root, label) {
  return root.querySelectorAll('button').find((b) => b.textContent === label) ?? null;
}

test('TakesClient posts clear action to /h3c/timeline/takes/clear', async () => {
  const sent = [];
  const client = new TakesClient(async (url, body) => { sent.push([url, body]); return {ok: true}; });
  assert.deepEqual(await client.send('clear', {box: 'b1'}), {ok: true});
  assert.deepEqual(sent, [['/h3c/timeline/takes/clear', {box: 'b1'}]]);
});

test('clip In use row renders New take and Delete buttons only when clip is editable', () => {
  const {panel} = makePanel({takesHandler: async () => ({ok: true})});
  panel.list = {
    box: 'b1',
    found: {
      ok: true,
      busy: false,
      box: {in_use: {created: '2026-12-05T10:00:00', seed: 42}, takes: [], warnings: []},
      bridge: {in_use: {created: '2026-12-05T10:01:00', seed: 7}, takes: []},
    },
  };
  panel.show();
  assert.ok(buttonByText(panel.boxSection.inUseEl, 'New take'));
  assert.ok(buttonByText(panel.boxSection.inUseEl, 'Delete'));
  // Bridge section should not have clip-only New take / Delete buttons.
  assert.equal(buttonByText(panel.bridgeSection.inUseEl, 'New take'), null);
  assert.equal(buttonByText(panel.bridgeSection.inUseEl, 'Delete'), null);

  // Managed attached projects hide both buttons.
  const attached = makePanel({projectAttached: true, takesHandler: async () => ({ok: true})});
  attached.panel.list = panel.list;
  attached.panel.show();
  assert.equal(buttonByText(attached.panel.boxSection.inUseEl, 'New take'), null);
  assert.equal(buttonByText(attached.panel.boxSection.inUseEl, 'Delete'), null);
});

test('clicking New take archives active take, clears clip source flags, and refreshes Studio', async () => {
  const calls = [];
  const {panel, boxObj, events, commits, refreshes} = makePanel({
    boxOverrides: {imported: true, import_name: 'clip.mp4', source_take: 't0', freeze: {frame: 0}},
    takesHandler: async (action, body) => {
      calls.push([action, body]);
      if (action === 'clear') return {ok: true, archived: true, folder: 'takes/seg_0001_20261205'};
      if (action === 'list') return {ok: true, busy: false, box: {in_use: null, takes: [{folder: 'takes/seg_0001_20261205', created: '2026-12-05T10:00:00', seed: 42, usable: true, why: ''}], warnings: []}};
      return {ok: true};
    },
  });
  panel.list = {
    box: 'b1',
    found: {ok: true, busy: false, box: {in_use: {created: '2026-12-05T10:00:00', seed: 42, imported: true}, takes: [], warnings: []}},
  };
  panel.show();
  buttonByText(panel.boxSection.inUseEl, 'New take').click();
  await new Promise((r) => setTimeout(r, 10));

  assert.equal(calls[0][0], 'clear');
  assert.deepEqual(calls[0][1], {box: 'b1'});
  assert.deepEqual(events, ['changing', 'changed']);
  assert.equal(boxObj.imported, undefined);
  assert.equal(boxObj.import_name, undefined);
  assert.equal(boxObj.source_take, undefined);
  assert.equal(boxObj.freeze, undefined);
  assert.equal(commits.length, 1);
  assert.equal(refreshes.length, 1);
  assert.equal(calls.some(([action]) => action === 'list'), true);
});

test('clicking Delete on In use runs dry-run confirm then deletes current take and refreshes', async () => {
  const calls = [];
  const {panel, events, refreshes} = makePanel({
    takesHandler: async (action, body) => {
      calls.push([action, body]);
      if (action === 'delete' && body.apply === false) {
        return {ok: true, count: 1, bytes: 2048, protected_by_checkpoints: 0};
      }
      if (action === 'delete' && body.apply === true) {
        return {ok: true, count: 1, bytes: 2048, protected_by_checkpoints: 0};
      }
      if (action === 'list') return {ok: true, busy: false, box: {in_use: null, takes: [], warnings: []}};
      return {ok: true};
    },
  });
  panel.list = {
    box: 'b1',
    found: {ok: true, busy: false, box: {in_use: {created: '2026-12-05T10:00:00', seed: 42}, takes: [], warnings: []}},
  };
  panel.show();
  buttonByText(panel.boxSection.inUseEl, 'Delete').click();
  await new Promise((r) => setTimeout(r, 10));

  assert.deepEqual(calls[0], ['delete', {scope: 'current', box: 'b1', apply: false}]);
  assert.equal(panel.boxSection.confirmEl.hidden, false);
  assert.match(panel.boxSection.askEl.textContent, /Delete current take.*2 KB.*can’t be undone/);
  // The question is right under the take in use, above the list of takes.
  const shown = panel.boxSection.root.children;
  assert.equal(shown[shown.indexOf(panel.boxSection.inUseEl) + 1], panel.boxSection.confirmEl);

  panel.boxSection.yesButton.click();
  await new Promise((r) => setTimeout(r, 10));

  assert.deepEqual(calls[1], ['delete', {scope: 'current', box: 'b1', apply: true}]);
  assert.deepEqual(events, ['changing', 'changed']);
  assert.equal(refreshes.length, 1);
  assert.equal(calls.some(([action]) => action === 'list'), true);
});

test('protected current take refuses delete and suggests New take', async () => {
  const {panel} = makePanel({
    takesHandler: async () => ({ok: true, count: 0, bytes: 0, protected_by_checkpoints: 1}),
  });
  panel.list = {
    box: 'b1',
    found: {ok: true, busy: false, box: {in_use: {created: '2026-12-05T10:00:00', seed: 42}, takes: [], warnings: []}},
  };
  panel.show();
  buttonByText(panel.boxSection.inUseEl, 'Delete').click();
  await new Promise((r) => setTimeout(r, 10));

  assert.equal(panel.boxSection.confirmEl.hidden, true);
  assert.match(panel.boxSection.noteEl.textContent, /New take/);
});

test('clearCurrent and Delete current await host.refresh before dispatching h3c-takes-changed', async () => {
  let resolveRefresh;
  const {panel, editor, events} = makePanel({
    takesHandler: async (action) => {
      if (action === 'clear') return {ok: true, archived: true, folder: 'takes/seg_0001'};
      return {ok: true, busy: false, box: {in_use: null, takes: [], warnings: []}};
    },
  });
  editor.host.refresh = () => new Promise((resolve) => { resolveRefresh = resolve; });
  panel.list = {
    box: 'b1',
    found: {ok: true, busy: false, box: {in_use: {created: '2026-12-05T10:00:00', seed: 42}, takes: [], warnings: []}},
  };
  panel.show();
  const clearPromise = panel.clearCurrent(panel.boxSection);
  await new Promise((r) => setTimeout(r, 10));
  assert.deepEqual(events, ['changing']);
  resolveRefresh();
  await clearPromise;
  assert.deepEqual(events, ['changing', 'changed']);
});

test('New take and Delete current are disabled and blocked on readOnly timelines', async () => {
  const calls = [];
  const {panel, editor} = makePanel({
    takesHandler: async (action, body) => { calls.push([action, body]); return {ok: true}; },
  });
  editor.readOnly = ['future-feature'];
  panel.list = {
    box: 'b1',
    found: {ok: true, busy: false, box: {in_use: {created: '2026-12-05T10:00:00', seed: 42}, takes: [], warnings: []}},
  };
  panel.show();
  const newBtn = buttonByText(panel.boxSection.inUseEl, 'New take');
  const delBtn = buttonByText(panel.boxSection.inUseEl, 'Delete');
  assert.equal(newBtn.disabled, true);
  assert.equal(delBtn.disabled, true);
  await panel.clearCurrent(panel.boxSection);
  await panel.remove(panel.boxSection, {scope: 'current'});
  assert.equal(calls.length, 0);
});

test('TakesClient posts reconcile to /h3c/timeline/takes/reconcile and suppresses follow while pending', async () => {
  const sent = [];
  let releaseReconcile;
  let releaseStatus;
  const client = new TakesClient(async (url, body) => {
    sent.push([url, body]);
    await new Promise((resolve) => { releaseReconcile = resolve; });
    return {ok: true, reconciled: true};
  });
  const inFlightStatus = new Promise((resolve) => { releaseStatus = resolve; });
  client.watch(inFlightStatus);

  const promise = client.send('reconcile', {active_takes: {b1: '2026-12-05T10:00:00'}});
  // Immediately after send(), pending > 0 so concurrent statusBody disables follow.
  assert.equal(client.pending, 1);
  assert.equal(JSON.parse(client.statusBody({name: 'seq'})).follow, false);
  // Wait for in-flight status before posting reconcile.
  await new Promise((r) => setTimeout(r, 5));
  assert.equal(sent.length, 0);
  releaseStatus();
  await new Promise((r) => setTimeout(r, 5));
  assert.deepEqual(sent, [['/h3c/timeline/takes/reconcile', {active_takes: {b1: '2026-12-05T10:00:00'}}]]);
  releaseReconcile();
  assert.deepEqual(await promise, {ok: true, reconciled: true});
  assert.equal(client.pending, 0);
  assert.equal(JSON.parse(client.statusBody({name: 'seq'})).follow, true);
});

test('clearCurrent records undo step and updates active_takes for normal rendered clips without source/import fields', async () => {
  const activeUpdates = [];
  const historyRecords = [];
  const {panel, editor, commits, undoSteps} = makePanel({
    takesHandler: async (action) => {
      if (action === 'clear') return {ok: true, archived: true, folder: 'takes/seg_0001_20261205'};
      if (action === 'list') return {ok: true, busy: false, box: {in_use: null, takes: [], warnings: []}};
      return {ok: true};
    },
  });
  editor.host.setActiveTake = (key, created) => activeUpdates.push([key, created]);
  editor.host.recordTakeHistory = () => historyRecords.push(true);
  panel.list = {
    box: 'b1',
    found: {ok: true, busy: false, box: {in_use: {created: '2026-12-05T10:00:00', seed: 42}, takes: [], warnings: []}},
  };
  panel.show();
  await panel.clearCurrent(panel.boxSection);

  assert.deepEqual(activeUpdates, [['b1', null]]);
  assert.equal(historyRecords.length, 1);
  assert.equal(undoSteps.length, 2);
  assert.equal(commits.length, 0);
});

test('TakesPanel.use immediately updates client active_takes before committing', async () => {
  const activeUpdates = [];
  const {panel, editor, commits} = makePanel({
    takesHandler: async (action) => {
      if (action === 'use') return {ok: true, created: '2026-12-05T10:05:00'};
      return {ok: true};
    },
  });
  editor.host.setActiveTake = (key, created) => activeUpdates.push([key, created]);
  panel.list = {
    box: 'b1',
    found: {ok: true, busy: false, box: {in_use: {created: '2026-12-05T10:00:00', seed: 42}, takes: [], warnings: []}},
  };
  await panel.use(panel.boxSection, {folder: 'takes/seg_0001_2', created: '2026-12-05T10:05:00', seed: 42});
  assert.deepEqual(activeUpdates, [['b1', '2026-12-05T10:05:00']]);
  assert.equal(commits.length, 1);
});

test('reconcileMissingNote formats clear user feedback naming deleted takes', () => {
  const state = {boxes: [{id: 'a'}, {id: 'b'}]};
  const note = reconcileMissingNote(state, [
    {key: 'a', kind: 'box', id: 'a', created: '2026-12-05T10:00:00'},
    {key: 'bridge:b', kind: 'bridge', id: 'b', created: '2026-12-05T10:05:00'},
  ]);
  assert.match(note, /clip 1 take 12-05 10:00 \(2026-12-05T10:00:00\)/);
  assert.match(note, /bridge before clip 2 take 12-05 10:05 \(2026-12-05T10:05:00\)/);
  assert.match(note, /no longer on disk/);
});

test('TakesPanel displays predecessor clip number from part.before even when selected clip is at array position 1', () => {
  const {panel} = makePanel({takesHandler: async () => ({ok: true})});
  panel.list = {
    box: 'b1',
    found: {
      ok: true,
      busy: false,
      box: {
        in_use: {created: '2026-12-05T10:05:00', seed: 42, carried_from: '2026-12-05T10:00:00'},
        takes: [
          {
            folder: 'takes/seg_0001_old',
            created: '2026-12-05T10:04:00',
            seed: 41,
            usable: true,
            why: '',
            carried_from: '2026-12-05T09:50:00',
          },
        ],
        warnings: [],
        before: {created: '2026-12-05T10:00:00', number: 3},
      },
    },
  };
  panel.show();
  assert.match(panel.boxSection.inUseEl.textContent, /from clip 3’s take of 12-05 10:00 \(in use\)/);
  assert.match(panel.boxSection.rowsEl.textContent, /from clip 3’s take of 12-05 09:50/);
});

test('Takes.change dispatches target detail on h3c-takes-changing and h3c-takes-changed', async () => {
  const received = [];
  const {panel} = makePanel({
    takesHandler: async (action, body) => {
      if (action === 'delete' && body.apply === false) {
        return {ok: true, count: 1, bytes: 1024, protected_by_checkpoints: 0};
      }
      if (action === 'delete' && body.apply === true) {
        return {ok: true, count: 1, bytes: 1024, protected_by_checkpoints: 0};
      }
      if (action === 'clear') return {ok: true, archived: true};
      if (action === 'use') return {ok: true};
      return {ok: true, busy: false, box: {in_use: null, takes: [], warnings: []}};
    },
  });
  const hostEl = panel.root.parentNode;
  hostEl.addEventListener('h3c-takes-changing', (event) => received.push(['changing', event.detail]));
  hostEl.addEventListener('h3c-takes-changed', (event) => received.push(['changed', event.detail]));

  panel.list = {
    box: 'b1',
    found: {
      ok: true,
      busy: false,
      box: {
        in_use: {created: '2026-12-05T10:00:00', seed: 42},
        takes: [{folder: 'takes/seg_0001_old', created: '2026-12-05T09:00:00', seed: 11, usable: true, why: ''}],
        warnings: [],
      },
    },
  };
  panel.show();

  await panel.removeNow(panel.boxSection, 'b1', {scope: 'take', take: 'takes/seg_0001_old'});
  assert.deepEqual(received[0], ['changing', {
    action: 'delete',
    scope: 'take',
    boxId: 'b1',
    bridge: false,
    patchId: null,
    take: 'takes/seg_0001_old',
    created: null,
  }]);
  assert.deepEqual(received[1], ['changed', received[0][1]]);

  received.length = 0;
  await panel.clearCurrent(panel.boxSection);
  assert.deepEqual(received[0], ['changing', {
    action: 'clear',
    scope: null,
    boxId: 'b1',
    bridge: false,
    patchId: null,
    take: null,
    created: null,
  }]);
  assert.deepEqual(received[1], ['changed', received[0][1]]);
});

test('Studio scopes h3c-takes-changing teardown to active/chosen takes and falls back when detail is absent', async () => {
  const {installDom} = await import('../web/fake_dom.mjs');
  installDom();
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.querySelectorAll ??= () => [];
  proto.querySelector ??= () => null;
  proto.pause ??= () => {};
  proto.load ??= () => {};
  proto.play ??= () => Promise.resolve();
  proto.matches = function (selector) {
    if (selector === 'video:not(.h3cx-live)') return this.tagName === 'VIDEO' && !this.classList.contains('h3cx-live');
    if (selector?.startsWith('.')) return this.classList.contains(selector.slice(1));
    return this.tagName?.toLowerCase() === String(selector || '').toLowerCase();
  };
  const origCreate = document.createElement;
  document.createElement = (tag) => {
    const node = origCreate(tag);
    node.style.setProperty ??= function (k, v) { this[k] = v; };
    node.style.removeProperty ??= function (k) { delete this[k]; };
    return node;
  };
  globalThis.CustomEvent ??= class CustomEvent {
    constructor(type, init = {}) { this.type = type; this.bubbles = Boolean(init.bubbles); this.detail = init.detail; }
  };
  globalThis.MutationObserver ??= class MutationObserver { observe() {} disconnect() {} };
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.window ??= {};
  globalThis.innerWidth = 1400;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = () => ({matches: false, addEventListener() {}, removeEventListener() {}});
  globalThis.requestAnimationFrame = () => 1;
  globalThis.cancelAnimationFrame = () => {};

  const {Studio} = await import('../../web/h3c_studio.mjs');
  const studio = new Studio();
  const makeBox = {id: 'b1', frames: 73, cut: true, prompt: 'Test', seed: 1};
  const editor = {
    selected: 0,
    state: {version: 1, boxes: [makeBox]},
    status: {
      ok: true,
      boxes: [{id: 'b1', status: 'done', video: {file: {filename: 'b1_cur.mp4', subfolder: '', type: 'output'}}}],
    },
    fullLink: Object.assign(document.createElement('a'), {hidden: true}),
    box: () => makeBox,
    statusOf: () => editor.status.boxes[0],
    bridgeStatusOf: () => null,
    pickedLayer: () => null,
    cast: {pinTargets: () => []},
    takes: {list: {box: 'b1', found: {ok: true, busy: false, box: {takes: []}}}},
    setPlayhead() {},
  };
  studio.host = {
    editor,
    watch: () => ({running: false, turn: false, preview: null, failure: null, stopped: false}),
    viewUrl: (f) => `/view?filename=${f.filename}`,
    runningBox: () => null,
    runningBridge: () => null,
    progress: () => '',
  };
  let letGoCalls = 0;
  const origLetGo = studio.letGo.bind(studio);
  studio.letGo = () => { letGoCalls += 1; origLetGo(); };
  studio.refresh = () => {};

  // 1) Active take playing: deleting a non-active saved take does NOT tear down the player.
  studio.view = 'take';
  studio.showVideo('/view?filename=b1_cur.mp4', {view: 'take', box: 'b1'});
  const activeVideo = studio.screen.firstElementChild;
  assert.equal(activeVideo.tagName, 'VIDEO');

  studio.root.dispatchEvent(new CustomEvent('h3c-takes-changing', {
    bubbles: true,
    detail: {action: 'delete', scope: 'take', boxId: 'b1', bridge: false, patchId: null, take: 'takes/seg_0001_old', created: null},
  }));
  assert.equal(letGoCalls, 0, 'deleting a non-active saved take must not call letGo()');
  assert.equal(studio.moving, false);
  assert.equal(studio.screen.firstElementChild, activeVideo, 'active video must remain mounted');

  studio.root.dispatchEvent(new CustomEvent('h3c-takes-changed', {
    bubbles: true,
    detail: {action: 'delete', scope: 'take', boxId: 'b1', bridge: false, patchId: null, take: 'takes/seg_0001_old', created: null},
  }));
  assert.equal(studio.screen.firstElementChild, activeVideo);

  // 2) Active take playing: clearing current take DOES call letGo() to release Windows file locks.
  studio.root.dispatchEvent(new CustomEvent('h3c-takes-changing', {
    bubbles: true,
    detail: {action: 'clear', scope: null, boxId: 'b1', bridge: false, patchId: null, take: null, created: null},
  }));
  assert.equal(letGoCalls, 1, 'clearing active clip take must call letGo()');
  assert.equal(studio.moving, true);
  studio.root.dispatchEvent(new CustomEvent('h3c-takes-changed', {
    bubbles: true,
    detail: {action: 'clear', scope: null, boxId: 'b1', bridge: false, patchId: null, take: null, created: null},
  }));
  assert.equal(studio.moving, false);

  // 3) Chosen saved take playing: deleting a DIFFERENT saved take keeps chosen intact; deleting SAME take tears down.
  studio.view = 'chosen';
  studio.chosen = {
    box: 'b1',
    bridge: false,
    take: 'takes/seg_0001_a',
    video: {filename: 'take_a.mp4', subfolder: 'takes/seg_0001_a', type: 'output'},
    label: 'Clip 1 · take 1',
  };
  studio.showVideo('/view?filename=take_a.mp4', {view: 'chosen', box: 'b1'});
  const chosenVideo = studio.screen.firstElementChild;
  letGoCalls = 0;

  studio.root.dispatchEvent(new CustomEvent('h3c-takes-changing', {
    bubbles: true,
    detail: {action: 'delete', scope: 'take', boxId: 'b1', bridge: false, patchId: null, take: 'takes/seg_0001_b', created: null},
  }));
  assert.equal(letGoCalls, 0, 'deleting a different saved take must not tear down chosen player');
  assert.equal(studio.screen.firstElementChild, chosenVideo);
  studio.root.dispatchEvent(new CustomEvent('h3c-takes-changed', {
    bubbles: true,
    detail: {action: 'delete', scope: 'take', boxId: 'b1', bridge: false, patchId: null, take: 'takes/seg_0001_b', created: null},
  }));
  assert.equal(studio.view, 'chosen');
  assert.ok(studio.chosen, 'chosen descriptor must stay intact when another take is deleted');

  studio.root.dispatchEvent(new CustomEvent('h3c-takes-changing', {
    bubbles: true,
    detail: {action: 'delete', scope: 'take', boxId: 'b1', bridge: false, patchId: null, take: 'takes/seg_0001_a', created: null},
  }));
  assert.equal(letGoCalls, 1, 'deleting the currently played chosen take must call letGo()');
  studio.root.dispatchEvent(new CustomEvent('h3c-takes-changed', {
    bubbles: true,
    detail: {action: 'delete', scope: 'take', boxId: 'b1', bridge: false, patchId: null, take: 'takes/seg_0001_a', created: null},
  }));
  assert.equal(studio.chosen, null, 'chosen descriptor must clear when that take is deleted');
  assert.equal(studio.view, 'take');

  // 4) Missing detail falls back to calling letGo().
  letGoCalls = 0;
  studio.root.dispatchEvent(new CustomEvent('h3c-takes-changing', {bubbles: true}));
  assert.equal(letGoCalls, 1, 'missing event detail must fall back to calling letGo()');
});

test('Delete unused takes in this sequence button runs dry-run confirmation with protected count and refreshes after apply', async () => {
  const calls = [];
  const listPayload = {
    ok: true,
    box: {
      in_use: {created: '2026-12-05T10:00:00', seed: 42},
      takes: [{folder: 'takes/seg_0001_old', created: '2026-12-05T09:00:00', seed: 11, usable: true}],
    },
    bridge: null,
  };
  const {panel} = makePanel({
    takesHandler: async (action, body) => {
      calls.push({action, body});
      if (action === 'list') return listPayload;
      if (action === 'delete' && body.scope === 'unused' && body.apply === false) {
        return {ok: true, count: 3, bytes: 12 * 1024 * 1024, protected_by_checkpoints: 1};
      }
      if (action === 'delete' && body.scope === 'unused' && body.apply === true) {
        return {ok: true, count: 3, bytes: 12 * 1024 * 1024, protected_by_checkpoints: 1};
      }
      return {ok: true};
    },
  });

  await panel.ask('b1');
  const unusedBtn = panel.boxSection.unusedButton;
  assert.ok(unusedBtn, 'clip takes section must expose unusedButton');
  assert.equal(unusedBtn.textContent, 'Delete unused takes in this sequence');
  assert.equal(unusedBtn.disabled, false);

  // Step 1: click triggers dry-run preview and opens confirmation bar.
  unusedBtn.click();
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(calls.at(-1), {action: 'delete', body: {scope: 'unused', apply: false}});
  assert.equal(panel.boxSection.confirmEl.hidden, false);
  assert.match(panel.boxSection.askEl.textContent, /Delete 3 takes \(12\.0 MB\)\?/);
  assert.match(panel.boxSection.askEl.textContent, /1 take protected by checkpoints will be kept/);

  // Step 2: confirm triggers apply: true, updates status note, and refreshes take list.
  panel.boxSection.yesButton.click();
  await new Promise((r) => setTimeout(r, 0));
  const deleteApply = calls.find((c) => c.action === 'delete' && c.body.apply === true);
  assert.deepEqual(deleteApply, {action: 'delete', body: {scope: 'unused', apply: true}});
  assert.match(panel.boxSection.noteEl.textContent, /Deleted 3 takes \(12\.0 MB\)/);
  assert.match(panel.boxSection.noteEl.textContent, /1 take protected by checkpoints kept/);
  assert.equal(calls.at(-1).action, 'list', 'panel must refresh list after deleting unused takes');
});

test('TakesPanel surfaces backend protected_note and keeps sequence-wide unused pruning reachable on empty clips', async () => {
  const noteText = 'Kept 2 takes referenced by split clips, active comps, or checkpoints.';
  const {panel} = makePanel({
    takesHandler: async (action, body) => {
      if (action === 'list') {
        return {ok: true, busy: false, box: {in_use: null, takes: []}, bridge: null};
      }
      if (action === 'delete' && body.scope === 'unused' && body.apply === false) {
        return {ok: true, count: 2, bytes: 4096, protected_by_checkpoints: 2, protected_note: noteText};
      }
      if (action === 'delete' && body.scope === 'unused' && body.apply === true) {
        return {ok: true, count: 2, bytes: 4096, protected_by_checkpoints: 2, protected_note: noteText};
      }
      return {ok: true};
    },
  });

  await panel.ask('b1');
  assert.equal(panel.boxSection.root.hidden, false, 'clip takes section must stay visible for sequence-wide pruning');
  assert.equal(panel.boxSection.otherButton.hidden, true, 'Delete other takes should hide when clip has no takes');
  assert.equal(panel.boxSection.unusedButton.hidden, false);

  panel.boxSection.unusedButton.click();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(panel.boxSection.confirmEl.hidden, false);
  assert.ok(panel.boxSection.askEl.textContent.includes(noteText), `expected protected_note in askEl: ${panel.boxSection.askEl.textContent}`);

  panel.boxSection.yesButton.click();
  await new Promise((r) => setTimeout(r, 0));
  assert.ok(panel.boxSection.noteEl.textContent.includes(noteText), `expected protected_note in noteEl: ${panel.boxSection.noteEl.textContent}`);
});
