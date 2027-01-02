// Turn ComfyUI's websocket events into render progress and live-preview frames. No DOM, so Node can test it.
export const WATCH_EVENTS = [
  'execution_start', 'executing', 'progress', 'progress_state', 'status', 'execution_success', 'execution_error',
  'execution_interrupted', 'kj_preview_override', 'b_preview', 'b_preview_with_metadata',
  'reconnecting', 'reconnected',
];
export const STATUS_RETRY_DELAYS_MS = [3000, 6000, 12000];
export const DEFAULT_STALL_MS = 30000;
export const MIN_ETA_STEPS = 2;

export function statusRetryDelay(attempt) {
  return Number.isInteger(attempt) && attempt >= 0 && attempt < STATUS_RETRY_DELAYS_MS.length
    ? STATUS_RETRY_DELAYS_MS[attempt]
    : null;
}

const TURN = 'h3c_turn';
const EWMA_ALPHA = 0.35;
const KJ_TYPES = new Set(['image/webp', 'image/jpeg', 'video/mp4']);
const count = (value, fallback = 0) => (Number.isFinite(value) ? value : fallback);
const defaultNow = () => (typeof performance !== 'undefined' && typeof performance.now === 'function'
  ? performance.now()
  : Date.now());
const resolveNow = (nowMs) => (Number.isFinite(nowMs) ? nowMs : defaultNow());
const ended = (watch, change = {}) => ({
  ...watch,
  running: false,
  turn: false,
  nodeId: null,
  preview: null,
  startedAt: null,
  nodeStartedAt: null,
  lastEventAt: null,
  lastStep: 0,
  lastStepAt: null,
  stepSamples: 0,
  stepMs: null,
  ...change,
});

// remaining is ComfyUI's queue_remaining, which counts the running run. ComfyUI sends it before execution_start,
// so the running run is left out only when the text is made.
export function idleWatch() {
  return {
    running: false,
    turn: false,
    promptId: null,
    outcomePromptId: null,
    nodeId: null,
    step: 0,
    total: 0,
    remaining: 0,
    failure: null,
    stopped: false,
    preview: null,
    startedAt: null,
    nodeStartedAt: null,
    lastEventAt: null,
    lastStep: 0,
    lastStepAt: null,
    stepSamples: 0,
    stepMs: null,
    connection: 'connected',
    disconnectedAt: null,
  };
}

function updateStepTiming(watch, nextStep, now, reset = false) {
  if (reset || nextStep < count(watch.lastStep)) {
    return {
      lastStep: nextStep,
      lastStepAt: now,
      stepSamples: 0,
      stepMs: null,
    };
  }
  const prevStep = count(watch.lastStep);
  const prevStepAt = watch.lastStepAt;
  if (!Number.isFinite(prevStepAt)) {
    return {
      lastStep: nextStep,
      lastStepAt: now,
      stepSamples: count(watch.stepSamples),
      stepMs: watch.stepMs ?? null,
    };
  }
  const deltaSteps = nextStep - prevStep;
  const dt = now - prevStepAt;
  if (deltaSteps > 0 && dt > 0) {
    const sampleMs = dt / deltaSteps;
    const prevMs = watch.stepMs;
    const stepMs = Number.isFinite(prevMs) && prevMs > 0
      ? (EWMA_ALPHA * sampleMs) + ((1 - EWMA_ALPHA) * prevMs)
      : sampleMs;
    return {
      lastStep: nextStep,
      lastStepAt: now,
      stepSamples: count(watch.stepSamples) + 1,
      stepMs,
    };
  }
  return {
    lastStep: prevStep,
    lastStepAt: prevStepAt,
    stepSamples: count(watch.stepSamples),
    stepMs: watch.stepMs ?? null,
  };
}

function pickProgressStateNode(nodes, currentNodeId) {
  if (!nodes || typeof nodes !== 'object') return null;
  const entries = Object.entries(nodes).filter(([, entry]) => entry && typeof entry === 'object');
  if (!entries.length) return null;
  const running = entries.filter(([, entry]) => entry.state === 'running');
  const pool = running.length ? running : entries;
  const withSteps = pool.find(([, entry]) => count(entry.max) > 0);
  if (withSteps) return withSteps;
  if (currentNodeId != null) {
    const matching = pool.find(([key, entry]) => String(entry.display_node_id ?? entry.node_id ?? key) === String(currentNodeId));
    if (matching) return matching;
  }
  return running[0] ?? null;
}

export function watchEvent(watch, type, detail, nowMs) {
  const now = resolveNow(nowMs);
  switch (type) {
    case 'execution_start':
      return {
        ...watch,
        running: true,
        turn: false,
        promptId: detail?.prompt_id ?? null,
        outcomePromptId: null,
        nodeId: null,
        step: 0,
        total: 0,
        failure: null,
        stopped: false,
        preview: null,
        startedAt: now,
        nodeStartedAt: now,
        lastEventAt: now,
        lastStep: 0,
        lastStepAt: null,
        stepSamples: 0,
        stepMs: null,
      };
    case 'executing': {
      if (detail == null) return ended(watch, { promptId: null });
      const isObj = typeof detail === 'object';
      const rawNode = isObj ? detail.node : detail;
      if (rawNode == null) return ended(watch, { promptId: null });
      const nodeId = String(rawNode);
      const promptId = (isObj ? detail.prompt_id : null) ?? watch.promptId;
      const startedAt = watch.startedAt ?? now;
      if (nodeId === TURN) {
        return {
          ...watch,
          running: true,
          turn: true,
          promptId,
          nodeId: TURN,
          step: 0,
          total: 0,
          startedAt,
          nodeStartedAt: now,
          lastEventAt: now,
          lastStep: 0,
          lastStepAt: null,
          stepSamples: 0,
          stepMs: null,
        };
      }
      const changed = watch.nodeId !== nodeId;
      return {
        ...watch,
        running: true,
        turn: false,
        promptId,
        nodeId,
        startedAt,
        nodeStartedAt: changed ? now : (watch.nodeStartedAt ?? now),
        lastEventAt: now,
        ...(changed ? { step: 0, total: 0, lastStep: 0, lastStepAt: null, stepSamples: 0, stepMs: null } : {}),
      };
    }
    case 'progress': {
      const nextStep = count(detail?.value);
      const nextTotal = count(detail?.max);
      const nextNodeId = detail?.node != null ? String(detail.node) : watch.nodeId;
      const nodeChanged = nextNodeId != null && watch.nodeId != null && nextNodeId !== watch.nodeId;
      const timing = updateStepTiming(watch, nextStep, now, nodeChanged);
      return {
        ...watch,
        running: true,
        promptId: detail?.prompt_id ?? watch.promptId,
        nodeId: nextNodeId,
        step: nextStep,
        total: nextTotal,
        startedAt: watch.startedAt ?? now,
        nodeStartedAt: nodeChanged ? now : (watch.nodeStartedAt ?? now),
        lastEventAt: now,
        ...timing,
      };
    }
    case 'progress_state': {
      const picked = pickProgressStateNode(detail?.nodes, watch.nodeId);
      const promptId = detail?.prompt_id ?? watch.promptId;
      if (!picked) {
        return watch.running ? { ...watch, promptId, lastEventAt: now } : watch;
      }
      const [key, entry] = picked;
      const nextNodeId = String(entry.display_node_id ?? entry.node_id ?? key);
      const nextStep = count(entry.value);
      const nextTotal = count(entry.max);
      const nodeChanged = watch.nodeId != null && nextNodeId !== watch.nodeId;
      const timing = nextTotal > 0
        ? updateStepTiming(watch, nextStep, now, nodeChanged)
        : (nodeChanged
          ? { lastStep: 0, lastStepAt: null, stepSamples: 0, stepMs: null }
          : { lastStep: count(watch.lastStep), lastStepAt: watch.lastStepAt ?? null, stepSamples: count(watch.stepSamples), stepMs: watch.stepMs ?? null });
      return {
        ...watch,
        running: true,
        turn: nextNodeId === TURN,
        promptId,
        nodeId: nextNodeId,
        step: nextTotal > 0 ? nextStep : (nodeChanged ? 0 : count(watch.step)),
        total: nextTotal > 0 ? nextTotal : (nodeChanged ? 0 : count(watch.total)),
        startedAt: watch.startedAt ?? now,
        nodeStartedAt: nodeChanged ? now : (watch.nodeStartedAt ?? now),
        lastEventAt: now,
        ...timing,
      };
    }
    case 'status': {
      const remaining = detail?.exec_info?.queue_remaining;
      return Number.isFinite(remaining) ? { ...watch, remaining: Math.max(0, remaining) } : watch;
    }
    case 'execution_success':
      return ended(watch, { promptId: null, outcomePromptId: null });
    case 'execution_error':
      return ended(watch, {
        promptId: null,
        outcomePromptId: detail?.prompt_id ?? watch.promptId,
        failure: { node: String(detail?.node_id ?? ''), type: detail?.node_type ?? '', message: detail?.exception_message ?? '' },
      });
    case 'execution_interrupted':
      return ended(watch, {
        promptId: null,
        outcomePromptId: detail?.prompt_id ?? watch.promptId,
        stopped: true,
      });
    case 'kj_preview_override': {
      if (typeof detail?.image !== 'string' || !detail.image || !KJ_TYPES.has(detail.mime)) return watch;
      const msPerStep = detail.avg_step_ms > 0 ? detail.avg_step_ms : null;
      return {
        ...watch,
        lastEventAt: watch.running ? now : watch.lastEventAt,
        preview: {
          source: 'kj', mime: detail.mime, data: detail.image,
          step: count(detail.step, watch.step), total: count(detail.total, watch.total), msPerStep,
        },
      };
    }
    case 'b_preview':
      if (!(detail instanceof Blob)) return watch;
      if (watch.preview?.source === 'kj') {
        return watch.running ? { ...watch, lastEventAt: now } : watch;
      }
      return {
        ...watch,
        lastEventAt: watch.running ? now : watch.lastEventAt,
        preview: {
          source: 'core', mime: detail.type || 'image/jpeg', blob: detail, step: watch.step, total: watch.total, msPerStep: null,
        },
      };
    case 'b_preview_with_metadata': {
      const blob = detail?.blob;
      if (!(blob instanceof Blob)) return watch;
      const metaNode = detail?.displayNodeId ?? detail?.nodeId;
      const nextNodeId = metaNode != null ? String(metaNode) : watch.nodeId;
      const nextPromptId = detail?.promptId ?? watch.promptId;
      if (watch.preview?.source === 'kj') {
        return watch.running ? { ...watch, promptId: nextPromptId, nodeId: nextNodeId, lastEventAt: now } : watch;
      }
      return {
        ...watch,
        promptId: nextPromptId,
        nodeId: nextNodeId,
        lastEventAt: watch.running ? now : watch.lastEventAt,
        preview: {
          source: 'core', mime: blob.type || 'image/jpeg', blob, step: watch.step, total: watch.total, msPerStep: null,
        },
      };
    }
    case 'reconnecting':
      return {
        ...watch,
        connection: 'reconnecting',
        disconnectedAt: watch.disconnectedAt ?? now,
      };
    case 'reconnected':
      return {
        ...watch,
        connection: 'connected',
        disconnectedAt: null,
        lastEventAt: watch.running ? now : watch.lastEventAt,
      };
    default:
      return watch;
  }
}

function toPromptIdSet(promptIds) {
  if (!promptIds) return new Set();
  if (typeof promptIds === 'string') return promptIds ? new Set([promptIds]) : new Set();
  const ids = new Set();
  if (promptIds instanceof Set || Array.isArray(promptIds)) {
    for (const id of promptIds) {
      if (id != null && id !== '') ids.add(id);
    }
  }
  return ids;
}

// Scope a global ComfyUI watch snapshot to the prompt IDs owned by one workflow/sequence.
// Always preserves `turn` and `connection` so Story LLM queue holds and WebSocket disconnects stay visible across tabs.
export function watchForPrompt(watch, promptIds) {
  const turn = Boolean(watch?.turn);
  const connection = watch?.connection === 'reconnecting' ? 'reconnecting' : 'connected';
  const disconnectedAt = connection === 'reconnecting' ? (watch?.disconnectedAt ?? null) : null;
  const ids = toPromptIdSet(promptIds);

  if (watch?.running && watch.promptId != null && ids.has(watch.promptId)) {
    return {
      ...idleWatch(),
      running: true,
      turn,
      promptId: watch.promptId,
      outcomePromptId: null,
      nodeId: watch.nodeId ?? null,
      step: count(watch.step),
      total: count(watch.total),
      remaining: Math.min(Math.max(0, count(watch.remaining)), ids.size),
      failure: null,
      stopped: false,
      preview: watch.preview ?? null,
      startedAt: watch.startedAt ?? null,
      nodeStartedAt: watch.nodeStartedAt ?? null,
      lastEventAt: watch.lastEventAt ?? null,
      lastStep: count(watch.lastStep),
      lastStepAt: watch.lastStepAt ?? null,
      stepSamples: count(watch.stepSamples),
      stepMs: watch.stepMs ?? null,
      connection,
      disconnectedAt,
    };
  }

  if (watch?.outcomePromptId != null && ids.has(watch.outcomePromptId)) {
    return {
      ...idleWatch(),
      turn,
      remaining: 0,
      failure: watch.failure ?? null,
      stopped: Boolean(watch.stopped),
      outcomePromptId: watch.outcomePromptId,
      connection,
      disconnectedAt,
    };
  }

  return { ...idleWatch(), turn, connection, disconnectedAt };
}

export function formatDuration(ms) {
  if (!Number.isFinite(ms) || ms < 0) return '';
  const totalSec = Math.max(0, Math.round(ms / 1000));
  if (totalSec < 60) return `${totalSec}s`;
  const hours = Math.floor(totalSec / 3600);
  const mins = Math.floor((totalSec % 3600) / 60);
  const secs = totalSec % 60;
  if (hours > 0) return `${hours}h ${String(mins).padStart(2, '0')}m`;
  return `${mins}m ${String(secs).padStart(2, '0')}s`;
}

export function stageLabel(title, type = '') {
  const cleanTitle = String(title ?? '').replace(/\s+/g, ' ').trim();
  const cleanType = String(type ?? '').replace(/\s+/g, ' ').trim();
  const combined = `${cleanTitle} ${cleanType}`.trim();
  if (!combined) return '';
  if (/text.?encode|clip.?text|prompt.?encode|\bt5\b/i.test(combined)) return 'Encoding prompt';
  if (/load|checkpoint|unet|diffusion.?model|lora|vae.?load|model.?loader/i.test(combined)) return 'Loading model';
  if (/sampler|ksample|denoise|\bsample\b/i.test(combined)) return 'Sampling';
  if (/vae.?decode|\bdecode\b/i.test(combined)) return 'Decoding video';
  if (/vae.?encode|\bencode\b/i.test(combined)) return 'Encoding';
  if (/upscale|interpolat|\brife\b|refin/i.test(combined)) return 'Refining video';
  if (/save|export|video.?combine|vhs_videocombine|h3c?.*segment|output/i.test(combined)) return 'Saving output';
  if (/audio|sound|\btts\b|voice|foley/i.test(combined)) return 'Processing audio';
  const fallback = cleanTitle || cleanType;
  return fallback.length > 28 ? `${fallback.slice(0, 27)}…` : fallback;
}

export function effectiveStepMs(watch, preview = null) {
  const activePreview = preview ?? watch?.preview ?? null;
  if (activePreview && Number.isFinite(activePreview.msPerStep) && activePreview.msPerStep > 0) {
    return activePreview.msPerStep;
  }
  const completedSteps = count(activePreview?.step, count(watch?.step));
  if (Number.isFinite(watch?.stepMs) && watch.stepMs > 0 && completedSteps >= MIN_ETA_STEPS) {
    return watch.stepMs;
  }
  return null;
}

export function estimateRemainingMs(watch, preview = null) {
  const activePreview = preview ?? watch?.preview ?? null;
  const step = count(activePreview?.step, count(watch?.step));
  const total = count(activePreview?.total, count(watch?.total));
  const left = total - step;
  const msPerStep = effectiveStepMs(watch, activePreview);
  if (msPerStep && total > 0 && left > 0) {
    return msPerStep * left;
  }
  return null;
}

export const RENDER_TIMING_STORAGE_KEY = 'h3c.render_step_timing.v1';
export const RENDER_TIMING_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000;
let memoryRenderTiming = null;

function resolveTimingStorage(storage) {
  if (storage && typeof storage.getItem === 'function' && typeof storage.setItem === 'function') {
    return storage;
  }
  try {
    const ls = globalThis.localStorage;
    if (ls && typeof ls.getItem === 'function' && typeof ls.setItem === 'function') {
      return ls;
    }
  } catch {
    return null;
  }
  return null;
}

function positiveFinite(value) {
  const n = Number(value);
  return Number.isFinite(n) && n > 0 ? n : null;
}

export function loadRenderStepTiming({ storage = null, nowMs = Date.now(), maxAgeMs = RENDER_TIMING_MAX_AGE_MS } = {}) {
  const store = resolveTimingStorage(storage);
  let parsed = null;
  if (store) {
    try {
      const raw = store.getItem(RENDER_TIMING_STORAGE_KEY);
      if (raw) parsed = JSON.parse(raw);
    } catch {
      parsed = null;
    }
  } else {
    parsed = memoryRenderTiming;
  }
  if (!parsed || typeof parsed !== 'object') return null;
  const msPerStep = positiveFinite(parsed.ms_per_step ?? parsed.msPerStep);
  const msPerFrame = positiveFinite(parsed.ms_per_frame ?? parsed.msPerFrame);
  if (msPerStep == null && msPerFrame == null) return null;
  const updatedAt = Number(parsed.updated_at ?? parsed.updatedAt);
  if (
    Number.isFinite(maxAgeMs)
    && maxAgeMs > 0
    && Number.isFinite(updatedAt)
    && Number.isFinite(nowMs)
    && (nowMs - updatedAt) > maxAgeMs
  ) {
    return null;
  }
  const stepsPerClip = positiveFinite(parsed.steps_per_clip ?? parsed.stepsPerClip);
  const sampleCount = Math.max(1, Math.round(positiveFinite(parsed.sample_count ?? parsed.sampleCount) ?? 1));
  return {
    ms_per_step: msPerStep,
    steps_per_clip: stepsPerClip != null ? Math.round(stepsPerClip) : null,
    ms_per_frame: msPerFrame,
    sample_count: sampleCount,
    updated_at: Number.isFinite(updatedAt) ? updatedAt : nowMs,
  };
}

export function recordRenderStepTiming(
  sample = {},
  { storage = null, nowMs = Date.now() } = {},
) {
  if (!sample || typeof sample !== 'object') return null;
  const nextMsPerStep = positiveFinite(sample.ms_per_step ?? sample.msPerStep);
  const nextMsPerFrame = positiveFinite(sample.ms_per_frame ?? sample.msPerFrame);
  if (nextMsPerStep == null && nextMsPerFrame == null) return null;

  const prev = loadRenderStepTiming({ storage, nowMs, maxAgeMs: RENDER_TIMING_MAX_AGE_MS });
  const prevMsPerStep = positiveFinite(prev?.ms_per_step);
  const blendedMsPerStep = nextMsPerStep != null
    ? (prevMsPerStep != null ? (EWMA_ALPHA * nextMsPerStep) + ((1 - EWMA_ALPHA) * prevMsPerStep) : nextMsPerStep)
    : prevMsPerStep;
  const prevMsPerFrame = positiveFinite(prev?.ms_per_frame);
  const blendedMsPerFrame = nextMsPerFrame != null
    ? (prevMsPerFrame != null ? (EWMA_ALPHA * nextMsPerFrame) + ((1 - EWMA_ALPHA) * prevMsPerFrame) : nextMsPerFrame)
    : prevMsPerFrame;
  const rawSteps = positiveFinite(sample.steps_per_clip ?? sample.stepsPerClip ?? sample.totalSteps ?? prev?.steps_per_clip);
  const record = {
    ms_per_step: blendedMsPerStep != null ? Math.round(blendedMsPerStep * 100) / 100 : null,
    steps_per_clip: rawSteps != null ? Math.round(rawSteps) : null,
    ms_per_frame: blendedMsPerFrame != null ? Math.round(blendedMsPerFrame * 100) / 100 : null,
    sample_count: (prev?.sample_count ?? 0) + 1,
    updated_at: Number.isFinite(nowMs) ? nowMs : Date.now(),
  };

  const store = resolveTimingStorage(storage);
  if (store) {
    try {
      store.setItem(RENDER_TIMING_STORAGE_KEY, JSON.stringify(record));
    } catch {
      memoryRenderTiming = record;
    }
  } else {
    memoryRenderTiming = record;
  }
  return record;
}

let lastCapturedStepKey = null;

export function clearRenderStepTiming({ storage = null } = {}) {
  memoryRenderTiming = null;
  lastCapturedStepKey = null;
  const store = resolveTimingStorage(storage);
  if (store && typeof store.removeItem === 'function') {
    try {
      store.removeItem(RENDER_TIMING_STORAGE_KEY);
    } catch {
      // Ignore storage errors in restricted environments.
    }
  }
}

export function captureWatchStepTiming(watch, { storage = null, nowMs = Date.now(), preview = null, force = false } = {}) {
  const msPerStep = effectiveStepMs(watch, preview);
  if (!msPerStep) return null;
  const total = count(preview?.total, count(watch?.total));
  const stepKey = [
    watch?.promptId ?? '',
    watch?.nodeId ?? '',
    count(watch?.lastStep),
    count(watch?.stepSamples),
    count(preview?.step),
    total,
  ].join('|');
  if (!force && stepKey === lastCapturedStepKey) return null;
  lastCapturedStepKey = stepKey;
  return recordRenderStepTiming(
    {
      ms_per_step: msPerStep,
      steps_per_clip: total > 0 ? total : null,
    },
    { storage, nowMs },
  );
}

export function estimatePreRenderDurationMs({ totalSteps = null, stepCount = null, totalFrames = null, timing = null } = {}) {
  if (!timing || typeof timing !== 'object') return null;
  const msPerStep = positiveFinite(timing.ms_per_step ?? timing.msPerStep);
  const directSteps = positiveFinite(totalSteps ?? timing.total_steps ?? timing.totalSteps);
  if (msPerStep != null && directSteps != null) {
    return Math.round(msPerStep * directSteps);
  }
  const stepsPerClip = positiveFinite(timing.steps_per_clip ?? timing.stepsPerClip);
  const clips = positiveFinite(stepCount);
  if (msPerStep != null && stepsPerClip != null && clips != null) {
    return Math.round(msPerStep * stepsPerClip * clips);
  }
  const msPerFrame = positiveFinite(timing.ms_per_frame ?? timing.msPerFrame);
  const frames = positiveFinite(totalFrames);
  if (msPerFrame != null && frames != null) {
    return Math.round(msPerFrame * frames);
  }
  return null;
}

export function watchStatus(watch, { nowMs, stallMs = DEFAULT_STALL_MS } = {}) {
  const now = resolveNow(nowMs);
  if (watch?.connection === 'reconnecting') {
    return {
      state: 'reconnecting',
      warn: true,
      label: 'Reconnecting…',
      title: 'Lost WebSocket connection to ComfyUI. Waiting to reconnect…',
    };
  }
  if (
    watch?.running &&
    !watch?.turn &&
    Number.isFinite(watch.lastEventAt) &&
    Number.isFinite(stallMs) &&
    stallMs > 0 &&
    (now - watch.lastEventAt) >= stallMs
  ) {
    const silentFor = formatDuration(now - watch.lastEventAt);
    return {
      state: 'stalled',
      warn: true,
      label: `No progress (${silentFor})`,
      title: `No progress events received for ${silentFor}. The GPU may be busy loading or a node may be stalled.`,
    };
  }
  return { state: 'ok', warn: false, label: '', title: '' };
}

const steps = (step, total) => (total > 0 ? ` · step ${step} of ${total}` : '');

const CUDA_OOM_RE = /out of memory|cuda.*oom|\boom\b|cudaErrorMemoryAllocation|allocat(?:e|ing).*memory|\bvram\b|mps.*out of memory|hip.*out of memory/i;
const MISSING_MODEL_RE = /file not found|no such file|not in list|value not in list|could not find.*(?:model|checkpoint|vae|clip|lora|unet|file)|missing.*(?:model|checkpoint|vae|clip|lora|unet|safetensors)|model.*not found|invalid.*(?:unet_name|clip_name|vae_name|ckpt_name|lora_name)/i;

function renderFailureActions(category, node) {
  const actions = [];
  if (category === 'cuda_oom') {
    actions.push({ id: 'edit_clip', label: 'Edit clip' });
  } else if (category === 'missing_model') {
    actions.push({ id: 'check_models', label: 'Check models' });
  }
  if (String(node ?? '').trim()) {
    actions.push({ id: 'jump_node', label: 'Jump to failing node' });
  }
  actions.push(
    { id: 'copy_error', label: 'Copy error' },
    { id: 'diagnostics', label: 'Diagnostics' },
  );
  return actions;
}

function firstNonEmptyString(...values) {
  for (const value of values) {
    if (value == null) continue;
    const text = String(value).trim();
    if (text) return text;
  }
  return '';
}

export function normalizeRenderFailure(raw) {
  if (!raw || typeof raw !== 'object') return null;
  const node = firstNonEmptyString(raw.node, raw.node_id);
  const type = firstNonEmptyString(raw.type, raw.node_type);
  const message = firstNonEmptyString(raw.message, raw.exception_message);
  const code = typeof raw.code === 'string' ? raw.code.trim() : '';
  const rawStepIndex = raw.step_index ?? raw.stepIndex;
  const stepIndex = Number.isInteger(rawStepIndex) && rawStepIndex >= 0 ? rawStepIndex : null;
  if (!node && !type && !message && !code) return null;
  const normalized = { node, type, message };
  if (code) normalized.code = code;
  if (stepIndex != null) {
    normalized.step_index = stepIndex;
    normalized.stepIndex = stepIndex;
  }
  return normalized;
}

export function classifyRenderFailure(failure) {
  const normalized = normalizeRenderFailure(failure);
  if (!normalized) {
    return {
      category: 'node_error',
      label: 'Node error',
      hint: 'Check the failing node settings or ComfyUI log, then retry.',
      actions: renderFailureActions('node_error', ''),
    };
  }
  const { message, type, node } = normalized;
  const combined = `${type} ${message}`.trim();
  if (CUDA_OOM_RE.test(combined)) {
    return {
      category: 'cuda_oom',
      label: 'CUDA out of memory',
      hint: 'Lower resolution, clip length, or VRAM usage, then retry.',
      actions: renderFailureActions('cuda_oom', node),
    };
  }
  if (MISSING_MODEL_RE.test(combined)) {
    return {
      category: 'missing_model',
      label: 'Missing model file',
      hint: 'Select an installed model file in the loader node, then retry.',
      actions: renderFailureActions('missing_model', node),
    };
  }
  return {
    category: 'node_error',
    label: 'Node error',
    hint: 'Check the failing node settings or ComfyUI log, then retry.',
    actions: renderFailureActions('node_error', node),
  };
}

export function formatRenderFailureForCopy(failure, { titleOf = () => '', box = null } = {}) {
  const normalized = normalizeRenderFailure(failure);
  if (!normalized) return '';
  const classified = classifyRenderFailure(normalized);
  const { node, type, message } = normalized;
  const title = node && typeof titleOf === 'function' ? String(titleOf(node) ?? '').trim() : '';
  const nodeLabel = title && type && title !== type
    ? `${title} (${type})`
    : (title || type);
  const lines = [`Render failed (${classified.label})`];
  if (box != null && String(box).trim()) {
    lines.push(`Clip: ${box}`);
  }
  if (nodeLabel && node) {
    lines.push(`Node: ${nodeLabel} [#${node}]`);
  } else if (nodeLabel) {
    lines.push(`Node: ${nodeLabel}`);
  } else if (node) {
    lines.push(`Node: #${node}`);
  }
  if (message) {
    lines.push(`Error: ${message}`);
  }
  if (classified.hint) {
    lines.push(`Hint: ${classified.hint}`);
  }
  return lines.join('\n');
}

// feed: the Render that is posting runs a few at a time, as {held, note}. held counts the runs not in ComfyUI's queue
// yet; note says why the last Render stopped early.
export function progressText(watch, box, titleOf = () => '', feed = null, options = {}) {
  const now = resolveNow(options?.nowMs);
  const nodeTypeOf = typeof options?.nodeTypeOf === 'function' ? options.nodeTypeOf : () => '';
  const held = feed?.held > 0 ? ` · ${feed.held} more to queue` : '';
  if (watch.turn) return 'ComfyUI’s queue is held while the Story writes';
  if (watch.running) {
    const stage = watch.nodeId ? stageLabel(titleOf(watch.nodeId), nodeTypeOf(watch.nodeId)) : '';
    const elapsedMs = Number.isFinite(watch.startedAt) ? (now - watch.startedAt) : 0;
    const elapsed = elapsedMs >= 1000 ? ` · ${formatDuration(elapsedMs)}` : '';
    const etaMs = estimateRemainingMs(watch);
    const eta = etaMs != null && etaMs >= 500 ? ` · ~${formatDuration(etaMs)} left` : '';
    const waiting = Math.max(0, watch.remaining - 1);
    const note = feed?.note ? ` · ${feed.note}` : '';
    return `Rendering${box ? ` clip ${box}` : ''}${stage ? ` · ${stage}` : ''}${steps(watch.step, watch.total)}${elapsed}${eta}${waiting ? ` · ${waiting} more queued` : ''}${held}${note}`;
  }
  if (watch.failure) {
    const { node, type, message } = watch.failure;
    const classified = classifyRenderFailure(watch.failure);
    const prefix = classified.category === 'node_error'
      ? 'Render failed'
      : `Render failed (${classified.label})`;
    const detail = [prefix, titleOf(node) || type, message].filter(Boolean).join(': ');
    const withHint = classified.hint ? `${detail} — ${classified.hint}` : detail;
    return withHint + (feed?.note ? ` ${feed.note}` : '');
  }
  if (feed?.note) return feed.note;
  if (watch.stopped) return 'Render stopped.';
  return watch.remaining ? `${watch.remaining} queued${held}` : held.replace(/^ · /, '');
}

export function liveBadge(watch, box) {
  const preview = watch.preview;
  if (!preview) return '';
  const etaMs = estimateRemainingMs(watch, preview);
  const time = etaMs != null && etaMs >= 500 ? ` · about ${formatDuration(etaMs)} left` : '';
  return `Live${box ? ` · clip ${box}` : ''}${steps(preview.step, preview.total)}${time}`;
}
