import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom} from './fake_dom.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as shotPreview from '../../web/h3c_shot_preview.mjs';
import {overlapPairs, visibleSpans} from '../../web/h3c_track_editor.mjs';
import {captureWindows, resolveWindows, indexAudioParts, outputWindows, timelineAudioParts} from '../../web/h3c_audio_windows.mjs';
import {buildSequencePlaylist} from '../../web/h3c_sequence_player.mjs';
import {applyBulkFrames, applyBulkExact, summarizeBulkSelection} from '../../web/h3c_bulk_inspector.mjs';

installDom();
const element = Object.getPrototypeOf(document.createElement('div'));
element.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
if (!('validity' in element)) Object.defineProperty(element, 'validity', {get: () => ({valid: true})});
element.querySelectorAll ??= () => [];
element.querySelector ??= () => null;
element.setCustomValidity ??= () => {};
element.focus ??= () => {};
element.pause ??= () => {};

const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');

function richState({withTracks = false, count = 24} = {}) {
  const boxes = [];
  let cursor = 0;
  for (let i = 0; i < count; i++) {
    const id = `b${i + 1}`;
    const cut = i === 0 || i % 3 === 0;
    const frames = cut ? 96 : 72;
    const memory = i % 4 === 0 ? 'cast' : i % 4 === 1 ? 'scene' : i % 4 === 2 ? 'scene_tail' : 'off';
    const prompt = i % 2 === 0
      ? `[Shot 1] Wide shot of @image1 and @audio1 in the hall.\n[Shot 2] At 0:01.500, closer on @image2.\n[Shot 3] At 0:02.500, reaction.`
      : `Continuing movement with @image1 and @image3.${i % 5 === 0 ? ' <d>Hello there.</d>' : ''}`;
    const box = {
      id,
      frames,
      cut,
      new_scene: i > 0 && i % 6 === 0,
      prompt,
      seed: 1000 + i,
      first: cut && i % 6 === 0 ? 'image1' : '',
      last: i % 5 === 0 ? 'image2' : '',
      memory,
      flf_refmods: i % 4 === 0,
      schedule: {entities: ['e1', ...(i % 2 === 0 ? ['e2'] : [])], place: 'e3'},
      cast: {'<Subject 1>': 'e1', '<Subject 2>': 'e2'},
      previews: i % 3 === 0 ? [
        {target: {kind: 'first'}, frame: 0, guide: {filename: `g${i}.png`, subfolder: '', type: 'output'}},
        {target: {kind: 'shot', shot: 2}, frame: 36},
      ] : [],
      ...(i === 4 ? {plate_changes: [{slot: 'image1', frame: 0, revision: 'p1'}]} : {}),
      ...(i === 7 ? {
        layers: [{id: `${id}_l1`, seed: 9001, prompt: 'Alt angle @image1.', first: '', last: '', previews: [], memory: 'off'}],
        switch: {cuts: [{at: 24, to: `${id}_l1`}, {at: 48, to: id}], fade: 4, sound: 'screen'},
      } : {}),
    };
    if (withTracks) {
      const track = i % 3 === 2 ? 'v2' : 'v1';
      box.track = track;
      // Place v2 clips overlapping v1 clips, and leave occasional gaps on v1
      box.start = track === 'v1' ? cursor : Math.max(0, cursor - 48);
      if (track === 'v1') cursor += frames + (i % 4 === 0 ? 12 : 0);
    }
    boxes.push(box);
  }
  const raw = {
    version: 1,
    prompt: 'Warm cinematic light.',
    boxes,
    disabled_refs: ['image3'],
    refmods: [
      {slot: 'image4', name: 'hero_mod', member: -1, kind: 'image', strength: 1},
      {slot: 'image5', name: 'motion_mod', member: -1, kind: 'video', strength: 1},
    ],
    plates: [{id: 'p1', slot: 'image1', image: {filename: 'plate1.png', subfolder: '', type: 'output'}}],
    audio_clips: [
      {slot: 'audio1', file: {filename: 'line.wav', subfolder: '', type: 'input'}, start: 0, source_start: 0, duration: 20, source_duration: 20},
      {
        slot: 'audio2',
        file: {filename: 'locked.wav', subfolder: '', type: 'input'},
        start: 0,
        source_start: 0,
        duration: 10,
        source_duration: 10,
        box_windows: {
          by_box: {
            b1: {offset: 0, duration: 2, source_start: 0},
            b2: {offset: 0, duration: 2, source_start: 2},
            b5: {offset: 0.5, duration: 1.5, source_start: 4},
          },
        },
      },
    ],
    dialogue: {
      cues: [
        {
          id: 'c1',
          start: 0.5,
          end: 3.5,
          portrayal: 'on_screen',
          recording: {slot: 'audio1', file: {filename: 'line.wav', subfolder: '', type: 'input'}},
          spans: [{start: 1.0, end: 1.5, portrayal: 'voiceover'}],
        },
        {
          id: 'c2',
          start: 4.0,
          end: 7.0,
          portrayal: 'on_screen',
          recording: {slot: 'audio1', file: {filename: 'line.wav', subfolder: '', type: 'input'}},
        },
      ],
    },
    bible: {
      style: 'Film grain.',
      entities: [
        {id: 'e1', kind: 'character', name: 'Mara', description: 'Traveler', pictures: ['image1'], looks: [{from: 'b6', description: 'In rain coat', pictures: ['image2']}], pins: [{box: 'b1', frame: 12}]},
        {id: 'e2', kind: 'character', name: 'Ivo', description: 'Guide', pictures: ['image4'], looks: [], pins: []},
        {id: 'e3', kind: 'place', name: 'Hall', description: 'Marble hall', pictures: [], looks: [], pins: []},
      ],
    },
    bridges: withTracks ? [] : [
      {before: 'b4', frames: 12},
      {before: 'b7', mode: 'replace', left: 12, right: 12, frames: 24},
    ],
    ...(withTracks ? {
      tracks: [
        {id: 'v1', type: 'video', name: 'Video 1'},
        {id: 'v2', type: 'video', name: 'Video 2'},
      ],
    } : {}),
  };
  return model.parseState(JSON.stringify(raw));
}

const CONNECTED = {
  images: new Set(['image1', 'image2', 'image3']),
  audios: new Set(['audio1', 'audio2']),
  videos: new Set(),
  video_audios: new Set(),
  problems: new Map(),
  conflicts: new Set(),
};

test('tracks.buildIndex matches non-indexed track helpers on linear and multi-track timelines', () => {
  for (const withTracks of [false, true]) {
    const state = richState({withTracks, count: 20});
    const idx = tracks.buildIndex(state);
    assert.deepEqual(idx.placements, tracks.placements(state));
    assert.equal(tracks.durationFrames(state, undefined, idx), tracks.durationFrames(state));
    assert.deepEqual(tracks.outputSpans(state, idx), tracks.outputSpans(state));
    for (let i = 0; i < state.boxes.length; i++) {
      const box = state.boxes[i];
      assert.equal(tracks.startFrame(state, box.id, idx), tracks.startFrame(state, box.id));
      assert.deepEqual(tracks.trackIndices(state, i, idx), tracks.trackIndices(state, i));
      assert.equal(tracks.previousIndex(state, i, true, idx), tracks.previousIndex(state, i, true));
      assert.equal(tracks.previousIndex(state, i, false, idx), tracks.previousIndex(state, i, false));
      assert.equal(tracks.followingIndex(state, i, idx), tracks.followingIndex(state, i));
    }
  }
});

test('model.buildAudioIndex produces identical results to non-indexed model and shot_preview paths', () => {
  const images = [
    {name: 'image1', preview: '/view?filename=1.png'},
    {name: 'image2', preview: '/view?filename=2.png'},
  ];
  for (const withTracks of [false, true]) {
    const state = richState({withTracks, count: 24});
    const renderIndex = model.buildAudioIndex(state);
    const ti = renderIndex.trackIndex;
    assert.deepEqual(model.audioBoxSpans(state, renderIndex), model.audioBoxSpans(state));
    assert.deepEqual(model.resolvedAudio(state, renderIndex), model.resolvedAudio(state));
    for (let i = 0; i < state.boxes.length; i++) {
      assert.equal(model.isFresh(state, i, ti), model.isFresh(state, i));
      assert.deepEqual(model.activeAudioClips(state, i, 39, renderIndex), model.activeAudioClips(state, i, 39));
      assert.equal(model.assemblePrompt(state, i, renderIndex), model.assemblePrompt(state, i));
      assert.equal(model.speaks(state, i, renderIndex), model.speaks(state, i));
      assert.deepEqual(model.swapWarnings(state, i, renderIndex), model.swapWarnings(state, i));
      assert.deepEqual(model.memorySources(state, i, renderIndex), model.memorySources(state, i));
      assert.deepEqual(model.effectivePlates(state, i, 12, renderIndex), model.effectivePlates(state, i, 12));
      assert.deepEqual(model.describeBox(state, i, CONNECTED, 39, renderIndex), model.describeBox(state, i, CONNECTED, 39));
      assert.equal(model.globalFrame(state, i, 0, ti), model.globalFrame(state, i, 0));
      assert.deepEqual(shotPreview.frameTargets(state, i, 39, ti), shotPreview.frameTargets(state, i, 39));
      assert.deepEqual(shotPreview.acceptedGuideFrames(state, i, 39, ti), shotPreview.acceptedGuideFrames(state, i, 39));
      assert.deepEqual(shotPreview.endpointGuide(state, i, 39, 'first', ti), shotPreview.endpointGuide(state, i, 39, 'first'));
      assert.deepEqual(shotPreview.endpointGuide(state, i, 39, 'last', ti), shotPreview.endpointGuide(state, i, 39, 'last'));
      assert.deepEqual(shotPreview.endpointReference(state, i, 'first', images, ti), shotPreview.endpointReference(state, i, 'first', images));
      assert.deepEqual(shotPreview.endpointReference(state, i, 'last', images, ti), shotPreview.endpointReference(state, i, 'last', images));
    }
  }
});

test('renderIndex sceneStarts, castAppearances, and platePrefix match non-indexed paths across acts, looks, pins, duplicate entities, and multi-frame plates', () => {
  for (const withTracks of [false, true]) {
    const boxes = [];
    let cursor = 0;
    for (let i = 0; i < 20; i++) {
      const id = `b${i + 1}`;
      const cut = i === 0 || i % 3 === 0;
      const frames = 72;
      const memory = i % 5 === 0 ? 'cast' : i % 5 === 1 ? 'scene' : i % 5 === 2 ? 'scene_tail' : i % 5 === 3 ? 'cast' : 'off';
      const box = {
        id,
        frames,
        cut,
        new_scene: i === 6 || i === 14,
        prompt: i % 2 === 0 ? 'Wide shot of @image1 and @image2.' : 'Close-up with @image1.',
        seed: 2000 + i,
        first: '',
        last: '',
        memory,
        schedule: i === 19 ? undefined : {
          // Include duplicate entity IDs within a single box's schedule.entities
          entities: i % 2 === 0 ? ['e1', 'e1', 'e2'] : ['e2', 'e3', 'e2'],
          place: i < 7 ? 'p1' : i < 14 ? 'p2' : 'p1',
        },
        cast: {'<Hero>': 'e1', '<Guide>': 'e2'},
        ...(i === 3 ? {
          // Unsorted plate_changes at multiple frames in one box
          plate_changes: [
            {slot: 'image2', frame: 36, revision: 'pl2_b'},
            {slot: 'image1', frame: 12, revision: 'pl1_a'},
            {slot: 'image2', frame: 0, revision: 'pl2_a'},
          ],
        } : {}),
        ...(i === 8 ? {
          // Clear image2 at frame 18, replace image1 at frame 0, touch replaced slot image3
          plate_changes: [
            {slot: 'image2', frame: 18, revision: ''},
            {slot: 'image1', frame: 0, revision: 'pl1_b'},
            {slot: 'image3', frame: 6, revision: 'missing_but_replaced'},
          ],
        } : {}),
        ...(i === 13 ? {
          plate_changes: [{slot: 'image2', frame: 24, revision: 'pl2_a'}],
        } : {}),
      };
      if (withTracks) {
        const track = i % 3 === 2 ? 'v2' : 'v1';
        box.track = track;
        box.start = track === 'v1' ? cursor : Math.max(0, cursor - 36);
        if (track === 'v1') cursor += frames;
      }
      boxes.push(box);
    }
    const state = model.parseState(JSON.stringify({
      version: 1,
      prompt: 'Multi-act drama.',
      boxes,
      reference_replacements: {image3: {filename: 'override.png', subfolder: '', type: 'input'}},
      plates: [
        {id: 'pl1_a', slot: 'image1', image: {filename: 'pl1_a.png', subfolder: '', type: 'output'}},
        {id: 'pl1_b', slot: 'image1', image: {filename: 'pl1_b.png', subfolder: '', type: 'output'}},
        {id: 'pl2_a', slot: 'image2', image: {filename: 'pl2_a.png', subfolder: '', type: 'output'}},
        {id: 'pl2_b', slot: 'image2', image: {filename: 'pl2_b.png', subfolder: '', type: 'output'}},
      ],
      bible: {
        style: '35mm film.',
        entities: [
          {
            id: 'e1', kind: 'character', name: 'Mara', description: 'Act 1', pictures: [],
            looks: [
              {from: 'b6', description: 'Act 2 coat', pictures: []},
              {from: 'b13', description: 'Act 3 cloak', pictures: ['image1']},
            ],
            pins: [{box: 'b2', frame: 10}, {box: 'b7', frame: 20}, {box: 'b15', frame: 5}],
          },
          {
            id: 'e2', kind: 'character', name: 'Ivo', description: 'Guide', pictures: [],
            looks: [{from: 'b10', description: 'Wounded', pictures: []}],
            pins: [{box: 'b1', frame: 999}], // out-of-range pin frame must be ignored
          },
          {id: 'e3', kind: 'character', name: 'Nia', description: 'Scout', pictures: [], looks: [], pins: []},
          {
            id: 'p1', kind: 'place', name: 'Hall', description: 'Marble hall', pictures: [],
            looks: [{from: 'b14', description: 'Ruined hall', pictures: []}],
            pins: [{box: 'b3', frame: 15}],
          },
          {id: 'p2', kind: 'place', name: 'Courtyard', description: 'Stone yard', pictures: [], looks: [], pins: []},
        ],
      },
      ...(withTracks ? {
        tracks: [
          {id: 'v1', type: 'video', name: 'Video 1'},
          {id: 'v2', type: 'video', name: 'Video 2'},
        ],
      } : {}),
    }));

    const renderIndex = model.buildAudioIndex(state);
    // Lazy cache fields must start null before any query
    assert.equal(renderIndex.sceneStarts, null);
    assert.equal(renderIndex.castAppearances, null);
    assert.equal(renderIndex.platePrefix, null);

    for (let i = 0; i < state.boxes.length; i++) {
      assert.deepEqual(model.memorySources(state, i, renderIndex), model.memorySources(state, i));
      for (const frame of [0, 11, 12, 18, 24, 36, 71]) {
        const indexed = model.effectivePlates(state, i, frame, renderIndex);
        const direct = model.effectivePlates(state, i, frame);
        assert.deepEqual(indexed, direct);
        // Mutating the returned object must not corrupt cached prefix snapshots
        indexed.image1 = {id: 'mutated', slot: 'image1'};
        indexed.extra = {id: 'injected', slot: 'extra'};
      }
      assert.deepEqual(model.describeBox(state, i, CONNECTED, 39, renderIndex), model.describeBox(state, i, CONNECTED, 39));
    }

    assert.ok(Array.isArray(renderIndex.sceneStarts));
    assert.ok(renderIndex.castAppearances?.characterBoxes instanceof Map);
    assert.ok(renderIndex.platePrefix?.platesBefore.length === state.boxes.length);
  }
});

test('effectivePlates with renderIndex preserves exact missing-plate error boundaries and messages', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [
      {id: 'b1', frames: 72, cut: true, prompt: '@image1', plate_changes: [{slot: 'image1', frame: 0, revision: 'pl1'}]},
      {id: 'b2', frames: 72, cut: false, prompt: '@image1 @image2'},
      {
        id: 'b3', frames: 72, cut: true, prompt: '@image1 @image2',
        plate_changes: [
          {slot: 'image2', frame: 24, revision: 'missing_rev'},
          {slot: 'image1', frame: 0, revision: 'pl1'},
        ],
      },
      // Later box clears image2, but non-indexed scan still throws when passing through b3
      {id: 'b4', frames: 72, cut: true, prompt: '@image1', plate_changes: [{slot: 'image2', frame: 0, revision: ''}]},
    ],
    plates: [{id: 'pl1', slot: 'image1', image: {filename: 'pl1.png', subfolder: '', type: 'output'}}],
  }));

  const renderIndex = model.buildAudioIndex(state);

  // Boxes before b3 succeed identically
  for (const idx of [0, 1]) {
    assert.deepEqual(model.effectivePlates(state, idx, 0, renderIndex), model.effectivePlates(state, idx, 0));
  }

  // On b3 before frame 24, missing plate at frame 24 must NOT throw
  for (const frame of [0, 12, 23]) {
    assert.deepEqual(model.effectivePlates(state, 2, frame, renderIndex), model.effectivePlates(state, 2, frame));
  }

  // On b3 at/after frame 24, both indexed and non-indexed throw the same error
  for (const frame of [24, 48]) {
    let expectedMsg = null;
    assert.throws(() => model.effectivePlates(state, 2, frame), (err) => { expectedMsg = err.message; return true; });
    assert.throws(() => model.effectivePlates(state, 2, frame, renderIndex), {message: expectedMsg});
  }

  // On b4 (after b3), both indexed and non-indexed throw immediately at frame 0 with the same error
  let expectedAfterMsg = null;
  assert.throws(() => model.effectivePlates(state, 3, 0), (err) => { expectedAfterMsg = err.message; return true; });
  assert.throws(() => model.effectivePlates(state, 3, 0, renderIndex), {message: expectedAfterMsg});
});

test('renderIndex effectivePlates, memorySources, and describeBox scale near-linearly from 25 to 400 boxes', () => {
  const makeScalingState = (count) => {
    const boxes = [];
    for (let i = 0; i < count; i++) {
      boxes.push({
        id: `b${i + 1}`,
        frames: 72,
        cut: i === 0 || i % 3 === 0,
        new_scene: i > 0 && i % 80 === 0,
        prompt: 'Shot with @image1 and @image2.',
        seed: 1000 + i,
        first: '',
        last: '',
        memory: i % 3 === 0 ? 'cast' : i % 3 === 1 ? 'scene' : 'scene_tail',
        schedule: {entities: ['e1', 'e2', 'e3'], place: i % 5 === 0 ? 'p1' : 'p2'},
        cast: {'<Subject 1>': 'e1', '<Subject 2>': 'e2'},
        ...(i % 10 === 0 ? {plate_changes: [{slot: 'image1', frame: 24, revision: 'pl1'}, {slot: 'image2', frame: 0, revision: 'pl2'}]} : {}),
      });
    }
    return model.parseState(JSON.stringify({
      version: 1,
      prompt: 'Cinematic.',
      boxes,
      plates: [
        {id: 'pl1', slot: 'image1', image: {filename: 'p1.png', subfolder: '', type: 'output'}},
        {id: 'pl2', slot: 'image2', image: {filename: 'p2.png', subfolder: '', type: 'output'}},
      ],
      bible: {
        style: 'Grain.',
        entities: [
          {id: 'e1', kind: 'character', name: 'Mara', description: 'A', pictures: [], looks: [], pins: []},
          {id: 'e2', kind: 'character', name: 'Ivo', description: 'B', pictures: [], looks: [], pins: []},
          {id: 'e3', kind: 'character', name: 'Nia', description: 'C', pictures: [], looks: [], pins: []},
          {id: 'p1', kind: 'place', name: 'Hall', description: 'D', pictures: [], looks: [], pins: []},
          {id: 'p2', kind: 'place', name: 'Yard', description: 'E', pictures: [], looks: [], pins: []},
        ],
      },
    }));
  };

  const measureMedian = (fn, runs = 3) => {
    const times = [];
    for (let r = 0; r < runs; r++) {
      const t0 = performance.now();
      fn();
      times.push(performance.now() - t0);
    }
    times.sort((a, b) => a - b);
    return times[Math.floor(times.length / 2)];
  };

  const state25 = makeScalingState(25);
  const state400 = makeScalingState(400);

  // Warmup
  for (const s of [state25, state400]) {
    const ri = model.buildAudioIndex(s);
    for (let i = 0; i < s.boxes.length; i++) {
      model.effectivePlates(s, i, 12, ri);
      model.memorySources(s, i, ri);
      model.describeBox(s, i, CONNECTED, 39, ri);
    }
  }

  const runPass = (s, mode) => {
    const ri = model.buildAudioIndex(s);
    for (let i = 0; i < s.boxes.length; i++) {
      if (mode === 'plates') model.effectivePlates(s, i, 12, ri);
      else if (mode === 'memory') model.memorySources(s, i, ri);
      else model.describeBox(s, i, CONNECTED, 39, ri);
    }
  };

  // 16x more boxes (25 -> 400): quadratic would grow ~256x; near-linear stays well under 60x (and sub-100ms total)
  for (const mode of ['plates', 'memory', 'describe']) {
    const t25 = measureMedian(() => runPass(state25, mode));
    const t400 = measureMedian(() => runPass(state400, mode));
    const ratio = t400 / Math.max(t25, 0.05);
    assert.ok(ratio < 60, `${mode} scaling ratio 25->400 should be near-linear, got ${ratio.toFixed(1)}x (${t25.toFixed(2)}ms -> ${t400.toFixed(2)}ms)`);
  }
});

test('model.flfConversion shallow copy preserves behavior without mutating input state', () => {
  const state = richState({withTracks: false, count: 6});
  state.boxes[0].flf_refmods = false;
  state.boxes[0].first = 'image1';
  state.boxes[1].flf_refmods = false;
  state.boxes[2].flf_refmods = false;
  state.boxes[2].cut = true;
  state.boxes[2].first = '';
  state.boxes[2].previews = [];
  state.boxes[3].flf_refmods = false;
  state.boxes[3].prompt = 'Uses @video1 directly.';

  const snapshot = JSON.stringify(state);
  const renderIndex = model.buildAudioIndex(state);
  const connectedWithVideo = {...CONNECTED, videos: new Set(['video1'])};

  for (const idx of [0, 1, 2, 3]) {
    const a = model.flfConversion(state, idx, connectedWithVideo, 39);
    const b = model.flfConversion(state, idx, connectedWithVideo, 39, renderIndex);
    assert.deepEqual(a, b);
  }
  assert.equal(model.flfConversion(state, 0, connectedWithVideo, 39, renderIndex).ok, true);
  assert.equal(model.flfConversion(state, 2, connectedWithVideo, 39, renderIndex).ok, false);
  assert.match(model.flfConversion(state, 2, connectedWithVideo, 39, renderIndex).reason, /First frame/);
  assert.equal(model.flfConversion(state, 3, connectedWithVideo, 39, renderIndex).ok, false);
  assert.match(model.flfConversion(state, 3, connectedWithVideo, 39, renderIndex).reason, /@video1/);
  assert.equal(JSON.stringify(state), snapshot, 'flfConversion must never mutate state');
});

test('overlapPairs and visibleSpans sweep-line match naive O(N^2) reference exactly', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
      {id: 'v3', type: 'video', name: 'Video 3'},
    ],
    boxes: [
      {id: 'c1', track: 'v1', start: 0, frames: 48, cut: true, prompt: 'a'},
      {id: 'c2', track: 'v2', start: 0, frames: 24, cut: true, prompt: 'b'}, // same start as c1
      {id: 'c3', track: 'v2', start: 48, frames: 48, cut: true, prompt: 'c'}, // touches c1 at 48 (no overlap!)
      {id: 'c4', track: 'v1', start: 60, frames: 60, cut: true, prompt: 'd'}, // overlaps c3 on [60, 96)
      {id: 'c5', track: 'v3', start: 12, frames: 80, cut: true, prompt: 'e'}, // spans c1, c2, c3, c4
      {id: 'c6', track: 'v1', start: 120, frames: 24, cut: true, prompt: 'f'}, // disjoint
    ],
    overlap_switches: [{id: 's1', from: 'c1', to: 'c5', at: 30, fade: 4, sound: 'screen'}],
  }));
  const idx = tracks.buildIndex(state);
  const placements = idx.placements;
  const naive = [];
  for (let i = 0; i < placements.length; i++) {
    for (let j = i + 1; j < placements.length; j++) {
      const a = placements[i], b = placements[j];
      const start = Math.max(a.start, b.start), end = Math.min(a.end, b.end);
      if (a.track !== b.track && end > start) naive.push({a, b, start, end});
    }
  }
  assert.deepEqual(overlapPairs(placements, idx.indexById), naive);
  assert.deepEqual(visibleSpans(state, idx), visibleSpans(state));
});

test('tracks.visibleSpans sweep-line and tracks.endFrame match naive reference including trimmed clips', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
      {id: 'v3', type: 'video', name: 'Video 3'},
    ],
    boxes: [
      {id: 'c1', track: 'v1', start: 0, frames: 60, trim_in: 6, trim_out: 54, cut: true, prompt: 'a'}, // visible 48: [0, 48)
      {id: 'c2', track: 'v2', start: 0, frames: 24, cut: true, prompt: 'b'}, // [0, 24)
      {id: 'c3', track: 'v2', start: 48, frames: 48, cut: true, prompt: 'c'}, // [48, 96)
      {id: 'c4', track: 'v1', start: 60, frames: 60, cut: true, prompt: 'd'}, // [60, 120)
      {id: 'c5', track: 'v3', start: 12, frames: 80, cut: true, prompt: 'e'}, // [12, 92)
      {id: 'c6', track: 'v1', start: 132, frames: 30, trim_out: 24, cut: true, prompt: 'f'}, // gap [120, 132), visible [132, 156)
    ],
    overlap_switches: [{id: 's1', from: 'c1', to: 'c5', at: 30, fade: 4, sound: 'screen'}],
  }));
  const idx = tracks.buildIndex(state);

  // Reference O(N^2) visibleSpans
  const spans = tracks.placements(state);
  const priority = new Map(state.tracks.map((t, i) => [t.id, i]));
  const boundaries = [...new Set([0, ...spans.flatMap(p => [p.start, p.end]), ...state.overlap_switches.map(s => s.at)])].sort((a, b) => a - b);
  const expected = [];
  for (let i = 0; i < boundaries.length - 1; i++) {
    const start = boundaries[i], end = boundaries[i + 1];
    const active = spans.filter(p => p.start <= start && p.end > start).sort((a, b) => priority.get(a.track) - priority.get(b.track));
    let top = active.at(-1);
    for (const sw of state.overlap_switches) {
      if (top && [sw.from, sw.to].includes(top.id) && [sw.from, sw.to].every(id => active.some(p => p.id === id))) {
        top = active.find(p => p.id === (start < sw.at ? sw.from : sw.to));
      }
    }
    const id = top?.id ?? null, last = expected.at(-1);
    if (last && last.id === id) last.end = end;
    else expected.push({start, end, id});
  }

  assert.deepEqual(tracks.visibleSpans(state), expected);
  assert.deepEqual(tracks.visibleSpans(state, idx), expected);

  // Direct endFrame vs indexed endFrame (endById) on multi-track and linear timelines with trimmed clips
  for (const box of state.boxes) {
    assert.equal(tracks.endFrame(state, box.id), tracks.endFrame(state, box.id, idx));
    assert.equal(idx.endById.get(box.id), tracks.endFrame(state, box.id));
  }
  assert.equal(tracks.endFrame(state, 'c1'), 48);
  assert.equal(tracks.endFrame(state, 'c6'), 156);
  assert.equal(tracks.endFrame(state, 'missing'), 0);

  const linear = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    boxes: [
      {id: 'a', frames: 60, trim_in: 10, trim_out: 50, cut: true, prompt: 'a'}, // 40 -> end 40
      {id: 'b', frames: 48, trim_out: 30, cut: true, prompt: 'b'}, // 30 -> end 70
    ],
  }));
  const linearIdx = tracks.buildIndex(linear);
  assert.equal(tracks.endFrame(linear, 'a'), 40);
  assert.equal(tracks.endFrame(linear, 'b'), 70);
  assert.equal(tracks.endFrame(linear, 'b', linearIdx), 70);
  assert.equal(tracks.endFrame(linear, 'missing'), 0);
});

test('TimelineEditor gates FrameImages.open by activeTab, activates lazily, avoids double open, and hoists connected()', async () => {
  const initial = richState({withTracks: false, count: 8});
  let connectedCalls = 0;
  let refreshCalls = 0;
  let stillControlsCalls = 0;
  let releasePreflight;
  const host = {
    text: model.serialize(initial),
    read() { return this.text; },
    write(value) { this.text = value; },
    context: () => 39,
    connected() {
      connectedCalls += 1;
      return {
        images: [{name: 'image1', preview: '/view?filename=1.png'}, {name: 'image2', preview: '/view?filename=2.png'}],
        audios: [{name: 'audio1'}],
        videos: [],
        video_audios: [],
      };
    },
    viewUrl: (f) => `/view?filename=${f.filename}`,
    changed() {},
    async stillControls() {
      stillControlsCalls += 1;
      return {adapter: 'pixels', label: 'MiniMax H3 Image'};
    },
    async refresh() { refreshCalls += 1; },
    async preflight() {
      return new Promise((resolve) => { releasePreflight = resolve; });
    },
    async queue() {},
  };
  const editor = new TimelineEditor(host);

  const openCalls = [];
  let tabActivated = 0;
  const origOpen = editor.frameImages.open.bind(editor.frameImages);
  editor.frameImages.open = (boxId, target, options) => {
    openCalls.push({boxId, target: structuredClone(target), options});
    return origOpen(boxId, target, options);
  };
  editor.frameImages.onTabActivated = () => { tabActivated += 1; };

  // Prompt tab is active by default: selecting a clip defers hidden Still tab rendering and FrameImages.open
  editor.setTab('prompt');
  openCalls.length = 0;
  editor.select(1);
  assert.equal(openCalls.length, 0);
  assert.equal(tabActivated, 0);

  // Switching to still tab flushes FrameImages.open once with {active: true}, does not double-trigger onTabActivated or stillControls; redundant setTab('still') does not re-trigger
  stillControlsCalls = 0;
  editor.setTab('still');
  assert.equal(openCalls.length, 1);
  assert.equal(openCalls[0].boxId, 'b2');
  assert.equal(openCalls[0].options?.active, true);
  assert.equal(tabActivated, 0, 'flushing still tab via renderStillTab must not redundantly invoke onTabActivated');
  assert.equal(stillControlsCalls, 1, 'setTab("still") must trigger stillControls once, not twice');
  editor.setTab('still');
  assert.equal(openCalls.length, 1);
  assert.equal(tabActivated, 0);
  assert.equal(stillControlsCalls, 1);

  // Switching away and back without dirtying still invokes onTabActivated once
  editor.setTab('prompt');
  editor.setTab('still');
  assert.equal(openCalls.length, 1);
  assert.equal(tabActivated, 1);

  // Clicking a filmstrip target calls frameImages.open ONCE (no double open from renderPanel)
  openCalls.length = 0;
  const filmstripButtons = editor.stripEl.children;
  assert.ok(filmstripButtons.length >= 2);
  filmstripButtons[1].click();
  assert.equal(openCalls.length, 1, 'filmstrip target click must not double-call frameImages.open');
  assert.equal(openCalls[0].options?.active, true);

  // openStillTarget from another tab passes {activate: false, flush: false}, calling frameImages.open and stillControls ONCE for the target clip/frame
  editor.setTab('prompt');
  tabActivated = 0;
  openCalls.length = 0;
  stillControlsCalls = 0;
  editor.openStillTarget('b3', {kind: 'last'});
  assert.equal(editor.activeTab, 'still');
  assert.equal(openCalls.length, 1, 'openStillTarget must call frameImages.open once');
  assert.equal(openCalls[0].boxId, 'b3');
  assert.equal(openCalls[0].target.kind, 'last');
  assert.equal(openCalls[0].options?.active, true);
  assert.equal(tabActivated, 0, 'openStillTarget must not fire stale onTabActivated');
  assert.equal(stillControlsCalls, 1, 'openStillTarget must trigger stillControls once for target frame');

  // Clicking a timeline still mark from another tab opens with {active: true} ONCE and does not fire stale onTabActivated
  editor.setTab('prompt');
  tabActivated = 0;
  openCalls.length = 0;
  const stillMarks = editor.stillsBody ? editor.stillsBody.children : editor.stillsEl.children;
  assert.ok(stillMarks.length > 0);
  stillMarks[0].click();
  assert.equal(editor.activeTab, 'still');
  assert.equal(openCalls.length, 1, 'timeline still click must call frameImages.open once');
  assert.equal(openCalls[0].options?.active, true);
  assert.equal(tabActivated, 0, 'timeline still click must not trigger stale onTabActivated before open');

  // renderTrack hoists connected() to O(1) w.r.t. clip count N even when all clips have flf_refmods=true
  const small = richState({withTracks: false, count: 8});
  for (const box of small.boxes) box.flf_refmods = true;
  editor.state = small;
  connectedCalls = 0;
  editor.renderTrack();
  const callsFor8 = connectedCalls;

  const bigger = richState({withTracks: false, count: 32});
  for (const box of bigger.boxes) box.flf_refmods = true;
  editor.state = bigger;
  connectedCalls = 0;
  editor.renderTrack();
  assert.equal(connectedCalls, callsFor8, `connected() calls must stay O(1) with clip count (${callsFor8} for N=8 vs ${connectedCalls} for N=32)`);

  // Also verify TrackEditor expanded render hoists connected() to O(1) w.r.t. clip count N
  const tracksSmall = richState({withTracks: true, count: 8});
  editor.state = tracksSmall;
  editor.trackEditor.expanded = true;
  connectedCalls = 0;
  editor.renderTrack();
  const trackCalls8 = connectedCalls;

  const tracksBig = richState({withTracks: true, count: 32});
  editor.state = tracksBig;
  connectedCalls = 0;
  editor.renderTrack();
  assert.equal(connectedCalls, trackCalls8, `TrackEditor expanded renderTrack connected() must stay O(1) (${trackCalls8} for N=8 vs ${connectedCalls} for N=32)`);

  // Restore linear state for queue / queueBox checks
  editor.state = initial;
  editor.selected = 0;

  // queue() / queueNext() skip host.refresh() when status is fresh & ok, and refresh when stale or unavailable
  editor.setStatus({ok: true, boxes: editor.state.boxes.map(b => ({id: b.id, status: 'done'}))});
  refreshCalls = 0;
  await editor.queue();
  await editor.queueNext();
  assert.equal(refreshCalls, 0, 'fresh ok status should not trigger redundant refresh on queue/queueNext');

  editor.markStale();
  await editor.queueNext();
  assert.equal(refreshCalls, 1, 'stale status must trigger refresh');

  editor.setStatus({ok: false, error: 'timeout'});
  refreshCalls = 0;
  await editor.queueNext();
  assert.equal(refreshCalls, 1, 'unavailable fallback status must trigger refresh');

  // queueBox disables boxRenderButton while preflight is in progress and re-enables on cancel
  editor.setStatus({ok: true, boxes: editor.state.boxes.map(b => ({id: b.id, status: 'next'}))});
  editor.select(0);
  assert.equal(editor.boxRenderButton.disabled, false);
  const pending = editor.queueBox(1);
  assert.equal(editor.queueBatch, true);
  assert.equal(editor.boxRenderButton.disabled, true);
  releasePreflight({cancelled: true, receipt: null});
  await pending;
  assert.equal(editor.queueBatch, false);
  assert.equal(editor.boxRenderButton.disabled, false);
});

test('Studio playlist memoization avoids redundant builds across repeated refreshPlayer ticks and invalidates on TimelineEditor commit/status', async () => {
  const {Studio} = await import('../../web/h3c_studio.mjs');
  const {idleWatch} = await import('../../web/h3c_render_watch.mjs');

  const clipCount = 100;
  const boxes = [];
  const statusBoxes = [];
  for (let i = 0; i < clipCount; i++) {
    const id = `b${i + 1}`;
    boxes.push({id, frames: 72, exact: true, cut: i === 0});
    statusBoxes.push({id, status: 'done', video: {file: {filename: `${id}.mp4`}, frames: 72, fps: 24}});
  }
  const audio_clips = [];
  for (let t = 0; t < 30; t++) {
    const by_box = {};
    for (let i = 0; i < clipCount; i++) by_box[`b${i + 1}`] = {offset: 0, duration: 2.5, source_start: 0};
    audio_clips.push({
      slot: `audio${t + 1}`,
      file: {filename: `track_${t + 1}.wav`},
      start: 0,
      source_start: 0,
      duration: clipCount * 3,
      source_duration: clipCount * 3,
      in_full_video: true,
      box_windows: {by_box},
    });
  }

  let storedText = JSON.stringify({version: 1, boxes, audio_clips});
  const editor = new TimelineEditor({
    read: () => storedText,
    write: (text) => { storedText = text; },
    context: () => 39,
    connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
    queue: () => {},
    viewUrl: (f) => `/view/${f.filename}`,
    changed: () => {},
    refresh: () => Promise.resolve(),
  });
  assert.equal(editor.editRevision, 0, 'TimelineEditor initializes numeric editRevision');

  const status1 = {
    ok: true,
    full_video: null,
    boxes: statusBoxes,
    video_export: {mode: 'full', can_build: true, boxes: clipCount, total: clipCount, ready: false, quality: null, master_ready: false, needs_master: true, building: false},
  };
  editor.setStatus(status1);

  const studio = Object.create(Studio.prototype);
  for (const name of [
    'screen', 'badge', 'hint', 'fullButton', 'exportMasterButton', 'continuousExportButton',
    'takeButton', 'switchButton', 'fullLinks', 'takeLinks', 'takeOpen', 'takeDownload',
    'pinButton', 'pinMenu', 'pinNote', 'soundtrackNote', 'exportStatus', 'exportProgress', 'exportMessage',
  ]) {
    studio[name] = document.createElement('div');
  }
  studio.mobileMedia = {matches: false};
  studio.root = {hidden: false};
  studio.view = 'take';
  studio.sequencePlayer = null;
  studio.pendingFullPlay = false;
  studio.pendingRegion = null;
  studio.syncTransport = () => {};
  studio.syncVideoLoop = () => {};
  studio.syncStarterCta = () => {};
  studio.showVideo = () => {};
  studio.host = {editor, runningBox: () => null, viewUrl: (f) => `/view/${f.filename}`};

  // Warm up and verify hasSequencePlayable is fast (< 1 ms per call even on 100 clips x 30 locked tracks).
  assert.equal(studio.hasSequencePlayable(), true);
  const t0 = performance.now();
  for (let i = 0; i < 200; i++) assert.equal(studio.hasSequencePlayable(), true);
  const perPlayableMs = (performance.now() - t0) / 200;
  assert.ok(perPlayableMs < 1, `hasSequencePlayable should stay well under 1 ms (got ${perPlayableMs.toFixed(4)} ms)`);

  // First refreshPlayer populates the memoized playlist; 25 subsequent ticks reuse the exact same object.
  studio.refreshPlayer(idleWatch());
  const firstCached = studio._sequencePlaylistCache?.playlist;
  assert.ok(firstCached && firstCached.segments.length === clipCount);
  const tRefresh = performance.now();
  for (let i = 0; i < 25; i++) studio.refreshPlayer(idleWatch());
  const refreshMs = (performance.now() - tRefresh) / 25;
  assert.strictEqual(studio._sequencePlaylistCache?.playlist, firstCached, 'repeated refreshPlayer ticks must reuse memoized playlist');
  assert.ok(refreshMs < 5, `memoized refreshPlayer ticks should stay fast (got ${refreshMs.toFixed(3)} ms/tick)`);

  // Mutating timeline state via editor.commit() bumps editRevision and invalidates the cached playlist.
  const revBefore = editor.editRevision;
  editor.state.boxes[0].trim_in = 24;
  editor.commit(false);
  assert.equal(editor.editRevision, revBefore + 1);
  const afterEdit = studio.currentSequencePlaylist();
  assert.notStrictEqual(afterEdit, firstCached, 'editor.commit() must invalidate memoized playlist');
  assert.ok(afterEdit.totalDuration < firstCached.totalDuration);

  // Updating render status via editor.setStatus() invalidates the cached playlist.
  editor.setStatus({...status1, boxes: [...statusBoxes.slice(0, 50), ...statusBoxes.slice(50).map((b) => ({id: b.id, status: 'pending'}))]});
  const afterStatus = studio.currentSequencePlaylist();
  assert.notStrictEqual(afterStatus, afterEdit, 'editor.setStatus() must invalidate memoized playlist');
  assert.equal(afterStatus.renderedBoxes, 50);
});

test('TimelineEditor.writeState increments editRevision even when tracks.validate throws and returns false', () => {
  const initialState = {
    version: 1,
    prompt: '',
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
    ],
    boxes: [
      {id: 'c1', track: 'v1', start: 0, frames: 48, cut: true, prompt: 'a'},
      {id: 'c2', track: 'v1', start: 48, frames: 48, cut: true, prompt: 'b'},
    ],
  };
  let text = JSON.stringify(initialState);
  let saveCalls = 0;
  const editor = new TimelineEditor({
    read: () => text,
    write: (v) => { text = v; saveCalls += 1; },
    context: () => 39,
    connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
    viewUrl: (f) => `/view/${f.filename}`,
    changed() {},
    async refresh() {},
    async preflight() { return null; },
    async queue() {},
  });
  const revBefore = editor.editRevision;
  const savesBefore = saveCalls;
  // Point clip 2 at a nonexistent track so tracks.validate() throws after in-place state mutation.
  editor.state.boxes[1].track = 'missing-track';
  const ok = editor.writeState();
  assert.equal(ok, false, 'invalid track reference must fail tracks.validate and return false');
  assert.equal(saveCalls, savesBefore, 'failed writeState must not call save()');
  assert.equal(editor.editRevision, revBefore + 1, 'failed writeState must still increment editRevision');
});

test('TimelineEditor defers hidden tabs, collapsed references disclosure, and hidden raw prompt compilation until opened', async () => {
  const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
  const makeSpec = (action) => ({
    version: 1,
    advanced: false,
    subject_definitions: [],
    summary: '',
    task_types: [],
    retention_analysis: [],
    style: 'Cinematic',
    shots: [{
      number: 1,
      start_ms: 0,
      transition: 'cut',
      composition: {shot_size: 'Medium Shot', framing: ''},
      camera_chain: {position: '', movement: 'Tracking', direction: '', secondary_movement: '', secondary_direction: '', speed: '', amplitude: '', subject_followed: '', focus: '', depth_of_field: ''},
      subject_state: {summary: action},
      action_chain: {primary_action: action},
      environment_feedback: {physical_response: '', effects: []},
      lighting: {},
      continuity: {},
      style: 'Cinematic',
      scene_sound: 'Rain',
      dialogue: [],
    }],
    overall_soundscape: '',
    non_diegetic_music: '',
    alignment: [],
  });
  const doc = {
    version: 2,
    prompt: 'Shared world.',
    boxes: [
      {id: 'c1', frames: 73, exact: true, cut: true, seed: 101, memory: 'off', first: 'image1', prompt: '@image1 opens the gate.', prompt_spec: makeSpec('@image1 Hero opens the gate.')},
      {id: 'c2', frames: 73, exact: true, cut: true, seed: 202, memory: 'scene', first: 'image2', prompt: '@image2 crosses the bridge.', prompt_spec: makeSpec('@image2 Mara crosses the bridge.')},
    ],
  };
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 39,
    connected: () => ({
      images: [
        {name: 'image1', title: 'Gate', preview: 'data:image/png;base64,a', file: {filename: 'g.png', subfolder: '', type: 'input'}},
        {name: 'image2', title: 'Bridge', preview: 'data:image/png;base64,b', file: {filename: 'b.png', subfolder: '', type: 'input'}},
      ],
      audios: [],
      videos: [],
      video_audios: [],
    }),
    viewUrl: (f) => `/view?filename=${f.filename}`,
    changed() {},
    async queue() {},
  };
  const editor = new TimelineEditor(host);
  assert.equal(editor.activeTab, 'prompt');
  assert.equal(editor.rawPrompt, false);
  assert.equal(editor._rawPromptDirty, true);

  const counts = {plates: 0, memory: 0, sceneMap: 0, bridgeSwitch: 0, videoSettings: 0, stillTab: 0, promptMarks: 0, chips: 0};
  const wrap = (obj, k, name) => {
    const orig = obj[k].bind(obj);
    obj[k] = (...a) => { counts[name] += 1; return orig(...a); };
  };
  wrap(editor, 'renderPlates', 'plates');
  wrap(editor, 'renderMemory', 'memory');
  wrap(editor.sceneMap, 'render', 'sceneMap');
  wrap(editor, 'renderBridgeSwitch', 'bridgeSwitch');
  wrap(editor, 'renderVideoSettings', 'videoSettings');
  wrap(editor, 'renderStillTab', 'stillTab');
  wrap(editor.promptMarks, 'render', 'promptMarks');
  wrap(editor, 'renderChips', 'chips');

  // Switch clip while on prompt tab with references disclosure collapsed and structured prompt active
  editor.promptEl.value = 'STALE_RAW_TEXT';
  editor.select(1);
  assert.equal(counts.plates, 0, 'renderPlates must be skipped while Still tab is hidden');
  assert.equal(counts.memory, 0, 'renderMemory must be skipped while Continuity tab is hidden');
  assert.equal(counts.sceneMap, 0, 'sceneMap.render must be skipped while Continuity tab is hidden');
  assert.equal(counts.bridgeSwitch, 0, 'renderBridgeSwitch must be skipped while Continuity tab is hidden');
  assert.equal(counts.videoSettings, 0, 'renderVideoSettings must be skipped while Continuity tab is hidden');
  assert.equal(counts.stillTab, 0, 'renderStillTab must be skipped while Still tab is hidden');
  assert.equal(counts.promptMarks, 0, 'promptMarks.render must be skipped while structured prompt hides raw editor');
  assert.equal(counts.chips, 0, 'renderChips must be skipped while promptReferencesDetails is closed');
  assert.equal(editor.promptEl.value, 'STALE_RAW_TEXT', 'promptEl.value must not be compiled while hidden');
  assert.equal(editor._tabDirty.box, true);
  assert.equal(editor._tabDirty.still, true);
  assert.equal(editor._tabDirty.takes, true);
  assert.equal(editor._tabDirty.references, true);
  assert.match(editor.promptRefsEl.textContent, /@image2/, 'visible promptRefsEl chips must still update immediately');

  // Opening promptReferencesDetails flushes referenceOverviewEl and chipsEl synchronously
  editor.promptReferencesDetails.open = true;
  editor.promptReferencesDetails.fire('toggle');
  assert.equal(editor._tabDirty.references, false);
  assert.equal(counts.chips, 1);
  assert.match(editor.referenceOverviewEl.textContent, /@image2/);

  // Clicking Raw text flushes freshly compiled prompt text and promptMarks
  editor.rawButton.click();
  assert.equal(editor._rawPromptDirty, false);
  assert.equal(counts.promptMarks, 1);
  assert.match(editor.promptEl.value, /Mara crosses the bridge\./);

  // Switching back to Sections, then to Continuity tab flushes pickers, memory, sceneMap, bridgeSwitch, videoSettings
  editor.sectionsButton.click();
  editor.setTab('box');
  assert.equal(editor._tabDirty.box, false);
  assert.equal(counts.memory, 1);
  assert.equal(counts.sceneMap, 1);
  assert.equal(counts.bridgeSwitch, 1);
  assert.equal(counts.videoSettings, 1);
  assert.match(editor.frameSettings.stateEl.textContent, /@image2/);

  // Switching to Still shots tab flushes filmstrip and plates synchronously
  editor.setTab('still');
  assert.equal(editor._tabDirty.still, false);
  assert.equal(counts.stillTab, 1);
  assert.equal(counts.plates, 1);
  assert.ok(editor.stripEl.children.length >= 2);
  assert.equal(editor.stripEl.children[0].dataset.box, 'c2');

  // Switching to Takes tab flushes takes dirty flag
  editor.setTab('takes');
  assert.equal(editor._tabDirty.takes, false);

  // PromptFormPanel.render passes normalized spec directly to _syncWarningsBar
  editor.setTab('prompt');
  let passedSpec = null;
  const origSyncWarn = editor.promptForm._syncWarningsBar.bind(editor.promptForm);
  editor.promptForm._syncWarningsBar = (spec) => { passedSpec = spec; return origSyncWarn(spec); };
  editor.promptForm.render();
  assert.ok(passedSpec && typeof passedSpec === 'object' && Array.isArray(passedSpec.shots),
    'PromptFormPanel.render must pass pre-normalized spec into _syncWarningsBar');
});

test('TimelineEditor review regressions: Raw->Sections chip insert, Expanded->Compact tab flush, single Takes render, applyPromptSpec raw guard, and in-flight stillControls guard', async () => {
  const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
  const makeSpec = (action) => ({
    version: 1,
    advanced: false,
    subject_definitions: [],
    summary: '',
    task_types: [],
    retention_analysis: [],
    style: 'Cinematic',
    shots: [{
      number: 1,
      start_ms: 0,
      transition: 'cut',
      composition: {shot_size: 'Medium Shot', framing: ''},
      camera_chain: {position: '', movement: 'Tracking', direction: '', secondary_movement: '', secondary_direction: '', speed: '', amplitude: '', subject_followed: '', focus: '', depth_of_field: ''},
      subject_state: {summary: action},
      action_chain: {primary_action: action},
      environment_feedback: {physical_response: '', effects: []},
      lighting: {},
      continuity: {},
      style: 'Cinematic',
      scene_sound: 'Rain',
      dialogue: [],
    }],
    overall_soundscape: '',
    non_diegetic_music: '',
    alignment: [],
  });
  let stillControlsCalls = 0;
  let releaseControls;
  const doc = {
    version: 2,
    prompt: 'Shared world.',
    boxes: [
      {id: 'c1', frames: 73, exact: true, cut: true, seed: 101, memory: 'off', first: 'image1', prompt: 'CLIP_ONE_RAW_TEXT'},
      {id: 'c2', frames: 73, exact: true, cut: true, seed: 202, memory: 'scene', first: 'image2', prompt: '@image2 crosses the bridge.', prompt_spec: makeSpec('@image2 Mara crosses the bridge.')},
    ],
  };
  const host = {
    text: JSON.stringify(doc),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 39,
    connected: () => ({
      images: [
        {name: 'image1', title: 'Gate', preview: 'data:image/png;base64,a', file: {filename: 'g.png', subfolder: '', type: 'input'}},
        {name: 'image2', title: 'Bridge', preview: 'data:image/png;base64,b', file: {filename: 'b.png', subfolder: '', type: 'input'}},
      ],
      audios: [],
      videos: [],
      video_audios: [],
    }),
    viewUrl: (f) => `/view?filename=${f.filename}`,
    changed() {},
    stillControls: () => {
      stillControlsCalls += 1;
      return new Promise((resolve) => { releaseControls = () => resolve({adapter: 'pixels', label: 'H3 Image'}); });
    },
    async queue() {},
  };
  const editor = new TimelineEditor(host);

  // 1. Raw Clip 1 -> Sections Clip 2 -> chipsEl click must NOT overwrite Clip 2 with Clip 1's stale promptEl text
  assert.equal(editor.rawPrompt, true, 'Clip 1 without prompt_spec starts in Raw mode');
  assert.equal(editor.activePromptEl, editor.promptEl);
  assert.equal(editor.promptEl.value, 'CLIP_ONE_RAW_TEXT');

  editor.select(1);
  assert.equal(editor.rawPrompt, false, 'Clip 2 with prompt_spec switches to Sections mode');
  assert.notEqual(editor.activePromptEl, editor.promptEl, 'renderPrompt must clear stale activePromptEl when structured is true');
  assert.equal(editor.promptEl.value, 'CLIP_ONE_RAW_TEXT', 'hidden promptEl stays deferred');

  editor.promptReferencesDetails.open = true;
  editor.promptReferencesDetails.fire('toggle');
  const refButtons = editor.chipsEl.children.filter((node) => node.tagName === 'BUTTON');
  assert.ok(refButtons.length >= 1, 'chipsEl should contain reference chip buttons');
  refButtons[0].click();
  assert.equal(editor.promptEl.value, 'CLIP_ONE_RAW_TEXT', 'hidden promptEl must not be edited by chip click in Sections mode');
  assert.ok(!editor.box().prompt.includes('CLIP_ONE_RAW_TEXT'), 'Clip 2 prompt must never be overwritten with Clip 1 raw text');
  assert.match(editor.box().prompt, /Mara crosses the bridge\./, 'Clip 2 prompt must retain Clip 2 content');
  assert.match(editor.box().prompt, /@image1/, 'Chip click must insert @image1 into Clip 2 Sections field');

  // Even if activePromptEl is somehow pointed at hidden readOnly promptEl, insert() falls back to focusClipPrompt()
  editor.activePromptEl = editor.promptEl;
  editor.insert('@image2');
  assert.equal(editor.promptEl.value, 'CLIP_ONE_RAW_TEXT');
  assert.ok(!editor.box().prompt.includes('CLIP_ONE_RAW_TEXT'));

  // 2. applyPromptSpec in Sections mode skips compiling into hidden promptEl and marks _rawPromptDirty
  editor._rawPromptDirty = false;
  editor.applyPromptSpec(makeSpec('Updated structured action.'));
  assert.equal(editor.promptEl.value, 'CLIP_ONE_RAW_TEXT', 'applyPromptSpec must not update hidden promptEl when !rawPrompt');
  assert.equal(editor._rawPromptDirty, true, 'applyPromptSpec must mark _rawPromptDirty when !rawPrompt');

  // 3. Expanded -> setTab('box') -> Compact exit flushes the newly active tab
  editor.select(0);
  editor.select(1);
  assert.equal(editor._tabDirty.box, true);
  editor.expandedTimeline.active = true;
  editor._panelDirty = false;
  let boxTabCalls = 0;
  const origRenderBoxTab = editor.renderBoxTab.bind(editor);
  editor.renderBoxTab = (...args) => { boxTabCalls += 1; return origRenderBoxTab(...args); };
  editor.setTab('box');
  assert.equal(boxTabCalls, 0, 'setTab while expanded must defer Compact tab rendering');
  assert.equal(editor._tabDirty.box, true);
  editor.expandedTimeline.active = false;
  editor.flushHiddenViews();
  assert.equal(boxTabCalls, 1, 'exiting Expanded Timeline must flush the background-selected Compact tab');
  assert.equal(editor._tabDirty.box, false);
  assert.match(editor.frameSettings.stateEl.textContent, /@image2/);

  // 4. Takes tab renders takes.render() and checks.render() ONCE per switch and ONCE per renderPanel()
  let takesRenderCount = 0;
  let checksRenderCount = 0;
  const origTakesRender = editor.takes.render.bind(editor.takes);
  const origChecksRender = editor.checks.render.bind(editor.checks);
  editor.takes.render = (...args) => { takesRenderCount += 1; return origTakesRender(...args); };
  editor.checks.render = (...args) => { checksRenderCount += 1; return origChecksRender(...args); };
  editor.setTab('takes');
  assert.equal(takesRenderCount, 1, 'setTab("takes") must call takes.render() exactly once');
  assert.equal(checksRenderCount, 1, 'setTab("takes") must call checks.render() exactly once');
  assert.equal(editor._tabDirty.takes, false);

  takesRenderCount = 0;
  checksRenderCount = 0;
  editor.renderPanel();
  assert.equal(takesRenderCount, 1, 'renderPanel() on Takes tab must call takes.render() exactly once');
  assert.equal(checksRenderCount, 1, 'renderPanel() on Takes tab must call checks.render() exactly once');

  // 5. openBridgeFor / openCutTransitionFor pass {flush: false} so box tab only renders once for target clip
  editor.setTab('prompt');
  editor.select(0);
  boxTabCalls = 0;
  editor.openBridgeFor(1);
  assert.equal(boxTabCalls, 1, 'openBridgeFor must render box tab once for target clip, not flush stale clip first');

  editor.setTab('prompt');
  editor.select(0);
  boxTabCalls = 0;
  editor.openCutTransitionFor(1);
  assert.equal(boxTabCalls, 1, 'openCutTransitionFor must render box tab once for target clip, not flush stale clip first');

  // 6. FrameImages in-flight controlsLoading guard prevents duplicate host.stillControls() if onTabActivated fires while loading
  stillControlsCalls = 0;
  editor.setTab('still');
  assert.equal(stillControlsCalls, 1, 'setTab("still") starts one stillControls request');
  editor.frameImages.onTabActivated();
  assert.equal(stillControlsCalls, 1, 'onTabActivated while stillControls is in flight must not start a duplicate request');
  releaseControls?.();
  await editor.frameImages.controlsReady;
});

test('TimelineEditor merge-interaction regressions: borrowed shared prompt sync, FrameImages.open retry after stillControls failure, and bridge/cut-transition draft guards', async () => {
  const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
  let failControls = true;
  let stillControlsCalls = 0;
  const docA = {
    version: 2,
    prompt: 'Project A shared prompt with @image1.',
    boxes: [
      {id: 'c1', frames: 73, exact: true, cut: true, seed: 101, prompt: 'Clip 1'},
      {id: 'c2', frames: 73, exact: true, cut: true, seed: 202, prompt: 'Clip 2'},
    ],
  };
  const docB = {
    version: 2,
    prompt: 'Project B shared prompt with @image2.',
    boxes: [
      {id: 'c1', frames: 73, exact: true, cut: true, seed: 101, prompt: 'Clip 1'},
      {id: 'c2', frames: 73, exact: true, cut: true, seed: 202, prompt: 'Clip 2'},
    ],
  };
  const host = {
    text: JSON.stringify(docA),
    read() { return this.text; },
    write(v) { this.text = v; },
    context: () => 39,
    connected: () => ({
      images: [
        {name: 'image1', title: 'Gate', preview: 'data:image/png;base64,a', file: {filename: 'g.png', subfolder: '', type: 'input'}},
        {name: 'image2', title: 'Bridge', preview: 'data:image/png;base64,b', file: {filename: 'b.png', subfolder: '', type: 'input'}},
      ],
      audios: [],
      videos: [],
      video_audios: [],
    }),
    viewUrl: (f) => `/view?filename=${f.filename}`,
    changed() {},
    async stillControls() {
      stillControlsCalls += 1;
      if (failControls) throw new Error('transient controls failure');
      return {adapter: 'pixels', label: 'H3 Image'};
    },
    async queue() {},
  };
  const editor = new TimelineEditor(host);

  // 1. Simulate Studio.borrow() moving sharedRoot out of tabPanels.prompt onto Project page
  const studioProjectSlot = document.createElement('div');
  studioProjectSlot.append(editor.sharedRoot);
  assert.notEqual(editor.sharedRoot.parentNode, editor.tabPanels.prompt);

  let sharedMarksRenders = 0;
  const origSharedMarksRender = editor.sharedMarks.render.bind(editor.sharedMarks);
  editor.sharedMarks.render = (...args) => {
    sharedMarksRenders += 1;
    return origSharedMarksRender(...args);
  };

  for (const tab of ['box', 'takes', 'still']) {
    editor.setTab(tab);
    sharedMarksRenders = 0;
    const nextPrompt = `Updated shared prompt while on ${tab} tab.`;
    host.text = JSON.stringify({...docB, prompt: nextPrompt});
    editor.load();
    assert.equal(editor.sharedEl.value, nextPrompt, `borrowed sharedEl.value must sync on load() when activeTab="${tab}"`);
    assert.ok(sharedMarksRenders >= 1, `borrowed sharedMarks.render() must run on load() when activeTab="${tab}"`);
    // Typing in borrowed sharedEl after load() must append to the new prompt, never overwrite with stale text
    editor.sharedEl.value += ' Extra.';
    editor.sharedEl.fire('input');
    assert.equal(editor.state.prompt, `${nextPrompt} Extra.`);
  }

  // 2. FrameImages.open() retries a failed stillControls() probe when returning to a dirtied Stills tab on the same clip
  await editor.frameImages.controlsReady?.catch(() => {});
  failControls = true;
  stillControlsCalls = 0;
  editor.setTab('prompt');
  editor.select(1);
  editor.setTab('still');
  await editor.frameImages.controlsReady.catch(() => {});
  assert.equal(stillControlsCalls, 1, 'initial Stills tab open triggers stillControls once');
  assert.equal(editor.frameImages.recipeAvailable, undefined, 'failed probe leaves recipeAvailable undefined');
  assert.equal(editor.frameImages.controlsLoading, false);

  // Switch away, dirty the Stills tab via an edit on Prompt tab, then return to the same clip on Stills tab
  failControls = false;
  editor.setTab('prompt');
  editor.state.boxes[1].prompt = 'Edited clip 2 prompt.';
  editor.renderPanel();
  assert.equal(editor._tabDirty.still, true, 'renderPanel on prompt tab must dirty still tab');

  editor.setTab('still');
  await editor.frameImages.controlsReady;
  assert.equal(stillControlsCalls, 2, 'FrameImages.open() must retry stillControls after transient failure on dirtied Stills tab');
  assert.equal(editor.frameImages.recipeAvailable, true, 'recovered stillControls probe must initialize recipeAvailable');

  // 3. openBridgeFor() and openCutTransitionFor() must guard promptDraftsReady() before switching tabs
  editor.setTab('prompt');
  editor.select(0);
  editor.bridgeDetails.open = false;
  if (editor.cutTransitionDetails) editor.cutTransitionDetails.open = false;
  const origDraftsReady = editor.promptDraftsReady.bind(editor);
  editor.promptDraftsReady = () => false;
  try {
    editor.openBridgeFor(1);
    assert.equal(editor.activeTab, 'prompt', 'openBridgeFor must not switch activeTab when promptDraftsReady() is false');
    assert.equal(editor.selected, 0, 'openBridgeFor must not change selected clip when promptDraftsReady() is false');
    assert.equal(editor.bridgeDetails.open, false, 'openBridgeFor must not open bridgeDetails when aborted');

    editor.openCutTransitionFor(1);
    assert.equal(editor.activeTab, 'prompt', 'openCutTransitionFor must not switch activeTab when promptDraftsReady() is false');
    assert.equal(editor.selected, 0, 'openCutTransitionFor must not change selected clip when promptDraftsReady() is false');
    if (editor.cutTransitionDetails) {
      assert.equal(editor.cutTransitionDetails.open, false, 'openCutTransitionFor must not open cutTransitionDetails when aborted');
    }
  } finally {
    editor.promptDraftsReady = origDraftsReady;
  }
});

test('slotNumber matches regex digit extraction across edge cases', () => {
  const regexSlotNumber = (name) => Number(name.replace(/\D/g, ''));
  const samples = [
    'image1',
    'image12',
    'image100',
    'audio1',
    'audio30',
    'video1',
    'video_audio3',
    'video_audio14',
    'image0',
    'image007',
    '',
    'abc',
    '123',
    'a1b2c3',
    'image10_foo',
    '12abc34',
  ];
  for (const name of samples) {
    assert.equal(model.slotNumber(name), regexSlotNumber(name), `slotNumber(${JSON.stringify(name)})`);
  }
});

test('referenceTags preserves exact tag ordering without mutating inputs or duplicate sorting', () => {
  const images = ['image10', 'image2', 'image4', 'image1', 'image5', 'image3'];
  const audios = ['audio12', 'audio2', 'audio1', 'audio3'];
  const videos = ['video2', 'video1'];
  const videoAudios = ['video_audio2', 'video_audio1'];
  const refmods = [
    {slot: 'image4', kind: 'image', strength: 1},
    {slot: 'image5', kind: 'video', strength: 1},
    {slot: 'image3', kind: 'image', strength: 1}, // overridden by plate -> raw Picture
    {slot: 'image2', kind: 'image', strength: 0}, // disabled refmod -> raw Picture
    {slot: 'audio2', kind: 'audio', strength: 1},
  ];
  const plates = {image3: {id: 'p3', slot: 'image3'}};
  const snap = {
    images: [...images],
    audios: [...audios],
    videos: [...videos],
    videoAudios: [...videoAudios],
  };

  let sortCalls = 0;
  const origSort = Array.prototype.sort;
  Array.prototype.sort = function (...args) {
    sortCalls += 1;
    return origSort.apply(this, args);
  };
  let tags;
  try {
    tags = model.referenceTags(images, audios, refmods, plates, videos, videoAudios);
  } finally {
    Array.prototype.sort = origSort;
  }

  assert.deepEqual(tags, [
    {name: 'image1', tag: '<Picture 1>'},
    {name: 'image2', tag: '<Picture 2>'},
    {name: 'image3', tag: '<Picture 3>'},
    {name: 'image10', tag: '<Picture 4>'},
    {name: 'video1', tag: '<Video 1>'},
    {name: 'video2', tag: '<Video 2>'},
    {name: 'video_audio1', tag: '<Audio 1>'},
    {name: 'video_audio2', tag: '<Audio 2>'},
    {name: 'audio1', tag: '<Audio 3>'},
    {name: 'audio3', tag: '<Audio 4>'},
    {name: 'audio12', tag: '<Audio 5>'},
    {name: 'image4', tag: '<Picture 5>'},
    {name: 'image5', tag: '<Video 3>'},
    {name: 'audio2', tag: '<Audio 6>'},
  ]);
  assert.deepEqual(images, snap.images, 'images must not be mutated');
  assert.deepEqual(audios, snap.audios, 'audios must not be mutated');
  assert.deepEqual(videos, snap.videos, 'videos must not be mutated');
  assert.deepEqual(videoAudios, snap.videoAudios, 'videoAudios must not be mutated');
  assert.equal(sortCalls, 4, 'referenceTags must sort each non-trivial slot list at most once (images, audios, videos, videoAudios)');
});

test('activeAudioClips binary-search window index matches non-indexed path on unsorted overlapping windows without linear scans', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
    ],
    boxes: [
      {id: 'b1', track: 'v1', start: 0, frames: 240, cut: true, prompt: 'a'},     // [0, 10s)
      {id: 'b2', track: 'v1', start: 240, frames: 72, cut: false, prompt: 'b'},   // [10, 13s)
      {id: 'b3', track: 'v2', start: 48, frames: 48, cut: true, prompt: 'c'},     // [2, 4s) — out of start order vs b2!
      {id: 'b4', track: 'v1', start: 312, frames: 72, cut: false, prompt: 'd'},   // [13, 16s)
      {id: 'b5', track: 'v2', start: 192, frames: 72, cut: true, prompt: 'e'},    // [8, 11s)
      {id: 'b6', track: 'v1', start: 408, frames: 72, cut: true, prompt: 'f'},    // [17, 20s)
    ],
    audio_clips: [
      {
        slot: 'audio1',
        file: {filename: 'overlap.wav', subfolder: '', type: 'input'},
        start: 0,
        source_start: 0,
        duration: 20,
        source_duration: 20,
        box_windows: {
          by_box: {
            // Long window [0, 9.5) followed by shorter overlapping window [2, 3.5) and later window [10, 11.5)
            b1: {offset: 0, duration: 9.5, source_start: 0},
            b3: {offset: 0, duration: 1.5, source_start: 2},
            b5: {offset: 2, duration: 1.5, source_start: 8},
          },
        },
      },
      {
        slot: 'audio2',
        file: {filename: 'boundary.wav', subfolder: '', type: 'input'},
        start: 0,
        source_start: 0,
        duration: 20,
        source_duration: 20,
        box_windows: {
          by_box: {
            // Ends exactly at 10.0s (touches b2 start at 10.0s: zero-context false, carried-context true)
            b1: {offset: 8, duration: 2, source_start: 0},
            // Starts exactly at 16.0s (touches b4 end at 16.0s: false)
            b6: {offset: 0, duration: 1, source_start: 2},
          },
        },
      },
      {
        slot: 'audio3',
        file: {filename: 'empty.wav', subfolder: '', type: 'input'},
        start: 0,
        source_start: 0,
        duration: 5,
        source_duration: 5,
        box_windows: {by_box: {}},
      },
      {
        slot: 'audio4',
        file: {filename: 'unlocked.wav', subfolder: '', type: 'input'},
        start: 10,
        source_start: 0,
        duration: 4,
        source_duration: 4,
      },
    ],
  }));

  const renderIndex = model.buildAudioIndex(state);
  for (const ctx of [0, 39]) {
    for (let i = 0; i < state.boxes.length; i++) {
      assert.deepEqual(
        model.activeAudioClips(state, i, ctx, renderIndex),
        model.activeAudioClips(state, i, ctx),
        `activeAudioClips parity failed at box ${i} ctx=${ctx}`,
      );
    }
  }

  // Verify cached clipWindows entry is sorted by start with prefixMaxEnd
  const overlapClip = state.audio_clips[0];
  const entry = renderIndex.clipWindows.get(overlapClip);
  assert.ok(entry && Array.isArray(entry.sorted) && Array.isArray(entry.prefixMaxEnd));
  assert.equal(entry.sorted.length, 3);
  for (let i = 1; i < entry.sorted.length; i++) {
    assert.ok(entry.sorted[i].start >= entry.sorted[i - 1].start, 'sorted windows must be non-decreasing by start');
    assert.ok(entry.prefixMaxEnd[i] >= entry.prefixMaxEnd[i - 1], 'prefixMaxEnd must be non-decreasing');
  }
  // At index 1 (window [2, 3.5)), prefixMaxEnd must carry 9.5 from window 0 ([0, 9.5))
  assert.equal(entry.prefixMaxEnd[1], 9.5);

  // Verify no linear Array.prototype.some scan occurs on cached window lookups
  let someCallsOnWindows = 0;
  const origSome = Array.prototype.some;
  Array.prototype.some = function (...args) {
    if (this.length && this[0] && typeof this[0] === 'object' && 'duration' in this[0] && 'start' in this[0]) {
      someCallsOnWindows += 1;
    }
    return origSome.apply(this, args);
  };
  try {
    for (let i = 0; i < state.boxes.length; i++) {
      model.activeAudioClips(state, i, 39, renderIndex);
    }
  } finally {
    Array.prototype.some = origSome;
  }
  assert.equal(someCallsOnWindows, 0, 'indexed activeAudioClips must use binary search instead of windows.some(...)');
});

test('multi-track dropConflictBlocker, carryConflictBlocker, and describeBox match non-indexed paths without duplicate sorts', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Cinematic.',
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
    ],
    boxes: [
      // v1: exact clip dropping generated frames followed by a continuing clip -> drop_conflict
      {id: 'b1', track: 'v1', start: 0, frames: 60, exact: true, cut: true, prompt: 'REF2VA @image4 @image2 @image1 @audio2 @audio1'},
      {id: 'b2', track: 'v1', start: 60, frames: 68, cut: false, prompt: 'Continue @image1 @image5 @video1 @video_audio1'},
      // v1: short fresh clip followed by a continuing clip -> carry_conflict
      {id: 'b3', track: 'v1', start: 128, frames: 22, cut: true, prompt: 'Short cut @image1', first: 'image1', flf_refmods: true},
      {id: 'b4', track: 'v1', start: 150, frames: 68, cut: false, prompt: 'Continue after short @image2'},
      // v2: continuing clip with no adjacent predecessor -> carry_conflict (no predecessor)
      {id: 'b5', track: 'v2', start: 12, frames: 73, cut: false, prompt: 'Orphan continue @image1'},
      // v2: T2VA clip
      {id: 'b6', track: 'v2', start: 85, frames: 73, cut: true, prompt: 'Pure text clip.'},
    ],
    refmods: [
      {slot: 'image4', name: 'hero', member: -1, kind: 'image', strength: 1},
      {slot: 'image5', name: 'motion', member: -1, kind: 'video', strength: 1},
    ],
    audio_clips: [
      {
        slot: 'audio1',
        file: {filename: 'a1.wav', subfolder: '', type: 'input'},
        start: 0,
        source_start: 0,
        duration: 10,
        source_duration: 10,
        box_windows: {by_box: {b1: {offset: 0, duration: 2, source_start: 0}, b4: {offset: 0, duration: 2, source_start: 2}}},
      },
      {
        slot: 'audio2',
        file: {filename: 'a2.wav', subfolder: '', type: 'input'},
        start: 0,
        source_start: 0,
        duration: 10,
        source_duration: 10,
      },
    ],
  }));

  const connected = {
    images: new Set(['image1', 'image2']),
    audios: new Set(['audio1', 'audio2']),
    videos: new Set(['video1']),
    video_audios: new Set(['video_audio1']),
    problems: new Map(),
    conflicts: new Set(),
  };

  const renderIndex = model.buildAudioIndex(state);
  const ti = renderIndex.trackIndex;

  // Verify blockers actually trigger on the expected clips and match with/without trackIndex
  assert.equal(model.dropConflictBlocker(state, 0, 39, ti)?.code, 'drop_conflict');
  assert.equal(model.dropConflictBlocker(state, 1, 39, ti)?.code, 'drop_conflict');
  assert.equal(model.carryConflictBlocker(state, 3, 39, ti)?.code, 'carry_conflict');
  assert.equal(model.carryConflictBlocker(state, 4, 39, ti)?.code, 'carry_conflict');

  for (let i = 0; i < state.boxes.length; i++) {
    assert.equal(model.droppedFrames(state, i, ti), model.droppedFrames(state, i));
    assert.equal(model.droppedFrames(state, i, renderIndex), model.droppedFrames(state, i));
    assert.deepEqual(model.dropConflictBlocker(state, i, 39, ti), model.dropConflictBlocker(state, i, 39));
    assert.deepEqual(model.dropConflictBlocker(state, i, 39, renderIndex), model.dropConflictBlocker(state, i, 39));
    assert.equal(model.dropConflict(state, i, 39, ti), model.dropConflict(state, i, 39));
    assert.deepEqual(model.carryConflictBlocker(state, i, 39, ti), model.carryConflictBlocker(state, i, 39));
    assert.deepEqual(model.carryConflictBlocker(state, i, 39, renderIndex), model.carryConflictBlocker(state, i, 39));
    assert.equal(model.carryConflict(state, i, 39, ti), model.carryConflict(state, i, 39));
    for (const ctx of [undefined, 0, 39]) {
      assert.deepEqual(
        model.describeBox(state, i, connected, ctx, renderIndex),
        model.describeBox(state, i, connected, ctx),
        `describeBox parity failed at box ${i} ctx=${ctx}`,
      );
    }
  }
  // Specifically verify a non-fresh box with a box-window-locked audio clip retains its locked audio slot when context is undefined
  const descUndefined = model.describeBox(state, 3, connected, undefined, renderIndex);
  assert.ok(descUndefined.tags.some((t) => t.name === 'audio1'), 'box-window-locked audio1 must remain active when context is undefined');

  // Verify REF2VA describeBox does not duplicate-sort slot arrays (at most 1 sort for images + 1 for audios)
  let slotSortCalls = 0;
  const origSort = Array.prototype.sort;
  Array.prototype.sort = function (...args) {
    if (this.length > 1 && typeof this[0] === 'string' && /^(?:image|audio|video)/.test(this[0])) {
      slotSortCalls += 1;
    }
    return origSort.apply(this, args);
  };
  try {
    const desc = model.describeBox(state, 0, connected, 39, renderIndex);
    assert.equal(desc.mode, 'REF2VA');
  } finally {
    Array.prototype.sort = origSort;
  }
  assert.equal(slotSortCalls, 2, 'REF2VA describeBox must sort images and audios once each, with no redundant pre-sorts');
});

function makeAudioBridgeBenchState(clipCount, trackCount = 30) {
  const boxes = [];
  const bridges = [];
  const statusBoxes = [];
  const statusBridges = [];
  for (let i = 0; i < clipCount; i++) {
    const id = `b${i + 1}`;
    boxes.push({id, frames: 96, cut: true, exact: true, prompt: 'shot', seed: i});
    statusBoxes.push({id, status: 'done', video: {filename: `${id}.mp4`, subfolder: '', type: 'output'}});
    if (i > 0 && i % 2 === 0) {
      bridges.push({before: id, frames: 12, mode: 'insert'});
      statusBridges.push({box: id, status: 'done', video: {filename: `br_${id}.mp4`, frames: 12}});
    } else if (i > 0 && i % 5 === 0) {
      bridges.push({before: id, mode: 'edit', left: 12, right: 12});
      statusBridges.push({box: id, status: 'done', video: {filename: `eb_${id}.mp4`, frames: 24}});
    }
  }
  const boxSpans = [];
  let start = 0;
  let inserted = 0;
  for (let i = 0; i < clipCount; i++) {
    const id = boxes[i].id;
    const br = bridges.find(b => b.before === id && b.mode === 'insert');
    if (br) inserted += br.frames / 24;
    boxSpans.push({id, start, duration: 4, ...(inserted ? {inserted} : {})});
    start += 4;
  }
  const audio_clips = [];
  for (let t = 0; t < trackCount; t++) {
    const base = {
      slot: `audio${t + 1}`,
      file: {filename: `track${t + 1}.wav`, subfolder: '', type: 'input'},
      start: 0,
      source_start: 0,
      duration: clipCount * 4,
      in_full_video: true,
      through_bridges: true,
    };
    base.box_windows = captureWindows(base, boxSpans, {file: base.file});
    audio_clips.push(base);
  }
  return {
    state: {version: 1, prompt: '', boxes, bridges, audio_clips},
    status: {ok: true, boxes: statusBoxes, bridges: statusBridges},
    boxSpans,
  };
}

test('outputWindows, timelineAudioParts, and buildSequencePlaylist preserve exact outputs for overlapping windows, through_bridges gaps, and multi-bridge timelines', () => {
  const {state, status, boxSpans} = makeAudioBridgeBenchState(12, 4);
  // Add bypassed and replace bridges, and convert b7 to an edit bridge adjacent to b6's edit bridge
  state.bridges = state.bridges.filter(b => b.before !== 'b7');
  status.bridges = status.bridges.filter(b => b.box !== 'b7');
  state.bridges.push(
    {before: 'b2', frames: 12, bypass: true},
    {before: 'b4', mode: 'replace', left: 12, right: 12},
    {before: 'b7', mode: 'edit', left: 12, right: 12},
  );
  status.bridges.push({box: 'b7', status: 'done', video: {filename: 'eb_b7.mp4', frames: 24}});

  // Naive reference for timelineAudioParts
  const expectedParts = state.boxes.flatMap((box, index) => {
    const bridge = index > 0 && box.cut
      ? state.bridges.find(b => b.before === box.id && b.mode !== 'replace' && b.mode !== 'edit' && b.bypass !== true)
      : null;
    return [...(bridge ? [{frames: bridge.frames, coverage: []}] : []), {frames: box.frames, coverage: [{box: box.id, first: 0, frames: box.frames}]}];
  });
  const parts = timelineAudioParts(state);
  assert.deepEqual(parts, expectedParts);

  // Overlapping duplicate windows on the same box + through_bridges gaps
  const clip = state.audio_clips[0];
  const resolved = resolveWindows(clip, boxSpans);
  const overlapping = [
    ...resolved,
    {box: 'b3', offset: 1, source_start: resolved[2].source_start + 1, duration: 2},
  ];
  const naiveOut = (() => {
    const result = [], empty = []; let output = 0;
    for (const part of parts) {
      let cursor = 0;
      for (const cover of part.coverage) {
        const first = cover.first / 24, last = (cover.first + cover.frames) / 24;
        for (const w of overlapping) {
          if (w.box !== cover.box) continue;
          const left = Math.max(first, w.offset), right = Math.min(last, w.offset + w.duration);
          if (right > left) result.push({box: w.box, offset: left, start: output + cursor / 24 + left - first, source_start: w.source_start + left - w.offset, duration: right - left});
        }
        cursor += cover.frames;
      }
      if (!part.coverage.length && part.frames) empty.push([output, part.frames / 24]);
      output += part.frames / 24;
    }
    for (const [s, d] of empty) {
      const after = result.find(w => Math.abs(w.start - s - d) < 1e-9);
      if (after && result.some(w => Math.abs(w.start + w.duration - s) < 1e-9)) result.push({box: null, offset: 0, start: s, source_start: after.source_start - d, duration: d});
    }
    return result.sort((a, b) => a.start - b.start);
  })();
  assert.deepEqual(outputWindows(clip, overlapping, parts), naiveOut);

  // buildSequencePlaylist splices both insert and edit bridges and keeps through_bridges tracks continuous
  const playlist = buildSequencePlaylist(state, status, f => `/view/${f.filename}`);
  assert.equal(playlist.mode, 'full');
  assert.equal(playlist.audioTracks.length, 4);
  assert.ok(playlist.segments.some(s => s.kind === 'bridge' && s.movesTimeline === false), 'must include insert bridges');
  assert.ok(playlist.segments.some(s => s.kind === 'bridge' && s.movesTimeline === true && s.boxId === 'b6'), 'must include edit bridge on b6');
  assert.ok(playlist.segments.some(s => s.kind === 'bridge' && s.movesTimeline === true && s.boxId === 'b7'), 'must include adjacent edit bridge on b7');
  // Every through_bridges soundtrack spans the full output duration as one coalesced window
  for (const track of playlist.audioTracks) {
    assert.equal(track.windows.length, 1);
    assert.equal(track.windows[0].outputStartSec, 0);
    assert.ok(Math.abs(track.windows[0].outputEndSec - playlist.totalDuration) < 1e-6);
  }
});

test('outputWindows, timelineAudioParts, and buildSequencePlaylist scale near-linearly from 50 to 400 clips', () => {
  const s50 = makeAudioBridgeBenchState(50, 30);
  const s400 = makeAudioBridgeBenchState(400, 30);
  const p50 = timelineAudioParts(s50.state);
  const p400 = timelineAudioParts(s400.state);
  const r50 = s50.state.audio_clips.map(c => resolveWindows(c, s50.boxSpans));
  const r400 = s400.state.audio_clips.map(c => resolveWindows(c, s400.boxSpans));
  const viewUrl = f => `/view/${f.filename}`;

  const measureMedian = (fn, runs = 5) => {
    for (let w = 0; w < 3; w++) fn();
    const times = [];
    for (let r = 0; r < runs; r++) {
      const t0 = performance.now();
      fn();
      times.push(performance.now() - t0);
    }
    times.sort((a, b) => a - b);
    return times[Math.floor(times.length / 2)];
  };

  // 8x more clips (50 -> 400): quadratic would grow ~64x; near-linear stays well under 28x.
  const out50 = measureMedian(() => {
    for (let i = 0; i < s50.state.audio_clips.length; i++) outputWindows(s50.state.audio_clips[i], r50[i], p50);
  });
  const out400 = measureMedian(() => {
    for (let i = 0; i < s400.state.audio_clips.length; i++) outputWindows(s400.state.audio_clips[i], r400[i], p400);
  });
  const outRatio = out400 / Math.max(out50, 0.25);
  assert.ok(outRatio < 28, `outputWindows x30 scaling 50->400 should be near-linear, got ${outRatio.toFixed(1)}x (${out50.toFixed(2)}ms -> ${out400.toFixed(2)}ms)`);
  assert.ok(out400 < 25, `outputWindows x30 on 400 clips should stay well below 25ms, got ${out400.toFixed(2)}ms`);

  const parts50 = measureMedian(() => timelineAudioParts(s50.state));
  const parts400 = measureMedian(() => timelineAudioParts(s400.state));
  const partsRatio = parts400 / Math.max(parts50, 0.05);
  assert.ok(partsRatio < 28, `timelineAudioParts scaling 50->400 should be near-linear, got ${partsRatio.toFixed(1)}x (${parts50.toFixed(2)}ms -> ${parts400.toFixed(2)}ms)`);

  const play50 = measureMedian(() => buildSequencePlaylist(s50.state, s50.status, viewUrl));
  const play400 = measureMedian(() => buildSequencePlaylist(s400.state, s400.status, viewUrl));
  const playRatio = play400 / Math.max(play50, 0.5);
  assert.ok(playRatio < 25, `buildSequencePlaylist scaling 50->400 should be near-linear, got ${playRatio.toFixed(1)}x (${play50.toFixed(2)}ms -> ${play400.toFixed(2)}ms)`);
});

function makeTwoTrackBulkState(count, {exact = true, frames = 49} = {}) {
  const boxes = [];
  let c1 = 0;
  let c2 = 0;
  for (let i = 0; i < count; i++) {
    const isV2 = i % 2 === 1;
    const track = isV2 ? 'v2' : 'v1';
    const start = isV2 ? c2 : c1;
    boxes.push({
      id: `b${i + 1}`,
      track,
      start,
      frames,
      exact,
      cut: i < 2 || i % 6 === 0,
      prompt: `Clip ${i + 1}`,
      seed: 1000 + i,
    });
    if (isV2) c2 += frames;
    else c1 += frames;
  }
  return model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
    ],
    boxes,
  }));
}

test('applyBulkFrames and applyBulkExact preserve exact multi-track placements, overlap switches, loop flags, and markers', () => {
  const makeRichTwoTrack = () => model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
    ],
    boxes: [
      {id: 'b1', track: 'v1', start: 0, frames: 49, exact: true, cut: true, prompt: 'v1-1', seed: 1},
      {id: 'b2', track: 'v2', start: 12, frames: 49, exact: true, cut: true, prompt: 'v2-1', seed: 2},
      {id: 'b3', track: 'v1', start: 49, frames: 49, exact: true, cut: false, prompt: 'v1-2', seed: 3, loop_to_start: true},
      {id: 'b4', track: 'v2', start: 61, frames: 30, cut: true, prompt: 'freeze', seed: 4, freeze: {source_take: 'take_a', source_frame: 0, frames: 30}},
      {id: 'b5', track: 'v1', start: 98, frames: 60, cut: true, imported: true, imported_frames: 60, prompt: 'imp', seed: 5},
      {id: 'b6', track: 'v2', start: 91, frames: 68, trim_in: 6, trim_out: 54, cut: true, prompt: 'trimmed', seed: 6},
      {id: 'b7', track: 'v1', start: 158, frames: 49, exact: true, cut: true, prompt: 'v1-last', seed: 7, loop_to_start: true},
      {id: 'b8', track: 'v2', start: 139, frames: 49, exact: true, cut: false, prompt: 'v2-last', seed: 8},
    ],
    overlap_switches: [
      {id: 'sw1', from: 'b1', to: 'b2', at: 24, fade: 4, sound: 'screen'},
      {id: 'sw2', from: 'b7', to: 'b8', at: 170, fade: 2, sound: 'b7'},
    ],
    markers: [
      {id: 'm1', frame: 20, label: 'Beat 1', color: '#4EA1F3'},
      {id: 'm2', frame: 65, label: 'Beat 2', color: '#4FD1C5'},
      {id: 'm3', frame: 175, label: 'Beat 3', color: '#52C48A'},
    ],
  }));

  // Verify indexed renderedFrames / visibleFrames match 2-arg versions across all clips
  const probe = makeRichTwoTrack();
  const ti = tracks.buildIndex(probe, (_, i, partial) => model.visibleFrames(probe, i, partial));
  for (let i = 0; i < probe.boxes.length; i++) {
    assert.equal(model.renderedFrames(probe, i, ti), model.renderedFrames(probe, i));
    assert.equal(model.visibleFrames(probe, i, ti), model.visibleFrames(probe, i));
  }

  // Reference sequential single-clip applyBulkFrames
  const runSequentialFrames = (state, indices, num, context) => {
    const beforeMarkers = model.snapshotClipPlacements(state);
    const duration = (_, i) => model.visibleFrames(state, i);
    model.withSuppressedMarkerReconcile(state, () => {
      for (const idx of indices) {
        const box = state.boxes[idx];
        if (model.isImported(state, idx)) continue;
        if (box.freeze) {
          const prevVis = model.visibleFrames(state, idx);
          box.freeze.frames = Math.min(model.IMPORTED_MAX_FRAMES, Math.max(1, Math.round(num)));
          if (model.visibleFrames(state, idx) > prevVis) tracks.resolveOverlaps(state, {trackId: box.track, duration});
          continue;
        }
        if (Number.isInteger(box.trim_in) && box.trim_in > 0) continue;
        model.setFrames(state, idx, num, context);
      }
      tracks.reconcileOverlapSwitches(state, {duration});
      model.clearNonLastLoop(state);
      model.normalize(state, context);
    });
    model.reconcileMarkers(state, beforeMarkers);
  };

  // Reference sequential single-clip applyBulkExact
  const runSequentialExact = (state, indices, flag, context) => {
    const beforeMarkers = model.snapshotClipPlacements(state);
    const duration = (_, i) => model.visibleFrames(state, i);
    model.withSuppressedMarkerReconcile(state, () => {
      for (const idx of indices) {
        const box = state.boxes[idx];
        if (model.isImported(state, idx) || box.freeze) continue;
        if (Number.isInteger(box.trim_in) && box.trim_in > 0) continue;
        model.setExact(state, idx, flag, context);
      }
      tracks.reconcileOverlapSwitches(state, {duration});
      model.clearNonLastLoop(state);
      model.normalize(state, context);
    });
    model.reconcileMarkers(state, beforeMarkers);
  };

  const all = [0, 1, 2, 3, 4, 5, 6, 7];

  // Grow frames 49 -> 65 (and freeze 30 -> 65)
  const bulkGrow = makeRichTwoTrack();
  const seqGrow = makeRichTwoTrack();
  const growRes = applyBulkFrames(bulkGrow, all, 65, 22);
  runSequentialFrames(seqGrow, all, 65, 22);
  assert.equal(growRes.changed, true);
  assert.equal(growRes.skippedImported, 1);
  assert.equal(growRes.skippedProtected, 1);
  assert.equal(growRes.updatedFreeze, 1);
  assert.deepEqual(bulkGrow.boxes, seqGrow.boxes);
  assert.deepEqual(bulkGrow.overlap_switches, seqGrow.overlap_switches);
  assert.deepEqual(bulkGrow.markers, seqGrow.markers);

  // Shrink frames 65 -> 39
  const bulkShrink = structuredClone(bulkGrow);
  const seqShrink = structuredClone(seqGrow);
  applyBulkFrames(bulkShrink, all, 39, 22);
  runSequentialFrames(seqShrink, all, 39, 22);
  assert.deepEqual(bulkShrink.boxes, seqShrink.boxes);
  assert.deepEqual(bulkShrink.overlap_switches, seqShrink.overlap_switches);
  assert.deepEqual(bulkShrink.markers, seqShrink.markers);

  // Toggle exact true -> false (snaps 49 -> 56 for fresh, 49 -> 51 for continuing -> grows both tracks)
  const bulkExactOff = makeRichTwoTrack();
  const seqExactOff = makeRichTwoTrack();
  const exactRes = applyBulkExact(bulkExactOff, all, false, 22);
  runSequentialExact(seqExactOff, all, false, 22);
  assert.equal(exactRes.changed, true);
  assert.equal(exactRes.skippedImported, 1);
  assert.equal(exactRes.skippedFreeze, 1);
  assert.equal(exactRes.skippedProtected, 1);
  assert.deepEqual(bulkExactOff.boxes, seqExactOff.boxes);
  assert.deepEqual(bulkExactOff.overlap_switches, seqExactOff.overlap_switches);
  assert.deepEqual(bulkExactOff.markers, seqExactOff.markers);

  // Toggle exact false -> true
  const bulkExactOn = structuredClone(bulkExactOff);
  const seqExactOn = structuredClone(seqExactOff);
  applyBulkExact(bulkExactOn, all, true, 22);
  runSequentialExact(seqExactOn, all, true, 22);
  assert.deepEqual(bulkExactOn.boxes, seqExactOn.boxes);
  assert.deepEqual(bulkExactOn.overlap_switches, seqExactOn.overlap_switches);
  assert.deepEqual(bulkExactOn.markers, seqExactOn.markers);
});

test('applyBulkFrames and applyBulkExact run resolveOverlaps and normalize at most once per call and summarizeBulkSelection avoids quadratic box scans', () => {
  const instrumentState = (state) => {
    const counts = {resolveOverlaps: 0, normalize: 0};
    const origTracks = state.tracks;
    state.tracks = new Proxy(origTracks, {
      get(target, prop, receiver) {
        if (prop === Symbol.iterator) counts.resolveOverlaps += 1;
        return Reflect.get(target, prop, receiver);
      },
    });
    Object.defineProperty(state, 'cut_transitions', {
      configurable: true,
      enumerable: false,
      get() {
        counts.normalize += 1;
        return undefined;
      },
    });
    return counts;
  };

  const count = 60;
  const indices = Array.from({length: count}, (_, i) => i);

  // Growing frames across both tracks: resolveOverlaps <= 1, normalize <= 1
  const sFramesGrow = makeTwoTrackBulkState(count, {exact: true, frames: 49});
  const cFramesGrow = instrumentState(sFramesGrow);
  const resFramesGrow = applyBulkFrames(sFramesGrow, indices, 65, 22);
  assert.equal(resFramesGrow.changed, true);
  assert.equal(cFramesGrow.resolveOverlaps, 1, `applyBulkFrames should run resolveOverlaps once, ran ${cFramesGrow.resolveOverlaps} times`);
  assert.equal(cFramesGrow.normalize, 1, `applyBulkFrames should run normalize once, ran ${cFramesGrow.normalize} times`);

  // Shrinking frames across both tracks: resolveOverlaps === 0, normalize === 1
  const sFramesShrink = makeTwoTrackBulkState(count, {exact: true, frames: 65});
  const cFramesShrink = instrumentState(sFramesShrink);
  const resFramesShrink = applyBulkFrames(sFramesShrink, indices, 39, 22);
  assert.equal(resFramesShrink.changed, true);
  assert.equal(cFramesShrink.resolveOverlaps, 0, `shrinking applyBulkFrames should not run resolveOverlaps, ran ${cFramesShrink.resolveOverlaps} times`);
  assert.equal(cFramesShrink.normalize, 1, `shrinking applyBulkFrames should run normalize once, ran ${cFramesShrink.normalize} times`);

  // Toggling exact true -> false (grows clips on both tracks): resolveOverlaps === 1, normalize === 1
  const sExactOff = makeTwoTrackBulkState(count, {exact: true, frames: 49});
  const cExactOff = instrumentState(sExactOff);
  const resExactOff = applyBulkExact(sExactOff, indices, false, 22);
  assert.equal(resExactOff.changed, true);
  assert.equal(cExactOff.resolveOverlaps, 1, `applyBulkExact should run resolveOverlaps once, ran ${cExactOff.resolveOverlaps} times`);
  assert.equal(cExactOff.normalize, 1, `applyBulkExact should run normalize once, ran ${cExactOff.normalize} times`);

  // Verify summarizeBulkSelection does not scan state.boxes quadratically
  const countBoxReads = (n) => {
    const s = makeTwoTrackBulkState(n, {exact: true, frames: 49});
    const allIdx = Array.from({length: n}, (_, i) => i);
    let boxReads = 0;
    s.boxes = new Proxy(s.boxes, {
      get(target, prop, receiver) {
        if (typeof prop === 'string' && /^\d+$/.test(prop)) boxReads += 1;
        return Reflect.get(target, prop, receiver);
      },
    });
    const summary = summarizeBulkSelection(s, allIdx);
    assert.equal(summary.count, n);
    assert.equal(summary.joinEligible.length, n - 2);
    assert.equal(summary.continueEligible.length, n - 2);
    assert.deepEqual(summary.frames, {mixed: false, value: 49});
    return boxReads;
  };
  const reads50 = countBoxReads(50);
  const reads200 = countBoxReads(200);
  const readRatio = reads200 / reads50;
  // 4x more clips: linear grows ~4x, quadratic would grow ~16x
  assert.ok(readRatio < 6, `summarizeBulkSelection box reads 50->200 should scale linearly, got ${readRatio.toFixed(2)}x (${reads50} -> ${reads200})`);
  assert.ok(reads200 < 50 * 200, `summarizeBulkSelection should stay O(N) box reads, got ${reads200} for N=200`);
});

test('applyBulkFrames and applyBulkExact stay under 50ms at 300 clips with near-linear scaling', () => {
  const measureMedian = (makeArg, fn, runs = 5) => {
    for (let w = 0; w < 2; w++) fn(makeArg());
    const times = [];
    for (let r = 0; r < runs; r++) {
      const arg = makeArg();
      const t0 = performance.now();
      fn(arg);
      times.push(performance.now() - t0);
    }
    times.sort((a, b) => a - b);
    return times[Math.floor(times.length / 2)];
  };

  const idx50 = Array.from({length: 50}, (_, i) => i);
  const idx300 = Array.from({length: 300}, (_, i) => i);

  const frames50 = measureMedian(() => makeTwoTrackBulkState(50, {exact: true, frames: 49}), (s) => applyBulkFrames(s, idx50, 65, 22));
  const frames300 = measureMedian(() => makeTwoTrackBulkState(300, {exact: true, frames: 49}), (s) => applyBulkFrames(s, idx300, 65, 22));
  assert.ok(frames300 < 50, `applyBulkFrames at 300 clips should be under 50ms, got ${frames300.toFixed(2)}ms`);
  assert.ok(frames300 / Math.max(frames50, 0.25) < 25, `applyBulkFrames scaling 50->300 should be near-linear (${frames50.toFixed(2)}ms -> ${frames300.toFixed(2)}ms)`);

  const exact50 = measureMedian(() => makeTwoTrackBulkState(50, {exact: true, frames: 49}), (s) => applyBulkExact(s, idx50, false, 22));
  const exact300 = measureMedian(() => makeTwoTrackBulkState(300, {exact: true, frames: 49}), (s) => applyBulkExact(s, idx300, false, 22));
  assert.ok(exact300 < 50, `applyBulkExact at 300 clips should be under 50ms, got ${exact300.toFixed(2)}ms`);
  assert.ok(exact300 / Math.max(exact50, 0.25) < 25, `applyBulkExact scaling 50->300 should be near-linear (${exact50.toFixed(2)}ms -> ${exact300.toFixed(2)}ms)`);
});

test('setFrames and resolveOverlaps with caller-supplied trackIndex reconcile overlap switches against fresh spans when moved.length === 0', () => {
  const makeCrossTrackState = (aFrames, swAt) => ({
    fps: 24,
    tracks: [
      {id: 'v1', type: 'video', name: 'V1'},
      {id: 'v2', type: 'video', name: 'V2'},
    ],
    boxes: [
      {id: 'a', track: 'v1', start: 0, frames: aFrames, exact: true, cut: true, prompt: 'A'},
      {id: 'b', track: 'v2', start: 20, frames: 100, exact: true, cut: true, prompt: 'B'},
    ],
    overlap_switches: [
      {id: 'sw1', from: 'a', to: 'b', at: swAt, fade: 4, sound: 'screen'},
    ],
  });
  const dur = (state) => (_, i, idx) => model.visibleFrames(state, i, idx);

  // 1. model.setFrames(..., { trackIndex }) growing clip with moved.length === 0:
  //    must not clamp a switch that is valid under the grown span.
  const sGrowSetFrames = makeCrossTrackState(56, 75);
  const staleGrowTi1 = tracks.buildIndex(sGrowSetFrames, dur(sGrowSetFrames));
  assert.equal(staleGrowTi1.placementById.get('a').end, 56);
  model.setFrames(sGrowSetFrames, 0, 90, 22, {trackIndex: staleGrowTi1});
  assert.equal(sGrowSetFrames.boxes[0].frames, 90);
  assert.equal(sGrowSetFrames.overlap_switches.length, 1);
  assert.equal(sGrowSetFrames.overlap_switches[0].at, 75);
  assert.equal(sGrowSetFrames.overlap_switches[0].fade, 4);
  assert.doesNotThrow(() => tracks.validate(sGrowSetFrames, dur(sGrowSetFrames)));

  // 2. tracks.resolveOverlaps(..., { trackIndex }) growing clip with moved.length === 0:
  //    must preserve valid switch at 75 instead of clamping against stale end 56.
  const sGrowResolve = makeCrossTrackState(56, 75);
  const staleGrowTi2 = tracks.buildIndex(sGrowResolve, dur(sGrowResolve));
  sGrowResolve.boxes[0].frames = 90;
  const movedGrow = tracks.resolveOverlaps(sGrowResolve, {
    trackId: 'v1',
    duration: dur(sGrowResolve),
    trackIndex: staleGrowTi2,
  });
  assert.equal(movedGrow.length, 0);
  assert.equal(sGrowResolve.overlap_switches.length, 1);
  assert.equal(sGrowResolve.overlap_switches[0].at, 75);
  assert.equal(sGrowResolve.overlap_switches[0].fade, 4);
  assert.doesNotThrow(() => tracks.validate(sGrowResolve, dur(sGrowResolve)));

  // 3. tracks.resolveOverlaps(..., { trackIndex }) shrinking clip with moved.length === 0:
  //    must clamp out-of-range switch against fresh shrunk span [20, 56) so validate() passes.
  const sShrinkResolve = makeCrossTrackState(100, 80);
  const staleShrinkTi = tracks.buildIndex(sShrinkResolve, dur(sShrinkResolve));
  assert.equal(staleShrinkTi.placementById.get('a').end, 100);
  sShrinkResolve.boxes[0].frames = 56;
  const movedShrink = tracks.resolveOverlaps(sShrinkResolve, {
    trackId: 'v1',
    duration: dur(sShrinkResolve),
    trackIndex: staleShrinkTi,
  });
  assert.equal(movedShrink.length, 0);
  assert.equal(sShrinkResolve.overlap_switches.length, 1);
  assert.ok(
    sShrinkResolve.overlap_switches[0].at <= 54,
    `expected switch at to be clamped <= 54 for shrunk overlap [20, 56), got ${sShrinkResolve.overlap_switches[0].at}`,
  );
  assert.doesNotThrow(() => tracks.validate(sShrinkResolve, dur(sShrinkResolve)));
});

test('withoutDisabledRefs, assemblePrompt, and describeBox preserve exact outputs with and without renderIndex across overlaps, audio clips, disabled refs, video_audio, and layers', () => {
  // 1. Direct withoutDisabledRefs fast-path checks
  const disabledState = {disabled_refs: ['image3', 'audio2', 'video1']};
  assert.equal(model.withoutDisabledRefs('', disabledState), '');
  assert.equal(model.withoutDisabledRefs('Plain text with no mentions.', disabledState), 'Plain text with no mentions.');
  assert.equal(
    model.withoutDisabledRefs('Show @image1, @image3, @audio1, @audio2, @video_audio1, @video2.', disabledState),
    'Show @image1, the described subject, @audio1, the described sound, the described sound, @video2.',
  );

  // 2. Multi-track state with same-track overlaps, active/inactive audio clips, disabled refs in state.prompt & box.prompt,
  //    video_audio -> video mapping, and layered clips.
  const state = model.parseState(JSON.stringify({
    version: 1,
    prompt: 'Shared mood with @image3 and @audio2.',
    disabled_refs: ['image3'],
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
    ],
    audio_clips: [
      {slot: 'audio1', file: {filename: 'a1.wav', subfolder: '', type: 'input'}, start: 0, source_start: 0, duration: 3, source_duration: 3},
      {slot: 'audio2', file: {filename: 'a2.wav', subfolder: '', type: 'input'}, start: 6, source_start: 0, duration: 3, source_duration: 3},
      {slot: 'audio3', file: {filename: 'a3.wav', subfolder: '', type: 'input'}, start: 0, source_start: 0, duration: 10, source_duration: 10},
    ],
    boxes: [
      {
        id: 'b1', track: 'v1', start: 0, frames: 73, exact: true, cut: true,
        prompt: 'Shot with @video2, @video_audio1, @video1, @video_audio2, @audio1, @image1.',
      },
      {
        // Overlaps b1 on v1 by 23 frames
        id: 'b2', track: 'v1', start: 50, frames: 68, exact: true, cut: false,
        prompt: 'Plain box prompt without any mentions.',
      },
      {
        // Adjacent to b2 on v1 (50 + 68 = 118) with layers
        id: 'b3', track: 'v1', start: 118, frames: 68, exact: true, cut: false,
        prompt: 'Main layer @image1 @audio2.',
        layers: [
          {id: 'b3_l1', seed: 42, prompt: 'Alt layer @image2 @video_audio1.', first: '', last: '', previews: [], memory: 'off'},
          {id: 'b3_l2', seed: 43, prompt: '', first: '', last: '', previews: [], memory: 'off'},
        ],
        switch: {cuts: [{at: 24, to: 'b3_l1'}, {at: 48, to: 'b3'}], fade: 4, sound: 'screen'},
      },
      {
        id: 'b4', track: 'v2', start: 0, frames: 73, exact: true, cut: true,
        prompt: 'V2 clip 1 with @audio3 and @image2.',
      },
      {
        // Overlaps b4 on v2 by 13 frames
        id: 'b5', track: 'v2', start: 60, frames: 68, exact: true, cut: true,
        prompt: 'V2 clip 2 with @video_audio1.',
      },
    ],
  }));

  const connected = {
    images: new Set(['image1', 'image2', 'image3']),
    audios: new Set(['audio1', 'audio2', 'audio3']),
    videos: new Set(['video1', 'video2']),
    video_audios: new Set(['video_audio1', 'video_audio2']),
    problems: new Map(),
    conflicts: new Map(),
  };

  const renderIndex = model.buildAudioIndex(state);
  assert.equal(renderIndex.trackOverlapsByBoxId, null);

  for (let i = 0; i < state.boxes.length; i++) {
    assert.equal(model.assemblePrompt(state, i, renderIndex), model.assemblePrompt(state, i));
    const indexed = model.describeBox(state, i, connected, 39, renderIndex);
    const direct = model.describeBox(state, i, connected, 39);
    assert.deepEqual(indexed, direct);
  }

  // Verify shared prompt with @image3 and inactive @audio2 was rewritten on box 0 (b1 at t=0..3s)
  const b1Prompt = model.assemblePrompt(state, 0, renderIndex);
  assert.ok(b1Prompt.includes('the described subject'), 'disabled @image3 in shared prompt should be rewritten');
  assert.ok(b1Prompt.includes('the described sound'), 'inactive @audio2 in shared prompt should be rewritten');

  // Verify overlap index map was populated lazily and reports exact overlap blockers
  assert.ok(renderIndex.trackOverlapsByBoxId instanceof Map);
  assert.ok(renderIndex.trackOverlapsByBoxId.has('b1'));
  assert.ok(renderIndex.trackOverlapsByBoxId.has('b2'));
  assert.ok(!renderIndex.trackOverlapsByBoxId.has('b3'));
  assert.ok(renderIndex.trackOverlapsByBoxId.has('b4'));
  assert.ok(renderIndex.trackOverlapsByBoxId.has('b5'));

  // Verify no-@ fast-path in assemblePrompt when neither state.prompt nor box.prompt contains '@'
  const noAtState = structuredClone(state);
  noAtState.prompt = 'Warm cinematic light.';
  const noAtRi = model.buildAudioIndex(noAtState);
  assert.equal(model.assemblePrompt(noAtState, 1, noAtRi), model.assemblePrompt(noAtState, 1));
  assert.equal(model.assemblePrompt(noAtState, 1, noAtRi), 'Warm cinematic light.\n\nPlain box prompt without any mentions.');

  // Verify video_audioN -> videoN deduplication order matches exactly
  const b1Desc = model.describeBox(state, 0, connected, 39, renderIndex);
  assert.deepEqual(
    b1Desc.tags.filter((t) => t.name.startsWith('video')).map((t) => t.name),
    ['video1', 'video2', 'video_audio1', 'video_audio2'],
  );

  // 3. Verify TimelineEditor.describe, pickedInfo, and mentionInfo with and without explicit renderIndex
  const fakeEditor = Object.create(TimelineEditor.prototype);
  fakeEditor.state = state;
  fakeEditor.selected = 2; // b3 (has layers)
  fakeEditor.picked = null;
  fakeEditor.host = {
    context: () => 39,
    connected: () => ({
      images: [{name: 'image1'}, {name: 'image2'}, {name: 'image3'}],
      audios: [{name: 'audio1'}, {name: 'audio2'}, {name: 'audio3'}],
      videos: [{name: 'video1'}, {name: 'video2'}],
      video_audios: [{name: 'video_audio1'}, {name: 'video_audio2'}],
    }),
  };
  assert.deepEqual(
    fakeEditor.describe(2, connected, 39, renderIndex),
    fakeEditor.describe(2, connected, 39),
  );
  // Picked layer info matches with and without renderIndex
  fakeEditor.picked = 'b3_l1';
  assert.deepEqual(
    fakeEditor.pickedInfo(connected, 39, renderIndex),
    fakeEditor.pickedInfo(connected, 39),
  );
  fakeEditor.picked = null;
  // mentionInfo matches with and without explicit renderIndex
  assert.deepEqual(
    fakeEditor.mentionInfo('image1', renderIndex),
    fakeEditor.mentionInfo('image1'),
  );

  // 4. Verify cast-style validation sharing one renderIndex across `now` and `trial` (prompt-only mutation)
  const trial = structuredClone(state);
  trial.boxes[0].prompt = 'Updated cast prompt with @image1 and @image2.';
  const castTi = tracks.buildIndex(state);
  const castRi = model.buildAudioIndex(state, castTi);
  assert.deepEqual(
    model.describeBox(state, 0, connected, 39, castRi).problems,
    model.describeBox(state, 0, connected, 39).problems,
  );
  assert.deepEqual(
    model.describeBox(trial, 0, connected, 39, castRi).problems,
    model.describeBox(trial, 0, connected, 39).problems,
  );
});

test('TimelineEditor.describe and pickedInfo preserve alternate-video parity with box-locked audio when base renderIndex is passed', () => {
  // Two 30-frame clips (first cut, second continuation) where layerView synthesizes a cut/exact clip
  // with different effective duration (34 frames vs 30 frames), so a box-locked audio1 window at
  // offset 1.3s / duration 0.6s is active in layerView but dropped in baseState's renderIndex.
  const baseState = model.parseState(JSON.stringify({
    version: 1,
    audio_clips: [{
      slot: 'audio1',
      file: {filename: 'a1.wav', subfolder: '', type: 'input'},
      start: 0,
      source_start: 0,
      duration: 3,
      source_duration: 3,
      box_windows: {by_box: {b2: {offset: 1.3, duration: 0.6, source_start: 0}}},
    }],
    boxes: [
      {id: 'b1', frames: 30, cut: true, prompt: 'First clip'},
      {
        id: 'b2',
        frames: 30,
        cut: false,
        prompt: 'Second clip @audio1',
        layers: [{
          id: 'b2_alt',
          seed: 42,
          prompt: 'Alt video @audio1',
          first: '',
          last: '',
          previews: [],
          memory: 'off',
        }],
      },
    ],
  }));

  const unconnected = {
    images: new Set(),
    audios: new Set(),
    videos: new Set(),
    video_audios: new Set(),
    problems: new Map(),
    conflicts: new Map(),
  };
  const connectedWithAudio = {
    ...unconnected,
    audios: new Set(['audio1']),
  };

  const baseRi = model.buildAudioIndex(baseState);
  const fakeEditor = Object.create(TimelineEditor.prototype);
  fakeEditor.state = baseState;
  fakeEditor.selected = 1;
  fakeEditor.picked = 'b2_alt';
  fakeEditor.host = {
    context: () => 39,
    connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
  };

  // Unconnected audio1: alternate video must report missing-audio diagnostic and <Audio 1> tag
  // identically whether or not a base timeline renderIndex is passed.
  const pickedDirect = fakeEditor.pickedInfo(unconnected, 39);
  const pickedWithBaseRi = fakeEditor.pickedInfo(unconnected, 39, baseRi);
  assert.deepEqual(pickedWithBaseRi, pickedDirect);
  assert.ok(pickedWithBaseRi.problems.includes('@audio1 is not connected.'), 'pickedInfo must keep missing-audio diagnostic for alternate video');
  assert.ok(pickedWithBaseRi.tags.some((t) => t.name === 'audio1'), 'pickedInfo must keep audio1 prompt tag for alternate video');

  const descDirect = fakeEditor.describe(1, unconnected, 39);
  const descWithBaseRi = fakeEditor.describe(1, unconnected, 39, baseRi);
  assert.deepEqual(descWithBaseRi, descDirect);
  assert.ok(
    descWithBaseRi.problems.some((p) => p.includes('@audio1 is not connected.')),
    'describe must surface alternate video missing-audio diagnostic even with base renderIndex',
  );

  // Connected audio1: alternate video must still include audio1 tag with no missing-audio problem.
  const pickedConnectedDirect = fakeEditor.pickedInfo(connectedWithAudio, 39);
  const pickedConnectedWithBaseRi = fakeEditor.pickedInfo(connectedWithAudio, 39, baseRi);
  assert.deepEqual(pickedConnectedWithBaseRi, pickedConnectedDirect);
  assert.ok(pickedConnectedWithBaseRi.tags.some((t) => t.name === 'audio1'));
  assert.equal(pickedConnectedWithBaseRi.problems.length, 0);
});

test('describeBox x 100 with renderIndex stays fast on a 100-clip multi-track timeline with audio clips and overlaps', () => {
  const state = richState({withTracks: true, count: 100});
  const riWarm = model.buildAudioIndex(state);
  for (let w = 0; w < 2; w++) {
    for (let i = 0; i < state.boxes.length; i++) model.describeBox(state, i, CONNECTED, 39, riWarm);
  }
  const times = [];
  for (let r = 0; r < 7; r++) {
    const ri = model.buildAudioIndex(state);
    const t0 = performance.now();
    for (let i = 0; i < state.boxes.length; i++) model.describeBox(state, i, CONNECTED, 39, ri);
    times.push(performance.now() - t0);
  }
  times.sort((a, b) => a - b);
  const medianMs = times[Math.floor(times.length / 2)];
  assert.ok(medianMs < 15, `describeBox x 100 with renderIndex should stay well under 15ms, got ${medianMs.toFixed(2)}ms`);
});

test('indexAudioParts + outputWindows matches unindexed outputWindows across unmapped, unsorted/duplicate, reversed/retimed, box_locked, and through_bridges cases', () => {
  const parts = [
    {frames: 0, coverage: []},
    {frames: 12, coverage: [], inserted: false},
    {frames: 96, coverage: [{box: 'a', first: 0, frames: 96}]},
    {frames: 12, coverage: []},
    {frames: 48, coverage: [{box: 'b', first: 0, frames: 48}]},
    {frames: 48, coverage: [{box: 'b', first: 48, frames: 48}]},
    {frames: 12, coverage: []},
    {frames: 96, coverage: [{box: 'rev', first: 0, frames: 96, speed: 1.0, reverse: true, source_start: 0, source_end: 96, visible_frames: 96}]},
    {frames: 0, coverage: []},
    {frames: 96, coverage: [{box: 'c', first: 0, frames: 96}]},
  ];
  const partsIndex = indexAudioParts(parts);

  // Unmapped clips across edge cases: normal, crossing bridges, non-inserted gap, negative start, zero duration, past end
  const unmappedClips = [
    {slot: 'audio1', start: 0, source_start: 0, duration: 15},
    {slot: 'audio1', start: 0.25, source_start: 1.5, duration: 8},
    {slot: 'audio1', start: 4.5, source_start: 2, duration: 5},
    {slot: 'audio1', start: -1, source_start: 0, duration: 3},
    {slot: 'audio1', start: -5, source_start: 0, duration: 2},
    {slot: 'audio1', start: 0, source_start: 0, duration: 0},
    {slot: 'audio1', start: 50, source_start: 0, duration: 4},
  ];
  for (const clip of unmappedClips) {
    const wins = [{box: null, offset: 0, start: clip.start, source_start: clip.source_start, duration: clip.duration}];
    assert.deepEqual(
      outputWindows(clip, wins, parts, partsIndex),
      outputWindows(clip, wins, parts),
    );
  }

  // Duplicate and unsorted box windows + through_bridges with 1e-9 boundaries
  const unsortedWindows = [
    {box: 'c', offset: 0, source_start: 14, duration: 4},
    {box: 'b', offset: 2, source_start: 12, duration: 2 - 5e-10},
    {box: 'a', offset: 0, source_start: 0, duration: 4 - 5e-10},
    {box: 'b', offset: 4e-10, source_start: 4.5, duration: 2},
    {box: 'b', offset: 0, source_start: 99, duration: 1},
  ];
  for (const clip of [
    {slot: 'audio1', start: 0, source_start: 0, duration: 15, through_bridges: true},
    {slot: 'audio1', start: 0, source_start: 0, duration: 15, box_locked: true},
    {slot: 'audio1', start: 0, source_start: 0, duration: 15, box_windows: {version: 1, by_box: {}}},
  ]) {
    assert.deepEqual(
      outputWindows(clip, unsortedWindows, parts, partsIndex),
      outputWindows(clip, unsortedWindows, parts),
    );
  }

  // Single-box locked reversed clip
  const revClip = {
    slot: 'audio1',
    start: 0,
    source_start: 0,
    duration: 4,
    box_windows: {
      version: 1,
      source: {source: 'audio1'},
      placement: {start: 0, source_start: 0, duration: 4},
      by_box: {rev: {offset: 0.5, source_start: 10.0, duration: 1.5}},
    },
  };
  const revWins = [{box: 'rev', offset: 0.5, start: 0.5, source_start: 10.0, duration: 1.5}];
  assert.deepEqual(
    outputWindows(revClip, revWins, parts, partsIndex),
    outputWindows(revClip, revWins, parts),
  );
});

test('tracks.visibleClipAt and tracks.isBridgeOccluded with visibleSpans match unindexed results and avoid per-bridge allocations', () => {
  const baseState = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
    ],
    boxes: [
      {id: 'A', track: 'v1', start: 0, frames: 48, exact: true, cut: true, prompt: 'A', seed: 1},
      {id: 'B', track: 'v1', start: 48, frames: 72, exact: true, cut: true, prompt: 'B', seed: 2},
      {id: 'D', track: 'v1', start: 144, frames: 48, exact: true, cut: true, prompt: 'D', seed: 4},
      {id: 'E', track: 'v1', start: 192, frames: 48, exact: true, cut: true, prompt: 'E', seed: 5},
      {id: 'C', track: 'v2', start: 24, frames: 48, exact: true, cut: true, prompt: 'C', seed: 3},
      {id: 'F', track: 'v2', start: 168, frames: 48, exact: true, cut: true, prompt: 'F', seed: 6, disabled: true},
    ],
    bridges: [
      {before: 'B', frames: 12},
      {before: 'E', frames: 12},
    ],
  }));

  const variants = [
    baseState,
    // overlap_switch holding B visible across cut=48 even when C starts at 48
    (() => {
      const s = structuredClone(baseState);
      s.boxes.find(b => b.id === 'C').start = 48;
      s.overlap_switches = [{id: 'sw1', from: 'B', to: 'C', at: 72, fade: 0, sound: 'screen'}];
      return s;
    })(),
    // cutaway ending exactly at cut=48
    (() => {
      const s = structuredClone(baseState);
      s.boxes.find(b => b.id === 'C').start = 0;
      return s;
    })(),
  ];

  const probeFrames = [-5, -1, NaN, 0, 23, 24, 47, 48, 71, 72, 119, 120, 130, 143, 144, 168, 191, 192, 239, 240, 300];
  for (const state of variants) {
    const idxNoSpans = tracks.buildIndex(state);
    const idxWithSpans = tracks.buildIndex(state);
    idxWithSpans.visibleSpans = tracks.visibleSpans(state, idxWithSpans);

    for (const frame of probeFrames) {
      const expected = tracks.visibleClipAt(state, frame);
      assert.equal(tracks.visibleClipAt(state, frame, idxNoSpans), expected, `lazy-cached visibleClipAt mismatch at frame ${frame}`);
      assert.equal(tracks.visibleClipAt(state, frame, idxWithSpans), expected, `visibleSpans visibleClipAt mismatch at frame ${frame}`);
    }
    assert.ok(idxNoSpans.disabledIds instanceof Set, 'lazy cache should populate disabledIds on trackIndex');
    assert.ok(idxNoSpans.priority instanceof Map, 'lazy cache should populate priority on trackIndex');

    for (const boxId of ['A', 'B', 'C', 'D', 'E', 'F', 'missing']) {
      const expected = tracks.isBridgeOccluded(state, boxId);
      assert.equal(tracks.isBridgeOccluded(state, boxId, idxNoSpans), expected, `lazy-cached isBridgeOccluded mismatch for ${boxId}`);
      assert.equal(tracks.isBridgeOccluded(state, boxId, idxWithSpans), expected, `visibleSpans isBridgeOccluded mismatch for ${boxId}`);
    }

    // Verify zero state scans / Set / Map allocations when visibleSpans is present on trackIndex
    const guardedState = new Proxy(state, {
      get(_target, prop) {
        throw new Error(`isBridgeOccluded with visibleSpans should not read state.${String(prop)}`);
      },
    });
    for (const boxId of ['A', 'B', 'E', 'missing']) {
      assert.equal(
        tracks.isBridgeOccluded(guardedState, boxId, idxWithSpans),
        tracks.isBridgeOccluded(state, boxId),
      );
    }
  }
});

test('snapshotClipPlacements matches unindexed placement calculations and scales near-linearly with reconcileMarkers from 100 to 400 multi-track clips', () => {
  const makeMarkerBenchState = (clipCount, markerCount = clipCount) => {
    const boxes = [];
    let cursor = 0;
    for (let i = 0; i < clipCount; i++) {
      const track = i % 3 === 2 ? 'v2' : 'v1';
      const cut = i === 0;
      const frames = cut ? 39 : 34;
      const start = track === 'v1' ? cursor : Math.max(0, cursor - 20);
      if (track === 'v1') cursor += frames + (i % 10 === 0 ? 6 : 0);
      boxes.push({
        id: `b${i + 1}`,
        track,
        start,
        frames,
        cut,
        prompt: 'Shot',
        seed: i + 1,
        first: '',
        last: '',
        ...(i % 7 === 0 ? { trim_in: 3, trim_out: frames - 3 } : {}),
      });
    }
    const total = cursor;
    const markers = [];
    for (let m = 0; m < markerCount; m++) {
      markers.push({
        id: `m${m + 1}`,
        frame: Math.floor((m * total) / Math.max(1, markerCount)),
        label: `M${m + 1}`,
        color: '#f0b84a',
      });
    }
    return model.parseState(JSON.stringify({
      version: 1,
      prompt: 'Marker bench',
      tracks: [
        { id: 'v1', type: 'video', name: 'Video 1' },
        { id: 'v2', type: 'video', name: 'Video 2' },
      ],
      boxes,
      markers,
    }));
  };

  // Parity check: indexed snapshotClipPlacements matches unindexed reference on multi-track and linear states
  for (const state of [makeMarkerBenchState(30, 30), richState({ withTracks: false, count: 20 })]) {
    const snap = model.snapshotClipPlacements(state);
    const dur = (_, i) => model.visibleFrames(state, i);
    const rawRef = tracks.placements(state, dur);
    assert.equal(snap.placements.length, rawRef.length);
    for (let i = 0; i < rawRef.length; i++) {
      assert.equal(snap.placements[i].id, rawRef[i].id);
      assert.equal(snap.placements[i].start, rawRef[i].start);
      assert.equal(snap.placements[i].end, rawRef[i].end);
      assert.equal(snap.placements[i].rendered, model.renderedFrames(state, i));
      assert.equal(snap.byId.get(rawRef[i].id), snap.placements[i]);
    }
    assert.equal(snap.isTracks, tracks.enabled(state));
    if (snap.isTracks) {
      assert.deepEqual(snap.visibleSpans, tracks.visibleSpans(state, dur));
    } else {
      assert.equal(snap.visibleSpans, null);
    }
    assert.equal(snap.total, tracks.durationFrames(state, dur));
  }

  // Ripple-off short-circuit check: captureMarkersBefore skips snapshotClipPlacements (avoids both visibleSpans passes)
  const countOverlapSwitchReads = (rippleEnabled) => {
    const s = makeMarkerBenchState(40, 20);
    model.setMarkerRipple(s, rippleEnabled);
    let reads = 0;
    Object.defineProperty(s, 'overlap_switches', {
      configurable: true,
      get() {
        reads += 1;
        return undefined;
      },
    });
    model.removeBox(s, 10, 39);
    return reads;
  };
  const readsRippleOff = countOverlapSwitchReads(false);
  const readsRippleOn = countOverlapSwitchReads(true);
  assert.ok(
    readsRippleOn >= readsRippleOff + 2,
    `ripple-off removeBox must skip both snapshotClipPlacements/visibleSpans passes (off=${readsRippleOff}, on=${readsRippleOn})`,
  );

  // Scaling benchmark across 100, 200, and 400 multi-track clips
  const states = {
    100: makeMarkerBenchState(100, 100),
    200: makeMarkerBenchState(200, 200),
    400: makeMarkerBenchState(400, 400),
  };
  for (const s of Object.values(states)) {
    for (let w = 0; w < 5; w++) {
      const b = model.snapshotClipPlacements(s);
      model.reconcileMarkers(s, b);
    }
  }
  const measureMedian = (s, runs = 15) => {
    const times = [];
    for (let r = 0; r < runs; r++) {
      const t0 = performance.now();
      const b = model.snapshotClipPlacements(s);
      model.reconcileMarkers(s, b);
      times.push(performance.now() - t0);
    }
    times.sort((a, b) => a - b);
    return times[Math.floor(times.length / 2)];
  };

  const t100 = measureMedian(states[100]);
  const t200 = measureMedian(states[200]);
  const t400 = measureMedian(states[400]);
  const ratio = t400 / Math.max(t100, 0.1);
  // 4x clip & marker count: quadratic would grow ~16x; indexed + binary search stays near-linear (< 10x) and well below 8.753ms baseline
  assert.ok(ratio < 10, `snapshot+reconcile scaling 100->400 should be sub-quadratic, got ${ratio.toFixed(2)}x (${t100.toFixed(3)}ms -> ${t200.toFixed(3)}ms -> ${t400.toFixed(3)}ms)`);
  assert.ok(t400 < 8.753, `400-clip snapshot+reconcile should beat 8.753ms baseline, got ${t400.toFixed(3)}ms`);
});


