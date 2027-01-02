// Shared stage viewport controller for zoom, pan, and SVG framing guides across
// SequencePlayer, ComparePlayer, and single-clip (Take / Bridge / Patch) stage views.
// Zero ComfyUI imports: pure DOM so it runs cleanly in both browsers and Node unit tests.

const STYLE_ID = 'h3csv-style';
const PAN_DRAG_THRESHOLD_PX = 4;
const SVG_NS = 'http://www.w3.org/2000/svg';
const DEFAULT_STAGE_WIDTH = 1280;
const DEFAULT_STAGE_HEIGHT = 720;

export const VIEWER_ZOOM_MIN = 0.5;
export const VIEWER_ZOOM_MAX = 4;
export const VIEWER_ZOOM_PRESETS = Object.freeze(['fit', 0.5, 1.5, 2, 4]);
export const VIEWER_GUIDE_MODES = Object.freeze(['off', 'thirds', 'safe', 'crosshair', '9:16', '1:1', '4:5']);

export const SOCIAL_CROP_GUIDE_RATIOS = Object.freeze({
  '9:16': 9 / 16,
  '1:1': 1,
  '4:5': 4 / 5,
});

const ZOOM_PRESET_OPTIONS = Object.freeze([
  ['fit', 'Fit (100%)'],
  ['0.5', '50%'],
  ['1.5', '150%'],
  ['2', '200%'],
  ['4', '400%'],
]);

const GUIDE_OPTIONS = Object.freeze([
  ['off', 'Guides: Off'],
  ['thirds', 'Rule of Thirds'],
  ['safe', 'Safe 90/80'],
  ['crosshair', 'Crosshair'],
  ['9:16', 'Crop 9:16 (Vertical)'],
  ['1:1', 'Crop 1:1 (Square)'],
  ['4:5', 'Crop 4:5 (Portrait)'],
]);

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

export function normalizeViewerZoom(value) {
  if (value === 'fit' || value == null || value === '') return 'fit';
  const num = Number(value);
  if (!Number.isFinite(num) || num <= 0) return 'fit';
  const clamped = clamp(num, VIEWER_ZOOM_MIN, VIEWER_ZOOM_MAX);
  const rounded = Math.round(clamped * 1000) / 1000;
  return rounded === 1 ? 'fit' : rounded;
}

export function normalizeViewerGuide(value) {
  const mode = typeof value === 'string' ? value.trim().toLowerCase() : '';
  return VIEWER_GUIDE_MODES.includes(mode) ? mode : 'off';
}

/**
 * Compute the rendered `<video>` content rectangle inside `stage` for `object-fit: contain`.
 * Mirrors `computeVideoContentRect` in `web/h3c_stage_annotations.mjs`.
 * Falls back to full stage bounds when `videoWidth` or `videoHeight` is 0 or invalid.
 */
export function computeViewerContentRect(stageWidth, stageHeight, videoWidth, videoHeight) {
  const sw = Number.isFinite(Number(stageWidth)) && Number(stageWidth) > 0 ? Number(stageWidth) : 0;
  const sh = Number.isFinite(Number(stageHeight)) && Number(stageHeight) > 0 ? Number(stageHeight) : 0;
  const vw = Number(videoWidth);
  const vh = Number(videoHeight);
  if (!Number.isFinite(vw) || !Number.isFinite(vh) || vw <= 0 || vh <= 0 || sw <= 0 || sh <= 0) {
    return {left: 0, top: 0, width: sw, height: sh};
  }
  const containerAspect = sw / sh;
  const videoAspect = vw / vh;
  let width;
  let height;
  if (videoAspect > containerAspect) {
    width = sw;
    height = sw / videoAspect;
  } else {
    height = sh;
    width = sh * videoAspect;
  }
  const left = (sw - width) / 2;
  const top = (sh - height) / 2;
  return {left, top, width, height};
}

/**
 * Clamp viewer pan offsets so zoomed video content never drifts off-screen.
 * Returns `{x: 0, y: 0}` when `scale <= 1` or stage bounds are empty.
 */
export function clampViewerPan(panX, panY, scale, stageWidth, stageHeight, contentRect = null) {
  const s = Number(scale);
  const sw = Number(stageWidth);
  const sh = Number(stageHeight);
  if (!Number.isFinite(s) || s <= 1 || !Number.isFinite(sw) || !Number.isFinite(sh) || sw <= 0 || sh <= 0) {
    return {x: 0, y: 0};
  }
  const cw = Number.isFinite(contentRect?.width) && contentRect.width > 0 ? contentRect.width : sw;
  const ch = Number.isFinite(contentRect?.height) && contentRect.height > 0 ? contentRect.height : sh;
  const maxX = Math.max(0, (cw * s - sw) / 2);
  const maxY = Math.max(0, (ch * s - sh) / 2);
  const x = Number.isFinite(Number(panX)) ? clamp(Number(panX), -maxX, maxX) : 0;
  const y = Number.isFinite(Number(panY)) ? clamp(Number(panY), -maxY, maxY) : 0;
  return {x, y};
}

export function createSvgElement(tag) {
  if (typeof document !== 'undefined' && typeof document.createElementNS === 'function') {
    return document.createElementNS(SVG_NS, tag);
  }
  return document.createElement(tag);
}

export function createGuideSvgElement(className = 'h3csp-guides') {
  const svg = createSvgElement('svg');
  svg.setAttribute('class', className);
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  svg.setAttribute('hidden', '');
  return svg;
}

function detachNode(node) {
  if (!node) return;
  if (typeof node.remove === 'function') {
    node.remove();
  } else if (node.parentNode && typeof node.parentNode.removeChild === 'function') {
    node.parentNode.removeChild(node);
  }
}

function measureElementBounds(el, fallbackWidth = DEFAULT_STAGE_WIDTH, fallbackHeight = DEFAULT_STAGE_HEIGHT) {
  const rect = typeof el?.getBoundingClientRect === 'function' ? el.getBoundingClientRect() : null;
  const width = Number.isFinite(rect?.width) && rect.width > 0 ? rect.width : fallbackWidth;
  const height = Number.isFinite(rect?.height) && rect.height > 0 ? rect.height : fallbackHeight;
  return {width, height};
}

const _renderedGuideKeys = new WeakMap();

export function computeCropGuideRect(contentRect, guideMode, cropX = 0) {
  const ratio = SOCIAL_CROP_GUIDE_RATIOS[guideMode];
  if (!ratio || !contentRect) return null;
  const left = Number(contentRect.left) || 0;
  const top = Number(contentRect.top) || 0;
  const width = Number(contentRect.width) || 0;
  const height = Number(contentRect.height) || 0;
  if (width <= 0 || height <= 0) return null;
  const srcAspect = width / height;
  const rawPan = Number(cropX);
  const pan = Number.isFinite(rawPan) ? clamp(rawPan, -1, 1) : 0;
  if (srcAspect > ratio) {
    const cropH = height;
    const cropW = Math.min(width, height * ratio);
    const cropLeft = left + ((pan + 1) * 0.5) * (width - cropW);
    return {left: cropLeft, top, width: cropW, height: cropH};
  }
  const cropW = width;
  const cropH = Math.min(height, width / ratio);
  const cropTop = top + (height - cropH) * 0.5;
  return {left, top: cropTop, width: cropW, height: cropH};
}

export function renderGuidesIntoSvg(svg, guideMode, stageW, stageH, rect, {cropX = 0} = {}) {
  if (!svg) return;
  const hasHiddenAttr = typeof svg.getAttribute === 'function'
    ? svg.getAttribute('hidden') !== null
    : Boolean(svg.hidden);
  const hasChildren = (svg.childNodes?.length ?? svg.children?.length ?? 0) > 0;
  if (guideMode === 'off' || stageW <= 0 || stageH <= 0 || !rect || rect.width <= 0 || rect.height <= 0) {
    if (_renderedGuideKeys.get(svg) === 'off' && hasHiddenAttr && !hasChildren) {
      return;
    }
    if (!hasHiddenAttr) {
      svg.setAttribute('hidden', '');
    }
    if (hasChildren) {
      svg.replaceChildren();
    }
    _renderedGuideKeys.set(svg, 'off');
    return;
  }
  const {left, top, width, height} = rect;
  const isSocialCrop = Object.prototype.hasOwnProperty.call(SOCIAL_CROP_GUIDE_RATIOS, guideMode);
  const rawPan = isSocialCrop ? Number(cropX) : 0;
  const pan = isSocialCrop && Number.isFinite(rawPan) ? clamp(rawPan, -1, 1) : 0;
  const key = isSocialCrop
    ? `${guideMode}|${stageW}|${stageH}|${left}|${top}|${width}|${height}|${pan}`
    : `${guideMode}|${stageW}|${stageH}|${left}|${top}|${width}|${height}`;
  if (_renderedGuideKeys.get(svg) === key && !hasHiddenAttr) {
    return;
  }
  svg.removeAttribute('hidden');
  svg.setAttribute('viewBox', `0 0 ${stageW} ${stageH}`);
  svg.setAttribute('preserveAspectRatio', 'none');
  const nodes = [];
  const makeLine = (x1, y1, x2, y2, cls = 'h3csp-guide-line') => {
    const el = createSvgElement('line');
    el.setAttribute('class', cls);
    el.setAttribute('x1', String(x1));
    el.setAttribute('y1', String(y1));
    el.setAttribute('x2', String(x2));
    el.setAttribute('y2', String(y2));
    return el;
  };
  const makeRect = (x, y, w, h, cls = 'h3csp-guide-rect') => {
    const el = createSvgElement('rect');
    el.setAttribute('class', cls);
    el.setAttribute('x', String(x));
    el.setAttribute('y', String(y));
    el.setAttribute('width', String(w));
    el.setAttribute('height', String(h));
    return el;
  };

  if (guideMode === 'thirds') {
    const x1 = left + width / 3;
    const x2 = left + (width * 2) / 3;
    const y1 = top + height / 3;
    const y2 = top + (height * 2) / 3;
    nodes.push(
      makeLine(x1, top, x1, top + height),
      makeLine(x2, top, x2, top + height),
      makeLine(left, y1, left + width, y1),
      makeLine(left, y2, left + width, y2),
    );
  } else if (guideMode === 'safe') {
    // 90% Action Safe (5% inset per side) + 80% Title Safe (10% inset per side)
    nodes.push(
      makeRect(left + width * 0.05, top + height * 0.05, width * 0.9, height * 0.9, 'h3csp-guide-rect'),
      makeRect(left + width * 0.1, top + height * 0.1, width * 0.8, height * 0.8, 'h3csp-guide-rect-inner'),
    );
  } else if (guideMode === 'crosshair') {
    const cx = left + width / 2;
    const cy = top + height / 2;
    const r = Math.max(4, Math.min(width, height) * 0.02);
    const circle = createSvgElement('circle');
    circle.setAttribute('class', 'h3csp-guide-center');
    circle.setAttribute('cx', String(cx));
    circle.setAttribute('cy', String(cy));
    circle.setAttribute('r', String(r));
    nodes.push(
      makeLine(cx, top, cx, top + height, 'h3csp-guide-center'),
      makeLine(left, cy, left + width, cy, 'h3csp-guide-center'),
      circle,
    );
  } else if (isSocialCrop) {
    const crop = computeCropGuideRect(rect, guideMode, pan);
    if (crop) {
      const leftBarW = Math.max(0, crop.left - left);
      const rightBarX = crop.left + crop.width;
      const rightBarW = Math.max(0, (left + width) - rightBarX);
      const topBarH = Math.max(0, crop.top - top);
      const bottomBarY = crop.top + crop.height;
      const bottomBarH = Math.max(0, (top + height) - bottomBarY);
      if (leftBarW > 0.25) nodes.push(makeRect(left, top, leftBarW, height, 'h3csp-guide-matte'));
      if (rightBarW > 0.25) nodes.push(makeRect(rightBarX, top, rightBarW, height, 'h3csp-guide-matte'));
      if (topBarH > 0.25) nodes.push(makeRect(left, top, width, topBarH, 'h3csp-guide-matte'));
      if (bottomBarH > 0.25) nodes.push(makeRect(left, bottomBarY, width, bottomBarH, 'h3csp-guide-matte'));
      const cropRect = makeRect(crop.left, crop.top, crop.width, crop.height, 'h3csp-guide-crop');
      cropRect.setAttribute('data-guide-aspect', guideMode);
      cropRect.setAttribute('data-crop-x', String(Math.round(pan * 10000) / 10000));
      nodes.push(cropRect);
      const cx = crop.left + crop.width / 2;
      const cy = crop.top + crop.height / 2;
      const tick = Math.max(6, Math.min(crop.width, crop.height) * 0.03);
      nodes.push(
        makeLine(cx - tick, cy, cx + tick, cy, 'h3csp-guide-line'),
        makeLine(cx, cy - tick, cx, cy + tick, 'h3csp-guide-line'),
      );
    }
  }
  svg.replaceChildren(...nodes);
  _renderedGuideKeys.set(svg, key);
}

const CSS = `
.h3csp-guides {
  position: absolute; inset: 0; width: 100%; height: 100%;
  z-index: 4; pointer-events: none; overflow: visible;
}
.h3csp-guides[hidden] { display: none !important; }
.h3csp-guide-line {
  stroke: rgba(255, 255, 255, 0.55); stroke-width: 1;
  vector-effect: non-scaling-stroke; fill: none;
}
.h3csp-guide-rect {
  stroke: rgba(255, 255, 255, 0.62); stroke-width: 1;
  vector-effect: non-scaling-stroke; fill: none;
}
.h3csp-guide-rect-inner {
  stroke: rgba(143, 188, 255, 0.72); stroke-width: 1;
  stroke-dasharray: 5 4; vector-effect: non-scaling-stroke; fill: none;
}
.h3csp-guide-center {
  stroke: rgba(255, 255, 255, 0.75); stroke-width: 1;
  vector-effect: non-scaling-stroke; fill: none;
}
.h3csp-guide-matte {
  fill: rgba(0, 0, 0, 0.52); stroke: none;
}
.h3csp-guide-crop {
  stroke: rgba(143, 188, 255, 0.92); stroke-width: 1.5;
  vector-effect: non-scaling-stroke; fill: none;
}
.h3csp-select {
  flex: 0 0 auto; min-height: var(--h3c-target-min, 24px); height: 28px;
  padding: 0 6px; border: 1px solid var(--h3c-border-control, #6b768c);
  border-radius: 5px; background: #14161c; color: #dfe3ea;
  font: inherit; font-size: 11px; font-variant-numeric: tabular-nums;
  cursor: pointer;
}
.h3csp-select option { background: #14161c; color: #dfe3ea; }
.h3csp-select:hover:not(:disabled) { background: #222632; }
.h3csp-select:focus-visible { outline: 2px solid #8fbcff; outline-offset: 1px; }
.h3csp-zoom-select { min-width: 58px; }
.h3csp-guide-select { min-width: 82px; }
.h3csv-root {
  position: relative; display: flex; flex-direction: column;
  width: 100%; height: 100%; min-width: 0; min-height: 0;
  background: #000; color: #dfe3ea; font: 12px/1.3 system-ui, sans-serif;
  user-select: none;
}
.h3csv-root * { box-sizing: border-box; }
.h3csv-root [hidden] { display: none !important; }
.h3csv-stage {
  position: relative; flex: 1 1 auto; min-width: 0; min-height: 0;
  overflow: hidden; background: #000; touch-action: none;
}
.h3csv-stage.is-pannable { cursor: grab; }
.h3csv-stage.is-panning { cursor: grabbing; }
.h3csv-viewport {
  position: absolute; inset: 0; width: 100%; height: 100%;
  transform-origin: center center; will-change: transform;
}
.h3csv-video {
  position: absolute; inset: 0; width: 100%; height: 100%;
  object-fit: contain; background: #000;
}
.h3csv-controls {
  flex: 0 0 auto; display: flex; align-items: center; justify-content: flex-end; gap: 6px;
  padding: 5px 8px; background: rgba(20, 22, 28, 0.94);
  border-top: 1px solid #2c313c; z-index: 4; flex-wrap: wrap;
}
@media (pointer: coarse) {
  .h3csv-controls .h3csp-select { min-height: 40px; height: 40px; }
}
@media (max-width: 600px) {
  .h3csv-controls {
    gap: 4px; padding: 6px 8px;
  }
  .h3csv-controls .h3csp-select {
    min-height: 36px; height: 36px; font-size: 12px;
  }
}
@media (forced-colors: active) {
  .h3csp-select {
    border-color: ButtonBorder; background: Canvas; color: CanvasText;
  }
  .h3csp-guide-line, .h3csp-guide-rect, .h3csp-guide-rect-inner, .h3csp-guide-center {
    stroke: CanvasText;
  }
  .h3csp-guide-crop {
    stroke: CanvasText;
  }
}
`;

export function ensureStageViewportStyle() {
  if (typeof document === 'undefined' || !document.head || document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

/**
 * Shared viewport controller managing zoom, pan clamping, wheel zoom, pointer pan,
 * double-click reset, accessible zoom/guide `<select>` controls, and SVG framing guides.
 */
export class StageViewportController {
  constructor({
    root = null,
    stage,
    getTransformTargets,
    getGuideTargets = null,
    measurePanBounds = null,
    getActiveVideoDims = null,
    getActiveCropX = null,
    defaultWidth = DEFAULT_STAGE_WIDTH,
    defaultHeight = DEFAULT_STAGE_HEIGHT,
    viewerZoom = 'fit',
    viewerGuide = 'off',
    isInteractionBlocked = null,
    shouldIgnorePointerDown = null,
    shouldIgnoreDblClick = null,
    onTransformChange = null,
    onPrefsChange = null,
    selectClassName = 'h3csp-select',
    observeFullscreen = true,
  } = {}) {
    ensureStageViewportStyle();
    this._root = root;
    this._stage = stage;
    this._getTransformTargets = typeof getTransformTargets === 'function' ? getTransformTargets : () => [];
    this._getGuideTargets = typeof getGuideTargets === 'function' ? getGuideTargets : () => [];
    this._measurePanBounds = typeof measurePanBounds === 'function' ? measurePanBounds : null;
    this._getActiveVideoDims = typeof getActiveVideoDims === 'function' ? getActiveVideoDims : null;
    this._getActiveCropX = typeof getActiveCropX === 'function' ? getActiveCropX : null;
    this._defaultWidth = Number.isFinite(Number(defaultWidth)) && Number(defaultWidth) > 0
      ? Number(defaultWidth) : DEFAULT_STAGE_WIDTH;
    this._defaultHeight = Number.isFinite(Number(defaultHeight)) && Number(defaultHeight) > 0
      ? Number(defaultHeight) : DEFAULT_STAGE_HEIGHT;
    this._isInteractionBlockedCb = isInteractionBlocked;
    this._shouldIgnorePointerDown = shouldIgnorePointerDown;
    this._shouldIgnoreDblClick = shouldIgnoreDblClick;
    this._onTransformChange = onTransformChange;
    this._onPrefsChange = onPrefsChange;

    this._destroyed = false;
    this._viewerZoom = this._isPanInteractionBlocked() ? 'fit' : normalizeViewerZoom(viewerZoom);
    this._viewerGuide = normalizeViewerGuide(viewerGuide);
    this._panX = 0;
    this._panY = 0;
    this._panDragging = false;
    this._panPointerId = null;
    this._panStartX = 0;
    this._panStartY = 0;
    this._panOriginX = 0;
    this._panOriginY = 0;
    this._panMoved = false;
    this._panBoundsCache = null;
    this._lastHandledPointerMoveEvent = null;
    this._lastHandledPointerUpEvent = null;
    this._suppressNextStageClick = false;
    this._suppressStageClickTimer = null;
    this._lastAppliedTransform = '';
    this._guideRect = {left: 0, top: 0, width: this._defaultWidth, height: this._defaultHeight};
    this._resizeObserver = null;
    this._domListeners = [];
    this._windowListeners = [];
    this._onFullscreenChange = null;

    // Build zoom & framing guide <select> controls.
    this.zoomSelect = document.createElement('select');
    this.zoomSelect.className = `${selectClassName} h3csp-zoom-select`.trim();
    this.zoomSelect.setAttribute('aria-label', 'Viewer zoom');
    this.zoomSelect.title = 'Viewer zoom (scroll to zoom, drag to pan, double-click to reset)';
    for (const [val, label] of ZOOM_PRESET_OPTIONS) {
      const opt = document.createElement('option');
      opt.value = val;
      opt.textContent = label;
      this.zoomSelect.append(opt);
    }
    // Detached by default; attached only while a non-preset wheel zoom value is active.
    this.zoomCustomOption = document.createElement('option');
    this.zoomCustomOption.value = 'custom';
    this.zoomCustomOption.hidden = true;

    const onZoomChange = () => {
      const val = this.zoomSelect.value;
      if (val === 'custom') return;
      const next = val === 'fit' ? 'fit' : Number(val);
      if (next !== 'fit' && this._isPanInteractionBlocked()) {
        this.syncControls();
        return;
      }
      this.setViewerZoom(next);
    };
    this.zoomSelect.addEventListener('change', onZoomChange);
    this._domListeners.push([this.zoomSelect, 'change', onZoomChange]);

    this.guideSelect = document.createElement('select');
    this.guideSelect.className = `${selectClassName} h3csp-guide-select`.trim();
    this.guideSelect.setAttribute('aria-label', 'Framing guides');
    this.guideSelect.title = 'Framing guides overlay';
    for (const [val, label] of GUIDE_OPTIONS) {
      const opt = document.createElement('option');
      opt.value = val;
      opt.textContent = label;
      this.guideSelect.append(opt);
    }
    const onGuideChange = () => {
      this.setViewerGuide(this.guideSelect.value);
    };
    this.guideSelect.addEventListener('change', onGuideChange);
    this._domListeners.push([this.guideSelect, 'change', onGuideChange]);

    // Bind stage wheel, pointer pan, and double-click reset listeners.
    if (this._stage) {
      const onDblClick = (event) => this._onStageDblClick(event);
      const onWheel = (event) => this._onStageWheel(event);
      const onPointerDown = (event) => this._onStagePointerDown(event);
      const onPointerMove = (event) => this._onStagePointerMove(event);
      const onPointerUp = (event) => this._onStagePointerUp(event);
      this._stage.addEventListener('dblclick', onDblClick);
      this._stage.addEventListener('wheel', onWheel, {passive: false});
      this._stage.addEventListener('pointerdown', onPointerDown);
      this._stage.addEventListener('pointermove', onPointerMove);
      this._stage.addEventListener('pointerup', onPointerUp);
      this._stage.addEventListener('pointercancel', onPointerUp);
      this._domListeners.push(
        [this._stage, 'dblclick', onDblClick],
        [this._stage, 'wheel', onWheel],
        [this._stage, 'pointerdown', onPointerDown],
        [this._stage, 'pointermove', onPointerMove],
        [this._stage, 'pointerup', onPointerUp],
        [this._stage, 'pointercancel', onPointerUp],
      );

      if (typeof ResizeObserver === 'function') {
        this._resizeObserver = new ResizeObserver(() => {
          if (!this._destroyed) this.syncLayout();
        });
        this._resizeObserver.observe(this._stage);
      }
    }

    if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
      const onWinPointerMove = (event) => {
        if (this._panDragging && event?.target !== this._stage && event !== this._lastHandledPointerMoveEvent) {
          this._onStagePointerMove(event);
        }
      };
      const onWinPointerUp = (event) => {
        if (this._panDragging && event?.target !== this._stage && event !== this._lastHandledPointerUpEvent) {
          this._onStagePointerUp(event);
        }
      };
      window.addEventListener('pointermove', onWinPointerMove);
      window.addEventListener('pointerup', onWinPointerUp);
      window.addEventListener('pointercancel', onWinPointerUp);
      this._windowListeners.push(
        ['pointermove', onWinPointerMove],
        ['pointerup', onWinPointerUp],
        ['pointercancel', onWinPointerUp],
      );
    }

    if (observeFullscreen && typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
      this._onFullscreenChange = () => {
        if (!this._destroyed) this.syncLayout();
      };
      document.addEventListener('fullscreenchange', this._onFullscreenChange);
    }

    this.syncControls();
    this.syncLayout();
  }

  get viewerZoom() { return this._viewerZoom; }
  get viewerGuide() { return this._viewerGuide; }
  get panX() { return this._panX; }
  get panY() { return this._panY; }
  get isPanDragging() { return this._panDragging; }
  get isZoomedOrPanned() { return this._viewerZoom !== 'fit' || this._panX !== 0 || this._panY !== 0; }

  getGuideRect() {
    return {...this._guideRect};
  }

  _resolveActiveCropX() {
    if (this._getActiveCropX) {
      const val = Number(this._getActiveCropX());
      if (Number.isFinite(val)) return clamp(val, -1, 1);
    }
    return 0;
  }

  getCropGuideRect() {
    return computeCropGuideRect(this._guideRect, this._viewerGuide, this._resolveActiveCropX());
  }

  effectiveScale() {
    return this._viewerZoom === 'fit' ? 1 : this._viewerZoom;
  }

  _isPanInteractionBlocked() {
    try {
      return Boolean(this._isInteractionBlockedCb?.());
    } catch {
      return false;
    }
  }

  _measureBoundsForPan(measuredBounds = null) {
    if (this._measurePanBounds) {
      const custom = this._measurePanBounds();
      if (custom && Number.isFinite(custom.width) && custom.width > 0 && Number.isFinite(custom.height) && custom.height > 0) {
        return custom;
      }
    }
    const bounds = measureElementBounds(this._stage, this._defaultWidth, this._defaultHeight);
    if (measuredBounds && this._stage) {
      measuredBounds.set(this._stage, bounds);
    }
    return bounds;
  }

  _resolveActiveVideoDims() {
    if (this._getActiveVideoDims) {
      const dims = this._getActiveVideoDims();
      const vw = Number(dims?.width) || 0;
      const vh = Number(dims?.height) || 0;
      if (vw > 0 && vh > 0) return {width: vw, height: vh};
    }
    return {width: 0, height: 0};
  }

  setViewerZoom(zoom, {emit = true} = {}) {
    if (this._destroyed) return;
    const next = normalizeViewerZoom(zoom);
    if (next !== 'fit' && this._isPanInteractionBlocked()) {
      this.syncControls();
      return;
    }
    const changed = next !== this._viewerZoom;
    this._viewerZoom = next;
    if (next === 'fit' || this.effectiveScale() <= 1) {
      this._panX = 0;
      this._panY = 0;
    }
    this.syncControls();
    this.syncLayout();
    if (emit && changed) {
      this._onPrefsChange?.({viewerZoom: this._viewerZoom, viewerGuide: this._viewerGuide});
    }
  }

  resetViewerZoom({emit = true} = {}) {
    if (this._destroyed) return false;
    const hadZoomOrPan = this.isZoomedOrPanned;
    const zoomChanged = this._viewerZoom !== 'fit';
    this._viewerZoom = 'fit';
    this._panX = 0;
    this._panY = 0;
    this.cancelPanDrag();
    this.clearStageClickSuppression();
    this.syncControls();
    this.syncLayout();
    if (emit && zoomChanged) {
      this._onPrefsChange?.({viewerZoom: this._viewerZoom, viewerGuide: this._viewerGuide});
    }
    return hadZoomOrPan;
  }

  setViewerGuide(guide, {emit = true} = {}) {
    if (this._destroyed) return;
    const next = normalizeViewerGuide(guide);
    const changed = next !== this._viewerGuide;
    this._viewerGuide = next;
    this.syncControls();
    this.syncLayout();
    if (emit && changed) {
      this._onPrefsChange?.({viewerZoom: this._viewerZoom, viewerGuide: this._viewerGuide});
    }
  }

  cancelPanDrag() {
    const pointerId = this._panPointerId;
    this._panDragging = false;
    this._panMoved = false;
    this._panPointerId = null;
    this._panBoundsCache = null;
    this._stage?.classList?.remove?.('is-panning');
    if (pointerId != null) {
      try { this._stage?.releasePointerCapture?.(pointerId); } catch { /* ignore */ }
    }
  }

  clearStageClickSuppression() {
    this._suppressNextStageClick = false;
    if (this._suppressStageClickTimer != null) {
      clearTimeout(this._suppressStageClickTimer);
      this._suppressStageClickTimer = null;
    }
  }

  armStageClickSuppression() {
    this.clearStageClickSuppression();
    this._suppressNextStageClick = true;
    this._suppressStageClickTimer = setTimeout(() => {
      this._suppressStageClickTimer = null;
      this._suppressNextStageClick = false;
    }, 0);
  }

  consumeSuppressedStageClick() {
    if (!this._suppressNextStageClick) return false;
    this.clearStageClickSuppression();
    return true;
  }

  syncControls() {
    if (this.zoomSelect) {
      const preset = VIEWER_ZOOM_PRESETS.find((p) => p === this._viewerZoom);
      if (preset !== undefined) {
        if (this.zoomCustomOption) {
          this.zoomCustomOption.hidden = true;
          this.zoomCustomOption.textContent = '';
          if (this.zoomCustomOption.parentNode === this.zoomSelect) {
            detachNode(this.zoomCustomOption);
          }
        }
        this.zoomSelect.value = String(preset);
      } else {
        const pct = `${Math.round(this.effectiveScale() * 100)}%`;
        if (this.zoomCustomOption) {
          this.zoomCustomOption.hidden = false;
          this.zoomCustomOption.textContent = pct;
          if (this.zoomCustomOption.parentNode !== this.zoomSelect) {
            this.zoomSelect.append(this.zoomCustomOption);
          }
        }
        this.zoomSelect.value = 'custom';
      }
    }
    if (this.guideSelect) {
      this.guideSelect.value = this._viewerGuide;
    }
  }

  syncLayout() {
    if (this._destroyed) return;
    // Phase 1: Batch all layout reads before any DOM/style/class/dataset writes.
    const measuredBounds = new Map();
    const {width: sw, height: sh} = this._measureBoundsForPan(measuredBounds);
    const {width: vw, height: vh} = this._resolveActiveVideoDims();
    const contentRect = computeViewerContentRect(sw, sh, vw, vh);
    if (this._panDragging) {
      this._panBoundsCache = {sw, sh, contentRect};
    }

    const targets = this._getGuideTargets() ?? [];
    const guidePlans = [];
    const activeCropX = this._resolveActiveCropX();
    let primaryGuideRect = contentRect;
    let recordedPrimary = false;
    for (const entry of targets) {
      if (!entry?.svg) continue;
      let bounds;
      if (entry.container) {
        bounds = measuredBounds.get(entry.container);
        if (!bounds) {
          bounds = measureElementBounds(entry.container, sw, sh);
          measuredBounds.set(entry.container, bounds);
        }
      } else {
        bounds = {width: sw, height: sh};
      }
      const evw = Number(entry.videoWidth) || 0;
      const evh = Number(entry.videoHeight) || 0;
      const rect = entry.container || evw > 0 || evh > 0
        ? computeViewerContentRect(bounds.width, bounds.height, evw, evh)
        : contentRect;
      if (!recordedPrimary) {
        primaryGuideRect = rect;
        recordedPrimary = true;
      }
      const cropX = entry.cropX != null ? Number(entry.cropX) : activeCropX;
      guidePlans.push({svg: entry.svg, width: bounds.width, height: bounds.height, rect, cropX});
    }

    this._guideRect = primaryGuideRect;
    const scale = this.effectiveScale();
    const clamped = clampViewerPan(this._panX, this._panY, scale, sw, sh, contentRect);
    this._panX = clamped.x;
    this._panY = clamped.y;

    // Phase 2: Perform all DOM writes after layout measurements are complete.
    this._applyTransform(scale);
    this._renderAllGuides(guidePlans);
  }

  _applyTransform(scale = this.effectiveScale()) {
    const nextTransform = (this._viewerZoom === 'fit' && this._panX === 0 && this._panY === 0)
      ? ''
      : `translate(${this._panX}px, ${this._panY}px) scale(${scale})`;
    const transformChanged = nextTransform !== this._lastAppliedTransform;
    this._lastAppliedTransform = nextTransform;
    const targets = this._getTransformTargets() ?? [];
    for (const target of targets) {
      if (target?.style) target.style.transform = nextTransform;
    }
    if (this._stage?.classList) {
      const pannable = scale > 1 && !this._isPanInteractionBlocked();
      this._stage.classList.toggle('is-pannable', pannable);
      if (!pannable) this._stage.classList.remove('is-panning');
    }
    if (this._root?.dataset) {
      this._root.dataset.viewerZoom = String(this._viewerZoom);
      this._root.dataset.viewerGuide = this._viewerGuide;
    }
    if (transformChanged) {
      this._onTransformChange?.({
        viewerZoom: this._viewerZoom,
        scale,
        panX: this._panX,
        panY: this._panY,
        isZoomedOrPanned: this.isZoomedOrPanned,
      });
    }
  }

  _renderAllGuides(guidePlans) {
    for (const plan of guidePlans) {
      renderGuidesIntoSvg(plan.svg, this._viewerGuide, plan.width, plan.height, plan.rect, {cropX: plan.cropX});
    }
  }

  _onStageWheel(event) {
    if (this._destroyed || this._isPanInteractionBlocked()) return;
    let dy = Number(event?.deltaY);
    if (!Number.isFinite(dy) || dy === 0) return;
    if (event?.deltaMode === 1) dy *= 16;
    else if (event?.deltaMode === 2) dy *= (this._measureBoundsForPan().height || 400);
    event.preventDefault?.();
    const base = this.effectiveScale();
    const factor = Math.exp(-clamp(dy, -300, 300) * 0.0018);
    const next = clamp(base * factor, VIEWER_ZOOM_MIN, VIEWER_ZOOM_MAX);
    this.setViewerZoom(next);
  }

  _onStagePointerDown(event) {
    if (this._destroyed || this._panDragging || this._isPanInteractionBlocked()) return;
    if (event?.button != null && event.button !== 0) return;
    if (this._shouldIgnorePointerDown?.(event)) return;
    if (this.effectiveScale() <= 1) return;
    this.clearStageClickSuppression();
    const {width: sw, height: sh} = this._measureBoundsForPan();
    const {width: vw, height: vh} = this._resolveActiveVideoDims();
    const contentRect = computeViewerContentRect(sw, sh, vw, vh);
    this._panBoundsCache = {sw, sh, contentRect};
    this._lastHandledPointerMoveEvent = null;
    this._lastHandledPointerUpEvent = null;
    this._panDragging = true;
    this._panMoved = false;
    this._panPointerId = event?.pointerId ?? null;
    this._panStartX = Number(event?.clientX) || 0;
    this._panStartY = Number(event?.clientY) || 0;
    this._panOriginX = this._panX;
    this._panOriginY = this._panY;
    if (this._panPointerId != null) {
      try { this._stage?.setPointerCapture?.(this._panPointerId); } catch { /* ignore */ }
    }
    this._stage?.classList?.add?.('is-panning');
  }

  _onStagePointerMove(event) {
    if (!this._panDragging || this._destroyed) return;
    if (event && event === this._lastHandledPointerMoveEvent) return;
    this._lastHandledPointerMoveEvent = event ?? null;
    if (this._isPanInteractionBlocked()) {
      this._onStagePointerUp(event);
      return;
    }
    if (this._panPointerId != null && event?.pointerId != null && event.pointerId !== this._panPointerId) return;
    const dx = (Number(event?.clientX) || 0) - this._panStartX;
    const dy = (Number(event?.clientY) || 0) - this._panStartY;
    if (!this._panMoved && Math.hypot(dx, dy) >= PAN_DRAG_THRESHOLD_PX) {
      this._panMoved = true;
    }
    if (!this._panMoved) return;
    event.preventDefault?.();
    let bounds = this._panBoundsCache;
    if (!bounds) {
      const {width: sw, height: sh} = this._measureBoundsForPan();
      const {width: vw, height: vh} = this._resolveActiveVideoDims();
      bounds = {sw, sh, contentRect: computeViewerContentRect(sw, sh, vw, vh)};
      this._panBoundsCache = bounds;
    }
    const clamped = clampViewerPan(
      this._panOriginX + dx,
      this._panOriginY + dy,
      this.effectiveScale(),
      bounds.sw,
      bounds.sh,
      bounds.contentRect,
    );
    this._panX = clamped.x;
    this._panY = clamped.y;
    this._applyTransform();
  }

  _onStagePointerUp(event) {
    if (!this._panDragging) return;
    if (event && event === this._lastHandledPointerUpEvent) return;
    this._lastHandledPointerUpEvent = event ?? null;
    if (this._panPointerId != null && event?.pointerId != null && event.pointerId !== this._panPointerId) return;
    const moved = this._panMoved;
    this.cancelPanDrag();
    if (moved && event?.type === 'pointerup') {
      this.armStageClickSuppression();
    }
  }

  _onStageDblClick(event) {
    if (this._destroyed || this._isPanInteractionBlocked()) return;
    if (this._shouldIgnoreDblClick?.(event)) return;
    if (this.isZoomedOrPanned) {
      event?.preventDefault?.();
      this.resetViewerZoom();
    }
  }

  destroy() {
    if (this._destroyed) return;
    this._destroyed = true;
    this.cancelPanDrag();
    this._lastHandledPointerMoveEvent = null;
    this._lastHandledPointerUpEvent = null;
    this.clearStageClickSuppression();
    if (this._resizeObserver) {
      try { this._resizeObserver.disconnect?.(); } catch { /* ignore */ }
      this._resizeObserver = null;
    }
    for (const [node, type, fn] of this._domListeners) {
      try { node?.removeEventListener?.(type, fn); } catch { /* ignore */ }
    }
    this._domListeners.length = 0;
    if (typeof window !== 'undefined' && typeof window.removeEventListener === 'function') {
      for (const [type, fn] of this._windowListeners) {
        try { window.removeEventListener(type, fn); } catch { /* ignore */ }
      }
    }
    this._windowListeners.length = 0;
    if (this._onFullscreenChange && typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
      try { document.removeEventListener('fullscreenchange', this._onFullscreenChange); } catch { /* ignore */ }
      this._onFullscreenChange = null;
    }
  }
}

/**
 * Single-clip stage wrapper used by Studio's `showVideo()` for Take, Bridge, and Patch clips.
 * Mounts `<video controls>` inside a zoom/pan/guide viewport controlled by `StageViewportController`.
 */
export class SingleClipStage {
  constructor(video, {
    viewerZoom = 'fit',
    viewerGuide = 'off',
    getActiveCropX = null,
    isViewerInteractionBlocked = null,
    onViewerTransformChange = null,
    onViewerPrefsChange = null,
    width = DEFAULT_STAGE_WIDTH,
    height = DEFAULT_STAGE_HEIGHT,
  } = {}) {
    ensureStageViewportStyle();
    this._destroyed = false;
    this.video = video;
    if (this.video?.classList) {
      this.video.classList.add('h3csv-video');
    } else if (this.video && !this.video.className) {
      this.video.className = 'h3csv-video';
    }

    this.root = document.createElement('div');
    this.root.className = 'h3csv-root';
    this._stage = document.createElement('div');
    this._stage.className = 'h3csv-stage';
    this._viewport = document.createElement('div');
    this._viewport.className = 'h3csv-viewport';
    this._guidesSvg = createGuideSvgElement('h3csp-guides');
    this._viewport.append(this.video, this._guidesSvg);
    this._stage.append(this._viewport);

    this._viewportController = new StageViewportController({
      root: this.root,
      stage: this._stage,
      getTransformTargets: () => [this._viewport],
      getGuideTargets: () => [{
        svg: this._guidesSvg,
        container: this._stage,
        videoWidth: Number(this.video?.videoWidth) || 0,
        videoHeight: Number(this.video?.videoHeight) || 0,
      }],
      getActiveVideoDims: () => ({
        width: Number(this.video?.videoWidth) || 0,
        height: Number(this.video?.videoHeight) || 0,
      }),
      getActiveCropX,
      defaultWidth: width,
      defaultHeight: height,
      viewerZoom,
      viewerGuide,
      isInteractionBlocked: isViewerInteractionBlocked,
      onTransformChange: onViewerTransformChange,
      onPrefsChange: onViewerPrefsChange,
    });

    this._controls = document.createElement('div');
    this._controls.className = 'h3csv-controls';
    this._controls.append(this._viewportController.zoomSelect, this._viewportController.guideSelect);
    this.root.append(this._stage, this._controls);

    this._onLoadedMetadata = () => {
      if (!this._destroyed) this.syncViewerLayout();
    };
    this.video?.addEventListener?.('loadedmetadata', this._onLoadedMetadata);

    this._onStageClickCapture = (event) => {
      if (this._destroyed) return;
      if (this._viewportController?.consumeSuppressedStageClick?.()) {
        event?.preventDefault?.();
        event?.stopPropagation?.();
      }
    };
    this._stage?.addEventListener?.('click', this._onStageClickCapture, true);
  }

  get _zoomSelect() { return this._viewportController?.zoomSelect ?? null; }
  get _zoomCustomOption() { return this._viewportController?.zoomCustomOption ?? null; }
  get _guideSelect() { return this._viewportController?.guideSelect ?? null; }
  get viewerZoom() { return this._viewportController?.viewerZoom ?? 'fit'; }
  get viewerGuide() { return this._viewportController?.viewerGuide ?? 'off'; }
  get panX() { return this._viewportController?.panX ?? 0; }
  get panY() { return this._viewportController?.panY ?? 0; }

  getGuideRect() {
    return this._viewportController?.getGuideRect() ?? {left: 0, top: 0, width: 0, height: 0};
  }

  getCropGuideRect() {
    return this._viewportController?.getCropGuideRect() ?? null;
  }

  setViewerZoom(zoom, opts) {
    if (this._destroyed) return;
    this._viewportController?.setViewerZoom(zoom, opts);
  }

  resetViewerZoom(opts) {
    if (this._destroyed) return false;
    return this._viewportController?.resetViewerZoom(opts) ?? false;
  }

  setViewerGuide(guide, opts) {
    if (this._destroyed) return;
    this._viewportController?.setViewerGuide(guide, opts);
  }

  syncViewerLayout() {
    if (this._destroyed) return;
    this._viewportController?.syncLayout();
  }

  release() {
    this._viewportController?.cancelPanDrag();
    this._viewportController?.clearStageClickSuppression();
    if (this.video) {
      try { this.video._h3cReverseStepper?.stop?.(); } catch { /* ignore */ }
      try { this.video.pause?.(); } catch { /* ignore */ }
      try { this.video.removeAttribute?.('src'); } catch { /* ignore */ }
      try { this.video.load?.(); } catch { /* ignore */ }
    }
  }

  destroy() {
    if (this._destroyed) return;
    this._destroyed = true;
    if (this._stage && this._onStageClickCapture) {
      try { this._stage.removeEventListener?.('click', this._onStageClickCapture, true); } catch { /* ignore */ }
      this._onStageClickCapture = null;
    }
    if (this.video && this._onLoadedMetadata) {
      try { this.video.removeEventListener?.('loadedmetadata', this._onLoadedMetadata); } catch { /* ignore */ }
      this._onLoadedMetadata = null;
    }
    this.release();
    this._viewportController?.destroy();
    this._viewportController = null;
  }
}
