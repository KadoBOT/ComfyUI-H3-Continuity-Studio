import test from 'node:test';
import assert from 'node:assert/strict';
import {registerHooks} from 'node:module';
import {findAll, installDom} from './fake_dom.mjs';
import {buildRunRequest} from '../../web/h3c_timeline_editor.mjs';
import {Studio} from '../../web/h3c_studio.mjs';
import {idleWatch} from '../../web/h3c_render_watch.mjs';
import {ContinuousExportClient, parsePreflightResponse} from '../../web/h3c_continuous_export_client.mjs';
import {bindProjectState, resetToBlankDraft} from '../../web/h3c_project_switch.mjs';

installDom();
document.addEventListener ??= () => {};
document.removeEventListener ??= () => {};
globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
globalThis.innerWidth ??= 1280;
globalThis.innerHeight ??= 800;
globalThis.window ??= {addEventListener() {}, removeEventListener() {}, matchMedia: globalThis.matchMedia, innerWidth: 1280, innerHeight: 800};
globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
globalThis.ResizeObserver ??= class { observe() {} disconnect() {} };
globalThis.localStorage ??= {getItem: () => null, setItem() {}, removeItem() {}};
const baseCreateElement = document.createElement;
document.createElement = (tag) => {
  const node = baseCreateElement(tag);
  node.matches = (selector) => selector === '.h3cx-message' ? node.className === 'h3cx-message'
    : selector === '.h3cx-live' ? node.className === 'h3cx-live'
    : selector === 'video:not(.h3cx-live)' ? tag === 'video' && node.className !== 'h3cx-live'
    : selector === `${tag}.h3cx-live` ? node.className === 'h3cx-live'
    : selector === 'video' ? tag === 'video'
    : selector === 'audio' ? tag === 'audio'
    : selector.startsWith('.') ? node.classList.contains(selector.slice(1))
    : false;
  node.querySelectorAll = (selector) => findAll(node, (child) => child !== node && Boolean(child.matches?.(selector)));
  node.querySelector = (selector) => node.querySelectorAll(selector)[0] ?? null;
  node.pause = () => { node.paused = true; };
  node.load = () => {};
  node.play = () => { node.paused = false; return Promise.resolve(); };
  node.paused = true;
  node.setCustomValidity = () => {};
  if (node.style && typeof node.style.removeProperty !== 'function') {
    node.style.removeProperty = (k) => { delete node.style[k]; };
    node.style.setProperty ??= (k, v) => { node.style[k] = v; };
  }
  return node;
};

function makeStudio({status, preflightResult, queueResult = {ok: true, prompt_id: 'p1'}, confirmResult = true, projectAttached = false} = {}) {
  const studio = Object.create(Studio.prototype);
  for (const name of [
    'screen', 'badge', 'hint', 'fullButton', 'exportButton',
    'continuousExportNote', 'continuousExportBar', 'continuousExportCancelButton',
    'takeButton', 'switchButton', 'takeLinks', 'takeOpen', 'takeDownload',
    'pinButton', 'pinMenu', 'pinNote', 'soundtrackNote',
    'exportStatus', 'exportProgress', 'exportMessage',
  ]) {
    studio[name] = document.createElement(name.endsWith('Open') || name.endsWith('Download') ? 'a' : 'div');
  }
  studio.mobileMedia = {matches: false};
  studio.root = {hidden: false};
  studio.view = null;
  studio.sequencePlayer = null;
  studio.pendingFullPlay = false;
  studio.pendingRegion = null;
  const confirmCalls = [];
  studio.confirmAction = (msg, pf) => {
    confirmCalls.push({msg, pf});
    return confirmResult;
  };
  const preflightCalls = [];
  const queueCalls = [];
  const editor = {
    selected: 0,
    state: {version: 1, boxes: [{id: 'a', frames: 73}, {id: 'b', frames: 73}]},
    status,
    playheadFrame: null,
    setPlayhead(frame) { this.playheadFrame = frame; },
    host: {projectAttached},
    box() { return this.state.boxes[this.selected]; },
    statusOf(box) {
      return this.status?.boxes?.find?.((item) => item?.id === box?.id)
        ?? {status: 'done', video: {file: {filename: `${box.id}.mp4`}}};
    },
    fullLink: Object.assign(document.createElement('a'), {hidden: true}),
    fullDownloadLink: Object.assign(document.createElement('a'), {hidden: true}),
    partialVideo: null,
    previewVideo: null,
    cast: {pinTargets: () => []},
  };
  studio.host = {
    editor,
    runningBox: () => null,
    viewUrl: (file) => `/view?filename=${file.filename}&subfolder=${file.subfolder}&type=${file.type}`,
    continuousExportState: null,
    preflightContinuousExport: async (opts) => {
      preflightCalls.push(opts ?? {});
      return preflightResult;
    },
    queueContinuousExport: async (opts) => {
      queueCalls.push(opts ?? {});
      studio.host.continuousExportState = {busy: true, result: null, error: null};
      return queueResult;
    },
  };
  studio.refresh = () => studio.refreshPlayer(idleWatch());
  return {studio, preflightCalls, queueCalls, confirmCalls};
}

test('buildRunRequest encodes continuousExport into render_continuous_export', () => {
  assert.deepEqual(buildRunRequest({continuousExport: true}), {render_continuous_export: true});
  assert.deepEqual(
    buildRunRequest({continuousExport: {crf: 14, audio_normalize: 'raw'}}),
    {render_continuous_export: {crf: 14, audio_normalize: 'raw'}},
  );
});

test('Studio Export dialog keeps Continuous Export enabled when rendered clips exist even after master_ready', () => {
  const {studio} = makeStudio({
    status: {
      ok: true,
      boxes: [{id: 'a', status: 'done'}, {id: 'b', status: 'done'}],
      video_export: {mode: 'full', can_build: true, ready: true, master_ready: true, building: false},
    },
  });
  studio.exportButton = document.createElement('button');
  studio.refresh();
  assert.equal(studio.exportButton.hidden, false);
  assert.equal(studio.exportButton.disabled, false);
  const dialog = studio.openExportDialog();
  const contBtn = findAll(dialog, (n) => n.classList?.contains('h3cx-export-quick-continuous'))[0];
  assert.ok(contBtn);
  assert.equal(contBtn.disabled, false);
  assert.equal(contBtn.textContent, 'Continuous Export');
  studio.closeExportDialog();
});

test('Studio Continuous Export warns on non-latent edits, respects cancel, and queues on confirm', async () => {
  const preflightWithWarnings = {
    ok: true,
    eligible: true,
    warnings: ['bridges', 'layers', 'patches', 'reference_audio'],
    has_warnings: true,
    scenes: [{first: 1, last: 2, segments: [1, 2], played_frames: 124}],
    notes: ['Note: exported raw saved segment latents directly (ignoring bridges, layers, patches, reference_audio).'],
  };
  const status = {
    ok: true,
    boxes: [{id: 'a', status: 'done'}, {id: 'b', status: 'done'}],
    video_export: {mode: 'full', can_build: true, ready: false, master_ready: false, building: false},
  };

  // Cancelling warning confirmation does NOT queue export
  const cancelled = makeStudio({status, preflightResult: preflightWithWarnings, confirmResult: false});
  const resCancel = await cancelled.studio.requestContinuousExport();
  assert.equal(resCancel.cancelled, true);
  assert.equal(cancelled.preflightCalls.length, 1);
  assert.equal(cancelled.confirmCalls.length, 1);
  assert.match(cancelled.confirmCalls[0].msg, /bridges, layers, patches, reference_audio/);
  assert.match(cancelled.confirmCalls[0].msg, /Export master/);
  assert.equal(cancelled.queueCalls.length, 0);
  assert.equal(cancelled.studio.continuousExportNote.hidden, false);
  assert.match(cancelled.studio.continuousExportNote.textContent, /cancelled/i);

  // Confirming warning queues render_continuous_export and shows progress
  const confirmed = makeStudio({status, preflightResult: preflightWithWarnings, confirmResult: true});
  confirmed.studio.exportButton = document.createElement('button');
  const dialog = confirmed.studio.openExportDialog();
  const contBtn = findAll(dialog, (n) => n.classList?.contains('h3cx-export-quick-continuous'))[0];
  const resOk = await confirmed.studio.requestContinuousExport();
  assert.equal(resOk.ok, true);
  assert.equal(confirmed.confirmCalls.length, 1);
  assert.equal(confirmed.queueCalls.length, 1);
  assert.equal(confirmed.studio.exportButton.getAttribute('aria-busy'), 'true');
  assert.equal(confirmed.studio.exportButton.textContent, 'Exporting…');
  assert.equal(contBtn.disabled, true);
  assert.equal(contBtn.getAttribute('aria-busy'), 'true');
  assert.equal(contBtn.textContent, 'Exporting continuous…');
  assert.equal(confirmed.studio.exportProgress.hidden, false);

  // Completion surfaces Continuous MP4 download link inside Export dialog and info notes
  confirmed.studio.host.continuousExportState = {
    busy: false,
    error: null,
    result: {
      ok: true,
      info: 'Continuous latent master: /out/seq_continuous.mp4 — 2 scenes (1, 2), 111 frames.',
      file: {filename: 'seq_continuous.mp4', subfolder: 'h3_sequences/seq', type: 'output'},
    },
  };
  confirmed.studio.refresh();
  assert.equal(contBtn.disabled, false);
  const contDownloadLink = findAll(dialog, (n) => n.tagName === 'A' && /seq_continuous\.mp4/.test(n.textContent))[0];
  assert.ok(contDownloadLink, 'Export dialog renders Continuous MP4 download chip');
  assert.equal(
    contDownloadLink.href,
    '/view?filename=seq_continuous.mp4&subfolder=h3_sequences/seq&type=output',
  );
  assert.equal(contDownloadLink.download, 'seq_continuous.mp4');
  assert.match(confirmed.studio.continuousExportNote.textContent, /2 scenes \(1, 2\)/);
  confirmed.studio.closeExportDialog();
});

test('Studio.giveBack() clears _continuousExportNotice so notices never leak across timelines', () => {
  const {studio} = makeStudio({
    status: {
      ok: true,
      boxes: [{id: 'a', status: 'done'}],
      video_export: {mode: 'full', can_build: true, ready: false, master_ready: false, building: false},
    },
  });
  studio.borrowed = [];
  studio.applyTimelineExpanded = () => {};
  studio.returnStory = () => {};
  studio._restoreLinkIcons = () => {};
  studio.restore = () => {};
  studio.endLive = () => {};
  studio.setScreen = () => {};
  studio.host.editor.setLaneView = () => {};
  studio.host.editor.renderTrack = () => {};
  studio.host.editor.renderHint = () => {};
  studio.host.editor.renderPanelInfo = () => {};

  studio._continuousExportNotice = 'Notice from timeline A';
  studio._continuousExportChecking = true;

  studio.giveBack();

  assert.equal(studio._continuousExportNotice, null);
  assert.equal(studio._continuousExportChecking, false);
  assert.equal(studio.host, null);
});

test('TimelineHost.queueContinuousExport clears continuousExportState.busy on execution_error and execution_interrupted', async () => {
  const listeners = new Map();
  const extensions = [];
  let promptSeq = 0;
  const mock = (globalThis.__h3cContExportMock = {
    listeners,
    extensions,
    rootGraph: null,
    emit(type, detail) {
      for (const fn of [...(listeners.get(type) ?? [])]) fn({detail});
    },
    async graphToPrompt() {
      return {
        workflow: {nodes: [{id: 1, type: 'H3C_Timeline'}, {id: 2, type: 'H3C_SaveSegment'}]},
        output: {
          '1': {
            class_type: 'H3C_Timeline',
            inputs: {
              name: 'cont-seq',
              timeline: JSON.stringify({version: 1, boxes: [{id: 'b1', frames: 39, prompt: 'One'}]}),
            },
          },
          '2': {class_type: 'H3C_SaveSegment', inputs: {images: ['1', 0]}},
        },
      };
    },
    async fetchImpl(url) {
      if (url === '/object_info') {
        return {ok: true, status: 200, json: async () => ({H3C_SaveSegment: {output_node: true}}), text: async () => '{}'};
      }
      if (url === '/prompt') {
        promptSeq += 1;
        const pid = `cont-prompt-${promptSeq}`;
        return {ok: true, status: 200, json: async () => ({prompt_id: pid}), text: async () => JSON.stringify({prompt_id: pid})};
      }
      return {ok: true, status: 200, json: async () => ({ok: true}), text: async () => '{"ok":true}'};
    },
  });

  registerHooks({
    resolve(specifier, context, nextResolve) {
      if (specifier.endsWith('/scripts/app.js')) return {shortCircuit: true, url: 'h3c-cont-mock://app.js'};
      if (specifier.endsWith('/scripts/api.js')) return {shortCircuit: true, url: 'h3c-cont-mock://api.js'};
      return nextResolve(specifier, context);
    },
    load(url, context, nextLoad) {
      if (url === 'h3c-cont-mock://app.js') {
        return {
          shortCircuit: true,
          format: 'module',
          source: `
            const m = globalThis.__h3cContExportMock;
            export const app = {
              get rootGraph() { return m.rootGraph; },
              get graph() { return m.rootGraph; },
              canvas: { pause_rendering: false, setDirty() {} },
              ui: { settings: { getSettingValue() { return false; }, setSettingValue() {} } },
              registerExtension(ext) { m.extensions.push(ext); },
              graphToPrompt: (...args) => m.graphToPrompt(...args),
            };
          `,
        };
      }
      if (url === 'h3c-cont-mock://api.js') {
        return {
          shortCircuit: true,
          format: 'module',
          source: `
            const m = globalThis.__h3cContExportMock;
            export const api = {
              clientId: 'cont-test-client',
              apiURL(path) { return path; },
              addEventListener(type, fn) {
                if (!m.listeners.has(type)) m.listeners.set(type, new Set());
                m.listeners.get(type).add(fn);
              },
              removeEventListener(type, fn) { m.listeners.get(type)?.delete(fn); },
              async fetchApi(url, init = {}) { return m.fetchImpl(url, init); },
            };
          `,
        };
      }
      return nextLoad(url, context);
    },
  });

  const {TimelineHost} = await import('../../web/h3c_timeline.js');
  const ext = mock.extensions.find((item) => item.name === 'h3c.timeline');
  assert.ok(ext);
  ext.setup();

  const node = {
    id: 1,
    type: 'H3C_Timeline',
    title: 'Timeline',
    inputs: [],
    outputs: [],
    properties: {},
    size: [420, 120],
    widgets: [
      {name: 'name', value: 'cont-seq'},
      {name: 'timeline', value: JSON.stringify({version: 1, boxes: [{id: 'b1', frames: 39, prompt: 'One'}]})},
      {name: 'context_frames', value: 39},
    ],
    addWidget(type, name, value, cb, options = {}) { return {type, name, value, callback: cb, options}; },
    addDOMWidget(name, type, element, options = {}) { return {name, type, element, options}; },
    setDirtyCanvas() {},
  };
  mock.rootGraph = {_nodes: [node], links: new Map(), getNodeById: (id) => (id === 1 ? node : null)};
  node.graph = mock.rootGraph;

  const host = new TimelineHost(node);
  try {
    // 1) execution_error unlocks busy with error message and ignores unrelated prompt_id
    const q1 = await host.queueContinuousExport();
    assert.equal(q1.ok, true);
    assert.equal(q1.prompt_id, 'cont-prompt-1');
    assert.equal(host.continuousExportState.busy, true);
    assert.equal(host.continuousExportState.promptId, 'cont-prompt-1');

    mock.emit('execution_error', {prompt_id: 'unrelated-prompt', exception_message: 'Other error'});
    assert.equal(host.continuousExportState.busy, true, 'unrelated prompt error must not clear busy');

    mock.emit('execution_error', {prompt_id: 'cont-prompt-1', node_id: '1', node_type: 'H3C_Timeline', exception_message: 'VAE OOM'});
    assert.equal(host.continuousExportState.busy, false);
    assert.equal(host.continuousExportState.promptId, null);
    assert.match(host.continuousExportState.error ?? '', /VAE OOM/);

    // 1b) exportInterchange posts to /h3c/timeline/export/interchange and enforces projectAttached guard
    const interchangeCalls = [];
    const prevFetch = mock.fetchImpl;
    mock.fetchImpl = async (url, init = {}) => {
      interchangeCalls.push({url, method: init.method, body: JSON.parse(init.body || '{}')});
      return {
        async json() {
          return {
            ok: true,
            format: 'fcpxml',
            version: '1.11',
            filename: 'cont-seq.fcpxml',
            clips: 1,
            tracks: 1,
            transitions: 0,
            view: {filename: 'cont-seq.fcpxml', subfolder: 'h3_sequences/cont-seq', type: 'output'},
          };
        },
      };
    };
    const ir = await host.exportInterchange({format: 'fcpxml', media_path_mode: 'relative', start_tc_frames: 24, include_stems: true});
    assert.equal(ir.ok, true);
    assert.equal(interchangeCalls.length, 1);
    assert.equal(interchangeCalls[0].url, '/h3c/timeline/export/interchange');
    assert.equal(interchangeCalls[0].method, 'POST');
    assert.equal(interchangeCalls[0].body.format, 'fcpxml');
    assert.equal(interchangeCalls[0].body.media_path_mode, 'relative');
    assert.equal(interchangeCalls[0].body.start_tc_frames, 24);
    assert.equal(interchangeCalls[0].body.include_stems, true);

    host.projectAttached = true;
    const blocked = await host.exportInterchange({format: 'edl'});
    assert.equal(blocked.ok, false);
    assert.match(blocked.error, /attached/i);
    assert.equal(interchangeCalls.length, 1, 'attached project must not invoke interchange route');
    host.projectAttached = false;
    mock.fetchImpl = prevFetch;

    // 2) execution_interrupted unlocks busy with interruption notice
    const q2 = await host.queueContinuousExport();
    assert.equal(q2.ok, true);
    assert.equal(q2.prompt_id, 'cont-prompt-2');
    assert.equal(host.continuousExportState.busy, true);

    mock.emit('execution_interrupted', {prompt_id: 'cont-prompt-2'});
    assert.equal(host.continuousExportState.busy, false);
    assert.equal(host.continuousExportState.promptId, null);
    assert.match(host.continuousExportState.error ?? '', /interrupted/i);

    // 3) Recurring status poll reschedules while status.delivery_video.building is true and stops when false
    const scheduledDelays = [];
    const origSchedule = host.schedule.bind(host);
    host.schedule = (delay, opts) => { scheduledDelays.push({delay, opts}); };
    let deliveryBuilding = true;
    const origFetch = mock.fetchImpl;
    mock.fetchImpl = async (url, init) => {
      if (url === '/h3c/timeline/status') {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            ok: true,
            boxes: [{id: 'b1', status: 'done'}],
            delivery_video: deliveryBuilding
              ? {building: true}
              : {building: false, file: {filename: 'demo_delivery.mov', subfolder: 'h3_sequences/cont-seq', type: 'output'}},
          }),
        };
      }
      return origFetch(url, init);
    };
    try {
      await host.refresh({force: true});
      assert.equal(scheduledDelays.length, 1);
      assert.equal(scheduledDelays[0].delay, 15000);
      assert.equal(scheduledDelays[0].opts?.force, true);

      scheduledDelays.length = 0;
      deliveryBuilding = false;
      await host.refresh({force: true});
      assert.equal(scheduledDelays.length, 0);
    } finally {
      host.schedule = origSchedule;
      mock.fetchImpl = origFetch;
    }

    // 4) preflightContinuousExport posts active timeline JSON from requestBody() alongside export options
    const preflightBodies = [];
    const origFetch2 = mock.fetchImpl;
    mock.fetchImpl = async (url, init) => {
      if (url === '/h3c/timeline/continuous-export/preflight') {
        preflightBodies.push(JSON.parse(init.body));
        return {
          ok: true,
          status: 200,
          json: async () => ({
            ok: true,
            eligible: true,
            output_filename: 'cont-seq_continuous.mkv',
            warnings: ['cut_transitions', 'trim_in'],
            has_warnings: true,
          }),
        };
      }
      return origFetch2(url, init);
    };
    try {
      const pf = await host.preflightContinuousExport({container: 'mkv', audio_format: 'flac'});
      assert.equal(pf.ok, true);
      assert.equal(pf.output_filename, 'cont-seq_continuous.mkv');
      assert.equal(preflightBodies.length, 1);
      assert.equal(preflightBodies[0].name, 'cont-seq');
      assert.equal(preflightBodies[0].timeline, host.requestBody().timeline);
      assert.equal(preflightBodies[0].container, 'mkv');
      assert.equal(preflightBodies[0].audio_format, 'flac');
    } finally {
      mock.fetchImpl = origFetch2;
    }
  } finally {
    node.onRemoved?.();
  }
});

test('Studio.requestContinuousExport opens confirmation dialog when timeline-only edits exist', async () => {
  const preflightTimelineOnly = {
    ok: true,
    eligible: true,
    warnings: ['cut_transitions', 'trim_in', 'audio_clips'],
    has_warnings: true,
    output_filename: 'seq_continuous.mp4',
  };
  const status = {
    ok: true,
    boxes: [{id: 'a', status: 'done'}, {id: 'b', status: 'done'}],
    video_export: {mode: 'full', can_build: true, ready: false, master_ready: false, building: false},
  };
  const {studio, confirmCalls, queueCalls} = makeStudio({
    status,
    preflightResult: preflightTimelineOnly,
    confirmResult: false,
  });
  const res = await studio.requestContinuousExport();
  assert.equal(res.cancelled, true);
  assert.equal(confirmCalls.length, 1);
  assert.match(confirmCalls[0].msg, /cut_transitions, trim_in, audio_clips/);
  assert.equal(queueCalls.length, 0);
});

test('Studio Continuous Export opens focus-managed modal instead of globalThis.confirm when confirmAction is unset', async () => {
  const preflightWithWarnings = {
    ok: true,
    eligible: true,
    warnings: ['bridges', 'layers'],
    has_warnings: true,
  };
  const status = {
    ok: true,
    boxes: [{id: 'a', status: 'done'}],
    video_export: {mode: 'full', can_build: true, ready: false, master_ready: false, building: false},
  };

  let nativeConfirmCalled = false;
  const prevConfirm = globalThis.confirm;
  globalThis.confirm = () => { nativeConfirmCalled = true; return true; };

  try {
    // Cancel via modal Cancel button
    const cancelCase = makeStudio({status, preflightResult: preflightWithWarnings});
    cancelCase.studio.confirmAction = null;
    cancelCase.studio.root = document.createElement('div');
    const cancelPromise = cancelCase.studio.requestContinuousExport();
    await new Promise(r => setTimeout(r, 0));
    assert.ok(cancelCase.studio.exportConfirmDialog, 'modal dialog must open');
    assert.equal(nativeConfirmCalled, false, 'globalThis.confirm must never be called');
    assert.match(cancelCase.studio.exportConfirmDialog.textContent, /bridges/);
    assert.match(cancelCase.studio.exportConfirmDialog.textContent, /layers/);
    const cancelBtn = findAll(cancelCase.studio.exportConfirmDialog, n => n.tagName === 'BUTTON' && n.textContent === 'Cancel')[0];
    assert.ok(cancelBtn);
    cancelBtn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
    const resCancel = await cancelPromise;
    assert.equal(resCancel.cancelled, true);
    assert.equal(cancelCase.queueCalls.length, 0);
    assert.equal(cancelCase.studio.exportConfirmDialog, null);

    // Proceed via modal Proceed button
    const proceedCase = makeStudio({status, preflightResult: preflightWithWarnings});
    proceedCase.studio.confirmAction = null;
    proceedCase.studio.root = document.createElement('div');
    const proceedPromise = proceedCase.studio.requestContinuousExport();
    await new Promise(r => setTimeout(r, 0));
    assert.ok(proceedCase.studio.exportConfirmDialog);
    const proceedBtn = findAll(proceedCase.studio.exportConfirmDialog, n => n.tagName === 'BUTTON' && n.textContent === 'Proceed')[0];
    assert.ok(proceedBtn);
    proceedBtn.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
    const resProceed = await proceedPromise;
    assert.equal(resProceed.ok, true);
    assert.equal(proceedCase.queueCalls.length, 1);
    assert.equal(proceedCase.studio.exportConfirmDialog, null);
    assert.equal(nativeConfirmCalled, false);
  } finally {
    globalThis.confirm = prevConfirm;
  }
});

test('ContinuousExportClient shows live notices during preflight/running, supports Cancel with /interrupt and AbortSignal, and preserves focus', async () => {
  const fetchCalls = [];
  let currentScope = {projectId: 'proj-a', sequence: 'seq-a'};
  let preflightSignal = null;
  let resolvePreflight = null;

  const {studio} = makeStudio({
    status: {
      ok: true,
      boxes: [{id: 'a', status: 'done'}, {id: 'b', status: 'done'}],
      video_export: {mode: 'full', can_build: true, ready: false, master_ready: false, building: false},
    },
  });
  studio.exportButton.hidden = false;
  studio.exportButton.disabled = false;
  let focusedEl = null;
  studio.exportButton.focus = () => { focusedEl = studio.exportButton; };
  studio.continuousExportCancelButton.focus = () => { focusedEl = studio.continuousExportCancelButton; };
  const dialog = studio.openExportDialog();
  const quickContinuousBtn = findAll(dialog, (n) => n.classList?.contains('h3cx-export-quick-continuous'))[0];
  assert.ok(quickContinuousBtn);

  const client = new ContinuousExportClient({
    getScope: () => currentScope,
    getNodeId: () => '1',
    fetchImpl: async (url, init = {}) => {
      fetchCalls.push({url, init});
      return {ok: true, status: 200, json: async () => ({}), text: async () => '{}'};
    },
    onChange: () => studio.refresh(),
  });
  studio.host.continuousExportClient = client;
  studio.host.projectId = 'proj-a';
  studio.host.sequenceName = () => currentScope.sequence;
  studio.host.preflightContinuousExport = (_opts, {signal} = {}) => {
    preflightSignal = signal;
    return new Promise((resolve, reject) => {
      resolvePreflight = resolve;
      signal?.addEventListener?.('abort', () => {
        const err = new Error('Aborted');
        err.name = 'AbortError';
        reject(err);
      });
    });
  };
  studio.host.queueContinuousExport = async (_opts, {generation} = {}) => {
    client.beginQueuing('prompt-live-1', {generation});
    client.markRunning('prompt-live-1', generation);
    return {ok: true, prompt_id: 'prompt-live-1'};
  };
  studio.host.cancelContinuousExport = () => client.cancel();

  // 1) Starting preflight immediately shows checking notice & cancel button while continuous export trigger is busy
  const req1 = studio.requestContinuousExport();
  assert.equal(client.phase, 'checking');
  assert.equal(studio.exportButton.getAttribute('aria-busy'), 'true');
  assert.equal(quickContinuousBtn.disabled, true);
  assert.equal(quickContinuousBtn.getAttribute('aria-busy'), 'true');
  assert.equal(studio.continuousExportNote.hidden, false);
  assert.match(studio.continuousExportNote.textContent, /Checking sequence/i);
  assert.equal(studio.continuousExportCancelButton.hidden, false);
  assert.ok(preflightSignal);
  assert.equal(preflightSignal.aborted, false);

  // 2) Cancelling during preflight aborts the request, hides cancel button, restores focus, and shows cancelled notice
  const prevActive = document.activeElement;
  document.activeElement = studio.continuousExportCancelButton;
  try {
    await studio.cancelContinuousExport();
    await req1;
  } finally {
    document.activeElement = prevActive;
  }
  assert.equal(preflightSignal.aborted, true);
  assert.equal(client.phase, 'cancelled');
  assert.equal(client.busy, false);
  assert.equal(studio.exportButton.getAttribute('aria-busy'), 'false');
  assert.equal(quickContinuousBtn.disabled, false);
  assert.equal(studio.continuousExportCancelButton.hidden, true);
  assert.equal(focusedEl, studio.exportButton);
  assert.equal(studio.continuousExportNote.hidden, false);
  assert.match(studio.continuousExportNote.textContent, /cancelled/i);

  // 3) Completing preflight transitions to running with visible notice, and Cancel calls /interrupt
  studio.host.preflightContinuousExport = async () => ({ok: true, eligible: true, warnings: []});
  const req2 = await studio.requestContinuousExport();
  assert.equal(req2.ok, true);
  assert.equal(client.phase, 'running');
  assert.equal(studio.exportButton.getAttribute('aria-busy'), 'true');
  assert.equal(quickContinuousBtn.disabled, true);
  assert.equal(studio.continuousExportNote.hidden, false);
  assert.match(studio.continuousExportNote.textContent, /Exporting continuous latent master/i);
  assert.equal(studio.continuousExportCancelButton.hidden, false);

  await studio.cancelContinuousExport();
  assert.equal(client.phase, 'cancelled');
  assert.equal(client.busy, false);
  assert.equal(studio.exportButton.getAttribute('aria-busy'), 'false');
  assert.equal(quickContinuousBtn.disabled, false);
  assert.equal(studio.continuousExportCancelButton.hidden, true);
  assert.ok(fetchCalls.some((c) => c.url === '/interrupt' && JSON.parse(c.init.body).prompt_id === 'prompt-live-1'));
  studio.closeExportDialog();
  client.dispose();
});

test('ContinuousExportClient reconciles success, error, and gone states from /queue and /history/{id} on visibilitychange and watchdog', async () => {
  const intervals = [];
  const cleared = [];
  let nextTimerId = 1;
  let queuePayload = {queue_running: [], queue_pending: []};
  let historyPayload = {};

  const {studio} = makeStudio({
    status: {
      ok: true,
      boxes: [{id: 'a', status: 'done'}],
      video_export: {mode: 'full', can_build: true, ready: false, master_ready: false, building: false},
    },
  });
  studio.host.projectId = 'proj-rec';
  studio.host.sequenceName = () => 'seq-rec';

  const client = new ContinuousExportClient({
    getScope: () => ({projectId: 'proj-rec', sequence: 'seq-rec'}),
    getNodeId: () => '7',
    fetchImpl: async (url) => {
      if (url === '/queue') {
        return {ok: true, status: 200, json: async () => queuePayload};
      }
      if (url.startsWith('/history/')) {
        return {ok: true, status: 200, json: async () => historyPayload};
      }
      return {ok: true, status: 200, json: async () => ({})};
    },
    onChange: () => studio.refresh(),
    setIntervalFn: (fn, ms) => {
      const id = nextTimerId++;
      intervals.push({id, fn, ms});
      return id;
    },
    clearIntervalFn: (id) => { cleared.push(id); },
  });
  studio.host.continuousExportClient = client;

  // 1) Export finishes while tab is hidden -> reconcile recovers h3c_continuous_export output & enables links
  const g1 = client.beginQueuing('p-done');
  client.markRunning('p-done', g1);
  assert.equal(client.hasWatchdog, true);
  assert.equal(intervals.length, 1);

  queuePayload = {queue_running: [], queue_pending: []};
  historyPayload = {
    'p-done': {
      status: {status_str: 'success'},
      outputs: {
        '7': {
          h3c_continuous_export: [{
            ok: true,
            info: 'Continuous latent master: /out/seq-rec_continuous.mp4 — 1 scene.',
            file: {filename: 'seq-rec_continuous.mp4', subfolder: 'h3_sequences/seq-rec', type: 'output'},
          }],
        },
      },
    },
  };
  await client.reconcile();
  assert.equal(client.phase, 'complete');
  assert.equal(client.busy, false);
  assert.equal(client.hasWatchdog, false);
  const dialog = studio.openExportDialog();
  const contLink = findAll(dialog, (n) => n.tagName === 'A' && n.download === 'seq-rec_continuous.mp4')[0];
  assert.ok(contLink, 'Continuous MP4 download chip should appear in Export dialog');
  assert.match(studio.continuousExportNote.textContent, /1 scene/);
  studio.closeExportDialog();

  // 2) Export fails while WebSocket is disconnected -> watchdog tick clears busy and shows failure reason
  const g2 = client.beginQueuing('p-err');
  client.markRunning('p-err', g2);
  historyPayload = {
    'p-err': {
      status: {
        status_str: 'error',
        messages: [['execution_error', {exception_message: 'CUDA out of memory'}]],
      },
      outputs: {},
    },
  };
  await intervals[intervals.length - 1].fn();
  // Wait microtask tick for async reconcile invoked by watchdog
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(client.phase, 'error');
  assert.equal(client.busy, false);
  assert.match(client.error ?? '', /CUDA out of memory/);
  assert.match(studio.continuousExportNote.textContent, /CUDA out of memory/);

  // 3) Export disappears from queue & history -> clears busy with recovery message
  const g3 = client.beginQueuing('p-gone');
  client.markRunning('p-gone', g3);
  historyPayload = {};
  await client.reconcile();
  assert.equal(client.phase, 'error');
  assert.equal(client.busy, false);
  assert.match(client.error ?? '', /no longer in the ComfyUI queue/i);

  // 4) dispose() clears active watchdog timer
  const g4 = client.beginQueuing('p-disp');
  client.markRunning('p-disp', g4);
  const activeTimerId = intervals[intervals.length - 1].id;
  client.dispose();
  assert.ok(cleared.includes(activeTimerId));
});

test('parsePreflightResponse handles HTTP 502 HTML and invalid JSON without throwing SyntaxError', async () => {
  const html502 = await parsePreflightResponse({
    ok: false,
    status: 502,
    statusText: 'Bad Gateway',
    text: async () => '<html><head><title>502 Bad Gateway</title></head><body><h1>502 Bad Gateway</h1></body></html>',
  });
  assert.equal(html502.ok, false);
  assert.equal(html502.status, 502);
  assert.match(html502.error, /502/);
  assert.match(html502.error, /Bad Gateway/);

  const badJson200 = await parsePreflightResponse({
    ok: true,
    status: 200,
    text: async () => '<html>unexpected proxy page</html>',
  });
  assert.equal(badJson200.ok, false);
  assert.match(badJson200.error, /non-JSON|invalid JSON/i);
});

test('Project switching and blank draft reset clear continuous export links/notes and ignore stale callbacks', () => {
  let activeProject = {projectId: 'proj-1', sequence: 'seq-1'};
  const {studio} = makeStudio({
    status: {
      ok: true,
      boxes: [{id: 'a', status: 'done'}],
      video_export: {mode: 'full', can_build: true, ready: false, master_ready: false, building: false},
    },
  });
  const client = new ContinuousExportClient({
    getScope: () => activeProject,
    onChange: () => studio.refresh(),
  });
  studio.host.continuousExportClient = client;
  Object.defineProperty(studio.host, 'projectId', {get: () => activeProject.projectId});
  studio.host.sequenceName = () => activeProject.sequence;
  studio.host.node = {properties: {}, setDirtyCanvas() {}};
  studio.host.projectStore = {bind() {}, cancelPending() {}};
  studio.host.saved = {clearConflict() {}, cancelPending() {}};
  studio.host.writeTimeline = () => {};
  studio.host.editor.load = () => {};
  studio.host.editor.setStatus = () => {};

  const dialog = studio.openExportDialog();
  const hasContChip = () => findAll(dialog, (n) => n.tagName === 'A' && n.download === 'seq-1_continuous.mp4').length > 0;

  client.handleExecuted({
    ok: true,
    info: 'Exported seq-1',
    file: {filename: 'seq-1_continuous.mp4', subfolder: 'h3_sequences/seq-1', type: 'output'},
  });
  assert.equal(hasContChip(), true);
  assert.equal(studio.continuousExportNote.hidden, false);

  // Even before reset, switching scope hides prior project's links/notice
  activeProject = {projectId: 'proj-2', sequence: 'seq-2'};
  studio.refresh();
  assert.equal(hasContChip(), false);
  assert.equal(studio.continuousExportNote.hidden, true);

  // bindProjectState resets client cleanly
  activeProject = {projectId: 'proj-1', sequence: 'seq-1'};
  studio.refresh();
  assert.equal(hasContChip(), true);
  bindProjectState(studio.host, {id: 'proj-2', sequence: 'seq-2', revision: 1, timeline: {version: 1, prompt: '', boxes: []}});
  activeProject = {projectId: 'proj-2', sequence: 'seq-2'};
  studio.refresh();
  assert.equal(client.phase, 'idle');
  assert.equal(hasContChip(), false);
  assert.equal(studio.continuousExportNote.hidden, true);
  studio.closeExportDialog();

  // Stale handleExecuted from prior project while busy on proj-2 is ignored
  const gen = client.beginQueuing('p-proj2');
  client.markRunning('p-proj2', gen);
  const accepted = client.handleExecuted(
    {ok: true, info: 'Stale proj-1', file: {filename: 'stale.mp4', subfolder: '', type: 'output'}},
    {scope: {projectId: 'proj-1', sequence: 'seq-1'}},
  );
  assert.equal(accepted, false);
  assert.equal(client.phase, 'running');

  // resetToBlankDraft clears client
  resetToBlankDraft(studio.host, {title: 'Fresh Draft'});
  assert.equal(client.phase, 'idle');
  assert.equal(client.busy, false);
  client.dispose();
});

test('TimelineHost pre-binds promptId before /prompt resolves, blocks newProjectBusy while exporting, and handles HTTP 502 preflight', async () => {
  const mock = globalThis.__h3cContExportMock;
  assert.ok(mock, 'TimelineHost mock must be registered by earlier test');
  const {TimelineHost} = await import('../../web/h3c_timeline.js');

  const node = {
    id: 9,
    type: 'H3C_Timeline',
    title: 'Timeline',
    inputs: [],
    outputs: [],
    properties: {},
    size: [420, 120],
    widgets: [
      {name: 'name', value: 'fast-err-seq'},
      {name: 'timeline', value: JSON.stringify({version: 1, boxes: [{id: 'b1', frames: 39, prompt: 'One'}]})},
      {name: 'context_frames', value: 39},
    ],
    addWidget(type, name, value, cb, options = {}) { return {type, name, value, callback: cb, options}; },
    addDOMWidget(name, type, element, options = {}) { return {name, type, element, options}; },
    setDirtyCanvas() {},
  };
  const prevRootGraph = mock.rootGraph;
  const prevFetch = mock.fetchImpl;
  const prevGraphToPrompt = mock.graphToPrompt;
  mock.rootGraph = {_nodes: [node], links: new Map(), getNodeById: (id) => (id === 9 ? node : null)};
  node.graph = mock.rootGraph;
  mock.graphToPrompt = async () => ({
    workflow: {nodes: [{id: 9, type: 'H3C_Timeline'}, {id: 10, type: 'H3C_SaveSegment'}]},
    output: {
      '9': {
        class_type: 'H3C_Timeline',
        inputs: {
          name: 'fast-err-seq',
          timeline: JSON.stringify({version: 1, boxes: [{id: 'b1', frames: 39, prompt: 'One'}]}),
        },
      },
      '10': {class_type: 'H3C_SaveSegment', inputs: {images: ['9', 0]}},
    },
  });

  const host = new TimelineHost(node);
  try {
    // 1) Fast execution_error arriving BEFORE /prompt resolves still matches pre-bound promptId
    let releasePrompt = null;
    let postedPromptId = null;
    mock.fetchImpl = async (url, init = {}) => {
      if (url === '/object_info') {
        return {ok: true, status: 200, json: async () => ({H3C_SaveSegment: {output_node: true}}), text: async () => '{}'};
      }
      if (url === '/prompt') {
        postedPromptId = JSON.parse(init.body).prompt_id;
        return new Promise((resolve) => {
          releasePrompt = () => resolve({
            ok: true,
            status: 200,
            json: async () => ({prompt_id: postedPromptId}),
            text: async () => JSON.stringify({prompt_id: postedPromptId}),
          });
        });
      }
      if (url === '/h3c/timeline/continuous-export/preflight') {
        return {
          ok: false,
          status: 502,
          statusText: 'Bad Gateway',
          text: async () => '<html><body>502 Bad Gateway</body></html>',
        };
      }
      return {ok: true, status: 200, json: async () => ({ok: true}), text: async () => '{"ok":true}'};
    };

    const queuePromise = host.queueContinuousExport();
    // Wait until /prompt has been posted
    for (let i = 0; i < 20 && !postedPromptId; i += 1) {
      await new Promise((r) => setTimeout(r, 5));
    }
    assert.ok(postedPromptId, 'prompt_id must be generated and posted');
    assert.equal(host.continuousExportState.busy, true);
    assert.equal(host.continuousExportState.promptId, postedPromptId);
    assert.ok(host.newProjectBusy(), 'newProjectBusy() must block while Continuous Export is active');

    // Emit execution_error BEFORE /prompt resolves
    mock.emit('execution_error', {prompt_id: postedPromptId, exception_message: 'Fast VAE failure'});
    assert.equal(host.continuousExportState.busy, false);
    assert.match(host.continuousExportState.error ?? '', /Fast VAE failure/);

    // Resolving /prompt later must NOT re-enter running/busy state
    releasePrompt();
    await queuePromise;
    assert.equal(host.continuousExportState.busy, false);
    assert.match(host.continuousExportState.error ?? '', /Fast VAE failure/);
    assert.equal(host.newProjectBusy(), null);

    // 2) preflightContinuousExport returns structured {ok: false, error} on HTTP 502 HTML without SyntaxError
    const pf502 = await host.preflightContinuousExport();
    assert.equal(pf502.ok, false);
    assert.equal(pf502.status, 502);
    assert.match(pf502.error, /502/);
  } finally {
    node.onRemoved?.();
    assert.equal(host.continuousExportClient.hasWatchdog, false);
    mock.rootGraph = prevRootGraph;
    mock.fetchImpl = prevFetch;
    mock.graphToPrompt = prevGraphToPrompt;
  }
});

test('Studio.requestContinuousExport preserves read-only and projectAttached guards', async () => {
  const status = {
    ok: true,
    boxes: [{id: 'a', status: 'done'}],
    video_export: {mode: 'full', can_build: true, ready: false, master_ready: false, building: false},
  };
  const attached = makeStudio({status, projectAttached: true, preflightResult: {ok: true, eligible: true}});
  assert.equal(await attached.studio.requestContinuousExport(), null);
  assert.equal(attached.preflightCalls.length, 0);

  const ro = makeStudio({status, preflightResult: {ok: true, eligible: true}});
  ro.studio.host.editor.readOnly = ['future_feature'];
  assert.equal(await ro.studio.requestContinuousExport(), null);
  assert.equal(ro.preflightCalls.length, 0);
});
