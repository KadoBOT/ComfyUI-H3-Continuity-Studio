import assert from 'node:assert/strict';
import test from 'node:test';
import {
  DEFAULT_AHEAD,
  DirectRunMonitor,
  QueueFeed,
  feedNote,
  formatPromptQueueError,
  lookupRunOutcome,
  lookupRunState,
  lookupRunStates,
  queueAhead,
} from '../../web/h3c_queue_feed.mjs';
import {idleWatch, progressText, watchEvent} from '../../web/h3c_render_watch.mjs';
import {Studio} from '../../web/h3c_studio.mjs';

// A ComfyUI that records what the feed posts and cancels, and lets a test deliver events.
function setup({total, ahead = 2, postFails = null, states = {}, goneConfirmMs, retryDelays} = {}) {
  const handlers = new Map(), posted = [], cancelled = [], ends = [];
  let count = 0;
  const feed = new QueueFeed({
    total, ahead,
    goneConfirmMs,
    retryDelays,
    post: async () => {
      if (postFails === posted.length) throw new Error('HTTP 500');
      const id = `run${++count}`;
      posted.push(id);
      return id;
    },
    cancel: async ids => { cancelled.push(...ids); },
    lookup: async id => states[id] ?? 'queued',
    listen: (type, handler) => { handlers.set(type, handler); return () => handlers.delete(type); },
    onEnd: outcome => ends.push(outcome),
  });
  const send = (type, detail) => handlers.get(type)?.({detail});
  const settle = () => new Promise(resolve => setImmediate(resolve));
  return {feed, posted, cancelled, ends, send, settle, handlers};
}

test('the setting keeps the default for anything that is not a count, and 0 means everything', () => {
  assert.equal(queueAhead(undefined), DEFAULT_AHEAD);
  assert.equal(queueAhead(''), DEFAULT_AHEAD);
  assert.equal(queueAhead('x'), DEFAULT_AHEAD);
  assert.equal(queueAhead(-2), DEFAULT_AHEAD);
  assert.equal(queueAhead(0), 0);
  assert.equal(queueAhead('5'), 5);
  assert.equal(queueAhead(4.7), 4);
});

test('only the first runs are posted, and each success posts the next', async () => {
  const t = setup({total: 5, ahead: 2});
  await t.feed.start();
  assert.deepEqual(t.posted, ['run1', 'run2']);
  assert.equal(t.feed.held, 3);
  t.send('execution_success', {prompt_id: 'run1'});
  await t.settle();
  assert.deepEqual(t.posted, ['run1', 'run2', 'run3']);
  assert.equal(t.feed.held, 2);
  t.send('execution_success', {prompt_id: 'someone-elses'});
  await t.settle();
  assert.equal(t.posted.length, 3, 'a run that is not the feed’s changes nothing');
  t.feed.close();
});

test('the feed ends done after the last run succeeds', async () => {
  const t = setup({total: 3, ahead: 2});
  await t.feed.start();
  for (const id of ['run1', 'run2', 'run3']) { t.send('execution_success', {prompt_id: id}); await t.settle(); }
  assert.equal(t.ends.length, 1);
  assert.equal(t.ends[0].reason, 'done');
  assert.equal(t.ends[0].succeeded, 3);
  assert.equal(t.handlers.size, 0, 'listeners are removed');
  assert.equal(feedNote(t.ends[0]), null);
});

test('a failed run stops the feed and takes the posted runs out of the queue', async () => {
  const t = setup({total: 70, ahead: 3});
  await t.feed.start();
  t.send('execution_success', {prompt_id: 'run1'});
  await t.settle();
  t.send('execution_error', {prompt_id: 'run2', node_id: '9626', node_type: 'OrreryRefinementResult',
    exception_message: 'Unable to allocate 95.1 MiB\n'});
  await t.settle();
  assert.equal(t.ends.length, 1);
  const [end] = t.ends;
  assert.equal(end.reason, 'failed');
  assert.equal(end.type, 'OrreryRefinementResult');
  assert.equal(end.left, 69, 'the failed box still needs rendering');
  assert.deepEqual(t.cancelled.sort(), ['run3', 'run4']);
  assert.equal(t.posted.length, 4, 'nothing is posted after the failure');
  assert.match(feedNote(end), /failed run\. 69 runs left; press Render/);
});

test('Stop ends the feed without cancelling, since Stop clears the queue itself', async () => {
  const t = setup({total: 10, ahead: 3});
  await t.feed.start();
  await t.feed.stop();
  t.send('execution_success', {prompt_id: 'run1'});
  await t.settle();
  assert.equal(t.posted.length, 3);
  assert.deepEqual(t.cancelled, []);
  assert.equal(t.ends[0].reason, 'stopped');
  assert.equal(feedNote(t.ends[0]), null);
});

test('an interrupted run stops the feed', async () => {
  const t = setup({total: 6, ahead: 2});
  await t.feed.start();
  t.send('execution_interrupted', {prompt_id: 'run1'});
  await t.settle();
  assert.equal(t.ends[0].reason, 'interrupted');
  assert.deepEqual(t.cancelled, ['run2']);
});

test('a run that cannot be posted later ends the feed with the reason', async () => {
  const t = setup({total: 6, ahead: 2, postFails: 2, retryDelays: []});
  await t.feed.start();
  t.send('execution_success', {prompt_id: 'run1'});
  await t.settle();
  assert.equal(t.ends[0].reason, 'post');
  assert.match(feedNote(t.ends[0]), /could not queue the next run \(HTTP 500\)/);
});

test('a run that cannot be posted at the start is the caller’s error', async () => {
  const t = setup({total: 6, ahead: 2, postFails: 0});
  await assert.rejects(t.feed.start(), /HTTP 500/);
  assert.equal(t.handlers.size, 0);
});

test('reconcile finds runs whose events were missed, and a cleared queue after two confirmations', async () => {
  const states = {};
  const t = setup({total: 4, ahead: 2, states, goneConfirmMs: 5000});
  await t.feed.start();
  states.run1 = 'success';
  await t.feed.reconcile();
  await t.settle();
  assert.deepEqual(t.posted, ['run1', 'run2', 'run3'], 'the missed success posts the next run');
  states.run2 = 'gone';
  states.run3 = 'gone';
  await t.feed.reconcile();
  await t.settle();
  assert.equal(t.ends.length, 0, 'single gone lookup must not stop the feed');
  await t.feed.reconcile();
  await t.settle();
  assert.equal(t.ends[0].reason, 'cleared');
  assert.match(feedNote(t.ends[0]), /queue was cleared/);
});

test('an emptied queue is checked with ComfyUI before the feed gives up', async context => {
  context.mock.timers.enable({apis: ['setTimeout']});
  const states = {};
  const t = setup({total: 4, ahead: 2, states});
  await t.feed.start();
  states.run1 = 'success';
  states.run2 = 'queued';
  t.send('status', {exec_info: {queue_remaining: 0}});
  context.mock.timers.tick(1000);
  await t.settle();
  assert.deepEqual(t.posted, ['run1', 'run2', 'run3'], 'a success whose event was late still posts the next run');
  assert.equal(t.ends.length, 0);
  t.feed.close();
});

test('the progress text counts runs the feed has not queued', () => {
  let watch = watchEvent(idleWatch(), 'execution_start', {});
  watch = watchEvent(watch, 'status', {exec_info: {queue_remaining: 3}});
  assert.equal(progressText(watch, 4, () => '', {held: 60}), 'Rendering clip 4 · 2 more queued · 60 more to queue');
  assert.equal(progressText(watch, 4), 'Rendering clip 4 · 2 more queued');
  const idle = idleWatch();
  assert.equal(progressText(idle, null, () => '', {held: 0, note: 'Render stopped after a failed run.'}),
    'Render stopped after a failed run.');
  const failed = watchEvent(idle, 'execution_error', {node_id: '9', node_type: 'Refine', exception_message: 'No memory'});
  assert.equal(progressText(failed, null, () => '', {held: 0, note: '69 runs left.'}),
    'Render failed: Refine: No memory — Check the failing node settings or ComfyUI log, then retry. 69 runs left.');
});

test('reconcile requires two consecutive gone strikes and recovers when follow-up returns queued or success', async context => {
  context.mock.timers.enable({apis: ['setTimeout']});
  const states = {run1: 'gone', run2: 'queued'};
  const t = setup({total: 4, ahead: 2, states, goneConfirmMs: 2500});
  await t.feed.start();

  // Strike 1 for run1: must NOT stop the feed; schedules confirmation timer.
  await t.feed.reconcile();
  await t.settle();
  assert.equal(t.ends.length, 0, 'first gone lookup must not stop the feed');
  assert.equal(t.feed.active, true);

  // Follow-up returns queued -> strike resets!
  states.run1 = 'queued';
  context.mock.timers.tick(2500);
  await t.settle();
  assert.equal(t.ends.length, 0);

  // Another single gone followed by success -> advances and never stops as cleared!
  states.run1 = 'gone';
  await t.feed.reconcile();
  assert.equal(t.ends.length, 0, 'strike count must have reset after queued');
  states.run1 = 'success';
  context.mock.timers.tick(2500);
  await t.settle();
  assert.equal(t.ends.length, 0);
  assert.deepEqual(t.posted, ['run1', 'run2', 'run3']);

  // Now run2 is genuinely cleared across 2 consecutive checks -> stops with cleared.
  states.run2 = 'gone';
  await t.feed.reconcile();
  assert.equal(t.ends.length, 0);
  context.mock.timers.tick(2500);
  await t.settle();
  assert.equal(t.ends.length, 1);
  assert.equal(t.ends[0].reason, 'cleared');
});

test('overlapping reconcile calls run single-flight without parallel lookup loops', async () => {
  let inFlight = 0;
  let maxInFlight = 0;
  let lookupCalls = 0;
  const gates = [];
  const handlers = new Map();
  let count = 0;
  const feed = new QueueFeed({
    total: 4,
    ahead: 2,
    post: async () => `run${++count}`,
    cancel: async () => {},
    lookup: async () => {
      lookupCalls += 1;
      inFlight += 1;
      maxInFlight = Math.max(maxInFlight, inFlight);
      await new Promise(resolve => gates.push(resolve));
      inFlight -= 1;
      return 'queued';
    },
    listen: (type, handler) => { handlers.set(type, handler); return () => handlers.delete(type); },
    onEnd: () => {},
  });
  await feed.start();
  const p1 = feed.reconcile();
  const p2 = feed.reconcile();
  const p3 = feed.reconcile();
  // Drain every lookup one step at a time while checking concurrency.
  while (gates.length || feed.reconciling) {
    while (gates.length) gates.shift()();
    await new Promise(resolve => setImmediate(resolve));
  }
  await Promise.all([p1, p2, p3]);
  assert.equal(maxInFlight, 1, 'reconcile must never invoke parallel lookup calls');
  assert.equal(lookupCalls, 4, 'queued overlapping reconcile runs one follow-up pass across the 2 ids');
  feed.close();
});

test('transient post error during top-up retries and succeeds; 4xx and start errors fail immediately', async () => {
  // 1) Transient error during top-up retries and succeeds without stopping the feed.
  const handlers = new Map(), posted = [], ends = [];
  let postAttempts = 0;
  let idCount = 0;
  const feed = new QueueFeed({
    total: 4,
    ahead: 2,
    retryDelays: [1, 1],
    post: async () => {
      postAttempts += 1;
      if (postAttempts === 3) throw new Error('Failed to fetch');
      const id = `run${++idCount}`;
      posted.push(id);
      return id;
    },
    cancel: async () => {},
    lookup: async () => 'queued',
    listen: (type, handler) => { handlers.set(type, handler); return () => handlers.delete(type); },
    onEnd: outcome => ends.push(outcome),
  });
  await feed.start();
  assert.deepEqual(posted, ['run1', 'run2']);
  handlers.get('execution_success')?.({detail: {prompt_id: 'run1'}});
  await new Promise(resolve => setTimeout(resolve, 25));
  assert.deepEqual(posted, ['run1', 'run2', 'run3'], 'transient error during top-up should retry and post run3');
  assert.equal(ends.length, 0, 'feed must remain active after transient retry succeeds');
  assert.equal(postAttempts, 4);
  feed.close();

  // 2) Non-transient 4xx error during top-up stops immediately without retrying.
  const handlers4xx = new Map(), ends4xx = [];
  let attempts4xx = 0;
  const feed4xx = new QueueFeed({
    total: 4,
    ahead: 2,
    retryDelays: [5000, 5000],
    post: async () => {
      attempts4xx += 1;
      if (attempts4xx === 3) throw Object.assign(new Error('bad prompt'), {status: 400});
      return `r${attempts4xx}`;
    },
    cancel: async () => {},
    lookup: async () => 'queued',
    listen: (type, handler) => { handlers4xx.set(type, handler); return () => handlers4xx.delete(type); },
    onEnd: outcome => ends4xx.push(outcome),
  });
  await feed4xx.start();
  handlers4xx.get('execution_success')?.({detail: {prompt_id: 'r1'}});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(attempts4xx, 3, '4xx error must not retry');
  assert.equal(ends4xx.length, 1);
  assert.equal(ends4xx[0].reason, 'post');
  assert.match(ends4xx[0].message, /bad prompt/);

  // 3) Initial start() error still rejects immediately even with retryDelays configured.
  let startAttempts = 0;
  const feedStart = new QueueFeed({
    total: 4,
    ahead: 2,
    retryDelays: [5000, 5000],
    post: async () => {
      startAttempts += 1;
      throw new Error('HTTP 503');
    },
    cancel: async () => {},
    lookup: async () => 'queued',
    listen: () => () => {},
    onEnd: () => {},
  });
  await assert.rejects(feedStart.start(), /HTTP 503/);
  assert.equal(startAttempts, 1, 'initial start() error must reject immediately without retrying');
});

test('progressText appends feed.note even while watch.running is true', () => {
  const note = "Render stopped: ComfyUI's queue was cleared. 4 runs left; press Render to carry on.";
  const text = progressText(
    {running: true, remaining: 2, step: 5, total: 20},
    1,
    () => '',
    {held: 0, note},
  );
  assert.equal(
    text,
    `Rendering clip 1 · step 5 of 20 · 1 more queued · ${note}`,
  );
});

test('lookupRunState fetches /queue before /history, throws on non-2xx, and short-circuits queued runs', async () => {
  // 1) Present in /queue -> returns 'queued' without fetching /history.
  const calls1 = [];
  const state1 = await lookupRunState('prompt-1', async url => {
    calls1.push(url);
    return {
      ok: true,
      status: 200,
      json: async () => ({queue_running: [[0, 'prompt-1']], queue_pending: []}),
    };
  });
  assert.equal(state1, 'queued');
  assert.deepEqual(calls1, ['/queue']);

  // 2) Not in /queue -> fetches /queue FIRST, then /history/<id> sequentially.
  const calls2 = [];
  let queueResolved = false;
  const state2 = await lookupRunState('prompt/2', async url => {
    calls2.push(url);
    if (url === '/queue') {
      queueResolved = true;
      return {ok: true, status: 200, json: async () => ({queue_running: [], queue_pending: []})};
    }
    assert.equal(queueResolved, true, '/history must only be fetched after /queue');
    return {
      ok: true,
      status: 200,
      json: async () => ({'prompt/2': {status: {status_str: 'success'}}}),
    };
  });
  assert.equal(state2, 'success');
  assert.deepEqual(calls2, ['/queue', '/history/prompt%2F2']);

  // 3) History error -> 'error', missing -> 'gone'.
  const stateErr = await lookupRunState('p3', async url => ({
    ok: true,
    status: 200,
    json: async () => (url === '/queue' ? {queue_running: [], queue_pending: []} : {p3: {status: {status_str: 'error'}}}),
  }));
  assert.equal(stateErr, 'error');

  const stateGone = await lookupRunState('p4', async () => ({
    ok: true,
    status: 200,
    json: async () => ({}),
  }));
  assert.equal(stateGone, 'gone');

  // 4) Non-2xx on /queue or /history throws instead of returning 'gone'.
  await assert.rejects(
    lookupRunState('p5', async () => ({ok: false, status: 503, json: async () => ({})})),
    /503/,
  );
  await assert.rejects(
    lookupRunState('p6', async url => (
      url === '/queue'
        ? {ok: true, status: 200, json: async () => ({queue_running: [], queue_pending: []})}
        : {ok: false, status: 502, json: async () => ({})}
    )),
    /502/,
  );
});

test('close cancels pending retry timer cleanly without re-posting or throwing', async () => {
  const handlers = new Map(), ends = [];
  let postAttempts = 0;
  const feed = new QueueFeed({
    total: 4,
    ahead: 2,
    retryDelays: [5000, 5000],
    post: async () => {
      postAttempts += 1;
      if (postAttempts === 3) throw new Error('Network down');
      return `r${postAttempts}`;
    },
    cancel: async () => {},
    lookup: async () => 'queued',
    listen: (type, handler) => { handlers.set(type, handler); return () => handlers.delete(type); },
    onEnd: outcome => ends.push(outcome),
  });
  await feed.start();
  handlers.get('execution_success')?.({detail: {prompt_id: 'r1'}});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(postAttempts, 3, 'third post failed and entered retry delay');
  assert.ok(feed.retryTimer != null, 'retry timer should be pending');
  feed.close();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(feed.retryTimer, null, 'close must clear retry timer');
  assert.equal(postAttempts, 3, 'close must prevent further post retries');
  assert.equal(ends.length, 0, 'close without stop must not emit post error');
});

test('Studio.refresh toggles h3cx-progress-warn when host.feedNote is active', () => {
  const classes = new Set();
  const progressEl = {
    textContent: '',
    classList: {
      toggle: (name, force) => { force ? classes.add(name) : classes.delete(name); return force; },
      contains: name => classes.has(name),
    },
  };
  const fakeStudio = {
    root: {hidden: false},
    inspectorTarget: {kind: 'story'},
    progressEl,
    stopButton: {hidden: false},
    downloadVideo: {disabled: false, title: '', dataset: {}},
    refreshHistory: () => {},
    showStory: () => {},
    syncSaveStatus: () => {},
    refreshProjectTrigger: () => {},
    _syncStillBatchActivity: () => {},
    _syncActivityVisibility: () => {},
    renderNavigation: () => {},
    refreshPlayer: () => {},
    host: {
      feedNote: "Render stopped: ComfyUI's queue was cleared. 4 runs left; press Render to carry on.",
      watch: () => ({...idleWatch(), running: true, remaining: 2}),
      runningBox: () => 1,
      titleOf: () => '',
      progress: () => "Rendering box 1 · 1 more queued · Render stopped: ComfyUI's queue was cleared. 4 runs left; press Render to carry on.",
      editor: {
        host: {projectAttached: false},
        box: () => null,
        fullLink: {hidden: true, getAttribute: () => null},
        fullDownloadLink: {download: ''},
        partialVideo: null,
        previewVideo: null,
        status: null,
      },
    },
  };
  Studio.prototype.refresh.call(fakeStudio);
  assert.equal(progressEl.classList.contains('h3cx-progress-warn'), true);
  fakeStudio.host.feedNote = null;
  Studio.prototype.refresh.call(fakeStudio);
  assert.equal(progressEl.classList.contains('h3cx-progress-warn'), false);
});

test('Studio.refreshProgress updates progress controls and live preview without calling refreshHistory, showStory, or renderNavigation', () => {
  const classes = new Set();
  const calls = {
    refreshHistory: 0,
    showStory: 0,
    syncSaveStatus: 0,
    refreshProjectTrigger: 0,
    renderNavigation: 0,
    refreshPlayer: 0,
    _syncLivePip: 0,
    _syncStillBatchActivity: 0,
    _syncActivityVisibility: 0,
  };
  const progressEl = {
    textContent: '',
    classList: {
      toggle: (name, force) => { force ? classes.add(name) : classes.delete(name); return force; },
      contains: name => classes.has(name),
    },
  };
  const fakeStudio = {
    root: {hidden: false},
    inspectorTarget: {kind: 'story'},
    progressEl,
    stopButton: {hidden: true, title: ''},
    downloadVideo: {disabled: false, title: '', dataset: {}},
    refreshHistory: () => { calls.refreshHistory += 1; },
    showStory: () => { calls.showStory += 1; },
    syncSaveStatus: () => { calls.syncSaveStatus += 1; },
    refreshProjectTrigger: () => { calls.refreshProjectTrigger += 1; },
    renderNavigation: () => { calls.renderNavigation += 1; },
    refreshPlayer: () => { calls.refreshPlayer += 1; },
    _syncLivePip: () => { calls._syncLivePip += 1; },
    _syncStillBatchActivity: () => { calls._syncStillBatchActivity += 1; },
    _syncActivityVisibility: () => { calls._syncActivityVisibility += 1; },
    host: {
      feedNote: null,
      watch: () => ({...idleWatch(), running: true, remaining: 1, step: 4, max: 20}),
      runningBox: () => 1,
      titleOf: () => 'Clip 1',
      progress: () => 'Rendering Clip 1 · 4/20',
      editor: {host: {projectAttached: false}},
    },
  };
  for (let i = 0; i < 50; i += 1) {
    Studio.prototype.refreshProgress.call(fakeStudio);
  }
  assert.equal(progressEl.textContent, 'Rendering Clip 1 · 4/20');
  assert.equal(fakeStudio.stopButton.hidden, false);
  assert.equal(calls.refreshHistory, 0, 'refreshProgress must not call refreshHistory');
  assert.equal(calls.showStory, 0, 'refreshProgress must not call showStory');
  assert.equal(calls.syncSaveStatus, 0, 'refreshProgress must not call syncSaveStatus');
  assert.equal(calls.refreshProjectTrigger, 0, 'refreshProgress must not call refreshProjectTrigger');
  assert.equal(calls.renderNavigation, 0, 'refreshProgress must not call renderNavigation');
  assert.equal(calls.refreshPlayer, 50, 'refreshProgress must keep live player preview updated');
  assert.equal(calls._syncLivePip, 50, 'refreshProgress must keep live PiP updated');
});

test('Studio._syncProgressTick invokes refreshProgress instead of refresh on 1 Hz ticks and clears timer when inactive or detached', context => {
  context.mock.timers.enable({apis: ['setInterval']});
  const calls = {refresh: 0, refreshProgress: 0};
  const fakeStudio = {
    root: {hidden: false},
    host: {},
    progressBar: {},
    _progressTickTimer: null,
    _clearProgressTick: Studio.prototype._clearProgressTick,
    refresh: () => { calls.refresh += 1; },
    refreshProgress: () => { calls.refreshProgress += 1; },
  };
  Studio.prototype._syncProgressTick.call(fakeStudio, true);
  assert.notEqual(fakeStudio._progressTickTimer, null, 'active tick should schedule interval');

  context.mock.timers.tick(3000);
  assert.equal(calls.refreshProgress, 3, 'each 1 Hz tick must call refreshProgress');
  assert.equal(calls.refresh, 0, '1 Hz progress ticks must never call full refresh');

  Studio.prototype._syncProgressTick.call(fakeStudio, false);
  assert.equal(fakeStudio._progressTickTimer, null, 'inactive call must clear interval');

  context.mock.timers.tick(2000);
  assert.equal(calls.refreshProgress, 3, 'cleared timer must not fire again');
  assert.equal(calls.refresh, 0);

  // Self-clearing guard when Studio root becomes hidden mid-interval
  Studio.prototype._syncProgressTick.call(fakeStudio, true);
  assert.notEqual(fakeStudio._progressTickTimer, null);
  fakeStudio.root.hidden = true;
  context.mock.timers.tick(1000);
  assert.equal(fakeStudio._progressTickTimer, null, 'hidden Studio root must self-clear interval');
  assert.equal(calls.refreshProgress, 3, 'hidden Studio root must skip refreshProgress');

  // Self-clearing guard when host detaches mid-interval
  fakeStudio.root.hidden = false;
  Studio.prototype._syncProgressTick.call(fakeStudio, true);
  assert.notEqual(fakeStudio._progressTickTimer, null);
  fakeStudio.host = null;
  context.mock.timers.tick(1000);
  assert.equal(fakeStudio._progressTickTimer, null, 'detached host must self-clear interval');
  assert.equal(calls.refreshProgress, 3, 'detached host must skip refreshProgress');
});

test('Studio.refreshProgress renders stillBatch only when a still batch is active', () => {
  const classes = new Set();
  const progressEl = {
    textContent: '',
    classList: {
      toggle: (name, force) => { force ? classes.add(name) : classes.delete(name); return force; },
      contains: name => classes.has(name),
    },
  };
  let activeStillBatch = null;
  let stillBatchRenderCalls = 0;
  const fakeStudio = {
    root: {hidden: false},
    progressEl,
    stopButton: {hidden: true, title: ''},
    isTimelineExpanded: () => false,
    isStoryboardActive: () => false,
    refreshPlayer: () => {},
    syncStageMaskPreview: () => {},
    _syncLivePip: () => {},
    host: {
      feedNote: null,
      watch: () => ({...idleWatch(), running: true, remaining: 1}),
      runningBox: () => 1,
      titleOf: () => 'Clip 1',
      progress: () => 'Rendering stills…',
      stillBatch: () => activeStillBatch,
      editor: {
        host: {projectAttached: false, stillBatch: () => activeStillBatch},
        stillBatch: {render: () => { stillBatchRenderCalls += 1; }},
      },
    },
  };

  // No active still batch: zero overhead, stillBatch.render not invoked
  Studio.prototype.refreshProgress.call(fakeStudio);
  assert.equal(stillBatchRenderCalls, 0, 'refreshProgress must not render stillBatch when no still batch is active');

  // Active still batch via host.stillBatch(): toolbar & modal stay updated on 1 Hz ticks
  activeStillBatch = {state: 'running', done: 1, total: 4};
  Studio.prototype.refreshProgress.call(fakeStudio);
  assert.equal(stillBatchRenderCalls, 1, 'refreshProgress must render stillBatch when host.stillBatch() is active');

  // Active still batch via fallback host.editor.host.stillBatch()
  delete fakeStudio.host.stillBatch;
  Studio.prototype.refreshProgress.call(fakeStudio);
  assert.equal(stillBatchRenderCalls, 2, 'refreshProgress must render stillBatch when editor.host.stillBatch() is active');
});

test('Studio._isViewerShowingSameLive returns false while Storyboard is active', () => {
  let storyboardActive = false;
  const fakeStudio = {
    root: {hidden: false},
    focusPage: null,
    mobileMedia: {matches: false},
    mobilePage: 'viewer',
    isTimelineExpanded: () => false,
    isStoryboardActive: () => storyboardActive,
    host: {
      editor: {
        box: () => ({id: 'c1'}),
      },
    },
  };
  const live = {kind: 'clip', id: 'c1', hasPreview: true};

  assert.equal(Studio.prototype._isViewerShowingSameLive.call(fakeStudio, live), true);
  storyboardActive = true;
  assert.equal(
    Studio.prototype._isViewerShowingSameLive.call(fakeStudio, live),
    false,
    '_isViewerShowingSameLive must return false while Storyboard hides the Compact Stage viewer',
  );
});

test('Studio.refreshProgress skips refreshPlayer, syncStageMaskPreview, and storyboardView.render when Storyboard is active', () => {
  const classes = new Set();
  const calls = {
    refreshPlayer: 0,
    syncStageMaskPreview: 0,
    _hideStageMaskPreview: 0,
    _syncLivePip: 0,
    storyboardRender: 0,
  };
  const pipWatches = [];
  const progressEl = {
    textContent: '',
    classList: {
      toggle: (name, force) => { force ? classes.add(name) : classes.delete(name); return force; },
      contains: name => classes.has(name),
    },
  };
  const activeWatch = {...idleWatch(), running: true, remaining: 1, step: 7, max: 20};
  const fakeStudio = {
    root: {hidden: false},
    _playerDirty: false,
    progressEl,
    stopButton: {hidden: true, title: ''},
    isTimelineExpanded: () => false,
    isStoryboardActive: () => true,
    refreshPlayer: () => { calls.refreshPlayer += 1; },
    syncStageMaskPreview: () => { calls.syncStageMaskPreview += 1; },
    _hideStageMaskPreview: () => { calls._hideStageMaskPreview += 1; },
    _syncLivePip: watch => {
      calls._syncLivePip += 1;
      pipWatches.push(watch);
    },
    storyboardView: {
      render: () => { calls.storyboardRender += 1; },
    },
    host: {
      feedNote: null,
      watch: () => activeWatch,
      runningBox: () => 1,
      titleOf: () => 'Clip 1',
      progress: () => 'Rendering Clip 1 · 7/20',
      editor: {host: {projectAttached: false}},
    },
  };

  Studio.prototype.refreshProgress.call(fakeStudio);

  assert.equal(progressEl.textContent, 'Rendering Clip 1 · 7/20');
  assert.equal(fakeStudio._playerDirty, true, 'refreshProgress must mark player dirty while Storyboard is active');
  assert.equal(calls._hideStageMaskPreview, 1, 'refreshProgress must hide stage mask preview while Storyboard is active');
  assert.equal(calls._syncLivePip, 1, 'refreshProgress must keep live PiP updated while Storyboard is active');
  assert.equal(pipWatches[0], activeWatch);
  assert.equal(calls.refreshPlayer, 0, 'refreshProgress must skip refreshPlayer while Storyboard is active');
  assert.equal(calls.syncStageMaskPreview, 0, 'refreshProgress must skip syncStageMaskPreview while Storyboard is active');
  assert.equal(calls.storyboardRender, 0, 'refreshProgress must never call storyboardView.render');
});

test('post receives the 0-based step index and ahead: 1 never posts step 2 after step 1 fails', async () => {
  const handlers = new Map();
  const calls = [];
  const ends = [];
  const feed = new QueueFeed({
    total: 3,
    ahead: 1,
    retryDelays: [],
    post: async (index) => {
      calls.push(index);
      return `step-${index}`;
    },
    cancel: async () => {},
    lookup: async () => 'queued',
    listen: (type, handler) => { handlers.set(type, handler); return () => handlers.delete(type); },
    onEnd: (outcome) => ends.push(outcome),
  });
  const send = (type, detail) => handlers.get(type)?.({detail});
  const settle = () => new Promise((resolve) => setImmediate(resolve));

  await feed.start();
  assert.deepEqual(calls, [0]);

  send('execution_success', {prompt_id: 'step-0'});
  await settle();
  assert.deepEqual(calls, [0, 1]);

  send('execution_error', {
    prompt_id: 'step-1',
    node_id: '42',
    node_type: 'H3TimelineNode',
    exception_message: 'Boom',
  });
  await settle();
  assert.deepEqual(calls, [0, 1], 'step 2 must never be posted after step 1 fails');
  assert.equal(ends.length, 1);
  assert.equal(ends[0].reason, 'failed');
  assert.equal(ends[0].succeeded, 1);
  assert.equal(ends[0].left, 2);
});

test('lookupRunState and lookupRunOutcome enforce timeout on hung ComfyUI server and extract history node errors', async () => {
  // 1) Hung /queue fetch (zombie ComfyUI process holding TCP port open) rejects promptly after timeoutMs!
  await assert.rejects(
    lookupRunState('hung-prompt', () => new Promise(() => {}), {timeoutMs: 25}),
    /timed out|not responding/i,
  );

  // 2) History execution_error extracts real node_id, node_type, and exception_message.
  const outcome = await lookupRunOutcome(
    'err-prompt',
    async (url) => ({
      ok: true,
      status: 200,
      json: async () => (
        url === '/queue'
          ? {queue_running: [], queue_pending: []}
          : {
              'err-prompt': {
                status: {
                  status_str: 'error',
                  messages: [
                    ['execution_start', {prompt_id: 'err-prompt'}],
                    ['execution_error', {
                      prompt_id: 'err-prompt',
                      node_id: '10302',
                      node_type: 'H3C_ContinuationModel',
                      exception_message: 'Out of memory on block 28',
                    }],
                  ],
                },
              },
            }
      ),
    }),
  );
  assert.equal(outcome.state, 'error');
  assert.equal(outcome.detail?.node_id, '10302');
  assert.equal(outcome.detail?.node_type, 'H3C_ContinuationModel');
  assert.match(outcome.detail?.exception_message ?? '', /Out of memory/);
});

test('QueueFeed surfaces unreachable ComfyUI after consecutive lookup failures instead of hanging silently', async () => {
  const handlers = new Map();
  const ends = [];
  let count = 0;
  let shouldFail = false;
  const feed = new QueueFeed({
    total: 3,
    ahead: 2,
    goneConfirmMs: 5000,
    post: async () => `run${++count}`,
    cancel: async () => {},
    lookup: async () => {
      if (shouldFail) throw new Error('ComfyUI request timed out');
      return 'queued';
    },
    listen: (type, handler) => { handlers.set(type, handler); return () => handlers.delete(type); },
    onEnd: (outcome) => ends.push(outcome),
  });
  await feed.start();

  // Strike 1: transient failure does not immediately kill the feed.
  shouldFail = true;
  await feed.reconcile();
  assert.equal(ends.length, 0, 'single lookup failure must wait for confirmation');

  // Strike 2: persistent server hang/crash stops feed with visible unreachable message!
  await feed.reconcile();
  assert.equal(ends.length, 1);
  assert.equal(ends[0].reason, 'unreachable');
  assert.match(feedNote(ends[0]) ?? '', /lost connection to ComfyUI/i);
});

test('DirectRunMonitor surfaces single-clip ComfyUI crash/restart and server hang (never fails silently)', async () => {
  // Case A: Generation #1 — ComfyUI crashes mid-step and restarts with empty queue/history.
  const handlersA = new Map();
  const lostA = [];
  const resolvedA = [];
  let stateA = 'queued';
  const monA = new DirectRunMonitor({
    goneConfirmMs: 5000,
    watchdogMs: 60000,
    lookup: async () => ({state: stateA}),
    listen: (type, handler) => { handlersA.set(type, handler); return () => handlersA.delete(type); },
    onLost: (id, info) => lostA.push({id, ...info}),
    onResolved: (id, info) => resolvedA.push({id, ...info}),
  });
  monA.track('gen-1-prompt');
  stateA = 'gone';
  await monA.reconcile();
  assert.equal(lostA.length, 0, 'first gone check schedules confirmation');
  await monA.reconcile();
  assert.equal(lostA.length, 1, 'confirmed vanished prompt must notify Studio visibly');
  assert.equal(lostA[0].id, 'gen-1-prompt');
  assert.equal(lostA[0].reason, 'cleared');
  assert.match(lostA[0].message, /restarted|cleared/i);
  monA.close();

  // Case B: Generation #2 — ComfyUI deadlocks holding TCP open (consecutive lookup timeouts).
  const handlersB = new Map();
  const lostB = [];
  const monB = new DirectRunMonitor({
    goneConfirmMs: 5000,
    watchdogMs: 60000,
    lookup: async () => { throw new Error('ComfyUI /queue timed out after 8000ms'); },
    listen: (type, handler) => { handlersB.set(type, handler); return () => handlersB.delete(type); },
    onLost: (id, info) => lostB.push({id, ...info}),
  });
  monB.track('gen-2-prompt');
  await monB.reconcile();
  assert.equal(lostB.length, 0, 'first timeout schedules confirmation');
  await monB.reconcile();
  assert.equal(lostB.length, 1, 'confirmed unresponsive ComfyUI must surface visible connection-lost error');
  assert.equal(lostB[0].id, 'gen-2-prompt');
  assert.equal(lostB[0].reason, 'unreachable');
  assert.match(lostB[0].message, /lost connection to ComfyUI/i);
  monB.close();
});

test('formatPromptQueueError surfaces specific node_errors and Studio.refresh highlights watch.failure', () => {
  const msg = formatPromptQueueError(
    {
      error: {message: 'Prompt outputs failed validation'},
      node_errors: {
        10302: {
          class_type: 'H3C_ContinuationModel',
          errors: [{message: 'Value not in list', details: 'stg_mode: bad'}],
        },
      },
    },
    (id) => (String(id) === '10302' ? '2. H3 Continuation Model' : ''),
  );
  assert.match(msg, /2\. H3 Continuation Model/);
  assert.match(msg, /Value not in list/);
  assert.match(msg, /stg_mode: bad/);

  // Studio.refresh must apply h3cx-progress-warn when watch.failure is set even if feedNote is null!
  const classes = new Set();
  const progressEl = {
    textContent: '',
    classList: {
      toggle: (name, force) => { force ? classes.add(name) : classes.delete(name); return force; },
      contains: (name) => classes.has(name),
    },
  };
  const fakeStudio = {
    root: {hidden: false},
    inspectorTarget: {kind: 'story'},
    progressEl,
    stopButton: {hidden: false},
    downloadVideo: {disabled: false, title: '', dataset: {}},
    refreshHistory: () => {},
    showStory: () => {},
    syncSaveStatus: () => {},
    refreshProjectTrigger: () => {},
    _syncStillBatchActivity: () => {},
    _syncActivityVisibility: () => {},
    renderNavigation: () => {},
    refreshPlayer: () => {},
    host: {
      feedNote: null,
      feedMessage: null,
      watch: () => ({
        ...idleWatch(),
        failure: {node: '10302', type: 'H3C_ContinuationModel', message: 'CUDA error'},
      }),
      runningBox: () => 1,
      titleOf: () => '',
      progress: () => 'Render failed: H3C_ContinuationModel: CUDA error',
      editor: {
        host: {projectAttached: false},
        box: () => null,
        fullLink: {hidden: true, getAttribute: () => null},
        fullDownloadLink: {download: ''},
        partialVideo: null,
        previewVideo: null,
        status: null,
      },
    },
  };
  Studio.prototype.refresh.call(fakeStudio);
  assert.equal(progressEl.classList.contains('h3cx-progress-warn'), true);
});

test('lookupRunStates fetches /queue once, checks only missing /history/<id> with bounded concurrency, and throws on non-2xx', async () => {
  // 1) Empty input returns an empty Map without any HTTP calls.
  let emptyCalls = 0;
  const emptyMap = await lookupRunStates([], async () => {
    emptyCalls += 1;
    throw new Error('should not be called');
  });
  assert.ok(emptyMap instanceof Map);
  assert.equal(emptyMap.size, 0);
  assert.equal(emptyCalls, 0);

  // 2) 10 tracked prompt IDs: 4 active in /queue (2 running, 2 pending) + 6 absent (3 success, 1 error, 2 gone).
  const ids = ['p1', 'p2', 'p3', 'p4', 'p/5', 'p6', 'p7', 'p8', 'p9', 'p10'];
  const historyPayloads = {
    'p/5': {'p/5': {status: {status_str: 'success'}}},
    p6: {p6: {status: {status_str: 'success'}}},
    p7: {p7: {status: {status_str: 'error'}}},
    p8: {p8: {status: {status_str: 'success'}}},
    p9: {},
    p10: {},
  };
  let queueCalls = 0;
  let queueResolved = false;
  let inFlightHistory = 0;
  let maxInFlightHistory = 0;
  const historyUrls = [];
  const states = await lookupRunStates(ids, async url => {
    if (url === '/queue') {
      queueCalls += 1;
      await new Promise(resolve => setTimeout(resolve, 5));
      queueResolved = true;
      return {
        ok: true,
        status: 200,
        json: async () => ({
          queue_running: [[0, 'p1'], [1, 'p2']],
          queue_pending: [[2, 'p3'], [3, 'p4']],
        }),
      };
    }
    assert.equal(queueResolved, true, '/history must only be fetched after /queue resolves');
    historyUrls.push(url);
    inFlightHistory += 1;
    maxInFlightHistory = Math.max(maxInFlightHistory, inFlightHistory);
    await new Promise(resolve => setTimeout(resolve, 10));
    inFlightHistory -= 1;
    const decoded = decodeURIComponent(url.slice('/history/'.length));
    return {
      ok: true,
      status: 200,
      json: async () => historyPayloads[decoded] ?? {},
    };
  }, {concurrency: 4});

  assert.equal(queueCalls, 1, 'must issue exactly one GET /queue call');
  assert.deepEqual(
    [...historyUrls].sort(),
    ['/history/p%2F5', '/history/p10', '/history/p6', '/history/p7', '/history/p8', '/history/p9'],
    'must only fetch /history/<id> for IDs absent from /queue',
  );
  assert.ok(maxInFlightHistory > 1 && maxInFlightHistory <= 4,
    `expected bounded parallel history lookups in (1, 4], got ${maxInFlightHistory}`);
  assert.equal(states.get('p1'), 'queued');
  assert.equal(states.get('p2'), 'queued');
  assert.equal(states.get('p3'), 'queued');
  assert.equal(states.get('p4'), 'queued');
  assert.equal(states.get('p/5'), 'success');
  assert.equal(states.get('p6'), 'success');
  assert.equal(states.get('p7'), 'error');
  assert.equal(states.get('p8'), 'success');
  assert.equal(states.get('p9'), 'gone');
  assert.equal(states.get('p10'), 'gone');

  // 3) Non-2xx on /queue throws without issuing /history calls.
  let historyCalledAfterQueueErr = false;
  await assert.rejects(
    lookupRunStates(['p1', 'p2'], async url => {
      if (url !== '/queue') historyCalledAfterQueueErr = true;
      return {ok: false, status: 503, json: async () => ({})};
    }),
    /503/,
  );
  assert.equal(historyCalledAfterQueueErr, false);

  // 4) Non-2xx on /history/<id> throws.
  await assert.rejects(
    lookupRunStates(['p1', 'p2'], async url => (
      url === '/queue'
        ? {ok: true, status: 200, json: async () => ({queue_running: [], queue_pending: []})}
        : {ok: false, status: 502, json: async () => ({})}
    )),
    /502/,
  );
});

test('QueueFeed with lookupBatch calls batch once per pass, enforces two-strike gone, handles single-flight overlap and in-flight WS removals', async context => {
  context.mock.timers.enable({apis: ['setTimeout']});
  const handlers = new Map(), posted = [], cancelled = [], ends = [];
  let idCount = 0;
  let lookupCalls = 0;
  let batchCalls = 0;
  let batchInFlight = 0;
  let maxBatchInFlight = 0;
  let failBatch = false;
  const gates = [];
  const stateMap = {run1: 'queued', run2: 'queued', run3: 'queued'};

  const feed = new QueueFeed({
    total: 5,
    ahead: 3,
    goneConfirmMs: 2500,
    post: async () => {
      const id = `run${++idCount}`;
      posted.push(id);
      return id;
    },
    cancel: async ids => { cancelled.push(...ids); },
    lookup: async () => {
      lookupCalls += 1;
      throw new Error('single lookup should not be called when lookupBatch is provided');
    },
    lookupBatch: async ids => {
      batchCalls += 1;
      batchInFlight += 1;
      maxBatchInFlight = Math.max(maxBatchInFlight, batchInFlight);
      if (gates.length) await new Promise(resolve => gates.shift()(resolve));
      batchInFlight -= 1;
      if (failBatch) throw new Error('HTTP 503');
      return new Map(ids.map(id => [id, stateMap[id] ?? 'queued']));
    },
    listen: (type, handler) => { handlers.set(type, handler); return () => handlers.delete(type); },
    onEnd: outcome => ends.push(outcome),
  });
  const send = (type, detail) => handlers.get(type)?.({detail});
  const settle = () => new Promise(resolve => setImmediate(resolve));

  await feed.start();
  assert.deepEqual(posted, ['run1', 'run2', 'run3']);

  // 1) Overlapping reconcile calls run single-flight with one batch call per pass.
  let releasePass1;
  gates.push(resolve => { releasePass1 = resolve; });
  const p1 = feed.reconcile();
  const p2 = feed.reconcile();
  const p3 = feed.reconcile();
  assert.equal(batchCalls, 1);
  releasePass1();
  await Promise.all([p1, p2, p3]);
  assert.equal(maxBatchInFlight, 1, 'overlapping reconcile calls must not overlap lookupBatch');
  assert.equal(batchCalls, 2, 'overlapping reconcile runs one follow-up batch pass');
  assert.equal(lookupCalls, 0);

  // 2) WebSocket execution_success removing an ID while lookupBatch is in flight is skipped cleanly.
  let releaseWsGate;
  gates.push(resolve => { releaseWsGate = resolve; });
  stateMap.run1 = 'error'; // Stale batch result that must be ignored because WS already completed run1.
  const wsReconcile = feed.reconcile();
  send('execution_success', {prompt_id: 'run1'});
  await settle();
  releaseWsGate();
  await wsReconcile;
  assert.equal(ends.length, 0, 'in-flight WS removal must prevent stale batch error from stopping feed');
  assert.deepEqual(posted, ['run1', 'run2', 'run3', 'run4']);

  // 3) Transient lookupBatch failure aborts pass without incrementing goneStrikes.
  stateMap.run2 = 'gone';
  failBatch = true;
  await feed.reconcile();
  assert.equal(feed.goneStrikes.size, 0, 'failed lookupBatch must not increment goneStrikes');
  failBatch = false;

  // 4) Two-strike gone confirmation before reason: cleared.
  await feed.reconcile();
  assert.equal(ends.length, 0, 'first gone strike must not stop feed');
  assert.equal(feed.goneStrikes.get('run2'), 1);

  context.mock.timers.tick(2500);
  await settle();
  assert.equal(ends.length, 1);
  assert.equal(ends[0].reason, 'cleared');
  assert.equal(lookupCalls, 0);
});
