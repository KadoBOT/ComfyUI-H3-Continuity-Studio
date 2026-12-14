import test from 'node:test';
import assert from 'node:assert/strict';

import * as model from '../../web/h3c_timeline_model.mjs';

test('scene_tail on a silent cut remembers only the 5-frame tail, never whole replay', () => {
  const state = {
    prompt: '',
    boxes: [
      {id: 'b1', frames: 124, prompt: 'Walking.', cut: true, new_scene: true, memory: 'off'},
      {id: 'b2', frames: 110, prompt: 'Hands.', cut: true, new_scene: false, memory: 'scene_tail'},
    ],
  };
  assert.deepEqual(model.memorySources(state, 1), [
    {box: 'b1', frame: 119, label: 'the moment before this cut'},
  ]);
});

test('new_scene cut never replays the old scene full video or closing tail', () => {
  const sceneState = {
    prompt: '',
    boxes: [
      {id: 'b1', frames: 124, prompt: 'Hall.', cut: true, new_scene: true, memory: 'off'},
      {id: 'b2', frames: 124, prompt: 'Street.', cut: true, new_scene: true, memory: 'scene'},
    ],
  };
  assert.deepEqual(model.memorySources(sceneState, 1), []);

  const tailState = {
    prompt: '',
    boxes: [
      {id: 'b1', frames: 124, prompt: 'Hall.', cut: true, new_scene: true, memory: 'off'},
      {id: 'b2', frames: 124, prompt: 'Street.', cut: true, new_scene: true, memory: 'scene_tail'},
    ],
  };
  assert.deepEqual(model.memorySources(tailState, 1), []);

  const selectedState = {
    prompt: '',
    boxes: [
      {id: 'b1', frames: 124, prompt: 'Hall.', cut: true, new_scene: true, memory: 'off'},
      {id: 'b2', frames: 124, prompt: 'Street.', cut: true, new_scene: true, memory: 'selected',
        memories: [{box: 'b1', frame: 34, label: 'the blue scarf'}]},
    ],
  };
  assert.deepEqual(model.memorySources(selectedState, 1), [
    {box: 'b1', frame: 34, label: 'the blue scarf'},
  ]);

  const castState = {
    prompt: '',
    bible: {
      entities: [
        {id: 'e1', kind: 'character', name: 'Kira', pictures: [], description: 'Coat.', looks: []},
        {id: 'e2', kind: 'place', name: 'Hall', pictures: [], description: 'Marble.', looks: []},
        {id: 'e3', kind: 'place', name: 'Street', pictures: [], description: 'Rain.', looks: []},
      ],
    },
    boxes: [
      {id: 'b1', frames: 124, prompt: 'Kira in hall.', cut: true, new_scene: true, memory: 'off',
        schedule: {entities: ['e1'], place: 'e2'}, cast: {'<Subject 1>': 'e1'}},
      {id: 'b2', frames: 124, prompt: 'Kira on street.', cut: true, new_scene: true, memory: 'cast',
        schedule: {entities: ['e1'], place: 'e3'}, cast: {'<Subject 1>': 'e1'}},
    ],
  };
  assert.deepEqual(model.memorySources(castState, 1), [
    {box: 'b1', frame: 119, label: 'showing <Subject 1>'},
  ]);
});
