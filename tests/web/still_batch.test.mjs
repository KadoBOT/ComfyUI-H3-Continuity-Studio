import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom, findAll} from './fake_dom.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';

installDom();
// Provide a lightweight body for modal dialog mount in fake DOM.
globalThis.document.body = document.createElement('body');

const {
  collectStillBatchEntries,
  selectBatchKeys,
  defaultMissingCount,
  stillBatchProgressText,
  stillBatchProgressValue,
  StillBatchClient,
  StillBatchControl,
} = await import('../../web/h3c_still_batch.mjs');

function makeTimeline(boxes, extra = {}) {
  return model.parseState(JSON.stringify({version: 1, prompt: '', boxes, ...extra}));
}

test('collectStillBatchEntries enforces chronological order, disables continuous Last, and flags rendered continuous First', () => {
  const state = makeTimeline([
    {
      id: 'b1',
      frames: 73,
      cut: true,
      prompt: '[Shot 1] Opening lobby.\n[Shot 2] At 0:01.500, the camera cuts to a new shot. Elevator doors.',
    },
    {
      id: 'b2',
      frames: 73,
      cut: false, // continues b1 -> b1:last MUST be disabled; b2:first is canonical boundary still
      prompt: 'Stepping inside the elevator.',
    },
    {
      id: 'b3',
      frames: 73,
      cut: true, // cut after b2 -> b2:last IS enabled
      prompt: 'Rooftop dusk.',
      previews: [{target: {kind: 'first'}, frame: 0, guide: {filename: 'g.png', subfolder: 'h3_previews', type: 'output'}}],
    },
    {
      id: 'b4',
      frames: 73,
      cut: true,
      imported: true,
      prompt: 'Imported footage.',
    },
  ], {
    still_prompt_preparation: {
      version: 1,
      instructions: 'inst',
      source: null,
      prompts: [
        {
          id: 'b2:first',
          members: [{box: 'b2', target: {kind: 'first'}}],
          prompt: 'Prepared elevator entrance still.',
          components: {subject: 'a', setting: 'b', style: 'c', lighting: 'd', color: 'e', camera: 'f'},
          issues: [],
        },
      ],
    },
  });

  // Case 1: unrendered sequence -> b1:last disabled, b2:first included in missing!
  const entries = collectStillBatchEntries(state, {context: 39, selectedIndex: 1});
  assert.deepEqual(
    entries.map((e) => e.key),
    ['b1:first', 'b1:shot:2', 'b1:last', 'b2:first', 'b2:last', 'b3:first', 'b3:last', 'b4:first', 'b4:last'],
  );

  const b1Last = entries.find((e) => e.key === 'b1:last');
  assert.equal(b1Last.disabledContinuousLast, true);
  assert.equal(b1Last.eligible, false);
  assert.match(b1Last.ineligibleReason, /Clip 2 First/);

  const b2First = entries.find((e) => e.key === 'b2:first');
  assert.equal(b2First.eligible, true);
  assert.equal(b2First.prompt, 'Prepared elevator entrance still.');
  assert.equal(b2First.promptSource, 'prepared');
  assert.equal(b2First.continuousPredecessorRendered, false);

  const b2Last = entries.find((e) => e.key === 'b2:last');
  assert.equal(b2Last.disabledContinuousLast, false);
  assert.equal(b2Last.eligible, true);

  const b4First = entries.find((e) => e.key === 'b4:first');
  assert.equal(b4First.eligible, false);
  assert.match(b4First.ineligibleReason, /Imported/);

  // Default missing scope excludes b1:last (disabled), b3:first (guide in use), b4 (imported).
  const missing = selectBatchKeys(entries, {scope: 'missing'});
  assert.deepEqual([...missing], ['b1:first', 'b1:shot:2', 'b2:first', 'b2:last', 'b3:last']);
  assert.equal(defaultMissingCount(entries), 5);

  // Case 2: b1 already has a rendered video take -> b2:first stays eligible (manually checkable)
  // but is unchecked by default in missing & unaccepted scopes with a clear hint!
  const renderedStatus = {ok: true, boxes: [{id: 'b1', status: 'done', video: {file: 'seg1.mp4'}}]};
  const entriesRendered = collectStillBatchEntries(state, {context: 39, status: renderedStatus, selectedIndex: 1});
  const b2FirstRendered = entriesRendered.find((e) => e.key === 'b2:first');
  assert.equal(b2FirstRendered.eligible, true);
  assert.equal(b2FirstRendered.continuousPredecessorRendered, true);
  assert.match(b2FirstRendered.hint, /Predecessor Clip 1 is already rendered/);
  assert.equal(selectBatchKeys(entriesRendered, {scope: 'missing'}).has('b2:first'), false);
  assert.equal(selectBatchKeys(entriesRendered, {scope: 'unaccepted'}).has('b2:first'), false);
  assert.equal(selectBatchKeys(entriesRendered, {scope: 'all'}).has('b2:first'), true);
});

test('Track Mode respects gapless adjacency when disabling continuous Last', () => {
  const state = makeTimeline([
    {id: 'a', frames: 48, cut: true, track: 'v1', start: 0, prompt: 'A.'},
    {id: 'b', frames: 48, cut: false, track: 'v1', start: 48, prompt: 'B.'}, // adjacent continuous
    {id: 'c', frames: 48, cut: true, track: 'v1', start: 120, prompt: 'C.'}, // gapped cut
  ], {
    requires: ['timeline-tracks-1'],
    tracks: [{id: 'v1', type: 'video', name: 'V1'}],
  });
  const entries = collectStillBatchEntries(state, {context: 17});
  assert.equal(entries.find((e) => e.key === 'a:last').disabledContinuousLast, true);
  assert.equal(entries.find((e) => e.key === 'b:last').disabledContinuousLast, false);
  assert.equal(entries.find((e) => e.key === 'c:last').disabledContinuousLast, false);
});

test('collectStillBatchEntries respects prompt precedence, endpoint refs, candidates, and in-flight receipts', () => {
  const state = makeTimeline([
    {
      id: 'b1',
      frames: 48,
      cut: true,
      first: 'image1',
      prompt: 'Clip fallback.',
      previews: [
        {target: {kind: 'last'}, frame: 47, still_prompt: 'Manual last override.', still_seed: 99, still_continuity: 'off',
          images: [{file: {filename: 'cand.png', subfolder: 'h3_previews', type: 'output'}, prompt_id: 'p0', batch_index: 0}]},
      ],
    },
    {id: 'b2', frames: 48, cut: true, prompt: '   '},
    {id: 'b3', frames: 48, cut: true, prompt: 'Running clip.'},
  ], {
    still_requests: [
      {request_id: 'r1', prompt_id: 'p1', box: 'b3', target: {kind: 'first'}, state: 'queued', provenance: {}},
    ],
  });
  const entries = collectStillBatchEntries(state, {
    context: 17,
    images: [{name: 'image1', preview: '/view?filename=ref.png'}],
  });
  assert.equal(entries.find((e) => e.key === 'b1:first').hasEndpointRef, true);
  assert.equal(selectBatchKeys(entries, {scope: 'missing'}).has('b1:first'), false);

  const b1Last = entries.find((e) => e.key === 'b1:last');
  assert.equal(b1Last.prompt, 'Manual last override.');
  assert.equal(b1Last.promptSource, 'manual');
  assert.equal(b1Last.seed, 99);
  assert.equal(b1Last.continuityOff, true);
  assert.equal(b1Last.hasCandidates, true);
  assert.equal(selectBatchKeys(entries, {scope: 'missing'}).has('b1:last'), false);
  assert.equal(selectBatchKeys(entries, {scope: 'unaccepted'}).has('b1:last'), true);

  assert.equal(entries.find((e) => e.key === 'b2:first').eligible, false);
  assert.match(entries.find((e) => e.key === 'b2:first').ineligibleReason, /No frame or clip prompt/);

  assert.equal(entries.find((e) => e.key === 'b3:first').eligible, false);
  assert.match(entries.find((e) => e.key === 'b3:first').ineligibleReason, /Already queued/);
  assert.equal(selectBatchKeys(entries, {scope: 'missing'}).has('b3:last'), true);
});

test('StillBatchClient runs sequentially, wakes on notifySettled, respects stopAfterCurrent, and preserves seed/continuity', async () => {
  let state = makeTimeline([
    {
      id: 'b1',
      frames: 48,
      cut: true,
      prompt: 'Opening shot.',
      previews: [{target: {kind: 'first'}, frame: 0, still_seed: 1234, still_continuity: 'off'}],
    },
    {id: 'b2', frames: 48, cut: true, prompt: 'Second shot.'},
  ]);

  const submitted = [];
  let seq = 0;
  let client;
  client = new StillBatchClient({
    readState: () => state,
    context: () => 'ctx-1',
    contextFrames: () => 17,
    stillControls: async () => ({adapter: 'pixels'}),
    pollMs: 60000, // Long poll timer proves notifySettled wakes immediately!
    generateStill: async (req) => {
      submitted.push(req);
      const id = `pid-${++seq}`;
      const receipt = {
        request_id: `req-${seq}`,
        prompt_id: id,
        box: req.box,
        target: structuredClone(req.target),
        state: 'queued',
        provenance: {frame: req.frame},
      };
      state.still_requests = [...(state.still_requests ?? []), receipt];
      // Complete asynchronously and notify immediately.
      setTimeout(() => {
        receipt.state = 'complete';
        receipt.images = [{file: {filename: `${id}.png`, subfolder: 'h3_previews', type: 'output'}, prompt_id: id, batch_index: 0}];
        const box = state.boxes.find((b) => b.id === req.box);
        box.previews ??= [];
        let pv = box.previews.find((p) => p.target?.kind === req.target.kind && p.target?.shot === req.target.shot);
        if (!pv) box.previews.push(pv = {target: structuredClone(req.target), frame: req.frame});
        pv.images = [...(pv.images ?? []), receipt.images[0]];
        if (seq === 2) client.stopAfterCurrent();
        client.notifySettled(id);
      }, 5);
      return structuredClone(receipt);
    },
    recoverStills: async () => 0,
  });

  const entries = collectStillBatchEntries(state, {context: 17});
  const outcome = await client.run(entries);
  assert.equal(outcome.state, 'stopped');
  assert.equal(outcome.completed, 2);
  assert.equal(outcome.total, 4);
  assert.equal(submitted.length, 2);
  assert.equal(submitted[0].box, 'b1');
  assert.equal(submitted[0].target.kind, 'first');
  assert.equal(submitted[0].seed, 1234);
  assert.equal(submitted[0].continuity, 'off');
  assert.equal(submitted[1].box, 'b1');
  assert.equal(submitted[1].target.kind, 'last');
  assert.equal('continuity' in submitted[1], false);
  assert.equal(client.busy, false);

  // Resume using default missing scope picks up cleanly at b2:first & b2:last!
  const remaining = collectStillBatchEntries(state, {context: 17});
  assert.deepEqual([...selectBatchKeys(remaining, {scope: 'missing'})], ['b2:first', 'b2:last']);
});

test('StillBatchClient preflight blocks cleanly on unapproved required references without submitting stills', async () => {
  const state = makeTimeline([{id: 'b1', frames: 48, cut: true, prompt: 'Hero enters.'}], {
    reference_preparation: {version: 1, generate: {cast: true, locations: false, props: false}, assets: [], requests: []},
  });
  let opened = null;
  let generated = 0;
  const client = new StillBatchClient({
    readState: () => state,
    context: () => 'ctx-1',
    stillControls: async () => ({adapter: 'pixels'}),
    referenceCatalog: async () => [
      {key: 'e1', category: 'cast', role: 'identity', status: 'missing', included: true, clips: ['b1']},
    ],
    openReferencePreparation: async (keys) => { opened = keys; },
    generateStill: async () => { generated++; return {state: 'complete'}; },
  });
  const outcome = await client.run(collectStillBatchEntries(state, {context: 17}));
  assert.equal(outcome.blocked, 'references');
  assert.deepEqual(opened, ['e1']);
  assert.equal(generated, 0);
  assert.equal(client.busy, false);
});

test('StillBatchClient pauses on execution failure, retains queue, and supports retry, skip, and cancel', async () => {
  const state = makeTimeline([
    {id: 'b1', frames: 48, cut: true, prompt: 'Shot 1.'},
    {id: 'b2', frames: 48, cut: true, prompt: 'Shot 2.'},
  ]);
  let calls = 0;
  let failSecond = true;
  let failThird = true;
  const client = new StillBatchClient({
    readState: () => state,
    context: () => 'ctx-1',
    contextFrames: () => 17,
    stillControls: async () => ({adapter: 'pixels'}),
    generateStill: async (req) => {
      calls++;
      if (req.box === 'b1' && req.target.kind === 'last' && failSecond) {
        failSecond = false;
        return {prompt_id: 'p2', request_id: 'r2', state: 'failed', error: 'OOM'};
      }
      if (req.box === 'b2' && req.target.kind === 'first' && failThird) {
        failThird = false;
        return {prompt_id: 'p3', request_id: 'r3', state: 'failed', error: 'Prompt rejected'};
      }
      return {
        prompt_id: `p${calls}`,
        request_id: `r${calls}`,
        state: 'complete',
        images: [{file: {filename: `c${calls}.png`, subfolder: 'h3_previews', type: 'output'}}],
      };
    },
  });

  // 1. Fails on item 2 (Clip 1 · Last) -> enters paused state without clearing batch.
  const paused1 = await client.run(collectStillBatchEntries(state, {context: 17}));
  assert.equal(paused1.state, 'paused');
  assert.equal(paused1.completed, 1);
  assert.equal(paused1.failedLabel, 'Clip 1 · Last');
  assert.match(paused1.error, /OOM/);
  assert.equal(client.busy, true);
  assert.equal(client.paused, true);
  assert.equal(client.batch.state, 'paused');
  assert.equal(client.batch.index, 1);
  assert.equal(client.batch.items.length, 4);

  // 2. Retry re-runs Clip 1 · Last (succeeds), then pauses on Clip 2 · First.
  const paused2 = await client.retry();
  assert.equal(paused2.state, 'paused');
  assert.equal(paused2.completed, 2);
  assert.equal(paused2.failedLabel, 'Clip 2 · First');
  assert.match(paused2.error, /Prompt rejected/);
  assert.equal(client.batch.index, 2);

  // 3. Skip increments skipped count and finishes remaining item (Clip 2 · Last).
  const done = await client.skip();
  assert.equal(done.state, 'done');
  assert.equal(done.completed, 3);
  assert.equal(done.skipped, 1);
  assert.equal(done.total, 4);
  assert.equal(client.busy, false);
  assert.equal(client.batch, null);
  assert.equal(client.lastOutcome.completed, 3);
  assert.equal(client.lastOutcome.skipped, 1);

  // 4. Pause on unknown receipt and Cancel records summary outcome cleanly.
  const unknownClient = new StillBatchClient({
    readState: () => state,
    context: () => 'ctx-1',
    contextFrames: () => 17,
    stillControls: async () => ({adapter: 'pixels'}),
    generateStill: async (req) => {
      if (req.box === 'b1' && req.target.kind === 'last') {
        return {prompt_id: 'pu2', request_id: 'ru2', state: 'unknown'};
      }
      return {
        prompt_id: 'pu1',
        request_id: 'ru1',
        state: 'complete',
        images: [{file: {filename: 'u1.png', subfolder: 'h3_previews', type: 'output'}}],
      };
    },
  });
  const pausedUnknown = await unknownClient.run(collectStillBatchEntries(state, {context: 17}));
  assert.equal(pausedUnknown.state, 'paused');
  assert.equal(unknownClient.batch.errorState, 'unknown');
  assert.match(unknownClient.batch.error, /acknowledgement is unknown/);
  const cancelled = unknownClient.cancel();
  assert.equal(cancelled.state, 'cancelled');
  assert.equal(cancelled.completed, 1);
  assert.equal(cancelled.skipped, 0);
  assert.equal(cancelled.total, 4);
  assert.equal(unknownClient.batch, null);
  assert.equal(unknownClient.lastOutcome.state, 'cancelled');
});

test('stillBatchProgressText and stillBatchProgressValue format live telemetry, stall/reconnect warnings, and paused states', () => {
  const batch = {
    state: 'running',
    completed: 2,
    total: 8,
    accepted: 0,
    skipped: 0,
    current: {label: 'Clip 3 · First'},
    currentPromptId: 'still-p3',
    stop: false,
  };
  const watch = {
    running: true,
    promptId: 'still-p3',
    nodeId: '12',
    step: 14,
    total: 28,
    startedAt: 1000,
    lastEventAt: 19000,
    stepMs: 1250,
    connection: 'connected',
  };
  const value = stillBatchProgressValue(batch, watch);
  assert.equal(value, 2.5);

  const text = stillBatchProgressText(batch, watch, {
    nowMs: 19000,
    titleOf: (id) => (id === '12' ? 'KSampler' : ''),
    nodeTypeOf: () => 'KSampler',
  });
  assert.match(text, /Generating stills \(2\/8\)/);
  assert.match(text, /Clip 3 · First/);
  assert.match(text, /Sampling/);
  assert.match(text, /step 14 of 28/);
  assert.match(text, /18s/);
  assert.match(text, /~18s left/);

  // Stalled watch surfaces warning when includeStatus is set.
  const stalledText = stillBatchProgressText(batch, watch, {
    nowMs: 85000,
    stallMs: 30000,
    includeStatus: true,
  });
  assert.match(stalledText, /No progress \(1m 06s\)/);

  // Reconnecting watch surfaces Reconnecting…
  const reconnectingText = stillBatchProgressText(batch, {...watch, connection: 'reconnecting'}, {
    nowMs: 20000,
    includeStatus: true,
  });
  assert.match(reconnectingText, /Reconnecting…/);

  // Paused batch text includes failed item, done count, and optional error.
  const pausedBatch = {
    state: 'paused',
    completed: 2,
    total: 8,
    skipped: 1,
    failedItem: {label: 'Clip 3 · First'},
    error: 'CUDA out of memory',
  };
  assert.equal(stillBatchProgressValue(pausedBatch, watch), 2);
  const pausedText = stillBatchProgressText(pausedBatch, watch, {includeError: true});
  assert.match(pausedText, /Paused on Clip 3 · First \(2 of 8 done\)/);
  assert.match(pausedText, /1 skipped/);
  assert.match(pausedText, /Earlier candidates kept/);
  assert.match(pausedText, /CUDA out of memory/);
});

test('StillBatchClient auto-accept chains scene anchor on fresh First and refuses to flip rendered continuous First to Cut', async () => {
  let state = makeTimeline([
    {id: 'b1', frames: 48, cut: true, prompt: 'Scene start.'},
    {id: 'b2', frames: 48, cut: false, prompt: 'Continuing move.'},
  ]);
  const sha = 'a'.repeat(64);
  let seq = 0;
  const client = new StillBatchClient({
    readState: () => state,
    context: () => 'ctx-1',
    contextFrames: () => 17,
    stillControls: async () => ({adapter: 'pixels'}),
    generateStill: async (req) => {
      seq++;
      const file = {filename: `still_${seq}.png`, subfolder: 'h3_previews', type: 'output'};
      return {prompt_id: `p${seq}`, request_id: `r${seq}`, state: 'complete', images: [{file}]};
    },
    pinGuide: async (file) => ({file: structuredClone(file), sha256: sha}),
    // Simulate b1 already rendered when checking b2's continuous boundary!
    readBoundary: async (boxId) => ({a: 'b1', b: boxId, renderedA: true, renderedB: false}),
    writeState: async (next) => { state = structuredClone(next); },
  });

  const entries = collectStillBatchEntries(state, {context: 17});
  // Select b1:first and b2:first explicitly (b1:last is disabled).
  const items = entries.filter((e) => e.eligible);
  assert.deepEqual(items.map((e) => e.key), ['b1:first', 'b2:first', 'b2:last']);

  const outcome = await client.run(items, {autoAccept: true});
  assert.equal(outcome.state, 'done');
  assert.equal(outcome.completed, 3);
  // b1:first and b2:last auto-accepted; b2:first kept as candidate due to renderedA!
  assert.equal(outcome.accepted, 2);
  assert.equal(outcome.warnings.length, 1);
  assert.match(outcome.warnings[0], /Clip 2 · First.*convert Continue to Cut/);
  assert.equal(state.boxes[1].cut, false, 'must NEVER flip a rendered continuous clip to Cut');
  assert.equal(state.boxes[0].previews[0].guide.filename, 'still_1.png');
  assert.equal(state.continuity.anchors[0].box, 'b1');
  assert.equal(state.boxes[1].previews.find((p) => p.target?.kind === 'last').guide.filename, 'still_3.png');
});

test('StillBatchControl renders toolbar counts, dialog scopes/checklist, disabled continuous Last, and default-off auto-accept', async () => {
  const state = makeTimeline([
    {id: 'b1', frames: 48, cut: true, prompt: 'First clip.'},
    {id: 'b2', frames: 48, cut: false, prompt: 'Continuous second clip.'},
  ]);
  const started = [];
  const host = {
    context: () => 17,
    connected: () => ({images: []}),
    referenceContext: () => 'g1',
    stillBatch: () => null,
    stillBatchOutcome: () => null,
    hasStillImageInput: () => true,
    startStillBatch: async (items, opts) => {
      started.push({keys: items.map((i) => i.key), opts});
      return {state: 'done', completed: items.length, total: items.length, accepted: 0, skipped: 0, warnings: []};
    },
    stopStillBatch: () => {},
  };
  const editor = {host, state, selected: 0, readOnly: [], status: null};
  const control = new StillBatchControl(editor);

  // b1:first, b2:first, b2:last are missing (b1:last is disabled continuous) -> 3 missing
  assert.match(control.button.textContent, /Generate stills \(3\)/);
  control.button.click();
  assert.equal(control.dialog.open, true);
  assert.equal(control.autoAcceptInput.checked, false);

  const disabledRow = findAll(control.listEl, (n) => n.dataset?.key === 'b1:last')[0];
  assert.ok(disabledRow, 'disabled continuous Last row should be visible for clarity');
  const disabledCheckbox = findAll(disabledRow, (n) => n.tagName === 'INPUT')[0];
  assert.equal(disabledCheckbox.disabled, true);
  assert.equal(disabledCheckbox.checked, false);

  // Uncheck b2:last manually -> custom selection of 2 items.
  const b2LastRow = findAll(control.listEl, (n) => n.dataset?.key === 'b2:last')[0];
  const b2LastCheckbox = findAll(b2LastRow, (n) => n.tagName === 'INPUT')[0];
  b2LastCheckbox.checked = false;
  b2LastCheckbox.fire('change');
  assert.equal(control.runButton.textContent, 'Generate 2 stills');

  // Toggle auto-accept on and run.
  control.autoAcceptInput.checked = true;
  control.autoAcceptInput.fire('change');
  await control.start();

  assert.equal(started.length, 1);
  assert.deepEqual(started[0].keys, ['b1:first', 'b2:first']);
  assert.equal(started[0].opts.autoAccept, true);

  // Escape closes dialog cleanly.
  control.dialog.dispatchEvent({type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {}});
  assert.equal(control.dialog.open, false);
  control.destroy();
});

test('StillBatchClient auto-accepts unrendered continuous First cleanly and aborts safely on context switch', async () => {
  let state = makeTimeline([
    {id: 'b1', frames: 48, cut: true, prompt: 'Opening.'},
    {id: 'b2', frames: 48, cut: false, prompt: 'Continuing.'},
  ]);
  const sha = 'b'.repeat(64);
  let ctx = 'project-A';
  let seq = 0;
  const client = new StillBatchClient({
    readState: () => state,
    context: () => ctx,
    contextFrames: () => 17,
    stillControls: async () => ({adapter: 'pixels'}),
    generateStill: async () => {
      seq++;
      const file = {filename: `u_${seq}.png`, subfolder: 'h3_previews', type: 'output'};
      return {prompt_id: `up${seq}`, request_id: `ur${seq}`, state: 'complete', images: [{file}]};
    },
    pinGuide: async (file) => ({file: structuredClone(file), sha256: sha}),
    readBoundary: async (boxId) => ({a: 'b1', b: boxId, renderedA: false, renderedB: false}),
    writeState: async (next) => { state = structuredClone(next); },
  });

  const entries = collectStillBatchEntries(state, {context: 17}).filter((e) => e.eligible);
  const outcome = await client.run(entries.slice(0, 2), {autoAccept: true});
  assert.equal(outcome.state, 'done');
  assert.equal(outcome.accepted, 2);
  assert.equal(outcome.warnings.length, 0);
  assert.equal(state.boxes[1].cut, false);
  assert.equal(state.boxes[1].previews.find((p) => p.target?.kind === 'first').guide.filename, 'u_2.png');

  // Context switch mid-batch aborts cleanly before submitting the 2nd item.
  let submittedOnSwitch = 0;
  const switchClient = new StillBatchClient({
    readState: () => state,
    context: () => ctx,
    contextFrames: () => 17,
    stillControls: async () => ({adapter: 'pixels'}),
    generateStill: async () => {
      submittedOnSwitch++;
      ctx = 'project-B';
      return {prompt_id: 'sp1', request_id: 'sr1', state: 'complete', images: []};
    },
  });
  ctx = 'project-A';
  const switched = await switchClient.run(entries);
  assert.equal(switched.state, 'stopped');
  assert.equal(submittedOnSwitch, 1);
});

test('Studio._syncStillBatchActivity mirrors running batch without clobbering external activity overrides', async () => {
  const {Studio} = await import('../../web/h3c_studio.mjs');
  const studio = Object.create(Studio.prototype);
  studio._activityOverride = null;
  studio._stillBatchActivity = false;
  studio.activity = document.createElement('div');
  studio.progressEl = document.createElement('span');
  studio.stopButton = Object.assign(document.createElement('button'), {hidden: true});
  studio.writerCancel = document.createElement('span');
  studio.writerMessage = document.createElement('span');
  studio.activityStopBtn = Object.assign(document.createElement('button'), {hidden: true});
  studio.activityStopBtn.addEventListener('click', () => studio._activityOverride?.onStop?.());
  studio.activityActionBtn = Object.assign(document.createElement('button'), {hidden: true});

  let stopped = 0;
  let activeBatch = {completed: 1, total: 4, current: {label: 'Clip 2 · First'}, stop: false};
  const host = {stillBatch: () => activeBatch, stopStillBatch: () => { stopped++; }};

  studio._syncStillBatchActivity(host);
  assert.match(studio.writerMessage.textContent, /Generating stills \(1\/4\) · Clip 2 · First/);
  assert.equal(studio.activityStopBtn.hidden, false);
  assert.equal(studio.activity.classList.contains('h3cx-empty'), false);
  studio.activityStopBtn.click();
  assert.equal(stopped, 1);

  // Batch ends -> activity clears cleanly.
  activeBatch = null;
  studio._syncStillBatchActivity(host);
  assert.equal(studio.writerMessage.textContent, '');
  assert.equal(studio.activityStopBtn.hidden, true);
  assert.equal(studio.activity.classList.contains('h3cx-empty'), true);

  // External activity override (e.g. Story Writer) is never clobbered by stillBatch sync.
  studio.showActivity({text: 'Writing story…'});
  activeBatch = {completed: 2, total: 4, current: {label: 'Clip 3 · First'}, stop: false};
  studio._syncStillBatchActivity(host);
  assert.equal(studio.writerMessage.textContent, 'Writing story…');
});

test('FrameImages disables single-still Generate candidates while isStillBatchBusy returns true', async () => {
  const {FrameImages} = await import('../../web/h3c_frame_images.mjs');
  let batchRunning = false;
  const state = makeTimeline([{id: 'b1', frames: 48, cut: true, prompt: 'A quiet room.'}]);
  const host = {
    context: () => 17,
    connected: () => ({images: []}),
    read: () => model.serialize(state),
    referenceContext: () => 'ctx-1',
    generateStill: async () => ({state: 'complete'}),
  };
  const editor = {host, state, selected: 0, box: () => state.boxes[0], commit() {}};
  const frames = new FrameImages(editor, {isStillBatchBusy: () => batchRunning});
  frames.boxId = 'b1';
  frames.target = {kind: 'first'};
  frames.recipeAvailable = true;
  frames.renderGenerateControls();
  assert.equal(frames.generateButton.disabled, false);

  batchRunning = true;
  frames.renderGenerateControls();
  assert.equal(frames.generateButton.disabled, true);

  // Never opened (boxId null) or stale boxId after project switch must not throw.
  frames.boxId = null;
  assert.doesNotThrow(() => frames.renderGenerateControls());
  assert.equal(frames.generateButton.disabled, true);

  frames.boxId = 'removed-clip';
  assert.doesNotThrow(() => frames.renderGenerateControls());
  assert.equal(frames.generateButton.disabled, true);
  frames.destroy();
});

test('StillBatchClient auto-accept keeps candidates with warnings on transient readBoundary or pinGuide errors and continues batch', async () => {
  let state = makeTimeline([
    {id: 'b1', frames: 48, cut: true, prompt: 'Opening shot.'},
    {id: 'b2', frames: 48, cut: false, prompt: 'Continuous second shot.'},
  ]);
  const sha = 'c'.repeat(64);
  let seq = 0;
  let pinCalls = 0;
  const client = new StillBatchClient({
    readState: () => state,
    context: () => 'ctx-1',
    contextFrames: () => 17,
    stillControls: async () => ({adapter: 'pixels'}),
    generateStill: async () => {
      seq++;
      const file = {filename: `err_${seq}.png`, subfolder: 'h3_previews', type: 'output'};
      return {prompt_id: `ep${seq}`, request_id: `er${seq}`, state: 'complete', images: [{file}]};
    },
    // b2:first triggers readBoundary -> transient 503 error must NOT abort the batch.
    readBoundary: async () => { throw new Error('Boundary status HTTP 503'); },
    // b1:first triggers pinGuide -> transient error on call 1; b2:last succeeds on call 2.
    pinGuide: async (file) => {
      pinCalls++;
      if (pinCalls === 1) throw new Error('Pin service timeout');
      return {file: structuredClone(file), sha256: sha};
    },
    writeState: async (next) => { state = structuredClone(next); },
  });

  const items = collectStillBatchEntries(state, {context: 17}).filter((e) => e.eligible);
  assert.deepEqual(items.map((e) => e.key), ['b1:first', 'b2:first', 'b2:last']);

  const outcome = await client.run(items, {autoAccept: true});
  assert.equal(outcome.state, 'done');
  assert.equal(outcome.completed, 3);
  assert.equal(outcome.accepted, 1);
  assert.equal(outcome.warnings.length, 2);
  assert.match(outcome.warnings[0], /Clip 1 · First.*Pin service timeout/);
  assert.match(outcome.warnings[1], /Clip 2 · First.*Boundary status HTTP 503/);
  assert.equal(state.boxes[1].cut, false, 'continuous clip must stay continuous after readBoundary error');
  assert.equal(state.boxes[1].previews.find((p) => p.target?.kind === 'last').guide.filename, 'err_3.png');

  // If context switches while readBoundary/pinGuide rejects, bail quietly without emitting a warning.
  let ctx = 'proj-A';
  const switchClient = new StillBatchClient({
    readState: () => state,
    context: () => ctx,
    contextFrames: () => 17,
    stillControls: async () => ({adapter: 'pixels'}),
    generateStill: async () => ({
      prompt_id: 'sw1',
      request_id: 'swr1',
      state: 'complete',
      images: [{file: {filename: 'sw.png', subfolder: 'h3_previews', type: 'output'}}],
    }),
    pinGuide: async () => {
      ctx = 'proj-B';
      throw new Error('Aborted on project switch');
    },
    writeState: async (next) => { state = structuredClone(next); },
  });
  const switchOutcome = await switchClient.run([items[0]], {autoAccept: true});
  assert.equal(switchOutcome.warnings.length, 0);
  assert.equal(switchOutcome.accepted, 0);
});

test('TimelineHost stillBatchClient onChange guards FrameImages.renderGenerateControls when boxId is null, stale, or throws', async () => {
  const {registerHooks} = await import('node:module');
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.window ??= globalThis;
  globalThis.window.addEventListener ??= () => {};
  globalThis.window.removeEventListener ??= () => {};
  globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
  globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
  globalThis.innerWidth ??= 1280;
  globalThis.innerHeight ??= 800;
  const proto = Object.getPrototypeOf(document.createElement('div'));
  const origCreateElement = document.createElement.bind(document);
  document.createElement = function (...args) {
    const el = origCreateElement(...args);
    if (el.style && typeof el.style.removeProperty !== 'function') {
      el.style.removeProperty = (k) => { delete el.style[k]; };
      el.style.setProperty ??= (k, v) => { el.style[k] = v; };
    }
    return el;
  };
  proto.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
  if (!('validity' in proto)) Object.defineProperty(proto, 'validity', {get: () => ({valid: true})});
  proto.querySelectorAll ??= () => [];
  proto.querySelector ??= () => null;
  proto.setCustomValidity ??= () => {};
  proto.checkValidity ??= () => true;
  proto.focus ??= () => {};

  registerHooks({
    resolve(specifier, context, nextResolve) {
      if (specifier.endsWith('/scripts/app.js')) return {shortCircuit: true, url: 'h3c-batch-mock://app.js'};
      if (specifier.endsWith('/scripts/api.js')) return {shortCircuit: true, url: 'h3c-batch-mock://api.js'};
      return nextResolve(specifier, context);
    },
    load(url, context, nextLoad) {
      if (url === 'h3c-batch-mock://app.js') {
        return {
          shortCircuit: true,
          format: 'module',
          source: `export const app = {
            rootGraph: null, graph: null,
            canvas: { pause_rendering: false, setDirty() {} },
            ui: { settings: { getSettingValue() { return false; }, setSettingValue() {} } },
            registerExtension() {},
            graphToPrompt: async () => ({output: {}, workflow: {nodes: []}}),
          };`,
        };
      }
      if (url === 'h3c-batch-mock://api.js') {
        return {
          shortCircuit: true,
          format: 'module',
          source: `export const api = {
            clientId: 'batch-test-client',
            apiURL(path) { return path; },
            addEventListener() {},
            removeEventListener() {},
            async fetchApi(url, init) {
              (globalThis.__H3C_BATCH_FETCH_CALLS__ ??= []).push({url, init});
              return {ok: true, status: 200, json: async () => ({ok: true}), text: async () => '{"ok":true}'};
            },
          };`,
        };
      }
      return nextLoad(url, context);
    },
  });

  const {TimelineHost} = await import('../../web/h3c_timeline.js');
  const timelineJson = JSON.stringify({version: 1, prompt: '', boxes: [{id: 'b1', frames: 48, cut: true, prompt: 'Scene 1.'}]});
  const graph = {_version: 1, id: 'g-batch', extra: {}, links: new Map(), getNodeById: () => null, _nodes: []};
  const node = {
    id: 7,
    type: 'H3C_Timeline',
    comfyClass: 'H3C_Timeline',
    title: 'H3 Timeline',
    graph,
    inputs: [],
    outputs: [],
    widgets: [
      {name: 'name', value: 'seq_batch'},
      {name: 'timeline', value: timelineJson},
      {name: 'project_id', value: ''},
      {name: 'width', value: 768},
      {name: 'height', value: 448},
      {name: 'context_frames', value: 17},
      {name: 'carry_audio', value: true},
      {name: 'ref_image_size', value: 768},
      {name: 'audio_context_frames', value: 17},
    ],
    properties: {},
    size: [420, 200],
    computeSize: () => [420, 200],
    setSize(size) { this.size = size; },
    setDirtyCanvas() {},
    addOutput(name, type) { this.outputs.push({name, type}); },
    addDOMWidget(name, type, element, options) {
      const w = {name, type, element, options: {...options}};
      this.widgets.push(w);
      return w;
    },
    addWidget(type, name, value, callback, options) {
      const w = {type, name, value, callback, options: {...options}};
      this.widgets.push(w);
      return w;
    },
  };
  graph._nodes.push(node);

  const host = new TimelineHost(node);
  try {
    let renderCalls = 0;
    let progressCalls = 0;
    const origShowProgress = host.showProgress.bind(host);
    host.showProgress = () => { progressCalls++; origShowProgress(); };

    // 1. FrameImages never opened (boxId === null) -> skipped cleanly.
    host.editor.frameImages.boxId = null;
    host.editor.frameImages.renderGenerateControls = () => { renderCalls++; throw new Error('must not be called when null'); };
    assert.doesNotThrow(() => host.stillBatchClient.onChange());
    assert.equal(renderCalls, 0);
    assert.equal(progressCalls, 1);

    // 2. Stale boxId from another project -> skipped cleanly.
    host.editor.frameImages.boxId = 'stale-other-project-box';
    assert.doesNotThrow(() => host.stillBatchClient.onChange());
    assert.equal(renderCalls, 0);
    assert.equal(progressCalls, 2);

    // 3. Valid boxId, but renderGenerateControls throws (e.g. removed shot target) -> caught cleanly and showProgress still runs.
    host.editor.frameImages.boxId = 'b1';
    host.editor.frameImages.renderGenerateControls = () => { renderCalls++; throw new Error('removed target'); };
    assert.doesNotThrow(() => host.stillBatchClient.onChange());
    assert.equal(renderCalls, 1);
    assert.equal(progressCalls, 3);

    // 4. Valid boxId and healthy renderGenerateControls -> called normally.
    host.editor.frameImages.renderGenerateControls = () => { renderCalls++; };
    assert.doesNotThrow(() => host.stillBatchClient.onChange());
    assert.equal(renderCalls, 2);
    assert.equal(progressCalls, 4);

    // 5. ownedPromptIds includes stillBatchClient.batch.currentPromptId while directOnlyPromptIds stays isolated.
    host.serverBatch = {current_prompt_id: 'server-batch-pid'};
    host.directPromptIds.add('direct-pid');
    host.stillBatchClient.batch = {
      state: 'running',
      items: [{key: 'b1:first', boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'}],
      index: 0,
      total: 1,
      completed: 0,
      accepted: 0,
      skipped: 0,
      current: {key: 'b1:first', boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'},
      currentPromptId: 'still-batch-pid',
      stop: false,
      warnings: [],
    };
    const owned = host.ownedPromptIds();
    assert.equal(owned.has('still-batch-pid'), true);
    assert.equal(owned.has('server-batch-pid'), true);
    assert.equal(owned.has('direct-pid'), true);
    const directOnly = host.directOnlyPromptIds();
    assert.equal(directOnly.has('direct-pid'), true);
    assert.equal(directOnly.has('server-batch-pid'), false);

    // 6. showProgress({progressOnly: true}) refreshes StillBatchControl while a still batch is active.
    let stillRenderCalls = 0;
    const origStillRender = host.editor.stillBatch.render.bind(host.editor.stillBatch);
    host.editor.stillBatch.render = () => { stillRenderCalls++; origStillRender(); };
    origShowProgress({progressOnly: true});
    assert.equal(stillRenderCalls, 1);

    // 7. TimelineHost and editor.host expose retryStillBatch, skipStillBatchItem, cancelStillBatch.
    assert.equal(typeof host.retryStillBatch, 'function');
    assert.equal(typeof host.skipStillBatchItem, 'function');
    assert.equal(typeof host.cancelStillBatch, 'function');
    assert.equal(typeof host.editor.host.retryStillBatch, 'function');
    assert.equal(typeof host.editor.host.skipStillBatchItem, 'function');
    assert.equal(typeof host.editor.host.cancelStillBatch, 'function');

    // 8. Cancelling a running still batch interrupts currentPromptId via scoped stopScopedRuns (/queue delete + /interrupt with prompt_id).
    globalThis.__H3C_BATCH_FETCH_CALLS__ = [];
    host.cancelStillBatch();
    await new Promise((r) => setTimeout(r, 0));
    const queueCall = globalThis.__H3C_BATCH_FETCH_CALLS__.find((c) => c.url === '/queue');
    const interruptCall = globalThis.__H3C_BATCH_FETCH_CALLS__.find((c) => c.url === '/interrupt');
    assert.ok(queueCall, 'scoped cancel must delete prompt from /queue');
    assert.deepEqual(JSON.parse(queueCall.init.body), {delete: ['still-batch-pid']});
    assert.ok(interruptCall, 'scoped cancel must interrupt prompt via /interrupt');
    assert.deepEqual(JSON.parse(interruptCall.init.body), {prompt_id: 'still-batch-pid'});

    host.stillBatchClient.batch.state = 'paused';
    const cancelOutcome = host.cancelStillBatch();
    assert.equal(cancelOutcome.state, 'cancelled');
    assert.equal(host.stillBatch(), null);
  } finally {
    node.onRemoved?.();
  }
});

test('StillBatchControl renders live telemetry, fractional progress, warning pills, and inline Retry/Skip/Cancel when paused', async () => {
  const state = makeTimeline([
    {id: 'b1', frames: 48, cut: true, prompt: 'First clip.'},
    {id: 'b2', frames: 48, cut: true, prompt: 'Second clip.'},
  ]);
  let activeBatch = {
    state: 'running',
    items: [
      {key: 'b1:first', boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'},
      {key: 'b1:last', boxId: 'b1', target: {kind: 'last'}, label: 'Clip 1 · Last'},
      {key: 'b2:first', boxId: 'b2', target: {kind: 'first'}, label: 'Clip 2 · First'},
    ],
    index: 1,
    total: 3,
    completed: 1,
    accepted: 0,
    skipped: 0,
    current: {key: 'b1:last', boxId: 'b1', target: {kind: 'last'}, label: 'Clip 1 · Last'},
    currentPromptId: 'still-live-1',
    stop: false,
    warnings: [],
  };
  let liveWatch = {
    running: true,
    promptId: 'still-live-1',
    nodeId: '7',
    step: 10,
    total: 20,
    startedAt: Date.now() - 12000,
    lastEventAt: Date.now(),
    stepMs: 1000,
    connection: 'connected',
  };
  let retried = 0;
  let skipped = 0;
  let cancelled = 0;
  const host = {
    context: () => 17,
    connected: () => ({images: []}),
    referenceContext: () => 'g-ui',
    stillBatch: () => activeBatch,
    stillBatchOutcome: () => null,
    watch: () => liveWatch,
    titleOf: (id) => (id === '7' ? 'KSampler' : ''),
    nodeTypeOf: () => 'KSampler',
    startStillBatch: async () => null,
    stopStillBatch: () => {},
    retryStillBatch: async () => { retried++; return {state: 'done', completed: 3, total: 3, accepted: 0, skipped: 0, warnings: []}; },
    skipStillBatchItem: async () => { skipped++; return {state: 'done', completed: 2, total: 3, accepted: 0, skipped: 1, warnings: []}; },
    cancelStillBatch: () => { cancelled++; activeBatch = null; return {state: 'cancelled', completed: 1, total: 3, accepted: 0, skipped: 0, warnings: []}; },
  };
  const editor = {host, state, selected: 0, readOnly: [], status: null};
  const control = new StillBatchControl(editor);
  control.open();

  // Running state: fractional progress 1 + 10/20 = 1.5, live stage & step telemetry.
  assert.equal(control.progressEl.max, 3);
  assert.equal(control.progressEl.value, 1.5);
  assert.match(control.progressTextEl.textContent, /Sampling/);
  assert.match(control.progressTextEl.textContent, /step 10 of 20/);
  assert.match(control.statusEl.textContent, /step 10 of 20/);
  assert.equal(control.progressWarnEl.hidden, true);
  assert.equal(control.dialogRetryButton.hidden, true);
  assert.equal(control.stopButton.hidden, false);
  assert.equal(control.stopButton.disabled, false);
  assert.equal(control.stopButton.textContent, 'Stop after current');
  assert.equal(control.cancelButton.hidden, false);
  assert.equal(control.cancelButton.disabled, false);
  assert.equal(control.cancelButton.textContent, 'Cancel now');
  assert.match(control.cancelButton.title, /Interrupt/i);
  assert.equal(control.dialogStopButton.hidden, false);
  assert.equal(control.dialogStopButton.disabled, false);
  assert.equal(control.dialogStopButton.textContent, 'Stop after current');
  assert.equal(control.dialogCancelButton.hidden, false);
  assert.equal(control.dialogCancelButton.disabled, false);
  assert.equal(control.dialogCancelButton.textContent, 'Cancel now');
  assert.match(control.dialogCancelButton.title, /Interrupt/i);

  // Stopping state (soft stop requested): Stop after current disables, Cancel now stays enabled to escalate.
  activeBatch = {...activeBatch, stop: true};
  control.render();
  assert.equal(control.stopButton.hidden, false);
  assert.equal(control.stopButton.disabled, true);
  assert.equal(control.stopButton.textContent, 'Stopping…');
  assert.equal(control.cancelButton.hidden, false);
  assert.equal(control.cancelButton.disabled, false);
  assert.equal(control.cancelButton.textContent, 'Cancel now');
  assert.equal(control.dialogStopButton.hidden, false);
  assert.equal(control.dialogStopButton.disabled, true);
  assert.equal(control.dialogStopButton.textContent, 'Stopping…');
  assert.equal(control.dialogCancelButton.hidden, false);
  assert.equal(control.dialogCancelButton.disabled, false);
  assert.equal(control.dialogCancelButton.textContent, 'Cancel now');
  activeBatch = {...activeBatch, stop: false};

  // Reconnecting state surfaces warning pill in dialog and toolbar.
  liveWatch = {...liveWatch, connection: 'reconnecting'};
  control.render();
  assert.equal(control.progressWarnEl.hidden, false);
  assert.match(control.progressWarnEl.textContent, /Reconnecting…/);
  assert.equal(control.toolbarWarnEl.hidden, false);

  // Paused state highlights failed row and exposes Retry, Skip, Cancel controls.
  activeBatch = {
    ...activeBatch,
    state: 'paused',
    currentPromptId: null,
    failedItem: {key: 'b1:last', boxId: 'b1', target: {kind: 'last'}, label: 'Clip 1 · Last'},
    error: 'CUDA out of memory',
  };
  control.render();
  const failedRow = findAll(control.listEl, (n) => n.dataset?.key === 'b1:last')[0];
  assert.ok(failedRow.classList.contains('is-failed'));
  assert.equal(control.progressAlertEl.hidden, false);
  assert.match(control.progressAlertEl.textContent, /Clip 1 · Last failed: CUDA out of memory/);
  assert.match(control.progressAlertEl.textContent, /skip to Clip 2 · First/);
  assert.equal(control.dialogRetryButton.hidden, false);
  assert.equal(control.dialogSkipButton.hidden, false);
  assert.equal(control.dialogCancelButton.hidden, false);
  assert.equal(control.dialogCancelButton.disabled, false);
  assert.equal(control.dialogCancelButton.textContent, 'Cancel');
  assert.match(control.dialogCancelButton.title, /Cancel remaining/i);
  assert.equal(control.retryButton.hidden, false);
  assert.equal(control.skipButton.hidden, false);
  assert.equal(control.cancelButton.hidden, false);
  assert.equal(control.cancelButton.disabled, false);
  assert.equal(control.cancelButton.textContent, 'Cancel');
  assert.match(control.cancelButton.title, /Cancel remaining/i);

  await control.retry();
  assert.equal(retried, 1);
  await control.skip();
  assert.equal(skipped, 1);
  control.cancel();
  assert.equal(cancelled, 1);
  assert.match(control.statusEl.textContent, /Cancelled after 1 of 3 stills/);

  // Idle state hides both cancel buttons.
  assert.equal(control.cancelButton.hidden, true);
  assert.equal(control.dialogCancelButton.hidden, true);
  control.destroy();
});

test('StillBatchControl hides running Cancel now when host omits cancelStillBatch and escalates soft stop when present', () => {
  const state = makeTimeline([
    {id: 'b1', frames: 48, cut: true, prompt: 'Opening'},
    {id: 'b2', frames: 48, cut: true, prompt: 'Follow'},
  ]);
  let activeBatch = {
    state: 'running',
    items: [{key: 'b1:first', boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'}],
    index: 0,
    total: 1,
    completed: 0,
    accepted: 0,
    skipped: 0,
    current: {key: 'b1:first', boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'},
    currentPromptId: 'still-live-2',
    stop: false,
    warnings: [],
  };

  // Host without cancelStillBatch hides cancel buttons in both running and paused states.
  const hostWithoutCancel = {
    context: () => 17,
    connected: () => ({images: []}),
    referenceContext: () => 'g-no-cancel',
    stillBatch: () => activeBatch,
    stillBatchOutcome: () => null,
    watch: () => null,
    startStillBatch: async () => null,
    stopStillBatch: () => {},
  };
  const controlNoCancel = new StillBatchControl({host: hostWithoutCancel, state, selected: 0, readOnly: [], status: null});
  controlNoCancel.open();
  assert.equal(controlNoCancel.stopButton.hidden, false);
  assert.equal(controlNoCancel.dialogStopButton.hidden, false);
  assert.equal(controlNoCancel.cancelButton.hidden, true);
  assert.equal(controlNoCancel.dialogCancelButton.hidden, true);

  activeBatch = {...activeBatch, state: 'paused', failedItem: activeBatch.current, error: 'Failed'};
  controlNoCancel.render();
  assert.equal(controlNoCancel.cancelButton.hidden, true);
  assert.equal(controlNoCancel.dialogCancelButton.hidden, true);
  controlNoCancel.destroy();

  // Host with cancelStillBatch allows escalating from Stop after current to Cancel now.
  activeBatch = {...activeBatch, state: 'running', failedItem: null, error: '', stop: false, cancelling: false};
  let stopped = 0;
  let cancelled = 0;
  const hostWithCancel = {
    ...hostWithoutCancel,
    referenceContext: () => 'g-with-cancel',
    stopStillBatch: () => { stopped++; activeBatch = {...activeBatch, stop: true}; },
    cancelStillBatch: () => { cancelled++; activeBatch = {...activeBatch, stop: true, cancelling: true}; return null; },
  };
  const control = new StillBatchControl({host: hostWithCancel, state, selected: 0, readOnly: [], status: null});
  control.open();
  control.stopButton.dispatchEvent({type: 'click'});
  assert.equal(stopped, 1);
  assert.equal(control.stopButton.disabled, true);
  assert.equal(control.dialogStopButton.disabled, true);
  assert.equal(control.cancelButton.hidden, false);
  assert.equal(control.cancelButton.disabled, false);
  assert.equal(control.dialogCancelButton.hidden, false);
  assert.equal(control.dialogCancelButton.disabled, false);

  control.dialogCancelButton.dispatchEvent({type: 'click'});
  assert.equal(cancelled, 1);
  assert.equal(control.cancelButton.hidden, false);
  assert.equal(control.cancelButton.disabled, true);
  assert.equal(control.cancelButton.textContent, 'Cancelling…');
  assert.equal(control.dialogCancelButton.hidden, false);
  assert.equal(control.dialogCancelButton.disabled, true);
  assert.equal(control.dialogCancelButton.textContent, 'Cancelling…');
  assert.match(control.progressTextEl.textContent, /cancelling…/);
  assert.match(control.statusEl.textContent, /cancelling…/);

  activeBatch = null;
  control.render();
  assert.equal(control.cancelButton.hidden, true);
  assert.equal(control.dialogCancelButton.hidden, true);
  control.destroy();
});

test('StillBatchClient + StillBatchControl show Cancelling…, guard double-clicks, and re-enable Cancel now on interrupt error', async () => {
  const state = makeTimeline([
    {id: 'b1', frames: 48, cut: true, prompt: 'Opening'},
  ]);
  const interruptCalls = [];
  let interruptAttempt = 0;
  let settleFirstInterrupt;
  let settleSecondInterrupt;
  let control;

  const client = new StillBatchClient({
    readState: () => state,
    context: () => 'g-real-cancel',
    contextFrames: () => 17,
    stillControls: async () => ({adapter: 'pixels'}),
    pollMs: 60000,
    generateStill: async (req) => {
      const receipt = {
        prompt_id: 'p-real-cancel-1',
        request_id: 'r-real-cancel-1',
        box: req.box,
        target: structuredClone(req.target),
        state: 'queued',
      };
      state.still_requests = [receipt];
      return structuredClone(receipt);
    },
    interruptPrompt: (promptId) => {
      interruptCalls.push(promptId);
      interruptAttempt += 1;
      if (interruptAttempt === 1) {
        return new Promise((_resolve, reject) => {
          settleFirstInterrupt = () => reject(new Error('HTTP 503'));
        });
      }
      return new Promise((resolve) => {
        settleSecondInterrupt = resolve;
      });
    },
    recoverStills: async () => 0,
    onChange: () => control?.render(),
  });

  const host = {
    context: () => 17,
    connected: () => ({images: []}),
    referenceContext: () => 'g-real-cancel',
    stillBatch: () => client.batch,
    stillBatchOutcome: () => client.lastOutcome,
    watch: () => null,
    startStillBatch: (items, opts) => client.run(items, opts),
    stopStillBatch: () => client.stopAfterCurrent(),
    cancelStillBatch: () => client.cancel(),
  };
  control = new StillBatchControl({host, state, selected: 0, readOnly: [], status: null});
  control.open();

  const runPromise = client.run([{boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'}]);
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(client.batch?.currentPromptId, 'p-real-cancel-1');
  assert.equal(control.cancelButton.disabled, false);
  assert.equal(control.dialogCancelButton.disabled, false);

  // First click enters Cancelling… state immediately and guards double-clicks while in flight.
  control.dialogCancelButton.dispatchEvent({type: 'click'});
  control.cancelButton.dispatchEvent({type: 'click'});
  client.cancel();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(interruptCalls.length, 1, 'double-click while interrupt is in flight must not re-fire interruptPrompt');
  assert.equal(client.batch.cancelling, true);
  assert.equal(control.cancelButton.disabled, true);
  assert.equal(control.cancelButton.textContent, 'Cancelling…');
  assert.equal(control.dialogCancelButton.disabled, true);
  assert.equal(control.dialogCancelButton.textContent, 'Cancelling…');
  assert.match(control.progressTextEl.textContent, /cancelling…/);

  // Interrupt failure resets batch.cancelling, restores batch.stop (no graceful stop was requested),
  // surfaces the interrupt error in dialog and toolbar, and re-enables Cancel now for retry.
  settleFirstInterrupt();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(client.batch.cancelling, false);
  assert.equal(client.batch.stop, false);
  assert.equal(control.stopButton.disabled, false);
  assert.equal(control.stopButton.textContent, 'Stop after current');
  assert.equal(control.dialogStopButton.disabled, false);
  assert.equal(control.dialogStopButton.textContent, 'Stop after current');
  assert.equal(control.cancelButton.disabled, false);
  assert.equal(control.cancelButton.textContent, 'Cancel now');
  assert.equal(control.dialogCancelButton.disabled, false);
  assert.equal(control.dialogCancelButton.textContent, 'Cancel now');
  assert.equal(control.progressAlertEl.hidden, false);
  assert.match(control.progressAlertEl.textContent, /Could not interrupt still:.*temporarily unavailable or busy/i);
  assert.match(control.statusEl.textContent, /Could not interrupt still:.*temporarily unavailable or busy/i);

  // Retry Cancel now succeeds; even after HTTP POST resolves before ComfyUI settles, duplicate cancel() is a no-op.
  control.dialogCancelButton.dispatchEvent({type: 'click'});
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(interruptCalls.length, 2);
  assert.equal(client.batch.cancelling, true);
  assert.equal(control.dialogCancelButton.disabled, true);
  assert.equal(control.dialogCancelButton.textContent, 'Cancelling…');

  settleSecondInterrupt();
  await new Promise((r) => setTimeout(r, 10));
  // Batch is still active because receipt hasn't transitioned to cancelled yet.
  assert.ok(client.batch);
  assert.equal(client.batch.cancelling, true);
  client.cancel();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(interruptCalls.length, 2, 'must not re-fire interruptPrompt after prior interrupt already succeeded for this promptId');

  // ComfyUI finally reports cancelled receipt -> batch finishes cleanly.
  state.still_requests[0].state = 'cancelled';
  client.notifySettled('p-real-cancel-1');
  const outcome = await runPromise;
  assert.equal(outcome.state, 'stopped');
  assert.equal(client.batch, null);
  assert.equal(control.cancelButton.hidden, true);
  assert.equal(control.dialogCancelButton.hidden, true);
  control.destroy();
});

test('StillBatchControl preserves keyboard focus when stop/cancel buttons are disabled or hidden', () => {
  const state = makeTimeline([
    {id: 'b1', frames: 48, cut: true, prompt: 'Opening'},
  ]);
  let activeBatch = {
    state: 'running',
    items: [{key: 'b1:first', boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'}],
    index: 0,
    total: 1,
    completed: 0,
    accepted: 0,
    skipped: 0,
    current: {key: 'b1:first', boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'},
    currentPromptId: 'still-focus-1',
    stop: false,
    cancelling: false,
    warnings: [],
  };
  const host = {
    context: () => 17,
    connected: () => ({images: []}),
    hasStillImageInput: () => true,
    referenceContext: () => 'g-focus',
    stillBatch: () => activeBatch,
    stillBatchOutcome: () => null,
    watch: () => null,
    startStillBatch: async () => null,
    stopStillBatch: () => { activeBatch = {...activeBatch, stop: true}; },
    cancelStillBatch: () => { activeBatch = {...activeBatch, stop: true, cancelling: true}; return null; },
  };
  const control = new StillBatchControl({host, state, selected: 0, readOnly: [], status: null});
  const wireFocus = (node) => {
    node.focus = () => {
      if (!node.hidden && !node.disabled) {
        globalThis.document.activeElement = node;
      }
    };
  };
  for (const node of [
    control.root,
    control.button,
    control.stopButton,
    control.retryButton,
    control.skipButton,
    control.cancelButton,
    control.closeTopButton,
    control.dialogStopButton,
    control.dialogCancelButton,
    control.dialogRetryButton,
    control.dialogSkipButton,
    control.runButton,
  ]) {
    wireFocus(node);
  }
  const prevActive = globalThis.document.activeElement;
  try {
    control.open();

    // Dialog: focusing dialogStopButton and clicking Stop shifts focus to dialogCancelButton.
    control.dialogStopButton.focus();
    assert.equal(document.activeElement, control.dialogStopButton);
    control.stop();
    assert.equal(document.activeElement, control.dialogCancelButton);

    // Dialog: focusing dialogCancelButton and clicking Cancel now shifts focus to closeTopButton (runButton is disabled).
    control.dialogCancelButton.focus();
    assert.equal(document.activeElement, control.dialogCancelButton);
    control.cancel();
    assert.equal(document.activeElement, control.closeTopButton);

    // Dialog: when batch finishes to idle while dialogCancelButton had focus (e.g. paused -> idle), shifts focus to runButton.
    activeBatch = {...activeBatch, state: 'paused', stop: false, cancelling: false, failedItem: activeBatch.current, error: 'Err'};
    control.render();
    control.dialogCancelButton.focus();
    assert.equal(document.activeElement, control.dialogCancelButton);
    activeBatch = null;
    control.render();
    assert.equal(document.activeElement, control.runButton);

    // Toolbar: focusing stopButton and clicking Stop shifts focus to cancelButton.
    control.close();
    activeBatch = {
      state: 'running',
      items: [{key: 'b1:first', boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'}],
      index: 0,
      total: 1,
      completed: 0,
      accepted: 0,
      skipped: 0,
      current: {key: 'b1:first', boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'},
      currentPromptId: 'still-focus-2',
      stop: false,
      cancelling: false,
      warnings: [],
    };
    control.render();
    control.stopButton.focus();
    assert.equal(document.activeElement, control.stopButton);
    control.stop();
    assert.equal(document.activeElement, control.cancelButton);

    // Toolbar: focusing cancelButton and clicking Cancel now shifts focus to button.
    control.cancelButton.focus();
    assert.equal(document.activeElement, control.cancelButton);
    control.cancel();
    assert.equal(document.activeElement, control.button);

    // Toolbar: focusing cancelButton in paused state then going idle shifts focus to button.
    activeBatch = {...activeBatch, state: 'paused', stop: false, cancelling: false, failedItem: activeBatch.current, error: 'Err'};
    control.render();
    control.cancelButton.focus();
    assert.equal(document.activeElement, control.cancelButton);
    activeBatch = null;
    control.render();
    assert.equal(document.activeElement, control.button);
  } finally {
    globalThis.document.activeElement = prevActive;
    control.destroy();
  }
});

test('Studio._syncStillBatchActivity displays live telemetry, stall/reconnect pill, and inline Retry/Skip/Cancel when paused', async () => {
  const {Studio} = await import('../../web/h3c_studio.mjs');
  const studio = Object.create(Studio.prototype);
  studio._activityOverride = null;
  studio._stillBatchActivity = false;
  studio.activity = document.createElement('div');
  studio.connectionPill = Object.assign(document.createElement('span'), {hidden: true});
  studio.progressEl = document.createElement('span');
  studio.stopButton = Object.assign(document.createElement('button'), {hidden: true});
  studio.writerCancel = document.createElement('span');
  studio.writerMessage = document.createElement('span');
  studio.activityStopBtn = Object.assign(document.createElement('button'), {hidden: true});
  studio.stillBatchRetryBtn = Object.assign(document.createElement('button'), {hidden: true});
  studio.stillBatchSkipBtn = Object.assign(document.createElement('button'), {hidden: true});
  studio.stillBatchCancelBtn = Object.assign(document.createElement('button'), {hidden: true});
  studio.activityActionBtn = Object.assign(document.createElement('button'), {hidden: true});

  let activeBatch = {
    state: 'running',
    completed: 2,
    total: 6,
    current: {label: 'Clip 3 · First'},
    currentPromptId: 'sb-1',
    stop: false,
  };
  let watch = {
    running: true,
    promptId: 'sb-1',
    nodeId: '9',
    step: 5,
    total: 20,
    startedAt: Date.now() - 8000,
    lastEventAt: Date.now(),
    stepMs: 1000,
    connection: 'reconnecting',
  };
  const host = {
    stillBatch: () => activeBatch,
    watch: () => watch,
    titleOf: () => 'KSampler',
    nodeTypeOf: () => 'KSampler',
    stopStillBatch: () => {},
  };

  studio._syncStillBatchActivity(host, watch);
  assert.match(studio.writerMessage.textContent, /Generating stills \(2\/6\) · Clip 3 · First · Sampling · step 5 of 20/);
  assert.equal(studio.connectionPill.hidden, false);
  assert.match(studio.connectionPill.textContent, /Reconnecting…/);
  assert.equal(studio.stillBatchRetryBtn.hidden, true);

  activeBatch = {
    state: 'paused',
    completed: 2,
    total: 6,
    skipped: 0,
    failedItem: {label: 'Clip 3 · First'},
    error: 'CUDA out of memory',
  };
  studio._syncStillBatchActivity(host, watch);
  assert.match(studio.writerMessage.textContent, /Paused on Clip 3 · First \(2 of 6 done\)/);
  assert.match(studio.writerMessage.textContent, /CUDA out of memory/);
  assert.equal(studio.activity.classList.contains('is-error'), true);
  assert.equal(studio.stillBatchRetryBtn.hidden, false);
  assert.equal(studio.stillBatchSkipBtn.hidden, false);
  assert.equal(studio.stillBatchCancelBtn.hidden, false);
  assert.equal(studio.activityStopBtn.hidden, true);
});

test('still batch skips looped last clip Last target in collection, run(), and auto-accept', async () => {
  let state = makeTimeline([
    {id: 'b1', frames: 48, cut: true, prompt: 'Opening.'},
    {id: 'b2', frames: 48, cut: true, prompt: 'Closing loop.', loop_to_start: true},
  ]);
  const entries = collectStillBatchEntries(state, {context: 17});
  const b2Last = entries.find((e) => e.key === 'b2:last');
  assert.ok(b2Last);
  assert.equal(b2Last.eligible, false);
  assert.equal(b2Last.disabledLoopLast, true);
  assert.equal(b2Last.disabledContinuousLast, false);
  assert.equal(b2Last.status, 'disabled');
  assert.equal(b2Last.statusLabel, 'Loop → Clip 1 First');
  assert.match(b2Last.ineligibleReason, /Loop to start uses Clip 1 First/);

  const selected = selectBatchKeys(entries, {scope: 'all'});
  assert.equal(selected.has('b2:last'), false);
  assert.deepEqual([...selected], ['b1:first', 'b1:last', 'b2:first']);

  // If loop_to_start is turned on mid-batch before b2:last executes, run() skips it cleanly.
  const generated = [];
  const client = new StillBatchClient({
    readState: () => state,
    context: () => 'ctx-loop',
    contextFrames: () => 17,
    stillControls: async () => ({adapter: 'pixels'}),
    generateStill: async (req) => {
      generated.push(`${req.box}:${req.target.kind}`);
      return {
        prompt_id: `p_${generated.length}`,
        request_id: `r_${generated.length}`,
        state: 'complete',
        images: [{file: {filename: `f_${generated.length}.png`, subfolder: 'h3_previews', type: 'output'}}],
      };
    },
    writeState: async (next) => { state = structuredClone(next); },
  });
  const outcome = await client.run([
    {boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'},
    {boxId: 'b2', target: {kind: 'last'}, label: 'Clip 2 · Last'},
  ]);
  assert.deepEqual(generated, ['b1:first']);
  assert.equal(outcome.completed, 1);
  assert.equal(outcome.skipped, 1);

  // _tryAutoAccept directly refuses looped Last with a specific Loop to start warning.
  const auto = await client._tryAutoAccept(
    {boxId: 'b2', target: {kind: 'last'}, label: 'Clip 2 · Last'},
    {file: {filename: 'cand.png', subfolder: 'h3_previews', type: 'output'}},
    'ctx-loop',
  );
  assert.equal(auto.accepted, false);
  assert.match(auto.warning, /Loop to start/);
});

test('StillBatchClient pauses with missing_receipt after bounded consecutive missing polls and preserves completed candidates', async () => {
  const state = makeTimeline([
    {id: 'b1', frames: 48, cut: true, prompt: 'First shot.'},
    {id: 'b2', frames: 48, cut: true, prompt: 'Second shot.'},
  ]);
  let recoverCalls = 0;
  let seq = 0;
  const client = new StillBatchClient({
    readState: () => state,
    context: () => 'ctx-miss',
    contextFrames: () => 17,
    stillControls: async () => ({adapter: 'pixels'}),
    pollMs: 1,
    maxMissingReceiptPolls: 3,
    generateStill: async (req) => {
      seq += 1;
      if (seq === 1) {
        return {
          prompt_id: 'pm-1',
          request_id: 'rm-1',
          state: 'complete',
          images: [{file: {filename: 'done1.png', subfolder: 'h3_previews', type: 'output'}}],
        };
      }
      // Second receipt is queued, then pruned/missing from state.still_requests.
      return {
        prompt_id: 'pm-2',
        request_id: 'rm-2',
        box: req.box,
        target: structuredClone(req.target),
        state: 'queued',
      };
    },
    recoverStills: async () => {
      recoverCalls += 1;
      state.still_requests = [];
    },
  });

  const keepAlive = setInterval(() => {}, 10);
  let outcome;
  try {
    outcome = await client.run([
      {boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'},
      {boxId: 'b2', target: {kind: 'first'}, label: 'Clip 2 · First'},
    ]);
  } finally {
    clearInterval(keepAlive);
  }
  assert.equal(outcome.state, 'paused');
  assert.equal(outcome.completed, 1, 'earlier completed candidate count must be preserved');
  assert.equal(outcome.failedLabel, 'Clip 2 · First');
  assert.match(outcome.error, /receipt disappeared/i);
  assert.equal(recoverCalls, 3, 'must bound consecutive missing-receipt polls instead of spinning forever');
  assert.equal(client.paused, true);
  assert.equal(client.batch.errorState, 'missing_receipt');

  const cancelled = client.cancel();
  assert.equal(cancelled.state, 'cancelled');
  assert.equal(cancelled.completed, 1);
  assert.equal(client.batch, null);
});

test('StillBatchClient.cancel() interrupts active currentPromptId via scoped callback and keeps completed candidates', async () => {
  const state = makeTimeline([
    {id: 'b1', frames: 48, cut: true, prompt: 'First shot.'},
    {id: 'b2', frames: 48, cut: true, prompt: 'Second shot.'},
  ]);
  const interrupted = [];
  let seq = 0;
  let client;
  client = new StillBatchClient({
    readState: () => state,
    context: () => 'ctx-cancel',
    contextFrames: () => 17,
    stillControls: async () => ({adapter: 'pixels'}),
    pollMs: 60000,
    generateStill: async (req) => {
      seq += 1;
      if (seq === 1) {
        return {
          prompt_id: 'pc-1',
          request_id: 'rc-1',
          state: 'complete',
          images: [{file: {filename: 'c1.png', subfolder: 'h3_previews', type: 'output'}}],
        };
      }
      const receipt = {
        prompt_id: 'pc-2',
        request_id: 'rc-2',
        box: req.box,
        target: structuredClone(req.target),
        state: 'queued',
      };
      state.still_requests = [receipt];
      setTimeout(() => client.cancel(), 5);
      return structuredClone(receipt);
    },
    interruptPrompt: async (promptId) => {
      interrupted.push(promptId);
      const row = state.still_requests.find((r) => r.prompt_id === promptId);
      if (row) row.state = 'cancelled';
    },
    recoverStills: async () => 0,
  });

  const outcome = await client.run([
    {boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'},
    {boxId: 'b2', target: {kind: 'first'}, label: 'Clip 2 · First'},
  ]);
  assert.deepEqual(interrupted, ['pc-2']);
  assert.equal(outcome.state, 'stopped');
  assert.equal(outcome.completed, 1, 'completed candidates must be preserved on cancel');
  assert.equal(client.batch, null);
});

test('Studio._syncStillBatchActivity keeps Cancel visible when batch.stop is true and guards Retry/Skip with shared lock and error surfacing', async () => {
  const {Studio} = await import('../../web/h3c_studio.mjs');
  const prevWindow = globalThis.window;
  const prevMatchMedia = globalThis.matchMedia;
  const prevMutationObserver = globalThis.MutationObserver;
  const prevInnerWidth = globalThis.innerWidth;
  const prevInnerHeight = globalThis.innerHeight;
  const proto = Object.getPrototypeOf(document.createElement('div'));
  const prevClick = proto.click;
  globalThis.window = globalThis;
  globalThis.window.addEventListener ??= () => {};
  globalThis.window.removeEventListener ??= () => {};
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
  globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
  globalThis.innerWidth = 1280;
  globalThis.innerHeight = 800;
  proto.click = function click() {
    if (!this.disabled) {
      this.dispatchEvent({type: 'click', target: this, currentTarget: this, bubbles: true, preventDefault() {}, stopPropagation() {}});
    }
  };

  try {
    const studio = new Studio();
    const flush = () => new Promise((r) => setTimeout(r, 0));

    let cancelCalls = 0;
    let retryCalls = 0;
    let skipCalls = 0;
    let rejectRetry = null;
    let rejectSkip = null;
    let activeBatch = {
      state: 'running',
      completed: 1,
      total: 4,
      current: {label: 'Clip 2 · First'},
      currentPromptId: 'sb-active-1',
      stop: true,
    };

    const host = {
      stillBatch: () => activeBatch,
      cancelStillBatch: () => { cancelCalls += 1; },
      stopStillBatch: () => {},
      retryStillBatch: () => {
        retryCalls += 1;
        return new Promise((_res, rej) => { rejectRetry = rej; });
      },
      skipStillBatchItem: () => {
        skipCalls += 1;
        return new Promise((_res, rej) => { rejectSkip = rej; });
      },
    };
    studio.host = host;

    // 1) Even when batch.stop is true, activityStopBtn stays visible and triggers immediate cancelStillBatch().
    studio._syncStillBatchActivity(host);
    assert.equal(studio.activityStopBtn.hidden, false);
    studio.activityStopBtn.click();
    assert.equal(cancelCalls, 1);

    // 2) Paused batch: Retry locks Retry/Skip/Cancel via shared lock and surfaces rejection in activity bar.
    activeBatch = {
      state: 'paused',
      completed: 1,
      total: 4,
      skipped: 0,
      failedItem: {label: 'Clip 2 · First'},
      error: 'OOM',
    };
    studio._syncStillBatchActivity(host);
    assert.equal(studio.stillBatchRetryBtn.hidden, false);
    assert.equal(studio.stillBatchSkipBtn.hidden, false);

    studio.stillBatchRetryBtn.click();
    studio.stillBatchRetryBtn.click();
    studio.stillBatchSkipBtn.click();
    assert.equal(retryCalls, 1);
    assert.equal(skipCalls, 0);
    assert.equal(studio.stillBatchRetryBtn.disabled, true);
    assert.equal(studio.stillBatchRetryBtn.getAttribute('aria-busy'), 'true');
    assert.equal(studio.stillBatchSkipBtn.disabled, true);
    assert.equal(studio.stillBatchCancelBtn.disabled, true);

    rejectRetry(new Error('Recover endpoint 503'));
    await flush();
    assert.equal(studio.stillBatchRetryBtn.disabled, false);
    assert.equal(studio.stillBatchRetryBtn.getAttribute('aria-busy'), null);
    assert.equal(studio.stillBatchSkipBtn.disabled, false);
    assert.equal(studio.stillBatchCancelBtn.disabled, false);
    assert.equal(studio.errorToast.hidden, false);
    assert.match(studio.errorToastText.textContent, /Could not retry still: Recover endpoint 503/);
    assert.equal(studio._stillBatchActivity, true, 'failed Retry must preserve still-batch ownership');
    assert.equal(studio.stillBatchRetryBtn.hidden, false);
    assert.equal(studio.stillBatchSkipBtn.hidden, false);
    assert.equal(studio.stillBatchCancelBtn.hidden, false);

    // 3) Skip also locks via shared lock and surfaces rejection in dismissible error toast without deadlocking activity bar.
    studio.stillBatchSkipBtn.click();
    studio.stillBatchRetryBtn.click();
    assert.equal(skipCalls, 1);
    assert.equal(retryCalls, 1);
    assert.equal(studio.stillBatchSkipBtn.disabled, true);
    assert.equal(studio.stillBatchSkipBtn.getAttribute('aria-busy'), 'true');
    assert.equal(studio.stillBatchRetryBtn.disabled, true);

    rejectSkip(new Error('Timeline locked'));
    await flush();
    assert.equal(studio.stillBatchSkipBtn.disabled, false);
    assert.equal(studio.stillBatchSkipBtn.getAttribute('aria-busy'), null);
    assert.equal(studio.stillBatchRetryBtn.disabled, false);
    assert.equal(studio.errorToast.hidden, false);
    assert.match(studio.errorToastText.textContent, /Could not skip still: Timeline locked/);
    assert.equal(studio._stillBatchActivity, true, 'failed Skip must preserve still-batch ownership');

    // 4) A subsequent successful Retry is NOT ignored by _syncStillBatchActivity and transitions cleanly to running.
    host.retryStillBatch = async () => {
      retryCalls += 1;
      activeBatch = {
        state: 'running',
        completed: 1,
        total: 4,
        current: {label: 'Clip 2 · First'},
        currentPromptId: 'sb-active-2',
        stop: false,
      };
      studio._syncStillBatchActivity(host);
    };
    studio.stillBatchRetryBtn.click();
    await flush();
    assert.equal(studio.errorToast.hidden, true, 'starting a fresh retry clears previous error toast');
    assert.equal(studio.stillBatchRetryBtn.hidden, true);
    assert.equal(studio.stillBatchSkipBtn.hidden, true);
    assert.equal(studio.stillBatchCancelBtn.hidden, true);
    assert.equal(studio.activityStopBtn.hidden, false);

    // 5) After another failed Retry while paused, clicking Cancel cleanly dismisses all still-batch buttons.
    activeBatch = {
      state: 'paused',
      completed: 1,
      total: 4,
      skipped: 0,
      failedItem: {label: 'Clip 2 · First'},
      error: 'OOM',
    };
    studio._syncStillBatchActivity(host);
    host.retryStillBatch = async () => { throw new Error('Still unavailable'); };
    host.cancelStillBatch = () => {
      cancelCalls += 1;
      activeBatch = null;
      studio._syncStillBatchActivity(host);
    };
    studio.stillBatchRetryBtn.click();
    await flush();
    assert.equal(studio.errorToast.hidden, false);
    assert.equal(studio.stillBatchCancelBtn.hidden, false);

    studio.stillBatchCancelBtn.click();
    assert.equal(studio.stillBatchRetryBtn.hidden, true);
    assert.equal(studio.stillBatchSkipBtn.hidden, true);
    assert.equal(studio.stillBatchCancelBtn.hidden, true);
    assert.equal(studio.errorToast.hidden, true);
    assert.equal(studio.activity.classList.contains('h3cx-empty'), true);

    // 6) Non-still-batch showActivity() explicitly hides still-batch buttons so activityDismissBtn stays available.
    activeBatch = {
      state: 'paused',
      completed: 1,
      total: 4,
      skipped: 0,
      failedItem: {label: 'Clip 2 · First'},
      error: 'OOM',
    };
    studio._syncStillBatchActivity(host);
    assert.equal(studio.stillBatchRetryBtn.hidden, false);
    studio.showActivity({text: 'Story error', error: true});
    assert.equal(studio.stillBatchRetryBtn.hidden, true);
    assert.equal(studio.stillBatchSkipBtn.hidden, true);
    assert.equal(studio.stillBatchCancelBtn.hidden, true);
    assert.equal(studio.activityDismissBtn.hidden, false);

    studio.close();
  } finally {
    proto.click = prevClick;
    globalThis.window = prevWindow;
    globalThis.matchMedia = prevMatchMedia;
    globalThis.MutationObserver = prevMutationObserver;
    globalThis.innerWidth = prevInnerWidth;
    globalThis.innerHeight = prevInnerHeight;
  }
});

test('StillBatchClient._drive finishes stopped instead of pausing when batch.stop is true and receipts disappear or fail', async () => {
  const state = makeTimeline([
    {id: 'b1', frames: 48, cut: true, prompt: 'First shot.'},
    {id: 'b2', frames: 48, cut: true, prompt: 'Second shot.'},
  ]);
  let seq = 0;
  let client;
  client = new StillBatchClient({
    readState: () => state,
    context: () => 'ctx-stop-missing',
    contextFrames: () => 17,
    stillControls: async () => ({adapter: 'pixels'}),
    pollMs: 1,
    maxMissingReceiptPolls: 2,
    generateStill: async (req) => {
      seq += 1;
      if (seq === 1) {
        return {
          prompt_id: 'pm-1',
          request_id: 'rm-1',
          state: 'complete',
          images: [{file: {filename: 'm1.png', subfolder: 'h3_previews', type: 'output'}}],
        };
      }
      // Second still is queued, then its receipt disappears while batch.stop is true.
      state.still_requests = [];
      setTimeout(() => client.cancel(), 0);
      return {
        prompt_id: 'pm-2',
        request_id: 'rm-2',
        box: req.box,
        target: structuredClone(req.target),
        state: 'queued',
      };
    },
    recoverStills: async () => 0,
  });

  const keepAlive = setInterval(() => {}, 10);
  let outcome;
  try {
    outcome = await client.run([
      {boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'},
      {boxId: 'b2', target: {kind: 'first'}, label: 'Clip 2 · First'},
    ]);
  } finally {
    clearInterval(keepAlive);
  }
  assert.equal(outcome.state, 'stopped', 'missing receipts with batch.stop must finish stopped, not pause');
  assert.equal(outcome.completed, 1);
  assert.equal(client.paused, false);
  assert.equal(client.batch, null);

  // Also verify batch.stop + receipt transitioning to 'unknown' or 'failed' finishes stopped cleanly.
  for (const terminalOrUnknown of ['unknown', 'failed']) {
    const s2 = makeTimeline([{id: 'b1', frames: 48, cut: true, prompt: 'Shot.'}]);
    let c2;
    c2 = new StillBatchClient({
      readState: () => s2,
      context: () => `ctx-stop-${terminalOrUnknown}`,
      contextFrames: () => 17,
      stillControls: async () => ({adapter: 'pixels'}),
      pollMs: 1,
      generateStill: async (req) => {
        const receipt = {
          prompt_id: `p-${terminalOrUnknown}`,
          request_id: `r-${terminalOrUnknown}`,
          box: req.box,
          target: structuredClone(req.target),
          state: 'queued',
        };
        s2.still_requests = [{...receipt, state: terminalOrUnknown}];
        setTimeout(() => c2.cancel(), 0);
        return receipt;
      },
      recoverStills: async () => 0,
    });
    const ka2 = setInterval(() => {}, 10);
    let out2;
    try {
      out2 = await c2.run([{boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'}]);
    } finally {
      clearInterval(ka2);
    }
    assert.equal(out2.state, 'stopped', `batch.stop with ${terminalOrUnknown} receipt must finish stopped`);
    assert.equal(c2.paused, false);
    assert.equal(c2.batch, null);
  }
});

test('StillBatchClient.cancel() during in-flight generateStill() interrupts once prompt_id resolves and stops cleanly on rejection', async () => {
  // Case A: cancel() called while generateStill() is pending, then generateStill() resolves with queued receipt.
  const state = makeTimeline([{id: 'b1', frames: 48, cut: true, prompt: 'Shot.'}]);
  const interrupted = [];
  let resolveGenerate;
  const client = new StillBatchClient({
    readState: () => state,
    context: () => 'ctx-inflight-cancel',
    contextFrames: () => 17,
    stillControls: async () => ({adapter: 'pixels'}),
    pollMs: 60000,
    generateStill: (req) => new Promise((resolve) => {
      resolveGenerate = () => {
        const receipt = {
          prompt_id: 'p-inflight-1',
          request_id: 'r-inflight-1',
          box: req.box,
          target: structuredClone(req.target),
          state: 'queued',
        };
        state.still_requests = [receipt];
        resolve(structuredClone(receipt));
      };
    }),
    interruptPrompt: async (promptId) => {
      interrupted.push(promptId);
      const row = state.still_requests.find((r) => r.prompt_id === promptId);
      if (row) row.state = 'cancelled';
    },
    recoverStills: async () => 0,
  });

  const runPromise = client.run([{boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'}]);
  // Wait a microtask/tick until generateStill is in flight (currentPromptId is still null).
  await new Promise((r) => setTimeout(r, 5));
  assert.equal(client.batch.currentPromptId, null);
  client.cancel();
  assert.equal(client.batch.stop, true);
  assert.deepEqual(interrupted, []);

  resolveGenerate();
  const outcome = await runPromise;
  assert.deepEqual(interrupted, ['p-inflight-1'], 'interruptPrompt must be called once prompt_id resolves');
  assert.equal(outcome.state, 'stopped');
  assert.equal(client.batch, null);

  // Case B: cancel() called while generateStill() is pending, then generateStill() rejects.
  let rejectGenerate;
  const client2 = new StillBatchClient({
    readState: () => state,
    context: () => 'ctx-inflight-reject',
    contextFrames: () => 17,
    stillControls: async () => ({adapter: 'pixels'}),
    pollMs: 60000,
    generateStill: () => new Promise((_resolve, reject) => {
      rejectGenerate = reject;
    }),
    recoverStills: async () => 0,
  });

  const runPromise2 = client2.run([{boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'}]);
  await new Promise((r) => setTimeout(r, 5));
  client2.cancel();
  rejectGenerate(new Error('Aborted during submit'));
  const outcome2 = await runPromise2;
  assert.equal(outcome2.state, 'stopped', 'generateStill rejection while batch.stop is true must finish stopped');
  assert.equal(client2.paused, false);
  assert.equal(client2.batch, null);
});

test('StillBatchClient.stopAfterCurrent() during in-flight generateStill() finishes active still without interrupting, while reset() still interrupts orphaned prompt', async () => {
  // Case A: stopAfterCurrent() while generateStill() is pending must NOT interrupt the prompt.
  const state = makeTimeline([
    {id: 'b1', frames: 48, cut: true, prompt: 'First shot.'},
    {id: 'b2', frames: 48, cut: true, prompt: 'Second shot.'},
  ]);
  const interrupted = [];
  const submitted = [];
  let resolveGenerate;
  const client = new StillBatchClient({
    readState: () => state,
    context: () => 'ctx-graceful-stop-race',
    contextFrames: () => 17,
    stillControls: async () => ({adapter: 'pixels'}),
    pollMs: 60000,
    generateStill: (req) => {
      submitted.push(req.box);
      return new Promise((resolve) => {
        resolveGenerate = () => {
          const receipt = {
            prompt_id: 'p-graceful-1',
            request_id: 'r-graceful-1',
            box: req.box,
            target: structuredClone(req.target),
            state: 'queued',
          };
          state.still_requests = [receipt];
          resolve(structuredClone(receipt));
        };
      });
    },
    interruptPrompt: async (promptId) => {
      interrupted.push(promptId);
    },
    recoverStills: async () => 0,
  });

  const runPromise = client.run([
    {boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'},
    {boxId: 'b2', target: {kind: 'first'}, label: 'Clip 2 · First'},
  ]);
  await new Promise((r) => setTimeout(r, 5));
  assert.equal(client.batch.currentPromptId, null);

  client.stopAfterCurrent();
  assert.equal(client.batch.stop, true);
  assert.equal(client.batch.cancelling, false);

  resolveGenerate();
  await new Promise((r) => setTimeout(r, 10));
  assert.deepEqual(interrupted, [], 'stopAfterCurrent() must never interrupt the active still render');
  assert.equal(client.batch.currentPromptId, 'p-graceful-1');

  // Active still completes normally and batch stops before starting Clip 2.
  state.still_requests[0].state = 'complete';
  state.still_requests[0].images = [{file: {filename: 'g1.png', subfolder: 'h3_previews', type: 'output'}}];
  client.notifySettled('p-graceful-1');
  const outcome = await runPromise;
  assert.deepEqual(interrupted, []);
  assert.deepEqual(submitted, ['b1']);
  assert.equal(outcome.state, 'stopped');
  assert.equal(outcome.completed, 1);
  assert.equal(client.batch, null);

  // Case B: reset() while generateStill() is pending sets batch.cancelling = true and interrupts the orphaned prompt.
  const resetInterrupted = [];
  let resolveResetGenerate;
  const resetClient = new StillBatchClient({
    readState: () => state,
    context: () => 'ctx-reset-orphan',
    contextFrames: () => 17,
    stillControls: async () => ({adapter: 'pixels'}),
    pollMs: 60000,
    generateStill: (req) => new Promise((resolve) => {
      resolveResetGenerate = () => {
        resolve({
          prompt_id: 'p-orphan-1',
          request_id: 'r-orphan-1',
          box: req.box,
          target: structuredClone(req.target),
          state: 'queued',
        });
      };
    }),
    interruptPrompt: async (promptId) => {
      resetInterrupted.push(promptId);
    },
    recoverStills: async () => 0,
  });

  const resetRun = resetClient.run([{boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'}]);
  await new Promise((r) => setTimeout(r, 5));
  resetClient.reset();
  assert.equal(resetClient.batch, null);
  resolveResetGenerate();
  await resetRun;
  await new Promise((r) => setTimeout(r, 10));
  assert.deepEqual(resetInterrupted, ['p-orphan-1'], 'reset() must interrupt orphaned prompt once receipt arrives');
});

test('StillBatchClient failed interruptPrompt keeps _wait() sleeping, preserves prior stopAfterCurrent, and surfaces error', async () => {
  const state = makeTimeline([
    {id: 'b1', frames: 48, cut: true, prompt: 'First shot.'},
    {id: 'b2', frames: 48, cut: true, prompt: 'Second shot.'},
  ]);
  let recoverCalls = 0;
  let notifyCalls = 0;
  let rejectInterrupt;
  const client = new StillBatchClient({
    readState: () => state,
    context: () => 'ctx-failed-interrupt',
    contextFrames: () => 17,
    stillControls: async () => ({adapter: 'pixels'}),
    pollMs: 60000,
    generateStill: async (req) => {
      const receipt = {
        prompt_id: 'p-fail-int-1',
        request_id: 'r-fail-int-1',
        box: req.box,
        target: structuredClone(req.target),
        state: 'queued',
      };
      state.still_requests = [receipt];
      return structuredClone(receipt);
    },
    interruptPrompt: () => new Promise((_resolve, reject) => {
      rejectInterrupt = reject;
    }),
    recoverStills: async () => {
      recoverCalls += 1;
      return 0;
    },
  });
  const origNotify = client.notifySettled.bind(client);
  client.notifySettled = (promptId) => {
    notifyCalls += 1;
    return origNotify(promptId);
  };

  const runPromise = client.run([
    {boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'},
    {boxId: 'b2', target: {kind: 'first'}, label: 'Clip 2 · First'},
  ]);
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(client.batch.currentPromptId, 'p-fail-int-1');

  // 1) Cancel without prior stopAfterCurrent: failure reverts batch.stop to false and does NOT wake _wait().
  client.cancel();
  assert.equal(client.batch.stop, true);
  assert.equal(client.batch.cancelling, true);
  await Promise.resolve();

  rejectInterrupt(new Error('Backend busy'));
  await new Promise((r) => setTimeout(r, 15));
  assert.equal(client.batch.cancelling, false);
  assert.equal(client.batch.stop, false, 'batch.stop must revert to false when graceful stop was not active beforehand');
  assert.match(client.batch.interruptError, /Could not interrupt still: Backend busy/);
  assert.equal(notifyCalls, 0, 'failed interruptPrompt must not call notifySettled()');
  assert.equal(recoverCalls, 0, '_wait() must stay asleep until server settles');

  // 2) Graceful stop requested BEFORE cancel: failure preserves batch.stop = true.
  client.stopAfterCurrent();
  assert.equal(client.batch.stop, true);
  assert.equal(client.batch.cancelling, false);

  client.cancel();
  assert.equal(client.batch.cancelling, true);
  assert.equal(client.batch.interruptError, '', 'retrying cancel clears previous interrupt error');
  await Promise.resolve();

  rejectInterrupt(new Error('Interrupt queue rejected'));
  await new Promise((r) => setTimeout(r, 15));
  assert.equal(client.batch.cancelling, false);
  assert.equal(client.batch.stop, true, 'batch.stop must stay true when graceful stop was requested beforehand');
  assert.match(client.batch.interruptError, /Could not interrupt still: Interrupt queue rejected/);
  assert.equal(notifyCalls, 0);
  assert.equal(recoverCalls, 0);

  // Active still completes -> graceful stop ends batch with completed: 1.
  state.still_requests[0].state = 'complete';
  state.still_requests[0].images = [{file: {filename: 'f1.png', subfolder: 'h3_previews', type: 'output'}}];
  origNotify('p-fail-int-1');
  const outcome = await runPromise;
  assert.equal(outcome.state, 'stopped');
  assert.equal(outcome.completed, 1);
  assert.equal(client.batch, null);
});

test('StillBatchControl modal/toolbar Retry & Skip share async recovery lock with Studio Activity bar', async () => {
  const {Studio} = await import('../../web/h3c_studio.mjs');
  const {createAsyncLock} = await import('../../web/h3c_async.mjs');
  const prevWindow = globalThis.window;
  const prevMatchMedia = globalThis.matchMedia;
  const prevMutationObserver = globalThis.MutationObserver;
  const prevInnerWidth = globalThis.innerWidth;
  const prevInnerHeight = globalThis.innerHeight;
  const proto = Object.getPrototypeOf(document.createElement('div'));
  const prevClick = proto.click;
  globalThis.window = globalThis;
  globalThis.window.addEventListener ??= () => {};
  globalThis.window.removeEventListener ??= () => {};
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
  globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
  globalThis.innerWidth = 1280;
  globalThis.innerHeight = 800;
  proto.click = function click() {
    if (!this.disabled) {
      this.dispatchEvent({type: 'click', target: this, currentTarget: this, bubbles: true, preventDefault() {}, stopPropagation() {}});
    }
  };

  try {
    const flush = () => new Promise((r) => setTimeout(r, 0));
    const state = makeTimeline([
      {id: 'b1', frames: 48, cut: true, prompt: 'First shot.'},
      {id: 'b2', frames: 48, cut: true, prompt: 'Second shot.'},
    ]);
    const sharedLock = createAsyncLock();
    let retryCalls = 0;
    let skipCalls = 0;
    let cancelCalls = 0;
    let settleRetry = null;
    let rejectRetry = null;
    let settleSkip = null;
    let activeBatch = {
      state: 'paused',
      completed: 0,
      total: 2,
      skipped: 0,
      index: 0,
      items: [
        {key: 'b1:first', boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'},
        {key: 'b2:first', boxId: 'b2', target: {kind: 'first'}, label: 'Clip 2 · First'},
      ],
      failedItem: {key: 'b1:first', label: 'Clip 1 · First'},
      error: 'CUDA out of memory',
      warnings: [],
    };

    const host = {
      context: () => 17,
      connected: () => ({images: []}),
      referenceContext: () => 'g-shared-lock',
      hasStillImageInput: () => true,
      stillBatch: () => activeBatch,
      stillBatchOutcome: () => null,
      stillBatchLock: () => sharedLock,
      startStillBatch: async () => null,
      stopStillBatch: () => {},
      retryStillBatch: () => {
        retryCalls += 1;
        return new Promise((resolve, reject) => {
          settleRetry = resolve;
          rejectRetry = reject;
        });
      },
      skipStillBatchItem: () => {
        skipCalls += 1;
        return new Promise((resolve) => {
          settleSkip = resolve;
        });
      },
      cancelStillBatch: () => {
        cancelCalls += 1;
        return null;
      },
    };
    const editor = {host, state, selected: 0, readOnly: [], status: null};
    const control = new StillBatchControl(editor);
    editor.stillBatch = control;
    host.editor = editor;
    control.open();

    const studio = new Studio();
    studio.host = host;
    studio._syncStillBatchActivity(host);

    // 1) Rapid double-click on modal Retry disables modal, toolbar, and Activity bar recovery buttons together.
    control.dialogRetryButton.click();
    control.dialogRetryButton.click();
    control.dialogSkipButton.click();
    control.dialogCancelButton.click();
    studio.stillBatchRetryBtn.click();
    studio.stillBatchSkipBtn.click();
    studio.stillBatchCancelBtn.click();
    await flush();

    assert.equal(retryCalls, 1, 'double-clicking Retry across modal and Activity bar must trigger only one host call');
    assert.equal(skipCalls, 0);
    assert.equal(cancelCalls, 0);
    assert.equal(control.dialogRetryButton.disabled, true);
    assert.equal(control.dialogRetryButton.textContent, 'Retrying…');
    assert.equal(control.dialogRetryButton.getAttribute('aria-busy'), 'true');
    assert.equal(control.dialogSkipButton.disabled, true);
    assert.equal(control.dialogCancelButton.disabled, true);
    assert.equal(control.retryButton.disabled, true);
    assert.equal(control.skipButton.disabled, true);
    assert.equal(control.cancelButton.disabled, true);
    assert.equal(studio.stillBatchRetryBtn.disabled, true);
    assert.equal(studio.stillBatchSkipBtn.disabled, true);
    assert.equal(studio.stillBatchCancelBtn.disabled, true);

    // Rejecting Retry restores buttons, labels, and surfaces error in modal.
    rejectRetry(new Error('Recover HTTP 503'));
    await flush();
    assert.equal(control.dialogRetryButton.disabled, false);
    assert.equal(control.dialogRetryButton.textContent, 'Retry');
    assert.equal(control.dialogRetryButton.getAttribute('aria-busy'), null);
    assert.equal(control.dialogSkipButton.disabled, false);
    assert.equal(control.dialogCancelButton.disabled, false);
    assert.equal(studio.stillBatchRetryBtn.disabled, false);
    assert.equal(studio.stillBatchSkipBtn.disabled, false);
    assert.equal(studio.stillBatchCancelBtn.disabled, false);
    assert.equal(control.dialogStatusEl.hidden, false);
    assert.match(control.dialogStatusEl.textContent, /Recover HTTP 503/);

    // 2) Modal Skip locks both surfaces with Skipping… label until resolved.
    control.dialogSkipButton.click();
    control.dialogSkipButton.click();
    studio.stillBatchRetryBtn.click();
    await flush();

    assert.equal(skipCalls, 1);
    assert.equal(retryCalls, 1);
    assert.equal(control.dialogSkipButton.disabled, true);
    assert.equal(control.dialogSkipButton.textContent, 'Skipping…');
    assert.equal(control.dialogSkipButton.getAttribute('aria-busy'), 'true');
    assert.equal(control.dialogRetryButton.disabled, true);
    assert.equal(control.dialogCancelButton.disabled, true);
    assert.equal(studio.stillBatchRetryBtn.disabled, true);
    assert.equal(studio.stillBatchSkipBtn.disabled, true);
    assert.equal(studio.stillBatchCancelBtn.disabled, true);

    settleSkip({state: 'paused'});
    await flush();
    assert.equal(control.dialogSkipButton.disabled, false);
    assert.equal(control.dialogSkipButton.textContent, 'Skip');
    assert.equal(control.dialogSkipButton.getAttribute('aria-busy'), null);
    assert.equal(studio.stillBatchSkipBtn.disabled, false);

    // 3) Reverse direction: clicking Retry in Studio Activity bar disables modal Retry, Skip, and Cancel too.
    studio.stillBatchRetryBtn.click();
    control.dialogRetryButton.click();
    control.dialogSkipButton.click();
    await flush();

    assert.equal(retryCalls, 2);
    assert.equal(skipCalls, 1);
    assert.equal(studio.stillBatchRetryBtn.disabled, true);
    assert.equal(control.dialogRetryButton.disabled, true);
    assert.equal(control.dialogSkipButton.disabled, true);
    assert.equal(control.dialogCancelButton.disabled, true);

    settleRetry({state: 'paused'});
    await flush();
    assert.equal(control.dialogRetryButton.disabled, false);
    assert.equal(control.dialogSkipButton.disabled, false);
    assert.equal(control.dialogCancelButton.disabled, false);
    assert.equal(studio.stillBatchRetryBtn.disabled, false);

    studio.close();
    control.destroy();
  } finally {
    proto.click = prevClick;
    globalThis.window = prevWindow;
    globalThis.matchMedia = prevMatchMedia;
    globalThis.MutationObserver = prevMutationObserver;
    globalThis.innerWidth = prevInnerWidth;
    globalThis.innerHeight = prevInnerHeight;
  }
});

test('StillBatchControl clears stale recovery error when batch resumes running externally and does not override lastOutcome', async () => {
  const {createAsyncLock} = await import('../../web/h3c_async.mjs');
  const flush = () => new Promise((r) => setTimeout(r, 0));
  const state = makeTimeline([
    {id: 'b1', frames: 48, cut: true, prompt: 'First shot.'},
    {id: 'b2', frames: 48, cut: true, prompt: 'Second shot.'},
  ]);
  const sharedLock = createAsyncLock();
  let activeBatch = {
    state: 'paused',
    completed: 0,
    total: 2,
    skipped: 0,
    index: 0,
    items: [
      {key: 'b1:first', boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'},
      {key: 'b2:first', boxId: 'b2', target: {kind: 'first'}, label: 'Clip 2 · First'},
    ],
    failedItem: {key: 'b1:first', label: 'Clip 1 · First'},
    error: 'CUDA out of memory',
    warnings: [],
  };
  let lastOutcome = null;

  const host = {
    context: () => 19,
    connected: () => ({images: []}),
    referenceContext: () => 'g-stale-recovery-error',
    hasStillImageInput: () => true,
    stillBatch: () => activeBatch,
    stillBatchOutcome: () => lastOutcome,
    stillBatchLock: () => sharedLock,
    startStillBatch: async () => null,
    stopStillBatch: () => {},
    retryStillBatch: async () => {
      throw new Error('Retry HTTP 503');
    },
    skipStillBatchItem: async () => null,
    cancelStillBatch: () => null,
  };
  const editor = {host, state, selected: 0, readOnly: [], status: null};
  const control = new StillBatchControl(editor);
  control.open();

  // Trigger a failed modal retry so this.message / this.error are set while paused.
  await control.retry(control.dialogRetryButton);
  await flush();
  assert.equal(control.dialogStatusEl.hidden, false);
  assert.match(control.dialogStatusEl.textContent, /Retry HTTP 503/);

  // Simulate recovery from Studio's Activity bar transitioning the batch back to running.
  activeBatch = {
    ...activeBatch,
    state: 'running',
    failedItem: null,
    error: '',
    current: activeBatch.items[0],
  };
  control.render();
  assert.equal(control.message, '');
  assert.equal(control.error, false);
  assert.equal(control.dialogStatusEl.hidden, true);
  assert.equal(control.dialogStatusEl.textContent, '');

  // When the batch later finishes, lastOutcome is shown (never overridden by the stale recovery error).
  activeBatch = null;
  lastOutcome = {state: 'failed', error: 'Final batch error', warnings: []};
  control.render();
  assert.equal(control.dialogStatusEl.hidden, false);
  assert.equal(control.dialogStatusEl.textContent, 'Final batch error');

  control.destroy();
});

test('Studio.close() unsubscribes from a busy host stillBatchLock and re-enables Activity bar buttons', async () => {
  const {Studio} = await import('../../web/h3c_studio.mjs');
  const {createAsyncLock} = await import('../../web/h3c_async.mjs');
  const prevWindow = globalThis.window;
  const prevMatchMedia = globalThis.matchMedia;
  const prevMutationObserver = globalThis.MutationObserver;
  const prevInnerWidth = globalThis.innerWidth;
  const prevInnerHeight = globalThis.innerHeight;
  globalThis.window = globalThis;
  globalThis.window.addEventListener ??= () => {};
  globalThis.window.removeEventListener ??= () => {};
  document.addEventListener ??= () => {};
  document.removeEventListener ??= () => {};
  globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
  globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
  globalThis.innerWidth = 1280;
  globalThis.innerHeight = 800;

  try {
    const hostLock = createAsyncLock();
    const activeBatch = {
      state: 'paused',
      completed: 0,
      total: 2,
      skipped: 0,
      index: 0,
      items: [{key: 'b1:first', boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'}],
      failedItem: {key: 'b1:first', label: 'Clip 1 · First'},
      error: 'OOM',
      warnings: [],
    };
    const host = {
      stillBatch: () => activeBatch,
      stillBatchLock: () => hostLock,
      history: {endGroup() {}},
      editor: {panel: null},
    };

    const studio = new Studio();
    studio.root.hidden = false;
    studio.host = host;
    studio.snapshot = () => ({});
    studio.giveBack = () => {};
    studio._syncStillBatchActivity(host);

    // Hold the host lock busy so Studio's Activity bar recovery buttons become disabled.
    let releaseLock = null;
    const lockPromise = hostLock.run(() => new Promise((resolve) => {
      releaseLock = resolve;
    }));
    assert.equal(hostLock.busy, true);
    assert.equal(studio.stillBatchRetryBtn.disabled, true);
    assert.equal(studio.stillBatchSkipBtn.disabled, true);
    assert.equal(studio.stillBatchCancelBtn.disabled, true);

    // Closing Studio while the host lock is busy must detach and immediately re-enable buttons.
    studio.close();
    assert.equal(studio.root.hidden, true);
    assert.equal(studio._activeStillBatchLock, studio._stillBatchLock);
    assert.equal(studio.stillBatchRetryBtn.disabled, false);
    assert.equal(studio.stillBatchSkipBtn.disabled, false);
    assert.equal(studio.stillBatchCancelBtn.disabled, false);

    // Subsequent busy transitions on the detached host lock must no longer affect Studio.
    releaseLock();
    await lockPromise;
    await hostLock.run(async () => {
      assert.equal(studio.stillBatchRetryBtn.disabled, false);
      assert.equal(studio.stillBatchSkipBtn.disabled, false);
      assert.equal(studio.stillBatchCancelBtn.disabled, false);
    });
  } finally {
    globalThis.window = prevWindow;
    globalThis.matchMedia = prevMatchMedia;
    globalThis.MutationObserver = prevMutationObserver;
    globalThis.innerWidth = prevInnerWidth;
    globalThis.innerHeight = prevInnerHeight;
  }
});

test('StillBatchControl avoids simultaneous Stopping and Cancelling labels, and _requestInterrupt clears _interruptingPromptIds before onChange', async () => {
  const flush = () => new Promise((r) => setTimeout(r, 10));
  const state = makeTimeline([
    {id: 'b1', frames: 48, cut: true, prompt: 'First shot.'},
    {id: 'b2', frames: 48, cut: true, prompt: 'Second shot.'},
  ]);

  let interruptCalls = 0;
  let rejectFirstInterrupt = null;
  let resolveSecondInterrupt = null;
  let retriedInOnChange = false;
  let client = null;
  client = new StillBatchClient({
    readState: () => state,
    context: () => 'g-labels-and-retry',
    contextFrames: () => 17,
    stillControls: async () => ({adapter: 'pixels'}),
    pollMs: 60000,
    generateStill: async (req) => {
      const receipt = {
        prompt_id: 'prompt-sync-retry',
        request_id: 'req-sync-retry',
        box: req.box,
        target: structuredClone(req.target),
        state: 'queued',
      };
      state.still_requests = [receipt];
      return structuredClone(receipt);
    },
    interruptPrompt: () => {
      interruptCalls += 1;
      if (interruptCalls === 1) {
        return new Promise((_, reject) => {
          rejectFirstInterrupt = reject;
        });
      }
      return new Promise((resolve) => {
        resolveSecondInterrupt = resolve;
      });
    },
    recoverStills: async () => 0,
    onChange: () => {
      if (!retriedInOnChange && client?.batch?.interruptError) {
        retriedInOnChange = true;
        // Synchronous retry inside onChange must not be skipped by stale _interruptingPromptIds.
        client.cancel();
      }
    },
  });

  const runPromise = client.run([
    {boxId: 'b1', target: {kind: 'first'}, label: 'Clip 1 · First'},
    {boxId: 'b2', target: {kind: 'first'}, label: 'Clip 2 · First'},
  ]);
  await flush();

  const host = {
    context: () => 23,
    connected: () => ({images: []}),
    referenceContext: () => 'g-labels-and-retry',
    hasStillImageInput: () => true,
    stillBatch: () => client.batch,
    stillBatchOutcome: () => client.lastOutcome,
    stillBatchLock: () => client.recoveryLock,
    startStillBatch: async () => null,
    stopStillBatch: () => client.stopAfterCurrent(),
    cancelStillBatch: () => client.cancel(),
  };
  const editor = {host, state, selected: 0, readOnly: [], status: null};
  const control = new StillBatchControl(editor);
  control.open();

  // While cancelling, Cancel button shows Cancelling… and Stop button is disabled without showing Stopping….
  client.cancel();
  control.render();
  assert.equal(control.cancelButton.textContent, 'Cancelling…');
  assert.equal(control.dialogCancelButton.textContent, 'Cancelling…');
  assert.equal(control.stopButton.disabled, true);
  assert.equal(control.dialogStopButton.disabled, true);
  assert.equal(control.stopButton.textContent, 'Stop after current');
  assert.equal(control.dialogStopButton.textContent, 'Stop after current');
  await Promise.resolve();
  assert.equal(interruptCalls, 1);

  // Rejecting the first interrupt triggers onChange, which synchronously retries cancel().
  rejectFirstInterrupt(new Error('HTTP 503'));
  await flush();
  assert.equal(retriedInOnChange, true);
  assert.equal(interruptCalls, 2, '_interruptingPromptIds must be cleared before onChange so synchronous retry works');

  // Calling cancel() again while the second interrupt is still pending must not issue a duplicate interrupt.
  assert.equal(client.batch._interruptingPromptIds.has('prompt-sync-retry'), true);
  client.cancel();
  await flush();
  assert.equal(interruptCalls, 2, 'in-flight guard must remain active while synchronous retry interrupt is pending');

  state.still_requests[0].state = 'cancelled';
  resolveSecondInterrupt();
  const outcome = await runPromise;
  assert.equal(outcome.state, 'stopped');
  control.destroy();
});
