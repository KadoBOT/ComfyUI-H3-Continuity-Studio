import test from 'node:test';
import assert from 'node:assert/strict';
import {captureStillBody, isolateVideoPrompt} from '../../web/h3c_stills.mjs';

// Mirrors ComfyUI 0.47+ (Vue 3 reactive ECS stores) where object/array widget values,
// node.properties, and subgraph/extra fields arrive as Proxy instances.
const reactive = value => new Proxy(value, {});

test('isolateVideoPrompt handles Vue Proxy widget values and workflow fields (issue #114)', () => {
  const loraWidget = reactive({on: true, lora: 'style.safetensors', strength: 0.8});
  const seed = 1844674407370955161n;
  const snapshot = {
    workflow: {
      nodes: [{id: 1, type: 'H3C_Timeline'}, {id: 3, type: 'Power Lora Loader (rgthree)'}],
      links: [],
      extra: reactive({ds: {scale: 1}, rgthree: reactive({enabled: true})}),
    },
    output: {
      '1': {class_type: 'H3C_Timeline', inputs: {name: 'seq', timeline: '{"boxes":[]}', context_frames: 39, model: ['3', 0]}},
      '2': {class_type: 'SaveVideo', inputs: {video: ['1', 0]}},
      '3': {class_type: 'Power Lora Loader (rgthree)', inputs: {lora_1: loraWidget, seed}},
      '9': {class_type: 'UnusedStill', inputs: {prompt: 'x'}},
    },
  };
  const prompt = isolateVideoPrompt(snapshot, '1', ['2']);
  assert.deepEqual(Object.keys(prompt.output).sort(), ['1', '2', '3']);
  assert.deepEqual(prompt.output['3'].inputs.lora_1, {on: true, lora: 'style.safetensors', strength: 0.8});
  assert.equal(prompt.output['3'].inputs.seed, seed);
  assert.deepEqual(prompt.workflow.extra.rgthree, {enabled: true});
  // Mutating the isolated copy does not touch the live reactive widget object.
  prompt.output['3'].inputs.lora_1.on = false;
  assert.equal(loraWidget.on, true);
});

test('captureStillBody handles Vue Proxy values in snapshot.output and snapshot.workflow', () => {
  const snapshot = {
    workflow: {
      nodes: [{id: 1, type: 'H3C_Timeline'}],
      links: [],
      extra: reactive({nested: reactive({flag: true})}),
    },
    output: {
      '1': {class_type: 'H3C_Timeline', inputs: {name: 'seq', timeline: '{"boxes":[]}', context_frames: 39}},
      '4': {class_type: 'Power Lora Loader (rgthree)', inputs: {lora_1: reactive({on: true, lora: 'still.safetensors', strength: 1})}},
    },
  };
  const body = captureStillBody(snapshot, '1', {box: 'b1', seed: 1844674407370955161n});
  assert.equal(body.workflow.timeline_node, '1');
  assert.deepEqual(body.workflow.api['4'].inputs.lora_1, {on: true, lora: 'still.safetensors', strength: 1});
  assert.deepEqual(body.workflow.ui.extra.nested, {flag: true});
  assert.equal(body.seed, 1844674407370955161n);
});

test('cloneJSON clones Vue Proxy asset bindings with BigInt and h3c_timeline.js uses cloneJSON for assets', async () => {
  const fs = await import('node:fs');
  const {fileURLToPath} = await import('node:url');
  const {cloneJSON} = await import('../../web/h3c_project.mjs');

  const assets = reactive([
    reactive({
      asset_id: 'a1',
      bindings: reactive([reactive({kind: 'picture', slot: 'image1', seed: 18446744073709551615n})]),
    }),
  ]);
  assert.throws(() => structuredClone(assets), /could not be cloned|Proxy/i);
  const cloned = cloneJSON(assets);
  assert.deepEqual(cloned, [
    {asset_id: 'a1', bindings: [{kind: 'picture', slot: 'image1', seed: 18446744073709551615n}]},
  ]);
  cloned[0].bindings[0].slot = 'image2';
  assert.equal(assets[0].bindings[0].slot, 'image1');

  const timelineSrc = fs.readFileSync(fileURLToPath(new URL('../../web/h3c_timeline.js', import.meta.url)), 'utf8');
  assert.match(timelineSrc, /node\.properties\.h3c_asset_bindings\s*=\s*cloneJSON\(value\.assets\s*\?\?\s*\[\]\)/);
  assert.match(timelineSrc, /let\s+bindings\s*=\s*cloneJSON\(body\.assets\s*\?\?\s*\[\]\)/);
  assert.doesNotMatch(timelineSrc, /structuredClone\((?:value|body)\.assets\s*\?\?\s*\[\]\)/);
});
