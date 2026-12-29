import test from 'node:test';
import assert from 'node:assert/strict';

import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';

test('clip retiming: visibleFrames and tracks.visibleLength match for speed, trim, and half-up rounding', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    boxes: [
      { id: 'b1', frames: 90, prompt: 'Action shot', speed: 0.5 },
      { id: 'b2', frames: 90, trim_in: 10, trim_out: 15, speed: 2.0, prompt: 'Half-up tie: 5 / 2 = 2.5 -> 3' },
      { id: 'b3', frames: 73, cut: true, speed: 1.5, reverse: true, audio_pitch_preserve: false, prompt: 'Reversed fast' },
    ],
  }));

  assert.equal(model.visibleFrames(state, 0), 180);
  assert.equal(tracks.visibleLength(state.boxes[0]), 180);

  // Half-up rounding parity: 5 / 2.0 = 2.5 -> Math.floor(2.5 + 0.5) = 3
  assert.equal(model.visibleFrames(state, 1), 3);
  assert.equal(tracks.visibleLength(state.boxes[1]), 3);

  // 73 / 1.5 = 48.6667 -> 49
  assert.equal(model.visibleFrames(state, 2), 49);
  assert.equal(tracks.visibleLength(state.boxes[2]), 49);
  assert.equal(model.clipReverse(state.boxes[2]), true);
  assert.equal(model.clipAudioPitchPreserve(state.boxes[2]), false);
});

test('clip retiming: freeze clips ignore speed and reverse and refuse setClipRetime', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    boxes: [
      {
        id: 'b1',
        frames: 90,
        prompt: 'Held',
        freeze: { source_take: '2026-01-01T00:00:00', source_frame: 10, frames: 48 },
        speed: 0.5,
        reverse: true,
      },
    ],
  }));

  assert.equal(model.clipSpeed(state.boxes[0]), 1);
  assert.equal(model.clipReverse(state.boxes[0]), false);
  assert.equal(model.isClipRetimed(state.boxes[0]), false);
  assert.equal(model.visibleFrames(state, 0), 48);
  assert.equal(tracks.visibleLength(state.boxes[0]), 48);
  assert.equal(model.setClipRetime(state, 0, { speed: 2.0 }), null);
});

test('clip retiming: setClipRetime clamps speed, omits defaults on serialize, and manages clip-edits-1', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    boxes: [{ id: 'b1', frames: 73, prompt: 'Shot' }],
  }));

  assert.equal(model.hasClipEdits(state), false);
  assert.equal(model.formatRetimeBadge(state.boxes[0]), '');

  const slow = model.setClipRetime(state, 0, { speed: 0.1, reverse: true, audio_pitch_preserve: false });
  assert.equal(slow.speed, 0.25);
  assert.equal(slow.reverse, true);
  assert.equal(slow.audio_pitch_preserve, false);
  assert.equal(slow.visible_frames, 292);
  assert.equal(model.hasClipEdits(state), true);
  assert.equal(model.hasRenderableClipEdits(state, 0), true);
  assert.equal(model.formatRetimeBadge(state.boxes[0]), '↺ 0.25×');
  assert.ok(model.requiredFeatures(state).includes(model.CLIP_EDITS_FEATURE));

  const saved = JSON.parse(model.serialize(state));
  assert.equal(saved.boxes[0].speed, 0.25);
  assert.equal(saved.boxes[0].reverse, true);
  assert.equal(saved.boxes[0].audio_pitch_preserve, false);
  assert.ok(saved.requires.includes('clip-edits-1'));

  // Resetting removes all retiming fields and drops clip-edits-1
  model.setClipRetime(state, 0, { reset: true });
  const cleared = JSON.parse(model.serialize(state));
  assert.equal('speed' in cleared.boxes[0], false);
  assert.equal('reverse' in cleared.boxes[0], false);
  assert.equal('audio_pitch_preserve' in cleared.boxes[0], false);
  assert.equal(model.hasClipEdits(state), false);
});
