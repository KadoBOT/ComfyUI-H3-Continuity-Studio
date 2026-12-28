import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {fileURLToPath} from 'node:url';
import {findAll, installDom} from './fake_dom.mjs';
import {Studio} from '../../web/h3c_studio.mjs';
import {TimelineEditor} from '../../web/h3c_timeline_editor.mjs';
import {TimelineHistory} from '../../web/h3c_history.mjs';
import {parseJSON, stringifyJSON} from '../../web/h3c_project.mjs';
import {ProjectStoreClient, formatPersistenceError, isProjectNotFoundError} from '../../web/h3c_project_store.mjs';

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
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.blur ??= function blur() { if (document.activeElement === this) document.activeElement = null; };
  proto.close ??= function close() { this.open = false; };
  proto.showModal ??= function showModal() { this.open = true; };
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

function makeHost(title = 'The overpass', savedOverrides = {}) {
  let stored = JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{id: 'c1', frames: 48, exact: true, prompt: 'Opening shot.', seed: 1}],
  });
  const host = {
    read: () => stored,
    write: (text) => { stored = text; },
    context: () => 39,
    settings: () => ({width: 512, height: 512, context_frames: 39}),
    connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    watch: () => ({running: false}),
    runningBox: () => null,
    title: () => title,
    titleOf: (id) => id,
    sequenceName: () => title.toLowerCase().replace(/\s+/g, '_'),
    changed() {},
    story: () => null,
    node: {id: 1, widgets: [], inputs: [], properties: {}},
    hasVideo: () => true,
    isAutosaveEnabled: () => true,
    saved: {
      bar: document.createElement('div'),
      syncErrorBanner() {},
      syncConflictBanner() {},
      syncNoticeBanner() {},
      syncPolling() {},
      ...savedOverrides,
    },
  };
  host.editor = new TimelineEditor(host);
  document.body.append(host.editor.root);
  host.history = new TimelineHistory({
    read: () => ({timeline: parseJSON(stored), settings: {}}),
    identity: () => title,
    apply: (value) => { stored = stringifyJSON(value.timeline); host.editor.load(); },
    notify: () => {},
    group: () => null,
    flush: () => {},
  });
  host.undoStep = () => host.history.capture();
  return host;
}

test('Studio persistence error banner stays visible across all views, retries saveNow, and hides on success', async () => {
  setupStudioDom();
  let failSave = true;
  const saveCalls = [];
  const store = new ProjectStoreClient({
    fetchImpl: async (url, init) => {
      saveCalls.push({url, method: init.method, body: JSON.parse(init.body)});
      if (failSave) {
        return {
          ok: false,
          status: 500,
          text: async () => JSON.stringify({error: 'disk write failed'}),
        };
      }
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({id: 'proj-ui', revision: 2, updated: 200}),
      };
    },
  });
  store.bind('proj-ui', 1);

  const studio = new Studio();
  const host = makeHost('The overpass');
  studio.open(host);

  // Trigger a failing autosave and surface it in the Studio banner.
  await assert.rejects(() => store.saveNow({title: 'The overpass', sequence: 'overpass', timeline: {boxes: []}}), (err) => {
    const reason = formatPersistenceError(err);
    studio.showPersistenceErrorBanner({
      kind: 'save',
      message: `Autosave failed: ${reason}. Your unsaved changes are still in memory.`,
      retryLabel: 'Retry save',
      onRetry: async () => {
        await store.saveNow({title: 'The overpass', sequence: 'overpass', timeline: {boxes: []}});
        studio.hidePersistenceErrorBanner();
      },
    });
    return true;
  });

  // Banner is mounted directly below the header bar with role="alert".
  assert.equal(studio.persistenceErrorBanner.getAttribute('role'), 'alert');
  assert.equal(studio.persistenceErrorBanner.hidden, false);
  assert.equal(studio.persistenceErrorBanner.parentNode, studio.root);
  const barIdx = studio.root.children.indexOf(studio.bar);
  assert.ok(barIdx >= 0, 'Studio header bar must be mounted in root');
  assert.equal(studio.root.children[barIdx + 1], studio.persistenceErrorBanner);
  assert.match(studio.persistenceErrorText.textContent, /Server error 500 \(disk write failed\)/);
  assert.equal(studio.persistenceRetryBtn.textContent, 'Retry save');

  // Remains visible across Viewer, Story, Cast, and References views.
  for (const page of ['story', 'cast', 'assets']) {
    studio.openFocus(page);
    assert.equal(studio.persistenceErrorBanner.hidden, false, `banner must remain visible in ${page} view`);
  }
  studio.backToViewer();
  assert.equal(studio.persistenceErrorBanner.hidden, false);

  // Clicking Retry while server succeeds executes saveNow() and hides the banner.
  failSave = false;
  studio.persistenceRetryBtn.click();
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(saveCalls.length, 2);
  assert.equal(studio.persistenceErrorBanner.hidden, true);
  assert.equal(store.revision, 2);
});

test('Studio load failure banner distinguishes 404 from 500 and syncs across open and host switches', async () => {
  setupStudioDom();
  let loadStatus = 500;
  const store = new ProjectStoreClient({
    fetchImpl: async () => ({
      ok: false,
      status: loadStatus,
      text: async () => JSON.stringify({error: loadStatus === 404 ? 'not found' : 'database locked'}),
    }),
  });
  store.bind('proj-load');

  const studio = new Studio();
  let activeError = null;
  const hostA = makeHost('Project A', {
    syncErrorBanner() {
      if (activeError) {
        studio.showPersistenceErrorBanner({
          kind: activeError.kind,
          message: activeError.message,
          retryLabel: 'Retry load',
          onRetry: async () => {
            try {
              await store.loadProject('proj-load');
            } catch (err) {
              if (isProjectNotFoundError(err)) {
                activeError = null;
                studio.hidePersistenceErrorBanner();
              } else {
                activeError = {kind: 'load', message: `Failed to load project: ${formatPersistenceError(err)}.`};
              }
            }
          },
        });
      }
    },
  });
  const hostB = makeHost('Project B');

  // Simulate HTTP 500 load error before Studio opens.
  await assert.rejects(() => store.loadProject('proj-load'), (err) => {
    assert.equal(isProjectNotFoundError(err), false);
    activeError = {kind: 'load', message: `Failed to load project: ${formatPersistenceError(err)}.`};
    return true;
  });

  // Opening Studio on hostA automatically syncs the active load-error banner.
  studio.open(hostA);
  assert.equal(studio.persistenceErrorBanner.hidden, false);
  assert.equal(studio.persistenceErrorBanner.dataset.kind, 'load');
  assert.match(studio.persistenceErrorText.textContent, /Server error 500 \(database locked\)/);
  assert.equal(studio.persistenceRetryBtn.textContent, 'Retry load');

  // Switching Studio to clean hostB hides hostA's banner.
  studio.open(hostB);
  assert.equal(studio.persistenceErrorBanner.hidden, true);

  // Switching back to hostA re-syncs hostA's active banner.
  studio.open(hostA);
  assert.equal(studio.persistenceErrorBanner.hidden, false);

  // Retrying load when backend returns HTTP 404 clears the banner silently as a new project.
  loadStatus = 404;
  studio.persistenceRetryBtn.click();
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(studio.persistenceErrorBanner.hidden, true);
});

test('CSS keeps .h3cx-persistence-banner independent of <=1240px .h3cx-slot hide rule and preserves 409 conflict banner', () => {
  const studioSource = fs.readFileSync(fileURLToPath(new URL('../../web/h3c_studio.mjs', import.meta.url)), 'utf8');
  assert.match(studioSource, /\.h3cx-persistence-banner\s*\{/);
  assert.match(studioSource, /@media\(max-width:1240px\)\s*\{\s*\.h3cx-bar\s+\.h3cx-slot\s*\{\s*display:none;\s*\}\s*\}/);
  assert.doesNotMatch(studioSource, /\.h3cx-persistence-banner[^}]*display\s*:\s*none/);

  const timelineSource = fs.readFileSync(fileURLToPath(new URL('../../web/h3c_timeline.js', import.meta.url)), 'utf8');
  assert.match(timelineSource, /h3ct-persistence-retry/);
  assert.match(timelineSource, /bindPersistenceUnloadGuard/);
  assert.match(timelineSource, /isProjectNotFoundError/);
});
