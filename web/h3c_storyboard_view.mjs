// Top-level Storyboard view mode for H3 Continuity Studio.
// Renders a responsive multi-column grid of shot cards grouped by scene chapters,
// reusing buildContinuitySheetModel for thumbnails, timecodes, cast, and health,
// while supporting drag-and-drop & keyboard reordering, inline prompt/join editing,
// Add/Duplicate/Delete actions, inline <video> preview, and Studio Inspector sync.
// Zero-dependency ES module safe in browsers and Node fake_dom tests.

import * as model from './h3c_timeline_model.mjs?v=a8d94bf08c82';
import * as tracks from './h3c_tracks.mjs?v=b260649e5924';
import * as videoLayers from './h3c_layers.mjs?v=a8d94bf08c82';
import {
  buildContinuitySheetModel,
  sanitizeReportImageSrc,
} from './h3c_continuity_sheet.mjs?v=1338fbbe12d1';
import {
  applyVideoPitchPreserve,
  clampPlaybackRate,
  createReverseVideoStepper,
} from './h3c_partial_video.mjs?v=5811a77080bc';
import { openConfirmDialog } from './h3c_confirm_dialog.mjs?v=5497b187c813';
import { PROMPT_MODE_LABELS } from './h3c_copy.mjs?v=9c6375399648';
import { canGenerativeExtend } from './h3c_generative_extend.mjs?v=b25e54dd8982';
import { formatExtendButtonTooltip, formatPendingExtendBadge } from './h3c_extend_dialog.mjs?v=bc71f383f44d';
import { decorateIcon, icon } from './h3c_icons.mjs?v=614983894ecd';
import { ensureThemeStyle } from './h3c_theme.mjs?v=51de5e61ad5a';

export const STYLE_ID = 'h3c-storyboard-view-style';

const FILTER_OPTIONS = [
  ['all', 'All'],
  ['flagged', 'Flagged'],
  ['unrendered', 'Unrendered'],
];

const JOIN_OPTIONS = [
  ['continue', 'Continue'],
  ['cut', 'Cut'],
  ['new_scene', 'New Scene'],
];

const CSS = `
.h3csb-root {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  background: var(--h3c-bg, #14171f);
  color: var(--h3b-text, #dfe3ea);
  font-family: inherit;
  overflow: hidden;
}
.h3csb-header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 14px;
  padding: 10px 16px;
  border-bottom: 1px solid var(--h3b-line, #3a414d);
  background: #181c25;
  flex: 0 0 auto;
}
.h3csb-header-left {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
  min-width: 0;
}
.h3csb-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: #eef2f8;
  letter-spacing: 0.01em;
}
.h3csb-summary {
  font-size: 12px;
  color: var(--h3b-muted, #aab1bd);
}
.h3csb-header-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.h3csb-filters {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 2px;
  border-radius: 6px;
  background: #12151c;
  border: 1px solid #2c313c;
}
.h3csb-filter-btn {
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--h3b-muted, #aab1bd);
  font-size: 12px;
  font-weight: 500;
  padding: 4px 10px;
  min-height: 26px;
  cursor: pointer;
}
.h3csb-filter-btn:hover {
  color: #eef2f8;
  background: rgba(255, 255, 255, 0.06);
}
.h3csb-filter-btn[aria-pressed="true"] {
  background: var(--h3b-pressed, #2a3a55);
  color: #e3edff;
}
.h3csb-lock-banner {
  padding: 8px 16px;
  font-size: 12px;
  color: #ffd9a8;
  background: rgba(160, 102, 24, 0.22);
  border-bottom: 1px solid rgba(235, 168, 72, 0.35);
  flex: 0 0 auto;
}
.h3csb-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 22px;
}
.h3csb-empty {
  margin: 40px auto;
  max-width: 440px;
  text-align: center;
  padding: 24px 20px;
  border-radius: 10px;
  border: 1px dashed var(--h3b-line, #3a414d);
  background: rgba(255, 255, 255, 0.02);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
}
.h3csb-empty-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: #eef2f8;
}
.h3csb-empty-text {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--h3b-muted, #aab1bd);
}
.h3csb-scene {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.h3csb-scene-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding-bottom: 6px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}
.h3csb-scene-title {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  color: #d6e5ff;
  letter-spacing: 0.02em;
}
.h3csb-scene-meta {
  font-size: 11px;
  color: var(--h3b-muted, #aab1bd);
  font-variant-numeric: tabular-nums;
}
.h3csb-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 14px;
  align-items: stretch;
}
.h3csb-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 10px;
  border-radius: 9px;
  background: #1b202b;
  border: 1px solid #303746;
  transition: border-color 0.14s ease, box-shadow 0.14s ease, opacity 0.14s ease;
  min-width: 0;
  position: relative;
}
.h3csb-card:hover {
  border-color: #4b566c;
}
.h3csb-card.is-selected {
  border-color: var(--h3c-state-active-border, #5b84c9);
  box-shadow: 0 0 0 1px var(--h3c-state-active-border, #5b84c9), 0 4px 18px rgba(15, 25, 45, 0.45);
  background: #1f2635;
}
.h3csb-card.is-flagged:not(.is-selected) {
  border-color: rgba(232, 134, 88, 0.6);
}
.h3csb-card.is-dragging {
  opacity: 0.45;
}
.h3csb-card.is-drop-target {
  outline: 2px dashed #8fbcff;
  outline-offset: 2px;
}
.h3csb-card-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 4px;
  flex-wrap: nowrap;
}
.h3csb-card-id {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: nowrap;
  min-width: 0;
  overflow: hidden;
}
.h3csb-clip-num {
  font-size: 12.5px;
  font-weight: 700;
  color: #f0f4fa;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.h3csb-timecode {
  font-size: 10.5px;
  color: var(--h3b-muted, #aab1bd);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.h3csb-badge {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 999px;
  font-size: 10.5px;
  font-weight: 600;
  line-height: 1.35;
  white-space: nowrap;
  flex-shrink: 0;
}
.h3csb-badge-ok {
  background: rgba(54, 158, 98, 0.2);
  color: #9be2b8;
  border: 1px solid rgba(54, 158, 98, 0.4);
}
.h3csb-badge-warn {
  background: rgba(196, 146, 52, 0.2);
  color: #f2cf83;
  border: 1px solid rgba(196, 146, 52, 0.4);
}
.h3csb-badge-danger {
  background: rgba(214, 82, 82, 0.22);
  color: #ffb4b4;
  border: 1px solid rgba(214, 82, 82, 0.45);
}
.h3csb-badge-join {
  background: rgba(74, 118, 196, 0.2);
  color: #bfd7ff;
  border: 1px solid rgba(91, 132, 201, 0.45);
}
.h3csb-badge-structured {
  background: rgba(124, 96, 204, 0.24);
  color: #d7c9ff;
  border: 1px solid rgba(154, 128, 224, 0.45);
}
.h3csb-card-badges {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
  flex-wrap: nowrap;
}
.h3csb-badge-extend {
  background: rgba(196, 146, 52, 0.22);
  color: #ffd089;
  border: 1px solid rgba(240, 185, 95, 0.48);
  font-variant-numeric: tabular-nums;
}
.h3csb-card-top button.h3csb-badge-extend {
  margin: 0;
  padding: 1px 6px;
  font-family: inherit;
  font-size: 10.5px;
  line-height: 1.35;
  min-height: 0;
  cursor: pointer;
}
.h3csb-card-top button.h3csb-badge-extend:hover {
  background: rgba(196, 146, 52, 0.36);
  border-color: #ffb95f;
  color: #ffebd0;
}
.h3csb-card-top button.h3csb-badge-extend:focus-visible {
  outline: 2px solid #8fbcff;
  outline-offset: 1px;
}
.h3csb-extend-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: max(26px, var(--h3c-target-min, 24px));
  padding: 2px 8px;
  border-radius: 5px;
  border: 1px solid #3a414d;
  background: #1b2230;
  color: #dfe3ea;
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}
.h3csb-extend-btn svg {
  width: 13px;
  height: 13px;
  flex-shrink: 0;
  pointer-events: none;
}
.h3csb-extend-btn:hover:not(:disabled) {
  background: #253047;
  border-color: #5b84c9;
  color: #f0f4fa;
}
.h3csb-extend-btn:disabled {
  opacity: 0.42;
  cursor: default;
}
.h3csb-extend-btn:focus-visible {
  outline: 2px solid #8fbcff;
  outline-offset: 1px;
}
.h3csb-card-controls {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  flex-wrap: wrap;
}
.h3csb-join-select {
  background: #141821;
  color: #dfe3ea;
  border: 1px solid #3a414d;
  border-radius: 5px;
  padding: 2px 6px;
  font-size: 12px;
  min-height: 26px;
  max-width: 128px;
}
.h3csb-join-select:disabled {
  opacity: 0.5;
  cursor: default;
}
.h3csb-action-group {
  display: inline-flex;
  align-items: center;
  gap: 3px;
}
.h3csb-icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 26px;
  min-height: 26px;
  padding: 3px 6px;
  border-radius: 5px;
  border: 1px solid #343b49;
  background: #222733;
  color: #cfd6e2;
  font-size: 11px;
  font-weight: 500;
  cursor: pointer;
}
.h3csb-icon-btn:hover:not(:disabled) {
  background: #2c3344;
  border-color: #505c72;
  color: #fff;
}
.h3csb-icon-btn:focus-visible {
  outline: 2px solid #8fbcff;
  outline-offset: 1px;
}
.h3csb-icon-btn:disabled {
  opacity: 0.4;
  cursor: default;
}
.h3csb-icon-btn.is-danger:hover:not(:disabled) {
  background: rgba(186, 56, 56, 0.28);
  border-color: rgba(232, 102, 102, 0.65);
  color: #ffd4d4;
}
.h3csb-stage {
  position: relative;
  border-radius: 7px;
  overflow: hidden;
  background: #10131a;
  border: 1px solid #282e3b;
}
.h3csb-frames {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 2px;
  background: #0d1016;
}
.h3csb-thumb {
  position: relative;
  aspect-ratio: 16 / 9;
  background: #141821;
  overflow: hidden;
  display: flex;
  align-items: center;
  justify-content: center;
}
.h3csb-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}
.h3csb-thumb-label {
  position: absolute;
  left: 4px;
  bottom: 4px;
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 10px;
  font-weight: 600;
  background: rgba(12, 15, 22, 0.78);
  color: #d6dde8;
  pointer-events: none;
}
.h3csb-thumb-fallback {
  padding: 6px;
  font-size: 11px;
  color: #8892a4;
  text-align: center;
  line-height: 1.3;
}
.h3csb-play-btn {
  position: absolute;
  right: 6px;
  top: 6px;
  z-index: 3;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  min-width: 28px;
  min-height: 28px;
  padding: 3px 8px;
  border-radius: 999px;
  border: 1px solid rgba(255, 255, 255, 0.22);
  background: rgba(14, 18, 28, 0.84);
  color: #f0f4fa;
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}
.h3csb-play-btn:hover {
  background: rgba(45, 86, 156, 0.92);
  border-color: #8fbcff;
}
.h3csb-card.is-playing .h3csb-play-btn {
  background: rgba(61, 107, 184, 0.95);
  border-color: #a9caff;
}
.h3csb-inline-video {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: cover;
  background: #000;
  z-index: 2;
}
.h3csb-cast-row {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  min-height: 20px;
}
.h3csb-cast-pill {
  display: inline-flex;
  align-items: center;
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11px;
  background: rgba(108, 138, 196, 0.16);
  color: #c8daf8;
  border: 1px solid rgba(108, 138, 196, 0.34);
}
.h3csb-cast-pill.is-place {
  background: rgba(84, 168, 146, 0.16);
  color: #b7eadc;
  border-color: rgba(84, 168, 146, 0.36);
}
.h3csb-prompt-wrap {
  display: flex;
  flex-direction: column;
  gap: 6px;
  flex: 1 1 auto;
}
.h3csb-prompt-input {
  width: 100%;
  box-sizing: border-box;
  min-height: 62px;
  resize: vertical;
  padding: 6px 8px;
  border-radius: 6px;
  border: 1px solid #323947;
  background: #141821;
  color: #e6ebf2;
  font-family: inherit;
  font-size: 12px;
  line-height: 1.45;
}
.h3csb-prompt-input:focus {
  outline: 2px solid #8fbcff;
  outline-offset: 0;
  border-color: #5b84c9;
}
.h3csb-prompt-input:disabled {
  opacity: 0.6;
  cursor: default;
}
.h3csb-structured-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 7px 8px;
  border-radius: 6px;
  background: rgba(124, 96, 204, 0.08);
  border: 1px solid rgba(154, 128, 224, 0.32);
}
.h3csb-structured-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  flex-wrap: wrap;
}
.h3csb-structured-summary {
  margin: 0;
  font-size: 12px;
  line-height: 1.4;
  color: #d2d8e4;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.h3csb-structured-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.h3csb-warnings {
  margin: 0;
  padding: 4px 8px;
  border-radius: 5px;
  background: rgba(214, 82, 82, 0.14);
  border: 1px solid rgba(214, 82, 82, 0.3);
  font-size: 11px;
  color: #ffc2c2;
  line-height: 1.35;
}
`;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = String(text);
  return node;
}

export function injectStoryboardStyle() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head) return;
  if (document.getElementById?.(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

/**
 * Resolves the playable video mediaFile object for a box (prefers stacked render if present).
 */
export function resolveCardVideoFile(editor, box) {
  if (!editor || !box) return { file: null, isStacked: false };
  const status = editor.statusOf?.(box) ?? null;
  const stackedFile = status?.stack?.file ?? null;
  if (stackedFile) return { file: stackedFile, isStacked: true };
  const videoFile = status?.video?.file ?? null;
  return { file: videoFile, isStacked: false };
}

/**
 * Returns true if the editor is currently locked against mutations (read-only or unapplied drafts).
 */
export function isEditorMutationLocked(editor) {
  if (!editor) return true;
  if (Array.isArray(editor.readOnly) && editor.readOnly.length > 0) return true;
  if (editor.promptDraftsReady?.() === false) return true;
  return false;
}

/**
 * Reorders a single shot from `fromIndex` to `toIndex` via TimelineEditor.move,
 * preserving single-selection focus, stack-to-Cut safety, marker reconciliation, and undo steps.
 */
export function reorderShotInEditor(editor, fromIndex, toIndex) {
  if (!editor || isEditorMutationLocked(editor)) return false;
  const boxes = editor.state?.boxes ?? [];
  if (
    !Number.isInteger(fromIndex)
    || !Number.isInteger(toIndex)
    || fromIndex < 0
    || toIndex < 0
    || fromIndex >= boxes.length
    || toIndex >= boxes.length
    || fromIndex === toIndex
  ) {
    return false;
  }
  const box = boxes[fromIndex];
  if (!box) return false;
  editor.select(fromIndex);
  editor.selectedIds = new Set([box.id]);
  editor.selectionAnchor = fromIndex;
  const delta = toIndex - fromIndex;
  if (tracks.enabled(editor.state)) {
    const step = delta < 0 ? -1 : 1;
    const steps = Math.abs(delta);
    for (let i = 0; i < steps; i += 1) {
      editor.move(step);
    }
    return true;
  }
  editor.move(delta);
  return true;
}

/**
 * Updates a clip's join mode (`continue`, `cut`, `new_scene`, or `transition`)
 * with undo steps, downstream outdated marking, and TimelineEditor.commit().
 */
export function setShotJoinMode(editor, index, nextKind) {
  if (!editor || isEditorMutationLocked(editor)) return false;
  const boxes = editor.state?.boxes ?? [];
  const box = boxes[index];
  if (!box) return false;
  const kind = model.JOINS.includes(nextKind) ? nextKind : 'continue';
  const prevKind = model.joinKind(box);
  if (kind === prevKind) return false;
  if (kind === 'continue' && index > 0 && videoLayers.continueAfterStack(editor.state, index - 1)) {
    return false;
  }
  const context = editor.host?.context?.() ?? 39;
  const note = box.join?.note ?? '';
  editor.select(index);
  editor.host?.undoStep?.();
  model.setJoin(editor.state, index, kind, note, context);
  model.markDownstreamOutdated(editor.state, box.id);
  editor.commit();
  editor.host?.undoStep?.();
  return true;
}

export class StoryboardView {
  constructor({ studio = null, editor = null, confirmFlatten = null } = {}) {
    this.studio = studio;
    this._directEditor = editor;
    this._confirmFlatten = confirmFlatten;
    this.active = false;
    this.filter = 'all';
    this._dragFromIndex = null;
    this._inlineVideoEl = null;
    this._inlineReverseStepper = null;
    this._playingBoxId = null;
    this._playingCardEl = null;
    this._playingPlayBtn = null;
    this._playingByHover = false;
    this._hoverTimer = null;
    this._editingPromptBoxId = null;

    injectStoryboardStyle();
    this.root = el('div', 'h3csb-root');
    this.root.dataset.h3cSurface = 'storyboard';

    this.headerEl = el('div', 'h3csb-header');
    const headLeft = el('div', 'h3csb-header-left');
    this.titleEl = el('h2', 'h3csb-title', 'Storyboard');
    this.titleEl.tabIndex = -1;
    this.summaryEl = el('span', 'h3csb-summary', '0 clips');
    headLeft.append(this.titleEl, this.summaryEl);

    const headRight = el('div', 'h3csb-header-right');
    this.filterGroup = el('div', 'h3csb-filters');
    this.filterGroup.setAttribute('role', 'group');
    this.filterGroup.setAttribute('aria-label', 'Filter storyboard shots');
    this.filterButtons = {};
    for (const [key, label] of FILTER_OPTIONS) {
      const btn = el('button', 'h3csb-filter-btn', label);
      btn.type = 'button';
      btn.dataset.filter = key;
      btn.setAttribute('aria-pressed', String(key === this.filter));
      btn.addEventListener('click', () => this.setFilter(key));
      this.filterButtons[key] = btn;
      this.filterGroup.append(btn);
    }

    this.addClipBtn = el('button', 'h3ct-button h3ct-primary h3csb-add-clip-btn', '+ Add Clip');
    this.addClipBtn.type = 'button';
    this.addClipBtn.title = 'Add a new clip to the end of the sequence';
    this.addClipBtn.addEventListener('click', () => this.addClipAtEnd());

    headRight.append(this.filterGroup, this.addClipBtn);
    this.headerEl.append(headLeft, headRight);

    this.lockBannerEl = el('div', 'h3csb-lock-banner');
    this.lockBannerEl.setAttribute('role', 'status');
    this.lockBannerEl.hidden = true;

    this.bodyEl = el('div', 'h3csb-body');
    this.bodyEl.setAttribute('aria-label', 'Storyboard shot grid');

    this.root.append(this.headerEl, this.lockBannerEl, this.bodyEl);
  }

  get editor() {
    return this.studio?.host?.editor ?? this._directEditor ?? null;
  }

  setActive(on, { render = true } = {}) {
    const next = Boolean(on);
    if (!next) {
      this.stopInlineVideo();
      this._editingPromptBoxId = null;
    }
    this.active = next;
    if (next && render) {
      this.render();
    }
  }

  setFilter(filter) {
    const next = FILTER_OPTIONS.some(([k]) => k === filter) ? filter : 'all';
    if (this.filter === next) return;
    this.filter = next;
    for (const [key, btn] of Object.entries(this.filterButtons)) {
      btn.setAttribute('aria-pressed', String(key === next));
    }
    this.render();
  }

  stopInlineVideo() {
    if (this._hoverTimer) {
      clearTimeout(this._hoverTimer);
      this._hoverTimer = null;
    }
    if (this._inlineReverseStepper) {
      try { this._inlineReverseStepper.stop?.(); } catch { /* ignore */ }
      this._inlineReverseStepper = null;
    }
    if (this._inlineVideoEl) {
      try { this._inlineVideoEl.pause?.(); } catch { /* ignore */ }
      try { this._inlineVideoEl.removeAttribute?.('src'); } catch { /* ignore */ }
      try { this._inlineVideoEl.load?.(); } catch { /* ignore */ }
      try { this._inlineVideoEl.remove?.(); } catch { /* ignore */ }
      this._inlineVideoEl = null;
    }
    if (this._playingCardEl) {
      this._playingCardEl.classList.remove('is-playing');
      this._playingCardEl = null;
    }
    if (this._playingPlayBtn) {
      this._updatePlayBtnLabel(this._playingPlayBtn, false);
      this._playingPlayBtn = null;
    }
    this._playingBoxId = null;
    this._playingByHover = false;
  }

  _updatePlayBtnLabel(btn, playing) {
    if (!btn) return;
    const clipNum = btn.dataset.clipNumber || '';
    const label = playing ? `Stop Clip ${clipNum} preview` : `Play Clip ${clipNum} preview`;
    btn.setAttribute('aria-label', label);
    btn.setAttribute('aria-pressed', String(playing));
    btn.title = label;
    btn.replaceChildren(icon(playing ? 'stop' : 'play'), el('span', '', playing ? 'Stop' : 'Play'));
  }

  playCardVideo(clip, cardEl, stageEl, playBtn, { viaHover = false } = {}) {
    const editor = this.editor;
    if (!editor || !clip || !stageEl) return false;
    const box = editor.state?.boxes?.[clip.index];
    if (!box) return false;

    if (this._playingBoxId === box.id) {
      if (viaHover) return true;
      this.stopInlineVideo();
      return false;
    }

    this.stopInlineVideo();
    const { file: videoFile, isStacked } = resolveCardVideoFile(editor, box);
    if (!videoFile || typeof editor.host?.viewUrl !== 'function') return false;

    const renderedTotal = model.renderedFrames(editor.state, clip.index);
    const trimIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const trimOut = Number.isInteger(box.trim_out) && box.trim_out < renderedTotal ? box.trim_out : renderedTotal;
    const clipSpd = isStacked ? 1 : model.clipSpeed(box);
    const isReversed = isStacked ? false : model.clipReverse(box);
    const pitchPreserve = (isStacked || box.freeze) ? true : model.clipAudioPitchPreserve(box);
    const visibleCount = Math.max(1, model.visibleFrames(editor.state, clip.index));
    const trimInSec = isStacked ? 0 : trimIn / model.FPS;
    const trimOutSec = isStacked ? visibleCount / model.FPS : trimOut / model.FPS;
    const isTrimmed = !isStacked && (trimIn > 0 || trimOut < renderedTotal);

    const vid = el('video', 'h3csb-inline-video');
    vid.src = editor.host.viewUrl(videoFile);
    vid.autoplay = !isReversed;
    vid.loop = !isTrimmed && !isReversed;
    vid.playsInline = true;
    vid.preload = 'auto';
    vid.muted = viaHover;
    vid._h3cClipSpeed = clipSpd;
    if (isStacked) vid.dataset.stacked = '1';
    const rate = clampPlaybackRate(clipSpd);
    try {
      vid.defaultPlaybackRate = rate;
      vid.playbackRate = rate;
    } catch { /* ignore */ }
    applyVideoPitchPreserve(vid, pitchPreserve);

    if (isReversed) {
      const startReverse = () => {
        if (this._inlineVideoEl !== vid) return;
        this._inlineReverseStepper?.start?.(trimOutSec);
      };
      this._inlineReverseStepper = createReverseVideoStepper(vid, {
        startSec: trimInSec,
        endSec: trimOutSec,
        getRate: () => clampPlaybackRate(clipSpd),
        fps: model.FPS,
        loop: true,
        isActive: () => this._inlineVideoEl === vid && vid.isConnected !== false,
      });
      stageEl.append(vid);
      this._inlineVideoEl = vid;
      if ((vid.readyState ?? 0) >= 1 || vid.readyState === undefined) startReverse();
      else vid.addEventListener('loadedmetadata', startReverse, { once: true });
    } else {
      if (trimInSec > 0) {
        const seekStart = () => {
          try { vid.currentTime = trimInSec; } catch { /* ignore */ }
        };
        if ((vid.readyState ?? 0) >= 1) seekStart();
        else vid.addEventListener('loadedmetadata', seekStart, { once: true });
      }
      vid.addEventListener('timeupdate', () => {
        if (this._inlineVideoEl !== vid) return;
        const cur = Number(vid.currentTime) || 0;
        if (isTrimmed && cur >= trimOutSec - 0.01) {
          try { vid.currentTime = trimInSec; } catch { /* ignore */ }
          vid.play?.()?.catch?.(() => {});
        }
      });
      if (isTrimmed) {
        vid.addEventListener('ended', () => {
          if (this._inlineVideoEl !== vid) return;
          try { vid.currentTime = trimInSec; } catch { /* ignore */ }
          vid.play?.()?.catch?.(() => {});
        });
      }
      stageEl.append(vid);
      vid.play?.()?.catch?.(() => {});
      this._inlineVideoEl = vid;
    }

    this._playingBoxId = box.id;
    this._playingCardEl = cardEl;
    this._playingPlayBtn = playBtn;
    this._playingByHover = viaHover;
    cardEl?.classList?.add('is-playing');
    this._updatePlayBtnLabel(playBtn, true);
    return true;
  }

  selectClip(index, { revealInspector = false } = {}) {
    const editor = this.editor;
    if (!editor) return;
    const boxes = editor.state?.boxes ?? [];
    if (index < 0 || index >= boxes.length) return;
    const box = boxes[index];
    if (editor.selected !== index || editor.selectedIds?.size !== 1 || !editor.selectedIds.has(box.id)) {
      editor.select(index);
    }
    const startFrame = tracks.startFrame(editor.state, box.id, (_, i) => model.visibleFrames(editor.state, i));
    editor.setPlayhead?.(startFrame);
    if (this.studio) {
      this.studio.inspect({ kind: 'clip', box: box.id, reveal: revealInspector });
    }
    this._syncSelectionHighlight();
  }

  _syncSelectionHighlight() {
    const editor = this.editor;
    const selectedId = editor?.box?.()?.id ?? null;
    for (const card of this.bodyEl.querySelectorAll?.('.h3csb-card') ?? []) {
      const isSel = Boolean(selectedId && card.dataset?.boxId === selectedId);
      card.classList.toggle('is-selected', isSel);
      if (isSel) card.setAttribute('aria-current', 'true');
      else card.removeAttribute?.('aria-current');
    }
  }

  addClipAtEnd() {
    const editor = this.editor;
    if (!editor || isEditorMutationLocked(editor)) return false;
    editor.addBox();
    this.render();
    return true;
  }

  addClipAfter(index) {
    const editor = this.editor;
    if (!editor || isEditorMutationLocked(editor)) return false;
    const boxes = editor.state?.boxes ?? [];
    if (index < 0 || index >= boxes.length) return false;
    const targetBox = boxes[index];
    if (tracks.enabled(editor.state)) {
      const start = tracks.startFrame(editor.state, targetBox.id, (_, i) => model.visibleFrames(editor.state, i));
      const end = start + model.visibleFrames(editor.state, index);
      if (editor.trackEditor && targetBox.track) {
        editor.trackEditor.selectedTrack = targetBox.track;
      }
      editor.setPlayhead?.(end);
      editor.addBox();
      this.render();
      return true;
    }
    const beforeCount = boxes.length;
    editor.addBox();
    const newIndex = editor.state.boxes.length - 1;
    const desiredIndex = index + 1;
    if (editor.state.boxes.length > beforeCount && desiredIndex < newIndex) {
      editor.move(desiredIndex - newIndex);
    }
    this.render();
    return true;
  }

  duplicateClip(index) {
    const editor = this.editor;
    if (!editor || isEditorMutationLocked(editor)) return false;
    const boxes = editor.state?.boxes ?? [];
    if (index < 0 || index >= boxes.length) return false;
    editor.select(index);
    editor.selectedIds = new Set([boxes[index].id]);
    editor.selectionAnchor = index;
    editor.duplicate();
    this.render();
    return true;
  }

  deleteClip(index) {
    const editor = this.editor;
    if (!editor || isEditorMutationLocked(editor)) return false;
    const boxes = editor.state?.boxes ?? [];
    if (index < 0 || index >= boxes.length) return false;
    const boxId = boxes[index].id;
    if (this._playingBoxId === boxId) this.stopInlineVideo();
    editor.select(index);
    editor.selectedIds = new Set([boxId]);
    editor.selectionAnchor = index;
    const ok = editor.deleteSelected({ lift: false });
    if (ok && typeof ok.then === 'function') {
      return ok.then((deleted) => {
        this.render();
        return Boolean(deleted);
      });
    }
    this.render();
    return ok;
  }

  async requestFlattenPromptSpec(index, opener = null) {
    const editor = this.editor;
    if (!editor || isEditorMutationLocked(editor)) return false;
    const box = editor.state?.boxes?.[index];
    if (!box?.prompt_spec) return false;
    editor.select(index);
    let confirmed = false;
    if (typeof this._confirmFlatten === 'function') {
      confirmed = Boolean(await this._confirmFlatten({ clipNumber: index + 1, box }));
    } else {
      confirmed = await openConfirmDialog({
        title: `Flatten Clip ${index + 1} to raw text?`,
        message: `Clip ${index + 1} uses ${PROMPT_MODE_LABELS.structured}. Flattening compiles its structured sections into raw prompt text and removes structured fields.`,
        confirmLabel: 'Flatten to Raw Text',
        cancelLabel: 'Keep Structured',
        danger: false,
        fallbackFocus: opener,
      });
    }
    if (!confirmed) return false;
    if (isEditorMutationLocked(editor)) return false;
    editor.select(index);
    const ok = editor.detachPromptSpec({ skipConfirm: true });
    if (ok) this.render();
    return ok;
  }

  render() {
    const editor = this.editor;
    if (!editor) {
      this.summaryEl.textContent = '0 clips';
      this.addClipBtn.disabled = true;
      this.lockBannerEl.hidden = true;
      this.bodyEl.replaceChildren();
      return;
    }

    // Preserve active inline prompt textarea while user is actively typing in it.
    const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
    if (
      this._editingPromptBoxId
      && activeEl
      && activeEl.classList?.contains?.('h3csb-prompt-input')
      && activeEl.dataset?.boxId === this._editingPromptBoxId
      && this.bodyEl.contains?.(activeEl)
    ) {
      this._syncSelectionHighlight();
      return;
    }

    const locked = isEditorMutationLocked(editor);
    this.addClipBtn.disabled = locked;
    if (editor.readOnly?.length) {
      this.lockBannerEl.textContent = 'Timeline is read-only. Reordering, prompt edits, and card actions are disabled.';
      this.lockBannerEl.hidden = false;
    } else if (editor.promptDraftsReady?.() === false) {
      this.lockBannerEl.textContent = 'Unapplied prompt drafts or active render lock. Apply or cancel drafts before editing Storyboard cards.';
      this.lockBannerEl.hidden = false;
    } else {
      this.lockBannerEl.textContent = '';
      this.lockBannerEl.hidden = true;
    }

    const sheet = buildContinuitySheetModel(editor);
    const totalClips = sheet.totalClips;
    const totalScenes = sheet.totalScenes;
    const flaggedCount = sheet.flaggedCount;
    this.summaryEl.textContent = `${totalClips} ${totalClips === 1 ? 'clip' : 'clips'} · ${totalScenes} ${totalScenes === 1 ? 'scene' : 'scenes'} · ${sheet.totalTimecode}${flaggedCount ? ` · ${flaggedCount} flagged` : ''}`;

    // If playing box was deleted or lost its video, stop inline video cleanly.
    if (this._playingBoxId) {
      const stillExists = sheet.clips.some((c) => c.id === this._playingBoxId && c.isRendered);
      if (!stillExists) this.stopInlineVideo();
    }
    // Always detach inline video DOM cleanly before rebuilding cards.
    if (this._inlineVideoEl) {
      this.stopInlineVideo();
    }

    const filteredScenes = [];
    for (const scene of sheet.scenes) {
      const matching = scene.clips.filter((clip) => {
        if (this.filter === 'flagged') return clip.isFlagged;
        if (this.filter === 'unrendered') return !clip.isRendered;
        return true;
      });
      if (matching.length) {
        filteredScenes.push({ ...scene, clips: matching });
      }
    }

    this.bodyEl.replaceChildren();

    if (!totalClips) {
      const empty = el('div', 'h3csb-empty');
      empty.append(
        el('h3', 'h3csb-empty-title', 'No shots in this sequence yet'),
        el('p', 'h3csb-empty-text', 'Add your first clip to start planning shots visually on the Storyboard.'),
      );
      const startBtn = el('button', 'h3ct-button h3ct-primary', '+ Add Clip 1');
      startBtn.type = 'button';
      startBtn.disabled = locked;
      startBtn.addEventListener('click', () => this.addClipAtEnd());
      empty.append(startBtn);
      this.bodyEl.append(empty);
      return;
    }

    if (!filteredScenes.length) {
      const empty = el('div', 'h3csb-empty');
      empty.append(
        el('h3', 'h3csb-empty-title', 'No shots match this filter'),
        el('p', 'h3csb-empty-text', 'Switch back to All to see every shot in the sequence.'),
      );
      const resetBtn = el('button', 'h3ct-button', 'Show all shots');
      resetBtn.type = 'button';
      resetBtn.addEventListener('click', () => this.setFilter('all'));
      empty.append(resetBtn);
      this.bodyEl.append(empty);
      return;
    }

    for (const scene of filteredScenes) {
      const section = el('section', 'h3csb-scene');
      section.dataset.sceneNumber = String(scene.sceneNumber);
      const head = el('div', 'h3csb-scene-head');
      head.append(
        el('h3', 'h3csb-scene-title', scene.title),
        el('span', 'h3csb-scene-meta', `${scene.clips.length} ${scene.clips.length === 1 ? 'shot' : 'shots'} · ${scene.startTimecode} – ${scene.endTimecode}`),
      );
      const grid = el('div', 'h3csb-grid');
      for (const clip of scene.clips) {
        grid.append(this._renderCard(clip, totalClips, locked));
      }
      section.append(head, grid);
      this.bodyEl.append(section);
    }
  }

  _renderCard(clip, totalClips, locked) {
    const editor = this.editor;
    const box = editor.state.boxes[clip.index];
    const card = el(
      'article',
      `h3csb-card${clip.isSelected ? ' is-selected' : ''}${clip.isFlagged ? ' is-flagged' : ''}`,
    );
    card.dataset.boxId = clip.id;
    card.dataset.clipIndex = String(clip.index);
    card.dataset.clipNumber = String(clip.clipNumber);
    if (clip.isSelected) card.setAttribute('aria-current', 'true');
    card.draggable = !locked;

    // Selection on card click (without stealing clicks from buttons/selects/textareas)
    card.addEventListener('click', (event) => {
      const tag = String(event.target?.tagName ?? '').toUpperCase();
      if (tag === 'BUTTON' || tag === 'SELECT' || tag === 'OPTION' || tag === 'TEXTAREA' || tag === 'INPUT'
        || event.target?.closest?.('button, select, textarea, input')) {
        return;
      }
      this.selectClip(clip.index, { revealInspector: false });
    });

    // Drag-and-drop reordering
    card.addEventListener('dragstart', (event) => {
      if (locked) {
        event.preventDefault?.();
        return;
      }
      this._dragFromIndex = clip.index;
      card.classList.add('is-dragging');
      try {
        event.dataTransfer?.setData?.('text/plain', String(clip.index));
        if (event.dataTransfer) event.dataTransfer.effectAllowed = 'move';
      } catch { /* ignore */ }
    });
    card.addEventListener('dragover', (event) => {
      if (locked || this._dragFromIndex == null || this._dragFromIndex === clip.index) return;
      event.preventDefault?.();
      card.classList.add('is-drop-target');
    });
    card.addEventListener('dragleave', () => {
      card.classList.remove('is-drop-target');
    });
    card.addEventListener('drop', (event) => {
      event.preventDefault?.();
      card.classList.remove('is-drop-target');
      let fromIdx = this._dragFromIndex;
      if (fromIdx == null) {
        const raw = event.dataTransfer?.getData?.('text/plain');
        if (raw !== '' && raw != null && Number.isFinite(Number(raw))) {
          fromIdx = Number(raw);
        }
      }
      this._dragFromIndex = null;
      if (fromIdx != null && fromIdx !== clip.index) {
        if (reorderShotInEditor(editor, fromIdx, clip.index)) {
          this.render();
        }
      }
    });
    card.addEventListener('dragend', () => {
      this._dragFromIndex = null;
      card.classList.remove('is-dragging');
      for (const node of this.bodyEl.querySelectorAll?.('.is-drop-target') ?? []) {
        node.classList.remove('is-drop-target');
      }
    });

    // Top row: Clip number, timecode/duration, join badge, health badge
    const top = el('div', 'h3csb-card-top');
    const idGroup = el('div', 'h3csb-card-id');
    idGroup.append(
      el('span', 'h3csb-clip-num', `Clip ${clip.clipNumber}`),
      el('span', 'h3csb-timecode', `${clip.startTimecode} · ${clip.durationSeconds}s`),
      el('span', 'h3csb-badge h3csb-badge-join', clip.join.label),
    );
    const healthClass = clip.renderStatus === 'missing' || clip.isFlagged
      ? 'h3csb-badge-danger'
      : (clip.isRendered ? 'h3csb-badge-ok' : 'h3csb-badge-warn');
    const healthLabel = clip.renderStatus === 'missing'
      ? 'Missing'
      : clip.renderStatus === 'outdated'
        ? 'Outdated'
        : clip.isFlagged
          ? 'Flagged'
          : (clip.isRendered ? 'Rendered' : 'Unrendered');
    const topBadges = el('div', 'h3csb-card-badges');
    const trackLocked = tracks.isBoxOnLockedTrack(editor.state, box);
    const trackLockedMessage = trackLocked ? tracks.trackLockedMessage(editor.state, box.track) : '';
    const pendingExtend = formatPendingExtendBadge(box, clip.renderStatus);
    if (pendingExtend) {
      if (!locked && !trackLocked) {
        const extBadge = el('button', 'h3csb-badge h3csb-badge-extend', pendingExtend.label);
        extBadge.type = 'button';
        extBadge.dataset.extendBadge = box.id;
        extBadge.setAttribute('aria-label', pendingExtend.ariaLabel(clip.clipNumber));
        extBadge.title = pendingExtend.title({ readOnly: false, trackLocked: false });
        extBadge.addEventListener('click', (event) => {
          event.stopPropagation?.();
          this.selectClip(clip.index, { revealInspector: false });
          editor.openExtendDialog?.(clip.index, { direction: pendingExtend.direction, anchorEl: extBadge });
        });
        topBadges.append(extBadge);
      } else {
        const extBadge = el('span', 'h3csb-badge h3csb-badge-extend', pendingExtend.label);
        extBadge.dataset.extendBadge = box.id;
        extBadge.title = pendingExtend.title({ readOnly: locked, trackLocked, trackLockedMessage });
        topBadges.append(extBadge);
      }
    }
    topBadges.append(el('span', `h3csb-badge ${healthClass}`, healthLabel));
    top.append(idGroup, topBadges);

    // Thumbnail & Inline Video Stage
    const stage = el('div', 'h3csb-stage');
    const frames = el('div', 'h3csb-frames');
    frames.append(
      this._buildThumbCell(clip.incomingThumb, `Clip ${clip.clipNumber} incoming frame`, 'In'),
      this._buildThumbCell(clip.outgoingThumb, `Clip ${clip.clipNumber} outgoing frame`, 'Out'),
    );
    stage.append(frames);

    const { file: videoFile } = resolveCardVideoFile(editor, box);
    if (videoFile && typeof editor.host?.viewUrl === 'function') {
      const playBtn = el('button', 'h3csb-play-btn');
      playBtn.type = 'button';
      playBtn.dataset.clipNumber = String(clip.clipNumber);
      this._updatePlayBtnLabel(playBtn, false);
      playBtn.addEventListener('click', (event) => {
        event.preventDefault?.();
        event.stopPropagation?.();
        this.selectClip(clip.index, { revealInspector: false });
        this.playCardVideo(clip, card, stage, playBtn, { viaHover: false });
      });
      stage.append(playBtn);

      stage.addEventListener('mouseenter', () => {
        if (this._playingBoxId === box.id) return;
        if (this._hoverTimer) clearTimeout(this._hoverTimer);
        this._hoverTimer = setTimeout(() => {
          this._hoverTimer = null;
          if (!this.active || !stage.isConnected) return;
          if (this._playingBoxId && !this._playingByHover) return;
          this.playCardVideo(clip, card, stage, playBtn, { viaHover: true });
        }, 220);
        this._hoverTimer?.unref?.();
      });
      stage.addEventListener('mouseleave', () => {
        if (this._hoverTimer) {
          clearTimeout(this._hoverTimer);
          this._hoverTimer = null;
        }
        if (this._playingBoxId === box.id && this._playingByHover) {
          this.stopInlineVideo();
        }
      });
    }

    // Controls row: Join selector + Reorder (← / →) + Add After / Duplicate / Delete
    const controls = el('div', 'h3csb-card-controls');
    const joinSelect = el('select', 'h3csb-join-select');
    joinSelect.setAttribute('aria-label', `Clip ${clip.clipNumber} join mode`);
    joinSelect.dataset.clipIndex = String(clip.index);
    const currentJoin = model.joinKind(box);
    const opts = currentJoin === 'transition'
      ? [['continue', 'Continue'], ['transition', 'Transition'], ['cut', 'Cut'], ['new_scene', 'New Scene']]
      : JOIN_OPTIONS;
    const stackBlocksContinue = clip.index > 0 && videoLayers.continueAfterStack(editor.state, clip.index - 1);
    for (const [val, lbl] of opts) {
      const opt = el('option', '', lbl);
      opt.value = val;
      if (val === 'continue' && (clip.index === 0 || stackBlocksContinue)) {
        opt.disabled = true;
      }
      joinSelect.append(opt);
    }
    joinSelect.value = currentJoin;
    joinSelect.disabled = locked || clip.index === 0;
    joinSelect.addEventListener('change', () => {
      if (setShotJoinMode(editor, clip.index, joinSelect.value)) {
        this.render();
      } else {
        joinSelect.value = model.joinKind(editor.state.boxes[clip.index] ?? box);
      }
    });

    const actions = el('div', 'h3csb-action-group');
    const moveEarlierBtn = el('button', 'h3csb-icon-btn h3csb-move-earlier');
    moveEarlierBtn.type = 'button';
    decorateIcon(moveEarlierBtn, 'left', `Move Clip ${clip.clipNumber} earlier`);
    moveEarlierBtn.disabled = locked || clip.index === 0;
    moveEarlierBtn.addEventListener('click', (event) => {
      event.stopPropagation?.();
      if (reorderShotInEditor(editor, clip.index, clip.index - 1)) {
        this.render();
      }
    });

    const moveLaterBtn = el('button', 'h3csb-icon-btn h3csb-move-later');
    moveLaterBtn.type = 'button';
    decorateIcon(moveLaterBtn, 'right', `Move Clip ${clip.clipNumber} later`);
    moveLaterBtn.disabled = locked || clip.index >= totalClips - 1;
    moveLaterBtn.addEventListener('click', (event) => {
      event.stopPropagation?.();
      if (reorderShotInEditor(editor, clip.index, clip.index + 1)) {
        this.render();
      }
    });

    const addAfterBtn = el('button', 'h3csb-icon-btn h3csb-add-after');
    addAfterBtn.type = 'button';
    decorateIcon(addAfterBtn, 'plus', `Add clip after Clip ${clip.clipNumber}`);
    addAfterBtn.disabled = locked;
    addAfterBtn.addEventListener('click', (event) => {
      event.stopPropagation?.();
      this.addClipAfter(clip.index);
    });

    const dupBtn = el('button', 'h3csb-icon-btn h3csb-duplicate');
    dupBtn.type = 'button';
    decorateIcon(dupBtn, 'duplicate', `Duplicate Clip ${clip.clipNumber}`);
    dupBtn.disabled = locked;
    dupBtn.addEventListener('click', (event) => {
      event.stopPropagation?.();
      this.duplicateClip(clip.index);
    });

    const delBtn = el('button', 'h3csb-icon-btn is-danger h3csb-delete');
    delBtn.type = 'button';
    decorateIcon(delBtn, 'trash', `Delete Clip ${clip.clipNumber}`);
    delBtn.disabled = locked;
    delBtn.addEventListener('click', (event) => {
      event.stopPropagation?.();
      this.deleteClip(clip.index);
    });

    const ctxFrames = editor.host?.context?.() ?? 39;
    const isRendered = Boolean(editor.isClipRendered ? editor.isClipRendered(clip.index) : clip.isRendered);
    const headElig = canGenerativeExtend(editor.state, clip.index, 'head', { contextFrames: ctxFrames });
    const tailElig = canGenerativeExtend(editor.state, clip.index, 'tail', { contextFrames: ctxFrames });
    const extendAllowed = isRendered && (headElig.allowed || tailElig.allowed);
    const defaultExtendDir = pendingExtend?.direction ?? (tailElig.allowed ? 'tail' : 'head');
    const defaultExtendElig = defaultExtendDir === 'head' ? headElig : tailElig;

    const extendBtn = el('button', 'h3csb-extend-btn');
    extendBtn.type = 'button';
    extendBtn.dataset.extendClip = box.id;
    extendBtn.setAttribute('aria-haspopup', 'dialog');
    extendBtn.setAttribute('aria-label', `Extend Clip ${clip.clipNumber}`);
    extendBtn.disabled = locked || trackLocked || !extendAllowed;
    extendBtn.title = formatExtendButtonTooltip(defaultExtendDir, defaultExtendElig, {
      readOnly: locked,
      trackLocked,
      trackLockedMessage,
      isRendered,
    });
    extendBtn.append(icon('wand'), el('span', '', 'Extend'));
    extendBtn.addEventListener('click', (event) => {
      event.stopPropagation?.();
      if (extendBtn.disabled) return;
      this.selectClip(clip.index, { revealInspector: false });
      editor.openExtendDialog?.(clip.index, { direction: defaultExtendDir, anchorEl: extendBtn });
    });

    actions.append(moveEarlierBtn, moveLaterBtn, addAfterBtn, dupBtn, delBtn);
    controls.append(joinSelect, extendBtn, actions);

    // Cast pills
    const castRow = el('div', 'h3csb-cast-row');
    for (const pill of clip.castPills) {
      const text = pill.lookLabel ? `${pill.name} · ${pill.lookLabel}` : pill.name;
      const cls = pill.kind === 'place' ? 'h3csb-cast-pill is-place' : 'h3csb-cast-pill';
      castRow.append(el('span', cls, text));
    }

    // Inline prompt area with structured prompt_spec protection
    const promptWrap = el('div', 'h3csb-prompt-wrap');
    if (box.prompt_spec) {
      const specBox = el('div', 'h3csb-structured-box');
      const specHead = el('div', 'h3csb-structured-head');
      specHead.append(el('span', 'h3csb-badge h3csb-badge-structured', PROMPT_MODE_LABELS.structured));
      const specSummary = el('p', 'h3csb-structured-summary', clip.promptSummary || 'Structured prompt sections configured.');
      const specActions = el('div', 'h3csb-structured-actions');

      const inspectBtn = el('button', 'h3csb-icon-btn h3csb-inspect-structured', 'Edit in Inspector');
      inspectBtn.type = 'button';
      inspectBtn.addEventListener('click', (event) => {
        event.stopPropagation?.();
        this.selectClip(clip.index, { revealInspector: true });
      });

      const flattenBtn = el('button', 'h3csb-icon-btn h3csb-flatten-structured', 'Flatten to Raw Text');
      flattenBtn.type = 'button';
      flattenBtn.disabled = locked;
      flattenBtn.addEventListener('click', (event) => {
        event.stopPropagation?.();
        this.requestFlattenPromptSpec(clip.index, flattenBtn);
      });

      specActions.append(inspectBtn, flattenBtn);
      specBox.append(specHead, specSummary, specActions);
      promptWrap.append(specBox);
    } else {
      const textarea = el('textarea', 'h3csb-prompt-input');
      textarea.rows = 3;
      textarea.value = String(box.prompt ?? '');
      textarea.dataset.boxId = clip.id;
      textarea.dataset.clipIndex = String(clip.index);
      textarea.placeholder = 'Describe what happens in this shot…';
      textarea.setAttribute('aria-label', `Clip ${clip.clipNumber} prompt`);
      textarea.disabled = locked;

      textarea.addEventListener('focus', () => {
        this._editingPromptBoxId = clip.id;
        this.selectClip(clip.index, { revealInspector: false });
      });
      textarea.addEventListener('input', () => {
        if (isEditorMutationLocked(editor)) return;
        const liveBox = editor.state?.boxes?.find((b) => b.id === clip.id);
        if (!liveBox || liveBox.prompt_spec) return;
        if (liveBox.prompt === textarea.value) return;
        liveBox.prompt = textarea.value;
        model.markDownstreamOutdated(editor.state, liveBox.id);
        editor.typed?.();
      });
      textarea.addEventListener('change', () => {
        if (isEditorMutationLocked(editor)) return;
        const liveBox = editor.state?.boxes?.find((b) => b.id === clip.id);
        if (!liveBox || liveBox.prompt_spec) return;
        editor.host?.undoStep?.();
        liveBox.prompt = textarea.value;
        model.markDownstreamOutdated(editor.state, liveBox.id);
        editor.commit();
        editor.host?.undoStep?.();
      });
      textarea.addEventListener('blur', () => {
        if (this._editingPromptBoxId === clip.id) {
          this._editingPromptBoxId = null;
        }
        editor.flushTyping?.();
      });
      promptWrap.append(textarea);
    }

    card.append(top, stage, controls);
    if (clip.castPills.length) card.append(castRow);
    card.append(promptWrap);

    if (clip.telemetry.allWarnings.length) {
      const warnText = clip.telemetry.allWarnings[0]
        + (clip.telemetry.allWarnings.length > 1 ? ` (+${clip.telemetry.allWarnings.length - 1} more)` : '');
      card.append(el('p', 'h3csb-warnings', warnText));
    }

    return card;
  }

  _buildThumbCell(thumb, altText, shortLabel) {
    const cell = el('div', 'h3csb-thumb');
    const safeSrc = sanitizeReportImageSrc(thumb?.url ?? '');
    if (safeSrc) {
      const img = el('img');
      img.src = safeSrc;
      img.alt = altText;
      img.draggable = false;
      img.addEventListener('error', () => {
        cell.replaceChildren(
          el('div', 'h3csb-thumb-fallback', thumb?.fallbackText || 'Frame unavailable'),
          el('span', 'h3csb-thumb-label', shortLabel),
        );
      });
      cell.append(img);
    } else {
      cell.append(el('div', 'h3csb-thumb-fallback', thumb?.fallbackText || 'Unrendered'));
    }
    cell.append(el('span', 'h3csb-thumb-label', shortLabel));
    return cell;
  }

  destroy() {
    this.stopInlineVideo();
    this.active = false;
  }
}
