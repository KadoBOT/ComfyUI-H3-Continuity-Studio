// Multi-clip bulk inspector, attribute clipboard, and Paste Attributes modal.
// Zero ComfyUI imports so Node DOM tests run directly with tests/web/fake_dom.mjs.
import * as model from './h3c_timeline_model.mjs?v=a8d94bf08c82';
import * as videoLayers from './h3c_layers.mjs?v=a8d94bf08c82';
import * as tracks from './h3c_tracks.mjs?v=b260649e5924';
import { setText, syncChildren, ensureFocusStyle } from './h3c_dom.mjs?v=59dbfd6fe908';
import { ensureThemeStyle } from './h3c_theme.mjs?v=51de5e61ad5a';
import { createModalFocusManager } from './h3c_focus_trap.mjs?v=b350e23a78be';
import { bindLabeledControl } from './h3c_a11y.mjs?v=07682f0adb7b';
import { CLIP_RETIME_COPY, FLF_REFMODS_COPY } from './h3c_copy.mjs?v=9c6375399648';
import { describeContinuityLoraBadge, findContinuityWeight } from './h3c_continuity_weights.mjs?v=83d56831e039';
import {
  buildLoraChoiceSet,
  createContinuityWeightCatalog,
  createLoraRouterBanner,
  findMatchingLoraChoice,
  formatMissingLorasMessage,
  hasLoraOverride,
  pickNextLoraName,
  resolveLoraOptions,
  syncLoraSelectOptions,
} from './h3c_lora_controls.mjs?v=a14c7870aa13';
import { PromptPresetsBar } from './h3c_prompt_presets_bar.mjs?v=f4182389662c';
import { markCommittedNumberInput } from './h3c_history.mjs?v=74751a8609f1';
import { formatClipSpeedInputValue, parseCustomSpeedInput } from './h3c_retime_controls.mjs?v=9e1c30001008';

const STYLE_ID = 'h3ct-bulk-style';
const MIXED_SENTINEL = '__h3c_mixed__';
let pasteDialogSeq = 0;

export const ATTRIBUTE_GROUPS = [
  { id: 'length', label: 'Frame length & exact length' },
  { id: 'retime', label: 'Speed & reverse' },
  { id: 'join', label: 'Cut / join mode' },
  { id: 'seed_mode', label: 'Seed mode' },
  { id: 'memory', label: 'Visual memory' },
  { id: 'flf_refmods', label: FLF_REFMODS_COPY.label },
  { id: 'color', label: 'Color label' },
  { id: 'lora_overrides', label: 'Clip LoRAs' },
];

const JOIN_LABELS = {
  continue: 'Continue',
  transition: 'Transition',
  cut: 'Cut',
  new_scene: 'New scene',
};

const MEMORY_LABELS = {
  off: 'Off',
  scene: 'Same scene',
  scene_tail: 'Scene tail (latest)',
  selected: 'Selected moments',
  cast: 'Cast',
};

const CSS = `
.h3ct-bulk-panel { display: flex; flex-direction: column; gap: 10px; }
.h3ct-bulk-panel[hidden], .h3ct-bulk-panel [hidden],
.h3ct-panelhead[hidden], .h3ct-panel-tabs[hidden] { display: none !important; }
.h3ct-bulk-head {
  display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
  padding-bottom: 8px; border-bottom: 1px solid #2c313c;
}
.h3ct-bulk-title-row {
  display: inline-flex; align-items: center; justify-content: space-between; gap: 8px;
}
.h3ct-bulk-close {
  display: inline-flex; align-items: center; justify-content: center;
  width: 24px; height: 24px; padding: 0; border-radius: 4px;
  border: 1px solid transparent; background: transparent; color: #9aa4b4;
  font-size: 16px; line-height: 1; cursor: pointer;
}
.h3ct-bulk-close:hover { background: #262c38; color: #e8ecf2; border-color: #3a4254; }
.h3ct-bulk-close:focus-visible { outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset, 1px); }
.h3ct-bulk-panel.is-drawer { flex: 1 1 auto; min-height: 0; gap: 8px; }
.h3ct-bulk-panel.is-drawer .h3ct-bulk-head { flex-direction: column; align-items: stretch; gap: 8px; }
.h3ct-bulk-panel.is-drawer .h3ct-bulk-title-row { display: flex; width: 100%; }
.h3ct-bulk-panel.is-drawer .h3ct-bulk-actions { gap: 5px; }
.h3ct-bulk-panel.is-drawer .h3ct-bulk-grid { overflow-y: auto; flex: 1 1 auto; min-height: 0; padding-right: 2px; }
.h3ct-bulk-title {
  font-size: 13px; font-weight: 600; color: #e8ecf2;
  display: inline-flex; align-items: center; gap: 6px;
}
.h3ct-bulk-badge {
  display: inline-flex; align-items: center; padding: 1px 7px; border-radius: 999px;
  background: rgba(61, 107, 184, 0.24); border: 1px solid rgba(143, 188, 255, 0.45);
  color: #cfe1ff; font-size: 11px; font-weight: 600; font-variant-numeric: tabular-nums;
}
.h3ct-bulk-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3ct-bulk-notice {
  margin: 0; padding: 6px 8px; border-radius: 5px;
  border: 1px solid rgba(143, 188, 255, 0.3); background: rgba(61, 107, 184, 0.12);
  color: #cfe1ff; font-size: 12px; line-height: 1.35;
}
.h3ct-bulk-notice[hidden] { display: none !important; }
.h3ct-bulk-notice.warn {
  border-color: rgba(240, 196, 122, 0.4); background: rgba(240, 196, 122, 0.1); color: #f6ddb0;
}
.h3ct-bulk-lock-banner {
  margin: 0; padding: 6px 8px; border-radius: 5px;
  border: 1px solid rgba(246, 196, 83, 0.45); background: rgba(246, 196, 83, 0.12);
  color: #f6ddb0; font-size: 12px; line-height: 1.35;
}
.h3ct-bulk-lock-banner[hidden] { display: none !important; }
.h3ct-bulk-grid {
  display: flex; flex-direction: column; gap: 8px;
}
.h3ct-bulk-section {
  display: flex; flex-direction: column; gap: 6px;
  padding: 8px 10px; border: 1px solid #2c313c; border-radius: 6px; background: #161920;
}
.h3ct-bulk-section-title {
  font-size: 11px; font-weight: 600; letter-spacing: 0.04em; text-transform: uppercase; color: #9aa4b4;
}
.h3ct-bulk-row {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
}
.h3ct-bulk-field {
  display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: #dfe3ea;
}
.h3ct-bulk-hint { margin: 0; font-size: 11px; color: #9aa4b4; line-height: 1.35; }
.h3ct-bulk-hint[hidden] { display: none !important; }
.h3ct-bulk-lora-list { display: flex; flex-direction: column; gap: 6px; }
.h3ct-bulk-lora-mixed {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  font-size: 12px; color: #f0c47a;
}
.h3ct-bulk-color-swatches { display: inline-flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.h3ct-bulk-color-swatch {
  width: 24px; height: 24px; padding: 0; border: 2px solid transparent; border-radius: 999px;
  background: transparent; cursor: pointer; display: inline-flex; align-items: center; justify-content: center;
}
.h3ct-bulk-color-swatch::before {
  content: ''; width: 14px; height: 14px; border-radius: 999px; background: var(--swatch-color, #4EA1F3);
  border: 1px solid rgba(0, 0, 0, 0.45); forced-color-adjust: none;
}
.h3ct-bulk-color-swatch[aria-pressed="true"] { border-color: #ffffff; background: rgba(255, 255, 255, 0.12); }
.h3ct-bulk-color-swatch:focus-visible { outline: 2px solid #7aa2f7; outline-offset: 1px; }
.h3ct-bulk-color-swatch:disabled { opacity: 0.45; cursor: default; }
.h3ct-bulk-color-status { font-size: 11px; color: #9aa4b4; }
.h3ct-bulk-color-status.is-mixed { color: #f0c47a; }

.h3cb-paste-dialog[open] {
  width: min(480px, calc(100vw - 32px));
  max-height: min(560px, 84dvh);
  z-index: 1620;
}
.h3cb-paste-head {
  align-items: flex-start;
}
.h3cb-paste-selbar {
  display: flex; align-items: center; gap: 10px;
  padding: 8px 18px; border-bottom: 1px solid var(--h3c-border); background: var(--h3c-surface-low); font-size: 12px;
}
.h3cb-paste-link {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px);
  padding: 0 4px; border: 0; border-radius: 4px; background: transparent; color: var(--h3c-focus-color);
  font: 500 12px/1.3 system-ui, sans-serif; cursor: pointer;
}
.h3cb-paste-link:hover { text-decoration: underline; }
.h3cb-paste-link:focus-visible { outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset, 1px); }
.h3cb-paste-body {
  gap: 6px; padding: 12px 18px;
}
.h3cb-paste-item {
  display: flex; align-items: flex-start; gap: 8px; padding: 8px 10px;
  border: 1px solid var(--h3c-border); border-radius: var(--h3c-control-radius); background: var(--h3c-bg); cursor: pointer;
}
.h3cb-paste-item input[type="checkbox"] { margin: 0; }
.h3cb-paste-item-main { display: flex; flex-direction: column; gap: 2px; min-width: 0; flex: 1; }
.h3cb-paste-item-label { font-size: 13px; font-weight: 600; color: var(--h3c-text); }
.h3cb-paste-item-preview { font-size: 12px; color: var(--h3b-muted); }
.h3cb-paste-dialog .h3c-btn-primary { border-color: var(--h3b-accent-line); }
`;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function btn(text, title, onClick, className = '') {
  const node = el('button', `h3ct-button${className ? ` ${className}` : ''}`, text);
  node.type = 'button';
  if (title) node.title = title;
  if (onClick) node.addEventListener('click', onClick);
  return node;
}

function opt(value, text) {
  const node = el('option', null, text);
  node.value = value;
  return node;
}

function ensureStyle() {
  if (typeof document === 'undefined' || !document.head) return;
  ensureThemeStyle();
  ensureFocusStyle();
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function normalizeLoras(list) {
  if (!Array.isArray(list) || !list.length) return [];
  return list
    .filter((entry) => entry && typeof entry === 'object' && typeof entry.name === 'string')
    .map((entry) => {
      const clean = {
        name: entry.name,
        strength_model: Number.isFinite(Number(entry.strength_model)) ? Number(entry.strength_model) : 1.0,
        enabled: entry.enabled !== false,
      };
      if (entry.strength_clip !== undefined && Number.isFinite(Number(entry.strength_clip))) {
        clean.strength_clip = Number(entry.strength_clip);
      }
      return clean;
    });
}

function loraSignature(list) {
  return JSON.stringify(normalizeLoras(list));
}

function commonOrMixed(values) {
  if (!values.length) return { mixed: false, value: undefined };
  const first = values[0];
  for (let i = 1; i < values.length; i += 1) {
    if (values[i] !== first) return { mixed: true, value: undefined };
  }
  return { mixed: false, value: first };
}

export function selectedBoxIndices(state, selectedIds) {
  if (!state?.boxes?.length) return [];
  const ids = selectedIds instanceof Set ? selectedIds : new Set(selectedIds ?? []);
  const indices = [];
  for (let i = 0; i < state.boxes.length; i += 1) {
    if (ids.has(state.boxes[i].id)) indices.push(i);
  }
  return indices;
}

export function extractClipAttributes(state, index) {
  const box = state?.boxes?.[index];
  if (!box) return null;
  const imported = model.isImported(state, index);
  const joinKind = model.joinKind(box);
  const loras = normalizeLoras(box.lora_overrides);
  return {
    sourceId: box.id,
    sourceNumber: index + 1,
    imported,
    frames: model.renderedFrames(state, index),
    exact: Boolean(box.exact),
    speed: model.clipSpeed(box),
    reverse: model.clipReverse(box),
    audio_pitch_preserve: model.clipAudioPitchPreserve(box),
    joinKind,
    joinNote: box.join?.note ?? '',
    cut: Boolean(box.cut),
    new_scene: Boolean(box.new_scene),
    seed_mode: box.seed_mode === 'randomize' ? 'randomize' : 'fixed',
    memory: box.memory ?? 'off',
    flf_refmods: Boolean(box.flf_refmods),
    color: model.clipColor(box),
    lora_overrides: structuredClone(loras),
  };
}

function hasPatches(state, index) {
  const box = state?.boxes?.[index];
  return Boolean(Array.isArray(box?.patches) && box.patches.length > 0);
}

function hasTrimEdits(state, index) {
  const box = state?.boxes?.[index];
  if (!box) return false;
  const hasTrimIn = Number.isInteger(box.trim_in) && box.trim_in > 0;
  const hasTrimOut = Number.isInteger(box.trim_out);
  return hasTrimIn || hasTrimOut;
}

function hasProtectedClipEdits(state, index) {
  const box = state?.boxes?.[index];
  if (!box) return false;
  if (typeof box.source_take === 'string' && box.source_take.trim()) return true;
  if (typeof box.audio_source_take === 'string' && box.audio_source_take.trim()) return true;
  if (typeof box.source_box === 'string' && box.source_box.trim()) return true;
  if (hasPatches(state, index)) return true;
  if (model.isClipRetimed(box) || box.audio_pitch_preserve === false) return true;
  return hasTrimEdits(state, index);
}

function isEditableFreezeClip(state, index) {
  const box = state?.boxes?.[index];
  return Boolean(
    box
    && !model.isImported(state, index)
    && box.freeze
    && !hasTrimEdits(state, index)
    && !hasPatches(state, index),
  );
}

function formatLengthSkipNotice({ skippedImported = 0, skippedFreeze = 0, skippedProtected = 0, kind = 'length' }) {
  const msgs = [];
  const label = kind === 'exact' ? 'exact-length edit' : (kind === 'paste' ? 'length' : 'length edit');
  if (skippedImported > 0) {
    msgs.push(`Skipped ${skippedImported} imported clip${skippedImported === 1 ? '' : 's'} for ${label}.`);
  }
  if (skippedFreeze > 0) {
    msgs.push(`Skipped ${skippedFreeze} freeze-frame clip${skippedFreeze === 1 ? '' : 's'} for exact length.`);
  }
  if (skippedProtected > 0) {
    msgs.push(`Skipped ${skippedProtected} trimmed/retimed/take-pinned clip${skippedProtected === 1 ? '' : 's'} to preserve non-destructive edits.`);
  }
  return msgs;
}

export function summarizeBulkSelection(state, indices) {
  const valid = (indices ?? []).filter((idx) => idx >= 0 && idx < (state?.boxes?.length ?? 0));
  const nonImported = valid.filter((idx) => !model.isImported(state, idx));
  const importedCount = valid.length - nonImported.length;
  const freezeCount = nonImported.filter((idx) => Boolean(state.boxes[idx]?.freeze)).length;
  const editableFreezeCount = nonImported.filter((idx) => isEditableFreezeClip(state, idx)).length;
  const framesEligible = nonImported.filter((idx) => isEditableFreezeClip(state, idx) || (!state.boxes[idx]?.freeze && !hasProtectedClipEdits(state, idx)));
  const exactEligible = nonImported.filter((idx) => !state.boxes[idx]?.freeze && !hasProtectedClipEdits(state, idx));
  const protectedLengthCount = nonImported.length - framesEligible.length;
  const trackIndex = valid.length && state?.boxes?.length
    ? tracks.buildIndex(state, (_, i, ti) => model.visibleFrames(state, i, ti))
    : null;
  const joinEligible = valid.filter((idx) => tracks.previousIndex(state, idx, false, trackIndex) !== null);
  const continueEligible = valid.filter((idx) => tracks.previousIndex(state, idx, true, trackIndex) !== null);
  const trackStartCount = valid.length - joinEligible.length;
  const gapPrecededCount = joinEligible.length - continueEligible.length;
  const includesFirstClip = trackStartCount > 0;
  const loraEligible = valid.filter((idx) => {
    const b = state.boxes[idx];
    return !model.isImported(state, idx) && !b.freeze;
  });
  const loraIneligibleCount = valid.length - loraEligible.length;
  const retimeEligible = valid.filter((idx) => !state.boxes[idx]?.freeze);
  const retimeFreezeCount = valid.length - retimeEligible.length;

  const framesSummary = commonOrMixed(framesEligible.map((idx) => model.visibleFrames(state, idx, trackIndex)));
  const exactSummary = commonOrMixed(exactEligible.map((idx) => Boolean(state.boxes[idx].exact)));
  const speedSummary = commonOrMixed(retimeEligible.map((idx) => model.clipSpeed(state.boxes[idx])));
  const reverseSummary = commonOrMixed(retimeEligible.map((idx) => model.clipReverse(state.boxes[idx])));
  const pitchSummary = commonOrMixed(retimeEligible.map((idx) => model.clipAudioPitchPreserve(state.boxes[idx])));
  const joinSummary = commonOrMixed(joinEligible.map((idx) => model.joinKind(state.boxes[idx])));
  const seedModeSummary = commonOrMixed(valid.map((idx) => (state.boxes[idx].seed_mode === 'randomize' ? 'randomize' : 'fixed')));
  const memorySummary = commonOrMixed(valid.map((idx) => state.boxes[idx].memory ?? 'off'));
  const flfSummary = commonOrMixed(valid.map((idx) => Boolean(state.boxes[idx].flf_refmods)));
  const disabledSummary = commonOrMixed(valid.map((idx) => model.clipDisabled(state.boxes[idx])));
  const colorSummary = commonOrMixed(valid.map((idx) => model.clipColor(state.boxes[idx])));
  const loraSigSummary = commonOrMixed(loraEligible.map((idx) => loraSignature(state.boxes[idx].lora_overrides)));
  const commonLoras = !loraSigSummary.mixed && loraEligible.length
    ? normalizeLoras(state.boxes[loraEligible[0]].lora_overrides)
    : [];

  return {
    count: valid.length,
    indices: valid,
    nonImported,
    importedCount,
    freezeCount,
    editableFreezeCount,
    framesEligible,
    exactEligible,
    protectedLengthCount,
    joinEligible,
    continueEligible,
    trackStartCount,
    gapPrecededCount,
    includesFirstClip,
    loraEligible,
    loraIneligibleCount,
    retimeEligible,
    retimeFreezeCount,
    frames: framesSummary,
    exact: exactSummary,
    speed: speedSummary,
    reverse: reverseSummary,
    audio_pitch_preserve: pitchSummary,
    joinKind: joinSummary,
    seed_mode: seedModeSummary,
    memory: memorySummary,
    flf_refmods: flfSummary,
    disabled: disabledSummary,
    color: colorSummary,
    lora_overrides: {
      mixed: loraSigSummary.mixed,
      value: commonLoras,
    },
  };
}

function finalizeMultiTrackIfNeeded(state, context) {
  if (tracks.enabled(state)) {
    const duration = (_, i, ti) => model.visibleFrames(state, i, ti);
    const trackIndex = tracks.buildIndex(state, duration);
    tracks.reconcileOverlapSwitches(state, { duration, trackIndex });
    model.clearNonLastLoop(state, trackIndex);
    model.normalize(state, context, { trackIndex });
    return;
  }
  model.normalize(state, context);
}

export function applyBulkDisabled(state, indices, disabled) {
  return model.setClipDisabled(state, indices, disabled);
}

export function applyBulkColor(state, indices, color) {
  return model.setClipColor(state, indices, color);
}

export function applyBulkRetime(state, indices, patch = {}) {
  const { reset = false } = patch ?? {};
  let cleanPatch;
  if (reset) {
    cleanPatch = { reset: true };
  } else {
    cleanPatch = {};
    if (patch.speed !== undefined) {
      const parsed = parseCustomSpeedInput(patch.speed);
      if (parsed === null) return { changed: false, skippedFreeze: 0 };
      cleanPatch.speed = parsed;
    }
    if (patch.reverse !== undefined) cleanPatch.reverse = Boolean(patch.reverse);
    if (patch.audio_pitch_preserve !== undefined) cleanPatch.audio_pitch_preserve = Boolean(patch.audio_pitch_preserve);
    if (!Object.keys(cleanPatch).length) return { changed: false, skippedFreeze: 0 };
  }

  const canReconcileMarkers = Boolean(state.markers?.length && !model.isMarkerReconcileSuppressed(state));
  const beforeMarkers = canReconcileMarkers && model.getMarkerRipple(state)
    ? model.snapshotClipPlacements(state)
    : null;
  let changed = false;
  let skippedFreeze = 0;

  model.withSuppressedMarkerReconcile(state, () => {
    for (const idx of indices ?? []) {
      const box = state?.boxes?.[idx];
      if (!box) continue;
      if (box.freeze) {
        skippedFreeze += 1;
        continue;
      }
      const prevSpeed = box.speed;
      const prevReverse = box.reverse;
      const prevPitch = box.audio_pitch_preserve;
      const prevVisible = model.visibleFrames(state, idx);
      const res = model.setClipRetime(state, idx, cleanPatch);
      if (!res) continue;
      if (
        box.speed !== prevSpeed
        || box.reverse !== prevReverse
        || box.audio_pitch_preserve !== prevPitch
        || model.visibleFrames(state, idx) !== prevVisible
      ) {
        changed = true;
      }
    }
  });
  if (changed && canReconcileMarkers) {
    if (beforeMarkers) model.reconcileMarkers(state, beforeMarkers);
    else model.clampMarkers(state);
  }
  return { changed, skippedFreeze };
}

export function applyBulkFrames(state, indices, rawFrames, context) {
  const num = Number(rawFrames);
  if (!Number.isFinite(num) || num <= 0) {
    return { changed: false, skippedImported: 0, skippedProtected: 0, updatedFreeze: 0 };
  }
  const canReconcileMarkers = Boolean(state.markers?.length && !model.isMarkerReconcileSuppressed(state));
  const beforeMarkers = canReconcileMarkers && model.getMarkerRipple(state)
    ? model.snapshotClipPlacements(state)
    : null;
  let changed = false;
  let skippedImported = 0;
  let skippedProtected = 0;
  let updatedFreeze = 0;
  const isTracks = tracks.enabled(state);
  const duration = (_, i, ti) => model.visibleFrames(state, i, ti);
  const trackIndex = isTracks ? tracks.buildIndex(state, duration) : null;
  const grewTracks = new Set();
  model.withSuppressedMarkerReconcile(state, () => {
    for (const idx of indices) {
      const box = state.boxes[idx];
      if (!box) continue;
      if (model.isImported(state, idx)) {
        skippedImported += 1;
        continue;
      }
      if (box.freeze) {
        if (!isEditableFreezeClip(state, idx)) {
          skippedProtected += 1;
          continue;
        }
        const nextHold = Math.min(model.IMPORTED_MAX_FRAMES, Math.max(1, Math.round(num)));
        const prevHold = box.freeze.frames;
        const prevVisible = isTracks ? model.visibleFrames(state, idx, trackIndex) : 0;
        if (nextHold !== prevHold) {
          box.freeze.frames = nextHold;
          changed = true;
          updatedFreeze += 1;
          if (isTracks && box.track && model.visibleFrames(state, idx, trackIndex) > prevVisible) {
            grewTracks.add(box.track);
          }
        }
        continue;
      }
      if (hasProtectedClipEdits(state, idx)) {
        skippedProtected += 1;
        continue;
      }
      const prev = box.frames;
      const prevVisible = model.visibleFrames(state, idx, trackIndex);
      model.setFrames(state, idx, num, context, { deferReconcile: true, trackIndex });
      const nextVisible = model.visibleFrames(state, idx, trackIndex);
      if (state.boxes[idx].frames !== prev || nextVisible !== prevVisible) {
        changed = true;
        if (isTracks && box.track && nextVisible > prevVisible) {
          grewTracks.add(box.track);
        }
      }
    }
    if (changed) {
      if (isTracks && grewTracks.size > 0) {
        tracks.resolveOverlaps(state, { trackIds: grewTracks, duration, trackIndex, reconcileSwitches: false });
      }
      finalizeMultiTrackIfNeeded(state, context);
    }
  });
  if (changed && canReconcileMarkers) {
    if (beforeMarkers) model.reconcileMarkers(state, beforeMarkers);
    else model.clampMarkers(state);
  }
  return { changed, skippedImported, skippedProtected, updatedFreeze };
}

export function applyBulkExact(state, indices, exact, context) {
  const flag = Boolean(exact);
  const canReconcileMarkers = Boolean(state.markers?.length && !model.isMarkerReconcileSuppressed(state));
  const beforeMarkers = canReconcileMarkers && model.getMarkerRipple(state)
    ? model.snapshotClipPlacements(state)
    : null;
  let changed = false;
  let skippedImported = 0;
  let skippedFreeze = 0;
  let skippedProtected = 0;
  const isTracks = tracks.enabled(state);
  const duration = (_, i, ti) => model.visibleFrames(state, i, ti);
  const trackIndex = isTracks ? tracks.buildIndex(state, duration) : null;
  const grewTracks = new Set();
  model.withSuppressedMarkerReconcile(state, () => {
    for (const idx of indices) {
      const box = state.boxes[idx];
      if (!box) continue;
      if (model.isImported(state, idx)) {
        skippedImported += 1;
        continue;
      }
      if (box.freeze) {
        if (!isEditableFreezeClip(state, idx)) skippedProtected += 1;
        else skippedFreeze += 1;
        continue;
      }
      if (hasProtectedClipEdits(state, idx)) {
        skippedProtected += 1;
        continue;
      }
      const prev = Boolean(box.exact);
      const prevFrames = box.frames;
      const prevVisible = model.visibleFrames(state, idx, trackIndex);
      model.setExact(state, idx, flag, context, { deferReconcile: true, trackIndex });
      const nextVisible = model.visibleFrames(state, idx, trackIndex);
      if (
        Boolean(state.boxes[idx].exact) !== prev
        || state.boxes[idx].frames !== prevFrames
        || nextVisible !== prevVisible
      ) {
        changed = true;
        if (isTracks && box.track && nextVisible > prevVisible) {
          grewTracks.add(box.track);
        }
      }
    }
    if (changed) {
      if (isTracks && grewTracks.size > 0) {
        tracks.resolveOverlaps(state, { trackIds: grewTracks, duration, trackIndex, reconcileSwitches: false });
      }
      finalizeMultiTrackIfNeeded(state, context);
    }
  });
  if (changed && canReconcileMarkers) {
    if (beforeMarkers) model.reconcileMarkers(state, beforeMarkers);
    else model.clampMarkers(state);
  }
  return { changed, skippedImported, skippedFreeze, skippedProtected };
}

export function applyBulkJoin(state, indices, kind, context, { note } = {}) {
  if (!model.JOINS.includes(kind)) {
    return { changed: false, skippedFirst: false, skippedTrackStartCount: 0, skippedGapCount: 0, blockedStack: [] };
  }
  const canReconcileMarkers = Boolean(state.markers?.length && !model.isMarkerReconcileSuppressed(state));
  const beforeMarkers = canReconcileMarkers && model.getMarkerRipple(state)
    ? model.snapshotClipPlacements(state)
    : null;
  let changed = false;
  let skippedTrackStartCount = 0;
  let skippedGapCount = 0;
  const blockedStack = [];
  const wantsContinue = kind === 'continue' || kind === 'transition';
  const isTracks = tracks.enabled(state);
  const duration = (_, i) => model.visibleFrames(state, i);

  // Deduplicate and process per track in ascending track-start order so ripple-pulling
  // adjacent selected clips works cleanly even when `state.boxes` is interleaved or out of order.
  const uniqueValid = [...new Set((indices ?? []).filter((idx) => Boolean(state.boxes[idx])))];
  const selectedSet = new Set(uniqueValid);
  const ordered = isTracks
    ? [...uniqueValid].sort((a, b) => {
      const ba = state.boxes[a];
      const bb = state.boxes[b];
      if (ba.track !== bb.track) return String(ba.track ?? '').localeCompare(String(bb.track ?? ''));
      return (ba.start - bb.start) || (a - b);
    })
    : [...uniqueValid].sort((a, b) => a - b);

  model.withSuppressedMarkerReconcile(state, () => {
    for (const idx of ordered) {
      const box = state.boxes[idx];
      if (!box) continue;
      const anyPrevIdx = tracks.previousIndex(state, idx, false, duration);
      if (anyPrevIdx === null) {
        skippedTrackStartCount += 1;
        continue;
      }
      const adjPrevIdx = tracks.previousIndex(state, idx, true, duration);
      if (wantsContinue) {
        if (adjPrevIdx === null) {
          skippedGapCount += 1;
          continue;
        }
        // Check continuity stacking through videoLayers.continueAfterStack before switching to Continue.
        const trial = model.parseState(model.serialize(state));
        model.setJoin(trial, idx, kind, note !== undefined ? note : (trial.boxes[idx].join?.note ?? ''), context);
        const stackProblem = videoLayers.continueAfterStack(trial, adjPrevIdx);
        if (stackProblem) {
          blockedStack.push({ index: idx, message: stackProblem });
          continue;
        }
      }

      // Collect immediately following adjacent selected clips on this track before setJoin snaps length.
      const followingSelected = [];
      const prevEnd = isTracks ? box.start + model.visibleFrames(state, idx) : 0;
      if (isTracks && wantsContinue) {
        let cursor = idx;
        while (true) {
          const nextIdx = tracks.followingIndex(state, cursor, duration);
          if (nextIdx === null || !selectedSet.has(nextIdx)) break;
          followingSelected.push(nextIdx);
          cursor = nextIdx;
        }
      }

      const prevKind = model.joinKind(box);
      const prevNote = box.join?.note ?? '';
      const nextNote = note !== undefined ? note : prevNote;
      model.setJoin(state, idx, kind, nextNote, context);

      if (isTracks && wantsContinue && followingSelected.length) {
        const nextEnd = box.start + model.visibleFrames(state, idx);
        const delta = nextEnd - prevEnd;
        if (delta < 0) {
          for (const fIdx of followingSelected) {
            state.boxes[fIdx].start = Math.max(0, state.boxes[fIdx].start + delta);
          }
        }
      }

      if (model.joinKind(box) !== prevKind || (box.join?.note ?? '') !== prevNote) changed = true;
    }
    if (changed) finalizeMultiTrackIfNeeded(state, context);
  });
  if (changed && canReconcileMarkers) {
    if (beforeMarkers) model.reconcileMarkers(state, beforeMarkers);
    else model.clampMarkers(state);
  }
  return {
    changed,
    skippedFirst: skippedTrackStartCount > 0,
    skippedTrackStartCount,
    skippedGapCount,
    blockedStack,
  };
}

export function applyBulkSeedMode(state, indices, mode) {
  if (mode !== 'fixed' && mode !== 'randomize') return { changed: false };
  let changed = false;
  for (const idx of indices) {
    const box = state.boxes[idx];
    if (!box) continue;
    const prev = box.seed_mode === 'randomize' ? 'randomize' : 'fixed';
    if (mode === 'randomize') box.seed_mode = 'randomize';
    else delete box.seed_mode;
    if (prev !== mode) changed = true;
  }
  return { changed };
}

export function applyBulkRollSeeds(state, indices, nextSeed = model.newSeed) {
  let changed = false;
  for (const idx of indices) {
    const box = state.boxes[idx];
    if (!box) continue;
    box.seed = nextSeed();
    changed = true;
  }
  return { changed };
}

export function applyBulkMemory(state, indices, memoryMode) {
  const validModes = new Set(['off', 'scene', 'scene_tail', 'selected', 'cast']);
  if (!validModes.has(memoryMode)) return { changed: false };
  let changed = false;
  for (const idx of indices) {
    const box = state.boxes[idx];
    if (!box) continue;
    const prev = box.memory ?? 'off';
    box.memory = memoryMode;
    if (prev !== memoryMode) changed = true;
  }
  return { changed };
}

export function applyBulkFlfRefmods(state, indices, enabled) {
  const next = Boolean(enabled);
  let changed = false;
  for (const idx of indices) {
    const box = state.boxes[idx];
    if (!box) continue;
    if (Boolean(box.flf_refmods) === next) continue;
    if (next) box.flf_refmods = true;
    else delete box.flf_refmods;
    changed = true;
  }
  return { changed };
}

export function applyBulkLoras(state, indices, overrides) {
  const clean = normalizeLoras(overrides);
  let changed = false;
  let skippedIneligible = 0;
  for (const idx of indices) {
    const box = state.boxes[idx];
    if (!box) continue;
    if (model.isImported(state, idx) || box.freeze) {
      skippedIneligible += 1;
      continue;
    }
    const prevSig = loraSignature(box.lora_overrides);
    const nextSig = JSON.stringify(clean);
    if (prevSig === nextSig) continue;
    if (clean.length) box.lora_overrides = structuredClone(clean);
    else delete box.lora_overrides;
    changed = true;
  }
  return { changed, skippedIneligible };
}

export function applyBulkAppendLora(state, indices, name) {
  const target = typeof name === 'string' ? name.trim() : '';
  if (!target) {
    return { changed: false, addedCount: 0, alreadyPresentCount: 0, skippedIneligible: 0 };
  }
  let changed = false;
  let addedCount = 0;
  let alreadyPresentCount = 0;
  let skippedIneligible = 0;
  for (const idx of indices) {
    const box = state.boxes[idx];
    if (!box) continue;
    if (model.isImported(state, idx) || box.freeze) {
      skippedIneligible += 1;
      continue;
    }
    const existing = normalizeLoras(box.lora_overrides);
    if (hasLoraOverride(existing, target)) {
      alreadyPresentCount += 1;
      continue;
    }
    existing.push({ name: target, strength_model: 1.0, enabled: true });
    box.lora_overrides = existing;
    changed = true;
    addedCount += 1;
  }
  return { changed, addedCount, alreadyPresentCount, skippedIneligible };
}

export function applyPasteAttributes(state, indices, clipboard, selectedGroups, context) {
  if (!clipboard || !indices?.length) return { changed: false, notes: [] };
  const groups = new Set(selectedGroups ?? []);
  const canReconcileMarkers = Boolean(state.markers?.length && !model.isMarkerReconcileSuppressed(state));
  const beforeMarkers = canReconcileMarkers && model.getMarkerRipple(state)
    ? model.snapshotClipPlacements(state)
    : null;
  let changed = false;
  const notes = [];

  model.withSuppressedMarkerReconcile(state, () => {
    if (groups.has('join')) {
      const joinRes = applyBulkJoin(state, indices, clipboard.joinKind, context, { note: clipboard.joinNote });
      if (joinRes.changed) changed = true;
      if (joinRes.skippedFirst) {
        if (tracks.enabled(state)) {
          const n = joinRes.skippedTrackStartCount;
          notes.push(`Skipped ${n} track-start clip${n === 1 ? '' : 's'} for cut/join.`);
        } else {
          notes.push('Skipped Clip 1 for cut/join.');
        }
      }
      if (joinRes.skippedGapCount > 0) {
        const n = joinRes.skippedGapCount;
        notes.push(`Skipped ${n} gap-preceded clip${n === 1 ? '' : 's'} (Continue/Transition requires an adjacent predecessor).`);
      }
      if (joinRes.blockedStack.length) {
        notes.push(`Kept ${joinRes.blockedStack.length} clip${joinRes.blockedStack.length === 1 ? '' : 's'} as Cut after a multi-video stack.`);
      }
    }
    if (groups.has('length')) {
      const exactRes = applyBulkExact(state, indices, clipboard.exact, context);
      const framesRes = applyBulkFrames(state, indices, clipboard.frames, context);
      if (exactRes.changed || framesRes.changed) changed = true;
      const skippedImported = Math.max(exactRes.skippedImported, framesRes.skippedImported);
      const skippedProtected = Math.max(exactRes.skippedProtected, framesRes.skippedProtected);
      notes.push(...formatLengthSkipNotice({
        skippedImported,
        skippedFreeze: exactRes.skippedFreeze,
        skippedProtected,
        kind: 'paste',
      }));
    }
    if (groups.has('retime')) {
      const retimeRes = applyBulkRetime(state, indices, {
        speed: clipboard.speed ?? model.DEFAULT_CLIP_SPEED,
        reverse: Boolean(clipboard.reverse),
        audio_pitch_preserve: clipboard.audio_pitch_preserve !== false,
      });
      if (retimeRes.changed) changed = true;
      if (retimeRes.skippedFreeze > 0) {
        notes.push(`Skipped ${retimeRes.skippedFreeze} freeze-frame clip${retimeRes.skippedFreeze === 1 ? '' : 's'} for speed & reverse.`);
      }
    }
  });
  if (changed && canReconcileMarkers) {
    if (beforeMarkers) model.reconcileMarkers(state, beforeMarkers);
    else model.clampMarkers(state);
  }
  if (groups.has('seed_mode')) {
    const seedRes = applyBulkSeedMode(state, indices, clipboard.seed_mode);
    if (seedRes.changed) changed = true;
  }
  if (groups.has('memory')) {
    const memRes = applyBulkMemory(state, indices, clipboard.memory);
    if (memRes.changed) changed = true;
  }
  if (groups.has('flf_refmods')) {
    const flfRes = applyBulkFlfRefmods(state, indices, clipboard.flf_refmods);
    if (flfRes.changed) changed = true;
  }
  if (groups.has('color')) {
    const colorRes = applyBulkColor(state, indices, clipboard.color ?? '');
    if (colorRes.changed) changed = true;
  }
  if (groups.has('lora_overrides')) {
    const loraRes = applyBulkLoras(state, indices, clipboard.lora_overrides);
    if (loraRes.changed) changed = true;
    if (loraRes.skippedIneligible > 0) {
      notes.push(`Skipped ${loraRes.skippedIneligible} imported/freeze clip${loraRes.skippedIneligible === 1 ? '' : 's'} for LoRAs.`);
    }
  }

  return { changed, notes };
}

export function describeAttributePreview(groupId, clipboard) {
  if (!clipboard) return '';
  if (groupId === 'length') {
    return `${clipboard.frames} frames (${clipboard.exact ? 'exact' : 'H3 grid'})`;
  }
  if (groupId === 'retime') {
    const speed = typeof clipboard.speed === 'number' && Number.isFinite(clipboard.speed)
      ? clipboard.speed
      : model.DEFAULT_CLIP_SPEED;
    const reverse = Boolean(clipboard.reverse);
    const pitchPreserve = clipboard.audio_pitch_preserve !== false;
    if (speed === model.DEFAULT_CLIP_SPEED && !reverse) return '1× (normal)';
    const parts = [];
    if (speed !== model.DEFAULT_CLIP_SPEED) parts.push(`${formatClipSpeedInputValue(speed)}×`);
    else parts.push('1×');
    if (reverse) parts.push('Reverse');
    if (speed !== model.DEFAULT_CLIP_SPEED) parts.push(pitchPreserve ? 'Preserve pitch' : 'Varispeed');
    return parts.join(' · ');
  }
  if (groupId === 'join') {
    const label = JOIN_LABELS[clipboard.joinKind] ?? clipboard.joinKind;
    return clipboard.joinNote ? `${label} — ${clipboard.joinNote}` : label;
  }
  if (groupId === 'seed_mode') {
    return clipboard.seed_mode === 'randomize' ? 'Randomize each render' : 'Fixed seed';
  }
  if (groupId === 'memory') {
    return MEMORY_LABELS[clipboard.memory] ?? clipboard.memory;
  }
  if (groupId === 'flf_refmods') {
    return clipboard.flf_refmods ? 'Enabled' : 'Off';
  }
  if (groupId === 'color') {
    const norm = model.normalizeClipColor(clipboard.color);
    return norm ? model.clipColorName(norm) : 'None (clear color)';
  }
  if (groupId === 'lora_overrides') {
    const count = clipboard.lora_overrides?.length ?? 0;
    if (!count) return 'None (clear LoRAs)';
    const names = clipboard.lora_overrides.slice(0, 2).map((l) => l.name).join(', ');
    return count > 2 ? `${count} LoRAs (${names}, +${count - 2})` : `${count} LoRA${count === 1 ? '' : 's'} (${names})`;
  }
  return '';
}

export function openPasteAttributesDialog({
  clipboard,
  targetCount = 1,
  mount = typeof document !== 'undefined' ? document.body : null,
  opener = null,
} = {}) {
  ensureStyle();
  if (!clipboard || !mount) return Promise.resolve({ action: 'cancel', groups: [] });

  const restoreFocus = opener ?? (typeof document !== 'undefined' ? document.activeElement : null);
  const titleId = `h3cb-paste-title-${++pasteDialogSeq}`;
  const dialog = el('dialog', 'h3c-dialog h3cb-paste-dialog');
  dialog.setAttribute('data-h3c-surface', '');
  dialog.setAttribute('aria-labelledby', titleId);
  dialog.setAttribute('closedby', 'any');

  const head = el('div', 'h3c-dialog-head h3cb-paste-head');
  const titleWrap = el('div');
  const titleEl = el('h1', 'h3c-dialog-title h3cb-paste-title', 'Paste Attributes');
  titleEl.id = titleId;
  const clipLabel = targetCount === 1 ? '1 selected clip' : `${targetCount} selected clips`;
  const sourceLabel = clipboard.sourceNumber ? `Clip ${clipboard.sourceNumber}` : 'copied clip';
  const subtitleEl = el('p', 'h3c-dialog-subtitle h3cb-paste-subtitle',
    `Choose which attributes from ${sourceLabel} to paste onto ${clipLabel}. Prompts, beats, and frame uploads are never overwritten.`);
  titleWrap.append(titleEl, subtitleEl);
  const closeBtn = el('button', 'h3c-dialog-close h3cb-paste-close', '×');
  closeBtn.type = 'button';
  closeBtn.setAttribute('aria-label', 'Close');
  head.append(titleWrap, closeBtn);

  const selected = new Set(ATTRIBUTE_GROUPS.map((g) => g.id));
  const checkboxes = new Map();

  const selBar = el('div', 'h3cb-paste-selbar');
  const selectAllBtn = el('button', 'h3cb-paste-link', 'Select all');
  selectAllBtn.type = 'button';
  const selectNoneBtn = el('button', 'h3cb-paste-link', 'Select none');
  selectNoneBtn.type = 'button';
  selBar.append(selectAllBtn, selectNoneBtn);

  const body = el('div', 'h3c-dialog-body h3cb-paste-body');
  const foot = el('div', 'h3c-dialog-foot h3cb-paste-foot');
  const cancelBtn = el('button', 'h3c-btn', 'Cancel');
  cancelBtn.type = 'button';
  const pasteBtn = el('button', 'h3c-btn h3c-btn-primary h3ct-primary', 'Paste Attributes');
  pasteBtn.type = 'button';
  pasteBtn.setAttribute('autofocus', '');
  foot.append(cancelBtn, pasteBtn);

  const syncPrimary = () => {
    pasteBtn.disabled = selected.size === 0;
  };

  for (const group of ATTRIBUTE_GROUPS) {
    const row = el('label', 'h3cb-paste-item');
    const cb = el('input');
    cb.type = 'checkbox';
    cb.setAttribute('type', 'checkbox');
    cb.dataset.group = group.id;
    cb.checked = selected.has(group.id);
    cb.addEventListener('change', () => {
      if (cb.checked) selected.add(group.id);
      else selected.delete(group.id);
      syncPrimary();
    });
    checkboxes.set(group.id, cb);
    const main = el('div', 'h3cb-paste-item-main');
    main.append(
      el('span', 'h3cb-paste-item-label', group.label),
      el('span', 'h3cb-paste-item-preview', describeAttributePreview(group.id, clipboard)),
    );
    row.append(cb, main);
    body.append(row);
  }

  selectAllBtn.addEventListener('click', () => {
    for (const group of ATTRIBUTE_GROUPS) {
      selected.add(group.id);
      const cb = checkboxes.get(group.id);
      if (cb) cb.checked = true;
    }
    syncPrimary();
  });
  selectNoneBtn.addEventListener('click', () => {
    selected.clear();
    for (const cb of checkboxes.values()) cb.checked = false;
    syncPrimary();
  });

  dialog.append(head, selBar, body, foot);
  syncPrimary();

  return new Promise((resolve) => {
    let settled = false;
    const focusManager = createModalFocusManager({
      container: dialog,
      inertSiblingsOf: dialog,
      initialFocus: pasteBtn,
      fallbackFocus: restoreFocus,
    });
    const finish = (result) => {
      if (settled) return;
      settled = true;
      if (dialog.open) {
        if (typeof dialog.close === 'function') dialog.close();
        else dialog.open = false;
      }
      dialog.returnValue = '';
      dialog.remove();
      focusManager.deactivate({ restoreFocus: true });
      resolve(result);
    };

    closeBtn.addEventListener('click', () => finish({ action: 'cancel', groups: [] }));
    cancelBtn.addEventListener('click', () => finish({ action: 'cancel', groups: [] }));
    pasteBtn.addEventListener('click', () => {
      if (!pasteBtn.disabled) finish({ action: 'paste', groups: [...selected] });
    });
    dialog.addEventListener('click', (event) => {
      if (event.target === dialog) finish({ action: 'cancel', groups: [] });
    });
    dialog.addEventListener('keydown', (event) => {
      event.stopPropagation?.();
      if (event.key === 'Escape') {
        event.preventDefault?.();
        finish({ action: 'cancel', groups: [] });
      }
    });
    dialog.addEventListener('cancel', (event) => {
      event.preventDefault?.();
      finish({ action: 'cancel', groups: [] });
    });
    dialog.addEventListener('close', () => finish({ action: 'cancel', groups: [] }));

    mount.append(dialog);
    if (dialog.isConnected !== false && typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.open = true;
    focusManager.activate({ initialFocus: pasteBtn, previousFocus: restoreFocus });
  });
}

let nextBulkInspectorId = 0;

export class BulkInspector {
  constructor(editor) {
    ensureStyle();
    this.editor = editor;
    this.noticeText = '';
    this.noticeWarn = false;
    this._loraRowPool = [];
    this._loraOverrideDraft = false;

    this.panelId = `h3ct-bulk-inspector-${++nextBulkInspectorId}`;
    this.root = el('div', 'h3ct-bulk-panel');
    this.root.id = this.panelId;
    this.root.dataset.role = 'bulk-inspector';
    this.root.setAttribute('role', 'region');
    this.root.setAttribute('aria-label', 'Bulk Inspector');
    this.root.hidden = true;
    this.compactHost = null;
    this._hostEl = null;
    this.onClose = null;

    const head = el('div', 'h3ct-bulk-head');
    const titleRow = el('div', 'h3ct-bulk-title-row');
    this.titleEl = el('div', 'h3ct-bulk-title');
    this.countBadge = el('span', 'h3ct-bulk-badge');
    this.titleLabel = el('span');
    this.titleEl.append(this.countBadge, this.titleLabel);
    this.closeBtn = el('button', 'h3ct-bulk-close', '×');
    this.closeBtn.type = 'button';
    this.closeBtn.dataset.action = 'bulk-close';
    this.closeBtn.setAttribute('aria-label', 'Close bulk inspector');
    this.closeBtn.title = 'Close bulk inspector drawer';
    this.closeBtn.hidden = true;
    this.closeBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      this.onClose?.();
    });
    titleRow.append(this.titleEl, this.closeBtn);

    this.copyBtn = btn('Copy Attributes', 'Copy attributes from the primary selected clip (Ctrl/Cmd+Shift+C)', () => {
      this.editor.copyAttributes();
    });
    this.copyBtn.dataset.action = 'bulk-copy-attributes';
    this.pasteBtn = btn('Paste Attributes', 'Paste copied attributes onto selected clips (Ctrl/Cmd+Shift+V)', () => {
      this.editor.pasteAttributes();
    });
    this.pasteBtn.dataset.action = 'bulk-paste-attributes';
    this.duplicateBtn = btn('Duplicate Selected', 'Duplicate all selected clips together in timeline order', () => {
      this.editor.duplicate();
    });
    this.duplicateBtn.dataset.action = 'bulk-duplicate';
    this.renderBtn = btn('Render Selected', 'Open batch render with only the selected clips pre-checked', () => {
      this.editor.queueSelected();
    }, 'h3ct-primary');
    this.renderBtn.dataset.action = 'bulk-render-selected';
    this.clearBtn = btn('Clear Selection', 'Return to editing a single clip', () => {
      this.editor.clearSelection();
    });
    this.clearBtn.dataset.action = 'bulk-clear-selection';

    const actions = el('div', 'h3ct-bulk-actions');
    actions.append(this.copyBtn, this.pasteBtn, this.duplicateBtn, this.renderBtn, this.clearBtn);
    head.append(titleRow, actions);

    this.lockBannerEl = el('p', 'h3ct-bulk-lock-banner');
    this.lockBannerEl.dataset.trackLockBanner = '1';
    this.lockBannerEl.setAttribute('role', 'status');
    this.lockBannerEl.hidden = true;

    this.noticeEl = el('p', 'h3ct-bulk-notice');
    this.noticeEl.setAttribute('role', 'status');
    this.noticeEl.hidden = true;

    const grid = el('div', 'h3ct-bulk-grid');

    // 1. Length & exact length
    const lengthSec = el('section', 'h3ct-bulk-section');
    lengthSec.append(el('div', 'h3ct-bulk-section-title', 'Length'));
    const lengthRow = el('div', 'h3ct-bulk-row');
    this.framesInput = el('input', 'h3ct-number');
    this.framesInput.type = 'number';
    this.framesInput.min = '1';
    this.framesInput.step = '1';
    this.framesInput.setAttribute('aria-label', 'Frames (bulk)');
    this.framesInput.addEventListener('change', () => {
      if (this._isBlocked()) return;
      if (this.framesInput.value.trim() === '') return;
      this.editor.applyBulkMutation((indices) => {
        const res = applyBulkFrames(this.editor.state, indices, this.framesInput.value, this.editor.host.context());
        const msgs = formatLengthSkipNotice({
          skippedImported: res.skippedImported,
          skippedProtected: res.skippedProtected,
          kind: 'length',
        });
        if (msgs.length) this.setNotice(msgs.join(' '), true);
        else this.clearNotice();
        return res.changed;
      });
    });
    const framesField = el('label', 'h3ct-bulk-field');
    framesField.append(el('span', 'h3ct-label', 'Frames'), this.framesInput);

    this.exactInput = el('input');
    this.exactInput.type = 'checkbox';
    this.exactInput.setAttribute('aria-label', 'Bulk exact length');
    this.exactInput.addEventListener('change', () => {
      if (this._isBlocked()) return;
      this.editor.applyBulkMutation((indices) => {
        const res = applyBulkExact(this.editor.state, indices, this.exactInput.checked, this.editor.host.context());
        const msgs = formatLengthSkipNotice({
          skippedImported: res.skippedImported,
          skippedFreeze: res.skippedFreeze,
          skippedProtected: res.skippedProtected,
          kind: 'exact',
        });
        if (msgs.length) this.setNotice(msgs.join(' '), true);
        else this.clearNotice();
        return res.changed;
      });
    });
    const exactField = el('label', 'h3ct-bulk-field');
    exactField.append(this.exactInput, el('span', null, 'Exact length'));
    lengthRow.append(framesField, exactField);
    this.importedHint = el('p', 'h3ct-bulk-hint');
    this.importedHint.hidden = true;
    lengthSec.append(lengthRow, this.importedHint);

    // 1b. Speed & reverse
    const retimeSec = el('section', 'h3ct-bulk-section');
    retimeSec.dataset.bulkRetimeSection = '1';
    retimeSec.append(el('div', 'h3ct-bulk-section-title', 'Speed & reverse'));
    const retimeRow = el('div', 'h3ct-bulk-row');
    this.retimeSpeedSelect = el('select', 'h3ct-select');
    this.retimeSpeedSelect.setAttribute('aria-label', 'Bulk clip speed preset');
    this.retimeSpeedMixedOpt = opt(MIXED_SENTINEL, 'Mixed');
    this.retimeSpeedSelect.append(this.retimeSpeedMixedOpt);
    for (const preset of model.CLIP_SPEED_PRESETS) {
      this.retimeSpeedSelect.append(opt(String(preset), `${preset}×`));
    }
    this.retimeSpeedSelect.append(opt('custom', 'Custom'));
    this.retimeSpeedSelect.addEventListener('change', () => {
      if (this._isBlocked()) return;
      if (this.retimeSpeedSelect.value === MIXED_SENTINEL) return;
      if (this.retimeSpeedSelect.value === 'custom') {
        this.retimeSpeedInput.focus?.();
        return;
      }
      this._applyRetime({ speed: Number(this.retimeSpeedSelect.value) });
    });

    this.retimeSpeedInput = el('input', 'h3ct-number');
    this.retimeSpeedInput.type = 'number';
    this.retimeSpeedInput.min = String(model.MIN_CLIP_SPEED);
    this.retimeSpeedInput.max = String(model.MAX_CLIP_SPEED);
    this.retimeSpeedInput.step = '0.05';
    this.retimeSpeedInput.setAttribute('aria-label', 'Bulk clip speed multiplier');
    this.retimeSpeedInput.title = 'Constant clip speed (0.25× to 4×) applied to eligible selected clips.';
    const commitBulkCustomSpeed = () => {
      if (this._isBlocked()) {
        this._syncBulkRetimeSpeedInput();
        return;
      }
      const currentKey = this._selectionKey();
      const committedKey = this.retimeSpeedInput.dataset?.h3cCommittedSelectionIds;
      if (committedKey !== undefined && committedKey !== currentKey) {
        this._syncBulkRetimeSpeedInput();
        return;
      }
      const val = parseCustomSpeedInput(this.retimeSpeedInput.value);
      if (val === null) {
        this._syncBulkRetimeSpeedInput();
        return;
      }
      this._applyRetime({ speed: val });
      this._syncBulkRetimeSpeedInput();
    };
    this.retimeSpeedInput.addEventListener('change', commitBulkCustomSpeed);
    this.retimeSpeedInput.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        event.stopPropagation();
        commitBulkCustomSpeed();
      }
    });
    const retimeSpeedField = el('label', 'h3ct-bulk-field');
    retimeSpeedField.append(el('span', 'h3ct-label', 'Speed'), this.retimeSpeedSelect, this.retimeSpeedInput);

    this.retimeReverseInput = el('input');
    this.retimeReverseInput.type = 'checkbox';
    this.retimeReverseInput.setAttribute('aria-label', 'Bulk reverse clip playback');
    this.retimeReverseInput.addEventListener('change', () => {
      if (this._isBlocked()) return;
      this._applyRetime({ reverse: this.retimeReverseInput.checked });
    });
    const retimeReverseField = el('label', 'h3ct-bulk-field');
    retimeReverseField.title = CLIP_RETIME_COPY.bulkReverseTooltip;
    retimeReverseField.append(this.retimeReverseInput, el('span', null, 'Reverse'));

    this.retimePitchInput = el('input');
    this.retimePitchInput.type = 'checkbox';
    this.retimePitchInput.checked = true;
    this.retimePitchInput.addEventListener('change', () => {
      if (this._isBlocked()) return;
      this._applyRetime({ audio_pitch_preserve: this.retimePitchInput.checked });
    });
    const retimePitchField = el('label', 'h3ct-bulk-field');
    retimePitchField.title = CLIP_RETIME_COPY.preservePitchTooltip;
    retimePitchField.append(this.retimePitchInput, el('span', null, 'Preserve pitch'));
    bindLabeledControl({
      label: retimePitchField,
      control: this.retimePitchInput,
      description: retimePitchField.title,
    });

    this.retimeResetBtn = btn('Reset retime', 'Reset speed and reverse to 1× normal on eligible selected clips', () => {
      if (this._isBlocked()) return;
      this._applyRetime({ reset: true });
    });
    this.retimeResetBtn.dataset.action = 'bulk-reset-retime';

    retimeRow.append(retimeSpeedField, retimeReverseField, retimePitchField, this.retimeResetBtn);
    this.retimeHint = el('p', 'h3ct-bulk-hint');
    this.retimeHint.hidden = true;
    retimeSec.append(retimeRow, this.retimeHint);

    // 2. Cut / Join mode
    const joinSec = el('section', 'h3ct-bulk-section');
    joinSec.append(el('div', 'h3ct-bulk-section-title', 'Cut & join'));
    const joinRow = el('div', 'h3ct-bulk-row');
    this.joinSelect = el('select', 'h3ct-select');
    this.joinSelect.setAttribute('aria-label', 'Bulk cut or join mode');
    this.joinMixedOpt = opt(MIXED_SENTINEL, 'Mixed');
    this.joinTransitionOpt = opt('transition', JOIN_LABELS.transition);
    this.joinSelect.append(
      this.joinMixedOpt,
      opt('continue', JOIN_LABELS.continue),
      this.joinTransitionOpt,
      opt('cut', JOIN_LABELS.cut),
      opt('new_scene', JOIN_LABELS.new_scene),
    );
    this.joinSelect.addEventListener('change', () => {
      if (this._isBlocked()) return;
      if (this.joinSelect.value === MIXED_SENTINEL) return;
      const chosen = this.joinSelect.value;
      this.editor.applyBulkMutation((indices) => {
        const res = applyBulkJoin(this.editor.state, indices, chosen, this.editor.host.context());
        const msgs = [];
        if (res.skippedFirst) {
          if (tracks.enabled(this.editor.state)) {
            const n = res.skippedTrackStartCount;
            msgs.push(`Skipped ${n} track-start clip${n === 1 ? '' : 's'} (no predecessor).`);
          } else {
            msgs.push('Skipped Clip 1 (no predecessor).');
          }
        }
        if (res.skippedGapCount > 0) {
          const n = res.skippedGapCount;
          msgs.push(`Skipped ${n} gap-preceded clip${n === 1 ? '' : 's'} (Continue/Transition requires an adjacent predecessor).`);
        }
        if (res.blockedStack.length) {
          msgs.push(`Kept ${res.blockedStack.length} clip${res.blockedStack.length === 1 ? '' : 's'} as Cut after a multi-video stack.`);
        }
        if (msgs.length) this.setNotice(msgs.join(' '), true);
        else this.clearNotice();
        return res.changed;
      });
    });
    const joinField = el('label', 'h3ct-bulk-field');
    joinField.append(el('span', 'h3ct-label', 'Mode'), this.joinSelect);
    joinRow.append(joinField);
    this.firstClipHint = el('p', 'h3ct-bulk-hint');
    this.firstClipHint.hidden = true;
    joinSec.append(joinRow, this.firstClipHint);

    // 3. Seed mode & roll
    const seedSec = el('section', 'h3ct-bulk-section');
    seedSec.append(el('div', 'h3ct-bulk-section-title', 'Seed'));
    const seedRow = el('div', 'h3ct-bulk-row');
    this.seedModeSelect = el('select', 'h3ct-select');
    this.seedModeSelect.setAttribute('aria-label', 'Bulk seed mode');
    this.seedMixedOpt = opt(MIXED_SENTINEL, 'Mixed');
    this.seedModeSelect.append(this.seedMixedOpt, opt('fixed', 'Fixed'), opt('randomize', 'Randomize'));
    this.seedModeSelect.addEventListener('change', () => {
      if (this._isBlocked()) return;
      if (this.seedModeSelect.value === MIXED_SENTINEL) return;
      const chosen = this.seedModeSelect.value;
      this.editor.applyBulkMutation((indices) => {
        this.clearNotice();
        return applyBulkSeedMode(this.editor.state, indices, chosen).changed;
      });
    });
    const seedModeField = el('label', 'h3ct-bulk-field');
    seedModeField.append(el('span', 'h3ct-label', 'Seed mode'), this.seedModeSelect);
    this.rollSeedsBtn = btn('Roll seeds', 'Assign a new unique random seed to each selected clip', () => {
      if (this._isBlocked()) return;
      this.editor.applyBulkMutation((indices) => {
        const res = applyBulkRollSeeds(this.editor.state, indices);
        if (res.changed) this.setNotice(`Rolled new seeds for ${indices.length} clips.`, false);
        return res.changed;
      });
    });
    this.rollSeedsBtn.dataset.action = 'bulk-roll-seeds';
    seedRow.append(seedModeField, this.rollSeedsBtn);
    seedSec.append(seedRow);

    // 4. Visual memory & FLF2VA
    const contSec = el('section', 'h3ct-bulk-section');
    contSec.append(el('div', 'h3ct-bulk-section-title', 'Continuity & mode'));
    const contRow = el('div', 'h3ct-bulk-row');
    this.memorySelect = el('select', 'h3ct-select');
    this.memorySelect.setAttribute('aria-label', 'Bulk visual memory mode');
    this.memoryMixedOpt = opt(MIXED_SENTINEL, 'Mixed');
    this.memoryCastOpt = opt('cast', MEMORY_LABELS.cast);
    this.memorySelect.append(
      this.memoryMixedOpt,
      opt('off', MEMORY_LABELS.off),
      opt('scene', MEMORY_LABELS.scene),
      opt('scene_tail', MEMORY_LABELS.scene_tail),
      opt('selected', MEMORY_LABELS.selected),
      this.memoryCastOpt,
    );
    this.memorySelect.addEventListener('change', () => {
      if (this._isBlocked()) return;
      if (this.memorySelect.value === MIXED_SENTINEL) return;
      const chosen = this.memorySelect.value;
      this.editor.applyBulkMutation((indices) => {
        this.clearNotice();
        return applyBulkMemory(this.editor.state, indices, chosen).changed;
      });
    });
    const memoryField = el('label', 'h3ct-bulk-field');
    memoryField.append(el('span', 'h3ct-label', 'Visual memory'), this.memorySelect);

    this.flfInput = el('input');
    this.flfInput.type = 'checkbox';
    this.flfInput.setAttribute('aria-label', FLF_REFMODS_COPY.label);
    this.flfInput.addEventListener('change', () => {
      if (this._isBlocked()) return;
      const next = this.flfInput.checked;
      this.editor.applyBulkMutation((indices) => {
        this.clearNotice();
        return applyBulkFlfRefmods(this.editor.state, indices, next).changed;
      });
    });
    const flfField = el('label', 'h3ct-bulk-field');
    flfField.append(this.flfInput, el('span', null, FLF_REFMODS_COPY.label));

    this.enabledInput = el('input');
    this.enabledInput.type = 'checkbox';
    this.enabledInput.checked = true;
    this.enabledInput.addEventListener('change', () => {
      if (this._isBlocked()) return;
      const wantDisabled = !this.enabledInput.checked;
      this.editor.applyBulkMutation((indices) => {
        this.clearNotice();
        return applyBulkDisabled(this.editor.state, indices, wantDisabled).changed;
      });
    });
    const enabledField = el('label', 'h3ct-bulk-field');
    enabledField.title = 'Enable or disable all selected clips non-destructively (shortcut: D)';
    enabledField.append(this.enabledInput, el('span', null, 'Clips enabled'));
    bindLabeledControl({
      label: enabledField,
      control: this.enabledInput,
      description: enabledField.title,
    });

    contRow.append(memoryField, flfField, enabledField);
    contSec.append(contRow);

    // 4b. Color label
    const colorSec = el('section', 'h3ct-bulk-section');
    colorSec.dataset.bulkSection = 'color';
    colorSec.append(el('div', 'h3ct-bulk-section-title', 'Color label'));
    const colorRow = el('div', 'h3ct-bulk-row');
    this.colorSwatchesEl = el('div', 'h3ct-bulk-color-swatches');
    this.colorSwatchesEl.setAttribute('role', 'group');
    this.colorSwatchesEl.setAttribute('aria-label', 'Bulk clip color label');
    this.colorSwatches = [];
    for (const preset of model.MARKER_COLORS) {
      const swatch = el('button', 'h3ct-bulk-color-swatch');
      swatch.type = 'button';
      swatch.dataset.bulkColor = preset.color;
      swatch.title = preset.name;
      swatch.setAttribute('aria-label', preset.name);
      swatch.setAttribute('aria-pressed', 'false');
      if (typeof swatch.style?.setProperty === 'function') swatch.style.setProperty('--swatch-color', preset.color);
      else swatch.style['--swatch-color'] = preset.color;
      swatch.addEventListener('click', () => {
        if (this._isBlocked()) return;
        this.editor.applyBulkMutation((indices) => {
          this.clearNotice();
          return applyBulkColor(this.editor.state, indices, preset.color).changed;
        });
      });
      this.colorSwatches.push(swatch);
      this.colorSwatchesEl.append(swatch);
    }
    this.colorClearBtn = btn('Clear', 'Clear color label on all selected clips', () => {
      if (this._isBlocked()) return;
      this.editor.applyBulkMutation((indices) => {
        this.clearNotice();
        return applyBulkColor(this.editor.state, indices, '').changed;
      });
    });
    this.colorClearBtn.dataset.action = 'bulk-clear-color';
    this.colorStatusEl = el('span', 'h3ct-bulk-color-status', '');
    colorRow.append(this.colorSwatchesEl, this.colorClearBtn, this.colorStatusEl);
    colorSec.append(colorRow);

    // 5. Clip LoRAs
    this._loraAddPending = false;
    const loraSec = el('section', 'h3ct-bulk-section');
    loraSec.append(el('div', 'h3ct-bulk-section-title', 'Clip LoRAs'));
    this.loraErrorEl = el('p', 'h3ct-hint problem');
    this.loraErrorEl.setAttribute('role', 'alert');
    this.loraErrorEl.hidden = true;
    this.loraMixedRow = el('div', 'h3ct-bulk-lora-mixed');
    this.loraMixedRow.hidden = true;
    this.loraMixedLabel = el('span', null, 'Mixed LoRA overrides across selected clips.');
    this.loraReplaceBtn = btn('Add shared LoRA', 'Replace LoRAs on all eligible selected clips with a shared LoRA list', () => {
      if (this._isBlocked()) return;
      this._addSharedLora();
    });
    this.loraClearMixedBtn = btn('Clear LoRAs', 'Remove all LoRA overrides from eligible selected clips', () => {
      if (this._isBlocked()) return;
      this._applyLoras([]);
    });
    this.loraMixedRow.append(this.loraMixedLabel, this.loraReplaceBtn, this.loraClearMixedBtn);

    this.loraListEl = el('div', 'h3ct-bulk-lora-list');
    this.loraMissingEl = el('p', 'h3ct-hint problem h3ct-lora-missing-warning');
    this.loraMissingEl.setAttribute('aria-live', 'polite');
    this.loraMissingEl.hidden = true;
    this.loraActionsRow = el('div', 'h3ct-bulk-row');
    this.loraAddBtn = btn('+ Add LoRA', 'Add a LoRA override to all eligible selected clips', () => {
      if (this._isBlocked()) return;
      this._addSharedLora();
    });
    this.loraAddBtn.dataset.action = 'bulk-add-lora';
    this.loraClearBtn = btn('Clear LoRAs', 'Clear LoRA overrides on all eligible selected clips', () => {
      if (this._isBlocked()) return;
      this._applyLoras([]);
    });
    this.loraClearBtn.dataset.action = 'bulk-clear-loras';
    this.loraActionsRow.append(this.loraAddBtn, this.loraClearBtn);
    this._loraCatalog = createContinuityWeightCatalog({
      addButtonLabel: 'Add to selected clips',
      onQuickAdd: (summary) => this._addSharedLora(summary.installedName || summary.filename),
    });
    this.loraCatalogEl = this._loraCatalog.root;
    this.loraHint = el('p', 'h3ct-bulk-hint');
    this.loraHint.hidden = true;
    this.loraRouterWrap = el('div', 'h3ct-lora-body');
    this.loraRouterWrap.hidden = true;
    this._loraRouterBanner = createLoraRouterBanner({
      onWire: () => this.editor.wireClipLoraRouterFromUi?.(),
    });
    loraSec.append(
      this.loraErrorEl,
      this.loraMixedRow,
      this.loraListEl,
      this.loraMissingEl,
      this.loraActionsRow,
      this.loraCatalogEl,
      this.loraHint,
      this.loraRouterWrap,
    );

    // 7. Visual Look / Moodboards
    const moodboardSec = el('section', 'h3ct-bulk-section');
    moodboardSec.append(el('div', 'h3ct-bulk-section-title', 'Visual look / Moodboards'));
    this.moodboardBar = new PromptPresetsBar(this.editor, { bulk: true });
    moodboardSec.append(
      this.moodboardBar.root,
      el('p', 'h3ct-bulk-hint', 'Applies style, lighting, framing, camera, reference images, and clip LoRAs without overwriting subject state, actions, or dialogue.'),
    );

    grid.append(lengthSec, retimeSec, joinSec, seedSec, contSec, colorSec, loraSec, moodboardSec);

    this.excludedNote = el('p', 'h3ct-bulk-hint',
      'Prompt text, story beats, and First/Last frame uploads are edited per clip to prevent accidental overwrites.');

    this.root.append(head, this.lockBannerEl, this.noticeEl, grid, this.excludedNote);
  }

  destroy() {
    this._loraCatalog?.destroy?.();
  }

  mountDrawer(hostEl, { open = false } = {}) {
    if (!hostEl) return;
    const isCompact = hostEl === this.compactHost;
    if (this._hostEl && this._hostEl !== hostEl && this._hostEl !== this.compactHost) {
      this._hostEl.hidden = true;
    }
    this._hostEl = hostEl;
    if (this.root.parentNode !== hostEl) {
      if (isCompact) {
        if (typeof hostEl.prepend === 'function') hostEl.prepend(this.root);
        else hostEl.insertBefore?.(this.root, hostEl.firstChild ?? null);
      } else {
        hostEl.append(this.root);
      }
    }
    this.root.classList.toggle('is-drawer', !isCompact);
    if (this.closeBtn) this.closeBtn.hidden = isCompact;
    if (isCompact) {
      const isBulk = Boolean(this.editor?.box?.()) && (this.editor?.selectedIds?.size ?? 0) > 1;
      this.root.hidden = !isBulk;
    } else {
      const visible = Boolean(open);
      hostEl.hidden = !visible;
      this.root.hidden = !visible;
    }
  }

  _selectionLockInfo(indices = null) {
    const resolved = indices ?? selectedBoxIndices(this.editor?.state, this.editor?.selectedIds);
    if (typeof this.editor?.inspectTrackLocks === 'function') {
      return this.editor.inspectTrackLocks(resolved);
    }
    const boxes = this.editor?.state?.boxes ?? [];
    const lockedIndices = [];
    const unlockedIndices = [];
    const trackNames = new Set();
    const trackIds = new Set();
    for (const idx of resolved) {
      const box = boxes[idx];
      if (box && tracks.isBoxOnLockedTrack(this.editor?.state, box)) {
        lockedIndices.push(idx);
        const track = tracks.trackForBox(this.editor?.state, box);
        if (track?.id) trackIds.add(track.id);
        trackNames.add(track?.name || box.track || 'Locked track');
      } else {
        unlockedIndices.push(idx);
      }
    }
    const lockedTrackNames = [...trackNames];
    const lockedTrackIds = [...trackIds];
    const allLocked = lockedIndices.length > 0 && unlockedIndices.length === 0;
    const message = lockedTrackIds.length === 1
      ? tracks.trackLockedMessage(this.editor?.state, lockedTrackIds[0])
      : (lockedIndices.length > 0 ? `Tracks (${lockedTrackNames.join(', ')}) are locked. Unlock them to edit.` : '');
    const skippedMessage = lockedIndices.length > 0 && unlockedIndices.length > 0
      ? `Skipped ${lockedIndices.length} clip${lockedIndices.length === 1 ? '' : 's'} on ${lockedTrackNames.length === 1 ? `locked track (${lockedTrackNames[0]})` : `locked tracks (${lockedTrackNames.join(', ')})`}.`
      : '';
    return {
      locked: lockedIndices.length > 0,
      allLocked,
      lockedIndices,
      unlockedIndices,
      lockedTrackIds,
      lockedTrackNames,
      message,
      skippedMessage,
    };
  }

  _isBlocked(lockInfo = null) {
    if (
      Boolean(this.editor._destroyed)
      || (this.editor.readOnly?.length ?? 0) > 0
      || this.editor.promptDraftsReady?.() === false
    ) {
      return true;
    }
    const info = lockInfo ?? this._selectionLockInfo();
    return Boolean(info?.allLocked);
  }

  setNotice(text, warn = false) {
    this.noticeText = String(text ?? '');
    this.noticeWarn = Boolean(warn);
    this._syncNotice();
  }

  clearNotice() {
    this.noticeText = '';
    this.noticeWarn = false;
    this._syncNotice();
  }

  _syncNotice() {
    this.noticeEl.hidden = !this.noticeText;
    this.noticeEl.classList.toggle('warn', this.noticeWarn);
    setText(this.noticeEl, this.noticeText);
  }

  _applyRetime(patch) {
    this.editor.applyBulkMutation((indices) => {
      const res = applyBulkRetime(this.editor.state, indices, patch);
      if (res.skippedFreeze > 0) {
        this.setNotice(`Skipped ${res.skippedFreeze} freeze-frame clip${res.skippedFreeze === 1 ? '' : 's'} for speed & reverse.`, true);
      } else {
        this.clearNotice();
      }
      return res.changed;
    });
  }

  _selectionKey(indices = null) {
    const boxes = this.editor.state?.boxes ?? [];
    const resolvedIndices = indices ?? selectedBoxIndices(this.editor.state, this.editor.selectedIds);
    return JSON.stringify(resolvedIndices.map((idx) => boxes[idx]?.id ?? '').sort());
  }

  _syncBulkRetimeSpeedInput(summary = null, { preserveUncommitted = false, selectionKey = null } = {}) {
    const indices = summary ? null : selectedBoxIndices(this.editor.state, this.editor.selectedIds);
    const resolved = summary ?? summarizeBulkSelection(this.editor.state, indices);
    const currentKey = selectionKey ?? this._selectionKey(indices);
    const noRetimeEligible = resolved.retimeEligible.length === 0;
    if (preserveUncommitted) {
      const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
      const sameSelection = this.retimeSpeedInput.dataset?.h3cCommittedSelectionIds === currentKey;
      const uncommitted = this.retimeSpeedInput === activeEl
        && sameSelection
        && this.retimeSpeedInput.dataset?.h3cCommittedValue !== undefined
        && this.retimeSpeedInput.value !== this.retimeSpeedInput.dataset.h3cCommittedValue;
      if (uncommitted) return;
    }
    if (noRetimeEligible) {
      this.retimeSpeedInput.value = '';
      this.retimeSpeedInput.placeholder = 'Freeze';
    } else if (resolved.speed.mixed) {
      this.retimeSpeedInput.value = '';
      this.retimeSpeedInput.placeholder = 'Mixed';
    } else {
      this.retimeSpeedInput.placeholder = '';
      this.retimeSpeedInput.value = formatClipSpeedInputValue(resolved.speed.value);
    }
    markCommittedNumberInput(this.retimeSpeedInput);
    if (this.retimeSpeedInput.dataset) {
      this.retimeSpeedInput.dataset.h3cCommittedSelectionIds = currentKey;
    }
  }

  _applyLoras(nextList) {
    this.editor.applyBulkMutation((indices) => {
      const res = applyBulkLoras(this.editor.state, indices, nextList);
      if (res.skippedIneligible > 0) {
        this.setNotice(`Skipped ${res.skippedIneligible} imported/freeze clip${res.skippedIneligible === 1 ? '' : 's'} for LoRA edit.`, true);
      } else {
        this.clearNotice();
      }
      return res.changed;
    });
  }

  _appendLoraToSelected(name) {
    this.editor.applyBulkMutation((indices) => {
      const res = applyBulkAppendLora(this.editor.state, indices, name);
      const msgs = [];
      if (res.addedCount === 0 && res.alreadyPresentCount > 0) {
        msgs.push(`${name} is already on all eligible selected clips.`);
      } else if (res.alreadyPresentCount > 0) {
        msgs.push(`Added ${name} to ${res.addedCount} clip${res.addedCount === 1 ? '' : 's'}; ${res.alreadyPresentCount} already had it.`);
      }
      if (res.skippedIneligible > 0) {
        msgs.push(`Skipped ${res.skippedIneligible} imported/freeze clip${res.skippedIneligible === 1 ? '' : 's'} for LoRA edit.`);
      }
      if (msgs.length) {
        this.setNotice(msgs.join(' '), res.skippedIneligible > 0);
      } else {
        this.clearNotice();
      }
      return res.changed;
    });
  }

  async _addSharedLora(preferredName = null) {
    if (this._isBlocked() || this._loraAddPending) return;
    const initialIds = new Set(this.editor.selectedIds ?? []);
    if (initialIds.size <= 1) return;

    const needsLoad = this.editor.loraChoices === null && typeof this.editor.ensureLorasLoaded === 'function';
    if (needsLoad) {
      this._loraAddPending = true;
      try {
        const loadPromise = this.editor.ensureLorasLoaded({ force: true });
        this.render();
        await loadPromise;
      } finally {
        this._loraAddPending = false;
      }
    }

    if (this.editor._destroyed) return;
    if (this._isBlocked()) {
      this.render();
      return;
    }
    const currentIds = this.editor.selectedIds;
    const selectionUnchanged = Boolean(currentIds)
      && currentIds.size > 1
      && currentIds.size === initialIds.size
      && [...initialIds].every((id) => currentIds.has(id));
    if (!selectionUnchanged) {
      if (currentIds && currentIds.size > 1) this.render();
      return;
    }

    const indices = selectedBoxIndices(this.editor.state, this.editor.selectedIds);
    const summary = summarizeBulkSelection(this.editor.state, indices);
    if (summary.loraEligible.length === 0) {
      this.render();
      return;
    }
    if (this.editor.loraChoices === null && this.editor.loraError) {
      this.setNotice(this.editor.loraError, true);
      this.render();
      return;
    }
    const choices = this.editor.loraChoices ?? [];
    if (preferredName) {
      const picked = findMatchingLoraChoice(choices, preferredName);
      if (!picked) {
        this.setNotice(`LoRA not found in models/loras: ${preferredName}.`, true);
        this.render();
        return;
      }
      this._appendLoraToSelected(picked);
      return;
    }
    const base = summary.lora_overrides.mixed ? [] : structuredClone(summary.lora_overrides.value);
    const picked = pickNextLoraName(choices, base);
    if (!picked) {
      this.setNotice(
        this.editor.loraChoices === null && this.editor.loraError
          ? this.editor.loraError
          : 'No installed LoRAs found in models/loras.',
        true,
      );
      this.render();
      return;
    }
    base.push({ name: picked, strength_model: 1.0, enabled: true });
    this._applyLoras(base);
  }

  _acquireLoraRow(index) {
    while (this._loraRowPool.length <= index) {
      const item = {
        list: null,
        index: -1,
        optSig: null,
        row: el('div', 'h3ct-lora-row'),
        toggle: el('input', 'h3ct-lora-toggle'),
        select: el('select', 'h3ct-lora-select'),
        smWrap: el('label', 'h3ct-lora-field'),
        smLabel: el('span', 'h3ct-lora-field-label', 'Model'),
        smInput: el('input', 'h3ct-lora-strength'),
        scWrap: el('label', 'h3ct-lora-field'),
        scLabel: el('span', 'h3ct-lora-field-label', 'CLIP'),
        scInput: el('input', 'h3ct-lora-strength'),
        weightBadge: el('span', 'h3ct-lora-weight-badge'),
        removeBtn: null,
      };
      item.weightBadge.hidden = true;
      const rowNum = this._loraRowPool.length + 1;
      item.toggle.type = 'checkbox';
      item.toggle.setAttribute('aria-label', `Enable shared LoRA ${rowNum}`);
      item.toggle.addEventListener('change', () => {
        if (this._isBlocked() || !item.list) return;
        const next = structuredClone(item.list);
        if (!next[item.index]) return;
        next[item.index].enabled = item.toggle.checked;
        this._applyLoras(next);
      });
      item.select.setAttribute('aria-label', `Shared LoRA ${rowNum} model`);
      item.select.addEventListener('change', () => {
        if (this._isBlocked() || !item.list) return;
        const next = structuredClone(item.list);
        if (!next[item.index]) return;
        next[item.index].name = item.select.value;
        this._applyLoras(next);
      });
      item.smInput.type = 'number';
      item.smInput.step = '0.05';
      item.smInput.min = '-5';
      item.smInput.max = '5';
      item.smInput.addEventListener('change', () => {
        if (this._isBlocked() || !item.list) return;
        const val = Number(item.smInput.value);
        if (!Number.isFinite(val)) return;
        const next = structuredClone(item.list);
        if (!next[item.index]) return;
        next[item.index].strength_model = val;
        this._applyLoras(next);
      });
      item.smWrap.append(item.smLabel, item.smInput);

      item.scInput.type = 'number';
      item.scInput.step = '0.05';
      item.scInput.min = '-5';
      item.scInput.max = '5';
      item.scInput.placeholder = 'Optional';
      item.scInput.addEventListener('change', () => {
        if (this._isBlocked() || !item.list) return;
        const next = structuredClone(item.list);
        if (!next[item.index]) return;
        if (item.scInput.value.trim() === '') delete next[item.index].strength_clip;
        else {
          const val = Number(item.scInput.value);
          if (!Number.isFinite(val)) return;
          next[item.index].strength_clip = val;
        }
        this._applyLoras(next);
      });
      item.scWrap.append(item.scLabel, item.scInput);

      item.removeBtn = btn('Remove', 'Remove this LoRA from all selected clips', () => {
        if (this._isBlocked() || !item.list) return;
        const next = structuredClone(item.list);
        next.splice(item.index, 1);
        this._applyLoras(next);
      });
      item.row.append(item.toggle, item.select, item.weightBadge, item.smWrap, item.scWrap, item.removeBtn);
      this._loraRowPool.push(item);
    }
    return this._loraRowPool[index];
  }

  render() {
    const editor = this.editor;
    const indices = selectedBoxIndices(editor.state, editor.selectedIds);
    const summary = summarizeBulkSelection(editor.state, indices);
    const lockInfo = this._selectionLockInfo(indices);
    const blocked = this._isBlocked(lockInfo);
    const hasClipboard = Boolean(editor.attributeClipboard);
    if (this.lockBannerEl) {
      if (lockInfo.allLocked) {
        this.lockBannerEl.hidden = false;
        this.lockBannerEl.classList.toggle('is-all-locked', true);
        setText(this.lockBannerEl, `Locked: ${lockInfo.message}`);
      } else if (lockInfo.lockedIndices.length > 0) {
        this.lockBannerEl.hidden = false;
        this.lockBannerEl.classList.toggle('is-all-locked', false);
        const countWord = `${lockInfo.lockedIndices.length} of ${indices.length} selected clip${indices.length === 1 ? '' : 's'}`;
        const verb = lockInfo.lockedIndices.length === 1 ? 'is' : 'are';
        setText(
          this.lockBannerEl,
          `${countWord} ${verb} on a locked track (${lockInfo.lockedTrackNames.join(', ')}) and will be skipped.`,
        );
      } else {
        this.lockBannerEl.hidden = true;
        setText(this.lockBannerEl, '');
      }
    }
    const readOnlyBlocked = Boolean(editor._destroyed)
      || (editor.readOnly?.length ?? 0) > 0
      || editor.promptDraftsReady?.() === false;
    const renderDisabled = readOnlyBlocked
      || Boolean(editor.batchBusy)
      || Boolean(editor.queuing)
      || Boolean(editor.host?.feeding?.())
      || editor.host?.hasVideo?.() === false;

    setText(this.countBadge, String(summary.count));
    setText(this.titleLabel, `${summary.count} clips selected`);

    this.copyBtn.disabled = summary.count === 0;
    this.pasteBtn.disabled = blocked || !hasClipboard || summary.count === 0;
    this.duplicateBtn.disabled = blocked || summary.count === 0;
    this.renderBtn.disabled = renderDisabled || summary.count === 0;
    this.clearBtn.disabled = summary.count <= 1;

    this._syncNotice();

    // Length & exact length
    const allImported = summary.nonImported.length === 0;
    const noFramesEligible = summary.framesEligible.length === 0;
    const noExactEligible = summary.exactEligible.length === 0;
    this.framesInput.disabled = blocked || noFramesEligible;
    if (allImported) {
      this.framesInput.value = '';
      this.framesInput.placeholder = 'Imported';
    } else if (noFramesEligible) {
      this.framesInput.value = '';
      this.framesInput.placeholder = 'Protected';
    } else if (summary.frames.mixed) {
      this.framesInput.value = '';
      this.framesInput.placeholder = 'Mixed';
    } else {
      this.framesInput.placeholder = '';
      this.framesInput.value = String(summary.frames.value ?? '');
    }
    this.exactInput.disabled = blocked || noExactEligible;
    this.exactInput.indeterminate = !noExactEligible && summary.exact.mixed;
    this.exactInput.checked = !noExactEligible && !summary.exact.mixed && Boolean(summary.exact.value);
    const lengthHints = [];
    if (summary.importedCount > 0) {
      lengthHints.push(
        allImported
          ? 'All selected clips are imported; length cannot be changed.'
          : `${summary.importedCount} imported clip${summary.importedCount === 1 ? '' : 's'} will be skipped for length edits.`,
      );
    }
    if (summary.protectedLengthCount > 0) {
      lengthHints.push(
        `${summary.protectedLengthCount} trimmed/retimed/take-pinned clip${summary.protectedLengthCount === 1 ? '' : 's'} will be skipped for length edits to preserve non-destructive edits.`,
      );
    }
    if (summary.editableFreezeCount > 0) {
      lengthHints.push(
        `${summary.editableFreezeCount} freeze-frame clip${summary.editableFreezeCount === 1 ? '' : 's'} will update hold duration only (exact length skipped).`,
      );
    }
    if (lengthHints.length) {
      this.importedHint.hidden = false;
      setText(this.importedHint, lengthHints.join(' '));
    } else {
      this.importedHint.hidden = true;
    }

    // Speed & reverse
    const noRetimeEligible = summary.retimeEligible.length === 0;
    const retimeDisabled = blocked || noRetimeEligible;
    this.retimeSpeedSelect.disabled = retimeDisabled;
    if (noRetimeEligible) {
      this.retimeSpeedMixedOpt.hidden = true;
      this.retimeSpeedMixedOpt.disabled = true;
      this.retimeSpeedSelect.value = '1';
    } else if (summary.speed.mixed) {
      this.retimeSpeedMixedOpt.hidden = false;
      this.retimeSpeedMixedOpt.disabled = false;
      this.retimeSpeedSelect.value = MIXED_SENTINEL;
    } else {
      this.retimeSpeedMixedOpt.hidden = true;
      this.retimeSpeedMixedOpt.disabled = true;
      const matchedPreset = model.CLIP_SPEED_PRESETS.find((p) => Math.abs(p - summary.speed.value) < 1e-6);
      this.retimeSpeedSelect.value = matchedPreset !== undefined ? String(matchedPreset) : 'custom';
    }
    this.retimeSpeedInput.disabled = retimeDisabled;
    this._syncBulkRetimeSpeedInput(summary, {
      preserveUncommitted: true,
      selectionKey: this._selectionKey(indices),
    });
    this.retimeReverseInput.disabled = retimeDisabled;
    this.retimeReverseInput.indeterminate = !noRetimeEligible && summary.reverse.mixed;
    this.retimeReverseInput.checked = !noRetimeEligible && !summary.reverse.mixed && Boolean(summary.reverse.value);
    const hasNonDefaultSpeed = !noRetimeEligible && (summary.speed.mixed || summary.speed.value !== model.DEFAULT_CLIP_SPEED);
    this.retimePitchInput.disabled = retimeDisabled || !hasNonDefaultSpeed;
    this.retimePitchInput.indeterminate = !noRetimeEligible && hasNonDefaultSpeed && summary.audio_pitch_preserve.mixed;
    this.retimePitchInput.checked = !noRetimeEligible && (!hasNonDefaultSpeed || (!summary.audio_pitch_preserve.mixed && Boolean(summary.audio_pitch_preserve.value)));
    const anyRetimed = summary.retimeEligible.some((idx) => model.isClipRetimed(editor.state.boxes[idx]));
    this.retimeResetBtn.disabled = retimeDisabled || !anyRetimed;
    if (summary.retimeFreezeCount > 0) {
      this.retimeHint.hidden = false;
      setText(
        this.retimeHint,
        noRetimeEligible
          ? 'All selected clips are freeze-frame clips; speed & reverse is unavailable.'
          : `${summary.retimeFreezeCount} freeze-frame clip${summary.retimeFreezeCount === 1 ? '' : 's'} will be skipped for speed & reverse.`,
      );
    } else {
      this.retimeHint.hidden = true;
    }

    // Cut / Join
    const noJoinEligible = summary.joinEligible.length === 0;
    const showTransition = Boolean(editor.state.bible || (!summary.joinKind.mixed && summary.joinKind.value === 'transition'));
    this.joinTransitionOpt.hidden = !showTransition;
    this.joinTransitionOpt.disabled = !showTransition;
    this.joinSelect.disabled = blocked || noJoinEligible;
    this.joinMixedOpt.hidden = !summary.joinKind.mixed;
    this.joinMixedOpt.disabled = !summary.joinKind.mixed;
    this.joinSelect.value = summary.joinKind.mixed ? MIXED_SENTINEL : (summary.joinKind.value ?? 'continue');
    const joinHints = [];
    if (summary.includesFirstClip) {
      joinHints.push(
        tracks.enabled(editor.state)
          ? `${summary.trackStartCount} track-start clip${summary.trackStartCount === 1 ? '' : 's'} will be skipped for cut/join edits.`
          : 'Clip 1 has no predecessor and will be skipped for cut/join edits.',
      );
    }
    if (summary.gapPrecededCount > 0) {
      joinHints.push(
        `${summary.gapPrecededCount} gap-preceded clip${summary.gapPrecededCount === 1 ? '' : 's'} can use Cut/New scene only (Continue/Transition skipped).`,
      );
    }
    if (joinHints.length) {
      this.firstClipHint.hidden = false;
      setText(this.firstClipHint, joinHints.join(' '));
    } else {
      this.firstClipHint.hidden = true;
    }

    // Seed
    this.seedModeSelect.disabled = blocked;
    this.seedMixedOpt.hidden = !summary.seed_mode.mixed;
    this.seedMixedOpt.disabled = !summary.seed_mode.mixed;
    this.seedModeSelect.value = summary.seed_mode.mixed ? MIXED_SENTINEL : (summary.seed_mode.value ?? 'fixed');
    this.rollSeedsBtn.disabled = blocked;

    // Visual memory
    const showCast = Boolean(editor.state.bible || (!summary.memory.mixed && summary.memory.value === 'cast'));
    this.memoryCastOpt.hidden = !showCast;
    this.memoryCastOpt.disabled = !showCast;
    this.memorySelect.disabled = blocked;
    this.memoryMixedOpt.hidden = !summary.memory.mixed;
    this.memoryMixedOpt.disabled = !summary.memory.mixed;
    this.memorySelect.value = summary.memory.mixed ? MIXED_SENTINEL : (summary.memory.value ?? 'off');

    // FLF2VA
    this.flfInput.disabled = blocked;
    this.flfInput.indeterminate = summary.flf_refmods.mixed;
    this.flfInput.checked = !summary.flf_refmods.mixed && Boolean(summary.flf_refmods.value);

    // Clip enabled / disabled
    this.enabledInput.disabled = blocked;
    this.enabledInput.indeterminate = summary.disabled.mixed;
    this.enabledInput.checked = !summary.disabled.mixed && !summary.disabled.value;

    // Color label
    const colorMixed = summary.color.mixed;
    const commonColor = colorMixed ? '' : (summary.color.value || '');
    const anyHasColor = colorMixed || Boolean(commonColor);
    for (const swatch of this.colorSwatches ?? []) {
      const active = !colorMixed && Boolean(commonColor) && swatch.dataset.bulkColor?.toUpperCase() === commonColor;
      swatch.setAttribute('aria-pressed', String(active));
      swatch.disabled = blocked;
    }
    if (this.colorClearBtn) {
      this.colorClearBtn.disabled = blocked || !anyHasColor;
    }
    if (this.colorStatusEl) {
      this.colorStatusEl.classList.toggle('is-mixed', colorMixed);
      setText(
        this.colorStatusEl,
        colorMixed
          ? 'Mixed colors'
          : (commonColor ? model.clipColorName(commonColor) : 'None'),
      );
    }

    // Clip LoRAs
    const noLoraEligible = summary.loraEligible.length === 0;
    const commonLoras = summary.lora_overrides.mixed ? [] : summary.lora_overrides.value;
    if (commonLoras.length) editor.ensureLorasLoaded?.();
    const loraBusy = Boolean(this._loraAddPending || editor.loraLoading);
    if (editor.loraError) {
      this.loraErrorEl.hidden = false;
      setText(this.loraErrorEl, editor.loraError);
    } else {
      this.loraErrorEl.hidden = true;
    }
    setText(this.loraAddBtn, loraBusy ? 'Loading LoRAs…' : '+ Add LoRA');
    setText(this.loraReplaceBtn, loraBusy ? 'Loading LoRAs…' : 'Add shared LoRA');
    if (loraBusy) {
      this.loraAddBtn.setAttribute('aria-busy', 'true');
      this.loraReplaceBtn.setAttribute('aria-busy', 'true');
    } else {
      this.loraAddBtn.removeAttribute('aria-busy');
      this.loraReplaceBtn.removeAttribute('aria-busy');
    }
    const choices = editor.loraChoices ?? [];
    const weights = typeof editor.continuityWeights === 'function'
      ? editor.continuityWeights()
      : (typeof editor.host?.continuityWeights === 'function' ? editor.host.continuityWeights() : null);
    const choicesLoaded = Array.isArray(editor.loraChoices) && !editor.loraLoading;
    const normalizedChoices = buildLoraChoiceSet(choices);

    let hasAnyLoras = false;
    if (summary.lora_overrides.mixed) {
      hasAnyLoras = true;
      this.loraMixedRow.hidden = false;
      this.loraListEl.hidden = true;
      this.loraMissingEl.hidden = true;
      this.loraActionsRow.hidden = true;
      this.loraReplaceBtn.disabled = blocked || noLoraEligible || loraBusy;
      this.loraClearMixedBtn.disabled = blocked || noLoraEligible;
    } else {
      this.loraMixedRow.hidden = true;
      this.loraListEl.hidden = false;
      this.loraActionsRow.hidden = false;
      const common = commonLoras;
      hasAnyLoras = common.length > 0;
      const missingNames = [];
      const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
      const rows = [];
      for (let i = 0; i < common.length; i += 1) {
        const entry = common[i];
        const item = this._acquireLoraRow(i);
        const rowNum = i + 1;
        const toggleLabel = `Enable shared LoRA ${rowNum}`;
        const selectLabel = `Shared LoRA ${rowNum} model`;
        item.list = common;
        item.index = i;
        if (item.toggle.getAttribute('aria-label') !== toggleLabel) item.toggle.setAttribute('aria-label', toggleLabel);
        if (item.select.getAttribute('aria-label') !== selectLabel) item.select.setAttribute('aria-label', selectLabel);
        item.toggle.checked = entry.enabled !== false;
        item.toggle.disabled = blocked || noLoraEligible;
        item.select.disabled = blocked || noLoraEligible;
        const resolved = resolveLoraOptions(entry.name, choices, {
          loading: Boolean(editor.loraLoading),
          loaded: choicesLoaded,
          normalizedChoices,
        });
        if (resolved.isMissing && !missingNames.includes(entry.name)) missingNames.push(entry.name);
        item.row.classList.toggle('is-missing', resolved.isMissing);
        item.select.classList.toggle('is-missing', resolved.isMissing);
        item.optSig = syncLoraSelectOptions(item.select, item.optSig, resolved);
        const matchedWeight = findContinuityWeight(weights, entry.name, { kind: 'dit_lora' });
        const badgeInfo = describeContinuityLoraBadge(matchedWeight, { isMissingFromLoras: resolved.isMissing });
        if (badgeInfo) {
          item.weightBadge.hidden = false;
          const badgeClass = `h3ct-lora-weight-badge is-${badgeInfo.tone}`;
          if (item.weightBadge.className !== badgeClass) item.weightBadge.className = badgeClass;
          setText(item.weightBadge, badgeInfo.label);
          if (item.weightBadge.title !== badgeInfo.title) item.weightBadge.title = badgeInfo.title;
        } else {
          item.weightBadge.hidden = true;
        }
        const desiredSm = String(entry.strength_model ?? 1.0);
        item.smInput.disabled = blocked || noLoraEligible;
        if (activeEl !== item.smInput && item.smInput.value !== desiredSm) item.smInput.value = desiredSm;
        const desiredSc = entry.strength_clip !== undefined ? String(entry.strength_clip) : '';
        item.scInput.disabled = blocked || noLoraEligible;
        if (activeEl !== item.scInput && item.scInput.value !== desiredSc) item.scInput.value = desiredSc;
        item.removeBtn.disabled = blocked || noLoraEligible;
        rows.push(item.row);
      }
      syncChildren(this.loraListEl, rows);
      if (missingNames.length) {
        this.loraMissingEl.hidden = false;
        setText(this.loraMissingEl, formatMissingLorasMessage(missingNames));
      } else {
        this.loraMissingEl.hidden = true;
      }
      this.loraAddBtn.disabled = blocked || noLoraEligible || loraBusy;
      this.loraClearBtn.disabled = blocked || noLoraEligible || common.length === 0;
    }
    this._loraCatalog.update({
      weights,
      installedLoras: normalizedChoices,
      choicesLoaded,
      disabled: blocked || noLoraEligible || loraBusy,
    });
    if (summary.loraIneligibleCount > 0) {
      this.loraHint.hidden = false;
      setText(this.loraHint, `${summary.loraIneligibleCount} imported/freeze clip${summary.loraIneligibleCount === 1 ? '' : 's'} will be skipped for LoRA edits.`);
    } else {
      this.loraHint.hidden = true;
    }
    if (hasAnyLoras) {
      const hasRouter = typeof editor.host?.hasClipLoraRouter === 'function' ? Boolean(editor.host.hasClipLoraRouter()) : null;
      if (hasRouter === true) editor.loraRouterNotice = '';
      const routerNodes = this._loraRouterBanner.update({
        hasRouter,
        canWire: typeof editor.host?.wireClipLoraRouter === 'function',
        disabled: blocked,
        routerNotice: editor.loraRouterNotice,
      });
      this.loraRouterWrap.hidden = routerNodes.length === 0;
      syncChildren(this.loraRouterWrap, routerNodes);
    } else {
      this.loraRouterWrap.hidden = true;
      syncChildren(this.loraRouterWrap, []);
    }
    this.moodboardBar?.render?.();
  }

  destroy() {
    this.moodboardBar?.destroy?.();
  }
}
