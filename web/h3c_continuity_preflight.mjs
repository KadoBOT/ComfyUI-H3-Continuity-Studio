// Zero-GPU pre-render sequence continuity preflight guard & 1-click undo-safe auto-fix engine.
// Mirrored 1-to-1 with h3_continuity/continuity_preflight.py.
// Pure DOM + stdlib JS (zero ComfyUI imports) so tests run directly under node --test with fake_dom.mjs.
import {createLiveAnnouncer} from './h3c_a11y.mjs?v=07682f0adb7b';
import {ensureFocusStyle} from './h3c_dom.mjs?v=59dbfd6fe908';
import {openAccessibleModalDialog} from './h3c_focus_trap.mjs?v=b350e23a78be';
import {ensureThemeStyle} from './h3c_theme.mjs?v=51de5e61ad5a';
import {loadRenderStepTiming} from './h3c_render_watch.mjs?v=d0f0d995ed54';
import * as tracks from './h3c_tracks.mjs?v=9ff01949afc2';
import {
  canAutoFetchVram,
  createVramMeter,
  fetchVramEstimate,
  findShortenableClips,
  formatVramBytes,
  lowerClipDurationsInTimeline,
  releaseLocalLlm,
} from './h3c_vram_meter.mjs?v=c37a89c6db99';

export const STYLE_ID = 'h3c-continuity-preflight-style';
let preflightDialogSeq = 0;

export const GRID = 17;
export const MIN_FRESH_FRAMES = 22;
export const MIN_CONTINUING_FRAMES = 17;
export const DEFAULT_MAX_FRAMES = 362;
export const DEFAULT_CONTEXT_FRAMES = 39;
export const DEFAULT_CLIP_SPEED = 1.0;
export const MIN_CLIP_SPEED = 0.25;
export const MAX_CLIP_SPEED = 4.0;

// FramePack metadata-only Tier-1 landmark selection constants (mirroring framepack_memory.py)
const FP_MAX_TIER1_LANDMARKS = 6;
const FP_RECENCY_HALF_LIFE = 12.0;
const FP_RECENCY_FLOOR = 0.25;
const FP_NOVELTY_WEIGHT = 0.55;
const FP_ENTITY_WEIGHT = 0.65;
const FP_RECENCY_WEIGHT = 0.25;
const FP_PIN_BONUS = 1.0;
const FP_RECENCY_TABLE = Float64Array.from({length: 2049}, (_, d) => (
  FP_RECENCY_FLOOR + (1.0 - FP_RECENCY_FLOOR) * (2.0 ** (-(Math.max(1, d) - 1.0) / FP_RECENCY_HALF_LIFE))
));

const REVEAL_CAMERA_MOVEMENT_IDS = new Set([
  'move-lateral-reveal',
  'move-pan',
  'move-whip-pan',
  'move-backward-track',
  'move-arc-180',
  'move-orbit-360',
  'move-drone',
  'move-crane',
]);

const REVEAL_CAMERA_MOVEMENTS = new Set([
  'pull out',
  'dolly out',
  'zoom out',
  'backward tracking',
  'pan left',
  'pan right',
  'whip-pan',
  'lateral reveal left',
  'lateral reveal right',
  '180° arc',
  'orbit',
  'reverse orbit',
  'crane up',
  'drone aerial',
]);

const ISOLATION_CAMERA_MOVEMENTS = new Set([
  'push in',
  'dolly in',
  'zoom in',
  'crash zoom',
  'snap zoom',
]);

// Keep regex patterns 1:1 aligned with h3_continuity/continuity_preflight.py.
const ENTRANCE_OR_REVEAL_RE = new RegExp(
  '\\b(?:'
  + 'enter(?:s|ing|ed)?|arrive(?:s|d|ing)?|approach(?:es|ed|ing)?|emerge(?:s|d|ing)?|'
  + 'join(?:s|ed|ing)?|reveal(?:s|ed|ing)?|uncover(?:s|ed|ing)?|discover(?:s|ed|ing)?|'
  + 'appear(?:s|ed|ing)?(?:\\s+(?:in|at|on|by|near|behind|beside|from|through|inside|outside|out\\s+of|into|within)\\b|(?=\\s*(?:$|[.,;!?])))|'
  + '(?:walk(?:s|ing|ed)?|step(?:s|ping|ped)?|come(?:s|ing)?|came|burst(?:s|ing)?|rush(?:es|ed|ing)?|'
  + 'run(?:s|ning)?|ran|stride(?:s|d|ing)?|strode|slip(?:s|ping|ped)?|pop(?:s|ping|ped)?)'
  + '\\s+(?:in|into|onto|through|out|up|over|forward|around|toward|towards|from)\\b|'
  + 'show(?:s|n|ing|ed)?\\s+up|'
  + 'turn(?:s|ed|ing)?\\s+(?:the\\s+corner|around|to\\s+face|to\\s+see|toward|towards)\\b|'
  + 'open(?:s|ed|ing)?\\s+the\\s+door\\b|through\\s+the\\s+door(?:way)?\\b|'
  + 'into\\s+(?:the\\s+)?(?:frame|view|shot|room|hall|office|scene)\\b|'
  + 'from\\s+off[- ]?screen\\b|off[- ]?screen\\s+entrance\\b|'
  + 'pan(?:s|ned|ning)?\\s+(?:to|left|right|across|over)\\b|whip[- ]?pan(?:s|ned|ning)?\\b|'
  + 'tilt(?:s|ed|ing)?\\s+(?:up|down|to)\\b|pull(?:s|ed|ing)?\\s+(?:back|out)\\b|'
  + 'dolly(?:ing)?\\s+out\\b|dollies\\s+out\\b|zoom(?:s|ed|ing)?\\s+out\\b|'
  + 'crane(?:s|d|ing)?\\s+(?:up|down)\\b|track(?:s|ed|ing)?\\s+(?:back|backward|sideways|left|right)\\b|'
  + 'lateral\\s+reveal\\b|cut(?:s|ting)?\\s+to\\s+(?:reveal|show)\\b'
  + ')',
  'i',
);

const EXIT_RE = new RegExp(
  '\\b(?:'
  + 'exit(?:s|ed|ing)?|depart(?:s|ed|ing)?|disappear(?:s|ed|ing)?|vanish(?:es|ed|ing)?|'
  + 'leave(?:s)?|leaving|'
  + 'left\\s+(?:the\\s+)?(?:room|frame|shot|scene|table|desk|house|building|area)\\b|'
  + '(?:walk(?:s|ing|ed)?|step(?:s|ping|ped)?|run(?:s|ning)?|ran|rush(?:es|ed|ing)?|slip(?:s|ping|ped)?|head(?:s|ed|ing)?)'
  + '\\s+(?:out|away|off)\\b|'
  + 'out\\s+of\\s+(?:the\\s+)?(?:frame|view|shot|room|scene)\\b|off[- ]?screen\\b|'
  + 'close(?:s|d|ing)?\\s+the\\s+door\\s+behind\\b'
  + ')',
  'i',
);

const ISOLATION_RE = new RegExp(
  '\\b(?:'
  + 'extreme\\s+close[- ]?up|medium\\s+close[- ]?up|close[- ]?up|ECU|MCU|macro(?:\\s+shot)?|'
  + 'tight\\s+(?:on|shot|framing|close[- ]?up)|single\\s+(?:on|shot)|solo\\s+shot|'
  + 'push(?:es|ed|ing)?\\s+in|dolly(?:ing)?\\s+in|dollies\\s+in|zoom(?:s|ed|ing)?\\s+in|'
  + 'crash\\s+zoom|snap\\s+zoom|pan(?:s|ned|ning)?\\s+away|turn(?:s|ed|ing)?\\s+away|'
  + 'rack(?:s|ed|ing)?\\s+focus'
  + ')\\b',
  'i',
);

const SUBJECT_DEF_LINE_RE = /^[ \t]*(<Subject [1-9]\d*>)\s+is\s+(.+?)[ \t]*$/gim;
const SUBJECT_TAG_FULL_RE = /^<Subject ([1-9]\d*)>$/i;
const SUBJECT_TAG_SCAN_RE = /<Subject ([1-9]\d*)>/gi;
const VISUAL_SLOT_FULL_RE = /^@?((?:image|video)[1-9]\d*)$/i;
const VISUAL_SLOT_SCAN_RE = /@?((?:image|video)[1-9]\d*)\b/i;
const IMAGE_MENTION_RE = /(?<![\w@])@(image[1-9]\d*)\b/gi;
const IMAGE_SLOT_FULL_RE = /^image[1-9]\d*$/i;

const RULE_ORDER = {
  timing_grid_conflict: 1,
  upstream_prerequisite_missing: 2,
  disconnected_same_scene_cut: 3,
  same_scene_place_drop: 4,
  same_scene_place_jump: 5,
  unannounced_subject_pop_in: 6,
  same_scene_cast_drop: 7,
  vram_headroom: 8,
};

const KIND_BADGE_LABELS = {
  disconnected_same_scene_cut: 'Disconnected cut',
  same_scene_place_drop: 'Place dropped',
  same_scene_place_jump: 'Location jump',
  unannounced_subject_pop_in: 'Subject pop-in',
  same_scene_cast_drop: 'Cast drop',
  upstream_prerequisite_missing: 'Upstream clip',
  timing_grid_conflict: 'Timing grid',
};

const CSS = `
.h3ccp-guard {
  display: flex; flex-direction: column; gap: 8px;
  padding: 10px 12px; border-radius: 7px;
  border: 1px solid var(--h3c-warning-border);
  background: var(--h3c-warning-surface);
  color: var(--h3c-text); font-size: 12px; line-height: 1.4;
}
.h3ccp-guard-error {
  border-color: var(--h3c-danger-surface-border);
  background: var(--h3c-danger-surface);
}
.h3ccp-guard-resolved {
  border-color: var(--h3c-success-border);
  background: var(--h3c-success-surface);
}
.h3ccp-head {
  display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
}
.h3ccp-title-row {
  display: flex; align-items: center; gap: 6px; flex-wrap: wrap;
}
.h3ccp-title {
  font-weight: 600; font-size: 12.5px; color: var(--h3c-warning-text);
}
.h3ccp-guard-error .h3ccp-title { color: var(--h3c-danger-text); }
.h3ccp-guard-resolved .h3ccp-title { color: var(--h3c-success-text); }
.h3ccp-pill {
  display: inline-flex; align-items: center; padding: 1px 6px; border-radius: 999px;
  font-size: 11px; font-weight: 600; line-height: 1.35;
  border: 1px solid var(--h3c-warning-border); background: var(--h3c-warning-surface); color: var(--h3c-warning-text);
}
.h3ccp-pill-error {
  border-color: var(--h3c-danger-surface-border); background: var(--h3c-danger-surface); color: var(--h3c-danger-text);
}
.h3ccp-pill-ok {
  border-color: var(--h3c-success-border); background: var(--h3c-success-surface); color: var(--h3c-success-text);
}
.h3ccp-list {
  display: flex; flex-direction: column; gap: 6px;
  max-height: 176px; overflow-y: auto;
}
.h3ccp-item {
  display: flex; flex-direction: column; gap: 3px;
  padding: 7px 9px; border-radius: 5px;
  border: 1px solid var(--h3c-border); background: var(--h3c-bg);
}
.h3ccp-item-error {
  border-color: var(--h3c-danger-surface-border);
}
.h3ccp-item-top {
  display: flex; align-items: center; gap: 6px; flex-wrap: wrap;
}
.h3ccp-clip-tag {
  font-weight: 600; color: var(--h3c-text-strong);
}
.h3ccp-kind-badge {
  display: inline-flex; align-items: center; padding: 1px 5px; border-radius: 4px;
  font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.03em;
  border: 1px solid var(--h3c-warning-border); background: var(--h3c-warning-surface); color: var(--h3c-warning-text);
}
.h3ccp-item-error .h3ccp-kind-badge {
  border-color: var(--h3c-danger-surface-border); background: var(--h3c-danger-surface); color: var(--h3c-danger-text);
}
.h3ccp-fix-badge {
  display: inline-flex; align-items: center; padding: 1px 6px; border-radius: 4px;
  font-size: 11px; font-weight: 500;
  border: 1px solid var(--h3b-pressed-line); background: var(--h3c-accent-surface); color: var(--h3c-accent-text);
}
.h3ccp-msg { color: var(--h3c-text); }
.h3ccp-hint { color: var(--h3c-text-muted); font-size: 11.5px; }
.h3ccp-applied-summary { color: var(--h3c-success-text); font-size: 12px; }
.h3ccp-actions {
  display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
}
.h3ccp-actions-left, .h3ccp-actions-right {
  display: flex; align-items: center; gap: 6px; flex-wrap: wrap;
}
.h3ccp-btn {
  display: inline-flex; align-items: center; justify-content: center;
  min-height: 28px; padding: 4px 10px; border-radius: 5px;
  border: 1px solid var(--h3b-line); background: var(--h3b-bg); color: var(--h3b-text);
  font: 500 12px/1.25 system-ui, sans-serif; cursor: pointer; white-space: nowrap;
}
.h3ccp-btn:hover:not(:disabled) { background: var(--h3b-hover); border-color: var(--h3b-hover-line); }
.h3ccp-btn:focus-visible { outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset, 1px); }
.h3ccp-btn:disabled { opacity: 0.45; cursor: default; }
.h3ccp-btn-autofix {
  background: var(--h3b-accent); border-color: var(--h3b-accent-line); color: var(--h3c-text-on-accent); font-weight: 600;
}
.h3ccp-btn-autofix:hover:not(:disabled) { background: var(--h3b-accent-hover); border-color: var(--h3b-accent-hover-line); }
.h3ccp-toggle {
  display: inline-flex; align-items: center; gap: 5px;
  min-height: 26px; padding: 3px 8px; border-radius: 5px;
  border: 1px solid var(--h3c-border); background: var(--h3c-surface); color: var(--h3c-text-muted);
  font: 500 11.5px/1.2 system-ui, sans-serif; cursor: pointer;
}
.h3ccp-toggle[aria-pressed="true"] {
  border-color: var(--h3b-pressed-line); background: var(--h3c-accent-surface); color: var(--h3c-accent-text);
}
.h3ccp-toggle:focus-visible { outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset, 1px); }

.h3ccp-dialog:not([open]) { display: none; }
.h3ccp-dialog[open] {
  position: fixed; inset: 0; margin: auto; padding: 0;
  width: min(560px, calc(100vw - 32px)); max-width: calc(100vw - 32px);
  max-height: min(640px, 84dvh);
  display: flex; flex-direction: column; overflow: hidden;
  background: var(--h3c-surface); color: var(--h3c-text);
  border: 1px solid var(--h3c-border-strong); border-radius: var(--h3c-dialog-radius);
  font: 14px/1.45 system-ui, sans-serif;
  box-shadow: var(--h3c-dialog-shadow);
}
.h3ccp-dialog:modal { overscroll-behavior: contain; }
.h3ccp-dialog::backdrop {
  background: var(--h3c-backdrop);
  backdrop-filter: var(--h3c-backdrop-blur);
  overflow: hidden;
  overscroll-behavior: contain;
}
.h3ccp-dialog * { box-sizing: border-box; }
.h3ccp-dialog [hidden] { display: none !important; }
.h3ccp-dialog-head {
  flex: 0 0 auto; display: flex; align-items: flex-start; justify-content: space-between; gap: 12px;
  padding: 16px 20px 14px; border-bottom: 1px solid var(--h3c-border-strong);
  background: var(--h3c-surface);
}
.h3ccp-dialog-title {
  margin: 0; font-size: 15px; font-weight: 600; line-height: 1.3;
  color: var(--h3c-text-strong);
}
.h3ccp-dialog-subtitle {
  margin: 3px 0 0; font-size: 12px; color: var(--h3c-text-muted);
}
.h3ccp-dialog-close {
  flex: 0 0 auto; min-width: 28px; min-height: 28px; padding: 0 6px;
  border: 1px solid transparent; border-radius: var(--h3c-control-radius);
  background: transparent; color: var(--h3c-text-muted); font-size: 18px; line-height: 1; cursor: pointer;
}
.h3ccp-dialog-close:hover {
  background: var(--h3b-hover); color: var(--h3c-text-strong);
}
.h3ccp-dialog-close:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset);
}
.h3ccp-dialog-body {
  flex: 1 1 auto; min-height: 0; overflow-y: auto;
  padding: 18px 20px; display: flex; flex-direction: column; gap: 12px;
}
.h3ccp-dialog .h3ccp-guard {
  padding: 14px; gap: 12px; border-radius: 8px;
}
.h3ccp-dialog .h3ccp-list {
  gap: 10px; max-height: 320px;
}
.h3ccp-dialog .h3ccp-item {
  padding: 10px 12px; gap: 5px; border-radius: 6px;
  border-left: 3px solid var(--h3c-warning-border);
}
.h3ccp-dialog .h3ccp-item-error {
  border-left-color: var(--h3c-danger-surface-border);
}
.h3ccp-dialog-foot {
  flex: 0 0 auto; display: flex; align-items: center; justify-content: flex-end; gap: 8px; flex-wrap: wrap;
  padding: 12px 20px; border-top: 1px solid var(--h3c-border-strong);
  background: var(--h3c-surface-low);
}
.h3ccp-dialog-btn {
  display: inline-flex; align-items: center; justify-content: center;
  min-height: 32px; padding: 5px 14px; border-radius: var(--h3c-control-radius);
  border: 1px solid var(--h3b-line); background: var(--h3b-bg); color: var(--h3b-text);
  font: 500 13px/1.25 system-ui, sans-serif; cursor: pointer; white-space: nowrap;
}
.h3ccp-dialog-btn:hover:not(:disabled) {
  background: var(--h3b-hover); border-color: var(--h3b-hover-line);
}
.h3ccp-dialog-btn:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset);
}
.h3ccp-dialog-btn:disabled { opacity: 0.45; cursor: default; }
.h3ccp-dialog-btn-primary {
  background: var(--h3b-accent); border-color: var(--h3b-accent-line);
  color: var(--h3c-text-on-accent); font-weight: 600;
}
.h3ccp-dialog-btn-primary:hover:not(:disabled) {
  background: var(--h3b-accent-hover); border-color: var(--h3b-accent-hover-line);
}
`;

export function ensureContinuityPreflightStyle() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head || document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function el(tag, className = '', text = '') {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

const isRecord = (v) => Boolean(v) && typeof v === 'object' && !Array.isArray(v);

function cleanText(value) {
  if (typeof value !== 'string') return '';
  return value.replace(/\s+/g, ' ').trim();
}

function canonicalSubjectTag(tag) {
  const trimmed = String(tag ?? '').trim();
  const match = SUBJECT_TAG_FULL_RE.exec(trimmed);
  return match ? `<Subject ${Number.parseInt(match[1], 10)}>` : trimmed;
}

function cleanSubjectDesc(text) {
  let cleaned = String(text ?? '').replace(/;\s*(?:[^;\r\n]*?\s+)?reference:\s*@?(?:image|video_audio|video|audio)\d+.*$/i, '');
  cleaned = cleaned.replace(/,?\s+(?:in|from|shown\s+in)\s+@(?:image|video_audio|video|audio)\d+/gi, '');
  cleaned = cleaned.replace(/@(?:image|video_audio|video|audio)\d+/gi, '');
  cleaned = cleanText(cleaned).replace(/[.!?]+$/, '');
  return cleaned.replace(/^[ ,;:-]+|[ ,;:-]+$/g, '');
}

function extractBibleInfo(bible) {
  const entitiesById = new Map();
  const slotToEntity = new Map();
  const rawEntities = isRecord(bible) && Array.isArray(bible.entities) ? bible.entities : null;
  if (!rawEntities) return {entitiesById, slotToEntity};
  for (const item of rawEntities) {
    if (!isRecord(item) || typeof item.id !== 'string' || !item.id.trim()) continue;
    const id = item.id.trim();
    const kind = String(item.kind || 'character').trim();
    const name = cleanText(item.name) || id;
    const basePics = Array.isArray(item.pictures)
      ? item.pictures.filter((p) => typeof p === 'string' && p.trim()).map((p) => p.trim().toLowerCase())
      : [];
    const pics = [...basePics];
    const looks = [];
    for (const lk of Array.isArray(item.looks) ? item.looks : []) {
      if (!isRecord(lk)) continue;
      const lkPics = Array.isArray(lk.pictures)
        ? lk.pictures.filter((p) => typeof p === 'string' && p.trim()).map((p) => p.trim().toLowerCase())
        : [];
      looks.push({from: typeof lk.from === 'string' ? lk.from : '', pictures: lkPics});
      pics.push(...lkPics);
    }
    const pins = (Array.isArray(item.pins) ? item.pins : [])
      .filter((pin) => isRecord(pin) && typeof pin.box === 'string' && Number.isInteger(pin.frame) && pin.frame >= 0)
      .map((pin) => ({box: pin.box, frame: pin.frame}));
    const record = {id, kind, name, base_pictures: basePics, pictures: pics, looks, pins};
    entitiesById.set(id, record);
    for (const slot of pics) {
      if (!slotToEntity.has(slot)) slotToEntity.set(slot, record);
    }
  }
  return {entitiesById, slotToEntity};
}

function normalizeSpeed(rawSpeed, freeze) {
  if (isRecord(freeze)) return DEFAULT_CLIP_SPEED;
  if (
    typeof rawSpeed === 'number'
    && Number.isFinite(rawSpeed)
    && rawSpeed >= MIN_CLIP_SPEED
    && rawSpeed <= MAX_CLIP_SPEED
  ) {
    return rawSpeed;
  }
  return DEFAULT_CLIP_SPEED;
}

function normalizeReverse(rawReverse, freeze) {
  if (isRecord(freeze)) return false;
  return Boolean(rawReverse);
}

function retimedFrames(trimmedFrames, speed) {
  if (trimmedFrames <= 0) return 0;
  const rate = Number(speed);
  if (!Number.isFinite(rate) || rate < MIN_CLIP_SPEED || rate > MAX_CLIP_SPEED || rate === 1) {
    return Math.trunc(trimmedFrames);
  }
  return Math.max(1, Math.floor(trimmedFrames / rate + 0.5));
}

export function normalizePreflightTimeline(timeline, {contextFrames = null} = {}) {
  let src = timeline;
  if (typeof src === 'string') {
    src = src.trim() ? JSON.parse(src) : {boxes: []};
  }
  if (!isRecord(src)) src = {boxes: []};

  let effCtx = contextFrames == null ? DEFAULT_CONTEXT_FRAMES : Number.parseInt(String(contextFrames), 10);
  if (contextFrames == null && Number.isInteger(src.context_frames)) {
    effCtx = src.context_frames;
  }
  if (!Number.isFinite(effCtx)) effCtx = DEFAULT_CONTEXT_FRAMES;

  const maxFrames = Number.isInteger(src.max_frames) && src.max_frames > 0 ? src.max_frames : DEFAULT_MAX_FRAMES;
  const rawTracks = Array.isArray(src.tracks) ? structuredClone(src.tracks) : null;
  const {entitiesById, slotToEntity} = extractBibleInfo(src.bible);
  const rawBoxes = Array.isArray(src.boxes) ? src.boxes : [];

  const boxes = [];
  for (let idx = 0; idx < rawBoxes.length; idx += 1) {
    const raw = rawBoxes[idx];
    if (!isRecord(raw)) continue;
    const id = String(raw.id || `box${idx + 1}`);
    let frames = MIN_FRESH_FRAMES;
    if (raw.frames != null && Number.isFinite(Number(raw.frames))) {
      frames = Math.round(Number(raw.frames));
    } else if (raw.seconds != null && Number.isFinite(Number(raw.seconds))) {
      frames = Math.round(Number(raw.seconds) * 24);
    }
    let normSched = null;
    if (isRecord(raw.schedule)) {
      const ents = Array.isArray(raw.schedule.entities)
        ? raw.schedule.entities.filter((e) => typeof e === 'string' && e).map(String)
        : [];
      const place = typeof raw.schedule.place === 'string' && raw.schedule.place ? raw.schedule.place : null;
      normSched = {entities: ents, place};
    }
    const normCast = {};
    if (isRecord(raw.cast)) {
      for (const [k, v] of Object.entries(raw.cast)) {
        if (typeof k === 'string' && typeof v === 'string' && v) {
          normCast[canonicalSubjectTag(k)] = v;
        }
      }
    }
    const patchesCount = Number.isInteger(raw.patches_count)
      ? raw.patches_count
      : (Array.isArray(raw.patches) ? raw.patches.length : 0);
    const memories = (Array.isArray(raw.memories) ? raw.memories : [])
      .filter((m) => isRecord(m) && typeof m.box === 'string')
      .map((m) => ({box: m.box, frame: Number.isInteger(m.frame) ? m.frame : 0}));

    const normFreeze = isRecord(raw.freeze) ? structuredClone(raw.freeze) : null;

    boxes.push({
      index: idx,
      number: idx + 1,
      id,
      frames,
      exact: Boolean(raw.exact),
      imported: Boolean(raw.imported),
      disabled: Boolean(raw.disabled),
      cut: Boolean(raw.cut),
      new_scene: Boolean(raw.new_scene),
      memory: String(raw.memory || 'off'),
      memories,
      loop_to_start: Boolean(raw.loop_to_start),
      prompt: typeof raw.prompt === 'string' ? raw.prompt : '',
      beat: typeof raw.beat === 'string' ? raw.beat : '',
      prompt_spec: isRecord(raw.prompt_spec) ? structuredClone(raw.prompt_spec) : null,
      schedule: normSched,
      cast: normCast,
      plate_changes: Array.isArray(raw.plate_changes) ? [...raw.plate_changes] : [],
      trim_in: Number.isInteger(raw.trim_in) && raw.trim_in > 0 ? raw.trim_in : 0,
      trim_out: Number.isInteger(raw.trim_out) ? raw.trim_out : null,
      freeze: normFreeze,
      speed: normalizeSpeed(raw.speed, normFreeze),
      reverse: normalizeReverse(raw.reverse, normFreeze),
      source_take: typeof raw.source_take === 'string' && raw.source_take ? raw.source_take : null,
      patches_count: patchesCount,
      track: typeof raw.track === 'string' ? raw.track : null,
      start: Number.isInteger(raw.start) ? raw.start : null,
    });
  }

  return {
    max_frames: maxFrames,
    context_frames: effCtx,
    tracks: rawTracks,
    has_bible: isRecord(src.bible),
    bible_entities: entitiesById,
    slot_to_entity: slotToEntity,
    boxes,
  };
}

function snapFrames(frames, fresh) {
  const offset = fresh ? 5 : 0;
  return GRID * Math.max(1, Math.round((frames - offset) / GRID)) + offset;
}

function generatedFrames(frames, fresh) {
  const offset = fresh ? 5 : 0;
  return GRID * Math.max(1, Math.ceil((frames - offset) / GRID)) + offset;
}

function frameLimits(fresh, context, maxFrames) {
  return fresh ? [MIN_FRESH_FRAMES, maxFrames] : [MIN_CONTINUING_FRAMES, maxFrames - context];
}

function isExcluded(box) {
  return Boolean(box.imported || box.disabled || box.source_take != null || box.freeze != null);
}

function buildLayout(norm) {
  const {boxes} = norm;
  const n = boxes.length;
  const isTracks = Array.isArray(norm.tracks);
  const indexById = new Map(boxes.map((b, i) => [b.id, i]));
  const trackGroups = new Map();
  const posInTrack = new Array(n).fill(0);
  const prevAny = new Array(n).fill(null);
  const nextAny = new Array(n).fill(null);

  if (!isTracks) {
    const seq = Array.from({length: n}, (_, i) => i);
    trackGroups.set('legacy', seq);
    for (let p = 0; p < n; p += 1) {
      posInTrack[p] = p;
      prevAny[p] = p > 0 ? p - 1 : null;
      nextAny[p] = p + 1 < n ? p + 1 : null;
    }
  } else {
    for (let i = 0; i < n; i += 1) {
      const key = boxes[i].track || 'v1';
      if (!trackGroups.has(key)) trackGroups.set(key, []);
      trackGroups.get(key).push(i);
    }
    for (const group of trackGroups.values()) {
      group.sort((a, b) => ((boxes[a].start ?? 0) - (boxes[b].start ?? 0)) || (a - b));
      for (let p = 0; p < group.length; p += 1) {
        const i = group[p];
        posInTrack[i] = p;
        prevAny[i] = p > 0 ? group[p - 1] : null;
        nextAny[i] = p + 1 < group.length ? group[p + 1] : null;
      }
    }
  }

  const fresh = boxes.map((b, i) => Boolean(b.cut) || (!isTracks ? i === 0 : prevAny[i] === null));
  const played = boxes.map((b, i) => ((b.exact || b.imported) ? b.frames : snapFrames(b.frames, fresh[i])));
  const visible = boxes.map((b, i) => {
    const isFreeze = isRecord(b.freeze);
    const rendered = isFreeze && Number.isInteger(b.freeze.frames) ? b.freeze.frames : played[i];
    const tIn = b.trim_in > 0 ? b.trim_in : 0;
    const tOut = b.trim_out != null ? Math.min(rendered, b.trim_out) : rendered;
    const trimmed = Math.max(0, tOut - tIn);
    return isFreeze ? trimmed : retimedFrames(trimmed, b.speed ?? DEFAULT_CLIP_SPEED);
  });

  const starts = new Array(n).fill(0);
  const ends = new Array(n).fill(0);
  if (!isTracks) {
    let cursor = 0;
    for (let i = 0; i < n; i += 1) {
      starts[i] = cursor;
      ends[i] = cursor + visible[i];
      cursor = ends[i];
    }
  } else {
    for (let i = 0; i < n; i += 1) {
      const s = boxes[i].start ?? 0;
      starts[i] = s;
      ends[i] = s + visible[i];
    }
  }

  const prevAdj = new Array(n).fill(null);
  const nextAdj = new Array(n).fill(null);
  if (!isTracks) {
    for (let i = 0; i < n; i += 1) {
      prevAdj[i] = prevAny[i];
      nextAdj[i] = nextAny[i];
    }
  } else {
    for (let i = 0; i < n; i += 1) {
      const pa = prevAny[i];
      const na = nextAny[i];
      prevAdj[i] = pa != null && ends[pa] === starts[i] ? pa : null;
      nextAdj[i] = na != null && ends[i] === starts[na] ? na : null;
    }
  }

  let firstClipIdx = null;
  let renderOrder = [];
  if (n > 0) {
    if (!isTracks) {
      firstClipIdx = 0;
      renderOrder = Array.from({length: n}, (_, i) => i);
    } else {
      const trackRank = new Map();
      (norm.tracks ?? []).forEach((t, rank) => {
        if (isRecord(t) && t.id != null) trackRank.set(String(t.id), rank);
      });
      renderOrder = Array.from({length: n}, (_, i) => i).sort((a, b) => (
        (starts[a] - starts[b])
        || ((trackRank.get(boxes[a].track ?? '') ?? 999) - (trackRank.get(boxes[b].track ?? '') ?? 999))
        || (a - b)
      ));
      firstClipIdx = renderOrder[0] ?? null;
    }
  }

  const activePrevSameScene = new Array(n).fill(null);
  for (const group of trackGroups.values()) {
    let lastActiveInScene = null;
    for (let p = 0; p < group.length; p += 1) {
      const i = group[p];
      const b = boxes[i];
      if (p === 0 || (b.cut && b.new_scene)) {
        lastActiveInScene = null;
      }
      activePrevSameScene[i] = lastActiveInScene;
      if (!b.disabled) {
        lastActiveInScene = i;
      }
    }
  }

  return {
    isTracks,
    indexById,
    trackGroups,
    posInTrack,
    prevAny,
    activePrevSameScene,
    nextAny,
    prevAdj,
    nextAdj,
    fresh,
    played,
    visible,
    starts,
    ends,
    firstClipIdx,
    renderOrder,
  };
}

function trackSliceFor(norm, layout, index) {
  if (!layout.isTracks) {
    return Array.from({length: index + 1}, (_, i) => i);
  }
  const key = norm.boxes[index].track || 'v1';
  const group = layout.trackGroups.get(key) ?? [];
  return group.slice(0, layout.posInTrack[index] + 1);
}

function collectBoxTextAndCamera(box) {
  const parts = [box.prompt || '', box.beat || ''];
  const moveIds = new Set();
  const movements = new Set();
  const shotSizes = new Set();
  const spec = box.prompt_spec;
  if (isRecord(spec)) {
    if (typeof spec.summary === 'string') parts.push(spec.summary);
    for (const shot of Array.isArray(spec.shots) ? spec.shots : []) {
      if (!isRecord(shot)) continue;
      if (typeof shot.transition === 'string') parts.push(shot.transition);
      if (isRecord(shot.composition)) {
        if (typeof shot.composition.shot_size === 'string') {
          shotSizes.add(shot.composition.shot_size.trim().toLowerCase());
          parts.push(shot.composition.shot_size);
        }
        if (typeof shot.composition.framing === 'string') parts.push(shot.composition.framing);
      }
      if (isRecord(shot.subject_state)) {
        for (const k of ['summary', 'gaze', 'expression', 'posture', 'hands']) {
          if (typeof shot.subject_state[k] === 'string') parts.push(shot.subject_state[k]);
        }
      }
      if (isRecord(shot.action_chain)) {
        for (const k of ['initial_state', 'trigger', 'primary_action', 'displacement', 'contact_or_reaction', 'final_state']) {
          if (typeof shot.action_chain[k] === 'string') parts.push(shot.action_chain[k]);
        }
        for (const extra of Array.isArray(shot.action_chain.additional_actions) ? shot.action_chain.additional_actions : []) {
          if (typeof extra === 'string') parts.push(extra);
        }
      }
      if (isRecord(shot.camera_chain)) {
        for (const k of ['movement_id', 'secondary_movement_id']) {
          if (typeof shot.camera_chain[k] === 'string' && shot.camera_chain[k].trim()) {
            moveIds.add(shot.camera_chain[k].trim().toLowerCase());
          }
        }
        for (const k of ['movement', 'secondary_movement']) {
          if (typeof shot.camera_chain[k] === 'string' && shot.camera_chain[k].trim()) {
            movements.add(shot.camera_chain[k].trim().toLowerCase());
            parts.push(shot.camera_chain[k]);
          }
        }
        for (const k of ['position', 'direction', 'secondary_direction', 'focus']) {
          if (typeof shot.camera_chain[k] === 'string') parts.push(shot.camera_chain[k]);
        }
      }
      if (isRecord(shot.continuity)) {
        for (const k of ['continuity', 'recovery']) {
          if (typeof shot.continuity[k] === 'string') parts.push(shot.continuity[k]);
        }
      }
    }
  }
  return {
    text: parts.filter(Boolean).join('\n'),
    moveIds,
    movements,
    shotSizes,
  };
}

export function hasEntranceOrRevealCue(box) {
  const {text, moveIds, movements} = collectBoxTextAndCamera(box);
  for (const id of moveIds) {
    if (REVEAL_CAMERA_MOVEMENT_IDS.has(id)) return true;
  }
  for (const move of movements) {
    if (REVEAL_CAMERA_MOVEMENTS.has(move)) return true;
  }
  return ENTRANCE_OR_REVEAL_RE.test(text);
}

export function hasExitCue(box) {
  const {text} = collectBoxTextAndCamera(box);
  return EXIT_RE.test(text);
}

export function hasIsolationFramingCue(box) {
  const {text, movements, shotSizes} = collectBoxTextAndCamera(box);
  for (const move of movements) {
    if (ISOLATION_CAMERA_MOVEMENTS.has(move)) return true;
  }
  for (const s of shotSizes) {
    if (s.includes('close') || s === 'ecu' || s === 'mcu' || s === 'macro') return true;
  }
  return ISOLATION_RE.test(text);
}

export function extractClipSubjects(norm, boxIndex) {
  const box = norm.boxes[boxIndex];
  const bibleEntities = norm.bible_entities;
  const slotToEntity = norm.slot_to_entity;
  const nameToEntity = new Map();
  for (const ent of bibleEntities.values()) {
    if (ent.kind === 'character' && ent.name) {
      nameToEntity.set(ent.name.toLowerCase(), ent);
    }
  }

  const found = [];
  const seenKeys = new Set();
  const boundTags = new Set();
  const add = (key, label) => {
    if (seenKeys.has(key)) return;
    seenKeys.add(key);
    found.push({key, label});
  };

  // 1. Scheduled Cast entities
  if (isRecord(box.schedule)) {
    for (const entId of box.schedule.entities ?? []) {
      const ent = bibleEntities.get(entId);
      if (ent && (ent.kind === 'place' || ent.kind === 'prop')) continue;
      add(`entity:${entId}`, ent ? ent.name : entId);
    }
  }

  // 2. Explicit box.cast bindings
  for (const [tag, entId] of Object.entries(box.cast ?? {})) {
    boundTags.add(canonicalSubjectTag(tag));
    const ent = bibleEntities.get(entId);
    if (ent && (ent.kind === 'place' || ent.kind === 'prop')) continue;
    add(`entity:${entId}`, ent ? ent.name : `${tag} (${entId})`);
  }

  // 3. Structured prompt subject_definitions
  if (isRecord(box.prompt_spec) && Array.isArray(box.prompt_spec.subject_definitions)) {
    for (const sdef of box.prompt_spec.subject_definitions) {
      if (!isRecord(sdef)) continue;
      const rawTarget = cleanText(sdef.target);
      const canonTarget = rawTarget ? canonicalSubjectTag(rawTarget) : '';
      if (canonTarget && boundTags.has(canonTarget)) continue;

      let slot = '';
      for (const src of Array.isArray(sdef.sources) ? sdef.sources : []) {
        if (isRecord(src) && typeof src.slot === 'string') {
          const m = VISUAL_SLOT_FULL_RE.exec(src.slot.trim());
          if (m) {
            slot = m[1].toLowerCase();
            break;
          }
        }
      }
      if (!slot && rawTarget) {
        const m = VISUAL_SLOT_FULL_RE.exec(rawTarget);
        if (m) slot = m[1].toLowerCase();
      }
      if (slot && slotToEntity.has(slot)) {
        const ent = slotToEntity.get(slot);
        if (ent.kind !== 'place' && ent.kind !== 'prop') {
          add(`entity:${ent.id}`, ent.name);
        }
        if (canonTarget) boundTags.add(canonTarget);
        continue;
      }
      if (slot) {
        const label = canonTarget && !canonTarget.startsWith('@') ? `${canonTarget} (@${slot})` : `@${slot}`;
        add(`slot:${slot}`, label);
        if (canonTarget) boundTags.add(canonTarget);
        continue;
      }
      const desc = cleanSubjectDesc(sdef.description ?? '');
      if (desc) {
        const matchedEnt = nameToEntity.get(desc.toLowerCase());
        if (matchedEnt) {
          add(`entity:${matchedEnt.id}`, matchedEnt.name);
        } else {
          const short = desc.length <= 36 ? desc : `${desc.slice(0, 33)}...`;
          add(`desc:${desc.toLowerCase()}`, canonTarget ? `${canonTarget} (${short})` : short);
        }
        if (canonTarget) boundTags.add(canonTarget);
      }
    }
  }

  // 4. Raw prompt `subject_definitions:` lines (`<Subject N> is ...`)
  const promptText = box.prompt || '';
  SUBJECT_DEF_LINE_RE.lastIndex = 0;
  let match;
  while ((match = SUBJECT_DEF_LINE_RE.exec(promptText)) !== null) {
    const canonTarget = canonicalSubjectTag(match[1]);
    if (boundTags.has(canonTarget)) continue;
    const rhs = match[2];
    const slotMatch = VISUAL_SLOT_SCAN_RE.exec(rhs);
    const slot = slotMatch ? slotMatch[1].toLowerCase() : '';
    if (slot && slotToEntity.has(slot)) {
      const ent = slotToEntity.get(slot);
      if (ent.kind !== 'place' && ent.kind !== 'prop') {
        add(`entity:${ent.id}`, ent.name);
      }
      boundTags.add(canonTarget);
      continue;
    }
    if (slot) {
      add(`slot:${slot}`, `${canonTarget} (@${slot})`);
      boundTags.add(canonTarget);
      continue;
    }
    const desc = cleanSubjectDesc(rhs);
    if (desc) {
      const matchedEnt = nameToEntity.get(desc.toLowerCase());
      if (matchedEnt) {
        add(`entity:${matchedEnt.id}`, matchedEnt.name);
      } else {
        const short = desc.length <= 36 ? desc : `${desc.slice(0, 33)}...`;
        add(`desc:${desc.toLowerCase()}`, `${canonTarget} (${short})`);
      }
      boundTags.add(canonTarget);
    }
  }

  // 5. Fallback inline `<Subject N>` tags
  if (found.length === 0 && boundTags.size === 0) {
    SUBJECT_TAG_SCAN_RE.lastIndex = 0;
    let tagMatch;
    while ((tagMatch = SUBJECT_TAG_SCAN_RE.exec(promptText)) !== null) {
      const canon = `<Subject ${Number.parseInt(tagMatch[1], 10)}>`;
      add(`tag:${canon}`, canon);
    }
  }

  return found;
}

function hasCastBinding(box, carriedPlace = null) {
  if (box.cast && Object.keys(box.cast).length > 0) return true;
  if (isRecord(box.schedule) && ((box.schedule.entities?.length ?? 0) > 0 || Boolean(box.schedule.place))) {
    return true;
  }
  return Boolean(carriedPlace);
}

function layoutTrackScope(norm, layout) {
  if (!layout.isTracks) return null;
  return {
    track: norm.boxes.map((box) => box.track || 'v1'),
    start: layout.starts,
  };
}

function validScopeIndex(scope, idx) {
  return Boolean(scope && Array.isArray(scope.track) && Array.isArray(scope.start) && idx >= 0 && idx < scope.track.length && idx < scope.start.length);
}

function orderKey(index, scope = null) {
  if (!scope || !validScopeIndex(scope, index)) return [index, index];
  return [scope.start[index], index];
}

function compareOrderKey(aIdx, bIdx, scope = null) {
  const [aStart, aI] = orderKey(aIdx, scope);
  const [bStart, bI] = orderKey(bIdx, scope);
  return (aStart - bStart) || (aI - bI);
}

function activeLookInfo(ent, indexById, index, scope = null) {
  if (!isRecord(ent)) return {lookNum: 0, lookStart: null, chosenLook: null};
  const looks = Array.isArray(ent.looks) ? ent.looks : [];
  if (looks.length === 0) return {lookNum: 0, lookStart: null, chosenLook: null};
  if (!scope) {
    let lookNum = 0;
    let bestAt = -1;
    let chosenLook = null;
    for (let i = 0; i < looks.length; i += 1) {
      const lk = looks[i];
      if (!isRecord(lk) || typeof lk.from !== 'string') continue;
      const at = indexById.get(lk.from);
      if (at != null && bestAt < at && at <= index) {
        lookNum = i + 1;
        bestAt = at;
        chosenLook = lk;
      }
    }
    return lookNum ? {lookNum, lookStart: bestAt, chosenLook} : {lookNum: 0, lookStart: null, chosenLook: null};
  }
  if (!validScopeIndex(scope, index)) return {lookNum: 0, lookStart: null, chosenLook: null};
  const targetTrack = scope.track[index];
  const targetStart = scope.start[index];
  let lookNum = 0;
  let bestStart = null;
  let bestAt = null;
  let chosenLook = null;
  for (let i = 0; i < looks.length; i += 1) {
    const lk = looks[i];
    if (!isRecord(lk) || typeof lk.from !== 'string') continue;
    const at = indexById.get(lk.from);
    if (at == null || !validScopeIndex(scope, at) || scope.track[at] !== targetTrack) continue;
    const lkStart = scope.start[at];
    if (lkStart <= targetStart && (bestStart === null || lkStart > bestStart)) {
      lookNum = i + 1;
      bestStart = lkStart;
      bestAt = at;
      chosenLook = lk;
    }
  }
  return lookNum ? {lookNum, lookStart: bestAt, chosenLook} : {lookNum: 0, lookStart: null, chosenLook: null};
}

function inLookWindow(srcIdx, targetIdx, lookStart, scope = null) {
  if (srcIdx < 0 || targetIdx < 0 || srcIdx === targetIdx) return false;
  if (!scope) {
    if (srcIdx >= targetIdx) return false;
    if (lookStart != null && srcIdx < lookStart) return false;
    return true;
  }
  if (!validScopeIndex(scope, srcIdx) || !validScopeIndex(scope, targetIdx)) return false;
  if (scope.track[srcIdx] !== scope.track[targetIdx]) return false;
  const srcStart = scope.start[srcIdx];
  if (srcStart >= scope.start[targetIdx]) return false;
  if (lookStart != null) {
    if (!validScopeIndex(scope, lookStart)) return false;
    if (srcStart < scope.start[lookStart]) return false;
  }
  return true;
}

function validEntityPins(ent, indexById, index, {scope = null, lookStart = undefined, played = null} = {}) {
  if (!isRecord(ent) || !Array.isArray(ent.pins) || ent.pins.length === 0) return [];
  const effLookStart = lookStart === undefined ? activeLookInfo(ent, indexById, index, scope).lookStart : lookStart;
  const valid = [];
  for (let order = 0; order < ent.pins.length; order += 1) {
    const pin = ent.pins[order];
    if (!isRecord(pin) || typeof pin.box !== 'string' || !Number.isInteger(pin.frame) || pin.frame < 0) continue;
    const pIdx = indexById.get(pin.box);
    if (pIdx == null) continue;
    if (!inLookWindow(pIdx, index, effLookStart, scope)) continue;
    if (played != null && pin.frame >= played[pIdx]) continue;
    const [rankStart, rankIdx] = orderKey(pIdx, scope);
    valid.push([rankStart, rankIdx, order, pin.frame]);
  }
  return valid;
}

function bestEntityPin(pins) {
  let best = null;
  for (const cand of pins) {
    if (
      best == null
      || cand[0] > best[0]
      || (cand[0] === best[0] && (
        cand[1] > best[1]
        || (cand[1] === best[1] && (cand[2] > best[2] || (cand[2] === best[2] && cand[3] > best[3])))
      ))
    ) {
      best = cand;
    }
  }
  return best;
}

function framepackBoxEntities(norm, idx) {
  const box = norm.boxes[idx];
  const found = new Set();
  const sched = box.schedule;
  if (isRecord(sched)) {
    for (const eid of sched.entities ?? []) {
      if (typeof eid === 'string' && eid) found.add(eid);
    }
  }
  if (isRecord(box.cast)) {
    for (const eid of Object.values(box.cast)) {
      if (typeof eid === 'string' && eid) found.add(eid);
    }
  }
  const byId = norm.bible_entities;
  if (byId.size > 0) {
    for (const eid of [...found]) {
      const ent = byId.get(eid);
      if (!ent || ent.kind !== 'character') found.delete(eid);
    }
  }
  return found;
}

function boxMentionedImages(box) {
  const mentioned = new Set();
  const scan = (text) => {
    if (typeof text !== 'string' || !text) return;
    IMAGE_MENTION_RE.lastIndex = 0;
    let m;
    while ((m = IMAGE_MENTION_RE.exec(text)) !== null) {
      mentioned.add(m[1].toLowerCase());
    }
  };
  scan(box.prompt);
  const spec = box.prompt_spec;
  if (isRecord(spec)) {
    scan(spec.summary);
    for (const sdef of Array.isArray(spec.subject_definitions) ? spec.subject_definitions : []) {
      if (!isRecord(sdef)) continue;
      for (const src of Array.isArray(sdef.sources) ? sdef.sources : []) {
        if (isRecord(src) && typeof src.slot === 'string') {
          const slot = src.slot.trim().replace(/^@+/, '').toLowerCase();
          if (IMAGE_SLOT_FULL_RE.test(slot)) mentioned.add(slot);
        }
      }
      scan(sdef.description);
    }
  }
  return mentioned;
}

function shownByPicture(box, indexById, index, ent, scope = null, mentionedCache = null) {
  let own;
  if (Array.isArray(ent.looks) && ent.looks.length > 0) {
    const {chosenLook} = activeLookInfo(ent, indexById, index, scope);
    own = chosenLook ? (chosenLook.pictures ?? []) : (ent.base_pictures ?? []);
  } else {
    own = ent.base_pictures ?? [];
  }
  if (!own.length) return false;
  let mentioned;
  if (mentionedCache != null) {
    mentioned = mentionedCache[index];
    if (mentioned == null) {
      mentioned = boxMentionedImages(box);
      mentionedCache[index] = mentioned;
    }
  } else {
    mentioned = boxMentionedImages(box);
  }
  if (mentioned.size === 0) return false;
  return own.some((slot) => mentioned.has(slot));
}

function effectiveSourceFrames(norm, layout, source) {
  const box = norm.boxes[source];
  const sourceRetimed = (
    (box.speed ?? DEFAULT_CLIP_SPEED) !== DEFAULT_CLIP_SPEED
    || Boolean(box.reverse)
  );
  return sourceRetimed ? layout.visible[source] : layout.played[source];
}

function bisectLeft(arr, target, lo = 0, hi = arr.length) {
  let l = lo;
  let r = hi;
  while (l < r) {
    const mid = (l + r) >>> 1;
    if (arr[mid] < target) l = mid + 1;
    else r = mid;
  }
  return l;
}

function entitySignature(ents) {
  if (ents.size === 0) return '[]';
  if (ents.size === 1) {
    for (const eid of ents) return JSON.stringify([eid]);
  }
  return JSON.stringify([...ents].sort());
}

function finalizeEntityBuckets(rawBuckets) {
  const result = [];
  for (const entry of rawBuckets.values()) {
    const {entities, sources, positions} = entry;
    let isMonotonic = true;
    for (let i = 1; i < sources.length; i += 1) {
      if (sources[i] <= sources[i - 1]) {
        isMonotonic = false;
        break;
      }
    }
    if (isMonotonic) {
      result.push({entities, sources, positions, isMonotonic: true});
    } else {
      sources.sort((a, b) => a - b);
      result.push({entities, sources, positions: null, isMonotonic: false});
    }
  }
  return result;
}

const EMPTY_ENTITY_SET = new Set();

function buildScanIndex(norm, layout) {
  const {boxes} = norm;
  const n = boxes.length;
  const {isTracks, starts} = layout;
  const trackScope = layoutTrackScope(norm, layout);

  const effectiveFrames = new Array(n);
  const midFrames = new Array(n);
  const boxEntities = new Array(n);
  const boxEntitySigs = new Array(n);
  const boxTrack = isTracks ? new Array(n) : null;
  const boxPlace = new Array(n);

  for (let i = 0; i < n; i += 1) {
    const f = effectiveSourceFrames(norm, layout, i);
    effectiveFrames[i] = f;
    midFrames[i] = Math.max(0, Math.min(Math.max(0, f - 5), Math.floor(f / 2)));
    const ents = framepackBoxEntities(norm, i);
    boxEntities[i] = ents;
    boxEntitySigs[i] = entitySignature(ents);
    if (isTracks) boxTrack[i] = boxes[i].track || 'v1';
    const sched = boxes[i].schedule;
    boxPlace[i] = isRecord(sched) && typeof sched.place === 'string' && sched.place ? sched.place : null;
  }

  const sceneKey = new Array(n).fill(0);
  const sceneStart = new Array(n).fill(0);
  const sceneStartPos = new Array(n).fill(0);
  const scenePrevActive = new Array(n).fill(null);
  const sceneEntBefore = new Array(n).fill(EMPTY_ENTITY_SET);
  const sceneBuckets = new Map();
  const trackPlaceClips = new Map();
  const trackPlaceBuckets = new Map();
  const trackCharClips = new Map();

  for (const [trackKey, group] of layout.trackGroups.entries()) {
    if (!group.length) continue;
    const pClips = new Map();
    const pRawBuckets = new Map();
    const cClips = new Map();

    let curSceneKey = group[0];
    let curScenePos = 0;
    let curFirstActive = null;
    let curLastActive = null;
    let runningEnt = EMPTY_ENTITY_SET;
    let curSceneRaw = new Map();

    for (let pos = 0; pos < group.length; pos += 1) {
      const idx = group[pos];
      const b = boxes[idx];
      if (pos > 0 && ((b.cut && b.new_scene) || b.plate_changes.length > 0)) {
        sceneBuckets.set(curSceneKey, finalizeEntityBuckets(curSceneRaw));
        curSceneKey = idx;
        curScenePos = pos;
        curFirstActive = null;
        curLastActive = null;
        runningEnt = EMPTY_ENTITY_SET;
        curSceneRaw = new Map();
      } else if (pos === 0 && ((b.cut && b.new_scene) || b.plate_changes.length > 0)) {
        curSceneKey = idx;
        curScenePos = 0;
      }

      sceneKey[idx] = curSceneKey;
      sceneStart[idx] = curFirstActive != null ? curFirstActive : idx;
      sceneStartPos[idx] = curScenePos;
      scenePrevActive[idx] = curLastActive;
      sceneEntBefore[idx] = runningEnt;

      if (b.disabled) continue;

      if (curFirstActive == null) curFirstActive = idx;
      curLastActive = idx;

      const ents = boxEntities[idx];
      const sig = boxEntitySigs[idx];
      if (ents.size > 0) {
        let needsUpdate = false;
        for (const eid of ents) {
          if (!runningEnt.has(eid)) {
            needsUpdate = true;
            break;
          }
        }
        if (needsUpdate) {
          const next = new Set(runningEnt);
          for (const eid of ents) next.add(eid);
          runningEnt = next;
        }
      }

      let bucketEntry = curSceneRaw.get(sig);
      if (!bucketEntry) {
        bucketEntry = {entities: ents, sources: [idx], positions: [pos]};
        curSceneRaw.set(sig, bucketEntry);
      } else {
        bucketEntry.sources.push(idx);
        bucketEntry.positions.push(pos);
      }

      const placeId = boxPlace[idx];
      if (placeId != null) {
        let pl = pClips.get(placeId);
        if (!pl) {
          pl = {sources: [idx], positions: [pos], starts: [starts[idx]]};
          pClips.set(placeId, pl);
        } else {
          pl.sources.push(idx);
          pl.positions.push(pos);
          pl.starts.push(starts[idx]);
        }

        let pb = pRawBuckets.get(placeId);
        if (!pb) {
          pb = new Map();
          pRawBuckets.set(placeId, pb);
        }
        let pbe = pb.get(sig);
        if (!pbe) {
          pbe = {entities: ents, sources: [idx], positions: [pos]};
          pb.set(sig, pbe);
        } else {
          pbe.sources.push(idx);
          pbe.positions.push(pos);
        }
      }

      for (const eid of ents) {
        let cl = cClips.get(eid);
        if (!cl) {
          cl = {sources: [idx], positions: [pos]};
          cClips.set(eid, cl);
        } else {
          cl.sources.push(idx);
          cl.positions.push(pos);
        }
      }
    }

    sceneBuckets.set(curSceneKey, finalizeEntityBuckets(curSceneRaw));
    trackPlaceClips.set(trackKey, pClips);
    const finalizedPlaceBuckets = new Map();
    for (const [pid, rawB] of pRawBuckets.entries()) {
      finalizedPlaceBuckets.set(pid, finalizeEntityBuckets(rawB));
    }
    trackPlaceBuckets.set(trackKey, finalizedPlaceBuckets);
    trackCharClips.set(trackKey, cClips);
  }

  return {
    trackScope,
    effectiveFrames,
    midFrames,
    boxEntities,
    mentionedImages: new Array(n).fill(null),
    boxTrack,
    boxPlace,
    sceneKey,
    sceneStart,
    sceneStartPos,
    scenePrevActive,
    sceneEntBefore,
    sceneBuckets,
    trackPlaceClips,
    trackPlaceBuckets,
    trackCharClips,
  };
}

function memorySourceDependencies(norm, layout, index, plan = null, scanIndex = null) {
  const {boxes} = norm;
  const box = boxes[index];
  const deps = [];
  const seen = new Set();
  const addDep = (srcIdx, kind) => {
    if (srcIdx == null || srcIdx === index || srcIdx < 0 || srcIdx >= boxes.length) return;
    if (boxes[srcIdx].disabled) return;
    if (seen.has(srcIdx)) return;
    seen.add(srcIdx);
    deps.push([srcIdx, kind]);
  };

  const idxCache = scanIndex ?? buildScanIndex(norm, layout);
  const {isTracks} = layout;
  const trackKey = isTracks ? (box.track || 'v1') : 'legacy';
  const group = layout.trackGroups.get(trackKey) ?? [];
  const pos = layout.posInTrack[index];
  const sceneKey = idxCache.sceneKey[index];
  const sceneStart = idxCache.sceneStart[index];
  const scenePos = idxCache.sceneStartPos[index];
  const scenePrevActive = idxCache.scenePrevActive[index];
  const prevActive = layout.activePrevSameScene[index];

  const mem = box.memory;
  if (mem === 'scene') {
    if (scenePrevActive != null) {
      addDep(sceneStart, 'memory');
      addDep(scenePrevActive, 'memory');
    }
  } else if (mem === 'scene_tail') {
    if (scenePrevActive != null) {
      addDep(scenePrevActive, 'memory');
    }
  } else if (mem === 'selected') {
    for (const item of box.memories) {
      addDep(layout.indexById.get(item.box), 'memory');
    }
    if (box.cut && !box.new_scene) addDep(prevActive, 'memory');
  } else if (mem === 'cast') {
    const sched = box.schedule;
    if (norm.bible_entities.size > 0 && isRecord(sched)) {
      const scope = idxCache.trackScope;
      const {indexById, played} = layout;
      for (const entId of sched.entities ?? []) {
        const ent = norm.bible_entities.get(entId);
        if (!ent || ent.kind !== 'character') continue;
        const {lookStart} = activeLookInfo(ent, indexById, index, scope);
        const validPins = validEntityPins(ent, indexById, index, {scope, lookStart, played})
          .filter((pin) => !boxes[pin[1]].disabled);
        const bestPin = bestEntityPin(validPins);
        if (bestPin != null) {
          addDep(bestPin[1], 'memory');
        } else {
          for (let p = 0; p < pos; p += 1) {
            const cand = group[p];
            if (boxes[cand].disabled) continue;
            if (!inLookWindow(cand, index, lookStart, scope)) continue;
            const cSched = boxes[cand].schedule;
            if (isRecord(cSched) && (cSched.entities ?? []).includes(entId)) {
              addDep(cand, 'memory');
              break;
            }
          }
        }
      }
      const placeId = sched.place;
      if (typeof placeId === 'string' && placeId) {
        const placeEnt = norm.bible_entities.get(placeId);
        const placeStart = placeEnt ? activeLookInfo(placeEnt, indexById, index, scope).lookStart : null;
        const plEntry = idxCache.trackPlaceClips.get(trackKey)?.get(placeId);
        if (plEntry) {
          const hi = bisectLeft(plEntry.positions, pos);
          for (let k = hi - 1; k >= 0; k -= 1) {
            const cand = plEntry.sources[k];
            if (inLookWindow(cand, index, placeStart, scope)) {
              addDep(cand, 'memory');
              break;
            }
          }
        }
      }
      if (box.cut && !box.new_scene) addDep(prevActive, 'memory');
    } else if (scenePrevActive != null) {
      addDep(sceneStart, 'memory');
      addDep(scenePrevActive, 'memory');
    }
  } else if (mem === 'framepack') {
    const byId = norm.bible_entities;
    const {indexById, starts, posInTrack} = layout;
    const {
      effectiveFrames,
      midFrames,
      boxEntities,
      mentionedImages,
      boxTrack,
      boxPlace,
      trackScope: scope,
    } = idxCache;
    const isNewSceneCut = Boolean(box.cut && box.new_scene);
    const n = boxes.length;

    let tier0 = null;
    let tier2 = null;
    let placeId = null;
    let placeLookStart = null;
    const activeBuckets = [];
    let entitiesInActivePlace = EMPTY_ENTITY_SET;

    if (!isNewSceneCut) {
      if (scenePrevActive != null) {
        tier0 = [sceneStart, 0];
        const prevScene = scenePrevActive;
        const prevPlayed = effectiveFrames[prevScene];
        if (box.cut) {
          tier2 = [prevScene, Math.max(0, prevPlayed - 5)];
        } else {
          const preCarryEnd = prevPlayed - 39;
          if (preCarryEnd >= GRID) {
            tier2 = [prevScene, Math.max(0, preCarryEnd - 5)];
          }
        }
        entitiesInActivePlace = idxCache.sceneEntBefore[index];
        for (const bucket of idxCache.sceneBuckets.get(sceneKey) ?? []) {
          if (bucket.isMonotonic && bucket.positions != null) {
            const bHi = bisectLeft(bucket.positions, pos);
            if (bHi > 0) {
              activeBuckets.push({
                entities: bucket.entities,
                sources: bucket.sources,
                bHi,
                isMonotonic: true,
              });
            }
          } else {
            activeBuckets.push({
              entities: bucket.entities,
              sources: bucket.sources,
              bHi: bucket.sources.length,
              isMonotonic: false,
            });
          }
        }
      }
    } else {
      placeId = boxPlace[index];
      if (placeId != null) {
        const placeEnt = byId.get(placeId);
        placeLookStart = (placeEnt && Array.isArray(placeEnt.looks) && placeEnt.looks.length > 0)
          ? activeLookInfo(placeEnt, indexById, index, scope).lookStart
          : null;
        const plEntry = idxCache.trackPlaceClips.get(trackKey)?.get(placeId);
        if (plEntry) {
          const hi = bisectLeft(plEntry.positions, pos);
          let lo;
          if (placeLookStart == null) {
            lo = 0;
          } else if (!isTracks) {
            lo = bisectLeft(plEntry.sources, placeLookStart, 0, hi);
          } else if (placeLookStart >= 0 && placeLookStart < n) {
            lo = bisectLeft(plEntry.starts, starts[placeLookStart], 0, hi);
          } else {
            lo = hi;
          }
          if (lo < hi && inLookWindow(plEntry.sources[lo], index, placeLookStart, scope)) {
            tier0 = [plEntry.sources[lo], 0];
            const activePlaceEnts = new Set(boxEntities[tier0[0]]);
            const placeBucketList = idxCache.trackPlaceBuckets.get(trackKey)?.get(placeId) ?? [];
            for (const bucket of placeBucketList) {
              const bHi = (bucket.isMonotonic && bucket.positions != null)
                ? bisectLeft(bucket.positions, pos)
                : bucket.sources.length;
              let hasValid = false;
              for (let k = bHi - 1; k >= 0; k -= 1) {
                const src = bucket.sources[k];
                if (!bucket.isMonotonic && posInTrack[src] >= pos) continue;
                if (!inLookWindow(src, index, placeLookStart, scope)) {
                  if (bucket.isMonotonic && placeLookStart != null) {
                    if (!isTracks && src < placeLookStart) break;
                    if (isTracks && placeLookStart >= 0 && placeLookStart < n && starts[src] < starts[placeLookStart]) break;
                  }
                  continue;
                }
                if (src === tier0[0]) continue;
                hasValid = true;
                break;
              }
              if (hasValid) {
                activeBuckets.push({
                  entities: bucket.entities,
                  sources: bucket.sources,
                  bHi,
                  isMonotonic: bucket.isMonotonic,
                });
                for (const eid of bucket.entities) activePlaceEnts.add(eid);
              }
            }
            entitiesInActivePlace = activePlaceEnts;
          }
        }
      }
    }

    const targetEntities = boxEntities[index];
    const unshownTargetList = [...targetEntities]
      .filter((eid) => !byId.has(eid) || !shownByPicture(box, indexById, index, byId.get(eid), scope, mentionedImages))
      .sort();
    const unshownTargetSet = new Set(unshownTargetList);
    const extraUnpinned = new Map();
    if (unshownTargetList.length > 0 && byId.size > 0) {
      const charClipsForTrack = idxCache.trackCharClips.get(trackKey);
      for (const eid of unshownTargetList) {
        const ent = byId.get(eid);
        if (!ent) continue;
        const hasPins = Array.isArray(ent.pins) && ent.pins.length > 0;
        if (!hasPins && entitiesInActivePlace.has(eid)) continue;
        const lookStart = (Array.isArray(ent.looks) && ent.looks.length > 0)
          ? activeLookInfo(ent, indexById, index, scope).lookStart
          : null;
        let chosenSrcFrame = null;
        if (hasPins) {
          const bestPin = bestEntityPin(
            validEntityPins(ent, indexById, index, {scope, lookStart, played: effectiveFrames})
              .filter((pin) => !boxes[pin[1]].disabled),
          );
          if (bestPin != null) chosenSrcFrame = [bestPin[1], bestPin[3]];
        }
        if (chosenSrcFrame == null && !entitiesInActivePlace.has(eid)) {
          const clEntry = charClipsForTrack?.get(eid);
          if (clEntry) {
            const hi = bisectLeft(clEntry.positions, pos);
            for (let k = hi - 1; k >= 0; k -= 1) {
              const src = clEntry.sources[k];
              if (!isTracks) {
                if (src >= index) continue;
                if (lookStart != null && src < lookStart) break;
              } else {
                if (starts[src] >= starts[index]) continue;
                if (lookStart != null && (lookStart < 0 || lookStart >= n || starts[src] < starts[lookStart])) break;
              }
              if (inLookWindow(src, index, lookStart, scope)) {
                chosenSrcFrame = [src, Math.max(0, effectiveFrames[src] - 5)];
                break;
              }
            }
          }
        }
        if (chosenSrcFrame != null) {
          const [cSrc, cFrame] = chosenSrcFrame;
          if (extraUnpinned.has(cSrc)) continue;
          let inBase = false;
          if (!isNewSceneCut) {
            if (scenePrevActive != null) {
              const sameTrack = !isTracks || (boxTrack != null && boxTrack[cSrc] === trackKey);
              if (sameTrack && posInTrack[cSrc] >= scenePos && posInTrack[cSrc] < pos) {
                inBase = true;
              }
            }
          } else if (
            tier0 != null
            && cSrc !== tier0[0]
            && boxPlace[cSrc] === placeId
            && (!isTracks || (boxTrack != null && boxTrack[cSrc] === trackKey))
            && posInTrack[cSrc] < pos
            && inLookWindow(cSrc, index, placeLookStart, scope)
          ) {
            inBase = true;
          }
          if (!inBase) {
            const ents = new Set(boxEntities[cSrc]);
            ents.add(eid);
            extraUnpinned.set(cSrc, {
              source: cSrc,
              frame: cFrame,
              entities: ents,
              pinned: false,
            });
          }
        }
      }
    }

    const pinnedMap = new Map();
    const overwrittenUnpinned = new Set();
    for (const item of box.memories) {
      const pIdx = indexById.get(item.box);
      if (pIdx == null || boxes[pIdx].disabled) continue;
      const pFrame = item.frame;
      if (!isTracks) {
        if (pIdx >= index) continue;
      } else {
        if (starts[pIdx] + pFrame >= starts[index]) continue;
      }
      if (pFrame >= 0 && pFrame < effectiveFrames[pIdx]) {
        pinnedMap.set(`${pIdx}:${pFrame}`, {
          source: pIdx,
          frame: pFrame,
          entities: boxEntities[pIdx],
          pinned: true,
        });
        if (pFrame === midFrames[pIdx]) overwrittenUnpinned.add(pIdx);
        const ex = extraUnpinned.get(pIdx);
        if (ex && ex.frame === pFrame) extraUnpinned.delete(pIdx);
      }
    }

    const coveredBoxes = new Set();
    const coveredEnt = new Set();
    if (tier0 != null) {
      coveredBoxes.add(tier0[0]);
      for (const eid of boxEntities[tier0[0]]) coveredEnt.add(eid);
    }
    if (tier2 != null) {
      if (tier0 != null && tier2[0] === tier0[0] && Math.abs(tier2[1] - tier0[1]) < GRID) {
        tier2 = null;
      } else {
        coveredBoxes.add(tier2[0]);
        for (const eid of boxEntities[tier2[0]]) coveredEnt.add(eid);
      }
    }

    const pinnedCandidates = [];
    for (const item of pinnedMap.values()) {
      const src = item.source;
      if (tier0 != null && src === tier0[0] && Math.abs(item.frame - tier0[1]) < GRID) continue;
      if (tier2 != null && src === tier2[0] && Math.abs(item.frame - tier2[1]) < GRID) continue;
      pinnedCandidates.push(item);
    }
    if (pinnedCandidates.length > 1) {
      pinnedCandidates.sort((a, b) => compareOrderKey(a.source, b.source, scope) || (a.frame - b.frame));
    }

    const extraCandidates = [];
    for (const item of extraUnpinned.values()) {
      if (coveredBoxes.has(item.source)) continue;
      extraCandidates.push(item);
    }

    const chosenMid = [];
    if (activeBuckets.length > 0 || pinnedCandidates.length > 0 || extraCandidates.length > 0) {
      const allSceneEnt = new Set([...coveredEnt, ...unshownTargetSet, ...entitiesInActivePlace]);
      for (const cand of pinnedCandidates) {
        for (const eid of cand.entities) allSceneEnt.add(eid);
      }
      for (const cand of extraCandidates) {
        for (const eid of cand.entities) allSceneEnt.add(eid);
      }
      const allSceneEntCount = allSceneEnt.size;
      let secondaryCount = 0;
      for (const eid of allSceneEnt) {
        if (!unshownTargetSet.has(eid)) secondaryCount += 1;
      }
      const entDenom = Math.max(1.0, unshownTargetSet.size + 0.35 * secondaryCount);
      const covered = new Set(coveredEnt);
      const selectedSources = [];
      const selectedPinned = new Set();
      const selectedExtra = new Set();
      const excludedBucketSources = new Set(coveredBoxes);
      for (const src of overwrittenUnpinned) excludedBucketSources.add(src);
      const recTableLen = FP_RECENCY_TABLE.length;

      for (let step = 0; step < FP_MAX_TIER1_LANDMARKS; step += 1) {
        let bestScore = -1e18;
        let bestSrc = -1;
        let bestKind = null;
        let bestPayload = null;
        const hasSelected = selectedSources.length > 0;
        const allCovered = covered.size >= allSceneEntCount;

        // 1. Evaluate all remaining pinned candidates (sorted by orderKey, frame)
        for (let pI = 0; pI < pinnedCandidates.length; pI += 1) {
          if (selectedPinned.has(pI)) continue;
          const cand = pinnedCandidates[pI];
          const src = cand.source;
          let nov;
          if (!hasSelected) {
            nov = 0.5;
          } else {
            let minGap = 4;
            for (let j = 0; j < selectedSources.length; j += 1) {
              let g = src - selectedSources[j];
              if (g < 0) g = -g;
              if (g < minGap) {
                minGap = g;
                if (minGap === 0) break;
              }
            }
            nov = minGap * 0.25;
          }
          let entGain = 0.0;
          if (!allCovered && cand.entities.size > 0) {
            let newTarget = 0;
            let newSecondary = 0;
            for (const eid of cand.entities) {
              if (covered.has(eid)) continue;
              if (unshownTargetSet.has(eid)) newTarget += 1;
              else newSecondary += 1;
            }
            if (newTarget > 0 || newSecondary > 0) {
              entGain = (newTarget + 0.35 * newSecondary) / entDenom;
            }
          }
          const dist = index - src > 1 ? index - src : 1;
          const rec = dist < recTableLen
            ? FP_RECENCY_TABLE[dist]
            : FP_RECENCY_FLOOR + (1.0 - FP_RECENCY_FLOOR) * (2.0 ** (-(dist - 1.0) / FP_RECENCY_HALF_LIFE));
          const score = FP_NOVELTY_WEIGHT * nov + FP_ENTITY_WEIGHT * entGain + FP_RECENCY_WEIGHT * rec + FP_PIN_BONUS;
          if (score > bestScore || (score === bestScore && src > bestSrc)) {
            bestScore = score;
            bestSrc = src;
            bestKind = 'pinned';
            bestPayload = pI;
          }
        }

        // 2. Evaluate all remaining extra unpinned candidates
        for (let eI = 0; eI < extraCandidates.length; eI += 1) {
          if (selectedExtra.has(eI)) continue;
          const cand = extraCandidates[eI];
          const src = cand.source;
          let nov;
          if (!hasSelected) {
            nov = 0.5;
          } else {
            let minGap = 4;
            for (let j = 0; j < selectedSources.length; j += 1) {
              let g = src - selectedSources[j];
              if (g < 0) g = -g;
              if (g < minGap) {
                minGap = g;
                if (minGap === 0) break;
              }
            }
            nov = minGap * 0.25;
          }
          let entGain = 0.0;
          if (!allCovered && cand.entities.size > 0) {
            let newTarget = 0;
            let newSecondary = 0;
            for (const eid of cand.entities) {
              if (covered.has(eid)) continue;
              if (unshownTargetSet.has(eid)) newTarget += 1;
              else newSecondary += 1;
            }
            if (newTarget > 0 || newSecondary > 0) {
              entGain = (newTarget + 0.35 * newSecondary) / entDenom;
            }
          }
          const dist = index - src > 1 ? index - src : 1;
          const rec = dist < recTableLen
            ? FP_RECENCY_TABLE[dist]
            : FP_RECENCY_FLOOR + (1.0 - FP_RECENCY_FLOOR) * (2.0 ** (-(dist - 1.0) / FP_RECENCY_HALF_LIFE));
          const score = FP_NOVELTY_WEIGHT * nov + FP_ENTITY_WEIGHT * entGain + FP_RECENCY_WEIGHT * rec;
          if (score > bestScore || (score === bestScore && src > bestSrc)) {
            bestScore = score;
            bestSrc = src;
            bestKind = 'extra';
            bestPayload = eI;
          }
        }

        // 3. Reverse-scan each entity-signature bucket
        for (let bi = 0; bi < activeBuckets.length; bi += 1) {
          const bucket = activeBuckets[bi];
          let entTerm = 0.0;
          if (!allCovered && bucket.entities.size > 0) {
            let newTarget = 0;
            let newSecondary = 0;
            for (const eid of bucket.entities) {
              if (covered.has(eid)) continue;
              if (unshownTargetSet.has(eid)) newTarget += 1;
              else newSecondary += 1;
            }
            if (newTarget > 0 || newSecondary > 0) {
              entTerm = FP_ENTITY_WEIGHT * ((newTarget + 0.35 * newSecondary) / entDenom);
            }
          }
          const maxBase = FP_NOVELTY_WEIGHT + entTerm;
          const {sources, bHi, isMonotonic} = bucket;
          for (let k = bHi - 1; k >= 0; k -= 1) {
            const src = sources[k];
            if (excludedBucketSources.has(src)) continue;
            if (!isMonotonic && posInTrack[src] >= pos) continue;
            if (isNewSceneCut && !inLookWindow(src, index, placeLookStart, scope)) {
              if (isMonotonic && placeLookStart != null) {
                if (!isTracks && src < placeLookStart) break;
                if (isTracks && placeLookStart >= 0 && placeLookStart < n && starts[src] < starts[placeLookStart]) break;
              }
              continue;
            }
            const dist = index - src > 1 ? index - src : 1;
            const rec = dist < recTableLen
              ? FP_RECENCY_TABLE[dist]
              : FP_RECENCY_FLOOR + (1.0 - FP_RECENCY_FLOOR) * (2.0 ** (-(dist - 1.0) / FP_RECENCY_HALF_LIFE));
            const recTerm = FP_RECENCY_WEIGHT * rec;
            if (maxBase + recTerm < bestScore) break;
            let nov;
            if (!hasSelected) {
              nov = 0.5;
            } else {
              let minGap = 4;
              for (let j = 0; j < selectedSources.length; j += 1) {
                let g = src - selectedSources[j];
                if (g < 0) g = -g;
                if (g < minGap) {
                  minGap = g;
                  if (minGap === 0) break;
                }
              }
              nov = minGap * 0.25;
            }
            const score = FP_NOVELTY_WEIGHT * nov + entTerm + recTerm;
            if (score > bestScore || (score === bestScore && src > bestSrc)) {
              bestScore = score;
              bestSrc = src;
              bestKind = 'bucket';
              bestPayload = [src, bucket.entities];
            }
            if (!hasSelected || nov >= 1.0) break;
          }
        }

        if (bestKind == null) break;
        if (bestKind === 'pinned') {
          selectedPinned.add(bestPayload);
          const cand = pinnedCandidates[bestPayload];
          chosenMid.push(cand);
          selectedSources.push(cand.source);
          for (const eid of cand.entities) covered.add(eid);
        } else if (bestKind === 'extra') {
          selectedExtra.add(bestPayload);
          const cand = extraCandidates[bestPayload];
          chosenMid.push(cand);
          selectedSources.push(cand.source);
          for (const eid of cand.entities) covered.add(eid);
        } else {
          const [src, bEnts] = bestPayload;
          excludedBucketSources.add(src);
          chosenMid.push({
            source: src,
            frame: midFrames[src],
            entities: bEnts,
            pinned: false,
          });
          selectedSources.push(src);
          for (const eid of bEnts) covered.add(eid);
        }
      }

      if (chosenMid.length > 1) {
        chosenMid.sort((a, b) => compareOrderKey(a.source, b.source, scope) || (a.frame - b.frame));
      }
    }

    if (tier0 != null) addDep(tier0[0], 'memory');
    for (const cand of chosenMid) addDep(cand.source, 'memory');
    if (tier2 != null) addDep(tier2[0], 'memory');
  }

  if (box.loop_to_start && layout.firstClipIdx != null) {
    addDep(layout.firstClipIdx, 'loop');
  }

  if (isRecord(plan) && isRecord(plan.box_meta)) {
    const meta = plan.box_meta[box.id];
    if (isRecord(meta) && Array.isArray(meta.upstream_prerequisites)) {
      for (const pre of meta.upstream_prerequisites) {
        if (isRecord(pre) && typeof pre.id === 'string') {
          addDep(layout.indexById.get(pre.id), 'memory');
        }
      }
    }
  }

  return deps;
}

function expandPlanBoxes(plan, selectedKeys) {
  const order = Array.isArray(plan.order) ? plan.order : Object.keys(plan.box_meta ?? {});
  const boxMeta = plan.box_meta ?? {};
  const selSet = new Set(selectedKeys ?? []);
  const included = new Set();
  for (const [boxId, meta] of Object.entries(boxMeta)) {
    if (meta?.status === 'pending') included.add(boxId);
    else if ((meta?.status === 'outdated' || meta?.status === 'done') && selSet.has(`box:${boxId}`)) {
      included.add(boxId);
    }
  }
  let changed = true;
  while (changed) {
    changed = false;
    for (const boxId of order) {
      if (!included.has(boxId)) continue;
      const meta = boxMeta[boxId];
      if (!isRecord(meta)) continue;
      if (meta.incompatible_rebuild) {
        for (const depId of meta.required_continuations ?? []) {
          if (Object.hasOwn(boxMeta, depId) && !included.has(depId)) {
            included.add(depId);
            changed = true;
          }
        }
      }
      for (const pre of meta.upstream_prerequisites ?? []) {
        const preId = pre?.id;
        if (typeof preId === 'string' && Object.hasOwn(boxMeta, preId) && !included.has(preId)) {
          included.add(preId);
          changed = true;
        }
      }
      for (const dep of meta.memory_loop_dependents ?? []) {
        const depId = dep?.id;
        if (typeof depId === 'string' && boxMeta[depId]?.status === 'done' && !included.has(depId)) {
          included.add(depId);
          changed = true;
        }
      }
    }
  }
  return order.filter((boxId) => included.has(boxId)).map((boxId) => ({kind: 'box', id: boxId}));
}

function normalizeBoxStatus(status) {
  if (typeof status !== 'string') return '';
  const normalized = status.trim().toLowerCase();
  if (normalized === 'next' || normalized === 'waiting') return 'pending';
  return normalized;
}

function resolveQueuedAndStatuses(norm, layout, {plan, steps, selectedKeys, boxStatuses}) {
  const statuses = new Map();
  if (isRecord(plan) && isRecord(plan.box_meta)) {
    for (const [boxId, meta] of Object.entries(plan.box_meta)) {
      if (isRecord(meta) && typeof meta.status === 'string') {
        const normStatus = normalizeBoxStatus(meta.status);
        if (normStatus) statuses.set(boxId, normStatus);
      }
    }
  }
  if (boxStatuses instanceof Map) {
    for (const [k, v] of boxStatuses.entries()) {
      if (typeof k === 'string' && typeof v === 'string') {
        const normStatus = normalizeBoxStatus(v);
        if (normStatus) statuses.set(k, normStatus);
      }
    }
  } else if (isRecord(boxStatuses)) {
    for (const [k, v] of Object.entries(boxStatuses)) {
      if (typeof k === 'string' && typeof v === 'string') {
        const normStatus = normalizeBoxStatus(v);
        if (normStatus) statuses.set(k, normStatus);
      }
    }
  }

  let effectiveSteps = Array.isArray(steps) ? steps : null;
  if (!effectiveSteps && isRecord(plan)) {
    if (selectedKeys != null && isRecord(plan.box_meta)) {
      effectiveSteps = expandPlanBoxes(plan, selectedKeys);
    } else if (Array.isArray(plan.steps)) {
      effectiveSteps = plan.steps;
    }
  }

  const queuedIds = new Set();
  if (effectiveSteps) {
    for (const step of effectiveSteps) {
      if (isRecord(step) && step.kind === 'box' && typeof step.id === 'string') {
        queuedIds.add(step.id);
      }
    }
  } else {
    for (const i of layout.renderOrder) {
      if (!isExcluded(norm.boxes[i])) queuedIds.add(norm.boxes[i].id);
    }
  }

  for (const b of norm.boxes) {
    if (!statuses.has(b.id)) {
      statuses.set(b.id, queuedIds.has(b.id) ? 'pending' : 'done');
    }
  }

  return {queuedIds, statuses};
}

function dropConflictWarning(norm, layout, sourceIdx, afterIdx, context) {
  const sourceBox = norm.boxes[sourceIdx];
  if (sourceBox.imported || !sourceBox.exact) return null;
  const fresh = layout.fresh[sourceIdx];
  const dropped = generatedFrames(sourceBox.frames, fresh) - sourceBox.frames;
  if (dropped <= 0) return null;
  const hasTrimOut = sourceBox.trim_out != null && sourceBox.trim_out < layout.played[sourceIdx];
  if (hasTrimOut || sourceBox.patches_count > 0) return null;
  const [low, high] = frameLimits(fresh, context, norm.max_frames);
  const above = generatedFrames(sourceBox.frames, fresh);
  const lengths = [above - GRID, above].filter((val) => low <= val && val <= high).join(' or ');
  const afterBox = norm.boxes[afterIdx];
  return {
    id: `timing_grid_conflict:drop:${sourceBox.id}->${afterBox.id}`,
    kind: 'timing_grid_conflict',
    severity: 'error',
    box_id: afterBox.id,
    box_number: afterBox.number,
    prev_box_id: sourceBox.id,
    prev_box_number: sourceBox.number,
    title: 'Off-grid dropped frames block continuation',
    message: `Clip ${sourceBox.number} drops ${dropped} generated frames (${sourceBox.frames}f exact), so continuing Clip ${afterBox.number} will fail on render.`,
    suggestion: `Make Clip ${afterBox.number} a Cut, or snap Clip ${sourceBox.number} onto the H3 grid (${lengths} frames).`,
    auto_fixable: false,
    fix_action: null,
    fix_target: null,
    details: {
      conflict_type: 'drop_conflict',
      dropped_frames: dropped,
      grid_lengths: lengths,
      context_frames: context,
    },
  };
}

function carryConflictWarning(norm, layout, prevIdx, contIdx, context) {
  if (layout.fresh[contIdx]) return null;
  const prevBox = norm.boxes[prevIdx];
  const hasLeftTrim = prevBox.trim_in > 0;
  const hasFreeze = prevBox.freeze != null;
  if (!layout.fresh[prevIdx] && !hasFreeze && !hasLeftTrim) return null;
  const playedVis = layout.visible[prevIdx];
  if (playedVis >= context) return null;
  const contBox = norm.boxes[contIdx];
  return {
    id: `timing_grid_conflict:carry:${prevBox.id}->${contBox.id}`,
    kind: 'timing_grid_conflict',
    severity: 'error',
    box_id: contBox.id,
    box_number: contBox.number,
    prev_box_id: prevBox.id,
    prev_box_number: prevBox.number,
    title: 'Preceding clip shorter than carried context',
    message: `Clip ${contBox.number} continues Clip ${prevBox.number}, which plays ${playedVis} visible frames (fewer than the ${context} context frames H3 carries).`,
    suggestion: `Make Clip ${contBox.number} a Cut, or lengthen Clip ${prevBox.number} to at least ${context} frames.`,
    auto_fixable: false,
    fix_action: null,
    fix_target: null,
    details: {
      conflict_type: 'carry_conflict',
      visible_frames: playedVis,
      context_frames: context,
    },
  };
}

function nowMs() {
  return typeof globalThis.performance?.now === 'function' ? globalThis.performance.now() : Date.now();
}

export function runContinuityPreflight(
  timeline,
  {
    plan = null,
    steps = null,
    selectedKeys = null,
    contextFrames = null,
    boxStatuses = null,
    vramEstimate = null,
  } = {},
) {
  const t0 = nowMs();
  const norm = normalizePreflightTimeline(timeline, {contextFrames});
  const context = norm.context_frames;
  const {boxes} = norm;
  const layout = buildLayout(norm);
  const {queuedIds, statuses} = resolveQueuedAndStatuses(norm, layout, {
    plan,
    steps,
    selectedKeys,
    boxStatuses,
  });

  const warnings = [];
  const seenWarningIds = new Set();
  const push = (warning) => {
    if (!warning || seenWarningIds.has(warning.id)) return;
    seenWarningIds.add(warning.id);
    warnings.push(warning);
  };

  const subjectsByIdx = boxes.map((_, i) => extractClipSubjects(norm, i));
  let hasDisabledBox = false;
  let hasUnqueuedBlocking = false;
  for (const b of boxes) {
    if (b.disabled) {
      hasDisabledBox = true;
      continue;
    }
    if (!hasUnqueuedBlocking && !queuedIds.has(b.id)) {
      const st = statuses.get(b.id) ?? 'done';
      if (st === 'pending' || st === 'outdated') {
        hasUnqueuedBlocking = true;
      }
    }
  }
  let scanIndex = null;

  for (const group of layout.trackGroups.values()) {
    let activePlace = null;
    let sceneOnSet = new Map();

    for (let pos = 0; pos < group.length; pos += 1) {
      const idx = group[pos];
      const box = boxes[idx];
      if (box.disabled) {
        if (box.cut && box.new_scene) {
          activePlace = null;
          sceneOnSet = new Map();
        }
        continue;
      }
      const prevAny = layout.prevAny[idx];
      const prevActive = layout.activePrevSameScene[idx];
      const prevAdj = layout.prevAdj[idx];
      const nextAdj = layout.nextAdj[idx];
      const fresh = layout.fresh[idx];
      const isNewScene = prevActive == null || (box.cut && box.new_scene);
      const join = pos === 0 ? 'start' : ((box.cut && box.new_scene) ? 'new_scene' : (box.cut ? 'cut' : 'continue'));

      if (isNewScene) {
        activePlace = null;
        sceneOnSet = new Map();
      } else if (prevActive != null && hasExitCue(boxes[prevActive])) {
        const prevKeys = new Set(subjectsByIdx[prevActive].map((s) => s.key));
        const kept = new Map();
        for (const [k, v] of sceneOnSet.entries()) {
          if (prevKeys.has(k)) kept.set(k, v);
        }
        sceneOnSet = kept;
      }

      const currPlace = isRecord(box.schedule) ? box.schedule.place : null;
      const currSubjects = subjectsByIdx[idx];
      const currSubjectMap = new Map(currSubjects.map((s) => [s.key, s.label]));
      const isQueued = queuedIds.has(box.id) && !isExcluded(box);

      if (isQueued) {
        // --- Rule 4: H3 Timing / Carry Grid Conflicts ---
        if (layout.isTracks && !box.cut && prevAdj == null) {
          push({
            id: `timing_grid_conflict:orphan_continue:${box.id}`,
            kind: 'timing_grid_conflict',
            severity: 'error',
            box_id: box.id,
            box_number: box.number,
            prev_box_id: prevAny != null ? boxes[prevAny].id : null,
            prev_box_number: prevAny != null ? boxes[prevAny].number : null,
            title: 'Continue clip has a gap before it on track',
            message: `Clip ${box.number} is set to Continue without an adjacent preceding clip on its track.`,
            suggestion: `Switch Clip ${box.number} to Cut or New scene, or close the track gap.`,
            auto_fixable: false,
            fix_action: null,
            fix_target: null,
            details: {conflict_type: 'orphan_continue', context_frames: context},
          });
        }

        if (prevAdj != null && !fresh) {
          push(dropConflictWarning(norm, layout, prevAdj, idx, context));
          push(carryConflictWarning(norm, layout, prevAdj, idx, context));
        }
        if (nextAdj != null && !layout.fresh[nextAdj]) {
          push(dropConflictWarning(norm, layout, idx, nextAdj, context));
          push(carryConflictWarning(norm, layout, idx, nextAdj, context));
        }

        if (!box.imported) {
          const [, maxAllowed] = frameLimits(fresh, context, norm.max_frames);
          if (layout.played[idx] > maxAllowed) {
            push({
              id: `timing_grid_conflict:max_frames:${box.id}`,
              kind: 'timing_grid_conflict',
              severity: 'error',
              box_id: box.id,
              box_number: box.number,
              prev_box_id: prevAdj != null ? boxes[prevAdj].id : null,
              prev_box_number: prevAdj != null ? boxes[prevAdj].number : null,
              title: 'Clip exceeds H3 maximum frame budget',
              message: `Clip ${box.number} plays ${layout.played[idx]} frames, exceeding the ${maxAllowed}-frame H3 limit${fresh ? '' : ` (${norm.max_frames} max minus ${context} carried)`}.`,
              suggestion: `Shorten Clip ${box.number} to at most ${maxAllowed} frames or split the shot.`,
              auto_fixable: false,
              fix_action: null,
              fix_target: null,
              details: {
                conflict_type: 'max_frames_exceeded',
                played_frames: layout.played[idx],
                max_allowed: maxAllowed,
                context_frames: context,
              },
            });
          }
        }

        // --- Rule 3: Unrendered / Outdated Upstream Continuation or Memory Prerequisite ---
        const seenUpstreamForBox = new Set();
        if (!fresh && prevAdj != null) {
          let chainCursor = prevAdj;
          while (chainCursor != null) {
            const upBox = boxes[chainCursor];
            if (queuedIds.has(upBox.id)) break;
            const upStatus = statuses.get(upBox.id) ?? 'done';
            if (upBox.disabled) {
              seenUpstreamForBox.add(upBox.id);
              const isPending = upStatus === 'pending';
              push({
                id: `upstream_prerequisite_missing:disabled_continuation:${box.id}<-${upBox.id}`,
                kind: 'upstream_prerequisite_missing',
                severity: isPending ? 'error' : 'warning',
                box_id: box.id,
                box_number: box.number,
                prev_box_id: upBox.id,
                prev_box_number: upBox.number,
                title: 'Disabled upstream continuation clip',
                message: `Clip ${box.number} continues from Clip ${upBox.number}, which is muted (disabled).`,
                suggestion: `Switch Clip ${box.number} to a Cut or unmute Clip ${upBox.number}.`,
                auto_fixable: false,
                fix_action: null,
                fix_target: null,
                details: {
                  dependency_kind: 'continuation',
                  disabled_box_id: upBox.id,
                  disabled_box_number: upBox.number,
                  upstream_status: upStatus,
                },
              });
            } else if ((upStatus === 'pending' || upStatus === 'outdated') && !queuedIds.has(upBox.id)) {
              seenUpstreamForBox.add(upBox.id);
              const canInclude = !isExcluded(upBox);
              const isPending = upStatus === 'pending';
              push({
                id: `upstream_prerequisite_missing:${box.id}<-${upBox.id}`,
                kind: 'upstream_prerequisite_missing',
                severity: isPending ? 'error' : 'warning',
                box_id: box.id,
                box_number: box.number,
                prev_box_id: upBox.id,
                prev_box_number: upBox.number,
                title: isPending
                  ? 'Unrendered upstream continuation clip'
                  : 'Outdated upstream continuation clip skipped',
                message: `Clip ${box.number} continues from Clip ${upBox.number}, which is ${isPending ? 'unrendered' : 'outdated'} and not included in this batch.`,
                suggestion: `Include Clip ${upBox.number} in this batch before rendering Clip ${box.number}.`,
                auto_fixable: canInclude,
                fix_action: canInclude ? 'include_upstream_box' : null,
                fix_target: {
                  box_id: upBox.id,
                  box_number: upBox.number,
                  key: `box:${upBox.id}`,
                  dependency_kind: 'continuation',
                  upstream_status: upStatus,
                },
              });
            }
            if (layout.fresh[chainCursor]) break;
            chainCursor = layout.prevAdj[chainCursor];
          }
        }

        // Flag disabled `loop_to_start` anchor clip (runtime requires raw first_clip_index).
        const firstIdx = layout.firstClipIdx;
        if (box.loop_to_start && firstIdx != null && firstIdx !== idx) {
          const loopBox = boxes[firstIdx];
          if (loopBox.disabled && !queuedIds.has(loopBox.id) && !seenUpstreamForBox.has(loopBox.id)) {
            seenUpstreamForBox.add(loopBox.id);
            const upStatus = statuses.get(loopBox.id) ?? 'done';
            const isPending = upStatus === 'pending';
            push({
              id: `upstream_prerequisite_missing:disabled_loop:${box.id}<-${loopBox.id}`,
              kind: 'upstream_prerequisite_missing',
              severity: isPending ? 'error' : 'warning',
              box_id: box.id,
              box_number: box.number,
              prev_box_id: loopBox.id,
              prev_box_number: loopBox.number,
              title: 'Disabled loop-to-start anchor clip',
              message: `Clip ${box.number} loops back to Clip ${loopBox.number}, which is muted (disabled).`,
              suggestion: `Turn off Loop to start on Clip ${box.number} or unmute Clip ${loopBox.number}.`,
              auto_fixable: false,
              fix_action: null,
              fix_target: null,
              details: {
                dependency_kind: 'loop',
                disabled_box_id: loopBox.id,
                disabled_box_number: loopBox.number,
                upstream_status: upStatus,
              },
            });
          }
        }

        // Warn (non-blocking) when an active clip explicitly pins a disabled clip.
        if (hasDisabledBox) {
          if (box.memory === 'selected' || box.memory === 'framepack') {
            for (const item of box.memories) {
              const pinIdx = layout.indexById.get(item.box);
              if (pinIdx == null || !boxes[pinIdx].disabled) continue;
              const pinBox = boxes[pinIdx];
              push({
                id: `upstream_prerequisite_missing:disabled_pin:${box.id}<-${pinBox.id}`,
                kind: 'upstream_prerequisite_missing',
                severity: 'warning',
                box_id: box.id,
                box_number: box.number,
                prev_box_id: pinBox.id,
                prev_box_number: pinBox.number,
                title: 'Pinned visual memory clip is muted',
                message: `Clip ${box.number} explicitly pins Clip ${pinBox.number} for visual memory, but Clip ${pinBox.number} is muted (disabled) and will be skipped.`,
                suggestion: `Unmute Clip ${pinBox.number} to restore this pin, or remove the pin from Clip ${box.number}.`,
                auto_fixable: false,
                fix_action: null,
                fix_target: null,
                details: {
                  dependency_kind: 'disabled_pin',
                  pin_source: 'box_memories',
                  disabled_box_id: pinBox.id,
                  disabled_box_number: pinBox.number,
                },
              });
            }
          }
          if ((box.memory === 'cast' || box.memory === 'framepack') && norm.bible_entities.size > 0) {
            if (scanIndex == null) scanIndex = buildScanIndex(norm, layout);
            const pinEntityIds = [];
            if (box.memory === 'cast') {
              if (isRecord(box.schedule)) {
                for (const eid of box.schedule.entities ?? []) pinEntityIds.push(eid);
                if (!box.new_scene && box.schedule.place) pinEntityIds.push(box.schedule.place);
              }
            } else {
              for (const eid of [...scanIndex.boxEntities[idx]].sort()) pinEntityIds.push(eid);
            }
            if (pinEntityIds.length > 0) {
              const pinScope = scanIndex.trackScope;
              const {indexById: pinIndexById} = layout;
              const pinPlayed = box.memory === 'framepack'
                ? scanIndex.effectiveFrames
                : layout.played;
              const pinMentioned = scanIndex.mentionedImages;
              const seenPinEnts = new Set();
              for (const entId of pinEntityIds) {
                if (seenPinEnts.has(entId)) continue;
                seenPinEnts.add(entId);
                const ent = norm.bible_entities.get(entId);
                if (
                  !ent
                  || !Array.isArray(ent.pins)
                  || ent.pins.length === 0
                  || shownByPicture(box, pinIndexById, idx, ent, pinScope, pinMentioned)
                ) continue;
                const {lookStart} = activeLookInfo(ent, pinIndexById, idx, pinScope);
                const allValidPins = validEntityPins(ent, pinIndexById, idx, {scope: pinScope, lookStart, played: pinPlayed});
                const winningPin = bestEntityPin(allValidPins);
                if (winningPin == null) continue;
                const pinIdx = winningPin[1];
                if (!boxes[pinIdx].disabled) continue;
                const pinBox = boxes[pinIdx];
                push({
                  id: `upstream_prerequisite_missing:disabled_entity_pin:${box.id}<-${pinBox.id}:${entId}`,
                  kind: 'upstream_prerequisite_missing',
                  severity: 'warning',
                  box_id: box.id,
                  box_number: box.number,
                  prev_box_id: pinBox.id,
                  prev_box_number: pinBox.number,
                  title: 'Pinned Story bible clip is muted',
                  message: `Clip ${box.number} references ${ent.name}, whose Story bible pin targets muted (disabled) Clip ${pinBox.number} and will be skipped.`,
                  suggestion: `Unmute Clip ${pinBox.number} to restore the pin for ${ent.name}, or update the Story bible pin.`,
                  auto_fixable: false,
                  fix_action: null,
                  fix_target: null,
                  details: {
                    dependency_kind: 'disabled_pin',
                    pin_source: 'story_bible',
                    entity_id: entId,
                    entity_name: ent.name,
                    disabled_box_id: pinBox.id,
                    disabled_box_number: pinBox.number,
                  },
                });
              }
            }
          }
        }

        if (hasUnqueuedBlocking) {
          if (scanIndex == null) scanIndex = buildScanIndex(norm, layout);
          for (const [srcIdx, depKind] of memorySourceDependencies(norm, layout, idx, plan, scanIndex)) {
            const upBox = boxes[srcIdx];
            if (seenUpstreamForBox.has(upBox.id)) continue;
            const upStatus = statuses.get(upBox.id) ?? 'done';
            if ((upStatus === 'pending' || upStatus === 'outdated') && !queuedIds.has(upBox.id)) {
              seenUpstreamForBox.add(upBox.id);
              const canInclude = !isExcluded(upBox);
              const isPending = upStatus === 'pending';
              const depLabel = depKind === 'loop' ? 'loop-to-start anchor' : 'visual memory source';
              push({
                id: `upstream_prerequisite_missing:${box.id}<-${upBox.id}`,
                kind: 'upstream_prerequisite_missing',
                severity: isPending ? 'error' : 'warning',
                box_id: box.id,
                box_number: box.number,
                prev_box_id: upBox.id,
                prev_box_number: upBox.number,
                title: isPending
                  ? `Unrendered upstream ${depLabel}`
                  : `Outdated upstream ${depLabel} skipped`,
                message: `Clip ${box.number} references Clip ${upBox.number} (${depLabel}), which is ${isPending ? 'unrendered' : 'outdated'} and not included in this batch.`,
                suggestion: `Include Clip ${upBox.number} in this batch so Clip ${box.number} uses current frames.`,
                auto_fixable: canInclude,
                fix_action: canInclude ? 'include_upstream_box' : null,
                fix_target: {
                  box_id: upBox.id,
                  box_number: upBox.number,
                  key: `box:${upBox.id}`,
                  dependency_kind: depKind,
                  upstream_status: upStatus,
                },
              });
            }
          }
        }

        // --- Rule 1: Disconnected Same-Scene Cut (cut: true, new_scene: false, memory: 'off') ---
        if (prevActive != null && box.cut && !box.new_scene && box.memory === 'off') {
          const prevBox = boxes[prevActive];
          const carriedPlace = !currPlace ? activePlace : currPlace;
          const targetMem = hasCastBinding(box, carriedPlace) ? 'cast' : 'scene';
          push({
            id: `disconnected_same_scene_cut:${box.id}`,
            kind: 'disconnected_same_scene_cut',
            severity: 'warning',
            box_id: box.id,
            box_number: box.number,
            prev_box_id: prevBox.id,
            prev_box_number: prevBox.number,
            title: 'Disconnected same-scene cut (Visual Memory is Off)',
            message: `Clip ${box.number} cuts within the same scene as Clip ${prevBox.number} with Visual Memory set to Off, causing H3 to forget the room and on-set characters.`,
            suggestion: `Upgrade Clip ${box.number} Visual Memory from Off to ${targetMem === 'cast' ? 'Cast' : 'Scene'}.`,
            auto_fixable: true,
            fix_action: 'upgrade_memory',
            fix_target: {
              box_id: box.id,
              box_number: box.number,
              field: 'memory',
              from: 'off',
              to: targetMem,
            },
          });
        }

        // --- Rule 2: Same-Scene Place / Cast Drop or Unannounced Subject Pop-In ---
        if (prevActive != null && !isNewScene) {
          const prevBox = boxes[prevActive];
          // 2A & 2B: schedule.place vanished or jumped without new_scene
          if (activePlace && !currPlace) {
            const placeEnt = norm.bible_entities.get(activePlace);
            const placeName = placeEnt ? placeEnt.name : activePlace;
            push({
              id: `same_scene_place_drop:${box.id}`,
              kind: 'same_scene_place_drop',
              severity: 'warning',
              box_id: box.id,
              box_number: box.number,
              prev_box_id: prevBox.id,
              prev_box_number: prevBox.number,
              title: 'Same-scene location dropped from schedule',
              message: `Clip ${box.number} stays in the same scene as Clip ${prevBox.number} (${placeName}), but schedule.place is unset.`,
              suggestion: `Carry schedule.place (${placeName}) onto Clip ${box.number}.`,
              auto_fixable: true,
              fix_action: 'carry_schedule_place',
              fix_target: {
                box_id: box.id,
                box_number: box.number,
                field: 'schedule.place',
                from: null,
                to: activePlace,
                place_name: placeName,
              },
            });
          } else if (activePlace && currPlace && currPlace !== activePlace && box.plate_changes.length === 0) {
            const fromEnt = norm.bible_entities.get(activePlace);
            const toEnt = norm.bible_entities.get(currPlace);
            const fromName = fromEnt ? fromEnt.name : activePlace;
            const toName = toEnt ? toEnt.name : currPlace;
            push({
              id: `same_scene_place_jump:${box.id}`,
              kind: 'same_scene_place_jump',
              severity: 'warning',
              box_id: box.id,
              box_number: box.number,
              prev_box_id: prevBox.id,
              prev_box_number: prevBox.number,
              title: 'Location jumped without New scene',
              message: `Clip ${box.number} changes schedule.place from ${fromName} to ${toName} while join is '${join}' (not New scene).`,
              suggestion: `Mark Clip ${box.number} as New scene, or keep schedule.place at ${fromName}.`,
              auto_fixable: false,
              fix_action: null,
              fix_target: null,
              details: {
                from_place: activePlace,
                from_place_name: fromName,
                to_place: currPlace,
                to_place_name: toName,
                join,
              },
            });
          }

          // 2C: Unannounced Subject Pop-In ("person showing from nowhere")
          const prevSubjects = subjectsByIdx[prevActive];
          const prevSubjectKeys = new Set(prevSubjects.map((s) => s.key));
          const baselineKeys = join === 'continue'
            ? prevSubjectKeys
            : new Set([...prevSubjectKeys, ...sceneOnSet.keys()]);
          if (currSubjects.length > 0 && (prevSubjects.length > 0 || sceneOnSet.size > 0)) {
            const popIns = currSubjects.filter((s) => !baselineKeys.has(s.key));
            if (popIns.length > 0 && !hasEntranceOrRevealCue(box)) {
              const names = popIns.map((s) => s.label).join(', ');
              push({
                id: `unannounced_subject_pop_in:${box.id}`,
                kind: 'unannounced_subject_pop_in',
                severity: 'warning',
                box_id: box.id,
                box_number: box.number,
                prev_box_id: prevBox.id,
                prev_box_number: prevBox.number,
                title: 'Unannounced character / subject pop-in',
                message: `${names} appears in Clip ${box.number} (${join} from Clip ${prevBox.number}) without being on-set in Clip ${prevBox.number} and without an entrance or camera-reveal cue.`,
                suggestion: `Add an entrance or camera-reveal verb in Clip ${box.number}, include ${names} in Clip ${prevBox.number}, or mark Clip ${box.number} as New scene.`,
                auto_fixable: false,
                fix_action: null,
                fix_target: null,
                details: {
                  subjects: popIns.map((s) => s.label),
                  subject_keys: popIns.map((s) => s.key),
                  join,
                },
              });
            }
          }

          // 2D: Same-Scene Cast Drop
          if (prevSubjects.length > 0) {
            const droppedAllSchedule = isRecord(prevBox.schedule)
              && (prevBox.schedule.entities?.length ?? 0) > 0
              && box.schedule == null
              && currSubjects.length === 0;
            if (join === 'continue' || droppedAllSchedule) {
              const dropped = prevSubjects.filter((s) => !currSubjectMap.has(s.key));
              if (dropped.length > 0 && !hasExitCue(prevBox) && !hasExitCue(box) && !hasIsolationFramingCue(box)) {
                const names = dropped.map((s) => s.label).join(', ');
                push({
                  id: `same_scene_cast_drop:${box.id}`,
                  kind: 'same_scene_cast_drop',
                  severity: 'warning',
                  box_id: box.id,
                  box_number: box.number,
                  prev_box_id: prevBox.id,
                  prev_box_number: prevBox.number,
                  title: 'On-set character dropped across continuous join',
                  message: `${names} was on-set in Clip ${prevBox.number} but vanishes from Clip ${box.number} (${join}) without an exit or close-up framing cue.`,
                  suggestion: `Keep ${names} scheduled in Clip ${box.number}, add an exit or close-up cue, or switch Clip ${box.number} to a Cut.`,
                  auto_fixable: false,
                  fix_action: null,
                  fix_target: null,
                  details: {
                    subjects: dropped.map((s) => s.label),
                    subject_keys: dropped.map((s) => s.key),
                    join,
                  },
                });
              }
            }
          }
        }
      }

      if (currPlace) activePlace = currPlace;
      if (hasExitCue(box)) {
        sceneOnSet = new Map(currSubjectMap);
      } else {
        for (const [k, v] of currSubjectMap.entries()) sceneOnSet.set(k, v);
      }
    }
  }

  if (
    isRecord(vramEstimate)
    && (vramEstimate.risk === 'high_risk' || vramEstimate.risk === 'tight')
  ) {
    const isHigh = vramEstimate.risk === 'high_risk';
    const freeStr = formatVramBytes(vramEstimate.free_vram_bytes);
    const reqStr = formatVramBytes(vramEstimate.required_vram_bytes);
    const llmNote = vramEstimate.local_llm_resident
      ? ` A local story LLM${vramEstimate.local_llm_model ? ` (${vramEstimate.local_llm_model})` : ''} is currently holding GPU VRAM.`
      : '';
    const defaultMsg = isHigh
      ? `Estimated render memory (${reqStr} with margin) exceeds available GPU VRAM (${freeStr}).${llmNote}`
      : `Available GPU VRAM (${freeStr}) is below the recommended safety margin (${reqStr}).${llmNote}`;
    const suggestionParts = [];
    if (vramEstimate.local_llm_resident) suggestionParts.push('unload the local LLM');
    if (!vramEstimate.vae_chunking) suggestionParts.push('enable VAE chunking');
    suggestionParts.push('lower clip duration');
    push({
      id: 'vram_headroom:gpu',
      kind: 'vram_headroom',
      severity: 'warning',
      box_id: 'gpu',
      box_number: null,
      title: isHigh ? 'High CUDA OOM risk before render' : 'Tight GPU VRAM headroom',
      message: (typeof vramEstimate.risk_reason === 'string' && vramEstimate.risk_reason.trim())
        ? `${vramEstimate.risk_reason.trim().replace(/\.+$/, '')}.${llmNote}`
        : defaultMsg,
      suggestion: `Apply a mitigation chip (${suggestionParts.join(', ')}) or continue with Queue Render Anyway.`,
      auto_fixable: false,
      fix_action: null,
      fix_target: null,
      details: {
        risk: vramEstimate.risk,
        free_vram_bytes: vramEstimate.free_vram_bytes ?? null,
        required_vram_bytes: vramEstimate.required_vram_bytes ?? null,
        estimated_peak_vram_bytes: vramEstimate.estimated_peak_vram_bytes ?? null,
        local_llm_resident: Boolean(vramEstimate.local_llm_resident),
        mitigations: Array.isArray(vramEstimate.mitigations) ? vramEstimate.mitigations : [],
      },
    });
  }

  const renderRank = new Map(layout.renderOrder.map((idx, pos) => [boxes[idx].id, pos]));
  warnings.sort((a, b) => (
    ((renderRank.get(a.box_id) ?? 999999) - (renderRank.get(b.box_id) ?? 999999))
    || ((RULE_ORDER[a.kind] ?? 99) - (RULE_ORDER[b.kind] ?? 99))
    || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0)
  ));

  const byKind = {};
  let errorCount = 0;
  let warningCount = 0;
  let autoFixableCount = 0;
  for (const w of warnings) {
    byKind[w.kind] = (byKind[w.kind] ?? 0) + 1;
    if (w.severity === 'error') errorCount += 1;
    else warningCount += 1;
    if (w.auto_fixable) autoFixableCount += 1;
  }

  const queuedOrdered = layout.renderOrder
    .map((i) => boxes[i])
    .filter((b) => queuedIds.has(b.id) && !isExcluded(b))
    .map((b) => b.id);
  const elapsedMs = Math.round((nowMs() - t0) * 1000) / 1000;

  return {
    ok: true,
    clean: warnings.length === 0,
    elapsed_ms: elapsedMs,
    context_frames: context,
    queued_box_ids: queuedOrdered,
    warnings,
    summary: {
      total: warnings.length,
      error_count: errorCount,
      warning_count: warningCount,
      auto_fixable_count: autoFixableCount,
      manual_count: warnings.length - autoFixableCount,
      queued_box_count: queuedOrdered.length,
      clean: warnings.length === 0,
      by_kind: byKind,
    },
  };
}

function setBoxPlaceInPlace(box, placeId, {restoreNone = false} = {}) {
  if (restoreNone) {
    delete box.schedule;
    return;
  }
  if (!isRecord(box.schedule)) {
    box.schedule = {entities: [], place: placeId};
  } else {
    if (!Array.isArray(box.schedule.entities)) box.schedule.entities = [];
    box.schedule.place = placeId;
  }
}

export function applyContinuityAutoFixes(
  timeline,
  {
    plan = null,
    steps = null,
    selectedKeys = null,
    contextFrames = null,
    boxStatuses = null,
    includeUpstream = true,
    mutateTimeline = true,
    editor = null,
    history = null,
    undoStep = null,
    commit = null,
  } = {},
) {
  const targetTimeline = timeline ?? editor?.state ?? null;
  if (!isRecord(targetTimeline) || !Array.isArray(targetTimeline.boxes)) {
    return {
      applied: [],
      timeline_mutated: false,
      selection_expanded: false,
      added_keys: [],
      selected_keys: selectedKeys instanceof Set ? new Set(selectedKeys) : [...(selectedKeys ?? [])],
      preflight: {ok: true, clean: true, elapsed_ms: 0, context_frames: DEFAULT_CONTEXT_FRAMES, queued_box_ids: [], warnings: [], summary: {total: 0, error_count: 0, warning_count: 0, auto_fixable_count: 0, manual_count: 0, queued_box_count: 0, clean: true, by_kind: {}}},
      undo() {},
    };
  }

  const effCtx = contextFrames ?? editor?.host?.context?.() ?? null;
  const initial = runContinuityPreflight(targetTimeline, {
    plan,
    steps,
    selectedKeys,
    contextFrames: effCtx,
    boxStatuses,
  });
  const norm = normalizePreflightTimeline(targetTimeline, {contextFrames: effCtx});
  const indexById = new Map(norm.boxes.map((b, i) => [b.id, i]));

  // Plan all safe timeline mutations first so they execute inside a single undoable history transaction.
  const plannedMutations = [];
  const carriedPlacesById = new Map();
  const skippedLockedById = new Map();
  const recordSkippedLocked = (rawBox, target) => {
    if (!target?.box_id || skippedLockedById.has(target.box_id)) return;
    const track = tracks.trackForBox(targetTimeline, rawBox);
    skippedLockedById.set(target.box_id, {
      box_id: target.box_id,
      box_number: target.box_number,
      track_id: track?.id ?? rawBox?.track ?? null,
      track_name: track?.name || rawBox?.track || 'Locked track',
    });
  };

  if (mutateTimeline) {
    for (const w of initial.warnings) {
      if (w.kind !== 'same_scene_place_drop' || !w.auto_fixable) continue;
      const target = w.fix_target;
      const idx = indexById.get(target.box_id);
      if (idx == null || !isRecord(targetTimeline.boxes[idx])) continue;
      const rawBox = targetTimeline.boxes[idx];
      if (tracks.isBoxOnLockedTrack(targetTimeline, rawBox)) {
        recordSkippedLocked(rawBox, target);
        continue;
      }
      const hadSchedule = isRecord(rawBox.schedule);
      const prevPlace = hadSchedule && typeof rawBox.schedule.place === 'string' ? rawBox.schedule.place : null;
      const newPlace = target.to;
      carriedPlacesById.set(target.box_id, newPlace);
      plannedMutations.push({
        type: 'place',
        idx,
        boxId: target.box_id,
        boxNumber: target.box_number,
        prevVal: prevPlace,
        hadSchedule,
        newVal: newPlace,
        placeName: target.place_name || newPlace,
      });
    }

    for (const w of initial.warnings) {
      if (w.kind !== 'disconnected_same_scene_cut' || !w.auto_fixable) continue;
      const target = w.fix_target;
      const idx = indexById.get(target.box_id);
      if (idx == null || !isRecord(targetTimeline.boxes[idx])) continue;
      const rawBox = targetTimeline.boxes[idx];
      if (tracks.isBoxOnLockedTrack(targetTimeline, rawBox)) {
        recordSkippedLocked(rawBox, target);
        continue;
      }
      const boxNorm = norm.boxes[idx];
      const hadMemProp = Object.hasOwn(rawBox, 'memory');
      const prevMem = boxNorm.memory;
      const newMem = hasCastBinding(boxNorm, carriedPlacesById.get(target.box_id)) ? 'cast' : target.to;
      if (prevMem === newMem) continue;
      plannedMutations.push({
        type: 'memory',
        idx,
        boxId: target.box_id,
        boxNumber: target.box_number,
        prevVal: prevMem,
        hadMemProp,
        newVal: newMem,
      });
    }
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
      else if (typeof history.record === 'function') history.record(targetTimeline, 'Auto-fix continuity gaps');
    }
    commit?.();
  };
  const endTx = () => {
    editor?.host?.undoStep?.();
    history?.endGroup?.();
    undoStep?.();
  };

  const applied = [];
  const timelineMutated = plannedMutations.length > 0;
  if (timelineMutated) {
    beginTx();
    for (const mut of plannedMutations) {
      const rawBox = targetTimeline.boxes[mut.idx];
      if (mut.type === 'place') {
        setBoxPlaceInPlace(rawBox, mut.newVal);
        applied.push({
          kind: 'same_scene_place_drop',
          box_id: mut.boxId,
          box_number: mut.boxNumber,
          field: 'schedule.place',
          from: mut.prevVal,
          to: mut.newVal,
          summary: `Carried schedule.place '${mut.placeName}' onto Clip ${mut.boxNumber}`,
        });
      } else if (mut.type === 'memory') {
        rawBox.memory = mut.newVal;
        applied.push({
          kind: 'disconnected_same_scene_cut',
          box_id: mut.boxId,
          box_number: mut.boxNumber,
          field: 'memory',
          from: mut.prevVal,
          to: mut.newVal,
          summary: `Upgraded Clip ${mut.boxNumber} Visual Memory from Off to ${mut.newVal === 'cast' ? 'Cast' : 'Scene'}`,
        });
      }
    }
    commitTx();
    endTx();
  }

  const nextSelectedSet = new Set(selectedKeys ?? []);
  const addedKeys = [];
  const simSteps = Array.isArray(steps) ? [...steps] : null;

  if (includeUpstream) {
    for (let pass = 0; pass <= norm.boxes.length; pass += 1) {
      const interim = runContinuityPreflight(targetTimeline, {
        plan,
        steps: simSteps,
        selectedKeys: selectedKeys != null ? nextSelectedSet : null,
        contextFrames: effCtx,
        boxStatuses,
      });
      let newlyAdded = false;
      for (const w of interim.warnings) {
        if (w.kind !== 'upstream_prerequisite_missing' || !w.auto_fixable) continue;
        const target = w.fix_target;
        const {key, box_id: upId} = target;
        if (!nextSelectedSet.has(key)) {
          nextSelectedSet.add(key);
          addedKeys.push(key);
          newlyAdded = true;
          applied.push({
            kind: 'upstream_prerequisite_missing',
            box_id: upId,
            box_number: target.box_number,
            field: 'selected_keys',
            from: false,
            to: true,
            summary: `Included upstream Clip ${target.box_number} (${target.dependency_kind}) in batch`,
          });
        }
        if (simSteps && !simSteps.some((s) => s.kind === 'box' && s.id === upId)) {
          simSteps.push({
            kind: 'box',
            id: upId,
            number: target.box_number,
            role: target.upstream_status === 'outdated' ? 'outdated' : 'unrendered',
          });
          newlyAdded = true;
        }
      }
      if (!newlyAdded) break;
    }

    if (simSteps) {
      const renderPosById = new Map();
      const layoutForOrder = buildLayout(norm);
      layoutForOrder.renderOrder.forEach((boxIdx, pos) => {
        renderPosById.set(norm.boxes[boxIdx].id, pos);
      });
      simSteps.sort((a, b) => (
        ((a.kind === 'box' ? (renderPosById.get(a.id) ?? indexById.get(a.id) ?? 999999) : 999999))
        - ((b.kind === 'box' ? (renderPosById.get(b.id) ?? indexById.get(b.id) ?? 999999) : 999999))
      ));
      const {statuses: resolvedStatuses} = resolveQueuedAndStatuses(norm, layoutForOrder, {
        plan,
        steps: simSteps,
        selectedKeys: (selectedKeys != null || addedKeys.length > 0) ? nextSelectedSet : null,
        boxStatuses,
      });
      const boxLastPos = new Map();
      simSteps.forEach((s, pos) => {
        if (s.kind === 'box' && typeof s.id === 'string') boxLastPos.set(s.id, pos);
      });
      for (let pos = 0; pos < simSteps.length; pos += 1) {
        const s = simSteps[pos];
        if (s.kind !== 'box' || typeof s.id === 'string' === false) continue;
        const boxIdx = indexById.get(s.id);
        if (boxIdx == null) continue;
        let followingId = isRecord(plan?.box_meta?.[s.id]) && typeof plan.box_meta[s.id].following_id === 'string'
          ? plan.box_meta[s.id].following_id
          : null;
        if (!followingId) {
          const nextIdx = layoutForOrder.nextAdj[boxIdx];
          if (nextIdx != null && !layoutForOrder.fresh[nextIdx]) {
            const nextBox = norm.boxes[nextIdx];
            if (nextBox && !isExcluded(nextBox)) {
              const nextStatus = resolvedStatuses.get(nextBox.id) ?? 'done';
              if (nextStatus === 'done' || nextStatus === 'outdated') {
                followingId = nextBox.id;
              }
            }
          }
        }
        const followerScheduledAfter = Boolean(
          followingId && (boxLastPos.get(followingId) ?? -1) > pos,
        );
        if (followerScheduledAfter) {
          s.unfreeze_ending = true;
        } else {
          delete s.unfreeze_ending;
        }
      }
    }
  }

  if (selectedKeys instanceof Set) {
    for (const k of addedKeys) selectedKeys.add(k);
  }

  const post = runContinuityPreflight(targetTimeline, {
    plan,
    steps: simSteps,
    selectedKeys: (selectedKeys != null || addedKeys.length > 0) ? nextSelectedSet : null,
    contextFrames: effCtx,
    boxStatuses,
  });

  let undone = false;
  const undo = () => {
    if (undone) return false;
    undone = true;
    if (timelineMutated) {
      if (history && typeof history.undo === 'function' && history.canUndo && !editor) {
        history.undo();
      } else {
        beginTx();
        for (let i = plannedMutations.length - 1; i >= 0; i -= 1) {
          const mut = plannedMutations[i];
          const rawBox = targetTimeline.boxes[mut.idx];
          if (!isRecord(rawBox)) continue;
          if (mut.type === 'place') {
            setBoxPlaceInPlace(rawBox, mut.prevVal, {restoreNone: !mut.hadSchedule});
          } else if (mut.type === 'memory') {
            if (mut.hadMemProp) rawBox.memory = mut.prevVal;
            else delete rawBox.memory;
          }
        }
        commitTx();
        endTx();
      }
    }
    if (selectedKeys instanceof Set) {
      for (const k of addedKeys) selectedKeys.delete(k);
    }
    for (const k of addedKeys) nextSelectedSet.delete(k);
    return true;
  };

  const skippedLocked = [...skippedLockedById.values()];
  if (skippedLocked.length > 0 && editor) {
    const trackNames = [...new Set(skippedLocked.map((item) => item.track_name))];
    const skippedMsg = `Skipped ${skippedLocked.length} clip${skippedLocked.length === 1 ? '' : 's'} on ${trackNames.length === 1 ? `locked track (${trackNames[0]})` : `locked tracks (${trackNames.join(', ')})`}.`;
    if (!timelineMutated) {
      if (typeof editor.notifyTrackLocked === 'function') editor.notifyTrackLocked(skippedMsg);
      else editor.host?.showStatusToast?.(skippedMsg, {error: true});
    } else {
      editor.host?.showStatusToast?.(skippedMsg, {error: true});
    }
  }

  return {
    applied,
    timeline_mutated: timelineMutated,
    selection_expanded: addedKeys.length > 0,
    added_keys: addedKeys,
    selected_keys: selectedKeys instanceof Set ? selectedKeys : [...nextSelectedSet],
    steps: simSteps ? simSteps.map((s) => ({...s})) : null,
    skipped_locked: skippedLocked,
    skipped_locked_count: skippedLocked.length,
    preflight: post,
    undo,
  };
}

export function filterStaticPreflightWarnings(warnings, steps) {
  const list = Array.isArray(warnings) ? warnings : [];
  const queuedIds = new Set(
    (Array.isArray(steps) ? steps : [])
      .filter((s) => isRecord(s) && s.kind === 'box' && typeof s.id === 'string')
      .map((s) => s.id),
  );
  const filtered = list.filter((w) => {
    if (!isRecord(w) || !queuedIds.has(w.box_id)) return false;
    if (w.kind === 'upstream_prerequisite_missing' && w.fix_target?.box_id && queuedIds.has(w.fix_target.box_id)) {
      return false;
    }
    return true;
  });
  const byKind = {};
  let errorCount = 0;
  let warningCount = 0;
  let autoFixableCount = 0;
  for (const w of filtered) {
    byKind[w.kind] = (byKind[w.kind] ?? 0) + 1;
    if (w.severity === 'error') errorCount += 1;
    else warningCount += 1;
    if (w.auto_fixable) autoFixableCount += 1;
  }
  return {
    ok: true,
    clean: filtered.length === 0,
    elapsed_ms: 0,
    context_frames: DEFAULT_CONTEXT_FRAMES,
    queued_box_ids: [...queuedIds],
    warnings: filtered,
    summary: {
      total: filtered.length,
      error_count: errorCount,
      warning_count: warningCount,
      auto_fixable_count: autoFixableCount,
      manual_count: filtered.length - autoFixableCount,
      queued_box_count: queuedIds.size,
      clean: filtered.length === 0,
      by_kind: byKind,
    },
  };
}

function formatAutoFixBadge(warning) {
  if (!warning.auto_fixable || !warning.fix_target) return '';
  if (warning.fix_action === 'upgrade_memory') {
    return `Auto-fix: Memory → ${warning.fix_target.to === 'cast' ? 'Cast' : 'Scene'}`;
  }
  if (warning.fix_action === 'carry_schedule_place') {
    return `Auto-fix: Place → ${warning.fix_target.place_name || warning.fix_target.to}`;
  }
  if (warning.fix_action === 'include_upstream_box') {
    return `Auto-fix: +Clip ${warning.fix_target.box_number}`;
  }
  return 'Auto-fix ready';
}

export function createContinuityPreflightPanel({
  onAutoFix = null,
  onUndoAutoFix = null,
  onQueueAnyway = null,
  onToggleIncludeUpstream = null,
  onVramMitigate = null,
  onVramFocusFallback = null,
  showVramMeter = true,
  autoFixLabel = 'Auto-Fix Safe Continuity Gaps',
  allowIncludeUpstream = true,
} = {}) {
  ensureContinuityPreflightStyle();

  let includeUpstream = Boolean(allowIncludeUpstream);

  const root = el('section', 'h3ccp-guard');
  root.setAttribute('aria-label', 'Continuity preflight guard');
  root.hidden = true;

  const head = el('div', 'h3ccp-head');
  const titleRow = el('div', 'h3ccp-title-row');
  const titleEl = el('span', 'h3ccp-title', 'Continuity Preflight');
  const countPill = el('span', 'h3ccp-pill');
  titleRow.append(titleEl, countPill);
  head.append(titleRow);

  const appliedSummaryEl = el('div', 'h3ccp-applied-summary');
  appliedSummaryEl.hidden = true;

  const vramMeter = showVramMeter
    ? createVramMeter({
        compact: true,
        onMitigate: (mitigationId, meta) => {
          onVramMitigate?.(mitigationId, meta);
        },
        onFocusFallback: () => {
          onVramFocusFallback?.();
        },
      })
    : null;

  const listEl = el('div', 'h3ccp-list');

  const actionsEl = el('div', 'h3ccp-actions');
  const actionsLeft = el('div', 'h3ccp-actions-left');
  const actionsRight = el('div', 'h3ccp-actions-right');

  const autoFixBtn = el('button', 'h3ccp-btn h3ccp-btn-autofix', 'Auto-Fix Safe Continuity Gaps');
  if (autoFixLabel && autoFixLabel !== 'Auto-Fix Safe Continuity Gaps') {
    autoFixBtn.textContent = autoFixLabel;
  }
  autoFixBtn.type = 'button';
  autoFixBtn.dataset.action = 'autofix-continuity';
  autoFixBtn.addEventListener('click', () => {
    if (!autoFixBtn.disabled) onAutoFix?.({includeUpstream: allowIncludeUpstream && includeUpstream});
  });

  // Button-based aria-pressed toggle (never an <input type="checkbox">) so clip-list checkbox selectors stay exact.
  const upstreamToggleBtn = el('button', 'h3ccp-toggle', 'Include missing upstream clips: On');
  upstreamToggleBtn.type = 'button';
  upstreamToggleBtn.dataset.action = 'toggle-include-upstream';
  upstreamToggleBtn.setAttribute('aria-pressed', includeUpstream ? 'true' : 'false');
  if (!allowIncludeUpstream) {
    upstreamToggleBtn.hidden = true;
    upstreamToggleBtn.disabled = true;
  }
  upstreamToggleBtn.title = 'Expand batch selection to include missing or outdated upstream continuation and memory prerequisites during Auto-Fix';
  upstreamToggleBtn.addEventListener('click', () => {
    if (!allowIncludeUpstream || upstreamToggleBtn.disabled) return;
    includeUpstream = !includeUpstream;
    upstreamToggleBtn.setAttribute('aria-pressed', includeUpstream ? 'true' : 'false');
    upstreamToggleBtn.textContent = `Include missing upstream clips: ${includeUpstream ? 'On' : 'Off'}`;
    onToggleIncludeUpstream?.(includeUpstream);
  });

  const undoBtn = el('button', 'h3ccp-btn', 'Undo Auto-Fix');
  undoBtn.type = 'button';
  undoBtn.dataset.action = 'undo-autofix';
  undoBtn.hidden = true;
  undoBtn.addEventListener('click', () => {
    if (!undoBtn.disabled) onUndoAutoFix?.();
  });

  const queueAnywayBtn = el('button', 'h3ccp-btn', 'Queue Render Anyway');
  queueAnywayBtn.type = 'button';
  queueAnywayBtn.dataset.action = 'queue-render-anyway';
  queueAnywayBtn.title = 'Proceed and queue the selected render steps without blocking on continuity warnings';
  queueAnywayBtn.addEventListener('click', () => {
    if (!queueAnywayBtn.disabled) onQueueAnyway?.();
  });

  actionsLeft.append(autoFixBtn, upstreamToggleBtn, undoBtn);
  actionsRight.append(queueAnywayBtn);
  actionsEl.append(actionsLeft, actionsRight);

  root.append(head, appliedSummaryEl, ...(vramMeter ? [vramMeter.root] : []), listEl, actionsEl);

  function update({
    report = null,
    stepsCount = 0,
    lastAutoFix = null,
    canMutateTimeline = true,
    vramEstimate = null,
    vramLoading = false,
    vramMitigationBusy = null,
    vramMitigationError = '',
    vaeChunking = false,
    canLowerDuration = true,
  } = {}) {
    const warnings = report?.warnings ?? [];
    const summary = report?.summary ?? {total: 0, error_count: 0, warning_count: 0, auto_fixable_count: 0};
    const hasApplied = Boolean(lastAutoFix && lastAutoFix.applied?.length > 0);
    const hasVramUi = Boolean(vramMeter && (vramEstimate || vramLoading));

    vramMeter?.update({
      estimate: vramEstimate,
      loading: vramLoading,
      busyMitigationId: vramMitigationBusy,
      vaeChunking,
      canLowerDuration: Boolean(canMutateTimeline && canLowerDuration),
      mitigationError: vramMitigationError,
    });

    if (warnings.length === 0 && !hasApplied && !hasVramUi) {
      root.hidden = true;
      listEl.replaceChildren();
      return;
    }

    root.hidden = false;
    root.classList.toggle('h3ccp-guard-error', warnings.length > 0 && summary.error_count > 0);
    root.classList.toggle('h3ccp-guard-resolved', warnings.length === 0 && (hasApplied || vramEstimate?.risk === 'safe'));

    if (warnings.length === 0 && hasApplied) {
      titleEl.textContent = 'Continuity Preflight · Ready to render';
      countPill.className = 'h3ccp-pill h3ccp-pill-ok';
      countPill.textContent = `${lastAutoFix.applied.length} fixed`;
    } else if (warnings.length === 0 && hasVramUi) {
      titleEl.textContent = 'Continuity Preflight · Ready to render';
      countPill.className = vramEstimate?.risk === 'safe' ? 'h3ccp-pill h3ccp-pill-ok' : 'h3ccp-pill';
      countPill.textContent = vramLoading ? 'Checking VRAM…' : (vramEstimate?.risk === 'safe' ? 'VRAM OK' : 'VRAM unknown');
    } else {
      titleEl.textContent = 'Continuity Preflight Guard';
      countPill.className = summary.error_count > 0 ? 'h3ccp-pill h3ccp-pill-error' : 'h3ccp-pill';
      countPill.textContent = `${warnings.length} ${warnings.length === 1 ? 'issue' : 'issues'}`;
    }

    if (hasApplied) {
      appliedSummaryEl.hidden = false;
      appliedSummaryEl.textContent = `Applied ${lastAutoFix.applied.length} safe ${lastAutoFix.applied.length === 1 ? 'fix' : 'fixes'}: ${lastAutoFix.applied.map((f) => f.summary).join('; ')}.`;
      undoBtn.hidden = false;
    } else {
      appliedSummaryEl.hidden = true;
      appliedSummaryEl.textContent = '';
      undoBtn.hidden = true;
    }

    const effectiveIncludeUpstream = Boolean(allowIncludeUpstream && includeUpstream);
    const fixableWarnings = warnings.filter((w) => (
      w.auto_fixable
      && (w.kind === 'upstream_prerequisite_missing' ? effectiveIncludeUpstream : canMutateTimeline)
    ));
    const hasUpstreamWarnings = warnings.some((w) => w.kind === 'upstream_prerequisite_missing' && w.auto_fixable);

    const rows = warnings.map((w) => {
      const item = el('div', w.severity === 'error' ? 'h3ccp-item h3ccp-item-error' : 'h3ccp-item');
      item.dataset.warningKind = w.kind;
      item.dataset.boxId = w.box_id;
      const top = el('div', 'h3ccp-item-top');
      const clipLabel = w.kind === 'vram_headroom'
        ? 'GPU VRAM'
        : w.prev_box_number != null
          ? `Clip ${w.prev_box_number} → Clip ${w.box_number}`
          : `Clip ${w.box_number}`;
      top.append(
        el('span', 'h3ccp-clip-tag', clipLabel),
        el('span', 'h3ccp-kind-badge', w.kind === 'vram_headroom' ? 'VRAM risk' : (KIND_BADGE_LABELS[w.kind] || w.kind)),
      );
      const fixLabel = formatAutoFixBadge(w);
      if (fixLabel && (w.kind === 'upstream_prerequisite_missing' ? effectiveIncludeUpstream : canMutateTimeline)) {
        top.append(el('span', 'h3ccp-fix-badge', fixLabel));
      }
      const msg = el('div', 'h3ccp-msg', w.message);
      const hint = el('div', 'h3ccp-hint', w.suggestion);
      item.append(top, msg, hint);
      return item;
    });
    listEl.replaceChildren(...rows);
    listEl.hidden = rows.length === 0;

    autoFixBtn.hidden = fixableWarnings.length === 0;
    autoFixBtn.disabled = fixableWarnings.length === 0;
    autoFixBtn.title = fixableWarnings.length > 0
      ? `Apply ${fixableWarnings.length} undoable continuity ${fixableWarnings.length === 1 ? 'fix' : 'fixes'} in one transaction`
      : '';

    upstreamToggleBtn.hidden = !allowIncludeUpstream || !(hasUpstreamWarnings || fixableWarnings.length > 0);

    queueAnywayBtn.hidden = warnings.length === 0;
    queueAnywayBtn.disabled = stepsCount === 0;
  }

  return {
    root,
    vramMeter,
    autoFixButton: autoFixBtn,
    upstreamToggleButton: upstreamToggleBtn,
    undoButton: undoBtn,
    queueAnywayButton: queueAnywayBtn,
    get includeUpstream() {
      return includeUpstream;
    },
    update,
  };
}

export function openContinuityPreflightDialog({
  timeline = null,
  steps = [],
  boxStatuses = null,
  contextFrames = null,
  title = 'Continuity Preflight',
  subtitle = 'Review continuity and timing issues before queueing this render.',
  opener = null,
  mount = typeof document !== 'undefined' ? document.body : null,
  editor = null,
  history = null,
  undoStep = null,
  commit = null,
  canMutateTimeline = true,
  allowUpstreamPromotion = true,
  onAutoFix = null,
  estimateVram = null,
  initialVramEstimate = null,
  onVramMitigate = null,
  releaseLocalLlm: releaseLocalLlmFn = null,
  promptGraph = null,
  timing = null,
  vaeChunking: initialVaeChunking = false,
  fetchImpl = null,
} = {}) {
  const baseSteps = Array.isArray(steps) ? steps.map((s) => ({...s})) : [];
  const activeTimeline = timeline ?? editor?.state ?? null;
  const effectiveCanMutate = Boolean(canMutateTimeline && !editor?.readOnly?.length);
  if (!mount || typeof document === 'undefined' || !activeTimeline) {
    return Promise.resolve({
      action: 'proceed',
      steps: baseSteps,
      autoFixed: false,
      appliedFixes: [],
      promotedUpstream: false,
    });
  }

  ensureContinuityPreflightStyle();
  ensureFocusStyle();

  let currentSteps = baseSteps.map((s) => ({...s}));
  let currentReport = null;
  let currentVramEstimate = isRecord(initialVramEstimate) ? initialVramEstimate : null;
  let vramLoading = false;
  let vramMitigationBusy = null;
  let vramMitigationError = '';
  const vaeChunking = Boolean(initialVaeChunking);
  let vramReqSeq = 0;
  let dialogSettled = false;
  const autoFixHistory = [];
  const aggregatedAutoFix = () => (
    autoFixHistory.length > 0
      ? {applied: autoFixHistory.flatMap((entry) => entry.applied ?? [])}
      : null
  );
  let promotedUpstream = false;
  let confirmRender = null;

  const titleId = `h3ccp-dialog-title-${++preflightDialogSeq}`;
  const dialog = el('dialog', 'h3ccp-dialog');
  dialog.tabIndex = -1;
  dialog.setAttribute('data-h3c-surface', '');
  dialog.setAttribute('aria-labelledby', titleId);
  dialog.setAttribute('closedby', 'any');

  const head = el('div', 'h3ccp-dialog-head');
  const titleWrap = el('div');
  const titleEl = el('h2', 'h3ccp-dialog-title', title);
  titleEl.id = titleId;
  const subtitleEl = el('p', 'h3ccp-dialog-subtitle', subtitle);
  titleWrap.append(titleEl, subtitleEl);
  const closeBtn = el('button', 'h3ccp-dialog-close', '×');
  closeBtn.type = 'button';
  closeBtn.setAttribute('aria-label', 'Close');
  head.append(titleWrap, closeBtn);

  const body = el('div', 'h3ccp-dialog-body');
  const foot = el('div', 'h3ccp-dialog-foot');
  const cancelBtn = el('button', 'h3ccp-dialog-btn', 'Cancel');
  cancelBtn.type = 'button';
  const renderBtn = el('button', 'h3ccp-dialog-btn h3ccp-dialog-btn-primary', 'Render');
  renderBtn.type = 'button';
  renderBtn.dataset.action = 'confirm-preflight-render';
  renderBtn.hidden = true;
  renderBtn.disabled = true;
  foot.append(cancelBtn, renderBtn);

  const preflightPanel = createContinuityPreflightPanel({
    autoFixLabel: 'Apply Safe Fixes',
    allowIncludeUpstream: Boolean(allowUpstreamPromotion),
    onAutoFix: ({includeUpstream}) => {
      const effectiveInclude = Boolean(allowUpstreamPromotion && includeUpstream);
      const fixRes = applyContinuityAutoFixes(activeTimeline, {
        steps: currentSteps,
        contextFrames,
        boxStatuses,
        includeUpstream: effectiveInclude,
        mutateTimeline: canMutateTimeline,
        editor,
        history,
        undoStep,
        commit,
      });
      if (effectiveInclude && fixRes.added_keys.length > 0 && Array.isArray(fixRes.steps) && fixRes.steps.length > 0) {
        currentSteps = fixRes.steps.map((s) => ({...s}));
        promotedUpstream = true;
      }
      if (fixRes.applied.length > 0) {
        autoFixHistory.push(fixRes);
        onAutoFix?.(fixRes);
      }
      render();
      const focusTarget = (!renderBtn.hidden && !renderBtn.disabled)
        ? renderBtn
        : (!preflightPanel.queueAnywayButton.hidden && !preflightPanel.queueAnywayButton.disabled)
          ? preflightPanel.queueAnywayButton
          : (!preflightPanel.undoButton.hidden ? preflightPanel.undoButton : cancelBtn);
      focusTarget?.focus?.();
    },
    onUndoAutoFix: () => {
      if (!autoFixHistory.length) return;
      for (let i = autoFixHistory.length - 1; i >= 0; i -= 1) {
        autoFixHistory[i].undo?.();
      }
      autoFixHistory.length = 0;
      currentSteps = baseSteps.map((s) => ({...s}));
      promotedUpstream = false;
      render();
      void refreshVramEstimate();
      const focusTarget = (!preflightPanel.autoFixButton.hidden && !preflightPanel.autoFixButton.disabled)
        ? preflightPanel.autoFixButton
        : (!preflightPanel.queueAnywayButton.hidden && !preflightPanel.queueAnywayButton.disabled)
          ? preflightPanel.queueAnywayButton
          : cancelBtn;
      focusTarget?.focus?.();
    },
    onQueueAnyway: () => {
      confirmRender?.();
    },
    onToggleIncludeUpstream: () => {
      render();
      preflightPanel.upstreamToggleButton?.focus?.();
    },
    onVramMitigate: (mitigationId) => {
      void handleVramMitigate(mitigationId);
    },
    onVramFocusFallback: () => {
      const target = (!renderBtn.hidden && !renderBtn.disabled)
        ? renderBtn
        : (!preflightPanel.queueAnywayButton.hidden && !preflightPanel.queueAnywayButton.disabled)
          ? preflightPanel.queueAnywayButton
          : cancelBtn;
      target?.focus?.();
    },
  });

  body.append(preflightPanel.root);
  dialog.append(head, body, foot);
  const announcer = createLiveAnnouncer({container: dialog});
  let hasRendered = false;
  let lastAnnouncement = '';

  function buildVramWorkload() {
    const queuedSet = new Set(
      currentSteps.filter((s) => isRecord(s) && s.kind === 'box' && typeof s.id === 'string').map((s) => s.id),
    );
    const clips = Array.isArray(activeTimeline?.boxes) ? activeTimeline.boxes : [];
    let totalFrames = 0;
    let maxClipFrames = 0;
    for (const clip of clips) {
      if (!isRecord(clip) || clip.imported === true || clip.disabled === true) continue;
      if (queuedSet.size > 0 && !queuedSet.has(clip.id)) continue;
      const frames = Number(clip.frames);
      if (Number.isFinite(frames) && frames > 0) {
        totalFrames += frames;
        if (frames > maxClipFrames) maxClipFrames = frames;
      }
    }
    return {
      step_count: currentSteps.length,
      total_frames: totalFrames,
      max_clip_frames: maxClipFrames,
      is_video: true,
      vae_chunking: vaeChunking,
    };
  }

  function hasShortenableClip() {
    if (!effectiveCanMutate) return false;
    const queuedIds = currentSteps
      .filter((s) => isRecord(s) && s.kind === 'box' && typeof s.id === 'string')
      .map((s) => s.id);
    return findShortenableClips(activeTimeline, {
      clipIds: queuedIds.length > 0 ? queuedIds : null,
      editor,
      contextFrames,
    }).length > 0;
  }

  async function refreshVramEstimate() {
    const canFetch = typeof estimateVram === 'function' || canAutoFetchVram(fetchImpl);
    if (!canFetch || dialogSettled) return;
    const reqId = ++vramReqSeq;
    vramLoading = true;
    render();
    try {
      const workload = buildVramWorkload();
      const effectiveTiming = timing ?? loadRenderStepTiming();
      const payload = {
        prompt: promptGraph,
        workload,
        timing: effectiveTiming,
      };
      const result = typeof estimateVram === 'function'
        ? await estimateVram(payload)
        : await fetchVramEstimate({...payload, fetchImpl});
      if (dialogSettled || reqId !== vramReqSeq) return;
      currentVramEstimate = isRecord(result) ? result : null;
    } catch {
      if (dialogSettled || reqId !== vramReqSeq) return;
      currentVramEstimate = {
        ok: false,
        telemetry_available: false,
        risk: 'unknown',
        risk_reason: 'GPU VRAM telemetry unavailable',
        estimate_unknown: true,
        local_llm_resident: false,
        estimated_duration_ms: null,
        mitigations: [],
      };
    } finally {
      if (!dialogSettled && reqId === vramReqSeq) {
        vramLoading = false;
        render();
      }
    }
  }

  async function handleVramMitigate(mitigationId) {
    if (vramMitigationBusy || dialogSettled) return;
    if (mitigationId === 'enable_vae_chunking') return;
    vramMitigationBusy = mitigationId;
    vramMitigationError = '';
    render();
    try {
      if (mitigationId === 'unload_local_llm') {
        const res = typeof onVramMitigate === 'function'
          ? await onVramMitigate({id: mitigationId})
          : (typeof releaseLocalLlmFn === 'function'
            ? await releaseLocalLlmFn()
            : await releaseLocalLlm({fetchImpl}));
        if (res && typeof res === 'object' && res.ok === false) {
          vramMitigationError = (typeof res.error === 'string' && res.error)
            ? res.error
            : 'Could not unload local LLM.';
          announcer.announce(vramMitigationError, {politeness: 'assertive', dedupe: false});
        } else {
          announcer.announce('Local LLM unloaded. Re-checking GPU VRAM.', {politeness: 'polite', dedupe: false});
        }
      } else if (mitigationId === 'lower_clip_duration') {
        if (effectiveCanMutate && activeTimeline) {
          const clipIds = currentSteps
            .filter((s) => isRecord(s) && s.kind === 'box' && typeof s.id === 'string')
            .map((s) => s.id);
          const lowerRes = lowerClipDurationsInTimeline(activeTimeline, {
            clipIds: clipIds.length > 0 ? clipIds : null,
            editor,
            history,
            undoStep,
            commit,
            contextFrames,
          });
          if (lowerRes.mutated && lowerRes.applied.length > 0) {
            autoFixHistory.push(lowerRes);
            onAutoFix?.(lowerRes);
            const n = lowerRes.applied.length;
            announcer.announce(
              `Shortened ${n} ${n === 1 ? 'clip' : 'clips'} to reduce VRAM usage.`,
              {politeness: 'polite', dedupe: false},
            );
          }
        }
        await onVramMitigate?.({id: mitigationId});
      }
    } catch (err) {
      vramMitigationError = (err && typeof err.message === 'string' && err.message)
        ? err.message
        : 'VRAM mitigation failed.';
      announcer.announce(vramMitigationError, {politeness: 'assertive', dedupe: false});
    } finally {
      vramMitigationBusy = null;
      if (!dialogSettled) {
        await refreshVramEstimate();
      }
    }
  }

  function render() {
    currentReport = runContinuityPreflight(activeTimeline, {
      steps: currentSteps,
      contextFrames,
      boxStatuses,
      vramEstimate: currentVramEstimate,
    });
    preflightPanel.update({
      report: currentReport,
      stepsCount: currentSteps.length,
      lastAutoFix: aggregatedAutoFix(),
      canMutateTimeline: effectiveCanMutate,
      vramEstimate: currentVramEstimate,
      vramLoading,
      vramMitigationBusy,
      vramMitigationError,
      vaeChunking,
      canLowerDuration: hasShortenableClip(),
    });

    const warningsCount = currentReport.warnings.length;
    if (warningsCount === 0) {
      renderBtn.hidden = false;
      renderBtn.disabled = currentSteps.length === 0;
      renderBtn.textContent = promotedUpstream && currentSteps.length > 1
        ? `Render ${currentSteps.length} clips in order`
        : 'Render';
    } else {
      renderBtn.hidden = true;
      renderBtn.disabled = true;
    }

    const announcement = warningsCount === 0
      ? 'Continuity preflight issues resolved. Ready to render.'
      : `${warningsCount} continuity preflight ${warningsCount === 1 ? 'issue' : 'issues'} found.`;
    if (hasRendered && announcement !== lastAnnouncement) {
      announcer.announce(announcement, {politeness: 'polite', dedupe: true});
    }
    lastAnnouncement = announcement;
    hasRendered = true;
  }

  render();
  if (!currentVramEstimate) {
    void refreshVramEstimate();
  }

  return new Promise((resolve) => {
    let settled = false;
    let controller = null;
    const docRef = typeof document !== 'undefined' ? document : null;
    const winRef = typeof globalThis.window !== 'undefined' && globalThis.window !== docRef
      ? globalThis.window
      : null;
    const hasWinEvents = Boolean(
      winRef
      && typeof winRef.addEventListener === 'function'
      && typeof winRef.removeEventListener === 'function',
    );
    const hasDocEvents = Boolean(
      docRef
      && typeof docRef.addEventListener === 'function'
      && typeof docRef.removeEventListener === 'function',
    );
    const onCaptureKeyDown = (event) => {
      if (settled || !dialog.open) return;
      if (event.key === 'Escape') {
        event.preventDefault?.();
        event.stopPropagation?.();
        event.stopImmediatePropagation?.();
        finish({action: 'cancel'});
        return;
      }
      if (!dialog.contains(event.target)) {
        const keyLower = typeof event.key === 'string' ? event.key.toLowerCase() : '';
        if (
          event.key === ' '
          || event.key === 'Spacebar'
          || event.key === 'Backspace'
          || event.key === 'Delete'
          || ((event.ctrlKey || event.metaKey) && ['z', 'y', 'k', 's'].includes(keyLower))
        ) {
          event.preventDefault?.();
        }
        event.stopPropagation?.();
        event.stopImmediatePropagation?.();
        dialog.focus?.({preventScroll: true});
      }
    };
    const finish = (result) => {
      if (settled) return;
      settled = true;
      dialogSettled = true;
      if (hasWinEvents) winRef.removeEventListener('keydown', onCaptureKeyDown, true);
      if (hasDocEvents) docRef.removeEventListener('keydown', onCaptureKeyDown, true);
      announcer.destroy();
      dialog.returnValue = '';
      controller?.close({restoreFocus: true});
      resolve(result);
    };

    confirmRender = () => {
      if (!currentSteps.length) return;
      const summaryFix = aggregatedAutoFix();
      finish({
        action: (allowUpstreamPromotion && promotedUpstream) ? 'promote_steps' : 'proceed',
        steps: currentSteps.map((s) => ({...s})),
        autoFixed: Boolean(summaryFix?.applied?.length),
        appliedFixes: summaryFix?.applied ?? [],
        promotedUpstream: Boolean(allowUpstreamPromotion && promotedUpstream),
      });
    };

    closeBtn.addEventListener('click', () => finish({action: 'cancel'}));
    cancelBtn.addEventListener('click', () => finish({action: 'cancel'}));
    renderBtn.addEventListener('click', () => {
      if (!renderBtn.disabled) confirmRender();
    });

    if (hasWinEvents) winRef.addEventListener('keydown', onCaptureKeyDown, true);
    if (hasDocEvents) docRef.addEventListener('keydown', onCaptureKeyDown, true);
    controller = openAccessibleModalDialog(dialog, {
      mount,
      previousFocus: opener,
      initialFocus: () => (
        (!preflightPanel.autoFixButton.hidden && !preflightPanel.autoFixButton.disabled)
          ? preflightPanel.autoFixButton
          : (!preflightPanel.queueAnywayButton.hidden && !preflightPanel.queueAnywayButton.disabled)
            ? preflightPanel.queueAnywayButton
            : (!renderBtn.hidden && !renderBtn.disabled)
              ? renderBtn
              : cancelBtn
      ),
      fallbackFocus: () => mount,
      stopKeydownPropagation: true,
      removeOnClose: true,
      onClose: () => finish({action: 'cancel'}),
    });
  });
}
