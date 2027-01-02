// A recording that plays through inserted bridges, as tests/python/test_audio_through_bridges.py has it: it runs on
// while a bridge plays, so every box after the bridge hears it later by the bridge's time.
import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom} from './fake_dom.mjs';
import {captureWindows, resolveWindows, boxWindows, outputWindows, coalesceWindows, lockEligibility, timelineAudioParts,
  THROUGH_BRIDGES_FEATURE} from '../../web/h3c_audio_windows.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import {buildSequencePlaylist} from '../../web/h3c_sequence_player.mjs';
import {computeExpandedSpans, heardAudioSlices} from '../../web/h3c_expanded_timeline.mjs';
import {projectTimedText, setTextSync, textClock} from '../../web/h3c_timed_text.mjs';
import {AudioLanes} from '../../web/h3c_audio_lanes.mjs';

installDom();
const create = document.createElement;
document.createElement = tag => { const node = create(tag); if (tag === 'audio') node.pause = () => { node.paused = true; }; return node; };
const FILE = {type: 'input', filename: 'line.wav', subfolder: ''};
const SPANS = [{id: 'a', start: 0, duration: 4}, {id: 'b', start: 4, duration: 4}, {id: 'c', start: 8, duration: 4}];
const BRIDGED = [SPANS[0], {...SPANS[1], inserted: .5}, {...SPANS[2], inserted: 1}];
const song = (extra = {}) => ({slot: 'audio1', file: FILE, start: 0, source_start: 0, duration: 12, ...extra});
const lane = (extra = {}) => { const clip = song(extra); return {...clip, box_windows: captureWindows(clip, SPANS, {file: FILE})}; };
// Three 4 s boxes joined by cuts, with half a second of bridge before the second and the third.
const film = (clips, {bridges = true, ...extra} = {}) => model.parseState(JSON.stringify({version: 1, prompt: '',
  boxes: ['a', 'b', 'c'].map(id => ({id, frames: 96, prompt: 'A quiet street.', seed: 1, cut: id !== 'a', exact: true})),
  audio_clips: clips, bridges: bridges ? [{before: 'b', frames: 12, seed: 1, prompt: ''}, {before: 'c', frames: 12, seed: 1, prompt: ''}] : [],
  ...extra}));
const heard = windows => windows.map(w => [w.box, w.start, w.source_start, w.duration]);
const box = id => ({frames: 96, coverage: [{box: id, first: 0, frames: 96}]}), bridge = () => ({frames: 12, coverage: []});
const PARTS = [box('a'), bridge(), box('b'), bridge(), box('c')];

test('the feature has the name the Python reader knows, and the editor writes it only when a clip uses the setting', () => {
  assert.equal(THROUGH_BRIDGES_FEATURE, 'audio-through-bridges-1');
  assert.ok(model.OWN_FEATURES.includes(THROUGH_BRIDGES_FEATURE));
  const saved = JSON.parse(model.serialize(film([song({through_bridges: true})])));
  assert.ok(saved.requires.includes(THROUGH_BRIDGES_FEATURE));
  assert.equal(saved.audio_clips[0].through_bridges, true);
  assert.equal(model.parseState(JSON.stringify(saved)).audio_clips[0].through_bridges, true);
  assert.equal((JSON.parse(model.serialize(film([song()]))).requires ?? []).includes(THROUGH_BRIDGES_FEATURE), false);
});

test('a box knows the bridge time inserted before it', () => {
  assert.deepEqual(model.audioBoxSpans(film([song()])), BRIDGED);
  assert.deepEqual(model.audioBoxSpans(film([song()], {bridges: false})), SPANS);
  const index = model.buildAudioIndex(film([song()]));
  assert.deepEqual(index.spans, BRIDGED);
  // A replacement bridge inserts no time, and neither does a bridge the film no longer keeps.
  const replaced = film([song()]); replaced.bridges = [{before: 'b', mode: 'replace', left: 14, right: 15}];
  assert.deepEqual(model.audioBoxSpans(replaced), SPANS);
  const dropped = film([song()]); dropped.boxes[1].cut = false;
  assert.deepEqual(model.audioBoxSpans(dropped).map(span => span.inserted), [undefined, undefined, .5]);
});

test('each box after a bridge hears the recording later by the bridge', () => {
  const expected = [['a', 0, 0, 4], ['b', 4, 4.5, 4], ['c', 8, 9, 4]];
  assert.deepEqual(heard(resolveWindows(song({through_bridges: true}), BRIDGED)), expected);
  assert.deepEqual(heard(resolveWindows(lane({through_bridges: true}), BRIDGED)), expected);
  // Left off, nothing moves; and without a bridge a clip that is not locked to boxes is still one window.
  assert.deepEqual(heard(resolveWindows(song(), BRIDGED)), [[null, 0, 0, 12]]);
  assert.deepEqual(heard(resolveWindows(lane(), BRIDGED)), [['a', 0, 0, 4], ['b', 4, 4, 4], ['c', 8, 8, 4]]);
  assert.deepEqual(heard(resolveWindows(song({through_bridges: true}), SPANS)), [[null, 0, 0, 12]]);
  // Only bridges inside the recording move it.
  const late = {slot: 'audio1', file: FILE, start: 5, source_start: 2, duration: 6, through_bridges: true};
  assert.deepEqual(heard(resolveWindows(late, BRIDGED)), [['b', 5, 2, 3], ['c', 8, 5.5, 3]]);
  assert.deepEqual(heard(resolveWindows({...late, box_windows: captureWindows(late, SPANS, {file: FILE})}, BRIDGED)), [['b', 5, 2, 3], ['c', 8, 5.5, 3]]);
  // Through the model, from the film itself.
  assert.deepEqual(model.resolvedAudio(film([song({through_bridges: true})])).map(w => [w.slot, w.box, w.source_start]),
    [['audio1', 'a', 0], ['audio1', 'b', 4.5], ['audio1', 'c', 9]]);
});

test('every clip has a window per box for whoever shows the piece a box hears', () => {
  assert.deepEqual(heard(boxWindows(song(), SPANS)), [['a', 0, 0, 4], ['b', 4, 4, 4], ['c', 8, 8, 4]]);
  assert.deepEqual(heard(boxWindows(song({through_bridges: true}), BRIDGED)), [['a', 0, 0, 4], ['b', 4, 4.5, 4], ['c', 8, 9, 4]]);
  assert.deepEqual(heard(boxWindows(lane(), BRIDGED)), heard(resolveWindows(lane(), BRIDGED)));
  const spansOf = state => boxWindows(state.audio_clips[0], model.audioBoxSpans(state))
    .map(w => [w.box, w.source_start, w.source_start + w.duration]);
  assert.deepEqual(spansOf(film([song()])), [['a', 0, 4], ['b', 4, 8], ['c', 8, 12]]);
  assert.deepEqual(spansOf(film([song({through_bridges: true})])), [['a', 0, 4], ['b', 4.5, 8.5], ['c', 9, 13]]);
});

test('the full video plays the recording unbroken over the longer video', () => {
  for (const clip of [song({through_bridges: true}), lane({through_bridges: true})]) {
    const windows = coalesceWindows(outputWindows(clip, resolveWindows(clip, BRIDGED), PARTS));
    assert.deepEqual(windows.map(w => [w.start, w.source_start, w.duration]), [[0, 0, 13]]);
  }
  // Left off, it stops for each bridge, locked to its boxes or not.
  for (const clip of [song(), lane()]) {
    const windows = coalesceWindows(outputWindows(clip, resolveWindows(clip, BRIDGED), PARTS));
    assert.deepEqual(windows.map(w => [w.start, w.source_start, w.duration]), [[0, 0, 4], [4.5, 4, 4], [9, 8, 4]]);
  }
  // A bridge the recording does not cross is not played through: it ends with the first box, or starts on the third.
  const short = {slot: 'audio1', file: FILE, start: 0, source_start: 0, duration: 4, through_bridges: true};
  assert.deepEqual(heard(outputWindows(short, resolveWindows(short, BRIDGED), PARTS)), [['a', 0, 0, 4]]);
  const late = {slot: 'audio1', file: FILE, start: 8, source_start: 0, duration: 4, through_bridges: true};
  assert.deepEqual(heard(outputWindows(late, resolveWindows(late, BRIDGED), PARTS)), [['c', 9, 0, 4]]);
  // A stretch with no picture marked inserted: false (e.g. disabled-clip gap) is not backfilled by through_bridges.
  const spans = [SPANS[0], {id: 'b', start: 4.5, duration: 4}], gap = [box('a'), {frames: 12, coverage: [], inserted: false}, box('b')];
  const recording = {slot: 'audio1', file: FILE, start: 0, source_start: 0, duration: 8.5, through_bridges: true};
  recording.box_windows = captureWindows(recording, spans, {file: FILE});
  assert.deepEqual(
    coalesceWindows(outputWindows(recording, resolveWindows(recording, spans), gap)).map(w => [w.start, w.source_start, w.duration]),
    [[0, 0, 4], [4.5, 4.5, 4]],
  );
  delete recording.through_bridges;
  assert.equal(coalesceWindows(outputWindows(recording, resolveWindows(recording, spans), gap)).length, 2);
});

test('locking a recording that plays through bridges to its boxes changes nothing heard', () => {
  const state = film([song({through_bridges: true, in_full_video: true})]);
  assert.deepEqual(timelineAudioParts(state), PARTS);
  assert.deepEqual(lockEligibility(state, state.audio_clips[0]), {ok: true, conflicts: []});
});

test('a line and timed text are where the recording is heard', () => {
  const cue = {id: 'c1', recording: {slot: 'audio1', file: FILE}, start: 5, end: 6, text: 'Hello there.', speaker: 'Mara', portrayal: 'on_screen'};
  const speaks = clips => { const state = film(clips, {dialogue: {version: 1, cues: [cue]}}); return [0, 1, 2].map(index => model.speaks(state, index)); };
  // 5–6 s of the recording: box b in both, from 5 s on the Timeline left off and from 4.5 s played through.
  assert.deepEqual(speaks([song()]), [false, true, false]);
  assert.deepEqual(speaks([song({through_bridges: true})]), [false, true, false]);
  const early = {...cue, start: 4.1, end: 4.4};
  const where = clips => { const state = film(clips, {dialogue: {version: 1, cues: [early]}}); return [0, 1, 2].map(index => model.speaks(state, index, model.buildAudioIndex(state))); };
  // 4.1–4.4 s of the recording plays under the bridge once it plays through: no box speaks it.
  assert.deepEqual(where([song()]), [false, true, false]);
  assert.deepEqual(where([song({through_bridges: true})]), [false, false, false]);
  const value = {version: 1, source_name: 'words', source_sha256: '0'.repeat(64), enabled: true, sync_audio: true, audio_slot: 'audio1',
    start: 0, source_start: 0, duration: 12, direction: '', cues: [{id: 'x', start: 5, end: 6, text: ' Hello'}]};
  for (const make of [song, lane]) {
    for (const [clip, expected] of [[make(), 1000], [make({through_bridges: true}), 500]]) {
      const state = film([clip]);
      assert.deepEqual(projectTimedText(value, state.audio_clips, 4, 96, 0, model.resolvedAudio(state)).cues.map(item => item.start_ms), [expected]);
    }
  }
  const through = film([song({through_bridges: true})]);
  assert.deepEqual(textClock(value, through.audio_clips, model.resolvedAudio(through)).placements.map(w => w.source_start), [0, 4.5, 9]);
  assert.equal(textClock(value, film([song()]).audio_clips, model.resolvedAudio(film([song()]))).placements, undefined);
  // Text cannot leave a recording whose boxes no longer hear one unbroken stretch of it.
  through.timed_text = structuredClone(value);
  assert.throws(() => setTextSync(through, false), /plays through bridges/i);
  const plain = film([song({through_bridges: true})], {bridges: false}); plain.timed_text = structuredClone(value);
  setTextSync(plain, false); assert.equal(plain.timed_text.sync_audio, false);
});

test('the audio settings have the choice for every recording, and it is one edit', () => {
  const all = node => [node, ...node.children.flatMap(all)];
  const state = film([song({title: 'Song', source_duration: 40})]);
  const editor = {state, selected: 0, commits: 0, host: {connected: () => ({audios: []}), context: () => 0, viewUrl: () => '/line.wav'},
    commit() { this.commits++; }, inspect() {}, inspectClip() {}};
  const lanes = new AudioLanes(editor);
  lanes.settings.querySelector = tag => all(lanes.settings).find(node => node.tagName === tag.toUpperCase());
  lanes.renderSettings();
  const toggle = () => all(lanes.settings).find(node => node.getAttribute('aria-label') === 'Plays through bridges');
  assert.equal(toggle().checked, false);
  toggle().checked = true; toggle().fire('change');
  assert.equal(state.audio_clips[0].through_bridges, true); assert.equal(editor.commits, 1);
  lanes.renderSettings(); assert.equal(toggle().checked, true);
  // 12 s of Timeline and a second of bridges inside the recording: 13 s of it are read.
  const hint = () => all(lanes.settings).map(node => node.textContent).find(text => /ends .* before its last clip/.test(text ?? ''));
  assert.equal(hint(), undefined);
  state.audio_clips[0].source_duration = 12.5; lanes.renderSettings();
  assert.match(hint(), /ends 0\.50 s before its last clip does/);
  toggle().checked = false; toggle().fire('change');
  lanes.renderSettings(); assert.equal(hint(), undefined);
  assert.equal(Object.hasOwn(state.audio_clips[0], 'through_bridges'), false); assert.equal(editor.commits, 2);
});

test('outputWindows matches naive scan for duplicate/unsorted box windows, zero-frame parts, and 1e-9 bridge boundaries', () => {
  const naiveOutputWindows = (clip, windows, parts) => {
    const result = [], empty = []; let output = 0;
    for (const part of parts) {
      let cursor = 0;
      for (const cover of part.coverage) {
        const first = cover.first / 24, last = (cover.first + cover.frames) / 24;
        for (const window of windows) {
          if (window.box !== cover.box) continue;
          const left = Math.max(first, window.offset), right = Math.min(last, window.offset + window.duration);
          if (right > left) result.push({box: window.box, offset: left, start: output + cursor / 24 + left - first, source_start: window.source_start + left - window.offset, duration: right - left});
        }
        cursor += cover.frames;
      }
      if (!part.coverage.length && part.frames) empty.push([output, part.frames / 24]);
      output += part.frames / 24;
    }
    if (clip.through_bridges === true) {
      for (const [start, duration] of empty) {
        const after = result.find(w => Math.abs(w.start - start - duration) < 1e-9);
        if (after && result.some(w => Math.abs(w.start + w.duration - start) < 1e-9)) result.push({box: null, offset: 0, start, source_start: after.source_start - duration, duration});
      }
      result.sort((a, b) => a.start - b.start);
    }
    return result;
  };

  const parts = [
    {frames: 96, coverage: [{box: 'a', first: 0, frames: 96}]},
    {frames: 0, coverage: []},
    {frames: 12, coverage: []},
    {frames: 96, coverage: [{box: 'b', first: 0, frames: 96}]},
    {frames: 12, coverage: []},
    {frames: 96, coverage: [{box: 'c', first: 0, frames: 96}]},
  ];
  // Unsorted and duplicate windows on box 'b' (including two starting within 1e-9 of 4.5s, and one outside 1e-9 at 9.0 + 2e-9)
  const windows = [
    {box: 'b', offset: 2, source_start: 12, duration: 2 - 5e-10},
    {box: 'a', offset: 0, source_start: 0, duration: 4 - 5e-10},
    {box: 'b', offset: 4e-10, source_start: 4.5, duration: 2},
    {box: 'b', offset: 0, source_start: 99, duration: 1},
    {box: 'c', offset: 2e-9, source_start: 20, duration: 4},
  ];
  for (const through_bridges of [false, true]) {
    const clip = {slot: 'audio1', box_windows: {version: 1, by_box: {}}, through_bridges};
    assert.deepEqual(outputWindows(clip, windows, parts), naiveOutputWindows(clip, windows, parts));
  }
  // Verify exact tie-break (first matching window in result order wins) and 1e-9 rejection on second bridge
  const out = outputWindows({slot: 'audio1', box_windows: {version: 1, by_box: {}}, through_bridges: true}, windows, parts);
  const bridged = out.filter(w => w.box === null);
  assert.equal(bridged.length, 1);
  assert.equal(bridged[0].start, 4);
  assert.equal(bridged[0].source_start, 4.0);
});

test('timelineAudioParts indexes active inserting bridges while honoring bypass, mode, cut, and first-match precedence', () => {
  const state = {
    boxes: [
      {id: 'a', frames: 96, cut: true},
      {id: 'b', frames: 96, cut: true},
      {id: 'c', frames: 96, cut: false},
      {id: 'd', frames: 96, cut: true, trim_in: 6, trim_out: 90},
      {id: 'e', frames: 96, cut: true},
    ],
    bridges: [
      {before: 'a', frames: 12}, // ignored on index 0
      {before: 'b', frames: 24, bypass: true}, // bypassed
      {before: 'b', frames: 12, mode: 'replace'}, // replace
      {before: 'b', frames: 12, mode: 'edit'}, // edit
      {before: 'b', frames: 18}, // first active inserting bridge for b
      {before: 'b', frames: 30}, // second active inserting bridge for b (ignored, first wins)
      {before: 'c', frames: 12}, // ignored because c.cut is false
      {before: 'd', frames: 10}, // active for trimmed d
    ],
  };
  assert.deepEqual(timelineAudioParts(state), [
    {frames: 96, coverage: [{box: 'a', first: 0, frames: 96}]},
    {frames: 18, coverage: []},
    {frames: 96, coverage: [{box: 'b', first: 0, frames: 96}]},
    {frames: 96, coverage: [{box: 'c', first: 0, frames: 96}]},
    {frames: 10, coverage: []},
    {frames: 84, coverage: [{box: 'd', first: 6, frames: 84}]},
    {frames: 96, coverage: [{box: 'e', first: 0, frames: 96}]},
  ]);
});

test('disabled-adjacent bridges are excluded from audioBoxSpans, baseAudioBoxSpans, buildSequencePlaylist, outputWindows, and lockEligibility', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'audio-through-bridges-1', 'join-bridges-1'],
    prompt: 'Test',
    boxes: [
      {id: 'b1', frames: 72, exact: true, prompt: 'One', seed: 1},
      {id: 'b2', frames: 72, exact: true, cut: true, disabled: true, prompt: 'Two', seed: 2},
      {id: 'b3', frames: 72, exact: true, cut: true, prompt: 'Three', seed: 3},
    ],
    bridges: [{before: 'b2', mode: 'flf2va', frames: 48, seed: 1, prompt: ''}],
    audio_clips: [
      {slot: 'audio1', file: FILE, start: 0, source_start: 0, duration: 9, through_bridges: true, in_full_video: true},
    ],
  }));

  const spans = model.audioBoxSpans(state);
  const baseSpans = model.baseAudioBoxSpans(state);
  assert.deepEqual(spans, [
    {id: 'b1', start: 0, duration: 3},
    {id: 'b2', start: 3, duration: 3},
    {id: 'b3', start: 6, duration: 3},
  ]);
  assert.deepEqual(baseSpans, spans);
  assert.equal(spans[2].inserted, undefined);

  // Locked + through_bridges resolves b3 at unshifted source_start 6.0s and does not backfill the disabled gap.
  const clip = {
    ...state.audio_clips[0],
    box_windows: captureWindows(state.audio_clips[0], spans, {file: FILE}),
  };
  const resolved = resolveWindows(clip, spans);
  const b3Win = resolved.find((w) => w.box === 'b3');
  assert.equal(b3Win.source_start, 6);
  const parts = [
    {frames: 72, coverage: [{box: 'b1', first: 0, frames: 72}], inserted: false},
    {frames: 72, coverage: [], inserted: false},
    {frames: 72, coverage: [{box: 'b3', first: 0, frames: 72}], inserted: false},
  ];
  const out = coalesceWindows(outputWindows(clip, resolved, parts));
  assert.deepEqual(
    out.map((w) => [w.box, w.start, w.source_start, w.duration]),
    [['b1', 0, 0, 3], ['b3', 6, 6, 3]],
  );

  // timelineAudioParts and lockEligibility ignore the disabled-adjacent bridge.
  assert.equal(timelineAudioParts(state).some((p) => !p.coverage.length), false);
  assert.deepEqual(lockEligibility(state, state.audio_clips[0]), {ok: true, conflicts: []});

  // Expanded Timeline spans & clip audio slices stay in the same coordinate frame as timelineAudioParts.
  const expanded = computeExpandedSpans(state);
  assert.equal(expanded.insertedFrames, 0);
  assert.deepEqual(Object.keys(expanded.bridgeSpans), []);
  assert.equal(expanded.boxSpans.b3.startFrame, 144);
  assert.equal(expanded.boxSpans.b3.endFrame, 216);
  const b3Slices = heardAudioSlices(state, 2);
  assert.equal(b3Slices.length, 1);
  assert.deepEqual(
    [b3Slices[0].start, b3Slices[0].end, b3Slices[0].sourceStart, b3Slices[0].sourceEnd],
    [6, 9, 6, 9],
  );

  // Sequence player buildAudioBoxSpans excludes the disabled-adjacent bridge so b3 resumes at sourceStartSec 6.0s.
  const status = {
    boxes: [
      {id: 'b1', status: 'done', video: {file: 'b1.mp4', frames: 72}},
      {id: 'b2', status: 'done', video: {file: 'b2.mp4', frames: 72}},
      {id: 'b3', status: 'done', video: {file: 'b3.mp4', frames: 72}},
    ],
    bridges: [
      {box: 'b2', status: 'done', video: {file: 'br.mp4', frames: 48}},
    ],
  };
  const playlist = buildSequencePlaylist(state, status, (f) => `/view/${f.file ?? f}`);
  assert.equal(playlist.mode, 'full');
  assert.equal(playlist.segments.some((s) => s.kind === 'bridge'), false);
  assert.equal(playlist.audioTracks.length, 1);
  // Unlocked through_bridges with no active bridges resolves as one unshifted [0, 9s) window (source 6.0s at t=6.0s).
  assert.deepEqual(
    playlist.audioTracks[0].windows.map((w) => [w.outputStartSec, w.outputEndSec, w.sourceStartSec]),
    [[0, 9, 0]],
  );
  // Locked through_bridges also keeps b3 unshifted at sourceStartSec 6.0s without backfilling across disabled b2.
  const lockedState = structuredClone(state);
  lockedState.audio_clips[0].box_windows = captureWindows(lockedState.audio_clips[0], spans, {file: FILE});
  const lockedPlaylist = buildSequencePlaylist(lockedState, status, (f) => `/view/${f.file ?? f}`);
  assert.equal(lockedPlaylist.mode, 'full');
  assert.equal(lockedPlaylist.segments.some((s) => s.kind === 'bridge'), false);
  assert.deepEqual(
    lockedPlaylist.audioTracks[0].windows.map((w) => [w.outputStartSec, w.outputEndSec, w.sourceStartSec]),
    [[0, 3, 0], [6, 9, 6]],
  );

  // Disabled predecessor (b1 disabled, bridge before b2) is also excluded.
  const predDisabled = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'audio-through-bridges-1'],
    prompt: 'Test',
    boxes: [
      {id: 'b1', frames: 72, exact: true, disabled: true, prompt: 'One', seed: 1},
      {id: 'b2', frames: 72, exact: true, cut: true, prompt: 'Two', seed: 2},
      {id: 'b3', frames: 72, exact: true, cut: true, prompt: 'Three', seed: 3},
    ],
    bridges: [{before: 'b2', frames: 29, seed: 1, prompt: ''}],
    audio_clips: [
      {slot: 'audio1', file: FILE, start: 0, source_start: 0, duration: 9, through_bridges: true, in_full_video: true},
    ],
  }));
  assert.deepEqual(model.audioBoxSpans(predDisabled).map((s) => s.inserted), [undefined, undefined, undefined]);
  assert.deepEqual(model.baseAudioBoxSpans(predDisabled).map((s) => s.inserted), [undefined, undefined, undefined]);
  assert.deepEqual(lockEligibility(predDisabled, predDisabled.audio_clips[0]), {ok: true, conflicts: []});
});

test('multi-track timeline keeps active bridge shift while excluding disabled-adjacent bridge', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['timeline-tracks-1', 'clip-edits-1', 'audio-through-bridges-1'],
    tracks: [
      {id: 'v1', type: 'video', name: 'V1'},
      {id: 'a1', type: 'audio', name: 'A1'},
    ],
    boxes: [
      {id: 'b1', track: 'v1', start: 0, frames: 72, exact: true, prompt: 'One', seed: 1},
      {id: 'b2', track: 'v1', start: 72, frames: 72, exact: true, cut: true, prompt: 'Two', seed: 2},
      {id: 'b3', track: 'v1', start: 144, frames: 72, exact: true, cut: true, disabled: true, prompt: 'Three', seed: 3},
      {id: 'b4', track: 'v1', start: 216, frames: 72, exact: true, cut: true, prompt: 'Four', seed: 4},
    ],
    bridges: [
      {before: 'b2', frames: 12, seed: 1, prompt: ''},
      {before: 'b3', frames: 29, seed: 2, prompt: ''},
    ],
    audio_clips: [
      {slot: 'audio1', track: 'a1', file: FILE, start: 0, source_start: 0, duration: 12, through_bridges: true, in_full_video: true},
    ],
  }));

  const spans = model.audioBoxSpans(state);
  // Active bridge before b2 (12f = 0.5s) shifts b2, b3, b4 by 0.5s; disabled-adjacent bridge before b3 (29f) is ignored.
  assert.deepEqual(spans.map((s) => s.inserted), [undefined, 0.5, 0.5, 0.5]);
  assert.deepEqual(model.baseAudioBoxSpans(state).map((s) => s.inserted), [undefined, 0.5, 0.5, 0.5]);

  const resolved = resolveWindows(state.audio_clips[0], spans);
  assert.deepEqual(
    resolved.map((w) => [w.box, w.source_start]),
    [['b1', 0], ['b2', 3.5], ['b3', 6.5], ['b4', 9.5]],
  );
  const parts = [
    {frames: 72, coverage: [{box: 'b1', first: 0, frames: 72}], inserted: false},
    {frames: 12, coverage: [], inserted: true},
    {frames: 72, coverage: [{box: 'b2', first: 0, frames: 72}], inserted: false},
    {frames: 72, coverage: [], inserted: false},
    {frames: 72, coverage: [{box: 'b4', first: 0, frames: 72}], inserted: false},
  ];
  const out = coalesceWindows(outputWindows(state.audio_clips[0], resolved, parts));
  // Active bridge (0.5s) is backfilled continuously across b1 + bridge + b2 (6.5s); disabled b3 gap (inserted: false) is silent; b4 resumes at 9.5s.
  assert.deepEqual(
    out.map((w) => [w.start, w.source_start, w.duration]),
    [[0, 0, 6.5], [9.5, 9.5, 3]],
  );
});

test('consecutive disabled clips and bypassed bridges are excluded across spans, expanded timeline, and sequence player', () => {
  const consecutiveState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['clip-edits-1', 'audio-through-bridges-1', 'join-bridges-1'],
    prompt: 'Test',
    boxes: [
      {id: 'b1', frames: 72, exact: true, prompt: 'One', seed: 1},
      {id: 'b2', frames: 72, exact: true, cut: true, disabled: true, prompt: 'Two', seed: 2},
      {id: 'b3', frames: 72, exact: true, cut: true, disabled: true, prompt: 'Three', seed: 3},
      {id: 'b4', frames: 72, exact: true, cut: true, prompt: 'Four', seed: 4},
    ],
    bridges: [
      {before: 'b2', mode: 'flf2va', frames: 48, seed: 1, prompt: ''},
      {before: 'b3', mode: 'flf2va', frames: 48, seed: 2, prompt: ''},
      {before: 'b4', mode: 'flf2va', frames: 48, seed: 3, prompt: ''},
    ],
    audio_clips: [
      {slot: 'audio1', file: FILE, start: 0, source_start: 0, duration: 12, through_bridges: true, in_full_video: true},
    ],
  }));
  assert.deepEqual(model.activeInsertedAudioBridges(consecutiveState), []);
  assert.deepEqual(model.audioBoxSpans(consecutiveState).map((s) => s.inserted), [undefined, undefined, undefined, undefined]);
  assert.deepEqual(model.baseAudioBoxSpans(consecutiveState).map((s) => s.inserted), [undefined, undefined, undefined, undefined]);
  assert.equal(timelineAudioParts(consecutiveState).some((p) => !p.coverage.length), false);
  assert.deepEqual(lockEligibility(consecutiveState, consecutiveState.audio_clips[0]), {ok: true, conflicts: []});
  const consecutiveExpanded = computeExpandedSpans(consecutiveState);
  assert.equal(consecutiveExpanded.insertedFrames, 0);
  assert.equal(consecutiveExpanded.boxSpans.b4.startFrame, 216);
  const b4Slices = heardAudioSlices(consecutiveState, 3);
  assert.equal(b4Slices.length, 1);
  assert.deepEqual([b4Slices[0].start, b4Slices[0].end, b4Slices[0].sourceStart, b4Slices[0].sourceEnd], [9, 12, 9, 12]);

  const bypassedState = model.parseState(JSON.stringify({
    version: 1,
    requires: ['audio-through-bridges-1', 'join-bridges-1'],
    prompt: 'Test',
    boxes: [
      {id: 'b1', frames: 72, exact: true, prompt: 'One', seed: 1},
      {id: 'b2', frames: 72, exact: true, cut: true, prompt: 'Two', seed: 2},
      {id: 'b3', frames: 72, exact: true, cut: true, prompt: 'Three', seed: 3},
    ],
    bridges: [
      {before: 'b2', mode: 'flf2va', frames: 48, bypass: true, seed: 1, prompt: ''},
    ],
    audio_clips: [
      {slot: 'audio1', file: FILE, start: 0, source_start: 0, duration: 9, through_bridges: true, in_full_video: true},
    ],
  }));
  assert.deepEqual(model.activeInsertedAudioBridges(bypassedState), []);
  assert.deepEqual(model.audioBoxSpans(bypassedState).map((s) => s.inserted), [undefined, undefined, undefined]);
  assert.deepEqual(model.baseAudioBoxSpans(bypassedState).map((s) => s.inserted), [undefined, undefined, undefined]);
  assert.equal(timelineAudioParts(bypassedState).some((p) => !p.coverage.length), false);
  assert.deepEqual(lockEligibility(bypassedState, bypassedState.audio_clips[0]), {ok: true, conflicts: []});
  const bypassedExpanded = computeExpandedSpans(bypassedState);
  assert.equal(bypassedExpanded.insertedFrames, 0);
  assert.equal(bypassedExpanded.boxSpans.b3.startFrame, 144);
  const bypassedStatus = {
    boxes: [
      {id: 'b1', status: 'done', video: {file: 'b1.mp4', frames: 72}},
      {id: 'b2', status: 'done', video: {file: 'b2.mp4', frames: 72}},
      {id: 'b3', status: 'done', video: {file: 'b3.mp4', frames: 72}},
    ],
    bridges: [
      {box: 'b2', status: 'done', video: {file: 'br.mp4', frames: 48}},
    ],
  };
  const bypassedPlaylist = buildSequencePlaylist(bypassedState, bypassedStatus, (f) => `/view/${f.file ?? f}`);
  assert.equal(bypassedPlaylist.mode, 'full');
  assert.equal(bypassedPlaylist.segments.some((s) => s.kind === 'bridge'), false);
  assert.deepEqual(
    bypassedPlaylist.audioTracks[0].windows.map((w) => [w.outputStartSec, w.outputEndSec, w.sourceStartSec]),
    [[0, 9, 0]],
  );
});
