// Compact NLE transport & non-destructive editing bar mounted inside the Studio Timeline footer.
// Emits custom events (`h3c-range-set`, `h3c-split`, `h3c-branch`, `h3c-freeze`, `h3c-edit-chunk`, `h3c-toggle-loop`,
// `h3c-toggle-audio-scrub`, plus playback events) and exposes `registerAction()` for Milestone 2 surgical quick-create actions.
import { setText } from './h3c_dom.mjs?v=59dbfd6fe908';
import { decorateIcon, icon, setIconLabel } from './h3c_icons.mjs?v=614983894ecd';
import { bindActionButton, syncToggleButton } from './h3c_a11y.mjs?v=07682f0adb7b';
import { FrameCaptureController } from './h3c_frame_capture.mjs?v=76f61b11ad09';
import {
  formatLabelWithShortcut,
  formatShortcutHint,
  normalizeShortcutMode,
  resolvePrefsInput,
} from './h3c_shortcuts.mjs?v=6344eb6fa4ac';
import { ensureThemeStyle } from './h3c_theme.mjs?v=51de5e61ad5a';
import { RANGE_EDIT_COPY } from './h3c_copy.mjs?v=57ebc74834cd';

const STYLE_ID = 'h3c-transport-style';
const FPS = 24;
let nextTimecodeErrorId = 0;
export const PLAYBACK_RATES = [0.25, 0.5, 0.75, 1, 1.5, 2, 4];
export const METER_FLOOR_DB = -60;
export const METER_CEIL_DB = 0;

export function dbToMeterPercent(db, floorDb = METER_FLOOR_DB, ceilDb = METER_CEIL_DB) {
  const value = Number(db);
  if (!Number.isFinite(value) || value <= floorDb) return 0;
  if (value >= ceilDb) return 100;
  return ((value - floorDb) / (ceilDb - floorDb)) * 100;
}

export function formatMeterDb(db, floorDb = METER_FLOOR_DB) {
  const value = Number(db);
  if (!Number.isFinite(value) || value <= floorDb + 0.05) return '-∞ dB';
  return `${value >= -0.05 ? '0.0' : value.toFixed(1)} dB`;
}

function clampPlaybackRate(rate, fallback = 1) {
  if (rate == null || rate === '') return fallback;
  const num = Number(rate);
  if (!Number.isFinite(num)) return fallback;
  return Math.min(4, Math.max(0.25, num));
}

function closestPresetRate(rate) {
  let best = PLAYBACK_RATES[0];
  let bestDiff = Math.abs(rate - best);
  for (const preset of PLAYBACK_RATES) {
    const diff = Math.abs(rate - preset);
    if (diff < bestDiff) {
      best = preset;
      bestDiff = diff;
    }
  }
  return best;
}

const CSS = `
.h3c-transport { display: flex; flex: 0 0 auto; align-items: center; flex-wrap: wrap; gap: 5px 8px; padding: 4px 8px; margin-bottom: 6px;
  background: var(--h3c-surface-low); border: 1px solid var(--h3c-border); border-radius: var(--h3c-control-radius); font-size: 12px; color: var(--h3c-text); }
.h3c-transport[hidden] { display: none !important; }
.h3c-tr-group { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 3px; min-width: 0; }
.h3c-tr-group + .h3c-tr-group { padding-left: 8px; border-left: 1px solid var(--h3c-border); }
.h3c-tr-actions { margin-left: auto; gap: 4px; }
.h3c-tr-tools { display: inline-flex; align-items: center; gap: 2px; }
.h3c-tr-tools:empty { display: none; }
.h3c-tr-sep { width: 1px; height: 18px; background: var(--h3c-border); margin: 0 3px; flex: 0 0 1px; }
.h3c-tr-extra { display: inline-flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.h3c-tr-extra:empty { display: none; }
.h3c-tr-menu-wrap { position: relative; display: inline-flex; align-items: center; }
.h3c-tr-menu { position: fixed; top: 0; left: 0; z-index: 1600; min-width: 170px; max-width: calc(100vw - 16px);
  padding: 4px; border-radius: var(--h3c-control-radius); background: var(--h3c-popover-surface); border: 1px solid var(--h3c-popover-border);
  box-shadow: var(--h3c-shadow-popover); display: flex; flex-direction: column; gap: 2px; }
.h3c-tr-menu-wrap > .h3c-tr-menu { position: absolute; top: calc(100% + 4px); left: auto; right: 0; z-index: 60; }
.h3c-tr-menu[hidden] { display: none !important; }
.h3cx-studio .h3c-tr-menu .h3c-tr-menu-item, .h3c-tr-menu .h3c-tr-menu-item {
  width: 100%; min-height: max(var(--h3c-target-min, 24px), 26px);
  justify-content: flex-start; text-align: left; padding: 5px 8px; border-radius: 4px;
  border-color: transparent; background: transparent; color: var(--h3c-text); font-size: 12px;
  line-height: 1.2; white-space: nowrap; }
.h3cx-studio .h3c-tr-menu .h3c-tr-menu-item:hover:not(:disabled),
.h3c-tr-menu .h3c-tr-menu-item:hover:not(:disabled) { background: var(--h3b-hover); border-color: var(--h3b-hover-line); color: var(--h3c-text-on-accent); }
.h3cx-studio .h3c-tr-menu .h3c-tr-menu-item:focus-visible,
.h3c-tr-menu .h3c-tr-menu-item:focus-visible { outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset-inset); }
.h3cx-studio .h3c-transport .h3ct-button, .h3c-transport .h3ct-button { min-height: 26px; padding: 2px 8px; font-size: 12px; line-height: 1.2; white-space: nowrap; }
.h3cx-studio .h3c-transport .h3ci-button:not(.h3c-tr-play):has(>.h3ci-sr), .h3c-transport .h3ci-button:not(.h3c-tr-play):has(>.h3ci-sr) { min-width: 26px; min-height: 26px; padding: 4px !important; }
.h3c-transport .h3ci-button svg { width: 15px; height: 15px; flex: 0 0 15px; }
.h3cx-studio .h3c-transport .h3ct-button[aria-pressed="true"], .h3c-transport .h3ct-button[aria-pressed="true"] { background: var(--h3b-pressed); border-color: var(--h3b-pressed-line); color: var(--h3c-accent-text); }
.h3cx-studio .h3c-transport button.h3ct-button.h3c-tr-play, .h3c-transport button.h3ct-button.h3c-tr-play { background: var(--h3b-bg); border-color: var(--h3b-line); color: var(--h3c-text-strong); padding: 3px 9px; }
.h3cx-studio .h3c-transport button.h3ct-button.h3c-tr-play:hover:not(:disabled), .h3c-transport button.h3ct-button.h3c-tr-play:hover:not(:disabled) { background: var(--h3b-hover); border-color: var(--h3b-hover-line); color: var(--h3c-text-on-accent); }
.h3cx-studio .h3c-transport button.h3ct-button.h3c-tr-play[aria-pressed="true"], .h3c-transport button.h3ct-button.h3c-tr-play[aria-pressed="true"] { background: var(--h3b-pressed); border-color: var(--h3b-pressed-line); color: var(--h3c-accent-text); }
.h3c-tr-speed { font: 600 10px/1.1 ui-monospace, SFMono-Regular, Menlo, monospace; font-variant-numeric: tabular-nums;
  padding: 1px 4px; border-radius: 3px; background: var(--h3b-pressed); color: var(--h3c-accent-text); }
.h3c-tr-speed[hidden] { display: none !important; }
.h3cx-studio .h3c-transport .h3c-tr-timecode, .h3c-transport .h3c-tr-timecode { display: inline-flex; align-items: center; min-height: var(--h3c-target-min, 24px); box-sizing: border-box; margin-left: 3px; padding: 3px 8px; border-radius: 4px;
  background: var(--h3c-surface-recessed); border: 1px solid var(--h3c-border); color: var(--h3c-text-strong); font: 500 12px/1.25 ui-monospace, SFMono-Regular, Menlo, monospace;
  font-variant-numeric: tabular-nums; white-space: nowrap; cursor: pointer; }
.h3cx-studio .h3c-transport .h3c-tr-timecode:hover, .h3c-transport .h3c-tr-timecode:hover { border-color: var(--h3c-state-active-border); background: var(--h3c-surface-low); }
.h3cx-studio .h3c-transport .h3c-tr-timecode:focus-visible, .h3c-transport .h3c-tr-timecode:focus-visible { outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: -2px; }
.h3c-tr-timecode[hidden] { display: none !important; }
.h3cx-studio .h3c-transport .h3c-tr-timecode-input, .h3c-transport .h3c-tr-timecode-input {
  width: 112px; min-height: 24px; margin-left: 3px; padding: 2px 7px; border-radius: 4px; box-sizing: border-box;
  background: var(--h3c-surface-recessed); border: 1px solid var(--h3c-border-control); color: var(--h3c-text-strong);
  font: 500 12px/1.25 ui-monospace, SFMono-Regular, Menlo, monospace; font-variant-numeric: tabular-nums; }
.h3cx-studio .h3c-transport .h3c-tr-timecode-input:focus, .h3c-transport .h3c-tr-timecode-input:focus {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset); border-color: var(--h3c-state-active-border); }
.h3cx-studio .h3c-transport .h3c-tr-timecode-input.is-invalid, .h3c-transport .h3c-tr-timecode-input.is-invalid {
  border-color: var(--h3c-danger-surface-border, #b84a4f); }
.h3cx-studio .h3c-transport .h3c-tr-timecode-input.is-invalid:focus, .h3c-transport .h3c-tr-timecode-input.is-invalid:focus {
  outline-color: var(--h3c-status-danger, #f2645a); border-color: var(--h3c-status-danger, #f2645a); }
.h3c-tr-timecode-input[hidden] { display: none !important; }
.h3c-tr-timecode-error { font-size: 11px; line-height: 1.2; color: var(--h3c-danger-text, #ffb4ab); white-space: nowrap; margin-left: 2px; }
.h3c-tr-timecode-error[hidden] { display: none !important; }
.h3cx-studio .h3c-transport .h3c-tr-rate, .h3c-transport .h3c-tr-rate { min-height: 26px; padding: 2px 6px; border-radius: 4px;
  background: var(--h3c-surface-recessed); border: 1px solid var(--h3c-border-control, #6b768c); color: var(--h3c-text-strong);
  font: 500 12px/1.2 ui-monospace, SFMono-Regular, Menlo, monospace; font-variant-numeric: tabular-nums; cursor: pointer; }
.h3cx-studio .h3c-transport .h3c-tr-rate:hover:not(:disabled), .h3c-transport .h3c-tr-rate:hover:not(:disabled) {
  border-color: var(--h3c-state-active-border, #5b84c9); background: var(--h3c-surface-low); }
.h3cx-studio .h3c-transport .h3c-tr-rate:focus-visible, .h3c-transport .h3c-tr-rate:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset); }
.h3cx-studio .h3c-transport .h3c-tr-rate:disabled, .h3c-transport .h3c-tr-rate:disabled {
  opacity: 0.45; cursor: default; }
.h3c-tr-range-badge { display: inline-flex; align-items: center; gap: 4px; padding: 1px 3px 1px 7px; border-radius: 4px;
  background: var(--h3c-accent-surface); border: 1px solid var(--h3b-pressed-line); color: var(--h3c-accent-text); font: 500 11px/1.3 ui-monospace, SFMono-Regular, Menlo, monospace;
  font-variant-numeric: tabular-nums; white-space: nowrap; }
.h3c-tr-range-badge[hidden] { display: none !important; }
.h3cx-studio .h3c-transport .h3c-tr-range-clear, .h3c-transport .h3c-tr-range-clear { padding: 0 4px; min-height: var(--h3c-target-min, 24px); min-width: var(--h3c-target-min, 24px); border-color: transparent;
  background: transparent; color: var(--h3c-accent-text); font-size: 13px; line-height: 1; }
.h3cx-studio .h3c-transport .h3c-tr-range-clear:hover:not(:disabled), .h3c-transport .h3c-tr-range-clear:hover:not(:disabled) { background: var(--h3c-accent-surface-hover); color: var(--h3c-text-on-accent); }
.h3c-tr-range-clear:focus-visible { outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset); }
.h3c-tr-edit-chunk { font-weight: 600; }
.h3c-meter { display: inline-flex; align-items: center; gap: 6px; padding: 2px 6px; border-radius: 4px;
  background: var(--h3c-surface-recessed); border: 1px solid var(--h3c-border); }
.h3c-meter-bars { display: flex; flex-direction: column; gap: 3px; width: 76px; }
.h3c-meter-row { display: flex; align-items: center; gap: 4px; height: 7px; }
.h3c-meter-ch { font: 600 9px/1 ui-monospace, SFMono-Regular, Menlo, monospace; color: var(--h3c-text-muted); width: 8px; text-align: center; flex: 0 0 8px; }
.h3c-meter-track { position: relative; flex: 1 1 auto; height: 6px; border-radius: 2px; background: var(--h3c-surface); overflow: hidden; }
.h3c-meter-peak-bar { position: absolute; inset: 0 auto 0 0; width: 0%; opacity: 0.48;
  background: linear-gradient(90deg, var(--h3c-status-ok) 0%, var(--h3c-status-ok) 66%, var(--h3c-status-warn) 84%, var(--h3c-status-danger) 100%);
  transition: width 90ms ease-out; }
.h3c-meter-rms-bar { position: absolute; inset: 0 auto 0 0; width: 0%;
  background: linear-gradient(90deg, var(--h3c-status-ok) 0%, var(--h3c-status-ok) 66%, var(--h3c-status-warn) 84%, var(--h3c-status-danger) 100%);
  transition: width 90ms ease-out; }
.h3c-meter-hold { position: absolute; top: 0; bottom: 0; left: 0%; width: 2px; background: var(--h3c-text-strong);
  transform: translateX(-1px); pointer-events: none; transition: left 90ms ease-out, opacity 120ms ease-out; }
.h3c-meter-hold[hidden] { display: none !important; }
.h3c-meter-readout { font: 500 10px/1.1 ui-monospace, SFMono-Regular, Menlo, monospace; font-variant-numeric: tabular-nums;
  color: var(--h3b-muted); min-width: 44px; text-align: right; white-space: nowrap; }
.h3cx-studio .h3c-transport .h3c-meter-clip, .h3c-transport .h3c-meter-clip {
  min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); padding: 1px 5px;
  font: 700 9px/1 ui-monospace, SFMono-Regular, Menlo, monospace; letter-spacing: 0.04em;
  background: var(--h3c-surface-card); border: 1px solid var(--h3c-border-control, #6b768c); color: var(--h3c-text-subtle); border-radius: 3px; cursor: pointer; }
.h3cx-studio .h3c-transport .h3c-meter-clip.is-clipped, .h3c-transport .h3c-meter-clip.is-clipped {
  background: var(--h3c-danger); border-color: var(--h3c-danger-border); color: var(--h3c-text-on-accent); }
.h3cx-studio .h3c-transport .h3c-meter-clip:hover:not(:disabled), .h3c-transport .h3c-meter-clip:hover:not(:disabled) {
  border-color: var(--h3c-border-control); color: var(--h3c-text); }
.h3cx-studio .h3c-transport .h3c-meter-clip.is-clipped:hover:not(:disabled), .h3c-transport .h3c-meter-clip.is-clipped:hover:not(:disabled) {
  background: var(--h3c-danger-hover); border-color: var(--h3c-danger-hover-border); color: var(--h3c-text-on-accent); }
@media (max-width: 899px) {
  .h3cx-studio .h3c-transport, .h3c-transport {
    flex-wrap: nowrap; overflow-x: auto; overscroll-behavior-x: contain; scrollbar-width: none;
    gap: 4px 6px; padding: 3px 6px; margin-bottom: 4px;
  }
  .h3cx-studio .h3c-transport .h3c-tr-group, .h3c-transport .h3c-tr-group,
  .h3cx-studio .h3c-transport .h3c-tr-extra, .h3c-transport .h3c-tr-extra {
    flex-wrap: nowrap; flex: 0 0 auto;
  }
  .h3c-tr-group + .h3c-tr-group { padding-left: 0; border-left: 0; }
  .h3c-tr-actions { margin-left: 0; }
  .h3c-tr-sep { display: none; }
}
@media (max-width: 600px), (max-width: 1100px) and (max-height: 500px) {
  .h3cx-studio .h3c-transport {
    flex-wrap: nowrap; overflow-x: auto; overscroll-behavior-x: contain; scrollbar-width: none;
    gap: 4px 6px; padding: 3px 6px; margin-bottom: 4px;
  }
  .h3cx-studio .h3c-transport .h3c-tr-group,
  .h3cx-studio .h3c-transport .h3c-tr-extra {
    flex-wrap: nowrap; flex: 0 0 auto;
  }
  .h3cx-studio .h3c-transport button.h3ct-button,
  .h3cx-studio .h3c-transport .h3ct-button:not([role=tab]) {
    min-height: 32px; padding: 3px 7px; font-size: 12px;
  }
  .h3cx-studio .h3c-transport button.h3ci-button:has(>.h3ci-sr),
  .h3cx-studio .h3c-transport .h3ci-button:has(>.h3ci-sr) {
    min-width: 32px; min-height: 32px; padding: 4px !important;
  }
  .h3cx-studio .h3c-transport .h3c-tr-play {
    min-height: 32px; padding: 3px 8px !important;
  }
  .h3cx-studio .h3c-transport .h3c-tr-timecode {
    margin-left: 0; min-height: 32px; padding: 2px 6px; font-size: 11px;
  }
  .h3cx-studio .h3c-transport .h3c-tr-timecode-input {
    margin-left: 0; width: 100px; min-height: 32px; padding: 2px 6px; font-size: 11px;
  }
  .h3cx-studio .h3c-transport .h3c-tr-rate {
    min-height: 32px; padding: 2px 5px; font-size: 11px;
  }
  .h3cx-studio .h3c-tr-menu .h3c-tr-menu-item,
  .h3c-tr-menu .h3c-tr-menu-item {
    min-height: max(var(--h3c-target-min, 24px), 32px); padding: 5px 8px; font-size: 12px;
  }
}
@media (pointer: coarse) {
  .h3cx-studio .h3c-transport .h3c-tr-range-clear, .h3c-transport .h3c-tr-range-clear {
    min-width: var(--h3c-target-coarse, 44px); min-height: var(--h3c-target-coarse, 44px);
  }
}
@media (forced-colors: active) {
  .h3c-meter {
    border-color: var(--h3c-forced-border, var(--h3c-border-control, ButtonBorder));
  }
  .h3c-meter-track {
    box-sizing: border-box;
    height: 7px;
    background: Canvas;
    border: 1px solid var(--h3c-forced-graphic, CanvasText);
  }
  .h3c-meter-peak-bar {
    forced-color-adjust: none;
    opacity: 1;
    background: var(--h3c-forced-graphic, CanvasText);
  }
  .h3c-meter-rms-bar {
    forced-color-adjust: none;
    background: var(--h3c-forced-active-bg, Highlight);
  }
  .h3c-meter-hold {
    forced-color-adjust: none;
    background: var(--h3c-forced-graphic, CanvasText);
  }
  .h3cx-studio .h3c-transport .h3c-meter-clip,
  .h3c-transport .h3c-meter-clip {
    border: 1px solid var(--h3c-forced-border, var(--h3c-border-control, ButtonBorder));
  }
  .h3cx-studio .h3c-transport .h3c-meter-clip.is-clipped,
  .h3c-transport .h3c-meter-clip.is-clipped,
  .h3cx-studio .h3c-transport .h3c-meter-clip.is-clipped:hover:not(:disabled),
  .h3c-transport .h3c-meter-clip.is-clipped:hover:not(:disabled) {
    forced-color-adjust: none;
    background: var(--h3c-forced-active-bg, Highlight);
    border: 2px solid var(--h3c-state-active-border, Highlight);
    color: var(--h3c-forced-active-text, HighlightText);
  }
}
`;

function injectStyle() {
  ensureThemeStyle();
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

const pad2 = (n) => String(Math.max(0, Math.floor(n))).padStart(2, '0');

// Tabular timecode + frame readout at 24fps, e.g. `00:02.12 · f60`.
export function formatTimecode(frame, fps = FPS) {
  if (!Number.isFinite(frame)) return '--:--.-- · f--';
  const f = Math.max(0, Math.round(frame));
  const rate = Number.isFinite(fps) && fps > 0 ? fps : FPS;
  const totalSec = Math.floor(f / rate);
  const mm = pad2(Math.floor(totalSec / 60));
  const ss = pad2(totalSec % 60);
  const ff = pad2(f % rate);
  return `${mm}:${ss}.${ff} · f${f}`;
}

function formatEditableTimecode(frame, fps = FPS) {
  const f = Number.isFinite(frame) ? Math.max(0, Math.round(frame)) : 0;
  const rate = Number.isFinite(fps) && fps > 0 ? fps : FPS;
  const totalSec = Math.floor(f / rate);
  const hh = Math.floor(totalSec / 3600);
  const mm = Math.floor((totalSec % 3600) / 60);
  const ss = totalSec % 60;
  const ff = f % rate;
  if (hh > 0) return `${pad2(hh)}:${pad2(mm)}:${pad2(ss)}:${pad2(ff)}`;
  return `${pad2(mm)}:${pad2(ss)}:${pad2(ff)}`;
}

// Parse timecode, seconds, raw frame index, or relative offset into a clamped frame index.
// Supported formats: HH:MM:SS:FF, HH:MM:SS.FF, MM:SS:FF, MM:SS.FF, MM:SS, SS.ms / SSs, f120 / 120, and relative +17 / -24 / +2s.
export function parseTimecodeInput(text, { currentFrame = 0, fps = FPS, maxFrame = Infinity } = {}) {
  if (typeof text !== 'string') return null;
  const trimmed = text.trim();
  if (!trimmed) return null;

  const rate = Number.isFinite(fps) && fps > 0 ? fps : FPS;
  const cur = Number.isFinite(currentFrame) ? Math.round(currentFrame) : 0;
  const hi = Number.isFinite(maxFrame) ? Math.max(0, Math.round(maxFrame)) : Infinity;
  const clamp = (value) => {
    if (!Number.isFinite(value)) return null;
    return Math.max(0, Math.min(hi, Math.round(value)));
  };

  // Relative offsets: +17, -24, +f17, -17f, +2s, -1.5s
  if (trimmed.startsWith('+') || trimmed.startsWith('-')) {
    const sign = trimmed[0] === '-' ? -1 : 1;
    const body = trimmed.slice(1).trim();
    if (!body) return null;
    const relSec = /^(\d+(?:\.\d+)?|\.\d+)s$/i.exec(body);
    if (relSec) {
      return clamp(cur + sign * Number(relSec[1]) * rate);
    }
    const relFrames = /^(?:f(\d+)|(\d+)f?)$/i.exec(body);
    if (relFrames) {
      const n = Number(relFrames[1] ?? relFrames[2]);
      return clamp(cur + sign * n);
    }
    return null;
  }

  // Colon-separated timecode: HH:MM:SS:FF, MM:SS:FF, MM:SS, or dot-frame HH:MM:SS.FF, MM:SS.FF
  if (trimmed.includes(':')) {
    const maxFpsFrame = Math.ceil(rate);
    if (trimmed.includes('.')) {
      const dotParts = trimmed.split('.');
      if (dotParts.length !== 2) return null;
      const [hmsPart, ffPart] = dotParts;
      if (!/^\d+$/.test(ffPart)) return null;
      const parts = hmsPart.split(':');
      if (parts.length !== 2 && parts.length !== 3) return null;
      if (!parts.every((p) => /^\d+$/.test(p))) return null;
      const ff = Number(ffPart);
      if (ff >= maxFpsFrame) return null;
      if (parts.length === 3) {
        const [hh, mm, ss] = parts.map(Number);
        if (mm >= 60 || ss >= 60) return null;
        return clamp((hh * 3600 + mm * 60 + ss) * rate + ff);
      }
      const [mm, ss] = parts.map(Number);
      if (ss >= 60) return null;
      return clamp((mm * 60 + ss) * rate + ff);
    }
    const parts = trimmed.split(':');
    if (parts.length < 2 || parts.length > 4) return null;
    if (!parts.every((p) => /^\d+$/.test(p))) return null;
    if (parts.length === 4) {
      const [hh, mm, ss, ff] = parts.map(Number);
      if (mm >= 60 || ss >= 60 || ff >= maxFpsFrame) return null;
      return clamp((hh * 3600 + mm * 60 + ss) * rate + ff);
    }
    if (parts.length === 3) {
      const [mm, ss, ff] = parts.map(Number);
      if (ss >= 60 || ff >= maxFpsFrame) return null;
      return clamp((mm * 60 + ss) * rate + ff);
    }
    const [mm, ss] = parts.map(Number);
    if (ss >= 60) return null;
    return clamp((mm * 60 + ss) * rate);
  }

  // Seconds: SS.ms, .ms, SS.mss, or SSs
  const secFloat = /^(\d+\.\d+|\.\d+)s?$/i.exec(trimmed);
  if (secFloat) {
    return clamp(Number(secFloat[1]) * rate);
  }
  const secInt = /^(\d+)s$/i.exec(trimmed);
  if (secInt) {
    return clamp(Number(secInt[1]) * rate);
  }

  // Raw frame index: f120, 120, or 120f
  const rawFrames = /^(?:f(\d+)|(\d+)f?)$/i.exec(trimmed);
  if (rawFrames) {
    return clamp(Number(rawFrames[1] ?? rawFrames[2]));
  }

  return null;
}

function formatMinSec(frame, fps = FPS) {
  const rate = Number.isFinite(fps) && fps > 0 ? fps : FPS;
  const totalSec = Math.max(0, Math.floor(Math.round(frame) / rate));
  return `${pad2(Math.floor(totalSec / 60))}:${pad2(totalSec % 60)}`;
}

export function formatRangeBadge(range, rangeIn = null, rangeOut = null, fps = FPS) {
  const rate = Number.isFinite(fps) && fps > 0 ? fps : FPS;
  if (range && Number.isFinite(range.inFrame) && Number.isFinite(range.outFrame) && range.outFrame > range.inFrame) {
    const start = formatMinSec(range.inFrame, rate);
    const end = formatMinSec(range.outFrame, rate);
    if (start !== end) return `${start}–${end}`;
    return `${(range.inFrame / rate).toFixed(1)}s–${(range.outFrame / rate).toFixed(1)}s`;
  }
  if (Number.isFinite(rangeIn)) return `In ${formatMinSec(rangeIn, rate)}`;
  if (Number.isFinite(rangeOut)) return `Out ${formatMinSec(rangeOut, rate)}`;
  return '';
}

export class StageTransport {
  constructor({ fps = FPS, shortcutMode = 'single', shortcutPrefs = null, audioScrubbing = false } = {}) {
    injectStyle();
    this.fps = fps;
    this.shortcutPrefs = resolvePrefsInput(shortcutPrefs ?? shortcutMode);
    this.shortcutMode = this.shortcutPrefs.mode;
    this.frame = null;
    this.totalFrames = null;
    this._editingTimecode = false;
    this._timecodeReturnFocus = null;
    this.playing = false;
    this._playIconPlaying = false;
    this.shuttleSpeed = 0;
    this.playbackRate = 1;
    this.range = null;
    this.rangeIn = null;
    this.rangeOut = null;
    this.loop = false;
    this.audioScrubbing = Boolean(audioScrubbing);
    this.readOnly = false;
    this.extraActions = new Map();
    this._audioClipLatched = false;
    this._audioHold = { leftDb: METER_FLOOR_DB, rightDb: METER_FLOOR_DB, leftAt: 0, rightAt: 0 };
    this._audioLevel = {
      leftPeakDb: METER_FLOOR_DB,
      rightPeakDb: METER_FLOOR_DB,
      leftRmsDb: METER_FLOOR_DB,
      rightRmsDb: METER_FLOOR_DB,
      leftClip: false,
      rightClip: false,
      clipped: false,
      active: false,
    };

    const root = this.root = el('div', 'h3c-transport');
    root.setAttribute('role', 'toolbar');
    root.setAttribute('aria-label', 'Timeline transport and editing');

    const emit = (type, detail = {}) => {
      root.dispatchEvent(new CustomEvent(type, { bubbles: true, detail }));
    };

    const btn = (label, title, onClick, className = '') => {
      const node = el('button', `h3ct-button ${className}`.trim(), label);
      node.type = 'button';
      if (title) node.title = title;
      bindActionButton(node, (event) => {
        onClick(event);
      });
      return node;
    };

    const iconBtn = (iconName, label, title, onClick, className = '', { text = false } = {}) => {
      const node = btn('', title || label, onClick, className);
      decorateIcon(node, iconName, label, { text });
      if (title) node.title = title;
      return node;
    };

    // 1. Playback & frame-stepping controls
    this.revButton = iconBtn('rewind', 'Rewind (J)', 'Rewind shuttle (J · K to pause)', () => emit('h3c-transport-shuttle', { dir: -1 }), 'h3c-tr-rev');
    this.revSpeedEl = el('span', 'h3c-tr-speed', '');
    this.revSpeedEl.hidden = true;
    this.revButton.append(this.revSpeedEl);
    this.revButton.setAttribute('aria-pressed', 'false');

    this.stepBackButton = iconBtn(
      'stepBack',
      'Previous frame',
      'Previous frame (, or ← · < or Shift+← −17f)',
      () => emit('h3c-transport-step', { frames: -1 }),
      'h3c-tr-step-back',
    );

    this.playButton = iconBtn('play', 'Play', 'Play (Space)', () => emit('h3c-transport-play', {}), 'h3c-tr-play');
    syncToggleButton(this.playButton, {
      pressed: false,
      label: 'Play',
      title: 'Play (Space)',
      iconKey: 'play',
      createIcon: icon,
    });

    this.stepFwdButton = iconBtn(
      'stepFwd',
      'Next frame',
      'Next frame (. or → · > or Shift+→ +17f)',
      () => emit('h3c-transport-step', { frames: 1 }),
      'h3c-tr-step-fwd',
    );

    this.fwdButton = iconBtn('fastForward', 'Fast forward (L)', 'Fast forward shuttle (L · K to pause)', () => emit('h3c-transport-shuttle', { dir: 1 }), 'h3c-tr-fwd');
    this.fwdSpeedEl = el('span', 'h3c-tr-speed', '');
    this.fwdSpeedEl.hidden = true;
    this.fwdButton.append(this.fwdSpeedEl);
    this.fwdButton.setAttribute('aria-pressed', 'false');

    this.timecodeEl = el('button', 'h3c-tr-timecode', formatTimecode(0, this.fps));
    this.timecodeEl.type = 'button';
    this.timecodeEl.title = formatLabelWithShortcut('Jump to timecode or frame', 'jumpTimecode', this.shortcutPrefs ?? this.shortcutMode);
    this.timecodeEl.addEventListener('click', () => this.openTimecodeInput());

    this.timecodeInput = el('input', 'h3c-tr-timecode-input');
    this.timecodeInput.type = 'text';
    this.timecodeInput.hidden = true;
    this.timecodeInput.setAttribute('aria-label', 'Jump to timecode or frame');
    this.timecodeInput.placeholder = 'MM:SS.FF, f120, +17';
    this.timecodeInput.spellcheck = false;
    this.timecodeInput.autocomplete = 'off';

    this.timecodeErrorEl = el('span', 'h3c-tr-timecode-error', '');
    this.timecodeErrorEl.id = `h3c-tr-timecode-err-${++nextTimecodeErrorId}`;
    this.timecodeErrorEl.hidden = true;

    this.timecodeInput.addEventListener('input', () => {
      this._clearTimecodeError();
    });
    this.timecodeInput.addEventListener('keydown', (event) => {
      if (event.isComposing || event.keyCode === 229) return;
      if (event.key === 'Enter') {
        event.preventDefault();
        event.stopPropagation();
        const raw = this.timecodeInput.value;
        const maxFrame = Number.isFinite(this.totalFrames) ? Math.max(0, this.totalFrames - 1) : Infinity;
        const frame = parseTimecodeInput(raw, {
          currentFrame: this.frame ?? 0,
          fps: this.fps,
          maxFrame,
        });
        if (frame === null) {
          const message = 'Use MM:SS.FF, f120, or +17';
          this._setTimecodeError(message);
          emit('h3c-transport-timecode-error', { message, raw });
          this.timecodeInput.focus?.();
          return;
        }
        this.closeTimecodeInput({ restoreFocus: true });
        emit('h3c-transport-seek', { frame, raw });
        return;
      }
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        this.closeTimecodeInput({ restoreFocus: true });
      }
    });
    this.timecodeInput.addEventListener('blur', () => {
      if (this._editingTimecode) {
        this.closeTimecodeInput({ restoreFocus: false });
      }
    });

    this.rateSelect = el('select', 'h3c-tr-rate');
    this.rateSelect.setAttribute('aria-label', 'Playback speed');
    this.rateSelect.title = 'Playback speed';
    for (const rate of PLAYBACK_RATES) {
      const opt = el('option', null, `${rate}x`);
      opt.value = String(rate);
      if (rate === this.playbackRate) opt.selected = true;
      this.rateSelect.append(opt);
    }
    this.rateSelect.value = String(this.playbackRate);
    this.rateSelect.addEventListener('change', () => {
      const rate = clampPlaybackRate(this.rateSelect.value, 1);
      this.playbackRate = rate;
      this.rateSelect.value = String(closestPresetRate(rate));
      emit('h3c-transport-rate', { rate });
    });

    const playbackGroup = el('div', 'h3c-tr-group h3c-tr-playback');
    playbackGroup.append(this.revButton, this.stepBackButton, this.playButton, this.stepFwdButton, this.fwdButton, this.timecodeEl, this.timecodeInput, this.timecodeErrorEl, this.rateSelect);

    // 1b. Live stereo dBFS audio level meter
    const makeMeterRow = (chLabel) => {
      const row = el('div', 'h3c-meter-row');
      const ch = el('span', 'h3c-meter-ch', chLabel);
      const track = el('span', 'h3c-meter-track');
      const peakBar = el('span', 'h3c-meter-peak-bar');
      const rmsBar = el('span', 'h3c-meter-rms-bar');
      const hold = el('span', 'h3c-meter-hold');
      hold.hidden = true;
      track.append(peakBar, rmsBar, hold);
      row.append(ch, track);
      return { row, peakBar, rmsBar, hold };
    };
    this.audioMeterLeft = makeMeterRow('L');
    this.audioMeterRight = makeMeterRow('R');
    const meterBars = el('div', 'h3c-meter-bars');
    meterBars.append(this.audioMeterLeft.row, this.audioMeterRight.row);

    this.audioMeterReadoutEl = el('span', 'h3c-meter-readout', formatMeterDb(METER_FLOOR_DB));
    this.audioMeterClipButton = btn(
      'CLIP',
      'Audio peak clip indicator (click to clear)',
      () => this.resetAudioMeterClip(),
      'h3c-meter-clip',
    );
    this.audioMeterClipButton.setAttribute('aria-label', 'Reset audio clip indicator');
    this.audioMeterClipButton.setAttribute('aria-pressed', 'false');
    this.audioMeterClipButton.dataset.clipped = 'false';

    this.audioMeterEl = el('div', 'h3c-meter');
    this.audioMeterEl.setAttribute('role', 'group');
    this.audioMeterEl.setAttribute('aria-label', 'Stereo audio level meter');
    this.audioMeterEl.title = 'Stereo audio level: -∞ dBFS';
    this.audioMeterEl.append(meterBars, this.audioMeterReadoutEl, this.audioMeterClipButton);

    this.audioScrubButton = iconBtn(
      'sound',
      'Audio scrubbing',
      formatLabelWithShortcut('Audio scrubbing', 'toggleAudioScrub', this.shortcutPrefs ?? this.shortcutMode),
      () => emit('h3c-toggle-audio-scrub', { audioScrubbing: !this.audioScrubbing }),
      'h3c-tr-audio-scrub',
    );
    this.audioScrubButton.setAttribute('aria-pressed', String(this.audioScrubbing));

    const meterGroup = el('div', 'h3c-tr-group h3c-tr-meter');
    meterGroup.append(this.audioMeterEl, this.audioScrubButton);
    this.audioMeterGroup = meterGroup;
    this._audioMeterAvailable = true;

    // 2. Range [In, Out] & Loop controls
    this.inButton = iconBtn('markIn', 'Mark In', 'Mark In at playhead (I)', () => {
      emit('h3c-range-set', { kind: 'in', frame: this.frame ?? 0 });
    }, 'h3c-tr-in');
    this.outButton = iconBtn('markOut', 'Mark Out', 'Mark Out at playhead (O)', () => {
      emit('h3c-range-set', { kind: 'out', frame: this.frame ?? 0 });
    }, 'h3c-tr-out');
    this.rangeTextEl = el('span', null, '');
    this.clearRangeButton = btn('×', 'Clear marked range (Alt+X)', () => {
      emit('h3c-range-set', { kind: 'clear', frame: null });
    }, 'h3c-tr-range-clear');
    this.clearRangeButton.setAttribute('aria-label', 'Clear In/Out range');
    this.rangeBadgeEl = el('span', 'h3c-tr-range-badge');
    this.rangeBadgeEl.hidden = true;
    this.rangeBadgeEl.append(this.rangeTextEl, this.clearRangeButton);
    this.loopButton = iconBtn('loop', 'Loop playback', 'Loop playback', () => {
      emit('h3c-toggle-loop', { loop: !this.loop });
    }, 'h3c-tr-loop');
    this.loopButton.setAttribute('aria-pressed', 'false');

    const rangeGroup = el('div', 'h3c-tr-group h3c-tr-range');
    rangeGroup.append(this.inButton, this.outButton, this.rangeBadgeEl, this.loopButton);

    // 3. Timeline tools & patch actions (+ clean M2 extension slot)
    this.splitButton = iconBtn('scissors', 'Split clip at playhead', 'Split clip at playhead (S)', () => {
      emit('h3c-split', { frame: this.frame ?? 0 });
    }, 'h3c-tr-split');
    this.setShortcutPrefs(this.shortcutPrefs);
    this.branchButton = iconBtn('branch', 'Branch clip', 'Branch new continuation from playhead', () => {
      emit('h3c-branch', { frame: this.frame ?? 0 });
    }, 'h3c-tr-branch');
    this.freezeButton = iconBtn('freeze', 'Freeze frame', 'Insert 1s freeze frame at playhead', () => {
      emit('h3c-freeze', { frame: this.frame ?? 0 });
    }, 'h3c-tr-freeze');
    this.toolsSlot = el('span', 'h3c-tr-tools');

    const toolSep = el('span', 'h3c-tr-sep');
    toolSep.setAttribute('aria-hidden', 'true');

    this.editChunkButton = iconBtn(
      'sparkles',
      RANGE_EDIT_COPY.buttonLabel,
      RANGE_EDIT_COPY.transportTooltip,
      () => {
        emit('h3c-edit-chunk', {
          inFrame: this.range?.inFrame ?? null,
          outFrame: this.range?.outFrame ?? null,
          frame: this.frame ?? 0,
        });
      },
      'h3ct-primary h3c-tr-edit-chunk',
      { text: true },
    );
    this.extraActionsSlot = el('span', 'h3c-tr-extra');

    const actionsGroup = el('div', 'h3c-tr-group h3c-tr-actions');
    actionsGroup.append(this.splitButton, this.branchButton, this.freezeButton, this.toolsSlot, toolSep, this.editChunkButton, this.extraActionsSlot);

    root.append(playbackGroup, meterGroup, rangeGroup, actionsGroup);

    this.hasClip = true;
    this.hasVideo = true;
    this.frameCapture = new FrameCaptureController({ transport: this, fps: this.fps });
    this.frameCaptureButton = this.registerAction({
      id: 'frame-capture',
      label: 'Capture',
      icon: 'camera',
      title: this._captureTooltip(true),
      className: 'h3c-tr-frame-capture',
      event: 'h3c-frame-capture-open',
      onClick: (_detail, ev) => this.frameCapture.toggle(ev?.currentTarget ?? this.frameCaptureButton),
      isEnabled: (snap) => Boolean(snap.hasVideo),
      getTitle: (snap) => this._captureTooltip(Boolean(snap.hasVideo)),
    });
    this.frameCaptureButton.setAttribute('aria-haspopup', 'dialog');
    this.frameCaptureButton.setAttribute('aria-expanded', 'false');
  }

  _captureTooltip(hasVideo) {
    if (!hasVideo) {
      return 'Capture unavailable: render a clip or load a video first';
    }
    const prefs = this.shortcutPrefs ?? resolvePrefsInput(this.shortcutMode ?? 'single');
    const captureHint = formatShortcutHint('frameCapture', prefs);
    const grabHint = formatShortcutHint('grabFrame', prefs);
    const matchHint = formatShortcutHint('matchFrame', prefs);
    const parts = [];
    if (captureHint) parts.push(captureHint);
    if (grabHint) parts.push(`${grabHint} PNG`);
    if (matchHint) parts.push(`${matchHint} Match`);
    if (!parts.length) return 'Capture current frame as PNG, save to Slots, pin to Cast, or Match Frame';
    return `Capture frame or Match Frame (${parts.join(' · ')})`;
  }

  setAudioMeterAvailable(available) {
    const active = Boolean(available);
    this._audioMeterAvailable = active;
    if (this.audioMeterGroup) this.audioMeterGroup.hidden = !active;
    if (!active) this.updateAudioLevel(null);
  }

  resetAudioMeterClip() {
    this._audioClipLatched = false;
    this.audioMeterClipButton.classList.remove('is-clipped');
    this.audioMeterClipButton.setAttribute('aria-pressed', 'false');
    this.audioMeterClipButton.dataset.clipped = 'false';
    this.audioMeterClipButton.title = 'Audio peak clip indicator (click to clear)';
  }

  updateAudioLevel(level = null) {
    const active = Boolean(level && level.active);
    const clampDb = (v) => {
      const n = Number(v);
      if (!Number.isFinite(n)) return METER_FLOOR_DB;
      return Math.max(METER_FLOOR_DB, Math.min(METER_CEIL_DB, n));
    };
    const rawLeftPeak = Number(level?.leftPeakDb);
    const rawRightPeak = Number(level?.rightPeakDb);
    const leftPeakDb = active ? clampDb(level.leftPeakDb) : METER_FLOOR_DB;
    const rightPeakDb = active ? clampDb(level.rightPeakDb) : METER_FLOOR_DB;
    const leftRmsDb = active ? clampDb(level.leftRmsDb) : METER_FLOOR_DB;
    const rightRmsDb = active ? clampDb(level.rightRmsDb) : METER_FLOOR_DB;
    const leftClip = active && (Boolean(level.leftClip) || (Number.isFinite(rawLeftPeak) && rawLeftPeak > METER_CEIL_DB));
    const rightClip = active && (Boolean(level.rightClip) || (Number.isFinite(rawRightPeak) && rawRightPeak > METER_CEIL_DB));
    const clipped = active && (Boolean(level.clipped) || leftClip || rightClip);
    if (clipped) this._audioClipLatched = true;

    const now = typeof performance !== 'undefined' && typeof performance.now === 'function' ? performance.now() : Date.now();
    const prevAt = Number.isFinite(this._audioHold.lastAt) && this._audioHold.lastAt > 0 ? this._audioHold.lastAt : now;
    const dtSec = Math.max(0, Math.min(0.25, (now - prevAt) / 1000));
    const decayDb = 24 * dtSec;
    if (!active) {
      this._audioHold.leftDb = METER_FLOOR_DB;
      this._audioHold.rightDb = METER_FLOOR_DB;
      this._audioHold.leftAt = 0;
      this._audioHold.rightAt = 0;
      this._audioHold.lastAt = 0;
    } else {
      this._audioHold.lastAt = now;
      if (leftPeakDb >= this._audioHold.leftDb) {
        this._audioHold.leftDb = leftPeakDb;
        this._audioHold.leftAt = now;
      } else if (now - this._audioHold.leftAt > 900) {
        this._audioHold.leftDb = Math.max(leftPeakDb, this._audioHold.leftDb - decayDb);
      }
      if (rightPeakDb >= this._audioHold.rightDb) {
        this._audioHold.rightDb = rightPeakDb;
        this._audioHold.rightAt = now;
      } else if (now - this._audioHold.rightAt > 900) {
        this._audioHold.rightDb = Math.max(rightPeakDb, this._audioHold.rightDb - decayDb);
      }
    }

    this._audioLevel = {
      leftPeakDb,
      rightPeakDb,
      leftRmsDb,
      rightRmsDb,
      leftClip,
      rightClip,
      clipped: this._audioClipLatched,
      active,
    };

    const applyChannel = (row, peakDb, rmsDb, holdDb) => {
      const peakPct = dbToMeterPercent(peakDb);
      const rmsPct = dbToMeterPercent(rmsDb);
      const holdPct = dbToMeterPercent(holdDb);
      row.peakBar.style.width = `${peakPct.toFixed(1)}%`;
      row.rmsBar.style.width = `${rmsPct.toFixed(1)}%`;
      row.hold.hidden = holdPct <= 0.5;
      row.hold.style.left = `${holdPct.toFixed(1)}%`;
    };
    applyChannel(this.audioMeterLeft, leftPeakDb, leftRmsDb, this._audioHold.leftDb);
    applyChannel(this.audioMeterRight, rightPeakDb, rightRmsDb, this._audioHold.rightDb);

    const maxPeakDb = Math.max(leftPeakDb, rightPeakDb);
    setText(this.audioMeterReadoutEl, formatMeterDb(maxPeakDb));
    this.audioMeterEl.title = active
      ? `L: ${formatMeterDb(leftPeakDb)} (RMS ${formatMeterDb(leftRmsDb)}) · R: ${formatMeterDb(rightPeakDb)} (RMS ${formatMeterDb(rightRmsDb)})`
      : 'Stereo audio level: -∞ dBFS';

    this.audioMeterClipButton.classList.toggle('is-clipped', this._audioClipLatched);
    this.audioMeterClipButton.setAttribute('aria-pressed', String(this._audioClipLatched));
    this.audioMeterClipButton.dataset.clipped = String(this._audioClipLatched);
    this.audioMeterClipButton.title = this._audioClipLatched
      ? 'Audio clipped (≥ 0 dBFS) — click to clear'
      : 'Audio peak clip indicator (click to clear)';
  }

  snapshot() {
    return {
      frame: this.frame,
      playing: this.playing,
      shuttleSpeed: this.shuttleSpeed,
      playbackRate: this.playbackRate,
      range: this.range ? { ...this.range } : null,
      rangeIn: this.rangeIn,
      rangeOut: this.rangeOut,
      loop: this.loop,
      audioScrubbing: this.audioScrubbing,
      readOnly: this.readOnly,
      hasClip: this.hasClip,
      hasVideo: this.hasVideo,
    };
  }

  // Clean extension point for Milestone 2 quick-create buttons (e.g. `Audio`, `Fix frame`, `Grab frame`).
  registerAction({ id, label, icon: iconName = '', title = '', className = '', onClick = null, event = null, isEnabled = null, getTitle = null, menu = null, menuHost = null } = {}) {
    if (!id) throw new Error('StageTransport.registerAction requires a nonempty id.');
    this.unregisterAction(id);
    const textLabel = label ?? id;
    const node = el('button', `h3ct-button ${className}`.trim(), iconName ? '' : textLabel);
    node.type = 'button';
    if (iconName) decorateIcon(node, iconName, textLabel, { text: true });
    node.dataset.actionId = String(id);
    if (title) node.title = title;
    bindActionButton(node, (ev) => {
      const detail = this.snapshot();
      if (typeof onClick === 'function') onClick(detail, ev);
      if (event) this.root.dispatchEvent(new CustomEvent(event, { bubbles: true, detail }));
    });
    let wrap = null;
    if (menu) {
      node.setAttribute('aria-haspopup', 'menu');
      node.setAttribute('aria-expanded', 'false');
      if (menuHost) {
        this.extraActionsSlot.append(node);
        menuHost.append(menu);
      } else {
        wrap = el('span', 'h3c-tr-menu-wrap');
        wrap.append(node, menu);
        this.extraActionsSlot.append(wrap);
      }
    } else {
      this.extraActionsSlot.append(node);
    }
    this.extraActions.set(id, { button: node, wrap, menu: menuHost ? menu : null, isEnabled, getTitle });
    const snap = this.snapshot();
    if (typeof isEnabled === 'function') node.disabled = !isEnabled(snap);
    else node.disabled = this.readOnly;
    if (typeof getTitle === 'function') node.title = getTitle(snap);
    return node;
  }

  unregisterAction(id) {
    const existing = this.extraActions.get(id);
    if (!existing) return false;
    (existing.wrap ?? existing.button).remove();
    existing.menu?.remove?.();
    this.extraActions.delete(id);
    return true;
  }

  _syncAudioScrubButton(prefs = this.shortcutPrefs ?? this.shortcutMode) {
    if (!this.audioScrubButton) return;
    this.audioScrubButton.setAttribute('aria-pressed', String(this.audioScrubbing));
    const base = formatLabelWithShortcut('Audio scrubbing', 'toggleAudioScrub', prefs);
    setIconLabel(this.audioScrubButton, base);
    this.audioScrubButton.title = this.audioScrubbing ? `${base} — on` : `${base} — off`;
  }

  setShortcutPrefs(prefs = undefined) {
    this._lastShortcutPrefsInput = prefs ?? this.shortcutPrefs ?? this.shortcutMode;
    const normalized = resolvePrefsInput(this._lastShortcutPrefsInput);
    this.shortcutPrefs = normalized;
    this.shortcutMode = normalized.mode;
    setIconLabel(this.revButton, formatLabelWithShortcut('Rewind', 'shuttleBack', normalized));
    setIconLabel(this.fwdButton, formatLabelWithShortcut('Fast forward', 'shuttleForward', normalized));
    setIconLabel(this.inButton, formatLabelWithShortcut('Mark In at playhead', 'markIn', normalized));
    setIconLabel(this.outButton, formatLabelWithShortcut('Mark Out at playhead', 'markOut', normalized));
    if (this.clearRangeButton) {
      this.clearRangeButton.title = formatLabelWithShortcut('Clear marked range', 'clearRange', normalized);
    }
    setIconLabel(this.splitButton, formatLabelWithShortcut('Split clip at playhead', 'split', normalized));
    this._syncAudioScrubButton(normalized);
    if (this.timecodeEl) {
      this.timecodeEl.title = formatLabelWithShortcut('Jump to timecode or frame', 'jumpTimecode', normalized);
    }
    if (this.frameCaptureButton) {
      this.frameCaptureButton.title = this._captureTooltip(Boolean(this.hasVideo));
    }
    if (this.playButton) {
      syncToggleButton(this.playButton, {
        pressed: this.playing,
        label: 'Play',
        title: formatLabelWithShortcut(this.playing ? 'Pause' : 'Play', 'togglePlayback', normalized),
        iconKey: this.playing ? 'pause' : 'play',
        createIcon: icon,
      });
    }
    return normalized;
  }

  setShortcutMode(mode = 'single') {
    const normalized = normalizeShortcutMode(mode);
    const nextPrefs = { ...(this.shortcutPrefs ?? resolvePrefsInput(normalized)), mode: normalized };
    this.setShortcutPrefs(nextPrefs);
    return normalized;
  }

  isEditingTimecode() {
    return Boolean(this._editingTimecode);
  }

  _setTimecodeError(message) {
    this.timecodeInput.setAttribute('aria-invalid', 'true');
    this.timecodeInput.setAttribute('aria-describedby', this.timecodeErrorEl.id);
    this.timecodeInput.classList.add('is-invalid');
    setText(this.timecodeErrorEl, message);
    this.timecodeErrorEl.hidden = false;
  }

  _clearTimecodeError() {
    this.timecodeInput.removeAttribute('aria-invalid');
    this.timecodeInput.removeAttribute('aria-describedby');
    this.timecodeInput.classList.remove('is-invalid');
    setText(this.timecodeErrorEl, '');
    this.timecodeErrorEl.hidden = true;
  }

  openTimecodeInput() {
    this._clearTimecodeError();
    if (this._editingTimecode) {
      this.timecodeInput.focus?.();
      this.timecodeInput.select?.();
      return;
    }
    const studioRoot = this.root.closest?.('.h3cx-studio') ?? null;
    const active = typeof document !== 'undefined' ? document.activeElement : null;
    const insideStudio = Boolean(
      active
      && active !== this.timecodeInput
      && (studioRoot ? studioRoot.contains?.(active) : this.root.contains?.(active)),
    );
    this._timecodeReturnFocus = insideStudio ? active : null;
    this._editingTimecode = true;
    this.timecodeInput.value = formatEditableTimecode(this.frame ?? 0, this.fps);
    this.timecodeEl.hidden = true;
    this.timecodeInput.hidden = false;
    this.timecodeInput.focus?.();
    this.timecodeInput.select?.();
  }

  closeTimecodeInput({ restoreFocus = false } = {}) {
    this._clearTimecodeError();
    if (!this._editingTimecode && this.timecodeInput.hidden) return;
    const returnTarget = this._timecodeReturnFocus;
    this._timecodeReturnFocus = null;
    this._editingTimecode = false;
    this.timecodeInput.hidden = true;
    this.timecodeEl.hidden = false;
    setText(this.timecodeEl, formatTimecode(this.frame ?? 0, this.fps));
    if (restoreFocus) {
      const fallback = this.root.closest?.('.h3cx-studio') ?? this.playButton;
      const canFocus = (node) => Boolean(
        node
        && node !== this.timecodeInput
        && node.isConnected !== false
        && !node.hidden
        && !node.disabled
        && typeof node.focus === 'function',
      );
      const target = canFocus(returnTarget) ? returnTarget : (canFocus(fallback) ? fallback : null);
      if (target) {
        target.focus();
      } else if (typeof document !== 'undefined' && document.activeElement === this.timecodeInput) {
        this.timecodeInput.blur?.();
      }
      return;
    }
    if (typeof document !== 'undefined' && document.activeElement === this.timecodeInput) {
      this.timecodeInput.blur?.();
    }
  }

  update(state = {}) {
    if (Object.hasOwn(state, 'frame')) this.frame = Number.isFinite(state.frame) ? state.frame : null;
    if (Object.hasOwn(state, 'totalFrames')) this.totalFrames = Number.isFinite(state.totalFrames) ? Math.max(0, Math.round(state.totalFrames)) : null;
    if (Object.hasOwn(state, 'playing')) this.playing = Boolean(state.playing);
    if (Object.hasOwn(state, 'shuttleSpeed')) this.shuttleSpeed = Number(state.shuttleSpeed) || 0;
    if (Object.hasOwn(state, 'playbackRate')) this.playbackRate = clampPlaybackRate(state.playbackRate, this.playbackRate || 1);
    if (Object.hasOwn(state, 'range')) this.range = state.range ?? null;
    if (Object.hasOwn(state, 'rangeIn')) this.rangeIn = Number.isFinite(state.rangeIn) ? state.rangeIn : null;
    if (Object.hasOwn(state, 'rangeOut')) this.rangeOut = Number.isFinite(state.rangeOut) ? state.rangeOut : null;
    if (Object.hasOwn(state, 'loop')) this.loop = Boolean(state.loop);
    if (Object.hasOwn(state, 'audioScrubbing')) this.audioScrubbing = Boolean(state.audioScrubbing);
    if (Object.hasOwn(state, 'readOnly')) this.readOnly = Boolean(state.readOnly);
    if (Object.hasOwn(state, 'shortcutPrefs') && state.shortcutPrefs) {
      if (state.shortcutPrefs !== this._lastShortcutPrefsInput && state.shortcutPrefs !== this.shortcutPrefs) {
        this.setShortcutPrefs(state.shortcutPrefs);
      }
    } else if (Object.hasOwn(state, 'shortcutMode')) {
      const nextMode = normalizeShortcutMode(state.shortcutMode);
      if (nextMode !== this.shortcutMode) {
        this.setShortcutMode(nextMode);
      }
    }

    const hasClip = state.hasClip ?? true;
    const hasMedia = state.hasVideo ?? true;
    this.hasClip = Boolean(hasClip);
    this.hasVideo = Boolean(hasMedia);
    const locked = this.readOnly;

    setText(this.timecodeEl, formatTimecode(this.frame ?? 0, this.fps));

    this._playIconPlaying = this.playing;
    syncToggleButton(this.playButton, {
      pressed: this.playing,
      label: 'Play',
      title: formatLabelWithShortcut(this.playing ? 'Pause' : 'Play', 'togglePlayback', this.shortcutPrefs ?? this.shortcutMode),
      iconKey: this.playing ? 'pause' : 'play',
      createIcon: icon,
    });

    const revActive = this.shuttleSpeed < 0;
    const fwdActive = this.shuttleSpeed > 1;
    setText(this.revSpeedEl, revActive ? `${Math.abs(this.shuttleSpeed)}×` : '');
    this.revSpeedEl.hidden = !revActive;
    this.revButton.setAttribute('aria-pressed', String(revActive));
    setText(this.fwdSpeedEl, fwdActive ? `${this.shuttleSpeed}×` : '');
    this.fwdSpeedEl.hidden = !fwdActive;
    this.fwdButton.setAttribute('aria-pressed', String(fwdActive));

    this.playButton.disabled = !hasMedia;
    this.revButton.disabled = !hasMedia;
    this.fwdButton.disabled = !hasMedia;
    this.rateSelect.value = String(closestPresetRate(this.playbackRate));
    this.rateSelect.disabled = !hasMedia;

    const rangeText = formatRangeBadge(this.range, this.rangeIn, this.rangeOut, this.fps);
    setText(this.rangeTextEl, rangeText);
    this.rangeBadgeEl.hidden = !rangeText;
    if (this.range && Number.isFinite(this.range.inFrame) && Number.isFinite(this.range.outFrame)) {
      const dur = ((this.range.outFrame - this.range.inFrame) / this.fps).toFixed(2);
      this.rangeBadgeEl.title = `Marked range f${this.range.inFrame}–f${this.range.outFrame} (${dur}s)`;
    } else {
      this.rangeBadgeEl.title = rangeText;
    }
    this.loopButton.setAttribute('aria-pressed', String(this.loop));
    const hasRange = Boolean(this.range && Number.isFinite(this.range.inFrame) && Number.isFinite(this.range.outFrame));
    const loopLabel = hasRange ? 'Loop marked range' : 'Loop playback';
    setIconLabel(this.loopButton, loopLabel);
    this.loopButton.title = hasRange
      ? (this.loop ? 'Loop marked range (on)' : 'Loop marked range')
      : (this.loop ? 'Loop playback (on)' : 'Loop playback');
    this._syncAudioScrubButton(this.shortcutPrefs ?? this.shortcutMode);

    this.inButton.disabled = !hasClip;
    this.outButton.disabled = !hasClip;
    this.splitButton.disabled = locked || !hasClip;
    this.branchButton.disabled = locked || !hasClip;
    this.freezeButton.disabled = locked || !hasClip;
    this.editChunkButton.disabled = locked || !hasClip;

    const snap = this.snapshot();
    for (const { button, isEnabled, getTitle } of this.extraActions.values()) {
      button.disabled = typeof isEnabled === 'function' ? !isEnabled(snap) : (locked || !hasClip);
      if (typeof getTitle === 'function') button.title = getTitle(snap);
    }
    this.frameCapture?.sync();
  }
}
