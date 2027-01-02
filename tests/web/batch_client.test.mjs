import assert from 'node:assert/strict';
import test from 'node:test';
import {
  BATCHES_URL,
  batchProgressText,
  cancelBatch,
  createBatch,
  extractRetrySteps,
  getBatch,
  isBatchActive,
  isBatchBlocking,
  isBatchFailed,
  isBatchNotice,
  isBatchPaused,
  isBatchPausedOnError,
  isBatchRecoverable,
  listBatches,
  normalizeBatchEvent,
  pauseBatch,
  resumeBatch,
  stopScopedRuns,
} from '../../web/h3c_batch_client.mjs';
import {idleWatch, normalizeRenderFailure, watchEvent, watchForPrompt} from '../../web/h3c_render_watch.mjs';

function mockFetch(status, body, {asText = true} = {}) {
  const calls = [];
  const fetchImpl = async (url, init = {}) => {
    calls.push({url, init});
    const raw = typeof body === 'string' ? body : JSON.stringify(body);
    return {
      ok: status >= 200 && status < 300,
      status,
      ...(asText ? {text: async () => raw} : {json: async () => JSON.parse(raw)}),
    };
  };
  return {fetchImpl, calls};
}

test('BATCHES_URL and batch state predicates match contract', () => {
  assert.equal(BATCHES_URL, '/h3c/timeline/batches');

  for (const state of ['queued', 'running', 'paused']) {
    assert.equal(isBatchBlocking({state}), true, `${state} should block`);
  }
  for (const state of ['succeeded', 'failed', 'cancelled']) {
    assert.equal(isBatchBlocking({state}), false, `${state} should not block`);
  }
  assert.equal(isBatchBlocking(null), false);
  assert.equal(isBatchBlocking(undefined), false);

  assert.equal(isBatchActive({state: 'queued'}), true);
  assert.equal(isBatchActive({state: 'running'}), true);
  assert.equal(isBatchActive({state: 'paused'}), false);
  assert.equal(isBatchActive({state: 'succeeded'}), false);
  assert.equal(isBatchActive(null), false);

  assert.equal(isBatchPaused({state: 'paused'}), true);
  assert.equal(isBatchPaused({state: 'running'}), false);
  assert.equal(isBatchPaused(null), false);

  assert.equal(isBatchPausedOnError({state: 'paused', pause_reason: 'step_failed'}), true);
  assert.equal(isBatchPausedOnError({state: 'paused', pause_reason: 'step_interrupted'}), true);
  assert.equal(isBatchPausedOnError({state: 'paused', pause_reason: 'user_paused'}), false);
  assert.equal(isBatchPausedOnError({state: 'paused', pause_reason: 'server_restarted'}), false);
  assert.equal(isBatchPausedOnError({state: 'running', pause_reason: 'step_failed'}), false);
  assert.equal(isBatchPausedOnError(null), false);

  assert.equal(isBatchFailed({state: 'failed'}), true);
  assert.equal(isBatchFailed({state: 'paused', pause_reason: 'step_failed'}), true);
  assert.equal(isBatchFailed({state: 'paused', pause_reason: 'step_interrupted'}), false);
  assert.equal(isBatchFailed({state: 'paused', pause_reason: 'user_paused'}), false);
  assert.equal(isBatchFailed({state: 'paused', pause_reason: 'server_restarted'}), false);
  assert.equal(isBatchFailed({state: 'running', pause_reason: 'step_failed'}), false);
  assert.equal(isBatchFailed({state: 'cancelled'}), false);
  assert.equal(isBatchFailed(null), false);

  assert.equal(isBatchNotice({state: 'paused'}), true);
  assert.equal(isBatchNotice({state: 'failed'}), true);
  assert.equal(isBatchNotice({state: 'cancelled', error: {code: 'interrupted'}}), true);
  assert.equal(isBatchNotice({state: 'cancelled', error: {code: 'removed_from_queue'}}), true);
  assert.equal(isBatchNotice({state: 'cancelled', error: {code: 'cancelled'}}), false);
  assert.equal(isBatchNotice({state: 'cancelled', error: {code: 'project_deleted'}}), false);
  assert.equal(isBatchNotice({state: 'cancelled', error: null}), false);
  assert.equal(isBatchNotice({state: 'succeeded'}), false);
  assert.equal(isBatchNotice({state: 'running'}), false);
  assert.equal(isBatchNotice(null), false);

  assert.equal(isBatchRecoverable({state: 'failed'}), true);
  assert.equal(isBatchRecoverable({state: 'cancelled', error: {code: 'interrupted'}}), true);
  assert.equal(isBatchRecoverable({state: 'cancelled', error: {code: 'removed_from_queue'}}), true);
  assert.equal(isBatchRecoverable({state: 'cancelled', error: {code: 'cancelled'}}), false);
  assert.equal(isBatchRecoverable({state: 'paused'}), false);
  assert.equal(isBatchRecoverable({state: 'running'}), false);
  assert.equal(isBatchRecoverable({state: 'succeeded'}), false);
  assert.equal(isBatchRecoverable(null), false);
});

test('listBatches builds URL query params and returns response payload', async () => {
  const payload = {
    ok: true,
    batches: [{id: 'b1', state: 'running'}],
    active_batch_id: 'b1',
    sequence_prompts: ['p1'],
  };
  const {fetchImpl, calls} = mockFetch(200, payload);

  const resDefault = await listBatches(fetchImpl);
  assert.equal(calls[0].url, '/h3c/timeline/batches');
  assert.equal(calls[0].init.method, 'GET');
  assert.deepEqual(resDefault, payload);

  await listBatches(fetchImpl, {sequence: 'scene A', includeFinished: true});
  assert.equal(calls[1].url, '/h3c/timeline/batches?sequence=scene+A&include_finished=1');

  await listBatches(fetchImpl, {sequence: 'main', includeFinished: false});
  assert.equal(calls[2].url, '/h3c/timeline/batches?sequence=main&include_finished=0');
});

test('createBatch sends POST JSON with optional Idempotency-Key and returns batch', async () => {
  const batch = {id: 'b1', state: 'running', sequence: 'main'};
  const {fetchImpl, calls} = mockFetch(201, {ok: true, batch});

  const bodyPayload = {sequence: 'main', mode: 'unrendered', steps: [{kind: 'next'}]};
  const created = await createBatch(fetchImpl, bodyPayload, {requestKey: 'rk-123'});
  assert.deepEqual(created, batch);
  assert.equal(calls[0].url, '/h3c/timeline/batches');
  assert.equal(calls[0].init.method, 'POST');
  assert.equal(calls[0].init.headers['Content-Type'], 'application/json');
  assert.equal(calls[0].init.headers['Idempotency-Key'], 'rk-123');
  assert.deepEqual(JSON.parse(calls[0].init.body), bodyPayload);

  await createBatch(fetchImpl, bodyPayload);
  assert.equal('Idempotency-Key' in calls[1].init.headers, false);
});

test('getBatch, pauseBatch, resumeBatch, and cancelBatch hit expected endpoints and methods', async () => {
  const batch = {id: 'b/1', state: 'paused'};
  const {fetchImpl, calls} = mockFetch(200, {ok: true, batch}, {asText: false});

  assert.deepEqual(await getBatch(fetchImpl, 'b/1'), batch);
  assert.equal(calls[0].url, '/h3c/timeline/batches/b%2F1');
  assert.equal(calls[0].init.method, 'GET');

  await pauseBatch(fetchImpl, 'b/1');
  assert.equal(calls[1].url, '/h3c/timeline/batches/b%2F1/pause');
  assert.equal(calls[1].init.method, 'POST');
  assert.equal(calls[1].init.headers['Content-Type'], 'application/json');
  assert.deepEqual(JSON.parse(calls[1].init.body), {immediate: false});

  await pauseBatch(fetchImpl, 'b/1', {immediate: true});
  assert.deepEqual(JSON.parse(calls[2].init.body), {immediate: true});

  await resumeBatch(fetchImpl, 'b/1');
  assert.equal(calls[3].url, '/h3c/timeline/batches/b%2F1/resume');
  assert.equal(calls[3].init.method, 'POST');
  assert.equal(calls[3].init.body, undefined);

  await resumeBatch(fetchImpl, 'b/1', {skipFailed: true});
  assert.equal(calls[4].url, '/h3c/timeline/batches/b%2F1/resume');
  assert.equal(calls[4].init.method, 'POST');
  assert.deepEqual(JSON.parse(calls[4].init.body), {skip_failed: true});

  await cancelBatch(fetchImpl, 'b/1');
  assert.equal(calls[5].url, '/h3c/timeline/batches/b%2F1/cancel');
  assert.equal(calls[5].init.method, 'POST');
});

test('HTTP errors attach .status, .code, and .batch onto the thrown Error', async () => {
  const existing = {id: 'b-existing', state: 'running', sequence: 'main'};
  const conflict = mockFetch(409, {
    ok: false,
    error: "Sequence 'main' already has an active batch (b-existing).",
    code: 'sequence_batch_active',
    batch: existing,
  });

  await assert.rejects(
    createBatch(conflict.fetchImpl, {sequence: 'main'}),
    (err) => {
      assert.equal(err instanceof Error, true);
      assert.match(err.message, /already has an active batch/);
      assert.equal(err.status, 409);
      assert.equal(err.code, 'sequence_batch_active');
      assert.deepEqual(err.batch, existing);
      return true;
    },
  );

  for (const [status, code] of [[400, 'invalid_batch'], [404, 'batch_not_found'], [422, 'validation_error']]) {
    const mock = mockFetch(status, {ok: false, error: `Fail ${status}`, code});
    await assert.rejects(
      getBatch(mock.fetchImpl, 'missing'),
      (err) => {
        assert.equal(err.status, status);
        assert.equal(err.code, code);
        assert.equal(err.message, `Fail ${status}`);
        assert.equal(err.batch, undefined);
        return true;
      },
    );
  }
});

test('batchProgressText formats every batch state and isolates unrelated watch steps', () => {
  const runningBatch = {
    state: 'running',
    total_steps: 139,
    current_index: 5,
    completed_steps: 5,
    current_label: 'Clip 15',
    current_prompt_id: 'prompt-batch',
    pause_requested: false,
    pause_reason: '',
    error: null,
  };
  const matchingWatch = {...idleWatch(), running: true, promptId: 'prompt-batch', step: 4, total: 8};
  const otherWatch = {...idleWatch(), running: true, promptId: 'prompt-other', step: 99, total: 100};

  assert.equal(batchProgressText(runningBatch, matchingWatch), 'Batch 6/139 · Clip 15 · step 4 of 8');
  assert.equal(batchProgressText(runningBatch, otherWatch), 'Batch 6/139 · Clip 15');
  assert.equal(batchProgressText(runningBatch, {...idleWatch(), running: false, promptId: 'prompt-batch', step: 4, total: 8}),
    'Batch 6/139 · Clip 15');

  const pausingBatch = {...runningBatch, pause_requested: true};
  assert.equal(batchProgressText(pausingBatch, matchingWatch),
    'Pausing after current clip (6/139 · Clip 15 · step 4 of 8)…');
  assert.equal(batchProgressText(pausingBatch, otherWatch),
    'Pausing after current clip (6/139 · Clip 15)…');

  assert.equal(
    batchProgressText({state: 'queued', total_steps: 139, completed_steps: 0}, matchingWatch),
    'Batch queued (139 runs) · waiting for another workflow',
  );
  assert.equal(
    batchProgressText({state: 'queued', total_steps: 1, completed_steps: 0}, matchingWatch),
    'Batch queued (1 run) · waiting for another workflow',
  );

  assert.equal(
    batchProgressText({state: 'paused', total_steps: 139, completed_steps: 6, pause_reason: 'user_paused'}),
    'Batch paused (6/139 done). Resume or cancel.',
  );
  assert.equal(
    batchProgressText({state: 'paused', total_steps: 139, completed_steps: 6, pause_reason: 'server_restarted'}),
    'Batch paused after ComfyUI restart (6/139 done). Resume or cancel.',
  );
  assert.equal(
    batchProgressText({
      state: 'paused',
      total_steps: 5,
      completed_steps: 2,
      pause_reason: 'step_failed',
      current_label: 'Clip 3',
      error: {code: 'execution_error', message: 'CUDA out of memory'},
    }),
    'Batch paused · CUDA out of memory (Clip 3: CUDA out of memory) (2/5 done) — Lower resolution, clip length, or VRAM usage, then retry.',
  );
  assert.equal(
    batchProgressText({
      state: 'paused',
      total_steps: 5,
      completed_steps: 2,
      pause_reason: 'step_failed',
      current_label: 'Clip 3',
      error: {
        code: 'execution_error',
        node_id: '42',
        node_type: 'UNETLoader',
        message: "Value not in list: unet_name: 'missing.safetensors'",
      },
    }),
    "Batch paused · Missing model file (Clip 3 · UNETLoader: Value not in list: unet_name: 'missing.safetensors') (2/5 done) — Install the missing model file to retry, or cancel the batch and re-queue after changing the loader node.",
  );
  assert.equal(
    batchProgressText({
      state: 'paused',
      total_steps: 5,
      completed_steps: 2,
      pause_reason: 'step_failed',
      current_label: 'Clip 3',
      error: {
        code: 'execution_error',
        node_id: '12',
        node_type: 'CustomNode',
        message: 'RuntimeError: shape mismatch',
      },
    }),
    'Batch paused · Node error (Clip 3 · CustomNode: RuntimeError: shape mismatch) (2/5 done) — Check the failing node or ComfyUI log; workflow node edits require cancelling the batch and re-queuing.',
  );
  assert.equal(
    batchProgressText({
      state: 'paused',
      total_steps: 5,
      completed_steps: 2,
      pause_reason: 'step_interrupted',
      current_label: 'Clip 3',
      error: {code: 'interrupted', message: 'Stopped: the running prompt was interrupted.'},
    }),
    'Batch paused after interrupted step (Clip 3: the running prompt was interrupted) (2/5 done). Retry, skip step, or cancel.',
  );

  assert.equal(
    batchProgressText({
      state: 'failed',
      total_steps: 139,
      completed_steps: 6,
      current_label: 'Clip 7',
      error: {code: 'execution_error', message: 'Out of memory'},
    }),
    'Batch failed · CUDA out of memory (Clip 7: Out of memory) · 133 runs remaining — Lower resolution, clip length, or VRAM usage, then retry.',
  );
  assert.equal(
    batchProgressText({
      state: 'failed',
      total_steps: 4,
      completed_steps: 1,
      current_label: 'Clip 2',
      error: {code: 'execution_error', node_id: '12', node_type: 'CustomNode', message: 'RuntimeError: shape mismatch'},
    }),
    'Batch failed · Node error (Clip 2 · CustomNode: RuntimeError: shape mismatch) · 3 runs remaining — Check the failing node settings or ComfyUI log, then retry.',
  );

  assert.equal(
    batchProgressText({
      state: 'cancelled',
      total_steps: 139,
      completed_steps: 6,
      error: {code: 'interrupted', message: 'Stopped: the running prompt was interrupted.'},
    }),
    'Batch stopped (the running prompt was interrupted) · 133 runs remaining.',
  );

  assert.equal(
    batchProgressText({
      state: 'cancelled',
      total_steps: 139,
      completed_steps: 6,
      current_label: 'Clip 7',
      error: {code: 'removed_from_queue', message: "Stopped: the queued run was removed from ComfyUI's queue."},
    }),
    "Batch stopped (Clip 7: the queued run was removed from ComfyUI's queue) · 133 runs remaining.",
  );

  assert.equal(
    batchProgressText({
      state: 'cancelled',
      total_steps: 139,
      completed_steps: 6,
      error: {code: 'cancelled', message: 'Batch cancelled.'},
    }),
    null,
  );
  assert.equal(batchProgressText({state: 'succeeded', total_steps: 139, completed_steps: 139}), null);
  assert.equal(batchProgressText(null, matchingWatch), null);
});

test('watchEvent tracks promptId and outcomePromptId across execution lifecycle and trailing executing: null', () => {
  let watch = idleWatch();
  assert.equal(watch.promptId, null);
  assert.equal(watch.outcomePromptId, null);

  watch = watchEvent(watch, 'execution_start', {prompt_id: 'p-a'});
  assert.equal(watch.running, true);
  assert.equal(watch.promptId, 'p-a');
  assert.equal(watch.outcomePromptId, null);

  watch = watchEvent(watch, 'progress', {value: 3, max: 10});
  assert.equal(watch.promptId, 'p-a');
  assert.equal(watch.step, 3);
  assert.equal(watch.total, 10);

  watch = watchEvent(watch, 'progress', {prompt_id: 'p-a-2', value: 4, max: 10});
  assert.equal(watch.promptId, 'p-a-2');

  watch = watchEvent(watch, 'execution_success', {prompt_id: 'p-a-2'});
  assert.equal(watch.running, false);
  assert.equal(watch.promptId, null);
  assert.equal(watch.outcomePromptId, null);

  // Error followed by ComfyUI trailing executing: null preserves failure + outcomePromptId
  let errWatch = watchEvent(idleWatch(), 'execution_start', {prompt_id: 'p-err'});
  errWatch = watchEvent(errWatch, 'execution_error', {
    prompt_id: 'p-err',
    node_id: '12',
    node_type: 'Sampler',
    exception_message: 'Boom',
  });
  assert.equal(errWatch.running, false);
  assert.equal(errWatch.promptId, null);
  assert.equal(errWatch.outcomePromptId, 'p-err');
  assert.deepEqual(errWatch.failure, {node: '12', type: 'Sampler', message: 'Boom'});

  errWatch = watchEvent(errWatch, 'executing', null);
  assert.equal(errWatch.outcomePromptId, 'p-err');
  assert.equal(errWatch.failure.message, 'Boom');

  // Interrupted followed by trailing executing: null preserves stopped + outcomePromptId
  let intWatch = watchEvent(idleWatch(), 'execution_start', {prompt_id: 'p-int'});
  intWatch = watchEvent(intWatch, 'execution_interrupted', {});
  assert.equal(intWatch.stopped, true);
  assert.equal(intWatch.outcomePromptId, 'p-int');
  intWatch = watchEvent(intWatch, 'executing', null);
  assert.equal(intWatch.stopped, true);
  assert.equal(intWatch.outcomePromptId, 'p-int');

  // Next execution_start clears prior outcomePromptId
  const restarted = watchEvent(errWatch, 'execution_start', {prompt_id: 'p-next'});
  assert.equal(restarted.outcomePromptId, null);
  assert.equal(restarted.failure, null);
  assert.equal(restarted.stopped, false);
});

test('watchForPrompt isolates running progress, previews, queue remaining, and outcomes per promptIds while preserving turn', () => {
  let watch = watchEvent(idleWatch(), 'execution_start', {prompt_id: 'p-a'});
  watch = watchEvent(watch, 'status', {exec_info: {queue_remaining: 5}});
  watch = watchEvent(watch, 'progress', {prompt_id: 'p-a', value: 4, max: 10});
  watch = watchEvent(watch, 'kj_preview_override', {image: 'abc', mime: 'image/webp', step: 4, total: 10});

  const own = watchForPrompt(watch, new Set(['p-a']));
  assert.equal(own.running, true);
  assert.equal(own.promptId, 'p-a');
  assert.equal(own.step, 4);
  assert.equal(own.total, 10);
  assert.equal(own.preview?.data, 'abc');
  assert.equal(own.remaining, 1, 'unowned queue items must not inflate own remaining count');

  const ownTwo = watchForPrompt(watch, ['p-a', 'p-other']);
  assert.equal(ownTwo.remaining, 2);

  const singleStr = watchForPrompt(watch, 'p-a');
  assert.equal(singleStr.running, true);
  assert.equal(singleStr.remaining, 1);

  const unrelated = watchForPrompt(watch, new Set(['p-b']));
  assert.equal(unrelated.running, false);
  assert.equal(unrelated.promptId, null);
  assert.equal(unrelated.step, 0);
  assert.equal(unrelated.total, 0);
  assert.equal(unrelated.remaining, 0);
  assert.equal(unrelated.preview, null);
  assert.equal(unrelated.failure, null);
  assert.equal(unrelated.stopped, false);
  assert.equal(unrelated.turn, false);

  // H3C_StoryTurn hold remains visible on unrelated workflows
  const turnWatch = watchEvent(watch, 'executing', 'h3c_turn');
  const unrelatedDuringTurn = watchForPrompt(turnWatch, new Set(['p-b']));
  assert.equal(unrelatedDuringTurn.turn, true);
  assert.equal(unrelatedDuringTurn.running, false);
  assert.equal(unrelatedDuringTurn.preview, null);

  // Outcome attribution survives trailing executing: null for owner only
  let failed = watchEvent(watch, 'execution_error', {prompt_id: 'p-a', node_id: '5', node_type: 'Sampler', exception_message: 'OOM'});
  failed = watchEvent(failed, 'executing', null);

  const ownerFailed = watchForPrompt(failed, new Set(['p-a']));
  assert.equal(ownerFailed.running, false);
  assert.equal(ownerFailed.remaining, 0);
  assert.equal(ownerFailed.outcomePromptId, 'p-a');
  assert.equal(ownerFailed.failure?.message, 'OOM');

  const otherFailed = watchForPrompt(failed, new Set(['p-b']));
  assert.equal(otherFailed.failure, null);
  assert.equal(otherFailed.outcomePromptId, null);
  assert.equal(otherFailed.stopped, false);

  assert.equal(watchForPrompt(failed, null).failure, null);
});

test('normalizeBatchEvent populates id from batch_id without overwriting explicit id', () => {
  assert.equal(normalizeBatchEvent(null), null);
  const fromWs = normalizeBatchEvent({batch_id: 'b-ws', sequence: 'main', state: 'running'});
  assert.equal(fromWs.id, 'b-ws');
  assert.equal(fromWs.batch_id, 'b-ws');
  assert.equal(fromWs.state, 'running');

  const withId = normalizeBatchEvent({id: 'b-explicit', batch_id: 'b-other', state: 'paused'});
  assert.equal(withId.id, 'b-explicit');
});

test('stopScopedRuns cancels blocking server batch or deletes/interrupts only own direct prompt IDs', async () => {
  // 1) Active server batch -> POST /h3c/timeline/batches/{id}/cancel only.
  const batchCalls = [];
  const batchRes = await stopScopedRuns({
    batch: {id: 'batch-42', state: 'running'},
    ownPromptIds: new Set(['p-should-not-hit']),
    fetchImpl: async (url, init = {}) => {
      batchCalls.push({url, init});
      return {ok: true, status: 200, text: async () => JSON.stringify({ok: true, batch: {id: 'batch-42', state: 'cancelled', error: {code: 'cancelled'}}})};
    },
  });
  assert.equal(batchRes.mode, 'batch');
  assert.equal(batchCalls.length, 1);
  assert.equal(batchCalls[0].url, '/h3c/timeline/batches/batch-42/cancel');
  assert.equal(batchCalls[0].init.method, 'POST');

  // 2) Paused server batch -> still cancels via batch endpoint.
  const pausedCalls = [];
  const pausedRes = await stopScopedRuns({
    batch: {id: 'batch-p', state: 'paused'},
    ownPromptIds: new Set(),
    fetchImpl: async (url, init = {}) => {
      pausedCalls.push({url, init});
      return {ok: true, status: 200, text: async () => JSON.stringify({ok: true, batch: {id: 'batch-p', state: 'cancelled', error: {code: 'cancelled'}}})};
    },
  });
  assert.equal(pausedRes.mode, 'batch');
  assert.equal(pausedCalls[0].url, '/h3c/timeline/batches/batch-p/cancel');

  // 3) Direct own prompts -> POST /queue {delete: [...]} then POST /interrupt {prompt_id} per id.
  const directCalls = [];
  const directRes = await stopScopedRuns({
    batch: null,
    ownPromptIds: new Set(['p-1', 'p-2', '']),
    fetchImpl: async (url, init = {}) => {
      directCalls.push({url, method: init.method, body: JSON.parse(init.body)});
      return {ok: true, status: 200, text: async () => '{"ok":true}'};
    },
  });
  assert.equal(directRes.mode, 'direct');
  assert.deepEqual(directRes.promptIds, ['p-1', 'p-2']);
  assert.deepEqual(directCalls, [
    {url: '/queue', method: 'POST', body: {delete: ['p-1', 'p-2']}},
    {url: '/interrupt', method: 'POST', body: {prompt_id: 'p-1'}},
    {url: '/interrupt', method: 'POST', body: {prompt_id: 'p-2'}},
  ]);

  // 4) Idle (no blocking batch, no ownPromptIds) -> zero fetch calls.
  let idleCount = 0;
  const idleRes = await stopScopedRuns({
    batch: {id: 'done', state: 'succeeded'},
    ownPromptIds: new Set(),
    fetchImpl: async () => { idleCount += 1; },
  });
  assert.equal(idleRes.mode, 'idle');
  assert.equal(idleCount, 0);

  // 5) directOnly: true leaves a paused server batch untouched and stops only own direct prompt IDs.
  const directOnlyCalls = [];
  const directOnlyRes = await stopScopedRuns({
    batch: {id: 'batch-paused', state: 'paused'},
    ownPromptIds: new Set(['p-single']),
    directOnly: true,
    fetchImpl: async (url, init = {}) => {
      directOnlyCalls.push({url, method: init.method, body: JSON.parse(init.body)});
      return {ok: true, status: 200, text: async () => '{"ok":true}'};
    },
  });
  assert.equal(directOnlyRes.mode, 'direct');
  assert.deepEqual(directOnlyCalls, [
    {url: '/queue', method: 'POST', body: {delete: ['p-single']}},
    {url: '/interrupt', method: 'POST', body: {prompt_id: 'p-single'}},
  ]);

  // 6) Non-2xx /queue or /interrupt rejects with status + message instead of silently succeeding.
  await assert.rejects(
    stopScopedRuns({
      batch: null,
      ownPromptIds: new Set(['p-fail-q']),
      fetchImpl: async () => ({ok: false, status: 500, text: async () => 'queue down'}),
    }),
    (err) => err.status === 500 && /queue down/.test(err.message),
  );
  await assert.rejects(
    stopScopedRuns({
      batch: null,
      ownPromptIds: new Set(['p-fail-i']),
      fetchImpl: async (url) => (url === '/queue'
        ? {ok: true, status: 200, text: async () => '{"ok":true}'}
        : {ok: false, status: 503, text: async () => JSON.stringify({error: 'busy'})}),
    }),
    (err) => err.status === 503 && /busy/.test(err.message),
  );
});

test('extractRetrySteps slices steps from current_index, preserves step flags, and supports unrendered mode', () => {
  const failedStepsBatch = {
    id: 'b-fail',
    mode: 'steps',
    state: 'failed',
    total_steps: 4,
    current_index: 1,
    completed_steps: 1,
    steps: [
      {index: 0, kind: 'box', id: 'b1', number: 1, label: 'Clip 1', state: 'succeeded', prompt_id: 'p1', defer_full_video: true},
      {index: 1, kind: 'box', id: 'b2', number: 2, label: 'Clip 2', role: 'outdated', unfreeze_ending: true, keep_seed: true, state: 'failed', prompt_id: 'p2', error: {code: 'oom'}},
      {index: 2, kind: 'layer', id: 'l1', box_id: 'b2', box_number: 2, label: 'Clip 2 · Video A', keep_seed: true, state: 'pending', prompt_id: null},
      {index: 3, kind: 'bridge', id: 'b3', number: 3, mode: 'insert', label: 'Bridge 2→3', state: 'pending', prompt_id: null},
    ],
  };
  const extracted = extractRetrySteps(failedStepsBatch);
  assert.equal(extracted.mode, 'steps');
  assert.equal(extracted.remainingCount, 3);
  assert.deepEqual(extracted.steps, [
    {kind: 'box', id: 'b2', number: 2, label: 'Clip 2', role: 'outdated', unfreeze_ending: true, keep_seed: true, defer_full_video: true},
    {kind: 'layer', id: 'l1', box_id: 'b2', box_number: 2, label: 'Clip 2 · Video A', keep_seed: true, defer_full_video: true},
    {kind: 'bridge', id: 'b3', number: 3, mode: 'insert', label: 'Bridge 2→3', defer_full_video: false},
  ]);

  // Single remaining step has defer_full_video: false.
  const lastStepOnly = extractRetrySteps({...failedStepsBatch, current_index: 3, completed_steps: 3});
  assert.equal(lastStepOnly.remainingCount, 1);
  assert.equal(lastStepOnly.steps[0].defer_full_video, false);

  // Unrendered mode returns remainingCount without explicit steps.
  const unrendered = extractRetrySteps({
    id: 'b-unr',
    mode: 'unrendered',
    state: 'failed',
    total_steps: 8,
    current_index: 2,
    completed_steps: 2,
  });
  assert.deepEqual(unrendered, {mode: 'unrendered', steps: [], remainingCount: 6});

  assert.deepEqual(extractRetrySteps(null), {mode: 'steps', steps: [], remainingCount: 0});
});

test('normalizeRenderFailure normalizes watch/batch payloads and treats empty strings as absent before fallback', () => {
  assert.equal(normalizeRenderFailure(null), null);
  assert.equal(normalizeRenderFailure(undefined), null);
  assert.equal(normalizeRenderFailure({}), null);
  assert.equal(normalizeRenderFailure({node: '  ', type: '', message: ''}), null);

  assert.deepEqual(
    normalizeRenderFailure({
      node: '10',
      type: 'KSampler',
      message: 'CUDA out of memory',
    }),
    {node: '10', type: 'KSampler', message: 'CUDA out of memory'},
  );

  assert.deepEqual(
    normalizeRenderFailure({
      code: 'execution_error',
      node_id: '42',
      node_type: 'UNETLoader',
      exception_message: 'Missing weights',
      step_index: 2,
    }),
    {
      node: '42',
      type: 'UNETLoader',
      message: 'Missing weights',
      code: 'execution_error',
      step_index: 2,
      stepIndex: 2,
    },
  );

  // Empty/whitespace primary fields fall back to node_id / node_type / exception_message.
  assert.deepEqual(
    normalizeRenderFailure({
      node: '',
      node_id: '14',
      type: '   ',
      node_type: 'VAELoader',
      message: '',
      exception_message: 'FileNotFoundError: vae.safetensors',
      stepIndex: 0,
    }),
    {
      node: '14',
      type: 'VAELoader',
      message: 'FileNotFoundError: vae.safetensors',
      step_index: 0,
      stepIndex: 0,
    },
  );
});
