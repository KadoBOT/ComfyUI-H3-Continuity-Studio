// Turn ComfyUI's websocket events into render progress and live-preview frames. No DOM, so Node can test it.
export const WATCH_EVENTS = [
  'execution_start', 'executing', 'progress', 'status', 'execution_success', 'execution_error',
  'execution_interrupted', 'kj_preview_override', 'b_preview',
];
export const STATUS_RETRY_DELAYS_MS = [3000, 6000, 12000];

export function statusRetryDelay(attempt) {
  return Number.isInteger(attempt) && attempt >= 0 && attempt < STATUS_RETRY_DELAYS_MS.length
    ? STATUS_RETRY_DELAYS_MS[attempt]
    : null;
}

const TURN = 'h3c_turn';
const KJ_TYPES = new Set(['image/webp', 'image/jpeg', 'video/mp4']);
const count = (value, fallback = 0) => (Number.isFinite(value) ? value : fallback);
const ended = (watch, change = {}) => ({ ...watch, running: false, turn: false, preview: null, ...change });

// remaining is ComfyUI's queue_remaining, which counts the running run. ComfyUI sends it before execution_start,
// so the running run is left out only when the text is made.
export function idleWatch() {
  return {
    running: false,
    turn: false,
    promptId: null,
    outcomePromptId: null,
    step: 0,
    total: 0,
    remaining: 0,
    failure: null,
    stopped: false,
    preview: null,
  };
}

export function watchEvent(watch, type, detail) {
  switch (type) {
    case 'execution_start':
      return {
        ...watch,
        running: true,
        turn: false,
        promptId: detail?.prompt_id ?? null,
        outcomePromptId: null,
        step: 0,
        total: 0,
        failure: null,
        stopped: false,
        preview: null,
      };
    case 'executing':
      if (detail == null) return ended(watch, { promptId: null });
      if (detail === TURN) return { ...watch, running: true, turn: true, step: 0, total: 0 };
      return { ...watch, running: true, turn: false };
    case 'progress':
      return {
        ...watch,
        running: true,
        promptId: detail?.prompt_id ?? watch.promptId,
        step: count(detail?.value),
        total: count(detail?.max),
      };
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
        preview: {
          source: 'kj', mime: detail.mime, data: detail.image,
          step: count(detail.step, watch.step), total: count(detail.total, watch.total), msPerStep,
        },
      };
    }
    case 'b_preview':
      if (!(detail instanceof Blob) || watch.preview?.source === 'kj') return watch;
      return {
        ...watch,
        preview: {
          source: 'core', mime: detail.type || 'image/jpeg', blob: detail, step: watch.step, total: watch.total, msPerStep: null,
        },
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
// Always preserves `turn` so Story LLM queue holds remain visible across tabs.
export function watchForPrompt(watch, promptIds) {
  const turn = Boolean(watch?.turn);
  const ids = toPromptIdSet(promptIds);

  if (watch?.running && watch.promptId != null && ids.has(watch.promptId)) {
    return {
      ...idleWatch(),
      running: true,
      turn,
      promptId: watch.promptId,
      outcomePromptId: null,
      step: count(watch.step),
      total: count(watch.total),
      remaining: Math.min(Math.max(0, count(watch.remaining)), ids.size),
      failure: null,
      stopped: false,
      preview: watch.preview ?? null,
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
    };
  }

  return { ...idleWatch(), turn };
}

const steps = (step, total) => (total > 0 ? ` · step ${step} of ${total}` : '');

// feed: the Render that is posting runs a few at a time, as {held, note}. held counts the runs not in ComfyUI's queue
// yet; note says why the last Render stopped early.
export function progressText(watch, box, titleOf = () => '', feed = null) {
  const held = feed?.held > 0 ? ` · ${feed.held} more to queue` : '';
  if (watch.turn) return 'ComfyUI’s queue is held while the Story writes';
  if (watch.running) {
    const waiting = Math.max(0, watch.remaining - 1);
    const note = feed?.note ? ` · ${feed.note}` : '';
    return `Rendering${box ? ` box ${box}` : ''}${steps(watch.step, watch.total)}${waiting ? ` · ${waiting} more queued` : ''}${held}${note}`;
  }
  if (watch.failure) {
    const { node, type, message } = watch.failure;
    return ['Render failed', titleOf(node) || type, message].filter(Boolean).join(': ') + (feed?.note ? ` ${feed.note}` : '');
  }
  if (feed?.note) return feed.note;
  if (watch.stopped) return 'Render stopped.';
  return watch.remaining ? `${watch.remaining} queued${held}` : held.replace(/^ · /, '');
}

export function liveBadge(watch, box) {
  const preview = watch.preview;
  if (!preview) return '';
  const left = preview.total - preview.step;
  const time = preview.msPerStep && preview.total > 0 && left > 0
    ? ` · about ${Math.round((preview.msPerStep * left) / 1000)} s left` : '';
  return `Live${box ? ` · box ${box}` : ''}${steps(preview.step, preview.total)}${time}`;
}
