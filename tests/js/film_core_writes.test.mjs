import test from 'node:test';
import assert from 'node:assert/strict';
import {coreOn, film, clip} from './film_core_helpers.mjs';
import {TYPING_PAUSE} from '../../web/h3c_film_core.mjs?v=0629cb51a2a8';

test('commit writes once, tells views, then the host, then settles', () => {
  const {core, host, events} = coreOn(film([clip('a')]));
  const order = [];
  core.subscribe(event => order.push(event.kind));
  host.changed = () => order.push('host.changed');
  core.state.boxes[0].prompt = 'New.';
  assert.equal(core.commit(), true);
  assert.deepEqual(order, ['film', 'host.changed', 'settled']);
  assert.equal(host.writes.length, 1);
  assert.equal(host.writes[0].typing, false);
  assert.equal(JSON.parse(host.text).boxes[0].prompt, 'New.');
  assert.equal(core.stale, true);
  assert.deepEqual(events[0], {kind: 'film', reload: false, renderPanel: true});
});

test('typing writes every key and commits once after the pause', (t) => {
  t.mock.timers.enable({apis: ['setTimeout']});
  const {core, host, events} = coreOn(film([clip('a')]));
  core.state.boxes[0].prompt = 'pa'; core.typed();
  core.state.boxes[0].prompt = 'pab'; core.typed();
  assert.deepEqual(host.writes.map(write => write.typing), [true, true]);
  assert.equal(events.length, 0);
  t.mock.timers.tick(TYPING_PAUSE);
  assert.equal(host.writes.at(-1).typing, false);
  assert.deepEqual(events.map(event => event.kind), ['film', 'settled']);
  assert.equal(events[0].renderPanel, false);
  core.flushTyping();
  assert.equal(host.writes.length, 3);
});

test('a film from a newer Studio is never written', () => {
  const text = film([clip('a')], {requires: ['from-the-future-9']});
  const {core, host, events} = coreOn(text);
  assert.deepEqual(core.readOnly, ['from-the-future-9']);
  core.state.boxes[0].prompt = 'Changed.';
  assert.equal(core.commit(), false);
  assert.equal(host.writes.length, 0);
  assert.equal(host.text, text);
  assert.equal(core.state.boxes[0].prompt, 'Clip a.');
  assert.deepEqual(events, [{kind: 'film', reload: true, renderPanel: true}]);
});

test('load after the film shrank keeps the selection inside it', () => {
  const {core, host, events} = coreOn(film([clip('a'), clip('b', {cut: true}), clip('c', {cut: true})]));
  core.selected = 2;
  core.selectedIds = new Set(['c']);
  let loaded = 0;
  host.loaded = () => { loaded += 1; };
  host.text = film([clip('a')]);
  core.load();
  assert.equal(core.selected, 0);
  assert.deepEqual([...core.selectedIds], ['a']);
  assert.deepEqual(events.map(event => event.kind), ['loading', 'film', 'settled']);
  assert.equal(loaded, 1);
  assert.equal(host.writes.length, 0);
});

test('an empty film gets its first clip', () => {
  const {core, host} = coreOn(film([]));
  assert.equal(core.startIfEmpty(), true);
  assert.equal(core.state.boxes.length, 1);
  assert.equal(host.writes.length, 1);
  assert.equal(core.startIfEmpty(), false);
});
