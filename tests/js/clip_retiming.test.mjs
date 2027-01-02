import test from 'node:test';
import assert from 'node:assert/strict';

import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import { captureWindows, resolveWindows, outputWindows, coalesceWindows, timelineAudioParts, lockEligibility } from '../../web/h3c_audio_windows.mjs';
import { buildSequencePlaylist } from '../../web/h3c_sequence_player.mjs';
import { conformTimedText } from '../../web/h3c_timed_text.mjs';
import { bridgeBadges } from '../../web/h3c_bridges.mjs';
import {
  parseCustomSpeedInput,
  formatClipSpeedInputValue,
  applyClipRetimeEdit,
  commitCustomSpeedInput,
} from '../../web/h3c_retime_controls.mjs';
import { EditHistory, historyShortcut } from '../../web/h3c_history.mjs';
import { TimelineEditor } from '../../web/h3c_timeline_editor.mjs';
import { installDom } from '../web/fake_dom.mjs';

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

  // Item 14: setting audio_pitch_preserve: false at speed 1.0 drops the meaningless flag
  model.setClipRetime(state, 0, { speed: 1.0, reverse: true, audio_pitch_preserve: false });
  assert.equal('audio_pitch_preserve' in state.boxes[0], false);
  assert.equal(state.boxes[0].reverse, true);
});

test('item 6: timelineOffsetToSourceFrame, locateClipAtFrame, splitClipAt, trimClip, slideSeam, branch, freeze, and tracks reconcile', () => {
  // 1. timelineOffsetToSourceFrame for slow (0.5x) and reversed clips
  const mapState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'b1', frames: 48, exact: true, speed: 0.5, prompt: 'Slow' },
      { id: 'b2', frames: 48, exact: true, cut: true, trim_in: 10, trim_out: 40, reverse: true, prompt: 'Rev' },
    ],
  }));
  assert.equal(model.timelineOffsetToSourceFrame(mapState, 0, 0), 0);
  assert.equal(model.timelineOffsetToSourceFrame(mapState, 0, 48), 24);
  assert.equal(model.timelineOffsetToSourceFrame(mapState, 1, 0), 40);
  assert.equal(model.timelineOffsetToSourceFrame(mapState, 1, 10), 30);
  assert.equal(model.timelineOffsetToSourceFrame(mapState, 1, 30), 10);

  // 2. splitClipAt on 0.5x slow clip in tracks mode propagates speed and avoids overlap
  const tState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 't1', name: 'V1', type: 'video' }],
    boxes: [
      { id: 'b1', track: 't1', start: 0, frames: 48, exact: true, speed: 0.5, source_take: 'T1', prompt: 'Slow' },
    ],
  }));
  const split = model.splitClipAt(tState, 0, 24, 'T1');
  assert.equal(tState.boxes.length, 2);
  const left = tState.boxes[split.leftIndex];
  const right = tState.boxes[split.rightIndex];
  assert.equal(model.clipSpeed(left), 0.5);
  assert.equal(model.clipSpeed(right), 0.5);
  assert.equal(right.start, left.start + model.visibleFrames(tState, split.leftIndex));

  // 3. splitClipAt on reversed clip swaps source intervals so left plays tail reversed and right plays head reversed
  const revState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 't1', name: 'V1', type: 'video' }],
    boxes: [
      { id: 'b1', track: 't1', start: 0, frames: 48, exact: true, reverse: true, source_take: 'T1', prompt: 'Rev' },
    ],
  }));
  const revSplit = model.splitClipAt(revState, 0, 20, 'T1');
  assert.equal(revState.boxes[revSplit.leftIndex].trim_in, 20);
  assert.equal(revState.boxes[revSplit.leftIndex].trim_out, undefined);
  assert.equal(revState.boxes[revSplit.rightIndex].trim_in, undefined);
  assert.equal(revState.boxes[revSplit.rightIndex].trim_out, 20);
  assert.equal(revState.boxes[revSplit.rightIndex].start, model.visibleFrames(revState, revSplit.leftIndex));

  // 4. trimClip on slow clip in tracks mode shifts start by retimed visible delta without overlap
  const trimState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 't1', name: 'V1', type: 'video' }],
    boxes: [
      { id: 'b1', track: 't1', start: 0, frames: 48, exact: true, speed: 0.5, prompt: 'Slow' },
    ],
  }));
  model.trimClip(trimState, 0, { trim_in: 10 });
  assert.equal(trimState.boxes[0].trim_in, 10);
  assert.equal(trimState.boxes[0].start, 20);

  // 5. slideSeam supports retimed clips (speed != 1 and reverse) while preserving total visible duration
  const slideState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'b1', frames: 48, exact: true, speed: 0.5, trim_out: 44, prompt: 'Slow' },
      { id: 'b2', frames: 48, exact: true, cut: true, trim_in: 10, prompt: 'Next' },
    ],
  }));
  const totalBefore = model.visibleFrames(slideState, 0) + model.visibleFrames(slideState, 1);
  const res = model.slideSeam(slideState, 0, 1, 4);
  assert.equal(res.delta, 4);
  assert.equal(slideState.boxes[0].trim_out, 46); // +2 source frames at 0.5x = +4 timeline frames
  assert.equal(slideState.boxes[1].trim_in, 14); // +4 source frames at 1x = -4 timeline frames
  assert.equal(model.visibleFrames(slideState, 0) + model.visibleFrames(slideState, 1), totalBefore);

  // 6. branchFromFrame and insertFreezeFrame on reversed clip keep correct source halves and tracks positions
  const brState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'b1', frames: 48, exact: true, reverse: true, source_take: 'T1', prompt: 'Rev' },
    ],
  }));
  model.branchFromFrame(brState, 0, 20, 39, { activeTakeCreated: 'T1' });
  assert.equal(brState.boxes[0].trim_in, 20);
  assert.equal(brState.boxes[0].trim_out, undefined);

  const frState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'b1', frames: 48, exact: true, speed: 0.5, reverse: true, source_take: 'T1', prompt: 'Slow rev' },
    ],
  }));
  model.insertFreezeFrame(frState, 0, 20, 'T1', 24);
  assert.equal(frState.boxes.length, 3);
  assert.equal(frState.boxes[0].trim_in, 20);
  assert.equal(frState.boxes[1].freeze.source_frame, 20);
  assert.equal(frState.boxes[2].trim_out, 20);
});

test('item 10: timelineAudioParts visibleBoxFrames and SequencePlayer unstacked retiming clamping', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'b1', frames: 48, exact: true, speed: 0.5, prompt: 'Slow' },
      { id: 'b2', frames: 48, exact: true, cut: true, trim_in: 10, trim_out: 15, speed: 2.0, prompt: 'Half-up 5/2 -> 3' },
      { id: 'b3', frames: 48, exact: true, cut: true, speed: 0.5, freeze: { source_take: 'T1', source_frame: 0, frames: 24 }, prompt: 'Freeze ignores speed' },
    ],
  }));
  const parts = timelineAudioParts(state);
  assert.equal(parts.length, 3);
  assert.equal(parts[0].frames, 96);
  assert.equal(parts[1].frames, 3);
  assert.equal(parts[2].frames, 24);

  // Unstacked SequencePlayer clamps sourceStartSec/sourceEndSec and exposes playbackRate/reverse
  const revState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'b1', frames: 48, exact: true, trim_in: 12, trim_out: 36, speed: 0.5, reverse: true, prompt: 'Slow rev' },
    ],
  }));
  const status = {
    boxes: [
      { id: 'b1', has_video: true, frames: 48, video: { filename: 'seg_001.mp4', type: 'output' } },
    ],
  };
  const playlist = buildSequencePlaylist(revState, status, (f) => `/view/${f?.filename ?? f}`);
  assert.equal(playlist.segments.length, 1);
  const p = playlist.segments[0];
  assert.equal(p.playbackRate, 0.5);
  assert.equal(p.reverse, true);
  assert.equal(p.sourceStartSec, 12 / 24);
  assert.equal(p.sourceEndSec, 36 / 24);
  assert.equal(playlist.totalDuration, 48 / 24);
});

test('item 13: bridgeBadges reports edited badge for retimed clip', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'b1', frames: 48, exact: true, speed: 0.5, prompt: 'Slow' },
      { id: 'b2', frames: 48, exact: true, cut: true, prompt: 'Next' },
    ],
  }));
  const badges = bridgeBadges(state, 1, { id: 'b2', bridge: { status: 'missing' } }, { before: 'b2', frames: 12 });
  assert.ok(badges.some((b) => b.kind === 'edited'));
});

test('round 2: branchFromFrame reversed bounds reject tOut and accept tIn without 0-frame clip', () => {
  const base = {
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [{ id: 'b1', frames: 100, exact: true, reverse: true, source_take: 'T1', prompt: 'Rev' }],
  };
  const sStart = model.parseState(JSON.stringify(base));
  assert.throws(() => model.branchFromFrame(sStart, 0, 100, 39, { activeTakeCreated: 'T1' }));

  const sEnd = model.parseState(JSON.stringify(base));
  const res = model.branchFromFrame(sEnd, 0, 0, 39, { activeTakeCreated: 'T1' });
  assert.equal(res.branchIndex, 1);
  assert.equal(sEnd.boxes[0].trim_in, undefined);
  assert.equal(sEnd.boxes[0].trim_out, undefined);
  assert.equal(model.visibleFrames(sEnd, 0), 100);
});

test('round 2: splitClipAt in tracks mode resolves 1-frame superadditive overlap on 0.75x midpoint split', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 'v1', type: 'video', name: 'V1' }],
    boxes: [
      { id: 'b1', track: 'v1', start: 0, frames: 124, exact: true, speed: 0.75, source_take: 'T1', prompt: 'Slow' },
      { id: 'b2', track: 'v1', start: 165, frames: 48, exact: true, cut: true, prompt: 'Next' },
    ],
  }));
  // Midpoint 62f splits 124f -> 62f + 62f -> 83f + 83f = 166f visible (1f superadditive)
  model.splitClipAt(state, 0, 62, 'T1');
  const b0End = state.boxes[0].start + model.visibleFrames(state, 0);
  const b1End = state.boxes[1].start + model.visibleFrames(state, 1);
  assert.equal(state.boxes[1].start, b0End);
  assert.ok(state.boxes[2].start >= b1End, `expected b2.start (${state.boxes[2].start}) >= b1End (${b1End})`);
});

test('round 2: classifyRangeSelection and promotePatchToClip respect speed and reverse', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 'v1', type: 'video', name: 'V1' }],
    boxes: [
      {
        id: 'b1',
        track: 'v1',
        start: 0,
        frames: 100,
        exact: true,
        speed: 0.5,
        reverse: true,
        source_take: 'T1',
        prompt: 'Slow rev',
        patches: [{ id: 'p1', kind: 'ai_chunk', in_frame: 20, out_frame: 40, source_take: 'TP1' }],
      },
    ],
  }));
  // Timeline [0, 40) on 0.5x reversed [0, 100) maps to source [80, 100)
  const cls = model.classifyRangeSelection(state, 0, 40);
  assert.equal(cls.kind, 'clip');
  assert.equal(cls.localIn, 80);
  assert.equal(cls.localOut, 100);

  // Promoting [20, 40) on reversed 0.5x clip puts [40, 100) first (120f), [20, 40) middle (40f), [0, 20) last (40f)
  const promoted = model.promotePatchToClip(state, 0, 'p1', 'T1', 'TP1');
  assert.equal(promoted.indices.length, 3);
  assert.equal(state.boxes[0].trim_in, 40);
  assert.equal(state.boxes[0].trim_out, undefined);
  assert.equal(state.boxes[0].start, 0);
  assert.equal(state.boxes[1].trim_in, 20);
  assert.equal(state.boxes[1].trim_out, 40);
  assert.equal(state.boxes[1].start, 120);
  assert.equal(state.boxes[2].trim_in, undefined);
  assert.equal(state.boxes[2].trim_out, 20);
  assert.equal(state.boxes[2].start, 160);
});

test('round 2: SequencePlayer playlist key changes on 1x reverse toggle and isLoopTrimActive skips reversed closing clip', () => {
  const fwdState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'b1', frames: 48, exact: true, prompt: 'A' },
      { id: 'b2', frames: 48, exact: true, cut: true, loop_to_start: true, prompt: 'B' },
    ],
  }));
  const revState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'b1', frames: 48, exact: true, reverse: true, prompt: 'A' },
      { id: 'b2', frames: 48, exact: true, cut: true, loop_to_start: true, reverse: true, prompt: 'B' },
    ],
  }));
  assert.equal(model.isLoopTrimActive(fwdState), true);
  assert.equal(model.isLoopTrimActive(revState), false);

  const status = {
    boxes: [
      { id: 'b1', has_video: true, frames: 48, video: { filename: 'seg_001.mp4', type: 'output' } },
      { id: 'b2', has_video: true, frames: 48, video: { filename: 'seg_002.mp4', type: 'output' } },
    ],
  };
  const plFwd = buildSequencePlaylist(fwdState, status, (f) => `/view/${f?.filename ?? f}`);
  const plRev = buildSequencePlaylist(revState, status, (f) => `/view/${f?.filename ?? f}`);
  assert.notEqual(plFwd.key, plRev.key);
});

test('setClipRetime and reversed splitClipAt reconcile markers accurately', () => {
  const state = {
    version: 1,
    boxes: [
      { id: 'c1', frames: 48, exact: true, seed: 1, prompt: 'A' },
      { id: 'c2', frames: 48, exact: true, cut: true, seed: 2, prompt: 'B' },
    ],
    markers: [
      { id: 'm1', frame: 24, label: 'Mid c1' },
      { id: 'm2', frame: 60, label: 'In c2' },
    ],
  };

  // Speeding c1 up to 2.0x halves visible frames (48 -> 24): m1 maps 24 -> 12, m2 ripples 60 -> 36.
  model.setClipRetime(state, 0, { speed: 2.0 });
  assert.deepEqual(
    state.markers.map((m) => [m.id, m.frame]),
    [['m1', 12], ['m2', 36]],
  );

  // Slowing c1 down to 0.5x expands visible frames (24 -> 96): m1 maps 12 -> 48, m2 ripples 36 -> 108.
  model.setClipRetime(state, 0, { speed: 0.5 });
  assert.deepEqual(
    state.markers.map((m) => [m.id, m.frame]),
    [['m1', 48], ['m2', 108]],
  );

  // Resetting c1 back to 1.0x restores visible frames (96 -> 48): m1 -> 24, m2 -> 60.
  model.setClipRetime(state, 0, { reset: true });
  assert.deepEqual(
    state.markers.map((m) => [m.id, m.frame]),
    [['m1', 24], ['m2', 60]],
  );

  // Reversing c1 keeps m1 locked to source frame 24 (offset 47 - 24 = 23) and m2 at 60.
  model.setClipRetime(state, 0, { reverse: true });
  assert.deepEqual(
    state.markers.map((m) => [m.id, m.frame]),
    [['m1', 23], ['m2', 60]],
  );

  // Splitting reversed c1 [0, 48) at source frame 36 (timeline offset 12) keeps m1 at frame 23 in right half.
  model.splitClipAt(state, 0, 36, 'take_1');
  assert.deepEqual(
    state.markers.map((m) => [m.id, m.frame]),
    [['m1', 23], ['m2', 60]],
  );
});

test('retimed audioBoxSpans, timelineAudioParts, and outputWindows align locked and through_bridges soundtracks', () => {
  const file = { type: 'input', subfolder: '', filename: 'score.wav' };
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'audio-through-bridges-1'],
    boxes: [
      { id: 'b_slow', frames: 48, exact: true, speed: 0.5, prompt: 'Slow 4s' },
      { id: 'b_fast', frames: 96, exact: true, cut: true, speed: 2.0, prompt: 'Fast 2s' },
    ],
    bridges: [{ before: 'b_fast', frames: 24, mode: 'insert', seed: 1, prompt: '' }],
    audio_clips: [
      { slot: 'audio1', file, start: 0, source_start: 0, duration: 7, through_bridges: true },
    ],
  }));

  const spans = model.audioBoxSpans(state);
  assert.deepEqual(spans, [
    { id: 'b_slow', start: 0, duration: 4, base_duration: 2 },
    { id: 'b_fast', start: 4, duration: 2, base_duration: 4, inserted: 1 },
  ]);

  const parts = timelineAudioParts(state);
  assert.equal(parts.length, 3);
  assert.equal(parts[0].coverage[0].speed, 0.5);
  assert.equal(parts[0].coverage[0].visible_frames, 96);
  assert.equal(parts[2].coverage[0].speed, 2.0);
  assert.equal(parts[2].coverage[0].visible_frames, 48);

  // through_bridges spans full 7s output without truncation or overlap
  const clip = state.audio_clips[0];
  const resolved = resolveWindows(clip, spans);
  const out = coalesceWindows(outputWindows(clip, resolved, parts));
  assert.equal(out.length, 1);
  assert.equal(out[0].start, 0);
  assert.equal(out[0].source_start, 0);
  assert.equal(out[0].duration, 7);

  // Locked clip on trimmed + slowed clip + reversed clip preserves exact visible windows and inverts reversed offsets
  const revState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'box-audio-windows-1'],
    boxes: [
      { id: 'b_slow_trim', frames: 96, exact: true, trim_in: 24, trim_out: 72, speed: 0.5, prompt: 'Trimmed slow 4s' },
      { id: 'b_rev', frames: 96, exact: true, cut: true, reverse: true, prompt: 'Reversed 4s' },
    ],
    bridges: [{ before: 'b_rev', frames: 24, mode: 'insert', seed: 1, prompt: '' }],
    audio_clips: [
      { slot: 'audio1', file, start: 0, source_start: 0, duration: 8 },
    ],
  }));
  const revSpans = model.audioBoxSpans(revState);
  assert.deepEqual(revSpans, [
    { id: 'b_slow_trim', start: 0, duration: 4 },
    { id: 'b_rev', start: 4, duration: 4, inserted: 1 },
  ]);
  const lockedClip = {
    ...revState.audio_clips[0],
    box_windows: captureWindows(revState.audio_clips[0], revSpans, { file }),
  };
  const revResolved = resolveWindows(lockedClip, revSpans);
  const revParts = timelineAudioParts(revState);
  const revOut = outputWindows(lockedClip, revResolved, revParts);
  assert.equal(revOut.length, 2);
  assert.deepEqual(
    { box: revOut[0].box, start: revOut[0].start, source_start: revOut[0].source_start, duration: revOut[0].duration, source_duration: revOut[0].source_duration, speed: revOut[0].speed },
    { box: 'b_slow_trim', start: 0, source_start: 1, duration: 4, source_duration: 2, speed: 0.5 },
  );
  assert.deepEqual(
    { box: revOut[1].box, start: revOut[1].start, source_start: revOut[1].source_start, duration: revOut[1].duration, reverse: revOut[1].reverse },
    { box: 'b_rev', start: 5, source_start: 4, duration: 4, reverse: true },
  );
});

test('sourceFrameToTimelineOffset and timelineOffsetToSourceFrame round-trip across speeds, reverse, trim, and freeze', () => {
  const cases = [
    { label: '0.25x forward', box: { id: 'b0', frames: 48, exact: true, speed: 0.25, prompt: 'A' } },
    { label: '0.5x forward trimmed', box: { id: 'b1', frames: 73, exact: true, trim_in: 10, trim_out: 50, speed: 0.5, prompt: 'B' } },
    { label: '1.5x forward trimmed', box: { id: 'b2', frames: 73, exact: true, trim_in: 5, trim_out: 68, speed: 1.5, prompt: 'C' } },
    { label: '2.0x forward half-up tie', box: { id: 'b3', frames: 48, exact: true, trim_in: 10, trim_out: 15, speed: 2.0, prompt: 'D' } },
    { label: '1.0x reversed trimmed', box: { id: 'b4', frames: 48, exact: true, trim_in: 10, trim_out: 40, reverse: true, prompt: 'E' } },
    { label: '0.5x reversed trimmed', box: { id: 'b5', frames: 48, exact: true, trim_in: 10, trim_out: 40, speed: 0.5, reverse: true, prompt: 'F' } },
    { label: '1.5x reversed', box: { id: 'b6', frames: 73, exact: true, speed: 1.5, reverse: true, prompt: 'G' } },
    { label: '2.0x reversed trimmed', box: { id: 'b7', frames: 48, exact: true, trim_in: 8, trim_out: 44, speed: 2.0, reverse: true, prompt: 'H' } },
    { label: '0.25x reversed', box: { id: 'b8', frames: 48, exact: true, speed: 0.25, reverse: true, prompt: 'I' } },
    {
      label: 'freeze ignores speed/reverse',
      box: {
        id: 'b9',
        frames: 48,
        exact: true,
        speed: 0.5,
        reverse: true,
        freeze: { source_take: 'T1', source_frame: 12, frames: 30 },
        prompt: 'J',
      },
    },
  ];

  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: cases.map((c, idx) => ({ ...c.box, ...(idx > 0 ? { cut: true } : {}) })),
  }));

  for (let i = 0; i < cases.length; i += 1) {
    const { label } = cases[i];
    const box = state.boxes[i];
    const rendered = model.renderedFrames(state, i);
    const tIn = Number.isInteger(box.trim_in) ? box.trim_in : 0;
    const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
    const vis = model.visibleFrames(state, i);

    // Boundary-space round-trip: source -> offset -> source within 1 frame
    for (let src = tIn; src <= tOut; src += 1) {
      const off = model.sourceFrameToTimelineOffset(state, i, src);
      assert.ok(off >= 0 && off <= vis, `${label}: boundary offset ${off} out of [0, ${vis}]`);
      const back = model.timelineOffsetToSourceFrame(state, i, off);
      assert.ok(Math.abs(back - src) <= 1, `${label}: boundary round-trip src=${src} -> off=${off} -> ${back}`);
    }

    // Inclusive frame-index round-trip: source in [tIn, tOut) -> offset in [0, vis) -> source in [tIn, tOut) within 1 frame
    for (let src = tIn; src < tOut; src += 1) {
      const off = model.sourceFrameToTimelineOffset(state, i, src, { inclusive: true });
      assert.ok(off >= 0 && off < vis, `${label}: inclusive offset ${off} out of [0, ${vis})`);
      const back = model.timelineOffsetToSourceFrame(state, i, off, { inclusive: true });
      assert.ok(back >= tIn && back < tOut, `${label}: inclusive source ${back} out of [${tIn}, ${tOut})`);
      assert.ok(Math.abs(back - src) <= 1, `${label}: inclusive round-trip src=${src} -> off=${off} -> ${back}`);
    }

    // Reversed boundary frames resolve inside [tIn, tOut) at visOffset = 0 and visOffset = vis - 1
    if (model.clipReverse(box)) {
      assert.equal(
        model.timelineOffsetToSourceFrame(state, i, 0, { inclusive: true }),
        tOut - 1,
        `${label}: first visible frame of reversed clip must resolve to tOut - 1`,
      );
      assert.equal(
        model.sourceFrameToTimelineOffset(state, i, tOut - 1, { inclusive: true }),
        0,
        `${label}: tOut - 1 on reversed clip must map to timeline offset 0`,
      );
      assert.ok(
        model.sourceFrameToTimelineOffset(state, i, tIn, { inclusive: true }) < vis,
        `${label}: tIn on reversed clip must stay inside [0, vis)`,
      );
    }
  }
});

test('sourceSpanToTimelineRange projects clamped source spans for forward, slowed, sped-up, reversed, trimmed, and freeze clips', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'slow', frames: 48, exact: true, speed: 0.5, prompt: 'Slow' },
      { id: 'fast', frames: 48, exact: true, cut: true, speed: 2.0, prompt: 'Fast' },
      { id: 'rev', frames: 48, exact: true, cut: true, trim_in: 10, trim_out: 40, reverse: true, prompt: 'Rev' },
      { id: 'slow_rev', frames: 48, exact: true, cut: true, trim_in: 10, trim_out: 40, speed: 0.5, reverse: true, prompt: 'Slow rev' },
      { id: 'ultra_fast', frames: 48, exact: true, cut: true, speed: 4.0, prompt: 'Ultra fast' },
      { id: 'frz', frames: 48, exact: true, cut: true, speed: 0.5, reverse: true, freeze: { source_take: 'T1', source_frame: 5, frames: 24 }, prompt: 'Freeze' },
    ],
  }));

  // 0.5x slow [0, 48) -> vis 96: span [12, 24) -> [24, 48]
  assert.deepEqual(model.sourceSpanToTimelineRange(state, 0, 12, 24), { startOffset: 24, endOffset: 48 });

  // 2.0x fast [0, 48) -> vis 24: span [10, 30) -> [5, 15]
  assert.deepEqual(model.sourceSpanToTimelineRange(state, 1, 10, 30), { startOffset: 5, endOffset: 15 });

  // 1.0x reversed trimmed [10, 40) -> vis 30: patch near end [30, 40) maps to left edge [0, 10]
  assert.deepEqual(model.sourceSpanToTimelineRange(state, 2, 30, 40), { startOffset: 0, endOffset: 10 });
  // Patch overlapping trim bounds [0, 20) clamps to [10, 20) -> right edge [20, 30]
  assert.deepEqual(model.sourceSpanToTimelineRange(state, 2, 0, 20), { startOffset: 20, endOffset: 30 });
  // Patch completely outside trim bounds returns null
  assert.equal(model.sourceSpanToTimelineRange(state, 2, 0, 10), null);
  assert.equal(model.sourceSpanToTimelineRange(state, 2, 40, 48), null);

  // 0.5x reversed trimmed [10, 40) -> vis 60: patch [30, 40) -> [0, 20]
  assert.deepEqual(model.sourceSpanToTimelineRange(state, 3, 30, 40), { startOffset: 0, endOffset: 20 });

  // 4.0x ultra-fast: 1-frame patch [10, 11) still yields a non-zero 1-frame visible range
  const narrow = model.sourceSpanToTimelineRange(state, 4, 10, 11);
  assert.ok(narrow && narrow.endOffset > narrow.startOffset);
  assert.ok(narrow.startOffset >= 0 && narrow.endOffset <= model.visibleFrames(state, 4));

  // Freeze clip maps linearly without speed/reverse scaling
  assert.deepEqual(model.sourceSpanToTimelineRange(state, 5, 6, 18), { startOffset: 6, endOffset: 18 });
});

test('setVisibleFramesByTrim & maxVisibleFramesByTrim scale by speed and honor reverse without wiping retime', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 't1', name: 'V1', type: 'video' }],
    boxes: [
      { id: 'fwd2', track: 't1', start: 0, frames: 90, exact: true, speed: 2.0, audio_pitch_preserve: false, prompt: 'Forward 2x' },
      { id: 'slow', track: 't1', start: 100, frames: 90, exact: true, cut: true, speed: 0.5, prompt: 'Forward 0.5x' },
      { id: 'rev2', track: 't1', start: 300, frames: 90, exact: true, cut: true, trim_in: 10, trim_out: 70, speed: 2.0, reverse: true, audio_pitch_preserve: false, prompt: 'Reversed 2x trimmed' },
      { id: 'frz', track: 't1', start: 400, frames: 90, cut: true, freeze: { source_take: 'T1', source_frame: 5, frames: 48 }, prompt: 'Freeze' },
    ],
  }));

  // 1. Forward 2x untrimmed: 90 rendered -> max 45 visible frames
  assert.equal(model.maxVisibleFramesByTrim(state, 0), 45);
  const fwdRes = model.setVisibleFramesByTrim(state, 0, 24);
  assert.equal(fwdRes.trim_in, 0);
  assert.equal(fwdRes.trim_out, 48);
  assert.equal(fwdRes.visible, 24);
  assert.equal(state.boxes[0].frames, 90);
  assert.equal(state.boxes[0].speed, 2.0);
  assert.equal(state.boxes[0].audio_pitch_preserve, false);
  // Extending back to max clears trim_out
  model.setVisibleFramesByTrim(state, 0, 50);
  assert.equal('trim_out' in state.boxes[0], false);
  assert.equal(model.visibleFrames(state, 0), 45);

  // 2. Forward 0.5x untrimmed: 90 rendered -> max 180 visible frames
  assert.equal(model.maxVisibleFramesByTrim(state, 1), 180);
  const slowRes = model.setVisibleFramesByTrim(state, 1, 48); // 48 * 0.5 = 24 source frames
  assert.equal(slowRes.trim_out, 24);
  assert.equal(slowRes.visible, 48);
  assert.equal(state.boxes[1].speed, 0.5);
  assert.equal(state.boxes[1].frames, 90);

  // 3. Reversed 2x trimmed [10, 70): max source = trim_out (70) -> max visible = 35; anchors start on right-edge trim
  assert.equal(model.maxVisibleFramesByTrim(state, 2), 35);
  const origStart = state.boxes[2].start;
  const revRes = model.setVisibleFramesByTrim(state, 2, 24); // 24 * 2 = 48 source -> trim_in = 70 - 48 = 22
  assert.equal(revRes.trim_in, 22);
  assert.equal(revRes.trim_out, 70);
  assert.equal(revRes.visible, 24);
  assert.equal(state.boxes[2].start, origStart, 'Reversed right-edge trim anchors clip start in tracks mode');
  assert.equal(state.boxes[2].speed, 2.0);
  assert.equal(state.boxes[2].reverse, true);
  assert.equal(state.boxes[2].audio_pitch_preserve, false);
  assert.equal(state.boxes[2].frames, 90);
  // Extending reversed clip to max clears trim_in to 0 (omitted) while keeping trim_out = 70
  model.setVisibleFramesByTrim(state, 2, 40);
  assert.equal('trim_in' in state.boxes[2], false);
  assert.equal(state.boxes[2].trim_out, 70);
  assert.equal(model.visibleFrames(state, 2), 35);

  // 4. Freeze clip maxVisibleFramesByTrim ignores speed/reverse and trims normally
  assert.equal(model.maxVisibleFramesByTrim(state, 3), 48);
});

test('baseAudioBoxSpans keeps activeAudioClips, speaks, and swapWarnings invariant when retiming a box_windows clip', () => {
  const file = { filename: 'dialog.wav', subfolder: '', type: 'input' };
  const basePayload = {
    version: 1,
    requires: ['clip-edits-1', 'box-audio-windows-1', 'dialogue-cues-1'],
    boxes: [
      { id: 'b1', frames: 96, exact: true, prompt: 'Speaker on screen' },
    ],
    audio_clips: [
      {
        slot: 'audio1',
        file,
        start: 0,
        source_start: 0,
        duration: 4,
        source_duration: 4,
        box_windows: {
          version: 1,
          source: { file },
          placement: { start: 0, source_start: 0, duration: 4 },
          by_box: { b1: { offset: 0, source_start: 0, duration: 4 } },
        },
      },
    ],
    dialogue: {
      version: 1,
      cues: [
        {
          id: 'c1',
          recording: { slot: 'audio1', file },
          start: 2.5,
          end: 3.5,
          text: 'Late cue on base take',
          speaker: 'Alex',
          portrayal: 'on_screen',
        },
      ],
    },
  };
  const normal = model.parseState(JSON.stringify(basePayload));
  const fastPayload = structuredClone(basePayload);
  fastPayload.boxes[0].speed = 2.0;
  const fast = model.parseState(JSON.stringify(fastPayload));

  // Visible audioBoxSpans shrinks to 2.0s at 2x, while baseAudioBoxSpans stays 4.0s.
  assert.equal(model.audioBoxSpans(fast)[0].duration, 2.0);
  assert.equal(model.baseAudioBoxSpans(fast)[0].duration, 4.0);

  // Both indexed and non-indexed paths keep activeAudioClips and speaks invariant.
  const riNormal = model.buildAudioIndex(normal);
  const riFast = model.buildAudioIndex(fast);
  assert.deepEqual(
    model.activeAudioClips(fast, 0, 0).map((c) => c.slot),
    model.activeAudioClips(normal, 0, 0).map((c) => c.slot),
  );
  assert.deepEqual(
    model.activeAudioClips(fast, 0, 0, riFast).map((c) => c.slot),
    model.activeAudioClips(normal, 0, 0, riNormal).map((c) => c.slot),
  );
  assert.equal(model.speaks(normal, 0), true);
  assert.equal(model.speaks(fast, 0), true);
  assert.equal(model.speaks(fast, 0, riFast), true);
});

test('buildSequencePlaylist aligns audioBoxSpans and retimed coverage parts for trimmed+slowed, 2x through_bridges, and reversed clips', () => {
  const file = { filename: 'score.wav', subfolder: '', type: 'input' };
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'box-audio-windows-1', 'audio-through-bridges-1'],
    boxes: [
      { id: 'b_trim_slow', frames: 96, exact: true, trim_in: 24, trim_out: 72, speed: 0.5, prompt: 'Trimmed slow 4s' },
      { id: 'b_fast', frames: 96, exact: true, cut: true, speed: 2.0, prompt: 'Fast 2s' },
    ],
    bridges: [{ before: 'b_fast', frames: 24, mode: 'insert', seed: 1, prompt: '' }],
    audio_clips: [
      {
        slot: 'audio1',
        file,
        start: 0,
        source_start: 0,
        duration: 7,
        source_duration: 10,
        in_full_video: true,
        through_bridges: true,
      },
    ],
  }));
  const status = {
    boxes: [
      { id: 'b_trim_slow', has_video: true, frames: 96, video: { filename: 'b1.mp4', subfolder: '', type: 'output', frames: 96 } },
      { id: 'b_fast', has_video: true, frames: 96, video: { filename: 'b2.mp4', subfolder: '', type: 'output', frames: 96 } },
    ],
    bridges: [
      { box: 'b_fast', status: 'done', has_video: true, frames: 24, mode: 'insert', video: { filename: 'br.mp4', subfolder: '', type: 'output', frames: 24 } },
    ],
  };
  const plan = buildSequencePlaylist(state, status, (f) => `/view/${f?.filename ?? f}`);
  assert.equal(plan.totalDuration, 7);
  assert.equal(plan.audioTracks.length, 1);
  // Continuous 7.0s through_bridges playback (no +1s shift from inflated 2x span and no trim_in skip)
  assert.equal(plan.audioTracks[0].windows.length, 1);
  assert.deepEqual(
    {
      outputStartSec: plan.audioTracks[0].windows[0].outputStartSec,
      outputEndSec: plan.audioTracks[0].windows[0].outputEndSec,
      sourceStartSec: plan.audioTracks[0].windows[0].sourceStartSec,
    },
    { outputStartSec: 0, outputEndSec: 7, sourceStartSec: 0 },
  );
});

test('conformTimedText aligns with retimed visible spans and inverts cues/words on reversed clips', () => {
  const file = { filename: 'song.wav', subfolder: '', type: 'input' };
  const sha = 'a'.repeat(64);
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'box-audio-windows-1'],
    boxes: [
      { id: 'b_slow', frames: 96, exact: true, trim_in: 24, trim_out: 72, speed: 0.5, prompt: 'Slow 4s' },
      { id: 'b_rev', frames: 96, exact: true, cut: true, reverse: true, prompt: 'Rev 4s' },
    ],
    audio_clips: [
      {
        slot: 'audio1',
        file,
        start: 0,
        source_start: 0,
        duration: 8,
        source_duration: 8,
        box_windows: {
          version: 1,
          source: { file },
          placement: { start: 0, source_start: 0, duration: 8 },
          by_box: {
            b_slow: { offset: 0, source_start: 0, duration: 4 },
            b_rev: { offset: 0, source_start: 4, duration: 4 },
          },
        },
      },
    ],
    timed_text: {
      version: 1,
      source_name: 'sub.srt',
      source_sha256: sha,
      direction: '',
      enabled: true,
      sync_audio: true,
      audio_slot: 'audio1',
      start: 0,
      source_start: 0,
      duration: 8,
      cues: [
        { id: 'c_slow_tail', start: 2.5, end: 3.0, text: 'Slow tail' },
        { id: 'c_rev_early', start: 4.5, end: 5.5, text: 'Rev early' },
      ],
    },
  }));
  const conformed = conformTimedText(state);
  const byId = Object.fromEntries(conformed.cues.map((c) => [c.id, c]));
  assert.ok(byId.c_slow_tail, 'slowed trimmed clip must project [2.5, 3.0) at 0.5x to output [3.0, 4.0)');
  assert.equal(byId.c_slow_tail.outputStartSec, 3.0);
  assert.equal(byId.c_slow_tail.outputEndSec, 4.0);
  // In reversed b_rev [4.0, 8.0), source [4.5, 5.5) maps to output [6.5, 7.5).
  assert.ok(byId.c_rev_early);
  assert.equal(byId.c_rev_early.outputStartSec, 6.5);
  assert.equal(byId.c_rev_early.outputEndSec, 7.5);

  // sync_audio: false on slowed clip (vis=8s, rendered=4s) scales source [3.0, 3.5) to output [6.0, 7.0).
  const freeState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [{ id: 'b1', frames: 96, exact: true, speed: 0.5, prompt: 'Slow 8s' }],
    timed_text: {
      version: 1,
      source_name: 'sub.srt',
      source_sha256: sha,
      direction: '',
      enabled: true,
      sync_audio: false,
      audio_slot: 'audio1',
      start: 0,
      source_start: 0,
      duration: 8,
      cues: [{ id: 'c_tail', start: 3.0, end: 3.5, text: 'Slowed tail' }],
    },
  }));
  const freeConformed = conformTimedText(freeState);
  assert.equal(freeConformed.cues.length, 1);
  assert.equal(freeConformed.cues[0].outputStartSec, 6.0);
  assert.equal(freeConformed.cues[0].outputEndSec, 7.0);
});

test('outputWindows honors box_locked with through_bridges=true and lockEligibility ignores edit/bypassed bridges', () => {
  const file = { filename: 'song.wav', subfolder: '', type: 'input' };
  const clip = {
    slot: 'audio1',
    start: 0,
    source_start: 0,
    duration: 4,
    through_bridges: true,
    box_locked: true,
    windows: [{ box: 'b_rev', offset: 0, start: 0, source_start: 0, duration: 4 }],
  };
  const parts = [
    { frames: 96, coverage: [{ box: 'b_rev', first: 0, frames: 96, speed: 1.0, reverse: true, source_start: 0, source_end: 96, visible_frames: 96 }] },
  ];
  const out = outputWindows(clip, clip.windows, parts);
  assert.equal(out.length, 1);
  assert.equal(out[0].reverse, true);

  const state = model.parseState(JSON.stringify({
    version: 1,
    boxes: [
      { id: 'b1', frames: 48, exact: true, prompt: 'A' },
      { id: 'b2', frames: 48, exact: true, cut: true, prompt: 'B' },
    ],
    bridges: [
      { before: 'b2', frames: 24, mode: 'edit', left: 12, right: 12, seed: 1, prompt: '' },
    ],
    audio_clips: [
      { slot: 'audio1', file, start: 0, source_start: 0, duration: 4, in_full_video: true },
    ],
  }));
  const elig = lockEligibility(state, state.audio_clips[0]);
  assert.equal(elig.ok, true);
});

function setupCompactEditor(doc, hostOverrides = {}) {
  installDom();
  const body = document.createElement('body');
  document.body = body;
  const proto = Object.getPrototypeOf(body);
  proto.focus ??= function focus() { document.activeElement = this; };
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100 });
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', { get: () => ({ valid: true }) });
  proto.querySelectorAll ??= () => [];
  proto.querySelector ??= () => null;
  proto.matches ??= function matches(sel) {
    const tag = String(this.tagName || '').toLowerCase();
    return sel.split(',').some((s) => s.trim().toLowerCase() === tag);
  };
  proto.closest ??= function closest(sel) {
    let cur = this;
    while (cur) {
      if (typeof cur.matches === 'function' && cur.matches(sel)) return cur;
      cur = cur.parentNode ?? null;
    }
    return null;
  };
  proto.setCustomValidity ??= () => {};
  proto.pause ??= () => {};
  proto.load ??= () => {};
  proto.play ??= () => Promise.resolve();

  let text = JSON.stringify(doc);
  let editor = null;
  const events = [];
  const rawHistory = new EditHistory(text);
  const history = {
    get index() { return rawHistory.index; },
    get entries() { return rawHistory.entries; },
    undo() {
      const prev = rawHistory.jump(rawHistory.index - 1);
      if (prev == null) return false;
      text = prev;
      editor?.load();
      return true;
    },
    redo() {
      const next = rawHistory.jump(rawHistory.index + 1);
      if (next == null) return false;
      text = next;
      editor?.load();
      return true;
    },
  };
  const host = {
    get text() { return text; },
    read: () => text,
    write: (value) => {
      text = value;
      events.push('write');
      rawHistory.record(value, 'Edit', 'active-group');
    },
    context: () => 22,
    connected: () => ({ images: [], audios: [] }),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    changed() {},
    hasVideo: () => true,
    feeding: () => false,
    undoStep: () => {
      events.push('undoStep');
      rawHistory.endGroup();
    },
    refresh: async () => {},
    queue: async () => {},
    ...hostOverrides,
  };
  editor = new TimelineEditor(host);
  const origCommit = editor.commit.bind(editor);
  editor.commit = (...args) => {
    events.push('commit');
    return origCommit(...args);
  };
  return { editor, host, history, events };
}

test('h3c_retime_controls parses positive finite speeds and guards applyClipRetimeEdit', () => {
  assert.equal(parseCustomSpeedInput(''), null);
  assert.equal(parseCustomSpeedInput('   '), null);
  assert.equal(parseCustomSpeedInput('0'), null);
  assert.equal(parseCustomSpeedInput(0), null);
  assert.equal(parseCustomSpeedInput('-2'), null);
  assert.equal(parseCustomSpeedInput('NaN'), null);
  assert.equal(parseCustomSpeedInput(Infinity), null);
  assert.equal(parseCustomSpeedInput('1.5'), 1.5);
  assert.equal(parseCustomSpeedInput(2), 2);
  assert.equal(formatClipSpeedInputValue(1.5), '1.5');
  assert.equal(formatClipSpeedInputValue(1.5, { fixed: true }), '1.50');

  const state = model.parseState(JSON.stringify({
    version: 1,
    boxes: [
      { id: 'b1', frames: 73, prompt: 'A' },
      { id: 'b2', frames: 73, cut: true, freeze: { source_take: 'T1', source_frame: 0, frames: 24 }, prompt: 'Freeze' },
    ],
  }));
  const log = [];
  const fakeEditor = {
    state,
    selected: 0,
    readOnly: [],
    promptDraftsReady: () => true,
    flushTyping: () => log.push('flushTyping'),
    host: { undoStep: () => log.push('undoStep') },
    commit: () => log.push('commit'),
  };

  // Blocked by promptDraftsReady() === false
  fakeEditor.promptDraftsReady = () => false;
  assert.equal(applyClipRetimeEdit({ editor: fakeEditor, patch: { speed: 2 } }), null);
  assert.deepEqual(log, []);
  assert.equal(state.boxes[0].speed, undefined);

  // Blocked by readOnly
  fakeEditor.promptDraftsReady = () => true;
  fakeEditor.readOnly = ['future-feature-1'];
  assert.equal(applyClipRetimeEdit({ editor: fakeEditor, patch: { speed: 2 } }), null);
  assert.deepEqual(log, []);

  // Blocked on freeze clip
  fakeEditor.readOnly = [];
  fakeEditor.selected = 1;
  assert.equal(applyClipRetimeEdit({ editor: fakeEditor, patch: { speed: 2 } }), null);
  assert.deepEqual(log, []);

  // Allowed on normal clip: flushTyping -> undoStep -> commit -> undoStep
  fakeEditor.selected = 0;
  const res = applyClipRetimeEdit({ editor: fakeEditor, patch: { speed: 2 } });
  assert.equal(res.speed, 2);
  assert.deepEqual(log, ['flushTyping', 'undoStep', 'commit', 'undoStep']);

  // commitCustomSpeedInput rejects <= 0 and reverts input without calling applyRetime
  const fakeInput = { value: '0', dataset: {} };
  let applied = 0;
  const rej = commitCustomSpeedInput({
    input: fakeInput,
    resolveClip: () => ({ curBox: state.boxes[0] }),
    applyRetime: () => { applied += 1; return null; },
  });
  assert.equal(rej, null);
  assert.equal(applied, 0);
  assert.equal(fakeInput.value, '2');
  assert.equal(fakeInput.dataset.h3cCommittedValue, '2');
});

test('Compact view Speed & reverse wraps all mutations in undoStep, preserves prior prompt edits, and honors promptDraftsReady', () => {
  const { editor, history, events } = setupCompactEditor({
    version: 1,
    boxes: [
      { id: 'b1', frames: 73, prompt: 'Original prompt' },
    ],
  });

  // 1. User types a prompt edit (inside active typing group)
  editor.state.boxes[0].prompt = 'Edited prompt';
  editor.commit();
  events.length = 0;

  // 2. Speed preset change wraps commit() in undoStep before and after
  editor.retimeSpeedSelect.value = '2';
  editor.retimeSpeedSelect.fire('change');
  assert.equal(editor.state.boxes[0].speed, 2);
  assert.deepEqual(events.filter((e) => e === 'undoStep' || e === 'commit'), ['undoStep', 'commit', 'undoStep']);

  // Pressing undo reverts ONLY the speed change and keeps the prompt edit intact!
  assert.equal(history.undo(), true);
  assert.equal(editor.state.boxes[0].speed, undefined);
  assert.equal(editor.state.boxes[0].prompt, 'Edited prompt');

  // 3. Custom speed via change AND Enter wraps commit() in undoStep
  events.length = 0;
  editor.retimeSpeedInput.value = '1.5';
  editor.retimeSpeedInput.fire('change');
  assert.equal(editor.state.boxes[0].speed, 1.5);
  assert.equal(editor.retimeSpeedInput.dataset.h3cCommittedValue, '1.5');
  assert.deepEqual(events.filter((e) => e === 'undoStep' || e === 'commit'), ['undoStep', 'commit', 'undoStep']);

  events.length = 0;
  editor.retimeSpeedInput.value = '1.25';
  editor.retimeSpeedInput.dispatchEvent({
    type: 'keydown',
    key: 'Enter',
    preventDefault() {},
    stopPropagation() {},
  });
  assert.equal(editor.state.boxes[0].speed, 1.25);
  assert.equal(editor.retimeSpeedInput.value, '1.25');
  assert.equal(editor.retimeSpeedInput.dataset.h3cCommittedValue, '1.25');
  assert.deepEqual(events.filter((e) => e === 'undoStep' || e === 'commit'), ['undoStep', 'commit', 'undoStep']);

  // 4. Reverse checkbox wraps commit() in undoStep
  events.length = 0;
  editor.retimeReverseInput.checked = true;
  editor.retimeReverseInput.fire('change');
  assert.equal(editor.state.boxes[0].reverse, true);
  assert.deepEqual(events.filter((e) => e === 'undoStep' || e === 'commit'), ['undoStep', 'commit', 'undoStep']);

  // 5. Preserve pitch checkbox wraps commit() in undoStep
  events.length = 0;
  editor.retimePitchInput.checked = false;
  editor.retimePitchInput.fire('change');
  assert.equal(editor.state.boxes[0].audio_pitch_preserve, false);
  assert.deepEqual(events.filter((e) => e === 'undoStep' || e === 'commit'), ['undoStep', 'commit', 'undoStep']);

  // 6. Toggling off Speed & reverse section wraps commit() in undoStep
  events.length = 0;
  editor.retimeSettings.head.click();
  assert.equal(editor.state.boxes[0].speed, undefined);
  assert.equal(editor.state.boxes[0].reverse, undefined);
  assert.equal(editor.state.boxes[0].audio_pitch_preserve, undefined);
  assert.deepEqual(events.filter((e) => e === 'undoStep' || e === 'commit'), ['undoStep', 'commit', 'undoStep']);

  // 7. promptDraftsReady() === false aborts all Compact retime edits (including toggling off)
  editor.retimeSpeedSelect.value = '2';
  editor.retimeSpeedSelect.fire('change');
  assert.equal(editor.state.boxes[0].speed, 2);

  editor.promptDraftsReady = () => false;
  events.length = 0;
  editor.retimeSpeedSelect.value = '0.5';
  editor.retimeSpeedSelect.fire('change');
  editor.retimeSpeedInput.value = '1.5';
  editor.retimeSpeedInput.fire('change');
  editor.retimeReverseInput.checked = true;
  editor.retimeReverseInput.fire('change');
  editor.retimePitchInput.checked = false;
  editor.retimePitchInput.fire('change');
  editor.retimeSettings.head.click();

  assert.deepEqual(events, []);
  assert.equal(editor.state.boxes[0].speed, 2);
  assert.equal(editor.state.boxes[0].reverse, undefined);
  assert.equal(editor.state.boxes[0].audio_pitch_preserve, undefined);
  assert.equal(editor.retimeSpeedInput.value, '2');
});

test('Compact view custom speed input rejects empty, zero, negative, and NaN without clamping to 0.25 and tracks markCommittedNumberInput', () => {
  const { editor, events } = setupCompactEditor({
    version: 1,
    boxes: [
      { id: 'b1', frames: 73, speed: 1.5, prompt: 'Retimed clip' },
    ],
  });

  // Initial render marks retimeSpeedInput committed for Ctrl+Z Studio undo
  assert.equal(editor.retimeSpeedInput.value, '1.5');
  assert.equal(editor.retimeSpeedInput.dataset.h3cCommittedValue, '1.5');
  assert.equal(
    historyShortcut({ ctrlKey: true, metaKey: false, altKey: false, shiftKey: false, repeat: false, isComposing: false, key: 'z', target: editor.retimeSpeedInput }),
    'undo',
  );

  // While editing an uncommitted value, Ctrl+Z stays with native input undo
  editor.retimeSpeedInput.focus();
  editor.retimeSpeedInput.value = '0';
  assert.equal(
    historyShortcut({ ctrlKey: true, metaKey: false, altKey: false, shiftKey: false, repeat: false, isComposing: false, key: 'z', target: editor.retimeSpeedInput }),
    null,
  );

  for (const invalid of ['', '   ', '0', '-2', 'NaN']) {
    events.length = 0;
    editor.retimeSpeedInput.value = invalid;
    editor.retimeSpeedInput.fire('change');
    assert.equal(editor.state.boxes[0].speed, 1.5, `Invalid input "${invalid}" must not clamp clip speed to 0.25`);
    assert.equal(editor.retimeSpeedInput.value, '1.5', `Invalid input "${invalid}" must revert to committed speed`);
    assert.equal(editor.retimeSpeedInput.dataset.h3cCommittedValue, '1.5');
    assert.deepEqual(events, [], `Invalid input "${invalid}" must not commit or record undoStep`);
  }
});

test('centralized timeline-space trim & slip helpers handle retimed, reversed, tracks-mode, and frozen clips', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'fwd1', frames: 60, exact: true, trim_in: 10, trim_out: 40, prompt: 'Forward 1x' },
      { id: 'fwd2', frames: 60, exact: true, cut: true, trim_in: 10, trim_out: 40, speed: 2.0, prompt: 'Forward 2x' },
      { id: 'slow', frames: 60, exact: true, cut: true, trim_in: 10, trim_out: 40, speed: 0.5, prompt: 'Slow 0.5x' },
      { id: 'rev2', frames: 60, exact: true, cut: true, trim_in: 20, trim_out: 50, speed: 2.0, reverse: true, prompt: 'Reversed 2x' },
      {
        id: 'frz',
        frames: 60,
        exact: true,
        cut: true,
        trim_in: 20,
        trim_out: 50,
        speed: 2.0,
        reverse: true,
        freeze: { source_take: 'T1', source_frame: 0, frames: 60 },
        prompt: 'Frozen with stale retime',
      },
    ],
  }));

  // 1. visualEdgeTrimBounds
  const bFwd = model.visualEdgeTrimBounds(state, 0);
  assert.deepEqual(bFwd.left, { field: 'trim_in', min: 0, max: 39, value: 10 });
  assert.deepEqual(bFwd.right, { field: 'trim_out', min: 11, max: 60, value: 40 });

  const bRev = model.visualEdgeTrimBounds(state, 3);
  assert.equal(bRev.speed, 2.0);
  assert.equal(bRev.reverse, true);
  assert.equal(bRev.visible, 15);
  assert.deepEqual(bRev.left, { field: 'trim_out', min: 0, max: 39, value: 10 });
  assert.deepEqual(bRev.right, { field: 'trim_in', min: 11, max: 60, value: 40 });

  const bFrz = model.visualEdgeTrimBounds(state, 4);
  assert.equal(bFrz.speed, 1);
  assert.equal(bFrz.reverse, false);
  assert.deepEqual(bFrz.left, { field: 'trim_in', min: 0, max: 49, value: 20 });
  assert.deepEqual(bFrz.right, { field: 'trim_out', min: 21, max: 60, value: 50 });

  // 2. visualEdgeValueToTrimArgs & trimClipVisualEdgeValue on reversed clip
  const leftMapped = model.visualEdgeValueToTrimArgs(state, 3, 'left', 15); // +5 visual inward -> trim_out = 45
  assert.equal(leftMapped.field, 'trim_out');
  assert.equal(leftMapped.value, 45);
  assert.equal(leftMapped.changed, true);
  assert.deepEqual(leftMapped.trimArgs, { trim_out: 45 });
  assert.equal(model.visualEdgeValueToTrimArgs(state, 3, 'left', Number.NaN).changed, false);

  const rightMapped = model.visualEdgeValueToTrimArgs(state, 3, 'right', 35); // -5 visual inward -> trim_in = 25
  assert.equal(rightMapped.field, 'trim_in');
  assert.equal(rightMapped.value, 25);
  assert.deepEqual(rightMapped.trimArgs, { trim_in: 25 });

  // 3. visualEdgeDeltaToTrimArgs & trimClipByTimelineDelta
  const revLeftDelta = model.visualEdgeDeltaToTrimArgs(state, 3, 'left', 5); // +5 vis * 2x = +10 src -> trim_out 50 -> 40
  assert.equal(revLeftDelta.field, 'trim_out');
  assert.equal(revLeftDelta.sourceDelta, 10);
  assert.equal(revLeftDelta.value, 40);
  assert.equal(revLeftDelta.visible, 10);
  assert.deepEqual(revLeftDelta.trimArgs, { trim_out: 40 });

  const revRightDelta = model.visualEdgeDeltaToTrimArgs(state, 3, 'right', -5); // -5 vis * 2x = -10 src -> trim_in 20 -> 30
  assert.equal(revRightDelta.field, 'trim_in');
  assert.equal(revRightDelta.sourceDelta, -10);
  assert.equal(revRightDelta.value, 30);
  assert.equal(revRightDelta.visible, 10);
  assert.deepEqual(revRightDelta.trimArgs, { trim_in: 30 });

  // Boundary overflow detection for generative extend
  const revLeftOverflow = model.visualEdgeDeltaToTrimArgs(state, 3, 'left', -10); // -20 src -> trim_out 70 -> overflow +10
  assert.equal(revLeftOverflow.rawOverflow, 10);
  assert.equal(revLeftOverflow.value, 60);

  // Frozen clip trims at 1x forward speed without reverse inversion
  const frzLeftDelta = model.visualEdgeDeltaToTrimArgs(state, 4, 'left', 5);
  assert.equal(frzLeftDelta.field, 'trim_in');
  assert.equal(frzLeftDelta.value, 25);
  assert.equal(frzLeftDelta.visible, 25);

  // 4. timelineDeltaToSlipSourceDelta & slipClipByTimelineDelta
  assert.equal(model.timelineDeltaToSlipSourceDelta(state, 0, 5), 5);
  assert.equal(model.timelineDeltaToSlipSourceDelta(state, 1, 5), 10);
  assert.equal(model.timelineDeltaToSlipSourceDelta(state, 2, 6), 3);
  assert.equal(model.timelineDeltaToSlipSourceDelta(state, 3, 5), -10);
  assert.equal(Object.is(model.timelineDeltaToSlipSourceDelta(state, 3, 0), 0), true);
  assert.equal(model.timelineDeltaToSlipSourceDelta(state, 4, 5), 5);

  const slipRev = model.slipClipByTimelineDelta(state, 3, 5);
  assert.deepEqual(slipRev, { trim_in: 10, trim_out: 40, delta: -10 });
  assert.equal(model.visibleFrames(state, 3), 15);
  assert.equal(state.boxes[3].frames, 60);

  // Clamps within [0, rendered)
  const slipRevClamp = model.slipClipByTimelineDelta(state, 3, 20);
  assert.deepEqual(slipRevClamp, { trim_in: 0, trim_out: 30, delta: -10 });

  // Frozen clip slips at 1x forward speed
  const slipFrz = model.slipClipByTimelineDelta(state, 4, 5);
  assert.deepEqual(slipFrz, { trim_in: 25, trim_out: 55, delta: 5 });

  // 5. Tracks-mode neighbor headroom clamps visual bounds on reversed clip
  const tState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 't1', name: 'V1', type: 'video' }],
    boxes: [
      { id: 'a', track: 't1', start: 0, frames: 20, exact: true, prompt: 'Left neighbor' },
      { id: 'b', track: 't1', start: 25, frames: 60, exact: true, cut: true, trim_in: 20, trim_out: 50, speed: 2.0, reverse: true, prompt: 'Middle rev2x' },
      { id: 'c', track: 't1', start: 44, frames: 20, exact: true, cut: true, prompt: 'Right neighbor' },
    ],
  }));
  // b occupies [25, 40): left headroom = 5 vis -> 10 src -> maxOut = min(60, 50+10) = 60; right headroom = 4 vis -> 8 src -> minIn = max(0, 20-8) = 12
  const tb = model.visualEdgeTrimBounds(tState, 1);
  assert.equal(tb.maxOut, 60);
  assert.equal(tb.minIn, 12);
  assert.deepEqual(tb.left, { field: 'trim_out', min: 0, max: 39, value: 10 });
  assert.deepEqual(tb.right, { field: 'trim_in', min: 11, max: 48, value: 40 });
});

function makePointerEvent(type, props = {}) {
  return {
    type,
    button: 0,
    pointerId: 1,
    clientX: 0,
    clientY: 0,
    shiftKey: false,
    altKey: false,
    ctrlKey: false,
    metaKey: false,
    preventDefault() {},
    stopPropagation() {},
    ...props,
  };
}

function makeKeyEvent(key, props = {}) {
  return {
    type: 'keydown',
    key,
    shiftKey: false,
    altKey: false,
    ctrlKey: false,
    metaKey: false,
    preventDefault() {},
    stopPropagation() {},
    ...props,
  };
}

function findNodes(root, pred, out = []) {
  if (!root) return out;
  if (pred(root)) out.push(root);
  for (const child of root.children ?? []) findNodes(child, pred, out);
  return out;
}

test('Compact Timeline pointer trim + right-edge snap, keyboard trim, and slip drag on 2x reversed and frozen clips', () => {
  const { editor, history, events } = setupCompactEditor({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'rev2', frames: 60, exact: true, speed: 2.0, reverse: true, prompt: 'Reversed 2x' },
      {
        id: 'frz',
        frames: 60,
        exact: true,
        cut: true,
        trim_in: 20,
        trim_out: 50,
        speed: 2.0,
        reverse: true,
        freeze: { source_take: 'T1', source_frame: 0, frames: 60 },
        prompt: 'Frozen',
      },
    ],
  });
  editor.setStatus({
    ok: true,
    boxes: [
      { id: 'rev2', status: 'done', has_video: true, frames: 60 },
      { id: 'frz', status: 'done', has_video: true, frames: 60 },
    ],
  });
  const span = editor.defaultSpan();
  editor.trackEl.getBoundingClientRect = () => ({ left: 0, top: 0, right: span, bottom: 54, width: span, height: 54 });
  editor.trackEl.setPointerCapture ??= () => {};
  editor.trackEl.releasePointerCapture ??= () => {};

  // 1. Right-edge pointer trim on 2x reversed clip snaps to playhead at frame 25 (zero drift from visibleFrames = 30)
  editor.playheadFrame = 25;
  events.length = 0;
  let rightHandles = findNodes(editor.trackEl, (n) => n.dataset?.trimEdge === 'right');
  rightHandles[0].dispatchEvent(makePointerEvent('pointerdown', { clientX: 30, pointerId: 1 }));
  // Dragging -3 px (to frame 27) is within 10-frame snap tolerance of playhead 25 -> snaps to 25 (delta = -5 vis -> trim_in = +10)
  editor.trackEl.dispatchEvent(makePointerEvent('pointermove', { clientX: 27, pointerId: 1 }));
  editor.trackEl.dispatchEvent(makePointerEvent('pointerup', { clientX: 27, pointerId: 1 }));
  assert.equal(editor.state.boxes[0].trim_in, 10, 'Right-edge snap at 25 must set trim_in=10 on 2x reversed clip');
  assert.equal(editor.state.boxes[0].trim_out, undefined);
  assert.equal(model.visibleFrames(editor.state, 0), 25);
  assert.equal(editor.state.boxes[0].frames, 60);
  assert.deepEqual(events.filter((e) => e === 'undoStep' || e === 'commit'), ['undoStep', 'commit', 'undoStep']);

  // 2. Left-edge pointer trim right by +5 visible frames -> trims trim_out from 60 to 50 (not inverted!)
  let leftHandles = findNodes(editor.trackEl, (n) => n.dataset?.trimEdge === 'left');
  leftHandles[0].dispatchEvent(makePointerEvent('pointerdown', { clientX: 0, pointerId: 2 }));
  editor.trackEl.dispatchEvent(makePointerEvent('pointermove', { clientX: 5, pointerId: 2, altKey: true }));
  editor.trackEl.dispatchEvent(makePointerEvent('pointerup', { clientX: 5, pointerId: 2, altKey: true }));
  assert.equal(editor.state.boxes[0].trim_in, 10);
  assert.equal(editor.state.boxes[0].trim_out, 50);
  assert.equal(model.visibleFrames(editor.state, 0), 20);

  // 3. Accessible slider bounds & keyboard Arrow / Shift+Arrow on reversed clip
  leftHandles = findNodes(editor.trackEl, (n) => n.dataset?.trimEdge === 'left');
  rightHandles = findNodes(editor.trackEl, (n) => n.dataset?.trimEdge === 'right');
  // Clip 0 is [10, 50) of 60 reversed -> visual left = 60 - 50 = 10 in [0, 49]; visual right = 60 - 10 = 50 in [11, 60]
  assert.equal(leftHandles[0].getAttribute('aria-valuemin'), '0');
  assert.equal(leftHandles[0].getAttribute('aria-valuemax'), '49');
  assert.equal(leftHandles[0].getAttribute('aria-valuenow'), '10');
  assert.equal(rightHandles[0].getAttribute('aria-valuemin'), '11');
  assert.equal(rightHandles[0].getAttribute('aria-valuemax'), '60');
  assert.equal(rightHandles[0].getAttribute('aria-valuenow'), '50');

  // ArrowRight on left handle trims visual left edge inward (trim_out 50 -> 49)
  leftHandles[0].dispatchEvent(makeKeyEvent('ArrowRight'));
  assert.equal(editor.state.boxes[0].trim_out, 49);
  // Shift+ArrowRight on left handle (no left neighbor) coarse-trims visual left edge inward (trim_out 49 -> 39)
  leftHandles = findNodes(editor.trackEl, (n) => n.dataset?.trimEdge === 'left');
  leftHandles[0].dispatchEvent(makeKeyEvent('ArrowRight', { shiftKey: true }));
  assert.equal(editor.state.boxes[0].trim_out, 39);

  // ArrowLeft on right handle trims visual right edge inward (trim_in 10 -> 11)
  rightHandles = findNodes(editor.trackEl, (n) => n.dataset?.trimEdge === 'right');
  rightHandles[0].dispatchEvent(makeKeyEvent('ArrowLeft'));
  assert.equal(editor.state.boxes[0].trim_in, 11);

  // 4. Slip drag on 2x reversed clip: [20, 50) + 5 visible frames -> [10, 40) (-10 source frames)
  editor.state.boxes[0].trim_in = 20;
  editor.state.boxes[0].trim_out = 50;
  editor.commit();
  const slipSpan = editor.defaultSpan();
  editor.trackEl.getBoundingClientRect = () => ({ left: 0, top: 0, right: slipSpan, bottom: 54, width: slipSpan, height: 54 });
  const boxEls = findNodes(editor.trackEl, (n) => n.classList?.contains?.('h3ct-box'));
  boxEls[0].dispatchEvent(makePointerEvent('pointerdown', { clientX: 10, shiftKey: true, pointerId: 3, target: boxEls[0] }));
  editor.trackEl.dispatchEvent(makePointerEvent('pointermove', { clientX: 15, shiftKey: true, pointerId: 3 }));
  editor.trackEl.dispatchEvent(makePointerEvent('pointerup', { clientX: 15, shiftKey: true, pointerId: 3 }));
  assert.equal(editor.state.boxes[0].trim_in, 10);
  assert.equal(editor.state.boxes[0].trim_out, 40);
  assert.equal(model.visibleFrames(editor.state, 0), 15);

  // Undo restores pre-slip bounds
  assert.equal(history.undo(), true);
  assert.equal(editor.state.boxes[0].trim_in, 20);
  assert.equal(editor.state.boxes[0].trim_out, 50);

  // 5. Frozen clip slips at 1x forward speed (+5 visible frames -> [25, 55))
  const frzSpan = editor.defaultSpan();
  editor.trackEl.getBoundingClientRect = () => ({ left: 0, top: 0, right: frzSpan, bottom: 54, width: frzSpan, height: 54 });
  const frzBoxEls = findNodes(editor.trackEl, (n) => n.classList?.contains?.('h3ct-box'));
  frzBoxEls[1].dispatchEvent(makePointerEvent('pointerdown', { clientX: 40, shiftKey: true, pointerId: 4, target: frzBoxEls[1] }));
  editor.trackEl.dispatchEvent(makePointerEvent('pointermove', { clientX: 45, shiftKey: true, pointerId: 4 }));
  editor.trackEl.dispatchEvent(makePointerEvent('pointerup', { clientX: 45, shiftKey: true, pointerId: 4 }));
  assert.equal(editor.state.boxes[1].trim_in, 25);
  assert.equal(editor.state.boxes[1].trim_out, 55);
});

test('TrackEditor pointer trim, keyboard trim, accessible slider bounds, and slip drag on 2x reversed and frozen clips', () => {
  const { editor } = setupCompactEditor({
    version: 1,
    requires: ['clip-edits-1', 'timeline-tracks-1'],
    tracks: [{ id: 't1', name: 'V1', type: 'video' }],
    boxes: [
      { id: 'rev2', track: 't1', start: 10, frames: 60, exact: true, speed: 2.0, reverse: true, prompt: 'Reversed 2x' },
      {
        id: 'frz',
        track: 't1',
        start: 80,
        frames: 60,
        exact: true,
        cut: true,
        trim_in: 20,
        trim_out: 50,
        speed: 2.0,
        reverse: true,
        freeze: { source_take: 'T1', source_frame: 0, frames: 60 },
        prompt: 'Frozen',
      },
    ],
  });
  editor.setStatus({
    ok: true,
    boxes: [
      { id: 'rev2', status: 'done', has_video: true, frames: 60 },
      { id: 'frz', status: 'done', has_video: true, frames: 60 },
    ],
  });
  editor.trackEditor.expanded = true;
  const span = 140;
  editor.trackEditor.render(span);

  const wireLaneRects = () => {
    const bodies = findNodes(editor.trackEditor.root, (n) => n.classList?.contains?.('h3ct-track-body'));
    for (const b of bodies) {
      b.getBoundingClientRect = () => ({ left: 0, top: 0, right: editor.trackEditor.span, bottom: 48, width: editor.trackEditor.span, height: 48 });
    }
    const items = findNodes(
      editor.trackEditor.root,
      (n) => Boolean(n.dataset?.boxId) && !n.classList?.contains?.('is-combined-preview'),
    );
    for (const it of items) {
      it.setPointerCapture ??= () => {};
      it.releasePointerCapture ??= () => {};
    }
    return items;
  };

  // 1. Pointer trim left handle right by +5 visible frames on 2x reversed clip (start 10 -> 15, trim_out 60 -> 50)
  let items = wireLaneRects();
  let leftH = findNodes(items[0], (n) => n.dataset?.trimEdge === 'left')[0];
  leftH.dispatchEvent(makePointerEvent('pointerdown', { clientX: 10, pointerId: 11 }));
  items[0].dispatchEvent(makePointerEvent('pointermove', { clientX: 15, pointerId: 11, altKey: true }));
  items[0].dispatchEvent(makePointerEvent('pointerup', { clientX: 15, pointerId: 11, altKey: true }));
  assert.equal(editor.state.boxes[0].trim_out, 50);
  assert.equal(editor.state.boxes[0].start, 15);
  assert.equal(model.visibleFrames(editor.state, 0), 25);

  // 2. Pointer trim right handle left by -5 visible frames (trim_in 0 -> 10, start stays 15)
  items = wireLaneRects();
  let rightH = findNodes(items[0], (n) => n.dataset?.trimEdge === 'right')[0];
  rightH.dispatchEvent(makePointerEvent('pointerdown', { clientX: 40, pointerId: 12 }));
  items[0].dispatchEvent(makePointerEvent('pointermove', { clientX: 35, pointerId: 12, altKey: true }));
  items[0].dispatchEvent(makePointerEvent('pointerup', { clientX: 35, pointerId: 12, altKey: true }));
  assert.equal(editor.state.boxes[0].trim_in, 10);
  assert.equal(editor.state.boxes[0].trim_out, 50);
  assert.equal(editor.state.boxes[0].start, 15);
  assert.equal(model.visibleFrames(editor.state, 0), 20);

  // 3. Accessible slider bounds & keyboard Arrow / Shift+Arrow on reversed clip
  items = wireLaneRects();
  leftH = findNodes(items[0], (n) => n.dataset?.trimEdge === 'left')[0];
  rightH = findNodes(items[0], (n) => n.dataset?.trimEdge === 'right')[0];
  assert.equal(leftH.getAttribute('aria-valuemin'), '0');
  assert.equal(leftH.getAttribute('aria-valuemax'), '49');
  assert.equal(leftH.getAttribute('aria-valuenow'), '10');
  assert.equal(rightH.getAttribute('aria-valuemin'), '11');
  assert.equal(rightH.getAttribute('aria-valuemax'), '60');
  assert.equal(rightH.getAttribute('aria-valuenow'), '50');

  leftH.dispatchEvent(makeKeyEvent('ArrowRight'));
  assert.equal(editor.state.boxes[0].trim_out, 49);
  items = wireLaneRects();
  leftH = findNodes(items[0], (n) => n.dataset?.trimEdge === 'left')[0];
  leftH.dispatchEvent(makeKeyEvent('ArrowRight', { shiftKey: true }));
  assert.equal(editor.state.boxes[0].trim_out, 39);

  items = wireLaneRects();
  rightH = findNodes(items[0], (n) => n.dataset?.trimEdge === 'right')[0];
  rightH.dispatchEvent(makeKeyEvent('ArrowLeft'));
  assert.equal(editor.state.boxes[0].trim_in, 11);
  items = wireLaneRects();
  rightH = findNodes(items[0], (n) => n.dataset?.trimEdge === 'right')[0];
  rightH.dispatchEvent(makeKeyEvent('ArrowLeft', { shiftKey: true }));
  assert.equal(editor.state.boxes[0].trim_in, 21);

  // 4. Slip drag on 2x reversed clip: [20, 50) + 5 visible frames -> [10, 40) with live slip badge
  editor.state.boxes[0].trim_in = 20;
  editor.state.boxes[0].trim_out = 50;
  editor.state.boxes[0].start = 10;
  editor.commit();
  editor.trackEditor.render(span);
  items = wireLaneRects();
  items[0].dispatchEvent(makePointerEvent('pointerdown', { clientX: 20, shiftKey: true, pointerId: 13 }));
  items[0].dispatchEvent(makePointerEvent('pointermove', { clientX: 25, shiftKey: true, pointerId: 13 }));
  const slipBadge = findNodes(items[0], (n) => n.classList?.contains?.('h3ct-slip-preview'))[0];
  assert.ok(slipBadge, 'TrackEditor slipDrag displays live slip preview badge');
  assert.equal(slipBadge.dataset.slipDelta, '-10');
  assert.equal(slipBadge.textContent, 'Slip -10f (f10–f40)');
  items[0].dispatchEvent(makePointerEvent('pointerup', { clientX: 25, shiftKey: true, pointerId: 13 }));
  assert.equal(editor.state.boxes[0].trim_in, 10);
  assert.equal(editor.state.boxes[0].trim_out, 40);
  assert.equal(editor.state.boxes[0].start, 10);
  assert.equal(model.visibleFrames(editor.state, 0), 15);

  // 5. Slip drag on frozen clip with stale speed/reverse slips at 1x forward (+5 vis -> +5 src)
  items = wireLaneRects();
  items[1].dispatchEvent(makePointerEvent('pointerdown', { clientX: 90, shiftKey: true, pointerId: 14 }));
  items[1].dispatchEvent(makePointerEvent('pointermove', { clientX: 95, shiftKey: true, pointerId: 14 }));
  items[1].dispatchEvent(makePointerEvent('pointerup', { clientX: 95, shiftKey: true, pointerId: 14 }));
  assert.equal(editor.state.boxes[1].trim_in, 25);
  assert.equal(editor.state.boxes[1].trim_out, 55);
  assert.equal(editor.state.boxes[1].start, 80);
});


