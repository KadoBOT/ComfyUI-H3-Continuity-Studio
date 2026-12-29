import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom} from './fake_dom.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as shotPreview from '../../web/h3c_shot_preview.mjs';
import {overlapPairs, visibleSpans} from '../../web/h3c_track_editor.mjs';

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

  // Prompt tab is active by default: selecting a clip passes {active: false}
  editor.setTab('prompt');
  openCalls.length = 0;
  editor.select(1);
  assert.equal(openCalls.length, 1);
  assert.equal(openCalls[0].boxId, 'b2');
  assert.equal(openCalls[0].options?.active, false);
  assert.equal(tabActivated, 0);

  // Switching to still tab invokes onTabActivated once; redundant setTab('still') does not re-trigger
  editor.setTab('still');
  assert.equal(tabActivated, 1);
  editor.setTab('still');
  assert.equal(tabActivated, 1);

  // Clicking a filmstrip target calls frameImages.open ONCE (no double open from renderPanel)
  openCalls.length = 0;
  const filmstripButtons = editor.stripEl.children;
  assert.ok(filmstripButtons.length >= 2);
  filmstripButtons[1].click();
  assert.equal(openCalls.length, 1, 'filmstrip target click must not double-call frameImages.open');
  assert.equal(openCalls[0].options?.active, true);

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

