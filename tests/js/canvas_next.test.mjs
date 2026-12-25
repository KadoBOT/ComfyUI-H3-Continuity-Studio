import test from 'node:test';
import assert from 'node:assert/strict';
import * as model from '../../web/h3c_timeline_model.mjs';
import {nextStep, exportStep, filmPlay, allStep} from '../../web/h3c_canvas_next.mjs';
import {film, clip} from './film_core_helpers.mjs';
import {FILMS} from '../web/film_fixtures.mjs';

const stateOf = text => model.parseState(text);
const step = (boxes, status = {}, extra = {}) =>
  nextStep({state: stateOf(film(boxes)), statusOf: box => status[box.id], ...extra});
const say = (...args) => { const {kind, index, label, disabled} = step(...args); return [kind, index, label, disabled]; };

test('an empty film or a blank starter asks for the first clip', () => {
  assert.deepEqual(say([]), ['write_first', 0, 'Write the first clip', false]);
  assert.deepEqual(say([clip('a', {prompt: ''})]), ['write_first', 0, 'Write the first clip', false]);
});

test('a clip with no prompt comes before anything to generate', () => {
  assert.deepEqual(say([clip('a'), clip('b', {prompt: ' '}), clip('c')]), ['describe', 1, 'Describe clip 2', false]);
});

test('then the first clip with a prompt and no take', () => {
  assert.deepEqual(say([clip('a'), clip('b')], {a: {status: 'done'}}), ['generate', 1, 'Generate clip 2', false]);
  assert.deepEqual(say([clip('a'), clip('b')], {a: {status: 'outdated'}}), ['generate', 1, 'Generate clip 2', false]);
});

test('then the first clip that is out of date', () => {
  assert.deepEqual(say([clip('a'), clip('b')], {a: {status: 'done'}, b: {status: 'outdated'}}),
    ['update', 1, 'Update clip 2', false]);
});

test('with everything generated it offers what happens next', () => {
  assert.deepEqual(say([clip('a'), clip('b')], {a: {status: 'done'}, b: {status: 'done'}}),
    ['add', 1, 'Add what happens next', false]);
});

test('while a clip generates the button says so and is off', () => {
  assert.deepEqual(say([clip('a'), clip('b')], {}, {busy: {number: 2}}), ['generating', 1, 'Generating clip 2…', true]);
  assert.deepEqual(say([clip('a')], {}, {busy: {number: null}}), ['generating', null, 'Generating…', true]);
});

test('a read-only film has no next step, and a film with lanes goes to Classic', () => {
  assert.deepEqual(say([clip('a')], {}, {readOnly: true}), ['read_only', null, 'Read-only film', true]);
  const lanes = stateOf(FILMS.find(item => item.name === 'lanes').text);
  assert.equal(nextStep({state: lanes}).kind, 'classic');
  assert.equal(nextStep().kind, 'write_first');
});

test('Export video is off until there is something to export', () => {
  assert.deepEqual([exportStep(null).kind, exportStep(null).disabled], ['none', true]);
  assert.equal(exportStep({ok: true, boxes: []}).kind, 'none');
  assert.equal(exportStep({ok: true, full_video: {filename: 'f.mp4'}}, {attached: true}).kind, 'none');
});

test('Export video builds the master, waits for it, then downloads it', () => {
  const draft = {ok: true, video_export: {mode: 'full', can_build: true, ready: true, quality: 'draft', needs_master: true, building: false},
    full_video: {filename: 'draft.mp4'}};
  assert.deepEqual([exportStep(draft).kind, exportStep(draft).label], ['build', 'Export video']);
  const building = {ok: true, video_export: {...draft.video_export, building: true, building_quality: 'master'}, full_video: draft.full_video};
  assert.deepEqual([exportStep(building).kind, exportStep(building).disabled], ['building', true]);
  const master = {ok: true, full_video: {filename: 'film.mp4'}};
  assert.deepEqual([exportStep(master).kind, exportStep(master).label, exportStep(master).file], ['download', 'Download video', {filename: 'film.mp4'}]);
  const soFar = {ok: true, video_export: {mode: 'so_far', can_build: true, ready: false, building: false}};
  assert.equal(exportStep(soFar).kind, 'build');
});

test('the film bar plays the film, as much as exists, or offers to make a preview', () => {
  assert.deepEqual([filmPlay({ok: true, full_video: {filename: 'f.mp4'}}).file, filmPlay({ok: true, full_video: {filename: 'f.mp4'}}).label],
    [{filename: 'f.mp4'}, 'Play the film']);
  const soFar = filmPlay({ok: true, preview_video: {file: {filename: 'p.mp4'}, boxes: 1, total: 3}});
  assert.deepEqual([soFar.file, soFar.label], [{filename: 'p.mp4'}, 'Play the film so far']);
  assert.match(soFar.title, /first 1 of 3/);
  assert.equal(filmPlay({ok: true, video_export: {mode: 'so_far', can_build: true, ready: false, building: false}}).canBuild, true);
  assert.equal(filmPlay({ok: true, video_export: {mode: 'so_far', can_build: false, ready: false, building: true}}).label, 'Putting the film together…');
  assert.deepEqual([filmPlay(null).file, filmPlay(null).canBuild], [null, false]);
});

test('Generate all is offered when two or more runs are left, every clip is written and nothing is generating', () => {
  const state = stateOf(film([clip('a'), clip('b'), clip('c', {cut: true})]));
  assert.deepEqual(allStep({state, remaining: 3}), {show: true, count: 3, label: 'Generate all 3',
    title: 'Generates every clip and bridge that has no take yet, in film order. Clips that are out of date keep their take.'});
  assert.equal(allStep({state, remaining: 1}).show, false);
  assert.equal(allStep({state, remaining: 3, busy: {number: 1}}).show, false);
  assert.equal(allStep({state, remaining: 3, readOnly: true}).show, false);
  state.boxes[1].prompt = '';
  assert.equal(allStep({state, remaining: 3}).show, false);
});
