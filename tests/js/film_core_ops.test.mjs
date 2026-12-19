import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {coreOn, film, clip} from './film_core_helpers.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as videoLayers from '../../web/h3c_layers.mjs';

const LAYER = {id: 's1v1', seed: 5101, prompt: 'Close on her hands.', first: '', last: '', previews: [],
  memory: 'off', memories: [], dialogue: 'cues'};
const two = () => film([clip('a'), clip('b', {cut: true})]);

test('addBox appends, selects and writes once', () => {
  const {core, host} = coreOn(two());
  assert.equal(core.addBox(), 2);
  assert.equal(core.state.boxes.length, 3);
  assert.equal(core.selected, 2);
  assert.deepEqual([...core.selectedIds], [core.state.boxes[2].id]);
  assert.equal(host.writes.length, 1);
});

test('setJoin writes what the model writes and keeps the note', () => {
  const {core, host} = coreOn(film([clip('a'), clip('b', {cut: true, join: {kind: 'cut', note: 'hold'}})]));
  core.select(1);
  assert.equal(core.setJoin('new_scene'), true);
  assert.equal(model.joinKind(core.state.boxes[1]), 'new_scene');
  assert.deepEqual(JSON.parse(host.text).boxes[1].join, {kind: 'new_scene', note: 'hold'});
  core.setJoin('continue', '');
  assert.equal(model.joinKind(core.state.boxes[1]), 'continue');
  assert.equal('join' in core.state.boxes[1], false);
});

test('a read-only film refuses a direct edit', () => {
  const text = film([clip('a'), clip('b', {cut: true})], {requires: ['from-the-future-9']});
  const {core, host} = coreOn(text);
  core.select(1);
  assert.equal(core.setJoin('new_scene'), false);
  assert.equal(core.setSeed('5'), false);
  assert.equal(host.text, text);
  assert.equal(model.joinKind(core.state.boxes[1]), 'cut');
});

test('a film with lanes is left to Classic', () => {
  const text = fs.readFileSync(new URL('../fixtures/timeline_tracks.json', import.meta.url), 'utf8');
  const {core, host} = coreOn(text);
  assert.equal(core.addBox(), null);
  assert.equal(core.duplicate(), null);
  assert.equal(core.move(1), false);
  assert.equal(core.deleteSelected(), false);
  assert.equal(host.writes.length, 0);
});

test('move asks before it turns a Continue into a Cut', () => {
  const text = film([clip('a'), clip('s', {cut: true, layers: [LAYER],
    switch: {cuts: [{at: 27, to: 's1v1'}], fade: 6, sound: 'screen'}}), clip('c', {cut: true}), clip('d')],
  {requires: ['video-layers-1']});
  const trial = model.parseState(text);
  model.moveBox(trial, 3, -1, 39);
  assert.ok(trial.boxes.some((box, index) => videoLayers.continueAfterStack(trial, index)), 'the fixture conflicts');
  const {core, host} = coreOn(text), asked = [];
  core.select(3);
  core.ask = message => { asked.push(message); return false; };
  assert.equal(core.move(-1), false);
  assert.equal(host.writes.length, 0);
  core.ask = message => { asked.push(message); return true; };
  assert.equal(core.move(-1), true);
  assert.equal(core.state.boxes[2].id, 'd');
  assert.equal(core.state.boxes[2].cut, true);
  assert.equal(asked.length, 2);
});

test('deleteSelected removes the whole selection in one write', () => {
  const {core, host} = coreOn(film([clip('a'), clip('b', {cut: true}), clip('c', {cut: true})]));
  core.setSelectedIds(['a', 'b']);
  assert.equal(core.deleteSelected(), true);
  assert.deepEqual(core.state.boxes.map(box => box.id), ['c']);
  assert.equal(core.selected, 0);
  assert.equal(host.writes.length, 1);
});

test('text that is not a seed is refused, written nowhere, and cleared by selecting', () => {
  const {core, host, events} = coreOn(two());
  assert.equal(core.setSeed('abc'), false);
  assert.equal(core.seedError, 'Use an unsigned 64-bit integer.');
  assert.equal(host.writes.length, 0);
  assert.deepEqual(events.at(-1), {kind: 'seed'});
  assert.equal(core.setSeed('42'), true);
  assert.equal(core.seedError, '');
  assert.equal(core.state.boxes[0].seed, 42);
  core.setSeed('abc');
  core.select(1);
  assert.equal(core.seedError, '');
});

test('seed mode, memory and length', () => {
  const {core} = coreOn(two());
  core.setSeedMode('randomize');
  assert.equal(core.state.boxes[0].seed_mode, 'randomize');
  core.setSeedMode('fixed');
  assert.equal('seed_mode' in core.state.boxes[0], false);
  core.setMemory('scene');
  assert.equal(core.state.boxes[0].memory, 'scene');
  const expected = model.parseState(two());
  model.setExact(expected, 0, true, 39);
  model.setFrames(expected, 0, 120, 39);
  core.setExact(true);
  core.setFrames(120);
  assert.equal(core.state.boxes[0].frames, expected.boxes[0].frames);
  assert.equal(core.state.boxes[0].exact, true);
});

test('an imported clip keeps its length', () => {
  const state = model.parseState(film([clip('a')]));
  model.addImportedBox(state, {frames: 48, importName: 'x.mp4'});
  const {core, host} = coreOn(model.serialize(state));
  core.select(1);
  assert.equal(core.setFrames(50), false);
  assert.equal(core.setExact(true), false);
  assert.equal(host.writes.length, 0);
});
