import test from 'node:test';
import assert from 'node:assert/strict';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import * as partialVideo from '../../web/h3c_partial_video.mjs';
import * as dialogue from '../../web/h3c_dialogue.mjs';
import * as audioWindows from '../../web/h3c_audio_windows.mjs';
import * as promptShots from '../../web/h3c_prompt_shots.mjs';
import { EditHistory } from '../../web/h3c_history.mjs';
import { Studio } from '../../web/h3c_studio.mjs';

const makeDoc = (boxes, extra = {}) => JSON.stringify({
  version: 1,
  prompt: 'Shared prompt.',
  boxes,
  ...extra,
});

const trackedDoc = (boxes, extra = {}) => makeDoc(boxes, {
  requires: [tracks.FEATURE],
  tracks: [{ id: 'v1', type: 'video', name: 'Video 1' }],
  ...extra,
});

test('CLIP_EDITS_FEATURE is in OWN_FEATURES and requiredFeatures emits it for every clip-edits-1 field', () => {
  assert.equal(model.CLIP_EDITS_FEATURE, 'clip-edits-1');
  assert.ok(model.OWN_FEATURES.includes('clip-edits-1'));

  const base = model.parseState(makeDoc([
    { id: 'a', frames: 124, cut: true, prompt: 'Base.', seed: 1 },
  ]));
  assert.deepEqual(model.requiredFeatures(base), []);
  assert.deepEqual(model.unknownFeatures(model.parseState(makeDoc(
    [{ id: 'a', frames: 124, cut: true, prompt: 'Base.', seed: 1 }],
    { requires: ['clip-edits-1'] },
  ))), []);

  // 1. trim_in > 0
  const sTrimIn = structuredClone(base);
  sTrimIn.boxes[0].trim_in = 12;
  assert.ok(model.requiredFeatures(sTrimIn).includes('clip-edits-1'));

  // 2. trim_out != null
  const sTrimOut = structuredClone(base);
  sTrimOut.boxes[0].trim_out = 90;
  assert.ok(model.requiredFeatures(sTrimOut).includes('clip-edits-1'));

  // 3. source_take != null
  const sSource = structuredClone(base);
  sSource.boxes[0].source_take = '2026-11-30T01:00:00';
  assert.ok(model.requiredFeatures(sSource).includes('clip-edits-1'));

  // 4. freeze != null
  const sFreeze = structuredClone(base);
  sFreeze.boxes[0].freeze = { source_take: '2026-11-30T01:00:00', source_frame: 10, frames: 24 };
  assert.ok(model.requiredFeatures(sFreeze).includes('clip-edits-1'));

  // 5. patches.length > 0
  const sPatch = structuredClone(base);
  model.addPatch(sPatch, 0, { kind: 'ai_chunk', in_frame: 20, out_frame: 60, prompt: 'Fix @chunk' });
  assert.ok(model.requiredFeatures(sPatch).includes('clip-edits-1'));

  // 6. markers.length > 0
  const sMarker = structuredClone(base);
  model.addMarker(sMarker, 48, 'Beat 1');
  assert.ok(model.requiredFeatures(sMarker).includes('clip-edits-1'));
});

test('parseState and serialize round-trip all clip-edits-1 and M2 patch fields while stripping active_take', () => {
  const raw = makeDoc([
    {
      id: 'b1',
      frames: 124,
      cut: true,
      prompt: 'Kitchen.',
      seed: 42,
      trim_in: 10,
      trim_out: 110,
      source_take: '2026-11-30T01:00:00',
      source_box: 'b0',
      patches: [
        {
          id: 'p_ai',
          kind: 'ai_chunk',
          in_frame: 20,
          out_frame: 60,
          snapped_start: 22,
          snapped_end: 68,
          exit_mode: 'keep_ending',
          prompt: 'Red sweater from @chunk.',
          ai_history: [{ role: 'user', text: 'Red sweater' }],
          audio_mode: 'preserve_source',
          ref_mode: 'video_ref',
          fade_in: 0,
          fade_out: 4,
          bypass: false,
          seed: 12345,
          seed_mode: 'fixed',
          active_take: 'MUST_BE_STRIPPED',
        },
        {
          id: 'p_audio',
          kind: 'audio_patch',
          in_frame: 60,
          out_frame: 80,
          audio_mode: 'duck',
          gain_db: -12,
          bypass: false,
          active_take: 'STRIP_ME_TOO',
        },
        {
          id: 'p_kf',
          kind: 'keyframe_chunk',
          in_frame: 80,
          out_frame: 108,
          guide_frame: 92,
          guide_image: { filename: 'fix_92.png', subfolder: 'h3_previews', type: 'output' },
          bypass: false,
        },
      ],
    },
    {
      id: 'b2',
      frames: 24,
      exact: true,
      cut: true,
      prompt: 'Hold.',
      seed: 99,
      freeze: { source_take: '2026-11-30T01:00:00', source_frame: 50, frames: 24 },
    },
  ], {
    requires: ['clip-edits-1'],
    markers: [{ id: 'm_1', frame: 36, label: 'Hook', color: '#E0605A' }],
  });

  const parsed = model.parseState(raw);
  assert.equal(parsed.boxes[0].trim_in, 10);
  assert.equal(parsed.boxes[0].trim_out, 110);
  assert.equal(parsed.boxes[0].source_take, '2026-11-30T01:00:00');
  assert.equal(parsed.boxes[0].source_box, 'b0');
  assert.deepEqual(parsed.boxes[1].freeze, { source_take: '2026-11-30T01:00:00', source_frame: 50, frames: 24 });
  assert.deepEqual(parsed.markers, [{ id: 'm_1', frame: 36, label: 'Hook', color: '#E0605A' }]);

  const [pAi, pAudio, pKf] = parsed.boxes[0].patches;
  assert.equal('active_take' in pAi, false);
  assert.equal('active_take' in pAudio, false);
  assert.equal(pAi.audio_mode, 'keep_original');
  assert.equal(pAudio.gain_db, -12);
  assert.equal(pKf.guide_frame, 92);
  assert.deepEqual(pKf.keyframe_image, { filename: 'fix_92.png', subfolder: 'h3_previews', type: 'output' });

  // Re-inject active_take in memory to confirm serialize strips it too
  parsed.boxes[0].patches[0].active_take = 'SHOULD_NEVER_SERIALIZE';
  const serialized = model.serialize(parsed);
  const rawOut = JSON.parse(serialized);
  assert.ok(rawOut.requires.includes('clip-edits-1'));
  assert.equal('active_take' in rawOut.boxes[0].patches[0], false);

  const reparsed = model.parseState(serialized);
  assert.equal(reparsed.boxes[0].patches.length, 3);
  assert.equal(reparsed.boxes[0].patches[1].gain_db, -12);
  assert.equal(reparsed.boxes[0].patches[2].guide_frame, 92);
  assert.equal(reparsed.boxes[0].patches[2].keyframe_image.filename, 'fix_92.png');
  assert.deepEqual(reparsed.markers, parsed.markers);
});

test('trimClip in tracks mode advances box.start by delta trim_in (B3) and never mutates following cut (B2)', () => {
  const state = model.parseState(trackedDoc([
    { id: 'a', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'First.', seed: 1 },
    { id: 'b', track: 'v1', start: 124, frames: 68, cut: false, prompt: 'Continues.', seed: 2 },
  ]));

  // Left-trim 0 -> 24 advances box.start by +24, keeping right edge at 124
  model.trimClip(state, 0, { trim_in: 24 });
  assert.equal(state.boxes[0].trim_in, 24);
  assert.equal(state.boxes[0].trim_out, undefined);
  assert.equal(state.boxes[0].start, 24);
  assert.equal(model.visibleFrames(state, 0), 100);
  assert.equal(tracks.endFrame(state, 'a'), 124);
  assert.equal(state.boxes[0].frames, 124, 'trimClip must never mutate box.frames');
  assert.equal(state.boxes[1].cut, false, 'B2: must never mutate following clip cut');
  tracks.validate(state);

  // Right-trim to 100 keeps start at 24 and leaves following clip cut: false untouched
  model.trimClip(state, 0, { trim_out: 100 });
  assert.equal(state.boxes[0].start, 24);
  assert.equal(state.boxes[0].trim_out, 100);
  assert.equal(model.visibleFrames(state, 0), 76);
  assert.equal(tracks.endFrame(state, 'a'), 100);
  assert.equal(state.boxes[1].cut, false, 'B2: right-trim must never flip i+1.cut to true');
  tracks.validate(state);

  // Expanding left back to 0 restores start = 0 and removes trim_in
  model.trimClip(state, 0, { trim_in: 0 });
  assert.equal(state.boxes[0].start, 0);
  assert.equal(state.boxes[0].trim_in, undefined);
  assert.equal(model.visibleFrames(state, 0), 100);
});

test('slipClip keeps visible duration and start constant; slideSeam adjusts cut seam in lockstep', () => {
  const state = model.parseState(trackedDoc([
    { id: 'a', track: 'v1', start: 0, frames: 124, cut: true, trim_in: 10, trim_out: 80, prompt: 'A', seed: 1 },
    { id: 'b', track: 'v1', start: 70, frames: 124, cut: true, trim_in: 20, trim_out: 100, prompt: 'B', seed: 2 },
  ]));

  // Slip A by +15 frames: [10, 80) -> [25, 95), start stays 0, visible stays 70
  model.slipClip(state, 0, 15);
  assert.equal(state.boxes[0].trim_in, 25);
  assert.equal(state.boxes[0].trim_out, 95);
  assert.equal(state.boxes[0].start, 0);
  assert.equal(model.visibleFrames(state, 0), 70);

  // Slip clamps cleanly at 0 and rendered
  model.slipClip(state, 0, 200);
  assert.equal(state.boxes[0].trim_in, 54);
  assert.equal(state.boxes[0].trim_out, undefined); // 124 === rendered omitted
  assert.equal(model.visibleFrames(state, 0), 70);

  // Reset A to [10, 80) and slide seam (a, b) by +10 frames
  state.boxes[0].trim_in = 10;
  state.boxes[0].trim_out = 80;
  model.slideSeam(state, 0, 1, 10);
  assert.equal(state.boxes[0].trim_out, 90);
  assert.equal(state.boxes[1].trim_in, 30);
  assert.equal(state.boxes[1].start, 80);
  assert.equal(tracks.endFrame(state, 'a'), 80);
  assert.equal(tracks.endFrame(state, 'b'), 150);
  tracks.validate(state);

  // Slide seam left by -25 frames -> B.trim_in goes 30 -> 5, B.start goes 80 -> 55, A.trim_out goes 90 -> 65
  model.slideSeam(state, 0, 1, -25);
  assert.equal(state.boxes[0].trim_out, 65);
  assert.equal(state.boxes[1].trim_in, 5);
  assert.equal(state.boxes[1].start, 55);
  assert.equal(tracks.endFrame(state, 'a'), 55);
  assert.equal(tracks.endFrame(state, 'b'), 150);
  tracks.validate(state);
});

test('Review Focus #3: splitClipAt splits straddling patch pinning source_take and writes zero active_take', () => {
  const state = model.parseState(trackedDoc([
    { id: 'A', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'Woman in kitchen.', seed: 10 },
    { id: 'C', track: 'v1', start: 124, frames: 68, cut: false, prompt: 'Continuation.', seed: 20 },
  ]));
  const pBefore = model.addPatch(state, 0, { id: 'p_before', kind: 'ai_chunk', in_frame: 0, out_frame: 15, prompt: 'Early.' });
  const pStraddle = model.addPatch(state, 0, { id: 'p_mid', kind: 'ai_chunk', in_frame: 20, out_frame: 80, prompt: 'Mid @chunk.' });
  const pAfter = model.addPatch(state, 0, { id: 'p_after', kind: 'ai_chunk', in_frame: 90, out_frame: 115, prompt: 'Late.' });

  const history = new EditHistory(state);
  const res = model.splitClipAt(state, 0, 50, '2026-11-30T10:00:00', { [pStraddle]: '2026-11-30T10:05:00' });
  history.record(state, 'Split clip 1');

  assert.equal(state.boxes.length, 3);
  const [left, right, following] = state.boxes;
  assert.equal(left.id, 'A');
  assert.equal(left.trim_in, undefined);
  assert.equal(left.trim_out, 50);
  assert.equal(left.start, 0);
  assert.equal(model.visibleFrames(state, 0), 50);

  assert.equal(right.id, res.rightId);
  assert.equal(right.cut, true);
  assert.equal(right.frames, 124);
  assert.equal(right.trim_in, 50);
  assert.equal(right.source_take, '2026-11-30T10:00:00');
  assert.equal(right.source_box, 'A');
  assert.equal(right.track, 'v1');
  assert.equal(right.start, 50);
  assert.equal(model.visibleFrames(state, 1), 74);
  assert.equal(following.cut, false, 'B2: split must not mutate following clip cut');
  tracks.validate(state);

  // Patches on Left A: p_before [0,15) and cropped p_mid [20,50)
  assert.deepEqual(
    left.patches.map((p) => [p.id, p.in_frame, p.out_frame]),
    [[pBefore, 0, 15], [pStraddle, 20, 50]],
  );
  for (const p of left.patches) assert.equal('active_take' in p, false);

  // Patches on Right B: split copy [50,80) with source_take = patchCreated, plus p_after [90,115)
  const rightMid = right.patches.find((p) => p.in_frame === 50 && p.out_frame === 80);
  const rightLate = right.patches.find((p) => p.id === pAfter);
  assert.ok(rightMid, 'right half must carry [50, 80) split copy of straddling patch');
  assert.notEqual(rightMid.id, pStraddle, 'right split copy must get a distinct patch id');
  assert.equal(rightMid.source_take, '2026-11-30T10:05:00');
  assert.equal('active_take' in rightMid, false);
  assert.ok(rightLate);
  assert.equal(rightLate.in_frame, 90);
  assert.equal(rightLate.out_frame, 115);
  assert.equal('active_take' in rightLate, false);

  // Serialization preserves everything with zero active_take
  const round = model.parseState(model.serialize(state));
  assert.ok(round.requires.includes('clip-edits-1'));
  for (const box of round.boxes) {
    for (const p of box.patches ?? []) assert.equal('active_take' in p, false);
  }

  // Undo restores original unsplit single clip cleanly
  const undone = history.jump(0);
  assert.equal(undone.boxes.length, 2);
  assert.equal(undone.boxes[0].trim_out, undefined);
  assert.equal(undone.boxes[0].patches.find((p) => p.id === pStraddle).out_frame, 80);
});

test('branchFromFrame snaps to zero-VAE carry end, appends continuing clip, and optionally archives tail', () => {
  const state = model.parseState(trackedDoc([
    { id: 'a', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'Opening.', seed: 1 },
  ]));

  const res = model.branchFromFrame(state, 0, 60, 39, {
    archiveTail: true,
    activeTakeCreated: '2026-11-30T02:00:00',
  });
  // Fresh clip: nearest 17k + 5 <= 60 is 56
  assert.equal(res.branchFrame, 56);
  assert.equal(state.boxes[0].trim_out, 56);
  assert.equal(state.boxes.length, 3);
  assert.equal(state.boxes[1].cut, false);
  assert.equal(state.boxes[1].start, 56);
  assert.equal(state.boxes[2].cut, true);
  assert.equal(state.boxes[2].trim_in, 56);
  assert.equal(state.boxes[2].source_take, '2026-11-30T02:00:00');
  assert.equal(state.boxes[2].source_box, 'a');
  tracks.validate(state);

  // Continuing clip (saved context=39): clip-local 40 -> saved-run 79 -> snaps down to 73 (17*4+5) -> clip-local 34!
  const seq = model.parseState(makeDoc([
    { id: 'b1', frames: 124, cut: true, prompt: 'First.', seed: 1 },
    { id: 'b2', frames: 119, cut: false, prompt: 'Second.', seed: 2 },
  ]));
  const contRes = model.branchFromFrame(seq, 1, 40, 39, { archiveTail: false });
  assert.equal(contRes.branchFrame, 34);
  assert.equal(seq.boxes[1].trim_out, 34);
  assert.equal(seq.boxes[2].cut, false);
});

test('insertFreezeFrame splits mid-clip and inserts a CPU freeze hold clip without overlap', () => {
  const state = model.parseState(trackedDoc([
    { id: 'a', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'Action.', seed: 1 },
    { id: 'b', track: 'v1', start: 124, frames: 68, cut: true, prompt: 'Next.', seed: 2 },
  ]));

  const res = model.insertFreezeFrame(state, 0, 50, '2026-11-30T03:00:00', 24);
  assert.equal(state.boxes.length, 4);
  assert.equal(state.boxes[0].trim_out, 50);
  assert.equal(state.boxes[0].start, 0);
  const freeze = state.boxes[res.freezeIndex];
  assert.equal(res.freezeIndex, 1);
  assert.deepEqual(freeze.freeze, { source_take: '2026-11-30T03:00:00', source_frame: 50, frames: 24 });
  assert.equal(freeze.start, 50);
  assert.equal(model.visibleFrames(state, 1), 24);
  // Right half shifted right by +24
  assert.equal(state.boxes[2].trim_in, 50);
  assert.equal(state.boxes[2].source_take, '2026-11-30T03:00:00');
  assert.equal(state.boxes[2].start, 74);
  // Following clip shifted right by +24
  assert.equal(state.boxes[3].start, 148);
  tracks.validate(state);
});

test('patch CRUD enforces non-overlapping active invariant and togglePatchBypass auto-bypasses overlapping active patches', () => {
  const state = model.parseState(makeDoc([
    { id: 'a', frames: 124, cut: true, prompt: 'Scene.', seed: 1 },
  ]));

  const p1 = model.addPatch(state, 0, { kind: 'ai_chunk', in_frame: 20, out_frame: 60, prompt: 'First.' });
  const p3 = model.addPatch(state, 0, { kind: 'ai_chunk', in_frame: 60, out_frame: 100, prompt: 'Touching.' });
  assert.equal(state.boxes[0].patches[0].audio_mode, 'keep_original');
  assert.equal(state.boxes[0].patches[0].fade_out, 4);

  // Overlapping active add throws without bypassOverlapping
  assert.throws(
    () => model.addPatch(state, 0, { kind: 'ai_chunk', in_frame: 40, out_frame: 70, prompt: 'Overlap.' }),
    /overlap/i,
  );

  // Adding with bypass: true is allowed even when overlapping p1 and p3
  const p2 = model.addPatch(state, 0, {
    kind: 'take', in_frame: 40, out_frame: 70, source_take: '2026-11-30T04:00:00', bypass: true,
  });
  assert.equal(state.boxes[0].patches.find((p) => p.id === p2).bypass, true);

  // Un-bypassing p2 automatically sets bypass: true on overlapping active patches p1 and p3!
  const toggled = model.togglePatchBypass(state, 0, p2);
  assert.equal(toggled.bypass, false);
  assert.deepEqual(new Set(toggled.autoBypassed), new Set([p1, p3]));
  assert.equal(state.boxes[0].patches.find((p) => p.id === p1).bypass, true);
  assert.equal(state.boxes[0].patches.find((p) => p.id === p2).bypass, false);
  assert.equal(state.boxes[0].patches.find((p) => p.id === p3).bypass, true);

  // Adding with bypassOverlapping: true auto-bypasses p2
  const p4 = model.addPatch(state, 0, {
    kind: 'ai_chunk', in_frame: 50, out_frame: 65, prompt: 'Override.', bypassOverlapping: true,
  });
  assert.equal(state.boxes[0].patches.find((p) => p.id === p2).bypass, true);
  assert.equal(state.boxes[0].patches.find((p) => p.id === p4).bypass, false);

  // updatePatch updates prompt & fade cleanly without active_take
  model.updatePatch(state, 0, p4, { prompt: 'Updated @chunk.', fade_out: 6, active_take: 'DROP' });
  const updated = state.boxes[0].patches.find((p) => p.id === p4);
  assert.equal(updated.prompt, 'Updated @chunk.');
  assert.equal(updated.fade_out, 6);
  assert.equal('active_take' in updated, false);

  // removePatch cleans up empty patches array
  for (const id of [p1, p2, p3, p4]) assert.equal(model.removePatch(state, 0, id), true);
  assert.equal(state.boxes[0].patches, undefined);
  assert.deepEqual(model.requiredFeatures(state), []);
});

test('separate video and audio channel non-overlap across addPatch, updatePatch, and togglePatchBypass', () => {
  // Channel classification across kinds & audio_modes
  assert.deepEqual(model.patchChannels({ kind: 'ai_chunk' }), { video: true, audio: false });
  assert.deepEqual(model.patchChannels({ kind: 'ai_chunk', audio_mode: 'preserve_source' }), { video: true, audio: false });
  assert.deepEqual(model.patchChannels({ kind: 'ai_chunk', audio_mode: 'regenerate' }), { video: true, audio: true });
  assert.deepEqual(model.patchChannels({ kind: 'keyframe_chunk' }), { video: true, audio: false });
  assert.deepEqual(model.patchChannels({ kind: 'keyframe_chunk', audio_mode: 'regenerate' }), { video: true, audio: true });
  assert.deepEqual(model.patchChannels({ kind: 'take' }), { video: true, audio: true });
  assert.deepEqual(model.patchChannels({ kind: 'take', audio_mode: 'keep_original' }), { video: true, audio: false });
  assert.deepEqual(model.patchChannels({ kind: 'audio_patch', audio_mode: 'mute' }), { video: false, audio: true });
  assert.deepEqual(model.patchChannels({ kind: 'audio_patch', audio_mode: 'duck' }), { video: false, audio: true });
  assert.deepEqual(model.patchChannels({ kind: 'audio_patch', audio_mode: 'ai_audio_only' }), { video: false, audio: true });

  const state = model.parseState(makeDoc([
    { id: 'a', frames: 124, cut: true, prompt: 'Scene.', seed: 1 },
  ]));

  // Active ai_chunk (keep_original) + overlapping active audio_patch coexist
  const v1 = model.addPatch(state, 0, { kind: 'ai_chunk', in_frame: 20, out_frame: 60, prompt: 'Visual.' });
  const a1 = model.addPatch(state, 0, { kind: 'audio_patch', in_frame: 20, out_frame: 60, audio_mode: 'duck', gain_db: -12 });
  assert.equal(state.boxes[0].patches.find((p) => p.id === v1).bypass, false);
  assert.equal(state.boxes[0].patches.find((p) => p.id === a1).bypass, false);

  // Adding a second overlapping visual patch with bypassOverlapping: true bypasses ONLY v1, leaving a1 active
  const v2 = model.addPatch(state, 0, {
    kind: 'keyframe_chunk', in_frame: 30, out_frame: 50, prompt: 'Keyframe.', bypassOverlapping: true,
  });
  assert.equal(state.boxes[0].patches.find((p) => p.id === v1).bypass, true);
  assert.equal(state.boxes[0].patches.find((p) => p.id === v2).bypass, false);
  assert.equal(state.boxes[0].patches.find((p) => p.id === a1).bypass, false);

  // Un-bypassing v1 auto-bypasses ONLY v2 (video channel), leaving a1 active!
  const unbypV1 = model.togglePatchBypass(state, 0, v1);
  assert.deepEqual(unbypV1.autoBypassed, [v2]);
  assert.equal(state.boxes[0].patches.find((p) => p.id === v1).bypass, false);
  assert.equal(state.boxes[0].patches.find((p) => p.id === v2).bypass, true);
  assert.equal(state.boxes[0].patches.find((p) => p.id === a1).bypass, false);

  // Switching v1 to audio_mode='regenerate' throws clear audio channel conflict without bypassOverlapping
  assert.throws(
    () => model.updatePatch(state, 0, v1, { audio_mode: 'regenerate' }),
    /audio channel/i,
  );
  // Switching a1 kind to ai_chunk throws video channel conflict without bypassOverlapping
  assert.throws(
    () => model.updatePatch(state, 0, a1, { kind: 'ai_chunk' }),
    /video channel/i,
  );

  // Take with keep_original audio can coexist with audio_patch; take with default regenerate conflicts on audio
  const t1 = model.addPatch(state, 0, {
    kind: 'take', in_frame: 70, out_frame: 100, source_take: 'T0', audio_mode: 'keep_original',
  });
  const a2 = model.addPatch(state, 0, {
    kind: 'audio_patch', in_frame: 70, out_frame: 100, audio_mode: 'mute',
  });
  assert.equal(state.boxes[0].patches.find((p) => p.id === t1).bypass, false);
  assert.equal(state.boxes[0].patches.find((p) => p.id === a2).bypass, false);
  assert.throws(
    () => model.updatePatch(state, 0, t1, { audio_mode: 'regenerate' }),
    /audio channel/i,
  );
});

test('promotePatchToClip splits host clip cleanly into before/middle/after standalone clips', () => {
  const state = model.parseState(trackedDoc([
    { id: 'a', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'Base.', seed: 1 },
  ]));
  const pId = model.addPatch(state, 0, { kind: 'ai_chunk', in_frame: 39, out_frame: 85, prompt: 'Red sweater.' });

  const res = model.promotePatchToClip(state, 0, pId, 'BASE_T1', 'PATCH_T1');
  assert.equal(state.boxes.length, 3);
  assert.equal(res.promotedIndex, 1);
  // Before: [0, 39)
  assert.equal(state.boxes[0].id, 'a');
  assert.equal(state.boxes[0].start, 0);
  assert.equal(state.boxes[0].trim_out, 39);
  // Middle (promoted patch): [39, 85) with source_take = PATCH_T1
  assert.equal(state.boxes[1].start, 39);
  assert.equal(state.boxes[1].trim_in, 39);
  assert.equal(state.boxes[1].trim_out, 85);
  assert.equal(state.boxes[1].source_take, 'PATCH_T1');
  assert.equal(state.boxes[1].source_box, 'a');
  assert.equal(state.boxes[1].patches, undefined);
  // After: [85, 124) with source_take = BASE_T1
  assert.equal(state.boxes[2].start, 85);
  assert.equal(state.boxes[2].trim_in, 85);
  assert.equal(state.boxes[2].trim_out, undefined);
  assert.equal(state.boxes[2].source_take, 'BASE_T1');
  tracks.validate(state);
});

test('markers CRUD maintains sorted order, optional notes, and clip-edits-1 feature requirement', () => {
  const state = model.parseState(makeDoc([{ id: 'a', frames: 124, cut: true, prompt: 'A', seed: 1 }]));
  const m2 = model.addMarker(state, 96, 'End beat', model.DEFAULT_MARKER_COLOR, '  Hold lighting  ');
  const m1 = model.addMarker(state, 24, 'Intro', '#F0C674');
  assert.deepEqual(state.markers.map((m) => m.frame), [24, 96]);
  assert.equal(m2.color, '#4EA1F3');
  assert.equal(m2.notes, 'Hold lighting');
  assert.equal('notes' in m1, false, 'empty notes omitted for backward compatibility');
  assert.ok(model.requiredFeatures(state).includes('clip-edits-1'));

  model.updateMarker(state, m1.id, { frame: 110, label: 'Moved', notes: 'Cue music swell' });
  model.updateMarker(state, m2.id, { notes: '   ' });
  assert.deepEqual(state.markers.map((m) => [m.id, m.frame, m.label, m.notes ?? null]), [
    [m2.id, 96, 'End beat', null],
    [m1.id, 110, 'Moved', 'Cue music swell'],
  ]);
  assert.equal('notes' in m2, false, 'clearing notes removes the key');

  const roundTripped = model.parseState(model.serialize(state));
  assert.deepEqual(roundTripped.markers, state.markers);

  assert.equal(model.removeMarker(state, m1.id), true);
  assert.equal(model.removeMarker(state, m2.id), true);
  assert.equal(state.markers, undefined);
  assert.deepEqual(model.requiredFeatures(state), []);
});

test('classifyRangeSelection distinguishes single clip, adjacent seam (i, i+1), and multi-clip ranges', () => {
  const state = model.parseState(makeDoc([
    { id: 'a', frames: 124, cut: true, trim_in: 24, trim_out: 100, prompt: 'A', seed: 1 }, // visible 76: [0, 76)
    { id: 'b', frames: 68, cut: true, prompt: 'B', seed: 2 },                               // visible 68: [76, 144)
    { id: 'c', frames: 56, cut: true, prompt: 'C', seed: 3 },                               // visible 56: [144, 200)
  ]));

  // Inside single trimmed clip A: global [16, 56) -> local [40, 80)
  const clipSel = model.classifyRangeSelection(state, 16, 56);
  assert.equal(clipSel.kind, 'clip');
  assert.equal(clipSel.boxIndex, 0);
  assert.equal(clipSel.boxId, 'a');
  assert.equal(clipSel.localIn, 40);
  assert.equal(clipSel.localOut, 80);

  // Spanning adjacent clip 0 and clip 1 -> seam
  const seamSel = model.classifyRangeSelection(state, 60, 100);
  assert.equal(seamSel.kind, 'seam');
  assert.equal(seamSel.beforeIndex, 0);
  assert.equal(seamSel.afterIndex, 1);
  assert.equal(seamSel.seamFrame, 76);

  // Spanning 3 clips -> multi
  const multiSel = model.classifyRangeSelection(state, 10, 180);
  assert.equal(multiSel.kind, 'multi');
  assert.deepEqual(multiSel.indices, [0, 1, 2]);
});

test('computeSnappedPatchWindow matches h3_continuity/patches.py compute_window across all grid cases', () => {
  // 1. Fresh clip interior: 124f, ctx=0, [42, 82) -> edit [39, 85), ref [34, 90) (56f)
  const w1 = model.computeSnappedPatchWindow(124, 0, 42, 82, 'keep_ending', 39);
  assert.equal(w1.prefix_start_l, 0);
  assert.equal(w1.edit_start_l, 39);
  assert.equal(w1.edit_end_l, 85);
  assert.equal(w1.suffix_end_l, 124);
  assert.equal(w1.snapped_start, 39);
  assert.equal(w1.snapped_end, 85);
  assert.equal(w1.ref_start_l, 34);
  assert.equal(w1.ref_frames, 56);
  assert.equal(w1.has_prefix_pin, true);
  assert.equal(w1.has_suffix_pin, true);
  assert.equal(w1.is_full_clip, true);

  // 2. Continuing clip frame 0: 119f, ctx=39, [0, 20) -> prefix [0,39), edit [39,68), suffix [68,107), snapped [0, 29)
  const w2 = model.computeSnappedPatchWindow(119, 39, 0, 20, 'keep_ending', 39);
  assert.equal(w2.has_prefix_pin, true);
  assert.equal(w2.has_suffix_pin, true);
  assert.equal(w2.prefix_start_l, 0);
  assert.equal(w2.edit_start_l, 39);
  assert.equal(w2.edit_end_l, 68);
  assert.equal(w2.suffix_end_l, 107);
  assert.equal(w2.snapped_start, 0);
  assert.equal(w2.snapped_end, 29);

  // 3. Fresh near-start: drops prefix pin, aligns edit_end_l mod 17
  const w3 = model.computeSnappedPatchWindow(124, 0, 0, 20, 'keep_ending', 39);
  assert.equal(w3.has_prefix_pin, false);
  assert.equal(w3.has_suffix_pin, true);
  assert.equal(w3.edit_start_l, 0);
  assert.equal(w3.edit_end_l, 34);
  assert.equal(w3.snapped_start, 0);
  assert.equal(w3.snapped_end, 34);
  assert.equal(w3.ref_start_l, 0);
  assert.equal(w3.ref_frames, 39);

  // 4. Near-end drops suffix pin
  const w4 = model.computeSnappedPatchWindow(124, 0, 100, 121, 'keep_ending', 39);
  assert.equal(w4.has_prefix_pin, true);
  assert.equal(w4.has_suffix_pin, false);
  assert.equal(w4.edit_end_l, 124);
  assert.equal(w4.ref_start_l + w4.ref_frames, 124);

  // 5. continue_to_end drops suffix pin
  const w5 = model.computeSnappedPatchWindow(124, 0, 42, 82, 'continue_to_end', 39);
  assert.equal(w5.has_prefix_pin, true);
  assert.equal(w5.has_suffix_pin, false);
  assert.equal(w5.edit_start_l, 39);
  assert.equal(w5.edit_end_l, 124);
  assert.equal(w5.ref_start_l, 34);
  assert.equal(w5.ref_frames, 90);

  // 6. Long clip (>362f) windowed + carry-pin shrinking + overflow rejection
  const wLong = model.computeSnappedPatchWindow(498, 0, 100, 410, 'keep_ending', 39);
  assert.equal(wLong.is_full_clip, false);
  assert.equal(wLong.output_start_l, wLong.prefix_start_l);
  assert.equal(wLong.output_end_l, wLong.suffix_end_l);
  assert.ok(wLong.output_end_l - wLong.output_start_l <= 362);
  assert.equal(wLong.prefix_start_l % 17, 0);
  assert.throws(() => model.computeSnappedPatchWindow(498, 0, 20, 460, 'keep_ending', 39), /exceeds max_frames/);
});

test('tracks, partial_video clock, and Studio timelineFrameOf/seekTimeline map visibleFrames and trim_in accurately', () => {
  // Sequential mode with trimmed clip 1 (visible 76: [0, 76)) and clip 2 (visible 68: [76, 144))
  const seqState = model.parseState(makeDoc([
    { id: 'a', frames: 124, cut: true, trim_in: 24, trim_out: 100, prompt: 'A', seed: 1 },
    { id: 'b', frames: 68, cut: true, prompt: 'B', seed: 2 },
  ], {
    bridges: [{ before: 'b', frames: 29, seed: 7, prompt: 'Bridge.' }],
  }));

  assert.equal(tracks.startFrame(seqState, 'a'), 0);
  assert.equal(tracks.endFrame(seqState, 'a'), 76);
  assert.equal(tracks.startFrame(seqState, 'b'), 76);
  assert.equal(tracks.endFrame(seqState, 'b'), 144);
  assert.deepEqual(
    tracks.visibleSpans(seqState).map((s) => [s.start, s.end, s.id]),
    [[0, 76, 'a'], [76, 144, 'b']],
  );

  // videoClock reflects visibleFrames + insertion bridge hold at frame 76
  const clock = partialVideo.videoClock(seqState);
  assert.deepEqual(clock, [
    [0, 76, 0, 1],
    [76, 29, 76, 0],
    [105, 68, 76, 1],
  ]);
  assert.equal(partialVideo.timelineFrame(clock, 110 / 24), 81);
  assert.equal(partialVideo.videoSeconds(clock, 81), 110 / 24);

  // Studio timelineFrameOf / seekTimeline on raw untrimmed take (accounts for trim_in=24 and visible=76)
  const rawVideo = { currentTime: 48 / 24, dataset: { view: 'take', box: 'a' } };
  let playhead = null;
  let switchedTo = null;
  const mockStudio = Object.create(Studio.prototype);
  mockStudio.screen = {
    firstElementChild: rawVideo,
    querySelector: () => rawVideo,
  };
  mockStudio.setView = (v) => { switchedTo = v; };
  mockStudio.host = {
    editor: {
      state: seqState,
      videoClock: clock,
      fullLink: { hidden: true },
      setPlayhead: (f) => { playhead = f; },
    },
  };

  // Raw frame 48 - trim_in 24 = Timeline frame 24
  assert.equal(mockStudio.timelineFrameOf(rawVideo), 24);

  // Raw frame past trim_out (120) clamps to visible end (76)
  rawVideo.currentTime = 120 / 24;
  assert.equal(mockStudio.timelineFrameOf(rawVideo), 76);

  // Raw frame before trim_in (10) clamps to clip start (0)
  rawVideo.currentTime = 10 / 24;
  assert.equal(mockStudio.timelineFrameOf(rawVideo), 0);

  // seekTimeline(24) inside trimmed clip A seeks raw take to (24 + trim_in=24) / 24 = 2.0s
  mockStudio.seekTimeline(24);
  assert.equal(rawVideo.currentTime, 48 / 24);
  assert.equal(switchedTo, null);

  // seekTimeline(80) is past visible end 76 (even though < box.frames 124!), so does NOT seek rawVideo
  mockStudio.seekTimeline(80);
  assert.equal(rawVideo.currentTime, 48 / 24);
  assert.equal(playhead, 80);

  // Stacked (already trimmed) video uses offset 0 instead of adding trim_in twice
  const stackedVideo = { currentTime: 24 / 24, dataset: { view: 'take', box: 'a', stacked: '1' } };
  mockStudio.screen = { firstElementChild: stackedVideo, querySelector: () => stackedVideo };
  assert.equal(mockStudio.timelineFrameOf(stackedVideo), 24);
  mockStudio.seekTimeline(36);
  assert.equal(stackedVideo.currentTime, 36 / 24);
});

test('edge cases: unrendered split, branch tail patch id uniqueness, promote edge spans, and tracks classifyRangeSelection', () => {
  // 1. Unrendered clip split preserves total frames with exact flags
  const unrendered = model.parseState(trackedDoc([
    { id: 'u1', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'Draft.', seed: 1 },
  ]));
  model.splitClipAt(unrendered, 0, 60, null);
  assert.equal(unrendered.boxes.length, 2);
  assert.equal(unrendered.boxes[0].frames, 60);
  assert.equal(unrendered.boxes[0].exact, true);
  assert.equal(unrendered.boxes[1].frames, 64);
  assert.equal(unrendered.boxes[1].start, 60);
  assert.equal(unrendered.boxes[1].source_take, undefined);
  tracks.validate(unrendered);

  // 2. branchFromFrame with archiveTail deduplicates patch ids across kept clip and archived tail
  const branched = model.parseState(trackedDoc([
    { id: 'a', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'Scene.', seed: 1 },
  ]));
  const lateId = model.addPatch(branched, 0, { id: 'p_late', kind: 'ai_chunk', in_frame: 80, out_frame: 110, prompt: 'Late.' });
  model.branchFromFrame(branched, 0, 60, 39, {
    archiveTail: true,
    activeTakeCreated: 'T1',
    patchCreatedById: { [lateId]: 'P_LATE_TAKE' },
  });
  const tailPatch = branched.boxes[2].patches[0];
  assert.notEqual(tailPatch.id, lateId, 'archived tail patch must get distinct id from kept box patch');
  assert.equal(tailPatch.source_take, 'P_LATE_TAKE');
  assert.equal('active_take' in tailPatch, false);
  tracks.validate(branched);

  // 3. promotePatchToClip when patch starts at clip opening (no before) and when patch covers entire visible clip
  const leftEdge = model.parseState(trackedDoc([
    { id: 'a', track: 'v1', start: 0, frames: 124, cut: true, new_scene: true, prompt: 'Base.', seed: 1 },
  ]));
  const pStart = model.addPatch(leftEdge, 0, { kind: 'ai_chunk', in_frame: 0, out_frame: 50, prompt: 'Opening fix.' });
  const promotedStart = model.promotePatchToClip(leftEdge, 0, pStart, 'BASE_T1', 'OPEN_T1');
  assert.equal(promotedStart.promotedIndex, 0);
  assert.equal(leftEdge.boxes.length, 2);
  assert.equal(leftEdge.boxes[0].source_take, 'OPEN_T1');
  assert.equal(leftEdge.boxes[0].new_scene, true);
  assert.equal(leftEdge.boxes[0].start, 0);
  assert.equal(leftEdge.boxes[1].id, 'a');
  assert.equal(leftEdge.boxes[1].trim_in, 50);
  assert.equal(leftEdge.boxes[1].start, 50);
  tracks.validate(leftEdge);

  const fullCover = model.parseState(makeDoc([
    { id: 'a', frames: 124, cut: true, prompt: 'Base.', seed: 1 },
  ]));
  const pAll = model.addPatch(fullCover, 0, { kind: 'take', in_frame: 0, out_frame: 124, source_take: 'ALT_T2' });
  const promotedAll = model.promotePatchToClip(fullCover, 0, pAll, 'BASE_T1', null);
  assert.equal(fullCover.boxes.length, 1);
  assert.equal(promotedAll.promotedIndex, 0);
  assert.equal(fullCover.boxes[0].source_take, 'ALT_T2');
  assert.equal(fullCover.boxes[0].patches, undefined);

  // 4. classifyRangeSelection in tracks mode: gap returns multi, adjacent returns seam
  const gapped = model.parseState(trackedDoc([
    { id: 'a', track: 'v1', start: 0, frames: 56, cut: true, prompt: 'A', seed: 1 },
    { id: 'b', track: 'v1', start: 80, frames: 56, cut: true, prompt: 'B', seed: 2 },
  ]));
  const gapSel = model.classifyRangeSelection(gapped, 40, 95);
  assert.equal(gapSel.kind, 'multi');
  assert.deepEqual(gapSel.indices, [0, 1]);
});

test('Fix #1: continuing-clip (119f, cut:false) split, branch archive, freeze, and promote preserve exact length without +5 snap', () => {
  const validateVis = (s) => tracks.validate(s, (b, i) => model.visibleFrames(s, i));

  // 1a. splitClipAt on continuing 119f clip [124, 243) followed by C at 243
  const sSplit = model.parseState(trackedDoc([
    { id: 'A', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'A', seed: 1 },
    { id: 'B', track: 'v1', start: 124, frames: 119, cut: false, prompt: 'B', seed: 2 },
    { id: 'C', track: 'v1', start: 243, frames: 68, cut: true, prompt: 'C', seed: 3 },
  ]));
  model.splitClipAt(sSplit, 1, 50, 'TAKE_B');
  assert.equal(sSplit.boxes[2].cut, true);
  assert.equal(sSplit.boxes[2].exact, true);
  assert.equal(model.renderedFrames(sSplit, 2), 119);
  assert.equal(model.visibleFrames(sSplit, 2), 69);
  assert.equal(sSplit.boxes[2].start, 174);
  assert.equal(sSplit.boxes[2].start + model.visibleFrames(sSplit, 2), 243);
  validateVis(sSplit);

  // Chained split preserves root source_box = 'B' (Minor #4)
  model.splitClipAt(sSplit, 2, 80, null);
  assert.equal(sSplit.boxes[3].source_box, 'B');
  assert.equal(sSplit.boxes[3].exact, true);
  validateVis(sSplit);

  // 1b. branchFromFrame(..., { archiveTail: true }) on continuing 119f clip
  const sBranch = model.parseState(trackedDoc([
    { id: 'A', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'A', seed: 1 },
    { id: 'B', track: 'v1', start: 124, frames: 119, cut: false, prompt: 'B', seed: 2 },
    { id: 'C', track: 'v1', start: 243, frames: 68, cut: true, prompt: 'C', seed: 3 },
  ]));
  model.branchFromFrame(sBranch, 1, 40, 39, { archiveTail: true, activeTakeCreated: 'TAKE_B' });
  const tail = sBranch.boxes[3];
  assert.equal(tail.cut, true);
  assert.equal(tail.exact, true);
  assert.equal(model.renderedFrames(sBranch, 3), 119);
  assert.equal(model.visibleFrames(sBranch, 3), 85); // 119 - 34
  validateVis(sBranch);

  // 1c. insertFreezeFrame mid-clip on continuing 119f clip
  const sFreeze = model.parseState(trackedDoc([
    { id: 'A', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'A', seed: 1 },
    { id: 'B', track: 'v1', start: 124, frames: 119, cut: false, prompt: 'B', seed: 2 },
    { id: 'C', track: 'v1', start: 243, frames: 68, cut: true, prompt: 'C', seed: 3 },
  ]));
  model.insertFreezeFrame(sFreeze, 1, 50, 'TAKE_B', 24);
  assert.equal(sFreeze.boxes[3].exact, true);
  assert.equal(model.visibleFrames(sFreeze, 3), 69);
  assert.equal(sFreeze.boxes[3].start + model.visibleFrames(sFreeze, 3), sFreeze.boxes[4].start);
  validateVis(sFreeze);

  // Minor #6: insertFreezeFrame on an existing freeze clip preserves box.freeze.source_frame (50, not local 10)
  const freezeRes = model.insertFreezeFrame(sFreeze, 2, 10, null, 12);
  assert.equal(sFreeze.boxes[freezeRes.freezeIndex].freeze.source_frame, 50);
  assert.equal(sFreeze.boxes[freezeRes.freezeIndex].source_box, 'B');
  validateVis(sFreeze);

  // 1d. promotePatchToClip on continuing 119f clip: interior, left-edge, and right-edge
  for (const [inF, outF] of [[20, 70], [0, 50], [60, 119]]) {
    const sProm = model.parseState(trackedDoc([
      { id: 'A', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'A', seed: 1 },
      { id: 'B', track: 'v1', start: 124, frames: 119, cut: false, prompt: 'B', seed: 2 },
      { id: 'C', track: 'v1', start: 243, frames: 68, cut: true, prompt: 'C', seed: 3 },
    ]));
    const pid = model.addPatch(sProm, 1, { kind: 'ai_chunk', in_frame: inF, out_frame: outF, prompt: 'Fix.' });
    const res = model.promotePatchToClip(sProm, 1, pid, 'TAKE_B', 'PATCH_B');
    const sumVis = res.indices.reduce((acc, idx) => acc + model.visibleFrames(sProm, idx), 0);
    assert.equal(sumVis, 119, `promoted [${inF}, ${outF}) must preserve total visibleFrames 119`);
    validateVis(sProm);
  }
});

test('Fix #2: trimClip simultaneous {trim_in, trim_out} clamps cleanly in tracks mode without negative start or overlap', () => {
  const validateVis = (s) => tracks.validate(s, (b, i) => model.visibleFrames(s, i));

  // Repro A: start=0, trim_in=50, trim_out=100; trim to {trim_in: 10, trim_out: 30} must NOT produce negative start
  const sA = model.parseState(trackedDoc([
    { id: 'a', track: 'v1', start: 0, frames: 124, cut: true, trim_in: 50, trim_out: 100, prompt: 'A', seed: 1 },
  ]));
  model.trimClip(sA, 0, { trim_in: 10, trim_out: 30 });
  assert.equal(sA.boxes[0].start, 0);
  assert.equal(sA.boxes[0].trim_in, 50);
  assert.equal(sA.boxes[0].trim_out, 51);
  validateVis(sA);

  // Repro A2: with preceding clip [0, 50), simultaneous trim must not overlap preceding clip
  const sA2 = model.parseState(trackedDoc([
    { id: 'p', track: 'v1', start: 0, frames: 50, exact: true, cut: true, prompt: 'P', seed: 1 },
    { id: 'a', track: 'v1', start: 50, frames: 124, cut: true, trim_in: 50, trim_out: 100, prompt: 'A', seed: 2 },
  ]));
  model.trimClip(sA2, 1, { trim_in: 10, trim_out: 30 });
  assert.equal(sA2.boxes[1].start, 50);
  assert.equal(sA2.boxes[1].trim_in, 50);
  assert.equal(sA2.boxes[1].trim_out, 51);
  validateVis(sA2);

  // Repro B: A [0, 100) before B [100, 168); trim to {trim_in: 100, trim_out: 110} clamps to [99, 100) with zero overlap
  const sB = model.parseState(trackedDoc([
    { id: 'a', track: 'v1', start: 0, frames: 124, cut: true, trim_out: 100, prompt: 'A', seed: 1 },
    { id: 'b', track: 'v1', start: 100, frames: 68, cut: true, prompt: 'B', seed: 2 },
  ]));
  model.trimClip(sB, 0, { trim_in: 100, trim_out: 110 });
  assert.equal(sB.boxes[0].start, 99);
  assert.equal(sB.boxes[0].trim_in, 99);
  assert.equal(sB.boxes[0].trim_out, 100);
  assert.equal(tracks.endFrame(sB, 'a'), 100);
  validateVis(sB);
});

test('Fix #3: unrendered splitClipAt preserves visible span on pre-trimmed clips and rebases/prunes patches within bounds', () => {
  const s = model.parseState(trackedDoc([
    { id: 'a', track: 'v1', start: 0, frames: 124, cut: true, trim_in: 20, trim_out: 100, prompt: 'Draft.', seed: 1 },
    { id: 'b', track: 'v1', start: 80, frames: 56, cut: true, prompt: 'Next.', seed: 2 },
  ]));
  model.addPatch(s, 0, { id: 'p_early', kind: 'ai_chunk', in_frame: 10, out_frame: 40, prompt: 'Early.' });
  model.addPatch(s, 0, { id: 'p_mid', kind: 'ai_chunk', in_frame: 45, out_frame: 75, prompt: 'Mid.' });
  model.addPatch(s, 0, { id: 'p_out', kind: 'ai_chunk', in_frame: 105, out_frame: 120, prompt: 'Outside.' });

  model.splitClipAt(s, 0, 60, null);
  assert.equal(s.boxes.length, 3);
  const [left, right, next] = s.boxes;
  assert.equal(left.frames, 40);
  assert.equal(left.start, 0);
  assert.equal(left.trim_in, undefined);
  assert.equal(left.trim_out, undefined);
  assert.equal(right.frames, 40);
  assert.equal(right.start, 40);
  assert.equal(next.start, 80);

  // Left patches rebased to [0, 40): p_early [10,40)∩[20,60) -> [0,20), p_mid [45,75)∩[20,60) -> [25,40)
  assert.deepEqual(left.patches.map((p) => [p.id, p.in_frame, p.out_frame]), [
    ['p_early', 0, 20],
    ['p_mid', 25, 40],
  ]);
  // Right patches rebased to [0, 40): p_mid [45,75)∩[60,100) -> [0,15) with new id; p_out pruned
  assert.equal(right.patches.length, 1);
  assert.notEqual(right.patches[0].id, 'p_mid');
  assert.equal(right.patches[0].in_frame, 0);
  assert.equal(right.patches[0].out_frame, 15);
  for (const box of [left, right]) {
    for (const p of box.patches ?? []) {
      assert.ok(p.in_frame >= 0 && p.out_frame <= box.frames);
      assert.equal('active_take' in p, false);
    }
  }
  tracks.validate(s, (b, i) => model.visibleFrames(s, i));
});

test('lengthLabel reflects visible trimmed/split/freeze duration and leaves untrimmed clips unchanged', () => {
  const s = model.parseState(makeDoc([
    { id: 'a', frames: 150, exact: true, cut: true, prompt: 'Elevator.', seed: 1 },
  ]));
  assert.equal(model.lengthLabel(s, 0, 39), '6.25 s · 150 frames · H3 generates 158');

  model.splitClipAt(s, 0, 75, '2026-12-04T07:00:00');
  const leftLabel = model.lengthLabel(s, 0, 39);
  const rightLabel = model.lengthLabel(s, 1, 39);
  assert.equal(leftLabel, '3.13 s · 75 frames · H3 generates 90 (trimmed from 6.25 s)');
  assert.equal(rightLabel, '3.13 s · 75 frames · H3 generates 90 (trimmed from 6.25 s)');

  const freezeState = model.parseState(makeDoc([
    { id: 'f', frames: 48, exact: true, cut: true, freeze: { source_take: 'T1', source_frame: 5, frames: 48 }, prompt: 'Hold.', seed: 2 },
  ]));
  assert.equal(model.lengthLabel(freezeState, 0, 39), '2.00 s · 48 frames · freeze');
});

test('commitClipEditsForRender bakes trimmed/split/freeze visible length, clears source_take, and rebases metadata', () => {
  const s = model.parseState(trackedDoc([
    {
      id: 'a', track: 'v1', start: 0, frames: 150, exact: true, cut: true, prompt: 'Elevator.', seed: 1,
      previews: [{ shot: 1, frame: 10 }, { shot: 2, frame: 90 }],
      plate_changes: [{ slot: 'image1', frame: 20, revision: 'r1' }, { slot: 'image2', frame: 100, revision: 'r2' }],
    },
  ]));
  model.addPatch(s, 0, { id: 'p_left', kind: 'audio_patch', audio_mode: 'mute', in_frame: 10, out_frame: 50 });
  model.addPatch(s, 0, { id: 'p_right', kind: 'audio_patch', audio_mode: 'mute', in_frame: 85, out_frame: 120 });
  model.splitClipAt(s, 0, 75, '2026-12-04T07:00:00');

  assert.equal(model.hasRenderableClipEdits(s, 0), true);
  assert.equal(model.hasRenderableClipEdits(s, 1), true);

  // Left half commits to 75 frames exact, drops trim_out and out-of-range previews/plate_changes
  assert.equal(model.commitClipEditsForRender(s, 0, 39), true);
  assert.equal(s.boxes[0].frames, 75);
  assert.equal(s.boxes[0].exact, true);
  assert.equal(s.boxes[0].trim_in, undefined);
  assert.equal(s.boxes[0].trim_out, undefined);
  assert.equal(s.boxes[0].start, 0);
  assert.deepEqual(s.boxes[0].previews.map((p) => p.frame), [10]);
  assert.deepEqual(s.boxes[0].plate_changes.map((c) => c.frame), [20]);
  assert.deepEqual(s.boxes[0].patches.map((p) => [p.in_frame, p.out_frame]), [[10, 50]]);

  // Right half commits to 75 frames exact, clears trim_in/source_take/source_box, preserves start=75, rebases patch by -75
  assert.equal(model.commitClipEditsForRender(s, 1, 39), true);
  assert.equal(s.boxes[1].frames, 75);
  assert.equal(s.boxes[1].exact, true);
  assert.equal(s.boxes[1].start, 75);
  assert.equal(s.boxes[1].trim_in, undefined);
  assert.equal(s.boxes[1].trim_out, undefined);
  assert.equal(s.boxes[1].source_take, undefined);
  assert.equal(s.boxes[1].source_box, undefined);
  assert.deepEqual(s.boxes[1].patches.map((p) => [p.in_frame, p.out_frame]), [[10, 45]]);
  assert.equal(model.hasRenderableClipEdits(s, 1), false);

  // Trimmed clip followed by Continue snaps to grid so dropConflict does not block generation
  const cont = model.parseState(makeDoc([
    { id: 'a', frames: 124, cut: true, trim_out: 79, prompt: 'One.', seed: 1 },
    { id: 'b', frames: 85, cut: false, prompt: 'Two.', seed: 2 },
  ], { requires: [model.CLIP_EDITS_FEATURE] }));
  assert.equal(model.commitClipEditsForRender(cont, 0, 39), true);
  assert.equal(cont.boxes[0].exact, undefined);
  assert.equal(cont.boxes[0].frames, 73);
  assert.equal(model.dropConflict(cont, 0, 39), '');
});

test('setFrames and setExact on trimmed/split clips commit edits cleanly without collapsing visibleFrames to 0', () => {
  const s = model.parseState(makeDoc([
    { id: 'a', frames: 150, exact: true, cut: true, trim_in: 75, source_take: 'T1', prompt: 'Right half.', seed: 1 },
  ], { requires: [model.CLIP_EDITS_FEATURE] }));
  model.setFrames(s, 0, 50, 39);
  assert.equal(s.boxes[0].frames, 50);
  assert.equal(s.boxes[0].trim_in, undefined);
  assert.equal(s.boxes[0].source_take, undefined);
  assert.equal(model.visibleFrames(s, 0), 50);

  const s2 = model.parseState(makeDoc([
    { id: 'a', frames: 150, exact: true, cut: true, trim_out: 75, prompt: 'Left half.', seed: 1 },
  ], { requires: [model.CLIP_EDITS_FEATURE] }));
  model.setExact(s2, 0, false, 39);
  assert.equal(s2.boxes[0].exact, undefined);
  assert.equal(s2.boxes[0].frames, 73);
  assert.equal(s2.boxes[0].trim_out, undefined);
});

test('carryConflict, dialogue/speaks, audio windows, and shotTiming honor visibleFrames on trimmed clips', () => {
  // carryConflict flags trimmed fresh clip shorter than context
  const shortFresh = model.parseState(makeDoc([
    { id: 'a', frames: 124, cut: true, trim_out: 24, prompt: 'Short.', seed: 1 },
    { id: 'b', frames: 85, cut: false, prompt: 'Cont.', seed: 2 },
  ], { requires: [model.CLIP_EDITS_FEATURE] }));
  assert.match(model.carryConflict(shortFresh, 1, 39), /plays 24 frames, fewer than the 39/);

  // carryConflict flags left-trimmed continuing clip shorter than context, allows right-trimmed continuing clip
  const shortContLeft = model.parseState(makeDoc([
    { id: 'a', frames: 90, cut: true, prompt: 'One.', seed: 1 },
    { id: 'b', frames: 85, cut: false, trim_in: 65, prompt: 'Two.', seed: 2 },
    { id: 'c', frames: 85, cut: false, prompt: 'Three.', seed: 3 },
  ], { requires: [model.CLIP_EDITS_FEATURE] }));
  assert.match(model.carryConflict(shortContLeft, 2, 39), /plays 20 frames, fewer than the 39/);

  const shortContRight = model.parseState(makeDoc([
    { id: 'a', frames: 90, cut: true, prompt: 'One.', seed: 1 },
    { id: 'b', frames: 85, cut: false, trim_out: 20, prompt: 'Two.', seed: 2 },
    { id: 'c', frames: 85, cut: false, prompt: 'Three.', seed: 3 },
  ], { requires: [model.CLIP_EDITS_FEATURE] }));
  assert.equal(model.carryConflict(shortContRight, 2, 39), '');

  // speaks() uses visible timeline start after trimmed clip 1 (clip 1 visible=48f=2s, clip 2 starts at 2s)
  const wav = { type: 'input', filename: 'd.wav', subfolder: '' };
  const dlgState = model.parseState(makeDoc([
    { id: 'a', frames: 124, cut: true, trim_out: 48, prompt: 'Silent intro.', seed: 1 },
    { id: 'b', frames: 90, cut: true, prompt: 'Second clip.', seed: 2 },
  ], {
    requires: [model.CLIP_EDITS_FEATURE, 'dialogue-cues-1'],
    audio_clips: [{ slot: 'audio1', start: 0, source_start: 0, duration: 10, file: wav }],
    dialogue: {
      version: 1,
      cues: [{ id: 'c1', recording: { slot: 'audio1', file: wav }, start: 2.5, end: 3.5, text: 'Hi.', speaker: 'A', portrayal: 'on_screen' }],
    },
  }));
  const renderIdx = model.buildAudioIndex(dlgState);
  assert.equal(model.speaks(dlgState, 1, renderIdx), true);
  assert.equal(model.speaks(dlgState, 1), true);

  // cuesFromStory places Clip 2's prompt line starting at 2.0s (48f), NOT 5.17s (124f)
  const storyDlg = {
    boxes: [
      { id: 'a', frames: 124, cut: true, trim_out: 48, prompt: 'Silent.' },
      { id: 'b', frames: 96, cut: true, trim_out: 48, prompt: 'Mara says: <d>Hello.</d>' },
    ],
  };
  const imported = dialogue.cuesFromStory(storyDlg, { slot: 'audio1', start: 0, source_start: 0, duration: 10, file: wav }, [], 39);
  assert.equal(imported.cues.length, 1);
  assert.equal(imported.cues[0].start, 2);
  assert.equal(imported.cues[0].end, 4);

  // audioWindows timelineAudioParts honors visible frames and trim_in
  const parts = audioWindows.timelineAudioParts(storyDlg);
  assert.deepEqual(parts.map((p) => p.frames), [48, 48]);

  // shotTiming reports visible trimmed duration (2.0s), not untrimmed 5.17s
  const shots = promptShots.shotTiming(dlgState, 0, 39);
  assert.equal(shots.duration, 2);
});

test('loop_to_start invariant across splitClipAt, branchFromFrame, insertFreezeFrame, and promotePatchToClip', () => {
  // 1. Rendered splitClipAt on looped last clip transfers loop_to_start to the right half.
  const rendered = model.parseState(makeDoc([
    { id: 'a', frames: 90, exact: true, cut: true, prompt: 'Open.', seed: 1 },
    { id: 'b', frames: 124, exact: true, cut: true, prompt: 'Close.', seed: 2, loop_to_start: true },
  ]));
  model.splitClipAt(rendered, 1, 60, 'TAKE_B1');
  assert.equal(rendered.boxes.length, 3);
  assert.equal(rendered.boxes[1].loop_to_start, undefined, 'left half loses loop_to_start');
  assert.equal(rendered.boxes[2].loop_to_start, true, 'right half becomes new last clip and keeps loop_to_start');

  // 2. Unrendered splitClipAt on looped last clip also transfers loop_to_start to right half.
  const unrendered = model.parseState(makeDoc([
    { id: 'a', frames: 90, exact: true, cut: true, prompt: 'Open.', seed: 1 },
    { id: 'b', frames: 100, exact: true, cut: true, prompt: 'Close.', seed: 2, loop_to_start: true },
  ]));
  model.splitClipAt(unrendered, 1, 40);
  assert.equal(unrendered.boxes[1].loop_to_start, undefined);
  assert.equal(unrendered.boxes[2].loop_to_start, true);

  // 3. branchFromFrame clears loop_to_start from the non-last branched clip.
  const branched = model.parseState(makeDoc([
    { id: 'a', frames: 124, exact: true, cut: true, prompt: 'Open.', seed: 1, loop_to_start: true },
  ]));
  model.branchFromFrame(branched, 0, 60, 39);
  assert.equal(branched.boxes.length, 2);
  assert.equal(branched.boxes[0].loop_to_start, undefined);
  assert.equal(branched.boxes[1].loop_to_start, undefined);

  // 4. insertFreezeFrame clears loop_to_start when freeze is placed at the end (becomes new last clip, disallowed).
  const frozen = model.parseState(makeDoc([
    { id: 'a', frames: 100, exact: true, cut: true, prompt: 'Open.', seed: 1, loop_to_start: true },
  ]));
  model.insertFreezeFrame(frozen, 0, 100, 'TAKE_A1', 24);
  assert.equal(frozen.boxes.length, 2);
  assert.equal(frozen.boxes[0].loop_to_start, undefined);
  assert.equal(frozen.boxes[1].loop_to_start, undefined);

  // 5. promotePatchToClip transfers loop_to_start to the trailing half when splitting looped last clip.
  const promoted = model.parseState(makeDoc([
    { id: 'a', frames: 90, exact: true, cut: true, prompt: 'Open.', seed: 1 },
    {
      id: 'b', frames: 124, exact: true, cut: true, prompt: 'Close.', seed: 2, loop_to_start: true,
      patches: [{ id: 'p1', kind: 'ai_chunk', in_frame: 30, out_frame: 80, source_take: 'PATCH_T1' }],
    },
  ]));
  model.promotePatchToClip(promoted, 1, 'p1', 'BASE_T1', 'PATCH_T1');
  assert.equal(promoted.boxes.length, 4);
  assert.equal(promoted.boxes[1].loop_to_start, undefined);
  assert.equal(promoted.boxes[2].loop_to_start, undefined);
  assert.equal(promoted.boxes[3].loop_to_start, true, 'trailing clip inherits loop_to_start');
});

test('promotePatchToClip records audio_source_take for keep_original / preserve_source / default and omits it for regenerate', () => {
  // 1. Default visual patch (ai_chunk without explicit audio_mode) defaults to keep_original -> sets audio_source_take
  const sDefault = model.parseState(trackedDoc([
    { id: 'a', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'Base.', seed: 1 },
  ]));
  const pDefault = model.addPatch(sDefault, 0, { kind: 'ai_chunk', in_frame: 39, out_frame: 85, prompt: 'Visual fix.' });
  model.promotePatchToClip(sDefault, 0, pDefault, 'BASE_T1', 'PATCH_T1');
  assert.equal(sDefault.boxes[1].source_take, 'PATCH_T1');
  assert.equal(sDefault.boxes[1].audio_source_take, 'BASE_T1');
  assert.equal(sDefault.boxes[0].audio_source_take, undefined);
  assert.equal(sDefault.boxes[2].audio_source_take, undefined);

  // Round-trip serialization and requiredFeatures preserve audio_source_take
  assert.ok(model.requiredFeatures(sDefault).includes('clip-edits-1'));
  const roundTripped = model.parseState(model.serialize(sDefault));
  assert.equal(roundTripped.boxes[1].audio_source_take, 'BASE_T1');

  // 2. Explicit keep_original on full-cover promotion
  const sFull = model.parseState(makeDoc([
    {
      id: 'a', frames: 90, cut: true, prompt: 'Base.', seed: 1,
      patches: [{ id: 'p_full', kind: 'keyframe_chunk', in_frame: 0, out_frame: 90, audio_mode: 'keep_original', guide_frame: 10 }],
    },
  ]));
  model.promotePatchToClip(sFull, 0, 'p_full', 'BASE_FULL', 'PATCH_FULL');
  assert.equal(sFull.boxes.length, 1);
  assert.equal(sFull.boxes[0].source_take, 'PATCH_FULL');
  assert.equal(sFull.boxes[0].audio_source_take, 'BASE_FULL');

  // 3. Legacy preserve_source maps to keep_original
  const sLegacy = model.parseState(makeDoc([
    {
      id: 'a', frames: 124, cut: true, prompt: 'Base.', seed: 1,
      patches: [{ id: 'p_leg', kind: 'ai_chunk', in_frame: 20, out_frame: 60, audio_mode: 'preserve_source', source_take: 'PATCH_LEG' }],
    },
  ]));
  model.promotePatchToClip(sLegacy, 0, 'p_leg', 'BASE_LEG', 'PATCH_LEG');
  assert.equal(sLegacy.boxes[1].source_take, 'PATCH_LEG');
  assert.equal(sLegacy.boxes[1].audio_source_take, 'BASE_LEG');

  // 4. Regenerate audio_mode does NOT set audio_source_take (and clears any prior audio_source_take on full cover)
  const sRegen = model.parseState(makeDoc([
    {
      id: 'a', frames: 124, cut: true, prompt: 'Base.', seed: 1,
      patches: [{ id: 'p_reg', kind: 'ai_chunk', in_frame: 20, out_frame: 60, audio_mode: 'regenerate', source_take: 'PATCH_REG' }],
    },
  ]));
  model.promotePatchToClip(sRegen, 0, 'p_reg', 'BASE_REG', 'PATCH_REG');
  assert.equal(sRegen.boxes[1].source_take, 'PATCH_REG');
  assert.equal(sRegen.boxes[1].audio_source_take, undefined);

  const sRegenFull = model.parseState(makeDoc([
    {
      id: 'a', frames: 90, cut: true, prompt: 'Base.', seed: 1,
      source_take: 'PRIOR_PATCH', audio_source_take: 'ORIG_AUDIO',
      patches: [{ id: 'p_reg_full', kind: 'ai_chunk', in_frame: 0, out_frame: 90, audio_mode: 'regenerate', source_take: 'NEW_PATCH' }],
    },
  ]));
  model.promotePatchToClip(sRegenFull, 0, 'p_reg_full', 'PRIOR_PATCH', 'NEW_PATCH');
  assert.equal(sRegenFull.boxes[0].source_take, 'NEW_PATCH');
  assert.equal(sRegenFull.boxes[0].audio_source_take, undefined);

  // 5. Carrying audio_source_take across splitClipAt, branchFromFrame, nested promotePatchToClip, and clearing on commitClipEditsForRender
  const sCarry = model.parseState(makeDoc([
    {
      id: 'a', frames: 124, exact: true, cut: true, prompt: 'Promoted.', seed: 1,
      source_take: 'PATCH_T1', audio_source_take: 'ORIG_AUDIO_T0',
      patches: [{ id: 'p_nested', kind: 'ai_chunk', in_frame: 30, out_frame: 70, audio_mode: 'keep_original', source_take: 'PATCH_T2' }],
    },
  ]));
  model.promotePatchToClip(sCarry, 0, 'p_nested', 'PATCH_T1', 'PATCH_T2');
  assert.equal(sCarry.boxes[0].audio_source_take, 'ORIG_AUDIO_T0');
  assert.equal(sCarry.boxes[1].source_take, 'PATCH_T2');
  assert.equal(sCarry.boxes[1].audio_source_take, 'ORIG_AUDIO_T0');
  assert.equal(sCarry.boxes[2].source_take, 'PATCH_T1');
  assert.equal(sCarry.boxes[2].audio_source_take, 'ORIG_AUDIO_T0');

  // splitClipAt carries audio_source_take to right half
  model.splitClipAt(sCarry, 1, 50, 'PATCH_T2');
  assert.equal(sCarry.boxes[1].audio_source_take, 'ORIG_AUDIO_T0');
  assert.equal(sCarry.boxes[2].audio_source_take, 'ORIG_AUDIO_T0');

  // branchFromFrame with archiveTail carries audio_source_take to archived tail
  const sBranch = model.parseState(makeDoc([
    { id: 'a', frames: 124, exact: true, cut: true, prompt: 'Promoted.', seed: 1, source_take: 'PATCH_T1', audio_source_take: 'ORIG_AUDIO_T0' },
  ]));
  model.branchFromFrame(sBranch, 0, 60, 39, { archiveTail: true, activeTakeCreated: 'PATCH_T1' });
  assert.equal(sBranch.boxes[0].audio_source_take, 'ORIG_AUDIO_T0');
  assert.equal(sBranch.boxes[2].audio_source_take, 'ORIG_AUDIO_T0');

  // hasClipEdits / requiredFeatures detects standalone audio_source_take, and commitClipEditsForRender clears it
  const sOnlyAudio = model.parseState(makeDoc([
    { id: 'a', frames: 90, cut: true, prompt: 'Audio override.', seed: 1, audio_source_take: 'ORIG_AUDIO_T0' },
  ]));
  assert.equal(model.hasClipEdits(sOnlyAudio), true);
  assert.ok(model.requiredFeatures(sOnlyAudio).includes('clip-edits-1'));
  assert.equal(model.hasRenderableClipEdits(sOnlyAudio, 0), true);
  assert.equal(model.commitClipEditsForRender(sOnlyAudio, 0, 39), true);
  assert.equal(sOnlyAudio.boxes[0].audio_source_take, undefined);
  assert.equal(model.hasClipEdits(sOnlyAudio), false);
});

test('splitClipAt downgrades unguided keyframe_chunk half to ai_chunk without keyframe_image or guide_frame on pinned and unrendered clips', () => {
  const kfImg = { filename: 'guide.png', subfolder: 'h3_previews', type: 'output' };

  // 1. Pinned split with guide_frame < cutFrame -> left stays keyframe_chunk, right downgrades to ai_chunk
  const pinnedLeft = model.parseState(makeDoc([
    {
      id: 'a', frames: 124, exact: true, cut: true, prompt: 'Base.', seed: 1,
      patches: [{
        id: 'pkf', kind: 'keyframe_chunk', in_frame: 20, out_frame: 80,
        guide_frame: 35, keyframe_image: kfImg, source_take: 'PKF_T1',
      }],
    },
  ]));
  model.splitClipAt(pinnedLeft, 0, 50, 'BASE_T1', { pkf: 'PKF_T1' });
  const pl = pinnedLeft.boxes[0].patches[0];
  const pr = pinnedLeft.boxes[1].patches[0];
  assert.equal(pl.kind, 'keyframe_chunk');
  assert.equal(pl.guide_frame, 35);
  assert.deepEqual(pl.keyframe_image, kfImg);
  assert.equal(pr.kind, 'ai_chunk');
  assert.equal(pr.keyframe_image, null);
  assert.equal('guide_frame' in pr, false);
  assert.equal('guide_image' in pr, false);
  // Round-trip through serialize/parseState must NOT re-pin guide_frame or restore keyframe_image
  const rtPinnedLeft = model.parseState(model.serialize(pinnedLeft));
  assert.equal(rtPinnedLeft.boxes[1].patches[0].kind, 'ai_chunk');
  assert.equal(rtPinnedLeft.boxes[1].patches[0].keyframe_image, null);
  assert.equal(rtPinnedLeft.boxes[1].patches[0].guide_frame, undefined);

  // 2. Pinned split with guide_frame >= cutFrame -> left downgrades to ai_chunk, right stays keyframe_chunk
  const pinnedRight = model.parseState(makeDoc([
    {
      id: 'a', frames: 124, exact: true, cut: true, prompt: 'Base.', seed: 1,
      patches: [{
        id: 'pkf', kind: 'keyframe_chunk', in_frame: 20, out_frame: 80,
        guide_frame: 65, keyframe_image: kfImg, source_take: 'PKF_T1',
      }],
    },
  ]));
  model.splitClipAt(pinnedRight, 0, 50, 'BASE_T1', { pkf: 'PKF_T1' });
  const pl2 = pinnedRight.boxes[0].patches[0];
  const pr2 = pinnedRight.boxes[1].patches[0];
  assert.equal(pl2.kind, 'ai_chunk');
  assert.equal(pl2.keyframe_image, null);
  assert.equal('guide_frame' in pl2, false);
  assert.equal('guide_image' in pl2, false);
  assert.equal(pr2.kind, 'keyframe_chunk');
  assert.equal(pr2.guide_frame, 65);
  assert.deepEqual(pr2.keyframe_image, kfImg);

  // 3. Pinned split when guide_frame was omitted on raw keyframe_chunk -> effective guide is in_frame (left keeps it, right downgrades)
  const pinnedOmitted = model.parseState(makeDoc([
    { id: 'a', frames: 124, exact: true, cut: true, prompt: 'Base.', seed: 1 },
  ]));
  pinnedOmitted.boxes[0].patches = [{
    id: 'pkf', kind: 'keyframe_chunk', in_frame: 20, out_frame: 80,
    keyframe_image: kfImg, guide_image: kfImg, source_take: 'PKF_T1',
  }];
  model.splitClipAt(pinnedOmitted, 0, 50, 'BASE_T1', { pkf: 'PKF_T1' });
  assert.equal(pinnedOmitted.boxes[0].patches[0].kind, 'keyframe_chunk');
  assert.deepEqual(pinnedOmitted.boxes[0].patches[0].keyframe_image, kfImg);
  assert.equal(pinnedOmitted.boxes[1].patches[0].kind, 'ai_chunk');
  assert.equal(pinnedOmitted.boxes[1].patches[0].keyframe_image, null);
  assert.equal('guide_frame' in pinnedOmitted.boxes[1].patches[0], false);
  assert.equal('guide_image' in pinnedOmitted.boxes[1].patches[0], false);

  // 4. Unrendered split with guide_frame < cutFrame -> left keeps rebased guide_frame, right downgrades
  const unrendLeft = model.parseState(makeDoc([
    {
      id: 'a', frames: 100, exact: true, cut: true, prompt: 'Base.', seed: 1,
      patches: [{
        id: 'pkf', kind: 'keyframe_chunk', in_frame: 20, out_frame: 80,
        guide_frame: 35, keyframe_image: kfImg,
      }],
    },
  ]));
  model.splitClipAt(unrendLeft, 0, 50);
  const ul = unrendLeft.boxes[0].patches[0];
  const ur = unrendLeft.boxes[1].patches[0];
  assert.equal(ul.kind, 'keyframe_chunk');
  assert.equal(ul.guide_frame, 35);
  assert.deepEqual(ul.keyframe_image, kfImg);
  assert.equal(ur.kind, 'ai_chunk');
  assert.equal(ur.keyframe_image, null);
  assert.equal('guide_frame' in ur, false);
  assert.equal('guide_image' in ur, false);

  // 5. Unrendered split with guide_frame >= cutFrame -> left downgrades, right keeps rebased guide_frame (65 - 50 = 15)
  const unrendRight = model.parseState(makeDoc([
    {
      id: 'a', frames: 100, exact: true, cut: true, prompt: 'Base.', seed: 1,
      patches: [{
        id: 'pkf', kind: 'keyframe_chunk', in_frame: 20, out_frame: 80,
        guide_frame: 65, keyframe_image: kfImg,
      }],
    },
  ]));
  model.splitClipAt(unrendRight, 0, 50);
  const ul2 = unrendRight.boxes[0].patches[0];
  const ur2 = unrendRight.boxes[1].patches[0];
  assert.equal(ul2.kind, 'ai_chunk');
  assert.equal(ul2.keyframe_image, null);
  assert.equal('guide_frame' in ul2, false);
  assert.equal('guide_image' in ul2, false);
  assert.equal(ur2.kind, 'keyframe_chunk');
  assert.equal(ur2.guide_frame, 15);
  assert.deepEqual(ur2.keyframe_image, kfImg);

  // 6. Unrendered split when guide_frame was omitted -> effective guide is in_frame (left keeps guide_frame=20, right downgrades)
  const unrendOmitted = model.parseState(makeDoc([
    { id: 'a', frames: 100, exact: true, cut: true, prompt: 'Base.', seed: 1 },
  ]));
  unrendOmitted.boxes[0].patches = [{
    id: 'pkf', kind: 'keyframe_chunk', in_frame: 20, out_frame: 80,
    keyframe_image: kfImg, guide_image: kfImg,
  }];
  model.splitClipAt(unrendOmitted, 0, 50);
  assert.equal(unrendOmitted.boxes[0].patches[0].kind, 'keyframe_chunk');
  assert.equal(unrendOmitted.boxes[0].patches[0].guide_frame, 20);
  assert.deepEqual(unrendOmitted.boxes[0].patches[0].keyframe_image, kfImg);
  assert.equal(unrendOmitted.boxes[1].patches[0].kind, 'ai_chunk');
  assert.equal(unrendOmitted.boxes[1].patches[0].keyframe_image, null);
  assert.equal('guide_frame' in unrendOmitted.boxes[1].patches[0], false);
  assert.equal('guide_image' in unrendOmitted.boxes[1].patches[0], false);
});

test('promotePatchToClip partitions locked audio windows and retargets bridges, cut transitions, and overlap switches', () => {
  const lockAudio = (s, clipDef = { slot: 'audio1', track: 'a1', start: 0, source_start: 10, duration: 5 }) => {
    s.audio_clips = [{ track: 'a1', ...clipDef }];
    s.audio_clips[0].box_windows = audioWindows.captureWindows(
      s.audio_clips[0],
      model.audioBoxSpans(s),
      { source: clipDef.slot },
    );
  };
  const heardOutput = (s) => audioWindows.outputWindows(
    s.audio_clips[0],
    audioWindows.resolveWindows(s.audio_clips[0], model.audioBoxSpans(s)),
    audioWindows.timelineAudioParts(s),
  );
  const validateAudio = (s) => audioWindows.validateWindows(
    s.audio_clips[0],
    s.boxes,
    { source: s.audio_clips[0].slot },
  );
  const validateVis = (s) => tracks.validate(s, (_, i) => model.visibleFrames(s, i));
  const twoVideoOneAudio = [
    { id: 'v1', type: 'video', name: 'Video 1' },
    { id: 'v2', type: 'video', name: 'Video 2' },
    { id: 'a1', type: 'audio', name: 'Audio 1' },
  ];

  // 1. Middle patch (hasBefore && hasAfter) with locked audio + overlap switches targeting left, middle, and right
  const sMid = model.parseState(trackedDoc([
    { id: 'a', track: 'v1', start: 0, frames: 120, exact: true, cut: true, prompt: 'Base.', seed: 1, source_take: 'BASE_T1' },
    { id: 'p_left', track: 'v2', start: 0, frames: 36, exact: true, cut: true, prompt: 'L', seed: 2 },
    { id: 'p_mid', track: 'v2', start: 48, frames: 60, exact: true, cut: true, prompt: 'M', seed: 3 },
    { id: 'p_right', track: 'v2', start: 108, frames: 12, exact: true, cut: true, prompt: 'R', seed: 4 },
  ], {
    tracks: twoVideoOneAudio,
    overlap_switches: [
      { id: 'sw_l', from: 'a', to: 'p_left', at: 18, fade: 0, sound: 'a' },
      { id: 'sw_m', from: 'a', to: 'p_mid', at: 60, fade: 0, sound: 'a' },
      { id: 'sw_r', from: 'a', to: 'p_right', at: 112, fade: 0, sound: 'a' },
    ],
  }));
  lockAudio(sMid, { slot: 'audio1', start: 0, source_start: 10, duration: 5 });
  const beforeMid = heardOutput(sMid);
  const midPatchId = model.addPatch(sMid, 0, { kind: 'ai_chunk', in_frame: 36, out_frame: 84, prompt: 'Mid fix.' });
  const midRes = model.promotePatchToClip(sMid, 0, midPatchId, 'BASE_T1', 'MID_T1');
  const [leftId, middleId, afterId] = midRes.indices.map((idx) => sMid.boxes[idx].id);
  assert.equal(leftId, 'a');
  assert.notEqual(middleId, 'a');
  assert.notEqual(afterId, 'a');
  validateAudio(sMid);
  assert.deepEqual(sMid.audio_clips[0].box_windows.by_box[leftId], { offset: 0, source_start: 10, duration: 1.5 });
  assert.deepEqual(sMid.audio_clips[0].box_windows.by_box[middleId], { offset: 1.5, source_start: 11.5, duration: 2 });
  assert.deepEqual(sMid.audio_clips[0].box_windows.by_box[afterId], { offset: 3.5, source_start: 13.5, duration: 1.5 });
  assert.ok(audioWindows.equivalentWindows(beforeMid, heardOutput(sMid)));
  const swById = Object.fromEntries(sMid.overlap_switches.map((sw) => [sw.id, sw]));
  assert.equal(swById.sw_l.from, leftId);
  assert.equal(swById.sw_m.from, middleId);
  assert.equal(swById.sw_m.sound, middleId);
  assert.equal(swById.sw_r.from, afterId);
  assert.equal(swById.sw_r.sound, afterId);
  validateVis(sMid);

  // 2. Trailing patch (hasBefore && !hasAfter) with locked audio + overlap switch on trailing half
  const sTrail = model.parseState(trackedDoc([
    { id: 'a', track: 'v1', start: 0, frames: 120, exact: true, cut: true, prompt: 'Base.', seed: 1, source_take: 'BASE_T1' },
    { id: 'p_after', track: 'v2', start: 72, frames: 48, exact: true, cut: true, prompt: 'Overlay', seed: 2 },
  ], {
    tracks: twoVideoOneAudio,
    overlap_switches: [
      { id: 'sw_t', from: 'a', to: 'p_after', at: 96, fade: 0, sound: 'a' },
    ],
  }));
  lockAudio(sTrail, { slot: 'audio1', start: 0, source_start: 5, duration: 5 });
  const beforeTrail = heardOutput(sTrail);
  const trailPatchId = model.addPatch(sTrail, 0, { kind: 'ai_chunk', in_frame: 72, out_frame: 120, prompt: 'End fix.' });
  const trailRes = model.promotePatchToClip(sTrail, 0, trailPatchId, 'BASE_T1', 'END_T1');
  validateAudio(sTrail);
  assert.deepEqual(sTrail.audio_clips[0].box_windows.by_box.a, { offset: 0, source_start: 5, duration: 3 });
  assert.deepEqual(sTrail.audio_clips[0].box_windows.by_box[trailRes.promotedId], { offset: 3, source_start: 8, duration: 2 });
  assert.ok(audioWindows.equivalentWindows(beforeTrail, heardOutput(sTrail)));
  assert.equal(sTrail.overlap_switches[0].from, trailRes.promotedId);
  assert.equal(sTrail.overlap_switches[0].sound, trailRes.promotedId);
  validateVis(sTrail);

  // 3. Leading patch (!hasBefore && hasAfter): box.id stays on trailing clip, audio splits cleanly,
  // incoming bridges/cut_transitions retarget to middleBox.id, and overlap switches retarget by span.
  const sLead = model.parseState(trackedDoc([
    { id: 'prev', track: 'v1', start: 0, frames: 48, exact: true, cut: true, prompt: 'Prev.', seed: 1 },
    { id: 'a', track: 'v1', start: 48, frames: 120, exact: true, cut: true, new_scene: true, prompt: 'Base.', seed: 2, source_take: 'BASE_T1' },
    { id: 'ov_lead', track: 'v2', start: 48, frames: 48, exact: true, cut: true, prompt: 'OvL', seed: 3 },
    { id: 'ov_tail', track: 'v2', start: 108, frames: 48, exact: true, cut: true, prompt: 'OvR', seed: 4 },
  ], {
    tracks: twoVideoOneAudio,
    bridges: [{ before: 'a', frames: 12, mode: 'replace', prompt: 'Join', seed: 7 }],
    cut_transitions: [{ before: 'a', type: 'cross_dissolve', frames: 12 }],
    overlap_switches: [
      { id: 'sw_lead', from: 'a', to: 'ov_lead', at: 60, fade: 0, sound: 'a' },
      { id: 'sw_tail', from: 'a', to: 'ov_tail', at: 120, fade: 0, sound: 'a' },
    ],
  }));
  lockAudio(sLead, { slot: 'audio1', start: 2, source_start: 20, duration: 5 });
  const beforeLead = heardOutput(sLead);
  const leadPatchId = model.addPatch(sLead, 1, { kind: 'ai_chunk', in_frame: 0, out_frame: 48, prompt: 'Opening fix.' });
  const leadRes = model.promotePatchToClip(sLead, 1, leadPatchId, 'BASE_T1', 'OPEN_T1');
  assert.equal(leadRes.promotedIndex, 1);
  assert.equal(sLead.boxes[2].id, 'a');
  validateAudio(sLead);
  assert.deepEqual(sLead.audio_clips[0].box_windows.by_box[leadRes.promotedId], { offset: 0, source_start: 20, duration: 2 });
  assert.deepEqual(sLead.audio_clips[0].box_windows.by_box.a, { offset: 2, source_start: 22, duration: 3 });
  assert.ok(audioWindows.equivalentWindows(beforeLead, heardOutput(sLead)));
  assert.equal(sLead.bridges[0].before, leadRes.promotedId);
  assert.equal(sLead.cut_transitions[0].before, leadRes.promotedId);
  const leadSw = Object.fromEntries(sLead.overlap_switches.map((sw) => [sw.id, sw]));
  assert.equal(leadSw.sw_lead.from, leadRes.promotedId);
  assert.equal(leadSw.sw_lead.sound, leadRes.promotedId);
  assert.equal(leadSw.sw_tail.from, 'a');
  assert.equal(leadSw.sw_tail.sound, 'a');
  validateVis(sLead);
});

test('promotePatchToClip rejects audio_patch and masked visual patches without mutating state', () => {
  const mask = {
    file: { filename: 'mask_01.png', subfolder: 'h3c_masks', type: 'input' },
    feather_px: 12,
    invert: false,
  };

  // 1. patchPromotionEligibility reports specific codes/reasons
  const audioElig = model.patchPromotionEligibility(
    { id: 'pa', kind: 'audio_patch', in_frame: 10, out_frame: 50, audio_mode: 'ai_audio_only', source_take: 'AUD_T1' },
    { patchCreated: 'AUD_T1' },
  );
  assert.equal(audioElig.eligible, false);
  assert.equal(audioElig.code, 'audio_patch');
  assert.match(audioElig.reason, /audio/i);

  const maskElig = model.patchPromotionEligibility(
    { id: 'pm', kind: 'ai_chunk', in_frame: 10, out_frame: 50, source_take: 'VIS_T1', spatial_mask: mask },
    { patchCreated: 'VIS_T1' },
  );
  assert.equal(maskElig.eligible, false);
  assert.equal(maskElig.code, 'spatial_mask');
  assert.match(maskElig.reason, /spatial mask/i);
  assert.match(maskElig.reason, /flatten/i);

  const unrendElig = model.patchPromotionEligibility({ id: 'pu', kind: 'ai_chunk', in_frame: 10, out_frame: 50 });
  assert.equal(unrendElig.eligible, false);
  assert.equal(unrendElig.code, 'unrendered');
  assert.match(unrendElig.reason, /render/i);

  const okElig = model.patchPromotionEligibility(
    { id: 'pv', kind: 'ai_chunk', in_frame: 10, out_frame: 50, spatial_mask: null },
    { patchCreated: 'VIS_T1' },
  );
  assert.equal(okElig.eligible, true);
  assert.equal(okElig.take, 'VIS_T1');

  // 2. promotePatchToClip rejects audio_patch and leaves state unchanged
  const audioState = model.parseState(trackedDoc([
    {
      id: 'a', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'Base.', seed: 1,
      patches: [{
        id: 'pa', kind: 'audio_patch', in_frame: 20, out_frame: 80,
        audio_mode: 'ai_audio_only', source_take: 'AUD_T1',
      }],
    },
  ]));
  const audioSnapshot = structuredClone(audioState);
  assert.throws(
    () => model.promotePatchToClip(audioState, 0, 'pa', 'BASE_T1', 'AUD_T1'),
    /audio/i,
  );
  assert.deepEqual(audioState, audioSnapshot);

  // 3. promotePatchToClip rejects visual patches with non-null spatial_mask and leaves state unchanged
  const maskedState = model.parseState(trackedDoc([
    {
      id: 'a', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'Base.', seed: 1,
      patches: [{
        id: 'pm', kind: 'ai_chunk', in_frame: 20, out_frame: 80,
        prompt: 'Masked edit.', source_take: 'VIS_T1', spatial_mask: mask,
      }],
    },
  ]));
  const maskedSnapshot = structuredClone(maskedState);
  assert.throws(
    () => model.promotePatchToClip(maskedState, 0, 'pm', 'BASE_T1', 'VIS_T1'),
    /spatial mask/i,
  );
  assert.deepEqual(maskedState, maskedSnapshot);
});

test('promotePatchToClip preserves overlapping opposite-channel patch slices across 3-way, leading, and trailing splits', () => {
  // 1. 3-way split (interior): visual [30, 80) overlapping audio [10, 110) and interior audio [40, 70)
  const threeWay = model.parseState(trackedDoc([
    { id: 'a', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'Base.', seed: 1 },
  ]));
  const vMid = model.addPatch(threeWay, 0, { kind: 'ai_chunk', in_frame: 30, out_frame: 80, audio_mode: 'keep_original', prompt: 'Mid fix.' });
  const aSpan = model.addPatch(threeWay, 0, { kind: 'audio_patch', in_frame: 10, out_frame: 110, audio_mode: 'duck', gain_db: -10 });
  const res3 = model.promotePatchToClip(threeWay, 0, vMid, 'BASE_T1', 'VIS_MID');
  assert.equal(threeWay.boxes.length, 3);
  assert.equal(res3.promotedIndex, 1);

  assert.equal(threeWay.boxes[0].patches?.length, 1);
  assert.equal(threeWay.boxes[0].patches[0].id, aSpan);
  assert.equal(threeWay.boxes[0].patches[0].in_frame, 10);
  assert.equal(threeWay.boxes[0].patches[0].out_frame, 30);

  assert.equal(threeWay.boxes[1].patches?.length, 1, 'promoted middle clip must retain overlapping audio patch slice');
  assert.equal(threeWay.boxes[1].patches[0].kind, 'audio_patch');
  assert.equal(threeWay.boxes[1].patches[0].in_frame, 30);
  assert.equal(threeWay.boxes[1].patches[0].out_frame, 80);

  assert.equal(threeWay.boxes[2].patches?.length, 1);
  assert.equal(threeWay.boxes[2].patches[0].in_frame, 80);
  assert.equal(threeWay.boxes[2].patches[0].out_frame, 110);

  const ids3 = new Set([
    threeWay.boxes[0].patches[0].id,
    threeWay.boxes[1].patches[0].id,
    threeWay.boxes[2].patches[0].id,
  ]);
  assert.equal(ids3.size, 3, 'all three split audio slices must have distinct patch IDs');
  tracks.validate(threeWay, (_, i) => model.visibleFrames(threeWay, i));

  // 2. Trailing split (hasBefore && !hasAfter): visual [60, 124) overlapping audio [40, 100)
  const trailing = model.parseState(trackedDoc([
    { id: 'a', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'Base.', seed: 1 },
  ]));
  const vTrail = model.addPatch(trailing, 0, { kind: 'ai_chunk', in_frame: 60, out_frame: 124, audio_mode: 'keep_original', prompt: 'Trail fix.' });
  model.addPatch(trailing, 0, { kind: 'audio_patch', in_frame: 40, out_frame: 100, audio_mode: 'mute' });
  const resTrail = model.promotePatchToClip(trailing, 0, vTrail, 'BASE_T1', 'VIS_TRAIL');
  assert.equal(trailing.boxes.length, 2);
  assert.equal(resTrail.promotedIndex, 1);
  assert.equal(trailing.boxes[0].patches?.length, 1);
  assert.equal(trailing.boxes[0].patches[0].in_frame, 40);
  assert.equal(trailing.boxes[0].patches[0].out_frame, 60);
  assert.equal(trailing.boxes[1].patches?.length, 1, 'promoted trailing clip must retain overlapping audio patch slice');
  assert.equal(trailing.boxes[1].patches[0].in_frame, 60);
  assert.equal(trailing.boxes[1].patches[0].out_frame, 100);
  tracks.validate(trailing, (_, i) => model.visibleFrames(trailing, i));

  // 3. Leading split (!hasBefore && hasAfter): visual [0, 50) overlapping audio [20, 80)
  const leading = model.parseState(trackedDoc([
    { id: 'a', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'Base.', seed: 1 },
  ]));
  const vLead = model.addPatch(leading, 0, { kind: 'ai_chunk', in_frame: 0, out_frame: 50, audio_mode: 'keep_original', prompt: 'Lead fix.' });
  model.addPatch(leading, 0, { kind: 'audio_patch', in_frame: 20, out_frame: 80, audio_mode: 'duck', gain_db: -6 });
  const resLead = model.promotePatchToClip(leading, 0, vLead, 'BASE_T1', 'VIS_LEAD');
  assert.equal(leading.boxes.length, 2);
  assert.equal(resLead.promotedIndex, 0);
  assert.equal(leading.boxes[0].patches?.length, 1, 'promoted leading clip must retain overlapping audio patch slice');
  assert.equal(leading.boxes[0].patches[0].in_frame, 20);
  assert.equal(leading.boxes[0].patches[0].out_frame, 50);
  assert.equal(leading.boxes[1].patches?.length, 1);
  assert.equal(leading.boxes[1].patches[0].in_frame, 50);
  assert.equal(leading.boxes[1].patches[0].out_frame, 80);
  tracks.validate(leading, (_, i) => model.visibleFrames(leading, i));
});

test('promotePatchToClip preserves incoming bridges and cut_transitions on leading-edge splits', () => {
  const state = model.parseState(makeDoc([
    { id: 'a', frames: 90, exact: true, cut: true, prompt: 'First.', seed: 1 },
    { id: 'b', frames: 124, exact: true, cut: true, prompt: 'Second.', seed: 2 },
  ]));
  model.insertBridge(state, 1, 'flf2va', { frames: 37, prompt: 'Smooth join.' });
  model.setCutTransition(state, 1, { type: 'cross_dissolve', frames: 12, audio_crossfade: 8 });
  const pLead = model.addPatch(state, 1, { kind: 'ai_chunk', in_frame: 0, out_frame: 50, prompt: 'Opening fix.' });

  const res = model.promotePatchToClip(state, 1, pLead, 'BASE_B', 'OPEN_B');
  assert.equal(state.boxes.length, 3);
  assert.equal(res.promotedIndex, 1);
  assert.equal(state.boxes[1].id, res.promotedId);
  assert.equal(state.boxes[2].id, 'b');

  // Incoming bridge stays on the leading cut (before promoted clip at index 1), not the internal split seam (index 2)
  assert.equal(model.bridgeOf(state, 1)?.before, res.promotedId);
  assert.equal(model.bridgeOf(state, 2), undefined);

  // Incoming cut transition stays on the leading cut (before promoted clip at index 1), not index 2
  assert.equal(model.cutTransitionOf(state, 1)?.before, res.promotedId);
  assert.equal(model.cutTransitionOf(state, 1)?.type, 'cross_dissolve');
  assert.equal(model.cutTransitionOf(state, 2), null);
});

test('promotePatchToClip retargets and reconciles multi-track overlap_switches across 2-way and 3-way splits', () => {
  const makeTwoTrackDoc = (boxes, overlapSwitches) => makeDoc(boxes.map((b) => ({ first: '', last: '', ...b })), {
    requires: [tracks.FEATURE],
    tracks: [
      { id: 'v1', type: 'video', name: 'V1' },
      { id: 'v2', type: 'video', name: 'V2' },
    ],
    overlap_switches: overlapSwitches,
  });

  // 1. 3-way split: switch in middle span retargets to promoted middle clip; switch in after span retargets to after clip
  const s3 = model.parseState(makeTwoTrackDoc([
    { id: 'a', track: 'v1', start: 0, frames: 124, exact: true, cut: true, prompt: 'Base.', seed: 1 },
    { id: 'b1', track: 'v2', start: 40, frames: 40, exact: true, cut: true, prompt: 'Overlay mid.', seed: 2 },
    { id: 'b2', track: 'v2', start: 90, frames: 30, exact: true, cut: true, prompt: 'Overlay after.', seed: 3 },
  ], [
    { id: 'sw_mid', from: 'a', to: 'b1', at: 60, fade: 4, sound: 'a' },
    { id: 'sw_after', from: 'b2', to: 'a', at: 100, fade: 4, sound: 'a' },
  ]));
  const p3 = model.addPatch(s3, 0, { kind: 'ai_chunk', in_frame: 30, out_frame: 85, prompt: 'Mid fix.' });
  const res3 = model.promotePatchToClip(s3, 0, p3, 'BASE_A', 'PATCH_MID');
  const midId = res3.promotedId;
  const afterId = s3.boxes[2].id;
  const swMid = s3.overlap_switches.find((sw) => sw.id === 'sw_mid');
  const swAfter = s3.overlap_switches.find((sw) => sw.id === 'sw_after');
  assert.equal(swMid.from, midId);
  assert.equal(swMid.sound, midId);
  assert.equal(swAfter.to, afterId);
  assert.equal(swAfter.sound, afterId);
  tracks.validate(s3, (_, i) => model.visibleFrames(s3, i));

  // 2. 3-way split with partner overlapping all three pieces selects piece matching sw.at
  const sSpan = model.parseState(makeTwoTrackDoc([
    { id: 'a', track: 'v1', start: 0, frames: 124, exact: true, cut: true, prompt: 'Base.', seed: 1 },
    { id: 'b', track: 'v2', start: 10, frames: 100, exact: true, cut: true, prompt: 'Wide overlay.', seed: 2 },
  ], [
    { id: 'sw_span', from: 'a', to: 'b', at: 60, fade: 4, sound: 'a' },
  ]));
  const pSpan = model.addPatch(sSpan, 0, { kind: 'ai_chunk', in_frame: 30, out_frame: 85, prompt: 'Mid fix.' });
  const resSpan = model.promotePatchToClip(sSpan, 0, pSpan, 'BASE_A', 'PATCH_SPAN');
  assert.equal(sSpan.overlap_switches.length, 1);
  assert.equal(sSpan.overlap_switches[0].from, resSpan.promotedId);
  assert.equal(sSpan.overlap_switches[0].sound, resSpan.promotedId);
  tracks.validate(sSpan, (_, i) => model.visibleFrames(sSpan, i));

  // 3. Leading-edge 2-way split: switch in [0, 50) retargets from 'a' to the leading promoted clip ID
  const sLead = model.parseState(makeTwoTrackDoc([
    { id: 'a', track: 'v1', start: 0, frames: 124, exact: true, cut: true, prompt: 'Base.', seed: 1 },
    { id: 'b', track: 'v2', start: 10, frames: 35, exact: true, cut: true, prompt: 'Overlay lead.', seed: 2 },
  ], [
    { id: 'sw_lead', from: 'a', to: 'b', at: 25, fade: 4, sound: 'a' },
  ]));
  const pLead = model.addPatch(sLead, 0, { kind: 'ai_chunk', in_frame: 0, out_frame: 50, prompt: 'Lead fix.' });
  const resLead = model.promotePatchToClip(sLead, 0, pLead, 'BASE_A', 'PATCH_LEAD');
  assert.equal(sLead.overlap_switches.length, 1);
  assert.equal(sLead.overlap_switches[0].from, resLead.promotedId);
  assert.equal(sLead.overlap_switches[0].sound, resLead.promotedId);
  tracks.validate(sLead, (_, i) => model.visibleFrames(sLead, i));

  // 4. Trailing-edge 2-way split: switch overlapping only trailing half retargets to promoted trailing clip
  const sTrail = model.parseState(makeTwoTrackDoc([
    { id: 'a', track: 'v1', start: 0, frames: 124, exact: true, cut: true, prompt: 'Base.', seed: 1 },
    { id: 'b', track: 'v2', start: 70, frames: 40, exact: true, cut: true, prompt: 'Overlay trail.', seed: 2 },
  ], [
    { id: 'sw_trail', from: 'a', to: 'b', at: 90, fade: 4, sound: 'a' },
  ]));
  const pTrail = model.addPatch(sTrail, 0, { kind: 'ai_chunk', in_frame: 60, out_frame: 124, prompt: 'Trail fix.' });
  const resTrail = model.promotePatchToClip(sTrail, 0, pTrail, 'BASE_A', 'PATCH_TRAIL');
  assert.equal(sTrail.overlap_switches.length, 1);
  assert.equal(sTrail.overlap_switches[0].from, resTrail.promotedId);
  assert.equal(sTrail.overlap_switches[0].sound, resTrail.promotedId);
  tracks.validate(sTrail, (_, i) => model.visibleFrames(sTrail, i));
});

test('splitClipAt, branchFromFrame, and promotePatchToClip copy lora_overrides and memories as independent clones', () => {
  const sampleLoras = [
    { name: 'style/noir.safetensors', strength_model: 0.8, strength_clip: 0.6, enabled: true },
    { name: 'char/mara.safetensors', strength_model: 1.0, enabled: false },
  ];
  const sampleMemories = [
    { box: 'a', frame: 0, label: 'Hero wide' },
    { box: 'a', frame: 12, label: 'Close-up' },
  ];

  const assertIndependentMeta = (left, right, label) => {
    assert.equal(right.memory, 'selected', `${label}: memory mode preserved`);
    assert.deepEqual(right.lora_overrides, sampleLoras, `${label}: lora_overrides copied`);
    assert.deepEqual(right.memories, sampleMemories, `${label}: memories copied`);
    assert.notEqual(right.lora_overrides, left.lora_overrides, `${label}: lora_overrides array cloned`);
    assert.notEqual(right.memories, left.memories, `${label}: memories array cloned`);
    // Mutate right half and confirm left half is untouched
    right.lora_overrides[0].strength_model = 0.25;
    right.lora_overrides.push({ name: 'extra.safetensors', strength_model: 0.5, enabled: true });
    right.memories[0].label = 'Mutated';
    right.memories.push({ box: 'b', frame: 24, label: 'Extra' });
    assert.equal(left.lora_overrides.length, 2, `${label}: left lora_overrides length untouched`);
    assert.equal(left.lora_overrides[0].strength_model, 0.8, `${label}: left lora_overrides entry untouched`);
    assert.equal(left.memories.length, 2, `${label}: left memories length untouched`);
    assert.equal(left.memories[0].label, 'Hero wide', `${label}: left memories entry untouched`);
  };

  for (const mode of ['linear', 'tracks']) {
    const build = (boxes) => model.parseState(
      mode === 'tracks'
        ? trackedDoc(boxes.map((b, i) => ({ track: 'v1', start: i === 0 ? 0 : 124, ...b })))
        : makeDoc(boxes, { requires: [model.CLIP_EDITS_FEATURE] }),
    );

    // 1. Freeze clip split
    const sFreeze = build([
      {
        id: 'f1',
        frames: 48,
        exact: true,
        cut: true,
        prompt: 'Held pose.',
        seed: 11,
        memory: 'selected',
        memories: sampleMemories,
        lora_overrides: sampleLoras,
        freeze: { source_take: 'TAKE_F', source_frame: 10, frames: 48 },
      },
    ]);
    model.splitClipAt(sFreeze, 0, 24);
    assertIndependentMeta(sFreeze.boxes[0], sFreeze.boxes[1], `${mode}/freeze`);

    // 2. Rendered clip split (pinned take)
    const sRendered = build([
      {
        id: 'r1',
        frames: 124,
        cut: true,
        prompt: 'Styled shot.',
        seed: 22,
        memory: 'selected',
        memories: sampleMemories,
        lora_overrides: sampleLoras,
      },
    ]);
    model.splitClipAt(sRendered, 0, 60, 'TAKE_R1');
    assertIndependentMeta(sRendered.boxes[0], sRendered.boxes[1], `${mode}/rendered`);

    // 3. Unrendered clip split
    const sUnrendered = build([
      {
        id: 'u1',
        frames: 124,
        cut: true,
        prompt: 'Draft shot.',
        seed: 33,
        memory: 'selected',
        memories: sampleMemories,
        lora_overrides: sampleLoras,
      },
    ]);
    model.splitClipAt(sUnrendered, 0, 60, null);
    assertIndependentMeta(sUnrendered.boxes[0], sUnrendered.boxes[1], `${mode}/unrendered`);

    // 4. branchFromFrame archived tail
    const sBranch = build([
      {
        id: 'b1',
        frames: 124,
        cut: true,
        prompt: 'Branch source.',
        seed: 44,
        memory: 'selected',
        memories: sampleMemories,
        lora_overrides: sampleLoras,
      },
    ]);
    model.branchFromFrame(sBranch, 0, 73, 39, { archiveTail: true, activeTakeCreated: 'TAKE_B1' });
    assertIndependentMeta(sBranch.boxes[0], sBranch.boxes[2], `${mode}/branchFromFrame`);

    // 5. promotePatchToClip (3-way split: middle + after)
    const sPromote = build([
      {
        id: 'p1',
        frames: 124,
        cut: true,
        prompt: 'Promote source.',
        seed: 55,
        memory: 'selected',
        memories: sampleMemories,
        lora_overrides: sampleLoras,
      },
    ]);
    const pid = model.addPatch(sPromote, 0, { kind: 'ai_chunk', in_frame: 24, out_frame: 80, prompt: 'Middle fix.' });
    model.promotePatchToClip(sPromote, 0, pid, 'BASE_P1', 'PATCH_P1');
    assertIndependentMeta(sPromote.boxes[0], sPromote.boxes[1], `${mode}/promote-middle`);
    assertIndependentMeta(sPromote.boxes[0], sPromote.boxes[2], `${mode}/promote-after`);
  }
});

test('insertFreezeFrame at f === tIn fixes continuing seams, preserves exact duration, and retargets cut transitions/bridges', () => {
  for (const mode of ['linear', 'tracks']) {
    // 1. Continuing clip at f === tIn: sets box.cut = true, box.exact = true, preserves frames, no carryConflictBlocker, and freezeBox has no lora_overrides/memories
    const contState = model.parseState(
      mode === 'tracks'
        ? trackedDoc([
          { id: 'a', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'A.', seed: 1 },
          {
            id: 'b',
            track: 'v1',
            start: 124,
            frames: 68,
            cut: false,
            prompt: 'B continues.',
            seed: 2,
            memory: 'selected',
            memories: [{ box: 'a', frame: 0, label: 'Hero wide' }],
            lora_overrides: [{ name: 'style.safetensors', strength_model: 0.7, enabled: true }],
          },
        ])
        : makeDoc([
          { id: 'a', frames: 124, cut: true, prompt: 'A.', seed: 1 },
          {
            id: 'b',
            frames: 68,
            cut: false,
            prompt: 'B continues.',
            seed: 2,
            memory: 'selected',
            memories: [{ box: 'a', frame: 0, label: 'Hero wide' }],
            lora_overrides: [{ name: 'style.safetensors', strength_model: 0.7, enabled: true }],
          },
        ], { requires: [model.CLIP_EDITS_FEATURE] }),
    );

    const res = model.insertFreezeFrame(contState, 1, 0, 'TAKE_B', 24);
    assert.equal(res.split, false);
    assert.equal(res.freezeIndex, 1);
    assert.equal(contState.boxes.length, 3);
    const freezeBox = contState.boxes[1];
    const targetBox = contState.boxes[2];
    assert.equal(freezeBox.id, res.freezeId);
    assert.equal(freezeBox.cut, true);
    assert.equal(freezeBox.memory, 'off');
    assert.equal(freezeBox.lora_overrides, undefined);
    assert.equal(freezeBox.memories, undefined);
    assert.equal(targetBox.id, 'b');
    assert.equal(targetBox.cut, true);
    assert.equal(targetBox.exact, true);
    assert.equal(targetBox.frames, 68);
    assert.equal(model.carryConflictBlocker(contState, 2, 39), null);
    if (mode === 'tracks') {
      assert.equal(freezeBox.start, 124);
      assert.equal(targetBox.start, 148);
      tracks.validate(contState, (_, i) => model.visibleFrames(contState, i));
    }

    // 2. Cut clip with incoming cut_transition and bridge at f === tIn: retargets both to freezeBox.id and retains after normalize
    const cutState = model.parseState(
      mode === 'tracks'
        ? trackedDoc([
          { id: 'a', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'A.', seed: 1 },
          { id: 'b', track: 'v1', start: 124, frames: 90, cut: true, prompt: 'B cut.', seed: 2 },
        ], {
          bridges: [{ before: 'b', mode: 'insert', frames: 22, prompt: 'Bridge A->B.' }],
          cut_transitions: [{ before: 'b', type: 'cross_dissolve', frames: 12, audio_offset: -6, audio_crossfade: 4 }],
        })
        : makeDoc([
          { id: 'a', frames: 124, cut: true, prompt: 'A.', seed: 1 },
          { id: 'b', frames: 90, cut: true, prompt: 'B cut.', seed: 2 },
        ], {
          requires: [model.CLIP_EDITS_FEATURE, 'cut-transitions-1'],
          bridges: [{ before: 'b', mode: 'insert', frames: 22, prompt: 'Bridge A->B.' }],
          cut_transitions: [{ before: 'b', type: 'cross_dissolve', frames: 12, audio_offset: -6, audio_crossfade: 4 }],
        }),
    );

    const cutRes = model.insertFreezeFrame(cutState, 1, 0, 'TAKE_B', 24);
    assert.equal(cutRes.freezeIndex, 1);
    assert.equal(cutState.boxes[1].id, cutRes.freezeId);
    assert.equal(cutState.boxes[2].id, 'b');
    assert.equal(cutState.boxes[2].cut, true);
    assert.equal(cutState.boxes[2].exact, undefined);
    assert.equal(cutState.boxes[2].frames, 90);
    assert.equal(cutState.bridges.length, 1);
    assert.equal(cutState.bridges[0].before, cutRes.freezeId);
    assert.equal(model.bridgeOf(cutState, 1)?.before, cutRes.freezeId);
    assert.equal(model.bridgeOf(cutState, 2), undefined);
    assert.equal(cutState.cut_transitions.length, 1);
    assert.equal(cutState.cut_transitions[0].before, cutRes.freezeId);
    assert.equal(model.cutTransitionOf(cutState, 1)?.before, cutRes.freezeId);
    assert.equal(model.cutTransitionOf(cutState, 2), null);
    if (mode === 'tracks') {
      tracks.validate(cutState, (_, i) => model.visibleFrames(cutState, i));
    }
  }
});

test('insertFreezeFrame at f === tOut converts an immediately continuing follower clip to a cut and preserves its exact duration', () => {
  for (const mode of ['linear', 'tracks']) {
    const state = model.parseState(
      mode === 'tracks'
        ? trackedDoc([
          { id: 'a', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'A.', seed: 1 },
          { id: 'b', track: 'v1', start: 124, frames: 68, cut: false, prompt: 'B continues.', seed: 2 },
        ])
        : makeDoc([
          { id: 'a', frames: 124, cut: true, prompt: 'A.', seed: 1 },
          { id: 'b', frames: 68, cut: false, prompt: 'B continues.', seed: 2 },
        ], { requires: [model.CLIP_EDITS_FEATURE] }),
    );

    const res = model.insertFreezeFrame(state, 0, 124, 'TAKE_A', 24);
    assert.equal(res.split, false);
    assert.equal(res.freezeIndex, 1);
    assert.equal(state.boxes.length, 3);
    const freezeBox = state.boxes[1];
    const follower = state.boxes[2];
    assert.equal(freezeBox.id, res.freezeId);
    assert.equal(freezeBox.cut, true);
    assert.equal(follower.id, 'b');
    assert.equal(follower.cut, true);
    assert.equal(follower.exact, true);
    assert.equal(follower.frames, 68);
    assert.equal(model.carryConflictBlocker(state, 2, 39), null);
    if (mode === 'tracks') {
      assert.equal(freezeBox.start, 124);
      assert.equal(follower.start, 148);
      tracks.validate(state, (_, i) => model.visibleFrames(state, i));
    }
  }
});

test('insertFreezeFrame handles normalize context, Clip 0 scene anchor retargeting, pre-freeze played length, stale seams, and 3-clip continuation chains', () => {
  // 1a. Un-sized continuing clip (frames: null) never becomes NaN when normalize runs with or without options.context
  const unsizedState = model.parseState(makeDoc([
    { id: 'a', frames: 124, cut: true, prompt: 'A.', seed: 1 },
    { id: 'b', frames: null, cut: false, prompt: 'B unsized.', seed: 2 },
  ], { requires: [model.CLIP_EDITS_FEATURE] }));
  unsizedState.boxes[1].frames = null;
  model.insertFreezeFrame(unsizedState, 0, 60, 'TAKE_A', 24);
  assert.equal(Number.isFinite(unsizedState.boxes[3].frames), true);
  assert.equal(unsizedState.boxes[3].frames, model.defaultFrames(false, 39));

  // Un-sized continuing follower at f === tOut gets default fresh frames without spurious exact: true
  const unsizedFollow = model.parseState(makeDoc([
    { id: 'a', frames: 124, cut: true, prompt: 'A.', seed: 1 },
    { id: 'b', frames: null, cut: false, prompt: 'B unsized.', seed: 2 },
  ], { requires: [model.CLIP_EDITS_FEATURE] }));
  unsizedFollow.boxes[1].frames = null;
  model.insertFreezeFrame(unsizedFollow, 0, 124, 'TAKE_A', 24, { context: 90 });
  assert.equal(unsizedFollow.boxes[2].cut, true);
  assert.equal(unsizedFollow.boxes[2].exact, undefined);
  assert.equal(unsizedFollow.boxes[2].frames, model.defaultFrames(true, 90));

  // Calling normalize(state) directly without context also defaults safely without producing NaN
  const directNorm = model.parseState(makeDoc([
    { id: 'a', frames: 124, cut: true, prompt: 'A.', seed: 1 },
    { id: 'b', frames: null, cut: false, prompt: 'B unsized.', seed: 2 },
  ]));
  directNorm.boxes[1].frames = null;
  model.normalize(directNorm);
  assert.equal(Number.isFinite(directNorm.boxes[1].frames), true);

  // 1b. At f === tIn on Clip 0 (scene start without new_scene), retargets accepted Scene 1 anchor to freezeBox.id
  const anchorFile = { filename: 'scene1_first.png', subfolder: '', type: 'output' };
  const anchorState = model.parseState(makeDoc([
    {
      id: 'a',
      frames: 124,
      cut: true,
      prompt: 'Opening shot.',
      seed: 1,
      previews: [{ target: { kind: 'first' }, guide: anchorFile }],
    },
    { id: 'b', frames: 68, cut: false, prompt: 'Continues.', seed: 2 },
  ], {
    requires: [model.CLIP_EDITS_FEATURE],
    continuity: {
      version: 1,
      anchors: [{
        scene: 'a',
        box: 'a',
        target: { kind: 'first' },
        file: anchorFile,
        sha256: 'a'.repeat(64),
        revision: 1,
      }],
    },
  }));
  const anchorRes = model.insertFreezeFrame(anchorState, 0, 0, 'TAKE_A', 24);
  assert.equal(anchorState.continuity.anchors.length, 1);
  assert.equal(anchorState.continuity.anchors[0].scene, anchorRes.freezeId);
  assert.equal(anchorState.continuity.anchors[0].box, 'a');

  // 2a. Un-normalized continuing clip (frames: 70 playing 68f) in tracks mode preserves 68f without overlapping follower
  const unnormTracks = model.parseState(trackedDoc([
    { id: 'a', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'A.', seed: 1 },
    { id: 'b', track: 'v1', start: 124, frames: 70, cut: false, prompt: 'B un-normalized.', seed: 2 },
    { id: 'c', track: 'v1', start: 192, frames: 68, cut: true, prompt: 'C adjacent.', seed: 3 },
  ]));
  model.insertFreezeFrame(unnormTracks, 1, 0, 'TAKE_B', 24);
  assert.equal(unnormTracks.boxes[2].id, 'b');
  assert.equal(unnormTracks.boxes[2].cut, true);
  assert.equal(unnormTracks.boxes[2].exact, true);
  assert.equal(unnormTracks.boxes[2].frames, 68);
  assert.equal(unnormTracks.boxes[2].start, 148);
  assert.equal(unnormTracks.boxes[3].start, 216);
  tracks.validate(unnormTracks, (_, i) => model.visibleFrames(unnormTracks, i));

  // Same for f === tOut before an un-normalized continuing follower (frames: 73 playing 68f)
  const unnormFollow = model.parseState(trackedDoc([
    { id: 'a', track: 'v1', start: 0, frames: 124, cut: true, prompt: 'A.', seed: 1 },
    { id: 'b', track: 'v1', start: 124, frames: 73, cut: false, prompt: 'B un-normalized.', seed: 2 },
    { id: 'c', track: 'v1', start: 192, frames: 68, cut: true, prompt: 'C adjacent.', seed: 3 },
  ]));
  model.insertFreezeFrame(unnormFollow, 0, 124, 'TAKE_A', 24);
  assert.equal(unnormFollow.boxes[2].frames, 68);
  assert.equal(unnormFollow.boxes[2].exact, true);
  assert.equal(unnormFollow.boxes[2].cut, true);
  tracks.validate(unnormFollow, (_, i) => model.visibleFrames(unnormFollow, i));

  // 2b. Linear Clip 0 with cut: false and un-normalized frames: 120 (playing 124f) stays 124f without spurious exact: true
  const linearClip0 = model.parseState(makeDoc([
    { id: 'a', frames: 120, cut: false, prompt: 'Clip 0.', seed: 1 },
  ], { requires: [model.CLIP_EDITS_FEATURE] }));
  model.insertFreezeFrame(linearClip0, 0, 0, 'TAKE_A', 24);
  assert.equal(linearClip0.boxes[1].id, 'a');
  assert.equal(linearClip0.boxes[1].cut, true);
  assert.equal(linearClip0.boxes[1].frames, 124);
  assert.equal(linearClip0.boxes[1].exact, undefined);

  // 2c. Imported continuing clip does not receive spurious exact: true
  const importedFollow = model.parseState(makeDoc([
    { id: 'a', frames: 124, cut: true, prompt: 'A.', seed: 1 },
    { id: 'b', frames: 68, cut: false, imported: true, prompt: 'Imported B.', seed: 2 },
  ], { requires: [model.CLIP_EDITS_FEATURE] }));
  model.insertFreezeFrame(importedFollow, 0, 124, 'TAKE_A', 24);
  assert.equal(importedFollow.boxes[2].cut, true);
  assert.equal(importedFollow.boxes[2].frames, 68);
  assert.equal(importedFollow.boxes[2].exact, undefined);

  // 3. 3-clip continuation chain A -> B(cut:false) -> C(cut:false): preserves B's length without silently
  //    cascading cuts to C, surfacing drop_conflict (and carry_conflict when B < context) quick-fix actions.
  const chainState = model.parseState(makeDoc([
    { id: 'a', frames: 124, cut: true, prompt: 'A.', seed: 1 },
    { id: 'b', frames: 68, cut: false, prompt: 'B continues A.', seed: 2 },
    { id: 'c', frames: 68, cut: false, prompt: 'C continues B.', seed: 3 },
  ], { requires: [model.CLIP_EDITS_FEATURE] }));
  model.insertFreezeFrame(chainState, 1, 0, 'TAKE_B', 24);
  assert.equal(chainState.boxes[2].id, 'b');
  assert.equal(chainState.boxes[2].cut, true);
  assert.equal(chainState.boxes[2].exact, true);
  assert.equal(chainState.boxes[2].frames, 68);
  assert.equal(chainState.boxes[3].id, 'c');
  assert.equal(chainState.boxes[3].cut, false);
  const dropBlocker = model.dropConflictBlocker(chainState, 3, 39);
  assert.equal(dropBlocker?.code, 'drop_conflict');
  assert.deepEqual(dropBlocker.actions.map((a) => a.id), ['set_cut', 'snap_to_grid']);
  assert.deepEqual(dropBlocker.actions[0].params, { index: 3, cut: true });
  assert.deepEqual(dropBlocker.actions[1].params, { index: 2, frames: 73 });

  const shortChain = model.parseState(makeDoc([
    { id: 'a', frames: 124, cut: true, prompt: 'A.', seed: 1 },
    { id: 'b', frames: 34, cut: false, prompt: 'Short B.', seed: 2 },
    { id: 'c', frames: 68, cut: false, prompt: 'C continues short B.', seed: 3 },
  ], { requires: [model.CLIP_EDITS_FEATURE] }));
  model.insertFreezeFrame(shortChain, 0, 124, 'TAKE_A', 24, { context: 39 });
  assert.equal(shortChain.boxes[2].cut, true);
  assert.equal(shortChain.boxes[2].exact, true);
  assert.equal(shortChain.boxes[2].frames, 34);
  assert.equal(shortChain.boxes[3].cut, false);
  const carryBlocker = model.carryConflictBlocker(shortChain, 3, 39);
  assert.equal(carryBlocker?.code, 'carry_conflict');
  assert.deepEqual(carryBlocker.actions.map((a) => a.id), ['set_cut', 'set_frames']);
  assert.deepEqual(carryBlocker.actions[0].params, { index: 3, cut: true });
  assert.deepEqual(carryBlocker.actions[1].params, { index: 2, frames: 39 });

  // 4. Stale inactive bridges / cut_transitions on a continuing clip (!wasCut) are stripped instead of resurrected
  const staleState = model.parseState(makeDoc([
    { id: 'a', frames: 124, cut: true, prompt: 'A.', seed: 1 },
    { id: 'b', frames: 68, cut: false, prompt: 'B continues.', seed: 2 },
  ], {
    requires: [model.CLIP_EDITS_FEATURE, 'cut-transitions-1'],
    bridges: [{ before: 'b', mode: 'insert', frames: 22, prompt: 'Stale bridge.' }],
    cut_transitions: [{ before: 'b', type: 'cross_dissolve', frames: 12 }],
  }));
  model.insertFreezeFrame(staleState, 1, 0, 'TAKE_B', 24);
  assert.deepEqual(staleState.bridges, []);
  assert.deepEqual(staleState.cut_transitions, []);
});


