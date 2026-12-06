import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {captureRecipe, recipeControls, isolateVideoPrompt} from '../../web/h3c_stills.mjs';

const INPUT = -10;
// A subgraph "Mine": prompt and seed are required names, the rest optional; two reference pictures.
function mine({inputs, nodes, links}) {
  return {id: 'mine', name: 'Mine', inputNode: {id: INPUT}, inputs,
    nodes, links: links.map(([id, slot, target, targetSlot]) => ({id, origin_id: INPUT, origin_slot: slot, target_id: target, target_slot: targetSlot}))};
}
const encoder = {id: 3, type: 'Encode', inputs: [{name: 'text'}, {name: 'image1'}, {name: 'image2'}]};
const sampler = {id: 4, type: 'Sample', inputs: [{name: 'seed'}, {name: 'width'}, {name: 'height'}]};
const full = () => mine({
  inputs: [{name: 'prompt', type: 'STRING'}, {name: 'seed', type: 'INT'}, {name: 'width', type: 'INT'}, {name: 'height', type: 'INT'},
    {name: 'steps', type: 'INT'}, {name: 'face', type: 'IMAGE'}, {name: 'place', type: 'IMAGE'}, {name: 'Negative_Prompt', type: 'STRING'}],
  nodes: [encoder, sampler, {id: 5, type: 'Decode', inputs: []}, {id: 6, type: 'Encode', inputs: [{name: 'text'}]}],
  links: [[1, 0, 3, 0], [2, 1, 4, 0], [3, 2, 4, 1], [4, 3, 4, 2], [5, 5, 3, 1], [6, 6, 3, 2], [7, 7, 6, 0]]});
const compiled = () => ({
  '1': {class_type: 'H3C_Timeline', inputs: {still_image: ['9:5', 0]}},
  '9:3': {class_type: 'Encode', inputs: {text: 'old'}},
  '9:4': {class_type: 'Sample', inputs: {seed: 11, width: 1024, height: 576}},
  '9:5': {class_type: 'Decode', inputs: {samples: ['9:4', 0]}},
  '9:6': {class_type: 'Encode', inputs: {text: 'blurry'}}});
const root = (definition, extra = {}) => ({
  nodes: [{id: 1, type: 'H3C_Timeline', inputs: [{name: 'still_image', link: 20}], ...extra}, {id: 9, type: 'mine'}],
  links: [[20, 9, 0, 1, 0, 'IMAGE']], definitions: {subgraphs: [definition]}});

test('a subgraph is bound by the names of its inputs', () => {
  const output = compiled(), recipe = captureRecipe({workflow: root(full()), output}, '1');
  assert.deepEqual([recipe.version, recipe.adapter, recipe.auto, recipe.label], [2, 'pixels', true, 'Mine']);
  assert.deepEqual(recipe.output, ['9:5', 0]);
  assert.deepEqual(recipe.bindings.prompt, {node: '9:3', input: 'text'});
  assert.deepEqual(recipe.bindings.seed, {node: '9:4', input: 'seed'});
  assert.deepEqual(recipe.bindings.negative, {node: '9:6', input: 'text'});
  assert.deepEqual(recipe.bindings.size, {width: [{node: '9:4', input: 'width'}], height: [{node: '9:4', input: 'height'}]});
  assert.equal(recipe.bindings.instruction, undefined);
  // Every IMAGE input is a reference slot, in the subgraph's own order; other inputs stay the user's.
  assert.deepEqual(recipe.bindings.references, [{node: '9:3', input: 'image1'}, {node: '9:3', input: 'image2'}]);
  assert.equal(recipe.reference_limit, 2);
  assert.equal(recipe.reference_label, 'image {index}');
  const controls = recipeControls({output}, recipe);
  assert.deepEqual([controls.seed, controls.width, controls.height, controls.instruction, controls.label, controls.adapter],
    [11, 1024, 576, '', 'Mine', 'pixels']);
});

test('size and references are optional; prompt and seed are not', () => {
  const small = inputs => mine({inputs, nodes: [encoder, sampler, {id: 5, type: 'Decode'}],
    links: inputs.map((input, slot) => [slot + 1, slot, input.name === 'prompt' ? 3 : 4, 0])});
  const recipe = captureRecipe({workflow: root(small([{name: 'prompt', type: 'STRING'}, {name: 'noise_seed', type: 'INT'}])), output: compiled()}, '1');
  assert.deepEqual(recipe.bindings.size, {width: [], height: []});
  assert.deepEqual(recipe.bindings.references, []);
  const controls = recipeControls({output: compiled()}, recipe);
  assert.deepEqual([controls.width, controls.height], [undefined, undefined]);
  assert.throws(() => captureRecipe({workflow: root(small([{name: 'seed', type: 'INT'}])), output: compiled()}, '1'),
    /no text input named prompt\. Name an input of the "Mine" subgraph "prompt"/);
  assert.throws(() => captureRecipe({workflow: root(small([{name: 'prompt', type: 'STRING'}])), output: compiled()}, '1'),
    /no number input named seed, so every candidate would be the same picture/);
});

test('one input that feeds several nodes sets them all', () => {
  const definition = full();
  definition.links.push({id: 8, origin_id: INPUT, origin_slot: 5, target_id: 6, target_slot: 0});
  const recipe = captureRecipe({workflow: root(definition), output: compiled()}, '1');
  assert.deepEqual(recipe.bindings.references[0], {node: '9:3', input: 'image1', more: [{node: '9:6', input: 'text'}]});
});

test('the picture wording follows the model inside, unless the Timeline says otherwise', () => {
  const output = compiled();
  output['9:3'].class_type = 'TextEncodeQwenImage21';
  assert.equal(captureRecipe({workflow: root(full()), output}, '1').reference_label, '<image{index}>');
  output['9:3'].class_type = 'MiniMaxH3ImageConditioning';
  assert.equal(captureRecipe({workflow: root(full()), output}, '1').reference_label, '<Picture {index}>');
  const chosen = properties => captureRecipe({workflow: root(full(), {properties}), output}, '1');
  assert.equal(chosen({h3c_still_reference_label: 'Figure {index}'}).reference_label, 'Figure {index}');
  assert.throws(() => chosen({h3c_still_reference_label: 'Figure'}), /must contain \{index\}/);
});

test('a nested subgraph input is followed to the node that reads it', () => {
  const inner = {id: 'inner', name: 'Inner', inputNode: {id: INPUT}, inputs: [{name: 'x', type: 'STRING'}],
    nodes: [{id: 2, type: 'Encode', inputs: [{name: 'text'}]}], links: [{id: 1, origin_id: INPUT, origin_slot: 0, target_id: 2, target_slot: 0}]};
  const outer = mine({inputs: [{name: 'prompt', type: 'STRING'}, {name: 'seed', type: 'INT'}],
    nodes: [{id: 7, type: 'inner', inputs: [{name: 'x'}]}, sampler], links: [[1, 0, 7, 0], [2, 1, 4, 0]]});
  const workflow = root(outer);
  workflow.definitions.subgraphs.push(inner);
  const output = {...compiled(), '9:7:2': {class_type: 'Encode', inputs: {text: ''}}};
  assert.deepEqual(captureRecipe({workflow, output}, '1').bindings.prompt, {node: '9:7:2', input: 'text'});
});

test('one node with its own prompt and seed needs no subgraph; a plain decoder explains what to do', () => {
  const workflow = node => ({nodes: [{id: 1, type: 'H3C_Timeline', inputs: [{name: 'still_image', link: 20}]}, node], links: [[20, 5, 0, 1, 0, 'IMAGE']]});
  const output = {'1': {class_type: 'H3C_Timeline', inputs: {still_image: ['5', 0]}},
    '5': {class_type: 'ApiImage', inputs: {prompt: '', seed: 3, model: 'x'}}};
  const recipe = captureRecipe({workflow: workflow({id: 5, type: 'ApiImage', title: 'Cloud image',
    inputs: [{name: 'prompt', type: 'STRING'}, {name: 'image', type: 'IMAGE'}]}), output}, '1');
  assert.deepEqual(recipe.bindings.prompt, {node: '5', input: 'prompt'});
  assert.deepEqual(recipe.bindings.references, [{node: '5', input: 'image'}]);
  assert.equal(recipe.label, 'Cloud image');
  output['5'] = {class_type: 'VAEDecode', inputs: {samples: ['4', 0]}};
  assert.throws(() => captureRecipe({workflow: workflow({id: 5, type: 'VAEDecode', inputs: [{name: 'samples', type: 'LATENT'}]}), output}, '1'),
    /Select the image nodes, choose Convert to Subgraph, and name one of its inputs "prompt"/);
});

test('a muted workflow is refused and video renders drop the still branch', () => {
  const workflow = root(full());
  workflow.nodes[1].mode = 4;
  assert.throws(() => captureRecipe({workflow, output: compiled()}, '1'), /missing or muted/);
  const snapshot = {workflow: root(full()), output: {...compiled(), '2': {class_type: 'SaveVideo', inputs: {video: ['1', 0]}}}};
  assert.deepEqual(Object.keys(isolateVideoPrompt(snapshot, '1', ['2']).output).sort(), ['1', '2']);
});

test('a written Still Recipe wins over still_image, so saved workflows keep their behaviour', () => {
  const output = compiled();
  output['1'].inputs.still_recipe = ['5', 0];
  assert.throws(() => captureRecipe({workflow: root(full()), output}, '1'), /must connect to H3 Still Recipe/);
});

test('the shipped Qwen example binds without a recipe node', () => {
  const example = JSON.parse(readFileSync(new URL('../../examples/qwen_image_21_still.json', import.meta.url), 'utf8'));
  assert.ok(!example.nodes.some(node => node.type === 'H3C_StillRecipe'));
  const definition = example.definitions.subgraphs[0], instance = example.nodes.find(node => node.type === definition.id);
  const output = {'1': {class_type: 'H3C_Timeline', inputs: {still_image: [`${instance.id}:20`, 0]}}};
  for (const node of definition.nodes) output[`${instance.id}:${node.id}`] = {class_type: node.type, inputs: Object.fromEntries((node.inputs ?? []).map(input => [input.name, 0]))};
  const workflow = {...example, nodes: [...example.nodes, {id: 1, type: 'H3C_Timeline', inputs: [{name: 'still_image', link: 999}]}],
    links: [...example.links, [999, instance.id, 0, 1, 0, 'IMAGE']]};
  const recipe = captureRecipe({workflow, output}, '1');
  assert.equal(recipe.label, 'Qwen Image 2.1 Still');
  assert.equal(recipe.reference_label, '<image{index}>');
  assert.equal(recipe.reference_limit, 10);
  assert.deepEqual(recipe.bindings.references.map(ref => ref.input), Array.from({length: 10}, (_, i) => `images.image_${i + 1}`));
  assert.ok(recipe.bindings.references.every(ref => ref.node === `${instance.id}:11`));
  // The subgraph joins its own instruction to the prompt; binding it too would apply it twice.
  assert.equal(recipe.bindings.instruction, undefined);
  assert.deepEqual(recipe.bindings.prompt, {node: `${instance.id}:6`, input: 'value'});
  assert.ok(recipe.bindings.size.width.length && recipe.bindings.size.height.length);
});

test('renamed subgraph labels (like Krea-2 Turbo) bind prompt, seed, width and height', () => {
  const krea = {
    id: 'krea2', name: 'Text to Image (Krea-2 Turbo)', inputNode: {id: INPUT},
    inputs: [
      {name: 'value', label: 'prompt', type: 'STRING'},
      {name: 'width_1', label: 'width', type: 'INT'},
      {name: 'height_1', label: 'height', type: 'INT'},
      {name: 'seed_1', label: 'seed', type: 'INT'},
      {name: 'unet_name', type: 'COMBO'},
    ],
    nodes: [
      {id: 19, type: 'PrimitiveStringMultiline', inputs: [{name: 'value', type: 'STRING'}]},
      {id: 5, type: 'EmptyLatentImage', inputs: [{name: 'width', type: 'INT'}, {name: 'height', type: 'INT'}]},
      {id: 3, type: 'KSampler', inputs: [{name: 'seed', type: 'INT'}]},
      {id: 8, type: 'VAEDecode', inputs: []},
    ],
    links: [
      {id: 45, origin_id: INPUT, origin_slot: 0, target_id: 19, target_slot: 0},
      {id: 75, origin_id: INPUT, origin_slot: 1, target_id: 5, target_slot: 0},
      {id: 76, origin_id: INPUT, origin_slot: 2, target_id: 5, target_slot: 1},
      {id: 77, origin_id: INPUT, origin_slot: 3, target_id: 3, target_slot: 0},
    ],
  };
  const workflow = {
    nodes: [
      {id: 1, type: 'H3C_Timeline', inputs: [{name: 'still_image', link: 20}]},
      {id: 9889, type: 'krea2', inputs: [
        {name: 'value', label: 'prompt', type: 'STRING'},
        {name: 'width_1', label: 'width', type: 'INT'},
        {name: 'height_1', label: 'height', type: 'INT'},
        {name: 'seed_1', label: 'seed', type: 'INT'},
      ]},
    ],
    links: [[20, 9889, 0, 1, 0, 'IMAGE']],
    definitions: {subgraphs: [krea]},
  };
  const output = {
    '1': {class_type: 'H3C_Timeline', inputs: {still_image: ['9889:8', 0]}},
    '9889:19': {class_type: 'PrimitiveStringMultiline', inputs: {value: 'old'}},
    '9889:5': {class_type: 'EmptyLatentImage', inputs: {width: ['9229', 2], height: ['9229', 3]}},
    '9889:3': {class_type: 'KSampler', inputs: {seed: 77}},
    '9889:8': {class_type: 'VAEDecode', inputs: {samples: ['9889:3', 0]}},
  };
  const recipe = captureRecipe({workflow, output}, '1');
  assert.equal(recipe.label, 'Text to Image (Krea-2 Turbo)');
  assert.deepEqual(recipe.output, ['9889:8', 0]);
  assert.deepEqual(recipe.bindings.prompt, {node: '9889:19', input: 'value'});
  assert.deepEqual(recipe.bindings.seed, {node: '9889:3', input: 'seed'});
  assert.deepEqual(recipe.bindings.size, {
    width: [{node: '9889:5', input: 'width'}],
    height: [{node: '9889:5', input: 'height'}],
  });
  assert.deepEqual(recipe.bindings.references, []);
  const controls = recipeControls({output}, recipe);
  assert.equal(controls.seed, 77);
  assert.equal(controls.width, undefined);
  assert.equal(controls.height, undefined);
});

test('explicit slot label takes precedence over raw name, and internal reroutes/Set+Get/bypass are followed', () => {
  const def = {
    id: 'routed', name: 'Routed', inputNode: {id: INPUT},
    inputs: [
      {name: 'prompt', label: 'system_prompt', type: 'STRING'},
      {name: 'text_in', label: 'prompt', type: 'STRING'},
      {name: 'seed_in', label: 'seed', type: 'INT'},
    ],
    nodes: [
      {id: 10, type: 'Reroute', inputs: [{name: '', type: '*'}], outputs: [{name: '', type: '*'}]},
      {id: 11, type: 'SetNode', widgets_values: ['SEED_VAR'], inputs: [{name: 'INT', type: 'INT'}]},
      {id: 12, type: 'GetNode', widgets_values: ['SEED_VAR'], outputs: [{name: 'INT', type: 'INT'}]},
      {id: 13, type: 'StringTrim', mode: 4, inputs: [{name: 'text', type: 'STRING'}], outputs: [{name: 'STRING', type: 'STRING'}]},
      {id: 2, type: 'Encode', inputs: [{name: 'text', type: 'STRING'}]},
      {id: 3, type: 'Encode', inputs: [{name: 'text', type: 'STRING'}]},
      {id: 4, type: 'Sample', inputs: [{name: 'seed', type: 'INT'}]},
      {id: 5, type: 'Decode', inputs: []},
    ],
    links: [
      {id: 1, origin_id: INPUT, origin_slot: 0, target_id: 2, target_slot: 0},
      {id: 2, origin_id: INPUT, origin_slot: 1, target_id: 10, target_slot: 0},
      {id: 3, origin_id: 10, origin_slot: 0, target_id: 13, target_slot: 0},
      {id: 4, origin_id: 13, origin_slot: 0, target_id: 3, target_slot: 0},
      {id: 5, origin_id: INPUT, origin_slot: 2, target_id: 11, target_slot: 0},
      {id: 6, origin_id: 12, origin_slot: 0, target_id: 4, target_slot: 0},
    ],
  };
  const workflow = {
    nodes: [{id: 1, type: 'H3C_Timeline', inputs: [{name: 'still_image', link: 20}]}, {id: 9, type: 'routed'}],
    links: [[20, 9, 0, 1, 0, 'IMAGE']],
    definitions: {subgraphs: [def]},
  };
  const output = {
    '1': {class_type: 'H3C_Timeline', inputs: {still_image: ['9:5', 0]}},
    '9:2': {class_type: 'Encode', inputs: {text: 'sys'}},
    '9:3': {class_type: 'Encode', inputs: {text: 'user'}},
    '9:4': {class_type: 'Sample', inputs: {seed: 9}},
    '9:5': {class_type: 'Decode', inputs: {samples: ['9:4', 0]}},
  };
  const recipe = captureRecipe({workflow, output}, '1');
  assert.deepEqual(recipe.bindings.prompt, {node: '9:3', input: 'text'});
  assert.deepEqual(recipe.bindings.seed, {node: '9:4', input: 'seed'});
});

test('reroutes and Get/Set nodes between generator and Timeline keep detection working', () => {
  const workflow = {
    nodes: [
      {id: 1, type: 'H3C_Timeline', inputs: [{name: 'still_image', link: 30}]},
      {id: 9, type: 'mine'},
      {id: 10, type: 'Reroute', inputs: [{name: '', type: '*', link: 20}], outputs: [{name: '', type: '*'}]},
      {id: 11, type: 'SetNode', widgets_values: ['STILL'], inputs: [{name: 'IMAGE', type: 'IMAGE', link: 21}]},
      {id: 12, type: 'GetNode', widgets_values: ['STILL'], outputs: [{name: 'IMAGE', type: 'IMAGE'}]},
    ],
    links: [
      [20, 9, 0, 10, 0, 'IMAGE'],
      [21, 10, 0, 11, 0, 'IMAGE'],
      [30, 12, 0, 1, 0, 'IMAGE'],
    ],
    definitions: {subgraphs: [full()]},
  };
  // ComfyUI compiles away Reroute and SetNode/GetNode so output links directly to 9:5.
  const recipe = captureRecipe({workflow, output: compiled()}, '1');
  assert.equal(recipe.label, 'Mine');
  assert.deepEqual(recipe.output, ['9:5', 0]);
  assert.deepEqual(recipe.bindings.prompt, {node: '9:3', input: 'text'});
  assert.deepEqual(recipe.bindings.seed, {node: '9:4', input: 'seed'});
});

test('CustomCombo + easy anythingIndexSwitch selects the active image generator (even inside a selector subgraph)', () => {
  const alt = {
    id: 'alt', name: 'Krea 2', inputNode: {id: INPUT},
    inputs: [{name: 'value', label: 'prompt', type: 'STRING'}, {name: 'seed_1', label: 'seed', type: 'INT'}],
    nodes: [{id: 3, type: 'Encode', inputs: [{name: 'text'}]}, {id: 4, type: 'Sample', inputs: [{name: 'seed'}]}, {id: 5, type: 'Decode', inputs: []}],
    links: [
      {id: 1, origin_id: INPUT, origin_slot: 0, target_id: 3, target_slot: 0},
      {id: 2, origin_id: INPUT, origin_slot: 1, target_id: 4, target_slot: 0},
    ],
  };
  const selectorSg = {
    id: 'selector', name: 'Still Selector', inputNode: {id: INPUT},
    inputs: [{name: 'choice', type: 'COMBO'}, {name: 'a', type: 'IMAGE'}, {name: 'b', type: 'IMAGE'}],
    nodes: [{id: 1, type: 'CustomCombo'}, {id: 2, type: 'easy anythingIndexSwitch'}],
    links: [],
  };
  const workflow = {
    nodes: [
      {id: 1, type: 'H3C_Timeline', inputs: [{name: 'still_image', link: 99}]},
      {id: 9, type: 'mine'},
      {id: 10, type: 'alt'},
      {id: 20, type: 'selector'},
    ],
    links: [[99, 20, 0, 1, 0, 'IMAGE']],
    definitions: {subgraphs: [full(), alt, selectorSg]},
  };
  const makeOutput = (choice, index) => ({
    '1': {class_type: 'H3C_Timeline', inputs: {still_image: ['20:2', 0]}},
    '20:1': {class_type: 'CustomCombo', inputs: {choice, index, option1: 'MiniMax', option2: 'Krea 2', option3: ''}},
    '20:2': {class_type: 'easy anythingIndexSwitch', inputs: {index: ['20:1', 1], value0: ['9:5', 0], value1: ['10:5', 0]}},
    '9:3': {class_type: 'MiniMaxH3ImageConditioning', inputs: {text: 'old'}},
    '9:4': {class_type: 'Sample', inputs: {seed: 11, width: 1024, height: 576}},
    '9:5': {class_type: 'Decode', inputs: {samples: ['9:4', 0]}},
    '9:6': {class_type: 'Encode', inputs: {text: ''}},
    '10:3': {class_type: 'Encode', inputs: {text: 'krea'}},
    '10:4': {class_type: 'Sample', inputs: {seed: 99}},
    '10:5': {class_type: 'Decode', inputs: {samples: ['10:4', 0]}},
  });

  const first = captureRecipe({workflow, output: makeOutput('MiniMax', 0)}, '1');
  assert.equal(first.label, 'Mine');
  assert.equal(first.reference_label, '<Picture {index}>');
  assert.deepEqual(first.output, ['9:5', 0]);
  assert.deepEqual(first.bindings.prompt, {node: '9:3', input: 'text'});

  // Works even if CustomCombo index widget is stale (-1), resolving from choice + option1..N.
  const second = captureRecipe({workflow, output: makeOutput('Krea 2', -1)}, '1');
  assert.equal(second.label, 'Krea 2');
  assert.equal(second.reference_label, 'image {index}');
  assert.deepEqual(second.output, ['10:5', 0]);
  assert.deepEqual(second.bindings.prompt, {node: '10:3', input: 'text'});
  assert.deepEqual(second.bindings.seed, {node: '10:4', input: 'seed'});
  assert.equal(second.reference_limit, 0);
});

test('BranchNode, ComfySwitchNode, ImpactSwitch, and Any Switch (rgthree) all resolve to the active generator', () => {
  const workflow = {
    nodes: [
      {id: 1, type: 'H3C_Timeline', inputs: [{name: 'still_image', link: 99}]},
      {id: 9, type: 'mine'},
      {id: 50, type: 'ApiImage', title: 'Cloud', inputs: [{name: 'prompt', type: 'STRING'}]},
    ],
    links: [],
    definitions: {subgraphs: [full()]},
  };
  const base = {
    '9:3': {class_type: 'Encode', inputs: {text: 'old'}},
    '9:4': {class_type: 'Sample', inputs: {seed: 11, width: 1024, height: 576}},
    '9:5': {class_type: 'Decode', inputs: {samples: ['9:4', 0]}},
    '9:6': {class_type: 'Encode', inputs: {text: ''}},
    '50': {class_type: 'ApiImage', inputs: {prompt: 'hi', seed: 5}},
  };

  // BranchNode
  const branchOut = {
    ...base,
    '1': {class_type: 'H3C_Timeline', inputs: {still_image: ['30', 0]}},
    '30': {class_type: 'BranchNode', inputs: {branch: 'Cloud', branch_names: ['Mine', 'Cloud'], 'autogrow.branch0': ['9:5', 0], 'autogrow.branch1': ['50', 0]}},
  };
  assert.equal(captureRecipe({workflow, output: branchOut}, '1').label, 'Cloud');

  // ComfySwitchNode with ComfyNotNode + PrimitiveBoolean
  const boolOut = {
    ...base,
    '1': {class_type: 'H3C_Timeline', inputs: {still_image: ['31', 0]}},
    '31': {class_type: 'ComfySwitchNode', inputs: {switch: ['32', 0], on_false: ['9:5', 0], on_true: ['50', 0]}},
    '32': {class_type: 'ComfyNotNode', inputs: {value: ['33', 0]}},
    '33': {class_type: 'PrimitiveBoolean', inputs: {value: false}},
  };
  assert.equal(captureRecipe({workflow, output: boolOut}, '1').label, 'Cloud');

  // ImpactSwitch (1-based) driven by CustomCombo + easy mathInt (+1)
  const impactOut = {
    ...base,
    '1': {class_type: 'H3C_Timeline', inputs: {still_image: ['34', 0]}},
    '34': {class_type: 'ImpactSwitch', inputs: {select: ['35', 0], input1: ['9:5', 0], input2: ['50', 0]}},
    '35': {class_type: 'easy mathInt', inputs: {a: ['36', 1], b: 1, operation: 'add'}},
    '36': {class_type: 'CustomCombo', inputs: {choice: 'Cloud', index: 1, option1: 'Mine', option2: 'Cloud'}},
  };
  assert.equal(captureRecipe({workflow, output: impactOut}, '1').label, 'Cloud');

  // Any Switch (rgthree) skips missing/muted first slot and picks live second slot
  const rgthreeOut = {
    ...base,
    '1': {class_type: 'H3C_Timeline', inputs: {still_image: ['37', 0]}},
    '37': {class_type: 'Any Switch (rgthree)', inputs: {any_01: ['999', 0], any_02: ['50', 0]}},
  };
  assert.equal(captureRecipe({workflow, output: rgthreeOut}, '1').label, 'Cloud');

  // Unconnected selected switch branch reports a clear error
  const emptyBranch = {
    ...base,
    '1': {class_type: 'H3C_Timeline', inputs: {still_image: ['38', 0]}},
    '38': {class_type: 'easy anythingIndexSwitch', inputs: {index: 2, value0: ['9:5', 0]}},
  };
  assert.throws(() => captureRecipe({workflow, output: emptyBranch}, '1'), /selected switch branch is not connected or muted/);
});

test('a post-processing node between generator and Timeline keeps its output while binding the upstream generator', () => {
  const workflow = {
    nodes: [
      {id: 1, type: 'H3C_Timeline', inputs: [{name: 'still_image', link: 21}]},
      {id: 9, type: 'mine'},
      {id: 40, type: 'ImageScale', inputs: [{name: 'image', type: 'IMAGE', link: 20}]},
    ],
    links: [[20, 9, 0, 40, 0, 'IMAGE'], [21, 40, 0, 1, 0, 'IMAGE']],
    definitions: {subgraphs: [full()]},
  };
  const output = {
    ...compiled(),
    '1': {class_type: 'H3C_Timeline', inputs: {still_image: ['40', 0]}},
    '40': {class_type: 'ImageScale', inputs: {image: ['9:5', 0], width: 1280, height: 720}},
  };
  const recipe = captureRecipe({workflow, output}, '1');
  assert.equal(recipe.label, 'Mine');
  assert.deepEqual(recipe.output, ['40', 0]);
  assert.deepEqual(recipe.bindings.prompt, {node: '9:3', input: 'text'});
  assert.deepEqual(recipe.bindings.seed, {node: '9:4', input: 'seed'});
});

test('sparse subgraph instance inputs (unconnected widgets omitted) do not mislabel earlier slots by index', () => {
  const def = {
    id: 'ming_layer', name: 'Ming Image 0.2 Design Layer', inputNode: {id: INPUT},
    inputs: [
      {name: 'prompt', type: 'STRING'},
      {name: 'value', label: 'width', type: 'INT'},
      {name: 'value_1', label: 'height', type: 'INT'},
      {name: 'seed', type: 'INT'},
    ],
    nodes: [
      {id: 3, type: 'TextEncodeMingImageEdit', inputs: [{name: 'prompt', type: 'STRING'}]},
      {id: 4, type: 'PrimitiveInt', inputs: [{name: 'value', type: 'INT'}]},
      {id: 5, type: 'PrimitiveInt', inputs: [{name: 'value', type: 'INT'}]},
      {id: 6, type: 'KSampler', inputs: [{name: 'seed', type: 'INT'}]},
      {id: 7, type: 'VAEDecode', inputs: []},
    ],
    links: [
      {id: 1, origin_id: INPUT, origin_slot: 0, target_id: 3, target_slot: 0},
      {id: 2, origin_id: INPUT, origin_slot: 1, target_id: 4, target_slot: 0},
      {id: 3, origin_id: INPUT, origin_slot: 2, target_id: 5, target_slot: 0},
      {id: 4, origin_id: INPUT, origin_slot: 3, target_id: 6, target_slot: 0},
    ],
  };
  const workflow = {
    nodes: [
      {id: 1, type: 'H3C_Timeline', inputs: [{name: 'still_image', link: 20}]},
      // Only connected socket inputs serialized on the instance (prompt & seed omitted!)
      {id: 9, type: 'ming_layer', inputs: [
        {name: 'value', label: 'width', type: 'INT', link: 10},
        {name: 'value_1', label: 'height', type: 'INT', link: 11},
      ]},
    ],
    links: [[20, 9, 0, 1, 0, 'IMAGE']],
    definitions: {subgraphs: [def]},
  };
  const output = {
    '1': {class_type: 'H3C_Timeline', inputs: {still_image: ['9:7', 0]}},
    '9:3': {class_type: 'TextEncodeMingImageEdit', inputs: {prompt: ''}},
    '9:4': {class_type: 'PrimitiveInt', inputs: {value: ['99', 0]}},
    '9:5': {class_type: 'PrimitiveInt', inputs: {value: ['99', 1]}},
    '9:6': {class_type: 'KSampler', inputs: {seed: 42}},
    '9:7': {class_type: 'VAEDecode', inputs: {samples: ['9:6', 0]}},
  };
  const recipe = captureRecipe({workflow, output}, '1');
  assert.deepEqual(recipe.bindings.prompt, {node: '9:3', input: 'prompt'});
  assert.deepEqual(recipe.bindings.seed, {node: '9:6', input: 'seed'});
  assert.deepEqual(recipe.bindings.size.width, [{node: '9:4', input: 'value'}]);
  assert.deepEqual(recipe.bindings.size.height, [{node: '9:5', input: 'value'}]);
});
