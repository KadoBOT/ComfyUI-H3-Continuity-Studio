// Visual Memory mini SVG schematics, drag-to-connect picker, and SVG pill sizing helpers.
// Zero ComfyUI dependencies; compatible with both real browsers and tests/web/fake_dom.mjs.

import * as tracks from './h3c_tracks.mjs?v=b260649e5924';
import { createModalFocusManager } from './h3c_focus_trap.mjs?v=b350e23a78be';
import { ensureThemeStyle } from './h3c_theme.mjs?v=51de5e61ad5a';

const SVG_NS = 'http://www.w3.org/2000/svg';
const STYLE_ID = 'h3c-mem-diagrams-style';
const MAX_PINNED_MEMORIES = 3;
const FPS = 24;

export const MEMORY_MODES = Object.freeze([
  Object.freeze({
    id: 'scene',
    title: 'Whole scene',
    shortTitle: 'Scene',
    phrase: 'the scene',
    accent: '#56cc8a',
    summary: 'Carries look and staging from scene start through earlier shots.',
  }),
  Object.freeze({
    id: 'scene_tail',
    title: 'End of previous',
    shortTitle: 'End of prev',
    phrase: 'the end of the clip before',
    accent: '#56cc8a',
    summary: 'Looks only at the closing frames right before this cut.',
  }),
  Object.freeze({
    id: 'cast',
    title: 'Cast memory',
    shortTitle: 'Cast',
    phrase: 'the Cast',
    accent: '#b48ef0',
    summary: 'Recalls recurring characters and places across cuts.',
  }),
  Object.freeze({
    id: 'selected',
    title: 'Pinned moment',
    shortTitle: 'Pinned',
    phrase: 'moments I choose',
    accent: '#8ee068',
    summary: 'Pins up to 3 specific frames from earlier clips.',
  }),
  Object.freeze({
    id: 'off',
    title: 'Off',
    shortTitle: 'Off',
    phrase: 'nothing',
    accent: '#7a849c',
    summary: 'Fresh clip with no backward visual memory.',
  }),
]);

export const MEMORY_MODE_MAP = Object.freeze(
  Object.fromEntries(MEMORY_MODES.map((entry) => [entry.id, entry])),
);

function isRecord(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function createEl(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = String(text);
  return node;
}

function createSvg(tag, attrs = {}) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value != null) node.setAttribute(key, String(value));
  }
  return node;
}

function clampFrame(frame, frames) {
  const maxFrame = Math.max(0, Math.floor(Number(frames) || 1) - 1);
  const parsed = Number.isFinite(Number(frame)) ? Math.round(Number(frame)) : 0;
  return Math.max(0, Math.min(maxFrame, parsed));
}

function formatSeconds(frame) {
  return `${(Math.max(0, Number(frame) || 0) / FPS).toFixed(2)}s`;
}

// ---------------------------------------------------------------------------
// Scoped dark-room stylesheet (injected once per document)
// ---------------------------------------------------------------------------

const STYLES = `
.h3cmd-row {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 7px 9px;
  border-radius: 8px;
  border: 1px solid rgba(255,255,255,0.08);
  background: rgba(255,255,255,0.025);
  color: var(--h3c-text);
  text-align: left;
  cursor: pointer;
  font: inherit;
  transition: background 110ms ease, border-color 110ms ease;
  box-sizing: border-box;
}
.h3cmd-row:hover:not(:disabled) {
  background: rgba(255,255,255,0.06);
  border-color: rgba(255,255,255,0.2);
}
.h3cmd-row:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-memory-pin);
  outline-offset: var(--h3c-focus-offset);
}
.h3cmd-row.is-active {
  background: rgba(255,255,255,0.075);
  border-color: var(--h3cmd-accent, var(--h3c-memory-pin));
  box-shadow: inset 0 0 0 1px rgba(255,255,255,0.04);
}
.h3cmd-row.is-compact {
  gap: 8px;
  padding: 5px 7px;
  border-radius: 7px;
}
.h3cmd-row:disabled,
.h3cmd-row.is-disabled {
  opacity: 0.44;
  cursor: not-allowed;
}
.h3cmd-diag-wrap {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 2px;
  border-radius: var(--h3c-control-radius);
  background: var(--h3c-surface-recessed);
  border: 1px solid rgba(255,255,255,0.06);
}
.h3cmd-svg {
  display: block;
  overflow: visible;
}
.h3cmd-row-copy {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.h3cmd-row-top {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.h3cmd-row-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--h3c-text-strong);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.h3cmd-row.is-compact .h3cmd-row-title {
  font-size: 11.5px;
}
.h3cmd-row-sub {
  font-size: 10.5px;
  line-height: 1.3;
  color: var(--h3c-text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
}
.h3cmd-badge {
  flex: 0 0 auto;
  font-size: 9.5px;
  font-weight: 600;
  line-height: 15px;
  padding: 0 6px;
  border-radius: 999px;
  white-space: nowrap;
}
.h3cmd-badge.is-rec {
  color: var(--h3c-success-text);
  background: rgba(142,224,104,0.16);
  border: 1px solid rgba(142,224,104,0.48);
}
.h3cmd-badge.is-active {
  color: var(--h3c-text-strong);
  background: rgba(255,255,255,0.12);
  border: 1px solid rgba(255,255,255,0.26);
}
.h3cmd-badge.is-reason {
  color: var(--h3b-muted);
  background: rgba(255,255,255,0.06);
  border: 1px solid rgba(255,255,255,0.12);
}
.h3cmd-popover {
  position: absolute;
  z-index: 60;
  width: 344px;
  max-width: calc(100% - 16px);
  padding: 11px;
  border-radius: var(--h3c-dialog-radius);
  background: var(--h3c-surface);
  border: 1px solid var(--h3c-border-strong);
  box-shadow: var(--h3c-dialog-shadow);
  color: var(--h3c-text);
  display: flex;
  flex-direction: column;
  gap: 9px;
  box-sizing: border-box;
}
.h3cmd-pop-hd {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.h3cmd-pop-title-wrap {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
  flex: 1;
}
.h3cmd-pop-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--h3c-text-strong);
  line-height: 1.25;
}
.h3cmd-pop-pair {
  display: flex;
  align-items: center;
  gap: 6px;
}
.h3cmd-clip-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 7px 2px 3px;
  border-radius: var(--h3c-control-radius);
  background: var(--h3c-surface-recessed);
  border: 1px solid var(--h3c-border);
  font-size: 10.5px;
  font-weight: 600;
  color: var(--h3c-text);
}
.h3cmd-clip-thumb {
  width: 28px;
  height: 16px;
  border-radius: 3px;
  object-fit: cover;
  background: var(--h3c-surface-elevated);
  display: block;
}
.h3cmd-clip-thumb-ph {
  width: 28px;
  height: 16px;
  border-radius: 3px;
  background: linear-gradient(135deg, var(--h3c-surface-hover), var(--h3c-surface-low));
  border: 1px solid rgba(255,255,255,0.08);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 9px;
  color: var(--h3c-text-subtle);
}
.h3cmd-pair-arrow {
  font-size: 11px;
  color: var(--h3c-memory-pin);
  font-weight: 700;
}
.h3cmd-pop-close {
  flex: 0 0 auto;
  width: 24px;
  height: 24px;
  border-radius: var(--h3c-control-radius);
  border: 1px solid transparent;
  background: transparent;
  color: var(--h3c-text-muted);
  cursor: pointer;
  font-size: 15px;
  line-height: 1;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.h3cmd-pop-close:hover {
  background: var(--h3b-hover);
  color: var(--h3c-text-strong);
}
.h3cmd-mode-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.h3cmd-subpanel {
  margin-top: 2px;
  padding: 9px;
  border-radius: 8px;
  background: var(--h3c-surface-recessed);
  border: 1px solid var(--h3c-border);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.h3cmd-subpanel[hidden] {
  display: none;
}
.h3cmd-sub-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.h3cmd-sub-label {
  font-size: 10.5px;
  font-weight: 600;
  color: var(--h3c-text-muted);
}
.h3cmd-preset-btn {
  padding: 3px 8px;
  border-radius: 999px;
  border: 1px solid var(--h3b-line);
  background: var(--h3b-bg);
  color: var(--h3c-text);
  font: inherit;
  font-size: 10.5px;
  font-weight: 600;
  cursor: pointer;
}
.h3cmd-preset-btn:hover {
  background: var(--h3b-hover);
}
.h3cmd-preset-btn.is-active {
  color: var(--h3c-memory-pin-ink);
  background: var(--h3c-memory-pin);
  border-color: var(--h3c-memory-pin);
}
.h3cmd-range {
  flex: 1 1 110px;
  accent-color: var(--h3c-memory-pin);
  margin: 0;
}
.h3cmd-num {
  width: 58px;
  padding: 3px 6px;
  border-radius: var(--h3c-control-radius);
  border: 1px solid var(--h3c-border-control);
  background: var(--h3c-surface-low);
  color: var(--h3c-text-strong);
  font: inherit;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}
.h3cmd-sec {
  font-size: 10.5px;
  color: var(--h3c-text-muted);
  font-variant-numeric: tabular-nums;
  min-width: 36px;
}
.h3cmd-input,
.h3cmd-select {
  width: 100%;
  padding: 5px 8px;
  border-radius: var(--h3c-control-radius);
  border: 1px solid var(--h3c-border-control);
  background: var(--h3c-surface-low);
  color: var(--h3c-text-strong);
  font: inherit;
  font-size: 11.5px;
  box-sizing: border-box;
}
.h3cmd-actions {
  display: flex;
  justify-content: flex-end;
  gap: 6px;
}
.h3cmd-btn {
  padding: 5px 11px;
  border-radius: var(--h3c-control-radius);
  border: 1px solid var(--h3b-line);
  background: var(--h3b-bg);
  color: var(--h3b-text);
  font: inherit;
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
}
.h3cmd-btn:hover {
  background: var(--h3b-hover);
  border-color: var(--h3b-hover-line);
}
.h3cmd-btn.is-primary {
  background: var(--h3c-memory-pin);
  border-color: var(--h3c-memory-pin);
  color: var(--h3c-memory-pin-ink);
}
.h3cmd-btn.is-primary:hover {
  background: var(--h3c-memory-pin-hover);
}
.h3cmd-btn.is-cast {
  background: var(--h3c-memory-cast);
  border-color: var(--h3c-memory-cast);
  color: var(--h3c-memory-cast-ink);
}
.h3cmd-btn.is-cast:hover {
  background: var(--h3c-memory-cast-hover);
}
`;

function ensureStyles() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head) return;
  if (document.getElementById?.(STYLE_ID)) return;
  const style = createEl('style');
  style.id = STYLE_ID;
  style.textContent = STYLES;
  document.head.append(style);
}

// ---------------------------------------------------------------------------
// 1. SVG Pill label fitting & accurate width measurement
// ---------------------------------------------------------------------------

/**
 * Cleanly truncates an SVG memory-wire pill label to at most `maxChars` characters,
 * appending an ellipsis ('…') when shortened.
 */
export function fitSvgPillLabel(text, maxChars = 28) {
  const clean = String(text ?? '').replace(/\s+/g, ' ').trim();
  const limit = Math.max(2, Math.floor(Number(maxChars) || 28));
  if (clean.length <= limit) return clean;
  let cut = clean.slice(0, limit - 1).replace(/[\s·,:;(\[-]+$/g, '');
  if (!cut) cut = clean.slice(0, limit - 1);
  return `${cut}…`;
}

/**
 * Estimates the pixel width of an SVG memory-wire pill with generous breathing room
 * so wide uppercase letters, arrows, and parenthetical names never clip against the stroke.
 */
export function measureSvgPillWidth(
  text,
  { minWidth = 54, maxWidth = 220, fontSize = 10, padX = 10 } = {},
) {
  const str = String(text ?? '');
  const fs = Math.max(6, Number(fontSize) || 10);
  const px = Math.max(0, Number(padX) || 0);
  let units = 0;
  for (const ch of str) {
    if (ch === ' ') units += 0.34;
    else if (/[ilI1.,:;|\u00b7'!`\[\]()]/.test(ch)) units += 0.38;
    else if (/[WM@#%&]/.test(ch)) units += 0.90;
    else if (ch === '…') units += 0.86;
    else if (/[←→↔—–]/.test(ch)) units += 0.78;
    else if (/[A-Z0-9]/.test(ch)) units += 0.70;
    else if (/[mw]/.test(ch)) units += 0.80;
    else if (/[fjrt]/.test(ch)) units += 0.44;
    else units += 0.60;
  }
  const raw = Math.ceil(units * fs + px * 2 + 6);
  const lo = Math.max(0, Math.floor(Number(minWidth) || 0));
  const hi = Math.max(lo, Math.floor(Number(maxWidth) || raw));
  return Math.max(lo, Math.min(hi, raw));
}

// ---------------------------------------------------------------------------
// 2. Mini SVG timeline schematics (viewBox 0 0 96 36, crisp explicit vectors)
// ---------------------------------------------------------------------------

/**
 * Builds a distinctive mini timeline schematic `<svg>` illustrating how an H3
 * visual memory mode routes visual context from earlier clip(s) into the target clip.
 */
export function renderMemoryModeDiagram(mode, { width = 96, height = 36 } = {}) {
  const w = Math.max(32, Math.round(Number(width) || 96));
  const h = Math.max(16, Math.round(Number(height) || 36));
  const id = MEMORY_MODE_MAP[mode] ? mode : 'off';

  const svg = createSvg('svg', {
    class: `h3cmd-svg is-mode-${id}`,
    width: w,
    height: h,
    viewBox: '0 0 96 36',
    'aria-hidden': 'true',
    'data-memory-diagram': id,
  });

  // Subtle dark timeline baseline
  svg.append(createSvg('line', {
    x1: 3, y1: 31, x2: 93, y2: 31,
    stroke: 'rgba(255,255,255,0.09)', 'stroke-width': 1,
  }));

  if (id === 'scene') {
    // 3 sequential filmstrip clips with continuous glowing emerald band from scene start through earlier shots into target
    svg.append(createSvg('rect', {
      x: 4, y: 14, width: 21, height: 15, rx: 2.5,
      fill: 'rgba(86,204,138,0.16)', stroke: 'rgba(86,204,138,0.6)', 'stroke-width': 1.1,
    }));
    // Scene-start anchor bar on Clip 1 frame 0
    svg.append(createSvg('rect', {
      x: 5.5, y: 16, width: 2.5, height: 11, rx: 1,
      fill: '#56cc8a',
    }));
    svg.append(createSvg('rect', {
      x: 29, y: 14, width: 22, height: 15, rx: 2.5,
      fill: 'rgba(86,204,138,0.12)', stroke: 'rgba(86,204,138,0.48)', 'stroke-width': 1.1,
    }));
    // Target clip (brighter border)
    svg.append(createSvg('rect', {
      x: 68, y: 13, width: 24, height: 17, rx: 2.5,
      fill: 'rgba(86,204,138,0.22)', stroke: '#56cc8a', 'stroke-width': 1.4,
    }));
    // Soft glow under the scene continuity ribbon
    svg.append(createSvg('path', {
      d: 'M 7 14 L 7 7 Q 7 4 10 4 L 76 4 Q 79 4 79 7 L 79 11',
      fill: 'none', stroke: 'rgba(86,204,138,0.28)', 'stroke-width': 4.5, 'stroke-linecap': 'round',
    }));
    // Crisp main ribbon + feed stem from middle clip
    svg.append(createSvg('path', {
      d: 'M 7 14 L 7 7 Q 7 4 10 4 L 76 4 Q 79 4 79 7 L 79 11',
      fill: 'none', stroke: '#56cc8a', 'stroke-width': 1.8, 'stroke-linecap': 'round',
    }));
    svg.append(createSvg('path', {
      d: 'M 40 14 L 40 4',
      fill: 'none', stroke: 'rgba(86,204,138,0.8)', 'stroke-width': 1.4,
    }));
    svg.append(createSvg('circle', { cx: 7, cy: 14, r: 2.1, fill: '#a9f0c4' }));
    svg.append(createSvg('circle', { cx: 40, cy: 14, r: 1.8, fill: '#56cc8a' }));
    // Arrowhead landing on target clip top edge
    svg.append(createSvg('path', { d: 'M 75.5 9.2 L 79 13.4 L 82.5 9.2 Z', fill: '#56cc8a' }));
    return svg;
  }

  if (id === 'scene_tail') {
    // 2 adjacent clips separated by a vertical cut; ONLY the closing tail sliver of clip 1 glows and arches across
    svg.append(createSvg('rect', {
      x: 6, y: 13, width: 36, height: 17, rx: 2.5,
      fill: '#1b2030', stroke: 'rgba(255,255,255,0.2)', 'stroke-width': 1.1,
    }));
    // Highlighted closing tail sliver on Clip 1
    svg.append(createSvg('rect', {
      x: 33.5, y: 14, width: 7.5, height: 15, rx: 1.5,
      fill: 'rgba(86,204,138,0.42)', stroke: '#56cc8a', 'stroke-width': 1,
    }));
    // Crisp cut line between clips
    svg.append(createSvg('line', {
      x1: 47, y1: 11, x2: 47, y2: 31,
      stroke: 'rgba(255,255,255,0.28)', 'stroke-width': 1, 'stroke-dasharray': '2 2',
    }));
    // Target clip
    svg.append(createSvg('rect', {
      x: 52, y: 13, width: 38, height: 17, rx: 2.5,
      fill: 'rgba(86,204,138,0.18)', stroke: '#56cc8a', 'stroke-width': 1.4,
    }));
    // Short glowing dashed arc leaping from the tail sliver right across the cut
    svg.append(createSvg('path', {
      d: 'M 37.5 13 C 39 3.5, 56 3.5, 58.5 11.5',
      fill: 'none', stroke: 'rgba(86,204,138,0.28)', 'stroke-width': 4, 'stroke-linecap': 'round',
    }));
    svg.append(createSvg('path', {
      d: 'M 37.5 13 C 39 3.5, 56 3.5, 58.5 11.5',
      fill: 'none', stroke: '#56cc8a', 'stroke-width': 1.8, 'stroke-dasharray': '3 2.5', 'stroke-linecap': 'round',
    }));
    svg.append(createSvg('circle', { cx: 37.5, cy: 13.5, r: 2, fill: '#a9f0c4' }));
    svg.append(createSvg('path', { d: 'M 55 9.8 L 59.3 13.3 L 61.2 8.2 Z', fill: '#56cc8a' }));
    return svg;
  }

  if (id === 'cast') {
    // Earlier clip + muted cut gap + target clip; glowing purple character/place badge nodes arch OVER the gap
    svg.append(createSvg('rect', {
      x: 4, y: 14, width: 28, height: 16, rx: 2.5,
      fill: 'rgba(180,142,240,0.14)', stroke: 'rgba(180,142,240,0.58)', 'stroke-width': 1.1,
    }));
    // Intervening unrelated clip / cut gap (dim dashed outline)
    svg.append(createSvg('rect', {
      x: 37, y: 16, width: 20, height: 13, rx: 2,
      fill: 'rgba(255,255,255,0.03)', stroke: 'rgba(255,255,255,0.16)', 'stroke-width': 1, 'stroke-dasharray': '2.5 2',
    }));
    // Target clip
    svg.append(createSvg('rect', {
      x: 62, y: 13, width: 30, height: 17, rx: 2.5,
      fill: 'rgba(180,142,240,0.2)', stroke: '#b48ef0', 'stroke-width': 1.4,
    }));
    // Two glowing cast-entity nodes in Clip 1 (character + place)
    svg.append(createSvg('circle', { cx: 13, cy: 22, r: 3.1, fill: '#b48ef0', stroke: '#dfc8ff', 'stroke-width': 0.9 }));
    svg.append(createSvg('rect', { x: 20.5, y: 19.3, width: 5.4, height: 5.4, rx: 1.4, fill: '#9268dc', stroke: '#dfc8ff', 'stroke-width': 0.9 }));
    // Twin smooth violet arcs leaping over the intervening clip into target
    svg.append(createSvg('path', {
      d: 'M 13 18.8 C 20 1.5, 66 1.5, 73 11.2',
      fill: 'none', stroke: '#b48ef0', 'stroke-width': 1.7, 'stroke-linecap': 'round',
    }));
    svg.append(createSvg('path', {
      d: 'M 23.2 19.2 C 30 6.2, 70 6.2, 81 11.4',
      fill: 'none', stroke: 'rgba(223,200,255,0.75)', 'stroke-width': 1.3, 'stroke-linecap': 'round',
    }));
    // Matching target badges + arrowheads
    svg.append(createSvg('path', { d: 'M 69.8 9.8 L 73.8 13.2 L 75.8 8.3 Z', fill: '#b48ef0' }));
    svg.append(createSvg('circle', { cx: 74, cy: 22, r: 2.4, fill: 'rgba(180,142,240,0.65)', stroke: '#dfc8ff', 'stroke-width': 0.8 }));
    svg.append(createSvg('rect', { x: 79.5, y: 19.8, width: 4.4, height: 4.4, rx: 1.1, fill: 'rgba(180,142,240,0.5)', stroke: '#dfc8ff', 'stroke-width': 0.8 }));
    return svg;
  }

  if (id === 'selected') {
    // Earlier clip with frame ticks + sharp golden vertical pin marker + lime curved arrow to target clip
    svg.append(createSvg('rect', {
      x: 4, y: 13, width: 38, height: 17, rx: 2.5,
      fill: '#1b2030', stroke: 'rgba(142,224,104,0.45)', 'stroke-width': 1.1,
    }));
    // Subtle film-frame ticks along earlier clip bottom
    for (const tx of [10, 16, 22, 28, 34]) {
      svg.append(createSvg('line', {
        x1: tx, y1: 26, x2: tx, y2: 29.5,
        stroke: 'rgba(255,255,255,0.16)', 'stroke-width': 1,
      }));
    }
    // Target clip
    svg.append(createSvg('rect', {
      x: 56, y: 13, width: 36, height: 17, rx: 2.5,
      fill: 'rgba(142,224,104,0.18)', stroke: '#8ee068', 'stroke-width': 1.4,
    }));
    // Crisp golden vertical frame pin inside earlier clip
    svg.append(createSvg('line', {
      x1: 23, y1: 9.5, x2: 23, y2: 30,
      stroke: '#f1c25b', 'stroke-width': 2, 'stroke-linecap': 'round',
    }));
    // Pin diamond head
    svg.append(createSvg('path', {
      d: 'M 23 4.8 L 26.2 8.2 L 23 11.6 L 19.8 8.2 Z',
      fill: '#f1c25b', stroke: '#fff3cf', 'stroke-width': 0.7,
    }));
    // Curved lime arrow sweeping directly from pin head to target clip
    svg.append(createSvg('path', {
      d: 'M 26.5 8 C 38 3, 58 3.5, 65.5 11.5',
      fill: 'none', stroke: 'rgba(142,224,104,0.28)', 'stroke-width': 4, 'stroke-linecap': 'round',
    }));
    svg.append(createSvg('path', {
      d: 'M 26.5 8 C 38 3, 58 3.5, 65.5 11.5',
      fill: 'none', stroke: '#8ee068', 'stroke-width': 1.8, 'stroke-linecap': 'round',
    }));
    svg.append(createSvg('path', { d: 'M 62 10.2 L 66.5 13.3 L 67.8 8 Z', fill: '#8ee068' }));
    return svg;
  }

  // 'off': 2 clean slate clips separated by a sharp diagonal break slash (fresh start, no wire)
  svg.append(createSvg('rect', {
    x: 6, y: 13, width: 34, height: 17, rx: 2.5,
    fill: '#191e2b', stroke: 'rgba(122,132,156,0.42)', 'stroke-width': 1.1,
  }));
  svg.append(createSvg('rect', {
    x: 56, y: 13, width: 34, height: 17, rx: 2.5,
    fill: '#1e2434', stroke: 'rgba(152,162,186,0.62)', 'stroke-width': 1.2,
  }));
  svg.append(createSvg('line', {
    x1: 44.5, y1: 29, x2: 51.5, y2: 11,
    stroke: '#8a95ae', 'stroke-width': 1.9, 'stroke-linecap': 'round',
  }));
  svg.append(createSvg('line', {
    x1: 42.5, y1: 21, x2: 53.5, y2: 21,
    stroke: 'rgba(122,132,156,0.32)', 'stroke-width': 1, 'stroke-dasharray': '2 2',
  }));
  return svg;
}

// ---------------------------------------------------------------------------
// 3. Pure H3 scene/cast applicability & state mutation
// ---------------------------------------------------------------------------

function sceneStartIndex(state, laterIdx) {
  const indices = tracks.trackIndices(state, laterIdx);
  const pos = indices.indexOf(laterIdx);
  if (pos < 0) return { indices, pos: -1, startPos: -1, earlierPos: -1 };
  let startPos = 0;
  for (let p = 0; p <= pos; p++) {
    const item = state.boxes[indices[p]];
    if ((item?.cut && item?.new_scene) || item?.plate_changes?.length) startPos = p;
  }
  return { indices, pos, startPos };
}

function collectBoxEntityIds(box) {
  const ids = new Set();
  if (!isRecord(box)) return ids;
  if (isRecord(box.schedule)) {
    if (Array.isArray(box.schedule.entities)) {
      for (const id of box.schedule.entities) if (typeof id === 'string' && id) ids.add(id);
    }
    if (typeof box.schedule.place === 'string' && box.schedule.place) ids.add(box.schedule.place);
  }
  if (isRecord(box.cast)) {
    for (const id of Object.values(box.cast)) if (typeof id === 'string' && id) ids.add(id);
  }
  return ids;
}

function resolveCastContext(state, earlierBox, laterBox) {
  const entities = Array.isArray(state?.bible?.entities)
    ? state.bible.entities.filter((e) => isRecord(e) && typeof e.id === 'string' && e.id)
    : [];
  const hasBible = isRecord(state?.bible) && entities.length > 0;
  const earlierIds = collectBoxEntityIds(earlierBox);
  const laterIds = collectBoxEntityIds(laterBox);

  const shared = [];
  const onLater = [];
  const onEarlier = [];
  const rest = [];

  for (const entity of entities) {
    const item = {
      id: entity.id,
      name: String(entity.name || entity.id),
      kind: String(entity.kind || 'character'),
      shared: earlierIds.has(entity.id) && laterIds.has(entity.id),
    };
    if (item.shared) shared.push(item);
    else if (laterIds.has(entity.id)) onLater.push(item);
    else if (earlierIds.has(entity.id)) onEarlier.push(item);
    else rest.push(item);
  }

  return {
    hasBible,
    sharedEntities: shared,
    availableEntities: [...shared, ...onLater, ...onEarlier, ...rest],
  };
}

function isEarlierClip(state, earlierIdx, laterIdx, ti = null) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  if (
    !Number.isInteger(earlierIdx) || !Number.isInteger(laterIdx)
    || earlierIdx < 0 || laterIdx < 0
    || earlierIdx >= boxes.length || laterIdx >= boxes.length
    || earlierIdx === laterIdx
  ) {
    return false;
  }
  if (tracks.enabled(state)) {
    const index = ti ?? tracks.buildIndex(state);
    const earlierP = index.placements[earlierIdx];
    const laterP = index.placements[laterIdx];
    if (earlierP && laterP) {
      if (earlierP.track === laterP.track) return earlierP.start < laterP.start;
      return earlierIdx < laterIdx;
    }
  }
  return earlierIdx < laterIdx;
}

/**
 * Pure function returning ordered visual memory mode options for linking
 * `earlierIdx` (source clip) -> `laterIdx` (target clip).
 */
export function applicableMemoryModes(state, earlierIdx, laterIdx) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  const ti = tracks.enabled(state) ? tracks.buildIndex(state) : null;
  if (!isEarlierClip(state, earlierIdx, laterIdx, ti)) {
    return [];
  }

  const earlierBox = boxes[earlierIdx];
  const laterBox = boxes[laterIdx];
  const { indices, pos, startPos } = sceneStartIndex(state, laterIdx);
  const earlierPos = indices.indexOf(earlierIdx);
  const sameTrack = earlierPos >= 0 && earlierPos < pos;
  const isAdjacentOnTrack = sameTrack && earlierPos === pos - 1;
  const isAdjacentIndex = earlierIdx === laterIdx - 1;
  const isAdjacent = tracks.enabled(state) ? isAdjacentOnTrack : isAdjacentIndex;
  const laterStartsNewScene = Boolean((laterBox.cut && laterBox.new_scene) || laterBox.plate_changes?.length);
  const inSameScene = sameTrack && startPos <= earlierPos && startPos < pos;

  const castCtx = resolveCastContext(state, earlierBox, laterBox);
  const targetAlreadySelected = laterBox.memory === 'selected';

  // Recommended mode heuristic:
  // - Non-adjacent link or target already using `selected`: recommend `selected` (Pinned moment)
  // - Adjacent same-scene link: recommend `cast` when shared cast entities exist, else `scene_tail`
  // - Adjacent across a new_scene break: recommend `cast` if shared cast exists, else `selected`
  let recommendedId = 'selected';
  if (targetAlreadySelected) {
    recommendedId = 'selected';
  } else if (!isAdjacent) {
    recommendedId = castCtx.sharedEntities.length > 0 && !targetAlreadySelected ? 'selected' : 'selected';
  } else if (inSameScene) {
    recommendedId = castCtx.sharedEntities.length > 0 ? 'cast' : 'scene_tail';
  } else if (castCtx.sharedEntities.length > 0) {
    recommendedId = 'cast';
  }

  const selectedDef = MEMORY_MODE_MAP.selected;
  const castDef = MEMORY_MODE_MAP.cast;
  const tailDef = MEMORY_MODE_MAP.scene_tail;
  const sceneDef = MEMORY_MODE_MAP.scene;

  const existingPin = Array.isArray(laterBox.memories)
    ? laterBox.memories.find((m) => isRecord(m) && m.box === earlierBox.id)
    : null;

  const selectedEntry = {
    id: 'selected',
    mode: 'selected',
    title: selectedDef.title,
    shortTitle: selectedDef.shortTitle,
    accent: selectedDef.accent,
    summary: selectedDef.summary,
    applicable: true,
    disabled: false,
    recommended: recommendedId === 'selected',
    reason: '',
    detail: existingPin
      ? `Update pinned frame f${existingPin.frame} from Clip ${earlierIdx + 1}`
      : `Pin a specific frame from Clip ${earlierIdx + 1}`,
    sharedEntities: [],
    availableEntities: [],
  };

  let castDetail = castDef.summary;
  if (castCtx.sharedEntities.length > 0) {
    const names = castCtx.sharedEntities.slice(0, 3).map((e) => e.name).join(', ');
    const more = castCtx.sharedEntities.length > 3 ? ` +${castCtx.sharedEntities.length - 3}` : '';
    castDetail = `Shared cast: ${names}${more}`;
  } else if (castCtx.hasBible) {
    castDetail = 'Uses your Cast schedule (optional frame pin on a Cast entry).';
  } else {
    castDetail = 'No Cast bible yet — falls back to scene until Cast entries are added.';
  }

  const castApplicable = sameTrack;
  const castReason = 'Same track only';
  const castEntry = {
    id: 'cast',
    mode: 'cast',
    title: castDef.title,
    shortTitle: castDef.shortTitle,
    accent: castDef.accent,
    summary: castDef.summary,
    applicable: castApplicable,
    disabled: !castApplicable,
    recommended: castApplicable && recommendedId === 'cast',
    reason: castApplicable ? '' : castReason,
    detail: castApplicable ? castDetail : castReason,
    sharedEntities: castCtx.sharedEntities,
    availableEntities: castCtx.availableEntities,
  };

  const tailApplicable = isAdjacent && inSameScene;
  const tailReason = !isAdjacent
    ? 'Adjacent clip only'
    : (laterStartsNewScene ? 'Same scene only' : 'Adjacent clip only');

  const tailEntry = {
    id: 'scene_tail',
    mode: 'scene_tail',
    title: tailDef.title,
    shortTitle: tailDef.shortTitle,
    accent: tailDef.accent,
    summary: tailDef.summary,
    applicable: tailApplicable,
    disabled: !tailApplicable,
    recommended: tailApplicable && recommendedId === 'scene_tail',
    reason: tailApplicable ? '' : tailReason,
    detail: tailApplicable
      ? `Carries closing frames of Clip ${earlierIdx + 1} across the cut.`
      : tailReason,
    sharedEntities: [],
    availableEntities: [],
  };

  const sceneApplicable = inSameScene;
  const sceneReason = !sameTrack ? 'Same scene only' : 'Same scene only';

  const sceneEntry = {
    id: 'scene',
    mode: 'scene',
    title: sceneDef.title,
    shortTitle: sceneDef.shortTitle,
    accent: sceneDef.accent,
    summary: sceneDef.summary,
    applicable: sceneApplicable,
    disabled: !sceneApplicable,
    recommended: sceneApplicable && recommendedId === 'scene',
    reason: sceneApplicable ? '' : sceneReason,
    detail: sceneApplicable
      ? `Remembers scene start through Clip ${earlierIdx + 1}.`
      : sceneReason,
    sharedEntities: [],
    availableEntities: [],
  };

  // Order: recommended first, then other applicable options, then disabled options
  const raw = isAdjacent
    ? [tailEntry, sceneEntry, castEntry, selectedEntry]
    : [selectedEntry, castEntry, sceneEntry, tailEntry];

  return raw.sort((a, b) => {
    if (a.recommended !== b.recommended) return a.recommended ? -1 : 1;
    if (a.disabled !== b.disabled) return a.disabled ? 1 : -1;
    return 0;
  });
}

/**
 * Pure state mutator applying a visual memory connection from `earlierIdx` -> `laterIdx`.
 * Validates scene/track boundaries via `applicableMemoryModes` and safely preserves
 * unrelated pins on `laterBox.memories`.
 */
export function applyMemoryConnection(
  state,
  { earlierIdx, laterIdx, mode, frame = null, label = '', pinEntityId = null } = {},
) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  if (!isEarlierClip(state, earlierIdx, laterIdx)) {
    throw new RangeError('applyMemoryConnection requires earlierIdx to precede laterIdx within state.boxes');
  }
  if (!MEMORY_MODE_MAP[mode]) {
    throw new Error(`Unknown visual memory mode: ${mode}`);
  }

  const earlierBox = boxes[earlierIdx];
  const laterBox = boxes[laterIdx];
  const earlierFrames = Math.max(1, Number(earlierBox.frames) || 1);

  if (mode === 'off') {
    const changed = laterBox.memory !== 'off';
    laterBox.memory = 'off';
    return { mode: 'off', earlierId: earlierBox.id, laterId: laterBox.id, frame: null, label: '', pinEntityId: null, changed };
  }

  const options = applicableMemoryModes(state, earlierIdx, laterIdx);
  const opt = options.find((entry) => entry.id === mode);
  if (opt && opt.disabled) {
    throw new Error(`Memory mode "${mode}" is not applicable here: ${opt.reason || 'unavailable'}`);
  }

  if (mode === 'selected') {
    const defaultFrame = Math.max(0, Math.floor((earlierFrames - 1) / 2));
    const clamped = clampFrame(frame == null ? defaultFrame : frame, earlierFrames);
    const cleanLabel = String(label ?? '').trim();
    laterBox.memory = 'selected';
    if (!Array.isArray(laterBox.memories)) laterBox.memories = [];
    const existingIdx = laterBox.memories.findIndex((m) => isRecord(m) && m.box === earlierBox.id);
    const entry = { box: earlierBox.id, frame: clamped, label: cleanLabel };
    if (existingIdx >= 0) {
      laterBox.memories[existingIdx] = entry;
    } else {
      if (laterBox.memories.length >= MAX_PINNED_MEMORIES) {
        laterBox.memories.shift();
      }
      laterBox.memories.push(entry);
    }
    return {
      mode: 'selected',
      earlierId: earlierBox.id,
      laterId: laterBox.id,
      frame: clamped,
      label: cleanLabel,
      pinEntityId: null,
      changed: true,
    };
  }

  if (mode === 'cast') {
    laterBox.memory = 'cast';
    let appliedEntityId = null;
    let clamped = null;
    if (typeof pinEntityId === 'string' && pinEntityId && Array.isArray(state?.bible?.entities)) {
      const entity = state.bible.entities.find((e) => isRecord(e) && e.id === pinEntityId);
      if (entity) {
        const defaultPin = Math.max(0, earlierFrames - 5);
        clamped = clampFrame(frame == null ? defaultPin : frame, earlierFrames);
        if (!Array.isArray(entity.pins)) entity.pins = [];
        const pinIdx = entity.pins.findIndex((p) => isRecord(p) && p.box === earlierBox.id);
        const pinRec = { box: earlierBox.id, frame: clamped };
        if (pinIdx >= 0) entity.pins[pinIdx] = pinRec;
        else entity.pins.push(pinRec);
        appliedEntityId = entity.id;
      }
    }
    return {
      mode: 'cast',
      earlierId: earlierBox.id,
      laterId: laterBox.id,
      frame: clamped,
      label: '',
      pinEntityId: appliedEntityId,
      changed: true,
    };
  }

  // 'scene' | 'scene_tail'
  const changed = laterBox.memory !== mode;
  laterBox.memory = mode;
  return {
    mode,
    earlierId: earlierBox.id,
    laterId: laterBox.id,
    frame: null,
    label: '',
    pinEntityId: null,
    changed,
  };
}

// ---------------------------------------------------------------------------
// 4. Reusable interactive row (for Composer Remembers menu AND Connect Popover)
// ---------------------------------------------------------------------------

/**
 * Returns a crisp interactive `<button>` row pairing a mini SVG mode schematic
 * with plain-language title, subtitle, and status badge.
 */
export function buildMemoryDiagramRow(
  mode,
  {
    active = false,
    disabled = false,
    recommended = false,
    reason = '',
    title = null,
    subtitle = null,
    compact = false,
    onClick = null,
  } = {},
) {
  ensureStyles();
  const def = MEMORY_MODE_MAP[mode] ?? MEMORY_MODE_MAP.off;
  const rowTitle = title != null ? String(title) : def.title;
  const rowSub = subtitle != null ? String(subtitle) : (disabled && reason ? reason : def.summary);

  const btn = createEl('button', 'h3cmd-row');
  btn.type = 'button';
  btn.dataset.memoryMode = def.id;
  btn.setAttribute('aria-pressed', active ? 'true' : 'false');
  btn.style['--h3cmd-accent'] = def.accent;
  if (active) btn.classList.add('is-active');
  if (compact) btn.classList.add('is-compact');
  if (disabled) {
    btn.disabled = true;
    btn.classList.add('is-disabled');
  }
  btn.title = disabled && reason ? `${rowTitle} — ${reason}` : `${rowTitle}: ${rowSub}`;

  const diagWrap = createEl('span', 'h3cmd-diag-wrap');
  diagWrap.append(renderMemoryModeDiagram(def.id, {
    width: compact ? 76 : 92,
    height: compact ? 30 : 36,
  }));

  const copy = createEl('span', 'h3cmd-row-copy');
  const top = createEl('span', 'h3cmd-row-top');
  top.append(createEl('span', 'h3cmd-row-title', rowTitle));

  if (disabled && reason) {
    top.append(createEl('span', 'h3cmd-badge is-reason', reason));
  } else if (active) {
    top.append(createEl('span', 'h3cmd-badge is-active', 'Active'));
  } else if (recommended) {
    top.append(createEl('span', 'h3cmd-badge is-rec', 'Recommended'));
  }

  copy.append(top);
  if (rowSub) {
    copy.append(createEl('span', 'h3cmd-row-sub', rowSub));
  }

  btn.append(diagWrap, copy);

  if (typeof onClick === 'function') {
    btn.addEventListener('click', (event) => {
      if (btn.disabled) return;
      onClick(event, def.id);
    });
  }

  return btn;
}

// ---------------------------------------------------------------------------
// 5. Drag-to-Connect Drop-Target Visual Memory Picker Popover
// ---------------------------------------------------------------------------

function makeClipChip(index, thumbUrl) {
  const chip = createEl('span', 'h3cmd-clip-chip');
  if (thumbUrl) {
    const img = createEl('img', 'h3cmd-clip-thumb');
    img.src = thumbUrl;
    img.alt = `Clip ${index + 1}`;
    chip.append(img);
  } else {
    chip.append(createEl('span', 'h3cmd-clip-thumb-ph', `#${index + 1}`));
  }
  chip.append(createEl('span', '', `Clip ${index + 1}`));
  return chip;
}

/**
 * Builds and positions the drop-target Visual Memory Picker popover for linking
 * `earlierIdx` -> `laterIdx`. Clamps cleanly within `container` bounds and handles
 * Escape / outside-click cancellation without leaking listeners.
 */
export function buildMemoryConnectPopover({
  state,
  earlierIdx,
  laterIdx,
  anchorRect = null,
  container = null,
  getThumbUrl = null,
  onApply = null,
  onCancel = null,
} = {}) {
  ensureStyles();

  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  const earlierBox = boxes[earlierIdx];
  const laterBox = boxes[laterIdx];
  const earlierFrames = Math.max(1, Number(earlierBox?.frames) || 1);
  const maxFrame = Math.max(0, earlierFrames - 1);
  const midFrame = Math.floor(maxFrame / 2);

  const options = applicableMemoryModes(state, earlierIdx, laterIdx);
  const existingPin = Array.isArray(laterBox?.memories)
    ? laterBox.memories.find((m) => isRecord(m) && m.box === earlierBox?.id)
    : null;

  const pop = createEl('div', 'h3cmd-popover');
  pop.setAttribute('role', 'dialog');
  pop.setAttribute('aria-modal', 'true');
  pop.setAttribute('aria-label', `Clip ${laterIdx + 1} remembers Clip ${earlierIdx + 1}`);
  pop.tabIndex = -1;
  pop.dataset.earlierIdx = String(earlierIdx);
  pop.dataset.laterIdx = String(laterIdx);

  let closed = false;
  const cleanups = [];
  const focusTrap = createModalFocusManager({
    container: pop,
    fallbackFocus: () => container,
  });

  function close({ notifyCancel = false } = {}) {
    if (closed) return;
    closed = true;
    for (const fn of cleanups) {
      try { fn(); } catch { /* ignore */ }
    }
    cleanups.length = 0;
    pop.remove();
    focusTrap.deactivate({ restoreFocus: true });
    if (notifyCancel) onCancel?.();
  }

  function submit(payload) {
    if (closed) return;
    close({ notifyCancel: false });
    onApply?.({
      earlierIdx,
      laterIdx,
      mode: payload.mode,
      frame: payload.frame ?? null,
      label: payload.label ?? '',
      pinEntityId: payload.pinEntityId ?? null,
    });
  }

  // Header: "Clip N remembers Clip M" + miniature clip chips + close button
  const hd = createEl('div', 'h3cmd-pop-hd');
  const titleWrap = createEl('div', 'h3cmd-pop-title-wrap');
  titleWrap.append(createEl('div', 'h3cmd-pop-title', `Clip ${laterIdx + 1} remembers Clip ${earlierIdx + 1}`));

  const pair = createEl('div', 'h3cmd-pop-pair');
  const earlierThumb = typeof getThumbUrl === 'function' ? getThumbUrl(earlierIdx) : null;
  const laterThumb = typeof getThumbUrl === 'function' ? getThumbUrl(laterIdx) : null;
  pair.append(
    makeClipChip(earlierIdx, earlierThumb),
    createEl('span', 'h3cmd-pair-arrow', '→'),
    makeClipChip(laterIdx, laterThumb),
  );
  titleWrap.append(pair);

  const closeBtn = createEl('button', 'h3cmd-pop-close', '×');
  closeBtn.type = 'button';
  closeBtn.setAttribute('aria-label', 'Cancel');
  closeBtn.title = 'Cancel (Esc)';
  closeBtn.addEventListener('click', () => close({ notifyCancel: true }));

  hd.append(titleWrap, closeBtn);
  pop.append(hd);

  // Sub-panel for `selected` (Pinned moment)
  const selectedSub = createEl('div', 'h3cmd-subpanel');
  selectedSub.dataset.subpanel = 'selected';
  selectedSub.hidden = true;

  let currentFrame = clampFrame(existingPin ? existingPin.frame : midFrame, earlierFrames);

  const presetRow = createEl('div', 'h3cmd-sub-row');
  presetRow.append(createEl('span', 'h3cmd-sub-label', `Clip ${earlierIdx + 1} frame`));
  const presets = [
    { key: 'start', label: 'Start', frame: 0 },
    { key: 'middle', label: 'Middle', frame: midFrame },
    { key: 'end', label: 'End', frame: maxFrame },
  ];
  const presetBtns = [];
  for (const preset of presets) {
    const pBtn = createEl('button', 'h3cmd-preset-btn', preset.label);
    pBtn.type = 'button';
    pBtn.dataset.preset = preset.key;
    pBtn.dataset.frame = String(preset.frame);
    pBtn.title = `Frame ${preset.frame} (${formatSeconds(preset.frame)})`;
    presetRow.append(pBtn);
    presetBtns.push({ btn: pBtn, frame: preset.frame });
  }

  const sliderRow = createEl('div', 'h3cmd-sub-row');
  const rangeIn = createEl('input', 'h3cmd-range');
  rangeIn.type = 'range';
  rangeIn.min = '0';
  rangeIn.max = String(maxFrame);
  rangeIn.step = '1';
  rangeIn.value = String(currentFrame);
  rangeIn.setAttribute('aria-label', 'Pinned frame');

  const numIn = createEl('input', 'h3cmd-num');
  numIn.type = 'number';
  numIn.min = '0';
  numIn.max = String(maxFrame);
  numIn.step = '1';
  numIn.value = String(currentFrame);
  numIn.setAttribute('aria-label', 'Pinned frame number');

  const secOut = createEl('span', 'h3cmd-sec', formatSeconds(currentFrame));
  sliderRow.append(rangeIn, numIn, secOut);

  function syncFrame(next) {
    currentFrame = clampFrame(next, earlierFrames);
    rangeIn.value = String(currentFrame);
    numIn.value = String(currentFrame);
    secOut.textContent = formatSeconds(currentFrame);
    for (const item of presetBtns) {
      item.btn.classList.toggle('is-active', item.frame === currentFrame);
    }
  }
  for (const item of presetBtns) {
    item.btn.addEventListener('click', () => syncFrame(item.frame));
  }
  rangeIn.addEventListener('input', () => syncFrame(rangeIn.value));
  numIn.addEventListener('input', () => syncFrame(numIn.value));
  numIn.addEventListener('change', () => syncFrame(numIn.value));
  syncFrame(currentFrame);

  const labelIn = createEl('input', 'h3cmd-input');
  labelIn.type = 'text';
  labelIn.maxLength = 60;
  labelIn.value = String(existingPin?.label ?? '');
  labelIn.placeholder = 'Optional note (e.g. jacket, lighting, doorway)';
  labelIn.setAttribute('aria-label', 'Pinned moment label');

  const selActions = createEl('div', 'h3cmd-actions');
  const selCancelBtn = createEl('button', 'h3cmd-btn', 'Cancel');
  selCancelBtn.type = 'button';
  selCancelBtn.addEventListener('click', () => close({ notifyCancel: true }));

  const selApplyBtn = createEl('button', 'h3cmd-btn is-primary', 'Link memory');
  selApplyBtn.type = 'button';
  selApplyBtn.dataset.action = 'apply-selected';
  const applySelected = () => submit({
    mode: 'selected',
    frame: currentFrame,
    label: labelIn.value.trim(),
    pinEntityId: null,
  });
  selApplyBtn.addEventListener('click', applySelected);
  const onEnterSubmit = (event) => {
    if (event.key === 'Enter') {
      event.preventDefault?.();
      applySelected();
    }
  };
  numIn.addEventListener('keydown', onEnterSubmit);
  labelIn.addEventListener('keydown', onEnterSubmit);

  selActions.append(selCancelBtn, selApplyBtn);
  selectedSub.append(presetRow, sliderRow, labelIn, selActions);

  // Optional sub-panel for `cast` when bible entities exist
  const castOpt = options.find((o) => o.id === 'cast');
  const castEntities = castOpt?.availableEntities ?? [];
  const castSub = createEl('div', 'h3cmd-subpanel');
  castSub.dataset.subpanel = 'cast';
  castSub.hidden = true;

  let castSelect = null;
  let castFrame = clampFrame(Math.max(0, earlierFrames - 5), earlierFrames);
  if (castEntities.length > 0) {
    const castLabel = createEl('span', 'h3cmd-sub-label', `Optional Cast pin on Clip ${earlierIdx + 1}`);
    castSelect = createEl('select', 'h3cmd-select');
    castSelect.setAttribute('aria-label', 'Cast entity to pin');
    const noneOpt = createEl('option', '', 'Use Cast schedule (no new frame pin)');
    noneOpt.value = '';
    castSelect.append(noneOpt);
    for (const ent of castEntities) {
      const optEl = createEl(
        'option',
        '',
        ent.shared ? `${ent.name} (${ent.kind} · shared)` : `${ent.name} (${ent.kind})`,
      );
      optEl.value = ent.id;
      castSelect.append(optEl);
    }
    if (castOpt?.sharedEntities?.length === 1) {
      castSelect.value = castOpt.sharedEntities[0].id;
    }

    const castActions = createEl('div', 'h3cmd-actions');
    const castCancelBtn = createEl('button', 'h3cmd-btn', 'Cancel');
    castCancelBtn.type = 'button';
    castCancelBtn.addEventListener('click', () => close({ notifyCancel: true }));

    const castApplyBtn = createEl('button', 'h3cmd-btn is-cast', 'Link Cast memory');
    castApplyBtn.type = 'button';
    castApplyBtn.dataset.action = 'apply-cast';
    castApplyBtn.addEventListener('click', () => {
      const chosenId = castSelect.value || null;
      submit({
        mode: 'cast',
        frame: chosenId ? castFrame : null,
        label: '',
        pinEntityId: chosenId,
      });
    });
    castActions.append(castCancelBtn, castApplyBtn);
    castSub.append(castLabel, castSelect, castActions);
  }

  // Render mode rows
  const list = createEl('div', 'h3cmd-mode-list');
  const rowsById = new Map();

  function positionPopover() {
    const cRect = typeof container?.getBoundingClientRect === 'function'
      ? container.getBoundingClientRect()
      : { left: 0, top: 0, width: 1200, height: 800 };
    const pRect = typeof pop.getBoundingClientRect === 'function' ? pop.getBoundingClientRect() : null;
    const popW = pRect && pRect.width > 0 ? pRect.width : 344;
    const popH = pRect && pRect.height > 0 ? pRect.height : 340;
    const margin = 8;
    const scrollX = Number(container?.scrollLeft) || 0;
    const scrollY = Number(container?.scrollTop) || 0;
    const containerW = Number(cRect.width) || 1200;
    const containerH = Number(cRect.height) || 800;

    if (anchorRect) {
      const relX = (Number(anchorRect.left) || 0) - (Number(cRect.left) || 0) + scrollX;
      const relY = (Number(anchorRect.bottom ?? anchorRect.top) || 0) - (Number(cRect.top) || 0) + scrollY + 6;
      const minX = scrollX + margin;
      const minY = scrollY + margin;
      const maxX = Math.max(minX, scrollX + containerW - popW - margin);
      const maxY = Math.max(minY, scrollY + containerH - popH - margin);
      pop.style.left = `${Math.max(minX, Math.min(maxX, Math.round(relX)))}px`;
      pop.style.top = `${Math.max(minY, Math.min(maxY, Math.round(relY)))}px`;
    } else {
      pop.style.left = `${scrollX + margin}px`;
      pop.style.top = `${scrollY + margin}px`;
    }
  }

  function setExpandedPanel(modeId) {
    selectedSub.hidden = modeId !== 'selected';
    castSub.hidden = !(modeId === 'cast' && castEntities.length > 0);
    for (const [id, rowEl] of rowsById.entries()) {
      const isOpen = id === modeId;
      rowEl.classList.toggle('is-active', isOpen);
      rowEl.setAttribute('aria-pressed', isOpen ? 'true' : 'false');
    }
    if (pop.parentNode) positionPopover();
  }

  for (const opt of options) {
    const row = buildMemoryDiagramRow(opt.id, {
      active: laterBox?.memory === opt.id,
      disabled: opt.disabled,
      recommended: opt.recommended,
      reason: opt.reason,
      title: opt.title,
      subtitle: opt.detail,
      onClick: () => {
        if (opt.id === 'selected') {
          setExpandedPanel('selected');
        } else if (opt.id === 'cast' && castEntities.length > 0) {
          setExpandedPanel('cast');
        } else {
          submit({ mode: opt.id, frame: null, label: '', pinEntityId: null });
        }
      },
    });
    rowsById.set(opt.id, row);
    list.append(row);
    if (opt.id === 'selected') list.append(selectedSub);
    if (opt.id === 'cast' && castEntities.length > 0) list.append(castSub);
  }

  pop.append(list);

  // Auto-open Pinned moment subpanel when `selected` is the recommended choice
  const recommendedOpt = options.find((o) => o.recommended);
  if (recommendedOpt?.id === 'selected') {
    setExpandedPanel('selected');
  }

  // Position & clamp inside container
  if (container) {
    container.append(pop);
  }
  positionPopover();
  focusTrap.activate();

  // Keyboard Escape handler (both on popover itself for fake_dom and on window/document for real browsers)
  const onKeyDown = (event) => {
    if (event?.key === 'Escape') {
      event.preventDefault?.();
      event.stopPropagation?.();
      close({ notifyCancel: true });
    }
  };
  pop.addEventListener('keydown', onKeyDown);
  cleanups.push(() => pop.removeEventListener('keydown', onKeyDown));

  if (typeof globalThis.window?.addEventListener === 'function') {
    globalThis.window.addEventListener('keydown', onKeyDown, true);
    cleanups.push(() => globalThis.window?.removeEventListener?.('keydown', onKeyDown, true));
  } else if (typeof globalThis.document?.addEventListener === 'function') {
    globalThis.document.addEventListener('keydown', onKeyDown, true);
    cleanups.push(() => globalThis.document?.removeEventListener?.('keydown', onKeyDown, true));
  }

  // Outside pointerdown closes cleanly (deferred by one tick so opening pointerup doesn't cancel immediately)
  if (typeof globalThis.document?.addEventListener === 'function') {
    let attached = false;
    const onPointerDown = (event) => {
      if (closed) return;
      const target = event?.target;
      if (target && pop.contains?.(target)) return;
      close({ notifyCancel: true });
    };
    const timer = setTimeout(() => {
      if (closed) return;
      attached = true;
      globalThis.document?.addEventListener?.('pointerdown', onPointerDown, true);
    }, 0);
    cleanups.push(() => {
      clearTimeout(timer);
      if (attached) globalThis.document?.removeEventListener?.('pointerdown', onPointerDown, true);
    });
  }

  return {
    element: pop,
    close: () => close({ notifyCancel: false }),
  };
}
