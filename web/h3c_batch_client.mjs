// Pure client and status-copy helpers for /h3c/timeline/batches*. Zero DOM and zero ComfyUI imports.
import { classifyRenderFailure, estimateRemainingMs, formatDuration, normalizeRenderFailure, stageLabel } from './h3c_render_watch.mjs?v=d0f0d995ed54';
import { formatUserError } from './h3c_copy.mjs?v=57ebc74834cd';

export const BATCHES_URL = '/h3c/timeline/batches';

const BLOCKING_STATES = new Set(['queued', 'running', 'paused']);
const ACTIVE_STATES = new Set(['queued', 'running']);
const NOTICE_CANCEL_CODES = new Set(['interrupted', 'removed_from_queue']);
const ERROR_PAUSE_REASONS = new Set(['step_failed', 'step_interrupted']);

export function isBatchBlocking(batch) {
  return Boolean(batch && BLOCKING_STATES.has(batch.state));
}

export function isBatchActive(batch) {
  return Boolean(batch && ACTIVE_STATES.has(batch.state));
}

export function isBatchPaused(batch) {
  return Boolean(batch && batch.state === 'paused');
}

export function isBatchPausedOnError(batch) {
  return Boolean(batch && batch.state === 'paused' && ERROR_PAUSE_REASONS.has(batch.pause_reason));
}

export function isBatchFailed(batch) {
  if (!batch) return false;
  return batch.state === 'failed' || (batch.state === 'paused' && batch.pause_reason === 'step_failed');
}

export function isBatchRecoverable(batch) {
  if (!batch) return false;
  if (batch.state === 'failed') return true;
  return batch.state === 'cancelled' && NOTICE_CANCEL_CODES.has(batch.error?.code);
}

export function isBatchNotice(batch) {
  return isBatchPaused(batch) || isBatchRecoverable(batch);
}

export function extractRetrySteps(batch) {
  if (!batch || typeof batch !== 'object') {
    return {mode: 'steps', steps: [], remainingCount: 0};
  }
  const mode = batch.mode === 'unrendered' ? 'unrendered' : 'steps';
  const total = nonNegInt(batch.total_steps);
  const completed = nonNegInt(batch.completed_steps);
  const rawSteps = Array.isArray(batch.steps) ? batch.steps : [];
  const startIndex = Math.max(0, nonNegInt(batch.current_index));

  if (mode === 'unrendered') {
    const remainingFromSteps = rawSteps.length > 0 ? Math.max(0, rawSteps.length - startIndex) : 0;
    const remainingCount = remainingFromSteps || Math.max(0, total - completed);
    return {mode: 'unrendered', steps: [], remainingCount};
  }

  if (!rawSteps.length || startIndex >= rawSteps.length) {
    return {mode: 'steps', steps: [], remainingCount: 0};
  }

  const sliced = rawSteps.slice(startIndex).filter((step) => step && typeof step === 'object');
  const lastIdx = sliced.length - 1;
  const steps = sliced.map((step, i) => {
    const clean = {
      kind: step.kind,
      id: step.id,
      defer_full_video: i < lastIdx,
    };
    if (step.number != null) clean.number = step.number;
    if (step.box_id != null) clean.box_id = step.box_id;
    if (step.box_number != null) clean.box_number = step.box_number;
    if (step.label) clean.label = step.label;
    if (step.role) clean.role = step.role;
    if (step.reason) clean.reason = step.reason;
    if (step.mode) clean.mode = step.mode;
    if (step.kind === 'box' && step.unfreeze_ending) clean.unfreeze_ending = true;
    if (step.keep_seed === true) clean.keep_seed = true;
    return clean;
  });
  return {mode: 'steps', steps, remainingCount: steps.length};
}

function requireBatchId(id) {
  if (typeof id !== 'string' || !id.trim()) {
    throw new Error('Batch id is required.');
  }
  return encodeURIComponent(id);
}

async function request(fetchImpl, path, {method = 'GET', headers = {}, body} = {}) {
  const doFetch = typeof fetchImpl === 'function' ? fetchImpl : (...args) => globalThis.fetch(...args);
  const init = {method, headers: {...headers}};
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  const response = await doFetch(`${BATCHES_URL}${path}`, init);
  let data = null;
  let rawText = '';
  if (typeof response.text === 'function') {
    rawText = await response.text();
    if (rawText) {
      try {
        data = JSON.parse(rawText);
      } catch {
        data = null;
      }
    }
  } else if (typeof response.json === 'function') {
    data = await response.json();
  }
  if (!response.ok || data?.ok === false) {
    const error = new Error(formatUserError(
      { message: data?.error || rawText || '', status: response.status },
      'Batch request failed. Try again or check the ComfyUI console.',
    ));
    error.status = response.status;
    if (data?.code !== undefined) error.code = data.code;
    if (data?.batch !== undefined) error.batch = data.batch;
    throw error;
  }
  return data;
}

export async function listBatches(fetchImpl, {sequence, includeFinished} = {}) {
  const params = new URLSearchParams();
  if (typeof sequence === 'string' && sequence !== '') {
    params.set('sequence', sequence);
  }
  if (includeFinished !== undefined) {
    params.set('include_finished', includeFinished ? '1' : '0');
  }
  const query = params.toString();
  return request(fetchImpl, query ? `?${query}` : '', {method: 'GET'});
}

export async function createBatch(fetchImpl, payload, {requestKey} = {}) {
  const headers = {};
  if (typeof requestKey === 'string' && requestKey.trim()) {
    headers['Idempotency-Key'] = requestKey.trim();
  }
  const data = await request(fetchImpl, '', {method: 'POST', headers, body: payload});
  return data?.batch ?? null;
}

export async function getBatch(fetchImpl, id) {
  const data = await request(fetchImpl, `/${requireBatchId(id)}`, {method: 'GET'});
  return data?.batch ?? null;
}

export async function pauseBatch(fetchImpl, id, {immediate = false} = {}) {
  const data = await request(fetchImpl, `/${requireBatchId(id)}/pause`, {
    method: 'POST',
    body: {immediate: Boolean(immediate)},
  });
  return data?.batch ?? null;
}

export async function resumeBatch(fetchImpl, id, {skipFailed = false} = {}) {
  const init = {method: 'POST'};
  if (skipFailed) init.body = {skip_failed: true};
  const data = await request(fetchImpl, `/${requireBatchId(id)}/resume`, init);
  return data?.batch ?? null;
}

export async function cancelBatch(fetchImpl, id) {
  const data = await request(fetchImpl, `/${requireBatchId(id)}/cancel`, {method: 'POST'});
  return data?.batch ?? null;
}

// WebSocket h3c-batch-updated payloads carry batch_id instead of id; normalize so control endpoints always see batch.id.
export function normalizeBatchEvent(detail) {
  if (!detail || typeof detail !== 'object') return null;
  return {
    ...detail,
    id: detail.id ?? detail.batch_id ?? null,
  };
}

async function assertOk(response, label) {
  if (!response || response.ok !== false) return;
  let message = '';
  if (typeof response.text === 'function') {
    const raw = await response.text();
    if (raw) {
      try {
        const parsed = JSON.parse(raw);
        message = parsed?.error || raw;
      } catch {
        message = raw;
      }
    }
  } else if (typeof response.json === 'function') {
    try {
      const parsed = await response.json();
      message = parsed?.error || '';
    } catch {
      message = '';
    }
  }
  const error = new Error(formatUserError(
    { message, status: response.status },
    `${label} failed. Try again or check the ComfyUI console.`,
  ));
  error.status = response.status;
  throw error;
}

// Scoped cancellation for one workflow/sequence. Never calls global queue clear or untargeted interrupt.
// Pass directOnly: true to stop only direct/non-batch prompts while leaving a paused server batch intact.
export async function stopScopedRuns({batch = null, ownPromptIds = [], fetchImpl, directOnly = false} = {}) {
  const doFetch = typeof fetchImpl === 'function' ? fetchImpl : (...args) => globalThis.fetch(...args);
  if (!directOnly && isBatchBlocking(batch) && typeof batch.id === 'string' && batch.id.trim()) {
    const cancelled = await cancelBatch(doFetch, batch.id);
    return {mode: 'batch', batch: cancelled, promptIds: []};
  }
  const ids = [...new Set([...(ownPromptIds ?? [])].filter((id) => typeof id === 'string' && id.trim()))];
  if (!ids.length) {
    return {mode: 'idle', batch: null, promptIds: []};
  }
  // Delete queued items first so no next own prompt starts between delete and interrupt.
  const queueRes = await doFetch('/queue', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({delete: ids}),
  });
  await assertOk(queueRes, 'Queue delete');
  for (const id of ids) {
    const interruptRes = await doFetch('/interrupt', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({prompt_id: id}),
    });
    await assertOk(interruptRes, 'Interrupt');
  }
  return {mode: 'direct', batch: null, promptIds: ids};
}

const cleanLine = (text, maxLength = 240) => {
  const line = String(text ?? '').replace(/\s+/g, ' ').trim();
  return line.length > maxLength ? `${line.slice(0, maxLength - 1)}…` : line;
};

const runCount = (n) => `${n} run${n === 1 ? '' : 's'}`;

const nonNegInt = (value) => Math.max(0, Number.isFinite(Number(value)) ? Math.floor(Number(value)) : 0);

function cancelReasonText(error) {
  const raw = cleanLine(error?.message).replace(/^Stopped:\s*/i, '').replace(/\.+$/, '');
  if (raw) return raw;
  if (error?.code === 'interrupted') return 'the running prompt was interrupted';
  if (error?.code === 'removed_from_queue') return "the queued run was removed from ComfyUI's queue";
  return 'batch stopped';
}

const defaultNow = () => (typeof performance !== 'undefined' && typeof performance.now === 'function'
  ? performance.now()
  : Date.now());

function pausedBatchFailureHint(classified) {
  if (!classified) return '';
  if (classified.category === 'missing_model') {
    return 'Install the missing model file to retry, or cancel the batch and re-queue after changing the loader node.';
  }
  if (classified.category === 'node_error') {
    return 'Check the failing node or ComfyUI log; workflow node edits require cancelling the batch and re-queuing.';
  }
  return classified.hint || '';
}

export function batchProgressText(batch, watch = null, options = {}) {
  if (!batch) return null;
  const total = nonNegInt(batch.total_steps);
  const completed = nonNegInt(batch.completed_steps);
  const currentIndex = nonNegInt(batch.current_index);
  const now = Number.isFinite(options?.nowMs) ? options.nowMs : defaultNow();
  const titleOf = typeof options?.titleOf === 'function' ? options.titleOf : () => '';
  const nodeTypeOf = typeof options?.nodeTypeOf === 'function' ? options.nodeTypeOf : () => '';

  switch (batch.state) {
    case 'running': {
      const stepNum = total > 0 ? Math.min(total, currentIndex + 1) : 0;
      const parts = [`${stepNum}/${total}`];
      const label = cleanLine(batch.current_label);
      if (label) parts.push(label);
      const matchesPrompt = Boolean(
        watch?.running &&
        watch.promptId &&
        batch.current_prompt_id &&
        watch.promptId === batch.current_prompt_id,
      );
      if (matchesPrompt) {
        const stage = watch.nodeId ? stageLabel(titleOf(watch.nodeId), nodeTypeOf(watch.nodeId)) : '';
        if (stage) parts.push(stage);
        if (Number(watch.total) > 0) {
          parts.push(`step ${nonNegInt(watch.step)} of ${nonNegInt(watch.total)}`);
        }
        const elapsedMs = Number.isFinite(watch.startedAt) ? (now - watch.startedAt) : 0;
        if (elapsedMs >= 1000) {
          parts.push(formatDuration(elapsedMs));
        }
        const etaMs = estimateRemainingMs(watch);
        if (etaMs != null && etaMs >= 500) {
          parts.push(`~${formatDuration(etaMs)} left`);
        }
      }
      const detail = parts.join(' · ');
      return batch.pause_requested ? `Pausing after current clip (${detail})…` : `Batch ${detail}`;
    }
    case 'queued':
      return `Batch queued (${runCount(total)}) · waiting for another workflow`;
    case 'paused': {
      if (batch.pause_reason === 'step_failed') {
        const failure = normalizeRenderFailure(batch.error);
        const classified = classifyRenderFailure(failure);
        const label = cleanLine(batch.current_label);
        const nodeName = cleanLine(failure?.node ? (titleOf(failure.node) || failure.type) : (failure?.type || ''));
        const message = cleanLine(failure?.message);
        const subject = [label, nodeName].filter(Boolean).join(' · ');
        const detail = [subject, message].filter(Boolean).join(': ');
        const context = detail ? ` (${detail})` : '';
        const hintText = pausedBatchFailureHint(classified);
        const hint = hintText ? ` — ${hintText}` : '';
        return `Batch paused · ${classified.label}${context} (${completed}/${total} done)${hint}`;
      }
      if (batch.pause_reason === 'step_interrupted') {
        const label = cleanLine(batch.current_label);
        const message = cancelReasonText(batch.error);
        const detail = [label, message].filter(Boolean).join(': ');
        const context = detail ? ` (${detail})` : '';
        return `Batch paused after interrupted step${context} (${completed}/${total} done). Retry, skip step, or cancel.`;
      }
      return batch.pause_reason === 'server_restarted'
        ? `Batch paused after ComfyUI restart (${completed}/${total} done). Resume or cancel.`
        : `Batch paused (${completed}/${total} done). Resume or cancel.`;
    }
    case 'failed': {
      const left = Math.max(0, total - completed);
      const failure = normalizeRenderFailure(batch.error);
      const classified = classifyRenderFailure(failure);
      const label = cleanLine(batch.current_label);
      const nodeName = cleanLine(failure?.node ? (titleOf(failure.node) || failure.type) : (failure?.type || ''));
      const message = cleanLine(failure?.message);
      const subject = [label, nodeName].filter(Boolean).join(' · ');
      const detail = [subject, message].filter(Boolean).join(': ');
      const context = detail ? ` (${detail})` : '';
      const hint = classified.hint ? ` — ${classified.hint}` : '';
      return `Batch failed · ${classified.label}${context} · ${runCount(left)} remaining${hint}`;
    }
    case 'cancelled': {
      if (!NOTICE_CANCEL_CODES.has(batch.error?.code)) return null;
      const left = Math.max(0, total - completed);
      const label = cleanLine(batch.current_label);
      const reason = cancelReasonText(batch.error);
      const detail = [label, reason].filter(Boolean).join(': ');
      return `Batch stopped (${detail}) · ${runCount(left)} remaining.`;
    }
    case 'succeeded':
    default:
      return null;
  }
}
