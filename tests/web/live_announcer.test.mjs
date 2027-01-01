import test from 'node:test';
import assert from 'node:assert/strict';
import {findAll, installDom} from './fake_dom.mjs';

installDom();
const proto = Object.getPrototypeOf(document.createElement('div'));
proto.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 300, width: 900, height: 300});
if (!('validity' in proto)) Object.defineProperty(proto, 'validity', {get: () => ({valid: true})});
proto.querySelectorAll ??= function querySelectorAll(selector) {
  if (selector === '[data-focus]') return findAll(this, (n) => n.dataset?.focus != null);
  return [];
};
proto.querySelector ??= function querySelector(selector) {
  if (selector === '[data-dataset-action="submit"]') {
    return findAll(this, (n) => n.dataset?.datasetAction === 'submit')[0] ?? null;
  }
  return null;
};
proto.setCustomValidity ??= () => {};
proto.focus = function focus() { document.activeElement = this; };
proto.blur = function blur() { if (document.activeElement === this) document.activeElement = null; };
proto.closest ??= function closest(selector) {
  const classes = selector.split(',').map((part) => part.trim()).filter((part) => part.startsWith('.')).map((part) => part.slice(1));
  for (let node = this; node; node = node.parentNode) {
    if (classes.some((cls) => node.classList?.contains?.(cls))) return node;
  }
  return null;
};

globalThis.window ??= {
  addEventListener() {},
  removeEventListener() {},
  devicePixelRatio: 1,
};
const origCreateElement = globalThis.document.createElement;
globalThis.document.createElement = (tag) => {
  const node = origCreateElement(tag);
  node.style.setProperty ??= (k, v) => { node.style[k] = v; };
  node.style.removeProperty ??= (k) => { delete node.style[k]; };
  return node;
};
globalThis.document.body ??= document.createElement('body');
globalThis.document.documentElement ??= document.createElement('html');
globalThis.document.addEventListener ??= () => {};
globalThis.document.removeEventListener ??= () => {};
globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
globalThis.innerWidth ??= 1440;
globalThis.innerHeight ??= 900;

const {createLiveAnnouncer} = await import('../../web/h3c_a11y.mjs');
const {Studio} = await import('../../web/h3c_studio.mjs');
const {openBatchRenderDialog} = await import('../../web/h3c_batch_render.mjs');
const {StillBatchControl} = await import('../../web/h3c_still_batch.mjs');
const {DatasetExportDialog} = await import('../../web/h3c_dataset_export_dialog.mjs');
const {StageTransport} = await import('../../web/h3c_transport.mjs');

test('createLiveAnnouncer mounts persistent polite and assertive .h3c-sr-only nodes, re-announces repeated errors, deduplicates polling, and cleans up on destroy', () => {
  const host = document.createElement('div');
  const queue = [];
  const cancelled = new Set();
  let nextHandle = 1;
  const announcer = createLiveAnnouncer({
    container: host,
    schedule: (fn) => {
      const id = nextHandle++;
      queue.push({id, fn});
      return id;
    },
    cancelSchedule: (id) => cancelled.add(id),
  });
  const flushFrames = () => {
    const items = queue.splice(0, queue.length);
    for (const item of items) {
      if (!cancelled.has(item.id)) item.fn();
    }
  };

  assert.equal(announcer.politeEl.parentNode, host);
  assert.equal(announcer.assertiveEl.parentNode, host);
  assert.equal(announcer.politeEl.classList.contains('h3c-sr-only'), true);
  assert.equal(announcer.assertiveEl.classList.contains('h3c-sr-only'), true);
  assert.equal(announcer.politeEl.getAttribute('role'), 'status');
  assert.equal(announcer.politeEl.getAttribute('aria-live'), 'polite');
  assert.equal(announcer.politeEl.getAttribute('aria-atomic'), 'true');
  assert.equal(announcer.assertiveEl.getAttribute('role'), 'alert');
  assert.equal(announcer.assertiveEl.getAttribute('aria-live'), 'assertive');
  assert.equal(announcer.assertiveEl.getAttribute('aria-atomic'), 'true');
  assert.ok(document.getElementById('h3c-dom-sr-only-style'), '.h3c-sr-only stylesheet injected');

  // Polite deduplication for polling updates
  announcer.announce('Rendering step 1/3', {politeness: 'polite', dedupe: true});
  assert.equal(announcer.politeEl.textContent, 'Rendering step 1/3');
  announcer.announce('Rendering step 1/3', {politeness: 'polite', dedupe: true});
  assert.equal(queue.length, 0, 'deduplicated identical polling update does not clear or reschedule');
  assert.equal(announcer.politeEl.textContent, 'Rendering step 1/3');

  // Repeated identical error clears and re-writes on next animation frame
  announcer.announce('Export failed: disk full', {politeness: 'assertive'});
  assert.equal(announcer.assertiveEl.textContent, 'Export failed: disk full');
  announcer.announce('Export failed: disk full', {politeness: 'assertive'});
  assert.equal(announcer.assertiveEl.textContent, '', 'cleared before next animation frame to force AT re-announcement');
  assert.equal(queue.length, 1);
  flushFrames();
  assert.equal(announcer.assertiveEl.textContent, 'Export failed: disk full');

  // Rapid consecutive call cancels stale frame and preserves latest message
  announcer.announce('Export failed: disk full', {politeness: 'assertive'});
  assert.equal(queue.length, 1);
  announcer.announce('Export failed: permission denied', {politeness: 'assertive'});
  flushFrames();
  assert.equal(announcer.assertiveEl.textContent, 'Export failed: permission denied');

  // clear() empties both regions
  announcer.clear();
  assert.equal(announcer.politeEl.textContent, '');
  assert.equal(announcer.assertiveEl.textContent, '');

  // destroy() removes both nodes and turns subsequent calls into no-ops
  announcer.destroy();
  assert.equal(announcer.politeEl.parentNode, null);
  assert.equal(announcer.assertiveEl.parentNode, null);
  announcer.announce('Should not appear', {politeness: 'assertive'});
  assert.equal(announcer.assertiveEl.textContent, '');
});

test('Studio adds role=region to .h3cx-toasts and routes showActivity, _syncExportToast, and story updates through Studio announcer', async () => {
  const studio = new Studio();
  assert.equal(studio.toasts.getAttribute('role'), 'region');
  assert.equal(studio.toasts.getAttribute('aria-label'), 'Studio notifications');
  assert.equal(studio.exportStatus.getAttribute('role'), null, 'exportStatus omits redundant role=status');
  assert.equal(studio.exportStatus.getAttribute('aria-live'), null, 'exportStatus omits redundant aria-live');
  assert.equal(studio.announcer.politeEl.parentNode, studio.root);
  assert.equal(studio.announcer.assertiveEl.parentNode, studio.root);

  // showActivity routes polite vs assertive
  studio.showActivity({text: 'Project saved.', error: false, autoHideMs: 0});
  assert.equal(studio.announcer.politeEl.textContent, 'Project saved.');
  assert.equal(studio.announcer.assertiveEl.textContent, '');

  studio.showActivity({text: 'Save failed: offline', error: true, autoHideMs: 0});
  assert.equal(studio.announcer.assertiveEl.textContent, 'Save failed: offline');

  // _syncExportToast routes building politely and exportError assertively
  studio._syncExportToast({building: true, message: 'Assembling video…'});
  assert.equal(studio.announcer.politeEl.textContent, 'Assembling video…');

  studio._syncExportToast({building: false, exportError: 'ffmpeg exited 1', message: 'Export failed: ffmpeg exited 1'});
  assert.equal(studio.announcer.assertiveEl.textContent, 'Export failed: ffmpeg exited 1');

  // Story generation status updates omit redundant aria-live on storyStatusEl and route errors assertively
  const storyHost = {
    editor: {
      state: {boxes: [{id: 'b1', frames: 48, prompt: ''}], story: {}},
      readOnly: [],
      box: () => ({id: 'b1', frames: 48, prompt: ''}),
    },
    storyClient: {
      getTemplates: async () => ({folder: '/templates', templates: [], examples: []}),
      loadSettings: async () => ({active_backend: 'comfy_node', settings: {preferred_backend: 'auto'}}),
    },
    runStoryWrite: async ({onProgress}) => {
      onProgress?.({progress: 'Writing clip 1 of 1…', current: 1, total: 1});
      throw new Error('LLM backend unreachable');
    },
    runStoryOutline: async () => ({}),
  };
  studio.showStory(storyHost);
  assert.equal(studio.storyStatusEl.getAttribute('aria-live'), null, 'storyStatusEl omits redundant aria-live');

  const writeFullBtn = findAll(studio.storyEl, (n) => n.tagName === 'BUTTON' && n.textContent === 'Write full story')[0];
  assert.ok(writeFullBtn, 'found Write full story button');
  writeFullBtn.dispatchEvent({type: 'click', target: writeFullBtn, bubbles: true, preventDefault() {}});
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.equal(studio.announcer.politeEl.textContent, 'Writing clip 1 of 1…');
  assert.equal(studio.announcer.assertiveEl.textContent, 'LLM backend unreachable');
});

test('BatchRenderDialog mounts announcer inside <dialog>, announces selection workload/notice politely, and destroys on close', async () => {
  const mount = document.createElement('div');
  const plan = {
    fps: 24,
    order: ['b1', 'b2'],
    outdated_items: [
      {key: 'box:b1', kind: 'box', id: 'b1', number: 1, label: 'Clip 1', reason: 'Prompt changed', deferred: false},
      {key: 'box:b2', kind: 'box', id: 'b2', number: 2, label: 'Clip 2', reason: 'Prompt changed', deferred: false},
    ],
    box_meta: {
      b1: {id: 'b1', number: 1, status: 'outdated', frames: 48, reason: 'Prompt changed'},
      b2: {id: 'b2', number: 2, status: 'outdated', frames: 48, reason: 'Prompt changed'},
    },
    bridges_meta: [],
    unrendered_count: 0,
  };

  const promise = openBatchRenderDialog({plan, mount});
  const dialog = findAll(mount, (n) => n.tagName === 'DIALOG')[0];
  assert.ok(dialog, 'BatchRenderDialog mounted');

  const polite = findAll(dialog, (n) => n.dataset?.h3cLive === 'polite')[0];
  const assertive = findAll(dialog, (n) => n.dataset?.h3cLive === 'assertive')[0];
  assert.ok(polite && dialog.contains(polite), 'polite live region lives inside <dialog>');
  assert.ok(assertive && dialog.contains(assertive), 'assertive live region lives inside <dialog>');
  assert.equal(polite.getAttribute('role'), 'status');
  assert.equal(assertive.getAttribute('role'), 'alert');

  // Toggle Select none to trigger workload announcement
  const selectNoneBtn = findAll(dialog, (n) => n.tagName === 'BUTTON' && n.textContent === 'Select none')[0];
  assert.ok(selectNoneBtn, 'Select none button present');
  selectNoneBtn.dispatchEvent({type: 'click', bubbles: true, preventDefault() {}});
  assert.match(polite.textContent, /0 steps selected/);

  // Toggle Select all to announce updated step count
  const selectAllBtn = findAll(dialog, (n) => n.tagName === 'BUTTON' && n.textContent === 'Select all')[0];
  selectAllBtn.dispatchEvent({type: 'click', bubbles: true, preventDefault() {}});
  assert.match(polite.textContent, /2 steps/);

  // Close dialog and verify announcer cleanup
  const cancelBtn = findAll(dialog, (n) => n.tagName === 'BUTTON' && n.textContent === 'Cancel')[0];
  cancelBtn.dispatchEvent({type: 'click', bubbles: true, preventDefault() {}});
  const result = await promise;
  assert.equal(result.action, 'cancel');
  assert.equal(polite.parentNode, null, 'polite node removed on close');
  assert.equal(assertive.parentNode, null, 'assertive node removed on close');
});

test('StillBatchControl mounts announcer inside <dialog>, deduplicates polite progress, and routes errors assertively', () => {
  let activeBatch = null;
  const host = {
    referenceContext: () => 'ctx-1',
    startStillBatch: async () => ({state: 'complete', completed: 1, total: 1}),
    stillBatch: () => activeBatch,
    stillBatchOutcome: () => null,
    watch: () => null,
    connected: () => ({images: []}),
    context: () => 39,
  };
  const editor = {
    host,
    state: {boxes: [{id: 'b1', frames: 48, cut: true, prompt: 'summary:\nA room.'}]},
    readOnly: [],
    selected: 0,
    status: null,
  };

  const control = new StillBatchControl(editor);
  assert.equal(control.dialog.contains(control.dialogAnnouncer.politeEl), true);
  assert.equal(control.dialog.contains(control.dialogAnnouncer.assertiveEl), true);
  assert.equal(control.progressAlertEl.getAttribute('role'), null, 'progressAlertEl omits duplicate role=alert');
  assert.equal(control.dialogStatusEl.getAttribute('role'), null, 'dialogStatusEl omits duplicate role=status');

  control.open();

  // Running progress milestone -> polite channel
  activeBatch = {
    state: 'running',
    total: 2,
    completed: 0,
    skipped: 0,
    index: 0,
    current: {key: 'b1:first', label: 'Clip 1 First'},
    items: [{key: 'b1:first', label: 'Clip 1 First'}, {key: 'b1:last', label: 'Clip 1 Last'}],
    warnings: [],
  };
  control.renderDialog();
  assert.match(control.dialogAnnouncer.politeEl.textContent, /Clip 1 First/);
  assert.equal(control.dialogAnnouncer.assertiveEl.textContent, '');

  // Paused failure -> assertive channel
  activeBatch = {
    ...activeBatch,
    state: 'paused',
    failedItem: {key: 'b1:first', label: 'Clip 1 First'},
    error: 'CUDA out of memory',
  };
  control.renderDialog();
  assert.match(control.dialogAnnouncer.assertiveEl.textContent, /Clip 1 First failed: CUDA out of memory/);

  // Dialog status error when idle -> assertive channel
  activeBatch = null;
  control.message = 'Select at least one eligible still to generate.';
  control.error = true;
  control.renderDialog();
  assert.equal(control.dialogAnnouncer.assertiveEl.textContent, 'Select at least one eligible still to generate.');

  control.destroy();
  assert.equal(control.dialogAnnouncer.politeEl.parentNode, null);
  assert.equal(control.dialogAnnouncer.assertiveEl.parentNode, null);
});

test('DatasetExportDialog mounts announcer inside <dialog>, strips static resultBox live attrs, and routes success politely and failure assertively', async () => {
  const dlg = new DatasetExportDialog();
  let mode = 'ok';
  const dialog = dlg.open({
    mode: 'project',
    label: 'Test project',
    onExport: async () => {
      if (mode === 'fail') throw new Error('Output directory already exists');
      return {sample_count: 4, skipped_count: 1, output_dir: 'h3_datasets/test'};
    },
  });

  assert.equal(dialog.contains(dlg.announcer.politeEl), true);
  assert.equal(dialog.contains(dlg.announcer.assertiveEl), true);
  const resultBox = findAll(dialog, (n) => n.classList?.contains('h3cd-result'))[0];
  assert.ok(resultBox);
  assert.equal(resultBox.getAttribute('role'), null, 'resultBox omits static role=status');
  assert.equal(resultBox.getAttribute('aria-live'), null, 'resultBox omits static aria-live');

  const submitBtn = findAll(dialog, (n) => n.dataset?.datasetAction === 'submit')[0];
  assert.ok(submitBtn);

  // Success -> polite
  submitBtn.dispatchEvent({type: 'click', bubbles: true, preventDefault() {}});
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.equal(dlg.announcer.politeEl.textContent, 'Exported 4 samples (1 skipped).');
  assert.equal(dlg.announcer.assertiveEl.textContent, '');

  // Failure -> assertive
  mode = 'fail';
  submitBtn.dispatchEvent({type: 'click', bubbles: true, preventDefault() {}});
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.equal(dlg.announcer.assertiveEl.textContent, 'Output directory already exists');

  const politeEl = dlg.announcer.politeEl;
  const assertiveEl = dlg.announcer.assertiveEl;
  dlg.close();
  assert.equal(politeEl.parentNode, null);
  assert.equal(assertiveEl.parentNode, null);
});

test('StageTransport.timecodeEl renders as a non-live <button type="button"> without aria-label and updates silently at 24fps', () => {
  const transport = new StageTransport({fps: 24});
  assert.equal(transport.timecodeEl.tagName, 'BUTTON');
  assert.equal(transport.timecodeEl.type, 'button');
  assert.equal(transport.timecodeEl.getAttribute('aria-label'), null);
  assert.equal(transport.timecodeEl.getAttribute('role'), null);
  assert.equal(transport.timecodeEl.getAttribute('aria-live'), null);
  assert.equal(transport.timecodeEl.title, 'Jump to timecode or frame (Shift+T)');

  // Verify no live regions exist in transport.root (including the inline error hint)
  const liveNodes = findAll(transport.root, (n) => (
    n.tagName === 'OUTPUT'
    || n.getAttribute?.('aria-live') != null
    || n.getAttribute?.('role') === 'status'
    || n.getAttribute?.('role') === 'alert'
  ));
  assert.equal(liveNodes.length, 0, 'transport bar must not contain live regions updated during playback');

  transport.update({frame: 48, playing: true});
  assert.equal(transport.timecodeEl.textContent, '00:02.00 · f48');
  transport.update({frame: 49, playing: true});
  assert.equal(transport.timecodeEl.textContent, '00:02.01 · f49');

  // Verify shortcutMode syncs timecodeEl.title across single, modifier, and off modes
  transport.setShortcutMode('modifier');
  assert.equal(transport.timecodeEl.title, 'Jump to timecode or frame (Alt+Shift+T)');
  transport.setShortcutMode('off');
  assert.equal(transport.timecodeEl.title, 'Jump to timecode or frame');
  transport.setShortcutMode('single');
  assert.equal(transport.timecodeEl.title, 'Jump to timecode or frame (Shift+T)');

  const modTransport = new StageTransport({fps: 24, shortcutMode: 'modifier'});
  assert.equal(modTransport.timecodeEl.title, 'Jump to timecode or frame (Alt+Shift+T)');
  const offTransport = new StageTransport({fps: 24, shortcutMode: 'off'});
  assert.equal(offTransport.timecodeEl.title, 'Jump to timecode or frame');
});

test('Studio announces inline timecode validation errors assertively on invalid and repeated invalid Enter while keeping transport.root live-region-free', async () => {
  const studio = new Studio();
  const {transport} = studio;
  studio.announcer.clear();

  transport.openTimecodeInput();
  transport.timecodeInput.value = 'not-a-timecode';
  transport.timecodeInput.dispatchEvent({
    type: 'keydown',
    key: 'Enter',
    target: transport.timecodeInput,
    bubbles: true,
    preventDefault() {},
    stopPropagation() {},
  });

  assert.equal(transport.timecodeErrorEl.hidden, false);
  assert.equal(studio.announcer.assertiveEl.textContent, 'Use MM:SS.FF, f120, or +17');
  assert.equal(studio.announcer.politeEl.textContent, '');

  // Repeated invalid Enter clears and re-announces on next tick
  transport.timecodeInput.value = '00:01.24';
  transport.timecodeInput.dispatchEvent({
    type: 'keydown',
    key: 'Enter',
    target: transport.timecodeInput,
    bubbles: true,
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(studio.announcer.assertiveEl.textContent, '', 'cleared before next tick to force AT re-announcement');
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.equal(studio.announcer.assertiveEl.textContent, 'Use MM:SS.FF, f120, or +17');

  // transport.root still contains zero live regions even while error hint is visible
  const liveNodes = findAll(transport.root, (n) => (
    n.tagName === 'OUTPUT'
    || n.getAttribute?.('aria-live') != null
    || n.getAttribute?.('role') === 'status'
    || n.getAttribute?.('role') === 'alert'
  ));
  assert.equal(liveNodes.length, 0, 'transport.root remains free of live regions during error state');
});
