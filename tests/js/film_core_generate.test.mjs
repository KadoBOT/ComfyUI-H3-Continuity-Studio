import test from 'node:test';
import assert from 'node:assert/strict';
import {coreOn, film, clip} from './film_core_helpers.mjs';

const two = () => film([clip('a', {seed: 7}), clip('b', {cut: true})]);
const NEXT = {ok: true, message: '', boxes: [{id: 'a', status: 'next'}, {id: 'b', status: 'pending'}]};

test('queueBox queues one run for the selected clip', async () => {
  const {core, host, events} = coreOn(two());
  const outcome = await core.queueBox(1);
  assert.deepEqual([outcome.requested, outcome.queued, outcome.remaining], [1, 1, 0]);
  assert.equal(host.queued.length, 1);
  assert.deepEqual(host.queued[0].slice(0, 2), [1, 1]);
  const busy = events.filter(event => event.kind === 'busy');
  assert.deepEqual(busy[0], {kind: 'busy', what: 'batch', on: true});
  assert.deepEqual(busy.at(-1), {kind: 'busy', what: 'batch', on: false});
  assert.equal(core.queueBatch, false);
});

test('three takes get three seeds, the saved one first, and no write for a fixed seed', async () => {
  const {core, host} = coreOn(two());
  const outcome = await core.queueBox(3);
  assert.equal(outcome.queued, 3);
  assert.equal(outcome.seeds[0], 7);
  assert.equal(new Set(outcome.seeds).size, 3);
  assert.deepEqual(host.queued.map(args => args.at(-1).seedOverride), outcome.seeds);
  assert.deepEqual(host.queued.map(args => args.at(-1).deferFullVideo), [true, true, false]);
  assert.equal(host.writes.length, 0);
});

test('a batch stops when the selection moves, and says how far it got', async () => {
  const {core, host} = coreOn(two());
  host.queue = async (...args) => { host.queued.push(args); core.selected = 1; };
  const outcome = await core.queueBox(3);
  assert.deepEqual([outcome.queued, outcome.remaining], [1, 2]);
  assert.equal(host.queued.length, 1);
  assert.equal(core.status.error, 'Queued 1 of 3 takes. The selected clip changed; 2 takes were not queued.');
});

test('queueNext refreshes a stale status, then queues one run', async () => {
  let refreshed = 0;
  const {core, host} = coreOn(two(), {refresh: async () => { refreshed += 1; core.setStatus(NEXT); }});
  assert.equal(core.remaining(), 2);
  assert.equal(core.nextBox(), 1);
  await core.queueNext();
  assert.equal(refreshed, 1);
  assert.equal(host.queued.length, 1);
  assert.equal(host.queued[0][0], 1);
});

test('text that is not a seed blocks queueing', async () => {
  const {core, host} = coreOn(two());
  core.setSeed('abc');
  assert.equal((await core.queueBox(1)).queued, 0);
  await core.queue();
  assert.equal(host.queued.length, 0);
});
