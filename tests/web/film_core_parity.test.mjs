// tests/web/film_core_parity.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {editorOn} from './film_core_dom.mjs';
import {coreOn, film, clip} from '../js/film_core_helpers.mjs';
import {FILMS} from './film_fixtures.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';

const three = () => film([clip('a'), clip('b', {cut: true, memory: 'scene'}), clip('c', {cut: true})]);
const set = (field, key, value) => { field[key] = value; field.fire('change'); };
// A new clip gets a random id and a random seed, so both are left out where `random` is set.
const shape = (text, random) => !random ? text
  : JSON.stringify(JSON.parse(text), (key, value) => key === 'seed' || key === 'id' ? undefined : value);
// [name, through Classic's control, through the core, whether the operation makes a new clip, Classic's writes]
const OPS = [
  ['join', e => { e.select(1); set(e.joinSelect, 'value', 'new_scene'); }, c => { c.select(1); c.setJoin('new_scene'); }],
  ['frames', e => set(e.framesInput, 'value', '120'), c => c.setFrames('120')],
  ['exact', e => set(e.exactInput, 'checked', true), c => c.setExact(true)],
  ['seed', e => set(e.seedInput, 'value', '77'), c => c.setSeed('77')],
  ['seed mode', e => set(e.seedMode, 'value', 'randomize'), c => c.setSeedMode('randomize')],
  ['add', e => e.addButton.click(), c => c.addBox(), true],
  ['move', e => e.rightButton.click(), c => c.move(1)],
  ['duplicate', e => e.duplicateButton.click(), c => c.duplicate(), true],
  ['delete', e => { e.select(1); e.deleteButton.click(); }, c => { c.select(1); c.deleteSelected(); }],
  // What a board asks for by clip. Classic reaches the same film through the selected clip, in more steps for some.
  ['board join', e => { e.select(1); set(e.joinSelect, 'value', 'continue'); }, c => c.setJoinOf(1, 'continue')],
  ['board add with a join', e => { e.addButton.click(); set(e.joinSelect, 'value', 'new_scene'); }, c => c.addClip('new_scene'), true, 2],
  ['board move', e => { e.rightButton.click(); e.rightButton.click(); }, c => c.moveTo(0, 2), false, 2],
  ['board duplicate', e => { e.select(1); e.duplicateButton.click(); }, c => c.duplicateClip(1), true],
  ['board delete', e => { e.select(2); e.deleteButton.click(); }, c => c.deleteClip(2)],
  // The statements Classic's First picker, Last picker and Visual memory switch run.
  ['board first frame', e => { e.video().first = 'image2'; e.commit(); }, c => c.setGuide(0, 'first', 'image2')],
  ['board last frame', e => { e.video().last = 'image2'; e.commit(); }, c => c.setGuide(0, 'last', 'image2')],
  ['board remembering off', e => { e.select(1); e.video().memory = 'off'; e.commit(); }, c => c.setMemoryOf(1, 'off')],
  ['board plug', e => { e.video().prompt = 'Clip a. @image4'; e.commit(); }, c => c.plug(0, 'image4')],
];

for (const [name, viaClassic, viaCore, random = false, classicWrites = 1] of OPS) {
  test(`${name}: Classic's control and the core save the same film`, () => {
    const classic = editorOn(three()), bare = coreOn(three()), untouched = coreOn(three());
    viaClassic(classic.editor);
    viaCore(bare.core);
    untouched.core.commit();
    assert.equal(shape(classic.host.text, random), shape(bare.host.text, random));
    assert.equal(classic.host.writes.length, classicWrites);
    assert.equal(bare.host.writes.length, 1);
    assert.notEqual(shape(bare.host.text, random), shape(untouched.host.text, random), 'the operation changed the film');
  });
}

for (const {name, text, has} of FILMS) {
  test(`${name}: the fixture is what it says, and opening it writes the same either way`, () => {
    assert.equal(has(model.parseState(text)), true);
    const classic = editorOn(text), bare = coreOn(text);
    classic.editor.load();
    bare.core.load();
    assert.equal(classic.host.text, bare.host.text);
    assert.deepEqual(classic.host.writes, bare.host.writes);
  });
}

test('a take put in use: Classic\'s Use and the core post the same request and save the same film', async () => {
  globalThis.CustomEvent ??= class { constructor(type, init = {}) { Object.assign(this, {type, ...init}); } };
  const text = film([clip('a'), clip('b', {seed: 5, source_take: 'old', source_box: 'a'})]);
  const take = {folder: 't3', created: '2026-01-01T00:00:00', seed: 99, usable: true};
  const answer = (posted) => ({takes: async (action, body) => { posted.push([action, body]); return {ok: true}; }});
  const viaClassic = [], viaCore = [];
  const classic = editorOn(text, answer(viaClassic)), bare = coreOn(text, answer(viaCore));
  classic.editor.select(1);
  classic.editor.takes.list = {box: 'b', found: {ok: true, box: {in_use: null, takes: [take]}}};
  await classic.editor.takes.use(classic.editor.takes.boxSection, take);
  await bare.core.useTake(1, take);
  assert.deepEqual(viaClassic.filter(([action]) => action === 'use'), viaCore);
  assert.equal(viaCore.length, 1);
  assert.equal(classic.host.text, bare.host.text);
  assert.equal(JSON.parse(bare.host.text).boxes[1].seed, 99);
  assert.equal('source_take' in JSON.parse(bare.host.text).boxes[1], false);
});

test('v2.12-v2.15 parity: prompt_spec, edit bridges, outdated batch counts, and server-batch seed deferral match', async () => {
  const doc = FILMS.find((item) => item.name === 'unified bridges (flf2va and edit)').text;
  const classic = editorOn(doc), bare = coreOn(doc);
  classic.editor.setStatus({
    ok: true,
    message: '1/3 done',
    boxes: [{id: 'a', status: 'outdated'}, {id: 'b', status: 'done'}, {id: 'c', status: 'pending'}],
    bridges: [{box: 'b', status: 'done'}, {box: 'c', status: 'done'}],
  });
  bare.core.setStatus({
    ok: true,
    message: '1/3 done',
    boxes: [{id: 'a', status: 'outdated'}, {id: 'b', status: 'done'}, {id: 'c', status: 'pending'}],
    bridges: [{box: 'b', status: 'done'}, {box: 'c', status: 'done'}],
  });
  assert.equal(classic.editor.outdatedCount(), 1);
  assert.equal(bare.core.outdatedCount(), 1);
  assert.equal(classic.editor.summaryEl.textContent, bare.core.summary());
  assert.match(bare.core.summary(), /in-place join \(0s\)/);
  assert.equal(bare.core.renderAllLabel(), 'Render 1 remaining (+1 outdated)');

  // Server-batch submit (count >= 2, whole sequence, non-managed) does not mutate randomize seeds upfront in browser.
  const randDoc = film([clip('a', {seed_mode: 'randomize', seed: 10}), clip('b', {seed_mode: 'randomize', seed: 20})]);
  const sb = coreOn(randDoc);
  sb.host.isManaged = () => false;
  await sb.core.submit(2);
  assert.equal(sb.core.state.boxes[0].seed, 10);
  assert.equal(sb.core.state.boxes[1].seed, 20);
});
