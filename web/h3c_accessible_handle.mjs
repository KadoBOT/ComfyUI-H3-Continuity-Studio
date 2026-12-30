// Shared WAI-ARIA slider + keyboard nudging + single-pointer inline stepper helper for Studio timeline handles.
// Satisfies WCAG 2.2 SC 2.1.1 (Keyboard), SC 2.5.7 (Dragging Movements), and SC 4.1.2 (Name, Role, Value).

const STYLE_ID = 'h3c-accessible-handle-style';
const HINT_CONTAINER_ID = 'h3c-accessible-handle-hints';

const CSS = `
.h3c-sr-only {
  position: absolute !important;
  width: 1px !important;
  height: 1px !important;
  padding: 0 !important;
  margin: -1px !important;
  overflow: hidden !important;
  clip: rect(0, 0, 0, 0) !important;
  white-space: nowrap !important;
  border: 0 !important;
}
.h3ct-handle:focus-visible,
.h3ct-seam-handle:focus-visible,
.h3ct-fade-handle:focus-visible,
.h3ct-playhead-handle:focus-visible,
.h3cet-edge-handle:focus-visible,
.h3cet-range-handle:focus-visible,
.h3cet-ruler-edge:focus-visible,
.h3cet-audio-handle:focus-visible,
.h3ct-audio-handle:focus-visible,
.h3ct-audio-gain-bar:focus-visible,
.h3ct-audio-kf-node:focus-visible,
.h3ct-audio-fade-handle:focus-visible {
  outline: 2px solid #ffd166 !important;
  outline-offset: 1px;
  z-index: 20 !important;
  box-shadow: 0 0 0 3px rgba(16, 18, 24, 0.85), 0 0 8px rgba(255, 209, 102, 0.75);
}
.h3ct-handle:focus-visible,
.h3ct-seam-handle:focus-visible,
.h3cet-edge-handle:focus-visible,
.h3cet-range-handle:focus-visible,
.h3cet-ruler-edge:focus-visible,
.h3cet-audio-handle:focus-visible,
.h3ct-audio-handle:focus-visible {
  background: rgba(255, 209, 102, 0.45) !important;
}
.h3cet-edge-handle:focus-visible::after,
.h3cet-range-handle:focus-visible::after,
.h3cet-ruler-edge:focus-visible::after,
.h3cet-audio-handle:focus-visible::after,
.h3ct-track-clip .h3ct-handle:focus-visible::after {
  opacity: 1 !important;
  background: #ffd166 !important;
  box-shadow: 0 0 6px rgba(255, 209, 102, 0.9);
}
.h3ct-playhead-handle:focus-visible {
  background: #ffd166 !important;
}
.h3c-handle-stepper {
  position: fixed;
  z-index: 10050;
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 3px 5px;
  border-radius: 6px;
  border: 1px solid #526580;
  background: #141923;
  color: #e6ecf5;
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.55);
  font: 500 11px/1.2 system-ui, sans-serif;
  white-space: nowrap;
  pointer-events: auto;
}
.h3c-handle-stepper[hidden] {
  display: none !important;
}
.h3c-stepper-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 24px;
  height: 24px;
  padding: 0 6px;
  border: 1px solid #3c4a60;
  border-radius: 4px;
  background: #202838;
  color: #e6ecf5;
  font: 600 11px/1 system-ui, sans-serif;
  cursor: pointer;
}
.h3c-stepper-btn:hover:not(:disabled) {
  background: #2c3950;
  border-color: #7aa2f7;
}
.h3c-stepper-btn:focus-visible {
  outline: 2px solid #ffd166;
  outline-offset: 1px;
}
.h3c-stepper-btn:disabled {
  opacity: 0.4;
  cursor: default;
}
.h3c-stepper-btn.slide {
  border-color: #8a6d3b;
  background: #2c2418;
  color: #f6ddb0;
}
.h3c-stepper-btn.slide:hover:not(:disabled) {
  background: #3d311f;
  border-color: #f0c674;
}
.h3c-stepper-btn.close {
  min-width: 22px;
  padding: 0 4px;
  color: #9aa7bd;
  background: transparent;
  border-color: transparent;
}
.h3c-stepper-btn.close:hover {
  color: #fff;
  background: #2a3242;
}
.h3c-stepper-value {
  padding: 0 6px;
  font: 500 11px/1.2 ui-monospace, SFMono-Regular, Menlo, monospace;
  font-variant-numeric: tabular-nums;
  color: #cfe0ff;
}
.h3c-stepper-sep {
  width: 1px;
  height: 16px;
  background: #344054;
  margin: 0 2px;
}
`;

export const HANDLE_HINTS = {
  trim: {
    id: 'h3c-handle-hint-trim',
    text: 'Use Left or Right Arrow to trim by 1 frame, Page Up or Page Down for 10 frames, Shift with Arrow to slide an adjacent cut seam, Home or End for bounds, or click for single-pointer stepper buttons.',
  },
  seam: {
    id: 'h3c-handle-hint-seam',
    text: 'Use Left or Right Arrow to trim the seam boundary by 1 frame, Shift with Left or Right Arrow to slide the shared seam in lockstep, Page Up or Page Down for 10 frames, or click for single-pointer stepper buttons.',
  },
  resize: {
    id: 'h3c-handle-hint-resize',
    text: 'Use Left or Right Arrow to adjust clip length by one step, Shift with Arrow or Page Up and Page Down for larger steps, Home or End for min and max length, or click for single-pointer stepper buttons.',
  },
  fade: {
    id: 'h3c-handle-hint-fade',
    text: 'Use Left or Right Arrow to adjust fade by 1 frame, Page Up or Page Down for 4 frames, Home or End for bounds, or click for single-pointer stepper buttons.',
  },
  playhead: {
    id: 'h3c-handle-hint-playhead',
    text: 'Use Left or Right Arrow to scrub by 1 frame, Shift with Arrow or Page Up and Page Down to jump 1 second, Home or End for start or end, or click for single-pointer stepper buttons.',
  },
  audio: {
    id: 'h3c-handle-hint-audio',
    text: 'Use Left or Right Arrow to trim audio edge by 1 frame, Shift with Arrow or Page Up and Page Down for 10 frames, Home or End for bounds, or click for single-pointer stepper buttons.',
  },
  audioGain: {
    id: 'h3c-handle-hint-audio-gain',
    text: 'Use Up or Right Arrow to raise clip gain by 1 dB, Down or Left Arrow to lower by 1 dB, Shift with Arrow or Page Up and Page Down for 6 dB, Home or End for bounds, or click for single-pointer stepper buttons.',
  },
  audioFade: {
    id: 'h3c-handle-hint-audio-fade',
    text: 'Use Left or Right Arrow to adjust clip fade by 0.1 s, Shift with Arrow or Page Up and Page Down for 1.0 s, Home or End for bounds, or click for single-pointer stepper buttons.',
  },
  audioKeyframe: {
    id: 'h3c-handle-hint-audio-keyframe',
    text: 'Use Up or Down Arrow to adjust keyframe gain by 1 dB, Shift with Arrow or Page Up and Page Down for 6 dB, Delete or Backspace to remove keyframe, or drag to move in time and level.',
  },
  range: {
    id: 'h3c-handle-hint-range',
    text: 'Use Left or Right Arrow to move the range bound by 1 frame, Shift with Arrow or Page Up and Page Down for 10 frames, Home or End for bounds, or click for single-pointer stepper buttons.',
  },
};

export function formatFrameTime(frames, fps = 24) {
  const f = Math.max(0, Math.round(Number(frames) || 0));
  const sec = (f / (fps || 24)).toFixed(2);
  return `${sec}s (${f}f)`;
}

export function formatTimecode(frames, totalFrames = null, fps = 24) {
  const rate = fps || 24;
  const f = Math.max(0, Math.round(Number(frames) || 0));
  const totalSec = Math.floor(f / rate);
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  const rem = f % rate;
  const pad = (n) => String(n).padStart(2, '0');
  const tc = `${pad(mins)}:${pad(secs)}:${pad(rem)}`;
  if (Number.isFinite(totalFrames) && totalFrames > 0) {
    return `${tc} (frame ${f} of ${Math.round(totalFrames)})`;
  }
  return `${tc} (frame ${f})`;
}

function domHost() {
  if (typeof document === 'undefined') return null;
  return document.body ?? document.documentElement ?? document.head ?? null;
}

export function ensureAccessibleHandleStyles() {
  if (typeof document === 'undefined' || !document.head) return;
  if (document.getElementById?.(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

export function ensureHandleHint(kindOrId, customText = null) {
  const preset = HANDLE_HINTS[kindOrId];
  const id = preset ? preset.id : String(kindOrId);
  const text = customText ?? preset?.text ?? '';
  if (!id || !text || typeof document === 'undefined') return id || '';
  const existing = document.getElementById?.(id);
  if (existing) {
    if (existing.textContent !== text) existing.textContent = text;
    return id;
  }
  const host = domHost();
  if (!host) return id;
  let container = document.getElementById?.(HINT_CONTAINER_ID);
  if (!container) {
    container = document.createElement('div');
    container.id = HINT_CONTAINER_ID;
    container.className = 'h3c-sr-only';
    host.append(container);
  }
  const hint = document.createElement('span');
  hint.id = id;
  hint.textContent = text;
  container.append(hint);
  return id;
}

export function syncAccessibleSlider(element, {
  label,
  min,
  max,
  value,
  valueText,
  describedBy = null,
  disabled = false,
  handleKey = null,
  orientation = 'horizontal',
} = {}) {
  if (!element) return;
  element.setAttribute('role', 'slider');
  element.tabIndex = 0;
  element.setAttribute('tabindex', '0');
  element.setAttribute('aria-orientation', orientation === 'vertical' ? 'vertical' : 'horizontal');
  if (label != null) element.setAttribute('aria-label', String(label));
  if (min != null && Number.isFinite(Number(min))) element.setAttribute('aria-valuemin', String(Math.round(Number(min))));
  if (max != null && Number.isFinite(Number(max))) element.setAttribute('aria-valuemax', String(Math.round(Number(max))));
  if (value != null && Number.isFinite(Number(value))) element.setAttribute('aria-valuenow', String(Math.round(Number(value))));
  if (valueText != null) element.setAttribute('aria-valuetext', String(valueText));
  if (describedBy) element.setAttribute('aria-describedby', String(describedBy));
  if (disabled) element.setAttribute('aria-disabled', 'true');
  else element.removeAttribute('aria-disabled');
  if (handleKey != null) {
    element.dataset.handleKey = String(handleKey);
  }
}

// Active inline single-pointer stepper popover state (one open at a time, shared across module instances).
const STEPPER_STORE_KEY = Symbol.for('h3c.accessibleHandleStepper');
function stepperStore() {
  if (!globalThis[STEPPER_STORE_KEY]) {
    globalThis[STEPPER_STORE_KEY] = { activeStepper: null, dismissDoc: null };
  }
  return globalThis[STEPPER_STORE_KEY];
}

function installGlobalDismiss() {
  if (typeof document === 'undefined') return;
  const store = stepperStore();
  if (store.dismissDoc === document) return;
  store.dismissDoc = document;
  document.addEventListener?.('pointerdown', (event) => {
    const activeStepper = store.activeStepper;
    if (!activeStepper) return;
    const target = event.target;
    if (activeStepper.popover.contains?.(target) || activeStepper.handle.contains?.(target)) return;
    closeHandleStepper();
  }, true);
  document.addEventListener?.('keydown', (event) => {
    const activeStepper = store.activeStepper;
    if (event.key === 'Escape' && activeStepper) {
      const handle = activeStepper.handle;
      closeHandleStepper();
      handle?.focus?.({ preventScroll: true });
    }
  });
}

export function getActiveHandleStepper() {
  return stepperStore().activeStepper?.popover ?? null;
}

export function closeHandleStepper() {
  const store = stepperStore();
  if (!store.activeStepper) return;
  store.activeStepper.popover.remove?.();
  store.activeStepper = null;
}

function positionPopover(popover, handle) {
  if (!popover?.style || typeof handle?.getBoundingClientRect !== 'function') return;
  const rect = handle.getBoundingClientRect();
  if (!rect || (!rect.width && !rect.height && !rect.left && !rect.top)) return;
  const vw = globalThis.window?.innerWidth || 1280;
  const vh = globalThis.window?.innerHeight || 800;
  const popRect = typeof popover.getBoundingClientRect === 'function' ? popover.getBoundingClientRect() : { width: 220, height: 34 };
  const popW = popRect.width || 220;
  const popH = popRect.height || 34;
  let left = rect.left + rect.width / 2 - popW / 2;
  left = Math.max(8, Math.min(vw - popW - 8, left));
  let top = rect.top - popH - 6;
  if (top < 8) top = Math.min(vh - popH - 8, rect.bottom + 6);
  popover.style.left = `${Math.round(left)}px`;
  popover.style.top = `${Math.round(top)}px`;
}

function refreshActiveStepper() {
  const activeStepper = stepperStore().activeStepper;
  if (!activeStepper) return;
  const { handle, config, valueEl, decBtn, incBtn, coarseDecBtn, coarseIncBtn, slideDecBtn, slideIncBtn } = activeStepper;
  const disabled = Boolean(config.isDisabled?.());
  const min = Number(config.getMin?.() ?? 0);
  const max = Number(config.getMax?.() ?? 0);
  const val = Number(config.getValue?.() ?? 0);
  const text = config.formatValue ? config.formatValue(val, min, max) : String(val);
  syncAccessibleSlider(handle, {
    label: typeof config.label === 'function' ? config.label() : config.label,
    min,
    max,
    value: val,
    valueText: text,
    describedBy: config.describedById ?? null,
    disabled,
    handleKey: config.handleKey ?? handle.dataset?.handleKey ?? null,
    orientation: config.orientation ?? 'horizontal',
  });
  if (valueEl) valueEl.textContent = text;
  const atMin = disabled || val <= min;
  const atMax = disabled || val >= max;
  if (decBtn) decBtn.disabled = atMin;
  if (coarseDecBtn) coarseDecBtn.disabled = atMin;
  if (incBtn) incBtn.disabled = atMax;
  if (coarseIncBtn) coarseIncBtn.disabled = atMax;
  if (slideDecBtn) slideDecBtn.disabled = disabled;
  if (slideIncBtn) slideIncBtn.disabled = disabled;
  positionPopover(activeStepper.popover, handle);
}

function openHandleStepper(handle, config) {
  if (typeof document === 'undefined') return null;
  const host = domHost();
  if (!host) return null;
  installGlobalDismiss();
  const store = stepperStore();
  const handleKey = config.handleKey ?? handle.dataset?.handleKey ?? '';
  if (store.activeStepper && store.activeStepper.handleKey === handleKey && store.activeStepper.popover.parentNode) {
    store.activeStepper.handle = handle;
    store.activeStepper.config = config;
    refreshActiveStepper();
    return store.activeStepper.popover;
  }
  closeHandleStepper();

  const label = typeof config.label === 'function' ? config.label() : (config.label ?? handle.getAttribute('aria-label') ?? 'Handle');
  const coarse = Number(config.getCoarseStep?.() ?? config.coarseStep ?? 10);
  const step = Number(config.getStep?.() ?? config.step ?? 1);
  const popover = document.createElement('div');
  popover.className = 'h3c-handle-stepper';
  popover.setAttribute('role', 'group');
  popover.setAttribute('aria-label', `${label} controls`);
  popover.dataset.forHandle = handleKey;
  popover.addEventListener('pointerdown', (event) => event.stopPropagation());
  popover.addEventListener('click', (event) => event.stopPropagation());

  const makeBtn = (text, ariaLabel, action, extraClass = '', dataStep = '') => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = extraClass ? `h3c-stepper-btn ${extraClass}` : 'h3c-stepper-btn';
    btn.textContent = text;
    btn.setAttribute('aria-label', ariaLabel);
    if (dataStep) btn.dataset.step = dataStep;
    btn.addEventListener('pointerdown', (event) => event.stopPropagation());
    btn.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      if (config.isDisabled?.()) return;
      action();
      refreshActiveStepper();
    });
    return btn;
  };

  const applyDelta = (delta) => {
    const liveConfig = stepperStore().activeStepper?.config ?? config;
    if (liveConfig.isDisabled?.()) return;
    if (typeof liveConfig.onStep === 'function') {
      liveConfig.onStep(delta, { source: 'stepper' });
    } else if (typeof liveConfig.onChange === 'function') {
      const min = Number(liveConfig.getMin?.() ?? 0);
      const max = Number(liveConfig.getMax?.() ?? 0);
      const cur = Number(liveConfig.getValue?.() ?? 0);
      const next = Math.max(min, Math.min(max, cur + delta));
      if (next !== cur) liveConfig.onChange(next, { source: 'stepper', delta: next - cur });
    }
  };

  const coarseDecBtn = coarse > step
    ? makeBtn(`−${coarse}`, `Decrease ${label} by ${coarse}`, () => applyDelta(-coarse), '', 'coarse-dec')
    : null;
  const decBtn = makeBtn('−', `Decrease ${label}`, () => applyDelta(-step), '', 'dec');
  const valueEl = document.createElement('span');
  valueEl.className = 'h3c-stepper-value';
  valueEl.setAttribute('aria-live', 'polite');
  const incBtn = makeBtn('+', `Increase ${label}`, () => applyDelta(step), '', 'inc');
  const coarseIncBtn = coarse > step
    ? makeBtn(`+${coarse}`, `Increase ${label} by ${coarse}`, () => applyDelta(coarse), '', 'coarse-inc')
    : null;

  if (coarseDecBtn) popover.append(coarseDecBtn);
  popover.append(decBtn, valueEl, incBtn);
  if (coarseIncBtn) popover.append(coarseIncBtn);

  let slideDecBtn = null;
  let slideIncBtn = null;
  if (typeof config.onShiftStep === 'function') {
    const sep = document.createElement('span');
    sep.className = 'h3c-stepper-sep';
    sep.setAttribute('aria-hidden', 'true');
    slideDecBtn = makeBtn('Slide −', `Slide ${label} left`, () => {
      const liveConfig = stepperStore().activeStepper?.config ?? config;
      if (!liveConfig.isDisabled?.()) liveConfig.onShiftStep(-1, { source: 'stepper' });
    }, 'slide', 'slide-dec');
    slideIncBtn = makeBtn('Slide +', `Slide ${label} right`, () => {
      const liveConfig = stepperStore().activeStepper?.config ?? config;
      if (!liveConfig.isDisabled?.()) liveConfig.onShiftStep(1, { source: 'stepper' });
    }, 'slide', 'slide-inc');
    popover.append(sep, slideDecBtn, slideIncBtn);
  }

  const closeBtn = makeBtn('×', `Close ${label} controls`, () => {
    const h = stepperStore().activeStepper?.handle;
    closeHandleStepper();
    h?.focus?.({ preventScroll: true });
  }, 'close', 'close');
  popover.append(closeBtn);

  host.append(popover);
  store.activeStepper = {
    handleKey,
    handle,
    config,
    popover,
    valueEl,
    decBtn,
    incBtn,
    coarseDecBtn,
    coarseIncBtn,
    slideDecBtn,
    slideIncBtn,
  };
  refreshActiveStepper();
  return popover;
}

export function attachAccessibleSlider(element, config = {}) {
  if (!element) return element;
  ensureAccessibleHandleStyles();
  const describedById = config.hintKind
    ? ensureHandleHint(config.hintKind, config.hintText ?? null)
    : (config.describedBy ?? null);
  const fullConfig = { ...config, describedById };

  const min = Number(fullConfig.getMin?.() ?? fullConfig.min ?? 0);
  const max = Number(fullConfig.getMax?.() ?? fullConfig.max ?? 0);
  const val = Number(fullConfig.getValue?.() ?? fullConfig.value ?? 0);
  const label = typeof fullConfig.label === 'function' ? fullConfig.label() : fullConfig.label;
  const valueText = fullConfig.formatValue ? fullConfig.formatValue(val, min, max) : String(val);

  syncAccessibleSlider(element, {
    label,
    min,
    max,
    value: val,
    valueText,
    describedBy: describedById,
    disabled: Boolean(fullConfig.isDisabled?.()),
    handleKey: fullConfig.handleKey ?? element.dataset?.handleKey ?? null,
    orientation: fullConfig.orientation ?? 'horizontal',
  });

  element._h3cSliderConfig = fullConfig;

  let dragMoved = false;
  element.addEventListener('pointerdown', (event) => {
    dragMoved = false;
    if (event.button !== 0 || typeof globalThis.window?.addEventListener !== 'function') return;
    const startX = event.clientX ?? 0;
    const startY = event.clientY ?? 0;
    const onMove = (e) => {
      if (Math.hypot((e.clientX ?? startX) - startX, (e.clientY ?? startY) - startY) > 3) {
        dragMoved = true;
      }
    };
    const cleanup = () => {
      globalThis.window.removeEventListener('pointermove', onMove);
      globalThis.window.removeEventListener('pointerup', cleanup);
      globalThis.window.removeEventListener('pointercancel', cleanup);
    };
    globalThis.window.addEventListener('pointermove', onMove);
    globalThis.window.addEventListener('pointerup', cleanup);
    globalThis.window.addEventListener('pointercancel', cleanup);
  });

  element.addEventListener('click', (event) => {
    event.stopPropagation();
    if (dragMoved) {
      dragMoved = false;
      return;
    }
    if (fullConfig.isDisabled?.()) return;
    openHandleStepper(element, fullConfig);
  });

  element.addEventListener('focus', () => {
    if (fullConfig.isDisabled?.()) return;
    openHandleStepper(element, fullConfig);
  });

  element.addEventListener('blur', (event) => {
    const activeStepper = stepperStore().activeStepper;
    if (!activeStepper || activeStepper.handle !== element) return;
    const next = event?.relatedTarget;
    if (next && (activeStepper.popover.contains?.(next) || element.contains?.(next))) return;
    // Defer slightly in browsers where relatedTarget can be null during button clicks.
    if (!next && typeof globalThis.setTimeout === 'function' && typeof document !== 'undefined' && document.body) {
      globalThis.setTimeout(() => {
        const curStepper = stepperStore().activeStepper;
        if (!curStepper || curStepper.handle !== element) return;
        const cur = document.activeElement;
        if (cur && (curStepper.popover.contains?.(cur) || cur === element)) return;
        if (cur && cur.dataset?.handleKey === curStepper.handleKey) return;
        closeHandleStepper();
      }, 0);
    } else if (next) {
      closeHandleStepper();
    }
  });

  element.addEventListener('keydown', (event) => {
    const key = event.key;
    if (key === 'Escape') {
      const curStepper = stepperStore().activeStepper;
      if (curStepper && curStepper.handle === element) {
        event.preventDefault();
        event.stopPropagation();
        closeHandleStepper();
      }
      return;
    }
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End'].includes(key)) return;
    event.preventDefault();
    event.stopPropagation();
    if (fullConfig.isDisabled?.()) return;

    const curMin = Number(fullConfig.getMin?.() ?? 0);
    const curMax = Number(fullConfig.getMax?.() ?? 0);
    const curVal = Number(fullConfig.getValue?.() ?? 0);
    const fine = Number(fullConfig.getStep?.() ?? fullConfig.step ?? 1);
    const coarse = Number(fullConfig.getCoarseStep?.() ?? fullConfig.coarseStep ?? 10);

    if (key === 'Home') {
      if (typeof fullConfig.onChange === 'function') {
        if (curVal !== curMin) fullConfig.onChange(curMin, { source: 'keyboard', key });
      } else if (typeof fullConfig.onStep === 'function') {
        if (curVal !== curMin) fullConfig.onStep(curMin - curVal, { source: 'keyboard', key });
      }
    } else if (key === 'End') {
      if (typeof fullConfig.onChange === 'function') {
        if (curVal !== curMax) fullConfig.onChange(curMax, { source: 'keyboard', key });
      } else if (typeof fullConfig.onStep === 'function') {
        if (curVal !== curMax) fullConfig.onStep(curMax - curVal, { source: 'keyboard', key });
      }
    } else {
      const dir = (key === 'ArrowRight' || key === 'ArrowUp' || key === 'PageUp') ? 1 : -1;
      const isPage = key === 'PageUp' || key === 'PageDown';
      if (event.shiftKey && typeof fullConfig.onShiftStep === 'function') {
        const slideDelta = dir * (isPage ? coarse : fine);
        fullConfig.onShiftStep(slideDelta, { source: 'keyboard', key, shiftKey: true });
      } else {
        const delta = dir * (isPage || event.shiftKey ? coarse : fine);
        if (typeof fullConfig.onStep === 'function') {
          fullConfig.onStep(delta, { source: 'keyboard', key, shiftKey: Boolean(event.shiftKey) });
        } else if (typeof fullConfig.onChange === 'function') {
          const next = Math.max(curMin, Math.min(curMax, curVal + delta));
          if (next !== curVal) fullConfig.onChange(next, { source: 'keyboard', key, delta: next - curVal });
        }
      }
    }

    const updatedMin = Number(fullConfig.getMin?.() ?? curMin);
    const updatedMax = Number(fullConfig.getMax?.() ?? curMax);
    const updatedVal = Number(fullConfig.getValue?.() ?? curVal);
    const updatedText = fullConfig.formatValue ? fullConfig.formatValue(updatedVal, updatedMin, updatedMax) : String(updatedVal);
    syncAccessibleSlider(element, {
      label: typeof fullConfig.label === 'function' ? fullConfig.label() : fullConfig.label,
      min: updatedMin,
      max: updatedMax,
      value: updatedVal,
      valueText: updatedText,
      describedBy: describedById,
      disabled: Boolean(fullConfig.isDisabled?.()),
      handleKey: fullConfig.handleKey ?? element.dataset?.handleKey ?? null,
      orientation: fullConfig.orientation ?? 'horizontal',
    });
    const curStepper = stepperStore().activeStepper;
    if (curStepper && curStepper.handleKey === (fullConfig.handleKey ?? element.dataset?.handleKey)) {
      refreshActiveStepper();
    }
  });

  return element;
}

function findHandleByKey(root, key) {
  if (!root || !key) return null;
  if (typeof root.querySelector === 'function') {
    const escaped = String(key).replace(/["\\]/g, '\\$&');
    try {
      return root.querySelector(`[data-handle-key="${escaped}"]`);
    } catch { /* fall through */ }
  }
  const stack = [root];
  while (stack.length) {
    const node = stack.pop();
    if (!node) continue;
    if (node.dataset?.handleKey === key) return node;
    const kids = node.children ?? [];
    for (let i = kids.length - 1; i >= 0; i -= 1) stack.push(kids[i]);
  }
  return null;
}

export function preserveHandleFocus(container, renderFn) {
  const store = stepperStore();
  const active = typeof document !== 'undefined' ? document.activeElement : null;
  const activeKey = active?.dataset?.handleKey ?? null;
  const wasInside = Boolean(activeKey && container?.contains?.(active));
  const stepperKey = store.activeStepper?.handleKey ?? null;
  const stepperWasInside = Boolean(stepperKey && container?.contains?.(store.activeStepper?.handle));

  const result = renderFn();

  if (wasInside && (!container.contains?.(active) || document.activeElement !== active)) {
    const replacement = findHandleByKey(container, activeKey);
    if (replacement) {
      replacement.focus?.({ preventScroll: true });
      if (typeof document !== 'undefined' && document.activeElement !== replacement && !replacement.focus) {
        document.activeElement = replacement;
      }
      if (store.activeStepper && store.activeStepper.handleKey === activeKey) {
        store.activeStepper.handle = replacement;
        if (replacement._h3cSliderConfig) store.activeStepper.config = replacement._h3cSliderConfig;
        refreshActiveStepper();
      }
    }
  } else if (stepperWasInside) {
    const target = container.contains?.(store.activeStepper?.handle)
      ? store.activeStepper.handle
      : findHandleByKey(container, stepperKey);
    if (target && store.activeStepper && store.activeStepper.handleKey === stepperKey) {
      store.activeStepper.handle = target;
      if (target._h3cSliderConfig) store.activeStepper.config = target._h3cSliderConfig;
      refreshActiveStepper();
    }
  }
  return result;
}
