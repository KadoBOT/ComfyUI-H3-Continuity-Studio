// Collapsible workspace-wide Generation History drawer for H3 Continuity Studio.
// Plain DOM ES module without ComfyUI imports so offline Node DOM tests run directly.
import * as model from './h3c_timeline_model.mjs?v=8d5e03757ae6';
import {parseJSON, stringifyJSON, seedValue} from './h3c_project.mjs?v=13b1a5354f5a';
import {ensureFocusStyle, setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import {decorateIcon, icon} from './h3c_icons.mjs?v=9c4c93a4ede6';
import {applyTakeBoxPatch} from './h3c_video_import.mjs?v=b6c337ab4125';
import {commitWithUndoToast, isEditorReadOnly, UNDO_MUTATION_NOOP} from './h3c_history.mjs?v=357d9cc23bca';
import {formatUserError} from './h3c_copy.mjs?v=57ebc74834cd';

export const GENERATION_HISTORY_URL = '/h3c/timeline/generations/history';
const STYLE_ID = 'h3cgh-style';
const DEFAULT_LIMIT = 30;
const SEARCH_DEBOUNCE_MS = 180;

const CSS = `
.h3cgh-drawer {
  position: absolute;
  top: 44px;
  right: 0;
  bottom: 0;
  width: min(440px, 92vw);
  z-index: 35;
  display: flex;
  flex-direction: column;
  background: var(--h3c-surface-panel, #171a21);
  border-left: 1px solid var(--h3c-border, #2c313c);
  box-shadow: -12px 0 32px rgba(0, 0, 0, 0.48);
  color: var(--h3c-text, #dfe3ea);
  min-height: 0;
}
.h3cgh-drawer[hidden], .h3cgh-drawer [hidden] { display: none; }
.h3cgh-header {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border-bottom: 1px solid var(--h3c-border, #2c313c);
  background: var(--h3c-surface-recessed, #13161c);
  flex: 0 0 auto;
}
.h3cgh-title {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--h3c-text, #dfe3ea);
  margin-right: auto;
}
.h3cgh-count {
  font-size: 11px;
  color: var(--h3c-text-muted, #9ca5b5);
  font-variant-numeric: tabular-nums;
}
.h3cgh-filters {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 12px;
  border-bottom: 1px solid var(--h3c-border, #2c313c);
  background: #161920;
  flex: 0 0 auto;
}
.h3cgh-search-row {
  display: flex;
  align-items: center;
  gap: 6px;
}
.h3cgh-input, .h3cgh-select {
  min-height: 28px;
  padding: 4px 8px;
  border: 1px solid var(--h3c-border-control, #4a5364);
  border-radius: 5px;
  background: var(--comfy-input-bg, #111318);
  color: var(--h3c-text, #dfe3ea);
  font: inherit;
  font-size: 12px;
  min-width: 0;
}
.h3cgh-search-input { flex: 1 1 auto; }
.h3cgh-input:focus-visible, .h3cgh-select:focus-visible {
  outline: 2px solid #8fbcff;
  outline-offset: 1px;
}
.h3cgh-filter-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.h3cgh-scope-group {
  display: inline-flex;
  align-items: center;
  padding: 2px;
  gap: 2px;
  border-radius: 6px;
  background: #101319;
  border: 1px solid var(--h3c-border, #2c313c);
}
.h3cgh-scope-btn {
  min-height: 24px;
  padding: 2px 8px;
  border: 1px solid transparent;
  border-radius: 4px;
  background: transparent;
  color: var(--h3c-text-muted, #9ca5b5);
  font: inherit;
  font-size: 11px;
  font-weight: 500;
  cursor: pointer;
}
.h3cgh-scope-btn:hover { color: #e8ecf2; background: #ffffff0e; }
.h3cgh-scope-btn[aria-pressed="true"] {
  background: var(--h3b-pressed, #2a3a55);
  border-color: var(--h3c-state-active-border, #5b84c9);
  color: #e3edff;
}
.h3cgh-scope-btn:focus-visible { outline: 2px solid #8fbcff; outline-offset: -2px; }
.h3cgh-model-input { width: 126px; flex: 1 1 100px; }
.h3cgh-status {
  padding: 6px 12px;
  font-size: 12px;
  color: var(--h3c-text-muted, #9ca5b5);
  border-bottom: 1px solid #242934;
  flex: 0 0 auto;
}
.h3cgh-status.is-error {
  color: #f6a6a6;
  background: #2c191c;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.h3cgh-status-text {
  flex: 1 1 auto;
  min-width: 0;
  word-break: break-word;
}
.h3cgh-retry-btn {
  flex: 0 0 auto;
  min-height: 24px;
  padding: 2px 9px;
  font-size: 11px;
}
.h3cgh-list {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.h3cgh-empty {
  padding: 24px 12px;
  text-align: center;
  font-size: 12px;
  color: var(--h3c-text-muted, #9ca5b5);
  line-height: 1.5;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}
.h3cgh-card {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding: 9px;
  border: 1px solid var(--h3c-border, #2c313c);
  border-radius: 7px;
  background: #1b1f27;
  transition: border-color .14s ease, background-color .14s ease;
}
.h3cgh-card:hover { border-color: #465066; background: #202530; }
.h3cgh-card-top {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  min-width: 0;
}
.h3cgh-thumb {
  position: relative;
  width: 96px;
  flex: 0 0 96px;
  aspect-ratio: 16 / 9;
  border-radius: 5px;
  overflow: hidden;
  background: #11141a;
  border: 1px solid #2c313c;
}
.h3cgh-thumb-btn {
  appearance: none;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  height: 100%;
  padding: 0;
  border: 0;
  background: transparent;
  color: #8892a4;
  cursor: pointer;
}
.h3cgh-thumb-btn:disabled { cursor: default; }
.h3cgh-thumb-btn:focus-visible { outline: 2px solid #8fbcff; outline-offset: -2px; }
.h3cgh-thumb-img { width: 100%; height: 100%; object-fit: cover; display: block; }
.h3cgh-card-meta {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.h3cgh-card-head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 11px;
  color: var(--h3c-text-muted, #9ca5b5);
}
.h3cgh-project {
  font-weight: 600;
  color: #d6deec;
  max-width: 160px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.h3cgh-stars {
  color: #f0c05a;
  letter-spacing: 0.04em;
  font-size: 11px;
}
.h3cgh-prompt {
  font-size: 12px;
  line-height: 1.4;
  color: #e4e8f0;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
}
.h3cgh-prompt.is-empty { color: var(--h3c-text-muted, #9ca5b5); font-style: italic; }
.h3cgh-badges {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
}
.h3cgh-badge {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 11px;
  line-height: 1.4;
  background: #252b37;
  border: 1px solid #353e50;
  color: #c7d1e2;
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.h3cgh-badge-seed { font-variant-numeric: tabular-nums; color: #b8d3ff; border-color: #3a527a; background: #1c2638; }
.h3cgh-badge-tag { color: #a8e5c3; border-color: #365e4c; background: #192b23; }
.h3cgh-card-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.h3cgh-card-actions .h3ct-button {
  min-height: 26px;
  padding: 2px 9px;
  font-size: 11px;
}
.h3cgh-card-note {
  font-size: 11px;
  line-height: 1.4;
  padding: 5px 7px;
  border-radius: 5px;
  background: #232a36;
  border: 1px solid #384459;
  color: #d6e0f0;
}
.h3cgh-card-note.is-warn {
  background: #2e2618;
  border-color: #6b5325;
  color: #f0d399;
}
.h3cgh-footer {
  padding: 8px 12px;
  border-top: 1px solid var(--h3c-border, #2c313c);
  display: flex;
  justify-content: center;
  flex: 0 0 auto;
}
`;

function injectStyle() {
  ensureFocusStyle();
  if (typeof document === 'undefined' || !document.head || document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function formatWhen(iso) {
  if (!iso || typeof iso !== 'string') return '';
  return iso.replace('T', ' ').slice(0, 16);
}

function formatStars(rating) {
  const n = Math.max(0, Math.min(5, Number(rating) || 0));
  return n > 0 ? '★'.repeat(n) : '';
}

function resolveSeed(item) {
  const raw = item?.seed_text !== undefined && item?.seed_text !== '' ? item.seed_text : item?.seed;
  if (raw === null || raw === undefined || raw === '') return undefined;
  return seedValue(raw);
}

function seedBadgeText(item) {
  const text = item?.seed_text !== undefined && item?.seed_text !== ''
    ? String(item.seed_text)
    : (item?.seed != null ? String(item.seed) : '');
  return text ? `Seed ${text}` : '';
}

function loraLabel(lora) {
  if (typeof lora === 'string') return lora;
  if (lora && typeof lora === 'object') {
    const name = String(lora.name ?? '').trim();
    if (!name) return '';
    return lora.strength != null ? `${name} (${lora.strength})` : name;
  }
  return '';
}

/**
 * Build the GET URL for `/h3c/timeline/generations/history` from drawer filter state.
 */
export function buildHistoryQueryUrl({
  q = '',
  scope = 'all',
  projectId = '',
  sequence = '',
  boxId = '',
  minRating = 0,
  model = '',
  limit = DEFAULT_LIMIT,
  cursor = '',
} = {}) {
  const params = new URLSearchParams();
  const qClean = String(q ?? '').trim();
  if (qClean) params.set('q', qClean);
  if (scope === 'clip') {
    if (sequence) params.set('sequence', String(sequence));
    else if (projectId) params.set('project_id', String(projectId));
    if (boxId) params.set('box_id', String(boxId));
  } else if (scope === 'project') {
    if (projectId) params.set('project_id', String(projectId));
    else if (sequence) params.set('sequence', String(sequence));
  }
  const ratingNum = Math.max(0, Math.min(5, Number(minRating) || 0));
  if (ratingNum > 0) params.set('min_rating', String(ratingNum));
  const modelClean = String(model ?? '').trim();
  if (modelClean) params.set('model', modelClean);
  const limitNum = Math.max(1, Math.min(200, Number(limit) || DEFAULT_LIMIT));
  params.set('limit', String(limitNum));
  const cursorClean = String(cursor ?? '').trim();
  if (cursorClean) params.set('cursor', cursorClean);
  const qs = params.toString();
  return qs ? `${GENERATION_HISTORY_URL}?${qs}` : GENERATION_HISTORY_URL;
}

/**
 * Apply a historical generation's prompt and seed to the currently selected clip
 * through the standard undoable editor mutation path, marking downstream clips outdated.
 */
export function applyReusePromptAndSeed(editor, item) {
  if (!editor || !item) return {ok: false, reason: 'No clip selected.'};
  if (isEditorReadOnly(editor)) return {ok: false, reason: 'Timeline is read-only.'};
  const box = editor.box?.();
  if (!box) return {ok: false, reason: 'Select a clip first.'};
  if (typeof editor.guardTrackLock === 'function' && !editor.guardTrackLock(box)) {
    return {ok: false, reason: 'Track is locked.'};
  }
  const nextPrompt = typeof item.description === 'string' ? item.description : '';
  const nextSeed = resolveSeed(item);
  const hasPrompt = nextPrompt.trim().length > 0;
  const hasSeed = nextSeed !== undefined;
  if (!hasPrompt && !hasSeed) {
    return {ok: false, reason: 'This history item has no recorded prompt or seed.'};
  }
  const clipNum = (editor.state?.boxes?.findIndex((b) => b.id === box.id) ?? 0) + 1;
  const outcome = commitWithUndoToast(editor, (state) => {
    const live = state?.boxes?.find((b) => b.id === box.id);
    if (!live) return UNDO_MUTATION_NOOP;
    let changed = false;
    if (hasPrompt) {
      if (live.prompt_spec && typeof live.prompt_spec === 'object') {
        delete live.prompt_spec;
        changed = true;
      }
      if (live.prompt !== nextPrompt) {
        live.prompt = nextPrompt;
        changed = true;
      }
    }
    if (hasSeed && live.seed !== nextSeed) {
      live.seed = nextSeed;
      changed = true;
    }
    if (!changed) return UNDO_MUTATION_NOOP;
    model.markDownstreamOutdated(state, live.id);
    return {boxId: live.id, clipNum};
  }, {
    toast: () => {
      if (hasPrompt && hasSeed) return `Applied prompt & seed to Clip ${clipNum}`;
      return hasPrompt ? `Applied prompt to Clip ${clipNum}` : `Applied seed to Clip ${clipNum}`;
    },
  });
  if (outcome.readOnly) return {ok: false, reason: 'Timeline is read-only.'};
  if (outcome.noOp) return {ok: true, noOp: true, message: `Clip ${clipNum} already matches this prompt and seed.`};
  if (!outcome.committed) return {ok: false, reason: 'Could not apply prompt and seed.'};
  return {ok: true, noOp: false, message: outcome.toastMessage};
}

/**
 * Determine whether a history item can be swapped directly into the selected clip
 * or must be previewed with an explanation instead.
 */
export function classifyLoadAction({item, currentSequence = '', selectedBoxId = ''}) {
  if (!item) return {mode: 'error', reason: 'Missing history item.'};
  if (!selectedBoxId) {
    return {mode: 'preview', reason: 'Select a clip first to load a take; previewing in the player instead.'};
  }
  const itemSeq = String(item.sequence ?? '').trim().toLowerCase();
  const curSeq = String(currentSequence ?? '').trim().toLowerCase();
  if (!curSeq || itemSeq !== curSeq) {
    return {
      mode: 'preview',
      reason: 'This take belongs to another project/sequence and cannot swap directly. Previewing in the player — use Reuse Prompt & Seed to apply its prompt and seed.',
    };
  }
  if (item.kind && item.kind !== 'box') {
    return {
      mode: 'preview',
      reason: `This ${item.kind} render cannot swap directly into a clip slot. Previewing in the player — use Reuse Prompt & Seed instead.`,
    };
  }
  if (String(item.box_id ?? '') !== String(selectedBoxId)) {
    return {
      mode: 'preview',
      reason: 'This take was rendered for a different clip and cannot swap directly without breaking continuity checks. Previewing in the player — use Reuse Prompt & Seed instead.',
    };
  }
  if (!item.take_folder) {
    return {
      mode: 'active',
      reason: 'This take is already active on the selected clip. Previewing in the player.',
    };
  }
  return {mode: 'swap', reason: ''};
}

export class GenerationHistoryDrawer {
  constructor(studio, {fetcher = null} = {}) {
    injectStyle();
    this.studio = studio;
    this._fetcher = fetcher;
    this.isOpen = false;
    this.scope = 'all';
    this.query = '';
    this.minRating = 0;
    this.modelFilter = '';
    this.items = [];
    this.total = 0;
    this.nextCursor = null;
    this.loading = false;
    this.error = '';
    this.cardNotes = new Map();
    this._abort = null;
    this._ticket = 0;
    this._projectEpoch = 0;
    this._swapping = false;
    this._swappingItemId = null;
    this._swapToken = 0;
    this._emptyRetryBtn = null;
    this._debounceTimer = null;
    this._returnFocusEl = null;

    this._build();
  }

  _getHost() {
    return this.studio?.host ?? null;
  }

  _getEditor() {
    return this._getHost()?.editor ?? null;
  }

  _currentContext() {
    const host = this._getHost();
    const editor = this._getEditor();
    const rawPid = typeof host?.projectId === 'function' ? host.projectId() : host?.projectId;
    const projectId = rawPid || host?.projectStore?.projectId || host?.existingProjectId?.() || '';
    const sequence = (typeof host?.sequenceName === 'function' ? host.sequenceName() : host?.sequenceName) || '';
    const boxId = editor?.box?.()?.id || '';
    return {projectId: String(projectId || ''), sequence: String(sequence || ''), boxId: String(boxId || '')};
  }

  _build() {
    const root = this.root = el('aside', 'h3cgh-drawer');
    root.id = 'h3cx-gen-history';
    root.setAttribute('role', 'region');
    root.setAttribute('aria-label', 'Generation History');
    root.hidden = true;

    root.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        this.close({restoreFocus: true});
      }
    });

    // Header
    const header = el('div', 'h3cgh-header');
    this.titleEl = el('h2', 'h3cgh-title', 'Generation History');
    this.countEl = el('span', 'h3cgh-count', '');
    this.refreshBtn = el('button', 'h3ct-button');
    this.refreshBtn.type = 'button';
    decorateIcon(this.refreshBtn, 'rewrite', 'Refresh generation history');
    this.refreshBtn.addEventListener('click', () => this.fetchHistory({reset: true}));

    this.closeBtn = el('button', 'h3ct-button');
    this.closeBtn.type = 'button';
    decorateIcon(this.closeBtn, 'close', 'Close Generation History');
    this.closeBtn.addEventListener('click', () => this.close({restoreFocus: true}));

    header.append(this.titleEl, this.countEl, this.refreshBtn, this.closeBtn);

    // Filters
    const filters = el('div', 'h3cgh-filters');
    const searchRow = el('div', 'h3cgh-search-row');
    this.searchInput = el('input', 'h3cgh-input h3cgh-search-input');
    this.searchInput.type = 'search';
    this.searchInput.placeholder = 'Search prompts, seeds, models, tags…';
    this.searchInput.setAttribute('aria-label', 'Search generation history');
    this.searchInput.addEventListener('input', () => {
      this.query = this.searchInput.value;
      this._scheduleFetch();
    });
    this.searchInput.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        this._clearDebounce();
        this.query = this.searchInput.value;
        this.fetchHistory({reset: true});
      }
    });
    searchRow.append(this.searchInput);

    const filterRow = el('div', 'h3cgh-filter-row');
    const scopeGroup = el('div', 'h3cgh-scope-group');
    scopeGroup.setAttribute('role', 'group');
    scopeGroup.setAttribute('aria-label', 'History scope');
    this.scopeButtons = {};
    for (const [id, label] of [['clip', 'This Clip'], ['project', 'This Project'], ['all', 'All Projects']]) {
      const btn = el('button', 'h3cgh-scope-btn', label);
      btn.type = 'button';
      btn.dataset.scope = id;
      btn.setAttribute('aria-pressed', String(this.scope === id));
      btn.addEventListener('click', () => this.setScope(id));
      this.scopeButtons[id] = btn;
      scopeGroup.append(btn);
    }

    this.ratingSelect = el('select', 'h3cgh-select');
    this.ratingSelect.setAttribute('aria-label', 'Minimum star rating');
    for (const [val, label] of [
      ['0', 'Any ★'],
      ['1', '1★+'],
      ['2', '2★+'],
      ['3', '3★+'],
      ['4', '4★+'],
      ['5', '5★'],
    ]) {
      const opt = el('option', null, label);
      opt.value = val;
      this.ratingSelect.append(opt);
    }
    this.ratingSelect.addEventListener('change', () => {
      this.minRating = Number(this.ratingSelect.value) || 0;
      this.fetchHistory({reset: true});
    });

    this.modelInput = el('input', 'h3cgh-input h3cgh-model-input');
    this.modelInput.type = 'text';
    this.modelInput.placeholder = 'Filter model/LoRA';
    this.modelInput.setAttribute('aria-label', 'Filter by model or LoRA');
    this.modelInput.addEventListener('input', () => {
      this.modelFilter = this.modelInput.value;
      this._scheduleFetch();
    });

    filterRow.append(scopeGroup, this.ratingSelect, this.modelInput);
    filters.append(searchRow, filterRow);

    // Status bar
    this.statusEl = el('div', 'h3cgh-status', '');
    this.statusEl.setAttribute('role', 'status');
    this.statusEl.setAttribute('aria-live', 'polite');
    this.statusEl.hidden = true;

    // List
    this.listEl = el('div', 'h3cgh-list');

    // Footer (pagination)
    this.footerEl = el('div', 'h3cgh-footer');
    this.footerEl.hidden = true;
    this.loadMoreBtn = el('button', 'h3ct-button', 'Load more');
    this.loadMoreBtn.type = 'button';
    this.loadMoreBtn.addEventListener('click', () => {
      if (this.nextCursor && !this.loading) this.fetchHistory({reset: false});
    });
    this.footerEl.append(this.loadMoreBtn);

    root.append(header, filters, this.statusEl, this.listEl, this.footerEl);
  }

  _clearDebounce() {
    if (this._debounceTimer != null) {
      clearTimeout(this._debounceTimer);
      this._debounceTimer = null;
    }
  }

  _scheduleFetch() {
    this._clearDebounce();
    this._debounceTimer = setTimeout(() => {
      this._debounceTimer = null;
      this.fetchHistory({reset: true});
    }, SEARCH_DEBOUNCE_MS);
  }

  setScope(scope) {
    if (!['clip', 'project', 'all'].includes(scope)) return;
    this.scope = scope;
    for (const [id, btn] of Object.entries(this.scopeButtons)) {
      btn.setAttribute('aria-pressed', String(id === scope));
    }
    this.fetchHistory({reset: true});
  }

  open({returnFocusTo = null} = {}) {
    this._returnFocusEl = returnFocusTo ?? (typeof document !== 'undefined' ? document.activeElement : null);
    this.isOpen = true;
    this.root.hidden = false;
    this.studio?.genHistoryToggle?.setAttribute?.('aria-expanded', 'true');
    this.studio?.genHistoryToggle?.setAttribute?.('aria-pressed', 'true');
    this.searchInput?.focus?.({preventScroll: true});
    return this.fetchHistory({reset: true});
  }

  close({restoreFocus = false} = {}) {
    this._clearDebounce();
    this._abort?.abort?.();
    this._abort = null;
    this.isOpen = false;
    this.root.hidden = true;
    this.studio?.genHistoryToggle?.setAttribute?.('aria-expanded', 'false');
    this.studio?.genHistoryToggle?.setAttribute?.('aria-pressed', 'false');
    this.studio?.clearHistoryPreview?.();
    if (restoreFocus && this._returnFocusEl && typeof this._returnFocusEl.focus === 'function') {
      this._returnFocusEl.focus({preventScroll: true});
    }
  }

  toggle({returnFocusTo = null} = {}) {
    if (this.isOpen) {
      this.close({restoreFocus: false});
      return null;
    }
    return this.open({returnFocusTo});
  }

  onSelectionChanged() {
    if (!this.isOpen) return;
    const ctx = this._currentContext();
    const prev = this._lastContext;
    const clipChanged = !prev || prev.boxId !== ctx.boxId;
    const projectChanged = !prev || prev.projectId !== ctx.projectId || prev.sequence !== ctx.sequence;
    if ((this.scope === 'clip' && (clipChanged || projectChanged))
      || (this.scope === 'project' && projectChanged)) {
      this.fetchHistory({reset: true});
    }
  }

  resetForProject() {
    this._clearDebounce();
    this._abort?.abort?.();
    this._abort = null;
    this._ticket += 1;
    this._projectEpoch += 1;
    this._swapping = false;
    this._swappingItemId = null;
    this.loading = false;
    this.error = '';
    this.cardNotes.clear();
    this._lastContext = null;
    if (this.scope !== 'all') {
      this.items = [];
      this.total = 0;
      this.nextCursor = null;
    }
    this.render();
    if (this.isOpen) {
      void this.fetchHistory({reset: true});
    }
  }

  _isSwapStale(epoch, startCtx) {
    if (epoch !== this._projectEpoch) return true;
    const cur = this._currentContext();
    return cur.projectId !== startCtx.projectId
      || cur.sequence !== startCtx.sequence
      || cur.boxId !== startCtx.boxId;
  }

  async _fetchJson(url, {signal} = {}) {
    const fetchFn = this._fetcher ?? (typeof fetch === 'function' ? fetch : null);
    if (!fetchFn) throw new Error('Fetch API is unavailable.');
    const response = await fetchFn(url, {method: 'GET', signal});
    const text = typeof response.text === 'function' ? await response.text() : '';
    const data = text ? parseJSON(text) : (typeof response.json === 'function' ? await response.json() : {});
    if (!response.ok || data?.ok === false) {
      throw new Error(data?.error || `History request failed (${response.status})`);
    }
    return data;
  }

  async fetchHistory({reset = true} = {}) {
    this._abort?.abort?.();
    const controller = this._abort = typeof AbortController !== 'undefined' ? new AbortController() : null;
    const ticket = ++this._ticket;
    this.loading = true;
    this.error = '';
    if (reset) {
      this.nextCursor = null;
      this.cardNotes.clear();
    }
    this._renderStatus();
    const ctx = this._currentContext();
    this._lastContext = {...ctx};
    const url = buildHistoryQueryUrl({
      q: this.query,
      scope: this.scope,
      projectId: ctx.projectId,
      sequence: ctx.sequence,
      boxId: ctx.boxId,
      minRating: this.minRating,
      model: this.modelFilter,
      limit: DEFAULT_LIMIT,
      cursor: reset ? '' : (this.nextCursor || ''),
    });
    try {
      const data = await this._fetchJson(url, {signal: controller?.signal});
      if (ticket !== this._ticket || controller?.signal?.aborted) return null;
      const incoming = Array.isArray(data?.items) ? data.items : [];
      this.items = reset ? incoming : [...this.items, ...incoming];
      this.total = Number.isFinite(Number(data?.total)) ? Number(data.total) : this.items.length;
      this.nextCursor = data?.next_cursor || null;
      this.loading = false;
      this.render();
      return data;
    } catch (err) {
      if (ticket !== this._ticket || controller?.signal?.aborted || err?.name === 'AbortError') return null;
      this.loading = false;
      this.error = formatUserError(err, 'Could not load generation history.');
      this.render();
      return null;
    } finally {
      if (this._abort === controller) this._abort = null;
    }
  }

  _setCardNote(itemId, text, {warn = false} = {}) {
    if (!itemId) return;
    if (!text) this.cardNotes.delete(itemId);
    else this.cardNotes.set(itemId, {text, warn});
    this.render();
  }

  _clipDisplayLabel(item) {
    const boxes = this._getEditor()?.state?.boxes;
    if (Array.isArray(boxes) && item?.box_id) {
      const idx = boxes.findIndex((b) => b.id === item.box_id);
      if (idx >= 0) return `Clip ${idx + 1}`;
    }
    return '';
  }

  previewInPlayer(item) {
    if (!item?.video?.filename) return false;
    const ctx = this._currentContext();
    const clipLabel = this._clipDisplayLabel(item);
    const labelParts = [
      item.project_title || item.sequence || 'History',
      clipLabel,
      formatWhen(item.created),
      seedBadgeText(item),
    ].filter(Boolean);
    this.root.dispatchEvent(new CustomEvent('h3c-play-take', {
      bubbles: true,
      detail: {
        box: ctx.boxId || item.box_id || null,
        bridge: false,
        take: item.take_folder || null,
        created: item.created || null,
        video: item.video,
        label: labelParts.join(' · '),
        autoplay: true,
        historyPreview: true,
      },
    }));
    return true;
  }

  reusePromptAndSeed(item) {
    const editor = this._getEditor();
    const res = applyReusePromptAndSeed(editor, item);
    if (!res.ok) {
      this._setCardNote(item.id, res.reason || 'Could not reuse prompt and seed.', {warn: true});
      return res;
    }
    this._setCardNote(item.id, res.message || 'Applied prompt and seed to selected clip.', {warn: false});
    return res;
  }

  async loadIntoSelectedClip(item) {
    if (this._swapping) {
      return {ok: false, mode: 'busy', reason: 'A take swap is already in progress.'};
    }
    const editor = this._getEditor();
    const host = this._getHost();
    const ctx = this._currentContext();
    const decision = classifyLoadAction({
      item,
      currentSequence: ctx.sequence,
      selectedBoxId: ctx.boxId,
    });

    if (decision.mode === 'preview' || decision.mode === 'active') {
      if (item?.video?.filename) this.previewInPlayer(item);
      this._setCardNote(item.id, decision.reason, {warn: decision.mode === 'preview'});
      return {ok: decision.mode === 'active', mode: decision.mode, reason: decision.reason};
    }

    if (decision.mode !== 'swap') {
      this._setCardNote(item.id, decision.reason || 'Cannot load take.', {warn: true});
      return {ok: false, mode: 'error', reason: decision.reason};
    }

    if (isEditorReadOnly(editor)) {
      const reason = 'Timeline is read-only; previewing in player instead.';
      if (item?.video?.filename) this.previewInPlayer(item);
      this._setCardNote(item.id, reason, {warn: true});
      return {ok: false, mode: 'preview', reason};
    }

    const selectedBox = editor?.box?.();
    if (selectedBox && typeof editor.guardTrackLock === 'function' && !editor.guardTrackLock(selectedBox)) {
      const reason = 'Track is locked; previewing in player instead.';
      if (item?.video?.filename) this.previewInPlayer(item);
      this._setCardNote(item.id, reason, {warn: true});
      return {ok: false, mode: 'preview', reason};
    }

    if (typeof host?.takes !== 'function') {
      const reason = 'Take switching is unavailable in this host; previewing in player instead.';
      if (item?.video?.filename) this.previewInPlayer(item);
      this._setCardNote(item.id, reason, {warn: true});
      return {ok: false, mode: 'preview', reason};
    }

    const epoch = this._projectEpoch;
    const swapToken = ++this._swapToken;
    this._swapping = true;
    this._swappingItemId = item?.id ?? null;
    this.render();

    try {
      // Verify box_fit compatibility via standard /h3c/timeline/takes listing first.
      const boxId = ctx.boxId;
      const listed = await host.takes('list', {box: boxId});
      if (this._isSwapStale(epoch, ctx)) {
        return {ok: false, mode: 'cancelled', reason: 'Project or selected clip changed.'};
      }
      const takesArr = listed?.ok ? (listed.box?.takes ?? []) : [];
      const matched = takesArr.find((t) =>
        (item.take_folder && t.folder === item.take_folder)
        || (item.created && t.created === item.created)
      );
      if (matched && matched.usable === false) {
        const why = matched.why || 'this take is incompatible with the current clip';
        const reason = `Cannot swap directly (${why}). Previewing in player — use Reuse Prompt & Seed instead.`;
        if (item?.video?.filename) this.previewInPlayer(item);
        this._setCardNote(item.id, reason, {warn: true});
        return {ok: false, mode: 'preview', reason};
      }

      const takeFolder = matched?.folder || item.take_folder;
      const takeSeed = matched?.seed !== undefined ? matched.seed : resolveSeed(item);
      const timeline = parseJSON(model.serialize(editor.state));
      const postedBox = timeline.boxes?.find((b) => b.id === boxId);
      if (!postedBox) return {ok: false, mode: 'error', reason: 'Selected clip not found.'};
      if (takeSeed !== undefined) postedBox.seed = takeSeed;
      delete postedBox.source_take;
      delete postedBox.source_box;
      delete postedBox.freeze;

      const takeEventDetail = {
        action: 'use',
        scope: null,
        boxId,
        box: boxId,
        bridge: false,
        patchId: null,
        take: takeFolder ?? null,
        created: item.created ?? null,
      };
      host.undoStep?.();
      this.root.dispatchEvent(new CustomEvent('h3c-takes-changing', {bubbles: true, detail: takeEventDetail}));
      let res = null;
      try {
        res = await host.takes('use', {
          box: boxId,
          bridge: false,
          take: takeFolder,
          created: item.created,
          timeline: stringifyJSON(timeline),
        });
        if (this._isSwapStale(epoch, ctx)) {
          return {ok: false, mode: 'cancelled', reason: 'Project or selected clip changed.'};
        }
        if (res?.ok) {
          host.setActiveTake?.(boxId, item.created ?? res.created ?? null);
          const live = editor.state.boxes.find((b) => b.id === boxId);
          if (live) {
            if (takeSeed !== undefined) live.seed = takeSeed;
            delete live.source_take;
            delete live.source_box;
            delete live.freeze;
            if (res.box_patch) applyTakeBoxPatch(live, res.box_patch, editor.state);
          }
          editor.commit?.();
          host.undoStep?.();
        }
      } finally {
        this.root.dispatchEvent(new CustomEvent('h3c-takes-changed', {bubbles: true, detail: takeEventDetail}));
      }
      if (!res?.ok) {
        const errText = res?.error || 'Take could not be activated.';
        const reason = `${errText} Previewing in player — use Reuse Prompt & Seed instead.`;
        if (item?.video?.filename) this.previewInPlayer(item);
        this._setCardNote(item.id, reason, {warn: true});
        return {ok: false, mode: 'preview', reason};
      }

      const clipNum = editor.state.boxes.findIndex((b) => b.id === boxId) + 1;
      const msg = `Loaded take into Clip ${clipNum}.`;
      host.showUndoToast?.(msg);
      this._setCardNote(item.id, msg, {warn: false});
      return {ok: true, mode: 'swap', message: msg};
    } finally {
      if (this._swapToken === swapToken) {
        this._swapping = false;
        this._swappingItemId = null;
        this.render();
      }
    }
  }

  _makeRetryButton() {
    const btn = el('button', 'h3ct-button h3cgh-retry-btn', 'Retry');
    btn.type = 'button';
    btn.dataset.action = 'retry';
    btn.disabled = Boolean(this.loading);
    btn.addEventListener('click', () => {
      if (!this.loading) void this.fetchHistory({reset: true});
    });
    return btn;
  }

  _renderStatus() {
    if (this._emptyRetryBtn) {
      this._emptyRetryBtn.disabled = Boolean(this.loading);
    }
    if (this.loading) {
      this.statusEl.hidden = false;
      this.statusEl.className = 'h3cgh-status';
      setText(this.statusEl, 'Loading generation history…');
      return;
    }
    if (this.error) {
      this.statusEl.hidden = false;
      this.statusEl.className = 'h3cgh-status is-error';
      const msgEl = el('span', 'h3cgh-status-text', this.error);
      this.statusEl.replaceChildren(msgEl, this._makeRetryButton());
      return;
    }
    this.statusEl.hidden = true;
    setText(this.statusEl, '');
  }

  _buildCard(item) {
    const card = el('article', 'h3cgh-card');
    card.dataset.historyId = item.id || '';

    const top = el('div', 'h3cgh-card-top');
    const thumbWrap = el('div', 'h3cgh-thumb');
    const thumbBtn = el('button', 'h3cgh-thumb-btn');
    thumbBtn.type = 'button';
    thumbBtn.setAttribute('aria-label', item.video?.filename ? 'Preview render in player' : 'No video preview available');
    thumbBtn.disabled = !item.video?.filename;
    if (item.video?.filename) {
      thumbBtn.addEventListener('click', () => this.previewInPlayer(item));
    }

    const host = this._getHost();
    const thumbUrl = item.thumb && typeof host?.viewUrl === 'function' ? host.viewUrl(item.thumb) : '';
    if (thumbUrl) {
      const img = el('img', 'h3cgh-thumb-img');
      img.src = thumbUrl;
      img.alt = item.description ? item.description.slice(0, 80) : 'Generation thumbnail';
      img.loading = 'lazy';
      img.addEventListener('error', () => {
        thumbBtn.replaceChildren(icon('image'));
      });
      thumbBtn.append(img);
    } else {
      thumbBtn.append(icon('image'));
    }
    thumbWrap.append(thumbBtn);

    const meta = el('div', 'h3cgh-card-meta');
    const head = el('div', 'h3cgh-card-head');
    const projLabel = item.project_title || item.sequence || 'Untitled';
    head.append(el('span', 'h3cgh-project', projLabel));
    const clipLabel = this._clipDisplayLabel(item);
    if (clipLabel) head.append(el('span', null, `· ${clipLabel}`));
    const whenText = formatWhen(item.created);
    if (whenText) head.append(el('span', null, `· ${whenText}`));
    const starsText = formatStars(item.rating);
    if (starsText) {
      const starsEl = el('span', 'h3cgh-stars', starsText);
      starsEl.setAttribute('aria-label', `Rated ${item.rating} of 5`);
      head.append(starsEl);
    }

    const promptText = String(item.description || '').trim();
    const promptEl = el('div', promptText ? 'h3cgh-prompt' : 'h3cgh-prompt is-empty', promptText || 'No prompt recorded');
    if (promptText) promptEl.title = promptText;

    const badges = el('div', 'h3cgh-badges');
    const seedText = seedBadgeText(item);
    if (seedText) badges.append(el('span', 'h3cgh-badge h3cgh-badge-seed', seedText));
    if (item.tag) badges.append(el('span', 'h3cgh-badge h3cgh-badge-tag', `#${item.tag}`));
    for (const m of (Array.isArray(item.models) ? item.models : []).slice(0, 2)) {
      const badge = el('span', 'h3cgh-badge', String(m));
      badge.title = String(m);
      badges.append(badge);
    }
    for (const l of (Array.isArray(item.loras) ? item.loras : []).slice(0, 2)) {
      const lbl = loraLabel(l);
      if (!lbl) continue;
      const badge = el('span', 'h3cgh-badge', `LoRA: ${lbl}`);
      badge.title = lbl;
      badges.append(badge);
    }

    meta.append(head, promptEl, badges);
    top.append(thumbWrap, meta);

    const actions = el('div', 'h3cgh-card-actions');
    const reuseBtn = el('button', 'h3ct-button h3ct-primary', 'Reuse Prompt & Seed');
    reuseBtn.type = 'button';
    reuseBtn.dataset.action = 'reuse';
    reuseBtn.addEventListener('click', () => this.reusePromptAndSeed(item));

    const isSwapTarget = this._swapping && this._swappingItemId != null && this._swappingItemId === item.id;
    const loadBtn = el('button', 'h3ct-button', isSwapTarget ? 'Loading take…' : 'Load into Selected Clip');
    loadBtn.type = 'button';
    loadBtn.dataset.action = 'load';
    loadBtn.disabled = Boolean(this._swapping);
    if (isSwapTarget) loadBtn.setAttribute('aria-busy', 'true');
    loadBtn.addEventListener('click', () => this.loadIntoSelectedClip(item));

    actions.append(reuseBtn, loadBtn);
    card.append(top, actions);

    const note = this.cardNotes.get(item.id);
    if (note?.text) {
      const noteEl = el('div', note.warn ? 'h3cgh-card-note is-warn' : 'h3cgh-card-note', note.text);
      card.append(noteEl);
    }
    return card;
  }

  render() {
    this._emptyRetryBtn = null;
    this._renderStatus();
    setText(this.countEl, this.total > 0 ? `${this.items.length} of ${this.total}` : '');
    if (!this.items.length && !this.loading) {
      const emptyEl = el('div', 'h3cgh-empty');
      if (this.error) {
        const retryBtn = this._makeRetryButton();
        this._emptyRetryBtn = retryBtn;
        emptyEl.append(
          el('div', 'h3cgh-empty-msg', 'Could not load generation history.'),
          retryBtn,
        );
      } else {
        emptyEl.textContent = 'No matching renders found. Try broadening the scope or clearing search filters.';
      }
      this.listEl.replaceChildren(emptyEl);
    } else {
      const cards = this.items.map((item) => this._buildCard(item));
      this.listEl.replaceChildren(...cards);
    }
    this.footerEl.hidden = !this.nextCursor;
    this.loadMoreBtn.disabled = this.loading;
  }

  destroy() {
    this._clearDebounce();
    this._abort?.abort?.();
    this._abort = null;
    this._ticket += 1;
    this._projectEpoch += 1;
    this._swapping = false;
    this._swappingItemId = null;
    this.root?.remove?.();
  }
}
