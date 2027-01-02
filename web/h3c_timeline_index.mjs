// Shared timeline search bar and collapsible Edit Index drawer for Compact & Expanded Timelines.
// Zero ComfyUI imports so Node DOM tests run offline via `node --test tests/js/*.test.mjs tests/web/*.test.mjs`.
import * as model from './h3c_timeline_model.mjs?v=5f5cb88e6617';
import { hasCheckIssue } from './h3c_check.mjs?v=c7707569be2a';
import { compilePromptSpec } from './h3c_prompt_spec.mjs?v=14ec68931b6a';
import { icon } from './h3c_icons.mjs?v=614983894ecd';
import { setText, ensureFocusStyle } from './h3c_dom.mjs?v=59dbfd6fe908';
import { formatTimecode } from './h3c_accessible_handle.mjs?v=623d7a13445c';
import { ensureThemeStyle } from './h3c_theme.mjs?v=51de5e61ad5a';
import { bindTablist } from './h3c_a11y.mjs?v=07682f0adb7b';
import { formatPromptPreview } from './h3c_copy.mjs?v=57ebc74834cd';

const STYLE_ID = 'h3cti-style';
const GENERIC_MENTION_RE = /(?<![\w@])@([a-zA-Z][a-zA-Z0-9_-]*)/g;
let nextInstanceId = 0;

export const STATUS_PILLS = [
  { id: 'outdated', label: 'Outdated' },
  { id: 'warnings', label: 'Warnings' },
  { id: 'unrendered', label: 'Unrendered' },
  { id: 'done', label: 'Done' },
  { id: 'missing', label: 'Missing', conditional: true },
];

export const JOIN_PILLS = [
  { id: 'continue', label: 'Continue' },
  { id: 'transition', label: 'Transition' },
  { id: 'cut', label: 'Cut' },
  { id: 'new_scene', label: 'New scene' },
];

export const JOIN_LABELS = {
  continue: 'Continue',
  transition: 'Transition',
  cut: 'Cut',
  new_scene: 'New scene',
};

const UNRENDERED_STATUSES = new Set(['next', 'pending', 'missing']);

const CSS = `
.h3cti-bar {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex-shrink: 0;
}
.h3cti-bar[hidden] { display: none !important; }
.h3cti-search-wrap {
  position: relative;
  display: inline-flex;
  align-items: center;
  min-width: 148px;
  max-width: 240px;
  flex: 1 1 180px;
}
.h3cti-bar.is-compact .h3cti-search-wrap {
  min-width: 172px;
  width: 184px;
  flex: 1 1 184px;
}
@media (max-width: 600px), (max-width: 1100px) and (max-height: 500px) {
  .h3cti-bar.is-compact .h3cti-search-wrap {
    min-width: 136px;
    width: auto;
    flex: 1 1 148px;
  }
}
.h3cti-search-icon {
  position: absolute;
  left: 8px;
  display: inline-flex;
  align-items: center;
  color: #9aa4b4;
  pointer-events: none;
}
.h3cti-search-icon svg { width: 14px; height: 14px; }
.h3cti-search {
  width: 100%;
  min-height: var(--h3c-target-min, 24px);
  padding: 3px 8px 3px 26px;
  border-radius: 5px;
  border: 1px solid var(--h3c-border-control, #6b768c);
  background: #14171d;
  color: #e6ebf2;
  font: 12px/1.3 system-ui, sans-serif;
  box-sizing: border-box;
}
.h3cti-search::placeholder { color: #8b95a5; }
.h3cx-studio .h3cti-search,
.h3cx-studio .h3cti-toggle,
.h3cx-studio .h3cti-tab { font-size: 12px; }
.h3cx-studio .h3cti-action-btn,
.h3cx-studio .h3cti-pill { font-size: 11px; }
@media (max-width: 600px), (max-width: 1100px) and (max-height: 500px) {
  .h3cx-studio .h3cti-search { font-size: 16px; }
}
.h3cti-search:focus-visible {
  outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color, #8fbcff);
  outline-offset: 1px;
  border-color: #6ea5ff;
}
.h3cti-count {
  display: inline-flex;
  align-items: center;
  padding: 1px 7px;
  border-radius: 999px;
  background: #1f2430;
  border: 1px solid #343b49;
  color: #b8c2d2;
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.h3cti-count.is-filtered {
  background: rgba(61, 107, 184, 0.24);
  border-color: rgba(143, 188, 255, 0.5);
  color: #d6e6ff;
}
.h3cti-toggle {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: var(--h3c-target-min, 24px);
  min-width: var(--h3c-target-min, 24px);
  padding: 3px 9px;
  border-radius: 5px;
  border: 1px solid #394150;
  background: #232833;
  color: #dfe6f2;
  font: 600 12px/1.2 system-ui, sans-serif;
  cursor: pointer;
  white-space: nowrap;
}
.h3cti-toggle:hover { background: #2c3342; border-color: #536079; }
.h3cti-toggle[aria-expanded="true"] {
  background: #293e60;
  border-color: #729cdd;
  color: #eef4ff;
}
.h3cti-toggle:focus-visible,
.h3cti-tab:focus-visible,
.h3cti-pill:focus-visible,
.h3cti-action-btn:focus-visible,
.h3cti-row:focus-visible {
  outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color, #8fbcff);
  outline-offset: 1px;
}

.h3cti-host { display: flex; flex-direction: column; min-width: 0; min-height: 0; }
.h3cti-host[hidden] { display: none !important; }
.h3cti-host.is-compact {
  --h3cti-drawer-max-h: min(420px, 52vh, var(--h3cti-max-h, 420px));
  flex: 0 0 auto;
  margin-bottom: 6px;
  overflow: hidden;
}
.h3cx-studio > .h3cti-host.is-compact {
  position: absolute;
  left: 12px;
  bottom: calc(clamp(168px, var(--h3cx-track-h, min(30vh, 252px)), 60vh) + 8px);
  z-index: 38;
  width: min(680px, calc(100% - 24px));
  max-width: calc(100% - 24px);
  margin-bottom: 0;
  overflow: visible;
}
.h3cti-drawer {
  display: flex;
  flex-direction: column;
  gap: 6px;
  background: #171a21;
  border: 1px solid #2e3442;
  border-radius: 6px;
  padding: 8px;
  color: #e3e8f0;
  font: 12px/1.35 system-ui, sans-serif;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  box-sizing: border-box;
}
.h3cti-drawer[hidden] { display: none !important; }
.h3cti-host.is-compact .h3cti-drawer {
  max-height: var(--h3cti-drawer-max-h);
}
.h3cx-studio > .h3cti-host.is-compact .h3cti-drawer {
  background: rgba(22, 27, 36, 0.96);
  backdrop-filter: blur(10px);
  border-color: #2f384a;
  border-radius: 8px;
  box-shadow: 0 14px 36px rgba(0, 0, 0, 0.72);
}
.h3cti-drawer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  padding-bottom: 6px;
  border-bottom: 1px solid #282e3a;
  flex-shrink: 0;
}
.h3cti-head-left {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  min-width: 0;
}
.h3cti-tabs {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.h3cti-tab {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: var(--h3c-target-min, 24px);
  padding: 3px 9px;
  border-radius: 5px;
  border: 1px solid #323846;
  background: #1d212b;
  color: #b7c1d1;
  font: 600 12px/1.2 system-ui, sans-serif;
  cursor: pointer;
}
.h3cti-tab[aria-selected="true"] {
  background: #293e60;
  border-color: #729cdd;
  color: #f0f5ff;
}
.h3cti-tab-count {
  font-size: 11px;
  opacity: 0.85;
  font-variant-numeric: tabular-nums;
}
.h3cti-head-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.h3cti-action-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  min-height: var(--h3c-target-min, 24px);
  min-width: var(--h3c-target-min, 24px);
  padding: 3px 8px;
  border-radius: 5px;
  border: 1px solid #394150;
  background: #232833;
  color: #dfe6f2;
  font: 500 11px/1.2 system-ui, sans-serif;
  cursor: pointer;
}
.h3cti-action-btn:hover:not(:disabled) { background: #2d3544; border-color: #5a6782; }
.h3cti-action-btn:disabled { opacity: 0.45; cursor: default; }
.h3cti-action-btn.is-primary {
  background: #293e60;
  border-color: #628fd6;
  color: #eef5ff;
  font-weight: 600;
}
.h3cti-action-btn.is-primary:hover:not(:disabled) { background: #334e78; }
.h3cti-action-btn[hidden] { display: none !important; }
.h3cti-filters-toggle svg { width: 13px; height: 13px; flex-shrink: 0; }
.h3cti-filters-toggle[aria-expanded="true"],
.h3cti-filters-toggle.has-active {
  background: #253652;
  border-color: #628fd6;
  color: #eef5ff;
}
.h3cti-filter-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 16px;
  height: 16px;
  padding: 0 4px;
  border-radius: 999px;
  background: #3d6bb8;
  color: #ffffff;
  font-size: 10px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  line-height: 1;
}
.h3cti-filter-badge[hidden] { display: none !important; }
.h3cti-close svg { width: 14px; height: 14px; }

.h3cti-filters {
  display: flex;
  flex-direction: column;
  gap: 5px;
  flex-shrink: 0;
}
.h3cti-host.is-compact .h3cti-filters {
  max-height: min(160px, calc(max(0px, var(--h3cti-drawer-max-h) - 52px) * 0.45));
  overflow-y: auto;
  flex-shrink: 0;
}
@media (max-height: 500px) {
  .h3cet-index-host .h3cti-filters {
    max-height: min(45%, 36vh);
    overflow-y: auto;
    flex-shrink: 0;
  }
}
.h3cti-filters[hidden] { display: none !important; }
.h3cti-pill-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
  flex-shrink: 0;
}
.h3cti-pill-row[hidden] { display: none !important; }
.h3cti-pill-label {
  font-size: 10px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: #8b95a5;
  margin-right: 2px;
}
.h3cti-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: var(--h3c-target-min, 24px);
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid #323846;
  background: #1d212b;
  color: #c2cbd9;
  font: 500 11px/1.2 system-ui, sans-serif;
  cursor: pointer;
}
.h3cti-pill:hover { background: #262c39; border-color: #4d586e; }
.h3cti-pill[aria-pressed="true"] {
  background: #293e60;
  border-color: #729cdd;
  color: #eef5ff;
  font-weight: 600;
}
.h3cti-pill[hidden] { display: none !important; }
.h3cti-pill-color-dot {
  width: 8px;
  height: 8px;
  border-radius: 999px;
  flex-shrink: 0;
  background: var(--h3cti-clip-color, #4EA1F3);
  border: 1px solid rgba(0, 0, 0, 0.4);
  forced-color-adjust: none;
}
.h3cti-clip-color-dot {
  width: 8px;
  height: 8px;
  border-radius: 999px;
  flex-shrink: 0;
  background: var(--h3cti-clip-color, #4EA1F3);
  border: 1px solid rgba(0, 0, 0, 0.4);
  forced-color-adjust: none;
}
.h3cti-clip-color-dot[hidden] { display: none !important; }

.h3cti-panel {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-height: 0;
  flex: 1 1 auto;
  overflow: hidden;
}
.h3cti-list {
  display: flex;
  flex-direction: column;
  gap: 3px;
  overflow-y: auto;
  min-height: 0;
  flex: 1 1 auto;
}
.h3cti-item {
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
}
.h3cti-row {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 2px;
  width: 100%;
  min-height: var(--h3c-target-min, 24px);
  padding: 5px 8px;
  border-radius: 5px;
  border: 1px solid #282e3b;
  background: #1d212b;
  color: #e4eaf3;
  text-align: left;
  cursor: pointer;
  box-sizing: border-box;
}
.h3cti-row:hover { background: #252b38; border-color: #465167; }
.h3cti-row.is-selected {
  background: #243550;
  border-color: #6ea5ff;
}
.h3cti-row-top {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex-wrap: nowrap;
}
.h3cti-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
  background: #6b7688;
}
.h3cti-dot.done { background: #58c98a; }
.h3cti-dot.outdated { background: #e8a74a; }
.h3cti-dot.next { background: #6ea5ff; }
.h3cti-dot.pending { background: #7b8698; }
.h3cti-dot.missing { background: #e0605a; }
.h3cti-num {
  font-weight: 700;
  font-size: 12px;
  color: #f0f4fa;
  font-variant-numeric: tabular-nums;
  flex-shrink: 0;
}
.h3cti-tc, .h3cti-dur {
  font-size: 11px;
  color: #9ba6b8;
  font-variant-numeric: tabular-nums;
  flex-shrink: 0;
}
.h3cti-join-badge {
  display: inline-flex;
  align-items: center;
  padding: 0 5px;
  border-radius: 4px;
  border: 1px solid #3a4252;
  background: #161920;
  color: #bcc7d8;
  font-size: 10px;
  font-weight: 600;
  flex-shrink: 0;
}
.h3cti-join-badge.is-cut { border-color: #7c899f; color: #e2e8f2; }
.h3cti-join-badge.is-new_scene { border-color: #c9a14c; color: #f4d68c; }
.h3cti-join-badge.is-transition { border-color: #6f94d6; color: #c7dcff; }
.h3cti-warn-badge {
  color: #f0b86c;
  font-size: 11px;
  font-weight: 700;
  flex-shrink: 0;
}
.h3cti-row-preview {
  font-size: 11px;
  color: #b4bece;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
@media (min-width: 640px) {
  .h3cx-studio > .h3cti-host.is-compact .h3cti-row.is-clip {
    flex-direction: row;
    align-items: center;
    gap: 8px;
    padding: 6px 10px;
  }
  .h3cx-studio > .h3cti-host.is-compact .h3cti-row.is-clip .h3cti-row-top {
    flex-shrink: 0;
  }
  .h3cx-studio > .h3cti-host.is-compact .h3cti-row.is-clip .h3cti-row-preview {
    flex: 1 1 auto;
    min-width: 0;
  }
}
.h3cti-marker-dot {
  width: 9px;
  height: 9px;
  border-radius: 2px;
  transform: rotate(45deg);
  flex-shrink: 0;
  background: var(--h3cti-marker-color, #f0b84a);
}
.h3cti-marker-label {
  font-size: 12px;
  color: #e6ecf5;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  flex: 1 1 auto;
  min-width: 0;
}
.h3cti-empty {
  padding: 12px 8px;
  text-align: center;
  color: #8f99aa;
  font-size: 12px;
}
.h3cti-list[hidden],
.h3cti-empty[hidden] {
  display: none;
}
@media (pointer: coarse) {
  .h3cti-search,
  .h3cti-toggle,
  .h3cti-tab,
  .h3cti-pill,
  .h3cti-action-btn,
  .h3cti-row {
    min-height: var(--h3c-target-coarse, 44px);
  }
}
@media (forced-colors: active) {
  .h3cti-toggle[aria-expanded="true"],
  .h3cti-tab[aria-selected="true"],
  .h3cti-pill[aria-pressed="true"],
  .h3cti-filters-toggle[aria-expanded="true"],
  .h3cti-filters-toggle.has-active {
    border-color: Highlight;
  }
}
`;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function filterIcon() {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  for (const [key, value] of Object.entries({
    viewBox: '0 0 24 24',
    width: '14',
    height: '14',
    fill: 'none',
    stroke: 'currentColor',
    'stroke-width': '1.8',
    'stroke-linecap': 'round',
    'stroke-linejoin': 'round',
    'aria-hidden': 'true',
    focusable: 'false',
  })) svg.setAttribute(key, value);
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute('d', 'M3 4h18l-7 8v6l-4 2v-8z');
  svg.append(path);
  return svg;
}

export function ensureTimelineIndexStyle() {
  if (typeof document === 'undefined' || !document.head) return;
  ensureThemeStyle();
  ensureFocusStyle();
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function rawBoxPrompt(box) {
  if (!box) return '';
  if (box.prompt_spec && typeof box.prompt_spec === 'object' && !Array.isArray(box.prompt_spec)) {
    try {
      const compiled = compilePromptSpec(box.prompt_spec);
      if (compiled) return compiled;
    } catch { /* fall through to box.prompt */ }
  }
  return String(box.prompt ?? '');
}

function importedLabelForBox(box) {
  if (!box) return '';
  if (typeof box.import_name === 'string' && box.import_name.trim()) {
    return box.import_name.trim();
  }
  const imp = box.imported;
  if (imp && typeof imp === 'object') {
    return String(
      imp.label
      ?? imp.name
      ?? imp.filename
      ?? imp.file?.filename
      ?? ''
    ).trim();
  }
  return '';
}

function castEntityLookup(state) {
  const map = new Map();
  const bible = state?.bible;
  if (!bible || typeof bible !== 'object') return map;
  for (const list of [bible.entities, bible.characters, bible.places, bible.props]) {
    if (!Array.isArray(list)) continue;
    for (const item of list) {
      if (item && item.id) {
        const name = String(item.name ?? item.label ?? '').trim();
        if (name) map.set(item.id, name);
      }
    }
  }
  return map;
}

function normalizeMentionToken(raw) {
  const cleaned = String(raw ?? '').trim().replace(/^@+/, '').toLowerCase();
  if (!cleaned) return '';
  return `@${cleaned}`;
}

export function extractClipMentions(state, box, entityMap = null, precompiledPrompt = null) {
  const found = [];
  const seen = new Set();
  const add = (raw) => {
    const token = normalizeMentionToken(raw);
    if (!token || seen.has(token)) return;
    seen.add(token);
    found.push(token);
  };
  const promptText = precompiledPrompt != null ? String(precompiledPrompt) : rawBoxPrompt(box);
  for (const ref of model.mentions(promptText)) {
    add(ref.name);
  }
  for (const match of promptText.matchAll(GENERIC_MENTION_RE)) {
    add(match[1]);
  }
  const hasCast = Boolean(box?.cast && typeof box.cast === 'object' && !Array.isArray(box.cast));
  const hasSchedule = Boolean(box?.schedule && typeof box.schedule === 'object');
  if (hasCast || hasSchedule) {
    const entities = entityMap ?? castEntityLookup(state);
    if (hasCast) {
      for (const [label, entityId] of Object.entries(box.cast)) {
        const entityName = entities.get(entityId) || '';
        if (entityName) add(entityName.replace(/\s+/g, '_'));
        if (label && !/^subject\s*\d+$/i.test(label.trim())) {
          add(label.replace(/\s+/g, '_'));
        }
      }
    }
    if (hasSchedule) {
      if (Array.isArray(box.schedule.entities)) {
        for (const entityId of box.schedule.entities) {
          const entityName = entities.get(entityId) || '';
          if (entityName) add(entityName.replace(/\s+/g, '_'));
        }
      }
      if (typeof box.schedule.place === 'string' && box.schedule.place) {
        const placeName = entities.get(box.schedule.place) || '';
        if (placeName) add(placeName.replace(/\s+/g, '_'));
      }
    }
  }
  return found;
}

export function clipSearchText(state, box, index, entityMap = null, precompiledPrompt = null) {
  const parts = [];
  const num = index + 1;
  parts.push(`#${num}`, `clip ${num}`);
  const promptText = precompiledPrompt != null ? String(precompiledPrompt) : rawBoxPrompt(box);
  if (promptText) parts.push(promptText);
  if (box?.prompt && box.prompt !== promptText) parts.push(String(box.prompt));
  if (typeof box?.beat === 'string' && box.beat.trim()) parts.push(box.beat.trim());
  if (box?.join?.note) parts.push(String(box.join.note));
  const impLabel = importedLabelForBox(box);
  if (impLabel) parts.push(impLabel);
  const clipColorName = model.clipColorName(box?.color);
  if (clipColorName) parts.push(clipColorName);
  const hasCast = Boolean(box?.cast && typeof box.cast === 'object' && !Array.isArray(box.cast));
  const hasSchedule = Boolean(box?.schedule && typeof box.schedule === 'object');
  if (hasCast || hasSchedule) {
    const entities = entityMap ?? castEntityLookup(state);
    if (hasCast) {
      for (const [label, entityId] of Object.entries(box.cast)) {
        if (label) parts.push(label);
        const entityName = entities.get(entityId);
        if (entityName) {
          parts.push(entityName, `@${entityName.replace(/\s+/g, '_')}`);
        }
      }
    }
    if (hasSchedule) {
      if (Array.isArray(box.schedule.entities)) {
        for (const entityId of box.schedule.entities) {
          const entityName = entities.get(entityId);
          if (entityName) parts.push(entityName, `@${entityName.replace(/\s+/g, '_')}`);
        }
      }
      if (typeof box.schedule.place === 'string' && box.schedule.place) {
        const placeName = entities.get(box.schedule.place);
        if (placeName) parts.push(placeName, `@${placeName.replace(/\s+/g, '_')}`);
      }
    }
  }
  return parts.join(' ').toLowerCase();
}

export function collectTimelineMentions(state) {
  const entities = castEntityLookup(state);
  const all = new Set();
  for (const box of state?.boxes ?? []) {
    const promptText = rawBoxPrompt(box);
    for (const token of extractClipMentions(state, box, entities, promptText)) {
      all.add(token);
    }
  }
  return [...all].sort((a, b) => a.localeCompare(b));
}

export function buildClipIndexEntries(state, {
  statusOf = null,
  describe = null,
  stale = false,
  trackIndex = null,
} = {}) {
  const boxes = state?.boxes ?? [];
  if (!boxes.length) return [];
  const tIndex = trackIndex ?? model.buildAudioIndex(state).trackIndex;
  const entities = castEntityLookup(state);
  const entries = boxes.map((box, index) => {
    const startFrame = tIndex?.startById?.get(box.id) ?? 0;
    const frames = model.visibleFrames(state, index);
    const statusObj = typeof statusOf === 'function' ? statusOf(box) : null;
    const statusName = statusObj?.status ?? 'pending';
    const seamWarnings = (!stale && Array.isArray(statusObj?.seam_warnings)) ? statusObj.seam_warnings : [];
    const checkIssue = !stale && hasCheckIssue(statusObj?.check);
    const info = typeof describe === 'function' ? describe(index) : null;
    const hasProblem = Boolean(info?.problems?.length) || statusName === 'missing';
    const hasWarning = Boolean(info?.warnings?.length) || seamWarnings.length > 0 || checkIssue || hasProblem;
    const join = model.joinKind(box);
    const rawPrompt = rawBoxPrompt(box);
    const mentions = extractClipMentions(state, box, entities, rawPrompt);
    const isImported = model.isImported(state, index);
    const impLabel = importedLabelForBox(box);
    const color = model.clipColor(box);
    const colorName = model.clipColorName(color);
    const promptText = formatPromptPreview(rawPrompt || box?.prompt_spec);
    const promptPreview = promptText
      || impLabel
      || (isImported ? 'Imported clip' : (box.freeze ? 'Freeze frame' : 'Empty prompt'));
    return {
      id: box.id,
      index,
      number: index + 1,
      startFrame,
      frames,
      durationSec: model.seconds(frames),
      status: statusName,
      joinKind: join,
      color,
      colorName,
      hasWarning,
      hasProblem,
      isImported,
      importedLabel: impLabel,
      mentions,
      promptPreview,
      searchText: clipSearchText(state, box, index, entities, rawPrompt),
    };
  });
  entries.sort((a, b) => (a.startFrame - b.startFrame) || (a.index - b.index));
  return entries;
}

export function formatShortTimecode(frame, fps = model.FPS) {
  const f = Math.max(0, Math.round(Number(frame) || 0));
  const rate = Math.max(1, Math.round(Number(fps) || 24));
  const totalSec = Math.floor(f / rate);
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  const rem = f % rate;
  const pad = (n) => String(n).padStart(2, '0');
  return `${pad(mins)}:${pad(secs)}:${pad(rem)}`;
}

export function buildMarkerIndexEntries(state) {
  const markers = Array.isArray(state?.markers) ? state.markers : [];
  if (!markers.length) return [];
  const total = model.totalFrames(state);
  const maxFrame = total > 0 ? total - 1 : null;
  return markers
    .map((marker) => {
      const raw = Math.max(0, Math.round(Number(marker?.frame) || 0));
      const frame = maxFrame !== null ? Math.min(maxFrame, raw) : raw;
      const label = String(marker?.label ?? '').trim();
      const notes = String(marker?.notes ?? '').trim();
      const id = String(marker?.id ?? '');
      const color = typeof marker?.color === 'string' && marker.color.trim()
        ? marker.color.trim()
        : model.DEFAULT_MARKER_COLOR;
      const tc = formatShortTimecode(frame, model.FPS);
      const sec = `${model.seconds(frame)}s`;
      return {
        id,
        frame,
        label,
        notes,
        color,
        timecode: tc,
        searchText: `${label} ${notes} ${id} f${frame} ${tc} ${sec}`.toLowerCase(),
      };
    })
    .sort((a, b) => (a.frame - b.frame) || a.id.localeCompare(b.id));
}

export function hasActiveFilter(filterState) {
  if (!filterState) return false;
  return Boolean(
    String(filterState.query ?? '').trim()
    || (filterState.statuses?.size ?? 0) > 0
    || (filterState.joinKinds?.size ?? 0) > 0
    || (filterState.mentions?.size ?? 0) > 0
    || (filterState.colors?.size ?? 0) > 0
  );
}

function matchesStatusFacet(entry, statuses) {
  if (!statuses || statuses.size === 0) return true;
  for (const key of statuses) {
    if (key === 'warnings') {
      if (entry.hasWarning || entry.hasProblem) return true;
    } else if (key === 'unrendered') {
      if (UNRENDERED_STATUSES.has(entry.status)) return true;
    } else if (entry.status === key) {
      return true;
    }
  }
  return false;
}

export function filterClipEntries(entries, filterState = {}) {
  const query = String(filterState.query ?? '').trim().toLowerCase();
  const statuses = filterState.statuses instanceof Set ? filterState.statuses : new Set(filterState.statuses ?? []);
  const joinKinds = filterState.joinKinds instanceof Set ? filterState.joinKinds : new Set(filterState.joinKinds ?? []);
  const mentions = filterState.mentions instanceof Set ? filterState.mentions : new Set(filterState.mentions ?? []);
  const rawColors = filterState.colors instanceof Set ? [...filterState.colors] : [...(filterState.colors ?? [])];
  const colors = new Set(rawColors.map((c) => model.normalizeClipColor(c)).filter(Boolean));

  const queryTerms = query ? query.split(/\s+/).filter(Boolean) : [];
  return entries.filter((entry) => {
    if (!matchesStatusFacet(entry, statuses)) return false;
    if (joinKinds.size > 0 && !joinKinds.has(entry.joinKind)) return false;
    if (colors.size > 0) {
      const entryColor = model.normalizeClipColor(entry.color);
      if (!entryColor || !colors.has(entryColor)) return false;
    }
    if (mentions.size > 0) {
      let anyMention = false;
      for (const m of mentions) {
        const norm = normalizeMentionToken(m);
        if (entry.mentions.includes(norm)) {
          anyMention = true;
          break;
        }
      }
      if (!anyMention) return false;
    }
    if (queryTerms.length > 0) {
      for (const term of queryTerms) {
        if (term.startsWith('@')) {
          const hitMention = entry.mentions.some((m) => m.includes(term));
          const hitText = entry.searchText.includes(term);
          if (!hitMention && !hitText) return false;
        } else if (!entry.searchText.includes(term)) {
          return false;
        }
      }
    }
    return true;
  });
}

export function filterMarkerEntries(entries, query = '') {
  const trimmed = String(query ?? '').trim().toLowerCase();
  if (!trimmed) return [...entries];
  const terms = trimmed.split(/\s+/).filter(Boolean);
  return entries.filter((entry) => terms.every((term) => entry.searchText.includes(term)));
}

export class TimelineIndex {
  constructor(editor, { debounceMs = 80 } = {}) {
    ensureTimelineIndexStyle();
    this.editor = editor;
    this.debounceMs = debounceMs;
    this._uid = ++nextInstanceId;
    this.drawerId = `h3cti-drawer-${this._uid}`;
    this.filtersId = `h3cti-filters-${this._uid}`;
    this.query = '';
    this.statuses = new Set();
    this.joinKinds = new Set();
    this.mentions = new Set();
    this.colors = new Set();
    this.tab = 'clips';
    this.open = false;
    this.filtersExpanded = false;
    this.onDrawerLayoutChange = null;
    this._searchTimer = null;
    this._bars = [];
    this._lastEntries = [];
    this._lastMatchedClips = [];
    this._lastMarkers = [];
    this._lastMatchedMarkers = [];
    this._lastMatchSet = null;
    this._entriesStale = true;
    this._drawerHost = null;
    this._mentionButtons = new Map();
    this._mentionLabel = el('span', 'h3cti-pill-label', 'Cast / @');
    this._mentionKeySig = '';
    this._clipRows = new Map();
    this._markerRows = new Map();
    this._listKeySig = '';
    this._tablist = null;

    this.compactBar = this.createSearchBar({ variant: 'compact' });
    this.expandedBar = this.createSearchBar({ variant: 'expanded' });

    this.compactDrawerHost = el('div', 'h3cti-host is-compact');
    this.compactDrawerHost.hidden = true;

    this._buildDrawer();
    this.mountDrawer(this.compactDrawerHost);
  }

  get isOpen() {
    return this.open;
  }

  isFilterActive() {
    return hasActiveFilter(this);
  }

  getFilterState() {
    return {
      query: this.query,
      statuses: new Set(this.statuses),
      joinKinds: new Set(this.joinKinds),
      mentions: new Set(this.mentions),
      colors: new Set(this.colors),
      tab: this.tab,
      open: this.open,
    };
  }

  getMatchSet() {
    if (!this.isFilterActive()) return null;
    if (this._lastMatchSet == null || this._entriesStale) this.recompute();
    return this._lastMatchSet;
  }

  getMatchingClipIds() {
    if (this._entriesStale || (!this._lastEntries.length && this.editor?.state?.boxes?.length)) {
      this.recompute();
    }
    return this._lastMatchedClips.map((e) => e.id);
  }

  createSearchBar({ variant = 'compact' } = {}) {
    const bar = el('div', `h3cti-bar is-${variant}`);
    bar.dataset.variant = variant;

    const searchWrap = el('div', 'h3cti-search-wrap');
    const searchIcon = el('span', 'h3cti-search-icon');
    searchIcon.append(icon('search'));
    const input = el('input', 'h3cti-search');
    input.type = 'search';
    input.placeholder = 'Search clips…';
    input.setAttribute('aria-label', 'Search clips, @mentions, markers');
    input.title = 'Search clips, @mentions, markers';
    input.value = this.query;
    input.addEventListener('input', () => {
      const next = input.value;
      this._syncInputs(next, input);
      this._scheduleQuery(next);
    });
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        this.flushSearch();
        if (!this.open) this.setOpen(true);
      } else if (event.key === 'Escape') {
        const hasText = Boolean(this.query.trim() || input.value.trim());
        if (hasText) {
          event.preventDefault();
          event.stopPropagation();
          this.setQuery('', { immediate: true });
        } else {
          if (this._searchTimer != null) {
            clearTimeout(this._searchTimer);
            this._searchTimer = null;
          }
          // Let Escape propagate to Studio.key() (or TimelineEditor.root) to blur and restore focus cleanly.
        }
      }
    });
    searchWrap.append(searchIcon, input);

    const count = el('span', 'h3cti-count', '');
    count.setAttribute('aria-live', 'polite');

    const toggle = el('button', 'h3cti-toggle', 'Index');
    toggle.type = 'button';
    toggle.dataset.action = 'toggle-index';
    toggle.setAttribute('aria-expanded', String(this.open));
    toggle.setAttribute('aria-controls', this.drawerId);
    toggle.title = 'Toggle Edit Index drawer (Cmd/Ctrl+F)';
    toggle.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      this.setOpen(!this.open);
    });

    bar.append(searchWrap, count, toggle);
    this._bars.push({ variant, root: bar, input, count, toggle });
    return bar;
  }

  _buildDrawer() {
    const drawer = this.drawerEl = el('aside', 'h3cti-drawer');
    drawer.id = this.drawerId;
    drawer.setAttribute('role', 'region');
    drawer.setAttribute('aria-label', 'Edit Index');
    drawer.hidden = !this.open;

    const head = el('div', 'h3cti-drawer-head');
    const headLeft = el('div', 'h3cti-head-left');
    const tabs = el('div', 'h3cti-tabs');
    this._tabButtons = {};
    for (const [key, label] of [['clips', 'Clips'], ['markers', 'Markers']]) {
      const btn = el('button', 'h3cti-tab');
      btn.type = 'button';
      btn.dataset.tab = key;
      const lbl = el('span', null, label);
      const cnt = el('span', 'h3cti-tab-count', '0');
      btn.append(lbl, cnt);
      btn.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        this.setTab(key);
      });
      this._tabButtons[key] = { btn, cnt };
      tabs.append(btn);
    }

    this.filtersToggleBtn = el('button', 'h3cti-action-btn h3cti-filters-toggle');
    this.filtersToggleBtn.type = 'button';
    this.filtersToggleBtn.dataset.action = 'toggle-filters';
    this.filtersToggleBtn.setAttribute('aria-controls', this.filtersId);
    this.filtersToggleBtn.setAttribute('aria-expanded', String(this.filtersExpanded));
    this.filtersToggleBtn.setAttribute('aria-label', 'Filters');
    this.filtersToggleBtn.title = 'Show or hide clip filter pills';
    const filtersLbl = el('span', null, 'Filters');
    this.filtersBadgeEl = el('span', 'h3cti-filter-badge', '');
    this.filtersBadgeEl.setAttribute('aria-hidden', 'true');
    this.filtersBadgeEl.hidden = true;
    this.filtersToggleBtn.append(filterIcon(), filtersLbl, this.filtersBadgeEl);
    this.filtersToggleBtn.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      this.setFiltersExpanded(!this.filtersExpanded);
    });
    headLeft.append(tabs, this.filtersToggleBtn);

    const actions = el('div', 'h3cti-head-actions');
    this.selectMatchingBtn = el('button', 'h3cti-action-btn is-primary', 'Select matching');
    this.selectMatchingBtn.type = 'button';
    this.selectMatchingBtn.dataset.action = 'select-matching';
    this.selectMatchingBtn.title = 'Select all matching clips for bulk editing';
    this.selectMatchingBtn.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      this.selectMatching();
    });

    this.clearBtn = el('button', 'h3cti-action-btn', 'Clear');
    this.clearBtn.type = 'button';
    this.clearBtn.dataset.action = 'clear-filters';
    this.clearBtn.title = 'Clear search and filters';
    this.clearBtn.hidden = true;
    this.clearBtn.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      this.clearFilters();
    });

    this.closeBtn = el('button', 'h3cti-action-btn h3cti-close');
    this.closeBtn.type = 'button';
    this.closeBtn.dataset.action = 'close-index';
    this.closeBtn.setAttribute('aria-label', 'Close Edit Index');
    this.closeBtn.title = 'Close Edit Index (Esc)';
    this.closeBtn.append(icon('close'));
    this.closeBtn.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      this.setOpen(false);
    });

    actions.append(this.selectMatchingBtn, this.clearBtn, this.closeBtn);
    head.append(headLeft, actions);

    // Filter rows (status, cut/join, @mentions)
    this.filtersEl = el('div', 'h3cti-filters');
    this.filtersEl.id = this.filtersId;

    const statusRow = this.statusRowEl = el('div', 'h3cti-pill-row');
    statusRow.dataset.facet = 'status';
    statusRow.append(el('span', 'h3cti-pill-label', 'Status'));
    this._statusButtons = {};
    for (const pill of STATUS_PILLS) {
      const btn = el('button', 'h3cti-pill', pill.label);
      btn.type = 'button';
      btn.dataset.statusFilter = pill.id;
      btn.setAttribute('aria-pressed', 'false');
      if (pill.conditional) btn.hidden = true;
      btn.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        this.toggleStatus(pill.id);
      });
      this._statusButtons[pill.id] = btn;
      statusRow.append(btn);
    }

    const joinRow = this.joinRowEl = el('div', 'h3cti-pill-row');
    joinRow.dataset.facet = 'join';
    joinRow.append(el('span', 'h3cti-pill-label', 'Cut'));
    this._joinButtons = {};
    for (const pill of JOIN_PILLS) {
      const btn = el('button', 'h3cti-pill', pill.label);
      btn.type = 'button';
      btn.dataset.joinFilter = pill.id;
      btn.setAttribute('aria-pressed', 'false');
      btn.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        this.toggleJoinKind(pill.id);
      });
      this._joinButtons[pill.id] = btn;
      joinRow.append(btn);
    }

    const colorRow = this.colorRowEl = el('div', 'h3cti-pill-row');
    colorRow.dataset.facet = 'color';
    colorRow.append(el('span', 'h3cti-pill-label', 'Color'));
    this._colorButtons = {};
    for (const preset of model.MARKER_COLORS) {
      const btn = el('button', 'h3cti-pill');
      btn.type = 'button';
      btn.dataset.colorFilter = preset.color;
      btn.setAttribute('aria-pressed', 'false');
      const dot = el('span', 'h3cti-pill-color-dot');
      dot.setAttribute('aria-hidden', 'true');
      if (typeof dot.style?.setProperty === 'function') dot.style.setProperty('--h3cti-clip-color', preset.color);
      else dot.style['--h3cti-clip-color'] = preset.color;
      btn.append(dot, el('span', null, preset.name));
      btn.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        this.toggleColor(preset.color);
      });
      this._colorButtons[preset.color] = btn;
      colorRow.append(btn);
    }

    const mentionRow = this.mentionRowEl = el('div', 'h3cti-pill-row');
    mentionRow.dataset.facet = 'mention';
    mentionRow.hidden = true;

    this.filtersEl.append(statusRow, joinRow, colorRow, mentionRow);

    this.panelEl = el('div', 'h3cti-panel');
    this.listEl = el('div', 'h3cti-list');
    this.listEl.setAttribute('role', 'list');
    this.emptyEl = el('div', 'h3cti-empty');
    this.emptyEl.hidden = true;

    this.panelEl.append(this.filtersEl, this.listEl, this.emptyEl);
    drawer.append(head, this.panelEl);

    this._tablist = bindTablist({
      container: tabs,
      tabs: [
        { key: 'clips', tab: this._tabButtons.clips.btn },
        { key: 'markers', tab: this._tabButtons.markers.btn },
      ],
      panel: this.panelEl,
      activeKey: this.tab,
      prefix: `h3cti-tabs-${this._uid}`,
      label: 'Edit Index views',
      onSelect: (key) => this.setTab(key),
    });
  }

  _isCompactHost() {
    return this._drawerHost === this.compactDrawerHost;
  }

  getActiveFilterCount() {
    return this.statuses.size + this.joinKinds.size + this.mentions.size + this.colors.size;
  }

  setFiltersExpanded(expanded) {
    const next = Boolean(expanded);
    const active = typeof document !== 'undefined' ? document.activeElement : null;
    const focusWasInFilters = !next && Boolean(active && this.filtersEl?.contains?.(active));
    this.filtersExpanded = next;
    this._syncFiltersVisibility();
    if (focusWasInFilters && this.filtersToggleBtn && !this.filtersToggleBtn.hidden) {
      this.filtersToggleBtn.focus?.();
    }
    if (this.open) this.onDrawerLayoutChange?.();
  }

  _syncFiltersVisibility() {
    const compact = this._isCompactHost();
    const isClips = this.tab === 'clips';
    const activeCount = this.getActiveFilterCount();
    if (this.filtersToggleBtn) {
      this.filtersToggleBtn.hidden = !compact || !isClips;
      this.filtersToggleBtn.setAttribute('aria-expanded', String(this.filtersExpanded));
      this.filtersToggleBtn.setAttribute('aria-label', activeCount > 0 ? `Filters (${activeCount} active)` : 'Filters');
      this.filtersToggleBtn.classList.toggle('has-active', activeCount > 0);
    }
    if (this.filtersBadgeEl) {
      this.filtersBadgeEl.hidden = activeCount === 0;
      setText(this.filtersBadgeEl, activeCount > 0 ? String(activeCount) : '');
    }
    if (this.filtersEl) {
      this.filtersEl.hidden = !isClips || (compact && !this.filtersExpanded);
    }
  }

  mountDrawer(hostEl) {
    if (!hostEl) return;
    if (this._drawerHost && this._drawerHost !== hostEl) {
      this._drawerHost.hidden = true;
    }
    this._drawerHost = hostEl;
    if (this.drawerEl.parentNode !== hostEl) {
      hostEl.append(this.drawerEl);
    }
    hostEl.hidden = !this.open;
    this.drawerEl.hidden = !this.open;
    this._syncFiltersVisibility();
    if (this.open) this.onDrawerLayoutChange?.();
  }

  _syncInputs(value, exceptInput = null) {
    for (const bar of this._bars) {
      if (bar.input !== exceptInput && bar.input.value !== value) {
        bar.input.value = value;
      }
    }
  }

  _scheduleQuery(next) {
    if (this._searchTimer != null) {
      clearTimeout(this._searchTimer);
      this._searchTimer = null;
    }
    if (this.debounceMs <= 0) {
      this.query = String(next ?? '');
      this._notifyFilterChange();
      return;
    }
    this._searchTimer = setTimeout(() => {
      this._searchTimer = null;
      this.query = String(next ?? '');
      this._notifyFilterChange();
    }, this.debounceMs);
  }

  flushSearch() {
    if (this._searchTimer != null) {
      clearTimeout(this._searchTimer);
      this._searchTimer = null;
    }
    const activeBar = this._getActiveBar();
    const val = activeBar?.input?.value ?? this.query;
    if (val !== this.query) {
      this.query = String(val ?? '');
      this._syncInputs(this.query);
      this._notifyFilterChange();
    }
  }

  setQuery(value, { immediate = false } = {}) {
    const next = String(value ?? '');
    this._syncInputs(next);
    if (immediate || this.debounceMs <= 0) {
      if (this._searchTimer != null) {
        clearTimeout(this._searchTimer);
        this._searchTimer = null;
      }
      this.query = next;
      this._notifyFilterChange();
    } else {
      this._scheduleQuery(next);
    }
  }

  toggleStatus(statusKey) {
    if (!statusKey) return;
    if (this.statuses.has(statusKey)) this.statuses.delete(statusKey);
    else this.statuses.add(statusKey);
    this._notifyFilterChange();
  }

  toggleJoinKind(joinKey) {
    if (!joinKey) return;
    if (this.joinKinds.has(joinKey)) this.joinKinds.delete(joinKey);
    else this.joinKinds.add(joinKey);
    this._notifyFilterChange();
  }

  toggleMention(token) {
    const norm = normalizeMentionToken(token);
    if (!norm) return;
    if (this.mentions.has(norm)) this.mentions.delete(norm);
    else this.mentions.add(norm);
    this._notifyFilterChange();
  }

  toggleColor(color) {
    const norm = model.normalizeClipColor(color);
    if (!norm) return;
    if (this.colors.has(norm)) this.colors.delete(norm);
    else this.colors.add(norm);
    this._notifyFilterChange();
  }

  clearFilters() {
    if (this._searchTimer != null) {
      clearTimeout(this._searchTimer);
      this._searchTimer = null;
    }
    this.query = '';
    this.statuses.clear();
    this.joinKinds.clear();
    this.mentions.clear();
    this.colors.clear();
    this._syncInputs('');
    this._notifyFilterChange();
  }

  setTab(tab) {
    if (tab !== 'clips' && tab !== 'markers') return;
    if (this.tab === tab) return;
    this.tab = tab;
    this._tablist?.sync(tab);
    this.render({ skipRecompute: !this._entriesStale });
  }

  setOpen(open, { focusInput = false } = {}) {
    const next = Boolean(open);
    const active = typeof document !== 'undefined' ? document.activeElement : null;
    const focusWasInside = !next && Boolean(active && this.drawerEl?.contains?.(active));
    this.open = next;
    this.drawerEl.hidden = !next;
    if (this._drawerHost) this._drawerHost.hidden = !next;
    for (const bar of this._bars) {
      bar.toggle.setAttribute('aria-expanded', String(next));
    }
    if (next) {
      if (this.editor?.expandedTimeline?.active) {
        this.editor.expandedTimeline.setBulkDrawerOpen?.(false, { restoreFocus: false });
      }
      this.render();
    } else if (focusWasInside && !focusInput) {
      this._getActiveBar()?.toggle?.focus?.();
    }
    this.onDrawerLayoutChange?.();
    if (focusInput) this.focusSearch({ openDrawer: false });
  }

  _getActiveBar() {
    const isExpanded = Boolean(this.editor?.expandedTimeline?.active);
    const preferred = isExpanded ? 'expanded' : 'compact';
    return this._bars.find((b) => b.variant === preferred) ?? this._bars[0] ?? null;
  }

  focusSearch({ openDrawer = true } = {}) {
    if (openDrawer && !this.open) this.setOpen(true);
    const bar = this._getActiveBar();
    if (bar?.input) {
      bar.input.focus?.();
      bar.input.select?.();
    }
    return bar?.input ?? null;
  }

  selectMatching() {
    this.flushSearch();
    const ids = this.getMatchingClipIds();
    if (!ids.length) return [];
    this.editor?.setSelectedIds?.(ids);
    this.render();
    return ids;
  }

  _notifyFilterChange() {
    this.recompute();
    this.render({ skipRecompute: true });
    this.editor?.applyFilterDimming?.();
  }

  recompute({ renderIndex = null, described = null } = {}) {
    const editor = this.editor;
    const state = editor?.state;
    if (!state) {
      this._lastEntries = [];
      this._lastMatchedClips = [];
      this._lastMarkers = [];
      this._lastMatchedMarkers = [];
      this._lastMatchSet = null;
      this._entriesStale = false;
      return;
    }
    const rIndex = renderIndex ?? model.buildAudioIndex(state);
    let describeFn = null;
    if (Array.isArray(described)) {
      describeFn = (idx) => described[idx] ?? null;
    } else {
      const connectedObj = editor.host?.connected?.() ?? {};
      const connected = editor.connectedSets?.(connectedObj) ?? null;
      const context = editor.host?.context?.() ?? 0;
      if (connected) {
        describeFn = (idx) => editor.describe?.(idx, connected, context, rIndex);
      }
    }
    this._lastEntries = buildClipIndexEntries(state, {
      statusOf: (box) => editor.statusOf?.(box) ?? null,
      describe: describeFn,
      stale: Boolean(editor.stale),
      trackIndex: rIndex.trackIndex,
    });
    this._lastMatchedClips = filterClipEntries(this._lastEntries, this);
    this._lastMarkers = buildMarkerIndexEntries(state);
    this._lastMatchedMarkers = filterMarkerEntries(this._lastMarkers, this.query);
    this._lastMatchSet = this.isFilterActive()
      ? new Set(this._lastMatchedClips.map((e) => e.id))
      : null;
    this._entriesStale = false;
  }

  render({ skipRecompute = false, renderIndex = null, described = null } = {}) {
    const active = this.isFilterActive();
    if (!this.open && !active) {
      if (!skipRecompute) {
        this._entriesStale = true;
        this._lastMatchSet = null;
      }
      const state = this.editor?.state;
      const totalClips = state?.boxes?.length ?? 0;
      const totalMarkers = Array.isArray(state?.markers) ? state.markers.length : 0;
      const countText = this.tab === 'markers'
        ? `${totalMarkers} ${totalMarkers === 1 ? 'marker' : 'markers'}`
        : `${totalClips} ${totalClips === 1 ? 'clip' : 'clips'}`;
      for (const bar of this._bars) {
        setText(bar.count, countText);
        bar.count.classList.toggle('is-filtered', false);
        bar.toggle.setAttribute('aria-expanded', 'false');
      }
      return;
    }

    if (!skipRecompute || this._entriesStale) {
      this.recompute({ renderIndex, described });
    }
    const totalClips = this._lastEntries.length;
    const matchedClips = this._lastMatchedClips.length;
    const totalMarkers = this._lastMarkers.length;
    const matchedMarkers = this._lastMatchedMarkers.length;

    // Update synchronized search bars (counts + toggle state)
    const countText = this.tab === 'markers'
      ? (this.query.trim() ? `${matchedMarkers} / ${totalMarkers}` : `${totalMarkers} ${totalMarkers === 1 ? 'marker' : 'markers'}`)
      : (active ? `${matchedClips} / ${totalClips}` : `${totalClips} ${totalClips === 1 ? 'clip' : 'clips'}`);

    for (const bar of this._bars) {
      setText(bar.count, countText);
      bar.count.classList.toggle('is-filtered', active || (this.tab === 'markers' && Boolean(this.query.trim())));
      bar.toggle.setAttribute('aria-expanded', String(this.open));
    }

    // Update drawer tabs & header actions
    this._tablist?.sync(this.tab);
    for (const [key, rec] of Object.entries(this._tabButtons)) {
      setText(rec.cnt, key === 'clips'
        ? (active ? `${matchedClips}/${totalClips}` : String(totalClips))
        : (this.query.trim() ? `${matchedMarkers}/${totalMarkers}` : String(totalMarkers)));
    }
    this.clearBtn.hidden = !active;
    this.selectMatchingBtn.hidden = this.tab !== 'clips';
    this.selectMatchingBtn.disabled = matchedClips === 0;
    setText(this.selectMatchingBtn, matchedClips > 0 ? `Select matching (${matchedClips})` : 'Select matching');

    this._syncFiltersVisibility();

    if (!this.open) return;

    // Sync status pills
    const hasMissing = this._lastEntries.some((e) => e.status === 'missing') || this.statuses.has('missing');
    for (const pill of STATUS_PILLS) {
      const btn = this._statusButtons[pill.id];
      if (!btn) continue;
      if (pill.conditional) btn.hidden = !hasMissing;
      btn.setAttribute('aria-pressed', String(this.statuses.has(pill.id)));
    }

    // Sync join pills
    for (const pill of JOIN_PILLS) {
      const btn = this._joinButtons[pill.id];
      if (!btn) continue;
      btn.setAttribute('aria-pressed', String(this.joinKinds.has(pill.id)));
    }

    // Sync color pills
    for (const preset of model.MARKER_COLORS) {
      const btn = this._colorButtons?.[preset.color];
      if (!btn) continue;
      btn.setAttribute('aria-pressed', String(this.colors.has(preset.color)));
    }

    // Sync @mention pills derived from _lastEntries (preserving DOM & focus)
    const mentionSet = new Set();
    for (const entry of this._lastEntries) {
      for (const token of entry.mentions) mentionSet.add(token);
    }
    for (const activeMention of this.mentions) mentionSet.add(activeMention);
    const availableMentions = [...mentionSet].sort((a, b) => a.localeCompare(b));
    this._syncMentionPills(availableMentions);

    // Render chronological rows (reusing DOM nodes to preserve focus)
    if (this.tab === 'markers') {
      this._renderMarkerRows();
    } else {
      this._renderClipRows();
    }
  }

  _syncMentionPills(availableMentions) {
    if (!availableMentions.length) {
      this.mentionRowEl.hidden = true;
      if (this._mentionKeySig !== '') {
        this._mentionKeySig = '';
        this.mentionRowEl.replaceChildren();
        this._mentionButtons.clear();
      }
      return;
    }
    this.mentionRowEl.hidden = false;
    const nextSig = availableMentions.join('\0');
    const nodes = [this._mentionLabel];
    const nextSet = new Set(availableMentions);
    for (const token of availableMentions) {
      let btn = this._mentionButtons.get(token);
      if (!btn) {
        btn = el('button', 'h3cti-pill', token);
        btn.type = 'button';
        btn.dataset.mentionFilter = token;
        btn.addEventListener('click', (event) => {
          event.preventDefault();
          event.stopPropagation();
          this.toggleMention(token);
        });
        this._mentionButtons.set(token, btn);
      }
      btn.setAttribute('aria-pressed', String(this.mentions.has(token)));
      nodes.push(btn);
    }
    for (const existing of [...this._mentionButtons.keys()]) {
      if (!nextSet.has(existing)) this._mentionButtons.delete(existing);
    }
    if (nextSig !== this._mentionKeySig) {
      const focused = typeof document !== 'undefined' ? document.activeElement : null;
      const focusedToken = focused && this.mentionRowEl.contains?.(focused)
        ? focused.dataset?.mentionFilter ?? null
        : null;
      this._mentionKeySig = nextSig;
      this.mentionRowEl.replaceChildren(...nodes);
      if (focusedToken) {
        const nextBtn = this._mentionButtons.get(focusedToken);
        if (nextBtn && document.activeElement !== nextBtn) nextBtn.focus?.();
      }
    }
  }

  _getOrCreateClipRow(entry) {
    let rec = this._clipRows.get(entry.id);
    if (!rec) {
      const item = el('div', 'h3cti-item');
      item.setAttribute('role', 'listitem');
      const row = el('button', 'h3cti-row is-clip');
      row.type = 'button';
      const top = el('div', 'h3cti-row-top');
      const dot = el('span', 'h3cti-dot');
      dot.setAttribute('aria-hidden', 'true');
      const colorDot = el('span', 'h3cti-clip-color-dot');
      colorDot.setAttribute('aria-hidden', 'true');
      colorDot.hidden = true;
      const num = el('span', 'h3cti-num');
      const tc = el('span', 'h3cti-tc');
      const dur = el('span', 'h3cti-dur');
      const joinBadge = el('span', 'h3cti-join-badge');
      const warn = el('span', 'h3cti-warn-badge', '⚠');
      warn.title = 'Clip has seam, continuity, or validation warning';
      warn.hidden = true;
      top.append(dot, colorDot, num, tc, dur, joinBadge, warn);
      const preview = el('div', 'h3cti-row-preview');
      row.append(top, preview);
      row.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        const idx = Number(row.dataset.clipIndex);
        if (Number.isInteger(idx) && idx >= 0) this.editor?.jumpToClip?.(idx);
      });
      item.append(row);
      rec = { item, row, dot, colorDot, num, tc, dur, joinBadge, warn, preview };
      this._clipRows.set(entry.id, rec);
    }
    return rec;
  }

  _renderClipRows() {
    const entries = this._lastMatchedClips;
    if (!entries.length) {
      const msg = this._lastEntries.length
        ? 'No clips match the active search or filters.'
        : 'No clips in this timeline.';
      const sig = `empty:clips:${msg}`;
      if (this._listKeySig !== sig) {
        this._listKeySig = sig;
        this.listEl.replaceChildren();
        this.listEl.hidden = true;
        setText(this.emptyEl, msg);
        this.emptyEl.hidden = false;
      }
      return;
    }
    this.emptyEl.hidden = true;
    this.listEl.hidden = false;
    const span = Math.max(1, Math.round(this.editor?.span ?? this.editor?.defaultSpan?.() ?? 1));
    const selectedIds = this.editor?.selectedIds ?? new Set();
    const selectedIdx = this.editor?.selected ?? -1;
    const nextIds = new Set();
    const items = entries.map((entry) => {
      nextIds.add(entry.id);
      const rec = this._getOrCreateClipRow(entry);
      const { item, row, dot, colorDot, num, tc, dur, joinBadge, warn, preview } = rec;
      row.dataset.clipId = entry.id;
      row.dataset.clipIndex = String(entry.index);
      row.dataset.status = entry.status;
      row.dataset.join = entry.joinKind;
      if (entry.color) {
        row.dataset.clipColor = entry.color;
        colorDot.hidden = false;
        colorDot.title = entry.colorName || entry.color;
        if (typeof colorDot.style?.setProperty === 'function') colorDot.style.setProperty('--h3cti-clip-color', entry.color);
        else colorDot.style['--h3cti-clip-color'] = entry.color;
      } else {
        delete row.dataset.clipColor;
        colorDot.hidden = true;
        colorDot.title = '';
        colorDot.style?.removeProperty?.('--h3cti-clip-color');
        delete colorDot.style?.['--h3cti-clip-color'];
      }
      const isSelected = entry.index === selectedIdx || selectedIds.has(entry.id);
      row.classList.toggle('is-selected', isSelected);

      const dotClass = `h3cti-dot ${entry.status}`;
      if (dot.className !== dotClass) dot.className = dotClass;
      setText(num, `#${entry.number}`);
      setText(tc, formatShortTimecode(entry.startFrame, model.FPS));
      tc.title = formatTimecode(entry.startFrame, span, model.FPS);
      setText(dur, `${entry.durationSec} s`);
      const joinClass = `h3cti-join-badge is-${entry.joinKind}`;
      if (joinBadge.className !== joinClass) joinBadge.className = joinClass;
      setText(joinBadge, JOIN_LABELS[entry.joinKind] ?? entry.joinKind);
      warn.hidden = !(entry.hasWarning || entry.hasProblem);
      setText(preview, entry.promptPreview);
      return item;
    });
    for (const id of [...this._clipRows.keys()]) {
      if (!nextIds.has(id)) this._clipRows.delete(id);
    }
    const nextSig = `clips:${entries.map((e) => e.id).join('\0')}`;
    if (this._listKeySig !== nextSig) {
      const focused = typeof document !== 'undefined' ? document.activeElement : null;
      const focusedClipId = focused && this.listEl.contains?.(focused)
        ? focused.dataset?.clipId ?? null
        : null;
      this._listKeySig = nextSig;
      this.listEl.replaceChildren(...items);
      if (focusedClipId) {
        const nextRow = this._clipRows.get(focusedClipId)?.row;
        if (nextRow && document.activeElement !== nextRow) nextRow.focus?.();
      }
    }
  }

  _getOrCreateMarkerRow(marker) {
    const key = marker.id || `f:${marker.frame}`;
    let rec = this._markerRows.get(key);
    if (!rec) {
      const item = el('div', 'h3cti-item');
      item.setAttribute('role', 'listitem');
      const row = el('button', 'h3cti-row is-marker');
      row.type = 'button';
      const top = el('div', 'h3cti-row-top');
      const dot = el('span', 'h3cti-marker-dot');
      dot.setAttribute('aria-hidden', 'true');
      const tc = el('span', 'h3cti-tc');
      const frameLbl = el('span', 'h3cti-dur');
      const label = el('span', 'h3cti-marker-label');
      top.append(dot, tc, frameLbl, label);
      row.append(top);
      row.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        const frame = Number(row.dataset.frame);
        if (Number.isFinite(frame)) this.editor?.jumpToMarker?.(frame);
      });
      item.append(row);
      rec = { item, row, dot, tc, frameLbl, label };
      this._markerRows.set(key, rec);
    }
    return { key, rec };
  }

  _renderMarkerRows() {
    const markers = this._lastMatchedMarkers;
    if (!markers.length) {
      const msg = this._lastMarkers.length
        ? 'No markers match the active search.'
        : 'No markers on this timeline yet. Press M to add one.';
      const sig = `empty:markers:${msg}`;
      if (this._listKeySig !== sig) {
        this._listKeySig = sig;
        this.listEl.replaceChildren();
        this.listEl.hidden = true;
        setText(this.emptyEl, msg);
        this.emptyEl.hidden = false;
      }
      return;
    }
    this.emptyEl.hidden = true;
    this.listEl.hidden = false;
    const nextKeys = new Set();
    const keys = [];
    const items = markers.map((marker) => {
      const { key, rec } = this._getOrCreateMarkerRow(marker);
      nextKeys.add(key);
      keys.push(key);
      const { item, row, dot, tc, frameLbl, label } = rec;
      row.dataset.markerId = marker.id;
      row.dataset.frame = String(marker.frame);
      dot.style.setProperty?.('--h3cti-marker-color', marker.color);
      setText(tc, marker.timecode);
      setText(frameLbl, `f${marker.frame}`);
      setText(label, marker.label || `Marker at f${marker.frame}`);
      row.title = marker.notes || '';
      return item;
    });
    for (const k of [...this._markerRows.keys()]) {
      if (!nextKeys.has(k)) this._markerRows.delete(k);
    }
    const nextSig = `markers:${keys.join('\0')}`;
    if (this._listKeySig !== nextSig) {
      const focused = typeof document !== 'undefined' ? document.activeElement : null;
      const focusedMarkerKey = focused && this.listEl.contains?.(focused)
        ? (focused.dataset?.markerId || (focused.dataset?.frame ? `f:${focused.dataset.frame}` : null))
        : null;
      this._listKeySig = nextSig;
      this.listEl.replaceChildren(...items);
      if (focusedMarkerKey) {
        const nextRow = this._markerRows.get(focusedMarkerKey)?.row;
        if (nextRow && document.activeElement !== nextRow) nextRow.focus?.();
      }
    }
  }

  destroy() {
    if (this._searchTimer != null) {
      clearTimeout(this._searchTimer);
      this._searchTimer = null;
    }
    this.onDrawerLayoutChange = null;
    this._tablist?.destroy?.();
    this._tablist = null;
  }
}
