import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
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
import {TimelineEditor} from '../../web/h3c_timeline_editor.mjs';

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

  // Duplicate WS progress tick for the same completed step must NOT double-EWMA
  assert.equal(captureWatchStepTiming(w, {storage, nowMs: 5050}), null);
  assert.equal(loadRenderStepTiming({storage, nowMs: 5100}).sample_count, 1);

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
  assert.equal(meter.riskBadge.textContent, 'Memory tight');
  assert.equal(meter.etaEl.textContent, 'Est. 45s');
  assert.equal(meter.bannerEl.hidden, false);
  assert.equal(formatVramBytes(12 * GIB), '12.0 GiB');

  const chips = findAll(meter.chipsEl, (n) => n.tagName === 'BUTTON');
  assert.equal(chips.length, 2);
  const advisory = findAll(meter.chipsEl, (n) => n.dataset?.mitigationAdvisory === 'enable_vae_chunking');
  assert.equal(advisory.length, 1);
  assert.equal(advisory[0].tagName, 'SPAN');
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

test('lowerClipDurationsInTimeline respects read-only, locked tracks, and protected clip invariants', () => {
  const lockedTimeline = {
    tracks: [
      {id: 'v1', name: 'V1', locked: true},
      {id: 'v2', name: 'V2', locked: false},
    ],
    boxes: [
      {id: 'locked_clip', track: 'v1', start: 0, frames: 73, cut: true},
      {id: 'freeze_clip', track: 'v2', start: 0, frames: 73, cut: true, freeze: {source_take: 't1', source_frame: 0, frames: 73}},
      {id: 'retimed_clip', track: 'v2', start: 73, frames: 73, cut: true, speed: 2},
      {id: 'trimmed_clip', track: 'v2', start: 146, frames: 73, cut: true, trim_in: 5},
      {id: 'patched_clip', track: 'v2', start: 219, frames: 73, cut: true, patches: [{id: 'p1', kind: 'ai_chunk', start: 0, end: 17}]},
      {id: 'source_take_clip', track: 'v2', start: 292, frames: 73, cut: true, source_take: 'take_1'},
      {id: 'audio_take_clip', track: 'v2', start: 365, frames: 73, cut: true, audio_source_take: 'atake_1'},
      {id: 'source_box_clip', track: 'v2', start: 438, frames: 73, cut: true, source_box: 'orig_1'},
      {id: 'editable_clip', track: 'v2', start: 511, frames: 73, cut: true},
    ],
  };

  // Read-only editor blocks all lowering
  const roRes = lowerClipDurationsInTimeline(lockedTimeline, {editor: {readOnly: ['Read-only sequence']}});
  assert.equal(roRes.mutated, false);
  assert.equal(lockedTimeline.boxes[8].frames, 73);

  // Only editable_clip on unlocked track is shortened
  const res = lowerClipDurationsInTimeline(lockedTimeline);
  assert.equal(res.mutated, true);
  assert.equal(res.applied.length, 1);
  assert.equal(res.applied[0].clip_id, 'editable_clip');
  assert.equal(lockedTimeline.boxes[0].frames, 73);
  assert.equal(lockedTimeline.boxes[1].frames, 73);
  assert.equal(lockedTimeline.boxes[2].frames, 73);
  assert.equal(lockedTimeline.boxes[3].frames, 73);
  assert.equal(lockedTimeline.boxes[4].frames, 73);
  assert.equal(lockedTimeline.boxes[5].frames, 73);
  assert.equal(lockedTimeline.boxes[6].frames, 73);
  assert.equal(lockedTimeline.boxes[7].frames, 73);
  assert.equal(lockedTimeline.boxes[8].frames, 56);

  assert.equal(res.undo(), true);
  assert.equal(lockedTimeline.boxes[8].frames, 73);
});

test('BatchRenderDialog Undo restores box_meta and re-estimates VRAM, and surfaces LLM unload errors', async () => {
  const body = setupDialogDom();
  const timeline = {
    boxes: [
      {id: 'b1', frames: 73, cut: true, prompt: 'Wide shot'},
    ],
  };
  const plan = {
    ok: true,
    fps: 24,
    order: ['b1'],
    box_meta: {
      b1: {id: 'b1', number: 1, status: 'outdated', frames: 73, reason: 'Prompt edited', deferred: false},
    },
    outdated_items: [
      {key: 'box:b1', kind: 'box', id: 'b1', number: 1, label: 'Clip 1', frames: 73, reason: 'Prompt edited', deferred: false},
    ],
    unrendered_count: 0,
  };

  const seenMaxFrames = [];
  const estimateVram = async ({workload}) => {
    seenMaxFrames.push(workload.max_clip_frames);
    if ((workload.max_clip_frames ?? 73) > 60) {
      return {
        ok: true,
        telemetry_available: true,
        free_vram_bytes: 13 * GIB,
        total_vram_bytes: 24 * GIB,
        estimated_peak_vram_bytes: 10 * GIB,
        safety_margin_bytes: 6 * GIB,
        required_vram_bytes: 17.5 * GIB,
        risk: 'tight',
        risk_reason: 'Tight VRAM',
        local_llm_resident: true,
        mitigations: [
          {id: 'unload_local_llm', label: 'Unload local LLM', reason: 'Free VRAM', actionable: true},
          {id: 'lower_clip_duration', label: 'Lower clip duration', reason: 'Shorten clip', actionable: true},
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
      risk_reason: 'Safe VRAM',
      local_llm_resident: false,
      mitigations: [],
    };
  };

  const promise = openBatchRenderDialog({
    plan,
    mount: body,
    timeline,
    estimateVram,
    releaseLocalLlm: async () => ({ok: false, released: false, error: 'Ollama daemon busy'}),
  });
  await flushMicrotasks();
  await flushMicrotasks();

  const dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  const meterEl = findAll(dialog, (n) => n.dataset?.role === 'vram-meter')[0];
  const bannerEl = findAll(dialog, (n) => n.dataset?.role === 'vram-warning-banner')[0];

  // Failing Unload local LLM surfaces error with role="alert"
  const unloadBtn = findAll(dialog, (n) => n.dataset?.mitigation === 'unload_local_llm')[0];
  unloadBtn.click();
  await flushMicrotasks();
  await flushMicrotasks();
  assert.equal(bannerEl.hidden, false);
  assert.equal(bannerEl.getAttribute('role'), 'alert');
  assert.match(bannerEl.textContent, /Ollama daemon busy/);

  // Lower clip duration -> updates timeline + box_meta and turns safe
  const lowerBtn = findAll(dialog, (n) => n.dataset?.mitigation === 'lower_clip_duration')[0];
  lowerBtn.click();
  await flushMicrotasks();
  await flushMicrotasks();
  assert.equal(timeline.boxes[0].frames, 56);
  assert.equal(plan.box_meta.b1.frames, 56);
  assert.equal(meterEl.dataset.risk, 'safe');

  // Undo restores timeline + box_meta and re-estimates back to tight
  const undoBtn = findAll(dialog, (n) => n.dataset?.action === 'undo-autofix')[0];
  assert.ok(undoBtn && !undoBtn.hidden);
  undoBtn.click();
  await flushMicrotasks();
  await flushMicrotasks();
  assert.equal(timeline.boxes[0].frames, 73);
  assert.equal(plan.box_meta.b1.frames, 73);
  assert.equal(meterEl.dataset.risk, 'tight');
  assert.equal(seenMaxFrames.at(-1), 73);

  const cancelBtn = findAll(dialog, (n) => n.textContent === 'Cancel')[0];
  cancelBtn.click();
  await promise;
});

test('ContinuityPreflight Undo re-estimates VRAM and restores warning', async () => {
  const body = setupDialogDom();
  const timeline = {boxes: [{id: 'b1', frames: 90, cut: true, prompt: 'A quiet room'}]};
  let calls = 0;
  const estimateVram = async ({workload}) => {
    calls += 1;
    const tight = (workload.max_clip_frames ?? 90) > 80;
    return {
      ok: true,
      telemetry_available: true,
      free_vram_bytes: tight ? 13 * GIB : 18 * GIB,
      total_vram_bytes: 24 * GIB,
      estimated_peak_vram_bytes: 10 * GIB,
      safety_margin_bytes: 6 * GIB,
      required_vram_bytes: 17.5 * GIB,
      risk: tight ? 'tight' : 'safe',
      risk_reason: tight ? 'Tight VRAM' : 'Safe VRAM',
      local_llm_resident: false,
      mitigations: tight ? [{id: 'lower_clip_duration', label: 'Lower clip duration', actionable: true}] : [],
    };
  };

  const promise = openContinuityPreflightDialog({
    timeline,
    steps: [{kind: 'box', id: 'b1', number: 1}],
    mount: body,
    estimateVram,
  });
  await flushMicrotasks();
  await flushMicrotasks();

  const dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  const lowerBtn = findAll(dialog, (n) => n.dataset?.mitigation === 'lower_clip_duration')[0];
  lowerBtn.click();
  await flushMicrotasks();
  await flushMicrotasks();
  assert.equal(timeline.boxes[0].frames, 73);
  assert.equal(findAll(dialog, (n) => n.dataset?.warningKind === 'vram_headroom').length, 0);

  const callsBeforeUndo = calls;
  const undoBtn = findAll(dialog, (n) => n.dataset?.action === 'undo-autofix')[0];
  undoBtn.click();
  await flushMicrotasks();
  await flushMicrotasks();
  assert.equal(timeline.boxes[0].frames, 90);
  assert.ok(calls > callsBeforeUndo);
  assert.equal(findAll(dialog, (n) => n.dataset?.warningKind === 'vram_headroom').length, 1);

  const cancelBtn = findAll(dialog, (n) => n.textContent === 'Cancel')[0];
  cancelBtn.click();
  await promise;
});

test('createVramMeter invokes onFocusFallback when focused mitigation chip is removed', () => {
  setupDialogDom();
  let fallbackCalled = 0;
  const meter = createVramMeter({
    onFocusFallback: () => { fallbackCalled += 1; },
  });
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
      mitigations: [{id: 'lower_clip_duration', label: 'Lower clip duration', actionable: true}],
    },
  });
  const btn = findAll(meter.chipsEl, (n) => n.dataset?.mitigation === 'lower_clip_duration')[0];
  btn.focus();
  assert.equal(document.activeElement, btn);

  // Transition to safe removes all chips -> onFocusFallback must fire
  meter.update({
    estimate: {
      ok: true,
      telemetry_available: true,
      free_vram_bytes: 20 * GIB,
      total_vram_bytes: 24 * GIB,
      estimated_peak_vram_bytes: 10 * GIB,
      safety_margin_bytes: 6 * GIB,
      required_vram_bytes: 17.5 * GIB,
      risk: 'safe',
      mitigations: [],
    },
  });
  assert.equal(fallbackCalled, 1);
});

test('TimelineEditor.queue() refreshes preflight snapshot after Lower clip duration so Render submits cleanly', async () => {
  const body = setupDialogDom();
  const state = {
    boxes: [
      {id: 'b1', frames: 73, cut: true, prompt: 'A city street'},
    ],
  };
  let statusError = null;
  const submitted = [];
  const capture = () => JSON.stringify(state);
  let snapshot = capture();

  const editor = Object.create(TimelineEditor.prototype);
  editor.state = state;
  Object.defineProperty(editor, 'readOnly', {value: [], configurable: true});
  editor.batchBusy = false;
  editor.queuing = false;
  editor.stale = false;
  editor.status = {ok: true, unavailable: false};
  editor.renderButton = document.createElement('button');
  editor.expandedTimeline = null;
  editor.promptDraftsReady = () => true;
  editor.remaining = () => 0;
  editor.outdatedCount = () => 1;
  editor.rerenderableCount = () => 0;
  editor.renderHead = () => {};
  editor.setStatus = (s) => { if (s?.error) statusError = s.error; };
  editor.commit = () => {};
  editor.submit = async () => {};
  editor.submitSteps = async (steps) => { submitted.push(steps); };
  editor.host = {
    feeding: () => false,
    isManaged: () => false,
    context: () => 39,
    undoStep: () => {},
    batchPreflight: async () => {
      snapshot = capture();
      return {
        plan: {
          ok: true,
          fps: 24,
          order: ['b1'],
          box_meta: {b1: {id: 'b1', number: 1, status: 'outdated', frames: 73, reason: 'Prompt edited', deferred: false}},
          outdated_items: [{key: 'box:b1', kind: 'box', id: 'b1', number: 1, label: 'Clip 1', frames: 73, reason: 'Prompt edited', deferred: false}],
          unrendered_count: 0,
        },
        isUnchanged: () => capture() === snapshot,
        refreshSnapshot: () => { snapshot = capture(); },
      };
    },
    estimateVram: async ({workload}) => ({
      ok: true,
      telemetry_available: true,
      free_vram_bytes: (workload.max_clip_frames ?? 73) > 60 ? 12 * GIB : 20 * GIB,
      total_vram_bytes: 24 * GIB,
      estimated_peak_vram_bytes: 10 * GIB,
      safety_margin_bytes: 6 * GIB,
      required_vram_bytes: 17.5 * GIB,
      risk: (workload.max_clip_frames ?? 73) > 60 ? 'tight' : 'safe',
      mitigations: (workload.max_clip_frames ?? 73) > 60
        ? [{id: 'lower_clip_duration', label: 'Lower clip duration', actionable: true}]
        : [],
    }),
  };

  const queuePromise = editor.queue();
  await flushMicrotasks();
  await flushMicrotasks();
  await flushMicrotasks();

  const dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  assert.ok(dialog);
  const lowerBtn = findAll(dialog, (n) => n.dataset?.mitigation === 'lower_clip_duration')[0];
  assert.ok(lowerBtn);
  lowerBtn.click();
  await flushMicrotasks();
  await flushMicrotasks();
  assert.equal(state.boxes[0].frames, 56);

  const primaryBtn = findAll(dialog, (n) => n.classList?.contains?.('h3cb-btn-primary'))[0];
  primaryBtn.click();
  await queuePromise;

  assert.equal(statusError, null);
  assert.equal(submitted.length, 1);
  assert.equal(submitted[0].length, 1);
});

test('TimelineHost exposes releaseLocalLlm on the host facade alongside estimateVram', () => {
  const timelineJsPath = path.resolve(import.meta.dirname, '../../web/h3c_timeline.js');
  const source = fs.readFileSync(timelineJsPath, 'utf8');
  const facadeMatch = source.match(/new TimelineEditor\(\{[\s\S]*?queueSteps:/);
  assert.ok(facadeMatch, 'TimelineHost TimelineEditor host facade block should exist');
  assert.match(facadeMatch[0], /estimateVram:\s*\(opts\)\s*=>\s*this\.estimateVram\(opts\)/);
  assert.match(facadeMatch[0], /releaseLocalLlm:\s*\(\)\s*=>\s*this\.releaseLocalLlm\(\)/);
  assert.match(source, /async releaseLocalLlm\(\)\s*\{[\s\S]*?api\.fetchApi/);
});

test('TimelineEditor.queue() refreshes preflight snapshot after Auto-Fix Safe Continuity Gaps so Render submits cleanly', async () => {
  const body = setupDialogDom();
  const state = {
    boxes: [
      {id: 'b1', frames: 39, cut: true, prompt: 'Wide kitchen', schedule: {place: 'place_kitchen'}},
      {id: 'b2', frames: 39, cut: true, new_scene: false, memory: 'off', prompt: 'Reverse angle', schedule: {place: 'place_kitchen'}},
    ],
  };
  let statusError = null;
  const submitted = [];
  const capture = () => JSON.stringify(state);
  let snapshot = capture();

  const editor = Object.create(TimelineEditor.prototype);
  editor.state = state;
  Object.defineProperty(editor, 'readOnly', {value: [], configurable: true});
  editor.batchBusy = false;
  editor.queuing = false;
  editor.stale = false;
  editor.status = {ok: true, unavailable: false};
  editor.renderButton = document.createElement('button');
  editor.expandedTimeline = null;
  editor.promptDraftsReady = () => true;
  editor.remaining = () => 0;
  editor.outdatedCount = () => 1;
  editor.rerenderableCount = () => 0;
  editor.renderHead = () => {};
  editor.setStatus = (s) => { if (s?.error) statusError = s.error; };
  editor.commit = () => {};
  editor.submit = async () => {};
  editor.submitSteps = async (steps) => { submitted.push(steps); };
  editor.host = {
    feeding: () => false,
    isManaged: () => false,
    context: () => 39,
    undoStep: () => {},
    batchPreflight: async () => {
      snapshot = capture();
      return {
        plan: {
          ok: true,
          fps: 24,
          order: ['b1', 'b2'],
          box_meta: {
            b1: {id: 'b1', number: 1, status: 'rendered', frames: 39, reason: '', deferred: false},
            b2: {id: 'b2', number: 2, status: 'outdated', frames: 39, reason: 'Prompt edited', deferred: false},
          },
          outdated_items: [
            {key: 'box:b2', kind: 'box', id: 'b2', number: 2, label: 'Clip 2', frames: 39, reason: 'Prompt edited', deferred: false},
          ],
          unrendered_count: 0,
        },
        isUnchanged: () => capture() === snapshot,
        refreshSnapshot: () => { snapshot = capture(); },
      };
    },
    estimateVram: async () => ({
      ok: true,
      telemetry_available: true,
      free_vram_bytes: 20 * GIB,
      total_vram_bytes: 24 * GIB,
      estimated_peak_vram_bytes: 10 * GIB,
      safety_margin_bytes: 6 * GIB,
      required_vram_bytes: 16 * GIB,
      risk: 'safe',
      mitigations: [],
    }),
  };

  const queuePromise = editor.queue();
  await flushMicrotasks();
  await flushMicrotasks();
  await flushMicrotasks();

  const dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  assert.ok(dialog);
  const autoFixBtn = findAll(dialog, (n) => n.dataset?.action === 'autofix-continuity')[0];
  assert.ok(autoFixBtn && !autoFixBtn.hidden, 'Auto-Fix Safe Continuity Gaps button should be visible');
  autoFixBtn.click();
  await flushMicrotasks();
  await flushMicrotasks();
  assert.notEqual(state.boxes[1].memory, 'off', 'Auto-fix should mutate timeline memory');

  const primaryBtn = findAll(dialog, (n) => n.classList?.contains?.('h3cb-btn-primary'))[0];
  primaryBtn.click();
  await queuePromise;

  assert.equal(statusError, null, 'Render should not abort with stale timeline snapshot error');
  assert.equal(submitted.length, 1);
  assert.equal(submitted[0].length, 1);
});

test('runSingleOrFreshPreflightGate guards batchBusy across async VRAM probe and includes persisted timing', async () => {
  const body = setupDialogDom();
  const prevStorage = globalThis.localStorage;
  const storage = makeMemoryStorage();
  globalThis.localStorage = storage;
  try {
    clearRenderStepTiming({storage});
    recordRenderStepTiming({ms_per_step: 420, steps_per_clip: 20}, {storage});

    const state = {
      boxes: [{id: 'b1', frames: 73, cut: true, prompt: 'Wide street'}],
    };
    const editor = Object.create(TimelineEditor.prototype);
    editor.state = state;
    Object.defineProperty(editor, 'readOnly', {value: [], configurable: true});
    editor.batchBusy = false;
    editor.expandedTimeline = {syncQueuingState() {}};
    editor.renderHead = () => {};
    editor.statusOf = () => 'pending';

    let resolveProbe;
    const probePayloads = [];
    let busyDuringProbe = false;
    editor.host = {
      context: () => 39,
      estimateVram: (payload) => {
        probePayloads.push(payload);
        busyDuringProbe = editor.batchBusy;
        return new Promise((resolve) => { resolveProbe = resolve; });
      },
      releaseLocalLlm: async () => ({ok: true, released: true}),
    };

    const gatePromise = editor.runSingleOrFreshPreflightGate({
      steps: [{kind: 'box', id: 'b1', number: 1}],
      manageBatchBusy: true,
    });
    await flushMicrotasks();

    assert.equal(busyDuringProbe, true, 'batchBusy should be true during async estimateVram probe');
    assert.equal(editor.batchBusy, true);
    assert.equal(probePayloads.length, 1);
    assert.equal(probePayloads[0].timing?.ms_per_step, 420);
    assert.equal(probePayloads[0].timing?.steps_per_clip, 20);

    // Resolve with tight risk -> opens ContinuityPreflight dialog while keeping batchBusy true
    resolveProbe({
      ok: true,
      telemetry_available: true,
      free_vram_bytes: 12 * GIB,
      total_vram_bytes: 24 * GIB,
      estimated_peak_vram_bytes: 10 * GIB,
      safety_margin_bytes: 6 * GIB,
      required_vram_bytes: 17.5 * GIB,
      estimated_duration_ms: 15000,
      risk: 'tight',
      risk_reason: 'Tight VRAM',
      mitigations: [],
    });
    await flushMicrotasks();
    await flushMicrotasks();

    assert.equal(editor.batchBusy, true, 'batchBusy should stay true while preflight dialog is open');
    const dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
    assert.ok(dialog);
    const cancelBtn = findAll(dialog, (n) => n.textContent === 'Cancel')[0];
    cancelBtn.click();
    const res = await gatePromise;

    assert.equal(res.action, 'cancel');
    assert.equal(editor.batchBusy, false, 'batchBusy should reset to false after gate completes');
    clearRenderStepTiming({storage});
  } finally {
    if (prevStorage === undefined) delete globalThis.localStorage;
    else globalThis.localStorage = prevStorage;
  }
});

test('createVramMeter renders plain creative-tool copy with zero CUDA/OOM/Local LLM/vae_streaming jargon', () => {
  setupDialogDom();
  const meter = createVramMeter();
  meter.update({
    estimate: {
      ok: true,
      telemetry_available: true,
      free_vram_bytes: 9 * GIB,
      total_vram_bytes: 24 * GIB,
      estimated_peak_vram_bytes: 12 * GIB,
      safety_margin_bytes: 6 * GIB,
      required_vram_bytes: 19.5 * GIB,
      risk: 'high_risk',
      risk_reason: 'Render may fail with CUDA OOM because Local LLM is resident and vae_streaming is off',
      local_llm_resident: true,
      local_llm_model: 'qwen2.5:14b',
      estimated_duration_ms: 90000,
      mitigations: [
        {id: 'unload_local_llm', label: 'Unload local LLM', reason: 'Release resident Local LLM'},
        {id: 'enable_vae_chunking', label: 'Set vae_streaming to overlap_add', reason: 'Set vae_streaming to overlap_add to avoid CUDA OOM', actionable: false},
        {id: 'lower_clip_duration', label: 'Lower clip duration', reason: 'Reduce CUDA OOM risk'},
      ],
    },
  });

  assert.equal(meter.riskBadge.textContent, 'Memory likely full');
  assert.equal(meter.bannerEl.hidden, false);
  assert.equal(meter.bannerEl.getAttribute('role'), 'alert');
  assert.equal(meter.bannerEl.getAttribute('aria-live'), 'assertive');

  const llmBadge = findAll(meter.root, (n) => n.dataset?.role === 'vram-llm-badge')[0];
  assert.equal(llmBadge.hidden, false);
  assert.equal(llmBadge.textContent, 'Story model loaded');

  const buttons = findAll(meter.chipsEl, (n) => n.tagName === 'BUTTON');
  assert.deepEqual(buttons.map((b) => b.textContent), ['Free story model', 'Shorten clips']);

  const allNodes = [meter.root, ...findAll(meter.root, () => true)];
  const combinedText = [
    meter.root.textContent,
    ...allNodes.map((n) => n.title || ''),
    ...allNodes.map((n) => n.getAttribute?.('aria-label') || ''),
    ...allNodes.map((n) => n.getAttribute?.('aria-valuetext') || ''),
  ].join('\n');

  assert.doesNotMatch(combinedText, /\bOOM\b/i);
  assert.doesNotMatch(combinedText, /\bCUDA\b/i);
  assert.doesNotMatch(combinedText, /\bLocal\s+LLM\b/i);
  assert.doesNotMatch(combinedText, /vae_streaming/i);
});

test('createVramMeter shows inline banner and Retry check button on telemetry failure with loading state and focus preservation', () => {
  setupDialogDom();
  let retries = 0;
  let fallbacks = 0;
  const fallbackTarget = document.createElement('button');
  const meter = createVramMeter({
    onRetry: () => { retries += 1; },
    onFocusFallback: () => {
      fallbacks += 1;
      fallbackTarget.focus();
    },
  });

  const failedEstimate = {
    ok: false,
    telemetry_available: false,
    risk: 'unknown',
    risk_reason: 'GPU VRAM telemetry unavailable',
    estimate_unknown: true,
    local_llm_resident: false,
    estimated_duration_ms: null,
    mitigations: [],
  };

  meter.update({estimate: failedEstimate});
  assert.equal(meter.root.hidden, false);
  assert.equal(meter.riskBadge.textContent, 'Check unavailable');
  assert.equal(meter.bannerEl.hidden, false);
  assert.equal(meter.bannerEl.getAttribute('role'), 'status');
  assert.doesNotMatch(meter.bannerEl.textContent, /\bOOM\b|\bCUDA\b|\bLocal\s+LLM\b|vae_streaming/i);

  const retryBtn = findAll(meter.chipsEl, (n) => n.dataset?.action === 'retry-vram-check')[0];
  assert.ok(retryBtn);
  assert.equal(retryBtn.textContent, 'Retry check');
  assert.equal(retryBtn.disabled, false);

  // Focus and click Retry check, then transition into loading state
  retryBtn.focus();
  assert.equal(document.activeElement, retryBtn);
  retryBtn.click();
  assert.equal(retries, 1);

  meter.update({estimate: failedEstimate, loading: true});
  const loadingRetryBtn = findAll(meter.chipsEl, (n) => n.dataset?.action === 'retry-vram-check')[0];
  assert.ok(loadingRetryBtn);
  assert.equal(loadingRetryBtn.textContent, 'Checking...');
  assert.equal(loadingRetryBtn.disabled, true);
  assert.equal(document.activeElement, fallbackTarget);
  assert.equal(fallbacks, 1);

  // Retry still fails -> focus restores cleanly to the re-enabled Retry check button
  meter.update({estimate: {ok: true, telemetry_available: false, risk: 'unknown'}, loading: false});
  const nextRetryBtn = findAll(meter.chipsEl, (n) => n.dataset?.action === 'retry-vram-check')[0];
  assert.ok(nextRetryBtn);
  assert.equal(nextRetryBtn.textContent, 'Retry check');
  assert.equal(nextRetryBtn.disabled, false);
  assert.equal(document.activeElement, nextRetryBtn);

  // Retry succeeds -> transitions to safe, banner hides, focus stays on fallback target
  nextRetryBtn.click();
  assert.equal(retries, 2);
  meter.update({estimate: {ok: true, telemetry_available: false, risk: 'unknown'}, loading: true});
  meter.update({
    estimate: {
      ok: true,
      telemetry_available: true,
      free_vram_bytes: 20 * GIB,
      total_vram_bytes: 24 * GIB,
      estimated_peak_vram_bytes: 10 * GIB,
      safety_margin_bytes: 6 * GIB,
      required_vram_bytes: 16 * GIB,
      risk: 'safe',
      mitigations: [],
    },
    loading: false,
  });
  assert.equal(meter.riskBadge.textContent, 'Ready');
  assert.equal(meter.bannerEl.hidden, true);
  assert.equal(findAll(meter.chipsEl, (n) => n.dataset?.action === 'retry-vram-check').length, 0);
  assert.equal(document.activeElement, fallbackTarget);
});

test('BatchRenderDialog Retry check invokes refreshVramEstimate({force: true}) and updates meter', async () => {
  const body = setupDialogDom();
  const timeline = {
    boxes: [{id: 'b1', frames: 73, cut: true, prompt: 'Wide shot'}],
  };
  const plan = {
    ok: true,
    fps: 24,
    order: ['b1'],
    box_meta: {
      b1: {id: 'b1', number: 1, status: 'outdated', frames: 73, reason: 'Prompt edited', deferred: false},
    },
    outdated_items: [
      {key: 'box:b1', kind: 'box', id: 'b1', number: 1, label: 'Clip 1', frames: 73, reason: 'Prompt edited', deferred: false},
    ],
    unrendered_count: 0,
  };

  let calls = 0;
  const estimateVram = async () => {
    calls += 1;
    if (calls === 1) {
      return {
        ok: false,
        telemetry_available: false,
        risk: 'unknown',
        risk_reason: 'GPU VRAM telemetry unavailable',
        estimate_unknown: true,
        local_llm_resident: false,
        estimated_duration_ms: null,
        mitigations: [],
      };
    }
    return {
      ok: true,
      telemetry_available: true,
      free_vram_bytes: 20 * GIB,
      total_vram_bytes: 24 * GIB,
      estimated_peak_vram_bytes: 10 * GIB,
      safety_margin_bytes: 6 * GIB,
      required_vram_bytes: 16 * GIB,
      risk: 'safe',
      estimated_duration_ms: 30000,
      mitigations: [],
    };
  };

  const promise = openBatchRenderDialog({
    plan,
    mount: body,
    timeline,
    estimateVram,
  });
  await flushMicrotasks();
  await flushMicrotasks();

  const dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  const meterEl = findAll(dialog, (n) => n.dataset?.role === 'vram-meter')[0];
  const bannerEl = findAll(dialog, (n) => n.dataset?.role === 'vram-warning-banner')[0];
  const retryBtn = findAll(dialog, (n) => n.dataset?.action === 'retry-vram-check')[0];
  assert.equal(meterEl.dataset.risk, 'unknown');
  assert.equal(bannerEl.hidden, false);
  assert.ok(retryBtn);

  retryBtn.click();
  await flushMicrotasks();
  await flushMicrotasks();

  assert.equal(calls, 2);
  assert.equal(meterEl.dataset.risk, 'safe');
  assert.equal(bannerEl.hidden, true);

  const cancelBtn = findAll(dialog, (n) => n.textContent === 'Cancel')[0];
  cancelBtn.click();
  await promise;
});

test('ContinuityPreflightDialog Retry check invokes refreshVramEstimate() and updates meter', async () => {
  const body = setupDialogDom();
  const timeline = {
    boxes: [{id: 'b1', frames: 73, cut: true, prompt: 'Wide shot'}],
  };

  let calls = 0;
  const estimateVram = async () => {
    calls += 1;
    if (calls === 1) {
      return {
        ok: true,
        telemetry_available: false,
        risk: 'unknown',
        risk_reason: 'GPU VRAM telemetry unavailable',
        estimate_unknown: true,
        local_llm_resident: false,
        estimated_duration_ms: null,
        mitigations: [],
      };
    }
    return {
      ok: true,
      telemetry_available: true,
      free_vram_bytes: 20 * GIB,
      total_vram_bytes: 24 * GIB,
      estimated_peak_vram_bytes: 10 * GIB,
      safety_margin_bytes: 6 * GIB,
      required_vram_bytes: 16 * GIB,
      risk: 'safe',
      estimated_duration_ms: 25000,
      mitigations: [],
    };
  };

  const promise = openContinuityPreflightDialog({
    timeline,
    steps: [{kind: 'box', id: 'b1', number: 1}],
    mount: body,
    estimateVram,
  });
  await flushMicrotasks();
  await flushMicrotasks();

  const dialog = findAll(body, (n) => n.tagName === 'DIALOG')[0];
  const meterEl = findAll(dialog, (n) => n.dataset?.role === 'vram-meter')[0];
  const bannerEl = findAll(dialog, (n) => n.dataset?.role === 'vram-warning-banner')[0];
  const retryBtn = findAll(dialog, (n) => n.dataset?.action === 'retry-vram-check')[0];
  assert.equal(meterEl.dataset.risk, 'unknown');
  assert.equal(bannerEl.hidden, false);
  assert.ok(retryBtn);

  retryBtn.click();
  await flushMicrotasks();
  await flushMicrotasks();

  assert.equal(calls, 2);
  assert.equal(meterEl.dataset.risk, 'safe');
  assert.equal(bannerEl.hidden, true);

  const cancelBtn = findAll(dialog, (n) => n.textContent === 'Cancel')[0];
  cancelBtn.click();
  await promise;
});
