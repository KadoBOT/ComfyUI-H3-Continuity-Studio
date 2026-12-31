// Synchronized A/B dual-video stage player supporting Split Wipe and Side by Side modes.
// Zero ComfyUI imports: pure DOM so it runs cleanly in both browsers and Node unit tests.
import { setText } from './h3c_dom.mjs?v=59dbfd6fe908';
import { bindActionButton, syncToggleButton } from './h3c_a11y.mjs?v=07682f0adb7b';
import { decorateIcon, icon } from './h3c_icons.mjs?v=191a65ea3000';
import { ensureThemeStyle } from './h3c_theme.mjs?v=4c27dec7b1ef';

const STYLE_ID = 'h3ccmp-style';
export const DRIFT_THRESHOLD_SEC = 0.06;
export const COMPARE_FPS = 24;
const WIPE_STEP = 2;
const WIPE_TOOLBAR_STEP = 5;
const WIPE_BIG_STEP = 10;
const SCRUB_FRAME_STEP = 1 / COMPARE_FPS;
const SCRUB_BIG_STEP = 1;
const WIPE_PRESETS = [25, 50, 75];
const STAGE_CLICK_SUPPRESS_MS = 50;

const CSS = `
.h3ccmp-root {
  position: relative; display: flex; flex-direction: column;
  width: 100%; height: 100%; min-width: 0; min-height: 0;
  background: var(--h3c-media-bg); color: var(--h3c-text); font: 12px/1.3 system-ui, sans-serif;
  user-select: none; --h3ccmp-wipe: 50%;
}
.h3ccmp-root * { box-sizing: border-box; }
.h3ccmp-root [hidden] { display: none !important; }
.h3ccmp-root .h3ci-sr {
  position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;
  overflow: hidden; clip-path: inset(50%); white-space: nowrap;
}
.h3ccmp-stage {
  position: relative; flex: 1 1 auto; min-width: 0; min-height: 0;
  overflow: hidden; background: var(--h3c-media-bg);
}
.h3ccmp-pane {
  position: absolute; inset: 0; width: 100%; height: 100%;
  min-width: 0; min-height: 0; overflow: hidden; background: var(--h3c-media-bg);
}
.h3ccmp-video {
  display: block; width: 100%; height: 100%;
  object-fit: contain; background: var(--h3c-media-bg);
}
.h3ccmp-root[data-layout="wipe"] .h3ccmp-stage {
  cursor: col-resize;
}
.h3ccmp-root[data-layout="wipe"] .h3ccmp-pane-left {
  z-index: 1;
  clip-path: inset(0 calc(100% - var(--h3ccmp-wipe)) 0 0);
}
.h3ccmp-root[data-layout="wipe"] .h3ccmp-pane-right {
  z-index: 2;
  clip-path: inset(0 0 0 var(--h3ccmp-wipe));
}
.h3ccmp-root[data-layout="side-by-side"] .h3ccmp-stage {
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 4px;
  background: var(--h3c-surface-recessed);
}
.h3ccmp-root[data-layout="side-by-side"] .h3ccmp-pane {
  position: relative; inset: auto; clip-path: none;
}
.h3ccmp-root[data-layout="side-by-side"] .h3ccmp-pane-left { order: 1; }
.h3ccmp-root[data-layout="side-by-side"] .h3ccmp-pane-right { order: 2; }
.h3ccmp-root[data-layout="side-by-side"] .h3ccmp-divider { display: none !important; }
.h3ccmp-tag {
  position: absolute; top: 8px; z-index: 4; max-width: calc(50% - 16px);
  padding: 2px 8px; border-radius: 4px; font-size: 11px; font-weight: 600;
  letter-spacing: .01em; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  background: var(--h3c-overlay-scrim); border: 1px solid rgba(255, 255, 255, 0.14);
  color: var(--h3c-text-strong); pointer-events: none;
}
.h3ccmp-pane-left .h3ccmp-tag { left: 8px; }
.h3ccmp-pane-right .h3ccmp-tag { right: 8px; }
.h3ccmp-root[data-layout="side-by-side"] .h3ccmp-tag { max-width: calc(100% - 16px); }
.h3ccmp-root[data-layout="side-by-side"] .h3ccmp-pane-right .h3ccmp-tag { left: 8px; right: auto; }
.h3ccmp-tag-a { border-color: var(--h3b-pressed-line); color: var(--h3c-accent-text); }
.h3ccmp-tag-b { border-color: var(--h3c-success-border); color: var(--h3c-success-text); }
.h3ccmp-divider {
  position: absolute; top: 0; bottom: 0; left: var(--h3ccmp-wipe); z-index: 5;
  width: 24px; transform: translateX(-50%); cursor: col-resize; touch-action: none;
  display: flex; align-items: center; justify-content: center; outline: none;
}
.h3ccmp-divider::before {
  content: ''; position: absolute; top: 0; bottom: 0; left: 50%; width: 2px;
  transform: translateX(-50%); background: rgba(235, 241, 250, 0.92);
  box-shadow: 0 0 6px rgba(0, 0, 0, 0.85);
}
.h3ccmp-handle {
  position: relative; z-index: 1; display: inline-flex; align-items: center; justify-content: center;
  width: 28px; height: 28px; border-radius: 999px;
  background: var(--h3c-overlay-scrim); border: 1.5px solid var(--h3c-text-strong);
  color: var(--h3c-text-strong); font-size: 12px; font-weight: 700; line-height: 1;
  box-shadow: 0 2px 10px rgba(0, 0, 0, 0.65);
  transition: transform .12s ease, border-color .12s ease, background-color .12s ease;
}
.h3ccmp-divider:hover .h3ccmp-handle,
.h3ccmp-divider.is-dragging .h3ccmp-handle {
  background: var(--h3b-pressed); border-color: var(--h3c-focus-color); transform: scale(1.06);
}
.h3ccmp-divider:focus-visible .h3ccmp-handle {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: 2px; background: var(--h3b-pressed); border-color: var(--h3c-focus-color);
}
.h3ccmp-scrubber-bar {
  flex: 0 0 auto; display: flex; align-items: center; gap: 8px;
  padding: 5px 10px; background: var(--h3c-surface-low);
  border-top: 1px solid var(--h3c-border); z-index: 6;
}
.h3ccmp-playback {
  flex: 0 0 auto; display: inline-flex; align-items: center; gap: 4px; order: 1;
}
.h3ccmp-scrubber-bar .h3ct-button,
.h3cx-studio .h3ccmp-scrubber-bar .h3ct-button:not([role=tab]) {
  min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px);
  padding: 2px 7px; font-size: 11px; line-height: 1.2;
  border-radius: 5px; white-space: nowrap;
  display: inline-flex; align-items: center; justify-content: center;
}
.h3ccmp-scrubber-bar .h3ccmp-play,
.h3cx-studio .h3ccmp-scrubber-bar .h3ccmp-play:not([role=tab]),
.h3cx-studio .h3ccmp-scrubber-bar .h3ccmp-play.h3ci-button:not([role=tab]):has(>.h3ci-sr) {
  min-width: 28px; padding: 2px 6px !important;
  color: var(--h3c-text); background: var(--h3c-surface-raised);
  border-color: var(--h3c-border-control, var(--h3c-border));
}
.h3ccmp-scrubber-bar .h3ccmp-play:not([aria-pressed="true"]):hover:not(:disabled),
.h3cx-studio .h3ccmp-scrubber-bar .h3ccmp-play.h3ci-button:not([role=tab]):has(>.h3ci-sr):not([aria-pressed="true"]):hover:not(:disabled) {
  color: var(--h3c-text-strong); background: var(--h3c-surface-hover);
  border-color: var(--h3c-border-strong, var(--h3c-border));
}
.h3ccmp-scrubber-bar .h3ccmp-play svg {
  width: 14px; height: 14px; flex: 0 0 14px;
}
.h3ccmp-scrubber-bar .h3ccmp-play[aria-pressed="true"],
.h3ccmp-scrubber-bar .h3ccmp-play[aria-pressed="true"]:hover:not(:disabled),
.h3cx-studio .h3ccmp-scrubber-bar .h3ccmp-play:not([role=tab])[aria-pressed="true"],
.h3cx-studio .h3ccmp-scrubber-bar .h3ccmp-play:not([role=tab])[aria-pressed="true"]:hover:not(:disabled),
.h3cx-studio .h3ccmp-scrubber-bar .h3ccmp-play.h3ci-button:not([role=tab]):has(>.h3ci-sr)[aria-pressed="true"],
.h3cx-studio .h3ccmp-scrubber-bar .h3ccmp-play.h3ci-button:not([role=tab]):has(>.h3ci-sr)[aria-pressed="true"]:hover:not(:disabled) {
  background: var(--h3b-pressed); border-color: var(--h3b-pressed-line); color: var(--h3c-accent-text);
}
.h3ccmp-scrubber-bar .h3ccmp-step-back,
.h3ccmp-scrubber-bar .h3ccmp-step-fwd {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-variant-numeric: tabular-nums;
}
.h3ccmp-time-group { display: contents; }
.h3ccmp-time {
  flex: 0 0 auto; white-space: nowrap;
  font: 500 11px/1.25 ui-monospace, SFMono-Regular, Menlo, monospace;
  font-variant-numeric: tabular-nums; letter-spacing: .02em;
}
.h3ccmp-time-current { color: var(--h3c-text-strong); order: 2; }
.h3ccmp-time-sep {
  display: none; flex: 0 0 auto; color: var(--h3c-text-muted);
  font: 500 11px/1.25 ui-monospace, SFMono-Regular, Menlo, monospace;
}
.h3ccmp-time-duration { color: var(--h3c-text-muted); order: 4; }
.h3ccmp-scrubber {
  flex: 1 1 auto; min-width: 60px; width: 100%; height: 18px; margin: 0; order: 3;
  accent-color: var(--h3b-accent); cursor: pointer;
}
.h3ccmp-scrubber:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: 2px; border-radius: 3px;
}
.h3ccmp-scrubber:disabled { opacity: 0.45; cursor: default; }
.h3ccmp-controls {
  flex: 0 0 auto; display: flex; align-items: center; flex-wrap: wrap; gap: 6px;
  padding: 5px 8px; background: var(--h3c-surface-low);
  border-top: 1px solid var(--h3c-border); z-index: 6;
}
.h3ccmp-group {
  display: inline-flex; align-items: center; gap: 2px; padding: 2px;
  border-radius: var(--h3c-control-radius); background: var(--h3c-surface-recessed); border: 1px solid var(--h3c-border);
}
.h3ccmp-group-label {
  padding: 0 5px; font-size: 11px; color: var(--h3c-text-muted); white-space: nowrap;
}
.h3ccmp-controls .h3ct-button,
.h3cx-studio .h3ccmp-controls .h3ct-button:not([role=tab]) {
  min-width: 24px; min-height: 24px; padding: 2px 8px; font-size: 11px; line-height: 1.2;
  border-radius: 4px; white-space: nowrap;
}
.h3ccmp-group .h3ct-button,
.h3cx-studio .h3ccmp-group .h3ct-button:not([role=tab]) {
  border-color: transparent; background: transparent; color: var(--h3b-muted);
}
.h3ccmp-group .h3ct-button:disabled,
.h3cx-studio .h3ccmp-group .h3ct-button:not([role=tab]):disabled {
  opacity: 0.42; cursor: default;
}
.h3ccmp-group .h3ct-button:not([aria-pressed="true"]):hover:not(:disabled),
.h3cx-studio .h3ccmp-group .h3ct-button:not([role=tab]):not([aria-pressed="true"]):hover:not(:disabled) {
  color: var(--h3c-text-strong); background: var(--h3c-surface-hover); border-color: transparent;
}
.h3ccmp-group .h3ct-button[aria-pressed="true"],
.h3ccmp-group .h3ct-button[aria-pressed="true"]:hover:not(:disabled),
.h3cx-studio .h3ccmp-group .h3ct-button:not([role=tab])[aria-pressed="true"],
.h3cx-studio .h3ccmp-group .h3ct-button:not([role=tab])[aria-pressed="true"]:hover:not(:disabled) {
  background: var(--h3b-pressed); border-color: var(--h3b-pressed-line); color: var(--h3c-accent-text);
}
.h3ccmp-controls .h3ccmp-swap[aria-pressed="true"],
.h3cx-studio .h3ccmp-controls .h3ccmp-swap:not([role=tab])[aria-pressed="true"] {
  background: var(--h3b-pressed); border-color: var(--h3b-pressed-line); color: var(--h3c-accent-text);
}
.h3ccmp-spacer { flex: 1 1 auto; min-width: 4px; }
.h3ccmp-controls .h3ccmp-use-b,
.h3cx-studio .h3ccmp-controls .h3ccmp-use-b:not([role=tab]) {
  background: var(--h3b-pressed); border-color: var(--h3b-accent-line); color: var(--h3c-accent-text); font-weight: 600;
}
.h3ccmp-controls .h3ccmp-use-b:hover:not(:disabled),
.h3cx-studio .h3ccmp-controls .h3ccmp-use-b:not([role=tab]):hover:not(:disabled) {
  background: var(--h3b-accent); border-color: var(--h3b-accent-hover-line); color: var(--h3c-text-on-accent);
}
@media (max-width: 600px), (max-width: 1100px) and (max-height: 500px) {
  .h3ccmp-scrubber-bar {
    flex-wrap: wrap; row-gap: 6px; column-gap: 6px; padding: 8px;
  }
  .h3ccmp-playback { order: 1; margin-right: auto; gap: 4px; }
  .h3ccmp-time-group {
    display: inline-flex; align-items: center; gap: 3px;
    flex: 0 0 auto; white-space: nowrap; order: 2;
  }
  .h3ccmp-time { font-size: 10px; letter-spacing: 0; }
  .h3ccmp-time-current { order: 1; }
  .h3ccmp-time-sep { display: inline; order: 2; font-size: 10px; }
  .h3ccmp-time-duration { order: 3; }
  .h3ccmp-scrubber { order: 3; flex: 1 0 100%; width: 100%; height: 28px; }
  .h3ccmp-controls {
    flex-wrap: nowrap; overflow-x: auto; overscroll-behavior-x: contain;
    scrollbar-width: none; gap: 6px; padding: 6px 8px;
  }
  .h3ccmp-controls::-webkit-scrollbar { display: none; }
  .h3ccmp-controls > * { flex: 0 0 auto; }
  .h3ccmp-controls .h3ccmp-spacer { display: none; }
  .h3ccmp-controls .h3ct-button,
  .h3cx-studio .h3ccmp-controls .h3ct-button:not([role=tab]) {
    min-height: 36px; padding: 4px 10px; font-size: 12px; border-radius: 8px;
  }
}
@media (pointer: coarse), (max-width: 600px), (max-width: 1100px) and (max-height: 500px) {
  .h3ccmp-scrubber-bar .h3ct-button,
  .h3cx-studio .h3ccmp-scrubber-bar .h3ct-button:not([role=tab]),
  .h3cx-studio .h3ccmp-scrubber-bar .h3ccmp-play.h3ci-button:not([role=tab]):has(>.h3ci-sr) {
    min-width: var(--h3c-target-coarse, 44px); min-height: var(--h3c-target-coarse, 44px);
    padding: 6px 10px !important; font-size: 12px; border-radius: 8px;
  }
  .h3ccmp-scrubber-bar .h3ccmp-play svg { width: 16px; height: 16px; flex: 0 0 16px; }
}
@media (pointer: coarse) {
  .h3ccmp-divider { width: 44px; }
  .h3ccmp-handle { width: 34px; height: 34px; }
  .h3ccmp-scrubber { height: 32px; }
}
`;

function ensureStyle() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head || document.getElementById(STYLE_ID)) return;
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

function clamp(value, min, max) {
  const n = Number(value);
  if (!Number.isFinite(n)) return min;
  return Math.max(min, Math.min(max, n));
}

function clampToDuration(time, duration) {
  const safe = Number.isFinite(time) ? Math.max(0, time) : 0;
  return Number.isFinite(duration) && duration >= 0 ? Math.min(safe, duration) : safe;
}

const pad2 = (n) => String(Math.max(0, Math.floor(n))).padStart(2, '0');

export function formatCompareTimecode(seconds, fps = COMPARE_FPS) {
  if (!Number.isFinite(seconds) || seconds < 0) return '--:--.-- · f--';
  const rate = Number.isFinite(fps) && fps > 0 ? fps : COMPARE_FPS;
  const frame = Math.max(0, Math.round(seconds * rate));
  const totalSec = Math.floor(frame / rate);
  const mm = pad2(Math.floor(totalSec / 60));
  const ss = pad2(totalSec % 60);
  const ff = pad2(frame % rate);
  return `${mm}:${ss}.${ff} · f${frame}`;
}

export class ComparePlayer {
  constructor({
    srcA = '',
    srcB = '',
    labelA = 'A · Active',
    labelB = 'B · Saved',
    layout = 'wipe',
    wipe = 50,
    audioSource = 'a',
    swapped = false,
    canUseB = true,
    useBTitle = 'Promote Take B to active take',
    dataset = {},
    onTimeChange = null,
    onStateChange = null,
    onStep = null,
    onUseTakeB = null,
    onExit = null,
    onLayoutChange = null,
    onAudioChange = null,
    onSwapChange = null,
    onWipeChange = null,
  } = {}) {
    ensureStyle();
    this._onTimeChange = onTimeChange;
    this._onStateChange = onStateChange;
    this._onStep = onStep;
    this._onUseTakeB = onUseTakeB;
    this._onExit = onExit;
    this._onLayoutChange = onLayoutChange;
    this._onAudioChange = onAudioChange;
    this._onSwapChange = onSwapChange;
    this._onWipeChange = onWipeChange;

    this._destroyed = false;
    this._rafId = null;
    this._loop = false;
    this._playbackRate = 1;
    this._layout = layout === 'side-by-side' ? 'side-by-side' : 'wipe';
    this._wipe = clamp(wipe, 0, 100);
    this._audioSource = ['a', 'b', 'mute'].includes(audioSource) ? audioSource : 'a';
    this._swapped = Boolean(swapped);
    this._labelA = labelA || 'A · Active';
    this._labelB = labelB || 'B · Saved';
    this._pendingTimeA = null;
    this._pendingTimeB = null;
    this._dragging = false;
    this._dragPointerId = null;
    this._canUseB = Boolean(canUseB);
    this._useBTitle = useBTitle || 'Promote Take B to active take';
    this._useBusy = false;
    this._useBusyLabel = 'Loading takes…';
    this._scrubbing = false;
    this._scrubPointerId = null;
    this._lastScrubSeekTime = null;
    this._suppressStageClickUntil = 0;
    this.dataset = { view: 'compare', ...dataset };

    const root = this.root = el('div', 'h3ccmp-root');
    root.dataset.layout = this._layout;

    const stage = this.stage = el('div', 'h3ccmp-stage');

    // Two panes: paneA holds videoA (master clock), paneB holds videoB (follower).
    // Swap A/B reassigns pane-left / pane-right classes without recreating videos.
    this.paneA = el('div', 'h3ccmp-pane');
    this.paneB = el('div', 'h3ccmp-pane');

    this.videoA = this._createVideo('a');
    this.videoB = this._createVideo('b');

    this.tagA = el('span', 'h3ccmp-tag h3ccmp-tag-a', this._labelA);
    this.tagB = el('span', 'h3ccmp-tag h3ccmp-tag-b', this._labelB);

    this.paneA.append(this.videoA, this.tagA);
    this.paneB.append(this.videoB, this.tagB);

    // Keyboard-accessible split-wipe divider (role="slider")
    this.divider = el('div', 'h3ccmp-divider');
    this.divider.tabIndex = 0;
    this.divider.setAttribute('role', 'slider');
    this.divider.setAttribute('aria-label', 'Split wipe position');
    this.divider.setAttribute('aria-orientation', 'horizontal');
    this.divider.setAttribute('aria-valuemin', '0');
    this.divider.setAttribute('aria-valuemax', '100');
    this.handle = el('span', 'h3ccmp-handle', '↔');
    this.handle.setAttribute('aria-hidden', 'true');
    this.divider.append(this.handle);
    this._bindDivider();

    stage.append(this.paneA, this.paneB, this.divider);

    const makeBtn = (label, title, onClick, className = '') => {
      const node = el('button', `h3ct-button ${className}`.trim(), label);
      node.type = 'button';
      if (title) node.title = title;
      bindActionButton(node, (event) => {
        event?.preventDefault?.();
        onClick(event);
      });
      return node;
    };

    // Embedded seek scrubber bar directly above comparison controls
    const scrubberBar = this.scrubberBar = el('div', 'h3ccmp-scrubber-bar');
    const playbackGroup = this.playbackGroup = el('div', 'h3ccmp-playback');
    playbackGroup.setAttribute('role', 'group');
    playbackGroup.setAttribute('aria-label', 'Comparison playback');
    this.playButton = makeBtn('', 'Play (Space)', () => { this.togglePlayback()?.catch?.(() => {}); }, 'h3ccmp-play');
    decorateIcon(this.playButton, 'play', 'Play');
    this.stepBackButton = makeBtn('-1f', 'Previous frame (-1f)', () => this.stepFrames(-1), 'h3ccmp-step-back');
    this.stepBackButton.setAttribute('aria-description', 'Previous frame');
    this.stepForwardButton = makeBtn('+1f', 'Next frame (+1f)', () => this.stepFrames(1), 'h3ccmp-step-fwd');
    this.stepForwardButton.setAttribute('aria-description', 'Next frame');
    playbackGroup.append(this.playButton, this.stepBackButton, this.stepForwardButton);

    this.timeGroup = el('span', 'h3ccmp-time-group');
    this.timeCurrentEl = el('span', 'h3ccmp-time h3ccmp-time-current', formatCompareTimecode(0));
    this.timeSepEl = el('span', 'h3ccmp-time-sep', '/');
    this.timeSepEl.setAttribute('aria-hidden', 'true');
    this.scrubber = el('input', 'h3ccmp-scrubber');
    this.scrubber.type = 'range';
    this.scrubber.min = '0';
    this.scrubber.max = '0';
    this.scrubber.step = String(SCRUB_FRAME_STEP);
    this.scrubber.value = '0';
    this.scrubber.disabled = true;
    this.scrubber.setAttribute('aria-label', 'Seek comparison playback');
    this.scrubber.setAttribute('aria-valuetext', formatCompareTimecode(0));
    this.scrubber.dataset.playbackScrubber = 'true';
    this.timeDurationEl = el('span', 'h3ccmp-time h3ccmp-time-duration', formatCompareTimecode(NaN));
    this.timeGroup.append(this.timeCurrentEl, this.timeSepEl, this.timeDurationEl);
    scrubberBar.append(playbackGroup, this.timeGroup, this.scrubber);
    this._bindScrubber();

    // Bottom comparison control bar
    const controls = this.controls = el('div', 'h3ccmp-controls');
    controls.setAttribute('role', 'toolbar');
    controls.setAttribute('aria-label', 'A/B comparison controls');

    const layoutGroup = el('div', 'h3ccmp-group');
    layoutGroup.setAttribute('role', 'group');
    layoutGroup.setAttribute('aria-label', 'Comparison layout');
    this.wipeButton = makeBtn('Wipe', 'Split-wipe overlay with draggable divider', () => this.setLayout('wipe'), 'h3ccmp-layout-wipe');
    this.sideBySideButton = makeBtn('Side by Side', 'Equal-width side-by-side comparison', () => this.setLayout('side-by-side'), 'h3ccmp-layout-sbs');
    layoutGroup.append(this.wipeButton, this.sideBySideButton);

    const wipeGroup = this.wipeGroup = el('div', 'h3ccmp-group h3ccmp-wipe-group');
    wipeGroup.setAttribute('role', 'group');
    wipeGroup.setAttribute('aria-label', 'Split wipe position');
    this.wipeStepLeftButton = makeBtn('-5%', 'Move split wipe left 5%', () => this.setWipe(this._wipe - WIPE_TOOLBAR_STEP), 'h3ccmp-wipe-step-left');
    this.wipeStepLeftButton.setAttribute('aria-label', 'Move split wipe left 5%');
    this.wipePresetButtons = WIPE_PRESETS.map((pct) => {
      const btn = makeBtn(`${pct}%`, `Set split wipe to ${pct}%`, () => this.setWipe(pct), `h3ccmp-wipe-preset h3ccmp-wipe-${pct}`);
      btn.setAttribute('aria-label', `Set split wipe to ${pct}%`);
      return { pct, button: btn };
    });
    this.wipeStepRightButton = makeBtn('+5%', 'Move split wipe right 5%', () => this.setWipe(this._wipe + WIPE_TOOLBAR_STEP), 'h3ccmp-wipe-step-right');
    this.wipeStepRightButton.setAttribute('aria-label', 'Move split wipe right 5%');
    wipeGroup.append(
      this.wipeStepLeftButton,
      ...this.wipePresetButtons.map(({ button }) => button),
      this.wipeStepRightButton,
    );

    this.swapButton = makeBtn('Swap A/B', 'Swap left and right takes', () => this.toggleSwap(), 'h3ccmp-swap');

    const audioGroup = el('div', 'h3ccmp-group');
    audioGroup.setAttribute('role', 'group');
    audioGroup.setAttribute('aria-label', 'Audio source');
    audioGroup.append(el('span', 'h3ccmp-group-label', 'Audio'));
    this.audioAButton = makeBtn('A', 'Audition Take A audio', () => this.setAudioSource('a'), 'h3ccmp-audio-a');
    this.audioBButton = makeBtn('B', 'Audition Take B audio', () => this.setAudioSource('b'), 'h3ccmp-audio-b');
    this.audioMuteButton = makeBtn('Mute', 'Mute both takes', () => this.setAudioSource('mute'), 'h3ccmp-audio-mute');
    audioGroup.append(this.audioAButton, this.audioBButton, this.audioMuteButton);

    const spacer = el('span', 'h3ccmp-spacer');

    this.useBButton = makeBtn('Use Take B', this._useBTitle, () => {
      if (!this.useBButton.disabled) this._onUseTakeB?.();
    }, 'h3ccmp-use-b');
    this._applyUseBButton();

    this.exitButton = makeBtn('Exit', 'Exit A/B comparison', () => this._onExit?.(), 'h3ccmp-exit');

    controls.append(layoutGroup, wipeGroup, this.swapButton, audioGroup, spacer, this.useBButton, this.exitButton);
    root.append(stage, scrubberBar, controls);

    this._bindVideoEvents();
    this._applyPaneSides();
    this._applyWipe();
    this._applyLayout();
    this._applyAudio();
    this.updateSources({ srcA, srcB, labelA: this._labelA, labelB: this._labelB, canUseB, useBTitle, dataset, preserveTime: false });
    this._syncPlayButton();
    this._syncScrubber(0);
  }

  _createVideo(slot) {
    const video = el('video', `h3ccmp-video h3ccmp-video-${slot}`);
    video.preload = 'metadata';
    video.playsInline = true;
    video.controls = false;
    video.dataset.compareSlot = slot;
    return video;
  }

  _applyVideoRate(video, rate) {
    if (!video) return;
    try {
      if (video.defaultPlaybackRate !== rate) video.defaultPlaybackRate = rate;
    } catch {}
    try {
      if (video.playbackRate !== rate) video.playbackRate = rate;
    } catch {}
  }

  _bindVideoEvents() {
    const isMetaReady = (video, event) => {
      if (video.readyState != null && video.readyState < 1) return false;
      if (event?.type === 'durationchange' && !Number.isFinite(video.duration)) return false;
      return true;
    };
    const onMetaA = (event) => {
      if (this._destroyed) return;
      this._applyVideoRate(this.videoA, this._playbackRate);
      if (this._pendingTimeA != null && isMetaReady(this.videoA, event)) {
        const t = clampToDuration(this._pendingTimeA, this.videoA.duration);
        this._pendingTimeA = null;
        this.videoA.currentTime = t;
        if (this._pendingTimeB == null) this._syncFollower({ force: true });
      }
      const displayTime = this._pendingTimeA != null ? this._pendingTimeA : this.currentTime;
      this._syncScrubber(displayTime);
      this._onTimeChange?.(displayTime);
    };
    const onMetaB = (event) => {
      if (this._destroyed) return;
      this._applyVideoRate(this.videoB, this._playbackRate);
      if (isMetaReady(this.videoB, event)) {
        const target = this._pendingTimeB != null
          ? this._pendingTimeB
          : (this._pendingTimeA != null ? this._pendingTimeA : (Number(this.videoA.currentTime) || 0));
        this._pendingTimeB = null;
        this.videoB.currentTime = clampToDuration(target, this.videoB.duration);
      }
      this._syncScrubber(this._pendingTimeA != null ? this._pendingTimeA : this.currentTime);
    };
    const onTimeA = () => {
      if (this._destroyed) return;
      this._syncScrubber(this.currentTime);
      this._onTimeChange?.(this.currentTime);
    };
    const onPlayA = () => {
      if (this._destroyed) return;
      this._startSyncLoop();
      this._syncPlayButton();
      this._onStateChange?.();
    };
    const onPauseA = () => {
      if (this._destroyed) return;
      this._stopSyncLoop();
      if (!this.videoB.paused) this.videoB.pause?.();
      this._syncFollower({ force: true });
      this._syncPlayButton();
      this._onStateChange?.();
    };
    const onEndedA = () => {
      if (this._destroyed) return;
      this._stopSyncLoop();
      if (this._loop) {
        this.seek(0);
        this.play();
        return;
      }
      if (!this.videoB.paused) this.videoB.pause?.();
      this._syncPlayButton();
      this._onStateChange?.();
    };
    const onEmptiedA = () => {
      if (this._destroyed) return;
      this._stopSyncLoop();
      if (!this.videoB.paused) this.videoB.pause?.();
      this._syncPlayButton();
      this._onStateChange?.();
    };
    const onRateA = () => {
      if (this._destroyed) return;
      const rate = Number(this.videoA.playbackRate) || 1;
      this._playbackRate = rate;
      this._applyVideoRate(this.videoA, rate);
      this._applyVideoRate(this.videoB, rate);
      this._onStateChange?.();
    };

    this._listeners = [
      [this.videoA, 'loadedmetadata', onMetaA],
      [this.videoA, 'durationchange', onMetaA],
      [this.videoA, 'timeupdate', onTimeA],
      [this.videoA, 'seeking', onTimeA],
      [this.videoA, 'seeked', onTimeA],
      [this.videoA, 'play', onPlayA],
      [this.videoA, 'pause', onPauseA],
      [this.videoA, 'ended', onEndedA],
      [this.videoA, 'emptied', onEmptiedA],
      [this.videoA, 'ratechange', onRateA],
      [this.videoB, 'loadedmetadata', onMetaB],
      [this.videoB, 'durationchange', onMetaB],
    ];
    for (const [node, type, fn] of this._listeners) node.addEventListener(type, fn);
  }

  _bindScrubber() {
    const onPointerDown = (event) => {
      if (this._destroyed) return;
      if (event.button != null && event.button !== 0) return;
      this._scrubbing = true;
      this._scrubPointerId = event.pointerId ?? null;
      this._lastScrubSeekTime = null;
    };
    const onPointerUp = (event) => {
      if (!this._scrubbing) return;
      if (this._scrubPointerId != null && event.pointerId != null && event.pointerId !== this._scrubPointerId) return;
      this._scrubbing = false;
      this._scrubPointerId = null;
    };
    const onInput = () => {
      if (this._destroyed) return;
      const target = Number(this.scrubber.value);
      if (!Number.isFinite(target)) return;
      this._lastScrubSeekTime = target;
      this.seek(target, { fromScrubber: true });
    };
    const onChange = () => {
      if (this._destroyed) return;
      const target = Number(this.scrubber.value);
      if (!Number.isFinite(target)) return;
      if (this._lastScrubSeekTime != null && Math.abs(target - this._lastScrubSeekTime) < 1e-6) {
        this._lastScrubSeekTime = null;
        return;
      }
      this._lastScrubSeekTime = null;
      this.seek(target, { fromScrubber: true });
    };
    const onKeyDown = (event) => {
      if (this._destroyed) return;
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      const dur = this._scrubberDuration();
      if (!(dur > 0)) return;
      const key = event.key;
      const step = event.shiftKey ? SCRUB_BIG_STEP : SCRUB_FRAME_STEP;
      let target = null;
      if (key === 'ArrowRight' || key === 'ArrowUp') target = clamp(this.currentTime + step, 0, dur);
      else if (key === 'ArrowLeft' || key === 'ArrowDown') target = clamp(this.currentTime - step, 0, dur);
      else if (key === 'PageUp') target = clamp(this.currentTime + SCRUB_BIG_STEP, 0, dur);
      else if (key === 'PageDown') target = clamp(this.currentTime - SCRUB_BIG_STEP, 0, dur);
      else if (key === 'Home') target = 0;
      else if (key === 'End') target = dur;
      if (target == null) return;
      event.preventDefault?.();
      event.stopPropagation?.();
      this.seek(target);
    };
    const win = this.scrubber.ownerDocument?.defaultView ?? (typeof window !== 'undefined' ? window : null);
    this._scrubberListeners = [
      [this.scrubber, 'pointerdown', onPointerDown],
      [this.scrubber, 'input', onInput],
      [this.scrubber, 'change', onChange],
      [this.scrubber, 'keydown', onKeyDown],
    ];
    if (win && typeof win.addEventListener === 'function') {
      this._scrubberListeners.push(
        [win, 'pointerup', onPointerUp],
        [win, 'pointercancel', onPointerUp],
      );
    }
    for (const [node, type, fn] of this._scrubberListeners) node.addEventListener(type, fn);
  }

  _scrubberDuration() {
    const durA = this.videoA?.duration;
    if (Number.isFinite(durA) && durA > 0) return durA;
    const durB = this.videoB?.duration;
    if (Number.isFinite(durB) && durB > 0) return durB;
    return 0;
  }

  _syncPlayButton() {
    if (!this.playButton) return;
    const playing = !this.paused;
    syncToggleButton(this.playButton, {
      pressed: playing,
      label: 'Play',
      title: playing ? 'Pause (Space)' : 'Play (Space)',
      iconKey: playing ? 'pause' : 'play',
      createIcon: icon,
    });
  }

  _syncScrubber(time = this.currentTime, { fromScrubber = false } = {}) {
    if (!this.scrubber) return;
    const dur = this._scrubberDuration();
    const hasDuration = dur > 0;
    const safeTime = hasDuration ? clamp(time, 0, dur) : Math.max(0, Number(time) || 0);
    this.scrubber.max = String(hasDuration ? dur : 0);
    this.scrubber.disabled = !hasDuration;
    if (this.stepBackButton) this.stepBackButton.disabled = !hasDuration;
    if (this.stepForwardButton) this.stepForwardButton.disabled = !hasDuration;
    if (!this._scrubbing || fromScrubber) {
      this.scrubber.value = String(safeTime);
    }
    const rawScrub = Number(this.scrubber.value);
    const displayTime = (this._scrubbing && !fromScrubber && Number.isFinite(rawScrub))
      ? (dur > 0 ? clamp(rawScrub, 0, dur) : Math.max(0, rawScrub))
      : safeTime;
    const curText = formatCompareTimecode(displayTime);
    const durText = dur > 0 ? formatCompareTimecode(dur) : formatCompareTimecode(NaN);
    setText(this.timeCurrentEl, curText);
    setText(this.timeDurationEl, durText);
    this.scrubber.setAttribute('aria-valuetext', dur > 0 ? `${curText} of ${durText}` : curText);
  }

  _applyUseBButton() {
    if (!this.useBButton) return;
    this.useBButton.disabled = this._useBusy || !this._canUseB;
    this.useBButton.setAttribute('aria-busy', String(this._useBusy));
    setText(this.useBButton, this._useBusy ? this._useBusyLabel : 'Use Take B');
    this.useBButton.title = this._useBusy ? 'Loading take list…' : this._useBTitle;
  }

  setUseBusy(busy, label = 'Loading takes…') {
    if (this._destroyed) return;
    this._useBusy = Boolean(busy);
    if (label) this._useBusyLabel = label;
    this._applyUseBButton();
  }

  _bindDivider() {
    const updateFromClientX = (clientX) => {
      const rect = this.stage.getBoundingClientRect?.();
      if (!rect || !(rect.width > 0)) return;
      const pct = ((clientX - rect.left) / rect.width) * 100;
      this.setWipe(pct);
    };

    const onPointerDown = (event) => {
      if (this._layout !== 'wipe') return;
      if (event.button != null && event.button !== 0) return;
      event.preventDefault?.();
      this._dragging = true;
      this._dragPointerId = event.pointerId ?? null;
      this.divider.classList.add('is-dragging');
      this.divider.focus?.();
      if (event.pointerId != null) {
        try { this.divider.setPointerCapture?.(event.pointerId); } catch {}
      }
      if (Number.isFinite(event.clientX)) updateFromClientX(event.clientX);
    };

    const onPointerMove = (event) => {
      if (!this._dragging) return;
      if (this._dragPointerId != null && event.pointerId != null && event.pointerId !== this._dragPointerId) return;
      if (Number.isFinite(event.clientX)) updateFromClientX(event.clientX);
    };

    const onPointerUp = (event) => {
      if (!this._dragging) return;
      if (this._dragPointerId != null && event.pointerId != null && event.pointerId !== this._dragPointerId) return;
      this._dragging = false;
      this._dragPointerId = null;
      this.divider.classList.remove('is-dragging');
      if (event.pointerId != null) {
        try { this.divider.releasePointerCapture?.(event.pointerId); } catch {}
      }
      this._suppressStageClickUntil = event.type === 'pointerup' ? Date.now() + STAGE_CLICK_SUPPRESS_MS : 0;
    };

    const onStageClick = (event) => {
      if (this._suppressStageClickUntil > 0) {
        const suppressed = Date.now() <= this._suppressStageClickUntil;
        this._suppressStageClickUntil = 0;
        if (suppressed) return;
      }
      if (this._layout !== 'wipe') return;
      if (event.button != null && event.button !== 0) return;
      if (event.target && (event.target === this.divider || this.divider.contains?.(event.target))) return;
      if (!Number.isFinite(event.clientX)) return;
      updateFromClientX(event.clientX);
    };

    const onKeyDown = (event) => {
      if (this._layout !== 'wipe') return;
      const step = event.shiftKey ? WIPE_BIG_STEP : WIPE_STEP;
      let next = null;
      if (event.key === 'ArrowLeft') next = this._wipe - step;
      else if (event.key === 'ArrowRight') next = this._wipe + step;
      else if (event.key === 'Home') next = 0;
      else if (event.key === 'End') next = 100;
      if (next == null) return;
      event.preventDefault?.();
      event.stopPropagation?.();
      this.setWipe(next);
    };

    this._dividerListeners = [
      [this.divider, 'pointerdown', onPointerDown],
      [this.divider, 'pointermove', onPointerMove],
      [this.divider, 'pointerup', onPointerUp],
      [this.divider, 'pointercancel', onPointerUp],
      [this.divider, 'keydown', onKeyDown],
      [this.stage, 'click', onStageClick],
    ];
    for (const [node, type, fn] of this._dividerListeners) node.addEventListener(type, fn);
  }

  _applyPaneSides() {
    this.paneA.classList.toggle('h3ccmp-pane-left', !this._swapped);
    this.paneA.classList.toggle('h3ccmp-pane-right', this._swapped);
    this.paneB.classList.toggle('h3ccmp-pane-left', this._swapped);
    this.paneB.classList.toggle('h3ccmp-pane-right', !this._swapped);
    this.swapButton.setAttribute('aria-pressed', String(this._swapped));
  }

  _applyWipe() {
    const rounded = Math.round(this._wipe * 10) / 10;
    const ariaVal = Math.round(this._wipe);
    this.root.style?.setProperty?.('--h3ccmp-wipe', `${rounded}%`);
    if (this.divider.style) this.divider.style.left = `${rounded}%`;
    this.divider.setAttribute('aria-valuenow', String(ariaVal));
    this.divider.setAttribute('aria-valuetext', `${ariaVal}%`);
    const leftDisabled = this._wipe <= 0;
    const rightDisabled = this._wipe >= 100;
    if (this.wipeStepLeftButton && !leftDisabled) this.wipeStepLeftButton.disabled = false;
    if (this.wipeStepRightButton && !rightDisabled) this.wipeStepRightButton.disabled = false;
    const active = typeof document !== 'undefined' ? document.activeElement : null;
    if (leftDisabled && this.wipeStepLeftButton && active === this.wipeStepLeftButton) {
      (this.wipeStepRightButton ?? this.divider)?.focus?.();
    } else if (rightDisabled && this.wipeStepRightButton && active === this.wipeStepRightButton) {
      (this.wipeStepLeftButton ?? this.divider)?.focus?.();
    }
    if (this.wipeStepLeftButton) this.wipeStepLeftButton.disabled = leftDisabled;
    if (this.wipeStepRightButton) this.wipeStepRightButton.disabled = rightDisabled;
    for (const { pct, button } of this.wipePresetButtons ?? []) {
      button.setAttribute('aria-pressed', String(Math.abs(this._wipe - pct) < 0.05));
    }
  }

  _applyLayout() {
    this.root.dataset.layout = this._layout;
    const isWipe = this._layout === 'wipe';
    this.divider.hidden = !isWipe;
    if (this.wipeGroup) this.wipeGroup.hidden = !isWipe;
    this.wipeButton.setAttribute('aria-pressed', String(isWipe));
    this.sideBySideButton.setAttribute('aria-pressed', String(!isWipe));
  }

  _applyAudio() {
    // Never allow both videos to be unmuted simultaneously.
    this.videoA.muted = this._audioSource !== 'a';
    this.videoB.muted = this._audioSource !== 'b';
    this.audioAButton.setAttribute('aria-pressed', String(this._audioSource === 'a'));
    this.audioBButton.setAttribute('aria-pressed', String(this._audioSource === 'b'));
    this.audioMuteButton.setAttribute('aria-pressed', String(this._audioSource === 'mute'));
  }

  // Synchronizes Take B to Take A (master clock), clamping to Take B's duration.
  // When `force` is false (during active playback), only seeks Take B if drift exceeds DRIFT_THRESHOLD_SEC (60ms).
  syncFollower({ force = false } = {}) {
    return this._syncFollower({ force });
  }

  _syncFollower({ force = false } = {}) {
    if (this._destroyed) return false;
    const masterTime = Number(this.videoA.currentTime) || 0;
    const durB = this.videoB.duration;
    const targetB = clampToDuration(masterTime, durB);
    const curB = Number(this.videoB.currentTime) || 0;
    const drift = Math.abs(curB - targetB);

    if (force || drift > DRIFT_THRESHOLD_SEC) {
      if ((this.videoB.readyState ?? 1) >= 1 || this.videoB.readyState === undefined) {
        this.videoB.currentTime = targetB;
      } else {
        this._pendingTimeB = targetB;
      }
      return true;
    }
    return false;
  }

  _startSyncLoop() {
    if (this._destroyed || this._rafId != null || typeof requestAnimationFrame !== 'function') return;
    const tick = () => {
      this._rafId = null;
      if (this._destroyed || this.videoA.paused || !this.root.isConnected) return;
      const masterTime = Number(this.videoA.currentTime) || 0;
      const durB = this.videoB.duration;
      const bPastEnd = Number.isFinite(durB) && durB >= 0 && masterTime >= durB;
      if (bPastEnd) {
        if (!this.videoB.paused) this.videoB.pause?.();
        if (Math.abs((Number(this.videoB.currentTime) || 0) - durB) > DRIFT_THRESHOLD_SEC) {
          this.videoB.currentTime = durB;
        }
      } else {
        this._syncFollower({ force: false });
        if (this.videoB.paused) this.videoB.play?.()?.catch?.(() => {});
      }
      this._syncScrubber(masterTime);
      this._onTimeChange?.(masterTime);
      this._rafId = requestAnimationFrame(tick);
    };
    this._rafId = requestAnimationFrame(tick);
  }

  _stopSyncLoop() {
    if (this._rafId != null && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(this._rafId);
    }
    this._rafId = null;
  }

  updateSources({ srcA, srcB, labelA, labelB, canUseB, useBTitle, dataset, preserveTime = true } = {}) {
    if (this._destroyed) return;
    if (dataset) Object.assign(this.dataset, { view: 'compare', ...dataset });
    if (labelA != null) {
      this._labelA = labelA;
      setText(this.tagA, labelA);
    }
    if (labelB != null) {
      this._labelB = labelB;
      setText(this.tagB, labelB);
    }
    const prevSrcA = this.videoA.getAttribute('src') || '';
    const prevSrcB = this.videoB.getAttribute('src') || '';
    const hadLoadedSource = Boolean(prevSrcA || prevSrcB);
    const srcAChanged = Boolean(srcA && prevSrcA !== srcA);
    const srcBChanged = Boolean(srcB && prevSrcB !== srcB);
    const rawPrior = this._pendingTimeA != null
      ? this._pendingTimeA
      : Number(this.videoA.currentTime);
    const priorTime = Number.isFinite(rawPrior) && rawPrior > 0 ? rawPrior : 0;
    const shouldPreserve = Boolean(preserveTime) && hadLoadedSource && priorTime > 0;
    const shouldReset = !preserveTime && hadLoadedSource;
    const wasPlayingA = !this.paused;

    if (srcBChanged) {
      this._useBusy = false;
    }
    if (typeof canUseB === 'boolean') this._canUseB = canUseB;
    if (useBTitle != null) this._useBTitle = useBTitle;
    this._applyUseBButton();

    if (srcAChanged) {
      if (wasPlayingA) {
        this._stopSyncLoop();
        this.videoA?.pause?.();
        if (!this.videoB.paused) this.videoB.pause?.();
      }
      if (shouldPreserve) {
        this._pendingTimeA = priorTime;
      } else {
        this._pendingTimeA = null;
        if (shouldReset && (this.videoA.readyState == null || this.videoA.readyState >= 1)) {
          this.videoA.currentTime = 0;
        }
      }
      this.videoA.src = srcA;
    } else if (shouldReset) {
      if (this.videoA.readyState == null || this.videoA.readyState >= 1) {
        this._pendingTimeA = null;
        this.videoA.currentTime = 0;
      } else {
        this._pendingTimeA = 0;
      }
    }

    if (srcBChanged) {
      if (shouldPreserve) {
        // When videoA is already loaded/playing without a pending seek, let onMetaB sync to live videoA.currentTime.
        this._pendingTimeB = this._pendingTimeA != null ? priorTime : null;
      } else {
        this._pendingTimeB = null;
        if (shouldReset && (this.videoB.readyState == null || this.videoB.readyState >= 1)) {
          this.videoB.currentTime = 0;
        }
      }
      this.videoB.src = srcB;
    } else if (shouldReset) {
      if (this.videoB.readyState == null || this.videoB.readyState >= 1) {
        this._pendingTimeB = null;
        this.videoB.currentTime = 0;
      } else {
        this._pendingTimeB = 0;
      }
    }

    this._applyAudio();
    this._syncPlayButton();
    if (srcAChanged && wasPlayingA) this._onStateChange?.();
    this._syncScrubber(this._pendingTimeA != null ? this._pendingTimeA : this.currentTime);
  }

  get layout() { return this._layout; }
  setLayout(layout) {
    const next = layout === 'side-by-side' ? 'side-by-side' : 'wipe';
    if (this._layout === next) return;
    this._layout = next;
    this._applyLayout();
    this._onLayoutChange?.(next);
  }

  get wipe() { return this._wipe; }
  setWipe(percent) {
    const next = clamp(percent, 0, 100);
    if (next === this._wipe) return;
    this._wipe = next;
    this._applyWipe();
    this._onWipeChange?.(next);
  }

  get swapped() { return this._swapped; }
  toggleSwap(force = undefined) {
    const next = typeof force === 'boolean' ? force : !this._swapped;
    if (next === this._swapped) return;
    this._swapped = next;
    this._applyPaneSides();
    this._onSwapChange?.(next);
  }

  get audioSource() { return this._audioSource; }
  setAudioSource(source) {
    const next = ['a', 'b', 'mute'].includes(source) ? source : 'a';
    this._audioSource = next;
    this._applyAudio();
    this._onAudioChange?.(next);
  }

  // Media adapter interface compatible with StageTransport and Studio
  get paused() {
    return this.videoA ? Boolean(this.videoA.paused) : true;
  }

  get duration() {
    return this.videoA?.duration ?? NaN;
  }

  get currentTime() {
    return Number(this.videoA?.currentTime) || 0;
  }

  set currentTime(value) {
    this.seek(value);
  }

  get playbackRate() {
    return this._playbackRate;
  }

  set playbackRate(rate) {
    const next = Number.isFinite(rate) && rate > 0 ? rate : 1;
    this._playbackRate = next;
    this._applyVideoRate(this.videoA, next);
    this._applyVideoRate(this.videoB, next);
  }

  get loop() {
    return this._loop;
  }

  set loop(value) {
    this._loop = Boolean(value);
    // Keep videoA.loop false so `ended` fires and loops both videos together cleanly.
    if (this.videoA) this.videoA.loop = false;
    if (this.videoB) this.videoB.loop = false;
  }

  seek(time, { fromScrubber = false } = {}) {
    if (this._destroyed) return;
    if (!fromScrubber) this._lastScrubSeekTime = null;
    const safe = Number.isFinite(time) ? Math.max(0, time) : 0;
    const targetA = clampToDuration(safe, this.videoA.duration);
    const targetB = clampToDuration(targetA, this.videoB.duration);

    if ((this.videoA.readyState ?? 1) >= 1 || this.videoA.readyState === undefined) {
      this._pendingTimeA = null;
      this.videoA.currentTime = targetA;
    } else {
      this._pendingTimeA = targetA;
    }

    if ((this.videoB.readyState ?? 1) >= 1 || this.videoB.readyState === undefined) {
      this._pendingTimeB = null;
      this.videoB.currentTime = targetB;
    } else {
      this._pendingTimeB = targetB;
    }

    this._syncScrubber(targetA, { fromScrubber });
    this._onTimeChange?.(targetA);
  }

  togglePlayback() {
    if (this._destroyed) return Promise.resolve();
    if (!this.paused) {
      this.pause();
      return Promise.resolve();
    }
    return this.play().catch(() => {});
  }

  stepFrames(delta = 1) {
    if (this._destroyed) return;
    const n = Number(delta);
    if (!Number.isFinite(n) || n === 0) return;
    const dur = this._scrubberDuration();
    if (!(dur > 0)) return;
    this._onStep?.(n);
    if (!this.paused) this.pause();
    const base = this._pendingTimeA != null ? this._pendingTimeA : this.currentTime;
    const raw = Math.max(0, base + (n / COMPARE_FPS));
    const target = clamp(raw, 0, dur);
    this.seek(target);
  }

  play() {
    if (this._destroyed) return Promise.resolve();
    this._applyAudio();
    this._applyVideoRate(this.videoA, this._playbackRate);
    this._applyVideoRate(this.videoB, this._playbackRate);
    this._syncFollower({ force: true });
    const masterTime = Number(this.videoA.currentTime) || 0;
    const durB = this.videoB.duration;
    const pA = this.videoA.play?.();
    if (!(Number.isFinite(durB) && durB >= 0 && masterTime >= durB)) {
      this.videoB.play?.()?.catch?.(() => {});
    }
    this._startSyncLoop();
    this._syncPlayButton();
    this._onStateChange?.();
    if (pA && typeof pA.then === 'function') {
      return Promise.resolve(pA).catch(() => {
        if (this._destroyed) return;
        this._stopSyncLoop();
        if (!this.videoB.paused) this.videoB.pause?.();
        this._syncPlayButton();
        this._onStateChange?.();
      });
    }
    return Promise.resolve();
  }

  pause() {
    if (this._destroyed) return;
    this._stopSyncLoop();
    this.videoA?.pause?.();
    this.videoB?.pause?.();
    this._syncFollower({ force: true });
    this._syncPlayButton();
    this._onStateChange?.();
  }

  // Releases both <video> elements so Windows never holds file locks during take move/delete.
  release() {
    this._stopSyncLoop();
    this._pendingTimeA = null;
    this._pendingTimeB = null;
    for (const video of [this.videoA, this.videoB]) {
      if (!video) continue;
      try { video.pause?.(); } catch {}
      try { video.removeAttribute?.('src'); } catch {}
      try { video.load?.(); } catch {}
    }
    this._syncPlayButton();
  }

  destroy() {
    if (this._destroyed) return;
    this._destroyed = true;
    this._scrubbing = false;
    this._scrubPointerId = null;
    this._lastScrubSeekTime = null;
    this._suppressStageClickUntil = 0;
    this.release();
    for (const [node, type, fn] of this._listeners ?? []) {
      node?.removeEventListener?.(type, fn);
    }
    for (const [node, type, fn] of this._dividerListeners ?? []) {
      node?.removeEventListener?.(type, fn);
    }
    for (const [node, type, fn] of this._scrubberListeners ?? []) {
      node?.removeEventListener?.(type, fn);
    }
    this._listeners = [];
    this._dividerListeners = [];
    this._scrubberListeners = [];
  }
}
