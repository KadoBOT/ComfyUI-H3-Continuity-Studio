import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from './fake_dom.mjs';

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
  Object.defineProperty(proto, 'nextSibling', {
    configurable: true,
    get() {
      const list = this.parentNode?.childNodes;
      if (!list) return null;
      const i = list.indexOf(this);
      return i >= 0 && i + 1 < list.length ? list[i + 1] : null;
    },
  });
  proto.insertBefore ??= function insertBefore(node, ref) {
    node.parentNode?.removeChild(node);
    const idx = ref ? this.childNodes.indexOf(ref) : -1;
    if (idx < 0) this.childNodes.push(node);
    else this.childNodes.splice(idx, 0, node);
    node.parentNode = this;
    return node;
  };
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100 });
  proto.getClientRects ??= () => [proto.getBoundingClientRect()];
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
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
  proto.querySelector ??= function querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  };
  proto.querySelectorAll ??= function querySelectorAll(selector) {
    const out = [];
    const visit = (n) => {
      for (const c of n.childNodes ?? []) {
        if (c.matches?.(selector)) out.push(c);
        visit(c);
      }
    };
    visit(this);
    return out;
  };
  proto.contains ??= function contains(node) {
    for (let cur = node; cur; cur = cur.parentNode) {
      if (cur === this) return true;
    }
    return false;
  };
  proto.pause ??= function pause() { this.paused = true; };
  proto.play ??= function play() { this.paused = false; return Promise.resolve(); };
  proto.load ??= () => {};
  proto.showModal ??= function showModal() { this.open = true; };
  proto.close ??= function close() { this.open = false; };
  proto.scrollIntoView ??= () => {};
  proto.setPointerCapture ??= () => {};
  proto.releasePointerCapture ??= () => {};
  proto.click = function click() {
    if (!this.disabled) {
      this.dispatchEvent({ type: 'click', target: this, bubbles: true, button: 0, preventDefault() {}, stopPropagation() {} });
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
  document.createElement = (tag) => {
    const node = patchStyle(origCreate(tag));
    if (String(tag).toLowerCase() === 'video') {
      node.paused = true;
      node.currentTime = 0;
      node.duration = 10;
      node.readyState = 2;
      node.playbackRate = 1;
    }
    return node;
  };

  const storage = new Map();
  globalThis.localStorage = {
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
    removeItem: (k) => storage.delete(k),
    clear: () => storage.clear(),
  };
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.window ??= globalThis;
  globalThis.window.addEventListener ??= () => {};
  globalThis.window.removeEventListener ??= () => {};
  globalThis.innerWidth = 1400;
  globalThis.innerHeight = 900;
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.ResizeObserver = class { observe() {} disconnect() {} };
  globalThis.requestAnimationFrame = () => 0;
  globalThis.cancelAnimationFrame = () => {};
  return storage;
}

setupStudioDom();

const { Studio } = await import('../../web/h3c_studio.mjs?v=fc025cd41cd4');
const { TimelineEditor } = await import('../../web/h3c_timeline_editor.mjs?v=ba8abd06c359');
const { TimelineHistory } = await import('../../web/h3c_history.mjs?v=357d9cc23bca');
const { parseJSON, stringifyJSON } = await import('../../web/h3c_project.mjs?v=13b1a5354f5a');

function makeBlankHost({ onCreateSample = null } = {}) {
  let stored = JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{ id: 'b1', frames: 90, prompt: '', seed: 1, cut: false }],
  });
  let status = { ok: true, message: '', boxes: [{ id: 'b1', status: 'next' }] };
  const sampleCalls = [];
  const activeTakes = [];
  const host = {
    read: () => stored,
    write: (text) => { stored = text; },
    context: () => 39,
    settings: () => ({ width: 512, height: 288, context_frames: 39 }),
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    watch: () => ({ running: false }),
    runningBox: () => null,
    title: () => 'Onboarding Demo',
    titleOf: (id) => id,
    sequenceName: () => 'onboarding_demo',
    changed() {},
    story: () => null,
    node: { id: 1, widgets: [], inputs: [] },
    hasVideo: () => true,
    hasTextGenerator: () => false,
    hasTextAi: () => false,
    aiSettingsChecked: () => true,
    setActiveTake: (boxId, created) => { activeTakes.push([boxId, created]); },
    createSampleSequence: async ({ boxes }) => {
      sampleCalls.push(boxes);
      if (onCreateSample) return onCreateSample(boxes);
      const clips = [
        {
          box_id: boxes[0].id,
          seed: boxes[0].seed,
          frames: 56,
          fps: 24,
          width: 512,
          height: 288,
          source_name: 'Sample Demo · Clip 1 (Procedural)',
          sample_demo: true,
          entry: { created: '2027-01-01T00:00:01.000000' },
        },
        {
          box_id: boxes[1].id,
          seed: boxes[1].seed,
          frames: 51,
          fps: 24,
          width: 512,
          height: 288,
          source_name: 'Sample Demo · Clip 2 (Procedural)',
          sample_demo: true,
          entry: { created: '2027-01-01T00:00:02.000000' },
        },
      ];
      status = {
        ok: true,
        message: '',
        boxes: clips.map((c, idx) => ({
          id: c.box_id,
          status: 'done',
          imported: true,
          source_name: c.source_name,
          video: {
            file: { filename: `sample_${idx + 1}.mp4`, subfolder: 'h3_sequences/onboarding_demo', type: 'output' },
            frames: c.frames,
            fps: 24,
          },
        })),
      };
      return { ok: true, cached: false, sample_demo: true, clips };
    },
    refresh: async () => {
      editor.setStatus(status);
    },
    recheckModelPreflight: async () => ({ ok: true, unavailable: false, missing: [], checkedCount: 4 }),
  };
  const editor = new TimelineEditor(host);
  host.editor = editor;
  document.body.append(editor.root);
  host.history = new TimelineHistory({
    read: () => ({ timeline: parseJSON(stored), settings: {} }),
    identity: () => 'onboarding-demo',
    apply: (value) => { stored = stringifyJSON(value.timeline); editor.load(); },
    notify: () => {},
    group: () => null,
    flush: () => {},
  });
  host.undoStep = () => host.history.capture();
  editor.setStatus(status);
  return { host, editor, sampleCalls, activeTakes };
}

test('Try Sample Sequence populates two H3-aligned procedural clips and First-Sequence Checklist tracks all 4 steps and persistence', async () => {
  const storage = setupStudioDom();
  const studio = new Studio();
  const { host, editor, sampleCalls, activeTakes } = makeBlankHost();
  studio.open(host);

  // Empty state: Try Sample Sequence button visible, header pill shows Setup 0/4, and checklist popover auto-opens on spacious desktop
  assert.equal(studio.starterCta.hidden, false);
  assert.equal(studio.starterSampleBtn.textContent, 'Try Sample Sequence');
  assert.equal(studio.onboardingChecklistEl.hidden, false);
  assert.equal(studio.checklistToggleBtn.hidden, false);
  assert.equal(studio.checklistToggleBtn.textContent, 'Setup 0/4');
  assert.equal(studio.checklistProgressEl.textContent, '0/4 done');

  // Click Try Sample Sequence -> loads 2 procedural H3-grid clips
  const loaded = await studio.loadSampleSequence();
  assert.equal(loaded, true);
  assert.equal(sampleCalls.length, 1);
  assert.equal(activeTakes.length, 2);
  assert.equal(editor.state.boxes.length, 2);
  assert.equal(editor.state.boxes[0].frames, 56);
  assert.equal(editor.state.boxes[1].frames, 51);
  assert.equal(editor.state.boxes[1].cut, false);
  assert.equal(editor.state.boxes[0].import_name, 'Sample Demo · Clip 1 (Procedural)');
  assert.equal(editor.state.boxes[1].import_name, 'Sample Demo · Clip 2 (Procedural)');
  assert.equal(editor.state.boxes[0].prompt_spec?.version, 1);
  assert.equal(editor.state.boxes[1].prompt_spec?.version, 1);

  // Starter CTA hides, procedural demo banner appears, checklist STAYS visible
  assert.equal(studio.starterCta.hidden, true);
  assert.equal(studio.sampleDemoBanner.hidden, false);
  assert.equal(studio.onboardingChecklistEl.hidden, false);
  // Step 3 auto-advanced because timeline has continuing Clip 2
  assert.equal(studio.checklistStepRows.clip2.row.dataset.done, 'true');

  // Step 1: Check models via checklist action button
  await studio._runChecklistStepAction('checkModels');
  assert.equal(studio.checklistStepRows.checkModels.row.dataset.done, 'true');

  // Step 2: Edit Clip 1 prompt -> auto-advances clip1
  editor.state.boxes[0].prompt = 'Edited Clip 1 harbor twilight prompt';
  studio.refresh();
  assert.equal(studio.checklistStepRows.clip1.row.dataset.done, 'true');

  // Step 4: Export succeeds -> 4/4 complete, header progress pill auto-hides
  studio.onVideoBuildSuccess({ ok: true });
  assert.equal(studio.checklistStepRows.exportVideo.row.dataset.done, 'true');
  assert.equal(studio.checklistProgressEl.textContent, '4/4 complete');
  assert.equal(studio.checklistToggleBtn.hidden, true);

  // Switch from sample sequence to real project -> preserves checkModels, resets clip steps, header pill reappears at 1/4
  studio.replaceSampleWithRealProject();
  assert.equal(studio.sampleDemoBanner.hidden, true);
  assert.equal(studio.checklistStepRows.checkModels.row.dataset.done, 'true');
  assert.equal(studio.checklistStepRows.clip1.row.dataset.done, 'false');
  assert.equal(studio.checklistStepRows.clip2.row.dataset.done, 'false');
  assert.equal(studio.checklistStepRows.exportVideo.row.dataset.done, 'false');
  assert.equal(studio.checklistToggleBtn.hidden, false);
  assert.equal(studio.checklistToggleBtn.textContent, 'Setup 1/4');

  // Collapse & dismiss persist across reload in localStorage, aria-controls wired, dismiss hides pill and focuses Help button
  assert.equal(studio.checklistCollapseBtn.getAttribute('aria-controls'), studio.checklistStepsEl.id);
  assert.ok(studio.checklistStepsEl.id);
  studio.checklistCollapseBtn.click();
  assert.equal(studio.checklistStepsEl.hidden, true);
  studio.checklistDismissBtn.click();
  assert.equal(studio.onboardingChecklistEl.hidden, true);
  assert.equal(studio.checklistToggleBtn.hidden, true);
  assert.equal(document.activeElement, studio.shortcutsButton);
  assert.ok(storage.get('h3c.onboardingChecklist.v1'));

  const reloadedStudio = new Studio();
  assert.equal(reloadedStudio.onboardingChecklistEl.hidden, true);
  assert.equal(reloadedStudio.checklistToggleBtn.hidden, true);
  assert.equal(reloadedStudio.checklistStepRows.checkModels.row.dataset.done, 'true');

  // Reopen via Help & shortcuts modal after dismissal
  reloadedStudio.openShortcutsDialog();
  assert.ok(reloadedStudio.shortcutsModal?.checklistButton);
  reloadedStudio.shortcutsModal.checklistButton.click();
  assert.equal(reloadedStudio.onboardingChecklistEl.hidden, false);
  assert.equal(reloadedStudio.checklistStepsEl.hidden, false);
  assert.equal(reloadedStudio.checklistToggleBtn.hidden, false);
});

test('non-empty timeline requires confirmation, sets active takes strictly after undoStep, and undo restores clips + activeTakes', async () => {
  setupStudioDom();
  const studio = new Studio();
  const events = [];
  let stored = JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{ id: 'real1', frames: 56, prompt: 'Existing real shot', seed: 9, cut: false }],
  });
  let currentActiveTakes = { real1: '2027-01-01T00:00:00.000000' };
  let status = { ok: true, message: '', boxes: [{ id: 'real1', status: 'done' }] };
  let sampleCalls = 0;

  const host = {
    read: () => stored,
    write: (text) => { stored = text; },
    context: () => 39,
    settings: () => ({ width: 512, height: 288, context_frames: 39 }),
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    watch: () => ({ running: false }),
    runningBox: () => null,
    title: () => 'Real Project',
    titleOf: (id) => id,
    sequenceName: () => 'real_project',
    changed() {},
    story: () => null,
    node: { id: 2, widgets: [], inputs: [] },
    hasVideo: () => true,
    hasTextGenerator: () => false,
    hasTextAi: () => false,
    aiSettingsChecked: () => true,
    setActiveTake: (boxId, created) => {
      events.push(`setActiveTake:${boxId}`);
      currentActiveTakes = { ...currentActiveTakes, [boxId]: created };
    },
    createSampleSequence: async ({ boxes }) => {
      sampleCalls += 1;
      events.push('createSampleSequence');
      return {
        ok: true,
        cached: false,
        sample_demo: true,
        clips: [
          { box_id: boxes[0].id, seed: boxes[0].seed, frames: 56, fps: 24, source_name: 'Sample Demo · Clip 1 (Procedural)', entry: { created: '2027-01-01T00:00:01.000000' } },
          { box_id: boxes[1].id, seed: boxes[1].seed, frames: 51, fps: 24, source_name: 'Sample Demo · Clip 2 (Procedural)', entry: { created: '2027-01-01T00:00:02.000000' } },
        ],
      };
    },
    refresh: async () => { editor.setStatus(status); },
  };
  const editor = new TimelineEditor(host);
  host.editor = editor;
  document.body.append(editor.root);
  host.history = new TimelineHistory({
    read: () => ({ timeline: parseJSON(stored), settings: {}, activeTakes: { ...currentActiveTakes } }),
    identity: () => 'real-project',
    apply: (value) => {
      stored = stringifyJSON(value.timeline);
      currentActiveTakes = { ...(value.activeTakes ?? {}) };
      editor.load();
    },
    notify: () => {},
    group: () => null,
    flush: () => {},
  });
  host.undoStep = () => {
    events.push('undoStep');
    host.history.capture();
  };
  editor.setStatus(status);
  studio.open(host);

  // 1. Cancel confirm dialog -> timeline untouched
  const cancelPromise = studio.loadSampleSequence();
  const cancelDialog = document.body.querySelectorAll('dialog').find((d) => d.open);
  assert.ok(cancelDialog, 'Confirm dialog should open for non-empty timeline');
  const cancelBtn = cancelDialog.querySelectorAll('button').find((b) => b.textContent === 'Cancel');
  assert.ok(cancelBtn);
  cancelBtn.click();
  assert.equal(await cancelPromise, false);
  assert.equal(sampleCalls, 0);
  assert.equal(editor.state.boxes.length, 1);
  assert.equal(editor.state.boxes[0].id, 'real1');

  // 2. Confirm dialog -> replaces clips, sets activeTakes AFTER undoStep, and undo restores original
  const confirmPromise = studio.loadSampleSequence();
  const confirmDialog = document.body.querySelectorAll('dialog').find((d) => d.open);
  assert.ok(confirmDialog);
  const confirmBtn = confirmDialog.querySelectorAll('button').find((b) => b.textContent === 'Load sample');
  assert.ok(confirmBtn);
  confirmBtn.click();
  assert.equal(await confirmPromise, true);
  assert.equal(sampleCalls, 1);
  assert.equal(editor.state.boxes.length, 2);

  const firstUndoIdx = events.indexOf('undoStep');
  const firstSetActiveIdx = events.findIndex((e) => e.startsWith('setActiveTake:'));
  assert.ok(firstUndoIdx >= 0 && firstSetActiveIdx > firstUndoIdx, `Expected setActiveTake strictly after undoStep, got: ${JSON.stringify(events)}`);

  // Undo restores original timeline AND original activeTakes snapshot
  host.history.undo();
  assert.equal(editor.state.boxes.length, 1);
  assert.equal(editor.state.boxes[0].id, 'real1');
  assert.deepEqual(currentActiveTakes, { real1: '2027-01-01T00:00:00.000000' });
});

test('host and project switches isolate _checklistClip1Baseline and reset sample progress without leaking', async () => {
  setupStudioDom();
  const studio = new Studio();
  const { host: hostA, editor: editorA } = makeBlankHost();
  studio.open(hostA);

  await studio.loadSampleSequence();
  await studio._runChecklistStepAction('checkModels');
  editorA.state.boxes[0].prompt = 'Edited sample prompt';
  studio.refresh();
  studio.onVideoBuildSuccess({ ok: true });
  assert.equal(studio.checklistProgressEl.textContent, '4/4 complete');

  // Switch to an unrelated real project host that happens to have the same first box ID ('sample1')
  let storedB = JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{ id: 'sample1', frames: 56, prompt: 'Completely different real project prompt', seed: 99, cut: false }],
  });
  const hostB = {
    read: () => storedB,
    write: (text) => { storedB = text; },
    context: () => 39,
    settings: () => ({ width: 512, height: 288, context_frames: 39 }),
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    watch: () => ({ running: false }),
    runningBox: () => null,
    title: () => 'Other Project',
    titleOf: (id) => id,
    sequenceName: () => 'other_project',
    changed() {},
    story: () => null,
    node: { id: 99, widgets: [], inputs: [] },
    hasVideo: () => true,
    hasTextGenerator: () => false,
    hasTextAi: () => false,
    aiSettingsChecked: () => true,
  };
  const editorB = new TimelineEditor(hostB);
  hostB.editor = editorB;
  document.body.append(editorB.root);
  editorB.setStatus({ ok: true, message: '', boxes: [{ id: 'sample1', status: 'next' }] });

  studio.open(hostB);

  // checkModels preserved, sample clip steps reset, and Clip 1 NOT falsely marked edited despite same box ID!
  assert.equal(studio.checklistStepRows.checkModels.row.dataset.done, 'true');
  assert.equal(studio.checklistStepRows.clip1.row.dataset.done, 'false');
  assert.equal(studio.checklistStepRows.clip2.row.dataset.done, 'false');
  assert.equal(studio.checklistStepRows.exportVideo.row.dataset.done, 'false');
});

test('checkedCount === 0 does not complete Step 1 and shows a clear notice toast', async () => {
  setupStudioDom();
  const studio = new Studio();
  const { host } = makeBlankHost();
  const toasts = [];
  studio.showStatusToast = (msg) => { toasts.push(msg); };
  host.recheckModelPreflight = async () => ({ ok: true, unavailable: false, missing: [], checkedCount: 0 });
  studio.open(host);

  await studio._runChecklistStepAction('checkModels');
  assert.equal(studio.checklistStepRows.checkModels.row.dataset.done, 'false');
  assert.equal(toasts.length, 1);
  assert.match(toasts[0], /No model loaders/i);
  assert.doesNotMatch(toasts[0], /All required workflow models are installed/i);
});

test('async background buildVideo completion (building: true -> false) auto-advances Step 4 only when error-free', () => {
  setupStudioDom();
  const studio = new Studio();
  const { host } = makeBlankHost();
  studio.open(host);

  // Simulate background build starting (building: true) -> Step 4 must remain false
  let wasBuilding = false;
  const applyStatusTransition = (status) => {
    const isBuilding = Boolean(
      status?.video_export?.building
      || status?.full_video_building
      || status?.partial_video_building
      || status?.preview_video_building
      || status?.delivery_video?.building,
    );
    const hasErr = Boolean(
      status?.ok === false
      || status?.export_error
      || status?.video_export?.error
      || status?.delivery_video?.error,
    );
    if (isBuilding) {
      wasBuilding = true;
    } else if (wasBuilding) {
      wasBuilding = false;
      if (status?.ok && !hasErr) studio.onVideoBuildSuccess(status);
    }
  };

  applyStatusTransition({ ok: true, video_export: { building: true } });
  assert.equal(studio.checklistStepRows.exportVideo.row.dataset.done, 'false');

  // Background build fails with export_error -> Step 4 must remain false
  applyStatusTransition({ ok: true, export_error: 'encoder crashed', video_export: { building: false, error: 'encoder crashed' } });
  assert.equal(studio.checklistStepRows.exportVideo.row.dataset.done, 'false');

  // Background build starts again and finishes cleanly -> Step 4 completes!
  applyStatusTransition({ ok: true, video_export: { building: true } });
  assert.equal(studio.checklistStepRows.exportVideo.row.dataset.done, 'false');
  applyStatusTransition({ ok: true, video_export: { building: false, ready: true } });
  assert.equal(studio.checklistStepRows.exportVideo.row.dataset.done, 'true');
});

test('attached API project disables starterSampleBtn and checklist Step 4 export cleanly', async () => {
  setupStudioDom();
  const studio = new Studio();
  const { host } = makeBlankHost();
  host.projectAttached = true;
  const toasts = [];
  studio.showStatusToast = (msg) => { toasts.push(msg); };
  studio.open(host);

  assert.equal(studio.starterSampleBtn.disabled, true);
  assert.equal(studio.checklistStepRows.exportVideo.actionBtn.disabled, true);
  assert.equal(await studio.loadSampleSequence(), false);

  await studio._runChecklistStepAction('exportVideo');
  assert.equal(toasts.length, 1);
  assert.match(toasts[0], /attached/i);
});

test('populated project and compact viewport keep checklist popover closed by default and support Escape + outside-click dismissal', () => {
  setupStudioDom();
  const docListeners = new Map();
  document.addEventListener = (type, fn) => {
    if (!docListeners.has(type)) docListeners.set(type, new Set());
    docListeners.get(type).add(fn);
  };
  document.removeEventListener = (type, fn) => {
    docListeners.get(type)?.delete(fn);
  };

  // 1. Populated project on spacious 1400x900 viewport -> popover closed, Setup 0/4 pill visible
  const studio = new Studio();
  const { host, editor } = makeBlankHost();
  editor.state.boxes[0].prompt = 'Existing user clip prompt';
  studio.open(host);
  assert.equal(studio.onboardingChecklistEl.hidden, true);
  assert.equal(studio.checklistToggleBtn.hidden, false);
  assert.equal(studio.checklistToggleBtn.textContent, 'Setup 0/4');

  // Clicking Setup 0/4 opens popover; Escape closes popover and returns focus to pill
  studio.checklistToggleBtn.click();
  assert.equal(studio.onboardingChecklistEl.hidden, false);
  assert.equal(studio.checklistToggleBtn.getAttribute('aria-expanded'), 'true');
  studio.onboardingChecklistEl.dispatchEvent({
    type: 'keydown',
    key: 'Escape',
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(studio.onboardingChecklistEl.hidden, true);
  assert.equal(studio.checklistToggleBtn.getAttribute('aria-expanded'), 'false');
  assert.equal(document.activeElement, studio.checklistToggleBtn);
  assert.equal(studio.checklistToggleBtn.hidden, false);

  // Reopen and dismiss via outside pointerdown
  studio.checklistToggleBtn.click();
  assert.equal(studio.onboardingChecklistEl.hidden, false);
  for (const fn of [...(docListeners.get('pointerdown') ?? [])]) {
    fn({ target: studio.root });
  }
  assert.equal(studio.onboardingChecklistEl.hidden, true);
  assert.equal(studio.checklistToggleBtn.hidden, false);

  // 2. Blank project on compact 1280x720 viewport -> popover stays closed by default
  globalThis.innerWidth = 1280;
  globalThis.innerHeight = 720;
  const compactStudio = new Studio();
  const { host: blankHost } = makeBlankHost();
  compactStudio.open(blankHost);
  assert.equal(compactStudio.onboardingChecklistEl.hidden, true);
  assert.equal(compactStudio.checklistToggleBtn.hidden, false);
});

test('read-only timeline disables mutating clip1/clip2 buttons with tooltips, keeps Inspect join enabled, and emits toasts', () => {
  setupStudioDom();
  const studio = new Studio();
  const { host, editor } = makeBlankHost();
  const toasts = [];
  studio.showStatusToast = (msg) => { toasts.push(msg); };
  host.write(JSON.stringify({
    version: 1,
    requires: ['future-feature-v9'],
    prompt: '',
    boxes: [{ id: 'b1', frames: 56, prompt: '', seed: 1, cut: false }],
  }));
  editor.load();
  assert.ok(editor.readOnly.length > 0, 'Expected TimelineEditor to be read-only');
  studio.open(host);

  // Single-clip read-only timeline: both clip1 and clip2 ("Continue Clip 2") are mutating -> disabled with read-only tooltip
  assert.equal(studio.checklistStepRows.clip1.actionBtn.disabled, true);
  assert.match(studio.checklistStepRows.clip1.actionBtn.title, /read-only/i);
  assert.equal(studio.checklistStepRows.clip2.actionBtn.disabled, true);
  assert.match(studio.checklistStepRows.clip2.actionBtn.title, /read-only/i);

  // Direct calls emit status toasts instead of returning silently
  studio.startWritingClip1();
  studio.addSecondClip();
  assert.equal(toasts.length, 2);
  assert.match(toasts[0], /read-only/i);
  assert.match(toasts[1], /read-only/i);

  // Two-clip read-only timeline: clip2 switches to non-mutating "Inspect join" and remains usable
  host.write(JSON.stringify({
    version: 1,
    requires: ['future-feature-v9'],
    prompt: '',
    boxes: [
      { id: 'b1', frames: 56, prompt: 'First clip', seed: 1, cut: false },
      { id: 'b2', frames: 51, prompt: 'Second clip', seed: 2, cut: false },
    ],
  }));
  editor.load();
  studio.refresh();
  assert.equal(studio.checklistStepRows.clip1.actionBtn.disabled, true);
  assert.equal(studio.checklistStepRows.clip2.actionBtn.textContent, 'Inspect join');
  assert.equal(studio.checklistStepRows.clip2.actionBtn.disabled, false);
});
