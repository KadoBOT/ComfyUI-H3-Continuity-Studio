import test from 'node:test';
import assert from 'node:assert/strict';
import {registerHooks} from 'node:module';
import {installDom} from './fake_dom.mjs';

installDom();
document.addEventListener ??= () => {};
document.removeEventListener ??= () => {};
globalThis.window ??= globalThis;
globalThis.window.addEventListener ??= () => {};
globalThis.window.removeEventListener ??= () => {};
globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
globalThis.innerWidth ??= 1280;
globalThis.innerHeight ??= 800;
const proto = Object.getPrototypeOf(document.createElement('div'));
const origCreateElement = document.createElement.bind(document);
document.createElement = function (...args) {
  const el = origCreateElement(...args);
  if (el.style && typeof el.style.removeProperty !== 'function') {
    el.style.removeProperty = (k) => { delete el.style[k]; };
    el.style.setProperty ??= (k, v) => { el.style[k] = v; };
  }
  return el;
};
proto.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
if (!('validity' in proto)) Object.defineProperty(proto, 'validity', {get: () => ({valid: true})});
proto.querySelectorAll ??= () => [];
proto.querySelector ??= () => null;
proto.setCustomValidity ??= () => {};
proto.checkValidity ??= () => true;
proto.focus ??= () => {};

const comfyMock = globalThis.__h3cIsolationComfyMock = {
  extensions: [],
  listeners: new Map(),
  rootGraph: null,
  autosave: false,
  graphToPrompt: async () => ({output: {}, workflow: {nodes: []}}),
  reset() {
    this.rootGraph = null;
    this.autosave = false;
  },
};

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier.endsWith('/scripts/app.js')) return {shortCircuit: true, url: 'h3c-iso-mock://app.js'};
    if (specifier.endsWith('/scripts/api.js')) return {shortCircuit: true, url: 'h3c-iso-mock://api.js'};
    return nextResolve(specifier, context);
  },
  load(url, context, nextLoad) {
    if (url === 'h3c-iso-mock://app.js') {
      return {
        shortCircuit: true,
        format: 'module',
        source: `
          const m = globalThis.__h3cIsolationComfyMock;
          export const app = {
            get rootGraph() { return m.rootGraph; },
            get graph() { return m.rootGraph; },
            canvas: { pause_rendering: false, setDirty() {} },
            ui: { settings: { getSettingValue() { return m.autosave; }, setSettingValue() {} } },
            registerExtension(ext) { m.extensions.push(ext); },
            graphToPrompt: (...args) => m.graphToPrompt(...args),
          };
        `,
      };
    }
    if (url === 'h3c-iso-mock://api.js') {
      return {
        shortCircuit: true,
        format: 'module',
        source: `
          const m = globalThis.__h3cIsolationComfyMock;
          export const api = {
            clientId: 'iso-test-client',
            apiURL(path) { return path; },
            addEventListener(type, fn) {
              if (!m.listeners.has(type)) m.listeners.set(type, new Set());
              m.listeners.get(type).add(fn);
            },
            removeEventListener(type, fn) { m.listeners.get(type)?.delete(fn); },
            async fetchApi() {
              return { ok: true, status: 200, json: async () => ({ok: true}), text: async () => '{"ok":true}' };
            },
          };
        `,
      };
    }
    return nextLoad(url, context);
  },
});

const {app} = await import('../../scripts/app.js');
const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
const {TimelineFace} = await import('../../web/h3c_timeline_face.mjs');
const {syncImageOutputs, compileImageOutputs} = await import('../../web/h3c_timeline_images.mjs');
const {TimelineHost} = await import('../../web/h3c_timeline.js');
await import('../../web/h3c_scene_map.js');
await import('../../web/h3c_story.js');

function makeTimelineNode(timelineValue = '{}') {
  const widget = {name: 'timeline', value: timelineValue};
  const projectIdWidget = {name: 'project_id', value: ''};
  const nameWidget = {name: 'name', value: 'seq_iso'};
  const settingWidgets = [
    {name: 'width', value: 768},
    {name: 'height', value: 448},
    {name: 'context_frames', value: 39},
    {name: 'carry_audio', value: true},
    {name: 'ref_image_size', value: 768},
    {name: 'audio_context_frames', value: 39},
  ];
  const graph = {_version: 1, id: 'g-iso', extra: {}, links: new Map(), getNodeById: () => null, _nodes: []};
  const node = {
    id: 42,
    type: 'H3C_Timeline',
    comfyClass: 'H3C_Timeline',
    title: 'H3 Timeline',
    graph,
    inputs: [],
    outputs: [],
    widgets: [nameWidget, widget, projectIdWidget, ...settingWidgets],
    properties: {},
    size: [420, 200],
    computeSize: () => [420, 200],
    setSize(size) { this.size = size; },
    setDirtyCanvas() {},
    addOutput(name, type) { this.outputs.push({name, type}); },
    addDOMWidget(name, type, element, options) {
      const w = {name, type, element, options: {...options}};
      this.widgets.push(w);
      return w;
    },
    addWidget(type, name, value, callback, options) {
      const w = {type, name, value, callback, options: {...options}};
      this.widgets.push(w);
      return w;
    },
  };
  graph._nodes.push(node);
  return {node, widget, nameWidget};
}

function withMutedConsoleError(fn) {
  const original = console.error;
  const calls = [];
  console.error = (...args) => calls.push(args);
  try {
    const out = fn(calls);
    if (out && typeof out.then === 'function') {
      return out.finally(() => { console.error = original; });
    }
    console.error = original;
    return out;
  } catch (err) {
    console.error = original;
    throw err;
  }
}

test('contract-breaking AI-authored timelines load and render in TimelineEditor without crashing', () => {
  const cases = [
    ['bible empty object', {bible: {}, boxes: [{id: 'b1', frames: 73, prompt: 'hello'}]}],
    ['bible entities null', {bible: {entities: null}, boxes: [{id: 'b1', frames: 73, prompt: 'hello'}]}],
    ['bible entities wrong type', {bible: {entities: 'nope'}, boxes: [{id: 'b1', frames: 73, prompt: 'hello'}]}],
    ['bible entity missing pictures/fields', {bible: {entities: [null, {}, {id: 'e1', name: 'Hero', kind: 'character'}]}, boxes: [{id: 'b1', frames: 73, prompt: 'hello'}]}],
    ['schedule without entities', {bible: {entities: [{id: 'e1', name: 'Hero', kind: 'character'}]}, boxes: [{id: 'b1', frames: 73, prompt: 'hello', schedule: {place: 'e2'}}]}],
    ['schedule entities wrong type', {bible: {entities: [{id: 'e1', name: 'Hero', kind: 'character'}]}, boxes: [{id: 'b1', frames: 73, prompt: 'hello', schedule: {entities: 'e1'}}]}],
    ['tracks null', {tracks: null, boxes: [{id: 'b1', frames: 73, prompt: 'hello'}]}],
    ['tracks object', {tracks: {}, boxes: [{id: 'b1', frames: 73, prompt: 'hello'}]}],
    ['tracks with non-object item', {tracks: [null, {}], boxes: [{id: 'b1', frames: 73, prompt: 'hello', track: 't1', start: 0}]}],
    ['overlap_switches not array', {tracks: [{id: 'v1', type: 'video', name: 'V1'}], overlap_switches: {}, boxes: [{id: 'b1', frames: 73, prompt: 'hello', track: 'v1', start: 0}]}],
    ['text_lanes not array', {tracks: [{id: 'v1', type: 'video', name: 'V1'}, {id: 't1', type: 'text', name: 'T1'}], text_lanes: {}, boxes: [{id: 'b1', frames: 73, prompt: 'hello', track: 'v1', start: 0}]}],
    ['dialogue cues not array', {dialogue: {cues: 'bad'}, boxes: [{id: 'b1', frames: 73, prompt: 'hello'}]}],
    ['audio_clips with null items', {audio_clips: [null, {}, {slot: 'audio1', box_windows: {}}], boxes: [{id: 'b1', frames: 73, prompt: 'hello'}]}],
    ['pictures with null items', {pictures: [null, {}], boxes: [{id: 'b1', frames: 73, prompt: 'hello'}]}],
    ['refmods with null items', {refmods: [null, {}], boxes: [{id: 'b1', frames: 73, prompt: 'hello'}]}],
    ['plates with null items', {plates: [null, {}], boxes: [{id: 'b1', frames: 73, prompt: 'hello'}]}],
    ['plate_edits with null', {boxes: [{id: 'b1', frames: 73, prompt: 'hello', plate_edits: [null]}]}],
    ['plate_changes with null', {boxes: [{id: 'b1', frames: 73, prompt: 'hello', plate_changes: [null]}]}],
    ['still_requests with null', {still_requests: [null, {images: 'bad'}], boxes: [{id: 'b1', frames: 73, prompt: 'hello'}]}],
    ['reference_preparation bad assets', {reference_preparation: {assets: 'bad'}, boxes: [{id: 'b1', frames: 73, prompt: 'hello'}]}],
    ['video_slices with null', {video_slices: [null, 123], boxes: [{id: 'b1', frames: 73, prompt: 'hello'}]}],
    ['invalid json string', '{broken json'],
  ];

  for (const [label, doc] of cases) {
    let text = typeof doc === 'string' ? doc : JSON.stringify(doc);
    assert.doesNotThrow(() => {
      const editor = new TimelineEditor({
        read: () => text,
        write: (t) => { text = t; },
        context: () => 39,
        connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
        referenceSources: () => ({images: [], audios: [], videos: [], video_audios: []}),
        viewUrl: () => '',
        changed: () => {},
        loaded: () => {},
        rendered: () => {},
      });
      editor.load();
      editor.cast.render();
      const face = new TimelineFace({core: editor.core, open() {}, renderNext() {}, renderAll() {}});
      face.update({
        summary: editor.summaryEl.textContent,
        progress: '',
        allLabel: editor.renderButton.textContent,
        canRender: !editor.renderButton.disabled,
      });
      syncImageOutputs({addOutput() {}, outputs: [], properties: {}, widgets: []}, editor.state, text);
    }, `Expected "${label}" to load and render without throwing`);
  }
});

test('TimelineHost isolates unexpected errors in ComfyUI hooks so workflow loading never aborts', () => {
  comfyMock.reset();
  const {node, widget} = makeTimelineNode(JSON.stringify({boxes: [{id: 'b1', frames: 73, prompt: 'ok'}]}));
  let prevConfigureCalls = 0;
  node.onConfigure = () => { prevConfigureCalls += 1; return 'prev-configure-result'; };

  const host = new TimelineHost(node);
  try {
    // Simulate an unexpected future contract error inside editor.load() during ComfyUI graph.configure()
    const origLoad = host.editor.load.bind(host.editor);
    host.editor.load = () => { throw new TypeError("Cannot read properties of undefined (reading 'map')"); };

    withMutedConsoleError((errors) => {
      let configureResult;
      assert.doesNotThrow(() => {
        configureResult = node.onConfigure({widgets_values: []});
      }, 'node.onConfigure must never spill Timeline errors into ComfyUI');
      assert.equal(configureResult, 'prev-configure-result');
      assert.equal(prevConfigureCalls, 1);
      assert.ok(errors.length >= 1, 'error should be logged to console.error');
      assert.match(host.face.summaryEl.textContent, /error/i);
      assert.match(host.face.progressEl.textContent, /map/i);
      // Raw widget data must stay intact so user data is never wiped on error
      assert.ok(widget.value.includes('b1'));
    });

    // Also verify onConnectionsChange and widget callbacks isolate errors
    host.editor.render = () => { throw new Error('render boom'); };
    withMutedConsoleError((errors) => {
      assert.doesNotThrow(() => node.onConnectionsChange());
      assert.ok(errors.length >= 1);
    });

    // Restore editor.load so cleanup runs cleanly
    host.editor.load = origLoad;
  } finally {
    node.onRemoved?.();
  }
});

test('h3c.timeline extension isolates errors in onNodeCreated and app.graphToPrompt', async () => {
  comfyMock.reset();
  const timelineExt = comfyMock.extensions.find((ext) => ext.name === 'h3c.timeline');
  assert.ok(timelineExt, 'h3c.timeline extension should be registered');

  // 1. onNodeCreated must never throw into ComfyUI even if TimelineHost initialization crashes
  function FakeNodeType() {}
  let origCreated = 0;
  FakeNodeType.prototype.onNodeCreated = function () { origCreated += 1; return 'created-ok'; };
  timelineExt.beforeRegisterNodeDef(FakeNodeType, {name: 'H3C_Timeline'});

  const brokenNode = new FakeNodeType();
  // Has a timeline widget so beforeRegisterNodeDef enters TimelineHost, but addDOMWidget throws!
  brokenNode.widgets = [{name: 'timeline', value: '{}'}];
  brokenNode.addDOMWidget = () => { throw new Error('simulated DOM widget init failure'); };

  withMutedConsoleError((errors) => {
    let ret;
    assert.doesNotThrow(() => {
      ret = brokenNode.onNodeCreated();
    }, 'onNodeCreated must never throw into ComfyUI');
    assert.equal(ret, 'created-ok');
    assert.equal(origCreated, 1);
    assert.ok(errors.length >= 1);
  });

  // 2. app.graphToPrompt must isolate broken mounted timeline hosts & malformed JSON in compileImageOutputs
  timelineExt.setup();
  const {node} = makeTimelineNode('{not valid json');
  const host = new TimelineHost(node);
  try {
    host.node.outputs = [];
    host.node.addOutput = () => { throw new Error('sync boom'); };
    comfyMock.graphToPrompt = async () => ({
      workflow: {nodes: [{id: 1, outputs: Array.from({length: 8}, (_, i) => ({name: i === 7 ? 'image_1' : `o${i}`}))}]},
      output: {
        '1': {class_type: 'H3C_Timeline', inputs: {timeline: '{broken json', context_frames: 39}},
        '2': {class_type: 'SaveImage', inputs: {images: ['1', 7]}},
      },
    });
    await withMutedConsoleError(async (errors) => {
      const prompt = await app.graphToPrompt();
      assert.ok(prompt && prompt.output);
      assert.ok(errors.length >= 1);
    });
  } finally {
    node.onRemoved?.();
  }

  // Also test compileImageOutputs directly with malformed timeline JSON
  const snap = {
    workflow: {nodes: [{id: 1, outputs: Array.from({length: 8}, (_, i) => ({name: i === 7 ? 'image_1' : `o${i}`}))}]},
    output: {
      '1': {class_type: 'H3C_Timeline', inputs: {timeline: '{broken json', context_frames: 39}},
      '2': {class_type: 'SaveImage', inputs: {images: ['1', 7]}},
    },
  };
  assert.doesNotThrow(() => compileImageOutputs(snap));
});

test('h3c.scene_map and H3C.Story extensions isolate errors during ComfyUI workflow loading', () => {
  const sceneMapExt = comfyMock.extensions.find((ext) => ext.name === 'h3c.scene_map');
  const storyExt = comfyMock.extensions.find((ext) => ext.name === 'H3C.Story');
  assert.ok(sceneMapExt, 'h3c.scene_map extension should be registered');
  assert.ok(storyExt, 'H3C.Story extension should be registered');

  // H3C.Story beforeConfigureGraph with malformed graphData
  withMutedConsoleError(() => {
    assert.doesNotThrow(() => storyExt.beforeConfigureGraph({nodes: [null], links: 'bad'}));
  });

  // h3c.scene_map onNodeCreated & onConfigure error isolation
  function FakeSceneMapNode() {}
  FakeSceneMapNode.prototype.onNodeCreated = function () { return 'sm-ok'; };
  sceneMapExt.beforeRegisterNodeDef(FakeSceneMapNode, {name: 'H3C_SceneMap'});
  const badSmNode = new FakeSceneMapNode();
  badSmNode.addDOMWidget = () => { throw new Error('scene map init boom'); };
  withMutedConsoleError((errors) => {
    let res;
    assert.doesNotThrow(() => { res = badSmNode.onNodeCreated(); });
    assert.equal(res, 'sm-ok');
    assert.ok(errors.length >= 1);
  });
});
