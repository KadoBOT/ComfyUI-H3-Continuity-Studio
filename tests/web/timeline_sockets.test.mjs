import test from 'node:test';
import assert from 'node:assert/strict';
import {
  formatTriggerWordsNotice,
  hasCollapsedOptionalSockets,
  isOptionalCanvasSocket,
  optionalSocketsExpanded,
  resolveTriggerWords,
  setOptionalSocketsExpanded,
  syncOptionalSockets,
} from '../../web/h3c_timeline_sockets.mjs';

function makeNode(inputs, properties = {}) {
  const node = {
    properties,
    inputs: inputs.map((slot) => ({ link: null, ...slot })),
    removeInput(index) {
      this.inputs.splice(index, 1);
    },
    addInput(name, type, extra = {}) {
      this.inputs.push({ name, type, link: null, ...extra });
    },
  };
  return node;
}

test('isOptionalCanvasSocket identifies optional reference and add-on sockets while excluding core and widget inputs', () => {
  for (const name of [
    'still_recipe',
    'still_image',
    'story',
    'text_generator',
    'trigger_words',
    'images',
    'images.image1',
    'audios.audio1',
    'videos.video1',
    'video_audios.video_audio1',
  ]) {
    assert.equal(isOptionalCanvasSocket({ name, type: 'ANY' }), true, `${name} should be optional`);
  }

  for (const name of ['clip', 'vae', 'audio_vae', 'negative']) {
    assert.equal(isOptionalCanvasSocket({ name, type: 'ANY' }), false, `${name} should be core`);
  }

  assert.equal(
    isOptionalCanvasSocket({ name: 'text_generator', type: 'STRING', widget: { name: 'text_generator' } }),
    false,
    'widget-backed inputs must never be treated as removable canvas sockets'
  );
  assert.equal(
    isOptionalCanvasSocket({ name: 'trigger_words', type: 'STRING', widget: { name: 'trigger_words' } }),
    false,
    'widget-backed trigger_words must never be treated as removable canvas socket'
  );
});

test('syncOptionalSockets collapses unconnected optional sockets by default and restores them when expanded', () => {
  const node = makeNode([
    { name: 'clip', type: 'CLIP', link: 1 },
    { name: 'vae', type: 'VAE', link: 2 },
    { name: 'audio_vae', type: 'VAE', link: 3 },
    { name: 'negative', type: 'CONDITIONING', link: null },
    { name: 'images.image1', type: 'IMAGE', shape: 7 },
    { name: 'audios.audio1', type: 'AUDIO', shape: 7 },
    { name: 'videos.video1', type: 'IMAGE', shape: 7 },
    { name: 'video_audios.video_audio1', type: 'AUDIO', shape: 7 },
    { name: 'still_recipe', type: 'H3C_STILL_RECIPE', shape: 7 },
    { name: 'still_image', type: 'IMAGE', shape: 7 },
    { name: 'story', type: 'H3C_STORY', shape: 7 },
    { name: 'text_generator', type: 'STRING', shape: 7 },
    { name: 'trigger_words', type: 'STRING', shape: 7 },
  ]);

  const collapsed = syncOptionalSockets(node);
  assert.equal(collapsed.collapsed, 9);
  assert.equal(hasCollapsedOptionalSockets(node), true);
  assert.equal(optionalSocketsExpanded(node), false);
  assert.deepEqual(
    node.inputs.map((i) => i.name),
    ['clip', 'vae', 'audio_vae', 'negative']
  );

  const restored = setOptionalSocketsExpanded(node, true);
  assert.equal(restored.restored, 9);
  assert.equal(optionalSocketsExpanded(node), true);
  assert.equal(hasCollapsedOptionalSockets(node), false);
  assert.deepEqual(
    node.inputs.map((i) => i.name),
    [
      'clip',
      'vae',
      'audio_vae',
      'negative',
      'images.image1',
      'audios.audio1',
      'videos.video1',
      'video_audios.video_audio1',
      'still_recipe',
      'still_image',
      'story',
      'text_generator',
      'trigger_words',
    ]
  );
});

test('syncOptionalSockets preserves connected optional sockets and connected Autogrow groups in saved workflows', () => {
  const node = makeNode([
    { name: 'clip', type: 'CLIP', link: 1 },
    { name: 'vae', type: 'VAE', link: 2 },
    { name: 'audio_vae', type: 'VAE', link: 3 },
    { name: 'images.image1', type: 'IMAGE', link: 10 },
    { name: 'images.image2', type: 'IMAGE', link: null },
    { name: 'audios.audio1', type: 'AUDIO', link: null },
    { name: 'still_recipe', type: 'H3C_STILL_RECIPE', link: 11 },
    { name: 'story', type: 'H3C_STORY', link: null },
    { name: 'text_generator', type: 'STRING', link: 12 },
    { name: 'trigger_words', type: 'STRING', link: 13 },
  ]);

  const result = syncOptionalSockets(node);
  assert.equal(result.collapsed, 2);
  assert.deepEqual(
    node.inputs.map((i) => i.name),
    ['clip', 'vae', 'audio_vae', 'images.image1', 'images.image2', 'still_recipe', 'text_generator', 'trigger_words']
  );
  assert.equal(node.inputs.find((i) => i.name === 'still_recipe').link, 11);
  assert.equal(node.inputs.find((i) => i.name === 'text_generator').link, 12);
  assert.equal(node.inputs.find((i) => i.name === 'trigger_words').link, 13);
});

test('resolveTriggerWords reports unwired, static primitive, bypassed, muted, last-rendered, and runtime-only states', () => {
  const nodesById = new Map();
  const links = new Map();
  const graph = {
    links,
    getNodeById: (id) => nodesById.get(id) ?? null,
  };

  // Unwired
  const timeline = { graph, inputs: [{ name: 'trigger_words', type: 'STRING', link: null }] };
  assert.deepEqual(resolveTriggerWords(timeline), { wired: false, sourceTitle: '', tokens: '', tokensSource: null });

  // Wired to static PrimitiveString
  nodesById.set(10, {
    id: 10,
    title: 'Trigger Words',
    comfyClass: 'PrimitiveString',
    outputs: [{ name: 'STRING', type: 'STRING' }],
    widgets: [{ name: 'value', value: 'watercolor_fx, ink_outline' }],
    inputs: [],
  });
  links.set(100, { origin_id: 10, origin_slot: 0 });
  timeline.inputs[0].link = 100;
  assert.deepEqual(resolveTriggerWords(timeline), {
    wired: true,
    sourceTitle: 'Trigger Words',
    tokens: 'watercolor_fx, ink_outline',
    tokensSource: 'static',
  });

  // Bypassed passthrough node forwards to static PrimitiveString
  nodesById.set(11, {
    id: 11,
    title: 'Bypassed Toggle',
    mode: 4,
    inputs: [{ name: 'text', type: 'STRING', link: 100 }],
    outputs: [{ name: 'filtered_trigger_words', type: 'STRING' }],
  });
  links.set(101, { origin_id: 11, origin_slot: 0 });
  timeline.inputs[0].link = 101;
  assert.deepEqual(resolveTriggerWords(timeline), {
    wired: true,
    sourceTitle: 'Trigger Words',
    tokens: 'watercolor_fx, ink_outline',
    tokensSource: 'static',
  });

  // Muted upstream node reports unwired
  nodesById.set(12, { id: 12, title: 'Muted Lora', mode: 2, outputs: [{ name: 'trigger_words', type: 'STRING' }] });
  links.set(102, { origin_id: 12, origin_slot: 0 });
  timeline.inputs[0].link = 102;
  assert.deepEqual(resolveTriggerWords(timeline), { wired: false, sourceTitle: '', tokens: '', tokensSource: null });

  // Runtime-only Lora Loader (does not read unrelated lora_name widget)
  nodesById.set(13, {
    id: 13,
    title: 'Lora Loader (LoraManager)',
    comfyClass: 'Lora Loader (LoraManager)',
    outputs: [{ name: 'trigger_words', type: 'STRING' }],
    widgets: [{ name: 'lora_name', value: 'watercolor.safetensors' }],
    inputs: [],
  });
  links.set(103, { origin_id: 13, origin_slot: 0 });
  timeline.inputs[0].link = 103;
  assert.deepEqual(resolveTriggerWords(timeline), {
    wired: true,
    sourceTitle: 'Lora Loader (LoraManager)',
    tokens: '',
    tokensSource: 'runtime',
  });

  // Falls back to last-rendered settings.trigger_words from status
  const status = {
    boxes: [
      { id: 'b1', trigger_words: 'watercolor_fx, ink_outline' },
      { id: 'b2', trigger_words: 'oil_paint' },
    ],
  };
  assert.deepEqual(resolveTriggerWords(timeline, { status, boxId: 'b2' }), {
    wired: true,
    sourceTitle: 'Lora Loader (LoraManager)',
    tokens: 'oil_paint',
    tokensSource: 'last_rendered',
  });
});

test('formatTriggerWordsNotice formats hidden, static, last-rendered, and runtime notices', () => {
  assert.equal(formatTriggerWordsNotice(null).visible, false);
  assert.equal(formatTriggerWordsNotice({ wired: false }).visible, false);

  const staticFmt = formatTriggerWordsNotice({
    wired: true,
    sourceTitle: 'Lora Loader (LoraManager)',
    tokens: 'watercolor_fx, ink_outline',
    tokensSource: 'static',
  });
  assert.equal(staticFmt.visible, true);
  assert.equal(staticFmt.lead, 'Wired from ');
  assert.equal(staticFmt.tokensPrefix, ': ');
  assert.equal(staticFmt.tokensSuffix, '');

  const lastFmt = formatTriggerWordsNotice({
    wired: true,
    sourceTitle: 'Lora Loader (LoraManager)',
    tokens: 'watercolor_fx',
    tokensSource: 'last_rendered',
  });
  assert.equal(lastFmt.tokensPrefix, ' (last rendered: ');
  assert.equal(lastFmt.tokensSuffix, ')');

  const runtimeFmt = formatTriggerWordsNotice({
    wired: true,
    sourceTitle: '',
    tokens: '',
    tokensSource: 'runtime',
  });
  assert.equal(runtimeFmt.lead, 'Wired on node');
  assert.equal(runtimeFmt.tokensPrefix, '');
});
