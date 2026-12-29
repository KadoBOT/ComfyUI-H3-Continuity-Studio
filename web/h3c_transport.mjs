// Compact NLE transport & non-destructive editing bar mounted inside the Studio Timeline footer.
// Emits custom events (`h3c-range-set`, `h3c-split`, `h3c-branch`, `h3c-freeze`, `h3c-edit-chunk`, `h3c-toggle-loop`,
// plus playback events) and exposes `registerAction()` for Milestone 2 surgical quick-create actions.
import { setText } from './h3c_dom.mjs?v=59dbfd6fe908';
import { decorateIcon, icon, setIconLabel } from './h3c_icons.mjs?v=e91c97b6efd3';
import { bindActionButton, syncToggleButton } from './h3c_a11y.mjs?v=86429c164546';

const STYLE_ID = 'h3c-transport-style';
const FPS = 24;
export const PLAYBACK_RATES = [0.25, 0.5, 0.75, 1, 1.5, 2, 4];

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
  background: #161920; border: 1px solid #2c313c; border-radius: 6px; font-size: 12px; color: #dfe3ea; }
.h3c-transport[hidden] { display: none !important; }
.h3c-tr-group { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 3px; min-width: 0; }
.h3c-tr-group + .h3c-tr-group { padding-left: 8px; border-left: 1px solid #2c313c; }
.h3c-tr-actions { margin-left: auto; gap: 4px; }
.h3c-tr-tools { display: inline-flex; align-items: center; gap: 2px; }
.h3c-tr-tools:empty { display: none; }
.h3c-tr-sep { width: 1px; height: 18px; background: #2c313c; margin: 0 3px; flex: 0 0 1px; }
.h3c-tr-extra { display: inline-flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.h3c-tr-extra:empty { display: none; }
.h3c-tr-menu-wrap { position: relative; display: inline-flex; align-items: center; }
.h3c-tr-menu { position: absolute; top: calc(100% + 4px); right: 0; z-index: 60; min-width: 170px;
  padding: 4px; border-radius: 6px; background: #181c24; border: 1px solid #3a4252;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45); display: flex; flex-direction: column; gap: 2px; }
.h3c-tr-menu[hidden] { display: none !important; }
.h3cx-studio .h3c-transport .h3c-tr-menu-item, .h3c-transport .h3c-tr-menu-item {
  width: 100%; justify-content: flex-start; text-align: left; padding: 5px 8px; border-radius: 4px;
  border-color: transparent; background: transparent; color: #dfe3ea; font-size: 12px; }
.h3cx-studio .h3c-transport .h3c-tr-menu-item:hover:not(:disabled),
.h3c-transport .h3c-tr-menu-item:hover:not(:disabled) { background: #272d3a; border-color: #3a4457; color: #fff; }
.h3cx-studio .h3c-transport .h3c-tr-menu-item:focus-visible,
.h3c-transport .h3c-tr-menu-item:focus-visible { outline: 2px solid #8fbcff; outline-offset: -2px; }
.h3cx-studio .h3c-transport .h3ct-button, .h3c-transport .h3ct-button { min-height: 26px; padding: 2px 8px; font-size: 12px; line-height: 1.2; white-space: nowrap; }
.h3cx-studio .h3c-transport .h3ci-button:has(>.h3ci-sr), .h3c-transport .h3ci-button:has(>.h3ci-sr) { min-width: 26px; min-height: 26px; padding: 4px !important; }
.h3c-transport .h3ci-button svg { width: 15px; height: 15px; flex: 0 0 15px; }
.h3cx-studio .h3c-transport .h3ct-button[aria-pressed="true"], .h3c-transport .h3ct-button[aria-pressed="true"] { background: var(--h3b-pressed, #2a3a55); border-color: var(--h3b-pressed-line, #5b84c9); color: #e3edff; }
.h3cx-studio .h3c-transport .h3c-tr-play, .h3c-transport .h3c-tr-play { background: #252a33 !important; border-color: #3a414d !important; color: #eef3fb !important; padding: 3px 9px !important; }
.h3cx-studio .h3c-transport .h3c-tr-play:hover:not(:disabled), .h3c-transport .h3c-tr-play:hover:not(:disabled) { background: #2f3644 !important; border-color: #526078 !important; color: #fff !important; }
.h3cx-studio .h3c-transport .h3c-tr-play[aria-pressed="true"], .h3c-transport .h3c-tr-play[aria-pressed="true"] { background: var(--h3b-pressed, #2a3a55) !important; border-color: var(--h3b-pressed-line, #5b84c9) !important; color: #e3edff !important; }
.h3c-tr-speed { font: 600 10px/1.1 ui-monospace, SFMono-Regular, Menlo, monospace; font-variant-numeric: tabular-nums;
  padding: 1px 4px; border-radius: 3px; background: #2a3a55; color: #d6e5ff; }
.h3c-tr-speed[hidden] { display: none !important; }
.h3c-tr-timecode { display: inline-flex; align-items: center; margin-left: 3px; padding: 3px 8px; border-radius: 4px;
  background: #111318; border: 1px solid #2c313c; color: #e6ecf5; font: 500 12px/1.25 ui-monospace, SFMono-Regular, Menlo, monospace;
  font-variant-numeric: tabular-nums; white-space: nowrap; }
.h3cx-studio .h3c-transport .h3c-tr-rate, .h3c-transport .h3c-tr-rate { min-height: 26px; padding: 2px 6px; border-radius: 4px;
  background: #111318; border: 1px solid #2c313c; color: #e6ecf5;
  font: 500 12px/1.2 ui-monospace, SFMono-Regular, Menlo, monospace; font-variant-numeric: tabular-nums; cursor: pointer; }
.h3cx-studio .h3c-transport .h3c-tr-rate:hover:not(:disabled), .h3c-transport .h3c-tr-rate:hover:not(:disabled) {
  border-color: #526078; background: #1a1e27; }
.h3cx-studio .h3c-transport .h3c-tr-rate:focus-visible, .h3c-transport .h3c-tr-rate:focus-visible {
  outline: 2px solid #8fbcff; outline-offset: 1px; }
.h3cx-studio .h3c-transport .h3c-tr-rate:disabled, .h3c-transport .h3c-tr-rate:disabled {
  opacity: 0.45; cursor: default; }
.h3c-tr-range-badge { display: inline-flex; align-items: center; gap: 4px; padding: 1px 3px 1px 7px; border-radius: 4px;
  background: #23334c; border: 1px solid #496fa8; color: #d6e5ff; font: 500 11px/1.3 ui-monospace, SFMono-Regular, Menlo, monospace;
  font-variant-numeric: tabular-nums; white-space: nowrap; }
.h3c-tr-range-badge[hidden] { display: none !important; }
.h3cx-studio .h3c-transport .h3c-tr-range-clear, .h3c-transport .h3c-tr-range-clear { padding: 0 4px; min-height: var(--h3c-target-min, 24px); min-width: var(--h3c-target-min, 24px); border-color: transparent;
  background: transparent; color: #c7d9f7; font-size: 13px; line-height: 1; }
.h3cx-studio .h3c-transport .h3c-tr-range-clear:hover:not(:disabled), .h3c-transport .h3c-tr-range-clear:hover:not(:disabled) { background: #ffffff1a; color: #fff; }
.h3c-tr-range-clear:focus-visible { outline: 2px solid #8fbcff; outline-offset: 1px; }
.h3c-tr-edit-chunk { font-weight: 600; }
@media (max-width: 899px) {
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
    margin-left: 0; padding: 2px 6px; font-size: 11px;
  }
  .h3cx-studio .h3c-transport .h3c-tr-rate {
    min-height: 32px; padding: 2px 5px; font-size: 11px;
  }
}
@media (pointer: coarse) {
  .h3cx-studio .h3c-transport .h3c-tr-range-clear, .h3c-transport .h3c-tr-range-clear {
    min-width: var(--h3c-target-coarse, 44px); min-height: var(--h3c-target-coarse, 44px);
  }
}
`;

function injectStyle() {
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
  constructor({ fps = FPS } = {}) {
    injectStyle();
    this.fps = fps;
    this.frame = null;
    this.playing = false;
    this._playIconPlaying = false;
    this.shuttleSpeed = 0;
    this.playbackRate = 1;
    this.range = null;
    this.rangeIn = null;
    this.rangeOut = null;
    this.loop = false;
    this.readOnly = false;
    this.extraActions = new Map();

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
    this.revButton = iconBtn('rewind', 'Rewind (J)', 'Rewind (J)', () => emit('h3c-transport-shuttle', { dir: -1 }), 'h3c-tr-rev');
    this.revSpeedEl = el('span', 'h3c-tr-speed', '');
    this.revSpeedEl.hidden = true;
    this.revButton.append(this.revSpeedEl);
    this.revButton.setAttribute('aria-pressed', 'false');

    this.stepBackButton = iconBtn(
      'stepBack',
      'Previous frame',
      'Previous frame (← · Shift+← −17f)',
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
      'Next frame (→ · Shift+→ +17f)',
      () => emit('h3c-transport-step', { frames: 1 }),
      'h3c-tr-step-fwd',
    );

    this.fwdButton = iconBtn('fastForward', 'Fast forward (L)', 'Fast forward (L)', () => emit('h3c-transport-shuttle', { dir: 1 }), 'h3c-tr-fwd');
    this.fwdSpeedEl = el('span', 'h3c-tr-speed', '');
    this.fwdSpeedEl.hidden = true;
    this.fwdButton.append(this.fwdSpeedEl);
    this.fwdButton.setAttribute('aria-pressed', 'false');

    this.timecodeEl = el('span', 'h3c-tr-timecode', formatTimecode(0, this.fps));
    this.timecodeEl.title = 'Playhead timecode and frame';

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
    playbackGroup.append(this.revButton, this.stepBackButton, this.playButton, this.stepFwdButton, this.fwdButton, this.timecodeEl, this.rateSelect);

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
    this.splitButton = iconBtn('scissors', 'Split clip', 'Split clip at playhead (S)', () => {
      emit('h3c-split', { frame: this.frame ?? 0 });
    }, 'h3c-tr-split');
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
      'Edit range',
      'Edit marked In/Out range with AI, or click across a cut to open a Bridge (never auto-renders)',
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

    root.append(playbackGroup, rangeGroup, actionsGroup);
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
      readOnly: this.readOnly,
    };
  }

  // Clean extension point for Milestone 2 quick-create buttons (e.g. `Audio`, `Fix frame`, `Grab frame`).
  registerAction({ id, label, icon: iconName = '', title = '', className = '', onClick = null, event = null, isEnabled = null, getTitle = null, menu = null } = {}) {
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
      wrap = el('span', 'h3c-tr-menu-wrap');
      node.setAttribute('aria-haspopup', 'menu');
      node.setAttribute('aria-expanded', 'false');
      wrap.append(node, menu);
      this.extraActionsSlot.append(wrap);
    } else {
      this.extraActionsSlot.append(node);
    }
    this.extraActions.set(id, { button: node, wrap, isEnabled, getTitle });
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
    this.extraActions.delete(id);
    return true;
  }

  update(state = {}) {
    if (Object.hasOwn(state, 'frame')) this.frame = Number.isFinite(state.frame) ? state.frame : null;
    if (Object.hasOwn(state, 'playing')) this.playing = Boolean(state.playing);
    if (Object.hasOwn(state, 'shuttleSpeed')) this.shuttleSpeed = Number(state.shuttleSpeed) || 0;
    if (Object.hasOwn(state, 'playbackRate')) this.playbackRate = clampPlaybackRate(state.playbackRate, this.playbackRate || 1);
    if (Object.hasOwn(state, 'range')) this.range = state.range ?? null;
    if (Object.hasOwn(state, 'rangeIn')) this.rangeIn = Number.isFinite(state.rangeIn) ? state.rangeIn : null;
    if (Object.hasOwn(state, 'rangeOut')) this.rangeOut = Number.isFinite(state.rangeOut) ? state.rangeOut : null;
    if (Object.hasOwn(state, 'loop')) this.loop = Boolean(state.loop);
    if (Object.hasOwn(state, 'readOnly')) this.readOnly = Boolean(state.readOnly);

    const hasClip = state.hasClip ?? true;
    const hasMedia = state.hasVideo ?? true;
    const locked = this.readOnly;

    setText(this.timecodeEl, formatTimecode(this.frame ?? 0, this.fps));

    this._playIconPlaying = this.playing;
    syncToggleButton(this.playButton, {
      pressed: this.playing,
      label: 'Play',
      title: this.playing ? 'Pause (Space)' : 'Play (Space)',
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
  }
}
