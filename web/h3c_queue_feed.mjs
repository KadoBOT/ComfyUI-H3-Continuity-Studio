// Keeps a long Render from sitting in ComfyUI's queue all at once. Render all used to post one run per box that
// isn't rendered yet. Every run renders "the next box that needs it" when it starts, so when one failed (a story of
// 70+ boxes ran the machine out of memory), each run behind it retried the same box and failed the same way.
// The feed posts a few runs ahead, tops the queue up as runs succeed, and stops at the first failure.
// No DOM and no ComfyUI imports, so Node can test it.

export const DEFAULT_AHEAD = 3;
// Checks the posted runs against ComfyUI's queue and history, in case an event was missed or the queue was cleared.
const WATCHDOG_MS = 20000;
const SETTLE_MS = 1000;
const DEFAULT_GONE_CONFIRM_MS = 2500;
const DEFAULT_RETRY_DELAYS = [1500, 3000];

// The setting's value as a count of runs to keep queued: 0 queues everything at once, anything unusable falls back
// to the default.
export function queueAhead(value) {
  if (value == null || value === '') return DEFAULT_AHEAD;
  const count = Math.floor(Number(value));
  return Number.isFinite(count) && count >= 0 ? count : DEFAULT_AHEAD;
}

// Checks ComfyUI's /queue first, then /history/<id> sequentially so a run transitioning out of /queue into
// /history cannot slip between two parallel requests. Non-2xx HTTP responses throw so reconcile treats them
// as transient lookup errors instead of falsely concluding the queue was cleared.
export async function lookupRunState(id, fetchFn = globalThis.fetch) {
  const queueRes = await fetchFn('/queue');
  if (!queueRes.ok) throw new Error(`Queue lookup HTTP ${queueRes.status}`);
  const queue = await queueRes.json();
  const active = [...(queue?.queue_running ?? []), ...(queue?.queue_pending ?? [])];
  if (active.some(row => row?.[1] === id)) return 'queued';
  const histRes = await fetchFn(`/history/${encodeURIComponent(id)}`);
  if (!histRes.ok) throw new Error(`History lookup HTTP ${histRes.status}`);
  const history = await histRes.json();
  const entry = history?.[id];
  if (!entry) return 'gone';
  return entry?.status?.status_str === 'error' ? 'error' : 'success';
}

// Batched variant of lookupRunState: fetches /queue once for all tracked IDs, marks active ones as 'queued',
// and checks /history/<id> with bounded concurrency only for IDs absent from /queue (strictly after /queue resolves).
export async function lookupRunStates(ids, fetchFn = globalThis.fetch, {concurrency = 4} = {}) {
  const uniqueIds = [...new Set(ids ?? [])];
  const results = new Map();
  if (!uniqueIds.length) return results;

  const queueRes = await fetchFn('/queue');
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
        const histRes = await fetchFn(`/history/${encodeURIComponent(id)}`);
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

const clip = (text, length = 240) => {
  const line = String(text ?? '').replace(/\s+/g, ' ').trim();
  return line.length > length ? `${line.slice(0, length - 1)}…` : line;
};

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
    const useBatch = typeof this.lookupBatch === 'function';
    do {
      this.reconcileAgain = false;
      let needsConfirm = false;
      const tracked = [...this.ids];
      let batchStates = null;
      if (useBatch && tracked.length) {
        try { batchStates = await this.lookupBatch(tracked); } catch { return; }
        if (this.ended) return;
      }
      for (const id of tracked) {
        if (this.ended) return;
        if (!this.ids.has(id)) continue;
        let state;
        if (useBatch) {
          state = batchStates instanceof Map ? batchStates.get(id) : batchStates?.[id];
        } else {
          try { state = await this.lookup(id); } catch { return; }
          if (this.ended || !this.ids.has(id)) continue;
        }
        if (state === 'queued') {
          this.goneStrikes.delete(id);
          continue;
        }
        if (state === 'success') {
          this.goneStrikes.delete(id);
          this.event('execution_success', {prompt_id: id});
        } else if (state === 'error') {
          this.goneStrikes.delete(id);
          this.event('execution_error', {prompt_id: id, exception_message: 'The run failed.'});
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
    case 'post': return `Render stopped: could not queue the next run${outcome.message ? ` (${outcome.message})` : ''}.${left}`;
    default: return null;
  }
}
