import test from 'node:test';
import assert from 'node:assert/strict';
import {buttonNamed, findAll, installDom} from './fake_dom.mjs';

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return {promise, resolve, reject};
}

const flush = () => new Promise((r) => setTimeout(r, 0));

function setupDom() {
  installDom();
  const body = document.createElement('body');
  const docEl = document.createElement('html');
  document.body = body;
  document.documentElement = docEl;
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.window ??= globalThis;
  globalThis.innerWidth ??= 1440;
  globalThis.innerHeight ??= 900;
  globalThis.window.addEventListener ??= () => {};
  globalThis.window.removeEventListener ??= () => {};
  const proto = Object.getPrototypeOf(document.createElement('div'));
  const origCreate = document.createElement.bind(document);
  document.createElement = (...args) => {
    const node = origCreate(...args);
    if (node?.style && typeof node.style.removeProperty !== 'function') {
      node.style.removeProperty = (k) => { delete node.style[k]; };
      node.style.setProperty = (k, v) => { node.style[k] = String(v); };
    }
    return node;
  };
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
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.blur ??= function blur() { if (document.activeElement === this) document.activeElement = null; };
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
  proto.click = function click() {
    if (!this.disabled) {
      this.dispatchEvent({type: 'click', target: this, currentTarget: this, bubbles: true, button: 0, preventDefault() {}, stopPropagation() {}});
    }
  };
  proto.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', {get: () => ({valid: true})});
  proto.querySelector ??= function querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  };
  proto.querySelectorAll ??= function querySelectorAll(selector) {
    const matchOne = (node, s) => {
      if (s.startsWith('.')) return Boolean(node.classList?.contains(s.slice(1)));
      if (s.startsWith('[') && s.endsWith(']')) {
        const inner = s.slice(1, -1);
        const eq = inner.indexOf('=');
        if (eq < 0) return node.getAttribute?.(inner) != null;
        const k = inner.slice(0, eq).trim();
        const v = inner.slice(eq + 1).trim().replace(/^["']|["']$/g, '');
        return node.getAttribute?.(k) === v;
      }
      return node.tagName?.toLowerCase() === s.toLowerCase();
    };
    const out = [];
    const walk = (n) => {
      for (const c of n.childNodes ?? []) {
        if (matchOne(c, selector)) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  };
  globalThis.ResizeObserver ??= class { observe() {} disconnect() {} };
  globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
  globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
  globalThis.requestAnimationFrame ??= (fn) => setTimeout(() => fn(Date.now()), 0);
  globalThis.cancelAnimationFrame ??= (id) => clearTimeout(id);
}

setupDom();

const {Studio} = await import('../../web/h3c_studio.mjs');
const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
const {ExpandedTimeline} = await import('../../web/h3c_expanded_timeline.mjs');

test('Project panel buttons guard double-clicks and coordinate mutually exclusive mutations via shared lock', async () => {
  const studio = Object.create(Studio.prototype);
  studio.projectFiles = document.createElement('div');
  studio.projectActionNote = document.createElement('p');
  studio.checkpointList = document.createElement('div');
  studio.storySavedList = document.createElement('div');
  studio.refreshProjectTrigger = () => {};

  const saveGate = deferred();
  const restoreGate = deferred();
  const exportGate = deferred();
  const migrateGate = deferred();
  const counts = {save: 0, dup: 0, restore: 0, delCp: 0, delProj: 0, exportJson: 0, migrate: 0};

  studio.host = {
    project: null,
    editor: {host: {projectAttached: false}},
    title: () => 'Demo Story',
    sequenceName: () => 'demo',
    projectPayload: () => ({title: 'Demo Story'}),
    applyLoadedProject: () => {},
    saved: {flush: async () => {}, cancelPending: () => {}},
    projectStore: {
      projectId: 'p1',
      loadProject: async () => ({checkpoints: [{id: 'cp1', name: 'Draft 1', boxes: 2}]}),
      saveCheckpoint: async () => { counts.save += 1; await saveGate.promise; },
      duplicate: async () => { counts.dup += 1; return {project: {title: 'Copy', sequence: 'copy'}}; },
      restoreCheckpoint: async () => { counts.restore += 1; await restoreGate.promise; return {project: {title: 'Demo Story'}}; },
      deleteCheckpoint: async () => { counts.delCp += 1; },
      deleteProject: async () => { counts.delProj += 1; },
      exportJson: async () => { counts.exportJson += 1; await exportGate.promise; return {version: 1}; },
      migrateLegacy: async () => { counts.migrate += 1; await migrateGate.promise; return {imported: []}; },
    },
  };

  await studio.refreshProjectActions();

  const saveBtn = buttonNamed(studio.projectFiles, 'Save checkpoint…');
  const dupBtn = buttonNamed(studio.projectFiles, 'Duplicate project');
  const importBtn = buttonNamed(studio.projectFiles, 'Import JSON');
  const deleteStoryBtn = buttonNamed(studio.projectFiles, 'Delete story');
  const exportBtn = buttonNamed(studio.projectFiles, 'Export JSON');
  const migrateBtn = buttonNamed(studio.projectFiles, 'Import legacy stories');
  const restoreBtn = buttonNamed(studio.checkpointList, 'Restore');
  const deleteCpBtn = buttonNamed(studio.checkpointList, 'Delete');

  // 1. Save checkpoint: rapid double-click triggers 1 request & disables all conflicting mutations
  const prevPrompt = globalThis.prompt;
  globalThis.prompt = () => 'Before edit';
  try {
    saveBtn.click();
    saveBtn.click();
    dupBtn.click();
    restoreBtn.click();
    deleteCpBtn.click();
    await flush();

    assert.equal(counts.save, 1);
    assert.equal(counts.dup, 0);
    assert.equal(counts.restore, 0);
    assert.equal(counts.delCp, 0);
    assert.equal(saveBtn.disabled, true);
    assert.equal(saveBtn.getAttribute('aria-busy'), 'true');
    assert.equal(dupBtn.disabled, true);
    assert.equal(importBtn.disabled, true);
    assert.equal(deleteStoryBtn.disabled, true);
    assert.equal(restoreBtn.disabled, true);
    assert.equal(deleteCpBtn.disabled, true);

    saveGate.resolve();
    await flush();
    await flush();
  } finally {
    globalThis.prompt = prevPrompt;
  }

  assert.equal(saveBtn.disabled, false);
  assert.equal(saveBtn.getAttribute('aria-busy'), null);
  assert.equal(saveBtn.textContent, 'Save checkpoint…');
  assert.equal(dupBtn.disabled, false);
  assert.equal(importBtn.disabled, false);
  assert.equal(deleteStoryBtn.disabled, false);

  // 2. Checkpoint Restore locks conflicting project buttons until finished
  const liveRestoreBtn = buttonNamed(studio.checkpointList, 'Restore');
  const liveDeleteCpBtn = buttonNamed(studio.checkpointList, 'Delete');
  liveRestoreBtn.click();
  liveRestoreBtn.click();
  dupBtn.click();
  await flush();

  assert.equal(counts.restore, 1);
  assert.equal(counts.dup, 0);
  assert.equal(liveRestoreBtn.disabled, true);
  assert.equal(liveRestoreBtn.getAttribute('aria-busy'), 'true');
  assert.equal(liveDeleteCpBtn.disabled, true);
  assert.equal(saveBtn.disabled, true);
  assert.equal(dupBtn.disabled, true);

  restoreGate.resolve();
  await flush();
  await flush();
  assert.equal(saveBtn.disabled, false);
  assert.equal(dupBtn.disabled, false);

  // 3. Export JSON and Import legacy stories guard against double-clicks
  const prevCreateObjectURL = URL.createObjectURL;
  const prevRevokeObjectURL = URL.revokeObjectURL;
  URL.createObjectURL = () => 'blob:test';
  URL.revokeObjectURL = () => {};
  try {
    exportBtn.click();
    exportBtn.click();
    migrateBtn.click();
    migrateBtn.click();
    await flush();

    assert.equal(counts.exportJson, 1);
    assert.equal(counts.migrate, 1);
    assert.equal(exportBtn.disabled, true);
    assert.equal(exportBtn.getAttribute('aria-busy'), 'true');
    assert.equal(migrateBtn.disabled, true);
    assert.equal(migrateBtn.getAttribute('aria-busy'), 'true');

    exportGate.resolve();
    migrateGate.resolve();
    await flush();
    await flush();
  } finally {
    URL.createObjectURL = prevCreateObjectURL;
    URL.revokeObjectURL = prevRevokeObjectURL;
  }

  assert.equal(exportBtn.disabled, false);
  assert.equal(exportBtn.getAttribute('aria-busy'), null);
  assert.equal(migrateBtn.disabled, false);
  assert.equal(migrateBtn.getAttribute('aria-busy'), null);
});

test('refreshCheckpoints renders role="alert" error and working guarded Retry button in both checkpoint lists', async () => {
  const studio = Object.create(Studio.prototype);
  studio.checkpointList = document.createElement('div');
  studio.storySavedList = document.createElement('div');
  studio.projectActionNote = document.createElement('p');

  let shouldFail = true;
  let loadCalls = 0;
  let retryGate = null;
  studio.host = {
    projectStore: {
      projectId: 'p1',
      loadProject: async () => {
        loadCalls += 1;
        if (retryGate) await retryGate.promise;
        if (shouldFail) throw new Error('502 Bad Gateway');
        return {checkpoints: [{id: 'cp1', name: 'Recovered', boxes: 3}]};
      },
    },
  };

  await studio.refreshCheckpoints();
  assert.equal(loadCalls, 1);

  for (const container of [studio.checkpointList, studio.storySavedList]) {
    const alerts = findAll(container, (n) => n.getAttribute?.('role') === 'alert');
    assert.equal(alerts.length, 1, 'should render role="alert" message');
    assert.match(alerts[0].textContent, /Could not load checkpoints:.*invalid response/i);
    assert.doesNotMatch(alerts[0].textContent, /502 Bad Gateway/);
    const retryBtn = buttonNamed(container, 'Retry');
    assert.ok(retryBtn, 'should render Retry button');
  }

  // Click Retry twice while slow recovery is in flight -> only 1 reload call
  shouldFail = false;
  retryGate = deferred();
  const retryBtn = buttonNamed(studio.checkpointList, 'Retry');
  retryBtn.click();
  retryBtn.click();
  await flush();
  assert.equal(loadCalls, 2);
  assert.equal(retryBtn.disabled, true);
  assert.equal(retryBtn.getAttribute('aria-busy'), 'true');

  retryGate.resolve();
  await flush();
  await flush();

  // Both containers now show the recovered checkpoint and no alert
  for (const container of [studio.checkpointList, studio.storySavedList]) {
    const alerts = findAll(container, (n) => n.getAttribute?.('role') === 'alert');
    assert.equal(alerts.length, 0);
    assert.match(container.textContent, /Recovered \(3 clips\)/);
  }
});

test('checkBtn shares _storyBusy lock, prevents overlapping host.runCheck calls, and sets aria-busy="true"', async () => {
  const studio = new Studio();
  const checkGate = deferred();
  let checkCalls = 0;

  const editor = new TimelineEditor({
    read: () => JSON.stringify({
      version: 1,
      prompt: '',
      story: {title: 'Test', premise: 'A test story.'},
      boxes: [{id: 'b1', frames: 107, prompt: 'Shot 1', seed: 1, cut: true}],
    }),
    write: () => {},
    sequenceName: () => 'demo',
    context: () => 39,
    hasVideo: () => true,
    hasAudio: () => false,
    hasImage: () => false,
    hasCamera: () => false,
    hasLoras: () => false,
    connected: () => ({refmods: [], images: [], audios: []}),
    queue: async () => {},
    refresh: () => {},
  });

  const host = {
    editor,
    node: {id: 1},
    project: null,
    storyClient: {
      loadSettings: async () => ({ok: true, settings: {}, active_backend: 'http'}),
      getTemplates: async () => ({templates: [], examples: []}),
    },
    projectStore: {
      projectId: 'p1',
      loadProject: async () => ({checkpoints: []}),
    },
    runCheck: async (_target, onProgress) => {
      checkCalls += 1;
      onProgress?.({progress: 'Analyzing clip 1…'});
      await checkGate.promise;
    },
    runStoryWrite: async () => ({}),
    runStoryOutline: async () => ({}),
    runStoryRipple: async () => ({}),
  };

  studio.host = host;
  studio.showStory(host);

  const checkBtn = buttonNamed(studio.storyPanes.continuity, 'Check rendered clips');
  const writeBtn = buttonNamed(studio.storyEl, 'Write full story');
  assert.ok(checkBtn, 'checkBtn should be rendered');

  // 1. Clicking checkBtn while another Story AI job is active does nothing
  studio._storyBusy = true;
  studio._storyAiControls.syncActionButtons();
  assert.equal(checkBtn.disabled, true);
  checkBtn.click();
  await flush();
  assert.equal(checkCalls, 0);

  // Release busy lock
  studio._storyBusy = false;
  studio._storyAiControls.syncActionButtons();
  assert.equal(checkBtn.disabled, false);

  // 2. Clicking checkBtn twice rapidly starts only one host.runCheck and disables Story AI actions
  checkBtn.click();
  checkBtn.click();
  await flush();

  assert.equal(checkCalls, 1);
  assert.equal(studio._storyBusy, true);
  assert.equal(checkBtn.disabled, true);
  assert.equal(checkBtn.getAttribute('aria-busy'), 'true');
  assert.equal(writeBtn.disabled, true);

  checkGate.resolve();
  await flush();
  await flush();

  assert.equal(studio._storyBusy, false);
  assert.equal(checkBtn.disabled, false);
  assert.equal(checkBtn.getAttribute('aria-busy'), null);
  assert.equal(checkBtn.textContent, 'Check rendered clips');
  assert.equal(writeBtn.disabled, false);
});

test('flattenClip guards double-clicks during slow CPU flatten and reflects busy state on both flattenBtn and bakeBtn', async () => {
  const flattenGate = deferred();
  let flattenCalls = 0;

  let savedDoc = JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{
      id: 'b1',
      frames: 107,
      prompt: 'Shot 1',
      seed: 1,
      cut: true,
      patches: [{
        id: 'p1',
        kind: 'keyframe_chunk',
        in_frame: 0,
        out_frame: 107,
        exit_mode: 'keep_ending',
        audio_mode: 'keep_original',
        ref_mode: 'video_ref',
        fade_in: 0,
        fade_out: 0,
        bypass: false,
        seed: 5,
        prompt: 'Fix frame.',
      }],
    }],
  });

  const editor = new TimelineEditor({
    read: () => savedDoc,
    write: (text) => { savedDoc = text; },
    sequenceName: () => 'demo',
    context: () => 39,
    hasVideo: () => true,
    hasAudio: () => false,
    hasImage: () => false,
    hasCamera: () => false,
    hasLoras: () => false,
    connected: () => ({refmods: [], images: [], audios: []}),
    queue: async () => {},
    refresh: () => {},
    flatten: async () => {
      flattenCalls += 1;
      return await flattenGate.promise;
    },
  });

  editor.setStatus({
    ok: true,
    boxes: [{
      id: 'b1',
      status: 'done',
      video: {file: {filename: 'seg_0001.mp4', v: 'T1'}, frames: 107, fps: 24},
      patches: [{id: 'p1', status: 'done', video: {file: {filename: 'p1.mp4', v: 'P1'}, frames: 107, fps: 24}}],
    }],
  });

  const expanded = new ExpandedTimeline(editor);
  editor.expandedTimeline = expanded;
  expanded.active = true;
  expanded._renderEditsStrip(editor.state, 0, editor.state.boxes[0]);

  const flattenBtn = findAll(editor.stackEl, (n) => n.classList?.contains('h3ct-flatten-btn'))[0];
  const bakeBtn = expanded.editsTrack.querySelector('[data-action="bake-edits"]');
  assert.ok(flattenBtn, 'compact flattenBtn should exist');
  assert.ok(bakeBtn, 'expanded bakeBtn should exist');
  assert.equal(flattenBtn.disabled, false);
  assert.equal(bakeBtn.disabled, false);

  // Double-click compact flattenBtn and also click expanded bakeBtn while in flight
  flattenBtn.click();
  flattenBtn.click();
  bakeBtn.click();
  await flush();

  assert.equal(flattenCalls, 1);
  assert.equal(editor.flattening, true);
  assert.equal(flattenBtn.disabled, true);
  assert.equal(flattenBtn.getAttribute('aria-busy'), 'true');
  assert.equal(bakeBtn.disabled, true);
  assert.equal(bakeBtn.getAttribute('aria-busy'), 'true');
  assert.match(editor.followNote, /Baking edits for Clip 1/);

  // Resolve with error so patches remain and buttons re-enable cleanly
  flattenGate.resolve({ok: false, error: 'ffmpeg failed'});
  await flush();
  await flush();

  assert.equal(editor.flattening, false);
  assert.equal(flattenBtn.disabled, false);
  assert.equal(flattenBtn.getAttribute('aria-busy'), null);
  assert.equal(bakeBtn.disabled, false);
  assert.equal(bakeBtn.getAttribute('aria-busy'), null);
  assert.match(editor.followNote, /ffmpeg failed/);
});
