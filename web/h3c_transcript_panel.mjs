// Descript-style Interactive Transcript & Paper-Edit Panel for H3 Continuity Studio.
// Pure client-side DOM over existing `timed_text` / `text_lanes`, `TimelineEditor`, and `h3c_timed_text.mjs`.
import {ensureThemeStyle} from './h3c_theme.mjs?v=51de5e61ad5a';
import * as model from './h3c_timeline_model.mjs?v=baa194cdc5dc';
import * as tracks from './h3c_tracks.mjs?v=b260649e5924';
import {
  conformTimedText,
  formatSrt,
  formatVtt,
  textClock,
  validateTimedText,
} from './h3c_timed_text.mjs?v=87f1b470beb0';
import {setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import {commitWithUndoToast} from './h3c_history.mjs?v=a95ce4ce3274';
import {RANGE_EDIT_COPY} from './h3c_copy.mjs?v=57ebc74834cd';

const STYLE_ID = 'h3c-transcript-panel-style';
const PLAYHEAD_HOOK = Symbol.for('h3c.transcriptPlayheadListeners');

const CSS = `
.h3ctp-root {
  display: flex; flex-direction: column; gap: 8px; min-width: 0; max-width: 100%;
  font: 12.5px/1.45 system-ui, sans-serif; color: var(--h3c-text); box-sizing: border-box;
}
.h3ctp-root *, .h3ctp-root *::before, .h3ctp-root *::after { box-sizing: border-box; }
.h3ctp-root [hidden] { display: none !important; }
.h3ctp-error {
  margin: 0; padding: 6px 8px; border-radius: 5px;
  background: var(--h3c-danger-surface); border: 1px solid var(--h3c-danger-surface-border);
  color: var(--h3c-danger-text); font-size: 12px; line-height: 1.4; overflow-wrap: anywhere;
}
.h3ctp-notice {
  margin: 0; padding: 5px 8px; border-radius: 5px;
  background: var(--h3c-accent-surface); border: 1px solid var(--h3b-pressed-line);
  color: var(--h3c-accent-text); font-size: 11.5px; line-height: 1.35; overflow-wrap: anywhere;
}
.h3ctp-toolbar {
  display: flex; align-items: center; justify-content: space-between;
  gap: 6px 8px; flex-wrap: wrap; min-width: 0;
}
.h3ctp-meta {
  margin: 0; flex: 1 1 160px; min-width: 0;
  font-size: 11.5px; color: var(--h3c-text-muted); font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.h3ctp-direction {
  margin: 0; font-size: 11.5px; color: var(--h3c-text-muted); overflow-wrap: anywhere;
}
.h3ctp-export-group {
  display: inline-flex; align-items: center; gap: 5px; flex-wrap: wrap; flex: 0 0 auto;
}
.h3ctp-export-group .h3ct-button {
  min-height: 25px; padding: 2px 8px; font-size: 11.5px;
}
.h3ctp-search-bar {
  display: flex; align-items: center; gap: 6px; flex-wrap: wrap; min-width: 0;
}
.h3ctp-root input.h3ctp-search {
  flex: 1 1 150px; width: auto; min-width: 0; max-width: 100%;
  min-height: 28px; padding: 3px 8px; font-size: 12px;
  background: var(--h3c-surface-recessed); border: 1px solid var(--h3c-border-strong); border-radius: 5px; color: var(--h3c-text-strong);
}
.h3ctp-root input.h3ctp-search:focus-visible {
  outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset, 1px);
  border-color: var(--h3b-accent-line);
}
.h3ctp-search-count {
  font-size: 11px; color: var(--h3c-text-muted); font-variant-numeric: tabular-nums; white-space: nowrap;
}
.h3ctp-search-clear {
  min-height: 25px; min-width: 25px; padding: 1px 7px !important; font-size: 12px;
}
.h3ctp-action-bar {
  display: flex; flex-direction: column; gap: 6px; padding: 8px 9px;
  border-radius: var(--h3c-control-radius); background: var(--h3c-accent-surface); border: 1px solid var(--h3b-pressed-line);
  box-shadow: var(--h3c-shadow-popover); min-width: 0;
}
.h3ctp-sel-head {
  display: flex; align-items: center; justify-content: space-between;
  gap: 6px; flex-wrap: wrap; min-width: 0;
}
.h3ctp-sel-quote {
  font-size: 12px; font-weight: 600; color: var(--h3c-text-strong);
  min-width: 0; flex: 1 1 140px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.h3ctp-sel-range {
  font: 500 11px/1.2 ui-monospace, SFMono-Regular, Menlo, monospace;
  font-variant-numeric: tabular-nums; color: var(--h3c-accent-muted); white-space: nowrap;
}
.h3ctp-sel-clear {
  min-height: var(--h3c-target-min, 24px); padding: 1px 7px !important; font-size: 11px;
}
.h3ctp-actions-fieldset {
  border: 0; margin: 0; padding: 0; min-width: 0;
}
.h3ctp-actions {
  display: flex; align-items: center; gap: 5px; flex-wrap: wrap; min-width: 0;
}
.h3ctp-actions .h3ct-button {
  min-height: 26px; padding: 2px 8px; font-size: 11.5px;
}
.h3ctp-act-ai { font-weight: 600; }
.h3ctp-stream {
  display: flex; flex-direction: column; gap: 7px;
  max-height: 320px; overflow-y: auto; min-width: 0; padding-right: 1px;
}
.h3ctp-bridge {
  display: flex; flex-direction: column; gap: 4px;
  padding: 4px 8px; border-radius: 5px;
  background: var(--h3c-accent-surface); border: 1px dashed var(--h3b-pressed-line);
  font-size: 11px; color: var(--h3c-accent-text); min-width: 0;
}
.h3ctp-bridge-label { font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.h3ctp-clip {
  display: flex; flex-direction: column; gap: 5px;
  padding: 7px 8px; border-radius: var(--h3c-control-radius);
  background: var(--h3c-surface-low); border: 1px solid var(--h3c-border); min-width: 0;
  transition: border-color 0.12s ease, background-color 0.12s ease;
}
.h3ctp-clip.is-selected-clip { border-color: var(--h3b-pressed-line); }
.h3ctp-clip.is-active-clip {
  border-color: var(--h3c-state-active-border); background: var(--h3c-surface-card);
}
.h3ctp-clip-head {
  display: flex; align-items: center; gap: 6px; flex-wrap: wrap; min-width: 0;
}
.h3ctp-clip-jump {
  padding: 2px 7px !important; min-height: var(--h3c-target-min, 24px); font-size: 11px; font-weight: 600;
  border-radius: 4px; background: var(--h3b-bg); border: 1px solid var(--h3b-line); color: var(--h3b-text);
  cursor: pointer;
}
.h3ctp-clip-jump:hover:not(:disabled) { border-color: var(--h3b-accent-line); color: var(--h3c-text-on-accent); }
.h3ctp-clip-time {
  font-size: 11px; color: var(--h3c-text-muted); font-variant-numeric: tabular-nums; white-space: nowrap;
}
.h3ctp-badge {
  display: inline-flex; align-items: center; padding: 0 5px; border-radius: 999px;
  font-size: 11px; font-weight: 600; line-height: 16px; white-space: nowrap;
}
.h3ctp-badge-trim {
  background: var(--h3c-accent-surface); border: 1px solid var(--h3b-pressed-line); color: var(--h3c-accent-text);
}
.h3ctp-badge-match {
  margin-left: auto;
  background: var(--h3c-warning-surface); border: 1px solid var(--h3c-warning-border); color: var(--h3c-warning-text);
}
.h3ctp-words {
  display: flex; flex-wrap: wrap; align-items: baseline; gap: 3px 2px; min-width: 0;
}
.h3ctp-word {
  appearance: none; -webkit-appearance: none;
  display: inline-flex; align-items: center;
  margin: 0; padding: 1px 4px; border-radius: 4px;
  border: 1px solid transparent; background: transparent;
  color: var(--h3c-text); font: 400 12.5px/1.4 system-ui, sans-serif;
  cursor: pointer; user-select: none; max-width: 100%; overflow-wrap: anywhere;
  transition: background-color 0.08s ease, color 0.08s ease, border-color 0.08s ease;
}
.h3ctp-word:hover:not(:disabled) {
  background: var(--h3c-surface-hover); color: var(--h3c-text-on-accent);
}
.h3ctp-word:focus-visible {
  outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset, 1px);
}
.h3ctp-word.is-karaoke-past { color: var(--h3c-text-muted); }
.h3ctp-word.is-match {
  background: var(--h3c-warning-surface); border-color: var(--h3c-warning-border); color: var(--h3c-warning-text);
}
.h3ctp-word.is-selected {
  background: var(--h3b-pressed); border-color: var(--h3b-accent-line); color: var(--h3c-text-on-accent);
}
.h3ctp-word.is-karaoke-active {
  background: var(--h3b-accent); border-color: var(--h3c-focus-color); color: var(--h3c-text-on-accent); font-weight: 600;
  box-shadow: 0 0 0 1px var(--h3b-accent-line);
}
.h3ctp-empty {
  margin: 0; font-size: 11.5px; color: var(--h3c-text-muted); overflow-wrap: anywhere;
}
.h3ctp-gesture-hint {
  margin: 0; font-size: 11px; color: var(--h3c-text-subtle); overflow-wrap: anywhere;
}
`;

function injectStyle() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head || document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function el(tag, className = '', text = null) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function btn(label, title, onClick, className = '') {
  const node = el('button', `h3ct-button ${className}`.trim(), label);
  node.type = 'button';
  if (title) node.title = title;
  node.addEventListener('click', (event) => {
    event.preventDefault();
    onClick(event);
  });
  return node;
}

function emitCustomEvent(target, type, detail) {
  if (!target || typeof target.dispatchEvent !== 'function') return;
  const ev = typeof CustomEvent === 'function'
    ? new CustomEvent(type, {bubbles: true, detail})
    : {type, bubbles: true, detail, preventDefault() {}, stopPropagation() {}};
  target.dispatchEvent(ev);
}

function formatShortSec(seconds) {
  const safe = Math.max(0, Number.isFinite(seconds) ? seconds : 0);
  const mins = Math.floor(safe / 60);
  const rem = safe - mins * 60;
  return `${mins}:${rem < 10 ? '0' : ''}${rem.toFixed(1)}`;
}

function sanitizeBaseName(raw) {
  const stripped = String(raw ?? '')
    .trim()
    .replace(/\.(json|srt|vtt|txt|h3c)$/i, '')
    .replace(/[^a-zA-Z0-9._-]+/g, '_')
    .replace(/^_+|_+$/g, '');
  return stripped || 'transcript';
}

function normalizeToken(text) {
  return String(text ?? '')
    .toLowerCase()
    .replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, '');
}

/**
 * Pure word/phrase search matcher over conformed transcript words.
 * Supports single substring queries (e.g. "dawn") and multi-word phrase queries (e.g. "move at dawn").
 */
export function findMatchingWordIndices(words, query) {
  const matched = new Set();
  const raw = String(query ?? '').trim().toLowerCase();
  if (!raw || !Array.isArray(words) || !words.length) return matched;
  const queryTokens = raw.split(/\s+/).filter(Boolean);
  if (queryTokens.length <= 1) {
    const needle = queryTokens[0] ?? raw;
    const cleanNeedle = normalizeToken(needle);
    words.forEach((word, idx) => {
      const lower = String(word?.text ?? '').toLowerCase();
      if (lower.includes(needle) || (cleanNeedle && normalizeToken(lower).includes(cleanNeedle))) {
        matched.add(idx);
      }
    });
    return matched;
  }

  const normQuery = queryTokens.map((t) => normalizeToken(t) || t);
  const span = normQuery.length;
  for (let i = 0; i <= words.length - span; i += 1) {
    let ok = true;
    for (let k = 0; k < span; k += 1) {
      const wNorm = normalizeToken(words[i + k]?.text) || String(words[i + k]?.text ?? '').toLowerCase();
      const qToken = normQuery[k];
      const matchesToken = k === 0
        ? wNorm.endsWith(qToken) || wNorm.includes(qToken)
        : k === span - 1
          ? wNorm.startsWith(qToken) || wNorm.includes(qToken)
          : wNorm === qToken;
      if (!matchesToken) {
        ok = false;
        break;
      }
    }
    if (ok) {
      for (let k = 0; k < span; k += 1) matched.add(i + k);
    }
  }
  return matched;
}

function attachPlayheadObserver(editor, listener) {
  if (!editor || typeof editor !== 'object') return () => {};
  let set = editor[PLAYHEAD_HOOK];
  if (!set) {
    set = new Set();
    editor[PLAYHEAD_HOOK] = set;
    const orig = typeof editor.setPlayhead === 'function'
      ? editor.setPlayhead.bind(editor)
      : function fallbackSetPlayhead(frame) {
          this.playheadFrame = Number.isFinite(frame) ? frame : null;
          this.onPlayheadChange?.(this.playheadFrame);
        }.bind(editor);
    editor.setPlayhead = (frame) => {
      const res = orig(frame);
      for (const fn of [...set]) {
        try { fn(editor.playheadFrame); } catch { /* isolate observer */ }
      }
      return res;
    };
  }
  set.add(listener);
  return () => set.delete(listener);
}

export class TranscriptPanel {
  constructor(editor, options = {}) {
    injectStyle();
    this.editor = editor;
    this._getClips = typeof options.getClips === 'function'
      ? options.getClips
      : () => this.editor?.state?.audio_clips ?? [];
    this._onDownload = typeof options.onDownload === 'function' ? options.onDownload : null;

    this.query = '';
    this._anchorWordIndex = null;
    this._selectionStart = null;
    this._selectionEnd = null;
    this._dragStartIndex = null;
    this._dragMoved = false;
    this._suppressClickIndex = null;
    this._conformed = null;
    this._renderSig = null;
    this._wordButtons = [];
    this._clipNodes = [];
    this.lastExport = null;

    this.root = el('div', 'h3ctp-root');
    this.root.setAttribute('aria-label', 'Interactive transcript');

    this.errorEl = el('p', 'h3ctp-error');
    this.errorEl.setAttribute('role', 'alert');
    this.errorEl.hidden = true;

    this.noticeEl = el('p', 'h3ctp-notice');
    this.noticeEl.setAttribute('role', 'status');
    this.noticeEl.hidden = true;

    this.toolbarEl = el('div', 'h3ctp-toolbar');
    this.metaEl = el('p', 'h3ctp-meta');
    this.exportGroupEl = el('div', 'h3ctp-export-group');
    this.exportSrtBtn = btn('Export .srt', 'Download sequence-conformed SubRip (.srt) subtitles', () => {
      this.exportSubtitles('srt');
    }, 'h3ctp-export-srt');
    this.exportSrtBtn.setAttribute('aria-label', 'Export SRT subtitles');
    this.exportVttBtn = btn('Export .vtt', 'Download sequence-conformed WebVTT (.vtt) subtitles', () => {
      this.exportSubtitles('vtt');
    }, 'h3ctp-export-vtt');
    this.exportVttBtn.setAttribute('aria-label', 'Export WebVTT subtitles');
    this.exportGroupEl.append(this.exportSrtBtn, this.exportVttBtn);
    this.toolbarEl.append(this.metaEl, this.exportGroupEl);

    this.directionEl = el('p', 'h3ctp-direction');
    this.directionEl.hidden = true;

    this.searchBarEl = el('div', 'h3ctp-search-bar');
    this.searchInput = el('input', 'h3ctp-search');
    this.searchInput.type = 'search';
    this.searchInput.placeholder = 'Search transcript words or phrases…';
    this.searchInput.setAttribute('aria-label', 'Search transcript');
    this.searchInput.addEventListener('input', () => {
      this.setSearchQuery(this.searchInput.value);
    });
    this.searchCountEl = el('span', 'h3ctp-search-count');
    this.searchCountEl.setAttribute('role', 'status');
    this.searchCountEl.hidden = true;
    this.searchClearBtn = btn('×', 'Clear transcript search', () => {
      this.setSearchQuery('');
      this.searchInput.focus?.();
    }, 'h3ctp-search-clear');
    this.searchClearBtn.setAttribute('aria-label', 'Clear transcript search');
    this.searchClearBtn.hidden = true;
    this.searchBarEl.append(this.searchInput, this.searchCountEl, this.searchClearBtn);

    this.actionBarEl = el('div', 'h3ctp-action-bar');
    this.actionBarEl.setAttribute('role', 'toolbar');
    this.actionBarEl.setAttribute('aria-label', 'Transcript paper-edit actions');
    this.actionBarEl.hidden = true;

    const selHead = el('div', 'h3ctp-sel-head');
    this.selQuoteEl = el('span', 'h3ctp-sel-quote');
    this.selRangeEl = el('span', 'h3ctp-sel-range');
    this.selClearBtn = btn('Clear', 'Clear selected word span', () => {
      this.clearWordSelection({clearEditorRange: true});
    }, 'h3ctp-sel-clear');
    this.selClearBtn.setAttribute('aria-label', 'Clear word selection');
    selHead.append(this.selQuoteEl, this.selRangeEl, this.selClearBtn);

    this.actionsFieldset = el('fieldset', 'h3ctp-actions-fieldset');
    this.actionsFieldset.disabled = this._isReadOnlyForRender();
    const actionsRow = el('div', 'h3ctp-actions');
    this.aiEditBtn = btn(
      RANGE_EDIT_COPY.buttonLabel,
      RANGE_EDIT_COPY.transcriptWordsTooltip,
      () => this.aiEditSelection(),
      'h3ct-primary h3ctp-act-ai',
    );
    this.aiEditBtn.setAttribute('aria-label', RANGE_EDIT_COPY.buttonLabel);

    this.muteBtn = btn(
      'Mute Words',
      'Add a non-destructive CPU mute audio patch over the selected words',
      () => this.audioPatchSelection('mute'),
      'h3ctp-act-mute',
    );
    this.muteBtn.setAttribute('aria-label', 'Mute Words');

    this.duckBtn = btn(
      'Duck Words',
      'Add a non-destructive -12 dB CPU ducking audio patch over the selected words',
      () => this.audioPatchSelection('duck', {gainDb: -12}),
      'h3ctp-act-duck',
    );
    this.duckBtn.setAttribute('aria-label', 'Duck Words');

    this.splitBtn = btn(
      'Split at Word',
      'Split clip cleanly at the selected word boundary (or position playhead for razor editing)',
      () => this.splitAtSelection('auto'),
      'h3ctp-act-split',
    );
    this.splitBtn.setAttribute('aria-label', 'Split Clip at Word Boundary');

    actionsRow.append(this.aiEditBtn, this.muteBtn, this.duckBtn, this.splitBtn);
    this.actionsFieldset.append(actionsRow);
    this.actionBarEl.append(selHead, this.actionsFieldset);

    this.streamEl = el('div', 'h3ctp-stream');
    this.gestureHintEl = el(
      'p',
      'h3ctp-gesture-hint',
      'Click a word to seek · Drag, Shift-click, or double-click words to paper-edit [In, Out].',
    );

    this.root.append(
      this.errorEl,
      this.noticeEl,
      this.toolbarEl,
      this.directionEl,
      this.searchBarEl,
      this.actionBarEl,
      this.streamEl,
      this.gestureHintEl,
    );

    this._onGlobalPointerUp = () => {
      this._dragStartIndex = null;
    };
    this.root.addEventListener('pointerup', this._onGlobalPointerUp);
    this.root.addEventListener('pointercancel', this._onGlobalPointerUp);
    if (typeof globalThis.addEventListener === 'function') {
      globalThis.addEventListener('pointerup', this._onGlobalPointerUp);
    }

    this._detachPlayhead = attachPlayheadObserver(this.editor, (frame) => {
      this.syncPlayhead(frame);
    });
  }

  destroy() {
    this._detachPlayhead?.();
    if (typeof globalThis.removeEventListener === 'function') {
      globalThis.removeEventListener('pointerup', this._onGlobalPointerUp);
    }
  }

  isReadOnly() {
    return (this.editor?.readOnly?.length ?? 0) > 0 || this.editor?.promptDraftsReady?.() === false;
  }

  _isReadOnlyForRender() {
    if ((this.editor?.readOnly?.length ?? 0) > 0) return true;
    if (this.editor?.promptForm?.hasDrafts?.()) return true;
    if (typeof this.editor?.promptForm?.hasDrafts === 'function') return false;
    if (typeof this.editor?.promptDraftsReady === 'function' && Object.hasOwn(this.editor, 'promptDraftsReady')) {
      return this.editor.promptDraftsReady() === false;
    }
    return false;
  }

  showError(message) {
    const text = String(message ?? '').trim();
    setText(this.errorEl, text);
    this.errorEl.hidden = !text;
  }

  showNotice(message) {
    const text = String(message ?? '').trim();
    setText(this.noticeEl, text);
    this.noticeEl.hidden = !text;
  }

  conformed() {
    return this._conformed;
  }

  setSearchQuery(query) {
    const next = String(query ?? '');
    this.query = next;
    if (this.searchInput.value !== next) this.searchInput.value = next;
    this.searchClearBtn.hidden = !next.length;
    this._applySearchAndSelection();
  }

  selectedWords() {
    const words = this._conformed?.words ?? [];
    if (
      !Number.isInteger(this._selectionStart)
      || !Number.isInteger(this._selectionEnd)
      || !words.length
    ) {
      return [];
    }
    const lo = Math.max(0, Math.min(this._selectionStart, this._selectionEnd, words.length - 1));
    const hi = Math.max(lo, Math.min(Math.max(this._selectionStart, this._selectionEnd), words.length - 1));
    return words.slice(lo, hi + 1);
  }

  selectedFrameRange() {
    const picked = this.selectedWords();
    if (!picked.length) return null;
    let inFrame = Infinity;
    let outFrame = -Infinity;
    for (const w of picked) {
      if (Number.isFinite(w.inFrame) && w.inFrame < inFrame) inFrame = w.inFrame;
      if (Number.isFinite(w.outFrame) && w.outFrame > outFrame) outFrame = w.outFrame;
    }
    if (!Number.isFinite(inFrame) || !Number.isFinite(outFrame)) return null;
    const safeOut = Math.max(inFrame + 1, outFrame);
    return {
      inFrame,
      outFrame: safeOut,
      words: picked,
      startIndex: picked[0].index,
      endIndex: picked[picked.length - 1].index,
      outputStartSec: picked[0].outputStartSec,
      outputEndSec: picked[picked.length - 1].outputEndSec,
      boxIndex: picked[0].boxIndex,
      endBoxIndex: picked[picked.length - 1].boxIndex,
    };
  }

  _seekFrame(frame) {
    if (!Number.isFinite(frame)) return;
    const target = Math.max(0, Math.round(frame));
    this.editor?.setPlayhead?.(target);
    if (this.editor && typeof this.editor.setPlayhead !== 'function') {
      this.editor.playheadFrame = target;
    }
    emitCustomEvent(this.root, 'h3c-seek', {frame: target});
    this.syncPlayhead(this.editor?.playheadFrame ?? target);
  }

  seekToWord(wordIndex) {
    const words = this._conformed?.words ?? [];
    const word = words[wordIndex];
    if (!word) return null;
    this._anchorWordIndex = wordIndex;
    this.showError('');
    this.showNotice('');
    this._seekFrame(word.inFrame);
    return word;
  }

  selectWordRange(startIndex, endIndex, {syncEditor = true, seekStart = true} = {}) {
    const words = this._conformed?.words ?? [];
    if (!words.length) return null;
    const a = Math.max(0, Math.min(words.length - 1, Math.round(Number(startIndex) || 0)));
    const b = Math.max(0, Math.min(words.length - 1, Math.round(Number(endIndex) || 0)));
    this._anchorWordIndex = a;
    this._selectionStart = Math.min(a, b);
    this._selectionEnd = Math.max(a, b);
    this.showError('');
    this.showNotice('');
    const range = this.selectedFrameRange();
    if (range && syncEditor) {
      if (typeof this.editor?.setRange === 'function') {
        this.editor.setRange(range.inFrame, range.outFrame);
      } else if (this.editor) {
        this.editor.rangeIn = range.inFrame;
        this.editor.rangeOut = range.outFrame;
      }
      if (seekStart) this._seekFrame(range.inFrame);
    }
    this._applySearchAndSelection();
    return range;
  }

  clearWordSelection({clearEditorRange = false} = {}) {
    this._selectionStart = null;
    this._selectionEnd = null;
    if (clearEditorRange) {
      if (typeof this.editor?.clearRange === 'function') this.editor.clearRange();
      else if (this.editor) {
        this.editor.rangeIn = null;
        this.editor.rangeOut = null;
      }
    }
    this._applySearchAndSelection();
  }

  _classifyFrameRange(inFrame, outFrame) {
    if (typeof this.editor?.classifyActiveRange === 'function') {
      return this.editor.classifyActiveRange({inFrame, outFrame});
    }
    return model.classifyRangeSelection(this.editor?.state, inFrame, outFrame);
  }

  _computeSnappedWindow(cls) {
    if (typeof this.editor?.snappedWindowForRange === 'function') {
      return this.editor.snappedWindowForRange(cls);
    }
    if (cls?.kind !== 'clip' || !this.editor?.state?.boxes?.[cls.boxIndex]) return null;
    const state = this.editor.state;
    const rendered = model.renderedFrames(state, cls.boxIndex);
    const context = model.isFresh(state, cls.boxIndex) ? 0 : (this.editor.host?.context?.() ?? 39);
    const carryBudget = Math.max(model.GRID_BASE, this.editor.host?.context?.() ?? 39);
    try {
      return model.computeSnappedPatchWindow(
        rendered,
        context,
        cls.localIn,
        cls.localOut,
        'keep_ending',
        carryBudget,
        model.maxFrames(state),
      );
    } catch {
      return null;
    }
  }

  aiEditSelection() {
    const range = this.selectedFrameRange();
    const editor = this.editor;
    if (!range || !editor?.state?.boxes?.length) return {routed: 'none', reason: 'empty'};
    if (this.isReadOnly()) {
      this.showError(editor.readOnly?.length ? 'Timeline is read-only.' : 'Prompt editor is still loading.');
      return {routed: 'none', reason: 'readonly'};
    }
    if (typeof editor.setRange === 'function') editor.setRange(range.inFrame, range.outFrame);
    const cls = this._classifyFrameRange(range.inFrame, range.outFrame);
    if (!cls) return {routed: 'none', reason: 'invalid'};

    if (cls.kind === 'seam' && typeof editor.editChunkFromRange === 'function') {
      const res = editor.editChunkFromRange({inFrame: range.inFrame, outFrame: range.outFrame});
      return res;
    }

    if (cls.kind !== 'clip') {
      const msg = 'Select words within a single clip (or across one cut seam) to create an AI chunk edit.';
      this.showError(msg);
      return {routed: 'none', reason: cls.kind};
    }

    const box = editor.state.boxes[cls.boxIndex];
    const existing = (box.patches ?? []).find(
      (p) => !p.bypass && p.kind === 'ai_chunk' && p.in_frame === cls.localIn && p.out_frame === cls.localOut,
    );
    if (existing) {
      editor.selected = cls.boxIndex;
      if (editor.selectedIds) editor.selectedIds = new Set([box.id]);
      editor.renderTrack?.();
      editor.inspect?.({kind: 'patch', boxId: box.id, patchId: existing.id});
      this.showError('');
      this.showNotice(`Opened AI chunk patch on Clip ${cls.boxIndex + 1} (f${cls.localIn}–f${cls.localOut}).`);
      return {routed: 'patch', boxIndex: cls.boxIndex, boxId: box.id, patchId: existing.id, existing: true};
    }

    const win = this._computeSnappedWindow(cls);
    try {
      const outcome = commitWithUndoToast(editor, () => {
        const patchId = model.addPatch(editor.state, cls.boxIndex, {
          kind: 'ai_chunk',
          in_frame: cls.localIn,
          out_frame: cls.localOut,
          snapped_start: win?.snapped_start ?? null,
          snapped_end: win?.snapped_end ?? null,
          exit_mode: 'keep_ending',
          audio_mode: 'regenerate',
        }, {bypassOverlapping: true});
        editor.selected = cls.boxIndex;
        if ('selectionAnchor' in editor) editor.selectionAnchor = cls.boxIndex;
        if (editor.selectedIds) editor.selectedIds = new Set([box.id]);
        return patchId;
      }, {
        toast: () => `Prepared AI chunk patch on Clip ${cls.boxIndex + 1} (f${cls.localIn}–f${cls.localOut})`,
      });
      if (!outcome.committed) {
        if (outcome.readOnly) {
          this.showError('Timeline is read-only.');
          return {routed: 'none', reason: 'readonly'};
        }
        const msg = editor.followNote || 'Could not commit timeline changes.';
        this.showError(msg);
        return {routed: 'none', reason: 'commit_failed', error: msg};
      }
      const patchId = outcome.result;
      editor.inspect?.({kind: 'patch', boxId: box.id, patchId});
      this.showError('');
      this.showNotice(`Prepared AI visual+audio chunk on Clip ${cls.boxIndex + 1} (f${cls.localIn}–f${cls.localOut}).`);
      return {routed: 'patch', boxIndex: cls.boxIndex, boxId: box.id, patchId};
    } catch (error) {
      const msg = error?.message ?? String(error);
      this.showError(msg);
      return {routed: 'none', reason: 'error', error: msg};
    }
  }

  audioPatchSelection(audioMode = 'mute', {gainDb = -12} = {}) {
    const range = this.selectedFrameRange();
    const editor = this.editor;
    if (!range || !editor?.state?.boxes?.length) return {routed: 'none', reason: 'empty'};
    if (this.isReadOnly()) {
      this.showError(editor.readOnly?.length ? 'Timeline is read-only.' : 'Prompt editor is still loading.');
      return {routed: 'none', reason: 'readonly'};
    }
    if (typeof editor.setRange === 'function') editor.setRange(range.inFrame, range.outFrame);
    const cls = this._classifyFrameRange(range.inFrame, range.outFrame);
    if (!cls || cls.kind !== 'clip') {
      const msg = 'Select words inside a single clip to mute or duck them.';
      this.showError(msg);
      return {routed: 'none', reason: cls?.kind ?? 'invalid'};
    }
    if (typeof editor.isClipRendered === 'function' && !editor.isClipRendered(cls.boxIndex)) {
      const msg = 'Render this clip first before adding an Audio Patch.';
      this.showError(msg);
      return {routed: 'none', reason: 'unrendered'};
    }

    const box = editor.state.boxes[cls.boxIndex];
    const existing = (box.patches ?? []).find(
      (p) => !p.bypass && p.kind === 'audio_patch' && p.in_frame === cls.localIn && p.out_frame === cls.localOut,
    );
    if (existing) {
      if (existing.audio_mode !== audioMode || (audioMode === 'duck' && existing.gain_db !== gainDb)) {
        const updates = {
          audio_mode: audioMode,
          ...(audioMode === 'duck' ? {gain_db: gainDb} : {gain_db: null}),
        };
        if (typeof editor.updatePatch === 'function') {
          editor.updatePatch(box.id, existing.id, updates);
        } else {
          const outcome = commitWithUndoToast(editor, () => {
            model.updatePatch(editor.state, cls.boxIndex, existing.id, updates);
            return existing.id;
          }, {
            toast: () => `${audioMode === 'duck' ? `Ducked (${gainDb} dB)` : 'Muted'} words on Clip ${cls.boxIndex + 1} (f${cls.localIn}–f${cls.localOut})`,
          });
          if (!outcome.committed) {
            if (outcome.readOnly) {
              this.showError('Timeline is read-only.');
              return {routed: 'none', reason: 'readonly'};
            }
            const msg = editor.followNote || 'Could not commit timeline changes.';
            this.showError(msg);
            return {routed: 'none', reason: 'commit_failed', error: msg};
          }
        }
      }
      editor.selected = cls.boxIndex;
      if (editor.selectedIds) editor.selectedIds = new Set([box.id]);
      editor.renderTrack?.();
      editor.inspect?.({kind: 'patch', boxId: box.id, patchId: existing.id});
      this.showError('');
      this.showNotice(
        `${audioMode === 'duck' ? `Ducked (${gainDb} dB)` : 'Muted'} words on Clip ${cls.boxIndex + 1} (f${cls.localIn}–f${cls.localOut}).`,
      );
      return {routed: 'patch', boxIndex: cls.boxIndex, boxId: box.id, patchId: existing.id, existing: true};
    }

    if (typeof editor.createAudioPatchFromRange === 'function') {
      const res = editor.createAudioPatchFromRange({
        inFrame: range.inFrame,
        outFrame: range.outFrame,
        audioMode,
        gainDb: audioMode === 'duck' ? gainDb : null,
      });
      if (res?.routed === 'patch') {
        this.showError('');
        this.showNotice(
          `${audioMode === 'duck' ? `Ducked (${gainDb} dB)` : 'Muted'} words on Clip ${cls.boxIndex + 1} (f${cls.localIn}–f${cls.localOut}).`,
        );
      } else if (res?.error || editor.followNote) {
        this.showError(res?.error || editor.followNote);
      }
      return res;
    }

    try {
      const outcome = commitWithUndoToast(editor, () => {
        const patchId = model.addPatch(editor.state, cls.boxIndex, {
          kind: 'audio_patch',
          in_frame: cls.localIn,
          out_frame: cls.localOut,
          audio_mode: audioMode,
          fade_in: 0,
          fade_out: 0,
          ...(audioMode === 'duck' ? {gain_db: gainDb} : {}),
        }, {bypassOverlapping: true});
        editor.selected = cls.boxIndex;
        if (editor.selectedIds) editor.selectedIds = new Set([box.id]);
        return patchId;
      }, {
        toast: () => `${audioMode === 'duck' ? `Ducked (${gainDb} dB)` : 'Muted'} words on Clip ${cls.boxIndex + 1} (f${cls.localIn}–f${cls.localOut})`,
      });
      if (!outcome.committed) {
        if (outcome.readOnly) {
          this.showError('Timeline is read-only.');
          return {routed: 'none', reason: 'readonly'};
        }
        const msg = editor.followNote || 'Could not commit timeline changes.';
        this.showError(msg);
        return {routed: 'none', reason: 'commit_failed', error: msg};
      }
      const patchId = outcome.result;
      editor.inspect?.({kind: 'patch', boxId: box.id, patchId});
      this.showError('');
      this.showNotice(
        `${audioMode === 'duck' ? `Ducked (${gainDb} dB)` : 'Muted'} words on Clip ${cls.boxIndex + 1} (f${cls.localIn}–f${cls.localOut}).`,
      );
      return {routed: 'patch', boxIndex: cls.boxIndex, boxId: box.id, patchId};
    } catch (error) {
      const msg = error?.message ?? String(error);
      this.showError(msg);
      return {routed: 'none', reason: 'error', error: msg};
    }
  }

  splitAtSelection(edge = 'auto') {
    const range = this.selectedFrameRange();
    const editor = this.editor;
    if (!range || !editor?.state?.boxes?.length) return null;
    if (this.isReadOnly()) {
      this.showError(editor.readOnly?.length ? 'Timeline is read-only.' : 'Prompt editor is still loading.');
      return null;
    }

    const duration = (b, i) => model.visibleFrames(editor.state, i);
    const trackIndex = tracks.buildIndex(editor.state, duration);
    const placements = trackIndex.placements;
    const isMultiTrack = tracks.enabled(editor.state);
    const visible = isMultiTrack ? tracks.visibleSpans(editor.state, trackIndex) : null;
    const candidates = edge === 'end'
      ? [{frame: range.outFrame, isEnd: true}, {frame: range.inFrame, isEnd: false}]
      : edge === 'start'
        ? [{frame: range.inFrame, isEnd: false}]
        : [{frame: range.inFrame, isEnd: false}, {frame: range.outFrame, isEnd: true}];

    let splitTarget = null;
    for (const {frame: candidate, isEnd} of candidates) {
      let idx = -1;
      if (isMultiTrack) {
        const visHit = isEnd
          ? visible.find((s) => s.id != null && s.start < candidate && candidate <= s.end)
          : visible.find((s) => s.id != null && s.start <= candidate && candidate < s.end);
        if (visHit) {
          const candIdx = trackIndex.indexById.get(visHit.id) ?? -1;
          const p = candIdx >= 0 ? placements[candIdx] : null;
          const box = candIdx >= 0 ? editor.state.boxes[candIdx] : null;
          if (p && box?.disabled !== true && p.start < candidate && candidate < p.end) {
            idx = candIdx;
          }
        }
      } else {
        idx = placements.findIndex((p, i) => editor.state.boxes[i]?.disabled !== true && p.start < candidate && candidate < p.end);
      }
      if (idx >= 0) {
        const box = editor.state.boxes[idx];
        const rendered = model.renderedFrames(editor.state, idx);
        const tIn = Number.isInteger(box?.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
        const tOut = Number.isInteger(box?.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
        const localFrame = model.timelineOffsetToSourceFrame(editor.state, idx, candidate - placements[idx].start);
        if (localFrame > tIn && localFrame < tOut) {
          splitTarget = {
            frame: candidate,
            boxIndex: idx,
            localFrame,
          };
          break;
        }
      }
    }

    if (!splitTarget) {
      const boundary = edge === 'end' ? range.outFrame : range.inFrame;
      this._seekFrame(boundary);
      this.showError('');
      this.showNotice(`Positioned playhead at clip boundary (f${boundary}).`);
      return {split: false, positionedFrame: boundary};
    }

    this._seekFrame(splitTarget.frame);
    let res = null;
    if (typeof editor.splitAtPlayhead === 'function') {
      res = editor.splitAtPlayhead(splitTarget.frame, {boxIndex: splitTarget.boxIndex});
      if (!res && editor.followNote) {
        this.showError(editor.followNote);
        return null;
      }
    } else {
      try {
        const activeTake = editor.activeTakeCreatedFor?.(splitTarget.boxIndex) ?? null;
        const patchMap = editor.patchCreatedMapFor?.(splitTarget.boxIndex) ?? null;
        const outcome = commitWithUndoToast(editor, () => {
          const splitRes = model.splitClipAt(editor.state, splitTarget.boxIndex, splitTarget.localFrame, activeTake, patchMap);
          editor.selected = splitRes.rightIndex;
          if (editor.selectedIds) editor.selectedIds = new Set([splitRes.rightId]);
          return splitRes;
        }, {
          toast: () => `Split Clip ${splitTarget.boxIndex + 1} at f${splitTarget.frame}`,
        });
        if (!outcome.committed) {
          if (outcome.readOnly) {
            this.showError('Timeline is read-only.');
          } else {
            this.showError(editor.followNote || 'Could not commit timeline changes.');
          }
          return null;
        }
        res = outcome.result;
      } catch (error) {
        this.showError(error?.message ?? String(error));
        return null;
      }
    }

    if (res) {
      this.clearWordSelection({clearEditorRange: true});
      this.showError('');
      this.showNotice(`Split clip at word boundary (f${splitTarget.frame}).`);
    }
    return res;
  }

  exportSubtitles(format = 'srt') {
    const kind = String(format ?? 'srt').toLowerCase() === 'vtt' ? 'vtt' : 'srt';
    const conformed = this._conformed;
    const cues = conformed?.cues?.length ? conformed.cues : (conformed?.words ?? []);
    if (!cues.length) {
      this.showError('No active transcript cues to export.');
      return null;
    }
    const content = kind === 'vtt' ? formatVtt(cues) : formatSrt(cues);
    const baseName = sanitizeBaseName(
      this.editor?.host?.sequenceName?.() || this._lastValue?.source_name || 'transcript',
    );
    const filename = `${baseName}.${kind}`;
    const mimeType = kind === 'vtt' ? 'text/vtt;charset=utf-8' : 'application/x-subrip;charset=utf-8';
    const payload = {format: kind, filename, mimeType, content, cueCount: cues.length};
    this.lastExport = payload;

    if (this._onDownload) {
      this._onDownload(payload);
    } else if (typeof Blob !== 'undefined' && typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function') {
      const blob = new Blob([content], {type: mimeType});
      const url = URL.createObjectURL(blob);
      const link = Object.assign(document.createElement('a'), {href: url, download: filename});
      (document.body ?? this.root).append(link);
      link.click();
      link.remove();
      const timer = setTimeout(() => URL.revokeObjectURL?.(url), 1000);
      timer.unref?.();
    }
    this.showError('');
    this.showNotice(`Exported ${cues.length} ${cues.length === 1 ? 'cue' : 'cues'} as ${filename}.`);
    emitCustomEvent(this.root, 'h3c-transcript-exported', payload);
    return payload;
  }

  syncPlayhead(frame = this.editor?.playheadFrame) {
    const hasFrame = Number.isFinite(frame);
    const isInt = hasFrame && Number.isInteger(frame);
    const sec = hasFrame ? frame / model.FPS : -1;

    for (const entry of this._wordButtons) {
      const {el: wordEl, word} = entry;
      if (!hasFrame) {
        wordEl.classList.remove('is-karaoke-active', 'is-karaoke-past');
        continue;
      }
      const active = isInt
        ? frame >= word.inFrame && frame < word.outFrame
        : (sec >= word.timelineStartSec - 1e-4 && sec < word.timelineEndSec + 1e-4)
          || (frame >= word.inFrame && frame < word.outFrame);
      const past = !active && (isInt ? word.outFrame <= frame : word.timelineEndSec <= sec);
      wordEl.classList.toggle('is-karaoke-active', active);
      wordEl.classList.toggle('is-karaoke-past', past);
    }

    for (const clipEntry of this._clipNodes) {
      const {el: clipEl, clip} = clipEntry;
      const activeClip = hasFrame
        && frame >= clip.timelineStartFrame
        && frame < clip.timelineEndFrame;
      clipEl.classList.toggle('is-active-clip', activeClip);
      clipEl.classList.toggle('is-selected-clip', this.editor?.selected === clip.boxIndex);
    }
  }

  _applySearchAndSelection() {
    if (this.actionsFieldset) this.actionsFieldset.disabled = this._isReadOnlyForRender();
    const conformed = this._conformed;
    const words = conformed?.words ?? [];
    const queryTrim = this.query.trim();
    const hasQuery = queryTrim.length > 0;
    const matched = hasQuery ? findMatchingWordIndices(words, queryTrim) : new Set();

    if (hasQuery) {
      setText(
        this.searchCountEl,
        matched.size === 0 ? 'No matches' : `${matched.size} ${matched.size === 1 ? 'match' : 'matches'}`,
      );
      this.searchCountEl.hidden = false;
    } else {
      setText(this.searchCountEl, '');
      this.searchCountEl.hidden = true;
    }

    const hasSel = Number.isInteger(this._selectionStart) && Number.isInteger(this._selectionEnd) && words.length > 0;
    const selLo = hasSel ? Math.min(this._selectionStart, this._selectionEnd) : -1;
    const selHi = hasSel ? Math.max(this._selectionStart, this._selectionEnd) : -1;

    for (const entry of this._wordButtons) {
      const {el: wordEl, word} = entry;
      const isMatch = hasQuery && matched.has(word.index);
      const isSel = hasSel && word.index >= selLo && word.index <= selHi;
      wordEl.classList.toggle('is-match', isMatch);
      wordEl.classList.toggle('is-selected', isSel);
      wordEl.setAttribute('aria-pressed', String(isSel));
    }

    let visibleClipCount = 0;
    for (const clipEntry of this._clipNodes) {
      const {el: clipEl, matchBadgeEl, clip} = clipEntry;
      const headerMatch = hasQuery && `clip ${clip.clipNumber}`.includes(queryTrim.toLowerCase());
      const wordMatches = hasQuery
        ? clip.words.reduce((acc, w) => acc + (matched.has(w.index) ? 1 : 0), 0)
        : 0;
      if (hasQuery && wordMatches > 0) {
        setText(matchBadgeEl, `${wordMatches} ${wordMatches === 1 ? 'match' : 'matches'}`);
        matchBadgeEl.hidden = false;
      } else {
        matchBadgeEl.hidden = true;
      }
      const showClip = !hasQuery || wordMatches > 0 || headerMatch;
      clipEl.hidden = !showClip;
      if (showClip) visibleClipCount += 1;
    }

    if (this._searchEmptyEl) {
      this._searchEmptyEl.hidden = !(hasQuery && visibleClipCount === 0 && matched.size === 0);
      if (!this._searchEmptyEl.hidden) {
        setText(this._searchEmptyEl, `No transcript matches for “${queryTrim}”.`);
      }
    }

    const range = this.selectedFrameRange();
    if (range) {
      const phrase = range.words.map((w) => w.text).join(' ');
      const clipLabel = range.boxIndex != null
        ? (range.endBoxIndex != null && range.endBoxIndex !== range.boxIndex
          ? `Clips ${range.boxIndex + 1}–${range.endBoxIndex + 1}`
          : `Clip ${range.boxIndex + 1}`)
        : 'Bridge';
      setText(this.selQuoteEl, `“${phrase}”`);
      setText(
        this.selRangeEl,
        `${clipLabel} · f${range.inFrame}–f${range.outFrame} · ${range.outputStartSec.toFixed(2)}s–${range.outputEndSec.toFixed(2)}s`,
      );
      this.actionBarEl.hidden = false;
    } else {
      this.actionBarEl.hidden = true;
    }
  }

  _bindWordEvents(wordEl, wordIndex) {
    wordEl.addEventListener('pointerdown', (event) => {
      if (event.button !== undefined && event.button !== 0) return;
      if (event.shiftKey) return;
      this._dragStartIndex = wordIndex;
      this._dragMoved = false;
    });

    const onSweep = () => {
      if (this._dragStartIndex === null || this._dragStartIndex === wordIndex) return;
      this._dragMoved = true;
      this._suppressClickIndex = wordIndex;
      this.selectWordRange(this._dragStartIndex, wordIndex);
    };
    wordEl.addEventListener('pointerenter', onSweep);
    wordEl.addEventListener('pointermove', onSweep);

    wordEl.addEventListener('pointerup', () => {
      if (this._dragMoved) {
        this._suppressClickIndex = wordIndex;
      }
      this._dragStartIndex = null;
    });

    wordEl.addEventListener('click', (event) => {
      event.preventDefault();
      if (this._suppressClickIndex === wordIndex || this._dragMoved) {
        this._suppressClickIndex = null;
        this._dragMoved = false;
        return;
      }
      if (event.shiftKey) {
        const anchor = Number.isInteger(this._anchorWordIndex) ? this._anchorWordIndex : wordIndex;
        this.selectWordRange(anchor, wordIndex);
        return;
      }
      if (this._selectionStart !== null) {
        this.clearWordSelection({clearEditorRange: false});
      }
      this.seekToWord(wordIndex);
    });

    wordEl.addEventListener('dblclick', (event) => {
      event.preventDefault();
      this.selectWordRange(wordIndex, wordIndex);
    });
  }

  render(value = null, audioClips = this._getClips()) {
    const state = this.editor?.state;
    this._lastValue = value;
    if (this.actionsFieldset) this.actionsFieldset.disabled = this._isReadOnlyForRender();

    if (!value) {
      this._conformed = null;
      this._renderSig = null;
      this.showError('');
      this.showNotice('');
      setText(this.metaEl, '');
      this.toolbarEl.hidden = true;
      this.directionEl.hidden = true;
      this.searchBarEl.hidden = true;
      this.actionBarEl.hidden = true;
      this.streamEl.replaceChildren();
      this.gestureHintEl.hidden = true;
      return;
    }

    try {
      validateTimedText(value);
    } catch (error) {
      this._conformed = null;
      this._renderSig = null;
      this.toolbarEl.hidden = true;
      this.directionEl.hidden = true;
      this.searchBarEl.hidden = true;
      this.actionBarEl.hidden = true;
      this.streamEl.replaceChildren();
      this.gestureHintEl.hidden = true;
      this.showError(error?.message ?? String(error));
      return;
    }

    const clock = textClock(value, audioClips);
    if (!clock.resolved) {
      this._conformed = null;
      this._renderSig = null;
      this.toolbarEl.hidden = false;
      this.exportSrtBtn.disabled = true;
      this.exportVttBtn.disabled = true;
      this.directionEl.hidden = true;
      this.searchBarEl.hidden = true;
      this.actionBarEl.hidden = true;
      this.streamEl.replaceChildren();
      this.gestureHintEl.hidden = true;
      setText(this.metaEl, `@${value.audio_slot} lane is missing. Select a lane or turn sync off.`);
      return;
    }

    if (!value.enabled) {
      this._conformed = null;
      this._renderSig = null;
      this.toolbarEl.hidden = false;
      this.exportSrtBtn.disabled = true;
      this.exportVttBtn.disabled = true;
      this.directionEl.hidden = true;
      this.searchBarEl.hidden = true;
      this.actionBarEl.hidden = true;
      this.streamEl.replaceChildren();
      this.gestureHintEl.hidden = true;
      setText(this.metaEl, 'Timed text is disabled.');
      return;
    }

    const sig = JSON.stringify([
      value,
      audioClips,
      (state?.boxes ?? []).map((b) => [
        b.id, b.frames, b.exact, b.cut, b.trim_in, b.trim_out,
        b.track, b.start, b.source_box, b.freeze, b.loop_to_start,
        b.speed, b.reverse, b.disabled,
      ]),
      state?.bridges ?? [],
      state?.tracks ?? null,
      state?.overlap_switches ?? null,
    ]);

    if (this._renderSig !== sig) {
      this._renderSig = sig;
      this.showError('');
      const conformed = conformTimedText(state, value);
      this._conformed = conformed;

      if (
        this._selectionStart !== null
        && (this._selectionStart >= conformed.words.length || this._selectionEnd >= conformed.words.length)
      ) {
        this._selectionStart = null;
        this._selectionEnd = null;
      }

      const clockDesc = clock.box_windows
        ? 'Audio follows boxes'
        : `Movie ${clock.start} s · source ${clock.source_start}–${Number((clock.source_start + clock.duration).toFixed(3))} s`;
      const cueCount = conformed.cues.length || conformed.words.length;
      setText(
        this.metaEl,
        `${clockDesc} · ${conformed.clips.length} ${conformed.clips.length === 1 ? 'clip' : 'clips'} · ${cueCount} ${cueCount === 1 ? 'cue' : 'cues'}`,
      );
      this.toolbarEl.hidden = false;
      const canExport = cueCount > 0;
      this.exportSrtBtn.disabled = !canExport;
      this.exportVttBtn.disabled = !canExport;

      if (value.direction) {
        setText(this.directionEl, `Direction: ${value.direction}`);
        this.directionEl.hidden = false;
      } else {
        this.directionEl.hidden = true;
      }

      this._rebuildStream(conformed);
      this.searchBarEl.hidden = conformed.words.length === 0 && conformed.clips.length === 0;
      this.gestureHintEl.hidden = conformed.words.length === 0;
    }

    this._applySearchAndSelection();
    this.syncPlayhead();
  }

  _rebuildStream(conformed) {
    this._wordButtons = [];
    this._clipNodes = [];
    this.streamEl.replaceChildren();

    if (!conformed.clips.length) {
      this.streamEl.append(el('p', 'h3ctp-empty', 'Add video clips to map timed text onto the sequence.'));
      return;
    }

    const bridgesByBefore = new Map();
    for (const br of conformed.bridges) {
      const list = bridgesByBefore.get(br.before) ?? [];
      list.push(br);
      bridgesByBefore.set(br.before, list);
    }
    const bridgeWordsBySeam = new Map();
    for (const w of conformed.words) {
      if (w.boxIndex == null) {
        const list = bridgeWordsBySeam.get(w.inFrame) ?? [];
        list.push(w);
        bridgeWordsBySeam.set(w.inFrame, list);
      }
    }

    for (const clip of conformed.clips) {
      const incomingBridges = bridgesByBefore.get(clip.boxId) ?? [];
      for (const br of incomingBridges) {
        const brDiv = el('div', 'h3ctp-bridge');
        brDiv.append(
          el(
            'span',
            'h3ctp-bridge-label',
            `Bridge before Clip ${clip.clipNumber} · +${(br.frames / model.FPS).toFixed(2)}s (${br.frames}f ${br.mode})`,
          ),
        );
        const bWords = bridgeWordsBySeam.get(br.seamFrame) ?? [];
        if (bWords.length) {
          const wrap = el('div', 'h3ctp-words');
          for (const w of bWords) wrap.append(this._createWordButton(w));
          brDiv.append(wrap);
          bridgeWordsBySeam.delete(br.seamFrame);
        }
        this.streamEl.append(brDiv);
      }

      const clipEl = el('div', 'h3ctp-clip');
      clipEl.dataset.boxId = clip.boxId;
      clipEl.dataset.boxIndex = String(clip.boxIndex);

      const headEl = el('div', 'h3ctp-clip-head');
      const jumpBtn = btn(
        `Clip ${clip.clipNumber}`,
        `Seek playhead to Clip ${clip.clipNumber} start (f${clip.timelineStartFrame})`,
        () => this._seekFrame(clip.timelineStartFrame),
        'h3ctp-clip-jump',
      );
      jumpBtn.setAttribute('aria-label', `Seek to Clip ${clip.clipNumber}`);
      const timeEl = el(
        'span',
        'h3ctp-clip-time',
        `${formatShortSec(clip.outputStartSec)}–${formatShortSec(clip.outputEndSec)}`,
      );
      headEl.append(jumpBtn, timeEl);

      if (clip.trimIn > 0 || clip.trimOut < clip.renderedFrames) {
        headEl.append(el('span', 'h3ctp-badge h3ctp-badge-trim', 'Trimmed'));
      }
      const matchBadgeEl = el('span', 'h3ctp-badge h3ctp-badge-match');
      matchBadgeEl.hidden = true;
      headEl.append(matchBadgeEl);
      clipEl.append(headEl);

      if (clip.words.length) {
        const wordsWrap = el('div', 'h3ctp-words');
        for (const w of clip.words) {
          wordsWrap.append(this._createWordButton(w));
        }
        clipEl.append(wordsWrap);
      } else {
        clipEl.append(el('p', 'h3ctp-empty', 'No active phrases in this clip.'));
      }

      this._clipNodes.push({el: clipEl, matchBadgeEl, clip});
      this.streamEl.append(clipEl);
    }

    this._searchEmptyEl = el('p', 'h3ctp-empty');
    this._searchEmptyEl.hidden = true;
    this.streamEl.append(this._searchEmptyEl);
  }

  _createWordButton(word) {
    const wordEl = el('button', 'h3ctp-word', word.text);
    wordEl.type = 'button';
    wordEl.dataset.wordIndex = String(word.index);
    if (word.boxId) wordEl.dataset.boxId = word.boxId;
    wordEl.dataset.inFrame = String(word.inFrame);
    wordEl.dataset.outFrame = String(word.outFrame);
    wordEl.setAttribute('aria-pressed', 'false');
    wordEl.title = `${word.text} · ${word.outputStartSec.toFixed(2)}s–${word.outputEndSec.toFixed(2)}s (f${word.inFrame}–f${word.outFrame})`;
    this._bindWordEvents(wordEl, word.index);
    this._wordButtons.push({el: wordEl, word});
    return wordEl;
  }
}
