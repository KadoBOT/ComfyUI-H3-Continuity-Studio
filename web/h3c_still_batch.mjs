// Batch still generation: chronological target planning, sequential ImageJobClient runner, and toolbar/dialog UI.
import * as model from './h3c_timeline_model.mjs?v=6f800b646033';
import * as tracks from './h3c_tracks.mjs?v=59007ed75699';
import {frameTargets, endpointGuide, endpointReference, applyFrameGuide} from './h3c_shot_preview.mjs?v=6f800b646033';
import {preparedStillPrompt} from './h3c_still_prompt_preparation.mjs?v=f9c276a1248d';
import {acceptSceneAnchor} from './h3c_still_scene.mjs?v=0906bb5de9d7';
import {preparationOf, requiredAssets} from './h3c_reference_preparation.mjs?v=c796e0d48419';
import {decorateIcon, setIconLabel} from './h3c_icons.mjs?v=e91c97b6efd3';
import {hasActiveStillJob, hasStillData, hasStillImageCapability} from './h3c_timeline_sockets.mjs?v=9072a9a557d5';
import {ensureFocusStyle, setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import {ensureThemeStyle} from './h3c_theme.mjs?v=4c27dec7b1ef';
import {createLiveAnnouncer} from './h3c_a11y.mjs?v=07682f0adb7b';
import {openAccessibleModalDialog} from './h3c_focus_trap.mjs?v=b350e23a78be';
import {stageLabel, formatDuration, estimateRemainingMs, watchStatus} from './h3c_render_watch.mjs?v=e592a2b8749a';
import {OPTIONAL_SOCKET_COPY, formatUserError, missingSocketFromError, unwiredSocketError} from './h3c_copy.mjs?v=d89bc6b31170';
import {createAsyncLock, runAsyncAction} from './h3c_async.mjs?v=7a073b12620f';

const TERMINAL_STATES = new Set(['complete', 'failed', 'cancelled']);
const STYLE_ID = 'h3c-still-batch-style';
const CSS = `
.h3ct-still-batch{display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap}
.h3ct-still-batch>.h3ct-hint{margin:0;font-size:12px}
.h3ct-still-batch>.h3ct-hint.error{color:var(--h3c-danger-text)}
.h3c-dialog.h3csb-dialog[open]{width:min(640px,calc(100vw - 24px));max-width:calc(100vw - 24px);max-height:85dvh;font:13px/1.45 system-ui,sans-serif}
.h3csb-body{gap:10px}
.h3csb-scopes{display:flex;flex-wrap:wrap;gap:4px;padding:2px;border-radius:7px;background:var(--h3c-surface-recessed);border:1px solid var(--h3c-border);width:fit-content;max-width:100%}
.h3csb-scopes button{display:inline-flex;align-items:center;gap:6px;min-height:28px;padding:3px 10px;border:0;border-radius:5px;
  background:transparent;color:var(--h3b-muted);font:inherit;font-size:12px;font-weight:500;cursor:pointer}
.h3csb-scopes button:hover{color:var(--h3c-text-strong);background:var(--h3c-surface-hover)}
.h3csb-scopes button[aria-pressed="true"]{background:var(--h3b-pressed);color:var(--h3c-accent-text)}
.h3csb-kinds{display:flex;flex-wrap:wrap;align-items:center;gap:12px;font-size:12px;color:var(--h3c-text)}
.h3csb-kinds label,.h3csb-option{display:inline-flex;align-items:center;gap:6px;cursor:pointer}
.h3csb-list{flex:1 1 auto;min-height:100px;max-height:44vh;overflow-y:auto;border:1px solid var(--h3c-border);border-radius:var(--h3c-control-radius);background:var(--h3c-bg)}
.h3csb-row{display:flex;align-items:center;gap:8px;padding:6px 10px;border-bottom:1px solid var(--h3c-border-subtle);font-size:12px;cursor:pointer}
.h3csb-row:last-child{border-bottom:0}
.h3csb-row.disabled{opacity:.58;cursor:default}
.h3csb-row.is-failed{background:var(--h3c-danger-surface);border-left:2px solid var(--h3c-danger-surface-border);padding-left:8px}
.h3csb-row-main{display:flex;flex-direction:column;gap:2px;flex:1 1 auto;min-width:0}
.h3csb-row-title{font-weight:500;color:var(--h3c-text)}
.h3csb-row-sub{font-size:11px;color:var(--h3b-muted);overflow-wrap:anywhere}
.h3csb-row-sub.error{color:var(--h3c-danger-text)}
.h3csb-badges{display:inline-flex;align-items:center;gap:4px;flex-wrap:wrap;flex-shrink:0}
.h3csb-badge{padding:1px 6px;border-radius:9px;background:var(--h3c-surface-hover);color:var(--h3c-text);font-size:11px;white-space:nowrap}
.h3csb-badge.guide{background:var(--h3c-success-surface);color:var(--h3c-success-text)}
.h3csb-badge.candidate{background:var(--h3b-pressed);color:var(--h3c-accent-text)}
.h3csb-badge.disabled{background:var(--h3c-border);color:var(--h3b-muted)}
.h3csb-badge.missing{background:var(--h3c-warning-surface);color:var(--h3c-warning-text)}
.h3csb-badge.failed{background:var(--h3c-danger-surface);color:var(--h3c-danger-text);border:1px solid var(--h3c-danger-surface-border)}
.h3csb-option-wrap{display:flex;flex-direction:column;gap:2px;padding:8px 10px;border:1px solid var(--h3c-border);border-radius:var(--h3c-control-radius);background:var(--h3c-bg)}
.h3csb-option-wrap small{color:var(--h3b-muted);font-size:11px;padding-left:20px}
.h3csb-progress{display:flex;flex-direction:column;gap:6px;padding:10px 12px;border:1px solid var(--h3c-border);border-radius:var(--h3c-control-radius);background:var(--h3c-bg)}
.h3csb-progress progress{width:100%;height:7px;accent-color:var(--h3b-accent)}
.h3csb-progress-head{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
.h3csb-status{margin:0;font-size:12px;color:var(--h3c-text);overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
.h3csb-status.error{color:var(--h3c-danger-text)}
.h3csb-warn-pill{display:inline-flex;align-items:center;gap:4px;padding:1px 8px;border-radius:999px;font-size:11px;font-weight:600;line-height:1.4;white-space:nowrap;flex:0 0 auto;font-variant-numeric:tabular-nums}
.h3csb-warn-pill.is-reconnecting{background:var(--h3c-danger-surface);border:1px solid var(--h3c-danger-surface-border);color:var(--h3c-danger-text)}
.h3csb-warn-pill.is-stalled{background:var(--h3c-warning-surface);border:1px solid var(--h3c-warning-border);color:var(--h3c-warning-text)}
.h3csb-alert{display:flex;align-items:flex-start;gap:6px;padding:7px 10px;border-radius:5px;background:var(--h3c-warning-surface);border:1px solid var(--h3c-warning-border);color:var(--h3c-warning-accent);font-size:12px;line-height:1.4;overflow-wrap:anywhere}
.h3csb-alert.error{background:var(--h3c-danger-surface);border-color:var(--h3c-danger-surface-border);color:var(--h3c-danger-text)}
.h3ct-still-batch[hidden],.h3csb-progress[hidden],.h3csb-warn-pill[hidden],.h3csb-alert[hidden]{display:none}
.h3csb-warnings{margin:0;padding-left:18px;font-size:11px;color:var(--h3c-warning-text)}
.h3csb-foot{flex-wrap:wrap}
.h3csb-foot-note{margin-right:auto;font-size:12px;color:var(--h3b-muted);font-variant-numeric:tabular-nums}
.h3csb-empty{margin:0;padding:18px 12px;text-align:center;color:var(--h3b-muted);font-size:12px}
`;

export function canonicalTarget(target) {
  if (!target || typeof target !== 'object') return {kind: 'first'};
  if (target.kind === 'shot') return target.shot === 1 ? {kind: 'first'} : {kind: 'shot', shot: target.shot};
  if (target.kind === 'last') return {kind: 'last'};
  return {kind: 'first'};
}

export function targetKey(target) {
  const norm = canonicalTarget(target);
  return norm.kind === 'shot' ? `shot:${norm.shot}` : norm.kind;
}

export function targetLabel(target) {
  const norm = canonicalTarget(target);
  return norm.kind === 'shot' ? `Shot ${norm.shot}` : norm.kind === 'last' ? 'Last' : 'First';
}

export function itemKey(boxId, target) {
  return `${boxId}:${targetKey(target)}`;
}

function previewTarget(item) {
  return item?.target ? canonicalTarget(item.target) : (item?.shot === 1 ? {kind: 'first'} : {kind: 'shot', shot: item?.shot});
}

function findPreview(box, target) {
  const want = targetKey(target);
  return (box?.previews ?? []).find((item) => targetKey(previewTarget(item)) === want) ?? null;
}

export function resolveContinuingFollower(state, index, trackIndex = null) {
  return model.continuingFollower(state, index, trackIndex);
}

export function resolveLastFrameDisabled(state, index, trackIndex = null) {
  return model.isLastFrameDisabled(state, index, trackIndex);
}

export function resolveTargetPrompt(state, boxIndex, target) {
  const box = state?.boxes?.[boxIndex];
  if (!box) return {prompt: '', source: 'none'};
  const norm = canonicalTarget(target);
  const saved = findPreview(box, norm);
  if (typeof saved?.still_prompt === 'string' && saved.still_prompt.trim()) {
    return {prompt: saved.still_prompt, source: 'manual'};
  }
  const prepared = preparedStillPrompt(state, box.id, norm)?.prompt;
  if (typeof prepared === 'string' && prepared.trim()) {
    return {prompt: prepared, source: 'prepared'};
  }
  if (typeof box.prompt === 'string' && box.prompt.trim()) {
    return {prompt: box.prompt, source: 'clip'};
  }
  return {prompt: '', source: 'none'};
}

function hasRenderedVideo(status, boxId) {
  const row = status?.boxes?.find?.((item) => item?.id === boxId);
  if (!row) return false;
  return row.status === 'done' || row.status === 'outdated' || Boolean(row.video?.file);
}

function hasInFlightReceipt(state, boxId, target) {
  const want = targetKey(target);
  return (state?.still_requests ?? []).some((receipt) => (
    receipt && !receipt.historical && !TERMINAL_STATES.has(receipt.state)
    && receipt.box === boxId && receipt.target?.kind !== 'patch_frame'
    && targetKey(receipt.target) === want
  ));
}

const targetOrder = ({target, frame}) => (target.kind === 'first' ? -1 : target.kind === 'last' ? Infinity : frame);

export function collectStillBatchEntries(state, {
  context = 39,
  images = [],
  status = null,
  selectedIndex = 0,
  trackIndex = null,
} = {}) {
  const boxes = state?.boxes ?? [];
  if (!boxes.length) return [];
  const ti = trackIndex ?? (tracks.enabled(state) ? tracks.buildIndex(state) : null);
  const entries = [];
  for (let index = 0; index < boxes.length; index++) {
    const box = boxes[index];
    const imported = model.isImported(state, index);
    const follower = resolveContinuingFollower(state, index, ti);
    const loopClosing = model.isLoopClosing(state, index, ti);
    const loopFirstNum = loopClosing ? (model.firstClipIndex(state, ti) ?? 0) + 1 : null;
    const lastDisabled = resolveLastFrameDisabled(state, index, ti);
    const continuing = !model.isFresh(state, index, ti);
    const prevIdx = continuing ? tracks.previousIndex(state, index, true, ti) : null;
    const prevRendered = prevIdx !== null && hasRenderedVideo(status, boxes[prevIdx]?.id);
    const targets = frameTargets(state, index, context, ti).slice().sort((a, b) => targetOrder(a) - targetOrder(b));
    for (const {target: rawTarget, frame} of targets) {
      const target = canonicalTarget(rawTarget);
      const key = itemKey(box.id, target);
      const label = `Clip ${index + 1} · ${targetLabel(target)}`;
      const disabledLoopLast = target.kind === 'last' && loopClosing;
      const disabledContinuousLast = target.kind === 'last' && lastDisabled && !disabledLoopLast;
      const disabledLast = target.kind === 'last' && lastDisabled;
      const continuousPredecessorRendered = target.kind === 'first' && continuing && prevRendered;
      const saved = findPreview(box, target);
      const inheritedGuide = target.kind !== 'shot' && !saved?.guide && !disabledLast
        ? endpointGuide(state, index, context, target.kind, ti) : null;
      const hasGuide = !disabledLast && Boolean(saved?.guide || inheritedGuide?.guide);
      const endpointRef = !disabledLast && !hasGuide && target.kind !== 'shot'
        ? endpointReference(state, index, target.kind, images, ti) : null;
      const hasEndpointRef = Boolean(endpointRef);
      const candidateCount = saved?.images?.length ?? (saved?.image ? 1 : 0);
      const hasCandidates = candidateCount > 0;
      const inFlight = hasInFlightReceipt(state, box.id, target);
      const {prompt, source: promptSource} = resolveTargetPrompt(state, index, target);
      const hasPrompt = Boolean(prompt.trim());

      let ineligibleReason = '';
      if (disabledLoopLast) {
        ineligibleReason = `Disabled — Loop to start uses Clip ${loopFirstNum} First`;
      } else if (disabledContinuousLast) {
        ineligibleReason = follower !== null
          ? `Disabled — uses Clip ${follower + 1} First (continuous)`
          : 'Disabled — continuous with next clip';
      } else if (imported) {
        ineligibleReason = 'Imported video clip';
      } else if (!hasPrompt) {
        ineligibleReason = 'No frame or clip prompt';
      } else if (inFlight) {
        ineligibleReason = 'Already queued or running';
      }
      const eligible = !ineligibleReason;

      let statusKind = 'missing';
      let statusLabel = 'Missing';
      if (disabledLoopLast) {
        statusKind = 'disabled';
        statusLabel = `Loop → Clip ${loopFirstNum} First`;
      } else if (disabledContinuousLast) {
        statusKind = 'disabled';
        statusLabel = follower !== null ? `Disabled → Clip ${follower + 1} First` : 'Disabled';
      } else if (imported) {
        statusKind = 'imported';
        statusLabel = 'Imported';
      } else if (inFlight) {
        statusKind = 'in_flight';
        statusLabel = 'In progress';
      } else if (!hasPrompt) {
        statusKind = 'no_prompt';
        statusLabel = 'No prompt';
      } else if (hasGuide) {
        statusKind = 'guide';
        statusLabel = 'Guide in use';
      } else if (hasEndpointRef) {
        statusKind = 'endpoint';
        statusLabel = `Endpoint @${endpointRef.name}`;
      } else if (hasCandidates) {
        statusKind = 'candidate';
        statusLabel = `Candidate (${candidateCount})`;
      }

      const hint = continuousPredecessorRendered && prevIdx !== null
        ? `Predecessor Clip ${prevIdx + 1} is already rendered`
        : '';

      entries.push({
        key,
        boxId: box.id,
        boxIndex: index,
        clipNumber: index + 1,
        target,
        frame,
        label,
        imported,
        disabledContinuousLast,
        disabledLoopLast,
        continuingFollowerIndex: disabledContinuousLast ? follower : null,
        continuousPredecessorRendered,
        predecessorClipNumber: continuousPredecessorRendered && prevIdx !== null ? prevIdx + 1 : null,
        hasGuide,
        hasEndpointRef,
        endpointRefName: endpointRef?.name ?? null,
        candidateCount,
        hasCandidates,
        inFlight,
        prompt,
        promptSource,
        seed: saved?.still_seed,
        continuityOff: saved?.still_continuity === 'off',
        eligible,
        ineligibleReason,
        status: statusKind,
        statusLabel,
        hint,
        isCurrentClip: index === selectedIndex,
      });
    }
  }
  return entries;
}

export function selectBatchKeys(entries, {
  scope = 'missing',
  kinds = ['first', 'last', 'shot'],
  selectedIndex = null,
} = {}) {
  const kindSet = new Set(kinds);
  const picked = new Set();
  for (const entry of entries ?? []) {
    if (!entry.eligible || !kindSet.has(entry.target.kind)) continue;
    if (scope === 'missing') {
      if (!entry.hasGuide && !entry.hasEndpointRef && !entry.hasCandidates && !entry.continuousPredecessorRendered) {
        picked.add(entry.key);
      }
    } else if (scope === 'unaccepted') {
      if (!entry.hasGuide && !entry.hasEndpointRef && !entry.continuousPredecessorRendered) {
        picked.add(entry.key);
      }
    } else if (scope === 'clip') {
      const matchesClip = selectedIndex != null ? entry.boxIndex === selectedIndex : entry.isCurrentClip;
      if (matchesClip) picked.add(entry.key);
    } else if (scope === 'all') {
      picked.add(entry.key);
    }
  }
  return picked;
}

export function defaultMissingCount(entries) {
  return selectBatchKeys(entries, {scope: 'missing'}).size;
}

const defaultNow = () => (typeof performance !== 'undefined' && typeof performance.now === 'function'
  ? performance.now()
  : Date.now());

const nonNegInt = (value) => Math.max(0, Number.isFinite(Number(value)) ? Math.floor(Number(value)) : 0);

const cleanLine = (text, maxLength = 160) => {
  const line = String(text ?? '').replace(/\s+/g, ' ').trim();
  return line.length > maxLength ? `${line.slice(0, maxLength - 1)}…` : line;
};

function matchesStillPrompt(batch, watch) {
  return Boolean(
    batch &&
    batch.state !== 'paused' &&
    watch?.running &&
    watch.promptId &&
    batch.currentPromptId &&
    watch.promptId === batch.currentPromptId,
  );
}

export function stillBatchProgressValue(batch, watch = null) {
  if (!batch) return 0;
  const total = Math.max(1, nonNegInt(batch.total));
  const completed = Math.min(total, nonNegInt(batch.completed));
  if (matchesStillPrompt(batch, watch) && Number(watch.total) > 0) {
    const sub = Math.max(0, Math.min(1, Number(watch.step || 0) / Number(watch.total)));
    return Math.min(total, completed + sub);
  }
  return completed;
}

export function stillBatchProgressText(batch, watch = null, options = {}) {
  if (!batch) return '';
  const total = nonNegInt(batch.total);
  const completed = nonNegInt(batch.completed);
  const accepted = nonNegInt(batch.accepted);
  const skipped = nonNegInt(batch.skipped);
  const now = Number.isFinite(options?.nowMs) ? options.nowMs : defaultNow();
  const titleOf = typeof options?.titleOf === 'function' ? options.titleOf : () => '';
  const nodeTypeOf = typeof options?.nodeTypeOf === 'function' ? options.nodeTypeOf : () => '';
  const includeError = Boolean(options?.includeError);
  const includeStatus = Boolean(options?.includeStatus);
  const label = cleanLine(batch.failedItem?.label ?? batch.current?.label);

  if (batch.state === 'paused') {
    const head = label
      ? `Paused on ${label} (${completed} of ${total} done)`
      : `Paused (${completed} of ${total} done)`;
    const parts = [head];
    if (skipped > 0) parts.push(`${skipped} skipped`);
    parts.push('Earlier candidates kept');
    const err = cleanLine(batch.error);
    if (includeError && err) {
      return `${parts.join(' · ')} — ${err}`;
    }
    return parts.join(' · ');
  }

  const parts = [`Generating stills (${completed}/${total})`];
  if (label) parts.push(label);
  if (matchesStillPrompt(batch, watch)) {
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
  if (accepted > 0) parts.push(`${accepted} accepted`);
  if (batch.cancelling) parts.push('cancelling…');
  else if (batch.stop) parts.push('stopping after current…');
  if (includeStatus) {
    const statusOpts = {nowMs: now};
    if (options?.stallMs != null) statusOpts.stallMs = options.stallMs;
    const status = watchStatus(watch, statusOpts);
    if (status.warn && status.label) parts.push(status.label);
  }
  const interruptErr = cleanLine(batch.interruptError);
  if (includeError && interruptErr) {
    return `${parts.join(' · ')} — ${interruptErr}`;
  }
  return parts.join(' · ');
}

export class StillBatchClient {
  constructor({
    readState,
    context,
    contextFrames = () => 39,
    generateStill,
    recoverStills,
    stillControls,
    referenceCatalog,
    openReferencePreparation,
    readBoundary,
    pinGuide,
    writeState,
    undoStep,
    ready,
    interruptPrompt = null,
    onChange = () => {},
    pollMs = 3000,
    maxMissingReceiptPolls = 3,
  }) {
    Object.assign(this, {
      readState,
      context,
      contextFrames,
      generateStill,
      recoverStills,
      stillControls,
      referenceCatalog,
      openReferencePreparation,
      readBoundary,
      pinGuide,
      writeState,
      undoStep,
      ready,
      interruptPrompt,
      onChange,
      pollMs,
      maxMissingReceiptPolls: Math.max(1, Number.isFinite(Number(maxMissingReceiptPolls)) ? Math.floor(Number(maxMissingReceiptPolls)) : 3),
    });
    this.batch = null;
    this.lastOutcome = null;
    this._wake = null;
    this._settledPromptIds = new Set();
    this.recoveryLock = createAsyncLock();
  }

  get busy() {
    return Boolean(this.batch);
  }

  get paused() {
    return this.batch?.state === 'paused';
  }

  clearOutcome() {
    if (this.lastOutcome === null) return;
    this.lastOutcome = null;
    this.onChange();
  }

  reset() {
    const hadState = Boolean(this.batch || this.lastOutcome !== null || this._settledPromptIds.size);
    if (this.batch) {
      const batch = this.batch;
      const promptId = batch.currentPromptId;
      batch.stop = true;
      batch.cancelling = true;
      if (promptId) {
        this._requestInterrupt(batch, promptId);
      }
      const wake = this._wake;
      this._wake = null;
      this.batch = null;
      wake?.();
    }
    this._settledPromptIds.clear();
    this.lastOutcome = null;
    if (hadState) this.onChange();
  }

  stopAfterCurrent() {
    if (!this.batch) return;
    if (this.batch.state === 'paused') {
      this.cancel();
      return;
    }
    if (!this.batch.stop || !this.batch.stopRequested) {
      this.batch.stopRequested = true;
      this.batch.stop = true;
      this.onChange();
    }
  }

  _requestInterrupt(batch, promptId) {
    if (!batch || !promptId) return;
    if (typeof this.interruptPrompt === 'function') {
      batch._interruptingPromptIds ??= new Set();
      batch._interruptedPromptIds ??= new Set();
      if (!batch._interruptingPromptIds.has(promptId) && !batch._interruptedPromptIds.has(promptId)) {
        batch._interruptingPromptIds.add(promptId);
        Promise.resolve()
          .then(() => this.interruptPrompt(promptId))
          .then(() => {
            batch._interruptingPromptIds?.delete(promptId);
            batch._interruptedPromptIds?.add(promptId);
            if (this.batch === batch) {
              batch.interruptError = '';
              if (batch.currentPromptId === promptId) {
                this.notifySettled(promptId);
              }
            }
          })
          .catch((error) => {
            batch._interruptingPromptIds?.delete(promptId);
            if (this.batch === batch) {
              batch.cancelling = false;
              batch.stop = Boolean(batch.stopRequested);
              const detail = formatUserError(error, 'Try again.');
              batch.interruptError = /^could not interrupt still\b/i.test(detail)
                ? detail
                : `Could not interrupt still: ${detail}`;
              this.onChange();
            }
          })
          .finally(() => {
            batch._interruptingPromptIds?.delete(promptId);
          });
      }
    } else {
      this.notifySettled(promptId);
    }
  }

  cancel() {
    if (!this.batch) return this.lastOutcome;
    if (this.batch.state === 'paused') {
      return this._finish(this.batch, 'cancelled');
    }
    const batch = this.batch;
    const promptId = batch.currentPromptId;
    if (!batch.cancelling && batch.stop) {
      batch.stopRequested = true;
    }
    batch.stop = true;
    batch.cancelling = true;
    batch.interruptError = '';
    if (promptId) {
      this._requestInterrupt(batch, promptId);
    }
    this.onChange();
    return null;
  }

  async retry() {
    const batch = this.batch;
    if (!batch || batch.state !== 'paused') return null;
    if (batch.ctx !== this.context?.()) return this.cancel();
    if (batch.errorState === 'unknown') {
      await this.recoverStills?.();
      if (this.batch !== batch || batch.ctx !== this.context?.()) return this.cancel();
      const item = batch.items[batch.index];
      if (item && hasInFlightReceipt(this.readState(), item.boxId, item.target)) {
        this.onChange();
        return {
          state: 'paused',
          completed: batch.completed,
          total: batch.total,
          accepted: batch.accepted,
          skipped: batch.skipped,
          warnings: [...batch.warnings],
          error: batch.error,
          failedLabel: item.label,
        };
      }
    }
    batch.state = 'running';
    batch.failedItem = null;
    batch.error = '';
    batch.errorState = '';
    batch.interruptError = '';
    batch.stop = false;
    batch.stopRequested = false;
    batch.cancelling = false;
    batch._interruptedPromptIds?.clear();
    batch.currentPromptId = null;
    this._settledPromptIds.clear();
    this.onChange();
    return this._drive(batch);
  }

  async skip() {
    const batch = this.batch;
    if (!batch || batch.state !== 'paused') return null;
    if (batch.ctx !== this.context?.()) return this.cancel();
    batch.skipped++;
    batch.index++;
    batch.state = 'running';
    batch.failedItem = null;
    batch.error = '';
    batch.errorState = '';
    batch.interruptError = '';
    batch.stop = false;
    batch.stopRequested = false;
    batch.cancelling = false;
    batch._interruptedPromptIds?.clear();
    batch.current = null;
    batch.currentPromptId = null;
    this._settledPromptIds.clear();
    this.onChange();
    return this._drive(batch);
  }

  _pause(batch, item, errorState, errorMessage) {
    const wake = this._wake;
    this._wake = null;
    this._settledPromptIds.clear();
    wake?.();
    batch.state = 'paused';
    batch.cancelling = false;
    batch.interruptError = '';
    batch.current = item;
    batch.currentPromptId = null;
    batch.failedItem = item;
    batch.error = errorMessage;
    batch.errorState = errorState;
    this.onChange();
    return {
      state: 'paused',
      completed: batch.completed,
      total: batch.total,
      accepted: batch.accepted,
      skipped: batch.skipped,
      warnings: [...batch.warnings],
      error: errorMessage,
      failedLabel: item?.label ?? '',
    };
  }

  _finish(batch, outcomeState, {error = '', failedLabel = ''} = {}) {
    const wake = this._wake;
    this._wake = null;
    this._settledPromptIds.clear();
    wake?.();
    this.lastOutcome = {
      state: outcomeState,
      completed: batch.completed,
      total: batch.total,
      accepted: batch.accepted,
      skipped: batch.skipped,
      warnings: [...batch.warnings],
      error,
      failedLabel,
    };
    if (this.batch === batch) this.batch = null;
    this.onChange();
    return this.lastOutcome;
  }

  notifySettled(promptId) {
    if (!this.batch) return;
    if (promptId) this._settledPromptIds.add(promptId);
    if (!this._wake) return;
    if (!promptId || !this.batch.currentPromptId || this.batch.currentPromptId === promptId) {
      const wake = this._wake;
      this._wake = null;
      wake();
    }
  }

  _wait(ms, promptId = null) {
    if (promptId && this._settledPromptIds.delete(promptId)) return Promise.resolve();
    return new Promise((resolve) => {
      let timer = null;
      const done = () => {
        if (timer != null) { clearTimeout(timer); timer = null; }
        if (this._wake === done) this._wake = null;
        if (promptId) this._settledPromptIds.delete(promptId);
        resolve();
      };
      this._wake = done;
      timer = setTimeout(done, ms);
      timer.unref?.();
    });
  }

  async _tryAutoAccept(item, image, ctx) {
    if (!image?.file || typeof this.writeState !== 'function') return {accepted: false};
    const contextFrames = this.contextFrames();
    for (let attempt = 0; attempt < 3; attempt++) {
      if (ctx !== this.context?.()) return {accepted: false};
      const liveState = this.readState();
      const before = model.serialize(liveState);
      const index = liveState.boxes.findIndex((box) => box.id === item.boxId);
      if (index < 0) return {accepted: false};
      const ti = tracks.enabled(liveState) ? tracks.buildIndex(liveState) : null;
      const target = canonicalTarget(item.target);
      if (target.kind === 'last' && resolveLastFrameDisabled(liveState, index, ti)) {
        const reason = model.isLoopClosing(liveState, index, ti)
          ? 'Last frame is linked by Loop to start'
          : 'Last frame is disabled on continuous join';
        return {accepted: false, warning: `${item.label}: kept as candidate (${reason}).`};
      }
      const opening = target.kind === 'first' && !model.isFresh(liveState, index, ti);
      const nextIdx = tracks.followingIndex(liveState, index, ti);
      const ending = target.kind === 'last' && nextIdx !== null && !model.isFresh(liveState, nextIdx, ti);
      let boundary = null;
      if (opening || ending) {
        if (typeof this.readBoundary !== 'function') {
          return {accepted: false, warning: `${item.label}: kept as candidate (could not verify continuous boundary before auto-accept).`};
        }
        try {
          boundary = await this.readBoundary(ending ? liveState.boxes[nextIdx].id : item.boxId);
        } catch (err) {
          if (ctx !== this.context?.()) return {accepted: false};
          return {accepted: false, warning: `${item.label}: kept as candidate (${err?.message ?? err}).`};
        }
        if (ctx !== this.context?.()) return {accepted: false};
        if (opening && (!boundary || boundary.renderedA || boundary.renderedB)) {
          return {
            accepted: false,
            warning: `${item.label}: kept as candidate (predecessor or clip is already rendered; accepting would convert Continue to Cut).`,
          };
        }
      }
      let pinned = null;
      if (typeof this.pinGuide === 'function') {
        try {
          pinned = await this.pinGuide(image.file);
        } catch (err) {
          if (ctx !== this.context?.()) return {accepted: false};
          return {accepted: false, warning: `${item.label}: kept as candidate (${err?.message ?? err}).`};
        }
      }
      if (ctx !== this.context?.()) return {accepted: false};
      if (before !== model.serialize(this.readState())) {
        if (attempt === 2) {
          return {accepted: false, warning: `${item.label}: kept as candidate (Timeline changed during auto-accept).`};
        }
        continue;
      }
      const nextState = structuredClone(this.readState());
      try {
        applyFrameGuide(nextState, item.boxId, target, image.file, {context: contextFrames, boundary});
        if (pinned) acceptSceneAnchor(nextState, item.boxId, target, pinned);
      } catch (err) {
        return {accepted: false, warning: `${item.label}: kept as candidate (${err?.message ?? err}).`};
      }
      this.undoStep?.();
      await this.writeState(nextState);
      this.undoStep?.();
      return {accepted: true};
    }
    return {accepted: false};
  }

  async run(items, {autoAccept = false} = {}) {
    if (this.batch) throw new Error('Still batch generation is already running.');
    if (!Array.isArray(items) || !items.length) throw new Error('Select at least one still to generate.');
    await this.ready?.();
    const ctx = this.context?.();

    if (typeof this.stillControls === 'function') {
      const controls = await this.stillControls();
      if (ctx !== this.context?.()) return {state: 'cancelled', completed: 0, total: items.length, accepted: 0, skipped: 0, warnings: []};
      if (!controls) {
        throw unwiredSocketError('still_image', 'stillBatch');
      }
    }

    // One-shot reference readiness preflight across all target boxes.
    const initialState = this.readState();
    const refFlags = preparationOf(initialState).generate ?? {};
    if (Object.values(refFlags).some(Boolean) && typeof this.referenceCatalog === 'function') {
      const catalog = await this.referenceCatalog();
      if (ctx !== this.context?.()) return {state: 'cancelled', completed: 0, total: items.length, accepted: 0, skipped: 0, warnings: []};
      const missingSet = new Set();
      for (const boxId of new Set(items.map((item) => item.boxId))) {
        for (const key of requiredAssets(this.readState(), boxId, catalog)) missingSet.add(key);
      }
      const missing = [...missingSet];
      if (missing.length) {
        await this.openReferencePreparation?.(missing);
        const outcome = {
          state: 'blocked',
          blocked: 'references',
          missing,
          completed: 0,
          total: items.length,
          accepted: 0,
          skipped: 0,
          warnings: [],
          error: 'Prepare and approve the missing references, or disable their preparation requirement.',
        };
        this.lastOutcome = outcome;
        this.onChange();
        return outcome;
      }
    }

    const batch = this.batch = {
      state: 'running',
      items: items.map((item) => ({
        key: item.key ?? itemKey(item.boxId, item.target),
        boxId: item.boxId,
        target: canonicalTarget(item.target),
        label: item.label ?? `${item.boxId} · ${targetLabel(item.target)}`,
      })),
      index: 0,
      total: items.length,
      completed: 0,
      accepted: 0,
      skipped: 0,
      current: null,
      currentPromptId: null,
      autoAccept: Boolean(autoAccept),
      stop: false,
      stopRequested: false,
      cancelling: false,
      interruptError: '',
      warnings: [],
      failedItem: null,
      error: '',
      errorState: '',
      ctx,
    };
    this.lastOutcome = null;
    this._settledPromptIds.clear();
    this.onChange();

    return this._drive(batch);
  }

  async _drive(batch) {
    let outcomeState = 'done';
    const ctx = batch.ctx;

    while (this.batch === batch && batch.state === 'running' && batch.index < batch.items.length) {
      if (batch.stop || ctx !== this.context?.()) {
        outcomeState = 'stopped';
        break;
      }
      const item = batch.items[batch.index];
      const liveState = this.readState();
      const boxIndex = liveState.boxes.findIndex((box) => box.id === item.boxId);
      if (boxIndex < 0 || model.isImported(liveState, boxIndex)) {
        batch.skipped++;
        batch.index++;
        this.onChange();
        continue;
      }
      const ti = tracks.enabled(liveState) ? tracks.buildIndex(liveState) : null;
      if (item.target.kind === 'last' && resolveLastFrameDisabled(liveState, boxIndex, ti)) {
        batch.skipped++;
        batch.index++;
        this.onChange();
        continue;
      }
      const resolved = frameTargets(liveState, boxIndex, this.contextFrames(), ti)
        .find((entry) => targetKey(entry.target) === targetKey(item.target));
      if (!resolved || hasInFlightReceipt(liveState, item.boxId, item.target)) {
        batch.skipped++;
        batch.index++;
        this.onChange();
        continue;
      }
      const {prompt} = resolveTargetPrompt(liveState, boxIndex, item.target);
      if (!prompt.trim()) {
        batch.skipped++;
        batch.index++;
        this.onChange();
        continue;
      }
      const box = liveState.boxes[boxIndex];
      const saved = findPreview(box, item.target);
      const seed = saved?.still_seed != null ? saved.still_seed : model.newSeed();
      const request = {
        box: item.boxId,
        target: structuredClone(item.target),
        frame: resolved.frame,
        prompt,
        seed,
        source: null,
        ...(saved?.still_continuity === 'off' ? {continuity: 'off'} : {}),
      };

      batch.current = item;
      batch.currentPromptId = null;
      batch.failedItem = null;
      batch.error = '';
      batch.errorState = '';
      batch.interruptError = '';
      this.onChange();

      let receipt;
      try {
        receipt = await this.generateStill(request);
      } catch (err) {
        if (ctx !== this.context?.() || this.batch !== batch || batch.stop) {
          outcomeState = 'stopped';
          break;
        }
        return this._pause(batch, item, 'failed', err?.message ?? String(err));
      }
      if (ctx !== this.context?.() || this.batch !== batch) {
        if (batch.cancelling && receipt?.prompt_id && !TERMINAL_STATES.has(receipt.state)) {
          this._requestInterrupt(batch, receipt.prompt_id);
        }
        outcomeState = 'stopped';
        break;
      }
      batch.currentPromptId = receipt?.prompt_id ?? null;
      this.onChange();
      if (batch.cancelling && batch.currentPromptId && receipt && !TERMINAL_STATES.has(receipt.state)) {
        this._requestInterrupt(batch, batch.currentPromptId);
      }

      let missingReceiptPolls = 0;
      while (receipt && !TERMINAL_STATES.has(receipt.state)) {
        if (receipt.state === 'unknown') {
          if (batch.stop) {
            outcomeState = 'stopped';
            break;
          }
          return this._pause(
            batch,
            item,
            'unknown',
            `${item.label} acknowledgement is unknown. Recover the existing request before resuming batch generation.`,
          );
        }
        await this._wait(this.pollMs, receipt.prompt_id);
        if (ctx !== this.context?.() || this.batch !== batch) {
          outcomeState = 'stopped';
          break;
        }
        await this.recoverStills?.();
        if (ctx !== this.context?.() || this.batch !== batch) {
          outcomeState = 'stopped';
          break;
        }
        const latest = (this.readState().still_requests ?? []).find(
          (row) => row.prompt_id === receipt.prompt_id && (!receipt.request_id || row.request_id === receipt.request_id),
        );
        if (latest) {
          receipt = latest;
          missingReceiptPolls = 0;
        } else {
          missingReceiptPolls += 1;
          if (missingReceiptPolls >= this.maxMissingReceiptPolls) {
            if (batch.stop) {
              outcomeState = 'stopped';
              break;
            }
            return this._pause(
              batch,
              item,
              'missing_receipt',
              `${item.label} receipt disappeared before completion. Check ComfyUI history or retry this still.`,
            );
          }
        }
      }
      if (ctx !== this.context?.() || this.batch !== batch) {
        outcomeState = 'stopped';
        break;
      }
      if (outcomeState === 'stopped' || (batch.stop && receipt?.state !== 'complete')) {
        outcomeState = 'stopped';
        break;
      }
      if (receipt?.state === 'cancelled') {
        batch.stop = true;
        outcomeState = 'stopped';
        break;
      }
      if (receipt?.state !== 'complete') {
        const reason = receipt?.error
          ? String(receipt.error)
          : `generation ${receipt?.state ?? 'failed'}`;
        return this._pause(batch, item, receipt?.state ?? 'failed', reason);
      }

      if (batch.autoAccept) {
        const accepted = await this._tryAutoAccept(item, receipt.images?.[0], ctx);
        if (accepted.accepted) batch.accepted++;
        if (accepted.warning) batch.warnings.push(accepted.warning);
      }
      batch.completed++;
      batch.index++;
      batch.currentPromptId = null;
      this.onChange();
    }

    if (this.batch !== batch) return this.lastOutcome;
    if (batch.stop && outcomeState === 'done') outcomeState = 'stopped';
    return this._finish(batch, outcomeState);
  }
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function ensureStyle() {
  ensureFocusStyle();
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head || document.getElementById(STYLE_ID)) return;
  const style = el('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

const SCOPES = [
  ['missing', 'Missing'],
  ['unaccepted', 'Unaccepted'],
  ['clip', 'Current clip'],
  ['all', 'All'],
];

const KINDS = [
  ['first', 'First'],
  ['last', 'Last'],
  ['shot', 'Interior shots'],
];

export class StillBatchControl {
  constructor(editor) {
    ensureStyle();
    this.editor = editor;
    this.host = editor.host;
    this.scope = 'missing';
    this.kinds = new Set(['first', 'last', 'shot']);
    this.selectedKeys = null;
    this.customSelection = false;
    this.autoAccept = false;
    this.message = '';
    this.error = false;
    this.context = this.host?.referenceContext?.();
    this._localRecoveryLock = createAsyncLock();
    this._activeRecoveryLock = null;
    this._unsubRecoveryLock = null;

    this.root = el('div', 'h3ct-still-batch');
    this.root.setAttribute('aria-label', 'Batch still generation');
    this.button = el('button', 'h3ct-button', 'Generate stills');
    this.button.type = 'button';
    decorateIcon(this.button, 'stills', 'Generate stills', {text: true});
    this.button.addEventListener('click', () => this.open());

    this.stopButton = el('button', 'h3ct-button', 'Stop after current');
    this.stopButton.type = 'button';
    this.stopButton.hidden = true;
    this.stopButton.addEventListener('click', () => this.stop());

    this.retryButton = el('button', 'h3ct-button h3ct-primary', 'Retry');
    this.retryButton.type = 'button';
    this.retryButton.hidden = true;
    this.retryButton.addEventListener('click', () => this.retry(this.retryButton));

    this.skipButton = el('button', 'h3ct-button', 'Skip');
    this.skipButton.type = 'button';
    this.skipButton.hidden = true;
    this.skipButton.addEventListener('click', () => this.skip(this.skipButton));

    this.cancelButton = el('button', 'h3ct-button', 'Cancel');
    this.cancelButton.type = 'button';
    this.cancelButton.hidden = true;
    this.cancelButton.addEventListener('click', () => this.cancel());

    this.toolbarWarnEl = el('span', 'h3csb-warn-pill');
    this.toolbarWarnEl.setAttribute('role', 'status');
    this.toolbarWarnEl.hidden = true;

    this.statusEl = el('span', 'h3ct-hint');
    this.statusEl.setAttribute('role', 'status');
    this.statusEl.hidden = true;

    this.root.append(
      this.button,
      this.stopButton,
      this.retryButton,
      this.skipButton,
      this.cancelButton,
      this.toolbarWarnEl,
      this.statusEl,
    );
    this.buildDialog();
    this.render();
  }

  buildDialog() {
    const dialog = this.dialog = el('dialog', 'h3c-dialog h3csb-dialog');
    dialog.setAttribute('data-h3c-surface', '');
    dialog.setAttribute('aria-label', 'Batch generate stills');

    const head = el('div', 'h3c-dialog-head h3csb-head');
    this.closeTopButton = el('button', 'h3c-dialog-close', '×');
    this.closeTopButton.type = 'button';
    this.closeTopButton.title = 'Close';
    this.closeTopButton.setAttribute('aria-label', 'Close');
    this.closeTopButton.addEventListener('click', () => this.close());
    head.append(el('h2', 'h3c-dialog-title', 'Batch generate stills'), this.closeTopButton);

    this.scopesEl = el('div', 'h3csb-scopes');
    this.scopesEl.setAttribute('role', 'group');
    this.scopesEl.setAttribute('aria-label', 'Still batch scope');
    this.scopeButtons = {};
    for (const [id, label] of SCOPES) {
      const btn = el('button', null, label);
      btn.type = 'button';
      btn.dataset.scope = id;
      btn.addEventListener('click', () => this.setScope(id));
      this.scopeButtons[id] = btn;
      this.scopesEl.append(btn);
    }

    this.kindsEl = el('div', 'h3csb-kinds');
    this.kindInputs = {};
    for (const [kind, label] of KINDS) {
      const wrap = el('label');
      const input = el('input');
      input.type = 'checkbox';
      input.checked = true;
      input.dataset.kind = kind;
      input.addEventListener('change', () => {
        if (input.checked) this.kinds.add(kind);
        else this.kinds.delete(kind);
        this.customSelection = false;
        this.renderDialog();
      });
      this.kindInputs[kind] = input;
      wrap.append(input, el('span', null, label));
      this.kindsEl.append(wrap);
    }

    this.listEl = el('div', 'h3csb-list');
    this.listEl.setAttribute('aria-label', 'Stills to generate');

    const optionWrap = el('div', 'h3csb-option-wrap');
    const optionLabel = el('label', 'h3csb-option');
    this.autoAcceptInput = el('input');
    this.autoAcceptInput.type = 'checkbox';
    this.autoAcceptInput.checked = false;
    this.autoAcceptInput.setAttribute('aria-label', 'Auto-accept generated stills as guides (chain continuity)');
    this.autoAcceptInput.addEventListener('change', () => {
      this.autoAccept = Boolean(this.autoAcceptInput.checked);
    });
    optionLabel.append(this.autoAcceptInput, el('span', null, 'Auto-accept generated stills as guides (chain continuity)'));
    optionWrap.append(
      optionLabel,
      el('small', null, 'Off saves reviewable candidates. On accepts each new still as its frame guide before preparing the next, while keeping rendered continuous joins intact.'),
    );

    this.progressWrap = el('div', 'h3csb-progress');
    this.progressWrap.hidden = true;
    this.progressEl = el('progress');
    this.progressEl.setAttribute('aria-label', 'Batch still generation progress');
    this.progressHeadEl = el('div', 'h3csb-progress-head');
    this.progressTextEl = el('p', 'h3csb-status');
    this.progressWarnEl = el('span', 'h3csb-warn-pill');
    this.progressWarnEl.setAttribute('role', 'status');
    this.progressWarnEl.hidden = true;
    this.progressHeadEl.append(this.progressTextEl, this.progressWarnEl);
    this.progressAlertEl = el('div', 'h3csb-alert');
    this.progressAlertEl.hidden = true;
    this.progressWrap.append(this.progressEl, this.progressHeadEl, this.progressAlertEl);

    this.dialogStatusEl = el('p', 'h3csb-status');
    this.dialogStatusEl.hidden = true;
    this.socketCalloutEl = el('div', 'h3c-socket-callout');
    this.socketCalloutEl.hidden = true;
    const socketBody = el('div', 'h3c-socket-callout-body');
    const socketIcon = el('span', 'h3c-socket-callout-icon', '⚠');
    socketIcon.setAttribute('aria-hidden', 'true');
    this.socketCalloutTextEl = el('p', 'h3c-socket-callout-text');
    socketBody.append(socketIcon, this.socketCalloutTextEl);
    const socketActions = el('div', 'h3c-socket-callout-actions');
    this.socketRevealButton = el('button', 'h3ct-button h3ct-primary h3c-socket-reveal-btn', OPTIONAL_SOCKET_COPY.still_image.revealLabel);
    this.socketRevealButton.type = 'button';
    this.socketRevealButton.title = OPTIONAL_SOCKET_COPY.still_image.revealTooltip;
    this.socketRevealButton.addEventListener('click', () => {
      const targetSocket = this.missingSocket || 'still_image';
      this.close();
      this.host?.revealOptionalSocket?.(targetSocket);
    });
    this.socketShowAllButton = el('button', 'h3c-socket-show-all-btn', OPTIONAL_SOCKET_COPY.showAllOptionalLabel);
    this.socketShowAllButton.type = 'button';
    this.socketShowAllButton.addEventListener('click', () => {
      const targetSocket = this.missingSocket || 'still_image';
      this.close();
      this.host?.revealOptionalSocket?.(targetSocket, {showAll: true});
    });
    socketActions.append(this.socketRevealButton, this.socketShowAllButton);
    this.socketCalloutEl.append(socketBody, socketActions);
    this.warningsEl = el('ul', 'h3csb-warnings');
    this.warningsEl.hidden = true;

    const body = el('div', 'h3c-dialog-body h3csb-body');
    body.append(
      this.scopesEl,
      this.kindsEl,
      this.listEl,
      optionWrap,
      this.progressWrap,
      this.dialogStatusEl,
      this.socketCalloutEl,
      this.warningsEl,
    );

    const foot = el('div', 'h3c-dialog-foot h3csb-foot');
    this.footNoteEl = el('span', 'h3csb-foot-note');
    this.dialogStopButton = el('button', 'h3c-btn', 'Stop after current');
    this.dialogStopButton.type = 'button';
    this.dialogStopButton.hidden = true;
    this.dialogStopButton.addEventListener('click', () => this.stop());
    this.dialogCancelButton = el('button', 'h3c-btn', 'Cancel');
    this.dialogCancelButton.type = 'button';
    this.dialogCancelButton.hidden = true;
    this.dialogCancelButton.addEventListener('click', () => this.cancel());
    this.dialogSkipButton = el('button', 'h3c-btn', 'Skip');
    this.dialogSkipButton.type = 'button';
    this.dialogSkipButton.hidden = true;
    this.dialogSkipButton.addEventListener('click', () => this.skip(this.dialogSkipButton));
    this.dialogRetryButton = el('button', 'h3c-btn h3c-btn-primary', 'Retry');
    this.dialogRetryButton.type = 'button';
    this.dialogRetryButton.hidden = true;
    this.dialogRetryButton.addEventListener('click', () => this.retry(this.dialogRetryButton));
    this.runButton = el('button', 'h3c-btn h3c-btn-primary', 'Generate stills');
    this.runButton.type = 'button';
    this.runButton.addEventListener('click', () => this.start());
    foot.append(
      this.footNoteEl,
      this.dialogStopButton,
      this.dialogCancelButton,
      this.dialogSkipButton,
      this.dialogRetryButton,
      this.runButton,
    );

    dialog.append(head, body, foot);
    this.dialogAnnouncer = createLiveAnnouncer({container: dialog});
    this._lastProgressAlert = '';
    this._lastDialogStatus = '';
  }

  entries() {
    const state = this.editor?.state ?? {boxes: []};
    const images = this.host?.connected?.()?.images ?? [];
    return collectStillBatchEntries(state, {
      context: this.host?.context?.() ?? 39,
      images,
      status: this.editor?.status ?? null,
      selectedIndex: this.editor?.selected ?? 0,
    });
  }

  effectiveSelection(entries) {
    if (!this.customSelection || !this.selectedKeys) {
      return selectBatchKeys(entries, {
        scope: this.scope,
        kinds: [...this.kinds],
        selectedIndex: this.editor?.selected ?? 0,
      });
    }
    const eligible = new Set(entries.filter((entry) => entry.eligible).map((entry) => entry.key));
    return new Set([...this.selectedKeys].filter((key) => eligible.has(key)));
  }

  setScope(scope) {
    this.scope = scope;
    this.customSelection = false;
    this.selectedKeys = null;
    this.renderDialog();
  }

  open() {
    if (!this.host?.startStillBatch) return;
    ensureStyle();
    const mount = (typeof document !== 'undefined' ? document.body : null) ?? this.root;
    this.customSelection = false;
    this.selectedKeys = null;
    this.message = '';
    this.error = false;
    this.missingSocket = null;
    this.renderDialog();
    if (!this._dialogController?.isOpen()) {
      this._dialogController = openAccessibleModalDialog(this.dialog, {
        mount,
        initialFocus: () => this.closeTopButton,
        fallbackFocus: () => this.button ?? this.root,
        stopKeydownPropagation: true,
        onClose: () => {
          this._dialogController = null;
          this._cleanupDialogState();
        },
      });
    }
  }

  _cleanupDialogState() {
    this.dialogAnnouncer?.clear?.();
    this._lastProgressAlert = '';
    this._lastDialogStatus = '';
  }

  close() {
    this._cleanupDialogState();
    const controller = this._dialogController;
    this._dialogController = null;
    if (controller) {
      controller.close({restoreFocus: true});
    } else if (this.dialog.open) {
      this.dialog.close?.();
      this.dialog.open = false;
    }
  }

  stop() {
    this.host?.stopStillBatch?.();
    this.render();
  }

  _handleOutcome(outcome) {
    if (!outcome) return;
    if (outcome.state === 'paused') {
      this.message = '';
      this.error = false;
      return;
    }
    if (outcome.blocked === 'references') {
      this.message = outcome.error || 'Prepare and approve missing references first.';
      this.error = false;
      this.close();
      return;
    }
    const skippedSuffix = outcome.skipped ? `, ${outcome.skipped} skipped` : '';
    const acceptedSuffix = outcome.accepted ? `, ${outcome.accepted} accepted` : '';
    if (outcome.state === 'cancelled') {
      this.message = `Cancelled after ${outcome.completed} of ${outcome.total} stills${skippedSuffix}${acceptedSuffix}. Earlier candidates were kept.`;
    } else if (outcome.state === 'stopped') {
      this.message = `Stopped after ${outcome.completed} of ${outcome.total} stills${skippedSuffix}${acceptedSuffix}. Earlier candidates were kept.`;
    } else {
      this.message = `Generated ${outcome.completed} of ${outcome.total} stills${skippedSuffix}${acceptedSuffix}.`;
    }
    this.error = false;
  }

  get recoveryLock() {
    return this._resolveRecoveryLock();
  }

  _resolveRecoveryLock() {
    const hostLock = typeof this.host?.stillBatchLock === 'function'
      ? this.host.stillBatchLock()
      : (this.host?.stillBatchLock?.run ? this.host.stillBatchLock : null);
    const lock = hostLock ?? this._localRecoveryLock;
    if (lock !== this._activeRecoveryLock) {
      this._unsubRecoveryLock?.();
      this._activeRecoveryLock = lock;
      this._unsubRecoveryLock = lock?.subscribe?.((busy) => this._syncRecoveryBusy(busy)) ?? null;
    }
    return lock;
  }

  _syncRecoveryBusy(busy) {
    const isPaused = this.host?.stillBatch?.()?.state === 'paused';
    const disabled = Boolean(busy);
    if (isPaused) {
      for (const btn of [
        this.retryButton,
        this.skipButton,
        this.cancelButton,
        this.dialogRetryButton,
        this.dialogSkipButton,
        this.dialogCancelButton,
      ]) {
        if (btn) btn.disabled = disabled;
      }
    }
  }

  async retry(button = null) {
    if (!this.host?.retryStillBatch) return;
    const lock = this._resolveRecoveryLock();
    const targetButton = button ?? (this.dialog?.open ? this.dialogRetryButton : this.retryButton);
    return runAsyncAction(
      {
        button: targetButton,
        busyLabel: 'Retrying…',
        lock,
        onBusyChange: (busy) => {
          if (!busy) this.render();
        },
      },
      async () => {
        this.message = '';
        this.error = false;
        this.missingSocket = null;
        this._lastDialogStatus = '';
        this.render();
        try {
          const outcome = await this.host.retryStillBatch();
          this._handleOutcome(outcome);
        } catch (err) {
          this.message = err?.message ?? String(err);
          this.error = true;
          this.missingSocket = missingSocketFromError(err);
          this._lastDialogStatus = '';
        }
      },
    );
  }

  async skip(button = null) {
    if (!this.host?.skipStillBatchItem) return;
    const lock = this._resolveRecoveryLock();
    const targetButton = button ?? (this.dialog?.open ? this.dialogSkipButton : this.skipButton);
    return runAsyncAction(
      {
        button: targetButton,
        busyLabel: 'Skipping…',
        lock,
        onBusyChange: (busy) => {
          if (!busy) this.render();
        },
      },
      async () => {
        this.message = '';
        this.error = false;
        this.missingSocket = null;
        this._lastDialogStatus = '';
        this.render();
        try {
          const outcome = await this.host.skipStillBatchItem();
          this._handleOutcome(outcome);
        } catch (err) {
          this.message = err?.message ?? String(err);
          this.error = true;
          this.missingSocket = missingSocketFromError(err);
          this._lastDialogStatus = '';
        }
      },
    );
  }

  cancel() {
    if (!this.host?.cancelStillBatch) return;
    if (this.host?.stillBatch?.()?.state === 'paused' && this._resolveRecoveryLock()?.busy) return;
    const outcome = this.host.cancelStillBatch();
    this._handleOutcome(outcome);
    this._lastDialogStatus = '';
    this.render();
  }

  async start() {
    if (!this.host?.startStillBatch || this.host.stillBatch?.()) return;
    if (this.editor?.promptDraftsReady?.() === false) {
      this.message = 'Finish or discard the unsaved prompt fields before generating stills.';
      this.error = true;
      this._lastDialogStatus = '';
      this.render();
      return;
    }
    const entries = this.entries();
    const chosen = this.effectiveSelection(entries);
    const items = entries.filter((entry) => chosen.has(entry.key));
    if (!items.length) {
      this.message = 'Select at least one eligible still to generate.';
      this.error = true;
      this._lastDialogStatus = '';
      this.render();
      return;
    }
    this.message = '';
    this.error = false;
    this.missingSocket = null;
    this._lastDialogStatus = '';
    this.render();
    try {
      const outcome = await this.host.startStillBatch(items, {autoAccept: this.autoAccept});
      this._handleOutcome(outcome);
    } catch (err) {
      this.message = err?.message ?? String(err);
      this.error = true;
      this.missingSocket = missingSocketFromError(err);
      this._lastDialogStatus = '';
    } finally {
      this.customSelection = false;
      this.selectedKeys = null;
      this.render();
    }
  }

  _watchOptions() {
    return {
      titleOf: (id) => this.host?.titleOf?.(id) ?? '',
      nodeTypeOf: (id) => this.host?.nodeTypeOf?.(id) ?? '',
    };
  }

  _syncWarnPill(pill, status) {
    if (!pill) return;
    const show = Boolean(status?.warn && status?.label);
    pill.hidden = !show;
    setText(pill, show ? status.label : '');
    pill.title = show ? (status.title || '') : '';
    pill.classList.toggle('is-reconnecting', status?.state === 'reconnecting');
    pill.classList.toggle('is-stalled', status?.state === 'stalled');
  }

  _shiftFocusIfUnavailable(target, willBeUnavailable, fallbacks) {
    if (!willBeUnavailable || !target || typeof document === 'undefined' || document.activeElement !== target) return;
    for (const candidate of fallbacks) {
      if (candidate && candidate !== target && !candidate.hidden && !candidate.disabled) {
        candidate.focus?.();
        return;
      }
    }
  }

  render() {
    const ctx = this.host?.referenceContext?.();
    if (ctx !== this.context) {
      this.context = ctx;
      this.message = '';
      this.error = false;
      this.customSelection = false;
      this.selectedKeys = null;
      this.close();
    }
    const hasStartFn = typeof this.host?.startStillBatch === 'function';
    const stillCapable = hasStillImageCapability(this.host)
      || hasActiveStillJob(this.host)
      || hasStillData(this.editor?.state);
    const available = hasStartFn && stillCapable;
    this.root.hidden = !available;
    if (!available && !this.dialog.open) return;

    const batch = this.host?.stillBatch?.() ?? null;
    const watch = batch ? (this.host?.watch?.() ?? null) : null;
    const status = batch ? watchStatus(watch) : {state: 'ok', warn: false, label: '', title: ''};
    const entries = this.entries();
    const missing = defaultMissingCount(entries);
    const readonly = Boolean(this.editor?.readOnly?.length);
    const hasBoxes = (this.editor?.state?.boxes?.length ?? 0) > 0;

    if (batch) {
      const isPaused = batch.state === 'paused';
      if (!isPaused) {
        this.message = '';
        this.error = false;
        this.missingSocket = null;
      }
      setIconLabel(
        this.button,
        isPaused
          ? `Stills paused ${batch.completed}/${batch.total}`
          : `Generating stills ${batch.completed}/${batch.total}…`,
      );
      this.button.disabled = false;
      this.button.title = isPaused
        ? 'Open paused batch still generation to retry, skip, or cancel'
        : 'Open batch still generation progress';
      const canCancel = typeof this.host?.cancelStillBatch === 'function';
      const recoveryBusy = Boolean(this._resolveRecoveryLock()?.busy);
      const isCancelling = !isPaused && Boolean(batch.cancelling);
      const stopHidden = isPaused;
      const stopDisabled = Boolean(batch.stop);
      const cancelHidden = !canCancel;
      const cancelDisabled = isPaused ? recoveryBusy : isCancelling;
      const retryHidden = !isPaused;
      const retryDisabled = recoveryBusy;
      const skipHidden = !isPaused;
      const skipDisabled = recoveryBusy;
      if (!cancelHidden && !cancelDisabled) {
        this.cancelButton.hidden = false;
        this.cancelButton.disabled = false;
      }
      if (!retryHidden) {
        this.retryButton.hidden = false;
        if (!retryDisabled) this.retryButton.disabled = false;
      }
      if (!skipHidden) {
        this.skipButton.hidden = false;
        if (!skipDisabled) this.skipButton.disabled = false;
      }
      if (!stopHidden && !stopDisabled) {
        this.stopButton.hidden = false;
        this.stopButton.disabled = false;
      }
      this._shiftFocusIfUnavailable(this.stopButton, stopHidden || stopDisabled, [
        !cancelHidden && !cancelDisabled && this.cancelButton,
        !retryHidden && !retryDisabled && this.retryButton,
        this.button,
        this.root,
      ]);
      this._shiftFocusIfUnavailable(this.cancelButton, cancelHidden || (!isPaused && cancelDisabled), [
        !stopHidden && !stopDisabled && this.stopButton,
        this.button,
        this.root,
      ]);
      this._shiftFocusIfUnavailable(this.retryButton, retryHidden, [
        !cancelHidden && !cancelDisabled && this.cancelButton,
        this.button,
        this.root,
      ]);
      this._shiftFocusIfUnavailable(this.skipButton, skipHidden, [
        !cancelHidden && !cancelDisabled && this.cancelButton,
        this.button,
        this.root,
      ]);
      this.stopButton.hidden = stopHidden;
      this.stopButton.disabled = stopDisabled;
      setText(this.stopButton, batch.stop && !isCancelling ? 'Stopping…' : 'Stop after current');
      this.retryButton.hidden = retryHidden;
      this.retryButton.disabled = retryDisabled;
      this.skipButton.hidden = skipHidden;
      this.skipButton.disabled = skipDisabled;
      this.cancelButton.hidden = cancelHidden;
      this.cancelButton.disabled = cancelDisabled;
      setText(this.cancelButton, isPaused ? 'Cancel' : (isCancelling ? 'Cancelling…' : 'Cancel now'));
      this.cancelButton.title = isPaused
        ? 'Cancel remaining stills in this batch'
        : isCancelling
          ? 'Cancelling the active still render…'
          : 'Interrupt the active still render and cancel the batch now';
      this._syncWarnPill(this.toolbarWarnEl, isPaused ? null : status);
      this.statusEl.hidden = false;
      const interruptErr = !isPaused ? cleanLine(batch.interruptError) : '';
      this.statusEl.classList.toggle('error', Boolean(interruptErr));
      setText(
        this.statusEl,
        stillBatchProgressText(batch, watch, {
          ...this._watchOptions(),
          includeError: isPaused || Boolean(interruptErr),
        }) || `Preparing ${batch.total} stills…`,
      );
    } else {
      const label = missing > 0 ? `Generate stills (${missing})` : 'Generate stills';
      setIconLabel(this.button, label);
      this.button.disabled = readonly || !hasBoxes;
      this.button.title = readonly
        ? 'Timeline is read-only.'
        : !hasBoxes
          ? 'Add clips to generate stills.'
          : missing > 0
            ? `Batch generate stills (${missing} missing across the Timeline)`
            : 'Batch generate stills across clips';
      for (const btn of [this.stopButton, this.retryButton, this.skipButton, this.cancelButton]) {
        this._shiftFocusIfUnavailable(btn, true, [this.button, this.root]);
      }
      this.stopButton.hidden = true;
      this.retryButton.hidden = true;
      this.skipButton.hidden = true;
      this.cancelButton.hidden = true;
      this._syncWarnPill(this.toolbarWarnEl, null);
      const note = this.message || '';
      this.statusEl.hidden = !note;
      this.statusEl.classList.toggle('error', Boolean(this.error && note));
      setText(this.statusEl, note);
    }

    if (this.dialog.open) this.renderDialog(entries, batch, watch);
  }

  renderDialog(
    entries = this.entries(),
    batch = this.host?.stillBatch?.() ?? null,
    watch = batch ? (this.host?.watch?.() ?? null) : null,
  ) {
    const readonly = Boolean(this.editor?.readOnly?.length);
    const busy = Boolean(batch);
    const isPaused = batch?.state === 'paused';
    const failedKey = isPaused ? (batch.failedItem?.key ?? null) : null;
    const kinds = [...this.kinds];
    const selectedIndex = this.editor?.selected ?? 0;
    const chosen = this.effectiveSelection(entries);
    if (!this.customSelection) this.selectedKeys = new Set(chosen);

    for (const [id, label] of SCOPES) {
      const count = selectBatchKeys(entries, {scope: id, kinds, selectedIndex}).size;
      const btn = this.scopeButtons[id];
      btn.setAttribute('aria-pressed', String(!this.customSelection && this.scope === id));
      btn.disabled = busy;
      setText(btn, `${label} (${count})`);
    }
    for (const [kind] of KINDS) {
      const input = this.kindInputs[kind];
      input.checked = this.kinds.has(kind);
      input.disabled = busy;
    }
    this.autoAcceptInput.checked = this.autoAccept;
    this.autoAcceptInput.disabled = busy || readonly;

    const rows = [];
    for (const entry of entries) {
      if (!this.kinds.has(entry.target.kind)) continue;
      const isFailedRow = Boolean(failedKey && entry.key === failedKey);
      const row = el('label', `h3csb-row${entry.eligible ? '' : ' disabled'}${isFailedRow ? ' is-failed' : ''}`);
      row.dataset.key = entry.key;
      const box = el('input');
      box.type = 'checkbox';
      box.checked = entry.eligible && chosen.has(entry.key);
      box.disabled = busy || readonly || !entry.eligible;
      box.setAttribute('aria-label', `Select ${entry.label}`);
      box.addEventListener('change', () => {
        const next = new Set(this.effectiveSelection(this.entries()));
        if (box.checked) next.add(entry.key);
        else next.delete(entry.key);
        this.selectedKeys = next;
        this.customSelection = true;
        this.renderDialog();
      });

      const main = el('span', 'h3csb-row-main');
      main.append(el('span', 'h3csb-row-title', entry.label));
      if (isFailedRow && batch.error) {
        main.append(el('span', 'h3csb-row-sub error', batch.error));
      } else {
        const detail = entry.ineligibleReason || entry.hint;
        if (detail) main.append(el('span', 'h3csb-row-sub', detail));
      }

      const badges = el('span', 'h3csb-badges');
      if (isFailedRow) {
        badges.append(el('span', 'h3csb-badge failed', 'Failed'));
      } else {
        if (entry.eligible && entry.promptSource !== 'none') {
          const promptBadge = {manual: 'Manual prompt', prepared: 'Prepared prompt', clip: 'Clip prompt'}[entry.promptSource];
          if (promptBadge) badges.append(el('span', 'h3csb-badge', promptBadge));
        }
        const badgeClass = entry.status === 'guide' || entry.status === 'endpoint'
          ? 'guide'
          : entry.status === 'candidate'
            ? 'candidate'
            : entry.status === 'missing'
              ? 'missing'
              : 'disabled';
        badges.append(el('span', `h3csb-badge ${badgeClass}`, entry.statusLabel));
      }

      row.append(box, main, badges);
      rows.push(row);
    }

    if (rows.length) this.listEl.replaceChildren(...rows);
    else this.listEl.replaceChildren(el('p', 'h3csb-empty', 'No stills match the selected frame types.'));

    this.progressWrap.hidden = !batch;
    if (batch) {
      const status = watchStatus(watch);
      this.progressEl.max = Math.max(1, batch.total);
      this.progressEl.value = stillBatchProgressValue(batch, watch);
      const progressCopy = stillBatchProgressText(batch, watch, this._watchOptions());
      setText(this.progressTextEl, progressCopy);
      if (progressCopy) {
        this.dialogAnnouncer?.announce(progressCopy, {politeness: 'polite', dedupe: true});
      }
      this._syncWarnPill(this.progressWarnEl, isPaused ? null : status);
      if (isPaused) {
        const failedLabel = batch.failedItem?.label ?? batch.current?.label ?? 'Still';
        const nextItem = batch.items?.[batch.index + 1];
        const skipCopy = nextItem ? `skip to ${nextItem.label}` : 'skip';
        const reason = cleanLine(batch.error) || 'generation failed';
        const alertCopy = `${failedLabel} failed: ${reason}. Retry this still, ${skipCopy}, or cancel.`;
        this.progressAlertEl.classList.remove('error');
        setText(this.progressAlertEl, alertCopy);
        this.progressAlertEl.hidden = false;
        if (alertCopy && alertCopy !== this._lastProgressAlert) {
          this._lastProgressAlert = alertCopy;
          this.dialogAnnouncer?.announce(alertCopy, {politeness: 'assertive'});
        }
      } else if (cleanLine(batch.interruptError)) {
        const alertCopy = cleanLine(batch.interruptError);
        this.progressAlertEl.classList.add('error');
        setText(this.progressAlertEl, alertCopy);
        this.progressAlertEl.hidden = false;
        if (alertCopy && alertCopy !== this._lastProgressAlert) {
          this._lastProgressAlert = alertCopy;
          this.dialogAnnouncer?.announce(alertCopy, {politeness: 'assertive'});
        }
      } else {
        this.progressAlertEl.classList.remove('error');
        this.progressAlertEl.hidden = true;
        setText(this.progressAlertEl, '');
        this._lastProgressAlert = '';
      }
    } else {
      this._syncWarnPill(this.progressWarnEl, null);
      this.progressAlertEl.classList.remove('error');
      this.progressAlertEl.hidden = true;
      setText(this.progressAlertEl, '');
      this._lastProgressAlert = '';
    }

    const lastOutcome = !batch ? this.host?.stillBatchOutcome?.() : null;
    const statusText = !batch ? (this.message || lastOutcome?.error || '') : (isPaused ? (this.message || '') : '');
    const isStatusError = Boolean(this.error || lastOutcome?.state === 'failed');
    const missingSocket = !batch ? (this.missingSocket || missingSocketFromError(statusText)) : null;
    const showSocketCallout = Boolean(statusText && missingSocket && typeof this.host?.revealOptionalSocket === 'function');
    if (this.socketCalloutEl) {
      this.socketCalloutEl.hidden = !showSocketCallout;
      if (showSocketCallout) {
        const copy = OPTIONAL_SOCKET_COPY[missingSocket] ?? OPTIONAL_SOCKET_COPY.still_image;
        setText(this.socketCalloutTextEl, statusText);
        setText(this.socketRevealButton, copy.revealLabel);
        this.socketRevealButton.title = copy.revealTooltip;
      }
    }
    this.dialogStatusEl.hidden = !statusText || showSocketCallout;
    this.dialogStatusEl.classList.toggle('error', isStatusError);
    setText(this.dialogStatusEl, showSocketCallout ? '' : statusText);
    const statusKey = statusText ? `${isStatusError ? 'err' : 'info'}:${statusText}` : '';
    if (statusText && statusKey !== this._lastDialogStatus) {
      this._lastDialogStatus = statusKey;
      this.dialogAnnouncer?.announce(statusText, {politeness: isStatusError ? 'assertive' : 'polite'});
    } else if (!statusText) {
      this._lastDialogStatus = '';
    }

    const warnings = batch ? batch.warnings : (lastOutcome?.warnings ?? []);
    this.warningsEl.hidden = !warnings.length;
    if (warnings.length) {
      this.warningsEl.replaceChildren(...warnings.map((w) => el('li', null, w)));
    } else {
      this.warningsEl.replaceChildren();
    }

    const count = chosen.size;
    const disabledCount = entries.filter((entry) => entry.disabledContinuousLast).length;
    if (batch) {
      const remaining = Math.max(0, batch.total - batch.completed - batch.skipped - (isPaused ? 1 : 0));
      const parts = [`${remaining} remaining`, `${batch.completed} done`];
      if (batch.skipped > 0) parts.push(`${batch.skipped} skipped`);
      setText(this.footNoteEl, parts.join(' · '));
    } else {
      setText(
        this.footNoteEl,
        `${count} selected` + (disabledCount ? ` · ${disabledCount} continuous Last disabled` : ''),
      );
    }
    const canCancel = typeof this.host?.cancelStillBatch === 'function';
    const recoveryBusy = Boolean(this._resolveRecoveryLock()?.busy);
    const isCancelling = !isPaused && Boolean(batch?.cancelling);
    const stopHidden = !busy || isPaused;
    const stopDisabled = Boolean(batch?.stop);
    const cancelHidden = !busy || !canCancel;
    const cancelDisabled = isPaused ? recoveryBusy : isCancelling;
    const skipHidden = !isPaused;
    const skipDisabled = recoveryBusy;
    const retryHidden = !isPaused;
    const retryDisabled = recoveryBusy;
    const runHidden = isPaused;
    const runDisabled = busy || readonly || count === 0;
    if (!cancelHidden && !cancelDisabled) {
      this.dialogCancelButton.hidden = false;
      this.dialogCancelButton.disabled = false;
    }
    if (!retryHidden) {
      this.dialogRetryButton.hidden = false;
      if (!retryDisabled) this.dialogRetryButton.disabled = false;
    }
    if (!skipHidden) {
      this.dialogSkipButton.hidden = false;
      if (!skipDisabled) this.dialogSkipButton.disabled = false;
    }
    if (!stopHidden && !stopDisabled) {
      this.dialogStopButton.hidden = false;
      this.dialogStopButton.disabled = false;
    }
    if (!runHidden && !runDisabled) {
      this.runButton.hidden = false;
      this.runButton.disabled = false;
    }
    this._shiftFocusIfUnavailable(this.dialogStopButton, stopHidden || stopDisabled, [
      !cancelHidden && !cancelDisabled && this.dialogCancelButton,
      !retryHidden && !retryDisabled && this.dialogRetryButton,
      !runHidden && !runDisabled && this.runButton,
      this.closeTopButton,
    ]);
    this._shiftFocusIfUnavailable(this.dialogCancelButton, cancelHidden || (!isPaused && cancelDisabled), [
      !stopHidden && !stopDisabled && this.dialogStopButton,
      !runHidden && !runDisabled && this.runButton,
      this.closeTopButton,
    ]);
    this._shiftFocusIfUnavailable(this.dialogRetryButton, retryHidden, [
      !cancelHidden && !cancelDisabled && this.dialogCancelButton,
      !runHidden && !runDisabled && this.runButton,
      this.closeTopButton,
    ]);
    this._shiftFocusIfUnavailable(this.dialogSkipButton, skipHidden, [
      !cancelHidden && !cancelDisabled && this.dialogCancelButton,
      !runHidden && !runDisabled && this.runButton,
      this.closeTopButton,
    ]);
    this._shiftFocusIfUnavailable(this.runButton, runHidden || runDisabled, [
      !cancelHidden && !cancelDisabled && this.dialogCancelButton,
      !stopHidden && !stopDisabled && this.dialogStopButton,
      this.closeTopButton,
    ]);
    this.dialogStopButton.hidden = stopHidden;
    this.dialogStopButton.disabled = stopDisabled;
    setText(this.dialogStopButton, batch?.stop && !isCancelling ? 'Stopping…' : 'Stop after current');
    this.dialogCancelButton.hidden = cancelHidden;
    this.dialogCancelButton.disabled = cancelDisabled;
    setText(this.dialogCancelButton, isPaused ? 'Cancel' : (isCancelling ? 'Cancelling…' : 'Cancel now'));
    this.dialogCancelButton.title = isPaused
      ? 'Cancel remaining stills in this batch'
      : isCancelling
        ? 'Cancelling the active still render…'
        : 'Interrupt the active still render and cancel the batch now';
    this.dialogSkipButton.hidden = skipHidden;
    this.dialogSkipButton.disabled = skipDisabled;
    this.dialogRetryButton.hidden = retryHidden;
    this.dialogRetryButton.disabled = retryDisabled;
    this.runButton.hidden = runHidden;
    this.runButton.disabled = runDisabled;
    setText(this.runButton, busy ? 'Generating…' : count === 1 ? 'Generate 1 still' : `Generate ${count} stills`);
  }

  destroy() {
    this._unsubRecoveryLock?.();
    this._unsubRecoveryLock = null;
    this._activeRecoveryLock = null;
    this.close();
    this.dialogAnnouncer?.destroy?.();
    this.dialog.remove();
  }
}
