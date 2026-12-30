import test from 'node:test';
import assert from 'node:assert/strict';

import * as model from '../../web/h3c_timeline_model.mjs?v=11baa95580bd';
import * as tracks from '../../web/h3c_tracks.mjs?v=0ff9eca5fb74';
import * as cast from '../../web/h3c_cast.mjs?v=ddcddb90c1ed';

test('castSources includes scheduled props with pin or earlier appearance unless active picture is mentioned', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    bible: {
      entities: [
        {
          id: 'e1', kind: 'prop', name: 'Brass Compass',
          pictures: ['image1'], description: 'An antique brass compass',
          looks: [],
          pins: [{box: 'a', frame: 14}],
        },
        {
          id: 'e2', kind: 'prop', name: 'Lantern',
          pictures: [], description: 'A rusted storm lantern',
          looks: [],
        },
      ],
    },
    boxes: [
      {
        id: 'a', frames: 48, exact: true, seed: 1,
        prompt: 'Opening table with compass and lantern.',
        schedule: {entities: ['e1', 'e2'], place: null},
      },
      {
        id: 'b', frames: 48, exact: true, seed: 2, cut: true, memory: 'cast',
        prompt: 'Close-up on the table. <d>Hello.</d>',
        cast: {'<Subject 1>': 'e1'},
        schedule: {entities: ['e1', 'e2'], place: null},
      },
      {
        id: 'c', frames: 48, exact: true, seed: 3, cut: true, memory: 'cast',
        prompt: 'Holding @image1 near the lantern. <d>Look.</d>',
        schedule: {entities: ['e1', 'e2'], place: null},
      },
    ],
  }));

  const ri = model.buildAudioIndex(state);
  const winsB = model.memorySources(state, 1);
  assert.deepEqual(winsB, model.memorySources(state, 1, ri));
  assert.deepEqual(winsB.slice(0, 2), [
    {box: 'a', frame: 14, label: 'showing <Subject 1>'},
    {box: 'a', frame: 43, label: 'showing Lantern'},
  ]);

  const winsC = model.memorySources(state, 2);
  assert.deepEqual(winsC, model.memorySources(state, 2, ri));
  assert.ok(!winsC.some((w) => w.label === 'showing Brass Compass'));
  assert.ok(winsC.some((w) => w.box === 'a' && w.frame === 43 && w.label === 'showing Lantern'));
});

test('castSources prioritizes scheduled characters over props within MAX_WINDOWS budget', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    prompt: '',
    bible: {
      entities: [
        {id: 'e1', kind: 'prop', name: 'Compass', pictures: [], description: 'Compass', looks: [], pins: [{box: 'a', frame: 5}]},
        {id: 'e2', kind: 'prop', name: 'Lantern', pictures: [], description: 'Lantern', looks: [], pins: [{box: 'a', frame: 10}]},
        {id: 'e3', kind: 'character', name: 'Mara', pictures: [], description: 'Mara', looks: [], pins: [{box: 'a', frame: 15}]},
        {id: 'e4', kind: 'character', name: 'Jon', pictures: [], description: 'Jon', looks: [], pins: [{box: 'a', frame: 20}]},
      ],
    },
    boxes: [
      {
        id: 'a', frames: 48, exact: true, seed: 1, prompt: 'Scene setup.',
        schedule: {entities: ['e1', 'e2', 'e3', 'e4'], place: null},
      },
      {
        id: 'b', frames: 48, exact: true, seed: 2, cut: true, new_scene: true, memory: 'cast',
        prompt: 'Cut to everyone.',
        schedule: {entities: ['e1', 'e2', 'e3', 'e4'], place: null},
      },
    ],
  }));

  const ri = model.buildAudioIndex(state);
  const expected = [
    {box: 'a', frame: 15, label: 'showing Mara'},
    {box: 'a', frame: 20, label: 'showing Jon'},
    {box: 'a', frame: 5, label: 'showing Compass'},
  ];
  assert.deepEqual(model.memorySources(state, 1), expected);
  assert.deepEqual(model.memorySources(state, 1, ri), expected);
});

test('multi-track lookAt, picturesAt, stripCells, and castSources isolate Track 1 and Track 2', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: [tracks.FEATURE],
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
    ],
    prompt: '',
    bible: {
      entities: [
        {
          id: 'e1', kind: 'character', name: 'Mara',
          pictures: ['image1'], description: 'Mara in a blue coat',
          looks: [
            {from: 'v2_a', description: 'Mara in a green dress', pictures: ['image2']},
            {from: 'v1_b', description: 'Mara in a red coat', pictures: ['image3']},
          ],
          pins: [
            {box: 'v1_a', frame: 11},
            {box: 'v2_a', frame: 22},
          ],
        },
        {
          id: 'e2', kind: 'prop', name: 'Compass',
          pictures: ['image4'], description: 'Brass compass',
          looks: [
            {from: 'v2_a', description: 'Broken compass', pictures: ['image5']},
          ],
          pins: [
            {box: 'v1_a', frame: 7},
            {box: 'v2_a', frame: 19},
          ],
        },
      ],
    },
    boxes: [
      {id: 'v2_a', track: 'v2', start: 0, frames: 48, exact: true, seed: 1, cut: true, prompt: 'Track 2 opening.', schedule: {entities: ['e1', 'e2'], place: null}},
      {id: 'v1_a', track: 'v1', start: 0, frames: 48, exact: true, seed: 2, cut: true, prompt: 'Track 1 opening.', schedule: {entities: ['e1', 'e2'], place: null}},
      {id: 'v1_mid', track: 'v1', start: 48, frames: 48, exact: true, seed: 3, cut: true, new_scene: true, memory: 'cast', prompt: 'Track 1 middle.', schedule: {entities: ['e1', 'e2'], place: null}},
      {id: 'v1_b', track: 'v1', start: 96, frames: 48, exact: true, seed: 4, cut: true, new_scene: true, memory: 'cast', prompt: 'Track 1 finale.', schedule: {entities: ['e1', 'e2'], place: null}},
      {id: 'v2_b', track: 'v2', start: 48, frames: 48, exact: true, seed: 5, cut: true, new_scene: true, memory: 'cast', prompt: 'Track 2 cut.', schedule: {entities: ['e1', 'e2'], place: null}},
    ],
  }));

  const ti = tracks.buildIndex(state);
  const ri = model.buildAudioIndex(state, ti);
  const [e1, e2] = state.bible.entities;

  // Track-scoped looks match Python story_bible.status: [1, 0, 0, 2, 1] and [1, 0, 0, 0, 1]
  assert.deepEqual(state.boxes.map((_, i) => model.lookAt(e1, state.boxes, i, null, ti)), [1, 0, 0, 2, 1]);
  assert.deepEqual(state.boxes.map((_, i) => model.lookAt(e2, state.boxes, i, null, ti)), [1, 0, 0, 0, 1]);

  // Track-scoped picturesAt
  assert.deepEqual(cast.picturesAt(e1, state.boxes, 2, ti), ['image1']);
  assert.deepEqual(cast.picturesAt(e1, state.boxes, 3, ti), ['image3']);
  assert.deepEqual(cast.picturesAt(e1, state.boxes, 4, ti), ['image2']);

  // Track-scoped stripCells fallback (when view.in_force is absent)
  assert.deepEqual(cast.stripCells(e1, null, state.boxes, ti).map((c) => c.look), [1, 0, 0, 2, 1]);

  // Track-scoped Cast memory windows (both non-indexed and renderIndex paths)
  const v1Expected = [
    {box: 'v1_a', frame: 11, label: 'showing Mara'},
    {box: 'v1_a', frame: 7, label: 'showing Compass'},
  ];
  assert.deepEqual(model.memorySources(state, 2), v1Expected);
  assert.deepEqual(model.memorySources(state, 2, ri), v1Expected);

  const v2Expected = [
    {box: 'v2_a', frame: 22, label: 'showing Mara'},
    {box: 'v2_a', frame: 19, label: 'showing Compass'},
  ];
  assert.deepEqual(model.memorySources(state, 4), v2Expected);
  assert.deepEqual(model.memorySources(state, 4, ri), v2Expected);
});

test('multi-track out-of-order array indices resolve strictly by chronological start', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: [tracks.FEATURE],
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
    ],
    prompt: '',
    bible: {
      entities: [
        {
          id: 'e1', kind: 'character', name: 'Mara',
          pictures: ['image1'], description: 'Mara default',
          looks: [
            {from: 'v1_early', description: 'Mara early look', pictures: ['image2']},
            {from: 'v1_mid', description: 'Mara mid look', pictures: ['image3']},
          ],
          pins: [
            {box: 'v1_early', frame: 9},
            {box: 'v1_mid', frame: 15},
            {box: 'v1_mid', frame: 21},
          ],
        },
        {
          id: 'e2', kind: 'prop', name: 'Key',
          pictures: [], description: 'Silver key',
          looks: [],
        },
        {
          id: 'e3', kind: 'place', name: 'Harbor',
          pictures: [], description: 'Foggy harbor',
          looks: [],
        },
      ],
    },
    boxes: [
      {id: 'v2_late', track: 'v2', start: 200, frames: 48, exact: true, seed: 1, cut: true, prompt: 'Track 2 later.', schedule: {entities: ['e1'], place: 'e3'}},
      {id: 'v1_late', track: 'v1', start: 96, frames: 48, exact: true, seed: 2, cut: true, memory: 'cast', prompt: 'Track 1 third. <d>Hi.</d>', schedule: {entities: ['e1', 'e2'], place: 'e3'}},
      {id: 'v1_mid', track: 'v1', start: 48, frames: 48, exact: true, seed: 3, cut: true, memory: 'cast', prompt: 'Track 1 second.', schedule: {entities: ['e1'], place: 'e3'}},
      {id: 'v1_early', track: 'v1', start: 0, frames: 48, exact: true, seed: 4, cut: true, memory: 'cast', prompt: 'Track 1 first.', schedule: {entities: ['e1', 'e2'], place: 'e3'}},
    ],
  }));

  const ti = tracks.buildIndex(state);
  const ri = model.buildAudioIndex(state, ti);
  const [e1] = state.bible.entities;

  assert.deepEqual(state.boxes.map((_, i) => model.lookAt(e1, state.boxes, i, null, ti)), [0, 2, 2, 1]);

  const expected = [
    {box: 'v1_mid', frame: 21, label: 'showing Mara'},
    {box: 'v1_early', frame: 43, label: 'showing Key'},
    {box: 'v1_mid', frame: 43, label: 'showing Harbor'},
  ];
  assert.deepEqual(model.memorySources(state, 1), expected);
  assert.deepEqual(model.memorySources(state, 1, ri), expected);
});

test('applyImageDescription scopes look picture propagation per track and chronological start', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['timeline-tracks-1'],
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
    ],
    pictures: [
      {slot: 'image1', file: 'base.png', title: 'Base'},
      {slot: 'image2', file: 'track2.png', title: 'Track 2'},
    ],
    bible: {
      entities: [
        {
          id: 'e1', kind: 'character', name: 'Mara',
          pictures: ['image1'], description: 'Mara base',
          looks: [
            {from: 'v2_look', description: 'Track 2 disguise', pictures: ['image2']},
            {from: 'v1_late', description: 'Track 1 later look', pictures: []},
          ],
        },
      ],
    },
    boxes: [
      {id: 'v2_look', track: 'v2', start: 0, frames: 48, exact: true, seed: 1, cut: true, prompt: 'Track 2.'},
      {id: 'v1_late', track: 'v1', start: 48, frames: 48, exact: true, seed: 2, cut: true, prompt: 'Track 1 late.'},
      {id: 'v1_early', track: 'v1', start: 0, frames: 48, exact: true, seed: 3, cut: true, prompt: 'Track 1 early.'},
    ],
  }));

  model.applyImageDescription(state, 'image2', {text: 'Red cloak'});
  const [mara] = state.bible.entities;
  assert.equal(mara.looks[0].description, 'Red cloak');
  // Track 1 look inherits Track 1 base picture (image1), NOT Track 2's image2.
  assert.equal(mara.looks[1].description, 'Track 1 later look');
});

test('removeBox migrates looks to the next chronological clip on the same track or drops them', () => {
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['timeline-tracks-1'],
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
    ],
    bible: {
      entities: [
        {
          id: 'e1', kind: 'character', name: 'Mara',
          pictures: [], description: 'Mara base',
          looks: [
            {from: 'v1_first', description: 'Look A', pictures: []},
            {from: 'v2_only', description: 'Look B', pictures: []},
          ],
        },
      ],
    },
    boxes: [
      {id: 'v1_first', track: 'v1', start: 0, frames: 48, exact: true, seed: 1, cut: true, prompt: 'V1 first.'},
      {id: 'v2_only', track: 'v2', start: 0, frames: 48, exact: true, seed: 2, cut: true, prompt: 'V2 only.'},
      {id: 'v1_second', track: 'v1', start: 96, frames: 48, exact: true, seed: 3, cut: true, prompt: 'V1 second.'},
    ],
  }));

  // Removing v1_first (index 0) must migrate Look A to v1_second (next on v1), NOT v2_only (flat index 1).
  model.removeBox(state, 0);
  assert.deepEqual(state.bible.entities[0].looks.map((l) => l.from), ['v1_second', 'v2_only']);

  // Removing v2_only (now index 0) has no later clip on v2, so Look B must be dropped rather than migrating to v1_second.
  model.removeBox(state, 0);
  assert.deepEqual(state.bible.entities[0].looks.map((l) => l.from), ['v1_second']);
});

