import test from 'node:test';
import assert from 'node:assert/strict';
import * as model from '../../web/h3c_timeline_model.mjs';
import { videoClock } from '../../web/h3c_partial_video.mjs';
import { EditHistory } from '../../web/h3c_history.mjs';

function makeTimeline(extra = {}) {
  return model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Cinematic night scene.',
    boxes: [
      { id: 'a', frames: 90, prompt: 'Neon bar.', seed: 1, cut: true, first: '', last: '' },
      { id: 'b', frames: 90, prompt: 'Warm kitchen.', seed: 2, cut: true, first: '', last: '' },
      { id: 'c', frames: 90, prompt: 'City rooftop.', seed: 3, cut: false, first: '', last: '' },
    ],
    ...extra,
  }));
}

test('cut_transitions parse, serialize, clamp bounds, and toggle cut-transitions-1 requires', () => {
  assert.equal(model.CUT_TRANSITIONS_FEATURE, 'cut-transitions-1');
  const state = makeTimeline();
  assert.equal(model.requiredFeatures(state).includes('cut-transitions-1'), false);

  const entry = model.setCutTransition(state, 1, {
    type: 'wipe',
    frames: 200, // clamped to 72
    direction: 'right',
    audio_offset: -100, // clamped to -72
    audio_crossfade: 99, // clamped to 72
  });
  assert.equal(entry.before, 'b');
  assert.equal(entry.type, 'wipe');
  assert.equal(entry.frames, 72);
  assert.equal(entry.direction, 'right');
  assert.equal(entry.audio_offset, -72);
  assert.equal(entry.audio_crossfade, 72);
  assert.equal(model.isCutTransitionVisualActive(entry), true);
  assert.equal(model.isCutTransitionAudioActive(entry), true);
  assert.equal(model.cutTransitionBadgeLabel(entry), 'Wipe right 72f · J -72f · XF 72f');

  const req = model.requiredFeatures(state);
  assert.equal(req.includes('cut-transitions-1'), true);

  const raw = model.serialize(state);
  const parsed = JSON.parse(raw);
  assert.equal(parsed.requires.includes('cut-transitions-1'), true);
  assert.equal(parsed.cut_transitions.length, 1);
  assert.equal(parsed.cut_transitions[0].before, 'b');
  assert.equal('cut_transitions' in parsed.boxes[1], false);

  // Round-trip parseState
  const roundTripped = model.parseState(raw);
  assert.deepEqual(model.cutTransitionOf(roundTripped, 1), entry);

  // Removing clears requires flag
  model.removeCutTransition(state, 1);
  assert.equal(model.cutTransitionOf(state, 1), null);
  assert.equal(model.requiredFeatures(state).includes('cut-transitions-1'), false);
});

test('cut transitions preserve videoClock exact timing (zero-time invariant)', () => {
  const base = makeTimeline();
  const baseClock = videoClock(base, null);
  model.setCutTransition(base, 1, {
    type: 'cross_dissolve',
    frames: 36,
    audio_offset: -12,
    audio_crossfade: 6,
  });
  const afterClock = videoClock(base, null);
  assert.deepEqual(afterClock, baseClock);
});

test('cutTransitionProblem flags active AI bridge conflict and clears on bypass or audio-only', () => {
  const state = makeTimeline();
  model.insertBridge(state, 1, 'edit');
  model.setCutTransition(state, 1, { type: 'cross_dissolve', frames: 24 });

  const problem = model.cutTransitionProblem(state, 1);
  assert.ok(problem);
  assert.match(problem, /active AI bridge/i);

  // Bypassing bridge clears conflict
  state.bridges[0].bypass = true;
  assert.equal(model.cutTransitionProblem(state, 1), '');

  // Un-bypassing bridge, then bypassing cut transition also clears conflict
  state.bridges[0].bypass = false;
  state.cut_transitions[0].bypass = true;
  assert.equal(model.cutTransitionProblem(state, 1), '');

  // Audio-only J/L split with active bridge is allowed
  state.cut_transitions[0].bypass = false;
  state.cut_transitions[0].type = 'none';
  state.cut_transitions[0].frames = 0;
  state.cut_transitions[0].audio_offset = 12;
  assert.equal(model.cutTransitionProblem(state, 1), '');
  assert.equal(model.cutTransitionBadgeLabel(state.cut_transitions[0]), 'L +12f');
});

test('cut transitions survive EditHistory undo/redo cleanly', () => {
  const state = makeTimeline();
  const history = new EditHistory(JSON.parse(model.serialize(state)));

  model.setCutTransition(state, 1, { type: 'dip_to_black', frames: 18, audio_offset: -6 });
  history.record(JSON.parse(model.serialize(state)), 'Set cut transition');
  assert.equal(history.canUndo, true);

  const undone = model.parseState(JSON.stringify(history.jump(0)));
  assert.equal(model.cutTransitionOf(undone, 1), null);
  assert.equal(model.requiredFeatures(undone).includes('cut-transitions-1'), false);

  const redone = model.parseState(JSON.stringify(history.jump(1)));
  const ct = model.cutTransitionOf(redone, 1);
  assert.ok(ct);
  assert.equal(ct.type, 'dip_to_black');
  assert.equal(ct.frames, 18);
  assert.equal(ct.audio_offset, -6);
});
