// Session-only edit snapshots. Files and running jobs are deliberately not part of an edit.
import {parseJSON, stringifyJSON} from './h3c_project.mjs?v=13b1a5354f5a';
import {preparationOf} from './h3c_reference_preparation.mjs?v=8aa9766feca9';
import {CACHED_REF_COPY} from './h3c_copy.mjs?v=9c6375399648';

export function editingSnapshot(timeline) {
  return dropReceipts(structuredClone(timeline));
}

// editingSnapshot of a Timeline the caller owns, changed in place.
export function dropReceipts(value) {
  delete value.still_requests;
  const preparation = value.reference_preparation;
  if (preparation) {
    delete preparation.requests;
    if (!preparation.assets?.length && !Object.values(preparation.generate ?? {}).some(Boolean)
      && Object.keys(preparation).every(key => ['version', 'generate', 'assets'].includes(key))) delete value.reference_preparation;
  }
  return value;
}

export function withLiveReceipts(snapshot, current) {
  const value = structuredClone(snapshot);
  if (current.still_requests) value.still_requests = structuredClone(current.still_requests);
  if (value.reference_preparation || current.reference_preparation?.requests?.length) {
    value.reference_preparation ??= preparationOf(value);
    value.reference_preparation.requests = structuredClone(current.reference_preparation?.requests ?? []);
  }
  return value;
}

export function activeTakesDiff(target, live) {
  if (!target || typeof target !== 'object') return null;
  const diff = {};
  let count = 0;
  for (const [key, wanted] of Object.entries(target)) {
    const normalized = typeof wanted === 'string' && wanted ? wanted : null;
    const current = live && Object.hasOwn(live, key) && typeof live[key] === 'string' && live[key] ? live[key] : null;
    if (normalized !== current) {
      diff[key] = normalized;
      count += 1;
    }
  }
  return count > 0 ? diff : null;
}

export class EditHistory {
  constructor(value) {
    this.limit = 100;
    this.reset(value);
  }

  reset(value) {
    this.entries = [{value: stringifyJSON(value), label: 'Initial state', time: Date.now()}];
    this.index = 0;
    this.endGroup();
  }

  get canUndo() { return this.index > 0; }
  get canRedo() { return this.index < this.entries.length - 1; }
  get value() { return parseJSON(this.entries[this.index].value); }

  record(value, label, group = null) {
    const text = stringifyJSON(value);
    if (text === this.entries[this.index].value) return false;
    if (typeof label === 'function') label = label();
    const merge = group != null && group === this.group && !this.canRedo && this.canUndo
      && label === this.entries[this.index].label;
    this.entries.splice(this.index + 1);
    const entry = {value: text, label, time: Date.now()};
    if (merge) this.entries[this.index] = entry;
    else {
      this.entries.push(entry);
      this.index++;
    }
    this.group = group;
    if (this.entries.length > this.limit + 1) {
      this.entries.shift();
      this.index--;
      this.entries[0].label = 'Earlier state';
    }
    return true;
  }

  endGroup() { this.group = null; }

  patchCurrent(updater) {
    const entry = this.entries[this.index];
    if (!entry) return false;
    const current = parseJSON(entry.value);
    const next = updater(current);
    if (!next) return false;
    const text = stringifyJSON(next);
    if (text === entry.value) return false;
    entry.value = text;
    if (this.recorded?.text === undefined || this.recorded?.text !== text) {
      if (this.fresh) this.recorded = {text, value: next};
    }
    return true;
  }

  jump(index) {
    this.endGroup();
    if (!Number.isInteger(index) || index < 0 || index >= this.entries.length || index === this.index) return null;
    this.index = index;
    return this.value;
  }
}

// Connect snapshots to the editor's existing save/render paths without rebuilding the graph.
// `fresh`: read() returns a new value on every call, so the last recorded one can be kept.
export class TimelineHistory extends EditHistory {
  constructor({read, identity, apply, notify, group, flush, fresh = false}) {
    super(read());
    Object.assign(this, {read, identity, apply, notify, groupOf: group, flush, fresh});
    this.projectIdentity = identity();
  }

  capture(loaded = false) {
    if (this.restoring) return;
    const value = this.read(), identity = this.identity();
    if (identity !== this.projectIdentity || (loaded && this.entries.length === 1)) {
      this.projectIdentity = identity;
      this.reset(value);
    } else {
      // The step's value as last read, so naming the next step doesn't parse the whole Timeline again.
      const before = () => this.recorded?.text === this.entries[this.index].value ? this.recorded.value : this.value;
      if (this.record(value, () => editLabel(before(), value), this.groupOf()) && this.fresh) this.recorded = {text: this.entries[this.index].value, value};
    }
    this.notify();
  }

  restore(index) {
    this.flush();
    const previous = this.index, value = this.jump(index);
    if (!value) return;
    this.restoring = true;
    try { this.apply(value); }
    catch (error) { this.index = previous; throw error; }
    finally { this.restoring = false; this.notify(); }
  }

  undo() { this.flush(); this.restore(this.index - 1); }
  redo() { this.flush(); this.restore(this.index + 1); }
}

const same = (a, b) => a === b || stringifyJSON(a) === stringifyJSON(b);
const title = key => ({prompt: 'prompt', frames: 'length', previews: 'frame guides', bible: 'cast',
  refmods: CACHED_REF_COPY.historyLabel, audio_clips: 'audio', timed_text: 'timed text', timed_texts: 'timed text', seed: 'seed',
  context_frames: 'context frames', carry_audio: 'carry audio'}[key] ?? key.replaceAll('_', ' '));

function isClipSplit(a, b) {
  if (b.length !== a.length + 1) return false;
  const oldIds = new Set(a.map(box => box?.id));
  const insertedIndices = [];
  for (let i = 0; i < b.length; i++) {
    if (!oldIds.has(b[i]?.id)) insertedIndices.push(i);
  }
  if (insertedIndices.length !== 1) return false;
  const ins = insertedIndices[0];
  if (ins <= 0) return false;
  const prevBefore = a[ins - 1], prevAfter = b[ins - 1], inserted = b[ins];
  if (!prevBefore || !prevAfter || !inserted || prevBefore.id !== prevAfter.id) return false;
  const rootSource = prevBefore.source_box ?? prevBefore.id;
  if (inserted.source_box === rootSource && Number.isInteger(prevAfter.trim_out) && prevAfter.trim_out === inserted.trim_in) {
    return true;
  }
  const visibleBefore = (prevBefore.trim_out ?? prevBefore.frames) - (prevBefore.trim_in ?? 0);
  if (Number.isFinite(prevAfter.frames) && Number.isFinite(inserted.frames)
    && prevAfter.frames < prevBefore.frames && prevAfter.frames + inserted.frames === visibleBefore) {
    return true;
  }
  return false;
}

function audioEditLabel(beforeClips, afterClips) {
  const a = Array.isArray(beforeClips) ? beforeClips : [];
  const b = Array.isArray(afterClips) ? afterClips : [];
  if (b.length > a.length) return 'Add audio clip';
  if (b.length < a.length) return 'Remove audio clip';
  for (let i = 0; i < b.length; i++) {
    const ca = a[i] ?? {}, cb = b[i] ?? {};
    if (same(ca, cb)) continue;
    if (!same(ca.locked, cb.locked) || !same(ca.box_windows, cb.box_windows)) return 'Lock audio clip';
    if (!same(ca.duration, cb.duration) || !same(ca.source_start, cb.source_start)) return 'Trim audio clip';
    if (!same(ca.start, cb.start)) return 'Move audio clip';
    return 'Edit audio';
  }
  return 'Edit audio';
}

export function editLabel(before, after) {
  for (const key of Object.keys(after.settings ?? {})) {
    if (!same(before.settings?.[key], after.settings[key])) return `Change ${title(key)}`;
  }
  const left = before.timeline ?? {}, right = after.timeline ?? {};
  const a = left.boxes ?? [], b = right.boxes ?? [];
  if (b.length > a.length) {
    if (isClipSplit(a, b)) return 'Split clip';
    return b.length - a.length === 1 ? 'Add clip' : 'Add clips';
  }
  if (b.length < a.length) return a.length - b.length === 1 ? 'Delete clip' : 'Delete clips';
  if (!same(a.map(box => box.id), b.map(box => box.id))) return 'Reorder clips';
  for (let index = 0; index < b.length; index++) {
    const keys = new Set([...Object.keys(a[index]), ...Object.keys(b[index])]);
    const key = [...keys].find(key => !same(a[index][key], b[index][key]));
    if (key) return `Edit clip ${index + 1} ${title(key)}`;
  }
  const key = [...new Set([...Object.keys(left), ...Object.keys(right)])].find(key => !same(left[key], right[key]));
  if (key === 'audio_clips') return audioEditLabel(left.audio_clips, right.audio_clips);
  if (key === 'timed_text' || key === 'timed_texts') return 'Edit timed text';
  if (key) return key === 'prompt' ? 'Edit shared prompt' : `Edit ${title(key)}`;
  const leftTakes = before.active_takes ?? {}, rightTakes = after.active_takes ?? {};
  const takeKey = [...new Set([...Object.keys(leftTakes), ...Object.keys(rightTakes)])]
    .find(k => (leftTakes[k] ?? null) !== (rightTakes[k] ?? null));
  if (takeKey) {
    const clearing = rightTakes[takeKey] == null;
    if (takeKey.startsWith('bridge:')) {
      const boxId = takeKey.slice('bridge:'.length);
      const idx = b.findIndex(box => box.id === boxId);
      return clearing ? (idx >= 0 ? `Clear bridge ${idx + 1} take` : 'Clear bridge take')
        : (idx >= 0 ? `Switch bridge ${idx + 1} take` : 'Switch bridge take');
    }
    if (takeKey.startsWith('layer:')) {
      const layerId = takeKey.slice('layer:'.length);
      const idx = b.findIndex(box => (box.layers ?? []).some(layer => layer?.id === layerId));
      return clearing ? (idx >= 0 ? `Clear clip ${idx + 1} layer take` : 'Clear layer take')
        : (idx >= 0 ? `Switch clip ${idx + 1} layer take` : 'Switch layer take');
    }
    if (takeKey.startsWith('patch:')) return clearing ? 'Clear patch take' : 'Switch patch take';
    const idx = b.findIndex(box => box.id === takeKey);
    return clearing ? (idx >= 0 ? `Clear clip ${idx + 1} take` : 'Clear take')
      : (idx >= 0 ? `Switch clip ${idx + 1} take` : 'Switch take');
  }
  return 'Edit Timeline';
}

const NON_TEXT_INPUT_TYPES = new Set(['checkbox', 'radio', 'button', 'submit', 'reset', 'range', 'color', 'file']);

export function markCommittedNumberInput(input, value = input?.value) {
  if (!input?.dataset) return input;
  input.dataset.h3cUndoWhenCommitted = '1';
  input.dataset.h3cCommittedValue = String(value ?? '');
  return input;
}

function isTextUndoTarget(target) {
  const field = target?.closest?.('input, textarea, select, [contenteditable]:not([contenteditable="false"])');
  if (!field) return false;
  const tag = String(field.tagName || '').toUpperCase();
  if (tag === 'SELECT') return false;
  if (tag === 'INPUT') {
    const type = String(field.type || 'text').toLowerCase();
    if (NON_TEXT_INPUT_TYPES.has(type)) return false;
    if (type === 'number' && field.dataset?.h3cCommittedValue !== undefined) {
      return String(field.value ?? '') !== field.dataset.h3cCommittedValue;
    }
    if (field.dataset?.h3cUndoWhenCommitted === '1' && String(field.value ?? '') === (field.dataset.h3cCommittedValue ?? '')) {
      return false;
    }
  }
  return true;
}

// Keep native text undo in text fields; non-text controls and committed number fields run Studio undo/redo.
export function historyShortcut(event) {
  if (!(event.ctrlKey || event.metaKey) || event.altKey || event.repeat || event.isComposing
    || isTextUndoTarget(event.target)) return null;
  const key = event.key.toLowerCase();
  return key === 'z' ? (event.shiftKey ? 'redo' : 'undo') : key === 'y' && !event.shiftKey ? 'redo' : null;
}

export const UNDO_MUTATION_NOOP = Symbol.for('h3c.undoMutationNoop');

export function isEditorReadOnly(editor) {
  return Boolean(editor?.readOnly?.length || editor?.promptDraftsReady?.() === false);
}

/**
 * Shared Studio undoable mutation lifecycle:
 * guards read-only state, brackets mutation+commit with `host.undoStep`, and emits `host.showUndoToast`.
 */
export function commitWithUndoToast(editor, mutateFn, options = {}) {
  const {
    toast = '',
    toastOptions,
    shouldCommit = null,
    afterCommit = null,
    onReadOnly = null,
    renderPanel,
  } = options ?? {};

  if (!editor) {
    return {committed: false, readOnly: false, noOp: false, commitFailed: false, result: undefined, toastMessage: ''};
  }
  if (isEditorReadOnly(editor)) {
    onReadOnly?.(editor);
    return {committed: false, readOnly: true, noOp: false, commitFailed: false, result: undefined, toastMessage: ''};
  }

  editor.host?.undoStep?.();
  const result = mutateFn(editor.state, editor);

  const isNoOp = result === UNDO_MUTATION_NOOP
    || (typeof shouldCommit === 'function' && !shouldCommit(result));
  if (isNoOp) {
    return {
      committed: false,
      readOnly: false,
      noOp: true,
      commitFailed: false,
      result: result === UNDO_MUTATION_NOOP ? undefined : result,
      toastMessage: '',
    };
  }

  const commitResult = renderPanel === undefined ? editor.commit?.() : editor.commit?.(renderPanel);
  if (commitResult === false) {
    return {committed: false, readOnly: false, noOp: false, commitFailed: true, result, toastMessage: ''};
  }

  afterCommit?.(result, editor);
  editor.host?.undoStep?.();

  const rawToast = typeof toast === 'function' ? toast(result) : toast;
  const toastMessage = String(rawToast ?? '').trim();
  if (toastMessage) {
    if (toastOptions && typeof toastOptions === 'object') {
      editor.host?.showUndoToast?.(toastMessage, toastOptions);
    } else {
      editor.host?.showUndoToast?.(toastMessage);
    }
  }

  return {committed: true, readOnly: false, noOp: false, commitFailed: false, result, toastMessage};
}

