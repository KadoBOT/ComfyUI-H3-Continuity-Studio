// Keeps a long Render from sitting in ComfyUI's queue all at once. Render all used to post one run per box that
// isn't rendered yet. Every run renders "the next box that needs it" when it starts, so when one failed (a story of
// 70+ boxes ran the machine out of memory), each run behind it retried the same box and failed the same way.
// The feed posts a few runs ahead, tops the queue up as runs succeed, and stops at the first failure.
// No DOM and no ComfyUI imports, so Node can test it.

export const DEFAULT_AHEAD = 3;
// Checks the posted runs against ComfyUI's queue and history, in case an event was missed or the queue was cleared.
const WATCHDOG_MS = 20000;
const DIRECT_WATCHDOG_MS = 10000;
const SETTLE_MS = 1000;
const DEFAULT_GONE_CONFIRM_MS = 2500;
const DEFAULT_RETRY_DELAYS = [1500, 3000];
export const DEFAULT_LOOKUP_TIMEOUT_MS = 8000;

// The setting's value as a count of runs to keep queued: 0 queues everything at once, anything unusable falls back
// to the default.
export function queueAhead(value) {
  if (value == null || value === '') return DEFAULT_AHEAD;
  const count = Math.floor(Number(value));
  return Number.isFinite(count) && count >= 0 ? count : DEFAULT_AHEAD;
}

const clip = (text, length = 240) => {
  const line = String(text ?? '').replace(/\s+/g, ' ').trim();
  return line.length > length ? `${line.slice(0, length - 1)}…` : line;
};

async function fetchWithTimeout(fetchFn, url, timeoutMs = DEFAULT_LOOKUP_TIMEOUT_MS) {
  const ms = Number.isFinite(timeoutMs) && timeoutMs > 0 ? timeoutMs : 0;
  if (!ms) return fetchFn(url);
  const controller = typeof AbortController === 'function' ? new AbortController() : null;
  let timer = null;
  const timeoutPromise = new Promise((_, reject) => {
    timer = setTimeout(() => {
      try { controller?.abort(); } catch { /* ignore */ }
      reject(new Error(`ComfyUI ${url} request timed out (${ms}ms): server is not responding.`));
    }, ms);
    timer?.unref?.();
  });
  try {
    const req = controller && fetchFn.length >= 2
      ? fetchFn(url, {signal: controller.signal})
      : fetchFn(url);
    return await Promise.race([req, timeoutPromise]);
  } finally {
    clearTimeout(timer);
  }
}

function extractHistoryError(entry, id) {
  const messages = Array.isArray(entry?.status?.messages) ? entry.status.messages : [];
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const pair = messages[i];
    if (Array.isArray(pair) && pair[0] === 'execution_error' && pair[1] && typeof pair[1] === 'object') {
      return {
        prompt_id: pair[1].prompt_id ?? id,
        node_id: pair[1].node_id != null ? String(pair[1].node_id) : '',
        node_type: String(pair[1].node_type ?? ''),
        exception_message: String(pair[1].exception_message ?? 'The run failed.'),
      };
    }
  }
  return {prompt_id: id, node_id: '', node_type: '', exception_message: 'The run failed.'};
}

// Checks ComfyUI's /queue first, then /history/<id> sequentially with a bounded timeout so a deadlocked/crashed
// ComfyUI process never hangs reconciliation forever. Returns { state: 'queued'|'success'|'error'|'gone', detail? }.
export async function lookupRunOutcome(id, fetchFn = globalThis.fetch, {timeoutMs = DEFAULT_LOOKUP_TIMEOUT_MS} = {}) {
  const queueRes = await fetchWithTimeout(fetchFn, '/queue', timeoutMs);
  if (!queueRes.ok) throw new Error(`Queue lookup HTTP ${queueRes.status}`);
  const queue = await queueRes.json();
  const active = [...(queue?.queue_running ?? []), ...(queue?.queue_pending ?? [])];
  if (active.some(row => row?.[1] === id)) return {state: 'queued'};
  const histRes = await fetchWithTimeout(fetchFn, `/history/${encodeURIComponent(id)}`, timeoutMs);
  if (!histRes.ok) throw new Error(`History lookup HTTP ${histRes.status}`);
  const history = await histRes.json();
  const entry = history?.[id];
  if (!entry) return {state: 'gone'};
  if (entry?.status?.status_str === 'error') {
    return {state: 'error', detail: extractHistoryError(entry, id)};
  }
  return {state: 'success'};
}

// Checks ComfyUI's /queue first, then /history/<id> sequentially so a run transitioning out of /queue into
// /history cannot slip between two parallel requests. Non-2xx HTTP responses or hung connections throw so
// reconcile treats them as lookup errors instead of falsely concluding the queue was cleared.
export async function lookupRunState(id, fetchFn = globalThis.fetch, options = {}) {
  const outcome = await lookupRunOutcome(id, fetchFn, options);
  return outcome.state;
}

// Batched variant of lookupRunState: fetches /queue once for all tracked IDs, marks active ones as 'queued',
// and checks /history/<id> with bounded concurrency only for IDs absent from /queue (strictly after /queue resolves).
export async function lookupRunStates(ids, fetchFn = globalThis.fetch, {concurrency = 4, timeoutMs = DEFAULT_LOOKUP_TIMEOUT_MS} = {}) {
  const uniqueIds = [...new Set(ids ?? [])];
  const results = new Map();
  if (!uniqueIds.length) return results;

  const queueRes = await fetchWithTimeout(fetchFn, '/queue', timeoutMs);
  if (!queueRes.ok) throw new Error(`Queue lookup HTTP ${queueRes.status}`);
  const queue = await queueRes.json();
  const active = new Set();
  for (const row of [...(queue?.queue_running ?? []), ...(queue?.queue_pending ?? [])]) {
    if (row?.[1] != null) active.add(row[1]);
  }

  const missing = [];
  for (const id of uniqueIds) {
    if (active.has(id)) results.set(id, 'queued');
    else missing.push(id);
  }
  if (!missing.length) return results;

  const limit = Math.max(1, Math.floor(Number(concurrency)) || 1);
  const workerCount = Math.min(limit, missing.length);
  let cursor = 0;
  let failed = false;
  const worker = async () => {
    while (!failed && cursor < missing.length) {
      const id = missing[cursor++];
      try {
        const histRes = await fetchWithTimeout(fetchFn, `/history/${encodeURIComponent(id)}`, timeoutMs);
        if (!histRes.ok) throw new Error(`History lookup HTTP ${histRes.status}`);
        const history = await histRes.json();
        const entry = history?.[id];
        results.set(id, !entry ? 'gone' : (entry?.status?.status_str === 'error' ? 'error' : 'success'));
      } catch (error) {
        failed = true;
        throw error;
      }
    }
  };
  await Promise.all(Array.from({length: workerCount}, () => worker()));
  return results;
}

// Formats a ComfyUI /prompt error response (including per-node validation errors in `node_errors`) clearly.
export function formatPromptQueueError(queued, titleOf = () => '') {
  if (!queued || typeof queued !== 'object') return clip(queued || 'Could not queue prompt.');
  const base = typeof queued.error === 'string'
    ? queued.error
    : String(queued.error?.message ?? 'Prompt failed validation');
  const baseDetails = typeof queued.error === 'object' && queued.error?.details
    ? String(queued.error.details).trim()
    : '';
  const nodeErrors = queued.node_errors && typeof queued.node_errors === 'object'
    ? Object.entries(queued.node_errors)
    : [];
  for (const [nodeId, info] of nodeErrors) {
    const firstErr = Array.isArray(info?.errors) ? info.errors[0] : null;
    if (!firstErr) continue;
    const nodeLabel = String(titleOf?.(nodeId) || info?.class_type || `Node ${nodeId}`).trim();
    const errMsg = String(firstErr.message ?? '').trim();
    const errDetails = String(firstErr.details ?? '').trim();
    const detailPart = [errMsg, errDetails].filter(Boolean).join(' — ');
    if (detailPart) return clip(`${nodeLabel}: ${detailPart}`);
  }
  return clip([base, baseDetails].filter(Boolean).join(' — '));
}

export class QueueFeed {
  // total: runs to post. ahead: how many may wait in ComfyUI's queue, running one included.
  // post(): posts one run and returns its prompt id. cancel(ids): takes those runs out of ComfyUI's queue.
  // lookup(id): 'queued', 'success', 'error' or 'gone'. listen(type, handler): adds a ComfyUI event handler and
  // returns the function that removes it. onEnd(outcome) is called once; onChange() whenever the counts change.
  constructor({
    total,
    ahead = DEFAULT_AHEAD,
    post,
    cancel,
    lookup,
    lookupBatch = null,
    listen,
    onEnd = () => {},
    onChange = () => {},
    goneConfirmMs = DEFAULT_GONE_CONFIRM_MS,
    retryDelays = DEFAULT_RETRY_DELAYS,
  }) {
    this.total = total;
    this.ahead = Math.max(1, ahead);
    this.post = post;
    this.cancel = cancel;
    this.lookup = lookup;
    this.lookupBatch = lookupBatch;
    this.onEnd = onEnd;
    this.onChange = onChange;
    this.goneConfirmMs = Number.isFinite(goneConfirmMs) && goneConfirmMs >= 0 ? goneConfirmMs : DEFAULT_GONE_CONFIRM_MS;
    this.retryDelays = Array.isArray(retryDelays) ? [...retryDelays] : [...DEFAULT_RETRY_DELAYS];
    this.posted = 0;
    this.succeeded = 0;
    this.ids = new Set();
    this.ended = false;
    this.starting = false;
    this.filling = null;
    this.settle = null;
    this.reconciling = false;
    this.reconcileAgain = false;
    this.reconcilePromise = null;
    this.goneStrikes = new Map();
    this.unreachableStrikes = 0;
    this.goneTimer = null;
    this.retryTimer = null;
    this.retryWake = null;
    this.stops = ['execution_success', 'execution_error', 'execution_interrupted', 'status']
      .map(type => listen(type, event => this.event(type, event?.detail ?? event)));
    this.watchdog = setInterval(() => this.reconcile(), WATCHDOG_MS);
    this.watchdog.unref?.();
  }

  // Runs not posted yet.
  get held() { return Math.max(0, this.total - this.posted); }

  get active() { return !this.ended; }

  // Posts the first runs. A run that cannot be posted ends the feed and the error goes to the caller, as it did
  // when every run was posted at once.
  async start() {
    this.starting = true;
    try { await this.fill(); }
    catch (error) { this.close(); throw error; }
    finally { this.starting = false; }
  }

  // Posts until the queue holds `ahead` runs. A call that arrives while posting makes the loop look again.
  fill() {
    if (this.filling) { this.again = true; return this.filling; }
    const run = this.top();
    this.filling = run;
    run.then(() => {}, () => {}).then(() => { if (this.filling === run) this.filling = null; });
    return run;
  }

  _waitRetry(ms) {
    return new Promise(resolve => {
      if (this.ended) { resolve(); return; }
      let doneCalled = false;
      const done = () => {
        if (doneCalled) return;
        doneCalled = true;
        clearTimeout(this.retryTimer);
        this.retryTimer = null;
        if (this.retryWake === done) this.retryWake = null;
        resolve();
      };
      this.retryWake = done;
      this.retryTimer = setTimeout(done, ms);
      this.retryTimer.unref?.();
    });
  }

  async _postNext() {
    const allowRetry = this.posted > 0 && !this.starting && this.retryDelays.length > 0;
    let attempt = 0;
    while (true) {
      try {
        return await this.post(this.posted);
      } catch (error) {
        const status = Number(error?.status);
        const clientError = Number.isFinite(status) && status >= 400 && status < 500;
        if (!allowRetry || clientError || this.ended || attempt >= this.retryDelays.length) throw error;
        const delay = Math.max(0, Number(this.retryDelays[attempt]) || 0);
        attempt += 1;
        await this._waitRetry(delay);
        if (this.ended) return null;
      }
    }
  }

  async top() {
    do {
      this.again = false;
      while (!this.ended && this.ids.size < this.ahead && this.posted < this.total) {
        const id = await this._postNext();
        if (id == null) break;
        if (this.ended) { await this.cancel([id]).catch(() => {}); break; }
        this.ids.add(id);
        this.posted += 1;
        this.onChange();
      }
    } while (this.again && !this.ended);
    this.settled();
  }

  settled() {
    if (!this.ended && this.posted >= this.total && !this.ids.size) this.finish({reason: 'done'});
  }

  event(type, detail) {
    if (this.ended) return;
    if (type === 'status') {
      // The queue emptied with runs of ours unaccounted for; give a late event a moment, then ask ComfyUI.
      if (detail?.exec_info?.queue_remaining === 0 && this.ids.size && !this.settle) {
        this.settle = setTimeout(() => { this.settle = null; this.reconcile(); }, SETTLE_MS);
        this.settle.unref?.();
      }
      return;
    }
    const id = detail?.prompt_id;
    if (!this.ids.has(id)) return;
    this.ids.delete(id);
    this.goneStrikes.delete(id);
    if (type === 'execution_success') { this.succeeded += 1; this.advance(); }
    else this.stop(type === 'execution_error'
      ? {reason: 'failed', node: String(detail?.node_id ?? ''), type: detail?.node_type ?? '', message: clip(detail?.exception_message)}
      : {reason: 'interrupted'});
  }

  advance() {
    this.onChange();
    this.fill().catch(error => this.stop({reason: 'post', message: clip(error?.message ?? error)}));
  }

  // Asks ComfyUI what became of every run that was posted and has not reported.
  // Single-flight so overlapping triggers never run parallel lookup loops; requires 2 consecutive 'gone' strikes
  // before stopping with reason 'cleared'.
  reconcile() {
    if (this.ended) return Promise.resolve();
    if (this.reconciling) {
      this.reconcileAgain = true;
      return this.reconcilePromise;
    }
    this.reconciling = true;
    const run = this._reconcileLoop().finally(() => {
      this.reconciling = false;
      if (this.reconcilePromise === run) this.reconcilePromise = null;
    });
    this.reconcilePromise = run;
    return run;
  }

  async _reconcileLoop() {
    const struckThisCall = new Set();
    let unreachableStruckThisCall = false;
    const useBatch = typeof this.lookupBatch === 'function';
    do {
      this.reconcileAgain = false;
      let needsConfirm = false;
      const tracked = [...this.ids];
      let batchStates = null;
      if (useBatch && tracked.length) {
        try {
          batchStates = await this.lookupBatch(tracked);
          this.unreachableStrikes = 0;
        } catch (err) {
          if (!unreachableStruckThisCall) {
            unreachableStruckThisCall = true;
            this.unreachableStrikes += 1;
          }
          if (this.unreachableStrikes >= 2) {
            await this.stop({reason: 'unreachable', message: clip(err?.message ?? err)});
            return;
          }
          needsConfirm = true;
          if (!this.ended && !this.goneTimer) {
            this.goneTimer = setTimeout(() => {
              this.goneTimer = null;
              this.reconcile();
            }, this.goneConfirmMs);
            this.goneTimer.unref?.();
          }
          return;
        }
        if (this.ended) return;
      }
      for (const id of tracked) {
        if (this.ended) return;
        if (!this.ids.has(id)) continue;
        let raw;
        if (useBatch) {
          raw = batchStates instanceof Map ? batchStates.get(id) : batchStates?.[id];
        } else {
          try {
            raw = await this.lookup(id);
            this.unreachableStrikes = 0;
          } catch (err) {
            if (!unreachableStruckThisCall) {
              unreachableStruckThisCall = true;
              this.unreachableStrikes += 1;
            }
            if (this.unreachableStrikes >= 2) {
              await this.stop({reason: 'unreachable', message: clip(err?.message ?? err)});
              return;
            }
            needsConfirm = true;
            break;
          }
          if (this.ended || !this.ids.has(id)) continue;
        }
        const state = typeof raw === 'string' ? raw : raw?.state;
        const detail = typeof raw === 'object' && raw ? raw.detail : null;
        if (state === 'queued') {
          this.goneStrikes.delete(id);
          continue;
        }
        if (state === 'success') {
          this.goneStrikes.delete(id);
          this.event('execution_success', {prompt_id: id});
        } else if (state === 'error') {
          this.goneStrikes.delete(id);
          this.event('execution_error', {
            prompt_id: id,
            node_id: detail?.node_id ?? '',
            node_type: detail?.node_type ?? '',
            exception_message: detail?.exception_message ?? 'The run failed.',
          });
        } else {
          if (struckThisCall.has(id)) {
            needsConfirm = true;
            continue;
          }
          const strikes = (this.goneStrikes.get(id) ?? 0) + 1;
          if (strikes < 2) {
            this.goneStrikes.set(id, strikes);
            struckThisCall.add(id);
            needsConfirm = true;
          } else {
            this.goneStrikes.delete(id);
            this.ids.delete(id);
            await this.stop({reason: 'cleared'});
            return;
          }
        }
      }
      if (needsConfirm && !this.ended && !this.goneTimer) {
        this.goneTimer = setTimeout(() => {
          this.goneTimer = null;
          this.reconcile();
        }, this.goneConfirmMs);
        this.goneTimer.unref?.();
      }
    } while (this.reconcileAgain && !this.ended);
  }

  // Ends the feed and takes the runs it already posted but ComfyUI has not started out of the queue.
  async stop(outcome = {reason: 'stopped'}) {
    if (this.ended) return;
    const waiting = [...this.ids];
    this.close();
    if (waiting.length && outcome.reason !== 'stopped') await this.cancel(waiting).catch(() => {});
    this.onEnd({...outcome, posted: this.posted, succeeded: this.succeeded, left: this.total - this.succeeded,
      notQueued: this.total - this.posted});
  }

  finish(outcome) {
    this.close();
    this.onEnd({...outcome, posted: this.posted, succeeded: this.succeeded, left: 0, notQueued: 0});
  }

  close() {
    this.ended = true;
    clearInterval(this.watchdog);
    clearTimeout(this.settle);
    this.settle = null;
    clearTimeout(this.goneTimer);
    this.goneTimer = null;
    this.goneStrikes.clear();
    this.unreachableStrikes = 0;
    clearTimeout(this.retryTimer);
    this.retryTimer = null;
    this.retryWake?.();
    for (const stop of this.stops) stop();
    this.stops = [];
  }
}

// The line beside Render once a feed has ended without finishing, or null when it finished or the user stopped it.
// The failed run's own node and message come from the render watch, so this says only what is left.
export function feedNote(outcome) {
  if (!outcome || outcome.reason === 'done' || outcome.reason === 'stopped') return null;
  const left = outcome.left > 0 ? ` ${outcome.left} run${outcome.left === 1 ? '' : 's'} left; press Render to carry on.` : '';
  switch (outcome.reason) {
    case 'failed': return `Render stopped after a failed run.${left}`;
    case 'interrupted': return `Render interrupted.${left}`;
    case 'cleared': return `Render stopped: ComfyUI's queue was cleared.${left}`;
    case 'unreachable': return `Render stopped: lost connection to ComfyUI (server stopped responding or crashed).${left}`;
    case 'post': return `Render stopped: could not queue the next run${outcome.message ? ` (${outcome.message})` : ''}.${left}`;
    default: return null;
  }
}

// Watches direct single-clip / small-count prompt IDs (which do not block single-clip re-queueing like a multi-step
// QueueFeed batch) so a crashed, restarted, or deadlocked ComfyUI server is NEVER silent in Studio.
export class DirectRunMonitor {
  constructor({
    lookup,
    listen,
    onResolved = () => {},
    onLost = () => {},
    goneConfirmMs = DEFAULT_GONE_CONFIRM_MS,
    watchdogMs = DIRECT_WATCHDOG_MS,
  }) {
    this.lookup = lookup;
    this.listen = listen;
    this.onResolved = onResolved;
    this.onLost = onLost;
    this.goneConfirmMs = Number.isFinite(goneConfirmMs) && goneConfirmMs >= 0 ? goneConfirmMs : DEFAULT_GONE_CONFIRM_MS;
    this.watchdogMs = Number.isFinite(watchdogMs) && watchdogMs > 0 ? watchdogMs : DIRECT_WATCHDOG_MS;
    this.ids = new Set();
    this.goneStrikes = new Map();
    this.unreachableStrikes = 0;
    this.closed = false;
    this.reconciling = false;
    this.reconcileAgain = false;
    this.reconcilePromise = null;
    this.settle = null;
    this.confirmTimer = null;
    this.watchdog = null;
    this.stops = [];
  }

  _ensureListeners() {
    if (this.closed || this.stops.length) return;
    this.stops = ['execution_success', 'execution_error', 'execution_interrupted', 'status', 'reconnecting']
      .map(type => this.listen(type, event => this.event(type, event?.detail ?? event)));
    this.watchdog = setInterval(() => this.reconcile(), this.watchdogMs);
    this.watchdog.unref?.();
  }

  _teardownIfIdle() {
    if (this.ids.size > 0) return;
    clearInterval(this.watchdog);
    this.watchdog = null;
    clearTimeout(this.settle);
    this.settle = null;
    clearTimeout(this.confirmTimer);
    this.confirmTimer = null;
    this.goneStrikes.clear();
    this.unreachableStrikes = 0;
    for (const stop of this.stops) stop();
    this.stops = [];
  }

  track(id) {
    if (this.closed || !id) return;
    this.ids.add(id);
    this.goneStrikes.delete(id);
    this.unreachableStrikes = 0;
    this._ensureListeners();
  }

  untrack(id) {
    if (!id) return;
    this.ids.delete(id);
    this.goneStrikes.delete(id);
    this._teardownIfIdle();
  }

  clear() {
    this.ids.clear();
    this._teardownIfIdle();
  }

  event(type, detail) {
    if (this.closed || !this.ids.size) return;
    if (type === 'status') {
      if (detail?.exec_info?.queue_remaining === 0 && !this.settle) {
        this.settle = setTimeout(() => { this.settle = null; this.reconcile(); }, SETTLE_MS);
        this.settle.unref?.();
      }
      return;
    }
    if (type === 'reconnecting') {
      if (!this.settle) {
        this.settle = setTimeout(() => { this.settle = null; this.reconcile(); }, SETTLE_MS);
        this.settle.unref?.();
      }
      return;
    }
    const id = detail?.prompt_id;
    if (!this.ids.has(id)) return;
    this.untrack(id);
  }

  reconcile() {
    if (this.closed || !this.ids.size) return Promise.resolve();
    if (this.reconciling) {
      this.reconcileAgain = true;
      return this.reconcilePromise;
    }
    this.reconciling = true;
    const run = this._reconcileLoop().finally(() => {
      this.reconciling = false;
      if (this.reconcilePromise === run) this.reconcilePromise = null;
    });
    this.reconcilePromise = run;
    return run;
  }

  async _reconcileLoop() {
    const struckThisCall = new Set();
    let unreachableStruckThisCall = false;
    do {
      this.reconcileAgain = false;
      let needsConfirm = false;
      for (const id of [...this.ids]) {
        if (this.closed || !this.ids.has(id)) continue;
        let raw;
        try {
          raw = await this.lookup(id);
          this.unreachableStrikes = 0;
        } catch (err) {
          if (!unreachableStruckThisCall) {
            unreachableStruckThisCall = true;
            this.unreachableStrikes += 1;
          }
          if (this.unreachableStrikes >= 2) {
            const lostIds = [...this.ids];
            this.clear();
            const detailMsg = clip(err?.message ?? err);
            const message = 'Render failed: lost connection to ComfyUI (server stopped responding or crashed).'
              + (detailMsg ? ` ${detailMsg}` : '');
            for (const lostId of lostIds) {
              this.onLost(lostId, {reason: 'unreachable', message});
            }
            return;
          }
          needsConfirm = true;
          break;
        }
        if (this.closed || !this.ids.has(id)) continue;
        const state = typeof raw === 'string' ? raw : raw?.state;
        const detail = typeof raw === 'object' && raw ? raw.detail : null;
        if (state === 'queued') {
          this.goneStrikes.delete(id);
          continue;
        }
        if (state === 'success' || state === 'error') {
          this.untrack(id);
          this.onResolved(id, {state, detail});
          continue;
        }
        if (struckThisCall.has(id)) {
          needsConfirm = true;
          continue;
        }
        const strikes = (this.goneStrikes.get(id) ?? 0) + 1;
        if (strikes < 2) {
          this.goneStrikes.set(id, strikes);
          struckThisCall.add(id);
          needsConfirm = true;
        } else {
          this.untrack(id);
          this.onLost(id, {
            reason: 'cleared',
            message: 'Render failed: ComfyUI restarted or cleared its queue before the run finished.',
          });
        }
      }
      if (needsConfirm && !this.closed && this.ids.size && !this.confirmTimer) {
        this.confirmTimer = setTimeout(() => {
          this.confirmTimer = null;
          this.reconcile();
        }, this.goneConfirmMs);
        this.confirmTimer.unref?.();
      }
    } while (this.reconcileAgain && !this.closed && this.ids.size);
  }

  close() {
    this.closed = true;
    this.clear();
  }
}
