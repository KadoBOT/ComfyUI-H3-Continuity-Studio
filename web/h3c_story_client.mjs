// Studio-native H3 Story Writer client for /h3c/story/{outline,expand,ripple,write,cast,chunk-edit,bridge-draft,job,cancel,templates,settings}.
// Vanilla ES Module (zero deps), supporting injectable fetchImpl and AbortSignal.
import {parseJSON, stringifyJSON} from './h3c_project.mjs?v=13b1a5354f5a';

const DEFAULT_BASE = '/h3c/story';
const DEFAULT_PROMPT_BASE = '/h3c/prompt';
const DEFAULT_POLL_MS = 250;
const DEFAULT_MAX_TRANSIENT_RETRIES = 5;
const DEFAULT_MAX_BACKOFF_MS = 5000;
const TRANSIENT_POLL_STATUSES = new Set([429, 502, 503, 504]);

function isTransientPollError(err, signal) {
  if (signal?.aborted) return false;
  if (err?.name === 'AbortError') return false;
  if (typeof err?.status === 'number') {
    return TRANSIENT_POLL_STATUSES.has(err.status);
  }
  return true;
}

function resolvePromptBase(baseUrl) {
  if (!baseUrl) return DEFAULT_PROMPT_BASE;
  const trimmed = String(baseUrl).replace(/\/+$/, '');
  if (/\/story$/.test(trimmed)) return trimmed.replace(/\/story$/, '/prompt');
  return trimmed || DEFAULT_PROMPT_BASE;
}

function sleep(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(signal.reason ?? new Error('Polling aborted.'));
      return;
    }
    const onAbort = () => {
      clearTimeout(timer);
      reject(signal.reason ?? new Error('Polling aborted.'));
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    signal?.addEventListener('abort', onAbort, {once: true});
  });
}

async function request(path, {
  method = 'GET',
  body,
  fetchImpl = (...args) => globalThis.fetch(...args),
  baseUrl = DEFAULT_BASE,
  signal,
  checkOkField = false,
} = {}) {
  const init = {method, headers: {}};
  if (signal) init.signal = signal;
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = stringifyJSON(body);
  }
  const response = await fetchImpl(`${baseUrl.replace(/\/+$/, '')}${path}`, init);
  let data = null;
  let rawText = '';
  if (typeof response.text === 'function') {
    rawText = await response.text();
    if (rawText) {
      try {
        data = parseJSON(rawText);
      } catch {
        data = null;
      }
    }
  } else if (typeof response.json === 'function') {
    data = await response.json();
  }
  if (!response.ok) {
    const err = new Error(data?.error || rawText || `HTTP ${response.status}`);
    err.status = response.status;
    throw err;
  }
  if (checkOkField && data && data.ok === false) {
    throw new Error(data.error || 'Story request failed.');
  }
  return data;
}

// Payload supports {timeline, total_seconds, pacing, clip_count, replace_existing, update_cast, context_frames, snapshot, timeline_id, sequence, project_id}.
export async function outline(payload = {}, opts = {}) {
  return request('/outline', {...opts, method: 'POST', body: payload, checkOkField: true});
}

// Payload supports {timeline, box_id, force, instruction, update_premise, update_cast, advanced, context_frames, snapshot, timeline_id, sequence, project_id, visual_boxes, chunk_media_mode}.
export async function expandClip(payload = {}, opts = {}) {
  return request('/expand', {...opts, method: 'POST', body: payload, checkOkField: true});
}

// Payload supports {timeline, from_box_id, include_protected, all_later, advanced, update_cast, all_unexpanded, context_frames, snapshot, timeline_id, sequence, project_id}.
export async function rippleDownstream(payload = {}, opts = {}) {
  return request('/ripple', {...opts, method: 'POST', body: payload, checkOkField: true});
}

// Payload supports {timeline, total_seconds, pacing, clip_count, scope, replace_existing, advanced, update_cast, context_frames, snapshot, timeline_id, sequence, project_id}.
export async function writeStory(payload = {}, opts = {}) {
  return request('/write', {...opts, method: 'POST', body: payload, checkOkField: true});
}

// Payload supports {timeline, instruction, mode, bind_clips, snapshot, timeline_id, sequence, project_id}.
export async function generateCast(payload = {}, opts = {}) {
  return request('/cast', {...opts, method: 'POST', body: payload, checkOkField: true});
}

export function formatCastChanges(castChanges) {
  if (!castChanges || typeof castChanges !== 'object') return '';
  const created = Array.isArray(castChanges.created) ? castChanges.created.filter(Boolean) : [];
  const updated = Array.isArray(castChanges.updated) ? castChanges.updated.filter(Boolean) : [];
  const removed = Array.isArray(castChanges.removed) ? castChanges.removed.filter(Boolean) : [];
  const styleUpdated = Boolean(castChanges.style_updated);
  const parts = [];
  if (created.length) {
    const names = created.length <= 3 ? ` (${created.join(', ')})` : '';
    parts.push(`Created ${created.length} cast${names}`);
  }
  if (updated.length) {
    const names = updated.length <= 3 ? ` (${updated.join(', ')})` : '';
    parts.push(`updated ${updated.length}${names}`);
  }
  if (removed.length) {
    const names = removed.length <= 3 ? ` (${removed.join(', ')})` : '';
    parts.push(`removed ${removed.length}${names}`);
  }
  if (styleUpdated) parts.push('style updated');
  if (!parts.length) return '';
  const line = parts.join(', ');
  return line[0].toUpperCase() + line.slice(1);
}

// Payload supports {timeline, sequence, box_id, patch_id, patch_kind, instruction, history, snapshot, timeline_id, chunk_media_mode, visual_boxes}.
export async function chunkEdit(payload = {}, opts = {}) {
  return request('/chunk-edit', {...opts, method: 'POST', body: payload, checkOkField: true});
}

// Payload supports {timeline, sequence, before_box_id, after_box_id, snapshot, timeline_id}.
export async function draftBridge(payload = {}, opts = {}) {
  return request('/bridge-draft', {...opts, method: 'POST', body: payload, checkOkField: true});
}

// Payload supports {field_key, mode, current_value, feedback, attempt, shot_number, item_index, item_label, context, snapshot, timeline_id, project_id}.
export async function assistPromptField(payload = {}, opts = {}) {
  const baseUrl = resolvePromptBase(opts.baseUrl);
  return request('/field-assist', {...opts, baseUrl, method: 'POST', body: payload, checkOkField: true});
}

// Payload supports {block_key, scope, shot_number, mode, style, feedback, attempt, fields, context, snapshot, timeline_id, project_id}.
export async function assistPromptBlock(payload = {}, opts = {}) {
  const baseUrl = resolvePromptBase(opts.baseUrl);
  return request('/block-assist', {...opts, baseUrl, method: 'POST', body: payload, checkOkField: true});
}

export async function pollJob(id, onProgress = null, opts = {}) {
  if (!id) throw new Error('pollJob requires a job id.');
  const intervalMs = opts.intervalMs ?? DEFAULT_POLL_MS;
  const maxTransientRetries = opts.maxTransientRetries ?? DEFAULT_MAX_TRANSIENT_RETRIES;
  const maxBackoffMs = opts.maxBackoffMs ?? DEFAULT_MAX_BACKOFF_MS;
  const sleepImpl = opts.sleepImpl ?? sleep;
  let consecutiveErrors = 0;
  while (true) {
    if (opts.signal?.aborted) {
      throw opts.signal.reason ?? new Error('Polling aborted.');
    }
    try {
      const view = await request(`/job?id=${encodeURIComponent(id)}`, {...opts, method: 'GET'});
      consecutiveErrors = 0;
      if (typeof onProgress === 'function') onProgress(view);
      if (!view || view.state !== 'running') {
        return view;
      }
      await sleepImpl(intervalMs, opts.signal);
    } catch (err) {
      if (!isTransientPollError(err, opts.signal)) {
        throw err;
      }
      consecutiveErrors += 1;
      if (consecutiveErrors > maxTransientRetries) {
        throw err;
      }
      const backoffMs = Math.min(maxBackoffMs, intervalMs * (2 ** consecutiveErrors));
      if (typeof onProgress === 'function') {
        onProgress({
          id,
          state: 'running',
          reconnecting: true,
          retry: consecutiveErrors,
          max_retries: maxTransientRetries,
          progress: `Connection interrupted — reconnecting (${consecutiveErrors}/${maxTransientRetries})…`,
        });
      }
      await sleepImpl(backoffMs, opts.signal);
    }
  }
}

export async function cancel(jobId, opts = {}) {
  return request('/cancel', {...opts, method: 'POST', body: {job: String(jobId ?? '')}});
}

export async function getTemplates(opts = {}) {
  return request('/templates', {...opts, method: 'GET'});
}

export async function loadSettings(query = {}, opts = {}) {
  const params = new URLSearchParams();
  if (query?.project_id) params.set('project_id', String(query.project_id));
  if (query?.timeline_id) params.set('timeline_id', String(query.timeline_id));
  const suffix = params.toString() ? `?${params.toString()}` : '';
  return request(`/settings${suffix}`, {...opts, method: 'GET', checkOkField: true});
}

export async function saveSettings(payload = {}, opts = {}) {
  return request('/settings', {...opts, method: 'POST', body: payload, checkOkField: true});
}

export async function saveApiKey(baseUrl, key, opts = {}) {
  return request('/key', {...opts, method: 'POST', body: {base_url: baseUrl, key}, checkOkField: true});
}

export class StoryClient {
  constructor({
    fetchImpl = (...args) => globalThis.fetch(...args),
    baseUrl = DEFAULT_BASE,
    pollIntervalMs = DEFAULT_POLL_MS,
  } = {}) {
    this._opts = {fetchImpl, baseUrl, intervalMs: pollIntervalMs};
  }

  outline(payload, opts = {}) {
    return outline(payload, {...this._opts, ...opts});
  }

  expandClip(payload, opts = {}) {
    return expandClip(payload, {...this._opts, ...opts});
  }

  rippleDownstream(payload, opts = {}) {
    return rippleDownstream(payload, {...this._opts, ...opts});
  }

  writeStory(payload, opts = {}) {
    return writeStory(payload, {...this._opts, ...opts});
  }

  generateCast(payload, opts = {}) {
    return generateCast(payload, {...this._opts, ...opts});
  }

  chunkEdit(payload, opts = {}) {
    return chunkEdit(payload, {...this._opts, ...opts});
  }

  draftBridge(payload, opts = {}) {
    return draftBridge(payload, {...this._opts, ...opts});
  }

  assistPromptField(payload, opts = {}) {
    return assistPromptField(payload, {...this._opts, ...opts});
  }

  assistPromptBlock(payload, opts = {}) {
    return assistPromptBlock(payload, {...this._opts, ...opts});
  }

  pollJob(id, onProgress = null, opts = {}) {
    return pollJob(id, onProgress, {...this._opts, ...opts});
  }

  cancel(jobId, opts = {}) {
    return cancel(jobId, {...this._opts, ...opts});
  }

  getTemplates(opts = {}) {
    return getTemplates({...this._opts, ...opts});
  }

  loadSettings(query = {}, opts = {}) {
    return loadSettings(query, {...this._opts, ...opts});
  }

  saveSettings(payload, opts = {}) {
    return saveSettings(payload, {...this._opts, ...opts});
  }

  saveApiKey(baseUrl, key, opts = {}) {
    return saveApiKey(baseUrl, key, {...this._opts, ...opts});
  }
}
