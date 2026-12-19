import test from 'node:test';
import assert from 'node:assert/strict';
import {coreOn, film, clip} from './film_core_helpers.mjs';

const three = () => film([clip('a'), clip('b', {cut: true}), clip('c', {cut: true})]);

test('select moves the selection and says so', () => {
  const {core, events} = coreOn(three());
  core.picked = 'x';
  core.select(1);
  assert.equal(core.selected, 1);
  assert.deepEqual([...core.selectedIds], ['b']);
  assert.equal(core.picked, null);
  assert.deepEqual(events, [{kind: 'selection', picked: false}]);
});

test('a guard stops a change of selection', () => {
  const {core, events} = coreOn(three());
  core.addGuard(() => false);
  core.select(1);
  assert.equal(core.selected, 0);
  assert.equal(events.length, 0);
});

test('shift-select takes the run from the anchor to the clip', () => {
  const {core} = coreOn(three());
  core.select(0);
  core.selectClip(2, {shiftKey: true});
  assert.deepEqual([...core.selectedIds].sort(), ['a', 'b', 'c']);
  assert.equal(core.selected, 2);
});

test('a status that fails keeps the last good one', () => {
  const {core, events} = coreOn(three());
  core.setStatus({ok: true, message: 'm', boxes: [{id: 'a', status: 'done'}]});
  assert.equal(core.stale, false);
  assert.equal(core.statusOf(core.state.boxes[0]).status, 'done');
  assert.equal(core.isClipRendered(0), true);
  assert.equal(core.isClipRendered(1), false);
  core.setStatus({ok: false, error: 'Status unavailable: down'});
  assert.equal(core.status.ok, true);
  assert.equal(core.status.unavailable, 'Status unavailable: down');
  assert.deepEqual(events.at(-1), {kind: 'status', stale: false});
});

test('markStale reports once', () => {
  const {core, events} = coreOn(three());
  core.setStatus({ok: true, message: '', boxes: []});
  core.markStale();
  core.markStale();
  assert.deepEqual(events.map(event => event.stale), [false, true]);
});
