// Zero-width overlaid Seam pills for clip boundaries and Join & Bridge Inspector panel.
// Seam anchors always occupy width: 0px (position: absolute) so clips stay 100% frame-accurate
// against the time ruler, audio waveforms, beat ticks, and Whisper timed-text cues across zoom levels.
import * as model from './h3c_timeline_model.mjs?v=cc7e1fa1bbbb';
import * as tracks from './h3c_tracks.mjs?v=7ca9b2420dfa';
import {decorateIcon, icon} from './h3c_icons.mjs?v=951ac31ac8a3';
import {createComboField} from './h3c_combo_field.mjs?v=d97c2ea8834d';
import {JOIN_BRIDGE_CUE} from './h3c_presets.mjs?v=66b78c1439bb';
import {bridgeLine} from './h3c_bridges.mjs?v=2e953f49dc08';

const STYLE_ID = 'h3m-seam-style';
const JOIN_LABELS = {continue: 'Continue', transition: 'Transition', cut: 'Cut', new_scene: 'New scene'};
const MOBILE_QUERY = '(max-width:600px), (max-width:1100px) and (max-height:500px)';

const CSS = `
.h3m-seam-layer {
  position: absolute;
  inset: 0;
  pointer-events: none;
  z-index: 4;
  overflow: visible;
}
.h3m-seam-anchor {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 0px;
  pointer-events: none;
  overflow: visible;
  z-index: 4;
}
.h3m-seam-pill {
  position: absolute;
  top: 50%;
  left: 0;
  transform: translate(-50%, -50%);
  pointer-events: auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 20px;
  height: 20px;
  min-height: 20px !important;
  padding: 0 4px !important;
  border-radius: 999px;
  border: 1px solid rgba(234, 234, 239, 0.22);
  background: var(--h3m-elevated, #28282E);
  color: var(--h3m-ink-muted, #9595A3);
  cursor: pointer;
  box-shadow: 0 2px 6px rgba(0, 0, 0, 0.45);
  transition: transform 120ms cubic-bezier(0.16, 1, 0.3, 1), background-color 120ms cubic-bezier(0.16, 1, 0.3, 1), border-color 120ms cubic-bezier(0.16, 1, 0.3, 1), color 120ms cubic-bezier(0.16, 1, 0.3, 1);
}
.h3m-seam-pill svg {
  width: 12px;
  height: 12px;
  flex: 0 0 12px;
  pointer-events: none;
}
.h3m-seam-pill:hover,
.h3m-seam-pill:focus-visible {
  transform: translate(-50%, -50%) scale(1.12);
  border-color: var(--h3m-signal, #2AA9A1);
  color: var(--h3m-ink, #EAEAEF);
  background: #303038;
  z-index: 6;
}
.h3m-seam-pill:focus-visible {
  outline: 2px solid var(--h3m-signal, #2AA9A1);
  outline-offset: 2px;
}
.h3m-seam-pill.is-selected {
  border-color: var(--h3m-signal, #2AA9A1);
  background: #1B3D3B;
  color: var(--h3m-ink, #EAEAEF);
}
.h3m-seam-pill[data-join-kind="cut"] {
  border-color: rgba(234, 234, 239, 0.36);
  color: var(--h3m-ink, #EAEAEF);
}
.h3m-seam-pill[data-join-kind="new_scene"] {
  border-color: rgba(212, 154, 58, 0.55);
  color: #F3CA7A;
}
.h3m-seam-pill[data-join-kind="transition"] {
  border-color: rgba(42, 169, 161, 0.45);
  color: var(--h3m-signal-tint, #C2DCD9);
}
.h3m-seam-pill.is-bridge {
  border-color: var(--h3m-signal, #2AA9A1);
  background: #1C3535;
  color: var(--h3m-ink, #EAEAEF);
}
.h3m-seam-pill.is-bridge-replace {
  border-style: dashed;
  border-color: var(--h3m-warn, #D49A3A);
  background: #31271A;
  color: #F3CA7A;
}
.h3m-seam-pill.is-bridge.done {
  border-color: var(--h3m-done, #3B8F6A);
  background: #1E382C;
  color: #C7E8D8;
}
.h3m-seam-pill.is-bridge.next {
  border-color: var(--h3m-warn, #D49A3A);
}
.h3m-seam-pill.is-bridge.problem {
  border-color: var(--h3m-error, #D95B57);
  background: #3A2022;
  color: #F6A29F;
}
.h3m-seam-pill.is-bridge.pending,
.h3m-seam-pill.is-bridge.waiting,
.h3m-seam-pill.is-bridge.review {
  border-style: dashed;
}
.h3m-seam-pill.is-dense:not(.is-selected):not(.is-adjacent-selected):not(.is-bridge):not(:hover):not(:focus-visible) {
  opacity: 0;
  pointer-events: none;
  transform: translate(-50%, -50%) scale(0.5);
}
.h3m-seam-pill.is-dense.is-bridge:not(.is-selected):not(.is-adjacent-selected):not(:hover):not(:focus-visible) {
  min-width: 14px;
  height: 14px;
  min-height: 14px !important;
  padding: 0 2px !important;
}
.h3m-seam-pill.is-dense.is-bridge:not(.is-selected):not(.is-adjacent-selected):not(:hover):not(:focus-visible) svg {
  width: 9px;
  height: 9px;
  flex: 0 0 9px;
}
@media ${MOBILE_QUERY}, (pointer: coarse) {
  .h3m-seam-pill {
    min-width: 28px;
    height: 28px;
    min-height: 28px !important;
  }
  .h3m-seam-pill::after {
    content: '';
    position: absolute;
    inset: -8px;
  }
}
@media (prefers-reduced-motion: reduce) {
  .h3m-seam-pill { transition: none; }
}
`;

function injectStyle() {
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

function seamSvg(kind, bridge) {
  if (bridge) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    for (const [k, v] of Object.entries({
      viewBox: '0 0 24 24', width: '12', height: '12', fill: 'none', stroke: 'currentColor',
      'stroke-width': '1.5', 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true',
    })) svg.setAttribute(k, v);
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    // Diamond bridge glyph (solid outline for insert, split diamond for replace)
    path.setAttribute('d', model.isReplacement(bridge)
      ? 'M12 3l9 9-9 9-9-9z M8 12h8'
      : 'M12 3l9 9-9 9-9-9z');
    svg.append(path);
    return svg;
  }
  if (kind === 'cut') return icon('cut');
  if (kind === 'new_scene') return icon('bookmark');
  if (kind === 'transition') return icon('motion');
  return icon('link');
}

export function renderSeamPills(container, state, {
  totalFrames,
  selectedSeamIndex = null,
  selectedBoxIndex = null,
  containerWidth = null,
  onSelectSeam = null,
  trackId = null,
  bridgeStatusOf = null,
} = {}) {
  if (!container || !state) return;
  injectStyle();
  for (const old of [...container.children]) {
    if (old.classList?.contains?.('h3m-seam-anchor')) old.remove();
  }
  const boxes = state.boxes ?? [];
  const trackEl = container.classList?.contains?.('h3m-seam-layer') ? container.parentElement : container;
  if (boxes.length < 2) {
    container.classList?.remove?.('is-dense');
    trackEl?.classList?.remove?.('is-dense');
    return;
  }
  const denom = Math.max(1, Number(totalFrames) || tracks.durationFrames(state) || model.totalFrames(state) || 1);
  const tracked = tracks.enabled(state);
  const pxWidth = Number.isFinite(containerWidth) && containerWidth > 0
    ? containerWidth
    : (container.clientWidth || container.parentElement?.clientWidth || 0);
  let anyDense = false;

  for (let index = 0; index < boxes.length; index += 1) {
    const box = boxes[index];
    if (trackId != null && box.track !== trackId) continue;
    const prev = tracked ? tracks.previousIndex(state, index, false) : (index > 0 ? index - 1 : null);
    if (prev == null) continue;

    const boundaryFrame = tracks.startFrame(state, box.id);
    const leftPct = `${100 * boundaryFrame / denom}%`;
    const prevFrames = boxes[prev]?.frames ?? box.frames ?? 0;
    const minClipPx = pxWidth > 0 ? (Math.min(prevFrames, box.frames || 0) / denom) * pxWidth : Infinity;
    const dense = minClipPx < 38;
    if (dense) anyDense = true;
    const kind = model.joinKind(box);
    const kindLabel = JOIN_LABELS[kind] ?? 'Continue';
    const bridge = model.bridgeOf(state, index);
    const replacing = bridge ? model.isReplacement(bridge) : false;
    const bridgeStatus = bridge && typeof bridgeStatusOf === 'function' ? bridgeStatusOf(box.id) : null;
    const problem = bridge ? model.bridgeProblem(state, index) : '';
    const line = bridge ? bridgeLine(bridgeStatus, problem) : null;

    const anchor = el('div', 'h3m-seam-anchor');
    anchor.dataset.seamIndex = String(index);
    anchor.dataset.boxId = box.id;
    anchor.style.position = 'absolute';
    anchor.style.width = '0px';
    anchor.style.left = leftPct;

    const pill = el('button', 'h3m-seam-pill');
    pill.type = 'button';
    pill.dataset.seamIndex = String(index);
    pill.dataset.boxId = box.id;
    pill.dataset.joinKind = kind;
    const selected = index === selectedSeamIndex;
    const adjacentSelected = selectedBoxIndex != null && (index === selectedBoxIndex || prev === selectedBoxIndex);
    pill.classList.toggle('is-selected', selected);
    pill.classList.toggle('is-dense', dense);
    pill.classList.toggle('is-adjacent-selected', adjacentSelected);
    pill.setAttribute('aria-pressed', String(selected));

    if (bridge) {
      pill.classList.add('is-bridge', replacing ? 'is-bridge-replace' : 'is-bridge-insert');
      pill.dataset.bridge = replacing ? 'replace' : 'insert';
      if (bridgeStatus?.status) pill.classList.add(bridgeStatus.status);
      if (line?.problem) pill.classList.add('problem');
      const what = replacing
        ? `replaces ${bridge.left + bridge.right} frames across the cut, keeping Timeline time`
        : `${bridge.frames} frames inserted`;
      pill.setAttribute('aria-label', `Bridge before clip ${index + 1}: ${replacing ? 'Replace around cut' : 'Insert bridge'} (${kindLabel})`);
      pill.title = `Bridge before clip ${index + 1} (${kindLabel}): ${what}${line?.text ? `\n${line.text}` : ''}`;
    } else {
      pill.setAttribute('aria-label', `Join before clip ${index + 1}: ${kindLabel}`);
      pill.title = `Join before clip ${index + 1}: ${kindLabel}${box.join?.note ? ` — ${box.join.note}` : ''}\nClick to edit join or add a bridge`;
    }

    pill.append(seamSvg(kind, bridge));
    pill.addEventListener('pointerdown', (event) => event.stopPropagation());
    pill.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      onSelectSeam?.(index, box);
    });

    anchor.append(pill);
    container.append(anchor);
  }
  container.classList?.toggle?.('is-dense', anyDense);
  trackEl?.classList?.toggle?.('is-dense', anyDense);
}

export class JoinBridgeInspector {
  constructor() {
    injectStyle();
    this._state = null;
    this._boxIndex = 0;
    this._editor = null;

    this.root = el('div', 'h3ct-panel h3ct-join-panel');

    this.joinSelect = el('select', 'h3ct-select');
    this.joinSelect.setAttribute('aria-label', 'How this clip joins the clip before');
    for (const kind of model.JOINS) {
      const opt = el('option', null, JOIN_LABELS[kind]);
      opt.value = kind;
      this.joinSelect.append(opt);
    }
    this.joinSelect.addEventListener('change', () => {
      if (!this._state || !this._editor) return;
      model.setJoin(this._state, this._boxIndex, this.joinSelect.value, this.joinNote.value, this._editor.host.context());
      this._editor.commit();
    });

    this.joinField = el('div', 'h3ct-field');
    this.joinField.title = 'How this clip follows the one before: Continue and Transition carry its last frames, and a '
      + 'transition stages a move; Cut starts a new shot of the same scene; New scene moves to another place or time';
    this.joinField.append(el('span', 'h3ct-label', 'Join'), this.joinSelect);

    this.joinNoteCombo = createComboField({
      label: 'Join cue',
      placeholder: 'Optional join or transition cue…',
      options: JOIN_BRIDGE_CUE,
      ariaLabel: 'Join note',
      onChange: (text) => {
        if (!this._state || !this._editor) return;
        model.setJoin(this._state, this._boxIndex, this.joinSelect.value, text, this._editor.host.context());
        if (this.joinNoteCombo._filtering) this._editor.typed();
        else this._editor.commit(false);
      },
    });
    this.joinNote = this.joinNoteCombo.input;
    this.joinNote.addEventListener('change', () => {
      if (!this._state || !this._editor) return;
      model.setJoin(this._state, this._boxIndex, this.joinSelect.value, this.joinNote.value, this._editor.host.context());
      this._editor.commit(false);
    });

    this.playButton = el('button', 'h3ct-button', 'Play join');
    this.playButton.type = 'button';
    this.playButton.title = 'Play across the join into this clip in the Studio viewer';
    this.playButton.addEventListener('click', (event) => {
      event.preventDefault();
      const region = this._editor?.joinPreviewRegion?.(this._boxIndex);
      if (!region) return;
      this.root.dispatchEvent(new CustomEvent('h3c-play-region', {bubbles: true, detail: region}));
    });
    decorateIcon(this.playButton, 'play', 'Play join', {text: true});

    this.bridgeSlot = el('div', 'h3m-join-bridge-slot');
    this.root.append(this.joinField, this.joinNoteCombo.root, this.playButton, this.bridgeSlot);
  }

  render(state, boxIndex, editor) {
    this._state = state;
    this._boxIndex = boxIndex;
    this._editor = editor;
    const box = state?.boxes?.[boxIndex];
    if (!box) return;
    const locked = (editor?.readOnly?.length ?? 0) > 0;
    const kind = model.joinKind(box);
    this.joinSelect.value = kind;
    this.joinSelect.disabled = boxIndex <= 0 || locked;
    if (document.activeElement !== this.joinNote) this.joinNoteCombo.setValue(box.join?.note ?? '');
    this.joinNoteCombo.setDisabled(boxIndex <= 0 || locked);

    const region = editor?.joinPreviewRegion?.(boxIndex) ?? null;
    this.playButton.hidden = !region;
    if (region) {
      this.playButton.title = `Play ${(region.end - region.start).toFixed(1)} s across the join into clip ${boxIndex + 1}`;
    }

    const bridgeRoot = editor?.bridgeDetails?.root ?? null;
    const inJoin = !!bridgeRoot && bridgeRoot.parentNode === this.bridgeSlot;
    for (const child of [...this.bridgeSlot.children]) {
      if (child !== bridgeRoot) child.remove();
    }
    if (boxIndex > 0) {
      if (box.cut) {
        if (inJoin) {
          editor.bridges?.render();
          editor.renderBridgeSwitch?.();
        }
      } else {
        this.bridgeSlot.prepend(el('p', 'h3ct-hint', 'Continuing join: carries preceding clip frames. Choose Cut to add a Bridge.'));
      }
    }
  }

  destroy() {
    this.joinNoteCombo?.destroy();
  }
}
