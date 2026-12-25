// tests/web/film_core_parity.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {editorOn} from './film_core_dom.mjs';
import {coreOn, film, clip} from '../js/film_core_helpers.mjs';
import {FILMS} from './film_fixtures.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';

const three = () => film([clip('a'), clip('b', {cut: true}), clip('c', {cut: true})]);
const set = (field, key, value) => { field[key] = value; field.fire('change'); };
// A new clip gets a random id and a random seed, so both are left out where `random` is set.
const shape = (text, random) => !random ? text
  : JSON.stringify(JSON.parse(text), (key, value) => key === 'seed' || key === 'id' ? undefined : value);
// [name, through Classic's control, through the core, whether the operation makes a new clip]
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
];

for (const [name, viaClassic, viaCore, random = false] of OPS) {
  test(`${name}: Classic's control and the core save the same film`, () => {
    const classic = editorOn(three()), bare = coreOn(three()), untouched = coreOn(three());
    viaClassic(classic.editor);
    viaCore(bare.core);
    untouched.core.commit();
    assert.equal(shape(classic.host.text, random), shape(bare.host.text, random));
    assert.equal(classic.host.writes.length, 1);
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
