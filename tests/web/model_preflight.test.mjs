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
  idleWatch,
  progressText,
  watchEvent,
} from '../../web/h3c_render_watch.mjs';
import { isolateVideoPrompt, videoOutputs } from '../../web/h3c_stills.mjs';
import { Studio } from '../../web/h3c_studio.mjs?v=42bdbe5f38bb';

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

    // 3) Relink remaining 3 nodes in one batch -> clears preflight banner completely.
    const batchRes = await host.relinkWorkflowModels([
      { nodeId: '2', inputName: 'clip_name', value: 'minimax-h3/qwen3vl_32b_minimax_h3_int8_convrot.safetensors' },
      { nodeId: '3', inputName: 'vae_name', value: 'minimax-h3/minimax_h3_video_vae_int8_convrot.safetensors' },
      { nodeId: '4', inputName: 'vae_name', value: 'minimax-h3/minimax_h3_audio_vae_fp32.safetensors' },
    ]);
    assert.equal(batchRes.updatedCount, 3);
    assert.equal(host.modelPreflight, null, 'banner must clear once all missing loaders are relinked');
    assert.equal(studioCloseCount, 0);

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
