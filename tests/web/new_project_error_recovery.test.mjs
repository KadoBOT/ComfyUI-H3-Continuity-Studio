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

function makeHost(overrides = {}) {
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
    title: () => 'Current project',
    titleOf: (id) => id,
    sequenceName: () => 'current_project',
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
    },
    ...overrides,
  };
  host.editor = new TimelineEditor(host);
  document.body.append(host.editor.root);
  host.history = new TimelineHistory({
    read: () => ({timeline: parseJSON(stored), settings: {}}),
    identity: () => host.title(),
    apply: (value) => { stored = stringifyJSON(value.timeline); host.editor.load(); },
    notify: () => {},
    group: () => null,
    flush: () => {},
  });
  host.undoStep = () => host.history.capture();
  return host;
}

test('openNewProject keeps dialog open, preserves form values, restores focus, and formats raw HTTP errors inline', async () => {
  setupStudioDom();
  let failFirst = true;
  const calls = [];
  const host = makeHost({
    newProject: async (payload) => {
      calls.push(payload);
      if (failFirst) {
        failFirst = false;
        const err = new Error('Server error 500');
        err.status = 500;
        throw err;
      }
    },
  });

  const studio = new Studio();
  studio.open(host);
  studio.openNewProject();

  const dialog = studio.newProjectDialog;
  assert.ok(dialog && dialog.open, 'New Project dialog should open');

  const inputs = findAll(dialog, (n) => n.tagName === 'INPUT');
  const titleInput = inputs.find((n) => n.getAttribute('aria-label') === 'Project title (optional)');
  const newFolderInput = inputs.find((n) => n.classList.contains('h3cx-new-folder-input'));
  const folderSelect = findAll(dialog, (n) => n.classList.contains('h3cx-new-project-folder'))[0];
  const starterSelect = findAll(dialog, (n) => n.classList.contains('h3cx-new-project-starter'))[0];
  const message = findAll(dialog, (n) => n.classList.contains('h3cx-note'))[0];
  const createBtn = findAll(dialog, (n) => n.tagName === 'BUTTON' && n.textContent === 'Create project')[0];

  assert.ok(titleInput && folderSelect && newFolderInput && starterSelect && message && createBtn);

  // Fill every form field including custom folder and starter template.
  titleInput.value = 'Midnight Chase';
  folderSelect.value = '__new__';
  folderSelect.dispatchEvent({type: 'change', target: folderSelect});
  newFolderInput.value = 'Season 2';
  const starterOptions = findAll(starterSelect, (n) => n.tagName === 'OPTION');
  const chosenTemplate = starterOptions.find((o) => o.value)?.value ?? '';
  starterSelect.value = chosenTemplate;

  // Submit and trigger server failure.
  createBtn.click();
  await new Promise((r) => setTimeout(r, 20));

  assert.equal(calls.length, 1);
  assert.equal(studio.root.hidden, false, 'Studio must remain open on New Project failure');
  assert.equal(studio.projectErrorDialog ?? null, null, 'Secondary projectErrorDialog must not open');
  assert.equal(studio.newProjectDialog, dialog, 'New Project dialog reference must be kept');
  assert.equal(dialog.open, true, 'New Project dialog must stay open on failure');
  assert.equal(titleInput.value, 'Midnight Chase', 'Title input must be preserved');
  assert.equal(folderSelect.value, '__new__', 'Folder selection must be preserved');
  assert.equal(newFolderInput.value, 'Season 2', 'New folder input must be preserved');
  assert.equal(starterSelect.value, chosenTemplate, 'Starter template selection must be preserved');
  assert.equal(createBtn.disabled, false, 'Create project button must be re-enabled');
  assert.equal(document.activeElement, createBtn, 'Focus must return to Create project button');
  assert.equal(message.getAttribute('aria-live'), null, 'role=alert element must not also carry conflicting aria-live=polite');
  assert.equal(message.getAttribute('role'), 'alert');
  assert.doesNotMatch(message.textContent, /Server error 500|HTTP 500|\b500\b/i);
  assert.match(message.textContent, /internal error|try again/i);

  // Typing into titleInput clears the stale inline alert and restores polite live region.
  titleInput.dispatchEvent({type: 'input', target: titleInput});
  assert.equal(message.textContent, '');
  assert.equal(message.getAttribute('role'), null);
  assert.equal(message.getAttribute('aria-live'), 'polite');

  // Retrying with preserved fields succeeds and closes the dialog cleanly.
  createBtn.click();
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(calls.length, 2);
  assert.deepEqual(calls[1], {
    title: 'Midnight Chase',
    folder: 'Season 2',
    createFolder: true,
    ...(chosenTemplate ? {starterTemplateId: chosenTemplate} : {}),
  });
  assert.equal(studio.newProjectDialog, null, 'Dialog closes after successful retry');
  assert.equal(studio.root.hidden, false, 'Studio remains open after successful creation');
});

test('showProjectError formats raw errors and offers a Close button that keeps Studio open', () => {
  setupStudioDom();
  const host = makeHost();
  const studio = new Studio();
  studio.open(host);

  studio.showProjectError(new Error('Queue lookup HTTP 503'));
  const dialog = studio.projectErrorDialog;
  assert.ok(dialog && dialog.open);

  const alertEl = findAll(dialog, (n) => n.getAttribute('role') === 'alert')[0];
  assert.ok(alertEl);
  assert.doesNotMatch(alertEl.textContent, /Queue lookup|HTTP|503/i);
  assert.match(alertEl.textContent, /temporarily unavailable|busy/i);

  const buttons = findAll(dialog, (n) => n.tagName === 'BUTTON');
  assert.ok(!buttons.some((b) => /Back to graph/i.test(b.textContent)), 'showProjectError must not offer Back to graph');
  const closeBtn = buttons.find((b) => b.textContent === 'Close');
  assert.ok(closeBtn, 'showProjectError must offer a Close button');
  closeBtn.click();

  assert.equal(studio.projectErrorDialog, null);
  assert.equal(studio.root.hidden, false, 'Closing showProjectError must keep Studio open');
});

test('Story AI settings use plain provider labels and format forgetKeyBtn failures', async () => {
  setupStudioDom();
  const host = makeHost({
    storyClient: {
      loadSettings: async () => ({
        settings: {
          preferred_backend: 'http',
          base_url: 'http://localhost:1234/v1',
          model: 'qwen',
        },
        active_backend: 'http',
        hosts: ['localhost:1234'],
        host: 'localhost:1234',
        has_key: true,
      }),
      saveApiKey: async () => {
        const err = new Error('HTTP 503');
        err.status = 503;
        throw err;
      },
    },
  });

  const studio = new Studio();
  studio.open(host);
  studio.showStory(host);
  await new Promise((r) => setTimeout(r, 20));

  const summaries = findAll(studio.storyPage, (n) => n.tagName === 'SUMMARY');
  const aiSummary = summaries.find((s) => /AI Provider/i.test(s.textContent));
  assert.ok(aiSummary, 'Story AI settings summary should say AI Provider & Settings');
  assert.equal(aiSummary.textContent, 'AI Provider & Settings');

  const controls = studio._storyAiControls;
  assert.ok(controls);
  assert.equal(controls.backendSelect.getAttribute('aria-label'), 'AI provider');
  const optionTexts = findAll(controls.backendSelect, (n) => n.tagName === 'OPTION').map((o) => o.textContent);
  assert.ok(optionTexts.some((t) => /External AI service/i.test(t)));
  assert.ok(optionTexts.every((t) => !/API endpoint/i.test(t)));

  // Trigger forgetKeyBtn failure and verify formatted output in backendNote.
  assert.equal(controls.forgetKeyBtn.hidden, false);
  controls.forgetKeyBtn.click();
  await new Promise((r) => setTimeout(r, 20));
  assert.doesNotMatch(controls.backendNote.textContent, /HTTP 503|\b503\b/i);
  assert.match(controls.backendNote.textContent, /temporarily unavailable|busy/i);
});

test('Shared UI error sinks (Studio.showActivity, LibraryManager.showStatus, TakesClient) normalize raw HTTP errors', async () => {
  setupStudioDom();
  const host = makeHost();
  const studio = new Studio();
  studio.open(host);

  studio.showActivity({text: 'Server error 502', error: true});
  assert.doesNotMatch(studio.writerMessage.textContent, /502|Server error/i);
  assert.match(studio.writerMessage.textContent, /invalid response|ComfyUI/i);

  const lib = new LibraryManager({request: async () => ({ok: true, projects: [], folders: []})});
  lib.showStatus('Continuous Export preflight returned non-JSON data (HTTP 502): <html>Bad Gateway</html>', true);
  assert.doesNotMatch(lib.statusMessage, /non-JSON|HTTP|502|<html/i);
  assert.match(lib.statusMessage, /invalid response|ComfyUI/i);

  const takes = new TakesClient(async () => {
    throw new Error('History lookup HTTP 500');
  });
  const res = await takes.send('use', {box: 'c1'});
  assert.equal(res.ok, false);
  assert.doesNotMatch(res.error, /History lookup|HTTP|500/i);
  assert.match(res.error, /internal error|try again/i);
});

test('LibraryManager.refresh normalizes raw errors in both statusBanner and inline loadError', async () => {
  setupStudioDom();
  const lib = new LibraryManager({
    request: async () => {
      const err = new Error('Server error 500');
      err.status = 500;
      throw err;
    },
  });
  await lib.refresh();
  assert.ok(lib.loadError);
  assert.doesNotMatch(lib.loadError, /Server error 500|HTTP 500|\b500\b/i);
  assert.match(lib.loadError, /internal error|try again/i);
  assert.doesNotMatch(lib.statusMessage, /Server error 500|HTTP 500|\b500\b/i);
  assert.match(lib.statusMessage, /internal error|try again/i);

  const inlineWrap = lib._renderInlineError('TypeError: Failed to fetch');
  const msgEl = findAll(inlineWrap, (n) => n.classList.contains('h3cl-empty-error-msg'))[0];
  assert.ok(msgEl);
  assert.doesNotMatch(msgEl.textContent, /TypeError|Failed to fetch/i);
  assert.match(msgEl.textContent, /Could not reach the ComfyUI server/i);
});

test('openNewProject locks Cancel/Escape/inputs while submitting and handles post-reset save failure without double-reset', async () => {
  setupStudioDom();
  let rejectSubmit;
  const host = makeHost({
    newProject: () => new Promise((_, reject) => { rejectSubmit = reject; }),
  });
  let syncErrorBannerCalls = 0;
  host.saved.syncErrorBanner = () => { syncErrorBannerCalls += 1; };

  const studio = new Studio();
  studio.open(host);
  syncErrorBannerCalls = 0;
  studio.openNewProject();

  const dialog = studio.newProjectDialog;
  const titleInput = findAll(dialog, (n) => n.tagName === 'INPUT' && n.getAttribute('aria-label') === 'Project title (optional)')[0];
  const cancelBtn = findAll(dialog, (n) => n.tagName === 'BUTTON' && n.textContent === 'Cancel')[0];
  const createBtn = findAll(dialog, (n) => n.tagName === 'BUTTON' && n.textContent === 'Create project')[0];

  titleInput.value = 'Draft One';
  createBtn.click();

  assert.equal(createBtn.disabled, true);
  assert.equal(cancelBtn.disabled, true);
  assert.equal(titleInput.disabled, true);

  // Native cancel event and Studio.key Escape must be blocked while submitting.
  let cancelPrevented = false;
  dialog.dispatchEvent({type: 'cancel', target: dialog, preventDefault() { cancelPrevented = true; }});
  assert.equal(cancelPrevented, true, 'Native dialog cancel must be prevented while submitting');

  studio.key({key: 'Escape', preventDefault() {}, stopPropagation() {}, target: dialog});
  assert.equal(dialog.open, true, 'Escape must not close dialog while submitting');

  // Simulate post-reset save failure: dialog closes to prevent double-reset, persistence banner & error notice surface.
  const postResetErr = new Error('The Timeline was reset, but is not saved yet: The ComfyUI server encountered an internal error.');
  postResetErr.postResetSaveFailure = true;
  rejectSubmit(postResetErr);
  await new Promise((r) => setTimeout(r, 20));

  assert.equal(dialog.open, false, 'Dialog must close on post-reset save failure to prevent duplicate project creation');
  assert.equal(syncErrorBannerCalls, 1, 'Persistence error banner must be synced');
  assert.equal(studio.errorToast.hidden, false, 'Formatted error notice must be shown');
  assert.match(studio.errorToastText.textContent, /The Timeline was reset, but is not saved yet/i);
});

test('showProjectError blocks Escape from closing Studio, replaces duplicate dialogs, and restores focus', () => {
  setupStudioDom();
  const host = makeHost();
  const studio = new Studio();
  studio.open(host);

  const openerBtn = document.createElement('button');
  studio.root.append(openerBtn);
  openerBtn.focus();

  studio.showProjectError(new Error('HTTP 500'));
  const firstDialog = studio.projectErrorDialog;
  assert.ok(firstDialog && firstDialog.open);

  // Calling showProjectError a second time closes/removes the first dialog without leaking duplicates.
  studio.showProjectError(new Error('HTTP 503'));
  const secondDialog = studio.projectErrorDialog;
  assert.ok(secondDialog && secondDialog.open);
  assert.notEqual(secondDialog, firstDialog);
  assert.equal(firstDialog.open, false);
  assert.equal(firstDialog.isConnected, false);

  // Pressing Escape via Studio.key closes only projectErrorDialog, keeping Studio open and restoring focus.
  studio.key({key: 'Escape', preventDefault() {}, stopPropagation() {}, target: document.body});
  assert.equal(studio.projectErrorDialog, null);
  assert.equal(studio.root.hidden, false, 'Escape on projectErrorDialog must not close Studio');
  assert.equal(document.activeElement, openerBtn, 'Focus must restore to the element focused before showProjectError');
});

test('Adjacent Studio sinks normalize Error objects and raw HTTP strings', async () => {
  setupStudioDom();
  const host = makeHost({
    projectStore: {
      projectId: 'p1',
      loadProject: async () => {
        const err = new Error('Server error 500');
        err.status = 500;
        throw err;
      },
    },
  });
  const studio = new Studio();
  studio.open(host);

  // showErrorNotice with Error object (no "Error: HTTP 500" leak).
  studio.showErrorNotice(new Error('HTTP 500'));
  assert.doesNotMatch(studio.errorToastText.textContent, /Error:|HTTP 500|\b500\b/i);
  assert.match(studio.errorToastText.textContent, /internal error|try again/i);

  // showStatusToast with error: true and Error object.
  studio.showStatusToast(new Error('Server error 503'), {error: true});
  assert.doesNotMatch(studio.statusToastText.textContent, /Server error 503|HTTP 503|\b503\b/i);
  assert.match(studio.statusToastText.textContent, /temporarily unavailable|busy/i);

  // refreshCheckpoints failure normalizes raw server error.
  await studio.refreshCheckpoints();
  const cpAlert = findAll(studio.checkpointList, (n) => n.getAttribute('role') === 'alert')[0];
  assert.ok(cpAlert);
  assert.doesNotMatch(cpAlert.textContent, /Server error 500|\b500\b/i);
  assert.match(cpAlert.textContent, /Could not load checkpoints:.*internal error/i);
});
