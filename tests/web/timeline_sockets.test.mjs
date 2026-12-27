import test from 'node:test';
import assert from 'node:assert/strict';
import {
  hasCollapsedOptionalSockets,
  isOptionalCanvasSocket,
  optionalSocketsExpanded,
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
  ]);

  const collapsed = syncOptionalSockets(node);
  assert.equal(collapsed.collapsed, 8);
  assert.equal(hasCollapsedOptionalSockets(node), true);
  assert.equal(optionalSocketsExpanded(node), false);
  assert.deepEqual(
    node.inputs.map((i) => i.name),
    ['clip', 'vae', 'audio_vae', 'negative']
  );

  const restored = setOptionalSocketsExpanded(node, true);
  assert.equal(restored.restored, 8);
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
  ]);

  const result = syncOptionalSockets(node);
  assert.equal(result.collapsed, 2);
  assert.deepEqual(
    node.inputs.map((i) => i.name),
    ['clip', 'vae', 'audio_vae', 'images.image1', 'images.image2', 'still_recipe', 'text_generator']
  );
  assert.equal(node.inputs.find((i) => i.name === 'still_recipe').link, 11);
  assert.equal(node.inputs.find((i) => i.name === 'text_generator').link, 12);
});
