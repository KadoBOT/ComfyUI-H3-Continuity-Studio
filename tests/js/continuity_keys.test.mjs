import { test } from 'node:test';
import assert from 'node:assert/strict';
import { parseState, serialize } from '../../web/h3c_timeline_model.mjs?v=9bb728a4abc9';

const boxes = [{id: 'a', frames: 124, prompt: 'p'}];

test('the Studio keeps context_noise, continuation_guide, audio_feather, audio_continuation and vae_calibrator_strength through an edit', () => {
  const saved = JSON.parse(serialize(parseState(JSON.stringify({version: 1, boxes, context_noise: true, continuation_guide: false, audio_feather: 4, audio_continuation: 'guide', vae_calibrator_strength: 0.5, video_slices: ['video1']}))));
  assert.deepEqual(saved.video_slices, ['video1']);
  assert.equal(saved.context_noise, true);
  assert.equal(saved.audio_feather, 4);
  assert.equal(saved.audio_continuation, 'guide');
  assert.equal(saved.vae_calibrator_strength, 0.5);
  assert.equal(saved.continuation_guide, false);
  const pinned = JSON.parse(serialize(parseState(JSON.stringify({version: 1, boxes, continuation_guide: 'auto'}))));
  assert.equal(pinned.continuation_guide, 'auto');
});

test('defaults are not written', () => {
  const saved = JSON.parse(serialize(parseState(JSON.stringify({version: 1, boxes, context_noise: false, continuation_guide: true, audio_feather: 0, audio_continuation: 'freeze', vae_calibrator_strength: 0}))));
  assert.equal('context_noise' in saved, false);
  assert.equal('continuation_guide' in saved, false);
  assert.equal('audio_feather' in saved, false);
  assert.equal('audio_continuation' in saved, false);
  assert.equal('vae_calibrator_strength' in saved, false);
});
