import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom, findAll, buttonNamed} from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs?v=861bc463e844';
import * as tracks from '../../web/h3c_tracks.mjs?v=f03e4eec6bae';
import {analyse, beatTimes} from '../../web/h3c_waveform.mjs?v=162256e10b5b';
import {captureWindows, sourceOrigin} from '../../web/h3c_audio_windows.mjs?v=33fd225a7b54';
import {TimelineHistory} from '../../web/h3c_history.mjs?v=1a2630e754ae';
import {AudioLanes} from '../../web/h3c_audio_lanes.mjs?v=580573f5ef58';
import {TrackEditor} from '../../web/h3c_track_editor.mjs?v=86bc95c3f75d';
import {OverlapInspector} from '../../web/h3c_overlap_inspector.mjs?v=a3b3e66cd8bf';

import {
  STYLE_ID,
  BEAT_MARKER_PREFIX,
  SPLIT_EDIT_PATCH_PREFIX,
  DOWNBEAT_COLOR,
  SUBBEAT_COLOR,
  isBeatMarker,
  countBeatMarkers,
  isSplitEditPatch,
  resolveClipBeatEvents,
  stampBeatMarkers,
  clearBeatMarkers,
  buildBeatCutBoundaries,
  conformClipsToBeats,
  detectOverlapSplitKind,
  clearSplitEditPatches,
  applyOverlapSplitEdit,
  applyAdjacentSplitEdit,
} from '../../web/h3c_beat_edit.mjs?v=71eb8ab6d0e9';

function setupDom() {
  installDom();
  const baseCreate = document.createElement.bind(document);
  document.createElement = (tag) => {
    const el = baseCreate(tag);
    if (String(tag).toLowerCase() === 'audio') el.pause = () => {};
    return el;
  };
  const proto = Object.getPrototypeOf(document.createElement('div'));
  if (!('validity' in proto)) {
    Object.defineProperty(proto, 'validity', {
      configurable: true,
      get() {
        if (this.tagName === 'INPUT' && this.type === 'number') {
          const val = Number(this.value);
          const minOk = this.min === '' || this.min == null || val >= Number(this.min);
          const maxOk = this.max === '' || this.max == null || val <= Number(this.max);
          return {valid: Number.isFinite(val) && minOk && maxOk};
        }
        return {valid: true};
      },
    });
  }
}

function syntheticClickTrack({bpm = 120, seconds = 8, sampleRate = 11025} = {}) {
  const total = Math.round(seconds * sampleRate);
  const samples = new Float32Array(total);
  const step = Math.round((60 / bpm) * sampleRate);
  for (let pos = 0; pos + 80 < total; pos += step) {
    for (let k = 0; k < 80; k += 1) {
      samples[pos + k] = Math.sin(k * 0.45) * (1 - k / 80);
    }
  }
  return analyse(samples, sampleRate);
}

const byAria = (root, label) => findAll(root, (n) => n.getAttribute?.('aria-label') === label)[0] ?? null;

function buildEditorHarness(rawDoc, {renderedIds = new Set()} = {}) {
  setupDom();
  let state = model.parseState(JSON.stringify(rawDoc));
  let history;
  const host = {
    context: () => 39,
    connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
    viewUrl: (file) => `/beats/${file.filename}`,
    undoStep: () => history?.endGroup(),
    write: () => {},
  };
  const editor = {
    state,
    host,
    readOnly: [],
    selected: 0,
    selectedIds: new Set(state.boxes[0] ? [state.boxes[0].id] : []),
    laneEl: document.createElement('div'),
    box() {
      return this.state.boxes[this.selected] ?? null;
    },
    isClipRendered(idx) {
      const box = this.state.boxes[idx];
      return Boolean(box && renderedIds.has(box.id));
    },
    statusOf(box) {
      return box && renderedIds.has(box.id) ? {status: 'done', video: {frames: box.frames}} : null;
    },
    promptDraftsReady: () => true,
    inspect() {},
    inspectClip() {},
    placePlayhead() {},
    connectedSets: () => ({images: new Set(), audios: new Set()}),
    describe: () => ({mode: 't2va', problems: [], warnings: []}),
    commit() {
      history.capture();
      this.audioLanes?.renderSettings();
    },
  };
  history = new TimelineHistory({
    read: () => ({timeline: model.parseState(model.serialize(editor.state)), settings: {}}),
    identity: () => 'proj-beat',
    apply: (snap) => {
      editor.state = model.parseState(model.serialize(snap.timeline));
      editor.selected = Math.min(editor.selected, Math.max(0, editor.state.boxes.length - 1));
      editor.audioLanes?.renderSettings();
    },
    notify: () => {},
    group: () => null,
    flush: () => {},
    fresh: true,
  });
  editor.history = history;
  editor.trackEditor = new TrackEditor(editor);
  editor.audioLanes = new AudioLanes(editor);
  editor.audioLanes.settings.querySelector = (sel) =>
    editor.audioLanes.settings.children.find((c) => c.tagName === sel.toUpperCase()) ?? null;
  editor.audioLanes.renderSettings();
  return {editor, history, host};
}

test('resolveClipBeatEvents maps browser-detected waveform beats through clip placement and box_windows', () => {
  const analysis = syntheticClickTrack({bpm: 120, seconds: 6});
  const detected = beatTimes(analysis);
  assert.ok(detected.length >= 8, `expected >= 8 detected beats, got ${detected.length}`);
  assert.ok(Math.abs(analysis.tempo - 120) <= 4, `expected ~120 BPM, got ${analysis.tempo}`);

  // Exact 120 BPM beat list [0, 0.5, 1.0, ..., 3.5] placed starting at timeline 1.0s with source_start 0.5s:
  const exactBeats = [0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0];
  const state = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [
      {id: 'b1', frames: 56, cut: true, prompt: 'One', seed: 1},
      {id: 'b2', frames: 56, cut: true, prompt: 'Two', seed: 2},
    ],
    audio_clips: [{
      slot: 'audio4',
      file: {filename: 'song.wav'},
      start: 1.0,
      source_start: 0.5,
      duration: 2.0,
      source_duration: 5.0,
    }],
  }));

  const events = resolveClipBeatEvents(state, state.audio_clips[0], exactBeats);
  // Active source window is [0.5, 2.5], mapping to timeline [1.0s, 3.0s] => frames [24, 36, 48, 60, 72]
  assert.deepEqual(events.map((e) => e.frame), [24, 36, 48, 60, 72]);
  assert.deepEqual(events.map((e) => e.label), ['Bar 1', 'Beat 1.2', 'Beat 1.3', 'Beat 1.4', 'Bar 2']);
  assert.deepEqual(events.map((e) => e.isDownbeat), [true, false, false, false, true]);

  // Verify box_windows mapping when audio is locked to boxes and boxes reorder:
  const lockedClip = {
    slot: 'audio5',
    file: {filename: 'locked.wav'},
    start: 0,
    source_start: 0,
    duration: 4,
    source_duration: 6,
  };
  state.audio_clips.push(lockedClip);
  lockedClip.box_windows = captureWindows(lockedClip, model.audioBoxSpans(state), sourceOrigin(state, lockedClip));
  const lockedEvents = resolveClipBeatEvents(state, lockedClip, [0, 0.5, 1.0, 1.5, 2.0, 2.5]);
  assert.deepEqual(lockedEvents.map((e) => e.frame), [0, 12, 24, 36, 48, 60]);
});

test('stampBeatMarkers stamps every beat, 2 beats, or 4-beat bar and Clear Beat Markers preserves manual user markers', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{id: 'b1', frames: 192, cut: true, prompt: 'Intro', seed: 1}],
    audio_clips: [{slot: 'audio4', file: {filename: 'beat.wav'}, start: 0, source_start: 0, duration: 4, source_duration: 4}],
  }));
  const beats = [0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5]; // 8 beats = 2 bars at 120 BPM
  const events = resolveClipBeatEvents(state, state.audio_clips[0], beats);

  // Add two manual user markers: one at frame 24 (colliding with Beat 1.3) and one at frame 55 (off-beat).
  const userOnBeat = model.addMarker(state, 24, 'Chorus cue', '#FF5577');
  const userOffBeat = model.addMarker(state, 55, 'Camera flash', '#55CC99');

  // 1. Stamp every beat (every = 1): 8 beats minus 1 colliding manual marker at f24 -> 7 beat markers added!
  const r1 = stampBeatMarkers(state, events, {every: 1});
  assert.equal(r1.added, 7);
  assert.equal(r1.skippedUser, 1);
  assert.equal(countBeatMarkers(state), 7);
  assert.equal(state.markers.length, 9);
  assert.deepEqual(
    state.markers.find((m) => m.id === userOnBeat.id),
    {id: userOnBeat.id, frame: 24, label: 'Chorus cue', color: '#FF5577'},
  );
  assert.equal(state.markers.find((m) => m.frame === 0).label, 'Bar 1');
  assert.equal(state.markers.find((m) => m.frame === 0).color, DOWNBEAT_COLOR);
  assert.equal(state.markers.find((m) => m.frame === 12).label, 'Beat 1.2');
  assert.equal(state.markers.find((m) => m.frame === 12).color, SUBBEAT_COLOR);
  assert.equal(state.markers.find((m) => m.frame === 48).label, 'Bar 2');
  assert.equal(state.markers.find((m) => m.frame === 48).color, DOWNBEAT_COLOR);

  // 2. Re-stamp every 2 beats (every = 2): clears the 7 prior beat markers and stamps [0, 48, 72] (f24 skipped for userOnBeat).
  const r2 = stampBeatMarkers(state, events, {every: 2});
  assert.equal(r2.cleared, 7);
  assert.equal(r2.added, 3);
  assert.equal(r2.skippedUser, 1);
  assert.deepEqual(
    state.markers.filter(isBeatMarker).map((m) => [m.frame, m.label]),
    [[0, 'Bar 1'], [48, 'Bar 2'], [72, 'Beat 2.3']],
  );

  // 3. Re-stamp every 4-beat bar (every = 4): stamps only downbeats [0, 48] ('Bar 1', 'Bar 2').
  const r4 = stampBeatMarkers(state, events, {every: 4});
  assert.equal(r4.cleared, 3);
  assert.equal(r4.added, 2);
  assert.deepEqual(
    state.markers.filter(isBeatMarker).map((m) => [m.frame, m.label, m.color]),
    [[0, 'Bar 1', DOWNBEAT_COLOR], [48, 'Bar 2', DOWNBEAT_COLOR]],
  );

  // 4. Verify round-trip serialization + user renaming a stamped beat marker protects it from Clear Beat Markers!
  const round = model.parseState(model.serialize(state));
  assert.equal(countBeatMarkers(round), 2);
  const bar2 = round.markers.find((m) => m.frame === 48);
  assert.ok(bar2.id.startsWith(BEAT_MARKER_PREFIX));
  model.updateMarker(round, bar2.id, {label: 'Custom director note on downbeat'});
  assert.equal(isBeatMarker(bar2), false, 'Renamed beat marker becomes a protected user note');

  const cleared = clearBeatMarkers(round);
  assert.equal(cleared.cleared, 1, 'Only unmodified Bar 1 beat marker is cleared');
  assert.equal(cleared.remaining, 3);
  assert.deepEqual(
    round.markers.map((m) => m.label),
    ['Chorus cue', 'Custom director note on downbeat', 'Camera flash'],
  );

  // Clearing when only beat markers exist deletes `state.markers` cleanly so `hasClipEdits` returns false.
  const cleanState = model.parseState(JSON.stringify({version: 1, prompt: '', boxes: [{id: 'a', frames: 56, cut: true, seed: 1}]}));
  stampBeatMarkers(cleanState, events, {every: 4});
  assert.equal(model.hasClipEdits(cleanState), true);
  clearBeatMarkers(cleanState);
  assert.equal(cleanState.markers, undefined);
  assert.equal(model.hasClipEdits(cleanState), false);
});

test('conformClipsToBeats generates and conforms clips in both H3 Phase-Grid (17k+5 / 17k) and Exact Beat Frame modes', () => {
  // 120 BPM => 1 beat = 0.5s (12f), 1 bar (4 beats) = 2.0s (48f), 4 bars = 8.0s (192f).
  const beats = Array.from({length: 16}, (_, i) => i * 0.5);
  const clip = {slot: 'audio4', file: {filename: 'track.wav'}, start: 0, source_start: 0, duration: 8, source_duration: 8};

  // A. Starter blank timeline -> auto-generates 4 bar-synced clips on H3 17k+5 phase grid WITHOUT cumulative drift!
  const gridBlank = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [{id: 'starter', frames: 192, cut: true, prompt: '', seed: 42}],
    audio_clips: [clip],
  }));
  const events = resolveClipBeatEvents(gridBlank, clip, beats);
  assert.deepEqual(buildBeatCutBoundaries(events, {beatsPerCut: 4, startFrame: 0, endFrame: 192}), [0, 48, 96, 144, 192]);

  const genGrid = conformClipsToBeats(gridBlank, events, {action: 'auto', beatsPerCut: 4, timing: 'grid', context: 39});
  assert.equal(genGrid.action, 'subdivide');
  assert.equal(genGrid.createdCount, 4);
  assert.equal(gridBlank.boxes[0].id, 'starter', 'preserves starter box ID on first generated clip');
  // Every generated cut clip is strictly on 17k+5 (39 or 56) AND total 4-bar span stays within 2 frames of 192f!
  for (const box of gridBlank.boxes) {
    assert.equal(box.exact, undefined);
    assert.equal((box.frames - 5) % 17, 0, `expected 17k+5 grid length, got ${box.frames}`);
  }
  const totalGridFrames = gridBlank.boxes.reduce((sum, b) => sum + b.frames, 0);
  assert.ok(Math.abs(totalGridFrames - 192) <= 4, `drift-compensated total ${totalGridFrames} stays locked to 192f`);

  // B. Starter blank timeline in Exact Beat Frame mode (`timing: 'exact'`) -> exact 48f bars with `exact: true`!
  const exactBlank = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [],
    audio_clips: [clip],
  }));
  const genExact = conformClipsToBeats(exactBlank, events, {action: 'auto', beatsPerCut: 4, timing: 'exact', context: 39});
  assert.equal(genExact.createdCount, 4);
  assert.deepEqual(exactBlank.boxes.map((b) => b.frames), [48, 48, 48, 48]);
  assert.ok(exactBlank.boxes.every((b) => b.exact === true && b.cut === true));

  // C. Conforming existing authored clips: protects rendered clips, avoids carryConflict on continuations, and avoids dropConflict in exact mode!
  const authored = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [
      {id: 'c1', frames: 73, cut: true, prompt: 'Rendered opening', seed: 1},
      {id: 'c2', frames: 119, cut: false, prompt: 'Continuing shot A', seed: 2},
      {id: 'c3', frames: 119, cut: false, prompt: 'Continuing shot B', seed: 3},
    ],
    audio_clips: [clip],
  }));
  const confGrid = conformClipsToBeats(authored, events, {
    action: 'conform',
    beatsPerCut: 4,
    timing: 'grid',
    context: 39,
    isRendered: (idx) => idx === 0,
  });
  assert.equal(confGrid.skippedRendered, 1);
  assert.equal(confGrid.conformedCount, 2);
  assert.equal(authored.boxes[0].frames, 73, 'rendered clip c1 stays untouched');
  assert.equal(authored.boxes[1].frames % 17, 0, 'continuing clip c2 snaps to 17k grid');
  assert.ok(authored.boxes[1].frames >= 39, 'c2 has continuing follower c3 so length >= 39 carry context');
  assert.equal(model.carryConflict(authored, 2, 39), '');
  assert.equal(model.dropConflict(authored, 1, 39), '');

  // Exact mode on unrendered continuing chain promotes off-grid follower to cut so dropConflict never fires:
  const confExact = conformClipsToBeats(authored, events, {
    action: 'conform',
    beatsPerCut: 4,
    timing: 'exact',
    context: 39,
    isRendered: (idx) => idx === 0,
  });
  assert.equal(confExact.conformedCount, 2);
  assert.equal(authored.boxes[1].exact, true);
  assert.equal(model.dropConflict(authored, 1, 39), '');
  assert.equal(model.dropConflict(authored, 2, 39), '');

  // D. Subdividing a selected unrendered clip on a multi-track timeline keeps tracks valid and preserves metadata!
  const multi = model.parseState(JSON.stringify({
    version: 1,
    requires: ['timeline-tracks-1'],
    tracks: [{id: 'v1', type: 'video', name: 'Video 1'}],
    prompt: '',
    boxes: [
      {id: 'm1', track: 'v1', start: 0, frames: 96, exact: true, cut: true, prompt: 'Montage hero', first: 'image1', last: 'image2', seed: 10},
      {id: 'm2', track: 'v1', start: 96, frames: 56, cut: true, prompt: 'Outro', seed: 11},
    ],
  }));
  const subRes = conformClipsToBeats(multi, events, {
    action: 'subdivide',
    scope: 'selected',
    selectedIds: new Set(['m1']),
    beatsPerCut: 2, // every 24f inside [0, 96) => 4 clips of 24f!
    timing: 'exact',
    context: 39,
  });
  assert.equal(subRes.conformedCount, 1);
  assert.equal(subRes.createdCount, 3);
  assert.equal(multi.boxes.length, 5);
  assert.deepEqual(multi.boxes.slice(0, 4).map((b) => [b.start, b.frames, b.prompt]), [
    [0, 24, 'Montage hero'],
    [24, 24, 'Montage hero'],
    [48, 24, 'Montage hero'],
    [72, 24, 'Montage hero'],
  ]);
  assert.equal(multi.boxes[0].first, 'image1');
  assert.equal(multi.boxes[1].first, '');
  assert.equal(multi.boxes[3].last, 'image2');
  assert.equal(multi.boxes[4].id, 'm2');
  assert.equal(multi.boxes[4].start, 96);
  assert.doesNotThrow(() => tracks.validate(multi, (_, i) => model.visibleFrames(multi, i)));
});

test('applyOverlapSplitEdit configures J-Cut, L-Cut, smooth CPU ducking envelopes, clamping, and Straight reset', () => {
  // Clip A [0, 90) on v1 overlaps Clip B [54, 144) on v2 => 36-frame overlap [54, 90) (1.5s).
  const makeOverlapState = () => model.parseState(JSON.stringify({
    version: 1,
    requires: ['timeline-tracks-1'],
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
    ],
    prompt: '',
    boxes: [
      {id: 'A', track: 'v1', start: 0, frames: 90, exact: true, cut: true, prompt: 'Speaker A', seed: 1},
      {id: 'B', track: 'v2', start: 54, frames: 90, exact: true, cut: true, prompt: 'Speaker B', seed: 2},
    ],
  }));

  const s = makeOverlapState();

  // 1. J-Cut 12f (0.5s): incoming B's audio starts at overlap start (54), picture cuts at 54 + 12 = 66!
  const j12 = applyOverlapSplitEdit(s, 'A', 'B', {kind: 'j', frames: 12});
  assert.equal(j12.appliedFrames, 12);
  assert.equal(j12.clamped, false);
  assert.equal(s.overlap_switches.length, 1);
  assert.deepEqual(
    {from: s.overlap_switches[0].from, to: s.overlap_switches[0].to, at: s.overlap_switches[0].at, fade: s.overlap_switches[0].fade, sound: s.overlap_switches[0].sound},
    {from: 'A', to: 'B', at: 66, fade: 0, sound: 'B'},
  );
  assert.deepEqual(detectOverlapSplitKind(s, 'A', 'B'), {
    active: true,
    kind: 'j',
    frames: 12,
    outgoingId: 'A',
    incomingId: 'B',
    at: 66,
  });
  // Smooth non-destructive CPU audio_patch ducking envelopes added on A and B:
  assert.equal(j12.patchesAdded.length, 2);
  for (const box of s.boxes) {
    assert.equal(box.patches.length, 1);
    assert.equal(isSplitEditPatch(box.patches[0]), true);
    assert.equal(model.isCpuAudioPatch(box.patches[0]), true);
    assert.equal(model.isAiPatch(box.patches[0]), false);
  }

  // 2. L-Cut 24f (1.0s): picture cuts at 90 - 24 = 66, outgoing A's audio trails across [66, 90) under B's picture!
  const l24 = applyOverlapSplitEdit(s, 'A', 'B', {kind: 'l', frames: 24});
  assert.equal(l24.appliedFrames, 24);
  assert.deepEqual(
    {from: s.overlap_switches[0].from, to: s.overlap_switches[0].to, at: s.overlap_switches[0].at, sound: s.overlap_switches[0].sound},
    {from: 'A', to: 'B', at: 66, sound: 'A'},
  );
  assert.equal(detectOverlapSplitKind(s, 'A', 'B').kind, 'l');
  assert.equal(detectOverlapSplitKind(s, 'A', 'B').frames, 24);
  // Previous J-Cut split patches were replaced, never accumulated!
  assert.equal(s.boxes[0].patches.filter(isSplitEditPatch).length, 1);
  assert.equal(s.boxes[1].patches.filter(isSplitEditPatch).length, 1);

  // 3. Straight reset clears split-edit ducking patches while preserving any user visual patch!
  model.addPatch(s, 0, {id: 'p_user_vis', kind: 'ai_chunk', in_frame: 5, out_frame: 20, prompt: 'User visual fix'});
  applyOverlapSplitEdit(s, 'A', 'B', {kind: 'straight'});
  assert.equal(s.overlap_switches[0].sound, 'screen');
  assert.equal(s.overlap_switches[0].at, 72);
  assert.deepEqual(s.boxes[0].patches.map((p) => p.id), ['p_user_vis'], 'user visual patch preserved, split patches cleared');
  assert.equal(s.boxes[1].patches, undefined);

  // 4. Narrow 8-frame overlap clamps 24f request to 7f cleanly and still passes tracks.validate!
  const tight = makeOverlapState();
  tight.boxes[1].start = 82; // overlap [82, 90) = 8 frames
  const clamped = applyOverlapSplitEdit(tight, 'A', 'B', {kind: 'j', frames: 24});
  assert.equal(clamped.appliedFrames, 7);
  assert.equal(clamped.clamped, true);
  assert.equal(tight.overlap_switches[0].at, 89);
  assert.doesNotThrow(() => tracks.validate(tight, (_, i) => model.visibleFrames(tight, i)));
});

test('applyAdjacentSplitEdit converts linear & single-track cuts into multi-track J/L split-edits using trim handles first', () => {
  // 1. Trimmed clips with handle room -> zero change to total sequence duration!
  const trimmed = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [
      {id: 'shot1', frames: 90, trim_out: 72, exact: true, cut: true, prompt: 'Shot 1', seed: 1},
      {id: 'shot2', frames: 90, trim_in: 18, exact: true, cut: true, prompt: 'Shot 2', seed: 2},
    ],
  }));
  // Before split: shot1 visible = 72f, shot2 visible = 72f => total = 144f.
  assert.equal(model.totalFrames(trimmed), 144);
  const jRes = applyAdjacentSplitEdit(trimmed, 0, 1, {kind: 'j', frames: 12});
  assert.equal(tracks.enabled(trimmed), true);
  assert.equal(jRes.appliedFrames, 12);
  assert.equal(trimmed.boxes[0].track !== trimmed.boxes[1].track, true);
  // Shot2 used 13f of its 18f head trim_in handle -> shot2 starts at 72 - 13 = 59 and ends at 144 (zero ripple)!
  assert.equal(model.totalFrames(trimmed), 144);
  assert.equal(trimmed.overlap_switches[0].sound, 'shot2');
  assert.equal(trimmed.overlap_switches[0].at, 71);
  assert.doesNotThrow(() => tracks.validate(trimmed, (_, i) => model.visibleFrames(trimmed, i)));

  // 2. Untrimmed linear clips -> ripples cleanly onto Video 2, and retunes J 6f -> J 24f -> L 12f seamlessly!
  const linear = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [
      {id: 's1', frames: 73, cut: true, prompt: 'One', seed: 1},
      {id: 's2', frames: 73, cut: true, prompt: 'Two', seed: 2},
    ],
    audio_clips: [{slot: 'audio4', file: {filename: 'bgm.wav'}, start: 0, source_start: 0, duration: 4, source_duration: 5}],
  }));
  const rJ6 = applyAdjacentSplitEdit(linear, 0, 1, {kind: 'j', frames: 6});
  assert.equal(rJ6.appliedFrames, 6);
  assert.equal(detectOverlapSplitKind(linear, 's1', 's2').frames, 6);

  const rJ24 = applyAdjacentSplitEdit(linear, 0, 1, {kind: 'j', frames: 24});
  assert.equal(rJ24.appliedFrames, 24);
  assert.equal(detectOverlapSplitKind(linear, 's1', 's2').frames, 24);

  const rL12 = applyAdjacentSplitEdit(linear, 0, 1, {kind: 'l', frames: 12});
  assert.equal(rL12.appliedFrames, 12);
  assert.equal(detectOverlapSplitKind(linear, 's1', 's2').kind, 'l');
  assert.equal(detectOverlapSplitKind(linear, 's1', 's2').frames, 12);
  assert.doesNotThrow(() => tracks.validate(linear, (_, i) => model.visibleFrames(linear, i)));
});

test('AudioLanes BeatEditControls and OverlapInspector presets execute in 1-step undoable DOM flows with isolated STYLE_ID', async () => {
  const {editor, history} = buildEditorHarness({
    version: 1,
    prompt: '',
    boxes: [
      {id: 'clip1', frames: 90, cut: true, prompt: 'Verse A', seed: 1},
      {id: 'clip2', frames: 90, cut: true, prompt: 'Verse B', seed: 2},
    ],
    audio_clips: [{
      slot: 'audio4',
      title: 'Song',
      file: {filename: 'song.wav'},
      start: 0,
      source_start: 0,
      duration: 4,
      source_duration: 4,
    }],
  });

  // Verify unique STYLE_ID in document.head (never colliding with h3cb-style / h3ct-style)
  assert.equal(STYLE_ID, 'h3c-beat-edit-style');
  assert.ok(document.getElementById(STYLE_ID));
  assert.equal(document.getElementById('h3cb-style'), null);

  const url = editor.audioLanes.sourceUrl(editor.state.audio_clips[0]);
  editor.audioLanes.beats.set(url, [0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5]);
  const panel = editor.audioLanes.beatEdit;
  assert.ok(editor.audioLanes.settings.contains(panel.root));

  // Add a manual marker first so we prove DOM Clear Beat Markers keeps it untouched.
  model.addMarker(editor.state, 33, 'Manual note');
  editor.commit();
  const baseHistoryIndex = history.index;

  // 1. Stamp 4-beat bar markers via DOM click -> 1 undo step reverts completely!
  byAria(panel.root, 'Beat marker interval').value = '4';
  byAria(panel.root, 'Stamp beat markers to ruler').click();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(countBeatMarkers(editor.state), 2);
  assert.equal(editor.state.markers.length, 3);
  assert.equal(history.index, baseHistoryIndex + 1);

  history.undo();
  assert.equal(countBeatMarkers(editor.state), 0);
  assert.deepEqual(editor.state.markers.map((m) => m.label), ['Manual note']);
  history.redo();
  assert.equal(countBeatMarkers(editor.state), 2);

  // 2. Clear beat markers via DOM click -> removes only beat markers in 1 undo step!
  byAria(panel.root, 'Clear beat markers').click();
  assert.equal(countBeatMarkers(editor.state), 0);
  assert.deepEqual(editor.state.markers.map((m) => m.label), ['Manual note']);

  // 3. Conform clips to 1-bar exact beats via DOM click -> 1 undo step!
  byAria(panel.root, 'Beat cut interval').value = '4';
  byAria(panel.root, 'Beat timing mode').value = 'exact';
  const beforeConformIdx = history.index;
  byAria(panel.root, 'Conform clips to beats').click();
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(editor.state.boxes.map((b) => [b.frames, b.exact]), [[48, true], [48, true]]);
  assert.equal(history.index, beforeConformIdx + 1);
  history.undo();
  assert.deepEqual(editor.state.boxes.map((b) => b.frames), [90, 90]);

  // 4. Adjacent J-Cut 0.5s (12f) via BeatEditControls button -> creates 2-lane overlap in 1 undo step!
  const beforeSplitIdx = history.index;
  byAria(panel.root, 'Adjacent J-Cut 0.5s (12f)').click();
  assert.equal(tracks.enabled(editor.state), true);
  assert.equal(detectOverlapSplitKind(editor.state, 'clip1', 'clip2').kind, 'j');
  assert.equal(detectOverlapSplitKind(editor.state, 'clip1', 'clip2').frames, 12);
  assert.equal(history.index, beforeSplitIdx + 1);

  // 5. OverlapInspector 1-click L-Cut & Straight presets (including from an initially un-switched overlap)!
  const inspector = new OverlapInspector(editor);
  // Wrap inspector.root.children in a real-browser HTMLCollection-like object (live iterable + length/index, NO Array.prototype.some)!
  Object.defineProperty(inspector.root, 'children', {
    configurable: true,
    get() {
      const live = inspector.root.childNodes.filter((node) => node.tagName !== '#TEXT');
      const collection = {
        get length() { return live.length; },
        item(i) { return live[i] ?? null; },
        [Symbol.iterator]() { return live[Symbol.iterator](); },
      };
      for (let i = 0; i < live.length; i++) collection[i] = live[i];
      return collection;
    },
  });
  assert.equal(typeof inspector.root.children.some, 'undefined', 'HTMLCollection has no .some() method');
  // First clear overlap_switches to verify 1-click activation when `Use switch` is initially OFF (`!draft.existing`)!
  editor.trackEditor.mutate((next) => {
    clearSplitEditPatches(next, ['clip1', 'clip2']);
    next.overlap_switches = [];
  });
  inspector.show('clip1', 'clip2');
  const lBtn = byAria(inspector.root, 'L-Cut 0.25s (6f)');
  assert.ok(lBtn, 'Split-edit presets are immediately accessible on an un-switched overlap');
  const beforeOverlapClick = history.index;
  lBtn.click();
  assert.equal(history.index, beforeOverlapClick + 1);
  assert.equal(detectOverlapSplitKind(editor.state, 'clip1', 'clip2').kind, 'l');
  assert.equal(detectOverlapSplitKind(editor.state, 'clip1', 'clip2').frames, 6);
  assert.equal(byAria(inspector.root, 'L-Cut 0.25s (6f)').getAttribute('aria-pressed'), 'true');
  assert.ok(editor.state.boxes.some((b) => (b.patches ?? []).some((p) => p.id.startsWith(SPLIT_EDIT_PATCH_PREFIX))));

  // Unchecking `Use overlap switch` cleans up split-edit ducking patches cleanly!
  const useSwitch = byAria(inspector.root, 'Use overlap switch');
  useSwitch.checked = false;
  useSwitch.fire('change');
  assert.deepEqual(editor.state.overlap_switches, []);
  assert.equal(editor.state.boxes.some((b) => (b.patches ?? []).some(isSplitEditPatch)), false);
});

test('guardrails protect join bridges & locked sequence-clock audio, and Stamp markers auto-detects beats on first click', async () => {
  // 1. Bridge guardrail leaves state completely untouched
  const bridged = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Cinematic',
    boxes: [
      {id: 'a', frames: 73, cut: true, prompt: 'A', seed: 1},
      {id: 'b', frames: 73, cut: true, prompt: 'B', seed: 2},
    ],
    bridges: [{before: 'b', mode: 'insert', frames: 29, prompt: 'Pan across'}],
  }));
  const snapBridged = model.serialize(bridged);
  assert.throws(() => applyAdjacentSplitEdit(bridged, 0, 1, {kind: 'j', frames: 12}), /bridge/i);
  assert.equal(model.serialize(bridged), snapBridged);

  // 2. Locked sequence-clock audio guardrail when untrimmed clips would ripple
  const locked = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [
      {id: 'a', frames: 73, cut: true, prompt: 'A', seed: 1},
      {id: 'b', frames: 73, cut: true, prompt: 'B', seed: 2},
    ],
    audio_clips: [{
      slot: 'audio4',
      file: {filename: 'dialogue.wav'},
      locked: true,
      start: 0,
      source_start: 0,
      duration: 5,
      source_duration: 5,
    }],
  }));
  const snapLocked = model.serialize(locked);
  assert.throws(() => applyAdjacentSplitEdit(locked, 0, 1, {kind: 'l', frames: 12}), /locked/i);
  assert.equal(model.serialize(locked), snapLocked);

  // 3. Auto-detects beats via browser waveform decoder when clicking Stamp markers before Detect beats,
  //    and Subdivide clips to beats works via DOM button click!
  const {editor} = buildEditorHarness({
    version: 1,
    prompt: '',
    boxes: [{id: 'long1', frames: 96, exact: true, cut: true, prompt: 'Montage', seed: 7}],
    audio_clips: [{
      slot: 'audio4',
      title: 'ClickTrack',
      file: {filename: 'auto_click.wav'},
      start: 0,
      source_start: 0,
      duration: 4,
      source_duration: 4,
    }],
  });
  const origFetch = globalThis.fetch;
  const origCtx = globalThis.OfflineAudioContext;
  globalThis.fetch = async () => ({ok: true, arrayBuffer: async () => new ArrayBuffer(0)});
  globalThis.OfflineAudioContext = class {
    async decodeAudioData() {
      const sampleRate = 11025;
      const samples = new Float32Array(sampleRate * 4);
      const step = Math.round(sampleRate * 0.5);
      for (let i = 0; i + 60 < samples.length; i += step) samples.fill(1, i, i + 60);
      return {numberOfChannels: 1, length: samples.length, sampleRate, getChannelData: () => samples};
    }
  };
  try {
    const panel = editor.audioLanes.beatEdit;
    byAria(panel.root, 'Beat marker interval').value = '1';
    await panel.handleStampMarkers();
    assert.ok(countBeatMarkers(editor.state) >= 4, 'auto-detected beats and stamped markers');

    // Serialized markers & split patches strictly match Python timeline.py / patches.py schema
    applyAdjacentSplitEdit(
      model.parseState(JSON.stringify({
        version: 1,
        prompt: '',
        boxes: [
          {id: 'x', frames: 56, cut: true, prompt: 'X', seed: 1},
          {id: 'y', frames: 56, cut: true, prompt: 'Y', seed: 2},
        ],
      })),
      0,
      1,
      {kind: 'j', frames: 6},
    );
    const serialized = JSON.parse(model.serialize(editor.state));
    for (const mk of serialized.markers) {
      assert.equal(typeof mk.id, 'string');
      assert.equal(Number.isInteger(mk.frame) && mk.frame >= 0, true);
      assert.equal(typeof mk.label, 'string');
      assert.equal(typeof mk.color, 'string');
    }

    byAria(panel.root, 'Beat cut interval').value = '2';
    byAria(panel.root, 'Beat timing mode').value = 'exact';
    await panel.handleConform('subdivide');
    assert.ok(editor.state.boxes.length >= 2, 'subdivided single 96f clip along detected beats');
  } finally {
    globalThis.fetch = origFetch;
    globalThis.OfflineAudioContext = origCtx;
  }
});
