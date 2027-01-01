import test from 'node:test';
import assert from 'node:assert/strict';
import {buttonNamed, findAll, installDom} from './fake_dom.mjs';

installDom();
const element = Object.getPrototypeOf(document.createElement('div'));
element.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
if (!('validity' in element)) Object.defineProperty(element, 'validity', {get: () => ({valid: true})});
element.querySelectorAll ??= () => [];
element.querySelector ??= () => null;
element.setCustomValidity ??= () => {};
element.focus ??= () => {};
element.closest ??= function closest(selector) {
  const classes = selector.split(',').map((part) => part.trim()).filter((part) => part.startsWith('.')).map((part) => part.slice(1));
  for (let node = this; node; node = node.parentNode) {
    if (classes.some((cls) => node.classList?.contains?.(cls))) return node;
  }
  return null;
};
const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
const {Studio} = await import('../../web/h3c_studio.mjs');
const {idleWatch} = await import('../../web/h3c_render_watch.mjs');
const {icon} = await import('../../web/h3c_icons.mjs');
const {SceneMapPage, SceneMapSection} = await import('../../web/h3c_scene_map_panel.mjs');
const {SceneMapEditor} = await import('../../web/h3c_scene_map_editor.mjs');

const PROMPT = 'subject_definitions:\n<Subject 1> is Mara, a traveler.\nsummary:\nShe climbs the deck.\n'
  + 'retention_analysis:\n<Subject 1> keeps her coat.\ndetailed_description:\nWarm light.\n[Shot 1] Wide on the deck.\n'
  + 'overall_soundscape:\nWind.\nnon_diegetic_music:\nCello.\n';

function editor() {
  const state = {version: 1, prompt: '', boxes: [{id: 'a1', frames: 48, exact: true, prompt: PROMPT, seed: 7, cut: true, memory: 'off'}]};
  const host = {text: JSON.stringify(state), read() { return this.text; }, write(value) { this.text = value; },
    context: () => 39, connected: () => ({images: [], audios: []}), viewUrl: () => '/view', changed() {}, async queue() {}};
  return new TimelineEditor(host);
}
const tabs = (editor) => findAll(editor.structureEl, (node) => node.getAttribute?.('role') === 'tab');
const shown = (editor) => findAll(editor.structureEl, (node) => node.getAttribute?.('role') === 'tabpanel' && !node.hidden);

test('prompt sections are tabs that show one section at a time and keep the choice across redraws', () => {
  const timeline = editor();
  timeline.structurePromptButton.click();
  assert.deepEqual(tabs(timeline).map((tab) => tab.getAttribute('title')),
    ['Subjects & references', 'Summary', 'Reference retention', 'Shots', 'Soundscape', 'Background music']);
  assert.equal(shown(timeline).length, 1);
  assert.equal(shown(timeline)[0].getAttribute('aria-label'), 'Subjects & references');
  tabs(timeline)[1].click();
  assert.equal(shown(timeline).length, 1);
  assert.equal(shown(timeline)[0].getAttribute('aria-label'), 'Summary');
  timeline.renderPrompt();
  assert.equal(shown(timeline)[0].getAttribute('aria-label'), 'Summary');
  assert.equal(tabs(timeline)[1].getAttribute('aria-selected'), 'true');
});

test('turning a section tab off clears it, marks the tab empty, and on brings the text back', () => {
  const timeline = editor();
  timeline.structurePromptButton.click();
  tabs(timeline)[1].click();
  const toggle = () => findAll(shown(timeline)[0], (node) => node.getAttribute?.('role') === 'switch')[0];
  toggle().click();
  assert.doesNotMatch(JSON.parse(timeline.host.text).boxes[0].prompt, /She climbs the deck/);
  assert.equal(tabs(timeline)[1].classList.contains('empty'), true);
  assert.equal(shown(timeline)[0].getAttribute('aria-label'), 'Summary');
  toggle().click();
  assert.match(JSON.parse(timeline.host.text).boxes[0].prompt, /She climbs the deck/);
});

test('Clip prompt Sections / Raw text toggle uses compact icon-only segmented buttons with .h3ci-sr and aria-pressed', () => {
  const timeline = editor();
  timeline.structurePromptButton.click();
  const modeGroup = findAll(timeline.panelEl, (node) => node.classList?.contains('h3ct-prompt-mode'))[0];
  assert.ok(modeGroup, 'segmented icon pill track .h3ct-prompt-mode must exist');
  assert.equal(modeGroup.getAttribute('role'), 'group');

  const sectionsBtn = buttonNamed(modeGroup, 'Sections');
  const rawBtn = buttonNamed(modeGroup, 'Raw text');
  assert.equal(sectionsBtn, timeline.sectionsButton);
  assert.equal(rawBtn, timeline.rawButton);

  for (const [btn, label, iconName] of [[sectionsBtn, 'Sections', 'sections'], [rawBtn, 'Raw text', 'rawText']]) {
    assert.equal(btn.classList.contains('h3ci-button'), true);
    assert.equal(btn.getAttribute('aria-label'), label);
    assert.equal(btn.textContent, label);
    assert.equal(btn.children[0].tagName, 'SVG');
    assert.equal(btn.children[0].firstChild.getAttribute('d'), icon(iconName).firstChild.getAttribute('d'));
    assert.equal(btn.children[1].className, 'h3ci-sr');
  }
  assert.notEqual(icon('sections').firstChild.getAttribute('d'), icon('more').firstChild.getAttribute('d'));
  assert.notEqual(icon('rawText').firstChild.getAttribute('d'), icon('text').firstChild.getAttribute('d'));
  assert.notEqual(icon('rawText').firstChild.getAttribute('d'), icon('story').firstChild.getAttribute('d'));

  assert.equal(sectionsBtn.getAttribute('aria-pressed'), 'true');
  assert.equal(rawBtn.getAttribute('aria-pressed'), 'false');
  assert.equal(timeline.structureEl.hidden, false);

  rawBtn.click();
  assert.equal(sectionsBtn.getAttribute('aria-pressed'), 'false');
  assert.equal(rawBtn.getAttribute('aria-pressed'), 'true');
  assert.equal(timeline.structureEl.hidden, true);
  assert.equal(timeline.promptMarks.root.hidden, false);

  sectionsBtn.click();
  assert.equal(sectionsBtn.getAttribute('aria-pressed'), 'true');
  assert.equal(rawBtn.getAttribute('aria-pressed'), 'false');
  assert.equal(sectionsBtn.getAttribute('aria-label'), 'Sections');
  assert.equal(sectionsBtn.textContent, 'Sections');
});

test('Clip inspector header trims redundant Clip N prefix in Studio inspector and groups Takes + Generate in a split pill', () => {
  const timeline = editor();
  assert.match(timeline.titleEl.textContent, /^Clip 1 · 2\.00 s · 48 frames/);

  const inspector = document.createElement('section');
  inspector.className = 'h3cx-inspector';
  inspector.append(timeline.panelEl);
  timeline.renderPanelInfo();
  assert.doesNotMatch(timeline.titleEl.textContent, /^Clip 1 · /);
  assert.match(timeline.titleEl.textContent, /^2\.00 s · 48 frames/);

  const pill = findAll(timeline.panelEl, (node) => node.classList?.contains('h3ct-generate-pill'))[0];
  assert.ok(pill, 'split-CTA .h3ct-generate-pill must wrap Takes select and Generate button');
  assert.equal(pill.contains(timeline.countInput), true);
  assert.equal(pill.contains(timeline.boxRenderButton), true);
  assert.equal(timeline.boxRebuildButton.parentNode, timeline.boxRenderButton.parentNode);
  assert.equal(timeline.countInput.getAttribute('aria-label'), 'Takes');
  assert.match(timeline.countInput.title, /Takes/);
  assert.deepEqual(timeline.countInput.options.map((opt) => [opt.value, opt.textContent]),
    [['1', '1×'], ['2', '2×'], ['3', '3×'], ['4', '4×'], ['5', '5×'], ['6', '6×']]);
  timeline.countInput.value = '3';
  timeline.countInput.fire('change');
  assert.equal(timeline.boxRenderButton.textContent, 'Generate 3 takes');
});

test('renderPromptReferences forwards host.viewUrl to referenceChip for subpath-safe audio auditioning', () => {
  const seen = [];
  const state = {version: 1, prompt: '', boxes: [{id: 'a1', frames: 48, exact: true, prompt: 'Listen to @audio1.', seed: 7, cut: true, memory: 'off'}]};
  const host = {
    text: JSON.stringify(state), read() { return this.text; }, write(v) { this.text = v; },
    context: () => 39,
    connected: () => ({images: [], audios: [{name: 'audio1', title: 'score.wav', mediaFile: {filename: 'score.wav', type: 'input', subfolder: 'h3c'}}]}),
    viewUrl: (file) => { seen.push(file); return `/subpath/view?filename=${file.filename}`; },
    changed() {}, async queue() {},
  };
  const timeline = new TimelineEditor(host);
  assert.equal(seen.length > 0, true, 'host.viewUrl must be called when rendering @audio reference chips');
  const playBtn = findAll(timeline.promptRefsEl, (n) => n.classList?.contains('h3cp-audio-play'))[0];
  assert.ok(playBtn, 'audio reference chip must render inline audition play button when viewUrl resolves mediaFile');
});

test('Single-track timeline clips toggle has-thumb class for full-bleed scrim readability', () => {
  const timeline = editor();
  const boxEl = () => findAll(timeline.trackEl, (node) => node.classList?.contains('h3ct-box'))[0];
  assert.equal(boxEl().classList.contains('has-thumb'), false);

  timeline.setStatus({ok: true, boxes: [{id: 'a1', status: 'done', thumb: {filename: 'thumb.png', type: 'output', subfolder: ''}}]});
  assert.equal(boxEl().classList.contains('has-thumb'), true);
  assert.equal(findAll(boxEl(), (node) => node.tagName === 'IMG').length, 1);
});

test('Scene map panel and editor apply dark-studio button and segmented-tab chrome', () => {
  const timeline = editor();
  const section = new SceneMapSection(timeline);
  assert.equal(section.editButton.classList.contains('h3ct-button'), true);

  const pageRoot = document.createElement('div');
  const page = new SceneMapPage(pageRoot);
  const tabTrack = findAll(pageRoot, (node) => node.classList?.contains('h3csm-tabs'))[0];
  assert.ok(tabTrack);
  assert.equal(tabTrack.getAttribute('role'), 'tablist');
  assert.equal(page.tabs.opening.classList.contains('h3ct-button'), true);
  assert.equal(page.tabs.opening.getAttribute('role'), 'tab');
  assert.equal(page.tabs.end.classList.contains('h3ct-button'), true);

  // Render an absent marker chip and a decorated inherited marker panel.
  const ctx = new Proxy(() => {}, {get: (_t, key) => (key === 'measureText' ? () => ({width: 10}) : ctx), apply: () => ctx});
  const origCreate = document.createElement;
  document.createElement = (tag) => Object.assign(origCreate(tag), {getContext: () => ctx});
  globalThis.window = {devicePixelRatio: 1};
  try {
    const mapState = {
      version: 1,
      boxes: [
        {id: 'b1', frames: 48, cut: true, prompt: '', seed: 1, scene_map: {
          on: true, markers: [{id: 'm1', label: 'MARA', icon: 'dot', color: '#e63946', size: 1, legend: true, text: ''}],
          opening: {markers: {m1: [0.3, 0.5]}, camera: null}, end: {markers: {m1: [0.4, 0.5]}, camera: null}, absent: [],
        }},
        {id: 'b2', frames: 48, cut: false, prompt: '', seed: 2, scene_map: {
          on: true, markers: [], opening: {markers: {}, camera: null}, end: {markers: {}, camera: null}, absent: ['m1'],
        }},
      ],
    };
    const fakeTimeline = {
      state: mapState, selected: 1, readOnly: [],
      box: () => mapState.boxes[1],
      commit() {},
      host: {api: {apiURL: (p) => p, fetchApi: async () => ({json: async () => ({images: []})})}},
    };
    page.refresh(fakeTimeline);
    assert.equal(page.tabs.opening.getAttribute('aria-selected'), 'true');
    assert.equal(page.tabs.end.getAttribute('aria-selected'), 'false');
    const bringBack = buttonNamed(page.absentRow, 'MARA · Bring back');
    assert.equal(bringBack.classList.contains('h3ct-button'), true);

    const markerPanel = document.createElement('div');
    page.decorate(markerPanel, {id: 'm1'});
    assert.equal(buttonNamed(markerPanel, 'Not in this clip').classList.contains('h3ct-button'), true);

    const mapEditor = new SceneMapEditor({api: fakeTimeline.host.api, layout: {markers: [], camera: null}});
    const modeTrack = findAll(mapEditor.root, (node) => node.classList?.contains('h3csm-modes'))[0];
    assert.ok(modeTrack);
    assert.equal(mapEditor.modeButtons[0].getAttribute('aria-pressed'), 'true');
    assert.equal(mapEditor.modeButtons[1].getAttribute('aria-pressed'), 'false');
    mapEditor.modeButtons[1].click();
    assert.equal(mapEditor.modeButtons[0].getAttribute('aria-pressed'), 'false');
    assert.equal(mapEditor.modeButtons[1].getAttribute('aria-pressed'), 'true');
  } finally {
    document.createElement = origCreate;
  }
});

test('Studio activity bar renders Pause / Resume / Cancel batch controls, restart warning, scoped Stop tooltip, and isolates unrelated workflows', async () => {
  const studio = Object.create(Studio.prototype);
  studio.build = Studio.prototype.build;
  studio.root = {hidden: false};
  studio.inspectorTarget = {kind: 'story'};
  studio.progressEl = document.createElement('span');
  studio.stopButton = Object.assign(document.createElement('button'), {
    hidden: true,
    title: '',
  });
  studio.pauseButton = Object.assign(document.createElement('button'), {hidden: true});
  studio.resumeButton = Object.assign(document.createElement('button'), {hidden: true});
  studio.skipStepButton = Object.assign(document.createElement('button'), {hidden: true, textContent: 'Skip step'});
  studio.cancelBatchButton = Object.assign(document.createElement('button'), {hidden: true});
  studio.activity = document.createElement('div');
  studio.writerCancel = document.createElement('span');
  studio.writerMessage = document.createElement('span');
  studio.activityStopBtn = Object.assign(document.createElement('button'), {hidden: true});
  studio.activityActionBtn = Object.assign(document.createElement('button'), {hidden: true});
  studio.downloadVideo = {disabled: false, title: '', dataset: {}};
  studio.refreshHistory = () => {};
  studio.showStory = () => {};
  studio.syncSaveStatus = () => {};
  studio.refreshProjectTrigger = () => {};
  studio._syncStillBatchActivity = () => {};
  studio.renderNavigation = () => {};
  const playerWatches = [];
  studio.refreshPlayer = (w) => { playerWatches.push(w); };

  // Also verify build()'s Stop button tooltip uses scoped wording (never claims global queue clear).
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.window ??= globalThis;
  globalThis.window.addEventListener ??= () => {};
  globalThis.window.removeEventListener ??= () => {};
  globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
  globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
  globalThis.innerWidth ??= 1280;
  const origCreate = document.createElement.bind(document);
  document.createElement = function (...args) {
    const el = origCreate(...args);
    if (el.style && typeof el.style.removeProperty !== 'function') {
      el.style.removeProperty = (k) => { delete el.style[k]; };
      el.style.setProperty ??= (k, v) => { el.style[k] = v; };
    }
    return el;
  };
  const realStudio = new Studio();
  assert.doesNotMatch(realStudio.stopButton.title, /every pending run|not H3/i);
  assert.match(realStudio.stopButton.title, /other workflows/i);
  assert.ok(realStudio.pauseButton, 'Studio must construct pauseButton');
  assert.ok(realStudio.resumeButton, 'Studio must construct resumeButton');
  assert.ok(realStudio.skipStepButton, 'Studio must construct skipStepButton');
  assert.ok(realStudio.cancelBatchButton, 'Studio must construct cancelBatchButton');

  let currentBatch = null;
  let currentProgress = '';
  let currentWatch = idleWatch();
  studio.host = {
    feedNote: null,
    batchState: () => currentBatch,
    watch: () => currentWatch,
    runningBox: () => null,
    titleOf: () => '',
    progress: () => currentProgress,
    editor: {
      host: {projectAttached: false},
      box: () => null,
      fullLink: {hidden: true, getAttribute: () => null},
      fullDownloadLink: {download: ''},
      partialVideo: null,
      previewVideo: null,
      status: null,
    },
  };

  // 1) Running batch -> batch progress, Pause + Stop visible, Resume + Cancel batch hidden.
  currentBatch = {id: 'b1', state: 'running', pause_requested: false, pause_reason: ''};
  currentProgress = 'Batch 2/5 · Clip 2 · step 3 of 8';
  currentWatch = {...idleWatch(), running: true, promptId: 'bp-2', step: 3, total: 8};
  studio.refresh();
  assert.equal(studio.progressEl.textContent, 'Batch 2/5 · Clip 2 · step 3 of 8');
  assert.equal(studio.progressEl.classList.contains('h3cx-progress-warn'), false);
  assert.equal(studio.pauseButton.hidden, false);
  assert.equal(studio.stopButton.hidden, false);
  assert.equal(studio.resumeButton.hidden, true);
  assert.equal(studio.cancelBatchButton.hidden, true);

  // 2) Paused after server restart -> amber warn notice, Resume + Cancel batch visible, Pause + Stop hidden.
  currentBatch = {id: 'b1', state: 'paused', pause_requested: false, pause_reason: 'server_restarted'};
  currentProgress = 'Batch paused after ComfyUI restart (2/5 done). Resume or cancel.';
  currentWatch = idleWatch();
  studio.refresh();
  assert.equal(studio.progressEl.textContent, 'Batch paused after ComfyUI restart (2/5 done). Resume or cancel.');
  assert.equal(studio.progressEl.classList.contains('h3cx-progress-warn'), true);
  assert.equal(studio.resumeButton.hidden, false);
  assert.equal(studio.cancelBatchButton.hidden, false);
  assert.equal(studio.pauseButton.hidden, true);
  assert.equal(studio.stopButton.hidden, true);

  // 2b) Paused after step_failed -> amber warn notice, Retry + Skip step + Cancel visible and wired.
  const resumeCalls = [];
  realStudio.host = {
    batchState: () => currentBatch,
    resumeBatch: async (opts) => { resumeCalls.push(opts ?? null); },
    stop: async () => {},
  };
  currentBatch = {
    id: 'b1',
    state: 'paused',
    pause_requested: false,
    pause_reason: 'step_failed',
    current_label: 'Clip 3',
    error: {code: 'execution_error', message: 'CUDA OOM'},
  };
  currentProgress = 'Batch paused after failed step (Clip 3: CUDA OOM) (2/5 done). Retry, skip step, or cancel.';
  currentWatch = idleWatch();
  studio.refresh();
  assert.equal(studio.progressEl.textContent, currentProgress);
  assert.equal(studio.progressEl.classList.contains('h3cx-progress-warn'), true);
  assert.equal(studio.resumeButton.hidden, false);
  assert.equal(studio.resumeButton.textContent, 'Retry');
  assert.equal(studio.skipStepButton.hidden, false);
  assert.equal(studio.skipStepButton.textContent, 'Skip step');
  assert.equal(studio.cancelBatchButton.hidden, false);
  assert.equal(studio.cancelBatchButton.textContent, 'Cancel');
  const fireClickEarly = (btn) => btn.dispatchEvent({type: 'click', target: btn, bubbles: true, preventDefault() {}, stopPropagation() {}});
  fireClickEarly(realStudio.resumeButton);
  await new Promise((r) => setTimeout(r, 0));
  fireClickEarly(realStudio.skipStepButton);
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(resumeCalls, [null, {skipFailed: true}]);

  // 3) Paused batch + active direct single-clip run -> Stop (directOnly: true), Resume, and Cancel batch (directOnly: false) all visible.
  const stopCalls = [];
  realStudio.host = {
    batchState: () => currentBatch,
    stop: async (opts) => { stopCalls.push(opts); },
  };
  currentBatch = {id: 'b1', state: 'paused', pause_requested: false, pause_reason: 'user_paused'};
  currentProgress = 'Rendering box 2 · step 1 of 4 · Batch paused (1/5 done). Resume or cancel.';
  currentWatch = {...idleWatch(), running: true, promptId: 'direct-2', step: 1, total: 4};
  studio.refresh();
  assert.equal(studio.stopButton.hidden, false);
  assert.match(studio.stopButton.title, /without cancelling the paused batch/i);
  assert.equal(studio.resumeButton.hidden, false);
  assert.equal(studio.cancelBatchButton.hidden, false);
  assert.equal(studio.pauseButton.hidden, true);
  const fireClick = (btn) => btn.dispatchEvent({type: 'click', target: btn, bubbles: true, preventDefault() {}, stopPropagation() {}});
  fireClick(realStudio.stopButton);
  await new Promise((r) => setTimeout(r, 0));
  fireClick(realStudio.cancelBatchButton);
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(stopCalls, [{directOnly: true}, {directOnly: false}]);

  // 4) Unrelated workflow running (scoped watch idle, batchState null) -> idle UI, no Stop, no preview.
  currentBatch = null;
  currentProgress = '';
  currentWatch = idleWatch();
  studio.refresh();
  assert.equal(studio.progressEl.textContent, '');
  assert.equal(studio.progressEl.classList.contains('h3cx-progress-warn'), false);
  assert.equal(studio.stopButton.hidden, true);
  assert.equal(studio.pauseButton.hidden, true);
  assert.equal(studio.resumeButton.hidden, true);
  assert.equal(studio.skipStepButton.hidden, true);
  assert.equal(studio.cancelBatchButton.hidden, true);
  assert.equal(playerWatches.at(-1)?.running, false);
  assert.equal(playerWatches.at(-1)?.preview, null);
});
