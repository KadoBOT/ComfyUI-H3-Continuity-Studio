// The Box page's takes: the take in use and the saved takes of the selected box, then of the bridge before it, with
// Play, Use and Delete, Delete other takes and Delete unusable takes in this sequence. Plain DOM without ComfyUI
// imports; the editor's host sends the requests, and Play asks the Studio to show the take.
import * as model from './h3c_timeline_model.mjs?v=8d1c68c06a4e';
import {parseJSON, stringifyJSON, seedValue} from './h3c_project.mjs?v=13b1a5354f5a';
import {drawsSame, ensureFocusStyle, setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import {decorateIcon, icon} from './h3c_icons.mjs?v=614983894ecd';
import {applyTakeBoxPatch} from './h3c_video_import.mjs?v=c9c2da1786e2';
import {canCompareTakes, pickDefaultPair, resolveSectionCandidates} from './h3c_compare_player.mjs?v=9b370502fa71';
import {commitWithUndoToast} from './h3c_history.mjs?v=a95ce4ce3274';
import {formatUserError} from './h3c_copy.mjs?v=57ebc74834cd';

export const MAX_TAKES = 6;
const TAKES_URLS = {list: '/h3c/timeline/takes', use: '/h3c/timeline/takes/use', clear: '/h3c/timeline/takes/clear',
  reconcile: '/h3c/timeline/takes/reconcile', delete: '/h3c/timeline/takes/delete', rate: '/h3c/timeline/takes/rate'};
const MUTATING_ACTIONS = new Set(['use', 'clear', 'delete', 'reconcile']);
const VIEW_MODE_KEY = 'h3c.takes.viewMode';
const STYLE_ID = 'h3ctk-style';
const CSS = `
.h3ctk-root { display: flex; flex-direction: column; gap: 7px; padding: 8px; min-width: 0;
  background: #15171c; border: 1px solid #2c313c; border-radius: 6px; }
.h3ctk-root[hidden], .h3ctk-root [hidden] { display: none; }
.h3ctk-root .h3ci-sr { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
.h3ctk-head, .h3ctk-confirm { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; min-width: 0; }
.h3ctk-title { margin-right: auto; font-size: 12px; font-weight: 600; color: #dfe3ea; letter-spacing: .01em; }
.h3ctk-head .h3ctk-compare,
.h3cx-studio .h3ctk-head .h3ct-button.h3ctk-compare:not([role=tab]) {
  min-height: var(--h3c-target-min, 24px); padding: 2px 8px; font-size: 11px; border-radius: 5px; gap: 4px;
  background: var(--h3c-accent-surface); border-color: var(--h3b-pressed-line); color: var(--h3c-accent-text); }
.h3ctk-head .h3ctk-compare:hover:not(:disabled),
.h3cx-studio .h3ctk-head .h3ct-button.h3ctk-compare:not([role=tab]):hover:not(:disabled) {
  background: var(--h3c-accent-surface-hover); border-color: var(--h3b-accent-line); color: var(--h3c-text-on-accent); filter: none; }
.h3ctk-head .h3ctk-compare svg,
.h3cx-studio .h3ctk-head .h3ctk-compare svg { width: 13px; height: 13px; flex: 0 0 13px; }
.h3ctk-view-toggle { display: inline-flex; align-items: center; padding: 2px; gap: var(--h3c-target-gap, 4px); border-radius: 6px;
  background: var(--h3c-surface-recessed, #12151b); border: 1px solid var(--h3c-border, #2c313c); }
.h3ctk-view-toggle .h3ct-button.h3ctk-view-btn,
.h3cx-studio .h3ctk-view-toggle .h3ct-button.h3ctk-view-btn:not([role=tab]) {
  min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); padding: 2px 8px;
  font-size: 11px; font-weight: 500; border-radius: 4px;
  border: 1px solid transparent; background: transparent; color: var(--h3c-text-muted, #9ca5b5); }
.h3ctk-view-toggle .h3ct-button.h3ctk-view-btn:hover:not(:disabled),
.h3cx-studio .h3ctk-view-toggle .h3ct-button.h3ctk-view-btn:not([role=tab]):hover:not(:disabled) {
  color: var(--h3c-text, #dfe3ea); background: var(--h3c-surface-hover, #252a33); border-color: transparent; filter: none; }
.h3ctk-view-toggle .h3ct-button.h3ctk-view-btn[aria-pressed="true"],
.h3cx-studio .h3ctk-view-toggle .h3ct-button.h3ctk-view-btn:not([role=tab])[aria-pressed="true"] {
  background: var(--h3b-pressed, #2a3a55); border-color: var(--h3c-state-active-border, #5b84c9); color: var(--h3c-accent-text, #e3edff); }
.h3ctk-rows { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.h3ctk-rows.is-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 8px; align-items: start; }
.h3ctk-in-use, .h3ctk-row { display: flex; flex-direction: row; align-items: stretch; gap: 9px; padding: 8px 9px; margin: 0; min-width: 0;
  background: #1a1d24; border: 1px solid var(--h3c-border, #2c313c); border-radius: 6px; transition: border-color .14s ease, background-color .14s ease; }
.h3ctk-in-use { background: #19202d; border-color: #354c73; }
.h3ctk-row:hover { border-color: #3f4859; background: #1e222b; }
.h3ctk-card-body { display: flex; flex-direction: column; gap: 6px; flex: 1 1 auto; min-width: 0; }
.h3ctk-thumb { position: relative; width: 112px; flex: 0 0 112px; aspect-ratio: 16 / 9; align-self: flex-start;
  overflow: hidden; border-radius: 5px; background: var(--h3c-surface-recessed, #12151b); border: 1px solid var(--h3c-border, #2c313c); }
.h3ctk-thumb-btn,
.h3cx-studio .h3ctk-thumb .h3ctk-thumb-btn { appearance: none; display: flex; align-items: center; justify-content: center;
  width: 100%; height: 100%; min-width: 0; min-height: 0; padding: 0; margin: 0; border: 0; border-radius: 0;
  background: transparent; color: var(--h3c-icon-muted, #8892a4); cursor: pointer; overflow: hidden; }
.h3ctk-thumb-btn:focus-visible,
.h3cx-studio .h3ctk-thumb .h3ctk-thumb-btn:focus-visible {
  outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color, #8fbcff);
  outline-offset: var(--h3c-focus-offset-inset, -2px); }
.h3ctk-thumb-btn:disabled,
.h3cx-studio .h3ctk-thumb .h3ctk-thumb-btn:disabled { cursor: default; opacity: 1; }
.h3ctk-thumb-img { width: 100%; height: 100%; object-fit: cover; display: block; transition: transform .16s ease; }
.h3ctk-thumb:hover .h3ctk-thumb-btn:not(:disabled) .h3ctk-thumb-img { transform: scale(1.03); }
.h3ctk-thumb-fallback { display: inline-flex; align-items: center; justify-content: center; width: 100%; height: 100%;
  color: var(--h3c-icon-muted, #8892a4);
  background: linear-gradient(135deg, var(--h3c-surface-recessed, #12151b) 0%, var(--h3c-surface-low, #181c23) 100%); }
.h3ctk-thumb-fallback svg { width: 22px; height: 22px; opacity: 1; }
.h3ctk-thumb-actions { position: absolute; right: 3px; bottom: 3px; display: inline-flex; align-items: center; justify-content: center;
  gap: var(--h3c-target-gap, 4px); padding: 2px; border-radius: 4px;
  background: var(--h3c-overlay-scrim, rgba(13, 15, 20, 0.86)); border: 1px solid var(--h3c-border-strong, #414754);
  opacity: 0; pointer-events: none; transition: opacity .14s ease; }
.h3ctk-thumb:hover .h3ctk-thumb-actions,
.h3ctk-thumb:focus-within .h3ctk-thumb-actions { opacity: 1; pointer-events: auto; }
.h3ctk-thumb-actions .h3ct-button,
.h3cx-studio .h3ctk-thumb-actions .h3ct-button:not([role=tab]) {
  min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); padding: 2px; font-size: 11px;
  border-radius: 4px; gap: var(--h3c-target-gap, 4px);
  background: var(--h3b-bg, #252a33); border-color: var(--h3b-line, #3a414d); color: var(--h3b-text, #dfe3ea); }
.h3ctk-thumb-actions .h3ci-caption { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
.h3ctk-thumb-actions .h3ct-button:hover:not(:disabled),
.h3cx-studio .h3ctk-thumb-actions .h3ct-button:not([role=tab]):hover:not(:disabled) {
  background: var(--h3b-accent, #3d6bb8); border-color: var(--h3b-accent-line, #5283d6); color: var(--h3c-text-on-accent, #ffffff); filter: none; }
.h3ctk-thumb-actions .h3ci-button svg,
.h3cx-studio .h3ctk-thumb-actions .h3ci-button svg { width: 11px; height: 11px; flex: 0 0 11px; }
.h3ctk-rows.is-grid .h3ctk-thumb-actions { left: 4px; right: 4px; bottom: 4px; padding: 3px; gap: var(--h3c-target-gap, 4px); }
.h3ctk-rows.is-grid .h3ctk-thumb-actions .h3ct-button,
.h3cx-studio .h3ctk-rows.is-grid .h3ctk-thumb-actions .h3ct-button:not([role=tab]) {
  width: auto; min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); padding: 2px 6px 2px 5px; }
.h3ctk-rows.is-grid .h3ctk-thumb-actions .h3ci-caption { position: static; width: auto; height: auto; margin: 0; overflow: visible; clip-path: none; }
.h3ctk-rows.is-grid .h3ctk-row { flex-direction: column; padding: 7px; gap: 7px; }
.h3ctk-rows.is-grid .h3ctk-thumb { width: 100%; flex: 0 0 auto; }
.h3ctk-rows.is-grid .h3ctk-confirm { grid-column: 1 / -1; }
.h3ctk-rows.is-grid .h3ctk-card-actions { margin-left: 0; width: 100%; }
.h3ctk-rows.is-grid .h3ctk-marks { flex-wrap: wrap; }
.h3ctk-card-top, .h3ctk-card-bottom { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; min-width: 0; }
.h3ctk-meta { display: inline-flex; align-items: center; gap: 5px; flex-wrap: wrap; min-width: 0; margin-right: auto; }
.h3ctk-time { font-size: 12px; font-weight: 500; color: #dfe3ea; font-variant-numeric: tabular-nums; white-space: nowrap; }
.h3ctk-seed { display: inline-flex; align-items: center; padding: 1px 6px; border-radius: 4px;
  background: #12151b; border: 1px solid #2a303c; color: #9fb0c7;
  font: 500 11px/1.35 ui-monospace, SFMono-Regular, Menlo, monospace; font-variant-numeric: tabular-nums; }
.h3ctk-from { font-size: 11px; color: #8c95a4; overflow-wrap: anywhere; }
.h3ctk-note { margin: 0; font-size: 12px; color: #aab1bd; overflow-wrap: anywhere; }
.h3ctk-why { margin-right: auto; display: inline-flex; align-items: center; gap: 5px; padding: 2px 8px; border-radius: 999px;
  font-size: 11px; font-weight: 500; line-height: 1.3; background: #1a2b23; border: 1px solid #2d5541; color: #8cd4ae; }
.h3ctk-why::before { content: ''; width: 5px; height: 5px; border-radius: 50%; background: currentColor; flex: 0 0 5px; }
.h3ctk-why.active { background: #1d2c44; border-color: #3d6bb8; color: #a9cbff; }
.h3ctk-why.problem { background: #2e1c20; border-color: #6b353c; color: #ff9a92; border-radius: 6px; overflow-wrap: anywhere; }
.h3ctk-note.problem { color: #ff8a80; }
.h3ctk-card-actions { display: inline-flex; align-items: center; gap: 4px; flex-wrap: wrap; margin-left: auto; }
.h3ctk-card-actions .h3ct-button,
.h3cx-studio .h3ctk-card-actions .h3ct-button:not([role=tab]) { min-height: 24px; padding: 2px 8px; font-size: 11px; border-radius: 5px; gap: 4px; }
.h3ctk-card-actions .h3ci-button svg,
.h3cx-studio .h3ctk-card-actions .h3ci-button svg { width: 13px; height: 13px; flex: 0 0 13px; }
.h3ctk-card-actions .h3ci-button:has(>.h3ci-caption),
.h3cx-studio .h3ctk-card-actions .h3ci-button:has(>.h3ci-caption) { padding: 2px 8px 2px 6px !important; }
.h3ctk-card-actions .h3ctk-use,
.h3cx-studio .h3ctk-card-actions .h3ct-button.h3ctk-use:not([role=tab]) {
  background: rgba(61,107,184,.22); border-color: #4975be; color: #cfe2ff; }
.h3ctk-card-actions .h3ctk-use:hover:not(:disabled),
.h3cx-studio .h3ctk-card-actions .h3ct-button.h3ctk-use:not([role=tab]):hover:not(:disabled) {
  background: #3d6bb8; border-color: #5b8fe8; color: #ffffff; filter: none; }
.h3ctk-card-actions .h3ctk-delete,
.h3cx-studio .h3ctk-card-actions .h3ci-button.h3ctk-delete:not([role=tab]):has(>.h3ci-sr) {
  width: 24px; height: 24px; min-width: 24px; min-height: 24px; padding: 0 !important;
  color: #8c95a4; background: transparent; border-color: transparent; }
.h3ctk-card-actions .h3ctk-delete:hover:not(:disabled),
.h3cx-studio .h3ctk-card-actions .h3ci-button.h3ctk-delete:not([role=tab]):has(>.h3ci-sr):hover:not(:disabled) {
  color: #ffb3b3; background: rgba(201,84,84,.18); border-color: rgba(201,84,84,.35); filter: none; }
.h3ctk-details { display: block; width: 100%; padding-top: 5px; border-top: 1px solid #252a34;
  font-size: 11px; line-height: 1.35; color: #8c95a4; overflow-wrap: anywhere; }
.h3ctk-confirm { padding: 6px 8px; background: #262015; border: 1px solid #c49a3a; border-radius: 6px; font-size: 12px; }
.h3ctk-rows .h3ctk-confirm { margin: 2px 0; }
.h3ctk-ask { flex: 1 1 220px; color: #f4dfae; overflow-wrap: anywhere; }
.h3ctk-actions { padding-top: 2px; }
.h3ctk-actions .h3ct-button,
.h3cx-studio .h3ctk-actions .h3ct-button:not([role=tab]) { min-height: 24px; padding: 2px 8px; font-size: 11px;
  color: #aab1bd; background: transparent; border-color: #2f3644; }
.h3ctk-actions .h3ct-button:hover:not(:disabled),
.h3cx-studio .h3ctk-actions .h3ct-button:not([role=tab]):hover:not(:disabled) {
  color: #dfe3ea; background: #252a33; border-color: #465063; filter: none; }
.h3ct-number.h3ctk-count, .h3ct-select.h3ctk-count { width: 52px; min-width: 44px; }
.h3ctk-takes { display: inline-flex; align-items: center; gap: 4px; }
.h3ctk-render { display: inline-flex; align-items: center; gap: 6px; }
.h3ctk-marks { display: inline-flex; align-items: center; gap: 6px; flex-wrap: nowrap; }
  .h3ctk-stars { display: inline-flex; align-items: center; gap: var(--h3c-target-gap, 4px); }
.h3ctk-star, .h3cx-studio .h3ctk-stars .h3ctk-star { appearance: none; border: 0; background: transparent; padding: 0; margin: 0;
  min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); height: var(--h3c-target-min, 24px); display: inline-flex; align-items: center; justify-content: center; border-radius: 4px;
  font-size: 14px; line-height: 1; color: var(--h3c-icon-muted, #8892a4); cursor: pointer; transition: color .12s ease, background-color .12s ease; }
.h3ctk-star[aria-pressed="true"], .h3cx-studio .h3ctk-stars .h3ctk-star[aria-pressed="true"] { color: #eab308; }
.h3ctk-stars:hover .h3ctk-star, .h3cx-studio .h3ctk-stars:hover .h3ctk-star { color: #f5c542; }
.h3ctk-stars .h3ctk-star:hover ~ .h3ctk-star, .h3cx-studio .h3ctk-stars .h3ctk-star:hover ~ .h3ctk-star { color: var(--h3c-icon-muted, #8892a4); }
.h3ctk-star:hover:not(:disabled), .h3cx-studio .h3ctk-stars .h3ctk-star:hover:not(:disabled) { color: #facc15; background: rgba(234,179,8,.12); }
.h3ctk-star:focus-visible, .h3cx-studio .h3ctk-stars .h3ctk-star:focus-visible { outline: 2px solid #8fbcff; outline-offset: 1px; }
.h3ctk-tag, .h3cx-inspector input.h3ct-input.h3ctk-tag { width: 78px; min-width: 64px; flex: 0 0 auto; min-height: 22px; height: 22px; padding: 0 8px;
  border-radius: 999px; border: 1px solid #2e3440; background: #14171d; color: #cfd6e2; font-size: 11px; line-height: 1;
  transition: border-color .14s ease, background-color .14s ease; }
.h3ctk-tag::placeholder { color: var(--h3c-text-muted, #9ca5b5); opacity: 1; }
.h3ctk-tag:focus { border-color: #5b84c9; background: #181c24; }
.h3ctk-imported { display: inline-flex; align-items: center; padding: 1px 7px; border-radius: 999px; font-size: 11px; font-weight: 600;
  background: #22384c; border: 1px solid #4d7ea8; color: #cfe8ff; }
@media (pointer: coarse) {
  .h3ctk-view-toggle .h3ct-button.h3ctk-view-btn,
  .h3cx-studio .h3ctk-view-toggle .h3ct-button.h3ctk-view-btn:not([role=tab]) {
    min-width: var(--h3c-target-coarse, 44px); min-height: var(--h3c-target-coarse, 44px); padding: 4px 10px; }
  .h3ctk-thumb-actions .h3ct-button,
  .h3cx-studio .h3ctk-thumb-actions .h3ct-button:not([role=tab]),
  .h3ctk-rows.is-grid .h3ctk-thumb-actions .h3ct-button,
  .h3cx-studio .h3ctk-rows.is-grid .h3ctk-thumb-actions .h3ct-button:not([role=tab]) {
    min-width: var(--h3c-target-coarse, 44px); min-height: var(--h3c-target-coarse, 44px); }
  .h3ctk-star, .h3cx-studio .h3ctk-stars .h3ctk-star { min-width: 28px; min-height: 32px; height: 32px; padding: 2px; font-size: 15px; }
  .h3ctk-card-actions .h3ctk-delete,
  .h3cx-studio .h3ctk-card-actions .h3ci-button.h3ctk-delete:not([role=tab]):has(>.h3ci-sr) {
    width: 36px; height: 36px; min-width: 36px; min-height: 36px; }
}
@media (forced-colors: active) {
  .h3ctk-view-toggle .h3ct-button.h3ctk-view-btn[aria-pressed="true"],
  .h3cx-studio .h3ctk-view-toggle .h3ct-button.h3ctk-view-btn:not([role=tab])[aria-pressed="true"] {
    border-color: Highlight; }
}
`;
const WAIT = 'Wait for the Timeline’s status to catch up with the last edit.';
const BUSY = 'Wait until this sequence’s runs finish.';

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function button(label, title, onClick, className = '') {
  const node = el('button', `h3ct-button ${className}`.trim(), label);
  node.type = 'button';
  node.title = title;
  node.addEventListener('click', (event) => {
    event.preventDefault();
    onClick(event);
  });
  return node;
}

function loadViewMode() {
  try {
    return globalThis.localStorage?.getItem(VIEW_MODE_KEY) === 'grid' ? 'grid' : 'list';
  } catch {
    return 'list';
  }
}

function saveViewMode(mode) {
  try {
    globalThis.localStorage?.setItem(VIEW_MODE_KEY, mode);
  } catch { /* storage may be unavailable */ }
}

function withIcon(node, name, label, options) {
  if (typeof document.createElementNS === 'function') {
    const tip = node.title;
    decorateIcon(node, name, label, options);
    if (tip) node.title = tip;
  }
  return node;
}

function injectStyle() {
  ensureFocusStyle();
  if (document.getElementById(STYLE_ID)) return;
  const style = el('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

const when = (created) => (typeof created === 'string' && created.length >= 16
  ? `${created.slice(5, 10)} ${created.slice(11, 16)}` : 'at an unknown time');
const seedText = (seed) => (seedValue(seed) !== undefined ? `seed ${seed}` : 'seed not recorded');
const importedLabel = (take) => (take?.source_name ? `Imported · ${take.source_name}` : 'Imported');

function size(bytes) {
  if (bytes < 1024 ** 2) return `${Math.round(bytes / 1024)} KB`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
}

// Where a take came from: "from box 2’s take of 11-04 07:30 (in use)", or '' for a take that carried nothing or
// was saved before takes recorded it. inUse: the box before's take in use, {created, number?} or null.
export function fromText(carriedFrom, number, inUse) {
  const beforeNumber = Number.isInteger(inUse?.number) && inUse.number >= 1 ? inUse.number : (number >= 2 ? number - 1 : 0);
  if (!carriedFrom || beforeNumber < 1) return '';
  return `from clip ${beforeNumber}’s take of ${when(carriedFrom)}${inUse?.created === carriedFrom ? ' (in use)' : ''}`;
}

// "★★★★☆ · keeper", "tag: keeper" or '' for a take's rating (0-5) and tag.
export function marksText(rating = 0, tag = '') {
  const stars = rating ? '★'.repeat(rating) + '☆'.repeat(5 - rating) : '';
  return [stars, tag ? (stars ? tag : `tag: ${tag}`) : ''].filter(Boolean).join(' · ');
}

const shortName = (name) => String(name).split(/[\\/]/).pop().replace(/\.(safetensors|sft|ckpt|pt|pth|bin|gguf)$/i, '');
const rounded = (value) => Number(Number(value).toFixed(3));

// "1280×720 · 97 frames at 24 fps · Model: h3_video · LoRAs: detail (0.8), style" for a take's `generation`: what its
// video is, then what its run loaded. Takes saved before runs were recorded say only what their video is; '' when
// the list has neither.
export function generationText(generation) {
  if (!generation) return '';
  const {width, height, frames, fps, models, loras} = generation;
  const parts = [];
  if (width && height) parts.push(`${width}×${height}`);
  if (frames) parts.push(`${frames} frames${fps ? ` at ${rounded(fps)} fps` : ''}`);
  if (models?.length) parts.push(`Model: ${models.map(shortName).join(', ')}`);
  if (loras) {
    parts.push(loras.length ? `LoRAs: ${loras.map(({name, strength, strength_clip: strengthClip}) => {
      const weights = strength != null
        ? (strengthClip != null && strengthClip !== 0 ? `${rounded(strength)} / ${rounded(strengthClip)}` : `${rounded(strength)}`)
        : (strengthClip != null && strengthClip !== 0 ? `clip ${rounded(strengthClip)}` : '');
      return `${shortName(name)}${weights ? ` (${weights})` : ''}`;
    }).join(', ')}` : 'No LoRAs');
  }
  return parts.join(' · ');
}

// The line of a take's `generation`, with the files' full names as its tip, or null when there is nothing to say.
function generationLine(generation) {
  const text = generationText(generation);
  if (!text) return null;
  const line = el('span', 'h3ctk-details', text);
  line.title = [...(generation.models ?? []), ...(generation.loras ?? []).map((lora) => lora.name)].join('\n');
  return line;
}

const counted = ({count, bytes}) => `${count} ${count === 1 ? 'take' : 'takes'} (${size(bytes)})`;

export function renderLabel(number, count) {
  return count > 1 ? `Generate ${count} takes` : `Generate clip ${number}`;
}

// The hint after a status put back the takes `followed` names, in order; ids the Timeline no longer has are left out.
export function followNote(state, followed) {
  const parts = (followed ?? []).flatMap((item) => {
    const number = state.boxes.findIndex((box) => box.id === (item.bridge ?? item.box)) + 1;
    if (!number) return [];
    return [item.bridge != null ? `the take of the bridge before clip ${number} rendered ${when(item.created)}`
      : `clip ${number}’s take rendered ${when(item.created)}`];
  });
  if (!parts.length) return '';
  return `Put back ${parts.length === 1 ? parts[0] : `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}`}.`;
}

// Clear notice naming any permanently deleted take(s) that could not be restored on undo/redo.
export function reconcileMissingNote(state, missing) {
  const items = Array.isArray(missing) ? missing : [];
  if (!items.length) return '';
  const boxes = state?.boxes ?? [];
  const describe = (item) => {
    const rawKey = String(item?.key ?? '');
    const kind = item?.kind ?? (rawKey.startsWith('bridge:') ? 'bridge'
      : rawKey.startsWith('patch:') ? 'patch'
      : rawKey.startsWith('layer:') ? 'layer' : 'box');
    const id = item?.id ?? rawKey.replace(/^(bridge|patch|layer):/, '');
    const created = typeof item?.created === 'string' && item.created ? item.created : '';
    const stamp = created ? `${when(created)} (${created})` : 'unknown take';
    if (kind === 'bridge') {
      const idx = boxes.findIndex((box) => box.id === id);
      return `${idx >= 0 ? `bridge before clip ${idx + 1}` : `bridge ${id}`} take ${stamp}`;
    }
    if (kind === 'layer') {
      const idx = boxes.findIndex((box) => (box?.layers ?? []).some((layer) => layer?.id === id));
      return `${idx >= 0 ? `clip ${idx + 1} layer ${id}` : `layer ${id}`} take ${stamp}`;
    }
    if (kind === 'patch') return `patch ${id} take ${stamp}`;
    const idx = boxes.findIndex((box) => box.id === id);
    return `${idx >= 0 ? `clip ${idx + 1}` : `clip ${id}`} take ${stamp}`;
  };
  const labels = items.map(describe);
  const list = labels.length === 1 ? labels[0] : `${labels.slice(0, -1).join(', ')} and ${labels.at(-1)}`;
  return `Restored timeline, but deleted ${list} ${labels.length === 1 ? 'is' : 'are'} no longer on disk.`;
}

// The host's side of the takes requests. post(url, body) answers the parsed JSON. A status sent while a Use or a
// delete is on its way doesn't follow, and a Use or a delete waits for every status in flight, so a status that still
// names the old seed can't put the old take back.
export class TakesClient {
  constructor(post, {listKey} = {}) {
    this.post = post;
    this.listKey = listKey ?? ((body) => stringifyJSON(body));
    this.pending = 0;
    this.inFlight = new Set();
    this.listInFlight = new Map();
    this.mutationQueue = Promise.resolve();
  }

  statusBody(body) {
    return stringifyJSON({...body, follow: this.pending === 0});
  }

  watch(request) {
    this.inFlight.add(request);
    const settled = () => this.inFlight.delete(request);
    request.then(settled, settled);
    return request;
  }

  async send(action, body, {signal} = {}) {
    if (signal?.aborted) return {ok: false, aborted: true, error: 'Takes request cancelled.'};
    if (action === 'list') return this.sendList(body, signal);
    const serialize = MUTATING_ACTIONS.has(action);
    this.pending += 1;
    let release = null;
    const previous = serialize ? this.mutationQueue : null;
    if (serialize) {
      this.mutationQueue = new Promise((resolve) => { release = resolve; });
    }
    try {
      if (previous) await previous;
      if (signal?.aborted) return {ok: false, aborted: true, error: 'Takes request cancelled.'};
      await Promise.allSettled([...this.inFlight]);
      if (signal?.aborted) return {ok: false, aborted: true, error: 'Takes request cancelled.'};
      return await (signal ? this.post(TAKES_URLS[action], body, {signal}) : this.post(TAKES_URLS[action], body));
    } catch (error) {
      if (signal?.aborted || error?.name === 'AbortError') return {ok: false, aborted: true, error: 'Takes request cancelled.'};
      return {ok: false, error: `Takes unavailable: ${formatUserError(error, 'Try again.')}`};
    } finally {
      this.pending -= 1;
      release?.();
    }
  }

  async sendList(body, signal) {
    const key = this.listKey(body);
    let entry = this.listInFlight.get(key);
    if (!entry) {
      const controller = new AbortController();
      const waiters = new Set();
      const promise = Promise.resolve()
        .then(() => this.post(TAKES_URLS.list, body, {signal: controller.signal}))
        .catch((error) => {
          if (controller.signal.aborted || error?.name === 'AbortError') {
            return {ok: false, aborted: true, error: 'Takes request cancelled.'};
          }
          return {ok: false, error: `Takes unavailable: ${formatUserError(error, 'Try again.')}`};
        })
        .finally(() => {
          if (this.listInFlight.get(key) === entry) this.listInFlight.delete(key);
        });
      entry = {controller, waiters, promise};
      this.listInFlight.set(key, entry);
    }
    const waiter = {signal};
    entry.waiters.add(waiter);
    if (!signal) {
      try { return await entry.promise; } finally { entry.waiters.delete(waiter); }
    }
    return new Promise((resolve) => {
      const onAbort = () => {
        entry.waiters.delete(waiter);
        if (entry.waiters.size === 0) entry.controller.abort(signal.reason);
        resolve({ok: false, aborted: true, error: 'Takes request cancelled.'});
      };
      signal.addEventListener('abort', onAbort, {once: true});
      entry.promise.then((result) => {
        signal.removeEventListener('abort', onAbort);
        entry.waiters.delete(waiter);
        if (!signal.aborted) resolve(result);
      });
    });
  }
}

// One Takes section: the box's, the bridge's before it, or a chunk patch's.
class Section {
  constructor(panel, kind) {
    this.panel = panel;
    this.bridge = kind === true || kind === 'bridge';
    this.patch = kind === 'patch';
    this.kind = this.patch ? 'patch' : this.bridge ? 'bridge' : 'box';
    this.confirm = null;
    this.note = null;
    this._failedThumbs = new Set();
    this.root = el('div', 'h3ctk-root');
    this.root.setAttribute('aria-label', this.patch ? 'Patch takes' : this.bridge ? 'Bridge takes' : 'Clip takes');
    this.root.hidden = true;
    this.titleEl = el('span', 'h3ctk-title');
    this.compareButton = withIcon(button('Compare A/B', 'Compare takes in the Stage viewer (wipe, side-by-side, or rapid A/B flip)',
      () => panel.compareSection(this), 'h3ctk-compare'), 'viewer', 'Compare A/B', {text: true});
    this.viewToggleEl = el('div', 'h3ctk-view-toggle');
    this.viewToggleEl.setAttribute('role', 'group');
    this.viewToggleEl.setAttribute('aria-label', 'Takes view mode');
    this.listViewButton = button('List', 'Show takes in list view', () => this.setViewMode('list'), 'h3ctk-view-btn');
    this.gridViewButton = button('Grid', 'Show takes in thumbnail grid view', () => this.setViewMode('grid'), 'h3ctk-view-btn');
    this.viewToggleEl.append(this.listViewButton, this.gridViewButton);
    const head = el('div', 'h3ctk-head');
    head.append(this.titleEl, this.compareButton, this.viewToggleEl);
    this.headEl = head;
    this.inUseEl = el('div', 'h3ctk-in-use');
    this.rowsEl = el('div', 'h3ctk-rows');
    this.setViewMode(loadViewMode(), {persist: false});
    this.otherButton = button('Delete other takes', '', () => panel.remove(this, {scope: 'other'}));
    this.actions = el('div', 'h3ctk-head h3ctk-actions');
    this.actions.append(this.otherButton);
    if (this.kind === 'box') {
      this.unusedButton = button('Delete unused takes in this sequence', '', () => panel.remove(this, {scope: 'unused'}));
      this.unusableButton = button('Delete unusable takes in this sequence', '', () => panel.remove(this, {scope: 'unusable'}));
      this.actions.append(this.unusedButton, this.unusableButton);
    }
    this.confirmEl = el('div', 'h3ctk-confirm');
    this.askEl = el('span', 'h3ctk-ask');
    this.yesButton = button('', '', () => this.confirm?.go(), 'h3ct-primary');
    this.noButton = button('Cancel', 'Keep the takes as they are', () => {
      this.confirm = null;
      if (this.patch) panel.showPatch();
      else panel.show();
    });
    this.confirmEl.append(this.askEl, this.yesButton, this.noButton);
    this.noteEl = el('p', 'h3ctk-note');
    this.noteEl.setAttribute('role', 'status');
    this.root.append(head, this.inUseEl, this.rowsEl, this.actions, this.confirmEl, this.noteEl);
  }

  setViewMode(mode, {persist = true, sync = true} = {}) {
    const next = mode === 'grid' ? 'grid' : 'list';
    this.viewMode = next;
    this.root.setAttribute('data-view', next);
    this.rowsEl.classList.toggle('is-grid', next === 'grid');
    this.listViewButton.setAttribute('aria-pressed', String(next === 'list'));
    this.gridViewButton.setAttribute('aria-pressed', String(next === 'grid'));
    if (persist) saveViewMode(next);
    if (sync) this.panel.syncViewMode?.(next, this);
  }

  thumbUrl(take) {
    if (!take?.thumb) return null;
    const viewUrl = this.panel.editor?.host?.viewUrl;
    if (typeof viewUrl !== 'function') return null;
    const url = viewUrl(take.thumb);
    if (!url || this._failedThumbs.has(url)) return null;
    return url;
  }

  thumbPlaceholder() {
    const holder = el('span', 'h3ctk-thumb-fallback');
    holder.setAttribute('aria-hidden', 'true');
    if (typeof document.createElementNS === 'function') holder.append(icon('image'));
    return holder;
  }

  thumb(take, {active = false, canPlay = false, onPlay = null, canCompare = false, onCompare = null} = {}) {
    const wrap = el('div', 'h3ctk-thumb');
    const label = active
      ? (canPlay ? 'Play active take' : 'Active take thumbnail')
      : (canPlay ? `Play take rendered ${when(take?.created)}` : `Take rendered ${when(take?.created)} has no video`);
    const trigger = el('button', 'h3ctk-thumb-btn');
    trigger.type = 'button';
    trigger.title = label;
    trigger.setAttribute('aria-label', label);
    trigger.disabled = !canPlay;
    trigger.addEventListener('click', (event) => {
      event.preventDefault();
      if (canPlay && onPlay) onPlay();
    });
    const url = this.thumbUrl(take);
    if (url) {
      const img = el('img', 'h3ctk-thumb-img');
      img.setAttribute('src', url);
      img.setAttribute('alt', '');
      img.setAttribute('loading', 'lazy');
      img.setAttribute('decoding', 'async');
      let failed = false;
      const onError = () => {
        if (failed) return;
        failed = true;
        img.onerror = null;
        this._failedThumbs.add(url);
        trigger.replaceChildren(this.thumbPlaceholder());
        wrap.classList.add('is-fallback');
      };
      img.onerror = onError;
      img.addEventListener('error', onError, {once: true});
      trigger.append(img);
    } else {
      trigger.append(this.thumbPlaceholder());
      wrap.classList.add('is-fallback');
    }
    wrap.append(trigger);
    if (!active && (canPlay || canCompare)) {
      const overlay = el('div', 'h3ctk-thumb-actions');
      const playOverlay = withIcon(button('Play', canPlay ? 'Play this take in the player' : 'This take has no video', (event) => {
        event?.stopPropagation?.();
        if (canPlay && onPlay) onPlay();
      }, 'h3ctk-thumb-play'), 'play', 'Play', {text: true});
      playOverlay.disabled = !canPlay;
      const compareOverlay = withIcon(button(
        'Compare',
        !take?.video ? 'This take has no video'
          : !canCompare ? 'No active take to compare against'
          : 'Compare this take against the active take in split-wipe or side-by-side mode',
        (event) => {
          event?.stopPropagation?.();
          if (canCompare && onCompare) onCompare();
        },
        'h3ctk-thumb-compare',
      ), 'panelLeft', 'Compare', {text: true});
      compareOverlay.disabled = !canCompare;
      overlay.append(playOverlay, compareOverlay);
      wrap.append(overlay);
    }
    return wrap;
  }

  // part: the list's {in_use, takes} for this section, {error} when the list failed, or null. off: why Use and the
  // deletes are off, or ''.
  show(part, off) {
    const showSequenceActions = this.kind === 'box' && this.panel.editor.host.projectAttached !== true;
    this.root.hidden = !part || (!part.error && !part.in_use && !part.takes?.length && !this.note && !showSequenceActions);
    if (this.root.hidden) return;
    setText(this.titleEl, this.patch ? 'Patch takes' : this.bridge ? 'Bridge takes' : 'Clip takes');
    const canCmp = canCompareTakes(this, part);
    this.compareButton.hidden = !canCmp;
    this.viewToggleEl.hidden = !(part.takes?.length > 0);
    const inUse = part.in_use, inUseNodes = [];
    const boxId = this.panel.list?.box ?? this.panel.editor.box()?.id ?? null;
    const boxObj = boxId ? this.panel.editor.state?.boxes?.find((b) => b.id === boxId) : this.panel.editor.box?.();
    const fallbackInUse = this.bridge
      ? (boxId ? this.panel.editor.bridgeStatusOf?.(boxId)?.video : null)
      : this.patch ? null : (boxObj ? this.panel.editor.statusOf?.(boxObj)?.video : null);
    const rawInUseVideo = inUse?.video ?? fallbackInUse ?? null;
    this.inUseTake = inUse ?? null;
    this.inUseVideo = rawInUseVideo?.file ?? (rawInUseVideo?.filename ? rawInUseVideo : null);
    if (inUse) {
      const from = this.kind === 'box' ? fromText(inUse.carried_from, this.panel.editor.selected + 1, part.before) : '';
      const bridgeVideo = this.bridge ? (inUse.video ?? (boxId ? this.panel.editor.bridgeStatusOf?.(boxId)?.video : null)) : null;
      const playActive = this.bridge
        ? (bridgeVideo && boxId ? () => {
          this.root.dispatchEvent(new CustomEvent('h3c-play-bridge',
            {bubbles: true, detail: {box: boxId, autoplay: true}}));
        } : null)
        : this.patch
          ? (inUse.video ? () => this.panel.play(this, inUse, {inUse: true}) : null)
          : (this.inUseVideo ? () => this.panel.play(this, inUse.video ? inUse : {...inUse, video: this.inUseVideo}, {inUse: true}) : null);
      const thumbEl = this.thumb(inUse, {active: true, canPlay: Boolean(playActive), onPlay: playActive});
      const body = el('div', 'h3ctk-card-body');
      const top = el('div', 'h3ctk-card-top');
      const meta = el('div', 'h3ctk-meta');
      if (inUse.imported) {
        meta.append(el('span', 'h3ctk-imported', importedLabel(inUse)), el('span', 'h3ctk-time', when(inUse.created)));
      } else {
        meta.append(el('span', 'h3ctk-time', when(inUse.created)), el('span', 'h3ctk-seed', seedText(inUse.seed)));
      }
      if (from) meta.append(el('span', 'h3ctk-from', from));
      top.append(meta);
      if (this.panel.editor.host.projectAttached !== true) top.append(this.marks(inUse));
      const bottom = el('div', 'h3ctk-card-bottom');
      bottom.append(el('span', 'h3ctk-why active', 'Active'));
      const cardActions = el('div', 'h3ctk-card-actions');
      if (this.bridge) {
        if (bridgeVideo && boxId) {
          cardActions.append(withIcon(button('Play', 'Play the active bridge take in the Studio player', () => {
            this.root.dispatchEvent(new CustomEvent('h3c-play-bridge',
              {bubbles: true, detail: {box: boxId, autoplay: true}}));
          }), 'play', 'Play', {text: true}));
        }
      } else if (this.patch && inUse.video) {
        cardActions.append(withIcon(button('Play', 'Play the active patch take in the Studio player', () => {
          this.panel.play(this, inUse, {inUse: true});
        }), 'play', 'Play', {text: true}));
      }
      if (this.panel.editor.host.projectAttached !== true && this.kind === 'box') {
        const readOnly = this.panel.editor.readOnly?.length > 0;
        const currentOff = off || (readOnly ? (model.readOnlyNote?.(this.panel.editor.readOnly) || 'This Timeline is read-only.') : '');
        const newTake = withIcon(button('New take', currentOff || 'Archive this take and clear the clip to start a new take',
          () => this.panel.clearCurrent(this)), 'plus', 'New take', {text: true});
        newTake.disabled = !!currentOff;
        const removeCurrent = withIcon(button('Delete', currentOff || 'Delete the current take’s files and clear the clip',
          () => this.panel.remove(this, {scope: 'current'}), 'h3ctk-delete'), 'trash', 'Delete');
        removeCurrent.disabled = !!currentOff;
        cardActions.append(newTake, removeCurrent);
      }
      if (cardActions.childNodes.length) bottom.append(cardActions);
      body.append(top, bottom);
      const details = generationLine(inUse.generation);
      if (details) body.append(details);
      inUseNodes.push(thumbEl, body);
    }
    this.inUseEl.hidden = !inUse;
    const rows = (part.takes ?? []).map((take) => this.row(take, off, part.before, Boolean(this.inUseVideo)));
    // The rows' listeners hold the list's takes; while it is the same list, equal markup keeps them.
    if (part !== this.drawnPart || !drawsSame(this.inUseEl, inUseNodes)) this.inUseEl.replaceChildren(...inUseNodes);
    let shown = [...this.rowsEl.children].filter((node) => node !== this.confirmEl);
    if (part !== this.drawnPart || rows.length !== shown.length
      || !rows.every((row, index) => row.isEqualNode(shown[index]))) {
      this.rowsEl.replaceChildren(...rows);
      shown = rows;
    }
    this.drawnPart = part;
    // The question shows where it was asked, since a long list puts the section's end out of view: under the row of
    // its take, under the take in use, or under the section's own buttons.
    const asked = this.confirm?.take == null ? -1 : (part.takes ?? []).findIndex((take) => take.folder === this.confirm.take);
    const above = asked >= 0 ? shown[asked] : this.confirm?.inUse && inUse ? this.inUseEl : this.actions;
    const beside = [...above.parentNode.children];
    if (beside[beside.indexOf(above) + 1] !== this.confirmEl) above.after(this.confirmEl);
    this.actions.hidden = !!part.error || this.panel.editor.host.projectAttached === true;
    this.otherButton.hidden = this.kind === 'box' && !part.in_use && !(part.takes?.length > 0);
    this.otherButton.disabled = !!off;
    this.otherButton.title = off || `Delete every saved take of this ${this.patch ? 'patch' : this.bridge ? 'bridge' : 'clip'}, keeping the take in use`;
    if (this.unusedButton) {
      this.unusedButton.disabled = !!off;
      this.unusedButton.title = off || 'Delete every archived take in this sequence, keeping active and protected takes';
    }
    if (this.unusableButton) {
      this.unusableButton.disabled = !!off;
      this.unusableButton.title = off || 'Delete every saved take in this sequence that can’t be used';
    }
    this.confirmEl.hidden = !this.confirm;
    setText(this.askEl, this.confirm?.text);
    setText(this.yesButton, this.confirm?.label);
    if (this.confirm && this.confirm !== this.shownConfirm) this.confirmEl.scrollIntoView?.({block: 'nearest'});
    this.shownConfirm = this.confirm;
    const note = part.error ? {text: part.error, problem: true} : this.note;
    setText(this.noteEl, note?.text);
    this.noteEl.classList.toggle('problem', !!note?.problem);
    this.noteEl.hidden = !note;
  }

  row(take, off, before = null, hasInUse = false) {
    const panel = this.panel;
    const row = el('div', 'h3ctk-row');
    const why = el('span', 'h3ctk-why', take.usable ? 'Can be used' : `Can’t be used: ${take.why}`);
    why.classList.toggle('problem', !take.usable);
    const play = withIcon(button('Play', take.video ? 'Play this take in the player' : 'This take has no video',
      () => panel.play(this, take)), 'play', 'Play', {text: true});
    play.disabled = !take.video;
    const compare = withIcon(button(
      'Compare',
      !take.video ? 'This take has no video'
        : !hasInUse ? 'No active take to compare against'
        : 'Compare this take against the active take in split-wipe or side-by-side mode',
      () => panel.compare(this, take),
      'h3ctk-compare',
    ), 'panelLeft', 'Compare', {text: true});
    compare.disabled = !take.video || !hasInUse;
    let addToComp = null;
    if (this.kind === 'box') {
      addToComp = withIcon(button(
        'Add to Comp',
        'Add this saved take as a non-destructive comp lane over the active [In, Out] range (or the full clip) — zero GPU render',
        () => panel.addToComp(this, take),
        'h3ctk-add-comp',
      ), 'layers', 'Add to Comp', {text: true});
      addToComp.disabled = panel.editor.readOnly?.length > 0
        || panel.editor.host.projectAttached === true
        || !take.created;
      addToComp.hidden = panel.editor.host.projectAttached === true;
    }
    const use = withIcon(button('Use', off || (take.usable ? 'Put this take in place of the take in use' : why.textContent),
      () => panel.askUse(this, take), 'h3ctk-use'), 'check', 'Use', {text: true});
    use.disabled = !!off || !take.usable;
    const remove = withIcon(button('Delete', off || 'Delete this take’s files',
      () => panel.remove(this, {scope: 'take', take: take.folder}), 'h3ctk-delete'), 'trash', 'Delete');
    remove.disabled = !!off || panel.editor.host.projectAttached === true;
    remove.hidden = panel.editor.host.projectAttached === true;
    const from = this.kind === 'box' ? fromText(take.carried_from, panel.editor.selected + 1, before) : '';
    const top = el('div', 'h3ctk-card-top');
    const meta = el('div', 'h3ctk-meta');
    if (take.imported) {
      meta.append(el('span', 'h3ctk-imported', importedLabel(take)), el('span', 'h3ctk-time', when(take.created)));
    } else {
      meta.append(el('span', 'h3ctk-time', when(take.created)), el('span', 'h3ctk-seed', seedText(take.seed)));
    }
    if (from) meta.append(el('span', 'h3ctk-from', from));
    top.append(meta);
    if (panel.editor.host.projectAttached !== true) top.append(this.marks(take));
    const bottom = el('div', 'h3ctk-card-bottom');
    const cardActions = el('div', 'h3ctk-card-actions');
    cardActions.append(play, compare, ...(addToComp ? [addToComp] : []), use, remove);
    bottom.append(why, cardActions);
    const thumbEl = this.thumb(take, {
      active: false,
      canPlay: Boolean(take.video),
      onPlay: () => panel.play(this, take),
      canCompare: Boolean(take.video && hasInUse),
      onCompare: () => panel.compare(this, take),
    });
    const body = el('div', 'h3ctk-card-body');
    body.append(top, bottom);
    const details = generationLine(take.generation);
    if (details) body.append(details);
    row.append(thumbEl, body);
    return row;
  }

  // Five stars (pressing the current rating clears it) and a short tag, saved with the render's time.
  marks(take) {
    const rating = take.rating ?? 0;
    const wrap = el('span', 'h3ctk-marks');
    wrap.title = marksText(rating, take.tag) || 'Not rated';
    const stars = el('span', 'h3ctk-stars');
    stars.setAttribute('role', 'group');
    stars.setAttribute('aria-label', 'Take rating');
    for (let n = 1; n <= 5; n += 1) {
      const star = el('button', 'h3ctk-star', n <= rating ? '★' : '☆');
      star.type = 'button';
      star.title = n === rating ? 'Clear the rating' : `Rate ${n} of 5`;
      star.setAttribute('aria-label', star.title);
      star.setAttribute('aria-pressed', String(n <= rating));
      star.addEventListener('click', (event) => {
        event.preventDefault();
        this.panel.rate(this, take, n === rating ? 0 : n, take.tag ?? '');
      });
      stars.append(star);
    }
    const tag = el('input', 'h3ct-input h3ctk-tag');
    tag.value = take.tag ?? '';
    tag.maxLength = 40;
    tag.placeholder = 'tag';
    tag.setAttribute('aria-label', 'Take tag');
    tag.title = 'A short tag for this take, such as wide or best smile';
    tag.addEventListener('change', () => this.panel.rate(this, take, rating, tag.value));
    wrap.append(stars, tag);
    return wrap;
  }
}

export class TakesPanel {
  // editor: the Timeline editor, whose host's takes(action, body) sends the takes requests.
  // options.target: 'box' (default: clip + bridge sections) or 'patch' (single patch takes section inside PatchInspector).
  constructor(editor, {target = 'box'} = {}) {
    injectStyle();
    this.editor = editor;
    this.targetKind = target === 'patch' ? 'patch' : 'box';
    this.ticket = 0;
    this.asked = null;
    this.list = null;
    this.loadingBox = null;
    this._listAbortShielded = false;
    this.shownBox = null;
    this.patchTarget = null;
    this.shownPatch = null;
    if (this.targetKind === 'patch') {
      this.patchSection = new Section(this, 'patch');
      this.boxSection = null;
      this.bridgeSection = null;
      this.root = this.patchSection.root;
      this.bridgeRoot = null;
    } else {
      this.boxSection = new Section(this, 'box');
      this.bridgeSection = new Section(this, 'bridge');
      this.patchSection = null;
      this.root = this.boxSection.root;
      this.bridgeRoot = this.bridgeSection.root;
    }
  }

  statusKey(boxId, status) {
    const editor = this.editor;
    const box = editor.box()?.id === boxId ? editor.box() : editor.state?.boxes?.find((item) => item.id === boxId);
    const boxStatus = (box && editor.statusOf?.(box)) ?? status.boxes?.find((item) => item.id === boxId) ?? null;
    const bridgeStatus = editor.bridgeStatusOf?.(boxId) ?? status.bridges?.find((item) => item.box === boxId) ?? null;
    return stringifyJSON([boxStatus, bridgeStatus, Boolean(status.busy)]);
  }

  // Asks for the list once per fresh status slice and box on Takes or the legacy Box tab.
  render() {
    if (this.targetKind === 'patch') {
      if (this.patchTarget) this.renderPatch(this.patchTarget.boxId, this.patchTarget.patchId);
      return;
    }
    const editor = this.editor;
    const box = editor.box();
    if (typeof editor.host.takes !== 'function' || !box) {
      this.root.hidden = this.bridgeRoot.hidden = true;
      return;
    }
    const active = editor.activeTab === 'takes' || editor.activeTab === 'box';
    if (!active && this.listAbort && !this._listAbortShielded) {
      this.listAbort.abort();
      this.listAbort = null;
      this.asked = null;
    }
    const status = editor.stale ? null : editor.status;
    if (active && !this._listAbortShielded && status?.ok === true && !status.unavailable) {
      const key = this.statusKey(box.id, status);
      if (this.asked?.box !== box.id || this.asked?.key !== key) {
        this.ask(box.id, status, key);
      }
    }
    this.show();
  }

  // Asks for the list of takes for patch `patchId` on box `boxId` inside PatchInspector.
  renderPatch(boxId, patchId) {
    if (!this.patchSection) return;
    const editor = this.editor;
    this.patchTarget = boxId && patchId ? {boxId, patchId} : null;
    if (typeof editor.host.takes !== 'function' || !this.patchTarget) {
      if (this.listAbort && !this._listAbortShielded) {
        this.listAbort.abort();
        this.listAbort = null;
        this.asked = null;
      }
      this.patchSection.root.hidden = true;
      return;
    }
    const status = editor.stale ? null : editor.status;
    if (!this._listAbortShielded && status?.ok === true && !status.unavailable) {
      const key = this.statusKey(boxId, status);
      if (this.asked?.box !== boxId || this.asked?.patch !== patchId || this.asked?.key !== key) {
        this.askPatch(boxId, patchId, status, key);
      }
    }
    this.showPatch();
  }

  async ask(boxId, status = this.editor.status, key = status?.ok && !status.unavailable ? this.statusKey(boxId, status) : null, {shield = false} = {}) {
    this.listAbort?.abort();
    const controller = this.listAbort = new AbortController();
    this._listAbortShielded = Boolean(shield);
    const ticket = ++this.ticket;
    this.asked = {status, box: boxId, key};
    this.loadingBox = boxId;
    this.editor.syncTakesEmpty?.();
    let found;
    try {
      found = await this.editor.host.takes('list', {box: boxId}, {signal: controller.signal});
    } finally {
      if (this.listAbort === controller) {
        this.listAbort = null;
        this._listAbortShielded = false;
      }
      if (ticket === this.ticket) {
        this.loadingBox = null;
        this.editor.syncTakesEmpty?.();
      }
    }
    if (ticket !== this.ticket || controller.signal.aborted || found?.aborted) return;
    this.list = {box: boxId, found};
    this.show();
    this.root.dispatchEvent(new CustomEvent('h3c-takes-listed', {bubbles:true}));
  }

  async askPatch(boxId, patchId, status = this.editor.status, key = status?.ok && !status.unavailable ? this.statusKey(boxId, status) : null, {shield = false} = {}) {
    this.listAbort?.abort();
    const controller = this.listAbort = new AbortController();
    this._listAbortShielded = Boolean(shield);
    const ticket = ++this.ticket;
    this.asked = {status, box: boxId, patch: patchId, key};
    this.loadingBox = `${boxId}:${patchId}`;
    let found;
    try {
      found = await this.editor.host.takes('list', {box: boxId, patch: patchId}, {signal: controller.signal});
    } finally {
      if (this.listAbort === controller) {
        this.listAbort = null;
        this._listAbortShielded = false;
      }
      if (ticket === this.ticket) this.loadingBox = null;
    }
    if (ticket !== this.ticket || controller.signal.aborted || found?.aborted) return;
    this.list = {box: boxId, patch: patchId, found};
    this.showPatch();
    this.root.dispatchEvent(new CustomEvent('h3c-takes-listed', {bubbles: true}));
  }

  show() {
    if (this.targetKind === 'patch') return this.showPatch();
    const editor = this.editor;
    const box = editor.box();
    if (this.shownBox !== box?.id) {
      this.shownBox = box?.id;
      for (const section of [this.boxSection, this.bridgeSection]) section.confirm = section.note = null;
    }
    const found = this.list?.box === box?.id ? this.list.found : null;
    // While the status catches up, Use and the deletes stay as the last one left them and a press says to wait:
    // switching them off and on for every edit restyles the whole ComfyUI page twice.
    const statusError = !editor.stale
      ? (editor.status?.ok === false ? editor.status.error : editor.status?.unavailable || '')
      : '';
    const off = editor.status?.ok !== true
      ? (statusError || WAIT)
      : statusError ? statusError : found?.busy ? BUSY : '';
    for (const section of [this.boxSection, this.bridgeSection]) {
      if (section.note?.text === WAIT && !editor.stale) section.note = null;
    }
    this.boxSection.show(found && (found.ok ? found.box : {error: found.error}), off);
    this.bridgeSection.show(found?.ok ? found.bridge : null, off);
  }

  showPatch() {
    if (!this.patchSection) return;
    const editor = this.editor;
    const target = this.patchTarget;
    const key = target ? `${target.boxId}:${target.patchId}` : null;
    if (this.shownPatch !== key) {
      this.shownPatch = key;
      this.patchSection.confirm = this.patchSection.note = null;
    }
    const found = target && this.list?.box === target.boxId && this.list?.patch === target.patchId
      ? this.list.found : null;
    const statusError = !editor.stale
      ? (editor.status?.ok === false ? editor.status.error : editor.status?.unavailable || '')
      : '';
    const off = editor.status?.ok !== true
      ? (statusError || WAIT)
      : statusError ? statusError : found?.busy ? BUSY : '';
    if (this.patchSection.note?.text === WAIT && !editor.stale) this.patchSection.note = null;
    const part = found ? (found.ok ? found.patch : {error: found.error}) : null;
    this.patchSection.show(part, off);
  }

  setNote(section, boxId, text, problem = false, patchId = null) {
    const displayText = problem ? formatUserError(text, 'Takes unavailable.') : text;
    if (section.patch) {
      if (this.patchTarget?.boxId !== boxId || (patchId && this.patchTarget?.patchId !== patchId)) return;
      section.note = {text: displayText, problem};
      this.showPatch();
      return;
    }
    if (this.editor.box()?.id !== boxId) return;
    section.note = {text: displayText, problem};
    this.show();
  }

  syncViewMode(mode, source = null) {
    for (const section of [this.boxSection, this.bridgeSection, this.patchSection]) {
      if (section && section !== source && section.viewMode !== mode) {
        section.setViewMode(mode, {persist: false, sync: false});
      }
    }
  }

  play(section, take, {inUse = false} = {}) {
    const boxId = this.list.box;
    const idx = this.editor.state.boxes.findIndex((b) => b.id === boxId);
    const number = (idx >= 0 ? idx : this.editor.selected) + 1;
    const label = section.patch
      ? `Clip ${number} · patch ${this.list.patch} · take rendered ${when(take.created)} · ${seedText(take.seed)}`
      : take.imported
        ? `Clip ${number} · ${importedLabel(take)} · ${when(take.created)}`
        : `${section.bridge ? `Bridge before clip ${number}` : `Clip ${number}`} · take rendered ${when(take.created)}`
          + ` · ${seedText(take.seed)}`;
    section.root.dispatchEvent(new CustomEvent('h3c-play-take', {bubbles: true,
      detail: {box: boxId, bridge: section.bridge, ...(section.patch ? {patch: this.list.patch} : {}),
        ...(inUse ? {inUse: true} : {}),
        take: take.folder ?? null, created: take.created ?? null,
        video: take.video, label, autoplay: true}}));
  }

  compareSection(section) {
    const candidates = resolveSectionCandidates(section);
    if (candidates.length < 2) return null;
    const {indexA, indexB} = pickDefaultPair(candidates);
    const takeB = candidates[indexB]?.take ?? null;
    if (!takeB?.video) return null;
    return this.compare(section, takeB, {candidates, indexA, indexB});
  }

  compare(section, take, {candidates = null, indexA = null, indexB = null} = {}) {
    if (!take?.video) return null;
    const resolvedCandidates = Array.isArray(candidates) ? candidates : resolveSectionCandidates(section);
    const pair = (Number.isInteger(indexA) && Number.isInteger(indexB))
      ? {indexA, indexB}
      : pickDefaultPair(resolvedCandidates, take);
    const candA = resolvedCandidates[pair.indexA] ?? null;
    const boxId = this.list?.box ?? this.editor.box()?.id ?? null;
    const idx = this.editor.state.boxes.findIndex((b) => b.id === boxId);
    const number = (idx >= 0 ? idx : this.editor.selected) + 1;
    const label = section.patch
      ? `Clip ${number} · patch ${this.list.patch} · take rendered ${when(take.created)} · ${seedText(take.seed)}`
      : take.imported
        ? `Clip ${number} · ${importedLabel(take)} · ${when(take.created)}`
        : `${section.bridge ? `Bridge before clip ${number}` : `Clip ${number}`} · take rendered ${when(take.created)}`
          + ` · ${seedText(take.seed)}`;
    const inUseTake = candA?.take ?? section.inUseTake ?? null;
    const inUseLabel = inUseTake
      ? (inUseTake.imported ? `A · Active (${importedLabel(inUseTake)})`
        : `A · Active · ${seedText(inUseTake.seed)}`)
      : 'A · Active';
    const detail = {
      box: boxId,
      bridge: Boolean(section.bridge),
      ...(section.patch ? {patch: this.list.patch} : {}),
      take: take.folder ?? null,
      created: take.created ?? null,
      seed: take.seed,
      usable: Boolean(take.usable),
      video: take.video,
      inUseVideo: candA?.video ?? section.inUseVideo ?? null,
      label,
      inUseLabel,
      autoplay: false,
      ...(resolvedCandidates.length >= 2 ? {
        candidates: resolvedCandidates,
        indexA: pair.indexA,
        indexB: pair.indexB,
      } : {}),
    };
    section.root.dispatchEvent(new CustomEvent('h3c-compare-take', {
      bubbles: true,
      detail,
    }));
    return detail;
  }

  // Adds a saved clip take as a non-destructive `kind: 'take'` patch over the active [In, Out] range (or the full clip)
  // with zero GPU render.
  addToComp(section, take) {
    const editor = this.editor;
    if (editor.readOnly?.length || editor.promptDraftsReady?.() === false || !take?.created) return null;
    const boxId = this.list?.box ?? editor.box()?.id;
    const boxIndex = editor.state.boxes.findIndex((box) => box.id === boxId);
    if (boxIndex < 0) return null;
    const box = editor.state.boxes[boxIndex];
    const rendered = model.renderedFrames(editor.state, boxIndex);
    if (!(rendered > 0)) return null;
    let inFrame = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    let outFrame = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
    const range = editor.activeRange?.();
    if (range) {
      const cls = editor.classifyActiveRange?.(range);
      if (cls?.kind === 'clip' && cls.boxIndex === boxIndex && cls.localOut > cls.localIn) {
        inFrame = cls.localIn;
        outFrame = cls.localOut;
      }
    }
    if (outFrame <= inFrame) {
      inFrame = 0;
      outFrame = rendered;
    }
    try {
      const outcome = commitWithUndoToast(editor, () => model.addPatch(editor.state, boxIndex, {
        kind: 'take',
        in_frame: inFrame,
        out_frame: outFrame,
        source_take: take.created,
      }, {bypassOverlapping: true}), {
        toast: () => `Added take to comp on Clip ${boxIndex + 1} (f${inFrame}–f${outFrame})`,
      });
      if (!outcome.committed) return null;
      const patchId = outcome.result;
      this.setNote(section, boxId, `Added take rendered ${when(take.created)} to comp (f${inFrame}–f${outFrame}).`);
      return patchId;
    } catch (error) {
      this.setNote(section, boxId, formatUserError(error, 'Could not add take to comp.'), true);
      return null;
    }
  }

  // Whether a press must wait for the status, saying so.
  waiting(section) {
    if (this.editor.stale) this.setNote(section, this.list.box, WAIT, false, this.list.patch ?? null);
    return this.editor.stale;
  }

  askUse(section, take) {
    if (this.waiting(section)) return;
    const warnings = (section.bridge || section.patch) ? [] : this.list.found.box.warnings ?? [];
    if (!warnings.length) return this.use(section, take);
    section.confirm = {text: warnings.join(' '), label: 'Use this take', take: take.folder, go: () => this.use(section, take)};
    this.show();
  }

  // The posted Timeline gives the take its seed; the editor's own state takes the seed once the take is in place.
  async use(section, take) {
    const editor = this.editor;
    const boxId = this.list.box;
    const patchId = section.patch ? this.list.patch : null;
    const target = (state) => {
      if (section.patch) {
        const box = state.boxes.find((item) => item.id === boxId);
        return box?.patches?.find((item) => item.id === patchId) ?? null;
      }
      return section.bridge
        ? state.bridges?.find((bridge) => bridge.before === boxId)
        : state.boxes.find((box) => box.id === boxId);
    };
    const timeline = parseJSON(model.serialize(editor.state));
    const postedTarget = target(timeline);
    if (!postedTarget) return;
    if (take.seed !== undefined) postedTarget.seed = take.seed;
    if (section.patch) delete postedTarget.active_take;
    else if (!section.bridge) {
      delete postedTarget.source_take;
      delete postedTarget.source_box;
      delete postedTarget.freeze;
    }
    section.confirm = null;
    // The Studio keeps plain keys from ComfyUI, so a Use pressed from the keyboard comes with no click that records the
    // edits before it, such as Render box's new seed. Unless they are recorded first, the Use's Undo also undoes them.
    editor.host.undoStep?.();
    const requestBody = section.patch
      ? {box: boxId, patch: patchId, take: take.folder, created: take.created, timeline: stringifyJSON(timeline)}
      : {box: boxId, bridge: section.bridge, take: take.folder, created: take.created, timeline: stringifyJSON(timeline)};
    await this.change(section, 'use', requestBody, (found) => {
      if (!found?.ok) return this.setNote(section, boxId, found?.error ?? 'Takes unavailable.', true, patchId);
      const activeKey = section.patch ? `patch:${patchId}` : section.bridge ? `bridge:${boxId}` : boxId;
      editor.host.setActiveTake?.(activeKey, take.created ?? found.created ?? null);
      const live = target(editor.state);
      if (live) {
        if (take.seed !== undefined) live.seed = take.seed;
        if (section.patch) delete live.active_take;
        else if (!section.bridge) {
          delete live.source_take;
          delete live.source_box;
          delete live.freeze;
          if (found.box_patch) applyTakeBoxPatch(live, found.box_patch, editor.state);
        }
      }
      editor.commit();
      editor.host.undoStep?.();
      const number = editor.state.boxes.findIndex((box) => box.id === boxId) + 1;
      const who = section.patch ? `Patch ${patchId}` : section.bridge ? `The bridge before clip ${number}` : `Clip ${number}`;
      const what = take.imported
        ? `the imported video${take.source_name ? ` (${take.source_name})` : ''}`
        : `the take rendered ${when(take.created)}`;
      this.setNote(section, boxId, `${who} now uses ${what}.`, false, patchId);
      if (section.patch) this.askPatch(boxId, patchId);
    });
  }

  async rate(section, take, rating, tag) {
    const boxId = this.list.box;
    const patchId = section.patch ? this.list.patch : null;
    const found = await this.editor.host.takes('rate', {created: take.created, rating, tag});
    if (!found?.ok) return this.setNote(section, boxId, found?.error ?? 'Takes unavailable.', true, patchId);
    if (section.patch) {
      if (this.patchTarget?.boxId === boxId && this.patchTarget?.patchId === patchId) this.askPatch(boxId, patchId);
    } else if (this.editor.box()?.id === boxId) {
      this.ask(boxId);
    }
  }

  _clearClipSourceState(boxId) {
    const editor = this.editor;
    if (editor.readOnly?.length) return false;
    const live = editor.state?.boxes?.find((box) => box.id === boxId);
    if (!live) return false;
    const hadFields = 'source_take' in live || 'source_box' in live || 'freeze' in live
      || 'imported' in live || 'import_name' in live;
    if (!hadFields) return false;
    editor.host.undoStep?.();
    delete live.source_take;
    delete live.source_box;
    delete live.freeze;
    delete live.imported;
    delete live.import_name;
    editor.commit();
    editor.host.undoStep?.();
    return true;
  }

  _needsListAsk(boxId) {
    if (this.editor.box()?.id !== boxId) return false;
    const status = this.editor.stale ? null : this.editor.status;
    if (status?.ok === true && !status.unavailable) {
      const key = this.statusKey(boxId, status);
      if (this.asked?.box === boxId && this.asked?.key === key) return false;
    }
    return true;
  }

  async clearCurrent(section) {
    if (this.editor.readOnly?.length || this.waiting(section)) return;
    const boxId = this.list.box;
    section.confirm = null;
    this.editor.host.undoStep?.();
    await this.change(section, 'clear', {box: boxId}, async (found) => {
      if (!found?.ok) return this.setNote(section, boxId, found?.error ?? 'Takes unavailable.', true);
      this.editor.host.setActiveTake?.(boxId, null);
      const clearedFields = this._clearClipSourceState(boxId);
      if (!clearedFields) {
        this.editor.host.recordTakeHistory?.();
        this.editor.host.undoStep?.();
      }
      await this.editor.host.refresh?.();
      const number = this.editor.state.boxes.findIndex((box) => box.id === boxId) + 1;
      const msg = found.archived
        ? `Clip ${number} cleared for a new take; previous take moved to Takes.`
        : `Clip ${number} is ready for a new take.`;
      return this.setNote(section, boxId, msg, false);
    });
    if (this._needsListAsk(boxId)) this.ask(boxId);
  }

  // Counts what a delete would remove, then asks before removing it.
  async remove(section, request) {
    if (request.scope === 'current' && this.editor.readOnly?.length) return;
    if (this.waiting(section)) return;
    const boxId = this.list.box;
    const patchId = section.patch ? this.list.patch : null;
    const otherTarget = section.patch ? {box: boxId, patch: patchId} : {box: boxId, bridge: section.bridge};
    const body = {
      ...request,
      ...(request.scope === 'other' ? otherTarget : {}),
      ...(request.scope === 'current' ? {box: boxId} : {}),
    };
    const found = await this.editor.host.takes('delete', {...body, apply: false});
    if (!found?.ok) return this.setNote(section, boxId, found?.error ?? 'Takes unavailable.', true, patchId);
    const protectedCount = Number(found.protected_by_checkpoints) || 0;
    const backendProtectedNote = typeof found.protected_note === 'string' && found.protected_note.trim()
      ? found.protected_note.trim() : '';
    const protectedNote = protectedCount > 0
      ? ` (${protectedCount} ${protectedCount === 1 ? 'take' : 'takes'} protected by checkpoints)` : '';
    if (!found.count) {
      if (request.scope === 'current' && protectedCount > 0) {
        return this.setNote(section, boxId,
          'Can’t delete the current take: it is referenced by a checkpoint, split clip, or comp. Use New take instead to clear the clip while keeping the take.',
          false, patchId);
      }
      return this.setNote(section, boxId,
        request.scope === 'current'
          ? 'No current take to delete.'
          : backendProtectedNote
            ? `No takes to delete. ${backendProtectedNote}`
            : `No takes to delete${protectedNote}.`,
        false, patchId);
    }
    const keptNote = backendProtectedNote
      ? ` ${backendProtectedNote}`
      : protectedCount > 0
        ? ` ${protectedCount} ${protectedCount === 1 ? 'take' : 'takes'} protected by checkpoints will be kept.` : '';
    const askText = request.scope === 'current'
      ? `Delete current take (${size(found.bytes)})? This can’t be undone.`
      : `Delete ${counted(found)}? This can’t be undone.${keptNote}`;
    section.confirm = {text: askText, label: 'Delete', take: request.scope === 'take' ? request.take : null,
      inUse: request.scope === 'current', go: () => this.removeNow(section, boxId, body, patchId)};
    if (section.patch) this.showPatch();
    else this.show();
  }

  async removeNow(section, boxId, body, patchId = null) {
    section.confirm = null;
    await this.change(section, 'delete', {...body, apply: true}, async (found) => {
      if (!found?.ok) return this.setNote(section, boxId, found?.error ?? 'Takes unavailable.', true, patchId);
      if (body.scope === 'current') {
        if (found.count > 0) {
          this.editor.host.setActiveTake?.(boxId, null);
          this._clearClipSourceState(boxId);
          await this.editor.host.refresh?.();
          return this.setNote(section, boxId, `Deleted current take (${size(found.bytes)}).`, false, patchId);
        }
        if (Number(found.protected_by_checkpoints) > 0) {
          return this.setNote(section, boxId,
            'Can’t delete the current take: it is referenced by a checkpoint, split clip, or comp. Use New take instead to clear the clip while keeping the take.',
            false, patchId);
        }
      }
      const protectedCount = Number(found.protected_by_checkpoints) || 0;
      const backendProtectedNote = typeof found.protected_note === 'string' && found.protected_note.trim()
        ? found.protected_note.trim() : '';
      const protectedNote = protectedCount > 0
        ? ` (${protectedCount} ${protectedCount === 1 ? 'take' : 'takes'} protected by checkpoints kept)` : '';
      const msg = backendProtectedNote
        ? `Deleted ${counted(found)}. ${backendProtectedNote}`
        : `Deleted ${counted(found)}${protectedNote}.`;
      return this.setNote(section, boxId, msg, false, patchId);
    });
    if (section.patch) {
      if (this.patchTarget?.boxId === boxId && this.patchTarget?.patchId === patchId) this.askPatch(boxId, patchId);
    } else if (body.scope === 'current' ? this._needsListAsk(boxId) : this.editor.box()?.id === boxId) {
      this.ask(boxId);
    }
  }

  // A request that moves or removes take files: the player lets go of its video first, and takes it back after.
  async change(section, action, body, done) {
    if (section.patch) this.showPatch();
    else this.show();
    const detail = {
      action,
      scope: body?.scope ?? null,
      boxId: body?.box ?? this.list?.box ?? null,
      bridge: Boolean(body?.bridge ?? section.bridge),
      patchId: body?.patch ?? (section.patch ? this.list?.patch ?? null : null),
      take: body?.take ?? null,
      created: body?.created ?? null,
    };
    section.root.dispatchEvent(new CustomEvent('h3c-takes-changing', {bubbles: true, detail}));
    try {
      await done(await this.editor.host.takes(action, body));
    } finally {
      section.root.dispatchEvent(new CustomEvent('h3c-takes-changed', {bubbles: true, detail}));
    }
  }
}
