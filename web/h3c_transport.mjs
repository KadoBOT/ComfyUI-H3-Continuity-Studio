// Compact NLE transport & non-destructive editing bar mounted beneath the Studio Stage <video>.
// Emits custom events (`h3c-range-set`, `h3c-split`, `h3c-branch`, `h3c-freeze`, `h3c-edit-chunk`, `h3c-toggle-loop`,
// plus playback events) and exposes `registerAction()` for Milestone 2 surgical quick-create actions.
import { setText } from './h3c_dom.mjs?v=584a9bf55653';

const STYLE_ID = 'h3c-transport-style';
const FPS = 24;

const CSS = `
.h3c-transport { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 10px; padding: 5px 8px;
  background: #1a1d24; border: 1px solid #2c313c; border-radius: 6px; font-size: 12px; color: #dfe3ea; }
.h3c-transport[hidden] { display: none !important; }
.h3c-tr-group { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 4px; min-width: 0; }
.h3c-tr-group + .h3c-tr-group { padding-left: 8px; border-left: 1px solid #2c313c; }
.h3c-tr-actions { margin-left: auto; }
.h3c-tr-extra { display: inline-flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.h3c-tr-extra:empty { display: none; }
.h3c-transport .h3ct-button { min-height: 26px; padding: 2px 7px; font-size: 12px; line-height: 1.2; white-space: nowrap; }
.h3c-transport .h3ct-button[aria-pressed="true"] { background: var(--h3b-pressed, #2a3a55); border-color: var(--h3b-pressed-line, #5b84c9); color: #e3edff; }
.h3c-tr-timecode { display: inline-flex; align-items: center; padding: 2px 7px; border-radius: 4px;
  background: #111318; border: 1px solid #2c313c; color: #e6ecf5; font: 500 12px/1.3 ui-monospace, SFMono-Regular, Menlo, monospace;
  font-variant-numeric: tabular-nums; white-space: nowrap; }
.h3c-tr-range-badge { display: inline-flex; align-items: center; gap: 4px; padding: 1px 6px; border-radius: 4px;
  background: #23334c; border: 1px solid #496fa8; color: #d6e5ff; font-size: 11px; font-variant-numeric: tabular-nums; white-space: nowrap; }
.h3c-tr-range-badge[hidden] { display: none !important; }
.h3c-tr-range-clear { padding: 0 4px !important; min-height: 20px !important; min-width: 20px !important; border-color: transparent !important;
  background: transparent !important; color: #c7d9f7 !important; }
.h3c-tr-range-clear:hover:not(:disabled) { background: #ffffff1a !important; color: #fff !important; }
.h3c-tr-edit-chunk { font-weight: 600; }
@media (max-width: 899px) {
  .h3c-tr-group + .h3c-tr-group { padding-left: 0; border-left: 0; }
  .h3c-tr-actions { margin-left: 0; }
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

export function formatRangeBadge(range, rangeIn = null, rangeOut = null, fps = FPS) {
  if (range && Number.isFinite(range.inFrame) && Number.isFinite(range.outFrame) && range.outFrame > range.inFrame) {
    const dur = ((range.outFrame - range.inFrame) / fps).toFixed(2);
    return `f${range.inFrame}–f${range.outFrame} (${dur}s)`;
  }
  if (Number.isFinite(rangeIn)) return `In f${Math.round(rangeIn)}`;
  if (Number.isFinite(rangeOut)) return `Out f${Math.round(rangeOut)}`;
  return '';
}

export class StageTransport {
  constructor({ fps = FPS } = {}) {
    injectStyle();
    this.fps = fps;
    this.frame = null;
    this.playing = false;
    this.shuttleSpeed = 0;
    this.range = null;
    this.rangeIn = null;
    this.rangeOut = null;
    this.loop = false;
    this.readOnly = false;
    this.extraActions = new Map();

    const root = this.root = el('div', 'h3c-transport');
    root.setAttribute('role', 'toolbar');
    root.setAttribute('aria-label', 'Stage transport and editing');

    const emit = (type, detail = {}) => {
      root.dispatchEvent(new CustomEvent(type, { bubbles: true, detail }));
    };

    const btn = (label, title, onClick, className = '') => {
      const node = el('button', `h3ct-button ${className}`.trim(), label);
      node.type = 'button';
      if (title) node.title = title;
      node.addEventListener('click', (event) => {
        event.preventDefault();
        onClick(event);
      });
      return node;
    };

    // 1. Playback & frame-stepping controls
    this.revButton = btn('◀◀ J', 'Shuttle reverse (J)', () => emit('h3c-transport-shuttle', { dir: -1 }), 'h3c-tr-rev');
    this.revButton.setAttribute('aria-pressed', 'false');
    this.stepBackButton = btn('−1f', 'Step back 1 frame (←; Shift+← for −17f)', () => emit('h3c-transport-step', { frames: -1 }), 'h3c-tr-step-back');
    this.playButton = btn('▶', 'Play / Pause (Space; K pauses)', () => emit('h3c-transport-play', {}), 'h3c-tr-play');
    this.playButton.setAttribute('aria-label', 'Play');
    this.playButton.setAttribute('aria-pressed', 'false');
    this.stepFwdButton = btn('+1f', 'Step forward 1 frame (→; Shift+→ for +17f)', () => emit('h3c-transport-step', { frames: 1 }), 'h3c-tr-step-fwd');
    this.fwdButton = btn('▶▶ L', 'Shuttle forward (L)', () => emit('h3c-transport-shuttle', { dir: 1 }), 'h3c-tr-fwd');
    this.fwdButton.setAttribute('aria-pressed', 'false');
    this.timecodeEl = el('output', 'h3c-tr-timecode', formatTimecode(0, this.fps));
    this.timecodeEl.setAttribute('aria-label', 'Playhead timecode and frame');

    const playbackGroup = el('div', 'h3c-tr-group h3c-tr-playback');
    playbackGroup.append(this.revButton, this.stepBackButton, this.playButton, this.stepFwdButton, this.fwdButton, this.timecodeEl);

    // 2. Range [In, Out] & Loop controls
    this.inButton = btn('In [', 'Mark range In at playhead (I)', () => {
      emit('h3c-range-set', { kind: 'in', frame: this.frame ?? 0 });
    }, 'h3c-tr-in');
    this.outButton = btn('Out ]', 'Mark range Out at playhead (O)', () => {
      emit('h3c-range-set', { kind: 'out', frame: this.frame ?? 0 });
    }, 'h3c-tr-out');
    this.rangeTextEl = el('span', null, '');
    this.clearRangeButton = btn('×', 'Clear [In, Out] range (Alt+X)', () => {
      emit('h3c-range-set', { kind: 'clear', frame: null });
    }, 'h3c-tr-range-clear');
    this.clearRangeButton.setAttribute('aria-label', 'Clear In/Out range');
    this.rangeBadgeEl = el('span', 'h3c-tr-range-badge');
    this.rangeBadgeEl.hidden = true;
    this.rangeBadgeEl.append(this.rangeTextEl, this.clearRangeButton);
    this.loopButton = btn('Loop', 'Toggle looping playback of the [In, Out] range', () => {
      emit('h3c-toggle-loop', { loop: !this.loop });
    }, 'h3c-tr-loop');
    this.loopButton.setAttribute('aria-pressed', 'false');

    const rangeGroup = el('div', 'h3c-tr-group h3c-tr-range');
    rangeGroup.append(this.inButton, this.outButton, this.rangeBadgeEl, this.loopButton);

    // 3. Non-destructive editing & AI chunk actions (+ clean M2 extension slot)
    this.splitButton = btn('Split (S)', 'Non-destructive Razor Split at playhead (S)', () => {
      emit('h3c-split', { frame: this.frame ?? 0 });
    }, 'h3c-tr-split');
    this.branchButton = btn('Branch', 'Branch / Continue from playhead frame (snaps to 17f carry grid)', () => {
      emit('h3c-branch', { frame: this.frame ?? 0 });
    }, 'h3c-tr-branch');
    this.freezeButton = btn('Freeze', 'Insert 1s (24f) CPU freeze-frame hold at playhead', () => {
      emit('h3c-freeze', { frame: this.frame ?? 0 });
    }, 'h3c-tr-freeze');
    this.editChunkButton = btn('✦ Edit Chunk with AI', 'Edit marked [In, Out] range with AI (or open Bridge on a cross-cut seam; never auto-renders)', () => {
      emit('h3c-edit-chunk', {
        inFrame: this.range?.inFrame ?? null,
        outFrame: this.range?.outFrame ?? null,
        frame: this.frame ?? 0,
      });
    }, 'h3ct-primary h3c-tr-edit-chunk');
    this.extraActionsSlot = el('span', 'h3c-tr-extra');

    const actionsGroup = el('div', 'h3c-tr-group h3c-tr-actions');
    actionsGroup.append(this.splitButton, this.branchButton, this.freezeButton, this.editChunkButton, this.extraActionsSlot);

    root.append(playbackGroup, rangeGroup, actionsGroup);
  }

  snapshot() {
    return {
      frame: this.frame,
      playing: this.playing,
      shuttleSpeed: this.shuttleSpeed,
      range: this.range ? { ...this.range } : null,
      rangeIn: this.rangeIn,
      rangeOut: this.rangeOut,
      loop: this.loop,
      readOnly: this.readOnly,
    };
  }

  // Clean extension point for Milestone 2 quick-create buttons (e.g. `Audio Patch`, `Fix Still Frame`).
  registerAction({ id, label, title = '', className = '', onClick = null, event = null, isEnabled = null } = {}) {
    if (!id) throw new Error('StageTransport.registerAction requires a nonempty id.');
    this.unregisterAction(id);
    const node = el('button', `h3ct-button ${className}`.trim(), label ?? id);
    node.type = 'button';
    node.dataset.actionId = String(id);
    if (title) node.title = title;
    node.addEventListener('click', (ev) => {
      ev.preventDefault();
      const detail = this.snapshot();
      if (typeof onClick === 'function') onClick(detail, ev);
      if (event) this.root.dispatchEvent(new CustomEvent(event, { bubbles: true, detail }));
    });
    this.extraActions.set(id, { button: node, isEnabled });
    this.extraActionsSlot.append(node);
    if (typeof isEnabled === 'function') node.disabled = !isEnabled(this.snapshot());
    else node.disabled = this.readOnly;
    return node;
  }

  unregisterAction(id) {
    const existing = this.extraActions.get(id);
    if (!existing) return false;
    existing.button.remove();
    this.extraActions.delete(id);
    return true;
  }

  update(state = {}) {
    if (Object.hasOwn(state, 'frame')) this.frame = Number.isFinite(state.frame) ? state.frame : null;
    if (Object.hasOwn(state, 'playing')) this.playing = Boolean(state.playing);
    if (Object.hasOwn(state, 'shuttleSpeed')) this.shuttleSpeed = Number(state.shuttleSpeed) || 0;
    if (Object.hasOwn(state, 'range')) this.range = state.range ?? null;
    if (Object.hasOwn(state, 'rangeIn')) this.rangeIn = Number.isFinite(state.rangeIn) ? state.rangeIn : null;
    if (Object.hasOwn(state, 'rangeOut')) this.rangeOut = Number.isFinite(state.rangeOut) ? state.rangeOut : null;
    if (Object.hasOwn(state, 'loop')) this.loop = Boolean(state.loop);
    if (Object.hasOwn(state, 'readOnly')) this.readOnly = Boolean(state.readOnly);

    const hasClip = state.hasClip ?? true;
    const hasMedia = state.hasVideo ?? true;
    const locked = this.readOnly;

    setText(this.timecodeEl, formatTimecode(this.frame ?? 0, this.fps));
    setText(this.playButton, this.playing ? '❚❚' : '▶');
    this.playButton.setAttribute('aria-label', this.playing ? 'Pause' : 'Play');
    this.playButton.setAttribute('aria-pressed', String(this.playing));

    const revActive = this.shuttleSpeed < 0;
    const fwdActive = this.shuttleSpeed > 1;
    setText(this.revButton, revActive ? `◀◀ ${Math.abs(this.shuttleSpeed)}×` : '◀◀ J');
    this.revButton.setAttribute('aria-pressed', String(revActive));
    setText(this.fwdButton, fwdActive ? `▶▶ ${this.shuttleSpeed}×` : '▶▶ L');
    this.fwdButton.setAttribute('aria-pressed', String(fwdActive));

    this.playButton.disabled = !hasMedia;
    this.revButton.disabled = !hasMedia;
    this.fwdButton.disabled = !hasMedia;

    const rangeText = formatRangeBadge(this.range, this.rangeIn, this.rangeOut, this.fps);
    setText(this.rangeTextEl, rangeText);
    this.rangeBadgeEl.hidden = !rangeText;
    this.loopButton.setAttribute('aria-pressed', String(this.loop));

    this.inButton.disabled = !hasClip;
    this.outButton.disabled = !hasClip;
    this.splitButton.disabled = locked || !hasClip;
    this.branchButton.disabled = locked || !hasClip;
    this.freezeButton.disabled = locked || !hasClip;
    this.editChunkButton.disabled = locked || !hasClip;

    const snap = this.snapshot();
    for (const { button, isEnabled } of this.extraActions.values()) {
      button.disabled = typeof isEnabled === 'function' ? !isEnabled(snap) : (locked || !hasClip);
    }
  }
}
