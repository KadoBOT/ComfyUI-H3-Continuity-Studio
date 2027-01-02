// Pure DOM pre-render VRAM headroom meter, duration readout, OOM warning banner,
// and one-click mitigation chips for BatchRenderDialog and ContinuityPreflight.
// Zero ComfyUI imports so Node unit tests run directly with tests/web/fake_dom.mjs.
import {ensureFocusStyle} from './h3c_dom.mjs?v=59dbfd6fe908';
import {ensureThemeStyle} from './h3c_theme.mjs?v=51de5e61ad5a';
import {formatDuration} from './h3c_render_watch.mjs?v=c033ae1dc0b3';
import * as model from './h3c_timeline_model.mjs?v=85801a9337f0';
import {isBoxOnLockedTrack} from './h3c_tracks.mjs?v=f03e4eec6bae';

export const VRAM_ESTIMATE_ENDPOINT = '/h3c/timeline/vram/estimate';
export const VRAM_RELEASE_LLM_ENDPOINT = '/h3c/timeline/vram/release-llm';
export const VRAM_METER_STYLE_ID = 'h3c-vram-meter-style';

const GIB = 1024 ** 3;
const MIB = 1024 ** 2;
const H3_GRID = 17;
const MIN_FRESH_CLIP_FRAMES = 22;
const MIN_CONT_CLIP_FRAMES = 17;

const CSS = `
.h3cv-wrap {
  display: flex; flex-direction: column; gap: 6px;
  padding: 8px 12px; border-radius: 6px;
  border: 1px solid var(--h3c-border); background: var(--h3c-surface-low);
  color: var(--h3c-text); font-size: 12px; line-height: 1.4;
  font-variant-numeric: tabular-nums;
}
.h3cv-wrap-compact {
  padding: 7px 10px;
}
.h3cv-wrap[data-risk="tight"] {
  border-color: var(--h3c-warning-border);
  background: var(--h3c-warning-surface);
}
.h3cv-wrap[data-risk="high_risk"] {
  border-color: var(--h3c-danger-surface-border);
  background: var(--h3c-danger-surface);
}
.h3cv-row {
  display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
}
.h3cv-label-group {
  display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap;
}
.h3cv-title {
  font-weight: 600; color: var(--h3c-text-strong);
}
.h3cv-badge {
  display: inline-flex; align-items: center; padding: 1px 6px; border-radius: 999px;
  font-size: 11px; font-weight: 600; line-height: 1.35; white-space: nowrap;
  border: 1px solid var(--h3c-border-strong); background: var(--h3c-surface); color: var(--h3c-text-muted);
}
.h3cv-badge-safe {
  border-color: var(--h3c-success-border); background: var(--h3c-success-surface); color: var(--h3c-success-text);
}
.h3cv-badge-tight {
  border-color: var(--h3c-warning-border); background: var(--h3c-warning-surface); color: var(--h3c-warning-text);
}
.h3cv-badge-high_risk {
  border-color: var(--h3c-danger-surface-border); background: var(--h3c-danger-surface); color: var(--h3c-danger-text);
}
.h3cv-badge-llm {
  border-color: var(--h3b-pressed-line); background: var(--h3c-accent-surface); color: var(--h3c-accent-text);
}
.h3cv-eta {
  color: var(--h3c-text-muted); white-space: nowrap;
}
.h3cv-track {
  position: relative; width: 100%; height: 6px; border-radius: 999px;
  background: var(--h3c-bg); border: 1px solid var(--h3c-border); overflow: hidden;
}
.h3cv-fill {
  height: 100%; width: 0%; border-radius: 999px;
  background: var(--h3c-success-text); transition: width 120ms ease;
}
.h3cv-wrap[data-risk="tight"] .h3cv-fill { background: var(--h3c-warning-text); }
.h3cv-wrap[data-risk="high_risk"] .h3cv-fill { background: var(--h3c-danger-text); }
.h3cv-wrap[data-risk="unknown"] .h3cv-fill { background: var(--h3c-text-muted); }
.h3cv-metrics {
  display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
  font-size: 11.5px; color: var(--h3c-text-muted);
}
.h3cv-banner {
  padding: 6px 8px; border-radius: 5px; font-size: 11.5px;
  border: 1px solid var(--h3c-warning-border); background: var(--h3c-bg); color: var(--h3c-warning-text);
}
.h3cv-wrap[data-risk="high_risk"] .h3cv-banner,
.h3cv-banner-error {
  border-color: var(--h3c-danger-surface-border); color: var(--h3c-danger-text);
}
.h3cv-chips {
  display: flex; align-items: center; gap: 6px; flex-wrap: wrap;
}
.h3cv-chip {
  display: inline-flex; align-items: center; justify-content: center;
  min-height: 28px; padding: 3px 10px; border-radius: 999px;
  border: 1px solid var(--h3b-line); background: var(--h3b-bg); color: var(--h3b-text);
  font: 500 11.5px/1.2 system-ui, sans-serif; cursor: pointer; white-space: nowrap;
}
.h3cv-chip:hover:not(:disabled) { background: var(--h3b-hover); border-color: var(--h3b-hover-line); }
.h3cv-chip:focus-visible {
  outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset, 1px);
}
.h3cv-chip:disabled { opacity: 0.55; cursor: default; }
.h3cv-chip-advisory {
  border-style: dashed; border-color: var(--h3c-border-strong);
  background: var(--h3c-surface); color: var(--h3c-text-muted);
  cursor: default;
}
`;

export function ensureVramMeterStyle() {
  ensureFocusStyle();
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head || document.getElementById(VRAM_METER_STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = VRAM_METER_STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function el(tag, className = '', text = '') {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

export function formatVramBytes(bytes) {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n < 0) return '—';
  if (n >= GIB) return `${(n / GIB).toFixed(1)} GiB`;
  if (n >= MIB) return `${Math.round(n / MIB)} MiB`;
  return `${Math.round(n)} B`;
}

export function formatRenderEta(ms) {
  const n = Number(ms);
  if (!Number.isFinite(n) || n <= 0) return 'Duration unavailable';
  return `Est. ${formatDuration(n)}`;
}

export function canAutoFetchVram(fetchImpl = null) {
  if (typeof fetchImpl === 'function') return true;
  if (typeof globalThis.fetch !== 'function') return false;
  const origin = globalThis.window?.location?.origin;
  return typeof origin === 'string' && /^https?:/i.test(origin);
}

export async function fetchVramEstimate({
  prompt = null,
  partialExecutionTargets = null,
  workload = null,
  timing = null,
  fetchImpl = null,
  signal = null,
} = {}) {
  const fn = typeof fetchImpl === 'function' ? fetchImpl : globalThis.fetch;
  if (typeof fn !== 'function') {
    return {
      ok: false,
      telemetry_available: false,
      risk: 'unknown',
      risk_reason: 'GPU VRAM telemetry unavailable',
      estimate_unknown: true,
      local_llm_resident: false,
      estimated_duration_ms: null,
      mitigations: [],
    };
  }
  const body = {};
  if (prompt && typeof prompt === 'object') body.prompt = prompt;
  if (Array.isArray(partialExecutionTargets)) body.partial_execution_targets = partialExecutionTargets;
  if (workload && typeof workload === 'object') body.workload = workload;
  if (timing && typeof timing === 'object') body.timing = timing;
  try {
    const res = await fn(VRAM_ESTIMATE_ENDPOINT, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body),
      ...(signal ? {signal} : {}),
    });
    if (!res || res.ok === false) {
      return {
        ok: false,
        telemetry_available: false,
        risk: 'unknown',
        risk_reason: 'GPU VRAM telemetry unavailable',
        estimate_unknown: true,
        local_llm_resident: false,
        estimated_duration_ms: null,
        mitigations: [],
      };
    }
    const data = await res.json();
    if (!data || typeof data !== 'object') {
      return {
        ok: false,
        telemetry_available: false,
        risk: 'unknown',
        risk_reason: 'GPU VRAM telemetry unavailable',
        estimate_unknown: true,
        local_llm_resident: false,
        estimated_duration_ms: null,
        mitigations: [],
      };
    }
    return data;
  } catch (err) {
    if (err?.name === 'AbortError') throw err;
    return {
      ok: false,
      telemetry_available: false,
      risk: 'unknown',
      risk_reason: 'GPU VRAM telemetry unavailable',
      estimate_unknown: true,
      local_llm_resident: false,
      estimated_duration_ms: null,
      mitigations: [],
    };
  }
}

export async function releaseLocalLlm({fetchImpl = null} = {}) {
  const fn = typeof fetchImpl === 'function' ? fetchImpl : globalThis.fetch;
  if (typeof fn !== 'function') {
    return {ok: false, released: false, error: 'Fetch API unavailable.'};
  }
  try {
    const res = await fn(VRAM_RELEASE_LLM_ENDPOINT, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: '{}',
    });
    let data = null;
    if (res && typeof res.json === 'function') {
      try {
        data = await res.json();
      } catch {
        data = null;
      }
    }
    if (!res || res.ok === false) {
      const errMsg = (data && typeof data === 'object' && typeof data.error === 'string' && data.error)
        ? data.error
        : `Failed to unload local LLM (HTTP ${res?.status ?? 'error'}).`;
      return {ok: false, released: false, error: errMsg};
    }
    if (data && typeof data === 'object') {
      return data.ok === false
        ? {ok: false, released: false, error: data.error || 'Failed to unload local LLM.', ...data}
        : data;
    }
    return {ok: false, released: false, error: 'Invalid response while unloading local LLM.'};
  } catch (err) {
    return {
      ok: false,
      released: false,
      error: (err && typeof err.message === 'string' && err.message) ? err.message : 'Failed to unload local LLM.',
    };
  }
}

function isProtectedClipForDurationLowering(timeline, idx, rawClip) {
  if (!rawClip || typeof rawClip !== 'object') return true;
  if (rawClip.imported === true || rawClip.disabled === true) return true;
  if (rawClip.freeze != null) return true;
  if (typeof rawClip.source_box === 'string' && rawClip.source_box.trim().length > 0) return true;
  if (Array.isArray(rawClip.patches) && rawClip.patches.length > 0) return true;
  if (model.hasRenderableClipEdits(timeline, idx)) return true;
  return false;
}

export function findShortenableClips(
  timeline,
  {
    clipIds = null,
    editor = null,
    contextFrames = null,
    stepFrames = H3_GRID,
  } = {},
) {
  if (editor?.readOnly?.length) return [];
  const targetTimeline = timeline ?? editor?.state ?? null;
  if (!targetTimeline || typeof targetTimeline !== 'object' || !Array.isArray(targetTimeline.boxes)) {
    return [];
  }
  const effectiveContext = contextFrames ?? editor?.host?.context?.() ?? targetTimeline?.context_frames ?? null;
  const filterSet = clipIds ? new Set(clipIds) : null;
  const step = Number.isFinite(Number(stepFrames)) && Number(stepFrames) > 0 ? Math.round(Number(stepFrames)) : H3_GRID;
  const most = model.maxFrames(targetTimeline);
  const planned = [];

  for (let idx = 0; idx < targetTimeline.boxes.length; idx += 1) {
    const rawClip = targetTimeline.boxes[idx];
    if (isProtectedClipForDurationLowering(targetTimeline, idx, rawClip)) continue;
    if (filterSet && !filterSet.has(rawClip.id)) continue;
    if (isBoxOnLockedTrack(targetTimeline, rawClip)) continue;
    const fresh = model.isFresh(targetTimeline, idx);
    const {min: minFrames} = model.limits(fresh, effectiveContext, most);
    const curFrames = Number(rawClip.frames);
    if (!Number.isFinite(curFrames) || curFrames <= minFrames) continue;
    const target = Math.max(minFrames, curFrames - step);
    const nextFrames = rawClip.exact
      ? model.fitExact(target, fresh, effectiveContext, most)
      : model.snapFrames(target, fresh, effectiveContext, most);
    if (!Number.isFinite(nextFrames) || nextFrames >= curFrames) continue;
    planned.push({
      idx,
      clipId: rawClip.id,
      clipNumber: idx + 1,
      from: curFrames,
      to: nextFrames,
    });
  }
  return planned;
}

/**
 * Lower clip durations by one H3 grid step (17 frames) for eligible clips inside
 * an undoable transaction matching web/h3c_continuity_preflight.mjs.
 */
export function lowerClipDurationsInTimeline(
  timeline,
  {
    clipIds = null,
    editor = null,
    history = null,
    undoStep = null,
    commit = null,
    contextFrames = null,
    stepFrames = H3_GRID,
  } = {},
) {
  if (editor?.readOnly?.length) {
    return {mutated: false, applied: [], undo() { return false; }};
  }
  const targetTimeline = timeline ?? editor?.state ?? null;
  if (!targetTimeline || typeof targetTimeline !== 'object' || !Array.isArray(targetTimeline.boxes)) {
    return {mutated: false, applied: [], undo() { return false; }};
  }

  const effectiveContext = contextFrames ?? editor?.host?.context?.() ?? targetTimeline?.context_frames ?? null;
  const planned = findShortenableClips(targetTimeline, {
    clipIds,
    editor,
    contextFrames: effectiveContext,
    stepFrames,
  });

  if (planned.length === 0) {
    return {mutated: false, applied: [], undo() { return false; }};
  }

  const beginTx = () => {
    editor?.host?.undoStep?.();
    history?.endGroup?.();
    undoStep?.();
  };
  const commitTx = () => {
    if (editor && typeof editor.commit === 'function') {
      editor.commit();
    } else if (history) {
      if (typeof history.capture === 'function') history.capture();
      else if (typeof history.record === 'function') history.record(targetTimeline, 'Lower clip duration for VRAM headroom');
    }
    commit?.();
  };
  const endTx = () => {
    editor?.host?.undoStep?.();
    history?.endGroup?.();
    undoStep?.();
  };

  const applied = [];
  beginTx();
  for (const mut of planned) {
    model.setFrames(targetTimeline, mut.idx, mut.to, effectiveContext);
    const actualFrames = Number(targetTimeline.boxes[mut.idx]?.frames);
    const appliedTo = Number.isFinite(actualFrames) ? actualFrames : mut.to;
    applied.push({
      kind: 'vram_lower_clip_duration',
      clip_id: mut.clipId,
      clip_number: mut.clipNumber,
      field: 'frames',
      from: mut.from,
      to: appliedTo,
      summary: `Shortened Clip ${mut.clipNumber} from ${mut.from}f to ${appliedTo}f`,
    });
  }
  commitTx();
  endTx();

  let undone = false;
  const undo = () => {
    if (undone) return false;
    undone = true;
    if (history && typeof history.undo === 'function' && history.canUndo && !editor) {
      history.undo();
      return true;
    }
    beginTx();
    for (let i = planned.length - 1; i >= 0; i -= 1) {
      const mut = planned[i];
      if (targetTimeline.boxes[mut.idx]) {
        model.setFrames(targetTimeline, mut.idx, mut.from, effectiveContext);
      }
    }
    commitTx();
    endTx();
    return true;
  };

  return {mutated: true, applied, undo};
}

const RISK_LABELS = {
  safe: 'Safe',
  tight: 'Tight VRAM',
  high_risk: 'High OOM risk',
  unknown: 'Unknown',
};

export function createVramMeter({onMitigate = null, onFocusFallback = null, compact = false} = {}) {
  ensureVramMeterStyle();

  const root = el('div', compact ? 'h3cv-wrap h3cv-wrap-compact' : 'h3cv-wrap');
  root.dataset.role = 'vram-meter';
  root.dataset.risk = 'unknown';
  root.hidden = true;

  const topRow = el('div', 'h3cv-row');
  const labelGroup = el('div', 'h3cv-label-group');
  const titleEl = el('span', 'h3cv-title', 'GPU VRAM');
  const riskBadge = el('span', 'h3cv-badge', 'Checking…');
  riskBadge.dataset.role = 'vram-risk-badge';
  const llmBadge = el('span', 'h3cv-badge h3cv-badge-llm', 'Local LLM resident');
  llmBadge.dataset.role = 'vram-llm-badge';
  llmBadge.hidden = true;
  labelGroup.append(titleEl, riskBadge, llmBadge);

  const etaEl = el('span', 'h3cv-eta', 'Duration unavailable');
  etaEl.dataset.role = 'vram-eta';
  topRow.append(labelGroup, etaEl);

  const track = el('div', 'h3cv-track');
  track.setAttribute('role', 'meter');
  track.setAttribute('aria-label', 'GPU VRAM usage estimate');
  track.setAttribute('aria-valuemin', '0');
  track.setAttribute('aria-valuemax', '100');
  track.setAttribute('aria-valuenow', '0');
  const fill = el('div', 'h3cv-fill');
  track.append(fill);

  const metricsEl = el('div', 'h3cv-metrics');
  const freeTextEl = el('span');
  freeTextEl.dataset.role = 'vram-free-text';
  const peakTextEl = el('span');
  peakTextEl.dataset.role = 'vram-peak-text';
  metricsEl.append(freeTextEl, peakTextEl);

  const bannerEl = el('div', 'h3cv-banner');
  bannerEl.dataset.role = 'vram-warning-banner';
  bannerEl.setAttribute('role', 'status');
  bannerEl.setAttribute('aria-live', 'polite');
  bannerEl.hidden = true;

  const chipsEl = el('div', 'h3cv-chips');
  chipsEl.dataset.role = 'vram-mitigations';
  chipsEl.hidden = true;

  root.append(topRow, track, metricsEl, bannerEl, chipsEl);

  function isNodeInsideChips(node) {
    if (!node) return false;
    if (typeof chipsEl.contains === 'function') return chipsEl.contains(node);
    const kids = chipsEl.children ?? [];
    for (let i = 0; i < kids.length; i += 1) {
      if (kids[i] === node) return true;
    }
    return false;
  }

  function replaceChipsPreservingFocus(chipNodes) {
    const active = typeof document !== 'undefined' ? document.activeElement : null;
    const hadFocusInChips = isNodeInsideChips(active);
    const focusedMitigationId = hadFocusInChips ? (active?.dataset?.mitigation ?? null) : null;
    chipsEl.replaceChildren(...chipNodes);
    chipsEl.hidden = chipNodes.length === 0;
    if (!hadFocusInChips) return;
    const enabledButtons = chipNodes.filter((n) => n.tagName === 'BUTTON' && !n.disabled);
    const sameBtn = focusedMitigationId
      ? enabledButtons.find((n) => n.dataset?.mitigation === focusedMitigationId)
      : null;
    const nextFocus = sameBtn ?? enabledButtons[0] ?? null;
    if (nextFocus && typeof nextFocus.focus === 'function') {
      nextFocus.focus();
    } else {
      onFocusFallback?.();
    }
  }

  function update({
    estimate = null,
    loading = false,
    busyMitigationId = null,
    vaeChunking = false,
    canLowerDuration = true,
    mitigationError = '',
  } = {}) {
    if (!estimate && !loading) {
      root.hidden = true;
      return;
    }
    root.hidden = false;

    if (loading && !estimate) {
      root.dataset.risk = 'unknown';
      riskBadge.className = 'h3cv-badge';
      riskBadge.textContent = 'Checking…';
      llmBadge.hidden = true;
      etaEl.textContent = 'Estimating…';
      freeTextEl.textContent = 'Querying GPU headroom…';
      peakTextEl.textContent = '';
      fill.style.width = '0%';
      track.setAttribute('aria-valuenow', '0');
      track.setAttribute('aria-valuetext', 'Checking GPU VRAM headroom');
      bannerEl.className = 'h3cv-banner';
      bannerEl.setAttribute('role', 'status');
      bannerEl.setAttribute('aria-live', 'polite');
      bannerEl.hidden = true;
      replaceChipsPreservingFocus([]);
      return;
    }

    const est = estimate ?? {};
    const risk = typeof est.risk === 'string' && Object.hasOwn(RISK_LABELS, est.risk) ? est.risk : 'unknown';
    root.dataset.risk = risk;

    riskBadge.className = risk === 'unknown' ? 'h3cv-badge' : `h3cv-badge h3cv-badge-${risk}`;
    riskBadge.textContent = loading ? `${RISK_LABELS[risk]} · updating…` : RISK_LABELS[risk];

    const hasLlm = Boolean(est.local_llm_resident);
    llmBadge.hidden = !hasLlm;
    llmBadge.textContent = est.local_llm_model
      ? `Local LLM: ${est.local_llm_model}`
      : 'Local LLM resident';

    etaEl.textContent = formatRenderEta(est.estimated_duration_ms);

    const freeBytes = Number(est.free_vram_bytes);
    const totalBytes = Number(est.total_vram_bytes);
    const peakBytes = Number(est.estimated_peak_vram_bytes);
    const requiredBytes = Number(est.required_vram_bytes);
    const hasFree = Number.isFinite(freeBytes) && freeBytes >= 0;
    const hasTotal = Number.isFinite(totalBytes) && totalBytes > 0;
    const hasPeak = Number.isFinite(peakBytes) && peakBytes >= 0 && !est.estimate_unknown;
    const hasReq = Number.isFinite(requiredBytes) && requiredBytes >= 0;

    if (est.telemetry_available === false || !hasFree) {
      freeTextEl.textContent = 'GPU telemetry unavailable';
    } else if (hasTotal) {
      freeTextEl.textContent = `${formatVramBytes(freeBytes)} free / ${formatVramBytes(totalBytes)} total`;
    } else {
      freeTextEl.textContent = `${formatVramBytes(freeBytes)} free`;
    }

    if (hasPeak) {
      const marginSuffix = Number.isFinite(Number(est.safety_margin_bytes))
        ? ` (+${formatVramBytes(est.safety_margin_bytes)} margin)`
        : '';
      peakTextEl.textContent = `Est. peak ${formatVramBytes(peakBytes)}${marginSuffix}`;
    } else if (est.estimate_unknown) {
      const reason = typeof est.estimate_reason === 'string' && est.estimate_reason ? ` (${est.estimate_reason})` : '';
      peakTextEl.textContent = `Peak VRAM unknown${reason}`;
    } else {
      peakTextEl.textContent = '';
    }

    let pct = 0;
    if (hasFree && hasReq && freeBytes > 0) {
      pct = Math.min(100, Math.max(0, Math.round((requiredBytes / freeBytes) * 100)));
    } else if (hasFree && hasTotal) {
      pct = Math.min(100, Math.max(0, Math.round(((totalBytes - freeBytes) / totalBytes) * 100)));
    }
    fill.style.width = `${pct}%`;
    track.setAttribute('aria-valuenow', String(pct));
    track.setAttribute('aria-valuetext', `${RISK_LABELS[risk]}: ${freeTextEl.textContent}`);

    const showWarning = risk === 'tight' || risk === 'high_risk';
    const errText = typeof mitigationError === 'string' ? mitigationError.trim() : '';
    if (errText) {
      const warnPrefix = showWarning && typeof est.risk_reason === 'string' && est.risk_reason
        ? `${est.risk_reason} `
        : '';
      bannerEl.className = 'h3cv-banner h3cv-banner-error';
      bannerEl.setAttribute('role', 'alert');
      bannerEl.setAttribute('aria-live', 'assertive');
      bannerEl.textContent = `${warnPrefix}${errText}`;
      bannerEl.hidden = false;
    } else if (showWarning) {
      const baseMsg = typeof est.risk_reason === 'string' && est.risk_reason
        ? est.risk_reason
        : (risk === 'high_risk'
          ? 'Estimated peak VRAM exceeds available GPU memory. Render may fail with CUDA OOM.'
          : 'GPU VRAM headroom is below the recommended safety margin.');
      bannerEl.className = 'h3cv-banner';
      bannerEl.setAttribute('role', risk === 'high_risk' ? 'alert' : 'status');
      bannerEl.setAttribute('aria-live', risk === 'high_risk' ? 'assertive' : 'polite');
      bannerEl.textContent = `${baseMsg} Advisory only — you can still queue this render.`;
      bannerEl.hidden = false;
    } else {
      bannerEl.className = 'h3cv-banner';
      bannerEl.setAttribute('role', 'status');
      bannerEl.setAttribute('aria-live', 'polite');
      bannerEl.textContent = '';
      bannerEl.hidden = true;
    }

    const mitigations = Array.isArray(est.mitigations) ? est.mitigations : [];
    const chipNodes = [];
    if (showWarning) {
      const seen = new Set();
      const effectiveMitigations = mitigations.length > 0
        ? mitigations
        : [
            ...(hasLlm ? [{id: 'unload_local_llm', label: 'Unload local LLM', reason: 'Release resident local story model.', actionable: true}] : []),
            ...(!vaeChunking ? [{
              id: 'enable_vae_chunking',
              label: 'Tip: Enable VAE chunking / tiled decode in workflow',
              reason: 'Set vae_streaming to overlap_add on your H3 decode node or use tiled VAE decode to reduce peak video decode memory.',
              actionable: false,
            }] : []),
            ...(canLowerDuration ? [{id: 'lower_clip_duration', label: 'Lower clip duration', reason: 'Shorten clips by one 17-frame grid step.', actionable: true}] : []),
          ];

      for (const m of effectiveMitigations) {
        if (!m || typeof m.id !== 'string' || seen.has(m.id)) continue;
        if (m.id === 'lower_clip_duration' && !canLowerDuration) continue;
        if (m.id === 'enable_vae_chunking' && vaeChunking) continue;
        seen.add(m.id);
        const isAdvisoryOnly = m.actionable === false || m.id === 'enable_vae_chunking';
        if (isAdvisoryOnly) {
          const tip = el('span', 'h3cv-chip h3cv-chip-advisory', m.label || 'Tip: Enable VAE chunking / tiled decode in workflow');
          tip.dataset.mitigationAdvisory = m.id;
          if (m.reason) tip.title = m.reason;
          chipNodes.push(tip);
          continue;
        }
        const btn = el('button', 'h3cv-chip', busyMitigationId === m.id ? `${m.label}…` : m.label);
        btn.type = 'button';
        btn.dataset.mitigation = m.id;
        btn.disabled = Boolean(busyMitigationId);
        if (m.reason) btn.title = m.reason;
        btn.addEventListener('click', () => {
          if (!btn.disabled) onMitigate?.(m.id, m);
        });
        chipNodes.push(btn);
      }
    }

    replaceChipsPreservingFocus(chipNodes);
  }

  return {
    root,
    riskBadge,
    etaEl,
    bannerEl,
    chipsEl,
    update,
  };
}
