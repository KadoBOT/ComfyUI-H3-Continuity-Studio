// Dedicated Continuous Export lifecycle client with ComfyUI queue/history reconciliation,
// cancellation, project scoping, and safe preflight response parsing.
// Zero DOM and zero ComfyUI imports so Node tests can exercise every transition offline.
import {lookupRunState as defaultLookupRunState} from './h3c_queue_feed.mjs?v=21397ccc972f';
import {CONTINUOUS_EXPORT_COPY} from './h3c_copy.mjs?v=1834c3fca49d';

export const CONTINUOUS_EXPORT_PHASES = Object.freeze([
  'idle',
  'checking',
  'confirming',
  'queuing',
  'running',
  'complete',
  'error',
  'cancelled',
]);

const BUSY_PHASES = new Set(['checking', 'confirming', 'queuing', 'running']);
export const DEFAULT_WATCHDOG_MS = 15000;

function cleanText(text, maxLength = 240) {
  const plain = String(text ?? '')
    .replace(/<[^>]*>/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
  return plain.length > maxLength ? `${plain.slice(0, maxLength - 1)}…` : plain;
}

function normalizeScope(scope) {
  const projectId = scope?.projectId != null && String(scope.projectId).trim()
    ? String(scope.projectId).trim()
    : null;
  const sequence = scope?.sequence != null && String(scope.sequence).trim()
    ? String(scope.sequence).trim()
    : null;
  return {projectId, sequence};
}

export function scopesMatch(stored, current) {
  const a = normalizeScope(stored);
  const b = normalizeScope(current);
  if (a.projectId && b.projectId && a.projectId !== b.projectId) return false;
  if (a.sequence && b.sequence && a.sequence !== b.sequence) return false;
  return true;
}

// Safely parses a Continuous Export preflight HTTP response without throwing SyntaxError on
// HTML error pages (e.g. 500/502) or malformed payloads.
export async function parsePreflightResponse(response) {
  if (!response || typeof response !== 'object') {
    return {ok: false, error: 'Continuous Export preflight received no response.'};
  }
  const status = Number.isFinite(Number(response.status)) ? Number(response.status) : 0;
  const statusLabel = status > 0 ? `HTTP ${status}` : 'HTTP error';

  if (!response.ok) {
    let detail = '';
    if (typeof response.text === 'function') {
      try {
        const raw = await response.text();
        if (raw) {
          try {
            const parsed = JSON.parse(raw);
            detail = cleanText(parsed?.error ?? parsed?.message ?? '');
          } catch {
            detail = cleanText(raw, 180);
          }
        }
      } catch {
        detail = '';
      }
    } else if (typeof response.json === 'function') {
      try {
        const parsed = await response.json();
        detail = cleanText(parsed?.error ?? parsed?.message ?? '');
      } catch {
        detail = '';
      }
    }
    const statusText = cleanText(response.statusText ?? '', 80);
    const suffix = detail || statusText;
    return {
      ok: false,
      ...(status > 0 ? {status} : {}),
      error: suffix
        ? `Continuous Export preflight failed (${statusLabel}): ${suffix}`
        : `Continuous Export preflight failed (${statusLabel}).`,
    };
  }

  if (typeof response.text === 'function') {
    let raw = '';
    try {
      raw = await response.text();
    } catch (error) {
      return {
        ok: false,
        ...(status > 0 ? {status} : {}),
        error: `Could not read Continuous Export preflight response: ${cleanText(error?.message ?? error)}`,
      };
    }
    try {
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === 'object'
        ? parsed
        : {ok: false, ...(status > 0 ? {status} : {}), error: 'Continuous Export preflight returned an invalid response.'};
    } catch {
      const excerpt = cleanText(raw, 120);
      return {
        ok: false,
        ...(status > 0 ? {status} : {}),
        error: excerpt
          ? `Continuous Export preflight returned non-JSON data (${statusLabel}): ${excerpt}`
          : `Continuous Export preflight returned invalid JSON (${statusLabel}).`,
      };
    }
  }

  if (typeof response.json === 'function') {
    try {
      const parsed = await response.json();
      return parsed && typeof parsed === 'object'
        ? parsed
        : {ok: false, ...(status > 0 ? {status} : {}), error: 'Continuous Export preflight returned an invalid response.'};
    } catch {
      return {
        ok: false,
        ...(status > 0 ? {status} : {}),
        error: `Continuous Export preflight returned invalid JSON (${statusLabel}).`,
      };
    }
  }

  return {ok: false, ...(status > 0 ? {status} : {}), error: 'Continuous Export preflight returned an unreadable response.'};
}

// Extracts the h3c_continuous_export[0] output payload from a ComfyUI /history/{prompt_id} response.
export function extractContinuousExportOutput(history, promptId, nodeId = null) {
  const entry = history?.[promptId];
  const outputs = entry?.outputs;
  if (!outputs || typeof outputs !== 'object') return null;
  if (nodeId != null && String(nodeId) !== '') {
    const direct = outputs[String(nodeId)]?.h3c_continuous_export?.[0];
    if (direct) return direct;
  }
  for (const nodeOut of Object.values(outputs)) {
    const found = nodeOut?.h3c_continuous_export?.[0];
    if (found) return found;
  }
  return null;
}

// Best-effort extraction of an execution_error message from a ComfyUI /history/{prompt_id} entry.
export function extractHistoryError(history, promptId) {
  const entry = history?.[promptId];
  const messages = entry?.status?.messages;
  if (!Array.isArray(messages)) return null;
  for (const item of messages) {
    if (Array.isArray(item) && item[0] === 'execution_error' && item[1] && typeof item[1] === 'object') {
      const msg = cleanText(item[1].exception_message ?? item[1].message ?? '');
      if (msg) return msg;
    }
  }
  return null;
}

function deriveNotice(phase, {result, error, message}) {
  if (phase === 'error') return error || 'Continuous Export failed.';
  if (phase === 'complete') return result?.info || message || 'Continuous Export complete.';
  if (phase === 'cancelled') return message || 'Continuous Export cancelled.';
  if (phase === 'checking') return message || 'Checking sequence for Continuous Export…';
  if (phase === 'confirming') return message || 'Waiting for confirmation to start Continuous Export…';
  if (phase === 'queuing') return message || CONTINUOUS_EXPORT_COPY.queuedNotice;
  if (phase === 'running') return message || CONTINUOUS_EXPORT_COPY.exportingNotice;
  return '';
}

export class ContinuousExportClient {
  constructor({
    getScope = () => ({projectId: null, sequence: null}),
    getNodeId = () => null,
    fetchImpl = (...args) => globalThis.fetch(...args),
    lookupRunState = defaultLookupRunState,
    onChange = () => {},
    watchdogMs = DEFAULT_WATCHDOG_MS,
    setIntervalFn = (fn, ms) => setInterval(fn, ms),
    clearIntervalFn = (id) => clearInterval(id),
  } = {}) {
    this._getScope = getScope;
    this._getNodeId = getNodeId;
    this._fetchImpl = fetchImpl;
    this._lookupRunState = lookupRunState;
    this._onChange = onChange;
    this._watchdogMs = Number.isFinite(Number(watchdogMs)) && Number(watchdogMs) > 0
      ? Number(watchdogMs)
      : DEFAULT_WATCHDOG_MS;
    this._setInterval = setIntervalFn;
    this._clearInterval = clearIntervalFn;

    this._phase = 'idle';
    this._promptId = null;
    this._projectId = null;
    this._sequence = null;
    this._result = null;
    this._error = null;
    this._message = '';
    this._generation = 0;
    this._preflightAbort = null;
    this._watchdog = null;
    this._reconcilePromise = null;
    this._cancelling = false;
    this._disposed = false;
  }

  get phase() { return this._phase; }
  get promptId() { return this._promptId; }
  get projectId() { return this._projectId; }
  get sequence() { return this._sequence; }
  get result() { return this._result; }
  get error() { return this._error; }
  get busy() { return BUSY_PHASES.has(this._phase); }
  get cancelling() { return this._cancelling; }
  get generation() { return this._generation; }
  get hasWatchdog() { return this._watchdog !== null; }
  get notice() {
    return deriveNotice(this._phase, {
      result: this._result,
      error: this._error,
      message: this._message,
    });
  }

  _currentScope() {
    try {
      return normalizeScope(this._getScope());
    } catch {
      return {projectId: null, sequence: null};
    }
  }

  _emit() {
    if (this._disposed) return;
    try {
      this._onChange(this.snapshot());
    } catch {
      // Ignore UI listener errors so state transitions never abort.
    }
  }

  _stopWatchdog() {
    if (this._watchdog !== null) {
      this._clearInterval(this._watchdog);
      this._watchdog = null;
    }
  }

  _startWatchdog() {
    this._stopWatchdog();
    if (this._disposed || this._phase !== 'running' || !this._promptId) return;
    const handle = this._setInterval(() => {
      this.reconcile().catch(() => {});
    }, this._watchdogMs);
    handle?.unref?.();
    this._watchdog = handle;
  }

  _abortPreflight() {
    if (this._preflightAbort) {
      try { this._preflightAbort.abort(); } catch {}
      this._preflightAbort = null;
    }
  }

  snapshot() {
    return {
      phase: this._phase,
      busy: this.busy,
      cancelling: this._cancelling,
      promptId: this._promptId,
      projectId: this._projectId,
      sequence: this._sequence,
      result: this._result,
      error: this._error,
      notice: this.notice,
    };
  }

  snapshotForScope(scope = this._currentScope()) {
    if (this._phase === 'idle') return this.snapshot();
    if (!scopesMatch({projectId: this._projectId, sequence: this._sequence}, scope)) {
      return {
        phase: 'idle',
        busy: false,
        cancelling: false,
        promptId: null,
        projectId: null,
        sequence: null,
        result: null,
        error: null,
        notice: '',
      };
    }
    return this.snapshot();
  }

  isGenerationCurrent(generation) {
    return !this._disposed && generation === this._generation;
  }

  beginChecking(scope = this._currentScope()) {
    if (this._disposed || this.busy) return null;
    const nextScope = normalizeScope(scope);
    this._stopWatchdog();
    this._abortPreflight();
    this._generation += 1;
    const controller = typeof AbortController === 'function' ? new AbortController() : null;
    this._preflightAbort = controller;
    this._phase = 'checking';
    this._promptId = null;
    this._projectId = nextScope.projectId;
    this._sequence = nextScope.sequence;
    this._result = null;
    this._error = null;
    this._message = 'Checking sequence for Continuous Export…';
    this._cancelling = false;
    this._emit();
    return {generation: this._generation, signal: controller?.signal};
  }

  beginConfirming(generation, message = 'Waiting for confirmation to start Continuous Export…') {
    if (!this.isGenerationCurrent(generation)) return false;
    this._preflightAbort = null;
    this._phase = 'confirming';
    this._message = message;
    this._emit();
    return true;
  }

  beginQueuing(promptId, {scope = this._currentScope(), generation = null} = {}) {
    if (this._disposed) return null;
    if (generation != null && generation !== this._generation) return null;
    const nextScope = normalizeScope(scope);
    if (generation == null) {
      if (this.busy) return null;
      this._generation += 1;
      this._projectId = nextScope.projectId;
      this._sequence = nextScope.sequence;
    } else {
      if (!this._projectId && nextScope.projectId) this._projectId = nextScope.projectId;
      if (!this._sequence && nextScope.sequence) this._sequence = nextScope.sequence;
    }
    this._preflightAbort = null;
    this._stopWatchdog();
    this._phase = 'queuing';
    this._promptId = promptId ? String(promptId) : null;
    this._result = null;
    this._error = null;
    this._message = CONTINUOUS_EXPORT_COPY.queuedNotice;
    this._cancelling = false;
    this._emit();
    return this._generation;
  }

  markRunning(assignedPromptId, generation) {
    if (!this.isGenerationCurrent(generation)) return false;
    if (this._phase !== 'queuing') return false;
    if (!scopesMatch({projectId: this._projectId, sequence: this._sequence}, this._currentScope())) {
      this.reset();
      return false;
    }
    if (assignedPromptId) this._promptId = String(assignedPromptId);
    this._phase = 'running';
    this._message = CONTINUOUS_EXPORT_COPY.exportingNotice;
    this._startWatchdog();
    this._emit();
    return true;
  }

  finishCancelled(message = 'Continuous Export cancelled.', generation = this._generation) {
    if (!this.isGenerationCurrent(generation)) return false;
    this._abortPreflight();
    this._stopWatchdog();
    this._phase = 'cancelled';
    this._promptId = null;
    this._result = null;
    this._error = null;
    this._message = message || 'Continuous Export cancelled.';
    this._cancelling = false;
    this._emit();
    return true;
  }

  fail(error, generation = this._generation) {
    if (!this.isGenerationCurrent(generation)) return false;
    this._abortPreflight();
    this._stopWatchdog();
    const text = cleanText(typeof error === 'string' ? error : (error?.message ?? error)) || 'Continuous Export failed.';
    this._phase = 'error';
    this._promptId = null;
    this._result = null;
    this._error = text;
    this._message = '';
    this._cancelling = false;
    this._emit();
    return true;
  }

  handleExecuted(payload, {scope = this._currentScope()} = {}) {
    if (this._disposed || !payload) return false;
    if (this.busy && !scopesMatch({projectId: this._projectId, sequence: this._sequence}, scope)) {
      return false;
    }
    const nextScope = normalizeScope(scope);
    this._abortPreflight();
    this._stopWatchdog();
    this._phase = 'complete';
    this._promptId = null;
    this._projectId = this._projectId ?? nextScope.projectId;
    this._sequence = this._sequence ?? nextScope.sequence;
    this._result = payload;
    this._error = null;
    this._message = payload?.info || 'Continuous Export complete.';
    this._cancelling = false;
    this._emit();
    return true;
  }

  handleRunEvent(type, detail, endedPromptId = null) {
    if (this._disposed) return false;
    if (this._phase !== 'queuing' && this._phase !== 'running') return false;
    const pid = endedPromptId ?? detail?.prompt_id ?? null;
    if (!pid || !this._promptId || String(pid) !== String(this._promptId)) return false;

    if (type === 'execution_error') {
      const detailMsg = cleanText(detail?.exception_message ?? detail?.message ?? '');
      this._stopWatchdog();
      this._phase = 'error';
      this._promptId = null;
      this._result = null;
      this._error = detailMsg ? `Continuous Export failed: ${detailMsg}` : 'Continuous Export failed.';
      this._message = '';
      this._cancelling = false;
      this._emit();
      return true;
    }

    if (type === 'execution_interrupted') {
      this._stopWatchdog();
      this._phase = 'error';
      this._promptId = null;
      this._result = null;
      this._error = 'Continuous Export interrupted.';
      this._message = '';
      this._cancelling = false;
      this._emit();
      return true;
    }

    if (type === 'execution_success') {
      if (this._result) {
        this._stopWatchdog();
        this._phase = 'complete';
        this._promptId = null;
        this._error = null;
        this._message = this._result?.info || 'Continuous Export complete.';
        this._cancelling = false;
        this._emit();
        return true;
      }
      // If execution_success arrived without onExecuted, recover output from /history/{prompt_id}
      // when possible, or finish with a clear error if no output exists.
      const gen = this._generation;
      const targetId = this._promptId;
      this._recoverCompletedFromHistory(targetId, gen).catch(() => {
        if (!this.isGenerationCurrent(gen)) return;
        this.fail('Continuous Export finished without output.', gen);
      });
      return true;
    }

    return false;
  }

  async _fetchHistory(promptId) {
    const res = await this._fetchImpl(`/history/${encodeURIComponent(promptId)}`);
    if (!res?.ok) throw new Error(`History lookup HTTP ${res?.status ?? 'error'}`);
    return res.json();
  }

  async _recoverCompletedFromHistory(promptId, gen) {
    let history = null;
    try {
      history = await this._fetchHistory(promptId);
    } catch {
      if (!this.isGenerationCurrent(gen)) return false;
      this.fail('Continuous Export finished without output.', gen);
      return true;
    }
    if (!this.isGenerationCurrent(gen)) return false;
    if (!scopesMatch({projectId: this._projectId, sequence: this._sequence}, this._currentScope())) {
      this.reset();
      return false;
    }
    const output = extractContinuousExportOutput(history, promptId, this._getNodeId?.());
    if (output) {
      this._stopWatchdog();
      this._phase = 'complete';
      this._promptId = null;
      this._result = output;
      this._error = null;
      this._message = output?.info || 'Continuous Export complete.';
      this._cancelling = false;
      this._emit();
      return true;
    }
    this.fail('Continuous Export finished without output.', gen);
    return true;
  }

  reconcile() {
    if (this._disposed || this._phase !== 'running' || !this._promptId) {
      return Promise.resolve(this.snapshot());
    }
    if (this._reconcilePromise) return this._reconcilePromise;
    const gen = this._generation;
    const targetId = this._promptId;
    const run = (async () => {
      if (!scopesMatch({projectId: this._projectId, sequence: this._sequence}, this._currentScope())) {
        this.reset();
        return this.snapshot();
      }
      let state;
      try {
        state = await this._lookupRunState(targetId, this._fetchImpl);
      } catch {
        // Transient network/server error; retry on next visibilitychange or watchdog tick.
        return this.snapshot();
      }
      if (!this.isGenerationCurrent(gen) || this._phase !== 'running' || this._promptId !== targetId) {
        return this.snapshot();
      }
      if (!scopesMatch({projectId: this._projectId, sequence: this._sequence}, this._currentScope())) {
        this.reset();
        return this.snapshot();
      }
      if (state === 'queued') {
        return this.snapshot();
      }
      if (state === 'success') {
        await this._recoverCompletedFromHistory(targetId, gen);
        return this.snapshot();
      }
      if (state === 'error') {
        let errMsg = null;
        try {
          const history = await this._fetchHistory(targetId);
          errMsg = extractHistoryError(history, targetId);
        } catch {
          errMsg = null;
        }
        if (!this.isGenerationCurrent(gen) || this._phase !== 'running' || this._promptId !== targetId) {
          return this.snapshot();
        }
        this.fail(errMsg ? `Continuous Export failed: ${errMsg}` : 'Continuous Export failed.', gen);
        return this.snapshot();
      }
      // state === 'gone'
      this.fail('Continuous Export is no longer in the ComfyUI queue. You can retry exporting.', gen);
      return this.snapshot();
    })().finally(() => {
      if (this._reconcilePromise === run) this._reconcilePromise = null;
    });
    this._reconcilePromise = run;
    return run;
  }

  async cancel() {
    if (this._disposed) return this.snapshot();
    const activePromptId = (this._phase === 'queuing' || this._phase === 'running') ? this._promptId : null;
    const wasBusy = this.busy;
    this._abortPreflight();
    this._stopWatchdog();
    this._generation += 1;
    const cancelGen = this._generation;

    if (activePromptId) {
      this._cancelling = true;
      this._emit();
      try {
        await this._fetchImpl('/queue', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({delete: [activePromptId]}),
        }).catch(() => {});
        await this._fetchImpl('/interrupt', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({prompt_id: activePromptId}),
        }).catch(() => {});
      } catch {
        // Best-effort server interrupt; always unlock client UI state.
      }
    }

    if (this._disposed || this._generation !== cancelGen) return this.snapshot();
    this._cancelling = false;
    this._promptId = null;
    this._result = null;
    this._error = null;
    if (wasBusy) {
      this._phase = 'cancelled';
      this._message = 'Continuous Export cancelled.';
    } else {
      this._phase = 'idle';
      this._projectId = null;
      this._sequence = null;
      this._message = '';
    }
    this._emit();
    return this.snapshot();
  }

  reset() {
    this._abortPreflight();
    this._stopWatchdog();
    this._generation += 1;
    this._phase = 'idle';
    this._promptId = null;
    this._projectId = null;
    this._sequence = null;
    this._result = null;
    this._error = null;
    this._message = '';
    this._cancelling = false;
    this._emit();
  }

  dispose() {
    if (this._disposed) return;
    this._abortPreflight();
    this._stopWatchdog();
    this._generation += 1;
    this._phase = 'idle';
    this._promptId = null;
    this._projectId = null;
    this._sequence = null;
    this._result = null;
    this._error = null;
    this._message = '';
    this._cancelling = false;
    this._disposed = true;
  }
}
