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
const {SceneMapSection} = await import('../../web/h3c_scene_map_panel.mjs');
const {SceneMapEditor} = await import('../../web/h3c_scene_map_editor.mjs');
const {PromptPresetsBar} = await import('../../web/h3c_prompt_presets_bar.mjs');
const {DialoguePanel} = await import('../../web/h3c_dialogue.mjs');
const {AudioLanes} = await import('../../web/h3c_audio_lanes.mjs');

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
  const exportArchiveBtn = buttonNamed(studio.projectFiles, 'Export archive');
  const importBtn = buttonNamed(studio.projectFiles, 'Import JSON');
  const deleteStoryBtn = buttonNamed(studio.projectFiles, 'Delete story');
  const exportBtn = buttonNamed(studio.projectFiles, 'Export JSON');
  const migrateBtn = buttonNamed(studio.projectFiles, 'Import legacy stories');
  const compareBtn = buttonNamed(studio.checkpointList, 'Compare…');
  const restoreBtn = buttonNamed(studio.checkpointList, 'Restore');
  const deleteCpBtn = buttonNamed(studio.checkpointList, 'Delete');
  const compareFileBtn = buttonNamed(studio.checkpointList, 'Compare .h3c file…');

  // 1. Save checkpoint: opens accessible <dialog> prompt (never globalThis.prompt),
  // rapid double-click triggers 1 request & disables all conflicting mutations
  const prevPrompt = globalThis.prompt;
  let promptCalls = 0;
  globalThis.prompt = () => { promptCalls += 1; return 'SHOULD NOT BE CALLED'; };
  try {
    saveBtn.click();
    saveBtn.click();
    await flush();
    assert.equal(promptCalls, 0, 'Save checkpoint must never call globalThis.prompt');
    const promptDialogs = findAll(document.body, (n) => n.tagName === 'DIALOG' && n.classList?.contains('h3cx-prompt-dialog'));
    assert.equal(promptDialogs.length, 1, 'rapid double-click must open only one prompt dialog');
    const nameInput = findAll(promptDialogs[0], (n) => n.tagName === 'INPUT')[0];
    assert.equal(nameInput.value, 'Demo Story');
    nameInput.value = 'Before edit';
    buttonNamed(promptDialogs[0], 'Save checkpoint').click();
    await flush();

    saveBtn.click();
    dupBtn.click();
    exportArchiveBtn.click();
    compareBtn.click();
    restoreBtn.click();
    deleteCpBtn.click();
    compareFileBtn.click();
    await flush();

    assert.equal(counts.save, 1);
    assert.equal(counts.dup, 0);
    assert.equal(counts.restore, 0);
    assert.equal(counts.delCp, 0);
    assert.equal(saveBtn.disabled, true);
    assert.equal(saveBtn.getAttribute('aria-busy'), 'true');
    assert.equal(dupBtn.disabled, true);
    assert.equal(exportArchiveBtn.disabled, true);
    assert.equal(importBtn.disabled, true);
    assert.equal(deleteStoryBtn.disabled, true);
    assert.equal(compareBtn.disabled, true);
    assert.equal(restoreBtn.disabled, true);
    assert.equal(deleteCpBtn.disabled, true);
    assert.equal(compareFileBtn.disabled, true);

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
  assert.equal(exportArchiveBtn.disabled, false);
  assert.equal(importBtn.disabled, false);
  assert.equal(deleteStoryBtn.disabled, false);

  // 2. Checkpoint Restore opens a single confirmation dialog on rapid double-click,
  // then locks conflicting project buttons until finished
  const liveRestoreBtn = buttonNamed(studio.checkpointList, 'Restore');
  const liveDeleteCpBtn = buttonNamed(studio.checkpointList, 'Delete');
  liveRestoreBtn.click();
  liveRestoreBtn.click();
  await flush();
  const restoreDialogs = findAll(document.body, (n) => n.tagName === 'DIALOG' && n.classList?.contains('h3cx-confirm-dialog'));
  assert.equal(restoreDialogs.length, 1, 'rapid double-click must open only one restore confirmation dialog');
  assert.equal(counts.restore, 0, 'restoreCheckpoint must not fire before confirmation');
  buttonNamed(restoreDialogs[0], 'Restore checkpoint').click();
  await flush();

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
  assert.match(flattenBtn.textContent, /^Flatten clip(?: \(instant\))?$/);
  assert.match(bakeBtn.textContent, /^Flatten clip(?: \(instant\))?$/);

  // Double-click compact flattenBtn and also click expanded bakeBtn while in flight
  flattenBtn.click();
  flattenBtn.click();
  bakeBtn.click();
  await flush();

  assert.equal(flattenCalls, 1);
  assert.equal(editor.flattening, true);
  assert.equal(flattenBtn.disabled, true);
  assert.equal(flattenBtn.getAttribute('aria-busy'), 'true');
  assert.equal(flattenBtn.textContent, 'Flattening clip…');
  assert.equal(bakeBtn.disabled, true);
  assert.equal(bakeBtn.getAttribute('aria-busy'), 'true');
  assert.equal(bakeBtn.textContent, 'Flattening clip…');
  assert.match(editor.followNote, /Flattening Clip 1/);

  // Resolve with error so patches remain and buttons re-enable cleanly
  flattenGate.resolve({ok: false, error: 'ffmpeg failed'});
  await flush();
  await flush();

  assert.equal(editor.flattening, false);
  assert.equal(flattenBtn.disabled, false);
  assert.equal(flattenBtn.getAttribute('aria-busy'), null);
  assert.match(flattenBtn.textContent, /^Flatten clip(?: \(instant\))?$/);
  assert.equal(bakeBtn.disabled, false);
  assert.equal(bakeBtn.getAttribute('aria-busy'), null);
  assert.match(bakeBtn.textContent, /^Flatten clip(?: \(instant\))?$/);
  assert.match(editor.followNote, /ffmpeg failed/);
});

test('Story AI Settings distinguishes HTTP/network load errors with Retry, preserves dirty inputs across reloads, guards save/forget buttons, and reports partial API key failures', async () => {
  const studio = new Studio();
  let loadCalls = 0;
  let loadShouldFail = true;
  let saveSettingsCalls = 0;
  let saveApiKeyCalls = 0;
  let saveKeyShouldFail = true;
  let saveSettingsGate = null;
  let forgetKeyGate = null;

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

  const serverSettings = {
    preferred_backend: 'http',
    base_url: 'http://server.local:1234/v1',
    model: 'server-model',
    pictures: true,
    thinking: 'low',
    chunk_media_mode: 'auto',
  };

  const host = {
    editor,
    node: {id: 1},
    project: null,
    storyClient: {
      loadSettings: async () => {
        loadCalls += 1;
        if (loadShouldFail) {
          const err = new Error('Internal Server Error');
          err.status = 500;
          throw err;
        }
        return {
          ok: true,
          settings: {...serverSettings},
          active_backend: 'http',
          host: 'server.local:1234',
          hosts: ['server.local:1234'],
          has_key: true,
        };
      },
      saveSettings: async (payload) => {
        saveSettingsCalls += 1;
        if (saveSettingsGate) await saveSettingsGate.promise;
        Object.assign(serverSettings, payload);
        return {
          ok: true,
          settings: {...serverSettings},
          active_backend: payload.preferred_backend === 'comfy_node' ? 'comfy_node' : 'http',
          host: 'edited.local:8080',
          hosts: ['server.local:1234'],
          has_key: false,
        };
      },
      saveApiKey: async (_url, key) => {
        saveApiKeyCalls += 1;
        if (forgetKeyGate && key === '') await forgetKeyGate.promise;
        if (saveKeyShouldFail && key) {
          const err = new Error('Service Unavailable');
          err.status = 503;
          throw err;
        }
        return {ok: true, hosts: key ? ['edited.local:8080'] : []};
      },
      getTemplates: async () => ({templates: [], examples: []}),
    },
    projectStore: {
      projectId: 'p1',
      loadProject: async () => ({checkpoints: []}),
    },
  };

  studio.host = host;
  studio.showStory(host);
  await flush();
  await flush();

  const controls = studio._storyAiControls;
  assert.equal(loadCalls, 1);
  assert.equal(controls.backendNote.getAttribute('role'), null);
  assert.equal(controls.backendNote.querySelector('.h3c-async-status-text')?.getAttribute('role'), 'status');
  // Must NOT show unwired text_generator socket guidance on HTTP 500
  assert.doesNotMatch(controls.backendNote.textContent, /text_generator/i);
  assert.match(controls.backendNote.textContent, /Could not load AI settings/i);
  const retryBtn = buttonNamed(controls.backendNote, 'Retry');
  assert.ok(retryBtn, 'Story AI Settings should render a Retry button on HTTP 500');

  // User edits URL and model before clicking Retry -> dirty inputs survive reload
  controls.urlInput.value = 'http://edited.local:8080/v1';
  controls.urlInput.fire('input');
  controls.modelInput.value = 'my-custom-model';
  controls.modelInput.fire('input');

  loadShouldFail = false;
  retryBtn.click();
  await flush();
  await flush();

  assert.equal(loadCalls, 2);
  assert.equal(controls.urlInput.value, 'http://edited.local:8080/v1', 'dirty URL must survive reload');
  assert.equal(controls.modelInput.value, 'my-custom-model', 'dirty model must survive reload');
  assert.equal(controls.thinkingSelect.value, 'low', 'clean fields still hydrate from server');
  assert.throws(() => buttonNamed(controls.backendNote, 'Retry'), /no Retry button/);

  // Save AI settings with an API key where saveApiKey() fails -> guards double-click & reports partial save
  controls.keyInput.value = 'sk-secret-key';
  saveSettingsGate = deferred();
  controls.saveAiBtn.click();
  controls.saveAiBtn.click();
  await flush();

  assert.equal(saveSettingsCalls, 1, 'double-clicking Save AI settings must send only one request');
  assert.equal(controls.saveAiBtn.disabled, true);
  assert.equal(controls.saveAiBtn.getAttribute('aria-busy'), 'true');
  assert.equal(controls.saveAiBtn.textContent, 'Saving…');

  saveSettingsGate.resolve();
  saveSettingsGate = null;
  await flush();
  await flush();

  assert.equal(saveApiKeyCalls, 1);
  assert.equal(controls.saveAiBtn.disabled, false);
  assert.equal(controls.saveAiBtn.getAttribute('aria-busy'), null);
  assert.equal(controls.saveAiBtn.textContent, 'Save AI settings');
  assert.equal(controls.keyInput.value, 'sk-secret-key', 'failed API key stays in input so user can retry');
  assert.match(controls.backendNote.textContent, /AI settings saved, but the API key could not be saved/i);

  // Forget key double-click guard
  controls.urlInput.value = 'http://server.local:1234/v1';
  controls.urlInput.fire('input');
  assert.equal(controls.forgetKeyBtn.hidden, false);
  saveKeyShouldFail = false;
  forgetKeyGate = deferred();
  const prevKeyCalls = saveApiKeyCalls;
  controls.forgetKeyBtn.click();
  controls.forgetKeyBtn.click();
  await flush();

  assert.equal(saveApiKeyCalls, prevKeyCalls + 1, 'double-clicking Forget key must send only one request');
  assert.equal(controls.forgetKeyBtn.disabled, true);
  assert.equal(controls.forgetKeyBtn.getAttribute('aria-busy'), 'true');
  assert.equal(controls.forgetKeyBtn.textContent, 'Forgetting…');

  forgetKeyGate.resolve();
  await flush();
  await flush();
  assert.equal(controls.forgetKeyBtn.disabled, false);
  assert.equal(controls.forgetKeyBtn.getAttribute('aria-busy'), null);
  assert.equal(controls.forgetKeyBtn.textContent, 'Forget key');
  assert.match(controls.backendNote.textContent, /Forgot API key/i);
});

test('SceneMapSection clears pending when !api, checks response.ok without caching errors, and recovers via Retry', async () => {
  const prevCtx = globalThis.Image;
  const canvasCtx = new Proxy(function () {}, {get: (_t, k) => k === 'measureText' ? () => ({width: 10}) : canvasCtx, apply: () => canvasCtx});
  const proto = Object.getPrototypeOf(document.createElement('canvas'));
  const prevGetContext = proto.getContext;
  proto.getContext = () => canvasCtx;
  globalThis.Image = class { set src(v) { this._src = v; } };
  try {
    const timelineJson = JSON.stringify({
      version: 1,
      prompt: '',
      boxes: [{
        id: 'b1',
        frames: 107,
        prompt: 'Shot 1',
        seed: 1,
        cut: true,
        scene_map: {on: true, markers: [], opening: {markers: {}}, end: {markers: {}}},
      }],
    });
    const state = JSON.parse(timelineJson);
    let previewCalls = 0;
    let jsonCalls = 0;
    let mode = 'no-api';

    const host = {
      read: () => timelineJson,
      get api() {
        if (mode === 'no-api') return null;
        return {
          apiURL: (p) => p,
          fetchApi: async () => {
            previewCalls += 1;
            if (mode === 'http-500') {
              return {
                ok: false,
                status: 500,
                statusText: 'Internal Server Error',
                json: async () => {
                  jsonCalls += 1;
                  throw new SyntaxError('Unexpected token < in JSON');
                },
              };
            }
            return {
              ok: true,
              status: 200,
              json: async () => ({
                ok: true,
                video: {mode: 'ref2va', reason: '', parts: {definition: 'Top-down map.', retention: '', blocking: ''}},
                stills: {},
              }),
            };
          },
        };
      },
    };
    const fakeEditor = {
      state,
      selected: 0,
      readOnly: [],
      host,
      box: () => state.boxes[0],
      commit: () => {},
    };

    const section = new SceneMapSection(fakeEditor);
    const key = `b1\n${timelineJson}`;

    // 1. Missing API: clears pending and shows Retry instead of sticking on Checking…
    await section.fetchPreview(key, 'b1', {immediate: true});
    assert.equal(section.pending, null);
    assert.equal(section.previewResource.hasLoadedKey(key), false);
    assert.equal(section.previewStatus.hidden, false);
    assert.equal(section.previewStatus.getAttribute('role'), null);
    assert.equal(section.previewStatus.querySelector('.h3c-async-status-text')?.getAttribute('role'), 'status');
    assert.ok(buttonNamed(section.previewStatus, 'Retry'));

    // 2. HTTP 500: checks response.ok before calling response.json() and does not cache error
    mode = 'http-500';
    buttonNamed(section.previewStatus, 'Retry').click();
    await flush();
    await flush();

    assert.equal(previewCalls, 1);
    assert.equal(jsonCalls, 0, 'response.json() must not be called when response.ok is false');
    assert.equal(section.previewResource.hasLoadedKey(key), false);
    assert.equal(section.preview, null);
    assert.match(section.previewStatus.textContent, /internal error/i);

    // 3. Clicking Retry when backend recovers loads valid preview
    mode = 'ok';
    buttonNamed(section.previewStatus, 'Retry').click();
    await flush();
    await flush();

    assert.equal(previewCalls, 2);
    assert.equal(section.previewResource.hasLoadedKey(key), true);
    assert.equal(section.previewStatus.hidden, true);
    assert.match(section.promptEl.textContent, /Top-down map\./);
  } finally {
    proto.getContext = prevGetContext;
    globalThis.Image = prevCtx;
  }
});

test('SceneMapEditor surfaces image-list fetch errors with Retry instead of empty list and guards upload controls', async () => {
  const prevImage = globalThis.Image;
  const prevFormData = globalThis.FormData;
  const canvasCtx = new Proxy(function () {}, {get: (_t, k) => k === 'measureText' ? () => ({width: 10}) : canvasCtx, apply: () => canvasCtx});
  const proto = Object.getPrototypeOf(document.createElement('canvas'));
  const prevGetContext = proto.getContext;
  proto.getContext = () => canvasCtx;
  globalThis.Image = class { set src(v) { this._src = v; } };
  globalThis.FormData = class { append() {} };

  try {
    let imageCalls = 0;
    let imagesFail = true;
    let uploadCalls = 0;
    const uploadGate = deferred();

    const api = {
      apiURL: (p) => p,
      fetchApi: async (url) => {
        if (url === '/h3c/scene-map/images') {
          imageCalls += 1;
          if (imagesFail) {
            return {
              ok: false,
              status: 500,
              statusText: 'Internal Server Error',
              json: async () => { throw new Error('should not parse body on 500'); },
            };
          }
          return {ok: true, status: 200, json: async () => ({images: ['maps/yard.png']})};
        }
        if (url === '/upload/image') {
          uploadCalls += 1;
          await uploadGate.promise;
          return {ok: true, status: 200, json: async () => ({name: 'new.png', subfolder: 'maps'})};
        }
        throw new Error(`unexpected url ${url}`);
      },
    };

    const editor = new SceneMapEditor({
      api,
      layout: {width: 1600, height: 900, markers: [], camera: null},
      onLayout: () => {},
      onImage: () => {},
    });
    await flush();
    await flush();

    // Image-list failure must NOT masquerade as "(no pictures in input)"
    assert.equal(imageCalls, 1);
    assert.notEqual(editor.imageSelect.options[0].textContent, '(no pictures in input)');
    assert.equal(editor.imageSelect.options[0].textContent, '(could not load pictures)');
    assert.equal(editor.imageStatus.hidden, false);
    assert.equal(editor.imageStatus.getAttribute('role'), null);
    assert.equal(editor.imageStatus.querySelector('.h3c-async-status-text')?.getAttribute('role'), 'status');
    const retryBtn = buttonNamed(editor.imageStatus, 'Retry');
    assert.ok(retryBtn);

    // Retry recovers image list
    imagesFail = false;
    retryBtn.click();
    await flush();
    await flush();

    assert.equal(imageCalls, 2);
    assert.equal(editor.imageStatus.hidden, true);
    assert.deepEqual(editor.imageSelect.options.map((o) => o.value), ['', 'maps/yard.png']);

    // Upload disables both uploadButton and fileInput, shows uploading status, and prevents re-entry
    const fakeFile = {name: 'new.png'};
    const p1 = editor.upload(fakeFile);
    const p2 = editor.upload(fakeFile);
    await flush();

    assert.equal(uploadCalls, 1, 'overlapping uploads must be ignored');
    assert.equal(editor.uploadButton.disabled, true);
    assert.equal(editor.uploadButton.getAttribute('aria-busy'), 'true');
    assert.equal(editor.uploadButton.textContent, 'Uploading…');
    assert.equal(editor.fileInput.disabled, true);
    assert.match(editor.sourceNote.textContent, /Uploading/i);

    uploadGate.resolve();
    await Promise.all([p1, p2]);
    await flush();

    assert.equal(editor.uploadButton.disabled, false);
    assert.equal(editor.uploadButton.getAttribute('aria-busy'), null);
    assert.equal(editor.uploadButton.textContent, 'Upload…');
    assert.equal(editor.fileInput.disabled, false);
    assert.equal(editor.fileInput.value, '');
  } finally {
    proto.getContext = prevGetContext;
    globalThis.Image = prevImage;
    globalThis.FormData = prevFormData;
  }
});

test('Prompt Presets shows loading state instead of empty flash, renders Retry on fetch failure, and guards double-delete', async () => {
  const fetchGate = deferred();
  const deleteGate = deferred();
  let getCalls = 0;
  let deleteCalls = 0;
  let getShouldFail = true;

  const workspacePreset = {
    id: 'ws:warm-1',
    title: 'Warm Lobby',
    category: 'look',
    description: 'Custom workspace look',
    builtin: false,
    fields: {style: 'Warm tungsten'},
  };

  const fakeFetch = async (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    if (method === 'GET') {
      getCalls += 1;
      if (getCalls === 1) await fetchGate.promise;
      if (getShouldFail) {
        return {
          ok: false,
          status: 500,
          json: async () => ({ok: false, error: 'HTTP 500'}),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ok: true, presets: [workspacePreset]}),
      };
    }
    if (method === 'DELETE') {
      deleteCalls += 1;
      await deleteGate.promise;
      return {
        ok: true,
        status: 200,
        json: async () => ({ok: true}),
      };
    }
    throw new Error(`unexpected ${method} ${url}`);
  };

  const clip = {id: 'b1', frames: 107, prompt: '', seed: 1, cut: true};
  const editor = {
    state: {version: 1, prompt: '', boxes: [clip]},
    selected: 0,
    readOnly: [],
    video: () => clip,
    box: () => clip,
    host: {
      promptPresetFetch: fakeFetch,
      context: () => 39,
      tags: () => [],
      connected: () => ({refmods: [], images: [], audios: []}),
    },
    commit: () => {},
    typed: () => {},
  };

  const presetsBar = new PromptPresetsBar(editor);
  presetsBar.render();
  const bar = presetsBar.els;

  // Switch to workspace scope (empty before fetch) and open popover
  presetsBar._scope = 'workspace';
  presetsBar.open('browse');

  // While initial fetch is in flight: must show loading state and NOT flash "No matching moodboards."
  assert.equal(getCalls, 1);
  assert.equal(presetsBar._loading, true);
  assert.doesNotMatch(bar.listEl.textContent, /No matching moodboards\./);
  assert.match(bar.listEl.textContent, /Loading moodboards…/);
  assert.equal(bar.statusEl.hidden, false);
  assert.equal(bar.statusEl.getAttribute('role'), null);
  assert.equal(bar.statusEl.querySelector('.h3c-async-status-text')?.getAttribute('role'), 'status');
  assert.match(bar.statusEl.textContent, /Loading moodboards…/);

  // Initial fetch fails -> status bar renders Retry button
  fetchGate.resolve();
  await flush();
  await flush();

  assert.equal(presetsBar._loading, false);
  assert.equal(bar.statusEl.hidden, false);
  const retryBtn = buttonNamed(bar.statusEl, 'Retry');
  assert.ok(retryBtn, 'Presets status bar should render a Retry button on fetch failure');

  // Retry succeeds -> workspace preset appears and status bar clears
  getShouldFail = false;
  retryBtn.click();
  await flush();
  await flush();

  assert.equal(getCalls, 2);
  assert.equal(bar.statusEl.hidden, true);
  assert.match(bar.listEl.textContent, /Warm Lobby/);

  // Rapid double-click on Delete sends only ONE DELETE request
  const delBtn = buttonNamed(bar.listEl, 'Delete');
  delBtn.click();
  delBtn.click();
  await flush();

  assert.equal(deleteCalls, 1, 'double-clicking Delete must send only one DELETE request');
  assert.equal(delBtn.disabled, true);
  assert.equal(delBtn.getAttribute('aria-busy'), 'true');
  assert.equal(delBtn.textContent, 'Deleting…');

  deleteGate.resolve();
  await flush();
  await flush();

  assert.equal(deleteCalls, 1);
  assert.doesNotMatch(bar.listEl.textContent, /Warm Lobby/);
});

test('SceneMapEditor ignores stale overlapping loadImages() responses, respects destroy(), and uses role="alert" on upload errors', async () => {
  const prevImage = globalThis.Image;
  const prevFormData = globalThis.FormData;
  const canvasCtx = new Proxy(function () {}, {get: (_t, k) => k === 'measureText' ? () => ({width: 10}) : canvasCtx, apply: () => canvasCtx});
  const proto = Object.getPrototypeOf(document.createElement('canvas'));
  const prevGetContext = proto.getContext;
  proto.getContext = () => canvasCtx;
  globalThis.Image = class { set src(v) { this._src = v; } };
  globalThis.FormData = class { append() {} };

  try {
    const req1 = deferred();
    const req2 = deferred();
    const req3 = deferred();
    let imageCall = 0;

    const api = {
      apiURL: (p) => p,
      fetchApi: async (url) => {
        if (url === '/h3c/scene-map/images') {
          imageCall += 1;
          if (imageCall === 1) {
            await req1.promise;
            return {ok: true, status: 200, json: async () => ({images: ['maps/stale.png']})};
          }
          if (imageCall === 2) {
            await req2.promise;
            return {ok: true, status: 200, json: async () => ({images: ['maps/fresh.png']})};
          }
          await req3.promise;
          return {ok: true, status: 200, json: async () => ({images: ['maps/after-destroy.png']})};
        }
        if (url === '/upload/image') {
          return {ok: false, status: 500, statusText: 'Internal Server Error'};
        }
        throw new Error(`unexpected ${url}`);
      },
    };

    const editor = new SceneMapEditor({
      api,
      layout: {width: 1600, height: 900, markers: [], camera: null},
      onLayout: () => {},
      onImage: () => {},
    });
    // Request #1 started in constructor; supersede with Request #2
    const p2 = editor.loadImages({force: true});
    req2.resolve();
    await p2;
    assert.deepEqual(editor.imageSelect.options.map((o) => o.value), ['', 'maps/fresh.png']);

    // Stale Request #1 resolves after Request #2 -> must NOT wipe dropdown to "(no pictures in input)"
    req1.resolve();
    await flush();
    await flush();
    assert.deepEqual(editor.imageSelect.options.map((o) => o.value), ['', 'maps/fresh.png']);
    assert.notEqual(editor.imageSelect.options[0].textContent, '(no pictures in input)');

    // Upload error sets role="alert" on sourceNote
    await editor.upload({name: 'bad.png'});
    assert.equal(editor.sourceNote.getAttribute('role'), 'alert');
    assert.match(editor.sourceNote.textContent, /Upload failed:/);

    // destroy() cancels in-flight loadImages() and ignores subsequent upload()
    const p3 = editor.loadImages({force: true});
    editor.destroy();
    req3.resolve();
    await p3;
    await flush();
    assert.deepEqual(editor.imageSelect.options.map((o) => o.value), ['', 'maps/fresh.png']);
    assert.equal(await editor.upload({name: 'ignored.png'}), undefined);
  } finally {
    proto.getContext = prevGetContext;
    globalThis.Image = prevImage;
    globalThis.FormData = prevFormData;
  }
});

test('Story AI Settings resets dirty fields on project switch, preserves mid-save edits, reconciles API key fallback, invalidates stale reloads, and cancels on returnStory()', async () => {
  const studio = new Studio();
  let loadGate = null;
  let loadShouldFail = false;
  let saveGate = null;
  let saveShouldFail = false;
  let currentProject = 'projA';

  const projectSettings = {
    projA: {preferred_backend: 'http', base_url: 'http://proj-a.local/v1', model: 'model-a', pictures: true, thinking: 'low', chunk_media_mode: 'auto'},
    projB: {preferred_backend: 'comfy_node', base_url: 'http://proj-b.local/v1', model: 'model-b', pictures: false, thinking: 'high', chunk_media_mode: 'text_only'},
  };

  const editor = new TimelineEditor({
    read: () => JSON.stringify({version: 1, prompt: '', story: {title: 'Test', premise: 'P'}, boxes: [{id: 'b1', frames: 107, prompt: 'S1', seed: 1, cut: true}]}),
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
    title: () => 'Test',
    sequenceName: () => 'demo',
    storyClient: {
      loadSettings: async () => {
        if (loadGate) {
          const g = loadGate;
          loadGate = null;
          await g.promise;
        }
        if (loadShouldFail) throw new Error('load failed');
        return {
          ok: true,
          settings: {...projectSettings[currentProject]},
          active_backend: projectSettings[currentProject].preferred_backend,
          host: `${currentProject}.local`,
          hosts: [],
          has_key: false,
        };
      },
      saveSettings: async (payload) => {
        if (saveGate) {
          const g = saveGate;
          saveGate = null;
          await g.promise;
        }
        if (saveShouldFail) throw new Error('save failed');
        Object.assign(projectSettings[currentProject], payload);
        return {
          ok: true,
          settings: {...projectSettings[currentProject]},
          active_backend: payload.preferred_backend,
          host: 'saved.local',
          hosts: [],
          has_key: false,
        };
      },
      saveApiKey: async (_url, key) => ({ok: true, hosts: key ? ['saved.local'] : []}),
      getTemplates: async () => ({templates: [], examples: []}),
    },
    projectStore: {
      get projectId() { return currentProject; },
      loadProject: async () => ({checkpoints: []}),
    },
  };

  studio.host = host;
  studio.showStory(host);
  await flush();
  await flush();
  const controls = studio._storyAiControls;
  assert.equal(controls.modelInput.value, 'model-a');

  // 1. Project switch forces reload and discards dirty fields from Project A
  controls.modelInput.value = 'unsaved-edit-from-a';
  controls.modelInput.fire('input');
  controls.backendSelect.value = 'http';
  controls.backendSelect.fire('change');
  currentProject = 'projB';
  studio.root.hidden = false;
  studio.refresh = () => {};
  studio.onProjectSwitched();
  await flush();
  await flush();
  assert.equal(controls.modelInput.value, 'model-b', 'dirty Project A fields must not leak onto Project B');
  assert.equal(controls.backendSelect.value, 'comfy_node');
  assert.equal(studio._userToggledBackend, null);

  // 2. Mid-save edits are preserved while unchanged fields clear; API key fallback reconciles when follow-up loadSettings fails
  controls.urlInput.value = 'http://saved.local/v1';
  controls.urlInput.fire('input');
  controls.modelInput.value = 'v1-model';
  controls.modelInput.fire('input');
  controls.keyInput.value = 'sk-new-key';
  const pendingSave = deferred();
  saveGate = pendingSave;
  loadShouldFail = true;
  controls.saveAiBtn.click();
  await flush();
  // User edits model mid-save
  controls.modelInput.value = 'v2-mid-save-edit';
  controls.modelInput.fire('input');
  pendingSave.resolve();
  await flush();
  await flush();
  await flush();
  assert.equal(controls.modelInput.value, 'v2-mid-save-edit', 'mid-save edit must survive saveSettings reconciliation');
  assert.match(controls.keyStatus.textContent, /API key saved for saved\.local/, 'API key fallback must not revert to No API key saved');
  assert.equal(controls.forgetKeyBtn.hidden, false);
  assert.match(controls.backendNote.textContent, /AI settings saved\./);

  // 3. Failed save sets role="alert" and invalidates in-flight reloadAiSettings()
  loadShouldFail = false;
  const staleReload = deferred();
  loadGate = staleReload;
  const reloadPromise = controls.reload();
  saveShouldFail = true;
  controls.saveAiBtn.click();
  await flush();
  await flush();
  assert.equal(controls.backendNote.querySelector('.h3c-async-status-text')?.getAttribute('role'), 'alert');
  staleReload.resolve();
  await reloadPromise;
  await flush();
  assert.match(controls.backendNote.textContent, /save failed|Could not save AI settings/i, 'stale reload must not clobber failed save');

  // 4. returnStory() + same-host reopen cancels prior session's in-flight reload
  saveShouldFail = false;
  const oldSessionGate = deferred();
  loadGate = oldSessionGate;
  const oldReload = controls.reload();
  studio.returnStory();
  studio.showStory(host);
  await flush();
  await flush();
  const newControls = studio._storyAiControls;
  oldSessionGate.resolve();
  await oldReload;
  await flush();
  assert.notEqual(newControls, controls);
  assert.equal(controls.aiSettingsResource.destroyed, true);
});

test('SceneMapSection cancels timer on disable, preserves newer pending key on stale settle, parses HTTP 400 JSON error, and destroys from TimelineEditor.destroy()', async () => {
  const prevImage = globalThis.Image;
  const canvasCtx = new Proxy(function () {}, {get: (_t, k) => k === 'measureText' ? () => ({width: 10}) : canvasCtx, apply: () => canvasCtx});
  const proto = Object.getPrototypeOf(document.createElement('canvas'));
  const prevGetContext = proto.getContext;
  proto.getContext = () => canvasCtx;
  globalThis.Image = class { set src(v) { this._src = v; } };

  try {
    let boxOn = true;
    let promptVal = 'Shot 1';
    const state = {
      version: 1,
      prompt: '',
      boxes: [{
        id: 'b1',
        frames: 107,
        prompt: promptVal,
        seed: 1,
        cut: true,
        scene_map: {on: true, markers: [], opening: {markers: {}}, end: {markers: {}}},
      }],
    };
    const gateA = deferred();
    let mode = 'gate-a';
    const host = {
      read: () => JSON.stringify({...state, boxes: [{...state.boxes[0], prompt: promptVal, scene_map: {...state.boxes[0].scene_map, on: boxOn}}]}),
      api: {
        apiURL: (p) => p,
        fetchApi: async () => {
          if (mode === 'gate-a') {
            await gateA.promise;
            return {ok: true, status: 200, json: async () => ({ok: true, video: {mode: 'ref2va', parts: {definition: 'Map A'}}, stills: {}})};
          }
          if (mode === 'http-400-json') {
            return {
              ok: false,
              status: 400,
              statusText: 'Bad Request',
              headers: {get: (k) => (k.toLowerCase() === 'content-type' ? 'application/json; charset=utf-8' : null)},
              json: async () => ({ok: false, error: 'Clip b1 has invalid coordinates.'}),
            };
          }
          return {ok: true, status: 200, json: async () => ({ok: true, video: {mode: 'ref2va', parts: {definition: 'Map B'}}, stills: {}})};
        },
      },
    };
    const fakeEditor = {
      state,
      selected: 0,
      readOnly: [],
      host,
      box: () => state.boxes[0],
      commit: () => {},
    };

    const section = new SceneMapSection(fakeEditor);
    const keyA = `b1\n${host.read()}`;
    const pA = section.fetchPreview(keyA, 'b1', {immediate: true});

    // While Key A is in flight, timeline changes to Key B (debounced)
    promptVal = 'Shot 1 edited';
    const keyB = `b1\n${host.read()}`;
    section.fetchPreview(keyB, 'b1');
    assert.equal(section.pending, keyB);

    // Key A settles while Key B's debounce timer is pending -> must NOT clear section.pending for Key B
    gateA.resolve();
    await pA;
    assert.equal(section.pending, keyB, 'settling Key A must not clear pending Key B');

    // Disabling Scene map cancels pending debounce timer and clears pending
    boxOn = false;
    state.boxes[0].scene_map.on = false;
    section.render();
    assert.equal(section.timer, null);
    assert.equal(section.pending, null);

    // HTTP 400 with application/json surfaces server JSON error message
    boxOn = true;
    state.boxes[0].scene_map.on = true;
    mode = 'http-400-json';
    await section.fetchPreview(keyB, 'b1', {immediate: true});
    assert.match(section.previewStatus.textContent, /Clip b1 has invalid coordinates\./);

    // TimelineEditor.destroy() destroys its SceneMapSection
    const realEditor = new TimelineEditor({
      read: () => JSON.stringify({version: 1, prompt: '', boxes: [{id: 'b1', frames: 107, prompt: 'S', seed: 1, cut: true}]}),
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
    realEditor.destroy();
    assert.equal(realEditor.sceneMap.destroyed, true);
    assert.equal(realEditor.sceneMap.previewResource.destroyed, true);
  } finally {
    proto.getContext = prevGetContext;
    globalThis.Image = prevImage;
  }
});

test('PromptPresetsBar deduplicates loading live regions, guards save button during background render, hides browse error in save mode, separates delete errors, and resets on destroy()', async () => {
  const fetchGate = deferred();
  const saveGate = deferred();
  let getShouldFail = true;
  const workspacePreset = {id: 'ws:1', title: 'Warm', category: 'look', builtin: false, fields: {style: 'Warm'}};

  const fakeFetch = async (_url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    if (method === 'GET') {
      await fetchGate.promise;
      if (getShouldFail) return {ok: false, status: 500, json: async () => ({ok: false, error: 'Load boom'})};
      return {ok: true, status: 200, json: async () => ({ok: true, presets: [workspacePreset]})};
    }
    if (method === 'POST') {
      await saveGate.promise;
      return {ok: true, status: 200, json: async () => ({ok: true, preset: workspacePreset})};
    }
    if (method === 'DELETE') {
      return {ok: false, status: 500, json: async () => ({ok: false, error: 'Delete boom'})};
    }
    throw new Error(`unexpected ${method}`);
  };

  const clip = {id: 'b1', frames: 107, prompt: 'Warm tungsten light.', seed: 1, cut: true, prompt_spec: {version: 1, style: 'Warm tungsten', shots: [{index: 1, main_action: 'Walks'}]}};
  const editor = {
    state: {version: 1, prompt: '', boxes: [clip]},
    selected: 0,
    readOnly: [],
    video: () => clip,
    box: () => clip,
    host: {promptPresetFetch: fakeFetch, context: () => 39, tags: () => [], connected: () => ({refmods: [], images: [], audios: []})},
    commit: () => {},
    typed: () => {},
  };

  const presetsBar = new PromptPresetsBar(editor);
  presetsBar.render();
  const bar = presetsBar.els;
  presetsBar._scope = 'workspace';
  presetsBar.open('browse');

  // 1. Only ONE role="status" live region inside popover while loading
  const statusRegions = findAll(bar.popover, (n) => n.getAttribute?.('role') === 'status' && !n.hidden && n.textContent.includes('Loading moodboards'));
  assert.equal(statusRegions.length, 1, 'Loading moodboards… must only have one live region');

  // Let initial GET fail -> browse error with Retry
  fetchGate.resolve();
  await flush();
  await flush();
  assert.ok(buttonNamed(bar.statusEl, 'Retry'));

  // 2. Switching to Save mode hides browse error in bar.statusEl
  presetsBar._mode = 'save';
  presetsBar._renderPopover();
  assert.equal(bar.statusEl.hidden, true, 'browse error must not appear in save mode');

  // 3. Background _renderPopover() while savePreset() is in flight must NOT re-enable confirmSaveBtn
  bar.titleInput.value = 'My Look';
  const savePromise = presetsBar.savePreset();
  assert.equal(bar.confirmSaveBtn.disabled, true);
  presetsBar._renderPopover();
  assert.equal(bar.confirmSaveBtn.disabled, true, 'background re-render must keep confirmSaveBtn disabled during save');
  saveGate.resolve();
  await savePromise;

  // 4. Delete error while _presetsResource.status === 'error' renders role="alert" WITHOUT a load Retry button
  assert.equal(presetsBar._presetsResource.status, 'error');
  await presetsBar.deletePreset(workspacePreset);
  assert.equal(bar.statusEl.hidden, false);
  assert.equal(bar.statusEl.querySelector('.h3c-async-status-text')?.getAttribute('role'), 'alert');
  assert.throws(() => buttonNamed(bar.statusEl, 'Retry'), /no Retry button/);

  // 5. destroy() resets _presetsResource and _loading
  presetsBar._loading = true;
  presetsBar.destroy();
  assert.equal(presetsBar._loading, false);
  assert.equal(presetsBar._presetsResource.status, 'idle');
  assert.equal(presetsBar._presetsResource.destroyed, true);
});

test('PromptPresetsBar._applyPresetWithMedia aborts stale media commits on clip switch, bulk selection change, state swap, readOnly, unready drafts, or newer apply', async () => {
  const makeMediaPreset = (id, title, style, loraName) => ({
    id,
    title,
    category: 'look',
    builtin: false,
    fields: {style},
    style_images: [{filename: `${id}.png`, title, slot_hint: 'image17'}],
    clip_loras: [{name: loraName, strength_model: 0.8, enabled: true}],
  });

  const makeHarness = ({bulk = false} = {}) => {
    const clip1 = {id: 'b1', frames: 48, prompt: 'Original clip 1.', seed: 1, cut: true};
    const clip2 = {id: 'b2', frames: 48, prompt: 'Original clip 2.', seed: 2, cut: true};
    const clip3 = {id: 'b3', frames: 48, prompt: 'Original clip 3.', seed: 3, cut: true};
    const pendingApplies = [];
    let activeClip = clip1;
    let draftsReady = true;
    let commits = 0;

    const fakeFetch = async (url, init = {}) => {
      if ((init.method || 'GET').toUpperCase() === 'POST' && url === '/h3c/prompt-presets/apply') {
        const body = JSON.parse(init.body);
        const gate = deferred();
        pendingApplies.push({gate, presetId: body.preset_id});
        return await gate.promise;
      }
      return {ok: true, status: 200, json: async () => ({ok: true, presets: []})};
    };

    const editor = {
      state: {version: 1, prompt: '', pictures: [], boxes: [clip1, clip2, clip3]},
      selected: 0,
      selectedIds: new Set(['b1', 'b2']),
      readOnly: [],
      rawPrompt: true,
      video: () => activeClip,
      box: () => activeClip,
      promptDraftsReady: () => draftsReady,
      host: {promptPresetFetch: fakeFetch, undoStep: () => {}},
      commit: () => { commits += 1; },
      pictures: {render: () => {}},
    };
    const bar = new PromptPresetsBar(editor, {bulk});
    bar.render();

    const resolveApply = (idx, preset, slot = 'image17') => {
      pendingApplies[idx].gate.resolve({
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          preset,
          pictures: [{slot, title: preset.title, file: {filename: `${preset.id}.png`, type: 'input'}}],
          slot_remap: {image17: slot},
          clip_loras: preset.clip_loras,
        }),
      });
    };

    return {
      bar, editor, clip1, clip2, clip3, pendingApplies, resolveApply,
      setActiveClip: (c) => { activeClip = c; },
      setDraftsReady: (v) => { draftsReady = v; },
      getCommits: () => commits,
    };
  };

  const presetA = makeMediaPreset('mb_a', 'Mood A', '35mm neon', 'neon.safetensors');
  const presetB = makeMediaPreset('mb_b', 'Mood B', '65mm daylight', 'daylight.safetensors');

  // 1. Switching active clip mid-request aborts commit and displays status notice
  {
    const h = makeHarness();
    const p = h.bar.applyPreset(presetA);
    h.setActiveClip(h.clip2);
    h.resolveApply(0, presetA);
    assert.equal(await p, false);
    assert.equal(h.getCommits(), 0);
    assert.deepEqual(h.editor.state.pictures, []);
    assert.equal(h.clip1.prompt, 'Original clip 1.');
    assert.equal(h.clip2.prompt, 'Original clip 2.');
    assert.equal(h.clip2.lora_overrides, undefined);
    assert.equal(h.bar.els.warningEl.hidden, false);
    assert.match(h.bar.els.warningEl.textContent, /active clip changed/i);
    h.bar.destroy();
  }

  // 2. Changing bulk selection mid-request aborts commit and displays status notice
  {
    const h = makeHarness({bulk: true});
    const p = h.bar.applyPreset(presetA);
    h.editor.selectedIds = new Set(['b2', 'b3']);
    h.resolveApply(0, presetA);
    assert.equal(await p, false);
    assert.equal(h.getCommits(), 0);
    assert.deepEqual(h.editor.state.pictures, []);
    assert.equal(h.clip1.lora_overrides, undefined);
    assert.equal(h.clip3.lora_overrides, undefined);
    assert.equal(h.bar.els.warningEl.hidden, false);
    assert.match(h.bar.els.warningEl.textContent, /selection changed/i);
    h.bar.destroy();
  }

  // 3. Replacing editor.state mid-request aborts commit and displays status notice
  {
    const h = makeHarness();
    const p = h.bar.applyPreset(presetA);
    h.editor.state = {version: 1, prompt: '', pictures: [], boxes: [h.clip1]};
    h.resolveApply(0, presetA);
    assert.equal(await p, false);
    assert.equal(h.getCommits(), 0);
    assert.deepEqual(h.editor.state.pictures, []);
    assert.match(h.bar.els.warningEl.textContent, /timeline changed/i);
    h.bar.destroy();
  }

  // 4. Entering read-only mode mid-request aborts commit and displays status notice
  {
    const h = makeHarness();
    const p = h.bar.applyPreset(presetA);
    h.editor.readOnly = ['future-feature-1'];
    h.resolveApply(0, presetA);
    assert.equal(await p, false);
    assert.equal(h.getCommits(), 0);
    assert.deepEqual(h.editor.state.pictures, []);
    assert.match(h.bar.els.warningEl.textContent, /read-only/i);
    h.bar.destroy();
  }

  // 5. promptDraftsReady() becoming false mid-request aborts commit and displays status notice
  {
    const h = makeHarness();
    const p = h.bar.applyPreset(presetA);
    h.setDraftsReady(false);
    h.resolveApply(0, presetA);
    assert.equal(await p, false);
    assert.equal(h.getCommits(), 0);
    assert.deepEqual(h.editor.state.pictures, []);
    assert.match(h.bar.els.warningEl.textContent, /unsaved prompt drafts/i);
    h.bar.destroy();
  }

  // 6. Starting a newer apply while an earlier one is pending supersedes the older request
  {
    const h = makeHarness();
    const pOld = h.bar.applyPreset(presetA);
    const pNew = h.bar.applyPreset(presetB);
    h.resolveApply(1, presetB, 'image18');
    assert.equal(await pNew, true);
    assert.equal(h.editor.state.pictures.length, 1);
    assert.equal(h.editor.state.pictures[0].slot, 'image18');
    assert.match(h.clip1.prompt, /65mm daylight/);
    assert.equal(h.clip1.lora_overrides[0].name, 'daylight.safetensors');

    h.resolveApply(0, presetA, 'image17');
    assert.equal(await pOld, false);
    assert.equal(h.editor.state.pictures.length, 1);
    assert.equal(h.editor.state.pictures[0].slot, 'image18');
    assert.equal(h.clip1.lora_overrides[0].name, 'daylight.safetensors');
    h.bar.destroy();
  }

  // 7. Synchronous text-only applyPreset superseding an in-flight media apply resets _applying (both ok=true and ok=false)
  {
    const textOnlyPreset = {
      id: 'mb_text',
      title: 'Text Only Look',
      category: 'look',
      builtin: false,
      fields: {style: 'Clean monochrome ink'},
    };
    const h = makeHarness();
    h.bar._presets = [presetA, textOnlyPreset];
    h.bar.open('browse');
    const pMedia = h.bar.applyPreset(presetA);
    assert.equal(h.bar._applying, true);

    const syncOk = h.bar.applyPreset(textOnlyPreset);
    assert.equal(syncOk, true);
    assert.equal(h.bar._applying, false, 'synchronous apply must clear _applying');

    h.resolveApply(0, presetA, 'image17');
    assert.equal(await pMedia, false);
    assert.equal(h.bar._applying, false);
    h.bar.open('browse');
    const applyBtns = findAll(h.bar.els.listEl, (n) => n.tagName === 'BUTTON' && /^Apply/.test(n.textContent));
    assert.ok(applyBtns.length >= 2);
    assert.ok(applyBtns.every(btn => !btn.disabled), 'Apply buttons must be re-enabled after synchronous supersede');

    // Also when synchronous apply returns ok=false while popover stays open
    h.editor.applyPrompt = () => false;
    const pMedia2 = h.bar.applyPreset(presetA);
    assert.equal(h.bar._applying, true);
    const applyBtnsBusy = findAll(h.bar.els.listEl, (n) => n.tagName === 'BUTTON' && /^Apply/.test(n.textContent));
    assert.ok(applyBtnsBusy.every(btn => btn.disabled), 'Apply buttons should disable while media apply is in flight');

    const syncFail = h.bar.applyPreset(textOnlyPreset);
    assert.equal(syncFail, false);
    assert.equal(h.bar._applying, false, 'failed synchronous supersede must still clear _applying');
    const applyBtnsRecovered = findAll(h.bar.els.listEl, (n) => n.tagName === 'BUTTON' && /^Apply/.test(n.textContent));
    assert.ok(applyBtnsRecovered.every(btn => !btn.disabled), 'Apply buttons must re-enable immediately when open');

    h.resolveApply(1, presetA, 'image17');
    assert.equal(await pMedia2, false);
    h.bar.destroy();
  }

  // 8. Stale rejection after clip switch is ignored without showing an error in the popover
  {
    const h = makeHarness();
    h.bar._presets = [presetA];
    h.bar.open('browse');
    const p = h.bar.applyPreset(presetA);
    h.setActiveClip(h.clip2);
    h.pendingApplies[0].gate.reject(new Error('500 Internal Server Error'));
    assert.equal(await p, false);
    assert.equal(h.bar._error, '');
    assert.equal(h.bar._errorKind, null);
    h.bar.destroy();
  }

  // 9. editPreset() and open('edit') refuse presets currently being deleted
  {
    const h = makeHarness();
    h.bar._presets = [presetA];
    h.bar._deletingIds.add(presetA.id);
    h.bar.editPreset(presetA);
    assert.equal(h.bar._open, false);
    assert.equal(h.bar._editingPresetId, null);
    h.bar.open('edit', {preset: presetA});
    assert.equal(h.bar._open, false);
    assert.equal(h.bar._editingPresetId, null);
    h.bar.destroy();
  }
});

const {createAsyncLock} = await import('../../web/h3c_async.mjs');
const {TimelineFace} = await import('../../web/h3c_timeline_face.mjs');

function makeRenderBatchStudioHarness() {
  const studio = new Studio();
  document.body.append(studio.root);
  studio.root.hidden = false;
  let currentBatch = {id: 'b1', state: 'running', pause_requested: false};
  let currentWatch = {running: true, turn: false, step: 2, total: 8, remaining: 1, preview: null, failure: null};
  let dismissedBatch = 0;
  let dismissedClip = 0;
  const calls = {pause: 0, resume: 0, skip: 0, stop: [], retry: 0, cont: 0};
  const gates = {pause: null, resume: null, skip: null, stop: null, retry: null, cont: null};
  const errors = {pause: null, resume: null, skip: null, stop: null, retry: null, cont: null};

  const host = {
    feedMessage: null,
    feedNote: null,
    editor: {
      host: {projectAttached: false},
      state: {version: 1, boxes: [{id: 'c1', frames: 48, prompt: 'One'}]},
      selected: 0,
      readOnly: [],
      fullLink: Object.assign(document.createElement('a'), {hidden: true}),
      fullDownloadLink: Object.assign(document.createElement('a'), {download: ''}),
      box: () => ({id: 'c1', frames: 48, prompt: 'One'}),
      statusOf: () => null,
      bridgeStatusOf: () => null,
      pickedLayer: () => null,
      pickedLabel: () => '',
      renderHint: () => {},
      renderTrack: () => {},
      renderPanelInfo: () => {},
      setLaneView: () => {},
      setPlayhead: () => {},
    },
    watch: () => currentWatch,
    batchState: () => currentBatch,
    batchActive: () => currentBatch?.state === 'running',
    progress: () => (host.feedMessage ? `Batch running · ${host.feedMessage}` : 'Batch running (1/3)'),
    runningBox: () => 1,
    runningBridge: () => null,
    runningLayer: () => null,
    title: () => 'Batch Lock Test',
    titleOf: () => '',
    nodeTypeOf: () => '',
    stillBatch: () => null,
    dismissBatchNotice: () => { dismissedBatch += 1; },
    dismissSingleClipFailure: () => { dismissedClip += 1; },
    pauseBatch: async () => {
      calls.pause += 1;
      if (gates.pause) await gates.pause.promise;
      if (errors.pause) {
        host.feedMessage = `Could not pause batch: ${errors.pause.message}`;
        throw errors.pause;
      }
      currentBatch = {...currentBatch, pause_requested: true};
    },
    resumeBatch: async (opts) => {
      const isSkip = Boolean(opts?.skipFailed);
      if (isSkip) calls.skip += 1;
      else calls.resume += 1;
      const g = isSkip ? gates.skip : gates.resume;
      if (g) await g.promise;
      const err = isSkip ? errors.skip : errors.resume;
      if (err) {
        host.feedMessage = `Could not ${isSkip ? 'skip failed step' : 'resume batch'}: ${err.message}`;
        throw err;
      }
      currentBatch = {id: 'b1', state: 'running', pause_requested: false};
    },
    stop: async (opts) => {
      calls.stop.push(opts ?? null);
      if (gates.stop) await gates.stop.promise;
      if (errors.stop) {
        host.feedMessage = `Could not stop render: ${errors.stop.message}`;
        throw errors.stop;
      }
    },
    retryFailedBatch: async () => {
      calls.retry += 1;
      if (gates.retry) await gates.retry.promise;
      if (errors.retry) {
        host.feedMessage = `Could not retry batch: ${errors.retry.message}`;
        throw errors.retry;
      }
    },
    continueRemainingBatch: async () => {
      calls.cont += 1;
      if (gates.cont) await gates.cont.promise;
      if (errors.cont) {
        host.feedMessage = `Could not continue batch: ${errors.cont.message}`;
        throw errors.cont;
      }
    },
  };
  studio.host = host;
  const cleanup = () => {
    studio._clearProgressTick?.();
    if (studio._saveLayoutTimer != null) {
      clearTimeout(studio._saveLayoutTimer);
      studio._saveLayoutTimer = null;
    }
    studio._pauseSyncNoticeTimer?.();
    studio._pauseUndoToastTimer?.();
    studio._pauseStatusToastTimer?.();
    studio._pauseActivityTimer?.();
    if (studio._wheelZoomRaf && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(studio._wheelZoomRaf);
      studio._wheelZoomRaf = 0;
    }
    studio._stageMaskResizeObserver?.disconnect?.();
    studio._stageMaskResizeObserver = null;
    studio._unbindRenderBatchLock?.();
    studio._unbindRenderBatchLock = null;
    studio.root.hidden = true;
    studio.host = null;
    studio.root.remove();
  };
  return {
    studio,
    host,
    calls,
    gates,
    errors,
    cleanup,
    setBatch(next) { currentBatch = next; },
    setWatch(next) { currentWatch = next; },
    get dismissedBatch() { return dismissedBatch; },
    get dismissedClip() { return dismissedClip; },
  };
}

test('Studio render batch and stop buttons share _renderBatchLock, deduplicate rapid clicks, preserve busy state across progress ticks, and restore focus/WCAG labels', async (t) => {
  const h = makeRenderBatchStudioHarness();
  t.after(() => h.cleanup());
  const {studio, calls, gates} = h;
  const allLockedButtons = [
    studio.stopButton,
    studio.livePipStopBtn,
    studio.pauseButton,
    studio.resumeButton,
    studio.skipStepButton,
    studio.cancelBatchButton,
    studio.retryBatchButton,
    studio.continueBatchButton,
  ];

  // Make buttons visible and test Pause + progress ticks + pause_requested reconciliation
  studio.refreshProgress();
  studio._livePipPinned = true;
  studio._syncLivePip(h.host.watch());
  assert.equal(studio.pauseButton.hidden, false);
  assert.equal(studio.stopButton.hidden, false);
  assert.equal(studio.livePipStopBtn.hidden, false);

  // Add an explicit aria-label to verify WCAG 2.2 SC 2.5.3 label-in-name sync while busy
  studio.pauseButton.setAttribute('aria-label', 'Pause batch');
  studio.pauseButton.focus();

  gates.pause = deferred();
  studio.pauseButton.click();
  studio.pauseButton.click();
  studio.stopButton.click();
  studio.livePipStopBtn.click();
  await flush();

  assert.equal(calls.pause, 1, 'rapid double-click on Pause fires only one host.pauseBatch request');
  assert.equal(calls.stop.length, 0, 'sibling Stop and livePipStopBtn are blocked while Pause is in flight');
  assert.equal(studio.pauseButton.textContent, 'Pausing…');
  assert.equal(studio.pauseButton.getAttribute('aria-busy'), 'true');
  assert.equal(studio.pauseButton.getAttribute('aria-label'), 'Pausing…', 'aria-label tracks busyLabel per WCAG 2.2 SC 2.5.3');
  for (const btn of allLockedButtons) {
    assert.equal(btn.disabled, true, `${btn.className} must be disabled while _renderBatchLock is busy`);
  }

  // Incoming progress tick and _syncLivePip while locked must NOT overwrite busy label or re-enable buttons
  studio.refreshProgress();
  studio._syncLivePip(h.host.watch());
  assert.equal(studio.pauseButton.textContent, 'Pausing…');
  assert.equal(studio.pauseButton.disabled, true);
  assert.equal(studio.stopButton.disabled, true);
  assert.equal(studio.livePipStopBtn.disabled, true);

  // Resolve pause -> host now sets pause_requested: true, so pauseButton stays disabled with Pausing… while siblings re-enable
  gates.pause.resolve();
  await flush();
  await flush();
  assert.equal(studio.pauseButton.getAttribute('aria-busy'), null);
  assert.equal(studio.pauseButton.getAttribute('aria-label'), 'Pause batch', 'aria-label restored after settle');
  assert.equal(studio.pauseButton.disabled, true, 'pauseButton stays disabled when pause_requested is true');
  assert.equal(studio.pauseButton.textContent, 'Pausing…');
  assert.equal(studio.stopButton.disabled, false);
  assert.equal(studio.livePipStopBtn.disabled, false);

  // Test livePipStopBtn double-click + _syncLivePip preservation + focus restoration
  gates.stop = deferred();
  studio.livePipStopBtn.focus();
  studio.livePipStopBtn.click();
  studio.livePipStopBtn.click();
  studio.stopButton.click();
  await flush();

  assert.equal(calls.stop.length, 1, 'rapid double-click on livePipStopBtn fires only one host.stop request');
  assert.equal(studio.livePipStopBtn.textContent, 'Stopping…');
  assert.equal(studio.livePipStopBtn.getAttribute('aria-busy'), 'true');
  assert.equal(studio.stopButton.disabled, true);
  studio._syncLivePip(h.host.watch());
  assert.equal(studio.livePipStopBtn.textContent, 'Stopping…');
  assert.equal(studio.livePipStopBtn.disabled, true);
  document.activeElement = document.body;
  gates.stop.resolve();
  await flush();
  await flush();
  assert.equal(studio.livePipStopBtn.textContent, 'Stop');
  assert.equal(studio.livePipStopBtn.disabled, false);
  assert.equal(document.activeElement, studio.livePipStopBtn, 'focus restored to livePipStopBtn on re-enable');

  // Test Resume, Skip step, Cancel batch, Retry failed, Continue remaining busy labels + dismiss buttons stay unlocked
  const cases = [
    {
      name: 'resume',
      setup: () => h.setBatch({id: 'b1', state: 'paused', pause_reason: 'step_failed'}),
      btn: studio.resumeButton,
      busyLabel: 'Resuming…',
      gateKey: 'resume',
      count: () => calls.resume,
    },
    {
      name: 'skip',
      setup: () => h.setBatch({id: 'b1', state: 'paused', pause_reason: 'step_failed'}),
      btn: studio.skipStepButton,
      busyLabel: 'Skipping…',
      gateKey: 'skip',
      count: () => calls.skip,
    },
    {
      name: 'cancel',
      setup: () => h.setBatch({id: 'b1', state: 'paused', pause_reason: 'step_failed'}),
      btn: studio.cancelBatchButton,
      busyLabel: 'Cancelling…',
      gateKey: 'stop',
      count: () => calls.stop.length,
    },
    {
      name: 'retry',
      setup: () => h.setBatch({id: 'b1', state: 'failed', error: {code: 'execution_error', message: 'OOM'}}),
      btn: studio.retryBatchButton,
      busyLabel: 'Retrying…',
      gateKey: 'retry',
      count: () => calls.retry,
    },
    {
      name: 'continue',
      setup: () => h.setBatch({id: 'b1', state: 'failed', error: {code: 'execution_error', message: 'OOM'}}),
      btn: studio.continueBatchButton,
      busyLabel: 'Continuing…',
      gateKey: 'cont',
      count: () => calls.cont,
    },
  ];

  for (const c of cases) {
    c.setup();
    studio.refreshProgress();
    const beforeCount = c.count();
    gates[c.gateKey] = deferred();
    c.btn.click();
    c.btn.click();
    await flush();
    assert.equal(c.count(), beforeCount + 1, `${c.name}: double-click fires once`);
    assert.equal(c.btn.textContent, c.busyLabel, `${c.name}: busy label`);
    assert.equal(c.btn.getAttribute('aria-busy'), 'true', `${c.name}: aria-busy`);
    // Progress tick mid-flight must not overwrite busy label or clear disabled
    studio.refreshProgress();
    assert.equal(c.btn.textContent, c.busyLabel, `${c.name}: busy label survives progress tick`);
    assert.equal(c.btn.disabled, true, `${c.name}: disabled survives progress tick`);
    // Dismiss buttons remain unlocked and synchronous while batch lock is busy
    assert.equal(studio.dismissBatchButton.disabled, false);
    assert.equal(studio.dismissClipButton.disabled, false);
    gates[c.gateKey].resolve();
    gates[c.gateKey] = null;
    await flush();
    await flush();
  }

  studio.dismissBatchButton.click();
  studio.dismissClipButton.click();
  assert.equal(h.dismissedBatch, 1);
  assert.equal(h.dismissedClip, 1);
});

test('Studio routes failed batch and stop actions to assertive errorToast with Download diagnostics and clears duplicate feedMessage', async (t) => {
  const h = makeRenderBatchStudioHarness();
  t.after(() => h.cleanup());
  const {studio, host, errors} = h;

  const failureCases = [
    {
      setup: () => h.setBatch({id: 'b1', state: 'running', pause_requested: false}),
      btn: studio.pauseButton,
      errKey: 'pause',
      errMsg: 'Server busy pausing',
      expectedPrefix: 'Could not pause batch',
    },
    {
      setup: () => h.setBatch({id: 'b1', state: 'paused', pause_reason: 'step_failed'}),
      btn: studio.resumeButton,
      errKey: 'resume',
      errMsg: 'Queue unavailable',
      expectedPrefix: 'Could not resume batch',
    },
    {
      setup: () => h.setBatch({id: 'b1', state: 'paused', pause_reason: 'step_failed'}),
      btn: studio.skipStepButton,
      errKey: 'skip',
      errMsg: 'Cannot skip step',
      expectedPrefix: 'Could not skip failed step',
    },
    {
      setup: () => h.setBatch({id: 'b1', state: 'paused', pause_reason: 'step_failed'}),
      btn: studio.cancelBatchButton,
      errKey: 'stop',
      errMsg: 'Cancel endpoint 500',
      expectedPrefix: 'Could not cancel batch',
    },
    {
      setup: () => h.setBatch({id: 'b1', state: 'running', pause_requested: false}),
      btn: studio.stopButton,
      errKey: 'stop',
      errMsg: 'Interrupt failed',
      expectedPrefix: 'Could not stop render',
    },
    {
      setup: () => {
        h.setBatch({id: 'b1', state: 'running', pause_requested: false});
        studio._livePipPinned = true;
        studio._syncLivePip(host.watch());
      },
      btn: studio.livePipStopBtn,
      errKey: 'stop',
      errMsg: 'PiP stop failed',
      expectedPrefix: 'Could not stop render',
    },
    {
      setup: () => h.setBatch({id: 'b1', state: 'failed', error: {code: 'execution_error', message: 'OOM'}}),
      btn: studio.retryBatchButton,
      errKey: 'retry',
      errMsg: 'Retry failed on host',
      expectedPrefix: 'Could not retry batch',
    },
    {
      setup: () => h.setBatch({id: 'b1', state: 'failed', error: {code: 'execution_error', message: 'OOM'}}),
      btn: studio.continueBatchButton,
      errKey: 'cont',
      errMsg: 'Preflight failed',
      expectedPrefix: 'Could not continue batch',
    },
  ];

  for (const fc of failureCases) {
    fc.setup();
    studio.refreshProgress();
    errors[fc.errKey] = new Error(fc.errMsg);
    fc.btn.click();
    await flush();
    await flush();

    assert.equal(studio.errorToast.hidden, false, `${fc.expectedPrefix}: errorToast opens`);
    assert.equal(studio.errorToast.getAttribute('role'), 'alert');
    assert.match(studio.errorToastText.textContent, new RegExp(`${fc.expectedPrefix}:.*${fc.errMsg}`));
    assert.ok(studio.errorToastDiagnosticsBtn && !studio.errorToastDiagnosticsBtn.hidden);
    assert.equal(host.feedMessage, null, `${fc.expectedPrefix}: duplicate host.feedMessage cleared`);
    errors[fc.errKey] = null;
  }

  // Starting a new action clears the prior error notice immediately
  assert.equal(studio.errorToast.hidden, false);
  h.setBatch({id: 'b1', state: 'running', pause_requested: false});
  studio.refreshProgress();
  h.gates.pause = deferred();
  studio.pauseButton.click();
  await flush();
  assert.equal(studio.errorToast.hidden, true, 'prior errorToast cleared before next action starts');
  h.gates.pause.resolve();
  await flush();
  await flush();
});

test('TimelineFace guards all seven batch/stop buttons with shared lock, preserves busy state across update(), and routes errors to Studio or progressEl alert', async () => {
  const editor = {
    state: {version: 1, boxes: [{id: 'c1', frames: 48, prompt: 'One'}]},
    selected: 0,
    box: () => ({id: 'c1', frames: 48, prompt: 'One'}),
    boxRenderButton: {disabled: false},
    seedInput: {validationMessage: ''},
    host: {projectAttached: false, batchActive: () => false},
  };

  let pauseGate = null;
  let pauseErr = null;
  let resumeErr = null;
  const counts = {pause: 0, resume: 0, stop: 0, retry: 0, cont: 0, dismiss: 0};
  const studioErrors = [];
  let studioOpen = false;

  const face = new TimelineFace({
    editor,
    open() {},
    renderNext() {},
    renderAll() {},
    pauseBatch: async () => {
      counts.pause += 1;
      if (pauseGate) await pauseGate.promise;
      if (pauseErr) throw pauseErr;
    },
    resumeBatch: async () => {
      counts.resume += 1;
      if (resumeErr) throw resumeErr;
    },
    stopBatch: async () => { counts.stop += 1; },
    retryFailedBatch: async () => { counts.retry += 1; },
    continueRemainingBatch: async () => { counts.cont += 1; },
    dismissBatchNotice: () => { counts.dismiss += 1; },
    onBatchError: (prefix, error) => {
      if (!studioOpen) return false;
      studioErrors.push({prefix, error});
      return true;
    },
  });

  const activeUpdate = {
    summary: '1 clip',
    progress: 'Running (1/3)',
    allLabel: '▶ Render',
    canRender: false,
    batchState: {id: 'b1', state: 'running', pause_requested: false},
    directRunning: false,
  };
  face.update(activeUpdate);

  // 1. Rapid double-click on Pause fires once, locks siblings, and survives face.update() ticks
  pauseGate = deferred();
  face.pauseButton.click();
  face.pauseButton.click();
  face.stopButton.click();
  await flush();

  assert.equal(counts.pause, 1);
  assert.equal(counts.stop, 0);
  assert.equal(face.pauseButton.textContent, 'Pausing…');
  assert.equal(face.pauseButton.getAttribute('aria-busy'), 'true');
  assert.equal(face.pauseButton.disabled, true);
  assert.equal(face.stopButton.disabled, true);
  assert.equal(face.dismissBatchButton.disabled, false, 'dismissBatchButton stays unlocked');

  face.update(activeUpdate);
  assert.equal(face.pauseButton.textContent, 'Pausing…', 'update() must not overwrite busy label');
  assert.equal(face.pauseButton.disabled, true, 'update() must not re-enable locked pauseButton');
  assert.equal(face.stopButton.disabled, true, 'update() must not re-enable locked sibling stopButton');

  pauseGate.resolve();
  pauseGate = null;
  await flush();
  await flush();
  assert.equal(face.pauseButton.textContent, 'Pause');
  assert.equal(face.pauseButton.disabled, false);
  assert.equal(face.stopButton.disabled, false);

  // 2. Failure when Studio is closed styles progressEl with h3ct-face-error, role="alert", aria-live="assertive",
  // and survives subsequent same-state face.update() ticks (e.g. from syncServerBatch())
  studioOpen = false;
  pauseErr = new Error('Server timeout');
  face.pauseButton.click();
  await flush();
  await flush();

  assert.equal(studioErrors.length, 0);
  assert.equal(face.progressEl.classList.contains('h3ct-face-error'), true);
  assert.equal(face.progressEl.classList.contains('h3ct-face-warn'), false);
  assert.equal(face.progressEl.getAttribute('role'), 'alert');
  assert.equal(face.progressEl.getAttribute('aria-live'), 'assertive');
  assert.match(face.progressEl.textContent, /Could not pause batch:.*Server timeout/);

  // Incoming syncServerBatch() -> face.update() with same batch state must NOT strip the alert
  face.update(activeUpdate);
  assert.equal(face.progressEl.classList.contains('h3ct-face-error'), true, 'same-state update() preserves h3ct-face-error');
  assert.equal(face.progressEl.getAttribute('role'), 'alert', 'same-state update() preserves role="alert"');
  assert.equal(face.progressEl.getAttribute('aria-live'), 'assertive', 'same-state update() preserves aria-live="assertive"');
  assert.match(face.progressEl.textContent, /Could not pause batch:.*Server timeout/);

  // Dismissing batch notice clears the active action error and restores aria-live="polite"
  face.dismissBatchButton.click();
  assert.equal(face.progressEl.classList.contains('h3ct-face-error'), false);
  assert.equal(face.progressEl.getAttribute('role'), null);
  assert.equal(face.progressEl.getAttribute('aria-live'), 'polite');

  // Re-trigger error and verify state recovery (e.g. paused state) clears it and restores aria-live="polite"
  face.pauseButton.click();
  await flush();
  await flush();
  assert.equal(face.progressEl.getAttribute('role'), 'alert');
  assert.equal(face.progressEl.getAttribute('aria-live'), 'assertive');

  // 3. Failure when Studio is open on the same host delegates to Studio._showRecoveryError via onBatchError
  studioOpen = true;
  pauseErr = null;
  resumeErr = new Error('Worker offline');
  face.update({
    summary: '1 clip',
    progress: 'Batch paused (1/3)',
    allLabel: '▶ Render',
    canRender: false,
    batchState: {id: 'b1', state: 'paused', pause_reason: 'user_paused'},
  });
  assert.equal(face.progressEl.classList.contains('h3ct-face-error'), false, 'state recovery clears face action error');
  assert.equal(face.progressEl.getAttribute('role'), null);
  assert.equal(face.progressEl.getAttribute('aria-live'), 'polite');
  face.resumeButton.click();
  await flush();
  await flush();

  assert.equal(studioErrors.length, 1);
  assert.equal(studioErrors[0].prefix, 'Could not resume batch');
  assert.equal(studioErrors[0].error.message, 'Worker offline');
  assert.equal(face.progressEl.classList.contains('h3ct-face-error'), false, 'Studio handled the error instead of progressEl');
  assert.equal(face.progressEl.getAttribute('aria-live'), 'polite');
});

test('Studio shares per-host renderBatchLock with TimelineFace, handles lazy lock re-enabling, coordinates h3c-stop-render, and avoids misrouting errors on close/host-switch', async (t) => {
  const h = makeRenderBatchStudioHarness();
  t.after(() => h.cleanup());
  const {studio, host, calls, gates, errors} = h;
  const sharedLock = createAsyncLock();
  host.renderBatchLock = sharedLock;

  const faceEditor = {
    state: {version: 1, boxes: [{id: 'c1', frames: 48, prompt: 'One'}]},
    selected: 0,
    box: () => ({id: 'c1', frames: 48, prompt: 'One'}),
    boxRenderButton: {disabled: false},
    seedInput: {validationMessage: ''},
    host,
  };
  const face = new TimelineFace({
    editor: faceEditor,
    open() {},
    renderNext() {},
    renderAll() {},
    pauseBatch: () => host.pauseBatch(),
    resumeBatch: (opts) => host.resumeBatch(opts),
    stopBatch: (opts) => host.stop(opts),
    retryFailedBatch: () => host.retryFailedBatch(),
    continueRemainingBatch: () => host.continueRemainingBatch(),
    dismissBatchNotice: () => host.dismissBatchNotice(),
    batchLock: sharedLock,
    onBatchError: (prefix, error) => {
      if (studio.host === host && !studio.root.hidden) {
        studio._showRecoveryError(prefix, error);
        return true;
      }
      return false;
    },
  });
  host.face = face;
  const activeFaceUpdate = {
    summary: '1 clip',
    progress: 'Running (1/3)',
    allLabel: '▶ Render',
    canRender: false,
    batchState: {id: 'b1', state: 'running', pause_requested: false},
    directRunning: false,
  };
  face.update(activeFaceUpdate);
  studio.refreshProgress();
  studio._livePipPinned = true;
  studio._syncLivePip(host.watch());

  // 1. Shared lock: clicking TimelineFace pause disables Studio buttons and blocks Studio clicks
  gates.pause = deferred();
  face.pauseButton.click();
  studio.stopButton.click();
  await flush();

  assert.equal(calls.pause, 1);
  assert.equal(calls.stop.length, 0, 'Studio stopButton is blocked while TimelineFace holds shared host lock');
  assert.equal(studio.stopButton.disabled, true);
  assert.equal(studio.livePipStopBtn.disabled, true);
  assert.equal(studio.pauseButton.disabled, true);

  gates.pause.resolve();
  gates.pause = null;
  await flush();
  await flush();
  assert.equal(studio.stopButton.disabled, false);
  assert.equal(studio.livePipStopBtn.disabled, false);

  // 2. Shared lock + h3c-stop-render coordination: rapid h3c-stop-render fires once and locks TimelineFace
  h.setBatch({id: 'b1', state: 'running', pause_requested: false});
  face.update(activeFaceUpdate);
  studio.refreshProgress();
  gates.stop = deferred();
  studio.root.dispatchEvent(new CustomEvent('h3c-stop-render', {bubbles: true, cancelable: true}));
  studio.root.dispatchEvent(new CustomEvent('h3c-stop-render', {bubbles: true, cancelable: true}));
  face.pauseButton.click();
  await flush();

  assert.equal(calls.stop.length, 1, 'rapid h3c-stop-render events fire only one host.stop');
  assert.equal(calls.pause, 1, 'TimelineFace pauseButton is blocked while h3c-stop-render holds shared lock');
  assert.equal(studio.stopButton.textContent, 'Stopping…');
  assert.equal(studio.stopButton.getAttribute('aria-busy'), 'true');
  assert.equal(face.pauseButton.disabled, true);
  assert.equal(face.stopButton.disabled, true);

  gates.stop.resolve();
  gates.stop = null;
  await flush();
  await flush();
  assert.equal(studio.stopButton.textContent, 'Stop');
  assert.equal(studio.stopButton.disabled, false);
  assert.equal(face.pauseButton.disabled, false);

  // 3. Mid-flight Studio close: error must NOT open hidden errorToast or wipe actionHost.feedMessage,
  // and must forward to actionHost.face._showActionError
  gates.pause = deferred();
  errors.pause = new Error('Close mid-flight');
  studio.pauseButton.click();
  await flush();
  studio.root.hidden = true;
  gates.pause.resolve();
  gates.pause = null;
  await flush();
  await flush();

  assert.equal(studio.errorToast.hidden, true, 'hidden Studio must not open errorToast');
  assert.match(host.feedMessage ?? '', /Close mid-flight/, 'actionHost.feedMessage must remain intact when Studio closed mid-flight');
  assert.equal(face.progressEl.classList.contains('h3ct-face-error'), true, 'error forwarded to actionHost.face');
  assert.equal(face.progressEl.getAttribute('role'), 'alert');
  assert.equal(face.progressEl.getAttribute('aria-live'), 'assertive');
  assert.match(face.progressEl.textContent, /Could not pause batch:.*Close mid-flight/);

  // 4. Mid-flight host switch: error must NOT misroute to new host's Studio toast or wipe actionHost.feedMessage
  errors.pause = null;
  host.feedMessage = null;
  face.clearActionError();
  studio.root.hidden = false;
  h.setBatch({id: 'b1', state: 'running', pause_requested: false});
  studio.refreshProgress();
  gates.pause = deferred();
  errors.pause = new Error('Switched host mid-flight');
  studio.pauseButton.click();
  await flush();
  const otherHost = {...host, renderBatchLock: createAsyncLock(), feedMessage: null, face: null};
  studio.host = otherHost;
  gates.pause.resolve();
  gates.pause = null;
  await flush();
  await flush();

  assert.equal(studio.errorToast.hidden, true, 'Studio switched to another host must not show old host errorToast');
  assert.match(host.feedMessage ?? '', /Switched host mid-flight/, 'original actionHost.feedMessage must remain intact');
  assert.equal(face.progressEl.classList.contains('h3ct-face-error'), true, 'error forwarded to original actionHost.face');
  assert.match(face.progressEl.textContent, /Could not pause batch:.*Switched host mid-flight/);

  // 5. Lazy lock path on mock host without renderBatchLock attaches busy listener and syncs two-way disabled state
  const h2 = makeRenderBatchStudioHarness();
  t.after(() => h2.cleanup());
  h2.studio._renderBatchLock = null;
  h2.studio._boundRenderBatchLock = null;
  h2.studio._unbindRenderBatchLock = null;
  h2.studio.refreshProgress();
  h2.studio._livePipPinned = true;
  h2.studio._syncLivePip(h2.host.watch());
  h2.gates.stop = deferred();
  h2.studio.stopButton.click();
  await flush();
  assert.equal(h2.studio.pauseButton.disabled, true, 'lazy lock disables siblings while busy');
  assert.equal(h2.studio.livePipStopBtn.disabled, true, 'lazy lock disables livePipStopBtn while busy');
  h2.gates.stop.resolve();
  h2.gates.stop = null;
  await flush();
  await flush();
  assert.equal(h2.studio.pauseButton.disabled, false, 'lazy lock re-enables siblings on settle');
  assert.equal(h2.studio.livePipStopBtn.disabled, false, 'lazy lock re-enables livePipStopBtn on settle');
  // Explicit two-way sync in syncProgressControls & _syncLivePip clears stale disabled flags when idle
  h2.studio.stopButton.disabled = true;
  h2.studio.livePipStopBtn.disabled = true;
  h2.studio.refreshProgress();
  h2.studio._syncLivePip(h2.host.watch());
  assert.equal(h2.studio.stopButton.disabled, false);
  assert.equal(h2.studio.livePipStopBtn.disabled, false);
});

test('Project archive export/import, checkpoint compare, and Save checkpoint prompt enforce locks, completion status, and formatUserError', async () => {
  const studio = Object.create(Studio.prototype);
  studio.root = document.createElement('div');
  document.body.append(studio.root);
  studio.projectFiles = document.createElement('div');
  studio.projectActionNote = document.createElement('p');
  studio.checkpointList = document.createElement('div');
  studio.storySavedList = document.createElement('div');
  studio.root.append(studio.projectFiles, studio.projectActionNote, studio.checkpointList);
  studio.refreshProjectTrigger = () => {};

  const exportArchiveGate = deferred();
  const compareGate = deferred();
  let exportArchiveCalls = 0;
  let saveCalls = 0;
  let compareCalls = 0;
  let importArchiveResponse = {};
  let lastPicker = null;

  const origCreate = document.createElement.bind(document);
  document.createElement = (tag, ...rest) => {
    const el = origCreate(tag, ...rest);
    if (String(tag).toLowerCase() === 'input') {
      const origClick = el.click.bind(el);
      el.click = () => { lastPicker = el; origClick(); };
    }
    return el;
  };

  try {
    studio.host = {
      project: null,
      editor: {host: {projectAttached: false}},
      title: () => 'Harbor Story',
      sequenceName: () => 'harbor',
      projectPayload: () => ({title: 'Harbor Story'}),
      applyLoadedProject: () => {},
      saved: {flush: async () => {}, cancelPending: () => {}},
      projectStore: {
        projectId: 'p1',
        loadProject: async () => ({checkpoints: [{id: 'cp1', name: 'Draft 1', boxes: 2}]}),
        saveCheckpoint: async () => { saveCalls += 1; },
        exportArchive: async () => {
          exportArchiveCalls += 1;
          await exportArchiveGate.promise;
          return {url: '/h3c/projects/p1/export-archive', filename: 'harbor.h3c-archive.zip'};
        },
        importArchive: async () => importArchiveResponse,
        loadCheckpoint: async () => {
          compareCalls += 1;
          await compareGate.promise;
          throw new Error('502 Bad Gateway');
        },
      },
    };

    await studio.refreshProjectActions();

    const saveBtn = buttonNamed(studio.projectFiles, 'Save checkpoint…');
    const dupBtn = buttonNamed(studio.projectFiles, 'Duplicate project');
    const exportArchiveBtn = buttonNamed(studio.projectFiles, 'Export archive');
    const importArchiveBtn = buttonNamed(studio.projectFiles, 'Import archive');
    const compareBtn = buttonNamed(studio.checkpointList, 'Compare…');
    const compareFileBtn = buttonNamed(studio.checkpointList, 'Compare .h3c file…');

    // 1. Save checkpoint Escape cancel restores focus and never saves
    saveBtn.focus();
    saveBtn.click();
    await flush();
    const dlg = findAll(studio.root, (n) => n.tagName === 'DIALOG' && n.classList?.contains('h3cx-prompt-dialog'))[0];
    assert.ok(dlg, 'Save checkpoint… must open accessible prompt dialog');
    dlg.dispatchEvent({type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {}});
    await flush();
    assert.equal(saveCalls, 0);
    assert.equal(document.activeElement, saveBtn, 'Escape cancel must restore focus to Save checkpoint…');

    // 2. Export archive holds projectLock, disables siblings, and sets non-pending completion text
    exportArchiveBtn.click();
    exportArchiveBtn.click();
    await flush();
    assert.equal(exportArchiveCalls, 1);
    assert.equal(exportArchiveBtn.disabled, true);
    assert.equal(exportArchiveBtn.getAttribute('aria-busy'), 'true');
    assert.equal(exportArchiveBtn.textContent, 'Exporting…');
    assert.equal(saveBtn.disabled, true);
    assert.equal(dupBtn.disabled, true);
    assert.equal(importArchiveBtn.disabled, true);
    assert.equal(compareBtn.disabled, true);
    assert.equal(compareFileBtn.disabled, true);

    exportArchiveGate.resolve();
    await flush();
    await flush();

    assert.equal(exportArchiveBtn.disabled, false);
    assert.equal(exportArchiveBtn.getAttribute('aria-busy'), null);
    assert.equal(saveBtn.disabled, false);
    assert.equal(compareFileBtn.disabled, false);
    assert.match(studio.projectActionNote.textContent, /Exported project archive \(harbor\.h3c-archive\.zip\)\./);
    assert.doesNotMatch(studio.projectActionNote.textContent, /Exporting|…/);

    // 3. Import archive returning {} or {project: null} surfaces a clear formatted error
    for (const emptyPayload of [{}, {project: null}]) {
      studio.projectActionNote.textContent = '';
      importArchiveResponse = emptyPayload;
      lastPicker = null;
      importArchiveBtn.click();
      assert.ok(lastPicker, 'Import archive should trigger file picker');
      lastPicker.files = [{name: 'backup.h3c-archive.zip'}];
      await lastPicker.onchange();
      assert.match(studio.projectActionNote.textContent, /Could not import project archive/i);
    }

    // 4. Compare… respects projectLock, shows Loading…, and formats errors via formatUserError
    compareBtn.click();
    compareBtn.click();
    await flush();
    assert.equal(compareCalls, 1);
    assert.equal(compareBtn.disabled, true);
    assert.equal(compareBtn.getAttribute('aria-busy'), 'true');
    assert.equal(compareBtn.textContent, 'Loading…');
    assert.equal(saveBtn.disabled, true);
    assert.equal(compareFileBtn.disabled, true);

    compareGate.resolve();
    await flush();
    await flush();

    assert.equal(compareBtn.disabled, false);
    assert.equal(compareBtn.getAttribute('aria-busy'), null);
    assert.equal(compareBtn.textContent, 'Compare…');
    assert.equal(saveBtn.disabled, false);
    assert.equal(compareFileBtn.disabled, false);
    assert.match(studio.projectActionNote.textContent, /invalid response/i);
    assert.doesNotMatch(studio.projectActionNote.textContent, /502 Bad Gateway/);

    // 5. Compare .h3c file… holds projectLock during file read and formats errors via formatUserError
    lastPicker = null;
    compareFileBtn.click();
    assert.ok(lastPicker, 'Compare .h3c file… should trigger file picker');
    const fileReadGate = deferred();
    lastPicker.files = [{
      name: 'bad.h3c',
      text: async () => {
        await fileReadGate.promise;
        throw new Error('502 Bad Gateway');
      },
    }];
    const fileComparePromise = lastPicker.onchange();
    await flush();
    assert.equal(compareFileBtn.disabled, true, 'Compare .h3c file… must stay disabled while reading file');
    assert.equal(compareFileBtn.getAttribute('aria-busy'), 'true');
    assert.equal(compareFileBtn.textContent, 'Loading…');
    assert.equal(saveBtn.disabled, true, 'projectLock must disable sibling project buttons during file read');
    assert.equal(compareBtn.disabled, true);
    fileReadGate.resolve();
    await fileComparePromise;
    assert.equal(compareFileBtn.disabled, false);
    assert.equal(compareFileBtn.getAttribute('aria-busy'), null);
    assert.equal(saveBtn.disabled, false);
    assert.match(studio.projectActionNote.textContent, /invalid response/i);
    assert.doesNotMatch(studio.projectActionNote.textContent, /502 Bad Gateway/);

    // 6. Save checkpoint prompt dialog tears down on Studio.close() / refreshProjectActions() and guards stale projectId
    saveBtn.click();
    await flush();
    assert.ok(studio._savePromptDialog, 'Save checkpoint… must store dialog handle on studio._savePromptDialog');
    // Calling refreshProjectActions() tears down open save prompt dialog
    await studio.refreshProjectActions();
    await flush();
    assert.equal(studio._savePromptDialog, null, 'refreshProjectActions() must close and clear _savePromptDialog');
    assert.equal(saveCalls, 0);

    const saveBtn2 = buttonNamed(studio.projectFiles, 'Save checkpoint…');
    saveBtn2.click();
    await flush();
    assert.ok(studio._savePromptDialog);
    // Simulate projectId change before submitting prompt -> stale-project guard prevents saveCheckpoint
    studio.host.projectStore.projectId = 'p2';
    studio._savePromptDialog.input.dispatchEvent({type: 'keydown', key: 'Enter', isComposing: false, keyCode: 13, preventDefault() {}, stopPropagation() {}});
    await flush();
    await flush();
    assert.equal(studio._savePromptDialog, null);
    assert.equal(saveCalls, 0, 'stale projectId must prevent Save checkpoint after prompt resolves');

    // Simulate Studio.close() tearing down an open save prompt dialog
    studio.host.projectStore.projectId = 'p1';
    await studio.refreshProjectActions();
    const saveBtn3 = buttonNamed(studio.projectFiles, 'Save checkpoint…');
    saveBtn3.click();
    await flush();
    assert.ok(studio._savePromptDialog);
    studio.root.hidden = false;
    studio.host.history = {endGroup() {}};
    studio.closeShortcutsDialog = () => {};
    studio.closeStageOverlays = () => {};
    studio.closeHistory = () => {};
    studio.hideConflictBanner = () => {};
    studio.hidePersistenceErrorBanner = () => {};
    studio.hideModelPreflightBanner = () => {};
    studio.hideSyncNotice = () => {};
    studio.hideUndoToast = () => {};
    studio.hideStatusToast = () => {};
    studio.hideErrorNotice = () => {};
    studio.hideActivity = () => {};
    studio.snapshot = () => ({});
    studio.giveBack = () => {};
    studio.invalidateSequencePlaylist = () => {};
    studio.close();
    await flush();
    assert.equal(studio._savePromptDialog, null, 'Studio.close() must close and clear _savePromptDialog');
    assert.equal(saveCalls, 0);

    // 7. Compare… guards stale projectId and opens CheckpointDiffInspector after runAsyncAction restores focus
    studio.root.hidden = false;
    studio.host.read = () => JSON.stringify({version: 1, prompt: '', boxes: []});
    studio.host.projectStore.loadCheckpoint = async () => ({
      name: 'Draft 1',
      timeline: {version: 1, prompt: '', boxes: []},
    });
    await studio.refreshCheckpoints();
    const compareBtn2 = buttonNamed(studio.checkpointList, 'Compare…');
    compareBtn2.focus();
    const staleGate = deferred();
    studio.host.projectStore.loadCheckpoint = async () => {
      await staleGate.promise;
      return {name: 'Draft 1', timeline: {version: 1, prompt: '', boxes: []}};
    };
    const staleCompare = compareBtn2.click();
    await flush();
    studio.host.projectStore.projectId = 'p-changed';
    staleGate.resolve();
    await staleCompare;
    await flush();
    assert.equal(
      findAll(studio.root, (n) => n.tagName === 'DIALOG' && n.classList?.contains('h3ccd-dialog')).length,
      0,
      'stale projectId must prevent opening CheckpointDiffInspector',
    );

    // Non-stale Compare… opens CheckpointDiffInspector after runAsyncAction restores focus to compareBtn
    studio.host.projectStore.projectId = 'p1';
    studio.host.projectStore.loadCheckpoint = async () => ({
      name: 'Draft 1',
      timeline: {version: 1, prompt: '', boxes: []},
    });
    await studio.refreshCheckpoints();
    const compareBtn3 = buttonNamed(studio.checkpointList, 'Compare…');
    compareBtn3.focus();
    await compareBtn3.click();
    await flush();
    await flush();
    const diffDlg = findAll(studio.root, (n) => n.tagName === 'DIALOG' && n.classList?.contains('h3ccd-dialog'))[0];
    assert.ok(diffDlg, 'non-stale Compare… must open CheckpointDiffInspector');
    buttonNamed(diffDlg, 'Close').click();
    await flush();
    assert.equal(document.activeElement, compareBtn3, 'closing CheckpointDiffInspector must restore focus to Compare…');
  } finally {
    document.createElement = origCreate;
    studio.root.remove();
  }
});

test('DialoguePanel.importTranscript shares one in-flight lock across button/drop and formats errors with formatUserError', async () => {
  const readGate = deferred();
  let readCalls = 0;
  const clip = () => ({slot: 'audio4', file: {type: 'input', subfolder: '', filename: 'rec.wav'}, start: 0, duration: 5, source_start: 0});
  const editor = {
    state: {audio_clips: [clip()], boxes: [], dialogue: {version: 1, cues: []}},
    readOnly: [],
    stale: false,
    status: {},
    host: {context: () => 39, connected: () => ({audios: []})},
    commit() {},
  };

  const panel = new DialoguePanel(editor);
  panel.render(true);

  const file1 = {
    name: 'first.srt',
    type: 'application/x-subrip',
    text: async () => {
      readCalls += 1;
      await readGate.promise;
      return '1\n00:00:00,500 --> 00:00:01,500\nElena: First!\n';
    },
  };
  const file2 = {
    name: 'second.srt',
    type: 'application/x-subrip',
    text: async () => {
      readCalls += 1;
      return '1\n00:00:02,000 --> 00:00:03,000\nMarcus: Second!\n';
    },
  };

  const firstImport = panel.importTranscript(file1);
  // Drop a second subtitle while the first is still reading -> ignored
  panel.root.dispatchEvent({
    type: 'drop',
    target: panel.root,
    dataTransfer: {types: ['Files'], files: [file2]},
    preventDefault() {},
    stopPropagation() {},
  });
  await flush();

  assert.equal(readCalls, 1, 'second subtitle import must be ignored while first is in flight');
  assert.equal(panel.importButton.disabled, true);
  assert.equal(panel.importButton.getAttribute('aria-busy'), 'true');

  readGate.resolve();
  await firstImport;

  assert.equal(panel.importButton.disabled, false);
  assert.equal(panel.importButton.getAttribute('aria-busy'), null);
  assert.equal(editor.state.dialogue.cues.length, 1);
  assert.equal(editor.state.dialogue.cues[0].text, 'First!');

  // Raw technical errors are formatted through formatUserError
  await panel.importTranscript({
    name: 'network.srt',
    text: async () => { throw new Error('502 Bad Gateway'); },
  });
  assert.match(panel.message.textContent, /invalid response/i);
  assert.doesNotMatch(panel.message.textContent, /502 Bad Gateway/);

  // Removing the last audio recording mid-import keeps importButton disabled after runAsyncAction settles
  const removeClipGate = deferred();
  const pendingWithRemovedClip = panel.importTranscript({
    name: 'removed.srt',
    text: async () => {
      await removeClipGate.promise;
      return '1\n00:00:00,500 --> 00:00:01,500\nElena: Late!\n';
    },
  });
  await flush();
  assert.equal(panel.importButton.disabled, true);
  editor.state.audio_clips = [];
  panel.render(true);
  removeClipGate.resolve();
  await pendingWithRemovedClip;
  assert.equal(panel.importButton.disabled, true, 'importButton must remain disabled when last recording was removed mid-import');
});

test('AudioLanes.importText shares one in-flight lock across + Text and textLane drop and formats errors with formatUserError', async () => {
  const readGate = deferred();
  let readCalls = 0;
  const encoder = new TextEncoder();
  const trackEditor = {message: document.createElement('span')};
  const editor = {
    state: {version: 1, prompt: '', boxes: [], audio_clips: []},
    trackEditor,
    host: {
      connected: () => ({audios: []}),
      uploadWhisper: async () => {},
      undoStep: () => {},
    },
    commit() {},
    inspect() {},
  };

  const lanes = new AudioLanes(editor);
  const srtBytes = encoder.encode('1\n00:00:00,500 --> 00:00:01,500\nHello world\n').buffer;

  const file1 = {
    name: 'first.srt',
    type: 'application/x-subrip',
    arrayBuffer: async () => {
      readCalls += 1;
      await readGate.promise;
      return srtBytes;
    },
  };
  const file2 = {
    name: 'second.srt',
    type: 'application/x-subrip',
    arrayBuffer: async () => {
      readCalls += 1;
      return srtBytes;
    },
  };

  const firstImport = lanes.importText(file1);
  // Drop a second subtitle onto textLane while first is still reading -> ignored
  lanes.root.dispatchEvent({
    type: 'drop',
    target: lanes.textLane,
    dataTransfer: {types: ['Files'], files: [file2]},
    preventDefault() {},
    stopPropagation() {},
  });
  await flush();

  assert.equal(readCalls, 1, 'second textLane drop must be ignored while first importText is in flight');
  assert.equal(lanes.textButton.disabled, true);
  assert.equal(lanes.textButton.getAttribute('aria-busy'), 'true');

  readGate.resolve();
  await firstImport;

  assert.equal(lanes.textButton.disabled, false);
  assert.equal(lanes.textButton.getAttribute('aria-busy'), null);

  // Raw technical errors are formatted through formatUserError on both textMessage and trackEditor.message
  await lanes.importText({
    name: 'fail.srt',
    arrayBuffer: async () => { throw new Error('502 Bad Gateway'); },
  });
  assert.match(lanes.textMessage.textContent, /invalid response/i);
  assert.doesNotMatch(lanes.textMessage.textContent, /502 Bad Gateway/);
  assert.match(trackEditor.message.textContent, /invalid response/i);
  assert.doesNotMatch(trackEditor.message.textContent, /502 Bad Gateway/);
});
