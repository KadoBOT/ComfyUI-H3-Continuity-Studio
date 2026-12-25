import test from 'node:test';
import assert from 'node:assert/strict';
import {coreOn, film, clip} from './film_core_helpers.mjs';

test('the core loads with no page present', () => {
  assert.equal(globalThis.document, undefined);
  const {core} = coreOn(film([clip('a'), clip('b', {cut: true})]));
  assert.equal(core.state.boxes.length, 2);
  assert.equal(core.selected, 0);
  assert.deepEqual([...core.selectedIds], ['a']);
  assert.equal(core.stale, true);
  assert.equal(core.box().id, 'a');
  assert.deepEqual(core.readOnly, []);
});

test('every listener hears an event, and the first error is thrown after the last listener', () => {
  const {core} = coreOn(film([clip('a')]));
  const heard = [];
  core.subscribe(() => { throw new Error('first'); });
  const off = core.subscribe(event => heard.push(event.kind));
  assert.throws(() => core.emit({kind: 'film'}), /first/);
  assert.deepEqual(heard, ['film']);
  off();
  assert.throws(() => core.emit({kind: 'film'}), /first/);
  assert.deepEqual(heard, ['film']);
});

test('one guard that says no makes the core not ready', () => {
  const {core} = coreOn(film([clip('a')]));
  assert.equal(core.ready(), true);
  const off = core.addGuard(() => false);
  assert.equal(core.ready(), false);
  off();
  assert.equal(core.ready(), true);
});
