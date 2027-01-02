import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import { registerHooks } from 'node:module';
import { installDom, findAll } from './fake_dom.mjs';
import {
  createUnavailablePreflight,
  extractObjectInfoMetadata,
  formatPreflightSummary,
  runModelPreflight,
  suggestInstalledModels,
} from '../../web/h3c_model_preflight.mjs';
import {
  classifyRenderFailure,
  formatRenderFailureForCopy,
  idleWatch,
  progressText,
  watchEvent,
} from '../../web/h3c_render_watch.mjs';
import { isolateVideoPrompt, videoOutputs } from '../../web/h3c_stills.mjs';
import { Studio } from '../../web/h3c_studio.mjs?v=d6624da99d76';

function setupStudioDom() {
  installDom();
  const body = document.createElement('body');
  document.body = body;
  document.documentElement = document.createElement('html');
  const proto = Object.getPrototypeOf(document.createElement('div'));
  proto.close ??= function close() { this.open = false; };
  proto.showModal ??= function showModal() { this.open = true; };
  proto.querySelector ??= () => null;
  proto.querySelectorAll ??= () => [];
  proto.matches ??= () => false;
  proto.closest ??= () => null;
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100 });
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.setCustomValidity ??= () => {};
  proto.pause ??= () => {};
  proto.load ??= () => {};
  proto.play ??= () => Promise.resolve();
  proto.click = function click() {
    this.dispatchEvent({ type: 'click', target: this, currentTarget: this, bubbles: true, preventDefault() {}, stopPropagation() {} });
  };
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
}

function loadStarterWorkflowPrompt({ mismatchLoaders = false } = {}) {
  const wf = JSON.parse(fs.readFileSync('examples/h3c_first_sequence_starter.json', 'utf8'));
  const output = {};
  const byId = new Map(wf.nodes.map((n) => [n.id, n]));
  const linkById = new Map(wf.links.map((l) => [l[0], l]));
  for (const node of wf.nodes) {
    const inputs = { ...(node.widgets_values_named ?? {}) };
    for (const inp of node.inputs ?? []) {
      if (inp.link != null) {
        const link = linkById.get(inp.link);
        if (link) inputs[inp.name] = [String(link[1]), link[2]];
      }
    }
    output[String(node.id)] = {
      class_type: node.type,
      inputs,
      _meta: { title: node.title || node.type },
    };
  }
  if (mismatchLoaders) {
    // Simulate Windows-exported backslash paths that do not match POSIX installed paths in /object_info.
    for (const [nodeId, key] of [['1', 'unet_name'], ['2', 'clip_name'], ['3', 'vae_name'], ['4', 'vae_name']]) {
      const val = output[nodeId]?.inputs?.[key];
      if (typeof val === 'string') output[nodeId].inputs[key] = val.replaceAll('/', '\\');
    }
  }
  const timelineNode = wf.nodes.find((n) => n.type === 'H3C_Timeline');
  return { workflow: wf, output, timelineId: String(timelineNode.id), byId };
}

const STARTER_OBJECT_INFO_INSTALLED = {
  UNETLoader: {
    output_node: false,
    input: {
      required: {
        unet_name: [['minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors', 'other_model.safetensors']],
        weight_dtype: [['default', 'fp8_e4m3fn']],
      },
    },
  },
  CLIPLoader: {
    output_node: false,
    input: {
      required: {
        clip_name: [['minimax-h3/qwen3vl_32b_minimax_h3_int8_convrot.safetensors', 't5xxl_fp16.safetensors']],
        type: [['minimax', 'sd3']],
      },
      optional: {
        device: [['default', 'cpu']],
      },
    },
  },
  VAELoader: {
    output_node: false,
    input: {
      required: {
        vae_name: [[
          'minimax-h3/minimax_h3_video_vae_int8_convrot.safetensors',
          'minimax-h3/minimax_h3_audio_vae_fp32.safetensors',
          'ae.safetensors',
        ]],
      },
    },
  },
  H3C_SaveSegment: { output_node: true, input: { required: {} } },
  SaveVideo: { output_node: true, input: { required: {} } },
};

test('extractObjectInfoMetadata keeps output_node flags and model loader combos while ignoring non-model combos', () => {
  const meta = extractObjectInfoMetadata(STARTER_OBJECT_INFO_INSTALLED);
  assert.deepEqual(meta.outputNodes, {
    H3C_SaveSegment: { output_node: true },
    SaveVideo: { output_node: true },
  });
  assert.deepEqual(Object.keys(meta.loaderInputs.UNETLoader), ['unet_name']);
  assert.deepEqual(Object.keys(meta.loaderInputs.CLIPLoader), ['clip_name']);
  assert.deepEqual(Object.keys(meta.loaderInputs.VAELoader), ['vae_name']);
  assert.equal('weight_dtype' in meta.loaderInputs.UNETLoader, false);
  assert.equal('type' in meta.loaderInputs.CLIPLoader, false);
  assert.equal('device' in meta.loaderInputs.CLIPLoader, false);
});

test('runModelPreflight catches all four missing starter workflow loaders and ranks compatible installed suggestions', () => {
  const { workflow, output, timelineId } = loadStarterWorkflowPrompt({ mismatchLoaders: true });
  const meta = extractObjectInfoMetadata(STARTER_OBJECT_INFO_INSTALLED);
  const outputs = videoOutputs({ output, workflow }, timelineId, meta.outputNodes);
  const isolated = isolateVideoPrompt({ output, workflow }, timelineId, outputs);

  const report = runModelPreflight({
    promptOutput: isolated.output,
    workflow: isolated.workflow,
    objectInfoMeta: meta,
  });

  assert.equal(report.ok, false);
  assert.equal(report.missing.length, 4);
  const byNode = Object.fromEntries(report.missing.map((item) => [item.nodeId, item]));
  assert.equal(byNode['1'].nodeTitle, '1. Load H3 Diffusion Model');
  assert.equal(byNode['1'].suggestions[0], 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors');
  assert.equal(byNode['2'].nodeTitle, '2. Load H3 Text Encoder (CLIP)');
  assert.equal(byNode['2'].suggestions[0], 'minimax-h3/qwen3vl_32b_minimax_h3_int8_convrot.safetensors');
  assert.equal(byNode['3'].nodeTitle, '3. Load H3 Video VAE');
  assert.equal(byNode['3'].suggestions[0], 'minimax-h3/minimax_h3_video_vae_int8_convrot.safetensors');
  assert.equal(byNode['4'].nodeTitle, '4. Load H3 Audio VAE');
  assert.equal(byNode['4'].suggestions[0], 'minimax-h3/minimax_h3_audio_vae_fp32.safetensors');
  assert.match(formatPreflightSummary(report), /4 missing model files/);
});

test('runModelPreflight ignores unrelated or bypassed canvas loader nodes outside isolateVideoPrompt', () => {
  const { workflow, output, timelineId } = loadStarterWorkflowPrompt();
  // Fix all four active starter loaders to match installed POSIX paths.
  output['1'].inputs.unet_name = 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors';
  output['2'].inputs.clip_name = 'minimax-h3/qwen3vl_32b_minimax_h3_int8_convrot.safetensors';
  output['3'].inputs.vae_name = 'minimax-h3/minimax_h3_video_vae_int8_convrot.safetensors';
  output['4'].inputs.vae_name = 'minimax-h3/minimax_h3_audio_vae_fp32.safetensors';
  // Add an unconnected/unrelated broken loader node on the canvas.
  output['999'] = {
    class_type: 'UNETLoader',
    inputs: { unet_name: 'does_not_exist.safetensors', weight_dtype: 'default' },
    _meta: { title: 'Unrelated UNETLoader' },
  };
  const meta = extractObjectInfoMetadata(STARTER_OBJECT_INFO_INSTALLED);
  const outputs = videoOutputs({ output, workflow }, timelineId, meta.outputNodes);
  const isolated = isolateVideoPrompt({ output, workflow }, timelineId, outputs);

  assert.equal('999' in isolated.output, false, 'unrelated node must be pruned by isolateVideoPrompt');
  const report = runModelPreflight({
    promptOutput: isolated.output,
    workflow: isolated.workflow,
    objectInfoMeta: meta,
  });
  assert.equal(report.ok, true);
  assert.equal(report.missing.length, 0);
  assert.equal(report.checkedCount, 4);
});

test('suggestInstalledModels prefers video VAE for video slot and audio VAE for audio slot', () => {
  const choices = ['ae.safetensors', 'minimax_h3_audio_vae_fp32.safetensors', 'minimax_h3_video_vae_fp16.safetensors'];
  const videoRes = suggestInstalledModels('minimax-h3\\minimax_h3_video_vae_int8.safetensors', choices, {
    nodeTitle: '3. Load H3 Video VAE',
    inputName: 'vae_name',
  });
  assert.equal(videoRes.suggestions[0], 'minimax_h3_video_vae_fp16.safetensors');
  const audioRes = suggestInstalledModels('minimax-h3\\minimax_h3_audio_vae_fp16.safetensors', choices, {
    nodeTitle: '4. Load H3 Audio VAE',
    inputName: 'vae_name',
  });
  assert.equal(audioRes.suggestions[0], 'minimax_h3_audio_vae_fp32.safetensors');
});

test('classifyRenderFailure and progressText classify CUDA OOM, missing model, and general node errors with hints', () => {
  const oomWatch = watchEvent(idleWatch(), 'execution_error', {
    prompt_id: 'p-oom',
    node_id: '7',
    node_type: 'KSampler',
    exception_message: 'CUDA out of memory. Tried to allocate 4.00 GiB',
  });
  const oomClass = classifyRenderFailure(oomWatch.failure);
  assert.equal(oomClass.category, 'cuda_oom');
  assert.match(oomClass.hint, /resolution|clip length|VRAM/i);
  const oomText = progressText(oomWatch, 1, () => 'KSampler');
  assert.match(oomText, /CUDA out of memory/);
  assert.match(oomText, /Lower resolution, clip length, or VRAM usage/i);

  const missingWatch = watchEvent(idleWatch(), 'execution_error', {
    prompt_id: 'p-miss',
    node_id: '1',
    node_type: 'UNETLoader',
    exception_message: "Value not in list: unet_name: 'minimax-h3\\missing.safetensors' not in [...]",
  });
  const missingClass = classifyRenderFailure(missingWatch.failure);
  assert.equal(missingClass.category, 'missing_model');
  const missingText = progressText(missingWatch, 1, () => '1. Load H3 Diffusion Model');
  assert.match(missingText, /Missing model file/);
  assert.match(missingText, /Select an installed model file/i);

  const generalWatch = watchEvent(idleWatch(), 'execution_error', {
    prompt_id: 'p-gen',
    node_id: '12',
    node_type: 'CustomNode',
    exception_message: 'RuntimeError: shape mismatch',
  });
  const generalClass = classifyRenderFailure(generalWatch.failure);
  assert.equal(generalClass.category, 'node_error');
  const generalText = progressText(generalWatch, 1, () => 'CustomNode');
  assert.match(generalText, /^Render failed: CustomNode: RuntimeError: shape mismatch — Check the failing node/i);

  const shapeMismatchWatch = watchEvent(idleWatch(), 'execution_error', {
    prompt_id: 'p-shape',
    node_id: '1',
    node_type: 'UNETLoader',
    exception_message: 'RuntimeError: Error(s) in loading state_dict from fastvideo_fasth3_8step_v2.safetensors: size mismatch for conv_in.weight',
  });
  const shapeMismatchClass = classifyRenderFailure(shapeMismatchWatch.failure);
  assert.equal(shapeMismatchClass.category, 'node_error');
  const shapeMismatchText = progressText(shapeMismatchWatch, 1, () => '1. Load H3 Diffusion Model');
  assert.doesNotMatch(shapeMismatchText, /Missing model file/);
  assert.match(shapeMismatchText, /^Render failed: 1\. Load H3 Diffusion Model:/);
});

test('Studio displays inline preflight banner, single-clip Retry/Dismiss controls, and preserves server batch recovery exclusivity', async () => {
  setupStudioDom();
  const studio = new Studio();
  studio.root.hidden = false;
  studio.refreshHistory = () => {};
  studio.showStory = () => {};
  studio.syncSaveStatus = () => {};
  studio.refreshProjectTrigger = () => {};
  studio.renderNavigation = () => {};
  studio.refreshPlayer = () => {};
  studio.giveBack = () => {};

  let currentWatch = idleWatch();
  let currentBatch = null;
  let currentPreflight = null;
  const actions = { recheck: [], proceed: 0, dismissPreflight: 0, focus: [], retryClip: 0, dismissClip: 0 };

  studio.host = {
    feedNote: null,
    feedMessage: null,
    watch: () => currentWatch,
    batchState: () => currentBatch,
    batchActive: () => false,
    runningBox: () => 1,
    titleOf: (id) => (id === '9' ? 'KSampler' : ''),
    nodeTypeOf: () => '',
    history: { endGroup() {} },
    modelPreflightState: () => currentPreflight,
    recheckModelPreflight: async (opts) => { actions.recheck.push(opts); },
    proceedWithoutModelPreflight: async () => { actions.proceed += 1; },
    dismissModelPreflight: () => { actions.dismissPreflight += 1; currentPreflight = null; studio.syncModelPreflight(); },
    focusWorkflowNode: (id) => { actions.focus.push(id); },
    canRetrySingleClipFailure: () => Boolean(currentWatch.failure && !currentBatch),
    retrySingleClipFailure: async () => { actions.retryClip += 1; currentWatch = idleWatch(); studio.refresh(); },
    dismissSingleClipFailure: () => { actions.dismissClip += 1; currentWatch = idleWatch(); studio.refresh(); },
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

  // 1) Missing models preflight banner shows all 4 starter entries + Jump to node + Re-check & Render.
  const { workflow, output, timelineId } = loadStarterWorkflowPrompt({ mismatchLoaders: true });
  const meta = extractObjectInfoMetadata(STARTER_OBJECT_INFO_INSTALLED);
  const isolated = isolateVideoPrompt({ output, workflow }, timelineId, videoOutputs({ output, workflow }, timelineId, meta.outputNodes));
  currentPreflight = runModelPreflight({ promptOutput: isolated.output, workflow: isolated.workflow, objectInfoMeta: meta });
  studio.refresh();
  assert.equal(studio.preflightBanner.hidden, false);
  assert.equal(studio.preflightBanner.classList.contains('is-warn'), false);
  assert.equal(studio.preflightList.children.length, 4);
  assert.equal(studio.preflightRetryBtn.hidden, false);
  assert.equal(studio.preflightProceedBtn.hidden, true);
  const jumpButtons = findAll(studio.preflightList, (n) => n.classList?.contains?.('h3cx-preflight-jump'));
  assert.equal(jumpButtons.length, 4);
  jumpButtons[0].click();
  assert.deepEqual(actions.focus, ['1']);
  studio.preflightRetryBtn.click();
  assert.deepEqual(actions.recheck, [{ retry: true }]);
  await new Promise((r) => setTimeout(r, 0));

  // 2) Unavailable /object_info warning shows Proceed anyway and Dismiss.
  currentPreflight = createUnavailablePreflight('503 Service Unavailable');
  studio.refresh();
  assert.equal(studio.preflightBanner.hidden, false);
  assert.equal(studio.preflightBanner.classList.contains('is-warn'), true);
  assert.equal(studio.preflightProceedBtn.hidden, false);
  assert.equal(studio.preflightRetryBtn.hidden, true);
  studio.preflightProceedBtn.click();
  assert.equal(actions.proceed, 1);
  await new Promise((r) => setTimeout(r, 0));
  studio.preflightDismissBtn.click();
  assert.equal(actions.dismissPreflight, 1);
  assert.equal(studio.preflightBanner.hidden, true);

  // 3) Single-clip CUDA OOM shows classified hint + Retry and Dismiss in activity bar.
  currentWatch = watchEvent(idleWatch(), 'execution_error', {
    prompt_id: 'clip-1',
    node_id: '9',
    node_type: 'KSampler',
    exception_message: 'CUDA out of memory',
  });
  studio.refresh();
  assert.match(studio.progressEl.textContent, /CUDA out of memory/);
  assert.match(studio.progressEl.textContent, /Lower resolution/i);
  assert.equal(studio.activity.classList.contains('is-error'), true);
  assert.equal(studio.activity.classList.contains('h3cx-empty'), false);
  assert.equal(studio.retryClipButton.hidden, false);
  assert.equal(studio.dismissClipButton.hidden, false);
  assert.equal(studio.retryBatchButton.hidden, true);

  // Clicking Dismiss clears failure and hides empty activity bar.
  studio.dismissClipButton.click();
  assert.equal(actions.dismissClip, 1);
  assert.equal(studio.retryClipButton.hidden, true);
  assert.equal(studio.dismissClipButton.hidden, true);
  assert.equal(studio.activity.classList.contains('h3cx-empty'), true);

  // Clicking Retry invokes host.retrySingleClipFailure and clears failure state.
  currentWatch = watchEvent(idleWatch(), 'execution_error', {
    prompt_id: 'clip-2',
    node_id: '9',
    node_type: 'KSampler',
    exception_message: 'CUDA out of memory',
  });
  studio.refresh();
  studio.retryClipButton.click();
  assert.equal(actions.retryClip, 1);
  assert.equal(studio.retryClipButton.hidden, true);

  // 4) Recoverable server batch failure shows ONLY server batch controls, never duplicate single-clip buttons.
  currentBatch = {
    id: 'b-fail',
    state: 'failed',
    mode: 'steps',
    total_steps: 3,
    current_index: 1,
    completed_steps: 1,
    error: { code: 'execution_error', message: 'CUDA OOM' },
  };
  currentWatch = watchEvent(idleWatch(), 'execution_error', {
    prompt_id: 'bp-2',
    node_id: '9',
    node_type: 'KSampler',
    exception_message: 'CUDA OOM',
  });
  studio.refresh();
  assert.equal(studio.retryBatchButton.hidden, false);
  assert.equal(studio.continueBatchButton.hidden, false);
  assert.equal(studio.dismissBatchButton.hidden, false);
  assert.equal(studio.retryClipButton.hidden, true);
  assert.equal(studio.dismissClipButton.hidden, true);

  studio.close();
});

test('Studio preflight action buttons guard against rapid double-clicks and overlapping calls', async () => {
  setupStudioDom();
  const studio = new Studio();
  studio.root.hidden = false;
  studio.refreshHistory = () => {};
  studio.showStory = () => {};
  studio.syncSaveStatus = () => {};
  studio.refreshProjectTrigger = () => {};
  studio.renderNavigation = () => {};
  studio.refreshPlayer = () => {};
  studio.giveBack = () => {};

  const pending = [];
  const calls = [];
  const deferred = (label) => new Promise((resolve) => {
    calls.push(label);
    pending.push(resolve);
  });

  studio.host = {
    feedNote: null,
    feedMessage: null,
    watch: () => idleWatch(),
    batchState: () => null,
    batchActive: () => false,
    runningBox: () => null,
    titleOf: () => '',
    nodeTypeOf: () => '',
    history: { endGroup() {} },
    modelPreflightState: () => createUnavailablePreflight('503 Service Unavailable'),
    recheckModelPreflight: (opts) => deferred(`recheck:${Boolean(opts?.retry)}`),
    proceedWithoutModelPreflight: () => deferred('proceed'),
    dismissModelPreflight: () => {},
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

  studio.refresh();

  // Rapid clicks across Re-check & Render, Refresh models, and Proceed anyway must only fire once while locked.
  studio.preflightRetryBtn.click();
  studio.preflightRetryBtn.click();
  studio.preflightRefreshBtn.click();
  studio.preflightProceedBtn.click();
  assert.deepEqual(calls, ['recheck:true']);
  assert.equal(studio.preflightRetryBtn.disabled, true);
  assert.equal(studio.preflightRefreshBtn.disabled, true);
  assert.equal(studio.preflightProceedBtn.disabled, true);

  pending.shift()();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(studio.preflightRetryBtn.disabled, false);
  assert.equal(studio.preflightRefreshBtn.disabled, false);
  assert.equal(studio.preflightProceedBtn.disabled, false);

  // Rapid double-click on Proceed anyway fires only once.
  studio.preflightProceedBtn.click();
  studio.preflightProceedBtn.click();
  assert.deepEqual(calls, ['recheck:true', 'proceed']);
  pending.shift()();
  await new Promise((r) => setTimeout(r, 0));

  // Rapid double-click on Refresh models fires only once.
  studio.preflightRefreshBtn.click();
  studio.preflightRefreshBtn.click();
  assert.deepEqual(calls, ['recheck:true', 'proceed', 'recheck:false']);
  pending.shift()();
  await new Promise((r) => setTimeout(r, 0));

  studio.close();
});

test('TimelineHost end-to-end preflight blocks missing starter models, refreshes on recheck, and retries exact clip/bridge/layer/patch targets', async () => {
  setupStudioDom();
  const mock = {
    listeners: new Map(),
    fetchCalls: [],
    promptCalls: [],
    objectInfoFetches: 0,
    objectInfoFail: false,
    centeredNode: null,
    selectedNode: null,
    emit(type, detail) {
      for (const fn of this.listeners.get(type) ?? []) fn({ detail });
    },
  };
  const { workflow, output: starterOutput } = loadStarterWorkflowPrompt({ mismatchLoaders: true });
  const liveOutput = structuredClone(starterOutput);
  const graphNodes = new Map(workflow.nodes.map((n) => [n.id, { id: n.id, type: n.type, title: n.title }]));
  const rootGraph = {
    id: 'g-starter',
    getNodeById(id) { return graphNodes.get(Number(id)) ?? graphNodes.get(id) ?? null; },
  };

  let promptCounter = 0;
  const comfyApp = {
    rootGraph,
    graph: rootGraph,
    canvas: {
      graph: rootGraph,
      setGraph() {},
      deselectAllNodes() { mock.selectedNode = null; },
      selectNode(n) { mock.selectedNode = n; },
      centerOnNode(n) { mock.centeredNode = n; },
    },
    ui: { settings: { getSettingValue: () => 0 } },
    registerExtension(ext) { ext.setup?.(); },
    async graphToPrompt() {
      return { output: structuredClone(liveOutput), workflow: structuredClone(workflow) };
    },
  };
  const comfyApi = {
    emit(type, detail) { mock.emit(type, detail); },
    addEventListener(type, fn) {
      if (!mock.listeners.has(type)) mock.listeners.set(type, new Set());
      mock.listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) { mock.listeners.get(type)?.delete(fn); },
    async fetchApi(url, init = {}) {
      mock.fetchCalls.push({ url, init });
      if (url === '/object_info') {
        mock.objectInfoFetches += 1;
        if (mock.objectInfoFail) return { ok: false, status: 503, json: async () => ({}) };
        return { ok: true, status: 200, json: async () => STARTER_OBJECT_INFO_INSTALLED };
      }
      if (url === '/prompt') {
        promptCounter += 1;
        const body = JSON.parse(init.body);
        mock.promptCalls.push(body);
        return { ok: true, status: 200, text: async () => JSON.stringify({ prompt_id: `p-${promptCounter}` }), json: async () => ({ prompt_id: `p-${promptCounter}` }) };
      }
      if (url.startsWith('/h3c/timeline/batches')) {
        return { ok: true, status: 200, text: async () => JSON.stringify({ ok: true, batches: [], active_batch_id: null }), json: async () => ({ ok: true, batches: [], active_batch_id: null }) };
      }
      return { ok: true, status: 200, text: async () => JSON.stringify({ ok: true }), json: async () => ({ ok: true }) };
    },
  };

  globalThis.__H3C_TEST_APP__ = comfyApp;
  globalThis.__H3C_TEST_API__ = comfyApi;
  registerHooks({
    resolve(specifier, context, nextResolve) {
      if (specifier.endsWith('/scripts/app.js') || specifier === '../../scripts/app.js') {
        return { url: 'data:text/javascript,export const app = globalThis.__H3C_TEST_APP__;', shortCircuit: true };
      }
      if (specifier.endsWith('/scripts/api.js') || specifier === '../../scripts/api.js') {
        return { url: 'data:text/javascript,export const api = globalThis.__H3C_TEST_API__;', shortCircuit: true };
      }
      return nextResolve(specifier, context);
    },
  });

  const { TimelineHost } = await import('../../web/h3c_timeline.js');
  const tlWidget = {
    name: 'timeline',
    value: liveOutput['5'].inputs.timeline,
    computeSize: () => [200, 20],
  };
  const nameWidget = { name: 'name', value: 'starter_seq' };
  const ctxWidget = { name: 'context_frames', value: 39 };
  const node = {
    id: 5,
    graph: rootGraph,
    properties: {},
    widgets: [tlWidget, nameWidget, ctxWidget],
    inputs: [],
    outputs: [],
    size: [440, 320],
    addDOMWidget: () => ({ serialize: false, options: {} }),
    addWidget: () => ({ serialize: false, options: {} }),
    setDirtyCanvas() {},
  };

  const host = new TimelineHost(node);
  host.saved = { ready: Promise.resolve(), flush: async () => {}, changed() {}, destroy() {} };

  // 1) Initial Render with starter workflow blocks /prompt and reports all 4 missing loaders.
  const blocked = await host.queue(1, 1);
  assert.deepEqual(blocked, { preflightBlocked: true });
  assert.equal(mock.promptCalls.length, 0, '/prompt must not be called when models are missing');
  assert.equal(host.modelPreflight?.missing?.length, 4);

  // 2) focusWorkflowNode jumps to node 1 on ComfyUI canvas.
  assert.equal(host.focusWorkflowNode('1'), true);
  assert.equal(mock.selectedNode?.id, 1);
  assert.equal(mock.centeredNode?.id, 1);

  // 3) Fix the 4 loader filenames and click Re-check & Render -> refreshes /object_info, clears banner, queues /prompt.
  liveOutput['1'].inputs.unet_name = 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors';
  liveOutput['2'].inputs.clip_name = 'minimax-h3/qwen3vl_32b_minimax_h3_int8_convrot.safetensors';
  liveOutput['3'].inputs.vae_name = 'minimax-h3/minimax_h3_video_vae_int8_convrot.safetensors';
  liveOutput['4'].inputs.vae_name = 'minimax-h3/minimax_h3_audio_vae_fp32.safetensors';
  const beforeFetches = mock.objectInfoFetches;
  const recheckReport = await host.recheckModelPreflight({ retry: true });
  assert.equal(recheckReport.ok, true);
  assert.equal(mock.objectInfoFetches, beforeFetches + 1, 'Re-check must force-refresh /object_info');
  assert.equal(host.modelPreflight, null);
  assert.equal(mock.promptCalls.length, 1);

  // 4) Single-clip execution_error -> Retry re-queues exact target (clip, bridge, layer, patch) and clears failure.
  mock.emit('execution_start', { prompt_id: 'p-1' });
  mock.emit('execution_error', {
    prompt_id: 'p-1',
    node_id: '10',
    node_type: 'KSampler',
    exception_message: 'CUDA out of memory',
  });
  assert.equal(host.canRetrySingleClipFailure(), true);
  assert.match(host.progress(), /CUDA out of memory/);
  await host.retrySingleClipFailure();
  assert.equal(mock.promptCalls.length, 2);
  const retriedTimeline = JSON.parse(mock.promptCalls[1].prompt['5'].inputs.timeline);
  assert.equal(retriedTimeline.render_box, 1);

  // Patch retry preserves exact render_patch target.
  mock.emit('execution_success', { prompt_id: 'p-2' });
  await host.queue(1, null, null, null, null, 'patch-1');
  assert.equal(mock.promptCalls.length, 3);
  mock.emit('execution_start', { prompt_id: 'p-3' });
  mock.emit('execution_error', {
    prompt_id: 'p-3',
    node_id: '10',
    node_type: 'KSampler',
    exception_message: 'CUDA out of memory',
  });
  await host.retrySingleClipFailure();
  assert.equal(mock.promptCalls.length, 4);
  const retriedPatchTl = JSON.parse(mock.promptCalls[3].prompt['5'].inputs.timeline);
  assert.equal(retriedPatchTl.render_patch, 'patch-1');

  // Bridge retry preserves exact render_bridge target.
  mock.emit('execution_success', { prompt_id: 'p-4' });
  await host.queue(1, null, 'bridge-2');
  assert.equal(mock.promptCalls.length, 5);
  mock.emit('execution_start', { prompt_id: 'p-5' });
  mock.emit('execution_error', {
    prompt_id: 'p-5',
    node_id: '10',
    node_type: 'KSampler',
    exception_message: 'CUDA out of memory',
  });
  await host.retrySingleClipFailure();
  assert.equal(mock.promptCalls.length, 6);
  const retriedBridgeTl = JSON.parse(mock.promptCalls[5].prompt['5'].inputs.timeline);
  assert.equal(retriedBridgeTl.render_bridge, 'bridge-2');

  // Layer retry preserves exact render_layer target.
  mock.emit('execution_success', { prompt_id: 'p-6' });
  await host.queue(1, null, null, null, 'layer-b');
  assert.equal(mock.promptCalls.length, 7);
  mock.emit('execution_start', { prompt_id: 'p-7' });
  mock.emit('execution_error', {
    prompt_id: 'p-7',
    node_id: '10',
    node_type: 'KSampler',
    exception_message: 'CUDA out of memory',
  });
  await host.retrySingleClipFailure();
  assert.equal(mock.promptCalls.length, 8);
  const retriedLayerTl = JSON.parse(mock.promptCalls[7].prompt['5'].inputs.timeline);
  assert.equal(retriedLayerTl.render_layer, 'layer-b');

  // Dismiss clears single-clip failure state completely.
  mock.emit('execution_start', { prompt_id: 'p-8' });
  mock.emit('execution_error', {
    prompt_id: 'p-8',
    node_id: '10',
    node_type: 'KSampler',
    exception_message: 'CUDA out of memory',
  });
  host.dismissSingleClipFailure();
  assert.equal(host.watch().failure, null);
  assert.equal(host.progress(), '');

  // 5) Temporarily unavailable /object_info warns and allows Proceed anyway.
  mock.objectInfoFail = true;
  host._objectInfoMetaPromise = null;
  host._outputNodeDefinitionsPromise = null;
  host._lastObjectInfoMeta = null;
  await assert.rejects(() => host.queue(1, 1), /503/);
  assert.equal(host.modelPreflight?.unavailable, true);
  await host.proceedWithoutModelPreflight();
  assert.equal(host.modelPreflight, null);
  assert.equal(mock.promptCalls.length, 9, 'Proceed anyway must submit /prompt even when /object_info is unavailable');

  // 6) Single-clip retry failure preserves lastEndedPromptId, sets feedMessage, and rethrows.
  mock.emit('execution_start', { prompt_id: 'p-9' });
  mock.emit('execution_error', {
    prompt_id: 'p-9',
    node_id: '10',
    node_type: 'KSampler',
    exception_message: 'CUDA out of memory',
  });
  const origFetchApi = comfyApi.fetchApi;
  let promptFailStatus = 500;
  let shouldFailPrompt = true;
  comfyApi.fetchApi = async (url, init = {}) => {
    if (url === '/prompt' && shouldFailPrompt) {
      return {
        ok: false,
        status: promptFailStatus,
        text: async () => JSON.stringify({ error: { message: 'Queue backend overloaded' } }),
        json: async () => ({ error: { message: 'Queue backend overloaded' } }),
      };
    }
    return origFetchApi(url, init);
  };
  try {
    mock.objectInfoFail = false;
    assert.equal(host.failedSingleClipBox(), host.editor.state.boxes[0].id, 'failedSingleClipBox must resolve the queued clip box id');
    await assert.rejects(() => host.retrySingleClipFailure(), /Queue backend overloaded|500/);
    assert.equal(host.lastEndedPromptId, 'p-9', 'lastEndedPromptId must be preserved when retry queuing fails');
    assert.equal(host.canRetrySingleClipFailure(), true, 'retry context must remain available after queue failure');
    assert.match(host.feedMessage, /Could not retry render:/);
    assert.match(host.progress(), /Could not retry render:/);

    // 7) recheckModelPreflight({ retry: true }) when metadata succeeds and /prompt fails:
    //    must close preflight banner (NOT show unavailable-metadata banner), set feedMessage, and rethrow.
    host.dismissSingleClipFailure();
    liveOutput['1'].inputs.unet_name = 'minimax-h3\\fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors';
    const reblocked = await host.queue(1, 1);
    assert.deepEqual(reblocked, { preflightBlocked: true });
    assert.equal(host.modelPreflight?.missing?.length, 1);
    liveOutput['1'].inputs.unet_name = 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors';
    await assert.rejects(() => host.recheckModelPreflight({ retry: true }), /Queue backend overloaded|500/);
    assert.equal(host.modelPreflight, null, 'must NOT misreport post-preflight queue error as unavailable metadata');
    assert.match(host.feedMessage, /Could not queue render:/);
    assert.match(host.progress(), /Could not queue render:/);

    // 8) proceedWithoutModelPreflight() when /prompt fails: sets feedMessage and rethrows.
    mock.objectInfoFail = true;
    host._objectInfoMetaPromise = null;
    host._outputNodeDefinitionsPromise = null;
    host._lastObjectInfoMeta = null;
    await assert.rejects(() => host.queue(1, 1), /503/);
    assert.equal(host.modelPreflight?.unavailable, true);
    await assert.rejects(() => host.proceedWithoutModelPreflight(), /Queue backend overloaded|500/);
    assert.equal(host.modelPreflight, null);
    assert.match(host.feedMessage, /Could not queue render:/);
    assert.match(host.progress(), /Could not queue render:/);
  } finally {
    comfyApi.fetchApi = origFetchApi;
  }

  host.removed = true;
  clearTimeout(host.timer);
  clearTimeout(host.stillTimer);
  clearTimeout(host.referenceTimer);
});

test('Studio recovery buttons lock with runAsyncAction and surface rejected errors in the activity bar', async () => {
  setupStudioDom();
  const studio = new Studio();
  studio.root.hidden = false;
  studio.refreshHistory = () => {};
  studio.showStory = () => {};
  studio.syncSaveStatus = () => {};
  studio.refreshProjectTrigger = () => {};
  studio.renderNavigation = () => {};
  studio.refreshPlayer = () => {};
  studio.giveBack = () => {};

  const flush = () => new Promise((r) => setTimeout(r, 0));
  let resolveRetry;
  let retryCalls = 0;
  let rejectRetry = null;

  studio.host = {
    feedNote: null,
    feedMessage: null,
    watch: () => watchEvent(idleWatch(), 'execution_error', {
      prompt_id: 'clip-err-1',
      node_id: '9',
      node_type: 'KSampler',
      exception_message: 'CUDA out of memory',
    }),
    batchState: () => null,
    batchActive: () => false,
    runningBox: () => 1,
    titleOf: () => 'KSampler',
    nodeTypeOf: () => 'KSampler',
    history: { endGroup() {} },
    modelPreflightState: () => createUnavailablePreflight('503 Service Unavailable'),
    canRetrySingleClipFailure: () => true,
    retrySingleClipFailure: () => {
      retryCalls += 1;
      return new Promise((res, rej) => {
        resolveRetry = res;
        rejectRetry = rej;
      });
    },
    recheckModelPreflight: async () => {
      throw new Error('POST /prompt failed (500)');
    },
    proceedWithoutModelPreflight: async () => {
      throw new Error('Server queue unavailable');
    },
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

  studio.refresh();
  assert.equal(studio.retryClipButton.hidden, false);

  // 1) retryClipButton locks against double-click, sets aria-busy, and surfaces rejection in activity bar.
  studio.retryClipButton.click();
  studio.retryClipButton.click();
  assert.equal(retryCalls, 1);
  assert.equal(studio.retryClipButton.disabled, true);
  assert.equal(studio.retryClipButton.getAttribute('aria-busy'), 'true');
  assert.equal(studio.retryClipButton.textContent, 'Retrying…');

  rejectRetry(new Error('Network offline'));
  await flush();
  assert.equal(studio.retryClipButton.disabled, false);
  assert.equal(studio.retryClipButton.getAttribute('aria-busy'), null);
  assert.equal(studio.retryClipButton.textContent, 'Retry');
  assert.equal(studio.errorToast.hidden, false);
  assert.equal(studio.errorToast.getAttribute('role'), 'alert');
  assert.match(studio.errorToastText.textContent, /Could not retry render: Network offline/);
  assert.equal(studio.errorToastDismissBtn.hidden, false);

  // Dismissing the error toast hides it cleanly.
  studio.errorToastDismissBtn.click();
  assert.equal(studio.errorToast.hidden, true);

  // 2) preflightRetryBtn surfaces rejection in dismissible error toast.
  studio.preflightRetryBtn.hidden = false;
  studio.preflightRetryBtn.click();
  await flush();
  assert.equal(studio.errorToast.hidden, false);
  assert.match(studio.errorToastText.textContent, /Could not queue render: POST \/prompt failed \(500\)/);

  // 3) preflightProceedBtn surfaces rejection in dismissible error toast.
  studio.hideErrorNotice();
  studio.preflightProceedBtn.hidden = false;
  studio.preflightProceedBtn.click();
  await flush();
  assert.equal(studio.errorToast.hidden, false);
  assert.match(studio.errorToastText.textContent, /Could not queue render: Server queue unavailable/);

  studio.close();
});

test('Studio _showRecoveryError surfaces dismissible error toast even when host.feedMessage is populated without duplicating text', async () => {
  setupStudioDom();
  const studio = new Studio();
  studio.root.hidden = false;
  studio.refreshHistory = () => {};
  studio.showStory = () => {};
  studio.syncSaveStatus = () => {};
  studio.refreshProjectTrigger = () => {};
  studio.renderNavigation = () => {};
  studio.refreshPlayer = () => {};
  studio.giveBack = () => {};

  const announcements = [];
  studio.announcer = {
    announce(msg, opts) { announcements.push({ msg, opts }); },
    clear() {},
  };

  const flush = () => new Promise((r) => setTimeout(r, 0));
  const host = {
    feedNote: null,
    feedMessage: 'Stale earlier status message',
    watch: () => idleWatch(), // singleClipFailed === false
    progress() { return this.feedMessage ?? ''; },
    batchState: () => null,
    batchActive: () => false,
    runningBox: () => null,
    titleOf: () => '',
    nodeTypeOf: () => '',
    history: { endGroup() {} },
    modelPreflightState: () => null,
    canRetrySingleClipFailure: () => false,
    recheckModelPreflight: async () => {
      const err = new Error('POST /prompt failed (500)');
      host.feedMessage = `Could not queue render: ${err.message}`;
      studio.refreshProgress();
      throw err;
    },
    proceedWithoutModelPreflight: async () => {
      const err = new Error('Queue full');
      // Leave a stale unrelated feedMessage to verify it cannot mask the fresh error.
      host.feedMessage = 'Stale unrelated warning';
      throw err;
    },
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
  studio.host = host;
  studio.refresh();

  // 1) Post-preflight queue failure sets host.feedMessage before rethrowing:
  // Studio must surface the dismissible error toast with assertive announcement and avoid duplicate text in progressEl.
  studio.preflightRetryBtn.hidden = false;
  studio.preflightRetryBtn.click();
  await flush();
  assert.equal(studio.errorToast.hidden, false);
  assert.equal(studio.errorToast.getAttribute('role'), 'alert');
  assert.match(studio.errorToastText.textContent, /Could not queue render: POST \/prompt failed \(500\)/);
  assert.equal(host.feedMessage, null, 'matching host.feedMessage should be cleared to avoid duplicate text');
  assert.equal(studio.progressEl.textContent, '', 'progressEl must not duplicate the recovery error');
  assert.ok(
    announcements.some((a) => /POST \/prompt failed \(500\)/.test(a.msg) && a.opts?.politeness === 'assertive'),
    'recovery error must be announced assertively',
  );

  // Dismiss button hides the error toast.
  studio.errorToastDismissBtn.click();
  assert.equal(studio.errorToast.hidden, true);

  // 2) Stale unrelated host.feedMessage must NOT mask a fresh recovery error.
  studio.preflightProceedBtn.hidden = false;
  studio.preflightProceedBtn.click();
  await flush();
  assert.equal(studio.errorToast.hidden, false);
  assert.match(studio.errorToastText.textContent, /Could not queue render: Queue full/);

  studio.close();
});

test('classifyRenderFailure returns structured recovery actions and formatRenderFailureForCopy formats clipboard text', () => {
  const oomWithNode = classifyRenderFailure({
    node: '7',
    type: 'KSampler',
    message: 'CUDA out of memory. Tried to allocate 4.00 GiB',
  });
  assert.deepEqual(
    oomWithNode.actions,
    [
      { id: 'edit_clip', label: 'Edit clip' },
      { id: 'jump_node', label: 'Jump to failing node' },
      { id: 'copy_error', label: 'Copy error' },
      { id: 'diagnostics', label: 'Diagnostics' },
    ],
  );

  const oomNoNode = classifyRenderFailure({
    node: '',
    type: 'KSampler',
    message: 'CUDA out of memory',
  });
  assert.deepEqual(
    oomNoNode.actions.map((a) => a.id),
    ['edit_clip', 'copy_error', 'diagnostics'],
  );

  const missingWithNode = classifyRenderFailure({
    node: '1',
    type: 'UNETLoader',
    message: "Value not in list: unet_name: 'missing.safetensors'",
  });
  assert.deepEqual(
    missingWithNode.actions,
    [
      { id: 'check_models', label: 'Check models' },
      { id: 'jump_node', label: 'Jump to failing node' },
      { id: 'copy_error', label: 'Copy error' },
      { id: 'diagnostics', label: 'Diagnostics' },
    ],
  );

  const missingNoNode = classifyRenderFailure({
    node: '   ',
    type: 'UNETLoader',
    message: 'File not found: missing.safetensors',
  });
  assert.deepEqual(
    missingNoNode.actions.map((a) => a.id),
    ['check_models', 'copy_error', 'diagnostics'],
  );

  const nodeErrWithNode = classifyRenderFailure({
    node: '12',
    type: 'CustomNode',
    message: 'RuntimeError: shape mismatch',
  });
  assert.deepEqual(
    nodeErrWithNode.actions,
    [
      { id: 'jump_node', label: 'Jump to failing node' },
      { id: 'copy_error', label: 'Copy error' },
      { id: 'diagnostics', label: 'Diagnostics' },
    ],
  );

  const nullFailure = classifyRenderFailure(null);
  assert.deepEqual(
    nullFailure.actions.map((a) => a.id),
    ['copy_error', 'diagnostics'],
  );

  const formatted = formatRenderFailureForCopy(
    { node: '7', type: 'KSampler', message: 'CUDA out of memory' },
    { titleOf: () => 'Main Sampler', box: 2 },
  );
  assert.match(formatted, /^Render failed \(CUDA out of memory\)/);
  assert.match(formatted, /Clip: 2/);
  assert.match(formatted, /Node: Main Sampler \(KSampler\) \[#7\]/);
  assert.match(formatted, /Error: CUDA out of memory/);
  assert.match(formatted, /Hint: Lower resolution/);
  assert.equal(formatRenderFailureForCopy(null), '');
});

test('Studio activity bar wires structured single-clip render failure recovery actions and preserves batch exclusivity', async () => {
  setupStudioDom();
  const studio = new Studio();
  studio.root.hidden = false;
  studio.refreshHistory = () => {};
  studio.showStory = () => {};
  studio.syncSaveStatus = () => {};
  studio.refreshProjectTrigger = () => {};
  studio.renderNavigation = () => {};
  studio.refreshPlayer = () => {};
  studio.giveBack = () => {};

  const flush = () => new Promise((r) => setTimeout(r, 0));
  let currentWatch = idleWatch();
  let currentBatch = null;
  let failedBoxId = 'clip-b';
  let activeBox = { id: 'clip-active' };
  const focusedNodes = [];
  const recheckCalls = [];
  const inspected = [];
  const selectedIndices = [];
  const diagnosticsCalls = [];
  const toasts = [];
  let rejectRecheck = null;

  studio.inspect = (target) => { inspected.push(target); };
  studio.downloadDiagnostics = async (opts) => { diagnosticsCalls.push(opts); return { ok: true }; };
  studio.showStatusToast = (msg) => { toasts.push(msg); };

  const host = {
    feedNote: null,
    feedMessage: null,
    watch: () => currentWatch,
    batchState: () => currentBatch,
    batchActive: () => false,
    runningBox: () => 2,
    titleOf: (id) => (id === '9' ? 'H3 Sampler' : id === '1' ? '1. Load H3 Diffusion Model' : ''),
    nodeTypeOf: () => '',
    history: { endGroup() {} },
    modelPreflightState: () => null,
    canRetrySingleClipFailure: () => Boolean(currentWatch.failure && !currentBatch),
    failedSingleClipBox: () => failedBoxId,
    focusWorkflowNode: (id) => { focusedNodes.push(id); return true; },
    recheckModelPreflight: (opts) => {
      recheckCalls.push(opts);
      return new Promise((resolve, reject) => {
        if (rejectRecheck) {
          const err = rejectRecheck;
          rejectRecheck = null;
          reject(err);
        } else {
          resolve({ ok: true });
        }
      });
    },
    retrySingleClipFailure: async () => {},
    dismissSingleClipFailure: () => { currentWatch = idleWatch(); studio.refresh(); },
    editor: {
      host: { projectAttached: false },
      selected: 0,
      state: { boxes: [{ id: 'clip-active' }, { id: 'clip-b' }] },
      select: (idx) => { selectedIndices.push(idx); host.editor.selected = idx; },
      box: () => activeBox,
      fullLink: { hidden: true, getAttribute: () => null },
      fullDownloadLink: { download: '' },
      partialVideo: null,
      previewVideo: null,
      status: null,
    },
  };
  studio.host = host;

  // 1) CUDA OOM shows Edit clip, Jump to failing node, Copy error, Diagnostics (and hides Check models).
  currentWatch = watchEvent(idleWatch(), 'execution_error', {
    prompt_id: 'p-oom-1',
    node_id: '9',
    node_type: 'KSampler',
    exception_message: 'CUDA out of memory. Tried to allocate 2.00 GiB',
  });
  studio.refresh();
  assert.equal(studio.editFailedClipButton.hidden, false);
  assert.equal(studio.checkFailedModelsButton.hidden, true);
  assert.equal(studio.jumpFailedNodeButton.hidden, false);
  assert.equal(studio.copyFailureButton.hidden, false);
  assert.equal(studio.failureDiagnosticsButton.hidden, false);

  // Jump to failing node calls host.focusWorkflowNode(failure.node).
  studio.jumpFailedNodeButton.click();
  assert.deepEqual(focusedNodes, ['9']);

  // Edit clip selects failed box from failedSingleClipBox() and inspects it.
  studio.editFailedClipButton.click();
  assert.deepEqual(selectedIndices, [1]);
  assert.deepEqual(inspected[0], { kind: 'clip', box: 'clip-b', reveal: true });

  // Edit clip falls back to active editor clip when failedSingleClipBox() returns null.
  failedBoxId = null;
  studio.editFailedClipButton.click();
  assert.deepEqual(inspected[1], { kind: 'clip', box: 'clip-active', reveal: true });

  // Diagnostics calls downloadDiagnostics with buttonEl.
  studio.failureDiagnosticsButton.click();
  await flush();
  assert.equal(diagnosticsCalls.length, 1);
  assert.equal(diagnosticsCalls[0].buttonEl, studio.failureDiagnosticsButton);

  // Copy error writes formatted summary to navigator.clipboard.writeText and shows toast.
  const origNavigatorDesc = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
  const copied = [];
  const setNavigator = (val) => Object.defineProperty(globalThis, 'navigator', {
    value: val,
    configurable: true,
    writable: true,
  });
  try {
    setNavigator({
      clipboard: {
        writeText: async (text) => { copied.push(text); },
      },
    });
    studio.copyFailureButton.click();
    await flush();
    assert.equal(copied.length, 1);
    assert.match(copied[0], /CUDA out of memory/);
    assert.match(copied[0], /H3 Sampler \(KSampler\) \[#9\]/);
    assert.ok(toasts.some((t) => /copied/i.test(t)));

    // Missing clipboard surfaces _showRecoveryError.
    studio.hideErrorNotice();
    setNavigator({});
    studio.copyFailureButton.click();
    await flush();
    assert.equal(studio.errorToast.hidden, false);
    assert.match(studio.errorToastText.textContent, /Could not copy error/i);

    // Rejected clipboard surfaces _showRecoveryError.
    studio.hideErrorNotice();
    setNavigator({
      clipboard: {
        writeText: async () => { throw new Error('Permission denied'); },
      },
    });
    studio.copyFailureButton.click();
    await flush();
    assert.equal(studio.errorToast.hidden, false);
    assert.match(studio.errorToastText.textContent, /Could not copy error: Permission denied/);
  } finally {
    if (origNavigatorDesc) {
      Object.defineProperty(globalThis, 'navigator', origNavigatorDesc);
    } else {
      delete globalThis.navigator;
    }
  }

  // 2) Missing model shows Check models, Jump to failing node, Copy error, Diagnostics (hides Edit clip).
  currentWatch = watchEvent(idleWatch(), 'execution_error', {
    prompt_id: 'p-miss-1',
    node_id: '1',
    node_type: 'UNETLoader',
    exception_message: "Value not in list: unet_name: 'missing.safetensors'",
  });
  studio.refresh();
  assert.equal(studio.editFailedClipButton.hidden, true);
  assert.equal(studio.checkFailedModelsButton.hidden, false);
  assert.equal(studio.jumpFailedNodeButton.hidden, false);
  assert.equal(studio.copyFailureButton.hidden, false);
  assert.equal(studio.failureDiagnosticsButton.hidden, false);

  // Check models calls recheckModelPreflight({ retry: false }).
  studio.checkFailedModelsButton.click();
  await flush();
  assert.deepEqual(recheckCalls, [{ retry: false }]);

  // Check models rejection surfaces _showRecoveryError.
  studio.hideErrorNotice();
  rejectRecheck = new Error('Server offline');
  studio.checkFailedModelsButton.click();
  await flush();
  assert.equal(studio.errorToast.hidden, false);
  assert.match(studio.errorToastText.textContent, /Could not check models: Server offline/);

  // 3) Generic node_error shows Jump to failing node, Copy error, Diagnostics (hides Edit clip & Check models).
  currentWatch = watchEvent(idleWatch(), 'execution_error', {
    prompt_id: 'p-node-1',
    node_id: '12',
    node_type: 'CustomNode',
    exception_message: 'RuntimeError: shape mismatch',
  });
  studio.refresh();
  assert.equal(studio.editFailedClipButton.hidden, true);
  assert.equal(studio.checkFailedModelsButton.hidden, true);
  assert.equal(studio.jumpFailedNodeButton.hidden, false);
  assert.equal(studio.copyFailureButton.hidden, false);
  assert.equal(studio.failureDiagnosticsButton.hidden, false);

  // 4) Empty failure.node or absent focusWorkflowNode hides Jump to failing node.
  currentWatch = watchEvent(idleWatch(), 'execution_error', {
    prompt_id: 'p-nonode',
    node_id: '',
    node_type: 'CustomNode',
    exception_message: 'RuntimeError: failed',
  });
  studio.refresh();
  assert.equal(studio.jumpFailedNodeButton.hidden, true);
  assert.equal(studio.copyFailureButton.hidden, false);

  currentWatch = watchEvent(idleWatch(), 'execution_error', {
    prompt_id: 'p-nofocus',
    node_id: '12',
    node_type: 'CustomNode',
    exception_message: 'RuntimeError: failed',
  });
  const savedFocus = host.focusWorkflowNode;
  delete host.focusWorkflowNode;
  studio.refresh();
  assert.equal(studio.jumpFailedNodeButton.hidden, true);
  host.focusWorkflowNode = savedFocus;

  // 5) Failed server batch exposes unified failure recovery buttons while keeping single-clip Retry/Dismiss exclusive.
  currentBatch = {
    id: 'b-fail-2',
    state: 'failed',
    mode: 'steps',
    total_steps: 2,
    current_index: 0,
    completed_steps: 0,
    error: { code: 'execution_error', message: 'CUDA OOM' },
  };
  currentWatch = watchEvent(idleWatch(), 'execution_error', {
    prompt_id: 'bp-99',
    node_id: '9',
    node_type: 'KSampler',
    exception_message: 'CUDA out of memory',
  });
  studio.refresh();
  assert.equal(studio.retryBatchButton.hidden, false);
  assert.equal(studio.editFailedClipButton.hidden, false);
  assert.equal(studio.checkFailedModelsButton.hidden, true);
  assert.equal(studio.jumpFailedNodeButton.hidden, true);
  assert.equal(studio.copyFailureButton.hidden, false);
  assert.equal(studio.failureDiagnosticsButton.hidden, false);
  assert.equal(studio.retryClipButton.hidden, true);
  assert.equal(studio.dismissClipButton.hidden, true);

  studio.close();
});

test('Studio activity bar unifies server batch failure recovery for paused OOM, missing-model, and failed batches', async () => {
  setupStudioDom();
  const studio = new Studio();
  studio.root.hidden = false;
  studio.refreshHistory = () => {};
  studio.showStory = () => {};
  studio.syncSaveStatus = () => {};
  studio.refreshProjectTrigger = () => {};
  studio.renderNavigation = () => {};
  studio.refreshPlayer = () => {};
  studio.giveBack = () => {};

  const flush = () => new Promise((r) => setTimeout(r, 0));
  const { batchProgressText } = await import('../../web/h3c_batch_client.mjs');

  let currentWatch = idleWatch();
  let currentBatch = null;
  const focusedNodes = [];
  const recheckCalls = [];
  const inspected = [];
  const selectedIndices = [];
  const toasts = [];

  studio.inspect = (target) => { inspected.push(target); };
  studio.showStatusToast = (msg) => { toasts.push(msg); };

  const host = {
    feedNote: null,
    feedMessage: null,
    watch: () => currentWatch,
    batchState: () => currentBatch,
    batchActive: () => false,
    progress: () => batchProgressText(currentBatch, currentWatch, { titleOf: (id) => host.titleOf(id) }),
    runningBox: () => null,
    titleOf: (id) => (id === '42' ? 'KSamplerAdvanced' : id === '1' ? 'Load Diffusion Model' : ''),
    nodeTypeOf: () => '',
    history: { endGroup() {} },
    modelPreflightState: () => null,
    failedSingleClipBox: () => null,
    focusWorkflowNode: (id) => { focusedNodes.push(id); return true; },
    recheckModelPreflight: async (opts) => { recheckCalls.push(opts); return { ok: true }; },
    editor: {
      host: { projectAttached: false },
      selected: 0,
      state: { boxes: [{ id: 'clip-1' }, { id: 'clip-2' }, { id: 'clip-3' }, { id: 'clip-4' }, { id: 'clip-5' }] },
      select: (idx) => { selectedIndices.push(idx); host.editor.selected = idx; },
      box: () => ({ id: 'clip-1' }),
      fullLink: { hidden: true, getAttribute: () => null },
      fullDownloadLink: { download: '' },
      partialVideo: null,
      previewVideo: null,
      status: null,
    },
  };
  studio.host = host;

  // 1) Paused CUDA OOM batch on Clip 3 shows OOM hint + batch controls + 4 recovery buttons.
  currentBatch = {
    id: 'batch-oom-1',
    state: 'paused',
    pause_reason: 'step_failed',
    mode: 'steps',
    total_steps: 5,
    current_index: 2,
    completed_steps: 2,
    current_label: 'Clip 3',
    current_step: { kind: 'box', id: 'clip-3', number: 3, box_id: null, box_number: null, label: 'Clip 3' },
    error: {
      code: 'execution_error',
      node_id: '42',
      node_type: 'KSamplerAdvanced',
      step_index: 2,
      message: 'CUDA out of memory. Tried to allocate 2.00 GiB',
    },
  };
  studio.refresh();
  assert.match(studio.progressEl.textContent, /CUDA out of memory/);
  assert.match(studio.progressEl.textContent, /Lower resolution, clip length, or VRAM usage/i);
  assert.match(studio.progressEl.textContent, /2\/5 done/);
  assert.equal(studio.resumeButton.hidden, false);
  assert.equal(studio.skipStepButton.hidden, false);
  assert.equal(studio.cancelBatchButton.hidden, false);
  assert.equal(studio.editFailedClipButton.hidden, false);
  assert.equal(studio.checkFailedModelsButton.hidden, true);
  assert.equal(studio.jumpFailedNodeButton.hidden, false);
  assert.equal(studio.copyFailureButton.hidden, false);
  assert.equal(studio.failureDiagnosticsButton.hidden, false);
  assert.equal(studio.failureActionsRow.hidden, false);
  assert.equal(studio.retryClipButton.hidden, true);
  assert.equal(studio.dismissClipButton.hidden, true);
  assert.equal(studio.activity.classList.contains('is-error'), true);

  // Clicking Edit clip targets Clip 3 from batch.current_step.
  studio.editFailedClipButton.click();
  assert.deepEqual(selectedIndices, [2]);
  assert.deepEqual(inspected[0], { kind: 'clip', box: 'clip-3', reveal: true });

  // Clicking Jump to failing node focuses batch.error.node_id ('42').
  studio.jumpFailedNodeButton.click();
  assert.deepEqual(focusedNodes, ['42']);

  // Clicking Copy error copies formatted batch error details.
  const origNavigatorDesc = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
  const copied = [];
  Object.defineProperty(globalThis, 'navigator', {
    value: { clipboard: { writeText: async (text) => { copied.push(text); } } },
    configurable: true,
    writable: true,
  });
  try {
    studio.copyFailureButton.click();
    await flush();
    assert.equal(copied.length, 1);
    assert.match(copied[0], /Render failed \(CUDA out of memory\)/);
    assert.match(copied[0], /Clip: 3/);
    assert.match(copied[0], /KSamplerAdvanced \[#42\]/);
    assert.match(copied[0], /Hint: Lower resolution/);
  } finally {
    if (origNavigatorDesc) Object.defineProperty(globalThis, 'navigator', origNavigatorDesc);
    else delete globalThis.navigator;
  }

  // 2) Fallback resolution from batch.steps[error.step_index] when current_step is absent (including layer box_id).
  currentBatch = {
    id: 'batch-fail-steps',
    state: 'failed',
    mode: 'steps',
    total_steps: 5,
    current_index: 3,
    completed_steps: 3,
    current_label: 'Clip 4 · V2',
    current_step: null,
    steps: [
      { kind: 'box', id: 'clip-1', number: 1 },
      { kind: 'box', id: 'clip-2', number: 2 },
      { kind: 'box', id: 'clip-3', number: 3 },
      { kind: 'layer', id: 'v2', box_id: 'clip-4', box_number: 4, label: 'Clip 4 · V2' },
    ],
    error: {
      code: 'execution_error',
      node_id: '42',
      node_type: 'KSamplerAdvanced',
      step_index: 3,
      message: 'CUDA out of memory',
    },
  };
  studio.refresh();
  assert.equal(studio.editFailedClipButton.hidden, false);
  studio.editFailedClipButton.click();
  assert.equal(selectedIndices.at(-1), 3);
  assert.deepEqual(inspected.at(-1), { kind: 'clip', box: 'clip-4', reveal: true });

  // 2b) Fallback resolution from batch.steps[batch.current_index] when current_step and error.step_index are absent,
  // and empty box_id: "" falls back to step.id.
  currentBatch = {
    id: 'batch-fail-cur-idx',
    state: 'failed',
    mode: 'steps',
    total_steps: 5,
    current_index: 1,
    completed_steps: 1,
    current_label: 'Clip 2',
    current_step: null,
    steps: [
      { kind: 'box', id: 'clip-1', number: 1 },
      { kind: 'box', id: 'clip-2', box_id: '', number: 2 },
    ],
    error: {
      code: 'execution_error',
      node_id: '42',
      node_type: 'KSamplerAdvanced',
      message: 'CUDA out of memory',
    },
  };
  studio.refresh();
  assert.equal(studio.failureActionsRow.getAttribute('role'), 'group');
  assert.equal(studio.failureActionsRow.getAttribute('aria-label'), 'Failure recovery actions');
  assert.equal(studio.editFailedClipButton.hidden, false);
  studio.editFailedClipButton.click();
  assert.equal(selectedIndices.at(-1), 1);
  assert.deepEqual(inspected.at(-1), { kind: 'clip', box: 'clip-2', reveal: true });

  // 3) Paused missing-model batch shows paused-batch missing-model guidance and exposes Check models.
  currentBatch = {
    id: 'batch-missing-1',
    state: 'paused',
    pause_reason: 'step_failed',
    mode: 'steps',
    total_steps: 4,
    current_index: 0,
    completed_steps: 0,
    current_label: 'Clip 1',
    current_step: { kind: 'box', id: 'clip-1', number: 1, label: 'Clip 1' },
    error: {
      code: 'execution_error',
      node_id: '1',
      node_type: 'UNETLoader',
      step_index: 0,
      message: "Value not in list: unet_name: 'missing.safetensors'",
    },
  };
  studio.refresh();
  assert.match(studio.progressEl.textContent, /Missing model file/);
  assert.match(studio.progressEl.textContent, /cancel the batch and re-queue/i);
  assert.equal(studio.editFailedClipButton.hidden, true);
  assert.equal(studio.checkFailedModelsButton.hidden, false);
  assert.equal(studio.jumpFailedNodeButton.hidden, false);
  assert.equal(studio.copyFailureButton.hidden, false);
  assert.equal(studio.failureDiagnosticsButton.hidden, false);
  studio.checkFailedModelsButton.click();
  await flush();
  assert.deepEqual(recheckCalls, [{ retry: false }]);
  assert.ok(toasts.some((t) => /cancel the batch and re-queue to apply loader edits/i.test(t)));

  studio.close();
});

test('TimelineHost.failedSingleClipBox resolves steps (box/bridge/layer) and queue (box/bridge/layer/patch/flatten)', async () => {
  const { TimelineHost } = await import('../../web/h3c_timeline.js');
  const fakeHost = Object.create(TimelineHost.prototype);
  fakeHost.editor = {
    state: {
      boxes: [
        { id: 'box-1', layers: [{ id: 'layer-a' }], patches: [{ id: 'patch-a' }] },
        { id: 'box-2', layers: [{ id: 'layer-b' }], patches: [{ id: 'patch-b' }] },
      ],
    },
  };

  fakeHost._lastDirectRender = null;
  assert.equal(fakeHost.failedSingleClipBox(), null);

  // steps: box, bridge, layer
  fakeHost._lastDirectRender = { kind: 'steps', steps: [{ kind: 'box', id: ' box-2 ' }] };
  assert.equal(fakeHost.failedSingleClipBox(), 'box-2');
  fakeHost._lastDirectRender = { kind: 'steps', steps: [{ kind: 'bridge', id: 'bridge-1' }] };
  assert.equal(fakeHost.failedSingleClipBox(), 'bridge-1');
  fakeHost._lastDirectRender = { kind: 'steps', steps: [{ kind: 'layer', box_id: 'box-1' }] };
  assert.equal(fakeHost.failedSingleClipBox(), 'box-1');

  // queue: box (integer, box id, numeric string)
  fakeHost._lastDirectRender = { kind: 'queue', args: [1, 2, null, null, null, null, {}] };
  assert.equal(fakeHost.failedSingleClipBox(), 'box-2');
  fakeHost._lastDirectRender = { kind: 'queue', args: [1, 'box-1', null, null, null, null, {}] };
  assert.equal(fakeHost.failedSingleClipBox(), 'box-1');
  fakeHost._lastDirectRender = { kind: 'queue', args: [1, '2', null, null, null, null, {}] };
  assert.equal(fakeHost.failedSingleClipBox(), 'box-2');

  // queue: bridge
  fakeHost._lastDirectRender = { kind: 'queue', args: [1, null, 'bridge-2', null, null, null, {}] };
  assert.equal(fakeHost.failedSingleClipBox(), 'bridge-2');

  // queue: layer
  fakeHost._lastDirectRender = { kind: 'queue', args: [1, null, null, null, 'layer-b', null, {}] };
  assert.equal(fakeHost.failedSingleClipBox(), 'box-2');

  // queue: patch (object with boxId, object with id, string patchId)
  fakeHost._lastDirectRender = { kind: 'queue', args: [1, null, null, null, null, { boxId: 'box-1' }, {}] };
  assert.equal(fakeHost.failedSingleClipBox(), 'box-1');
  fakeHost._lastDirectRender = { kind: 'queue', args: [1, null, null, null, null, { id: 'patch-b' }, {}] };
  assert.equal(fakeHost.failedSingleClipBox(), 'box-2');
  fakeHost._lastDirectRender = { kind: 'queue', args: [1, null, null, null, null, 'patch-a', {}] };
  assert.equal(fakeHost.failedSingleClipBox(), 'box-1');

  // queue: flatten (options.flatten)
  fakeHost._lastDirectRender = { kind: 'queue', args: [1, null, null, null, null, null, { flatten: ' box-2 ' }] };
  assert.equal(fakeHost.failedSingleClipBox(), 'box-2');
});

test('TimelineHost + Studio integration: _copyRenderFailure copies failed clip after execution_error, recheck supplies fallback retry action, and project switch clears stale state', async () => {
  setupStudioDom();
  const { workflow, output: starterOutput } = loadStarterWorkflowPrompt({ mismatchLoaders: false });
  const liveOutput = structuredClone(starterOutput);
  // Two clips in the timeline so clip 1 is nextBox() while clip 2 fails.
  const twoClipTimeline = JSON.parse(liveOutput['5'].inputs.timeline);
  const clip1 = twoClipTimeline.boxes[0];
  const clip2 = { ...structuredClone(clip1), id: 'clip-two-id', prompt: 'Second clip prompt' };
  twoClipTimeline.boxes = [clip1, clip2];
  liveOutput['5'].inputs.timeline = JSON.stringify(twoClipTimeline);

  let promptCounter = 0;
  const promptCalls = [];
  const graphNodes = new Map(workflow.nodes.map((n) => [n.id, { id: n.id, type: n.type, title: n.title }]));
  const rootGraph = {
    id: 'g-copy-test',
    getNodeById(id) { return graphNodes.get(Number(id)) ?? graphNodes.get(id) ?? null; },
  };
  const sharedApp = globalThis.__H3C_TEST_APP__;
  const sharedApi = globalThis.__H3C_TEST_API__;
  const origApp = {
    rootGraph: sharedApp.rootGraph,
    graph: sharedApp.graph,
    graphToPrompt: sharedApp.graphToPrompt,
  };
  const origFetchApi = sharedApi.fetchApi;

  sharedApp.rootGraph = rootGraph;
  sharedApp.graph = rootGraph;
  sharedApp.graphToPrompt = async () => ({
    output: structuredClone(liveOutput),
    workflow: structuredClone(workflow),
  });
  sharedApi.fetchApi = async (url, init = {}) => {
    if (url === '/object_info') return { ok: true, status: 200, json: async () => STARTER_OBJECT_INFO_INSTALLED };
    if (url === '/prompt') {
      promptCounter += 1;
      promptCalls.push(JSON.parse(init.body));
      return { ok: true, status: 200, text: async () => JSON.stringify({ prompt_id: `cp-${promptCounter}` }), json: async () => ({ prompt_id: `cp-${promptCounter}` }) };
    }
    if (url.startsWith('/h3c/timeline/batches')) {
      return { ok: true, status: 200, text: async () => JSON.stringify({ ok: true, batches: [], active_batch_id: null }), json: async () => ({ ok: true, batches: [], active_batch_id: null }) };
    }
    return { ok: true, status: 200, text: async () => JSON.stringify({ ok: true }), json: async () => ({ ok: true }) };
  };
  const emit = (type, detail) => sharedApi.emit(type, detail);

  const { TimelineHost } = await import('../../web/h3c_timeline.js');
  const tlWidget = { name: 'timeline', value: liveOutput['5'].inputs.timeline, computeSize: () => [200, 20] };
  const node = {
    id: 5,
    graph: rootGraph,
    properties: {},
    widgets: [tlWidget, { name: 'name', value: 'two_clip_seq' }, { name: 'context_frames', value: 39 }],
    inputs: [],
    outputs: [],
    size: [440, 320],
    addDOMWidget: () => ({ serialize: false, options: {} }),
    addWidget: () => ({ serialize: false, options: {} }),
    setDirtyCanvas() {},
  };

  const host = new TimelineHost(node);
  host.saved = { ready: Promise.resolve(), flush: async () => {}, changed() {}, destroy() {} };
  const studio = new Studio();
  try {
    // Queue clip 2 specifically, then fail it via execution_error.
    await host.queue(1, 2);
    emit('execution_start', { prompt_id: 'cp-1' });
    emit('execution_error', {
      prompt_id: 'cp-1',
      node_id: '10',
      node_type: 'KSampler',
      exception_message: 'CUDA out of memory',
    });
    // After execution_error, activeRendering is cleared so runningBox() falls back to nextBox() (1),
    // whereas failedSingleClipBox() resolves clip 2's ID.
    assert.equal(host.runningBox(), 1);
    assert.equal(host.failedSingleClipBox(), 'clip-two-id');

    studio.root.hidden = false;
    studio.refreshHistory = () => {};
    studio.showStory = () => {};
    studio.syncSaveStatus = () => {};
    studio.refreshProjectTrigger = () => {};
    studio.renderNavigation = () => {};
    studio.refreshPlayer = () => {};
    studio.giveBack = () => {};
    studio.refreshNativeStory = () => {};
    studio.refreshCheckpoints = () => {};
    studio.host = host;

    const copied = [];
    const origNavigatorDesc = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
    try {
      Object.defineProperty(globalThis, 'navigator', {
        value: { clipboard: { writeText: async (text) => { copied.push(text); } } },
        configurable: true,
        writable: true,
      });
      await studio._copyRenderFailure();
      assert.equal(copied.length, 1);
      assert.match(copied[0], /Clip: 2/);
    } finally {
      if (origNavigatorDesc) Object.defineProperty(globalThis, 'navigator', origNavigatorDesc);
      else delete globalThis.navigator;
    }

    // Simulate missing model after single-clip failure when _pendingPreflightAction is null:
    // recheckModelPreflight({ retry: false }) must supply a fallback retry action from _lastDirectRender.
    host._pendingPreflightAction = null;
    liveOutput['1'].inputs.unet_name = 'missing_model.safetensors';
    const missingReport = await host.recheckModelPreflight({ retry: false });
    assert.equal(missingReport.ok, false);
    assert.equal(host.hasPendingPreflightAction(), true);
    studio.syncModelPreflight(missingReport);
    assert.equal(studio.preflightBanner.hidden, false);
    assert.equal(studio.preflightRetryBtn.hidden, false);

    // Fix model and click Re-check & Render -> re-queues clip 2.
    liveOutput['1'].inputs.unet_name = 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors';
    const okReport = await host.recheckModelPreflight({ retry: true });
    assert.equal(okReport.ok, true);
    assert.equal(promptCalls.length, 2);
    assert.equal(JSON.parse(promptCalls[1].prompt['5'].inputs.timeline).render_box, 2);

    // Without a pending action or failed single clip, preflight banner hides Retry / Proceed buttons.
    host._resetBatchState();
    assert.equal(host._lastDirectRender, null);
    assert.equal(host.modelPreflight, null);
    assert.equal(host._pendingPreflightAction, null);
    liveOutput['1'].inputs.unet_name = 'missing_model.safetensors';
    const noActionReport = await host.recheckModelPreflight({ retry: false });
    assert.equal(noActionReport.ok, false);
    assert.equal(host.hasPendingPreflightAction(), false);
    studio.syncModelPreflight(noActionReport);
    assert.equal(studio.preflightBanner.hidden, false);
    assert.equal(studio.preflightRetryBtn.hidden, true);
    assert.equal(studio.preflightProceedBtn.hidden, true);

    // Project-switch teardown clears host preflight state and Studio.onProjectSwitched() hides the preflight banner.
    host._resetBatchState();
    studio.onProjectSwitched();
    assert.equal(studio.preflightBanner.hidden, true);
  } finally {
    studio.close();
    sharedApp.rootGraph = origApp.rootGraph;
    sharedApp.graph = origApp.graph;
    sharedApp.graphToPrompt = origApp.graphToPrompt;
    sharedApi.fetchApi = origFetchApi;
    host.removed = true;
    clearTimeout(host.timer);
    clearTimeout(host.stillTimer);
    clearTimeout(host.referenceTimer);
  }
});

test('Studio failure actions guard stale project/close toasts, confirm ok model checks, notify missing node, lock copy & share _preflightLock', async () => {
  setupStudioDom();
  const studio = new Studio();
  studio.root.hidden = false;
  studio.refreshHistory = () => {};
  studio.showStory = () => {};
  studio.syncSaveStatus = () => {};
  studio.refreshProjectTrigger = () => {};
  studio.renderNavigation = () => {};
  studio.refreshPlayer = () => {};
  studio.giveBack = () => {};
  studio.refreshNativeStory = () => {};
  studio.refreshCheckpoints = () => {};

  const flush = () => new Promise((r) => setTimeout(r, 0));
  const toasts = [];
  studio.showStatusToast = (msg) => { toasts.push(msg); };

  let currentProjectId = 'proj-a';
  let focusResult = false;
  const recheckResolvers = [];
  const recheckCalls = [];
  const host = {
    projectId: () => currentProjectId,
    feedNote: null,
    feedMessage: null,
    watch: () => watchEvent(idleWatch(), 'execution_error', {
      prompt_id: 'p-1',
      node_id: '99',
      node_type: 'UNETLoader',
      exception_message: "Value not in list: unet_name: 'missing.safetensors'",
    }),
    batchState: () => null,
    batchActive: () => false,
    runningBox: () => 1,
    failedSingleClipBox: () => 'box-1',
    titleOf: () => 'Loader',
    nodeTypeOf: () => 'UNETLoader',
    history: { endGroup() {} },
    modelPreflightState: () => createUnavailablePreflight('503'),
    hasPendingPreflightAction: () => true,
    canRetrySingleClipFailure: () => true,
    focusWorkflowNode: () => focusResult,
    recheckModelPreflight: (opts) => new Promise((resolve, reject) => {
      recheckCalls.push(opts);
      recheckResolvers.push({ resolve, reject });
    }),
    proceedWithoutModelPreflight: () => new Promise(() => {}),
    editor: {
      host: { projectAttached: false },
      state: { boxes: [{ id: 'box-1' }] },
      box: () => ({ id: 'box-1' }),
      fullLink: { hidden: true, getAttribute: () => null },
      fullDownloadLink: { download: '' },
      partialVideo: null,
      previewVideo: null,
      status: null,
    },
  };
  studio.host = host;
  studio.refresh();

  // 1) _jumpToFailedNode shows notice when focusWorkflowNode returns false.
  assert.equal(studio._jumpToFailedNode(), false);
  assert.ok(toasts.some((t) => /could not find the failing node/i.test(t)));

  // 2) checkFailedModelsButton shares _preflightLock with preflight banner buttons and shows ok toast.
  toasts.length = 0;
  studio.checkFailedModelsButton.click();
  studio.checkFailedModelsButton.click();
  studio.preflightRetryBtn.click();
  studio.preflightRefreshBtn.click();
  studio.preflightProceedBtn.click();
  assert.equal(recheckCalls.length, 1);
  assert.equal(studio.checkFailedModelsButton.disabled, true);
  assert.equal(studio.preflightRetryBtn.disabled, true);
  assert.equal(studio.preflightRefreshBtn.disabled, true);
  assert.equal(studio.preflightProceedBtn.disabled, true);
  recheckResolvers.shift().resolve({ ok: true });
  await flush();
  assert.equal(studio.checkFailedModelsButton.disabled, false);
  assert.equal(studio.preflightRetryBtn.disabled, false);
  assert.ok(toasts.some((t) => /All workflow models look installed\. You can retry the render\./.test(t)));

  // 3) Stale in-flight _checkFailedModels does NOT toast after project switch.
  toasts.length = 0;
  studio.hideErrorNotice();
  studio.checkFailedModelsButton.click();
  currentProjectId = 'proj-b';
  studio.onProjectSwitched();
  recheckResolvers.shift().resolve({ ok: true });
  await flush();
  assert.equal(toasts.length, 0, 'stale model check must not toast on switched project');
  assert.equal(studio.errorToast.hidden, true);

  // 4) _copyRenderFailure locks with runAsyncAction and bails cleanly if Studio closes while awaiting clipboard.
  const origNavigatorDesc = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
  let resolveClipboard;
  let clipboardCalls = 0;
  try {
    Object.defineProperty(globalThis, 'navigator', {
      value: {
        clipboard: {
          writeText: () => new Promise((resolve) => {
            clipboardCalls += 1;
            resolveClipboard = resolve;
          }),
        },
      },
      configurable: true,
      writable: true,
    });
    studio.copyFailureButton.click();
    studio.copyFailureButton.click();
    assert.equal(clipboardCalls, 1, 'runAsyncAction must prevent overlapping clipboard copies');
    assert.equal(studio.copyFailureButton.disabled, true);
    assert.equal(studio.copyFailureButton.getAttribute('aria-busy'), 'true');
    assert.equal(studio.copyFailureButton.textContent, 'Copying…');

    studio.close();
    resolveClipboard();
    await flush();
    assert.equal(toasts.length, 0, 'stale copy must not toast after Studio closes');
    assert.equal(studio.errorToast.hidden, true);
  } finally {
    if (origNavigatorDesc) Object.defineProperty(globalThis, 'navigator', origNavigatorDesc);
    else delete globalThis.navigator;
  }
});

test('TimelineHost.recheckModelPreflight fallback queue() action honors proceedWithoutModelPreflight under 503 without leaking option keys', async () => {
  setupStudioDom();
  const { workflow, output: starterOutput } = loadStarterWorkflowPrompt({ mismatchLoaders: false });
  const liveOutput = structuredClone(starterOutput);
  let promptCounter = 0;
  let objectInfoStatus = 200;
  const promptCalls = [];
  const graphNodes = new Map(workflow.nodes.map((n) => [n.id, { id: n.id, type: n.type, title: n.title }]));
  const rootGraph = {
    id: 'g-proceed-503-test',
    getNodeById(id) { return graphNodes.get(Number(id)) ?? graphNodes.get(id) ?? null; },
  };
  const sharedApp = globalThis.__H3C_TEST_APP__;
  const sharedApi = globalThis.__H3C_TEST_API__;
  const origApp = {
    rootGraph: sharedApp.rootGraph,
    graph: sharedApp.graph,
    graphToPrompt: sharedApp.graphToPrompt,
  };
  const origFetchApi = sharedApi.fetchApi;

  sharedApp.rootGraph = rootGraph;
  sharedApp.graph = rootGraph;
  sharedApp.graphToPrompt = async () => ({
    output: structuredClone(liveOutput),
    workflow: structuredClone(workflow),
  });
  sharedApi.fetchApi = async (url, init = {}) => {
    if (url === '/object_info') {
      if (objectInfoStatus !== 200) {
        return {
          ok: false,
          status: objectInfoStatus,
          text: async () => 'Service Unavailable',
          json: async () => ({ error: 'Service Unavailable' }),
        };
      }
      return { ok: true, status: 200, json: async () => STARTER_OBJECT_INFO_INSTALLED };
    }
    if (url === '/prompt') {
      promptCounter += 1;
      promptCalls.push(JSON.parse(init.body));
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ prompt_id: `p503-${promptCounter}` }),
        json: async () => ({ prompt_id: `p503-${promptCounter}` }),
      };
    }
    if (url.startsWith('/h3c/timeline/batches')) {
      return { ok: true, status: 200, text: async () => JSON.stringify({ ok: true, batches: [], active_batch_id: null }), json: async () => ({ ok: true, batches: [], active_batch_id: null }) };
    }
    return { ok: true, status: 200, text: async () => JSON.stringify({ ok: true }), json: async () => ({ ok: true }) };
  };

  const { TimelineHost } = await import('../../web/h3c_timeline.js');
  const tlWidget = { name: 'timeline', value: liveOutput['5'].inputs.timeline, computeSize: () => [200, 20] };
  const node = {
    id: 5,
    graph: rootGraph,
    properties: {},
    widgets: [tlWidget, { name: 'name', value: 'proceed_503_seq' }, { name: 'context_frames', value: 39 }],
    inputs: [],
    outputs: [],
    size: [440, 320],
    addDOMWidget: () => ({ serialize: false, options: {} }),
    addWidget: () => ({ serialize: false, options: {} }),
    setDirtyCanvas() {},
  };

  const host = new TimelineHost(node);
  host.saved = { ready: Promise.resolve(), flush: async () => {}, changed() {}, destroy() {} };
  try {
    // 1) Queue clip 1 via queue(), then fail it with execution_error so _pendingPreflightAction is null.
    await host.queue(1, 1);
    assert.equal(promptCalls.length, 1);
    sharedApi.emit('execution_start', { prompt_id: 'p503-1' });
    sharedApi.emit('execution_error', {
      prompt_id: 'p503-1',
      node_id: '1',
      node_type: 'UNETLoader',
      exception_message: "Value not in list: unet_name: 'missing.safetensors'",
    });
    assert.equal(host.canRetrySingleClipFailure(), true);
    assert.equal(host.hasPendingPreflightAction(), false);

    // 2) Now /object_info returns 503; clicking Check models (recheckModelPreflight) produces an
    //    unavailable preflight report with the fallback queue() pendingAction.
    objectInfoStatus = 503;
    const report = await host.recheckModelPreflight({ retry: false });
    assert.equal(report.unavailable, true);
    assert.equal(host.hasPendingPreflightAction(), true);

    // 3) Clicking Proceed anyway must queue /prompt (not re-block on 503) and must not leak
    //    skipPreflight / skipIfUnavailable into _lastDirectRender.args[6].
    await host.proceedWithoutModelPreflight();
    assert.equal(promptCalls.length, 2, 'proceedWithoutModelPreflight must queue failed clip while /object_info returns 503');
    assert.equal(host.modelPreflight, null);
    assert.equal(host.hasPendingPreflightAction(), false);
    const savedOpts = host._lastDirectRender?.args?.[6] ?? {};
    assert.equal('skipPreflight' in savedOpts, false, 'unprefixed skipPreflight must not leak into _lastDirectRender.args[6]');
    assert.equal('skipIfUnavailable' in savedOpts, false, 'unprefixed skipIfUnavailable must not leak into _lastDirectRender.args[6]');
    assert.equal('_skipPreflight' in savedOpts, false, '_skipPreflight must be stripped from _lastDirectRender.args[6]');
    assert.equal('_skipIfUnavailable' in savedOpts, false, '_skipIfUnavailable must be stripped from _lastDirectRender.args[6]');
  } finally {
    sharedApp.rootGraph = origApp.rootGraph;
    sharedApp.graph = origApp.graph;
    sharedApp.graphToPrompt = origApp.graphToPrompt;
    sharedApi.fetchApi = origFetchApi;
    host.removed = true;
    clearTimeout(host.timer);
    clearTimeout(host.stillTimer);
    clearTimeout(host.referenceTimer);
  }
});

test('TimelineHost.recheckModelPreflight bails without resurrecting stale banner or pendingAction after _resetBatchState', async () => {
  setupStudioDom();
  const { workflow, output: starterOutput } = loadStarterWorkflowPrompt({ mismatchLoaders: true });
  const liveOutput = structuredClone(starterOutput);
  const graphNodes = new Map(workflow.nodes.map((n) => [n.id, { id: n.id, type: n.type, title: n.title }]));
  const rootGraph = {
    id: 'g-stale-recheck-test',
    getNodeById(id) { return graphNodes.get(Number(id)) ?? graphNodes.get(id) ?? null; },
  };
  const sharedApp = globalThis.__H3C_TEST_APP__;
  const sharedApi = globalThis.__H3C_TEST_API__;
  const origApp = {
    rootGraph: sharedApp.rootGraph,
    graph: sharedApp.graph,
    graphToPrompt: sharedApp.graphToPrompt,
  };
  const origFetchApi = sharedApi.fetchApi;

  const objectInfoDeferreds = [];
  sharedApp.rootGraph = rootGraph;
  sharedApp.graph = rootGraph;
  sharedApp.graphToPrompt = async () => ({
    output: structuredClone(liveOutput),
    workflow: structuredClone(workflow),
  });
  sharedApi.fetchApi = (url) => {
    if (url === '/object_info') {
      return new Promise((resolve, reject) => {
        objectInfoDeferreds.push({ resolve, reject });
      });
    }
    if (url.startsWith('/h3c/timeline/batches')) {
      return Promise.resolve({ ok: true, status: 200, text: async () => JSON.stringify({ ok: true, batches: [], active_batch_id: null }), json: async () => ({ ok: true, batches: [], active_batch_id: null }) });
    }
    return Promise.resolve({ ok: true, status: 200, text: async () => JSON.stringify({ ok: true }), json: async () => ({ ok: true }) });
  };

  const { TimelineHost } = await import('../../web/h3c_timeline.js');
  const tlWidget = { name: 'timeline', value: liveOutput['5'].inputs.timeline, computeSize: () => [200, 20] };
  const node = {
    id: 5,
    graph: rootGraph,
    properties: {},
    widgets: [tlWidget, { name: 'name', value: 'stale_recheck_seq' }, { name: 'context_frames', value: 39 }],
    inputs: [],
    outputs: [],
    size: [440, 320],
    addDOMWidget: () => ({ serialize: false, options: {} }),
    addWidget: () => ({ serialize: false, options: {} }),
    setDirtyCanvas() {},
  };

  const host = new TimelineHost(node);
  host.saved = { ready: Promise.resolve(), flush: async () => {}, changed() {}, destroy() {} };
  try {
    // 1) In-flight recheck resolves with missing models after _resetBatchState() (project switch):
    //    must bail (return null) and NOT set modelPreflight or _pendingPreflightAction.
    let projectACalls = 0;
    host._pendingPreflightAction = async () => { projectACalls += 1; };
    const staleMissingPromise = host.recheckModelPreflight({ retry: false });
    assert.equal(objectInfoDeferreds.length, 1);
    host._resetBatchState();
    objectInfoDeferreds.shift().resolve({ ok: true, status: 200, json: async () => STARTER_OBJECT_INFO_INSTALLED });
    const staleMissingResult = await staleMissingPromise;
    assert.equal(staleMissingResult, null);
    assert.equal(host.modelPreflight, null);
    assert.equal(host.hasPendingPreflightAction(), false);

    // 2) In-flight recheck with retry:true resolves ok after _resetBatchState():
    //    must bail and NOT invoke Project A's pendingAction.
    liveOutput['1'].inputs.unet_name = 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors';
    liveOutput['2'].inputs.clip_name = 'minimax-h3/qwen3vl_32b_minimax_h3_int8_convrot.safetensors';
    liveOutput['3'].inputs.vae_name = 'minimax-h3/minimax_h3_video_vae_int8_convrot.safetensors';
    liveOutput['4'].inputs.vae_name = 'minimax-h3/minimax_h3_audio_vae_fp32.safetensors';
    host._pendingPreflightAction = async () => { projectACalls += 1; };
    const staleRetryPromise = host.recheckModelPreflight({ retry: true });
    assert.equal(objectInfoDeferreds.length, 1);
    host._resetBatchState();
    objectInfoDeferreds.shift().resolve({ ok: true, status: 200, json: async () => STARTER_OBJECT_INFO_INSTALLED });
    const staleRetryResult = await staleRetryPromise;
    assert.equal(staleRetryResult, null);
    assert.equal(projectACalls, 0, 'stale recheckModelPreflight must not execute Project A pendingAction after project switch');
    assert.equal(host.modelPreflight, null);
    assert.equal(host.hasPendingPreflightAction(), false);

    // 3) In-flight recheck rejects (/object_info error) after _resetBatchState():
    //    must bail and NOT resurrect an unavailable preflight banner onto Project B.
    host._pendingPreflightAction = async () => { projectACalls += 1; };
    const staleErrorPromise = host.recheckModelPreflight({ retry: false });
    assert.equal(objectInfoDeferreds.length, 1);
    host._resetBatchState();
    objectInfoDeferreds.shift().reject(new Error('503 Service Unavailable'));
    const staleErrorResult = await staleErrorPromise;
    assert.equal(staleErrorResult, null);
    assert.equal(host.modelPreflight, null);
    assert.equal(host.hasPendingPreflightAction(), false);
  } finally {
    sharedApp.rootGraph = origApp.rootGraph;
    sharedApp.graph = origApp.graph;
    sharedApp.graphToPrompt = origApp.graphToPrompt;
    sharedApi.fetchApi = origFetchApi;
    host.removed = true;
    clearTimeout(host.timer);
    clearTimeout(host.stillTimer);
    clearTimeout(host.referenceTimer);
  }
});

test('runModelPreflight attaches deduplicated installedModels with suggestions ordered first while preserving suggestions and totalInstalled', () => {
  const objectInfo = {
    VAELoader: {
      output_node: false,
      input: {
        required: {
          vae_name: [[
            'z_extra_a.safetensors',
            'minimax-h3/minimax_h3_video_vae_fp16.safetensors',
            'z_extra_b.safetensors',
            'minimax-h3/minimax_h3_video_vae_int8_convrot.safetensors',
            'z_extra_a.safetensors',
            'ae.safetensors',
            'z_extra_c.safetensors',
          ]],
        },
      },
    },
  };
  const meta = extractObjectInfoMetadata(objectInfo);
  const report = runModelPreflight({
    promptOutput: {
      '3': {
        class_type: 'VAELoader',
        inputs: { vae_name: 'minimax-h3\\minimax_h3_video_vae_int8_convrot.safetensors' },
        _meta: { title: '3. Load H3 Video VAE' },
      },
    },
    objectInfoMeta: meta,
    maxSuggestions: 2,
  });

  assert.equal(report.ok, false);
  assert.equal(report.missing.length, 1);
  const entry = report.missing[0];
  assert.equal(entry.suggestions.length, 2);
  assert.equal(entry.suggestions[0], 'minimax-h3/minimax_h3_video_vae_int8_convrot.safetensors');
  assert.equal(entry.totalInstalled, 7);
  assert.deepEqual(entry.installedModels.slice(0, 2), entry.suggestions);
  assert.deepEqual(entry.installedModels, [
    entry.suggestions[0],
    entry.suggestions[1],
    'z_extra_a.safetensors',
    'z_extra_b.safetensors',
    'ae.safetensors',
    'z_extra_c.safetensors',
  ]);
});

test('Studio inline model relink controls render dropdowns, Apply, Relink All Suggested, empty-folder fallback, and lock contention', async () => {
  setupStudioDom();
  const studio = new Studio();
  studio.root.hidden = false;
  studio.refreshHistory = () => {};
  studio.showStory = () => {};
  studio.syncSaveStatus = () => {};
  studio.refreshProjectTrigger = () => {};
  studio.renderNavigation = () => {};
  studio.refreshPlayer = () => {};
  studio.giveBack = () => {};

  const flush = () => new Promise((r) => setTimeout(r, 0));
  const relinkCalls = [];
  const pending = [];
  let deferRelink = false;
  let relinkError = null;
  let currentPreflight = null;

  studio.host = {
    feedNote: null,
    feedMessage: null,
    watch: () => idleWatch(),
    batchState: () => null,
    batchActive: () => false,
    runningBox: () => null,
    titleOf: () => '',
    nodeTypeOf: () => '',
    history: { endGroup() {} },
    modelPreflightState: () => currentPreflight,
    recheckModelPreflight: async () => {},
    proceedWithoutModelPreflight: async () => {},
    dismissModelPreflight: () => {},
    focusWorkflowNode: () => {},
    relinkWorkflowModels: (updates) => {
      relinkCalls.push(updates);
      if (relinkError) return Promise.reject(relinkError);
      if (deferRelink) return new Promise((resolve) => pending.push(resolve));
      return Promise.resolve({ updatedCount: updates.length });
    },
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

  // 1) Mixed missing entries: one with installed models + one with zero installed models.
  currentPreflight = {
    ok: false,
    unavailable: false,
    warning: '',
    checkedCount: 2,
    missing: [
      {
        nodeId: '1',
        classType: 'UNETLoader',
        nodeTitle: '1. Load H3 Diffusion Model',
        inputName: 'unet_name',
        missingFile: 'minimax-h3\\missing.safetensors',
        suggestions: ['minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors'],
        installedModels: [
          'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors',
          'other_model.safetensors',
        ],
        totalInstalled: 2,
      },
      {
        nodeId: '2',
        classType: 'CLIPLoader',
        nodeTitle: '2. Load H3 Text Encoder (CLIP)',
        inputName: 'clip_name',
        missingFile: 'missing_clip.safetensors',
        suggestions: [],
        installedModels: [],
        totalInstalled: 0,
      },
    ],
  };
  studio.refresh();

  assert.equal(studio.preflightRelinkAllBtn.hidden, false);
  const selects = findAll(studio.preflightList, (n) => n.classList?.contains?.('h3cx-preflight-select'));
  const applyBtns = findAll(studio.preflightList, (n) => n.classList?.contains?.('h3cx-preflight-apply'));
  const jumpBtns = findAll(studio.preflightList, (n) => n.classList?.contains?.('h3cx-preflight-jump'));
  const emptyNotices = findAll(studio.preflightList, (n) => n.classList?.contains?.('h3cx-preflight-choices'));
  assert.equal(selects.length, 1, 'only loader with installed models renders a select');
  assert.equal(applyBtns.length, 1, 'only loader with installed models renders Apply');
  assert.equal(jumpBtns.length, 2, 'Jump to node remains visible on every row');
  assert.equal(emptyNotices.length, 1);
  assert.match(emptyNotices[0].textContent, /No compatible models installed/);
  assert.equal(selects[0].value, 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors');
  assert.deepEqual(selects[0].options.map((o) => o.value), [
    'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors',
    'other_model.safetensors',
  ]);

  // 2) Selecting an alternate model and clicking Apply sends that exact update.
  selects[0].value = 'other_model.safetensors';
  applyBtns[0].click();
  await flush();
  assert.deepEqual(relinkCalls[0], [{
    nodeId: '1',
    inputName: 'unet_name',
    value: 'other_model.safetensors',
  }]);

  // 3) Clicking Relink All Suggested sends only entries with suggestions (skipping empty-folder rows).
  studio.preflightRelinkAllBtn.click();
  await flush();
  assert.deepEqual(relinkCalls[1], [{
    nodeId: '1',
    inputName: 'unet_name',
    value: 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors',
  }]);

  // 4) Lock contention: while Apply is pending, Relink All Suggested, Re-check & Render, Refresh, and row controls are disabled.
  deferRelink = true;
  applyBtns[0].click();
  studio.preflightRelinkAllBtn.click();
  studio.preflightRetryBtn.click();
  assert.equal(relinkCalls.length, 3, 'overlapping clicks must be blocked by _preflightLock');
  assert.equal(applyBtns[0].disabled, true);
  assert.equal(selects[0].disabled, true);
  assert.equal(studio.preflightRelinkAllBtn.disabled, true);
  assert.equal(studio.preflightRetryBtn.disabled, true);
  assert.equal(studio.preflightRefreshBtn.disabled, true);
  pending.shift()();
  await flush();
  assert.equal(applyBtns[0].disabled, false);
  assert.equal(selects[0].disabled, false);
  assert.equal(studio.preflightRelinkAllBtn.disabled, false);
  assert.equal(studio.preflightRetryBtn.disabled, false);
  deferRelink = false;

  // 5) Recovery error surfaces dismissible error toast when relinkWorkflowModels rejects.
  relinkError = new Error('Could not find widget "unet_name" on 1. Load H3 Diffusion Model.');
  applyBtns[0].click();
  await flush();
  assert.equal(studio.errorToast.hidden, false);
  assert.match(studio.errorToastText.textContent, /Could not relink model: Could not find widget "unet_name"/);
  relinkError = null;

  // 6) When NO missing entries have suggestions, Relink All Suggested is hidden.
  currentPreflight = {
    ok: false,
    unavailable: false,
    warning: '',
    checkedCount: 1,
    missing: [currentPreflight.missing[1]],
  };
  studio.refresh();
  assert.equal(studio.preflightRelinkAllBtn.hidden, true);
  assert.equal(findAll(studio.preflightList, (n) => n.classList?.contains?.('h3cx-preflight-select')).length, 0);

  studio.close();
});

test('TimelineHost.relinkWorkflowModels mutates widgets in place without closing Studio, supports subgraphs, and surfaces missing-widget errors', async () => {
  setupStudioDom();
  const { workflow, output: starterOutput } = loadStarterWorkflowPrompt({ mismatchLoaders: true });
  const liveOutput = structuredClone(starterOutput);
  let objectInfoFetches = 0;
  const dirtyCalls = [];
  const callbackCalls = [];

  const makeGraphNode = (wfNode, inputKey) => {
    const widget = inputKey ? {
      name: inputKey,
      value: liveOutput[String(wfNode.id)].inputs[inputKey],
      callback(val, canvas, node) {
        callbackCalls.push({ nodeId: node.id, inputKey, val });
        liveOutput[String(wfNode.id)].inputs[inputKey] = val;
      },
    } : null;
    return {
      id: wfNode.id,
      type: wfNode.type,
      title: wfNode.title,
      widgets: widget ? [widget] : [],
      setDirtyCanvas(fg, bg) { dirtyCalls.push({ target: `node:${wfNode.id}`, fg, bg }); },
    };
  };

  const loaderInputByNode = { 1: 'unet_name', 2: 'clip_name', 3: 'vae_name', 4: 'vae_name' };
  const graphNodes = new Map(workflow.nodes.map((n) => [n.id, makeGraphNode(n, loaderInputByNode[n.id])]));

  // Add a nested subgraph node ("20:30") to test colon-delimited subgraph traversal.
  const subWidget = {
    name: 'vae_name',
    value: 'missing_sub_vae.safetensors',
    callback(val) { callbackCalls.push({ nodeId: '20:30', inputKey: 'vae_name', val }); },
  };
  const subChildNode = {
    id: 30,
    type: 'VAELoader',
    title: 'Subgraph VAE',
    widgets: [subWidget],
    setDirtyCanvas(fg, bg) { dirtyCalls.push({ target: 'node:30', fg, bg }); },
  };
  const subGraph = {
    getNodeById(id) { return Number(id) === 30 ? subChildNode : null; },
    setDirtyCanvas(fg, bg) { dirtyCalls.push({ target: 'subgraph:20', fg, bg }); },
  };
  graphNodes.set(20, {
    id: 20,
    type: 'SubgraphNode',
    title: 'Nested Group',
    subgraph: subGraph,
    widgets: [],
    setDirtyCanvas(fg, bg) { dirtyCalls.push({ target: 'node:20', fg, bg }); },
  });

  const rootGraph = {
    id: 'g-relink',
    getNodeById(id) { return graphNodes.get(Number(id)) ?? graphNodes.get(id) ?? null; },
    setDirtyCanvas(fg, bg) { dirtyCalls.push({ target: 'rootGraph', fg, bg }); },
  };

  const comfyApp = {
    rootGraph,
    graph: rootGraph,
    canvas: {
      graph: rootGraph,
      setDirty(fg, bg) { dirtyCalls.push({ target: 'canvas', fg, bg }); },
    },
    ui: { settings: { getSettingValue: () => 0 } },
    registerExtension() {},
    async graphToPrompt() {
      return { output: structuredClone(liveOutput), workflow: structuredClone(workflow) };
    },
  };
  const comfyApi = {
    addEventListener() {},
    removeEventListener() {},
    async fetchApi(url) {
      if (url === '/object_info') {
        objectInfoFetches += 1;
        return { ok: true, status: 200, json: async () => STARTER_OBJECT_INFO_INSTALLED };
      }
      if (url.startsWith('/h3c/timeline/batches')) {
        return { ok: true, status: 200, text: async () => JSON.stringify({ ok: true, batches: [], active_batch_id: null }), json: async () => ({ ok: true, batches: [], active_batch_id: null }) };
      }
      return { ok: true, status: 200, text: async () => JSON.stringify({ ok: true }), json: async () => ({ ok: true }) };
    },
  };

  const prevApp = globalThis.__H3C_TEST_APP__;
  const prevApi = globalThis.__H3C_TEST_API__;
  const savedAppProps = prevApp ? { ...prevApp } : null;
  const savedApiProps = prevApi ? { ...prevApi } : null;
  if (prevApp) Object.assign(prevApp, comfyApp);
  else globalThis.__H3C_TEST_APP__ = comfyApp;
  if (prevApi) Object.assign(prevApi, comfyApi);
  else globalThis.__H3C_TEST_API__ = comfyApi;

  const { TimelineHost } = await import('../../web/h3c_timeline.js');
  const node = {
    id: 5,
    graph: rootGraph,
    properties: {},
    widgets: [
      { name: 'timeline', value: liveOutput['5'].inputs.timeline, computeSize: () => [200, 20] },
      { name: 'name', value: 'relink_seq' },
      { name: 'context_frames', value: 39 },
    ],
    inputs: [],
    outputs: [],
    size: [440, 320],
    addDOMWidget: () => ({ serialize: false, options: {} }),
    addWidget: () => ({ serialize: false, options: {} }),
    setDirtyCanvas() {},
  };

  const host = new TimelineHost(node);
  host.saved = { ready: Promise.resolve(), flush: async () => {}, changed() {}, destroy() {} };

  // Spy on Studio.prototype.close to prove inline relink never closes Studio.
  const origClose = Studio.prototype.close;
  let studioCloseCount = 0;
  Studio.prototype.close = function trackedClose(...args) {
    studioCloseCount += 1;
    return origClose.apply(this, args);
  };

  try {
    // 1) Initial queue blocks with 4 missing loaders and caches /object_info.
    const blocked = await host.queue(1, 1);
    assert.deepEqual(blocked, { preflightBlocked: true });
    assert.equal(host.modelPreflight?.missing?.length, 4);
    const fetchesBeforeRelink = objectInfoFetches;

    // 2) Relink single node (node 1) -> updates widget, fires callback, marks dirty, reuses cached metadata, clears node 1 from banner without closing Studio.
    const singleRes = await host.relinkWorkflowModels([{
      nodeId: '1',
      inputName: 'unet_name',
      value: 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors',
    }]);
    assert.equal(singleRes.updatedCount, 1);
    assert.equal(graphNodes.get(1).widgets[0].value, 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors');
    assert.equal(callbackCalls.length, 1);
    assert.ok(dirtyCalls.some((d) => d.target === 'node:1'));
    assert.ok(dirtyCalls.some((d) => d.target === 'rootGraph'));
    assert.equal(objectInfoFetches, fetchesBeforeRelink, 'inline relink should reuse cached /object_info metadata');
    assert.equal(studioCloseCount, 0, 'inline relink must NOT close Studio');
    assert.equal(host.modelPreflight?.missing?.length, 3, 'resolved node 1 should immediately clear from preflight report');

    // 3) Relink remaining 3 nodes in one batch -> transitions to resolved ready state preserving pending render.
    const batchRes = await host.relinkWorkflowModels([
      { nodeId: '2', inputName: 'clip_name', value: 'minimax-h3/qwen3vl_32b_minimax_h3_int8_convrot.safetensors' },
      { nodeId: '3', inputName: 'vae_name', value: 'minimax-h3/minimax_h3_video_vae_int8_convrot.safetensors' },
      { nodeId: '4', inputName: 'vae_name', value: 'minimax-h3/minimax_h3_audio_vae_fp32.safetensors' },
    ]);
    assert.equal(batchRes.updatedCount, 3);
    assert.equal(host.modelPreflight?.ok, true, 'resolved preflight report must preserve ok=true');
    assert.equal(host.modelPreflight?.resolved, true, 'resolved preflight report must mark resolved=true when pending action exists');
    assert.equal(host.hasPendingPreflightAction(), true, 'pending render action must be preserved after inline relink');
    assert.equal(studioCloseCount, 0);
    host.dismissModelPreflight();
    assert.equal(host.modelPreflight, null);
    assert.equal(host.hasPendingPreflightAction(), false);

    // 4) Nested subgraph node ("20:30") resolves via subgraph.getNodeById and mutates widget.
    const subRes = await host.relinkWorkflowModels([
      { nodeId: '20:30', inputName: 'vae_name', value: 'ae.safetensors' },
    ]);
    assert.equal(subRes.updatedCount, 1);
    assert.equal(subWidget.value, 'ae.safetensors');
    assert.ok(dirtyCalls.some((d) => d.target === 'subgraph:20'));

    // 5) Missing widget or missing node throws a clear recovery error recommending Jump to node.
    await assert.rejects(
      () => host.relinkWorkflowModels([{ nodeId: '1', inputName: 'nonexistent_widget', value: 'foo.safetensors' }]),
      /Could not find widget "nonexistent_widget".*Jump to node/,
    );
    await assert.rejects(
      () => host.relinkWorkflowModels([{ nodeId: '999', inputName: 'unet_name', value: 'foo.safetensors' }]),
      /Could not find node 999.*Jump to node/,
    );
    assert.equal(studioCloseCount, 0);

    // 6) Throwing widget.callback rolls back widget.value, continues batch for remaining items, marks dirty, and re-runs preflight.
    const node1Widget = graphNodes.get(1).widgets[0];
    const node2Widget = graphNodes.get(2).widgets[0];
    node1Widget.value = 'minimax-h3\\missing_unet.safetensors';
    node2Widget.value = 'minimax-h3\\missing_clip.safetensors';
    liveOutput['1'].inputs.unet_name = node1Widget.value;
    liveOutput['2'].inputs.clip_name = node2Widget.value;
    const origNode1Cb = node1Widget.callback;
    node1Widget.callback = () => {
      throw new Error('bad widget state');
    };
    const dirtyBeforeThrow = dirtyCalls.length;
    await assert.rejects(
      () => host.relinkWorkflowModels([
        { nodeId: '1', inputName: 'unet_name', value: 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors' },
        { nodeId: '2', inputName: 'clip_name', value: 'minimax-h3/qwen3vl_32b_minimax_h3_int8_convrot.safetensors' },
      ]),
      /bad widget state/,
    );
    assert.equal(node1Widget.value, 'minimax-h3\\missing_unet.safetensors', 'failed callback must roll back widget.value');
    assert.equal(node2Widget.value, 'minimax-h3/qwen3vl_32b_minimax_h3_int8_convrot.safetensors', 'subsequent batch item must still be applied');
    assert.ok(dirtyCalls.length > dirtyBeforeThrow, 'canvas/graph dirtying must still run for succeeded items');
    assert.equal(host.modelPreflight?.missing?.length, 1, 'preflight must re-run and reflect remaining missing node 1 only');
    assert.equal(host.modelPreflight?.missing?.[0]?.nodeId, '1');
    node1Widget.callback = origNode1Cb;

    // 7) Post-relink re-check failure when widget relink succeeded returns unavailable report without throwing.
    const activeApp = globalThis.__H3C_TEST_APP__;
    const origGraphToPrompt = activeApp.graphToPrompt;
    activeApp.graphToPrompt = async () => {
      throw new Error('graphToPrompt offline');
    };
    const recheckFailRes = await host.relinkWorkflowModels([
      { nodeId: '1', inputName: 'unet_name', value: 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors' },
    ]);
    activeApp.graphToPrompt = origGraphToPrompt;
    assert.equal(recheckFailRes.updatedCount, 1);
    assert.equal(recheckFailRes.report?.unavailable, true);
    assert.equal(host.modelPreflight?.unavailable, true);
    assert.match(host.modelPreflight?.warning || '', /graphToPrompt offline/);

    // 8) Verify Studio.prototype.close spy actually intercepts web/h3c_timeline.js via focusWorkflowNode.
    assert.equal(studioCloseCount, 0, 'relinkWorkflowModels must never have called Studio.prototype.close');
    const focused = host.focusWorkflowNode('1');
    assert.equal(focused, true);
    assert.equal(studioCloseCount, 1, 'focusWorkflowNode must trigger the same Studio.prototype.close spy');
  } finally {
    Studio.prototype.close = origClose;
    if (prevApp && savedAppProps) Object.assign(prevApp, savedAppProps);
    if (prevApi && savedApiProps) Object.assign(prevApi, savedApiProps);
    host.removed = true;
    clearTimeout(host.timer);
    clearTimeout(host.stillTimer);
    clearTimeout(host.referenceTimer);
  }
});

test('suggestInstalledModels excludes zero-score unrelated models and cross-domain video/audio mismatches while installedModels preserves manual choices', () => {
  const unrelatedRes = suggestInstalledModels('minimax-h3/fastvideo_h3.safetensors', ['flux_dev_fp8.safetensors', 'sdxl_base.safetensors'], {
    nodeTitle: '1. Load H3 Diffusion',
    inputName: 'unet_name',
  });
  assert.deepEqual(unrelatedRes.suggestions, [], 'zero-score unrelated models must not be auto-suggested');
  assert.equal(unrelatedRes.totalInstalled, 2);

  const crossDomainVideo = suggestInstalledModels('minimax-h3/minimax_h3_video_vae_int8.safetensors', ['minimax-h3/minimax_h3_audio_vae_fp32.safetensors'], {
    nodeTitle: '3. Load H3 Video VAE',
    inputName: 'vae_name',
  });
  assert.deepEqual(crossDomainVideo.suggestions, [], 'audio VAE must not be auto-suggested for video VAE slot');

  const crossDomainAudio = suggestInstalledModels('minimax-h3/minimax_h3_audio_vae_fp16.safetensors', ['minimax-h3/minimax_h3_video_vae_int8.safetensors'], {
    nodeTitle: '4. Load H3 Audio VAE',
    inputName: 'vae_name',
  });
  assert.deepEqual(crossDomainAudio.suggestions, [], 'video VAE must not be auto-suggested for audio VAE slot');

  const meta = extractObjectInfoMetadata({
    UNETLoader: {
      output_node: false,
      input: { required: { unet_name: [['flux_dev_fp8.safetensors', 'sdxl_base.safetensors']] } },
    },
    VAELoader: {
      output_node: false,
      input: { required: { vae_name: [['minimax-h3/minimax_h3_audio_vae_fp32.safetensors']] } },
    },
  });
  const report = runModelPreflight({
    promptOutput: {
      '1': { class_type: 'UNETLoader', inputs: { unet_name: 'minimax-h3/fastvideo_h3.safetensors' }, _meta: { title: '1. Load H3 Diffusion' } },
      '3': { class_type: 'VAELoader', inputs: { vae_name: 'minimax-h3/minimax_h3_video_vae_int8.safetensors' }, _meta: { title: '3. Load H3 Video VAE' } },
    },
    objectInfoMeta: meta,
  });
  assert.equal(report.ok, false);
  assert.deepEqual(report.missing[0].suggestions, []);
  assert.deepEqual(report.missing[0].installedModels, ['flux_dev_fp8.safetensors', 'sdxl_base.safetensors']);
  assert.deepEqual(report.missing[1].suggestions, []);
  assert.deepEqual(report.missing[1].installedModels, ['minimax-h3/minimax_h3_audio_vae_fp32.safetensors']);
});

test('Studio preflight banner sets unique Apply aria-labels, preserves keyboard focus across rebuild/hide, and announces full resolution', async () => {
  setupStudioDom();
  const studio = new Studio();
  studio.root.hidden = false;
  const announcements = [];
  studio.announcer = {
    announce(msg, opts) { announcements.push({ msg, opts }); },
    clear() {},
    destroy() {},
  };

  const twoMissing = {
    ok: false,
    unavailable: false,
    warning: '',
    missing: [
      {
        nodeId: '1',
        classType: 'UNETLoader',
        nodeTitle: '1. Load H3 Diffusion Model',
        inputName: 'unet_name',
        missingFile: 'missing_a.safetensors',
        suggestions: ['good_unet.safetensors'],
        installedModels: ['good_unet.safetensors', 'other_unet.safetensors'],
        totalInstalled: 2,
      },
      {
        nodeId: '3',
        classType: 'VAELoader',
        nodeTitle: '3. Load H3 Video VAE',
        inputName: 'vae_name',
        missingFile: 'missing_b.safetensors',
        suggestions: [],
        installedModels: ['manual_vae.safetensors'],
        totalInstalled: 1,
      },
    ],
  };

  studio.syncModelPreflight(twoMissing);
  const applyBtns = findAll(studio.preflightList, (n) => n.className?.includes('h3cx-preflight-apply'));
  assert.equal(applyBtns.length, 2);
  assert.equal(applyBtns[0].getAttribute('aria-label'), 'Apply selected model for 1. Load H3 Diffusion Model (unet_name)');
  assert.equal(applyBtns[1].getAttribute('aria-label'), 'Apply selected model for 3. Load H3 Video VAE (vae_name)');
  assert.ok(applyBtns[0].getAttribute('aria-label').startsWith('Apply'));
  assert.ok(applyBtns[1].getAttribute('aria-label').startsWith('Apply'));

  // Focus first row's Apply button, then rebuild with only the second row remaining -> focus moves to remaining row's <select>.
  applyBtns[0].focus();
  assert.equal(document.activeElement, applyBtns[0]);
  studio.syncModelPreflight({
    ok: false,
    unavailable: false,
    warning: '',
    missing: [twoMissing.missing[1]],
  });
  const remainingSelects = findAll(studio.preflightList, (n) => n.className?.includes('h3cx-preflight-select'));
  assert.equal(remainingSelects.length, 1);
  assert.equal(document.activeElement, remainingSelects[0], 'focus must move to next remaining row select after rebuild');
  assert.equal(studio.preflightRelinkAllBtn.hidden, true, 'Relink All Suggested must hide when remaining row has no positive-score suggestion');

  // Clear banner when all models are relinked -> polite announcement and focus moves out of hidden banner.
  announcements.length = 0;
  studio.syncModelPreflight(null, { reason: 'resolved' });
  assert.equal(studio.preflightBanner.hidden, true);
  assert.ok(
    announcements.some((a) => a.msg === 'All missing workflow models relinked.' && a.opts?.politeness === 'polite'),
    'clearing preflight banner with reason=resolved must announce resolution politely',
  );
  assert.notEqual(document.activeElement, remainingSelects[0], 'focus must not remain on detached select');
  assert.equal(studio.preflightBanner.contains(document.activeElement), false, 'focus must move out of hidden preflight banner');

  // Dismiss announces dismissal (never relinking), and implicit null (host switch) stays silent.
  studio.syncModelPreflight(twoMissing);
  announcements.length = 0;
  studio.syncModelPreflight(null, { reason: 'dismissed' });
  assert.equal(studio.preflightBanner.hidden, true);
  assert.ok(
    announcements.some((a) => a.msg === 'Model preflight notice dismissed.' && a.opts?.politeness === 'polite'),
    'dismissing preflight banner must announce dismissal politely',
  );
  assert.equal(
    announcements.some((a) => a.msg === 'All missing workflow models relinked.'),
    false,
    'dismissing preflight banner must NOT announce that models were relinked',
  );

  studio.syncModelPreflight(twoMissing);
  announcements.length = 0;
  studio.syncModelPreflight(null);
  assert.equal(studio.preflightBanner.hidden, true);
  assert.equal(announcements.length, 0, 'implicit null sync (e.g. host switch) must not emit any announcement');

  studio.syncModelPreflight(twoMissing);
  announcements.length = 0;
  studio.syncModelPreflight({ ok: true });
  assert.equal(studio.preflightBanner.hidden, true);
  assert.ok(
    announcements.some((a) => a.msg === 'All missing workflow models relinked.' && a.opts?.politeness === 'polite'),
    'syncModelPreflight({ ok: true }) must announce resolution politely',
  );
});

test('Studio preflight focus recovers even when disabling a button synchronously blurs document.activeElement to document.body', async () => {
  setupStudioDom();
  const studio = new Studio();
  studio.root.hidden = false;
  const announcements = [];
  studio.announcer = {
    announce(msg, opts) { announcements.push({ msg, opts }); },
    clear() {},
    destroy() {},
  };

  // Mimic real browser behavior: setting el.disabled = true synchronously blurs activeElement to document.body.
  const installBrowserDisableBlur = (el) => {
    let disabled = Boolean(el.disabled);
    Object.defineProperty(el, 'disabled', {
      configurable: true,
      get() { return disabled; },
      set(next) {
        disabled = Boolean(next);
        if (disabled && document.activeElement === el) {
          document.activeElement = document.body;
        }
      },
    });
  };

  const row1 = {
    nodeId: '1',
    classType: 'UNETLoader',
    nodeTitle: '1. Load H3 Diffusion Model',
    inputName: 'unet_name',
    missingFile: 'missing_a.safetensors',
    suggestions: ['good_unet.safetensors'],
    installedModels: ['good_unet.safetensors'],
    totalInstalled: 1,
  };
  const row2 = {
    nodeId: '3',
    classType: 'VAELoader',
    nodeTitle: '3. Load H3 Video VAE',
    inputName: 'vae_name',
    missingFile: 'missing_b.safetensors',
    suggestions: ['good_vae.safetensors'],
    installedModels: ['good_vae.safetensors'],
    totalInstalled: 1,
  };

  let currentReport = { ok: false, unavailable: false, warning: '', missing: [row1, row2] };
  studio.host = {
    history: { endGroup() {} },
    modelPreflightState: () => currentReport,
    dismissModelPreflight: () => {
      currentReport = null;
      studio.syncModelPreflight(undefined, { reason: 'dismissed' });
    },
    relinkWorkflowModels: async (updates) => {
      await Promise.resolve();
      const relinkedIds = new Set(updates.map((u) => u.nodeId));
      const remaining = (currentReport?.missing || []).filter((entry) => !relinkedIds.has(entry.nodeId));
      if (remaining.length > 0) {
        currentReport = { ok: false, unavailable: false, warning: '', missing: remaining };
        studio.syncModelPreflight(currentReport);
      } else {
        currentReport = null;
        studio.syncModelPreflight(undefined, { reason: 'resolved' });
      }
    },
  };

  const flush = () => new Promise((r) => setTimeout(r, 0));

  // 1) Row Apply button blurs to document.body on disabled=true -> focus still recovers to remaining row's <select>.
  studio.syncModelPreflight(currentReport);
  const applyBtns = findAll(studio.preflightList, (n) => n.className?.includes('h3cx-preflight-apply'));
  assert.equal(applyBtns.length, 2);
  installBrowserDisableBlur(applyBtns[0]);
  applyBtns[0].focus();
  assert.equal(document.activeElement, applyBtns[0]);

  applyBtns[0].click();
  assert.equal(document.activeElement, document.body, 'disabling the clicked button should blur activeElement to document.body');
  await flush();

  const remainingSelects = findAll(studio.preflightList, (n) => n.className?.includes('h3cx-preflight-select'));
  assert.equal(remainingSelects.length, 1);
  assert.equal(document.activeElement, remainingSelects[0], 'focus must recover to next remaining row select after browser disable-blur');

  // 2) Relink All Suggested blurs to document.body on disabled=true -> banner hides, announces relinking, and focus recovers to visible Studio control.
  installBrowserDisableBlur(studio.preflightRelinkAllBtn);
  studio.preflightRelinkAllBtn.focus();
  assert.equal(document.activeElement, studio.preflightRelinkAllBtn);
  announcements.length = 0;

  studio.preflightRelinkAllBtn.click();
  assert.equal(document.activeElement, document.body);
  await flush();

  assert.equal(studio.preflightBanner.hidden, true);
  assert.notEqual(document.activeElement, document.body, 'focus must recover to a Studio control rather than staying on document.body');
  assert.equal(studio.preflightBanner.contains(document.activeElement), false);
  assert.ok(
    announcements.some((a) => a.msg === 'All missing workflow models relinked.' && a.opts?.politeness === 'polite'),
    'Relink All Suggested clearing the banner must announce resolution politely',
  );

  // 3) Clicking Dismiss button calls host.dismissModelPreflight -> announces dismissal and never announces relinking.
  currentReport = { ok: false, unavailable: false, warning: '', missing: [row1] };
  studio.syncModelPreflight(currentReport);
  announcements.length = 0;
  studio.preflightDismissBtn.focus();
  studio.preflightDismissBtn.click();
  assert.equal(studio.preflightBanner.hidden, true);
  assert.ok(
    announcements.some((a) => a.msg === 'Model preflight notice dismissed.' && a.opts?.politeness === 'polite'),
    'clicking Dismiss must announce dismissal politely',
  );
  assert.equal(
    announcements.some((a) => a.msg === 'All missing workflow models relinked.'),
    false,
    'clicking Dismiss must not announce relinking',
  );

  studio.close();
});

test('Studio syncModelPreflight renders compact resolved ready banner with Render now and shows status toast when no pending render exists', async () => {
  setupStudioDom();
  const studio = new Studio();
  studio.root.hidden = false;
  studio.refreshHistory = () => {};
  studio.showStory = () => {};
  studio.syncSaveStatus = () => {};
  studio.refreshProjectTrigger = () => {};
  studio.renderNavigation = () => {};
  studio.refreshPlayer = () => {};
  studio.giveBack = () => {};

  const announcements = [];
  studio.announcer = {
    announce(msg, opts) { announcements.push({ msg, opts }); },
    clear() {},
    destroy() {},
  };
  const statusToasts = [];
  const origShowStatusToast = studio.showStatusToast.bind(studio);
  studio.showStatusToast = (msg, opts) => {
    statusToasts.push({ msg, opts });
    return origShowStatusToast(msg, opts);
  };

  let currentReport = {
    ok: false,
    unavailable: false,
    warning: '',
    missing: [{
      nodeId: '1',
      classType: 'UNETLoader',
      nodeTitle: '1. Load H3 Diffusion Model',
      inputName: 'unet_name',
      missingFile: 'missing.safetensors',
      suggestions: ['good.safetensors'],
      installedModels: ['good.safetensors'],
      totalInstalled: 1,
    }],
  };
  let hasPending = true;
  let runPendingCalls = 0;
  let dismissCalls = 0;

  studio.host = {
    feedNote: null,
    feedMessage: null,
    watch: () => idleWatch(),
    batchState: () => null,
    batchActive: () => false,
    runningBox: () => null,
    titleOf: () => '',
    nodeTypeOf: () => '',
    history: { endGroup() {} },
    modelPreflightState: () => currentReport,
    hasPendingPreflightAction: () => hasPending,
    runPendingPreflightAction: async () => {
      runPendingCalls += 1;
      currentReport = null;
      hasPending = false;
      studio.syncModelPreflight(null);
    },
    dismissModelPreflight: () => {
      dismissCalls += 1;
      currentReport = null;
      hasPending = false;
      studio.syncModelPreflight(null, { reason: 'dismissed' });
    },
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

  const flush = () => new Promise((r) => setTimeout(r, 0));

  // 1) Resolve with pending render action -> shows compact is-resolved ready banner with Render now & Dismiss.
  studio.syncModelPreflight(currentReport);
  assert.equal(studio.preflightBanner.hidden, false);
  assert.equal(studio.preflightRenderNowBtn.hidden, true);
  studio.preflightRelinkAllBtn.focus();

  announcements.length = 0;
  statusToasts.length = 0;
  currentReport = { ok: true, resolved: true, unavailable: false, warning: '', missing: [], checkedCount: 1 };
  studio.syncModelPreflight(currentReport, { reason: 'resolved' });

  assert.equal(studio.preflightBanner.hidden, false, 'resolved banner must stay visible when pending render exists');
  assert.equal(studio.preflightBanner.classList.contains('is-resolved'), true);
  assert.equal(studio.preflightBanner.classList.contains('is-warn'), false);
  assert.equal(studio.preflightBanner.getAttribute('role'), 'status');
  assert.equal(studio.preflightRenderNowBtn.hidden, false, 'Render now button must be visible');
  assert.equal(studio.preflightDismissBtn.hidden, false, 'Dismiss button must be visible');
  assert.equal(studio.preflightRelinkAllBtn.hidden, true);
  assert.equal(studio.preflightRetryBtn.hidden, true);
  assert.equal(studio.preflightRefreshBtn.hidden, true);
  assert.equal(studio.preflightProceedBtn.hidden, true);
  assert.equal(studio.preflightList.hidden, true);
  assert.equal(document.activeElement, studio.preflightRenderNowBtn, 'keyboard focus must move to Render now');
  assert.equal(announcements.length, 1);
  assert.match(announcements[0].msg, /Ready to render/);

  // Subsequent studio.refresh() must preserve the resolved ready banner without re-announcing.
  studio.refresh();
  assert.equal(studio.preflightBanner.hidden, false);
  assert.equal(studio.preflightRenderNowBtn.hidden, false);
  assert.equal(announcements.length, 1, 'refresh must not re-announce resolved banner');

  // Clicking Render now invokes runPendingPreflightAction and hides the banner.
  studio.preflightRenderNowBtn.click();
  await flush();
  assert.equal(runPendingCalls, 1);
  assert.equal(studio.preflightBanner.hidden, true);
  assert.equal(studio.preflightRenderNowBtn.hidden, true);
  assert.equal(studio.preflightBanner.classList.contains('is-resolved'), false);

  // 2) Dismiss from resolved ready state clears banner cleanly.
  hasPending = true;
  currentReport = { ok: true, resolved: true, unavailable: false, warning: '', missing: [], checkedCount: 1 };
  studio.syncModelPreflight(currentReport, { reason: 'resolved' });
  assert.equal(studio.preflightBanner.hidden, false);
  studio.preflightDismissBtn.click();
  assert.equal(dismissCalls, 1);
  assert.equal(studio.preflightBanner.hidden, true);

  // 3) Resolve with NO pending render action -> hides banner, calls showStatusToast AND announcer.announce (once).
  hasPending = false;
  currentReport = {
    ok: false,
    unavailable: false,
    warning: '',
    missing: [{
      nodeId: '1',
      classType: 'UNETLoader',
      nodeTitle: '1. Load H3 Diffusion Model',
      inputName: 'unet_name',
      missingFile: 'missing.safetensors',
      suggestions: ['good.safetensors'],
      installedModels: ['good.safetensors'],
      totalInstalled: 1,
    }],
  };
  studio.syncModelPreflight(currentReport);
  announcements.length = 0;
  statusToasts.length = 0;
  currentReport = null;
  studio.syncModelPreflight(null, { reason: 'resolved' });

  assert.equal(studio.preflightBanner.hidden, true);
  assert.equal(statusToasts.length, 1, 'showStatusToast must be called when resolving with no pending render');
  assert.equal(statusToasts[0].msg, 'All missing workflow models relinked.');
  assert.equal(studio.statusToast.hidden, false);
  assert.equal(announcements.length, 1, 'screen reader announcement must fire once without duplication');
  assert.equal(announcements[0].msg, 'All missing workflow models relinked.');

  studio.close();
});

test('TimelineHost.relinkWorkflowModels clears missing-model failure alert, preserves non-model failures, runs pending render, focuses nested subgraphs, and guards stale tokens', async () => {
  setupStudioDom();
  const { workflow, output: starterOutput } = loadStarterWorkflowPrompt({ mismatchLoaders: true });
  const liveOutput = structuredClone(starterOutput);
  const promptCalls = [];
  const listeners = new Map();
  let promptCounter = 0;

  const makeGraphNode = (wfNode, inputKey) => {
    const widget = inputKey ? {
      name: inputKey,
      value: liveOutput[String(wfNode.id)].inputs[inputKey],
      callback(val) {
        liveOutput[String(wfNode.id)].inputs[inputKey] = val;
      },
    } : null;
    return {
      id: wfNode.id,
      type: wfNode.type,
      title: wfNode.title,
      widgets: widget ? [widget] : [],
      setDirtyCanvas() {},
    };
  };

  const loaderInputByNode = { 1: 'unet_name', 2: 'clip_name', 3: 'vae_name', 4: 'vae_name' };
  const graphNodes = new Map(workflow.nodes.map((n) => [n.id, makeGraphNode(n, loaderInputByNode[n.id])]));

  // Nested subgraph node 20:30 for focusWorkflowNode tests.
  const subChildNode = { id: 30, type: 'VAELoader', title: 'Subgraph VAE', widgets: [] };
  const subGraph = {
    id: 'sub-20',
    getNodeById(id) { return Number(id) === 30 ? subChildNode : null; },
  };
  const outerSubgraphNode = {
    id: 20,
    type: 'SubgraphNode',
    title: 'Nested Group',
    subgraph: subGraph,
    widgets: [],
  };
  graphNodes.set(20, outerSubgraphNode);

  const rootGraph = {
    id: 'g-preflight-preserve',
    getNodeById(id) { return graphNodes.get(Number(id)) ?? graphNodes.get(id) ?? null; },
    setDirtyCanvas() {},
  };

  const canvasState = {
    graph: rootGraph,
    selected: null,
    centered: null,
    setGraphCalls: [],
    failSetGraph: false,
  };
  const extToasts = [];

  let deferGraphToPrompt = null;
  let deferObjectInfo = null;

  const comfyApp = {
    rootGraph,
    graph: rootGraph,
    canvas: {
      get graph() { return canvasState.graph; },
      set graph(g) { canvasState.graph = g; },
      setGraph(g) {
        canvasState.setGraphCalls.push(g);
        if (canvasState.failSetGraph && g !== rootGraph) {
          throw new Error('Subgraph navigation unsupported');
        }
        canvasState.graph = g;
      },
      deselectAllNodes() { canvasState.selected = null; },
      selectNode(n) { canvasState.selected = n; },
      centerOnNode(n) { canvasState.centered = n; },
      setDirty() {},
    },
    extensionManager: {
      toast: {
        add(payload) { extToasts.push(payload); },
      },
    },
    ui: { settings: { getSettingValue: () => 0 } },
    registerExtension() {},
    async graphToPrompt() {
      if (deferGraphToPrompt) {
        await deferGraphToPrompt;
      }
      return { output: structuredClone(liveOutput), workflow: structuredClone(workflow) };
    },
  };
  const comfyApi = {
    emit(type, detail) {
      for (const fn of listeners.get(type) ?? []) fn({ detail });
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) { listeners.get(type)?.delete(fn); },
    async fetchApi(url, init = {}) {
      if (url === '/object_info') {
        if (deferObjectInfo) await deferObjectInfo;
        return { ok: true, status: 200, json: async () => STARTER_OBJECT_INFO_INSTALLED };
      }
      if (url === '/prompt') {
        promptCounter += 1;
        promptCalls.push(JSON.parse(init.body));
        return { ok: true, status: 200, text: async () => JSON.stringify({ prompt_id: `p-rel-${promptCounter}` }), json: async () => ({ prompt_id: `p-rel-${promptCounter}` }) };
      }
      if (url.startsWith('/h3c/timeline/batches')) {
        return { ok: true, status: 200, text: async () => JSON.stringify({ ok: true, batches: [], active_batch_id: null }), json: async () => ({ ok: true, batches: [], active_batch_id: null }) };
      }
      return { ok: true, status: 200, text: async () => JSON.stringify({ ok: true }), json: async () => ({ ok: true }) };
    },
  };

  const prevApp = globalThis.__H3C_TEST_APP__;
  const prevApi = globalThis.__H3C_TEST_API__;
  const savedAppProps = prevApp ? { ...prevApp } : null;
  const savedApiProps = prevApi ? { ...prevApi } : null;
  const emitApi = (type, detail) => {
    if (prevApi && typeof savedApiProps?.emit === 'function') {
      savedApiProps.emit(type, detail);
    } else {
      for (const fn of listeners.get(type) ?? []) fn({ detail });
    }
  };
  if (prevApp) Object.assign(prevApp, comfyApp);
  else globalThis.__H3C_TEST_APP__ = comfyApp;
  if (prevApi) {
    Object.assign(prevApi, {
      fetchApi: comfyApi.fetchApi,
      emit: emitApi,
    });
  } else {
    globalThis.__H3C_TEST_API__ = comfyApi;
  }

  const { TimelineHost } = await import('../../web/h3c_timeline.js');
  const node = {
    id: 5,
    graph: rootGraph,
    properties: {},
    widgets: [
      { name: 'timeline', value: liveOutput['5'].inputs.timeline, computeSize: () => [200, 20] },
      { name: 'name', value: 'preserve_seq' },
      { name: 'context_frames', value: 39 },
    ],
    inputs: [],
    outputs: [],
    size: [440, 320],
    addDOMWidget: () => ({ serialize: false, options: {} }),
    addWidget: () => ({ serialize: false, options: {} }),
    setDirtyCanvas() {},
  };

  const host = new TimelineHost(node);
  host.saved = { ready: Promise.resolve(), flush: async () => {}, changed() {}, destroy() {} };

  const relinkAllFour = () => host.relinkWorkflowModels([
    { nodeId: '1', inputName: 'unet_name', value: 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors' },
    { nodeId: '2', inputName: 'clip_name', value: 'minimax-h3/qwen3vl_32b_minimax_h3_int8_convrot.safetensors' },
    { nodeId: '3', inputName: 'vae_name', value: 'minimax-h3/minimax_h3_video_vae_int8_convrot.safetensors' },
    { nodeId: '4', inputName: 'vae_name', value: 'minimax-h3/minimax_h3_audio_vae_fp32.safetensors' },
  ]);

  try {
    // 1) Blocked render -> inline relink preserves pending render -> runPendingPreflightAction queues /prompt with skipPreflight.
    const blocked = await host.queue(1, 1);
    assert.deepEqual(blocked, { preflightBlocked: true });
    assert.equal(promptCalls.length, 0);
    await relinkAllFour();
    assert.equal(promptCalls.length, 0, 'relink must NOT auto-queue GPU render');
    assert.equal(host.modelPreflight?.resolved, true);
    assert.equal(host.hasPendingPreflightAction(), true);
    await host.runPendingPreflightAction();
    assert.equal(promptCalls.length, 1, 'Render now must queue the preserved render');
    assert.equal(host.modelPreflight, null);
    assert.equal(host.hasPendingPreflightAction(), false);

    // 2) Failed single-clip Missing model file -> relink clears lastEndedPromptId (watch().failure) and synthesizes retry action.
    emitApi('execution_start', { prompt_id: 'p-rel-1' });
    emitApi('execution_error', {
      prompt_id: 'p-rel-1',
      node_id: '1',
      node_type: 'UNETLoader',
      exception_message: "Value not in list: unet_name: 'minimax-h3\\missing.safetensors' not in [...]",
    });
    assert.equal(host.lastEndedPromptId, 'p-rel-1');
    assert.ok(host.watch().failure, 'missing model failure must be active before relink');
    liveOutput['1'].inputs.unet_name = 'minimax-h3\\missing.safetensors';
    await host.relinkWorkflowModels([
      { nodeId: '1', inputName: 'unet_name', value: 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors' },
    ]);
    assert.equal(host.lastEndedPromptId, null, 'missing_model failure lastEndedPromptId must clear after relink resolves');
    assert.equal(host.watch().failure, null, 'watch().failure must clear after missing_model relink resolves');
    assert.equal(host.modelPreflight?.resolved, true);
    assert.equal(host.hasPendingPreflightAction(), true, 'retry action must be synthesized from _lastDirectRender');
    await host.runPendingPreflightAction();
    assert.equal(promptCalls.length, 2, 'Render now must retry the failed single clip');

    // 3) Non-model failure (CUDA OOM) must NOT be cleared when relinking models.
    emitApi('execution_start', { prompt_id: 'p-rel-2' });
    emitApi('execution_error', {
      prompt_id: 'p-rel-2',
      node_id: '10',
      node_type: 'KSampler',
      exception_message: 'CUDA out of memory. Tried to allocate 4.00 GiB',
    });
    assert.equal(host.lastEndedPromptId, 'p-rel-2');
    liveOutput['1'].inputs.unet_name = 'minimax-h3\\missing.safetensors';
    await host.relinkWorkflowModels([
      { nodeId: '1', inputName: 'unet_name', value: 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors' },
    ]);
    assert.equal(host.lastEndedPromptId, 'p-rel-2', 'non-model CUDA OOM failure must NOT be cleared by relink');
    assert.ok(host.watch().failure, 'CUDA OOM watch().failure must remain intact');
    host.dismissSingleClipFailure();
    host.dismissModelPreflight();

    // 4) focusWorkflowNode on colon-delimited subgraph path ("20:30") switches canvas to subGraph and selects inner node 30.
    canvasState.graph = rootGraph;
    canvasState.setGraphCalls = [];
    canvasState.selected = null;
    canvasState.centered = null;
    assert.equal(host.focusWorkflowNode('20:30'), true);
    assert.equal(canvasState.graph, subGraph, 'canvas must switch to nested subgraph');
    assert.equal(canvasState.selected, subChildNode, 'inner subgraph loader node must be selected');
    assert.equal(canvasState.centered, subChildNode, 'canvas must center on inner subgraph loader node');

    // 5) focusWorkflowNode falls back safely to outer wrapper node + toast when canvas cannot open nested subgraph.
    canvasState.graph = rootGraph;
    canvasState.failSetGraph = true;
    canvasState.selected = null;
    canvasState.centered = null;
    extToasts.length = 0;
    host.feedMessage = null;
    assert.equal(host.focusWorkflowNode('20:30'), true);
    assert.equal(canvasState.graph, rootGraph, 'fallback must keep canvas on rootGraph');
    assert.equal(canvasState.selected, outerSubgraphNode, 'fallback must select outer wrapper node');
    assert.equal(canvasState.centered, outerSubgraphNode, 'fallback must center on outer wrapper node');
    assert.match(host.feedMessage || '', /Nested Group.*20:30/);
    assert.equal(extToasts.length, 1, 'fallback must emit a status toast');
    canvasState.failSetGraph = false;
    host.feedMessage = null;

    // 6) Stale _preflightResetToken guard across await loadObjectInfoMetadata and await app.graphToPrompt.
    host._lastObjectInfoMeta = null;
    let releaseObjectInfo;
    deferObjectInfo = new Promise((r) => { releaseObjectInfo = r; });
    const staleMetaPromise = host.relinkWorkflowModels([
      { nodeId: '1', inputName: 'unet_name', value: 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors' },
    ]);
    // Simulate project switch while awaiting /object_info.
    host._resetBatchState();
    const projectBReport = { ok: false, unavailable: false, warning: '', missing: [{ nodeId: '99', missingFile: 'b.safetensors' }] };
    host.modelPreflight = projectBReport;
    releaseObjectInfo();
    deferObjectInfo = null;
    const staleMetaResult = await staleMetaPromise;
    assert.equal(staleMetaResult, null, 'stale relink across loadObjectInfoMetadata must abort and return null');
    assert.equal(host.modelPreflight, projectBReport, 'new project preflight state must remain untouched');

    // Simulate project switch while awaiting app.graphToPrompt.
    host._lastObjectInfoMeta = extractObjectInfoMetadata(STARTER_OBJECT_INFO_INSTALLED);
    let releaseGraphToPrompt;
    deferGraphToPrompt = new Promise((r) => { releaseGraphToPrompt = r; });
    const stalePromptPromise = host.relinkWorkflowModels([
      { nodeId: '1', inputName: 'unet_name', value: 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors' },
    ]);
    host._resetBatchState();
    const projectCReport = { ok: false, unavailable: false, warning: '', missing: [{ nodeId: '88', missingFile: 'c.safetensors' }] };
    host.modelPreflight = projectCReport;
    releaseGraphToPrompt();
    deferGraphToPrompt = null;
    const stalePromptResult = await stalePromptPromise;
    assert.equal(stalePromptResult, null, 'stale relink across app.graphToPrompt must abort and return null');
    assert.equal(host.modelPreflight, projectCReport, 'new project preflight state must remain untouched');

    // Simulate host.removed = true while awaiting app.graphToPrompt.
    let releaseRemovedPrompt;
    deferGraphToPrompt = new Promise((r) => { releaseRemovedPrompt = r; });
    const removedPromise = host.relinkWorkflowModels([
      { nodeId: '1', inputName: 'unet_name', value: 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors' },
    ]);
    host.removed = true;
    releaseRemovedPrompt();
    deferGraphToPrompt = null;
    const removedResult = await removedPromise;
    assert.equal(removedResult, null, 'relink must abort when host is removed mid-flight');
    assert.equal(host.modelPreflight, projectCReport, 'removed host must not mutate preflight state');
  } finally {
    if (prevApp && savedAppProps) Object.assign(prevApp, savedAppProps);
    if (prevApi && savedApiProps) Object.assign(prevApi, savedApiProps);
    host.removed = true;
    clearTimeout(host.timer);
    clearTimeout(host.stillTimer);
    clearTimeout(host.referenceTimer);
  }
});

test('TimelineHost preflight review regressions: same-project reload invalidation, dismiss mid-flight race, silent setGraph no-op, recheck({ retry: false }) resolution, cycle guard, and removed guard', async () => {
  setupStudioDom();
  const { workflow, output: starterOutput } = loadStarterWorkflowPrompt({ mismatchLoaders: true });
  const liveOutput = structuredClone(starterOutput);
  const promptCalls = [];
  const listeners = new Map();
  let promptCounter = 0;

  const makeGraphNode = (wfNode, inputKey) => {
    const widget = inputKey ? {
      name: inputKey,
      value: liveOutput[String(wfNode.id)].inputs[inputKey],
      callback(val) {
        liveOutput[String(wfNode.id)].inputs[inputKey] = val;
      },
    } : null;
    return {
      id: wfNode.id,
      type: wfNode.type,
      title: wfNode.title,
      widgets: widget ? [widget] : [],
      setDirtyCanvas() {},
    };
  };

  const loaderInputByNode = { 1: 'unet_name', 2: 'clip_name', 3: 'vae_name', 4: 'vae_name' };
  const graphNodes = new Map(workflow.nodes.map((n) => [n.id, makeGraphNode(n, loaderInputByNode[n.id])]));

  // Nested subgraph 20:30 for silent setGraph no-op test.
  const subChildNode = { id: 30, type: 'VAELoader', title: 'Subgraph VAE', widgets: [] };
  const subGraph = {
    id: 'sub-20-noop',
    getNodeById(id) { return Number(id) === 30 ? subChildNode : null; },
  };
  const outerSubgraphNode = {
    id: 20,
    type: 'SubgraphNode',
    title: 'Silent Group',
    subgraph: subGraph,
    widgets: [],
  };
  graphNodes.set(20, outerSubgraphNode);

  // Cyclic subgraph 40:40:40 for _resolveWorkflowNode cycle guard test.
  const cyclicGraph = {
    id: 'sub-cycle',
    getNodeById(id) { return Number(id) === 40 ? cyclicNode : null; },
  };
  const cyclicNode = {
    id: 40,
    type: 'SubgraphNode',
    title: 'Cyclic Group',
    subgraph: cyclicGraph,
    widgets: [],
  };
  graphNodes.set(40, cyclicNode);

  const rootGraph = {
    id: 'g-preflight-regressions',
    getNodeById(id) { return graphNodes.get(Number(id)) ?? graphNodes.get(id) ?? null; },
    setDirtyCanvas() {},
  };

  const canvasState = {
    graph: rootGraph,
    selected: null,
    centered: null,
    silentNoOpSetGraph: false,
    throwOnRootSetGraph: false,
  };
  const extToasts = [];
  let deferGraphToPrompt = null;

  const comfyApp = {
    rootGraph,
    graph: rootGraph,
    canvas: {
      get graph() { return canvasState.graph; },
      set graph(g) { canvasState.graph = g; },
      setGraph(g) {
        if (canvasState.silentNoOpSetGraph && g !== rootGraph) {
          // Silently no-op: returns undefined without changing canvas.graph
          return undefined;
        }
        if (canvasState.throwOnRootSetGraph && g === rootGraph) {
          throw new Error('Root setGraph failed');
        }
        canvasState.graph = g;
      },
      deselectAllNodes() { canvasState.selected = null; },
      selectNode(n) { canvasState.selected = n; },
      centerOnNode(n) { canvasState.centered = n; },
      setDirty() {},
    },
    extensionManager: {
      toast: {
        add(payload) { extToasts.push(payload); },
      },
    },
    ui: { settings: { getSettingValue: () => 0 } },
    registerExtension() {},
    async graphToPrompt() {
      if (deferGraphToPrompt) await deferGraphToPrompt;
      return { output: structuredClone(liveOutput), workflow: structuredClone(workflow) };
    },
  };

  const comfyApi = {
    emit(type, detail) {
      for (const fn of listeners.get(type) ?? []) fn({ detail });
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) { listeners.get(type)?.delete(fn); },
    async fetchApi(url, init = {}) {
      if (url === '/object_info') {
        return { ok: true, status: 200, json: async () => STARTER_OBJECT_INFO_INSTALLED };
      }
      if (url === '/prompt') {
        promptCounter += 1;
        promptCalls.push(JSON.parse(init.body));
        return { ok: true, status: 200, text: async () => JSON.stringify({ prompt_id: `p-reg-${promptCounter}` }), json: async () => ({ prompt_id: `p-reg-${promptCounter}` }) };
      }
      if (url.startsWith('/h3c/timeline/batches')) {
        return { ok: true, status: 200, text: async () => JSON.stringify({ ok: true, batches: [], active_batch_id: null }), json: async () => ({ ok: true, batches: [], active_batch_id: null }) };
      }
      return { ok: true, status: 200, text: async () => JSON.stringify({ ok: true }), json: async () => ({ ok: true }) };
    },
  };

  const prevApp = globalThis.__H3C_TEST_APP__;
  const prevApi = globalThis.__H3C_TEST_API__;
  const savedAppProps = prevApp ? { ...prevApp } : null;
  const savedApiProps = prevApi ? { ...prevApi } : null;
  const emitApi = (type, detail) => {
    if (prevApi && typeof savedApiProps?.emit === 'function') {
      savedApiProps.emit(type, detail);
    } else {
      for (const fn of listeners.get(type) ?? []) fn({ detail });
    }
  };
  if (prevApp) Object.assign(prevApp, comfyApp);
  else globalThis.__H3C_TEST_APP__ = comfyApp;
  if (prevApi) {
    Object.assign(prevApi, { fetchApi: comfyApi.fetchApi, emit: emitApi });
  } else {
    globalThis.__H3C_TEST_API__ = comfyApi;
  }

  const { TimelineHost } = await import('../../web/h3c_timeline.js');
  const node = {
    id: 5,
    graph: rootGraph,
    properties: {},
    widgets: [
      { name: 'timeline', value: liveOutput['5'].inputs.timeline, computeSize: () => [200, 20] },
      { name: 'name', value: 'regression_seq' },
      { name: 'context_frames', value: 39 },
    ],
    inputs: [],
    outputs: [],
    size: [440, 320],
    addDOMWidget: () => ({ serialize: false, options: {} }),
    addWidget: () => ({ serialize: false, options: {} }),
    setDirtyCanvas() {},
  };

  const host = new TimelineHost(node);
  host.saved = { ready: Promise.resolve(), flush: async () => {}, changed() {}, destroy() {} };

  const relinkAllFour = () => host.relinkWorkflowModels([
    { nodeId: '1', inputName: 'unet_name', value: 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors' },
    { nodeId: '2', inputName: 'clip_name', value: 'minimax-h3/qwen3vl_32b_minimax_h3_int8_convrot.safetensors' },
    { nodeId: '3', inputName: 'vae_name', value: 'minimax-h3/minimax_h3_video_vae_int8_convrot.safetensors' },
    { nodeId: '4', inputName: 'vae_name', value: 'minimax-h3/minimax_h3_audio_vae_fp32.safetensors' },
  ]);

  try {
    // 1) Same-project revision reload via applyLoadedProject() clears modelPreflight, _pendingPreflightAction, and bumps _preflightResetToken.
    host.projectStore.bind('proj-same', 1, 'sig-1');
    const blocked = await host.queue(1, 1);
    assert.deepEqual(blocked, { preflightBlocked: true });
    await relinkAllFour();
    assert.equal(host.modelPreflight?.resolved, true);
    assert.equal(host.hasPendingPreflightAction(), true);
    const tokenBeforeReload = host._preflightResetToken;

    const reloadedTimeline = JSON.parse(liveOutput['5'].inputs.timeline);
    host.applyLoadedProject({
      id: 'proj-same',
      revision: 2,
      disk_sig: 'sig-2',
      sequence: 'regression_seq',
      timeline: reloadedTimeline,
    }, { preserveSelection: true });

    assert.equal(host.modelPreflight, null, 'same-project revision reload must clear modelPreflight');
    assert.equal(host.hasPendingPreflightAction(), false, 'same-project revision reload must clear _pendingPreflightAction');
    assert.ok(host._preflightResetToken > tokenBeforeReload, 'same-project revision reload must bump _preflightResetToken');
    await host.runPendingPreflightAction();
    assert.equal(promptCalls.length, 0, 'Render now after same-project reload must NOT queue stale render');

    // 2) Dismissing preflight while relinkWorkflowModels or recheckModelPreflight is in flight must NOT resurrect banner or pendingAction.
    liveOutput['1'].inputs.unet_name = 'minimax-h3\\missing.safetensors';
    await host.queue(1, 1);
    assert.equal(host.hasPendingPreflightAction(), true);

    let releaseRelink;
    deferGraphToPrompt = new Promise((r) => { releaseRelink = r; });
    const inFlightRelink = host.relinkWorkflowModels([
      { nodeId: '1', inputName: 'unet_name', value: 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors' },
    ]);
    const tokenBeforeDismiss = host._preflightResetToken;
    host.dismissModelPreflight();
    assert.ok(host._preflightResetToken > tokenBeforeDismiss, 'dismissModelPreflight must increment _preflightResetToken');
    assert.equal(host.modelPreflight, null);
    assert.equal(host.hasPendingPreflightAction(), false);
    releaseRelink();
    deferGraphToPrompt = null;
    const relinkRes = await inFlightRelink;
    assert.equal(relinkRes, null, 'in-flight relink must abort after dismissModelPreflight');
    assert.equal(host.modelPreflight, null, 'dismissed banner must not be resurrected by in-flight relink');
    assert.equal(host.hasPendingPreflightAction(), false, 'dismissed pendingAction must not be resurrected by in-flight relink');

    // Same race check for in-flight recheckModelPreflight.
    liveOutput['1'].inputs.unet_name = 'minimax-h3\\missing.safetensors';
    await host.queue(1, 1);
    liveOutput['1'].inputs.unet_name = 'minimax-h3/fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors';
    let releaseRecheck;
    deferGraphToPrompt = new Promise((r) => { releaseRecheck = r; });
    const inFlightRecheck = host.recheckModelPreflight({ retry: false });
    host.dismissModelPreflight();
    releaseRecheck();
    deferGraphToPrompt = null;
    const recheckRes = await inFlightRecheck;
    assert.equal(recheckRes, null, 'in-flight recheck must abort after dismissModelPreflight');
    assert.equal(host.modelPreflight, null, 'dismissed banner must not be resurrected by in-flight recheck');
    assert.equal(host.hasPendingPreflightAction(), false, 'dismissed pendingAction must not be resurrected by in-flight recheck');

    // 3) recheckModelPreflight({ retry: false }) when report.ok clears missing_model failure alert and transitions to resolved ready state.
    await host.queue(1, 1);
    assert.equal(promptCalls.length, 1);
    emitApi('execution_start', { prompt_id: 'p-reg-1' });
    emitApi('execution_error', {
      prompt_id: 'p-reg-1',
      node_id: '1',
      node_type: 'UNETLoader',
      exception_message: "Value not in list: unet_name: 'minimax-h3\\missing.safetensors' not in [...]",
    });
    assert.equal(host.lastEndedPromptId, 'p-reg-1');
    assert.ok(host.watch().failure);
    const recheckOk = await host.recheckModelPreflight({ retry: false });
    assert.equal(recheckOk.ok, true);
    assert.equal(host.lastEndedPromptId, null, 'recheckModelPreflight({ retry: false }) must clear missing_model failure');
    assert.equal(host.watch().failure, null);
    assert.equal(host.modelPreflight?.resolved, true, 'recheckModelPreflight({ retry: false }) must transition to resolved ready banner');
    assert.equal(host.hasPendingPreflightAction(), true, 'recheckModelPreflight({ retry: false }) must preserve pendingAction');
    host.dismissModelPreflight();

    // Non-model failure (CUDA OOM) must NOT be cleared by recheckModelPreflight({ retry: false }).
    await host.queue(1, 1);
    assert.equal(promptCalls.length, 2);
    emitApi('execution_start', { prompt_id: 'p-reg-2' });
    emitApi('execution_error', {
      prompt_id: 'p-reg-2',
      node_id: '10',
      node_type: 'KSampler',
      exception_message: 'CUDA out of memory',
    });
    await host.recheckModelPreflight({ retry: false });
    assert.equal(host.lastEndedPromptId, 'p-reg-2', 'non-model failure must remain intact after recheckModelPreflight');
    host.dismissSingleClipFailure();
    host.dismissModelPreflight();

    // 4) focusWorkflowNode handles silent canvas.setGraph no-op by falling back to outerNode + toast, and catches non-nested setGraph throws.
    canvasState.graph = rootGraph;
    canvasState.silentNoOpSetGraph = true;
    canvasState.selected = null;
    canvasState.centered = null;
    extToasts.length = 0;
    host.feedMessage = null;
    assert.equal(host.focusWorkflowNode('20:30'), true);
    assert.equal(canvasState.graph, rootGraph, 'silent setGraph no-op must keep canvas on rootGraph');
    assert.equal(canvasState.selected, outerSubgraphNode, 'silent setGraph no-op must fall back to outer wrapper node');
    assert.equal(canvasState.centered, outerSubgraphNode, 'silent setGraph no-op must center on outer wrapper node');
    assert.match(host.feedMessage || '', /Silent Group.*20:30/);
    assert.equal(extToasts.length, 1, 'silent setGraph no-op fallback must emit extensionManager toast');
    canvasState.silentNoOpSetGraph = false;

    // Non-nested branch: canvas currently on subGraph, switching back to rootGraph throws -> caught cleanly.
    canvasState.graph = subGraph;
    canvasState.throwOnRootSetGraph = true;
    assert.equal(host.focusWorkflowNode('1'), true);
    canvasState.throwOnRootSetGraph = false;
    canvasState.graph = rootGraph;

    // 5) _resolveWorkflowNode cycle guard terminates cleanly on cyclic subgraph references.
    const cyclicRes = host._resolveWorkflowNode('40:40:40:40');
    assert.equal(cyclicRes.node, null, 'cyclic subgraph path must terminate and return null');

    // 6) runPendingPreflightAction early-returns null without executing pendingAction when host.removed is true.
    let pendingCalled = 0;
    host._setModelPreflight({ ok: true, resolved: true, missing: [] }, () => { pendingCalled += 1; });
    host.removed = true;
    const removedRun = await host.runPendingPreflightAction();
    assert.equal(removedRun, null);
    assert.equal(pendingCalled, 0, 'removed host must not invoke pendingAction');
  } finally {
    if (prevApp && savedAppProps) Object.assign(prevApp, savedAppProps);
    if (prevApi && savedApiProps) Object.assign(prevApi, savedApiProps);
    host.removed = true;
    clearTimeout(host.timer);
    clearTimeout(host.stillTimer);
    clearTimeout(host.referenceTimer);
  }
});
