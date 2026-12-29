// Shared timeline search bar and collapsible Edit Index drawer for Compact & Expanded Timelines.
// Zero ComfyUI imports so Node DOM tests run offline via `node --test tests/js/*.test.mjs tests/web/*.test.mjs`.
import * as model from './h3c_timeline_model.mjs?v=9130e14dff74';
import * as tracks from './h3c_tracks.mjs?v=4b50c85b60ed';
import { hasCheckIssue } from './h3c_check.mjs?v=0ce2b765017c';
import { compilePromptSpec } from './h3c_prompt_spec.mjs?v=41bcdb6fe9d4';
import { icon } from './h3c_icons.mjs?v=e91c97b6efd3';
import { setText, ensureFocusStyle } from './h3c_dom.mjs?v=59dbfd6fe908';
import { formatTimecode } from './h3c_accessible_handle.mjs?v=0c0a3f43526f';
import { ensureThemeStyle } from './h3c_theme.mjs?v=eeb671e712ec';

const STYLE_ID = 'h3cti-style';
const GENERIC_MENTION_RE = /(?<![\w@])@([a-zA-Z][a-zA-Z0-9_-]*)/g;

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
  border: 1px solid #353c4a;
  background: #14171d;
  color: #e6ebf2;
  font: 12px/1.3 system-ui, sans-serif;
  box-sizing: border-box;
}
.h3cti-search::placeholder { color: #8b95a5; }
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
.h3cti-toggle[aria-pressed="true"] {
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
  flex: 0 0 auto;
  margin-bottom: 6px;
  overflow: hidden;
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
  max-height: 180px;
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
.h3cti-close svg { width: 14px; height: 14px; }

.h3cti-filters {
  display: flex;
  flex-direction: column;
  gap: 5px;
  flex-shrink: 0;
}
.h3cti-filters[hidden] { display: none !important; }
.h3cti-pill-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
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

.h3cti-list {
  display: flex;
  flex-direction: column;
  gap: 3px;
  overflow-y: auto;
  min-height: 0;
  flex: 1 1 auto;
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
`;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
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
  const imp = box?.imported;
  if (!imp || typeof imp !== 'object') return '';
  return String(
    imp.label
    ?? imp.name
    ?? imp.filename
    ?? imp.file?.filename
    ?? ''
  ).trim();
}

function castEntityLookup(state) {
  const map = new Map();
  const bible = state?.bible;
  if (!bible || typeof bible !== 'object') return map;
  for (const list of [bible.characters, bible.places, bible.props]) {
    if (!Array.isArray(list)) continue;
    for (const item of list) {
      if (item && item.id) map.set(item.id, String(item.name ?? item.label ?? '').trim());
    }
  }
  return map;
}

function normalizeMentionToken(raw) {
  const cleaned = String(raw ?? '').trim().replace(/^@+/, '').toLowerCase();
  if (!cleaned) return '';
  return `@${cleaned}`;
}

export function extractClipMentions(state, box, entityMap = null) {
  const found = [];
  const seen = new Set();
  const add = (raw) => {
    const token = normalizeMentionToken(raw);
    if (!token || seen.has(token)) return;
    seen.add(token);
    found.push(token);
  };
  const promptText = rawBoxPrompt(box);
  for (const ref of model.mentions(promptText)) {
    add(ref.name);
  }
  for (const match of promptText.matchAll(GENERIC_MENTION_RE)) {
    add(match[1]);
  }
  if (box?.cast && typeof box.cast === 'object' && !Array.isArray(box.cast)) {
    const entities = entityMap ?? castEntityLookup(state);
    for (const [label, entityId] of Object.entries(box.cast)) {
      const entityName = entities.get(entityId) || '';
      if (entityName) add(entityName.replace(/\s+/g, '_'));
      if (label && !/^subject\s*\d+$/i.test(label.trim())) {
        add(label.replace(/\s+/g, '_'));
      }
    }
  }
  return found;
}

export function clipSearchText(state, box, index, entityMap = null) {
  const parts = [];
  const num = index + 1;
  parts.push(`#${num}`, `clip ${num}`);
  const promptText = rawBoxPrompt(box);
  if (promptText) parts.push(promptText);
  if (box?.prompt && box.prompt !== promptText) parts.push(String(box.prompt));
  if (box?.join?.note) parts.push(String(box.join.note));
  const impLabel = importedLabelForBox(box);
  if (impLabel) parts.push(impLabel);
  if (box?.cast && typeof box.cast === 'object' && !Array.isArray(box.cast)) {
    const entities = entityMap ?? castEntityLookup(state);
    for (const [label, entityId] of Object.entries(box.cast)) {
      if (label) parts.push(label);
      const entityName = entities.get(entityId);
      if (entityName) {
        parts.push(entityName, `@${entityName.replace(/\s+/g, '_')}`);
      }
    }
  }
  return parts.join(' ').toLowerCase();
}

export function collectTimelineMentions(state) {
  const entities = castEntityLookup(state);
  const all = new Set();
  for (const box of state?.boxes ?? []) {
    for (const token of extractClipMentions(state, box, entities)) {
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
    const frames = tracks.visibleLength(box);
    const statusObj = typeof statusOf === 'function' ? statusOf(box) : null;
    const statusName = statusObj?.status ?? 'pending';
    const seamWarnings = (!stale && Array.isArray(statusObj?.seam_warnings)) ? statusObj.seam_warnings : [];
    const checkIssue = !stale && hasCheckIssue(statusObj?.check);
    const info = typeof describe === 'function' ? describe(index) : null;
    const hasProblem = Boolean(info?.problems?.length) || statusName === 'missing';
    const hasWarning = Boolean(info?.warnings?.length) || seamWarnings.length > 0 || checkIssue || hasProblem;
    const join = model.joinKind(box);
    const mentions = extractClipMentions(state, box, entities);
    const isImported = model.isImported(state, index);
    const impLabel = importedLabelForBox(box);
    const promptText = rawBoxPrompt(box).replace(/\s+/g, ' ').trim();
    const promptPreview = promptText || impLabel || (box.freeze ? 'Freeze frame' : 'Empty prompt');
    return {
      id: box.id,
      index,
      number: index + 1,
      startFrame,
      frames,
      durationSec: model.seconds(frames),
      status: statusName,
      joinKind: join,
      hasWarning,
      hasProblem,
      isImported,
      importedLabel: impLabel,
      mentions,
      promptPreview,
      searchText: clipSearchText(state, box, index, entities),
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
  return markers
    .map((marker) => {
      const frame = Math.max(0, Math.round(Number(marker?.frame) || 0));
      const label = String(marker?.label ?? '').trim();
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
        color,
        timecode: tc,
        searchText: `${label} ${id} f${frame} ${tc} ${sec}`.toLowerCase(),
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

  const queryTerms = query ? query.split(/\s+/).filter(Boolean) : [];
  return entries.filter((entry) => {
    if (!matchesStatusFacet(entry, statuses)) return false;
    if (joinKinds.size > 0 && !joinKinds.has(entry.joinKind)) return false;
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
    this.query = '';
    this.statuses = new Set();
    this.joinKinds = new Set();
    this.mentions = new Set();
    this.tab = 'clips';
    this.open = false;
    this._searchTimer = null;
    this._bars = [];
    this._lastEntries = [];
    this._lastMatchedClips = [];
    this._lastMarkers = [];
    this._lastMatchedMarkers = [];
    this._lastMatchSet = null;
    this._drawerHost = null;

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
      tab: this.tab,
      open: this.open,
    };
  }

  getMatchSet() {
    if (!this.isFilterActive()) return null;
    if (this._lastMatchSet == null) this.recompute();
    return this._lastMatchSet;
  }

  getMatchingClipIds() {
    if (!this._lastEntries.length && this.editor?.state?.boxes?.length) {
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
    input.placeholder = 'Search clips, @mentions, markers…';
    input.setAttribute('aria-label', 'Search timeline clips and markers');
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
        event.preventDefault();
        event.stopPropagation();
        if (this.query.trim()) {
          this.setQuery('', { immediate: true });
        } else {
          input.blur();
        }
      }
    });
    searchWrap.append(searchIcon, input);

    const count = el('span', 'h3cti-count', '');
    count.setAttribute('aria-live', 'polite');

    const toggle = el('button', 'h3cti-toggle', 'Index');
    toggle.type = 'button';
    toggle.dataset.action = 'toggle-index';
    toggle.setAttribute('aria-pressed', String(this.open));
    toggle.setAttribute('aria-expanded', String(this.open));
    toggle.setAttribute('aria-controls', 'h3cti-drawer');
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
    drawer.id = 'h3cti-drawer';
    drawer.setAttribute('role', 'region');
    drawer.setAttribute('aria-label', 'Edit Index');
    drawer.hidden = !this.open;

    const head = el('div', 'h3cti-drawer-head');
    const tabs = el('div', 'h3cti-tabs');
    tabs.setAttribute('role', 'tablist');
    tabs.setAttribute('aria-label', 'Edit Index views');
    this._tabButtons = {};
    for (const [key, label] of [['clips', 'Clips'], ['markers', 'Markers']]) {
      const btn = el('button', 'h3cti-tab');
      btn.type = 'button';
      btn.setAttribute('role', 'tab');
      btn.dataset.tab = key;
      btn.setAttribute('aria-selected', String(this.tab === key));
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
    head.append(tabs, actions);

    // Filter rows (status, cut/join, @mentions)
    this.filtersEl = el('div', 'h3cti-filters');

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

    const mentionRow = this.mentionRowEl = el('div', 'h3cti-pill-row');
    mentionRow.dataset.facet = 'mention';
    mentionRow.hidden = true;

    this.filtersEl.append(statusRow, joinRow, mentionRow);

    this.listEl = el('div', 'h3cti-list');
    this.listEl.setAttribute('role', 'list');

    drawer.append(head, this.filtersEl, this.listEl);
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

  clearFilters() {
    if (this._searchTimer != null) {
      clearTimeout(this._searchTimer);
      this._searchTimer = null;
    }
    this.query = '';
    this.statuses.clear();
    this.joinKinds.clear();
    this.mentions.clear();
    this._syncInputs('');
    this._notifyFilterChange();
  }

  setTab(tab) {
    if (tab !== 'clips' && tab !== 'markers') return;
    if (this.tab === tab) return;
    this.tab = tab;
    this.render();
  }

  setOpen(open, { focusInput = false } = {}) {
    const next = Boolean(open);
    this.open = next;
    this.drawerEl.hidden = !next;
    if (this._drawerHost) this._drawerHost.hidden = !next;
    for (const bar of this._bars) {
      bar.toggle.setAttribute('aria-pressed', String(next));
      bar.toggle.setAttribute('aria-expanded', String(next));
    }
    if (next) this.render();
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

  recompute() {
    const editor = this.editor;
    const state = editor?.state;
    if (!state) {
      this._lastEntries = [];
      this._lastMatchedClips = [];
      this._lastMarkers = [];
      this._lastMatchedMarkers = [];
      this._lastMatchSet = null;
      return;
    }
    const renderIndex = model.buildAudioIndex(state);
    const connectedObj = editor.host?.connected?.() ?? {};
    const connected = editor.connectedSets?.(connectedObj) ?? null;
    const context = editor.host?.context?.() ?? 0;
    this._lastEntries = buildClipIndexEntries(state, {
      statusOf: (box) => editor.statusOf?.(box) ?? null,
      describe: connected ? (idx) => editor.describe?.(idx, connected, context, renderIndex) : null,
      stale: Boolean(editor.stale),
      trackIndex: renderIndex.trackIndex,
    });
    this._lastMatchedClips = filterClipEntries(this._lastEntries, this);
    this._lastMarkers = buildMarkerIndexEntries(state);
    this._lastMatchedMarkers = filterMarkerEntries(this._lastMarkers, this.query);
    this._lastMatchSet = this.isFilterActive()
      ? new Set(this._lastMatchedClips.map((e) => e.id))
      : null;
  }

  render({ skipRecompute = false } = {}) {
    if (!skipRecompute) this.recompute();
    const active = this.isFilterActive();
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
      bar.toggle.setAttribute('aria-pressed', String(this.open));
      bar.toggle.setAttribute('aria-expanded', String(this.open));
    }

    // Update drawer tabs & header actions
    for (const [key, rec] of Object.entries(this._tabButtons)) {
      rec.btn.setAttribute('aria-selected', String(this.tab === key));
      setText(rec.cnt, key === 'clips'
        ? (active ? `${matchedClips}/${totalClips}` : String(totalClips))
        : (this.query.trim() ? `${matchedMarkers}/${totalMarkers}` : String(totalMarkers)));
    }
    this.clearBtn.hidden = !active;
    this.selectMatchingBtn.hidden = this.tab !== 'clips';
    this.selectMatchingBtn.disabled = matchedClips === 0;
    setText(this.selectMatchingBtn, matchedClips > 0 ? `Select matching (${matchedClips})` : 'Select matching');

    this.filtersEl.hidden = this.tab !== 'clips';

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

    // Sync @mention pills
    const availableMentions = collectTimelineMentions(this.editor?.state);
    for (const activeMention of this.mentions) {
      if (!availableMentions.includes(activeMention)) availableMentions.push(activeMention);
    }
    if (availableMentions.length) {
      this.mentionRowEl.hidden = false;
      const mentionNodes = [el('span', 'h3cti-pill-label', 'Cast / @')];
      for (const token of availableMentions) {
        const btn = el('button', 'h3cti-pill', token);
        btn.type = 'button';
        btn.dataset.mentionFilter = token;
        btn.setAttribute('aria-pressed', String(this.mentions.has(token)));
        btn.addEventListener('click', (event) => {
          event.preventDefault();
          event.stopPropagation();
          this.toggleMention(token);
        });
        mentionNodes.push(btn);
      }
      this.mentionRowEl.replaceChildren(...mentionNodes);
    } else {
      this.mentionRowEl.hidden = true;
      this.mentionRowEl.replaceChildren();
    }

    // Render chronological rows
    if (this.tab === 'markers') {
      this._renderMarkerRows();
    } else {
      this._renderClipRows();
    }
  }

  _renderClipRows() {
    const entries = this._lastMatchedClips;
    if (!entries.length) {
      const empty = el('div', 'h3cti-empty', this._lastEntries.length
        ? 'No clips match the active search or filters.'
        : 'No clips in this timeline.');
      this.listEl.replaceChildren(empty);
      return;
    }
    const span = Math.max(1, Math.round(this.editor?.span ?? this.editor?.defaultSpan?.() ?? 1));
    const selectedIds = this.editor?.selectedIds ?? new Set();
    const selectedIdx = this.editor?.selected ?? -1;
    const rows = entries.map((entry) => {
      const row = el('button', 'h3cti-row is-clip');
      row.type = 'button';
      row.setAttribute('role', 'listitem');
      row.dataset.clipId = entry.id;
      row.dataset.clipIndex = String(entry.index);
      row.dataset.status = entry.status;
      row.dataset.join = entry.joinKind;
      const isSelected = entry.index === selectedIdx || selectedIds.has(entry.id);
      row.classList.toggle('is-selected', isSelected);

      const top = el('div', 'h3cti-row-top');
      const dot = el('span', `h3cti-dot ${entry.status}`);
      dot.setAttribute('aria-hidden', 'true');
      const num = el('span', 'h3cti-num', `#${entry.number}`);
      const tc = el('span', 'h3cti-tc', formatShortTimecode(entry.startFrame, model.FPS));
      tc.title = formatTimecode(entry.startFrame, span, model.FPS);
      const dur = el('span', 'h3cti-dur', `${entry.durationSec} s`);
      const joinBadge = el('span', `h3cti-join-badge is-${entry.joinKind}`, JOIN_LABELS[entry.joinKind] ?? entry.joinKind);
      top.append(dot, num, tc, dur, joinBadge);
      if (entry.hasWarning || entry.hasProblem) {
        const warn = el('span', 'h3cti-warn-badge', '⚠');
        warn.title = 'Clip has seam, continuity, or validation warning';
        top.append(warn);
      }

      const preview = el('div', 'h3cti-row-preview', entry.promptPreview);
      row.append(top, preview);
      row.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        this.editor?.jumpToClip?.(entry.index);
      });
      return row;
    });
    this.listEl.replaceChildren(...rows);
  }

  _renderMarkerRows() {
    const markers = this._lastMatchedMarkers;
    if (!markers.length) {
      const empty = el('div', 'h3cti-empty', this._lastMarkers.length
        ? 'No markers match the active search.'
        : 'No markers on this timeline yet. Press M to add one.');
      this.listEl.replaceChildren(empty);
      return;
    }
    const rows = markers.map((marker) => {
      const row = el('button', 'h3cti-row is-marker');
      row.type = 'button';
      row.setAttribute('role', 'listitem');
      row.dataset.markerId = marker.id;
      row.dataset.frame = String(marker.frame);

      const top = el('div', 'h3cti-row-top');
      const dot = el('span', 'h3cti-marker-dot');
      dot.style.setProperty?.('--h3cti-marker-color', marker.color);
      const tc = el('span', 'h3cti-tc', marker.timecode);
      const frameLbl = el('span', 'h3cti-dur', `f${marker.frame}`);
      const label = el('span', 'h3cti-marker-label', marker.label || `Marker at f${marker.frame}`);
      top.append(dot, tc, frameLbl, label);
      row.append(top);
      row.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        this.editor?.jumpToMarker?.(marker.frame);
      });
      return row;
    });
    this.listEl.replaceChildren(...rows);
  }

  destroy() {
    if (this._searchTimer != null) {
      clearTimeout(this._searchTimer);
      this._searchTimer = null;
    }
  }
}
