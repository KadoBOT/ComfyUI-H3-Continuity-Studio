import test from 'node:test';
import assert from 'node:assert/strict';
import {findAll, installDom} from './fake_dom.mjs';
import {Studio} from '../../web/h3c_studio.mjs';
import {TimelineEditor} from '../../web/h3c_timeline_editor.mjs';
import {TimelineHistory} from '../../web/h3c_history.mjs';
import {LibraryManager} from '../../web/h3c_library_manager.mjs';
import {TakesClient} from '../../web/h3c_takes.mjs';
import {parseJSON, stringifyJSON} from '../../web/h3c_project.mjs';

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
  proto.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', {get: () => ({valid: true})});
  proto.focus = function focus() { document.activeElement = this; };
  proto.blur = function blur() { if (document.activeElement === this) document.activeElement = null; };
  proto.close = function close() {
    if (!this.open) return;
    this.open = false;
    this.dispatchEvent({type: 'close', target: this, currentTarget: this});
  };
  proto.showModal = function showModal() { this.open = true; };
  proto.insertBefore ??= function insertBefore(node, ref) {
    if (node.parentNode) {
      const prevIdx = node.parentNode.children.indexOf(node);
      if (prevIdx >= 0) node.parentNode.children.splice(prevIdx, 1);
    }
    node.parentNode = this;
    const idx = ref ? this.children.indexOf(ref) : -1;
    if (idx >= 0) this.children.splice(idx, 0, node);
    else this.children.push(node);
    return node;
  };
  proto.matches ??= function matches(selector) {
    const tag = this.tagName?.toLowerCase() ?? '';
    return selector.split(',').some((raw) => {
      const s = raw.trim();
      if (!s) return false;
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
  proto.querySelectorAll ??= function querySelectorAll(selector) {
    const parts = selector.split(',').map((p) => p.trim()).filter(Boolean);
    return findAll(this, (node) => node !== this && parts.some((p) => node.matches?.(p)));
  };
  proto.querySelector ??= function querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; };
  proto.scrollIntoView ??= () => {};
  proto.setSelectionRange ??= () => {};
  proto.setRangeText ??= function setRangeText(text) { this.value = (this.value ?? '') + text; };
  proto.click = function click() {
    if (!this.disabled) {
      this.dispatchEvent({
        type: 'click',
        bubbles: true,
        button: 0,
        target: this,
        currentTarget: this,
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
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => patchStyle(origCreate(tag));
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  document.execCommand ??= () => false;
  globalThis.window = globalThis;
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.innerWidth = 1200;
  globalThis.innerHeight = 800;
  globalThis.matchMedia = () => ({matches: false, addEventListener() {}, removeEventListener() {}});
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.localStorage = {getItem: () => null, setItem() {}};
  globalThis.getComputedStyle ??= () => ({overflow: 'visible', getPropertyValue: () => ''});
  globalThis.CustomEvent ??= class CustomEvent {
    constructor(type, init = {}) { this.type = type; this.detail = init.detail; }
  };
}

function makeHost(projectId = 'proj_diag_42') {
  let stored = JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{id: 'c1', frames: 48, exact: true, prompt: 'Opening shot.', seed: 1}],
  });
  const host = {
    node: {id: 1, widgets: []},
    projectId,
    projectStore: {projectId, loadProject: async () => ({checkpoints: []})},
    title: () => 'Diagnostics Test Project',
    sequence: () => 'diag_seq',
    read: () => stored,
    raw: () => stored,
    write: (value) => { stored = value; return true; },
    onChanged: () => {},
    connected: () => ({images: [], audios: []}),
    context: () => 24,
    status: () => null,
    syncState: () => ({state: 'saved'}),
    watch: () => null,
    viewUrl: () => '',
    undo: () => {},
    redo: () => {},
    canUndo: () => false,
    canRedo: () => false,
    takes: new TakesClient(),
    history: new TimelineHistory({
      read: () => stored,
      write: (value) => { stored = value; },
      identity: () => 'diag:1',
    }),
    library: new LibraryManager({}),
    story: null,
    parseJSON,
    stringifyJSON,
  };
  host.editor = new TimelineEditor(host);
  return host;
}

test('Download diagnostics button appears in Project settings Advanced & maintenance disclosure and fetches bundle with active project_id', async () => {
  setupStudioDom();
  const studio = new Studio();
  studio.host = makeHost('proj_diag_42');
  await studio.refreshProjectActions();

  assert.equal(studio.shortcutsDiagnosticsBtn, null, 'Help dialog header omits Download diagnostics button');
  const shortcutsHead = studio.shortcutsDialog.querySelector('.h3cx-shortcuts-head');
  assert.equal(
    shortcutsHead?.querySelector('.h3cx-diagnostics-btn') ?? null,
    null,
    'Download diagnostics button is not rendered inside the Help dialog header',
  );

  const projectDiagBtn = studio.projectDiagnosticsBtn;
  assert.ok(projectDiagBtn, 'Project settings exposes a Download diagnostics button');
  assert.equal(projectDiagBtn.textContent, 'Download diagnostics');
  const advancedDetails = findAll(
    studio.projectFiles,
    (n) => n.tagName === 'DETAILS' && n.dataset?.projectZone === 'advanced',
  )[0];
  assert.ok(advancedDetails, 'Project settings renders an Advanced & maintenance disclosure');
  assert.equal(Boolean(advancedDetails.open), false, 'Advanced & maintenance starts collapsed by default');
  assert.ok(
    findAll(advancedDetails, (n) => n === projectDiagBtn).length === 1,
    'Download diagnostics button is rendered inside Advanced & maintenance',
  );

  const calls = [];
  const downloads = [];
  const revokeDelays = [];
  const prevFetch = globalThis.fetch;
  const prevCreateObjectURL = URL.createObjectURL;
  const prevRevokeObjectURL = URL.revokeObjectURL;
  const prevSetTimeout = globalThis.setTimeout;

  studio._downloadFileUrl = (url, filename) => { downloads.push({url, filename}); };
  globalThis.fetch = async (url, init) => {
    calls.push({url, init});
    return {
      ok: true,
      status: 200,
      headers: new Map([['content-disposition', 'attachment; filename="h3c-diagnostics-20261229T163000Z.json"']]),
      blob: async () => new Blob([JSON.stringify({schema: 'h3c-diagnostics-bundle-1'})], {type: 'application/json'}),
    };
  };
  URL.createObjectURL = () => 'blob:h3c-diag-test';
  URL.revokeObjectURL = () => {};
  globalThis.setTimeout = (fn, ms, ...args) => {
    if (ms === 1000) revokeDelays.push(ms);
    return prevSetTimeout(fn, ms, ...args);
  };

  try {
    const result = await studio.downloadDiagnostics({buttonEl: projectDiagBtn});
    assert.equal(result.ok, true);
    assert.equal(calls.length, 1);
    assert.equal(calls[0].url, '/h3c/diagnostics/bundle?project_id=proj_diag_42');
    assert.equal(calls[0].init.cache, 'no-store');
    assert.equal(downloads.length, 1);
    assert.equal(downloads[0].url, 'blob:h3c-diag-test');
    assert.equal(downloads[0].filename, 'h3c-diagnostics-20261229T163000Z.json');
    assert.deepEqual(revokeDelays, [1000]);
    assert.match(studio.statusToastText.textContent, /Diagnostics bundle downloaded/i);
    assert.equal(studio.statusToast.hidden, false);
    assert.match(studio.projectActionNote.textContent, /Diagnostics bundle downloaded/i);
  } finally {
    globalThis.setTimeout = prevSetTimeout;
    globalThis.fetch = prevFetch;
    URL.createObjectURL = prevCreateObjectURL;
    URL.revokeObjectURL = prevRevokeObjectURL;
  }
});

test('Error recovery toast exposes Download diagnostics button and omits project_id when none is active', async () => {
  setupStudioDom();
  const studio = new Studio();
  studio.host = makeHost(null);
  studio.showErrorNotice('Studio storage encountered a database error.');

  assert.equal(studio.errorToast.hidden, false);
  assert.ok(studio.errorToastDiagnosticsBtn, 'Error toast includes a Download diagnostics button');
  assert.equal(studio.errorToastDiagnosticsBtn.textContent, 'Download diagnostics');
  assert.ok(
    studio.errorToast.querySelector('.h3cx-error-toast-diagnostics'),
    'Download diagnostics button is mounted inside the error toast',
  );

  const calls = [];
  const downloads = [];
  const prevFetch = globalThis.fetch;
  const prevCreateObjectURL = URL.createObjectURL;

  studio._downloadFileUrl = (url, filename) => { downloads.push({url, filename}); };
  globalThis.fetch = async (url) => {
    calls.push(url);
    return {
      ok: true,
      status: 200,
      headers: new Map(),
      text: async () => JSON.stringify({schema: 'h3c-diagnostics-bundle-1'}),
    };
  };
  URL.createObjectURL = () => 'blob:h3c-diag-no-project';

  try {
    studio.errorToastDiagnosticsBtn.click();
    await new Promise((resolve) => setTimeout(resolve, 10));
    assert.deepEqual(calls, ['/h3c/diagnostics/bundle']);
    assert.equal(downloads.length, 1);
    assert.equal(downloads[0].filename, 'h3c-diagnostics.json');
  } finally {
    globalThis.fetch = prevFetch;
    URL.createObjectURL = prevCreateObjectURL;
  }
});

test('Download diagnostics surfaces a concise error notice when the request fails', async () => {
  setupStudioDom();
  const studio = new Studio();
  studio.host = makeHost('proj_err');
  await studio.refreshProjectActions();

  const prevFetch = globalThis.fetch;
  globalThis.fetch = async () => ({
    ok: false,
    status: 503,
    json: async () => ({error: 'Diagnostics collector temporarily unavailable'}),
  });

  try {
    const result = await studio.downloadDiagnostics({buttonEl: studio.projectDiagnosticsBtn});
    assert.equal(result.ok, false);
    assert.equal(studio.errorToast.hidden, false);
    assert.match(studio.errorToastText.textContent, /Could not download diagnostics/i);
    assert.match(studio.errorToastText.textContent, /Diagnostics collector temporarily unavailable/i);
    assert.match(studio.projectActionNote.textContent, /Could not download diagnostics/i);
    assert.match(studio.projectActionNote.textContent, /Diagnostics collector temporarily unavailable/i);
  } finally {
    globalThis.fetch = prevFetch;
  }
});
