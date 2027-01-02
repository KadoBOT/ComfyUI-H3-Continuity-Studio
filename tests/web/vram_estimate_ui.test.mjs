import assert from 'node:assert/strict';
import test from 'node:test';
import {installDom, findAll} from './fake_dom.mjs';
import {
  RENDER_TIMING_STORAGE_KEY,
  captureWatchStepTiming,
  clearRenderStepTiming,
  estimatePreRenderDurationMs,
  idleWatch,
  loadRenderStepTiming,
  recordRenderStepTiming,
  watchEvent,
} from '../../web/h3c_render_watch.mjs';
import {
  createVramMeter,
  formatRenderEta,
  formatVramBytes,
  lowerClipDurationsInTimeline,
} from '../../web/h3c_vram_meter.mjs';
import {
  openContinuityPreflightDialog,
  runContinuityPreflight,
} from '../../web/h3c_continuity_preflight.mjs';
import {openBatchRenderDialog} from '../../web/h3c_batch_render.mjs';

const GIB = 1024 ** 3;
const flushMicrotasks = () => new Promise((resolve) => setTimeout(resolve, 0));

function setupDialogDom() {
  installDom();
  const body = document.createElement('body');
  document.body = body;
  const proto = Object.getPrototypeOf(body);
  proto.showModal ??= function showModal() { this.open = true; };
  proto.close ??= function close(value) {
    if (value !== undefined) this.returnValue = String(value);
    if (!this.open) return;
    this.open = false;
    this.dispatchEvent({type: 'close', bubbles: false, preventDefault() {}, stopPropagation() {}});
  };
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
  proto.querySelectorAll ??= () => [];
  proto.querySelector ??= () => null;
  proto.matches ??= () => false;
  return body;
}

function makeMemoryStorage() {
  const map = new Map();
  return {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => { map.set(k, String(v)); },
    removeItem: (k) => { map.delete(k); },
  };
}

test('render watch persists recent step timings and estimates pre-render duration', () => {
  const storage = makeMemoryStorage();
  clearRenderStepTiming({storage});
  assert.equal(loadRenderStepTiming({storage}), null);

  let w = watchEvent(idleWatch(), 'execution_start', {prompt_id: 'p1'}, 1000);
  w = watchEvent(w, 'executing', '20', 2000);
  w = watchEvent(w, 'progress', {prompt_id: 'p1', node: '20', value: 1, max: 20}, 3500);
  assert.equal(captureWatchStepTiming(w, {storage, nowMs: 3500}), null);

  w = watchEvent(w, 'progress', {prompt_id: 'p1', node: '20', value: 2, max: 20}, 5000);
  const saved = captureWatchStepTiming(w, {storage, nowMs: 5000});
  assert.ok(saved);
  assert.equal(saved.ms_per_step, 1500);
  assert.equal(saved.steps_per_clip, 20);
  assert.ok(storage.getItem(RENDER_TIMING_STORAGE_KEY));

  const loaded = loadRenderStepTiming({storage, nowMs: 6000});
  assert.equal(loaded.ms_per_step, 1500);
  assert.equal(loaded.steps_per_clip, 20);

  const etaMs = estimatePreRenderDurationMs({stepCount: 3, timing: loaded});
  assert.equal(etaMs, 90000);
  assert.equal(formatRenderEta(etaMs), 'Est. 1m 30s');
  assert.equal(formatRenderEta(null), 'Duration unavailable');

  // Second sample blends via EWMA
  const blended = recordRenderStepTiming({ms_per_step: 2500, steps_per_clip: 20}, {storage, nowMs: 7000});
  assert.equal(blended.sample_count, 2);
  assert.equal(Math.round(blended.ms_per_step), 1850);
  clearRenderStepTiming({storage});
});

test('lowerClipDurationsInTimeline shortens clips by 17 frames inside an undoable transaction', () => {
  const timeline = {
    boxes: [
      {id: 'b1', frames: 73, cut: true},
      {id: 'b2', frames: 51, cut: false},
      {id: 'b3', frames: 22, cut: true},
    ],
  };
  let undoSteps = 0;
  let commits = 0;
  const res = lowerClipDurationsInTimeline(timeline, {
    clipIds: ['b1', 'b2', 'b3'],
    undoStep: () => { undoSteps += 1; },
    commit: () => { commits += 1; },
  });
  assert.equal(res.mutated, true);
  assert.equal(res.applied.length, 2);
  assert.equal(timeline.boxes[0].frames, 56);
  assert.equal(timeline.boxes[1].frames, 34);
  assert.equal(timeline.boxes[2].frames, 22);
  assert.equal(undoSteps, 2);
  assert.equal(commits, 1);

  assert.equal(res.undo(), true);
  assert.equal(timeline.boxes[0].frames, 73);
  assert.equal(timeline.boxes[1].frames, 51);
});

test('createVramMeter renders headroom meter, risk badge, ETA, and mitigation chips', () => {
  setupDialogDom();
  const clicked = [];
  const meter = createVramMeter({onMitigate: (id) => clicked.push(id)});
  meter.update({
    estimate: {
      ok: true,
      telemetry_available: true,
      free_vram_bytes: 12 * GIB,
      total_vram_bytes: 24 * GIB,
      estimated_peak_vram_bytes: 10 * GIB,
      safety_margin_bytes: 6 * GIB,
      required_vram_bytes: 17.5 * GIB,
      risk: 'tight',
      risk_reason: 'Free VRAM (12.0 GiB) is below recommended safety margin (17.5 GiB)',
      local_llm_resident: true,
      local_llm_model: 'qwen2.5:14b',
      estimated_duration_ms: 45000,
      mitigations: [
        {id: 'unload_local_llm', label: 'Unload local LLM', reason: 'Free GPU VRAM'},
        {id: 'enable_vae_chunking', label: 'Enable VAE chunking', reason: 'Lower decode peak'},
        {id: 'lower_clip_duration', label: 'Lower clip duration', reason: 'Shorten clips'},
      ],
    },
  });
  assert.equal(meter.root.hidden, false);
  assert.equal(meter.root.dataset.risk, 'tight');
  assert.equal(meter.riskBadge.textContent, 'Tight VRAM');
  assert.equal(meter.etaEl.textContent, 'Est. 45s');
  assert.equal(meter.bannerEl.hidden, false);
  assert.equal(formatVramBytes(12 * GIB), '12.0 GiB');

  const chips = findAll(meter.chipsEl, (n) => n.tagName === 'BUTTON');
  assert.equal(chips.length, 3);
  chips[0].click();
  assert.deepEqual(clicked, ['unload_local_llm']);
});

test('BatchRenderDialog displays VRAM meter, duration estimate, and refreshes on mitigation chip click', async () => {
  const body = setupDialogDom();
  const timeline = {
    boxes: [
      {id: 'b1', frames: 73, cut: true, prompt: 'Wide shot of a studio'},
      {id: 'b2', frames: 68, cut: false, prompt: 'Continuing motion'},
    ],
  };
  const plan = {
    ok: true,
    fps: 24,
    order: ['b1', 'b2'],
    box_meta: {
      b1: {id: 'b1', number: 1, status: 'outdated', frames: 73, reason: 'Prompt edited', deferred: false},
      b2: {id: 'b2', number: 2, status: 'outdated', frames: 68, reason: 'Prompt edited', deferred: false},
    },
    outdated_items: [
      {key: 'box:b1', kind: 'box', id: 'b1', number: 1, label: 'Clip 1', frames: 73, reason: 'Prompt edited', deferred: false},
      {key: 'box:b2', kind: 'box', id: 'b2', number: 2, label: 'Clip 2', frames: 68, reason: 'Prompt edited', deferred: false},
    ],
    unrendered_count: 0,
  };

  let llmResident = true;
  const estimateCalls = [];
  const estimateVram = async ({workload}) => {
    estimateCalls.push(workload);
    if (llmResident && !workload.vae_chunking) {
      return {
        ok: true,
        telemetry_available: true,
        free_vram_bytes: 11 * GIB,
        total_vram_bytes: 24 * GIB,
        estimated_peak_vram_bytes: 10 * GIB,
        safety_margin_bytes: 6 * GIB,
        required_vram_bytes: 17.5 * GIB,
        risk: 'high_risk',
        risk_reason: 'Free VRAM (11.0 GiB) is below estimated peak + inference (11.5 GiB)',
        local_llm_resident: true,
        local_llm_model: 'qwen2.5:14b',
        estimated_duration_ms: 62000,
        mitigations: [
          {id: 'unload_local_llm', label: 'Unload local LLM', reason: 'Free VRAM'},
          {id: 'enable_vae_chunking', label: 'Enable VAE chunking', reason: 'Reduce decode peak'},
          {id: 'lower_clip_duration', label: 'Lower clip duration', reason: 'Shorten clips'},
        ],
      };
    }
    return {
      ok: true,
      telemetry_available: true,
      free_vram_bytes: 20 * GIB,
      total_vram_bytes: 24 * GIB,
      estimated_peak_vram_bytes: 10 * GIB,
      safety_margin_bytes: 4 * GIB,
      required_vram_bytes: 15.5 * GIB,
      risk: 'safe',
      risk_reason: 'Free VRAM (20.0 GiB) meets estimated requirement (15.5 GiB)',
      local_llm_resident: false,
      estimated_duration_ms: 54000,
      mitigations: [],
    };
  };

  const promise = openBatchRenderDialog({
    plan,
    mount: body,
    timeline,
    estimateVram,
    onVramMitigate: async ({id}) => {
      if (id === 'unload_local_llm') llmResident = false;
    },
  });

  await flushMicrotasks();
  await flushMicrotasks();

  const dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  assert.ok(dialog);
  const meterEl = findAll(dialog, (n) => n.dataset?.role === 'vram-meter')[0];
  assert.ok(meterEl);
  assert.equal(meterEl.hidden, false);
  assert.equal(meterEl.dataset.risk, 'high_risk');

  const etaEl = findAll(dialog, (n) => n.dataset?.role === 'workload-eta')[0];
  assert.ok(etaEl);
  assert.equal(etaEl.textContent, 'Est. 1m 02s');

  // Primary Render button remains enabled (advisory only)
  const primaryBtn = findAll(dialog, (n) => n.classList?.contains?.('h3cb-btn-primary'))[0];
  assert.equal(primaryBtn.disabled, false);

  // Click Unload local LLM mitigation chip -> re-estimates to safe
  const unloadBtn = findAll(dialog, (n) => n.dataset?.mitigation === 'unload_local_llm')[0];
  assert.ok(unloadBtn);
  unloadBtn.click();
  await flushMicrotasks();
  await flushMicrotasks();

  assert.equal(llmResident, false);
  assert.equal(meterEl.dataset.risk, 'safe');
  assert.ok(estimateCalls.length >= 2);

  primaryBtn.click();
  const res = await promise;
  assert.equal(res.action, 'render');
});

test('ContinuityPreflight surfaces VRAM risk warning, lowers clip duration undoably, and clears warning on re-estimate', async () => {
  const body = setupDialogDom();
  const timeline = {
    boxes: [
      {id: 'b1', frames: 90, cut: true, prompt: 'A quiet room'},
    ],
  };

  // Direct runContinuityPreflight check
  const report = runContinuityPreflight(timeline, {
    steps: [{kind: 'box', id: 'b1', number: 1}],
    vramEstimate: {
      risk: 'tight',
      free_vram_bytes: 13 * GIB,
      required_vram_bytes: 17.5 * GIB,
      estimated_peak_vram_bytes: 10 * GIB,
      local_llm_resident: true,
      local_llm_model: 'llama3.2',
    },
  });
  assert.equal(report.warnings.some((w) => w.kind === 'vram_headroom'), true);

  let commits = 0;
  let undoSteps = 0;
  const estimateVram = async ({workload}) => {
    if ((workload.max_clip_frames ?? 90) > 80) {
      return {
        ok: true,
        telemetry_available: true,
        free_vram_bytes: 13 * GIB,
        total_vram_bytes: 24 * GIB,
        estimated_peak_vram_bytes: 10 * GIB,
        safety_margin_bytes: 6 * GIB,
        required_vram_bytes: 17.5 * GIB,
        risk: 'tight',
        risk_reason: 'Free VRAM (13.0 GiB) is below recommended safety margin (17.5 GiB)',
        local_llm_resident: false,
        estimated_duration_ms: null,
        mitigations: [
          {id: 'lower_clip_duration', label: 'Lower clip duration', reason: 'Shorten clip by 17 frames'},
        ],
      };
    }
    return {
      ok: true,
      telemetry_available: true,
      free_vram_bytes: 18 * GIB,
      total_vram_bytes: 24 * GIB,
      estimated_peak_vram_bytes: 9 * GIB,
      safety_margin_bytes: 6 * GIB,
      required_vram_bytes: 16.5 * GIB,
      risk: 'safe',
      risk_reason: 'Free VRAM (18.0 GiB) meets estimated requirement (16.5 GiB)',
      local_llm_resident: false,
      estimated_duration_ms: null,
      mitigations: [],
    };
  };

  const promise = openContinuityPreflightDialog({
    timeline,
    steps: [{kind: 'box', id: 'b1', number: 1}],
    mount: body,
    estimateVram,
    undoStep: () => { undoSteps += 1; },
    commit: () => { commits += 1; },
  });

  await flushMicrotasks();
  await flushMicrotasks();

  const dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  assert.ok(dialog);
  const vramWarnRow = findAll(dialog, (n) => n.dataset?.warningKind === 'vram_headroom')[0];
  assert.ok(vramWarnRow);

  // Queue Render Anyway stays enabled
  const queueAnywayBtn = findAll(dialog, (n) => n.dataset?.action === 'queue-render-anyway')[0];
  assert.equal(queueAnywayBtn.disabled, false);

  // Click Lower clip duration chip -> mutates timeline undoably and clears warning
  const lowerBtn = findAll(dialog, (n) => n.dataset?.mitigation === 'lower_clip_duration')[0];
  assert.ok(lowerBtn);
  lowerBtn.click();
  await flushMicrotasks();
  await flushMicrotasks();

  assert.equal(timeline.boxes[0].frames, 73);
  assert.equal(commits, 1);
  assert.equal(undoSteps, 2);
  assert.equal(findAll(dialog, (n) => n.dataset?.warningKind === 'vram_headroom').length, 0);

  const renderBtn = findAll(dialog, (n) => n.dataset?.action === 'confirm-preflight-render')[0];
  assert.equal(renderBtn.hidden, false);
  renderBtn.click();
  const res = await promise;
  assert.equal(res.action, 'proceed');
  assert.equal(res.autoFixed, true);
});
