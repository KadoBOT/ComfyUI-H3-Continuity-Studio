// Shared clip retiming validation, input syncing, and undo-bounded commit helpers
// for Compact view (h3c_timeline_editor.mjs), Expanded Timeline (h3c_expanded_timeline.mjs),
// and Bulk Inspector (h3c_bulk_inspector.mjs).
// Zero ComfyUI imports so Node DOM tests run directly with tests/web/fake_dom.mjs.
import * as model from './h3c_timeline_model.mjs?v=7a078ca25338';
import * as tracks from './h3c_tracks.mjs?v=379e53bb6cfc';
import { markCommittedNumberInput } from './h3c_history.mjs?v=a95ce4ce3274';

export function parseCustomSpeedInput(rawValue) {
  if (rawValue === null || rawValue === undefined) return null;
  if (typeof rawValue === 'string' && rawValue.trim() === '') return null;
  const val = Number(rawValue);
  if (!Number.isFinite(val) || val <= 0) return null;
  return val;
}

export function formatClipSpeedInputValue(speed, { fixed = false } = {}) {
  const safe = Number.isFinite(Number(speed)) ? Number(speed) : model.DEFAULT_CLIP_SPEED;
  return fixed ? safe.toFixed(2) : String(Number(safe.toFixed(2)));
}

export function syncCommittedSpeedInput(input, box, { fixed = false, preserveUncommitted = false } = {}) {
  if (!input || !box) return;
  const boxId = box.id ?? '';
  if (preserveUncommitted) {
    const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
    const sameBox = !boxId || !input.dataset?.h3cCommittedBoxId || input.dataset.h3cCommittedBoxId === boxId;
    const uncommitted = input === activeEl
      && sameBox
      && input.dataset?.h3cCommittedValue !== undefined
      && input.value !== input.dataset.h3cCommittedValue;
    if (uncommitted) return;
  }
  input.value = formatClipSpeedInputValue(model.clipSpeed(box), { fixed });
  markCommittedNumberInput(input);
  if (input.dataset && boxId) input.dataset.h3cCommittedBoxId = boxId;
}

export function applyClipRetimeEdit({ editor, state, index, patch, onApplied } = {}) {
  const curState = state ?? editor?.state;
  const curIdx = index ?? editor?.selected;
  const curBox = curState?.boxes?.[curIdx];
  const curReadOnly = (editor?.readOnly?.length ?? 0) > 0;
  if (!editor || !curState || !curBox || curReadOnly || curBox.freeze || editor.promptDraftsReady?.() === false) {
    return null;
  }
  if (typeof editor.guardTrackLock === 'function') {
    if (!editor.guardTrackLock(curBox)) return null;
  } else if (tracks.isBoxOnLockedTrack(curState, curBox)) {
    const msg = tracks.trackLockedMessage(curState, curBox.track);
    if (typeof editor.notifyTrackLocked === 'function') {
      editor.notifyTrackLocked(msg);
    } else {
      editor.followNote = msg;
      editor.renderHint?.();
      editor.host?.showStatusToast?.(msg, { error: true });
    }
    return null;
  }
  editor.flushTyping?.();
  editor.host?.undoStep?.();
  const res = model.setClipRetime(curState, curIdx, patch);
  if (!res) return null;
  editor.commit();
  editor.host?.undoStep?.();
  onApplied?.(res);
  return res;
}

export function commitCustomSpeedInput({ input, resolveClip, applyRetime, fixed = false } = {}) {
  const val = parseCustomSpeedInput(input?.value);
  if (val === null) {
    const { curBox } = resolveClip?.() ?? {};
    if (curBox) syncCommittedSpeedInput(input, curBox, { fixed });
    return null;
  }
  const res = applyRetime({ speed: val });
  const { curBox } = resolveClip?.() ?? {};
  if (curBox) syncCommittedSpeedInput(input, curBox, { fixed });
  return res;
}
