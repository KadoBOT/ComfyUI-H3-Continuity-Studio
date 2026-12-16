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

test('StillBatchClient fail-fast retains earlier candidates on execution failure', async () => {
  const state = makeTimeline([
    {id: 'b1', frames: 48, cut: true, prompt: 'Shot 1.'},
    {id: 'b2', frames: 48, cut: true, prompt: 'Shot 2.'},
  ]);
  let calls = 0;
  const client = new StillBatchClient({
    readState: () => state,
    context: () => 'ctx-1',
    stillControls: async () => ({adapter: 'pixels'}),
    generateStill: async (req) => {
      calls++;
      if (calls === 2) return {prompt_id: 'p2', request_id: 'r2', state: 'failed', error: 'OOM'};
      return {
        prompt_id: `p${calls}`,
        request_id: `r${calls}`,
        state: 'complete',
        images: [{file: {filename: `c${calls}.png`, subfolder: 'h3_previews', type: 'output'}}],
      };
    },
  });
  await assert.rejects(
    () => client.run(collectStillBatchEntries(state, {context: 17})),
    /Clip 1 · Last generation failed: OOM.*1 of 4/,
  );
  assert.equal(calls, 2);
  assert.equal(client.lastOutcome.state, 'failed');
  assert.equal(client.lastOutcome.completed, 1);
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
            async fetchApi() { return {ok: true, status: 200, json: async () => ({ok: true}), text: async () => '{"ok":true}'}; },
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
  } finally {
    node.onRemoved?.();
  }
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
