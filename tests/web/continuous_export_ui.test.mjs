import test from 'node:test';
import assert from 'node:assert/strict';
import {findAll, installDom} from './fake_dom.mjs';
import {buildRunRequest} from '../../web/h3c_timeline_editor.mjs';
import {Studio} from '../../web/h3c_studio.mjs';
import {idleWatch} from '../../web/h3c_render_watch.mjs';

installDom();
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

test('Studio Continuous Export button stays visible when rendered clips exist even after master_ready', () => {
  const {studio} = makeStudio({
    status: {
      ok: true,
      boxes: [{id: 'a', status: 'done'}, {id: 'b', status: 'done'}],
      video_export: {mode: 'full', can_build: true, ready: true, master_ready: true, building: false},
    },
  });
  studio.refresh();
  assert.equal(studio.exportMasterButton.hidden, true);
  assert.equal(studio.continuousExportButton.hidden, false);
  assert.equal(studio.continuousExportButton.disabled, false);
  assert.equal(studio.continuousExportButton.textContent, 'Continuous Export');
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
  const resOk = await confirmed.studio.requestContinuousExport();
  assert.equal(resOk.ok, true);
  assert.equal(confirmed.confirmCalls.length, 1);
  assert.equal(confirmed.queueCalls.length, 1);
  assert.equal(confirmed.studio.continuousExportButton.disabled, true);
  assert.equal(confirmed.studio.continuousExportButton.getAttribute('aria-busy'), 'true');
  assert.equal(confirmed.studio.continuousExportButton.textContent, 'Exporting continuous…');
  assert.equal(confirmed.studio.exportProgress.hidden, false);

  // Completion surfaces Open/Download links and info notes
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
  assert.equal(confirmed.studio.continuousExportButton.disabled, false);
  assert.equal(confirmed.studio.continuousExportLinks.hidden, false);
  assert.equal(
    confirmed.studio.continuousExportDownload.href,
    '/view?filename=seq_continuous.mp4&subfolder=h3_sequences/seq&type=output',
  );
  assert.equal(confirmed.studio.continuousExportDownload.download, 'seq_continuous.mp4');
  assert.match(confirmed.studio.continuousExportNote.textContent, /2 scenes \(1, 2\)/);
});
