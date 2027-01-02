import assert from 'node:assert/strict';
import test from 'node:test';
import { installDom } from './fake_dom.mjs';
import {
  DEFAULT_STALL_MS,
  MIN_ETA_STEPS,
  WATCH_EVENTS,
  effectiveStepMs,
  estimateRemainingMs,
  formatDuration,
  idleWatch,
  liveBadge,
  progressText,
  stageLabel,
  watchEvent,
  watchForPrompt,
  watchStatus,
} from '../../web/h3c_render_watch.mjs';
import { batchProgressText } from '../../web/h3c_batch_client.mjs';
import { Studio } from '../../web/h3c_studio.mjs';

test('WATCH_EVENTS includes reconnecting, reconnected, progress_state, and b_preview_with_metadata', () => {
  for (const eventName of ['reconnecting', 'reconnected', 'progress_state', 'b_preview_with_metadata']) {
    assert.equal(WATCH_EVENTS.includes(eventName), true, `WATCH_EVENTS must include ${eventName}`);
  }
});

test('stageLabel maps ComfyUI titles and node types to concise stage labels', () => {
  assert.equal(stageLabel('Load Checkpoint', 'CheckpointLoaderSimple'), 'Loading model');
  assert.equal(stageLabel('', 'UNETLoader'), 'Loading model');
  assert.equal(stageLabel('CLIP Text Encode (Prompt)', 'CLIPTextEncode'), 'Encoding prompt');
  assert.equal(stageLabel('KSampler', 'KSampler'), 'Sampling');
  assert.equal(stageLabel('', 'WanVideoSampler'), 'Sampling');
  assert.equal(stageLabel('VAE Decode', 'VAEDecode'), 'Decoding video');
  assert.equal(stageLabel('', 'VHS_VideoCombine'), 'Saving output');
  assert.equal(stageLabel('Save Segment', 'H3C_SaveSegment'), 'Saving output');
  assert.equal(stageLabel('RIFE VFI', 'RIFE VFI'), 'Refining video');
  assert.equal(stageLabel('Custom Node Title', 'CustomType'), 'Custom Node Title');
  assert.equal(stageLabel('', ''), '');
});

test('watchEvent records executing nodeId, resets step timing on node change, and computes EWMA ETA after 2 completed steps', () => {
  let w = idleWatch();
  w = watchEvent(w, 'execution_start', { prompt_id: 'p1' }, 1000);
  assert.equal(w.running, true);
  assert.equal(w.startedAt, 1000);
  assert.equal(w.lastEventAt, 1000);
  assert.equal(w.nodeId, null);

  // Model load node (non-sampling)
  w = watchEvent(w, 'executing', '10', 2000);
  assert.equal(w.nodeId, '10');
  assert.equal(w.step, 0);
  assert.equal(w.total, 0);
  assert.equal(w.lastEventAt, 2000);

  const titles = { '10': 'Load Diffusion Model', '20': 'KSampler', '30': 'VAE Decode' };
  const types = { '10': 'UNETLoader', '20': 'KSampler', '30': 'VAEDecode' };
  assert.equal(
    progressText(w, 2, (id) => titles[id] ?? '', null, { nowMs: 15000, nodeTypeOf: (id) => types[id] ?? '' }),
    'Rendering clip 2 · Loading model · 14s',
  );

  // Switch to sampler node
  w = watchEvent(w, 'executing', '20', 16000);
  assert.equal(w.nodeId, '20');
  assert.equal(w.step, 0);
  assert.equal(w.total, 0);

  // Step 1 -> no ETA yet (requires >= MIN_ETA_STEPS completed steps)
  w = watchEvent(w, 'progress', { prompt_id: 'p1', node: '20', value: 1, max: 10 }, 18000);
  assert.equal(MIN_ETA_STEPS, 2);
  assert.equal(w.step, 1);
  assert.equal(w.total, 10);
  assert.equal(effectiveStepMs(w), null);
  assert.equal(estimateRemainingMs(w), null);
  assert.equal(
    progressText(w, 2, (id) => titles[id] ?? '', null, { nowMs: 18000, nodeTypeOf: (id) => types[id] ?? '' }),
    'Rendering clip 2 · Sampling · step 1 of 10 · 17s',
  );

  // Step 2 (2000ms after step 1) -> EWMA stepMs = 2000ms, 8 steps left = 16s ETA
  w = watchEvent(w, 'progress', { prompt_id: 'p1', node: '20', value: 2, max: 10 }, 20000);
  assert.equal(w.stepMs, 2000);
  assert.equal(effectiveStepMs(w), 2000);
  assert.equal(estimateRemainingMs(w), 16000);
  assert.equal(
    progressText(w, 2, (id) => titles[id] ?? '', null, { nowMs: 20000, nodeTypeOf: (id) => types[id] ?? '' }),
    'Rendering clip 2 · Sampling · step 2 of 10 · 19s · ~16s left',
  );

  // Step 3 (3000ms after step 2) -> EWMA smooths 2000 -> 0.35*3000 + 0.65*2000 = 2350ms
  w = watchEvent(w, 'progress', { prompt_id: 'p1', node: '20', value: 3, max: 10 }, 23000);
  assert.equal(Math.round(w.stepMs), 2350);

  // Core b_preview uses EWMA ETA in liveBadge without requiring KJNodes avg_step_ms
  const blob = new Blob(['jpeg'], { type: 'image/jpeg' });
  w = watchEvent(w, 'b_preview', blob, 23200);
  assert.equal(w.preview.source, 'core');
  assert.equal(w.preview.msPerStep, null);
  assert.equal(w.lastEventAt, 23200);
  assert.equal(liveBadge(w, 2), 'Live · clip 2 · step 3 of 10 · about 16s left');

  // Switch to VAE Decode -> clears step/total/stepMs so stage switches cleanly to Decoding video
  w = watchEvent(w, 'executing', '30', 40000);
  assert.equal(w.nodeId, '30');
  assert.equal(w.step, 0);
  assert.equal(w.total, 0);
  assert.equal(w.stepMs, null);
  assert.equal(
    progressText(w, 2, (id) => titles[id] ?? '', null, { nowMs: 45000, nodeTypeOf: (id) => types[id] ?? '' }),
    'Rendering clip 2 · Decoding video · 44s',
  );
});

test('watchEvent handles progress_state and b_preview_with_metadata and prefers KJNodes avg_step_ms when present', () => {
  let w = watchEvent(idleWatch(), 'execution_start', { prompt_id: 'p-ps' }, 1000);
  w = watchEvent(w, 'progress_state', {
    prompt_id: 'p-ps',
    nodes: {
      '5': { state: 'finished', value: 1, max: 1, node_id: '5' },
      '8': { state: 'running', value: 1, max: 8, node_id: '8', display_node_id: '8' },
    },
  }, 3000);
  assert.equal(w.nodeId, '8');
  assert.equal(w.step, 1);
  assert.equal(w.total, 8);
  assert.equal(estimateRemainingMs(w), null);

  w = watchEvent(w, 'progress_state', {
    prompt_id: 'p-ps',
    nodes: {
      '8': { state: 'running', value: 2, max: 8, node_id: '8' },
    },
  }, 5500);
  assert.equal(w.step, 2);
  assert.equal(w.stepMs, 2500);
  assert.equal(estimateRemainingMs(w), 15000);

  const blob = new Blob(['meta-frame'], { type: 'image/webp' });
  w = watchEvent(w, 'b_preview_with_metadata', { blob, nodeId: '8', promptId: 'p-ps' }, 5600);
  assert.equal(w.preview.source, 'core');
  assert.equal(w.preview.mime, 'image/webp');
  assert.equal(w.lastEventAt, 5600);
  assert.equal(liveBadge(w, 1), 'Live · clip 1 · step 2 of 8 · about 15s left');

  // KJNodes avg_step_ms overrides EWMA when present
  w = watchEvent(w, 'kj_preview_override', {
    image: 'abc',
    mime: 'image/webp',
    step: 2,
    total: 8,
    avg_step_ms: 1000,
  }, 5700);
  assert.equal(effectiveStepMs(w), 1000);
  assert.equal(liveBadge(w, 1), 'Live · clip 1 · step 2 of 8 · about 6s left');
});

test('batchProgressText includes stage label, elapsed time, and EWMA ETA across sampling and non-sampling stages', () => {
  const batch = {
    state: 'running',
    total_steps: 5,
    current_index: 1,
    completed_steps: 1,
    current_label: 'Clip 2',
    current_prompt_id: 'bp-2',
    pause_requested: false,
  };
  const titles = { '10': 'CheckpointLoaderSimple', '20': 'KSampler' };

  // Non-sampling stage (total = 0)
  let w = watchEvent(idleWatch(), 'execution_start', { prompt_id: 'bp-2' }, 1000);
  w = watchEvent(w, 'executing', '10', 2000);
  assert.equal(
    batchProgressText(batch, w, { nowMs: 11000, titleOf: (id) => titles[id] ?? '' }),
    'Batch 2/5 · Clip 2 · Loading model · 10s',
  );

  // Sampling stage with EWMA ETA
  w = watchEvent(w, 'executing', '20', 12000);
  w = watchEvent(w, 'progress', { prompt_id: 'bp-2', value: 1, max: 10 }, 14000);
  w = watchEvent(w, 'progress', { prompt_id: 'bp-2', value: 2, max: 10 }, 17000);
  assert.equal(
    batchProgressText(batch, w, { nowMs: 17000, titleOf: (id) => titles[id] ?? '' }),
    'Batch 2/5 · Clip 2 · Sampling · step 2 of 10 · 16s · ~24s left',
  );
});

test('watchEvent tracks reconnecting/reconnected and watchStatus flags reconnect and stall warnings without cancelling', () => {
  let w = watchEvent(idleWatch(), 'execution_start', { prompt_id: 'p1' }, 1000);
  w = watchEvent(w, 'executing', '20', 2000);

  // Healthy within threshold
  assert.equal(watchStatus(w, { nowMs: 10000, stallMs: DEFAULT_STALL_MS }).state, 'ok');

  // Reconnecting immediately warns and propagates through watchForPrompt even for idle/other tabs
  w = watchEvent(w, 'reconnecting', null, 12000);
  assert.equal(w.connection, 'reconnecting');
  assert.equal(w.running, true, 'reconnecting must not cancel running state');
  const reconnStatus = watchStatus(w, { nowMs: 13000 });
  assert.equal(reconnStatus.state, 'reconnecting');
  assert.equal(reconnStatus.warn, true);
  assert.equal(reconnStatus.label, 'Reconnecting…');

  const otherTab = watchForPrompt(w, new Set(['p-other']));
  assert.equal(otherTab.connection, 'reconnecting');

  // Reconnected clears warning and refreshes lastEventAt
  w = watchEvent(w, 'reconnected', null, 15000);
  assert.equal(w.connection, 'connected');
  assert.equal(w.lastEventAt, 15000);
  assert.equal(watchStatus(w, { nowMs: 16000 }).state, 'ok');

  // Silence past stall threshold flags non-destructive stall warning
  const stalled = watchStatus(w, { nowMs: 15000 + DEFAULT_STALL_MS + 5000, stallMs: DEFAULT_STALL_MS });
  assert.equal(stalled.state, 'stalled');
  assert.equal(stalled.warn, true);
  assert.equal(stalled.label, 'No progress (35s)');
  assert.equal(w.running, true);
  assert.equal(w.stopped, false);

  // Next progress event clears stall warning
  w = watchEvent(w, 'progress', { prompt_id: 'p1', value: 1, max: 10 }, 51000);
  assert.equal(watchStatus(w, { nowMs: 52000, stallMs: DEFAULT_STALL_MS }).state, 'ok');
});

test('formatDuration formats seconds, minutes, and hours cleanly', () => {
  assert.equal(formatDuration(0), '0s');
  assert.equal(formatDuration(14600), '15s');
  assert.equal(formatDuration(125000), '2m 05s');
  assert.equal(formatDuration(3720000), '1h 02m');
});

test('Studio.refresh renders determinate/indeterminate inline progress bar even when livePip is hidden, and toggles connection/stall pill', () => {
  installDom();
  const body = document.createElement('body');
  document.body = body;
  document.documentElement = document.createElement('html');
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.close ??= function close() { this.open = false; };
  proto.showModal ??= function showModal() { this.open = true; };
  proto.querySelector ??= () => null;
  proto.querySelectorAll ??= () => [];
  const patchStyle = (node) => {
    node.style.setProperty ??= function setProperty(k, v) { this[k] = v; };
    node.style.removeProperty ??= function removeProperty(k) { delete this[k]; };
    return node;
  };
  patchStyle(body);
  patchStyle(document.documentElement);
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => patchStyle(origCreate(tag));
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  document.querySelector ??= () => null;
  globalThis.window = globalThis;
  globalThis.innerWidth = 1280;
  globalThis.innerHeight = 800;
  globalThis.addEventListener ??= () => {};
  globalThis.removeEventListener ??= () => {};
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.MutationObserver = class { observe() {} disconnect() {} };
  globalThis.localStorage = { getItem: () => null, setItem() {} };

  const studio = new Studio();
  studio.root.hidden = false;
  studio.refreshHistory = () => {};
  studio.showStory = () => {};
  studio.syncSaveStatus = () => {};
  studio.refreshProjectTrigger = () => {};
  studio.renderNavigation = () => {};
  studio.refreshPlayer = () => {};
  studio.giveBack = () => {};

  const now = performance.now();
  let currentWatch = idleWatch();
  let currentBatch = null;
  const titles = { '10': 'Load Model', '20': 'KSampler' };

  studio.host = {
    feedNote: null,
    feedMessage: null,
    watch: () => currentWatch,
    batchState: () => currentBatch,
    runningBox: () => 1,
    titleOf: (id) => titles[id] ?? '',
    nodeTypeOf: () => '',
    history: { endGroup() {} },
    editor: {
      host: { projectAttached: false },
      box: () => null,
      fullLink: { hidden: true, getAttribute: () => null },
      fullDownloadLink: { download: '' },
      partialVideo: null,
      previewVideo: null,
      status: null,
    },
  };

  // 1) Non-sampling stage (model load) -> indeterminate inline bar visible even with livePip hidden
  currentWatch = watchEvent(idleWatch(), 'execution_start', { prompt_id: 'p1' }, now - 5000);
  currentWatch = watchEvent(currentWatch, 'executing', '10', now - 4000);
  studio.livePip.hidden = true;
  studio.refresh();
  assert.equal(studio.livePip.hidden, true);
  assert.equal(studio.progressBar.hidden, false);
  assert.equal(studio.progressBar.classList.contains('is-indeterminate'), true);
  assert.equal(studio.progressBar.getAttribute('aria-valuenow'), null);
  assert.equal(studio.connectionPill.hidden, true);
  assert.match(studio.progressEl.textContent, /Loading model/);

  // 2) Sampling stage (step 4 of 8) -> determinate inline bar at 50%
  currentWatch = watchEvent(currentWatch, 'executing', '20', now - 3000);
  currentWatch = watchEvent(currentWatch, 'progress', { prompt_id: 'p1', value: 4, max: 8 }, now - 1000);
  studio.refresh();
  assert.equal(studio.progressBar.hidden, false);
  assert.equal(studio.progressBar.classList.contains('is-indeterminate'), false);
  assert.equal(studio.progressBarFill.style.width, '50%');
  assert.equal(studio.progressBar.getAttribute('aria-valuenow'), '50');

  // 3) Reconnecting -> warning pill visible, progressEl warned; Reconnected -> clears warning pill
  currentWatch = watchEvent(currentWatch, 'reconnecting', null, now - 500);
  studio.refresh();
  assert.equal(studio.connectionPill.hidden, false);
  assert.equal(studio.connectionPill.textContent, 'Reconnecting…');
  assert.equal(studio.connectionPill.classList.contains('is-reconnecting'), true);
  assert.equal(studio.progressEl.classList.contains('h3cx-progress-warn'), true);
  assert.equal(studio.progressBar.classList.contains('is-warn'), true);

  currentWatch = watchEvent(currentWatch, 'reconnected', null, now);
  studio.refresh();
  assert.equal(studio.connectionPill.hidden, true);
  assert.equal(studio.progressEl.classList.contains('h3cx-progress-warn'), false);

  // 4) Stalled (lastEventAt older than DEFAULT_STALL_MS) -> non-destructive stall warning pill
  currentWatch = { ...currentWatch, lastEventAt: now - DEFAULT_STALL_MS - 4000 };
  studio.refresh();
  assert.equal(studio.connectionPill.hidden, false);
  assert.match(studio.connectionPill.textContent, /^No progress \(/);
  assert.equal(studio.connectionPill.classList.contains('is-stalled'), true);
  assert.equal(studio.stopButton.hidden, false, 'render remains active and stoppable');

  // 5) Active 5-step server batch with completed_steps: 3 and watch.total: 0 -> determinate 60% bar
  currentWatch = idleWatch();
  currentBatch = {
    id: 'batch-prog-1',
    state: 'running',
    total_steps: 5,
    current_index: 3,
    completed_steps: 3,
    current_label: 'Clip 4',
    current_prompt_id: 'p-batch-4',
    pause_requested: false,
    pause_reason: '',
    error: null,
  };
  studio.refresh();
  assert.equal(studio.progressBar.hidden, false);
  assert.equal(studio.progressBar.classList.contains('is-indeterminate'), false);
  assert.equal(studio.progressBarFill.style.width, '60%');
  assert.equal(studio.progressBar.getAttribute('aria-valuenow'), '60');
  assert.equal(studio.progressBar.getAttribute('aria-valuemin'), '0');
  assert.equal(studio.progressBar.getAttribute('aria-valuemax'), '100');

  // 6) Active batch blends matching live sampler step fraction (3 + 4/8) / 5 = 70%
  currentWatch = watchEvent(idleWatch(), 'execution_start', { prompt_id: 'p-batch-4' }, now - 2000);
  currentWatch = watchEvent(currentWatch, 'progress', { prompt_id: 'p-batch-4', value: 4, max: 8 }, now - 500);
  studio.refresh();
  assert.equal(studio.progressBar.classList.contains('is-indeterminate'), false);
  assert.equal(studio.progressBarFill.style.width, '70%');
  assert.equal(studio.progressBar.getAttribute('aria-valuenow'), '70');

  // 7) Unrelated prompt does not skew active batch percentage
  currentWatch = watchEvent(idleWatch(), 'execution_start', { prompt_id: 'p-other' }, now - 2000);
  currentWatch = watchEvent(currentWatch, 'progress', { prompt_id: 'p-other', value: 7, max: 8 }, now - 500);
  studio.refresh();
  assert.equal(studio.progressBarFill.style.width, '60%');
  assert.equal(studio.progressBar.getAttribute('aria-valuenow'), '60');

  // 7b) Between-step running batch (current_prompt_id: null) ignores unrelated active prompt progress
  currentBatch = { ...currentBatch, current_prompt_id: null };
  studio.refresh();
  assert.equal(studio.progressBarFill.style.width, '60%');
  assert.equal(studio.progressBar.getAttribute('aria-valuenow'), '60');

  // 7c) Queued batch (current_prompt_id: null) ignores unrelated active prompt progress
  currentBatch = {
    ...currentBatch,
    state: 'queued',
    completed_steps: 0,
    current_index: 0,
    current_prompt_id: null,
  };
  studio.refresh();
  assert.equal(studio.progressBar.hidden, false);
  assert.equal(studio.progressBar.classList.contains('is-indeterminate'), false);
  assert.equal(studio.progressBarFill.style.width, '0%');
  assert.equal(studio.progressBar.getAttribute('aria-valuenow'), '0');

  // 7d) Running batch with watch.promptId missing does not blend unattributed progress
  currentBatch = {
    ...currentBatch,
    state: 'running',
    completed_steps: 3,
    current_index: 3,
    current_prompt_id: 'p-batch-4',
  };
  currentWatch = { ...currentWatch, promptId: null };
  studio.refresh();
  assert.equal(studio.progressBarFill.style.width, '60%');
  assert.equal(studio.progressBar.getAttribute('aria-valuenow'), '60');

  // 8) Paused failed batch with 2/5 completed renders 40% determinate warning bar
  currentWatch = idleWatch();
  currentBatch = {
    id: 'batch-prog-2',
    state: 'paused',
    pause_reason: 'step_failed',
    total_steps: 5,
    current_index: 2,
    completed_steps: 2,
    current_label: 'Clip 3',
    error: { code: 'execution_error', message: 'CUDA out of memory' },
  };
  studio.refresh();
  assert.equal(studio.progressBar.hidden, false);
  assert.equal(studio.progressBar.classList.contains('is-indeterminate'), false);
  assert.equal(studio.progressBar.classList.contains('is-warn'), true);
  assert.equal(studio.progressBarFill.style.width, '40%');
  assert.equal(studio.progressBar.getAttribute('aria-valuenow'), '40');

  // Clean up timer
  studio.close();
  assert.equal(studio._progressTickTimer, null);
});
