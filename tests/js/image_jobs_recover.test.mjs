import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ImageJobClient} from '../../web/h3c_image_jobs.mjs';

// A client over receipts kept in `store`, whose server answers come from `answer(receipt)`.
function client(store, answer) {
  const saves = [], asked = [];
  const jobs = new ImageJobClient({
    receipts: () => store, context: () => 'g1', identify: () => ({}), capture: async () => {},
    request: async (path, receipt) => { asked.push(receipt.prompt_id); return answer(receipt); },
    save: async (receipt, context, options) => {
      saves.push({receipt: structuredClone(receipt), options});
      const index = store.findIndex(item => item.prompt_id === receipt.prompt_id);
      store[index] = {...store[index], ...structuredClone(receipt)};
    },
  });
  return {jobs, saves, asked};
}
const receipt = (state, extra = {}) => ({request_id: 'r', prompt_id: 'p', state, provenance: {frame: 0}, ...extra});

test('a request the server has nothing new about is not saved again', async () => {
  const store = [receipt('queued')];
  const {jobs, saves, asked} = client(store, async () => ({ok: true, state: 'queued'}));
  assert.equal(await jobs.recover(), 0);
  assert.equal(await jobs.recover(), 0);
  assert.equal(asked.length, 2, 'the server is still asked');
  assert.deepEqual(saves, []);
});

test('an unreadable request is saved as unknown once, not after every check', async () => {
  const store = [receipt('queued')];
  const {jobs, saves} = client(store, async () => ({ok: false, error: 'offline'}));
  assert.equal(await jobs.recover(), 1);
  assert.equal(await jobs.recover(), 0);
  assert.equal(await jobs.recover(), 0);
  assert.equal(saves.length, 1);
  assert.equal(saves[0].receipt.state, 'unknown');
  assert.deepEqual(saves[0].options, {recovered: true});
});

test('a finished request is saved as read back, and finished ones are not asked about again', async () => {
  const store = [receipt('queued'), receipt('complete', {prompt_id: 'done'})];
  const {jobs, saves, asked} = client(store, async () => ({ok: true, state: 'complete',
    images: [{file: {filename: 'a.png'}, batch_index: 0}]}));
  assert.equal(await jobs.recover(), 1);
  assert.deepEqual(asked, ['p']);
  assert.equal(saves[0].receipt.state, 'complete');
  assert.equal(saves[0].receipt.images[0].file.filename, 'a.png');
  assert.equal(await jobs.recover(), 0);
});

test('recovery handles BigInt seeds and nanosecond file stamps in receipt provenance without throwing', async () => {
  const bigSeed = 18446744073709551615n;
  const bigMtimeNs = 1796275296123456789n;
  const store = [receipt('queued', {
    provenance: {
      frame: 0,
      seed: bigSeed,
      source: {box: 'b001', moment: 174, latent_stamp: [bigMtimeNs, 4096], pixel_stamp: [bigMtimeNs, 987654]},
      references: [{label: '<Picture 1>', roles: ['video continuity: moment before this cut'], pin: {pixel_stamp: [bigMtimeNs, 987654]}}],
    },
  })];
  let answer = {ok: true, state: 'queued'};
  const {jobs, saves} = client(store, async () => answer);
  assert.equal(await jobs.recover(), 0, 'unchanged BigInt receipt is not re-saved');
  assert.deepEqual(saves, []);

  answer = {ok: true, state: 'complete', images: [{file: {filename: 'b002.png'}, batch_index: 0}]};
  assert.equal(await jobs.recover(), 1, 'completed BigInt receipt saves cleanly');
  assert.equal(saves.length, 1);
  assert.equal(saves[0].receipt.state, 'complete');
  assert.equal(saves[0].receipt.images[0].seed, bigSeed);
  assert.equal(saves[0].receipt.images[0].source.pixel_stamp[0], bigMtimeNs);
  assert.equal(await jobs.recover(), 0);
});

test('foreign submitting receipts are skipped during grace window and hidden tabs never recover foreign jobs', async () => {
  let clock = 100000;
  let hidden = false;
  const store = [];
  const saves = [];
  const asked = [];

  const phone = new ImageJobClient({
    owner: () => 'client-phone',
    now: () => clock,
    isHidden: () => true,
    receipts: () => store,
    context: () => 'g1',
    identify: () => ({asset_key: 'entity:e24'}),
    capture: async () => ({
      prompt_id: 'p-e24',
      prompt: {},
      outputs: [],
      provenance: {frame: 0},
      request: {request_id: 'r-e24', workflow: {ui: {}}},
    }),
    request: async (path, body) => {
      if (path === '/prompt') return {prompt_id: body.prompt_id};
      asked.push(['phone', body.prompt_id]);
      return {ok: true, state: 'complete', images: [{file: {filename: 'e24.png'}, batch_index: 0}]};
    },
    save: async (rec) => {
      saves.push(['phone', rec.state]);
      const idx = store.findIndex(item => item.prompt_id === rec.prompt_id);
      if (idx < 0) store.push(structuredClone(rec));
      else store[idx] = {...store[idx], ...structuredClone(rec)};
    },
  });

  const desktop = new ImageJobClient({
    owner: () => 'client-desktop',
    now: () => clock,
    isHidden: () => hidden,
    receipts: () => store,
    context: () => 'g1',
    identify: () => ({}),
    capture: async () => {},
    request: async (_path, rec) => {
      asked.push(['desktop', rec.prompt_id]);
      return {ok: true, state: 'queued'};
    },
    save: async (rec) => {
      saves.push(['desktop', rec.state]);
      const idx = store.findIndex(item => item.prompt_id === rec.prompt_id);
      store[idx] = {...store[idx], ...structuredClone(rec)};
    },
  });

  // Simulate phone submitting e24: first save writes submitting receipt with owner_client_id + submitted_at.
  store.push(receipt('submitting', {prompt_id: 'p-e24', request_id: 'r-e24', owner_client_id: 'client-phone', submitted_at: clock}));

  // 1. Desktop (visible) skips foreign submitting receipt within 30s grace period.
  assert.equal(await desktop.recover(), 0);
  assert.deepEqual(asked, []);
  assert.deepEqual(saves, []);

  // 2. Desktop (hidden) skips even after 30s grace period.
  clock += 35000;
  hidden = true;
  assert.equal(await desktop.recover(), 0);
  assert.deepEqual(asked, []);

  // 3. Desktop (visible) recovers orphaned foreign submitting receipt after 30s grace period.
  hidden = false;
  assert.equal(await desktop.recover(), 1);
  assert.deepEqual(asked, [['desktop', 'p-e24']]);
  assert.equal(store[0].state, 'queued');

  // 4. Owner client (phone) still recovers its own receipt even when phone tab is hidden.
  assert.equal(await phone.recover(), 1);
  assert.equal(store[0].state, 'complete');

  // 5. ImageJobClient.generate stamps owner_client_id and submitted_at.
  store.length = 0;
  clock = 200000;
  await phone.generate({});
  assert.equal(store[0].owner_client_id, 'client-phone');
  assert.equal(store[0].submitted_at, 200000);
  assert.equal(store[0].state, 'queued');
});
