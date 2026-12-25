import test from 'node:test';
import assert from 'node:assert/strict';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import { videoClock } from '../../web/h3c_partial_video.mjs';
import { lockEligibility, timelineAudioParts } from '../../web/h3c_audio_windows.mjs';

const wav = { type: 'input', filename: 'voice.wav', subfolder: '' };
const audioClip = (extra = {}) => ({
  slot: 'audio1',
  file: wav,
  title: 'Voice',
  start: 0,
  source_start: 0,
  duration: 20,
  source_duration: 20,
  ...extra,
});

function makeTimeline(extra = {}, boxes = undefined) {
  return model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Cinematic night scene.',
    boxes: boxes ?? [
      { id: 'a', frames: 90, prompt: 'Neon bar.', seed: 1, cut: true, first: '', last: '' },
      { id: 'b', frames: 90, prompt: 'Warm kitchen.', seed: 2, cut: true, first: '', last: '' },
      { id: 'c', frames: 90, prompt: 'City rooftop.', seed: 3, cut: true, first: '', last: '' },
    ],
    ...extra,
  }));
}

test('Join Bridges constants, helpers, and insertBridge defaults match spec §5', () => {
  assert.equal(model.JOIN_BRIDGES_FEATURE, 'join-bridges-1');
  assert.deepEqual(model.FLF2VA_BRIDGE_PRESETS, [20, 37, 54, 71, 88]);
  assert.deepEqual(model.EDIT_BRIDGE_PRESETS, [12, 29, 46, 63, 80, 97, 114]);
  assert.deepEqual(model.BRIDGE_SEAM_MODES, ['auto', 'motion_blur', 'rack_focus', 'foreground_pass']);
  assert.deepEqual(model.BRIDGE_AUDIO_MODES, ['keep_original', 'regenerate']);

  const state = makeTimeline();
  const edit = model.insertBridge(state, 1, 'edit');
  assert.equal(edit.before, 'b');
  assert.equal(edit.mode, 'edit');
  assert.equal(edit.left, 14);
  assert.equal(edit.right, 15);
  assert.equal(edit.audio_mode, 'keep_original');
  assert.equal(edit.seam_mode, 'auto');
  assert.equal('frames' in edit, false);
  assert.equal(model.isEditBridge(edit), true);
  assert.equal(model.isFlf2vaBridge(edit), false);
  assert.equal(model.isZeroTimeBridge(edit), true);
  assert.equal(model.isReplacement(edit), false);

  const flf = model.insertBridge(state, 2, 'flf2va');
  assert.equal(flf.before, 'c');
  assert.equal(flf.mode, 'flf2va');
  assert.equal(flf.frames, 37);
  assert.equal(flf.seam_mode, 'auto');
  assert.equal('left' in flf, false);
  assert.equal('right' in flf, false);
  assert.equal('audio_mode' in flf, false);
  assert.equal(model.isFlf2vaBridge(flf), true);
  assert.equal(model.isEditBridge(flf), false);
  assert.equal(model.isZeroTimeBridge(flf), false);

  const ins = model.insertBridge(state, 1, 'insert');
  assert.deepEqual(Object.keys(ins).sort(), ['before', 'frames', 'prompt', 'seed']);
  assert.equal(ins.frames, 29);
  assert.equal(model.isZeroTimeBridge(ins), false);
});

test('setBridgeMode transitions cleanly across insert, flf2va, edit, and legacy replace', () => {
  const state = makeTimeline();
  model.insertBridge(state, 1, 'insert');
  state.bridges[0].camera = { movement_id: 'move-whip-pan', variant_id: 'whip-right', movement: 'Whip-pan', direction: 'right', speed: 'fast', amplitude: 'large' };
  state.bridges[0].bypass = true;

  const toFlf = model.setBridgeMode(state, 1, 'flf2va');
  assert.equal(toFlf.mode, 'flf2va');
  assert.equal(toFlf.frames, 29);
  assert.equal(toFlf.seam_mode, 'auto');
  assert.equal(toFlf.bypass, true);
  assert.equal(toFlf.camera.movement_id, 'move-whip-pan');
  assert.equal('audio_mode' in toFlf, false);

  toFlf.frames = 54;
  toFlf.seam_mode = 'motion_blur';
  const toEdit = model.setBridgeMode(state, 1, 'edit');
  assert.equal(toEdit.mode, 'edit');
  assert.equal(toEdit.left + toEdit.right, 54);
  assert.equal(toEdit.left, 27);
  assert.equal(toEdit.right, 27);
  assert.equal(toEdit.seam_mode, 'motion_blur');
  assert.equal(toEdit.audio_mode, 'keep_original');
  assert.equal(toEdit.bypass, true);
  assert.equal('frames' in toEdit, false);

  model.setEditCoverage(toEdit, 200, 190);
  assert.equal(toEdit.left + toEdit.right, 120);
  assert.equal(toEdit.left, 119);
  assert.equal(toEdit.right, 1);

  model.setEditCoverage(toEdit, 4, 0);
  assert.equal(toEdit.left + toEdit.right, 10);
  assert.equal(toEdit.left, 1);
  assert.equal(toEdit.right, 9);

  const toIns = model.setBridgeMode(state, 1, 'insert');
  assert.equal('mode' in toIns, false);
  assert.equal(toIns.frames, 12);
  assert.equal('left' in toIns, false);
  assert.equal('right' in toIns, false);
  assert.equal('seam_mode' in toIns, false);
  assert.equal('audio_mode' in toIns, false);
  assert.equal(toIns.camera.movement_id, 'move-whip-pan');
  assert.equal(toIns.bypass, true);

  // Legacy replace -> edit drops review/selected and keeps valid edit bounds
  const legacyState = makeTimeline({
    bridges: [{ before: 'b', mode: 'replace', left: 14, right: 15, seed: 9, prompt: 'Turn.', review: 'k1', selected: 'c1' }],
  });
  const migrated = model.setBridgeMode(legacyState, 1, 'edit');
  assert.equal(migrated.mode, 'edit');
  assert.equal(migrated.left, 14);
  assert.equal(migrated.right, 15);
  assert.equal(migrated.seam_mode, 'auto');
  assert.equal(migrated.audio_mode, 'keep_original');
  assert.equal('review' in migrated, false);
  assert.equal('selected' in migrated, false);
});

test('serialize emits join-bridges-1 only when needed and pure legacy insert omits it', () => {
  const legacy = makeTimeline({
    bridges: [{ before: 'b', frames: 29, seed: 4, prompt: 'Pan.' }],
  });
  const legacyOut = JSON.parse(model.serialize(legacy));
  assert.equal('requires' in legacyOut, false);
  assert.deepEqual(model.unknownFeatures(legacy), []);

  const flfState = makeTimeline();
  model.insertBridge(flfState, 1, 'flf2va');
  const flfOut = JSON.parse(model.serialize(flfState));
  assert.deepEqual(flfOut.requires, ['join-bridges-1']);
  assert.deepEqual(model.unknownFeatures(model.parseState(JSON.stringify(flfOut))), []);

  const editState = makeTimeline();
  model.insertBridge(editState, 1, 'edit');
  const editOut = JSON.parse(model.serialize(editState));
  assert.deepEqual(editOut.requires, ['join-bridges-1']);

  // Plain insert with bypass or camera also triggers join-bridges-1
  const bypassInsert = makeTimeline({
    bridges: [{ before: 'b', frames: 29, seed: 4, prompt: 'Pan.', bypass: true }],
  });
  assert.deepEqual(JSON.parse(model.serialize(bypassInsert)).requires, ['join-bridges-1']);

  model.removeBridge(editState, 1);
  assert.equal('requires' in JSON.parse(model.serialize(editState)), false);
});

test('insertedFrames, tracks.outputSpans, and videoClock return 0 delta for edit and bypassed bridges', () => {
  const state = makeTimeline({
    bridges: [
      { before: 'b', mode: 'edit', left: 18, right: 19, seed: 4, prompt: 'Whip.', seam_mode: 'motion_blur', audio_mode: 'keep_original' },
      { before: 'c', mode: 'flf2va', frames: 37, seed: 5, prompt: 'Crane.', seam_mode: 'auto' },
    ],
  });
  assert.equal(model.insertedFrames(state), 37);
  assert.equal(tracks.outputSpans(state).at(-1).outputEnd, 270 + 37);
  const clock = videoClock(state);
  assert.equal(clock.filter((row) => row[3] === 0).length, 1);
  assert.equal(clock.filter((row) => row[3] === 0)[0][1], 37);

  // Bypassing the flf2va bridge drops its output delta to 0
  state.bridges[1].bypass = true;
  assert.equal(model.insertedFrames(state), 0);
  assert.equal(tracks.outputSpans(state).at(-1).outputEnd, 270);
  assert.equal(videoClock(state).filter((row) => row[3] === 0).length, 0);

  // Kept on layered clips (unlike legacy replace)
  state.boxes[0].layers = [{ id: 'av1', seed: 1, prompt: 'Alt', first: '', last: '', previews: [], memory: 'off', memories: [], dialogue: 'cues' }];
  state.boxes[0].switch = { cuts: [{ at: 20, to: 'av1' }], fade: 6, sound: 'screen' };
  assert.deepEqual(model.keptBridges(state).map((b) => b.before), ['b', 'c']);
});

test('bridgeProblem enforces mode minimums, loop_to_start surviving frames, cross-bridge non-overlap, and camera/seam prompt rules', () => {
  // 1. flf2va allows >= 1 visible frame on each side (insert needs >= 5)
  const shortClips = makeTimeline({}, [
    { id: 'a', frames: 3, exact: true, prompt: 'Short A.', seed: 1, cut: true },
    { id: 'b', frames: 3, exact: true, prompt: 'Short B.', seed: 2, cut: true },
  ]);
  model.insertBridge(shortClips, 1, 'flf2va', { prompt: 'Whip across.' });
  assert.equal(model.bridgeProblem(shortClips, 1), '');
  model.setBridgeMode(shortClips, 1, 'insert');
  assert.match(model.bridgeProblem(shortClips, 1), /at least 5/);

  // 2. loop_to_start on final clip requires V_B - right >= 2 (Review Focus #2)
  const looped = makeTimeline({}, [
    { id: 'a', frames: 56, prompt: 'A.', seed: 1, cut: true },
    { id: 'b', frames: 20, exact: true, prompt: 'B.', seed: 2, cut: true, loop_to_start: true },
  ]);
  model.insertBridge(looped, 1, 'edit', { left: 18, right: 19, prompt: 'Whip.' });
  assert.match(model.bridgeProblem(looped, 1), /loop|surviving|20|2/i);
  model.setEditCoverage(looped.bridges[0], 36, 18); // right = 18 -> V_B - right = 2
  assert.equal(model.bridgeProblem(looped, 1), '');

  // 3. Adjacent edit+edit non-overlap on middle clip B, plus bypass decoupling
  const chained = makeTimeline({}, [
    { id: 'a', frames: 56, prompt: 'A.', seed: 1, cut: true },
    { id: 'b', frames: 37, exact: true, prompt: 'B.', seed: 2, cut: true },
    { id: 'c', frames: 56, prompt: 'C.', seed: 3, cut: true },
  ]);
  model.insertBridge(chained, 1, 'edit', { left: 18, right: 19, prompt: 'One.' });
  model.insertBridge(chained, 2, 'edit', { left: 18, right: 19, prompt: 'Two.' });
  assert.match(model.bridgeProblem(chained, 1), /overlap|surviving|frames/i);
  assert.match(model.bridgeProblem(chained, 2), /overlap|surviving|frames/i);
  // Bypassing bridge 2 frees middle clip B for bridge 1
  chained.bridges[1].bypass = true;
  assert.equal(model.bridgeProblem(chained, 1), '');
  // Expanding B to 38f lets both active edit bridges coexist (38 - 19 - 18 = 1)
  chained.bridges[1].bypass = false;
  chained.boxes[1].frames = 38;
  assert.equal(model.bridgeProblem(chained, 1), '');
  assert.equal(model.bridgeProblem(chained, 2), '');

  // 4. Adjacent edit + insert requires V_B - right_1 >= 5
  const editPlusInsert = makeTimeline({}, [
    { id: 'a', frames: 56, prompt: 'A.', seed: 1, cut: true },
    { id: 'b', frames: 23, exact: true, prompt: 'B.', seed: 2, cut: true },
    { id: 'c', frames: 56, prompt: 'C.', seed: 3, cut: true },
  ]);
  model.insertBridge(editPlusInsert, 1, 'edit', { left: 18, right: 19, prompt: 'One.' });
  model.insertBridge(editPlusInsert, 2, 'insert', { prompt: 'Two.' });
  assert.match(model.bridgeProblem(editPlusInsert, 2), /5/);
  editPlusInsert.boxes[1].frames = 24;
  assert.equal(model.bridgeProblem(editPlusInsert, 2), '');

  // 5. Auto-compiled prompt: empty prompt + empty shared prompt is valid if camera or non-auto seam_mode is set
  const noPrompt = makeTimeline({ prompt: '' });
  model.insertBridge(noPrompt, 1, 'edit', { left: 18, right: 19, prompt: '' });
  assert.notEqual(model.bridgeProblem(noPrompt, 1), '');
  noPrompt.bridges[0].camera = { movement_id: 'move-whip-pan', variant_id: 'whip-right', movement: 'Whip-pan' };
  assert.equal(model.bridgeProblem(noPrompt, 1), '');
  delete noPrompt.bridges[0].camera;
  noPrompt.bridges[0].seam_mode = 'motion_blur';
  assert.equal(model.bridgeProblem(noPrompt, 1), '');

  // 6. Locked audio clip does not cause edit bridge problem
  const withLocked = makeTimeline({ audio_clips: [audioClip({ locked: true, in_full_video: true })] });
  model.insertBridge(withLocked, 1, 'edit', { prompt: 'Smooth whip.' });
  assert.equal(model.bridgeProblem(withLocked, 1), '');

  // 7. timelineAudioParts & lockEligibility ignore edit and bypassed inserting bridges
  const audioTarget = audioClip({ in_full_video: true });
  const editAudioState = makeTimeline({
    audio_clips: [audioTarget],
    bridges: [
      { before: 'b', mode: 'edit', left: 18, right: 19, seed: 4, prompt: 'Whip.' },
      { before: 'c', mode: 'flf2va', frames: 37, seed: 5, prompt: 'Crane.', bypass: true },
    ],
  });
  const parts = timelineAudioParts(editAudioState);
  assert.deepEqual(parts.map((p) => p.frames), [90, 90, 90]);
  assert.equal(lockEligibility(editAudioState, audioTarget).ok, true);

  // 8. setEditCoverage invalid-total fallback matches 29f default (14/15 split)
  const br = { before: 'b', mode: 'edit' };
  model.setEditCoverage(br, Number.NaN, undefined);
  assert.equal(br.left, 14);
  assert.equal(br.right, 15);
});
