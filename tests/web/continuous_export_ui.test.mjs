import test from 'node:test';
import assert from 'node:assert/strict';
import {registerHooks} from 'node:module';
import {findAll, installDom} from './fake_dom.mjs';
import {buildRunRequest} from '../../web/h3c_timeline_editor.mjs';
import {Studio} from '../../web/h3c_studio.mjs';
import {idleWatch} from '../../web/h3c_render_watch.mjs';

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
    'screen', 'badge', 'hint', 'fullButton', 'exportMasterButton', 'continuousExportButton',
    'continuousExportLinks', 'continuousExportOpen', 'continuousExportDownload', 'continuousExportNote',
    'takeButton', 'switchButton', 'fullLinks', 'takeLinks', 'takeOpen', 'takeDownload',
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
