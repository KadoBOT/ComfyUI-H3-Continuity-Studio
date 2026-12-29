import test from 'node:test';
import assert from 'node:assert/strict';

import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import { timelineAudioParts } from '../../web/h3c_audio_windows.mjs';
import { buildSequencePlaylist } from '../../web/h3c_sequence_player.mjs';
import { bridgeBadges } from '../../web/h3c_bridges.mjs';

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

  // 5. slideSeam cleanly refuses retimed clips
  const slideState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'b1', frames: 48, exact: true, speed: 0.5, prompt: 'Slow' },
      { id: 'b2', frames: 48, exact: true, cut: true, prompt: 'Next' },
    ],
  }));
  assert.throws(() => model.slideSeam(slideState, 0, 1, 4), /retimed/i);

  // 6. branchFromFrame and insertFreezeFrame on reversed clip keep correct source halves and tracks positions
  const brState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'b1', frames: 48, exact: true, reverse: true, source_take: 'T1', prompt: 'Rev' },
    ],
  }));
  model.branchFromFrame(brState, 0, 20, { activeTakeCreated: 'T1' });
  assert.equal(brState.boxes[0].trim_in, 20);
  assert.equal(brState.boxes[0].trim_out, undefined);

  const frState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1'],
    boxes: [
      { id: 'b1', frames: 48, exact: true, speed: 0.5, reverse: true, source_take: 'T1', prompt: 'Slow rev' },
    ],
  }));
  model.insertFreezeFrame(frState, 0, 20, 24, 'T1');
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

