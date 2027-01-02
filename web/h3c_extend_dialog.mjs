// Shared Generative Extend dialog & helpers across all Studio surfaces
// (Clip Inspector, Classic Timeline, Storyboard, Expanded Timeline, and Command Palette).
// Zero-dependency ES module safe in browsers and Node fake_dom tests.

import * as model from './h3c_timeline_model.mjs?v=8c63eb7e0297';
import * as tracks from './h3c_tracks.mjs?v=b260649e5924';
import {
  DEFAULT_HALO_TICKS,
  EXTEND_PRESETS,
  canGenerativeExtend,
  coalescePendingExtend,
  planGenerativeExtend,
  specFingerprint,
} from './h3c_generative_extend.mjs?v=af56843c07b1';
import { setText } from './h3c_dom.mjs?v=59dbfd6fe908';
import { icon } from './h3c_icons.mjs?v=614983894ecd';
import { openAccessibleModalDialog } from './h3c_focus_trap.mjs?v=b350e23a78be';
import { ensureThemeStyle } from './h3c_theme.mjs?v=51de5e61ad5a';

export const STYLE_ID = 'h3c-extend-dialog-style';

export const EXTEND_HEAD_TOOLTIP = 'Generate new frames before the start of this clip.';
export const EXTEND_TAIL_TOOLTIP = 'Generate new frames after the end of this clip.';

const CSS = `
.h3c-dialog.h3ce-extend-dialog[open] {
  width: min(460px, calc(100vw - 24px));
  max-width: 460px;
}
.h3ce-extend-dialog .h3ce-head-title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.h3ce-extend-dialog .h3ce-head-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--h3c-accent-text, #9fc2ff);
  flex-shrink: 0;
}
.h3ce-extend-dialog .h3ce-head-icon svg {
  width: 17px;
  height: 17px;
}
.h3ce-extend-dialog .h3c-dialog-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.h3ce-extend-seg {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 4px;
  padding: 3px;
  border-radius: var(--h3c-control-radius, 6px);
  background: var(--h3c-surface-recessed, #10131a);
  border: 1px solid var(--h3c-border, #2e3440);
}
.h3ce-extend-seg-btn {
  min-height: max(30px, var(--h3c-target-min, 24px));
  padding: 5px 10px;
  border-radius: 5px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--h3c-text-muted, #aab1bd);
  font: 600 12px/1.2 system-ui, sans-serif;
  cursor: pointer;
  transition: background-color 120ms ease, border-color 120ms ease, color 120ms ease;
}
.h3ce-extend-seg-btn:hover:not(:disabled) {
  color: var(--h3c-text-strong, #eef2f8);
  background: var(--h3c-surface-hover, rgba(255, 255, 255, 0.06));
}
.h3ce-extend-seg-btn.is-active {
  background: var(--h3c-surface-elevated, #252b37);
  border-color: var(--h3c-border-control, #434b5c);
  color: var(--h3c-text-strong, #f0f4fa);
}
.h3ce-extend-seg-btn:disabled {
  opacity: 0.45;
  cursor: default;
}
.h3ce-extend-note {
  font-size: 12px;
  line-height: 1.45;
  color: var(--h3c-text-muted, #aab1bd);
  padding: 7px 10px;
  border-radius: var(--h3c-control-radius, 6px);
  background: var(--h3c-surface-recessed, #10131a);
  border: 1px solid var(--h3c-border-subtle, #282e3a);
}
.h3ce-extend-section {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.h3ce-extend-label {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--h3c-text-muted, #aab1bd);
}
.h3ce-extend-presets {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
}
.h3ce-extend-preset {
  min-height: max(30px, var(--h3c-target-min, 24px));
  padding: 4px 6px;
  border-radius: var(--h3c-control-radius, 6px);
  border: 1px solid var(--h3c-border-control, #3c4352);
  background: var(--h3c-surface-recessed, #10131a);
  color: var(--h3c-text, #dfe3ea);
  font: 500 11.5px/1.2 system-ui, sans-serif;
  font-variant-numeric: tabular-nums;
  cursor: pointer;
  white-space: nowrap;
}
.h3ce-extend-preset:hover:not(:disabled) {
  border-color: var(--h3c-border-strong, #556078);
  color: var(--h3c-text-strong, #f0f4fa);
}
.h3ce-extend-preset.is-active {
  background: var(--h3b-pressed, rgba(37, 99, 235, 0.22));
  border-color: var(--h3c-accent, #5a8ef7);
  color: var(--h3c-accent-text, #c2d7ff);
  font-weight: 600;
}
.h3ce-extend-preset:disabled {
  opacity: 0.45;
  cursor: default;
}
.h3ce-extend-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}
.h3ce-extend-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 12px;
  color: var(--h3c-text-muted, #aab1bd);
}
.h3ce-extend-field input[type="number"],
.h3ce-extend-field select {
  width: 100%;
  box-sizing: border-box;
  min-height: 32px;
  padding: 5px 8px;
  border-radius: var(--h3c-control-radius, 6px);
  border: 1px solid var(--h3c-border-control, #3c4352);
  background: var(--h3c-surface-recessed, #10131a);
  color: var(--h3c-text-strong, #eef2f8);
  font: 500 12px/1.25 system-ui, sans-serif;
  font-variant-numeric: tabular-nums;
}
.h3ce-extend-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  color: var(--h3c-text, #dfe3ea);
}
.h3ce-extend-row select {
  min-height: 30px;
  padding: 4px 8px;
  border-radius: var(--h3c-control-radius, 6px);
  border: 1px solid var(--h3c-border-control, #3c4352);
  background: var(--h3c-surface-recessed, #10131a);
  color: var(--h3c-text-strong, #eef2f8);
  font: 500 12px/1.25 system-ui, sans-serif;
}
.h3ce-extend-prompt {
  width: 100%;
  min-height: 54px;
  padding: 7px 9px;
  border-radius: var(--h3c-control-radius, 6px);
  border: 1px solid var(--h3c-border-control, #3c4352);
  background: var(--h3c-surface-recessed, #10131a);
  color: var(--h3c-text-strong, #eef2f8);
  font: 12.5px/1.4 system-ui, sans-serif;
  resize: vertical;
  box-sizing: border-box;
}
.h3ce-extend-check {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: var(--h3c-text, #dfe3ea);
  cursor: pointer;
}
.h3ce-extend-check input[type="checkbox"] {
  width: 15px;
  height: 15px;
  margin: 0;
  accent-color: var(--h3c-accent, #3b82f6);
}
.h3ce-extend-summary {
  font-size: 11.5px;
  color: var(--h3c-success-text, #8ce0b0);
  font-variant-numeric: tabular-nums;
}
.h3ce-extend-error {
  font-size: 12px;
  color: var(--h3c-danger-text, #ffb4b4);
  padding: 6px 9px;
  border-radius: var(--h3c-control-radius, 6px);
  border: 1px solid var(--h3c-danger-surface-border, rgba(214, 82, 82, 0.45));
  background: var(--h3c-danger-surface, rgba(214, 82, 82, 0.16));
}
.h3ce-extend-dialog button:focus-visible,
.h3ce-extend-dialog input:focus-visible,
.h3ce-extend-dialog select:focus-visible,
.h3ce-extend-dialog textarea:focus-visible {
  outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color, #8fbcff);
  outline-offset: var(--h3c-focus-offset, 2px);
}
`;

let nextDialogId = 0;
let activeModalClose = null;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function ensureExtendDialogStyle() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head) return;
  if (document.getElementById?.(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

export function closeExtendDialog({ restoreFocus = false, reason = 'programmatic' } = {}) {
  if (!activeModalClose) return false;
  const closeFn = activeModalClose;
  activeModalClose = null;
  closeFn({ restoreFocus, reason });
  return true;
}

/**
 * Plain-language tooltip for +Head / +Tail buttons and menu items across all Studio surfaces.
 */
export function formatExtendButtonTooltip(direction, elig, { readOnly = false, trackLocked = false, trackLockedMessage = '', isRendered = true } = {}) {
  if (readOnly) return 'Timeline is read-only — extend is disabled.';
  if (trackLocked) return trackLockedMessage || 'Track is locked — unlock the track to extend this clip.';
  if (!isRendered) return 'Render this clip before extending it.';
  if (!elig?.allowed) return elig?.reason || 'Cannot extend this clip.';
  if (!elig.canGenerate) return elig.reason;
  if (direction === 'head') {
    return elig.handleFrames > 0
      ? `Reveal ${elig.handleFrames}f trimmed start handle or generate new frames before the start of this clip.`
      : EXTEND_HEAD_TOOLTIP;
  }
  return elig.handleFrames > 0
    ? `Reveal ${elig.handleFrames}f trimmed end handle or generate new frames after the end of this clip.`
    : EXTEND_TAIL_TOOLTIP;
}

/**
 * Formats pending generative_extend state into a consistent badge descriptor across all surfaces.
 * Returns null when the clip has no pending extension or has finished rendering (`status === 'done'`).
 */
export function formatPendingExtendBadge(clip, statusName) {
  const ge = clip?.generative_extend;
  if (!ge || typeof ge !== 'object' || statusName === 'done') return null;
  const direction = ge.direction === 'head' ? 'head' : 'tail';
  const dirLabel = direction === 'head' ? 'Head' : 'Tail';
  const addedFrames = Number.isInteger(ge.generated_new_frames) ? ge.generated_new_frames : 0;
  const label = `Extend ${dirLabel} +${addedFrames}f`;
  return {
    direction,
    dirLabel,
    addedFrames,
    label,
    ariaLabel(clipNumber) {
      return `${label} — review or render Clip ${clipNumber}`;
    },
    title({ readOnly = false, trackLocked = false, trackLockedMessage = '' } = {}) {
      if (readOnly) return `${label} pending (read-only timeline)`;
      if (trackLocked) return trackLockedMessage || `${label} pending (locked track)`;
      return `${label} pending. Click to review or render.`;
    },
  };
}

/**
 * Populates a dialog or anchored popover container with the shared Generative Extend controls.
 * Used by both `openExtendDialog` (modal) and `ExpandedTimeline._openExtendPopover` (anchored popover).
 */
export function populateExtendDialog({
  editor,
  idx,
  initialDirection = 'tail',
  initialDeltaFrames = null,
  bodyTarget,
  footerTarget = null,
  onClose = () => {},
  onDirectionChange = null,
  onBusyChange = null,
  compact = false,
}) {
  const state = editor?.state;
  const clip = state?.boxes?.[idx];
  if (!clip) return null;

  const clipId = clip.id;
  const ctxFrames = editor.host?.context?.() ?? 39;
  const resolvePendingGe = (curClip) => {
    const ge = curClip?.generative_extend;
    if (!ge || typeof ge !== 'object') return null;
    const st = editor.statusOf?.(curClip);
    if (st?.status === 'done') return null;
    const fp = specFingerprint(ge);
    if (fp !== null && st?.generative_extend_done === fp) return null;
    return ge;
  };

  const headInit = canGenerativeExtend(state, idx, 'head', { contextFrames: ctxFrames });
  const tailInit = canGenerativeExtend(state, idx, 'tail', { contextFrames: ctxFrames });
  const existingGe = resolvePendingGe(clip);
  let direction = existingGe
    ? (existingGe.direction === 'head' ? 'head' : 'tail')
    : (initialDirection === 'head'
      ? (headInit.allowed ? 'head' : (tailInit.allowed ? 'tail' : 'head'))
      : (tailInit.allowed ? 'tail' : (headInit.allowed ? 'head' : 'tail')));
  onDirectionChange?.(direction);

  const initElig = direction === 'head' ? headInit : tailInit;
  let deltaFrames = Number.isInteger(initialDeltaFrames) && initialDeltaFrames > 0
    ? initialDeltaFrames
    : (Number.isInteger(existingGe?.generated_new_frames) && existingGe.generated_new_frames > 0
      ? existingGe.generated_new_frames
      : (initElig.canGenerate ? 34 : Math.max(1, initElig.handleFrames)));
  if (!existingGe && initElig.maxDeltaFrames > 0) deltaFrames = Math.min(deltaFrames, initElig.maxDeltaFrames);
  let snapMode = existingGe?.snap_mode === 'exact' ? 'exact' : 'grid';
  let extendPrompt = typeof existingGe?.prompt === 'string' ? existingGe.prompt : '';
  let carryAudio = existingGe?.carry_audio !== undefined ? Boolean(existingGe.carry_audio) : true;
  let audioContinuation = existingGe?.audio_continuation === 'guide'
    ? 'guide'
    : (state.audio_continuation === 'guide' ? 'guide' : 'freeze');
  let ripple = true;
  let busy = false;
  let errorMsg = '';

  const resolveClip = () => {
    const curState = editor?.state;
    const curIdx = curState?.boxes?.findIndex?.((b) => b.id === clipId) ?? -1;
    return { curState, curIdx, curClip: curIdx >= 0 ? curState.boxes[curIdx] : null };
  };

  const clsPrefix = compact ? 'h3cet' : 'h3ce';

  const seg = el('div', `${clsPrefix}-extend-seg`);
  seg.setAttribute('role', 'group');
  seg.setAttribute('aria-label', 'Extend direction');
  const headDirBtn = el('button', `${clsPrefix}-extend-seg-btn`, '+Head (Pre-extend)');
  headDirBtn.type = 'button';
  headDirBtn.dataset.extendDir = 'head';
  const tailDirBtn = el('button', `${clsPrefix}-extend-seg-btn`, '+Tail (Extend end)');
  tailDirBtn.type = 'button';
  tailDirBtn.dataset.extendDir = 'tail';
  seg.append(headDirBtn, tailDirBtn);

  const noteEl = el('div', `${clsPrefix}-extend-note`);
  noteEl.dataset.extendNote = clipId;

  const presetsRow = el('div', `${clsPrefix}-extend-presets`);
  presetsRow.setAttribute('role', 'group');
  presetsRow.setAttribute('aria-label', 'H3 Grid Presets');
  const presetBtns = [];
  for (const frames of EXTEND_PRESETS) {
    const pb = el('button', `${clsPrefix}-extend-preset`, `+${frames}f (${model.seconds(frames)}s)`);
    pb.type = 'button';
    pb.dataset.extendPreset = String(frames);
    pb.addEventListener('click', () => {
      deltaFrames = frames;
      errorMsg = '';
      syncUi();
    });
    presetBtns.push({ btn: pb, frames });
    presetsRow.append(pb);
  }

  const presetsSection = compact ? presetsRow : (() => {
    const wrap = el('div', 'h3ce-extend-section');
    wrap.append(el('span', 'h3ce-extend-label', 'H3 Grid Presets'), presetsRow);
    return wrap;
  })();

  const customRow = el('label', compact ? 'h3cet-extend-row' : 'h3ce-extend-field');
  customRow.append(el('span', null, 'Frames to add'));
  const framesInput = el('input');
  framesInput.type = 'number';
  framesInput.min = '1';
  framesInput.step = '1';
  framesInput.inputMode = 'numeric';
  framesInput.dataset.extendFrames = clipId;
  framesInput.setAttribute('aria-label', 'Frames to add');
  framesInput.addEventListener('input', () => {
    const raw = String(framesInput.value ?? '').trim();
    const parsed = /^\d+$/.test(raw) ? Number.parseInt(raw, 10) : NaN;
    if (Number.isInteger(parsed) && parsed >= 1) {
      deltaFrames = parsed;
      errorMsg = '';
    } else {
      deltaFrames = null;
      errorMsg = '';
    }
    syncUi();
  });
  customRow.append(framesInput);

  const snapRow = el('label', compact ? 'h3cet-extend-row' : 'h3ce-extend-field');
  snapRow.append(el('span', null, 'Snap mode'));
  const snapSel = el('select');
  snapSel.dataset.extendSnap = clipId;
  snapSel.setAttribute('aria-label', 'Snap mode');
  for (const [val, lbl] of [['grid', 'H3 Grid (17f steps)'], ['exact', 'Exact frame count']]) {
    const opt = el('option', null, lbl);
    opt.value = val;
    snapSel.append(opt);
  }
  snapSel.addEventListener('change', () => {
    snapMode = snapSel.value === 'exact' ? 'exact' : 'grid';
    errorMsg = '';
    syncUi();
  });
  snapRow.append(snapSel);

  const paramsContainer = compact ? null : (() => {
    const grid = el('div', 'h3ce-extend-grid');
    grid.append(customRow, snapRow);
    return grid;
  })();

  const promptWrap = el('div', compact ? '' : 'h3ce-extend-section');
  if (!compact) {
    promptWrap.append(el('span', 'h3ce-extend-label', 'Prompt guidance (optional)'));
  }
  const promptInput = el('textarea', `${clsPrefix}-extend-prompt`);
  promptInput.dataset.extendPrompt = clipId;
  promptInput.placeholder = 'Optional prompt guidance for extended motion…';
  promptInput.setAttribute('aria-label', 'Prompt guidance (optional)');
  promptInput.value = extendPrompt;
  promptInput.addEventListener('input', () => {
    extendPrompt = promptInput.value;
  });
  promptWrap.append(promptInput);

  const audioCheckRow = el('label', compact ? 'h3cet-pop-check' : 'h3ce-extend-check');
  const carryAudioIn = el('input');
  carryAudioIn.type = 'checkbox';
  carryAudioIn.dataset.extendCarryAudio = clipId;
  carryAudioIn.setAttribute('aria-label', 'Carry audio across extension');
  carryAudioIn.addEventListener('change', () => {
    carryAudio = Boolean(carryAudioIn.checked);
    syncUi();
  });
  audioCheckRow.append(carryAudioIn, el('span', null, 'Carry audio'));

  const audioModeRow = el('label', `${clsPrefix}-extend-row`);
  audioModeRow.append(el('span', null, 'Audio continuation'));
  const audioModeSel = el('select');
  audioModeSel.dataset.extendAudioMode = clipId;
  audioModeSel.setAttribute('aria-label', 'Audio continuation mode');
  for (const [val, lbl] of [['freeze', 'Freeze (anchor existing audio)'], ['guide', 'Guide (soft continuation)']]) {
    const opt = el('option', null, lbl);
    opt.value = val;
    audioModeSel.append(opt);
  }
  audioModeSel.addEventListener('change', () => {
    audioContinuation = audioModeSel.value === 'guide' ? 'guide' : 'freeze';
    syncUi();
  });
  audioModeRow.append(audioModeSel);

  const rippleRow = el('label', compact ? 'h3cet-pop-check' : 'h3ce-extend-check');
  const rippleIn = el('input');
  rippleIn.type = 'checkbox';
  rippleIn.dataset.extendRipple = clipId;
  rippleIn.setAttribute('aria-label', 'Ripple following clips on track');
  rippleIn.checked = ripple;
  rippleIn.addEventListener('change', () => {
    ripple = Boolean(rippleIn.checked);
    errorMsg = '';
    syncUi();
  });
  rippleRow.append(rippleIn, el('span', null, 'Ripple following clips on track'));

  const summaryEl = el('div', `${clsPrefix}-extend-summary`);
  summaryEl.dataset.extendSummary = clipId;

  const errorEl = el('div', `${clsPrefix}-extend-error`);
  errorEl.dataset.extendError = clipId;
  errorEl.setAttribute('role', 'alert');
  errorEl.hidden = true;

  const btnCls = compact ? 'h3cet-btn' : 'h3c-btn';
  const primaryBtnCls = compact ? 'h3cet-btn is-primary' : 'h3c-btn h3c-btn-primary';

  const cancelBtn = el('button', btnCls, 'Cancel');
  cancelBtn.type = 'button';
  cancelBtn.addEventListener('click', () => {
    if (busy) return;
    onClose({ restoreFocus: true, reason: 'cancel' });
  });

  const extendBtn = el('button', btnCls, 'Extend');
  extendBtn.type = 'button';
  extendBtn.dataset.extendConfirm = clipId;

  const extendRenderBtn = el('button', primaryBtnCls, 'Extend & Render');
  extendRenderBtn.type = 'button';
  extendRenderBtn.dataset.extendAndRender = clipId;

  const foot = footerTarget ?? el('div', 'h3cet-extend-foot');
  foot.append(cancelBtn, extendBtn, extendRenderBtn);

  headDirBtn.addEventListener('click', () => {
    if (headDirBtn.disabled) return;
    direction = 'head';
    onDirectionChange?.('head');
    errorMsg = '';
    syncUi();
  });
  tailDirBtn.addEventListener('click', () => {
    if (tailDirBtn.disabled) return;
    direction = 'tail';
    onDirectionChange?.('tail');
    errorMsg = '';
    syncUi();
  });

  const reportPostCloseRenderError = (err) => {
    const msg = err?.message || 'Could not queue render.';
    editor.host?.showToast?.(msg);
    editor.setStatus?.({ ok: false, error: msg });
  };

  const queueClipRender = async (curIdx, curClipId) => {
    const attached = Boolean(editor.host?.isManaged?.() && typeof editor.host?.renderProjectClip === 'function');
    if (attached) {
      await editor.host.renderProjectClip(curClipId);
    } else {
      if (editor.selected !== curIdx) editor.select?.(curIdx);
      await editor.queueSelected?.();
    }
  };

  const runRenderPending = async () => {
    if (busy) return;
    const { curState, curIdx, curClip } = resolveClip();
    if (curIdx < 0 || !curClip) {
      onClose({ restoreFocus: false, reason: 'missing' });
      return;
    }
    if (tracks.isBoxOnLockedTrack(curState, curClip)) {
      errorMsg = tracks.trackLockedMessage(curState, curClip.track);
      syncUi();
      return;
    }
    if (editor.promptDraftsReady?.() === false) {
      errorMsg = 'Finish editing prompt drafts before rendering.';
      syncUi();
      return;
    }
    onClose({ restoreFocus: false, reason: 'extend-render' });
    try {
      await queueClipRender(curIdx, curClip.id);
    } catch (err) {
      reportPostCloseRenderError(err);
    }
  };

  const runExtend = async ({ andRender = false } = {}) => {
    if (busy) return;
    const { curState, curIdx, curClip } = resolveClip();
    if (curIdx < 0 || !curClip) {
      onClose({ restoreFocus: false, reason: 'missing' });
      return;
    }
    if (resolvePendingGe(curClip)) {
      if (andRender) await runRenderPending();
      return;
    }
    if (tracks.isBoxOnLockedTrack(curState, curClip)) {
      errorMsg = tracks.trackLockedMessage(curState, curClip.track);
      syncUi();
      return;
    }
    busy = true;
    errorMsg = '';
    syncUi();
    let result = null;
    try {
      result = await editor.extendClip(curIdx, {
        direction,
        deltaFrames,
        snapMode,
        contextFrames: editor.host?.context?.() ?? 39,
        ripple,
        carryAudio,
        audioContinuation,
        extendPrompt: extendPrompt.trim(),
        andRender: compact ? andRender : false,
      });
    } catch (err) {
      busy = false;
      errorMsg = err?.message || 'Could not extend clip.';
      syncUi();
      return;
    }
    if (!result || result.ok === false) {
      busy = false;
      errorMsg = result?.error || 'Could not extend clip.';
      syncUi();
      return;
    }
    busy = false;
    onBusyChange?.(false);
    onClose({ restoreFocus: !andRender, reason: andRender ? 'extend-render' : 'extend' });
    if (!compact && andRender && result.plan?.needs_generation !== false) {
      try {
        await queueClipRender(curIdx, curClip.id);
      } catch (err) {
        reportPostCloseRenderError(err);
      }
    }
  };

  extendBtn.addEventListener('click', () => { void runExtend({ andRender: false }); });
  extendRenderBtn.addEventListener('click', () => { void runExtend({ andRender: true }); });

  const syncUi = () => {
    const { curState, curIdx, curClip } = resolveClip();
    if (!curClip) {
      onClose({ restoreFocus: false, reason: 'missing' });
      return;
    }
    onBusyChange?.(busy);
    cancelBtn.disabled = busy;

    const trackLocked = tracks.isBoxOnLockedTrack(curState, curClip);
    const trackLockedMsg = trackLocked ? tracks.trackLockedMessage(curState, curClip.track) : '';
    const pendingGe = resolvePendingGe(curClip);
    if (pendingGe) {
      const pendingDir = pendingGe.direction === 'head' ? 'head' : 'tail';
      const pendingDirLabel = pendingDir === 'head' ? 'Head' : 'Tail';
      const pendingFrames = Number.isInteger(pendingGe.generated_new_frames) ? pendingGe.generated_new_frames : 0;
      const prevFrames = Number.isInteger(pendingGe.previous_rendered_frames) ? pendingGe.previous_rendered_frames : null;
      direction = pendingDir;

      headDirBtn.disabled = true;
      headDirBtn.title = 'Render or undo the pending extend before changing direction.';
      headDirBtn.classList.toggle('is-active', pendingDir === 'head');
      headDirBtn.setAttribute('aria-pressed', String(pendingDir === 'head'));

      tailDirBtn.disabled = true;
      tailDirBtn.title = 'Render or undo the pending extend before changing direction.';
      tailDirBtn.classList.toggle('is-active', pendingDir === 'tail');
      tailDirBtn.setAttribute('aria-pressed', String(pendingDir === 'tail'));

      setText(
        noteEl,
        prevFrames
          ? `Pending ${pendingDirLabel.toLowerCase()} extend (+${pendingFrames}f from ${prevFrames}f rendered take) is staged. Render this pending extend or undo it before extending again.`
          : `Pending ${pendingDirLabel.toLowerCase()} extend (+${pendingFrames}f) is staged. Render this pending extend or undo it before extending again.`,
      );

      if (String(framesInput.value) !== String(pendingFrames)) framesInput.value = String(pendingFrames);
      framesInput.disabled = true;
      for (const { btn, frames } of presetBtns) {
        btn.disabled = true;
        btn.classList.toggle('is-active', pendingFrames === frames);
      }
      snapSel.value = pendingGe.snap_mode === 'exact' ? 'exact' : 'grid';
      snapSel.disabled = true;
      carryAudioIn.checked = pendingGe.carry_audio !== undefined ? Boolean(pendingGe.carry_audio) : true;
      carryAudioIn.disabled = true;
      audioModeSel.value = pendingGe.audio_continuation === 'guide' ? 'guide' : 'freeze';
      audioModeSel.disabled = true;
      promptInput.value = typeof pendingGe.prompt === 'string' ? pendingGe.prompt : '';
      promptInput.disabled = true;
      rippleRow.hidden = !tracks.enabled(curState);
      rippleIn.disabled = true;

      const curTotalFrames = Number.isFinite(Number(curClip.frames)) ? Math.round(Number(curClip.frames)) : pendingFrames;
      setText(
        summaryEl,
        `Staged: Extend ${pendingDirLabel} +${pendingFrames}f → ${curTotalFrames}f (${model.seconds(curTotalFrames)}s) · Ready to render`,
      );
      const shownErr = errorMsg || trackLockedMsg;
      errorEl.hidden = !shownErr;
      setText(errorEl, shownErr);

      extendBtn.hidden = true;
      extendBtn.disabled = true;
      extendRenderBtn.hidden = false;
      extendRenderBtn.disabled = busy || trackLocked;
      setText(extendRenderBtn, `Render pending (+${pendingFrames}f)`);
      return;
    }

    const curCtx = editor.host?.context?.() ?? 39;
    const curHead = canGenerativeExtend(curState, curIdx, 'head', { contextFrames: curCtx });
    const curTail = canGenerativeExtend(curState, curIdx, 'tail', { contextFrames: curCtx });
    const curElig = direction === 'head' ? curHead : curTail;

    headDirBtn.disabled = busy || trackLocked || !curHead.allowed;
    headDirBtn.title = trackLocked ? trackLockedMsg : (curHead.allowed ? EXTEND_HEAD_TOOLTIP : curHead.reason);
    headDirBtn.classList.toggle('is-active', direction === 'head');
    headDirBtn.setAttribute('aria-pressed', String(direction === 'head'));

    tailDirBtn.disabled = busy || trackLocked || !curTail.allowed;
    tailDirBtn.title = trackLocked ? trackLockedMsg : (curTail.allowed ? EXTEND_TAIL_TOOLTIP : curTail.reason);
    tailDirBtn.classList.toggle('is-active', direction === 'tail');
    tailDirBtn.setAttribute('aria-pressed', String(direction === 'tail'));

    if (!curElig.allowed) {
      setText(noteEl, curElig.reason);
    } else if (direction === 'head') {
      setText(
        noteEl,
        curElig.canGenerate
          ? (curElig.handleFrames > 0
            ? `Existing trimmed start handle (${curElig.handleFrames}f) reveals first; extra frames generate before the start of this clip and shift clip edits & memory anchors.`
            : 'Generates new frames before the start of this clip on the H3 frame grid and shifts clip edits & memory anchors.')
          : curElig.reason,
      );
    } else {
      setText(
        noteEl,
        curElig.canGenerate
          ? (curElig.handleFrames > 0
            ? `Existing trimmed end handle (${curElig.handleFrames}f) reveals first; extra frames continue smoothly after the end of this clip.`
            : 'Generates new frames continuing smoothly after the end of this clip on the H3 frame grid.')
          : curElig.reason,
      );
    }

    const maxAllowed = Math.max(1, curElig.maxDeltaFrames || 1);
    framesInput.max = String(maxAllowed);
    if (deltaFrames !== null && String(framesInput.value) !== String(deltaFrames)) {
      framesInput.value = String(deltaFrames);
    }
    framesInput.disabled = busy || trackLocked || !curElig.allowed;

    for (const { btn, frames } of presetBtns) {
      const fits = curElig.allowed && frames <= curElig.maxDeltaFrames;
      btn.disabled = busy || trackLocked || !fits;
      btn.classList.toggle('is-active', deltaFrames === frames);
    }

    snapSel.value = snapMode;
    snapSel.disabled = busy || trackLocked || !curElig.canGenerate;
    carryAudioIn.checked = carryAudio;
    carryAudioIn.disabled = busy || trackLocked || !curElig.canGenerate;
    audioModeSel.value = audioContinuation;
    audioModeSel.disabled = busy || trackLocked || !curElig.canGenerate || !carryAudio;
    promptInput.disabled = busy || trackLocked || !curElig.canGenerate;
    rippleRow.hidden = !tracks.enabled(curState);
    rippleIn.disabled = busy || trackLocked;

    let previewPlan = null;
    let planErr = '';
    if (!trackLocked && curElig.allowed && Number.isInteger(deltaFrames) && deltaFrames >= 1) {
      try {
        const rendered = model.renderedFrames(curState, curIdx);
        const trimIn = Number.isInteger(curClip.trim_in) && curClip.trim_in > 0 ? curClip.trim_in : 0;
        const trimOut = Number.isInteger(curClip.trim_out) ? Math.min(rendered, curClip.trim_out) : null;
        const renderedExtendDone = editor.statusOf?.(curClip)?.generative_extend_done ?? null;
        const maxFrames = model.maxFrames(curState);
        const audioFeather = Number.isInteger(curState?.audio_feather) ? curState.audio_feather : 0;
        const trimmedPrompt = extendPrompt.trim();
        previewPlan = planGenerativeExtend({
          renderedFrames: rendered,
          direction,
          deltaFrames,
          trimIn,
          trimOut,
          fresh: curElig.fresh,
          contextFrames: curCtx,
          timelineContextFrames: curCtx,
          snapMode,
          maxFrames,
          carryAudio,
          audioContinuation,
          audioFeather,
          haloTicks: DEFAULT_HALO_TICKS,
          imported: curElig.imported,
          hasFreeze: curElig.hasFreeze,
          rawBoxFrames: Number.isFinite(Number(curClip.frames)) ? Math.round(Number(curClip.frames)) : rendered,
          prompt: trimmedPrompt,
        });
        const existingSpec = curClip.generative_extend;
        const existingFp = specFingerprint(existingSpec);
        const hasPending = existingFp !== null && existingFp !== renderedExtendDone;
        if (previewPlan.needs_generation && hasPending) {
          const coalesced = coalescePendingExtend(existingSpec, {
            boxId: curClip.id,
            rendered,
            trimIn,
            rawTrimOut: trimOut,
            fresh: curElig.fresh,
            direction,
            deltaFrames,
            snapMode,
            effCtx: curCtx,
            tlCtx: curCtx,
            maxFrames,
            effCarryAudio: carryAudio,
            effAudioCont: audioContinuation,
            effAudioFeather: audioFeather,
            haloTicks: DEFAULT_HALO_TICKS,
            extendPrompt: trimmedPrompt,
            seed: null,
          });
          previewPlan = { ...coalesced.plan, coalesced: true };
        }
        const visibleAfter = curElig.hasFreeze
          ? previewPlan.visible_frames_after
          : model.retimedFrames(previewPlan.visible_frames_after, model.clipSpeed(curClip));
        previewPlan = { ...previewPlan, visible_frames_after: visibleAfter };
      } catch (err) {
        planErr = err?.message || 'Invalid extend parameters.';
      }
    }

    if (previewPlan) {
      if (!previewPlan.needs_generation) {
        setText(
          summaryEl,
          `Handle reveal only: +${previewPlan.revealed_handle_frames}f (${model.seconds(previewPlan.visible_frames_after)}s total) · No GPU render needed`,
        );
      } else {
        const revealPart = previewPlan.revealed_handle_frames > 0
          ? `reveal ${previewPlan.revealed_handle_frames}f + `
          : '';
        const coalescePart = previewPlan.coalesced
          ? ` · coalesced from ${previewPlan.previous_rendered_frames}f`
          : '';
        setText(
          summaryEl,
          `${revealPart}generate +${previewPlan.generated_new_frames}f → ${previewPlan.new_box_frames}f (${model.seconds(previewPlan.visible_frames_after)}s visible)${coalescePart}`,
        );
      }
    } else {
      setText(summaryEl, '');
    }

    const shownErr = errorMsg || trackLockedMsg || planErr;
    errorEl.hidden = !shownErr;
    setText(errorEl, shownErr);

    const canSubmit = !busy && !trackLocked && Boolean(previewPlan) && !planErr;
    extendBtn.hidden = false;
    extendBtn.disabled = !canSubmit;
    setText(extendBtn, previewPlan && !previewPlan.needs_generation ? 'Reveal Handle' : 'Extend');
    const needsGen = Boolean(previewPlan?.needs_generation);
    extendRenderBtn.hidden = !needsGen;
    extendRenderBtn.disabled = !canSubmit || !needsGen;
    setText(extendRenderBtn, 'Extend & Render');
  };

  if (compact) {
    bodyTarget.append(
      seg,
      noteEl,
      presetsSection,
      customRow,
      snapRow,
      promptWrap,
      audioCheckRow,
      audioModeRow,
      rippleRow,
      summaryEl,
      errorEl,
      foot,
    );
  } else {
    bodyTarget.append(
      seg,
      noteEl,
      presetsSection,
      paramsContainer,
      promptWrap,
      audioCheckRow,
      audioModeRow,
      rippleRow,
      summaryEl,
      errorEl,
    );
  }
  syncUi();

  return {
    syncUi,
    getDirection: () => direction,
    isBusy: () => busy,
    getPrimaryFocusTarget: () => (
      !extendBtn.hidden && !extendBtn.disabled
        ? extendBtn
        : (!extendRenderBtn.hidden && !extendRenderBtn.disabled
          ? extendRenderBtn
          : (!cancelBtn.disabled ? cancelBtn : null))
    ),
  };
}

/**
 * Opens the shared accessible Generative Extend modal dialog for a rendered clip.
 * Delegates execution to `editor.extendClip(...)`.
 */
export function openExtendDialog({
  editor,
  idx,
  direction = 'tail',
  anchorEl = null,
  initialDeltaFrames = null,
  mount = null,
  onClose = null,
} = {}) {
  const state = editor?.state;
  const clip = state?.boxes?.[idx];
  if (!editor || !clip) return null;
  if (editor.promptDraftsReady?.() === false) return null;
  if ((editor.readOnly?.length ?? 0) > 0) return null;
  if (tracks.isBoxOnLockedTrack(state, clip)) return null;

  ensureExtendDialogStyle();

  if (activeModalClose) {
    const prevClose = activeModalClose;
    activeModalClose = null;
    prevClose({ restoreFocus: false, reason: 'replaced' });
  }

  const uid = ++nextDialogId;
  const titleId = `h3ce-extend-title-${uid}`;

  const dialog = el('dialog', 'h3c-dialog h3ce-extend-dialog');
  dialog.setAttribute('data-h3c-surface', '');
  dialog.dataset.popover = 'generative-extend';
  dialog.dataset.extendDialog = '1';
  dialog.dataset.clipId = clip.id;
  dialog.setAttribute('role', 'dialog');
  dialog.setAttribute('aria-modal', 'true');
  dialog.setAttribute('aria-labelledby', titleId);

  let closed = false;
  let controller = null;

  const close = ({ restoreFocus = true, reason = 'cancel' } = {}) => {
    if (closed) return;
    closed = true;
    if (activeModalClose === close) activeModalClose = null;
    if (controller) {
      controller.close({ restoreFocus, reason });
    } else {
      try { dialog.close?.(); } catch { /* ignore */ }
      dialog.open = false;
      dialog.remove?.();
    }
    onClose?.({ reason });
  };
  activeModalClose = close;

  const header = el('div', 'h3c-dialog-head');
  const titleWrap = el('div', 'h3ce-head-title');
  const iconWrap = el('span', 'h3ce-head-icon');
  iconWrap.append(icon('wand'));
  const heading = el('h2', 'h3c-dialog-title', `Generative Extend · Clip ${idx + 1}`);
  heading.id = titleId;
  titleWrap.append(iconWrap, heading);

  let populated = null;
  const closeBtn = el('button', 'h3c-dialog-close', '×');
  closeBtn.type = 'button';
  closeBtn.title = 'Close Generative Extend dialog';
  closeBtn.setAttribute('aria-label', 'Close Generative Extend dialog');
  closeBtn.addEventListener('click', () => {
    if (populated?.isBusy?.()) return;
    close({ restoreFocus: true, reason: 'cancel' });
  });
  header.append(titleWrap, closeBtn);

  const body = el('div', 'h3c-dialog-body');
  const footer = el('div', 'h3c-dialog-foot');

  populated = populateExtendDialog({
    editor,
    idx,
    initialDirection: direction,
    initialDeltaFrames,
    bodyTarget: body,
    footerTarget: footer,
    onClose: close,
    onBusyChange: (isBusy) => { closeBtn.disabled = Boolean(isBusy); },
    compact: false,
  });
  if (!populated) {
    activeModalClose = null;
    return null;
  }

  dialog.append(header, body, footer);

  const hostEl = mount ?? (typeof document !== 'undefined' ? document.body : null);
  if (hostEl) hostEl.append(dialog);

  controller = openAccessibleModalDialog(dialog, {
    previousFocus: anchorEl,
    initialFocus: () => populated.getPrimaryFocusTarget() ?? closeBtn,
    closeOnBackdrop: true,
    closeOnEscape: true,
    removeOnClose: true,
    canDismiss: () => !populated?.isBusy?.(),
    onClose: () => {
      if (!closed) {
        closed = true;
        if (activeModalClose === close) activeModalClose = null;
        onClose?.({ reason: 'cancel' });
      }
    },
  });

  return {
    dialog,
    close,
    syncUi: populated.syncUi,
  };
}
