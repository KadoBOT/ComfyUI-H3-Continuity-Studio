// Shared Rec. 709 live video scopes (Luma Waveform, RGB Parade, RGB+Luma Histogram,
// Cb/Cr Vectorscope, and 2x2 Quad view) with optional Web Worker offloading and docked drawer UI.
// Zero ComfyUI imports so this module runs cleanly in both browsers and Node unit tests.
import { setText } from './h3c_dom.mjs?v=59dbfd6fe908';
import { bindTablist } from './h3c_a11y.mjs?v=07682f0adb7b';
import { ensureThemeStyle } from './h3c_theme.mjs?v=51de5e61ad5a';

export const SCOPE_STYLE_ID = 'h3c-scopes-style';
export const SCOPE_MODES = Object.freeze(['waveform', 'parade', 'histogram', 'vectorscope', 'quad']);
export const SCOPE_MODE_LABELS = Object.freeze({
  waveform: 'Waveform',
  parade: 'Parade',
  histogram: 'Histogram',
  vectorscope: 'Vectorscope',
  quad: 'Quad',
});
export const COMPARE_SCOPE_SOURCES = Object.freeze(['both', 'a', 'b']);
export const COMPARE_SCOPE_SOURCE_LABELS = Object.freeze({
  both: 'A + B',
  a: 'Take A',
  b: 'Take B',
});

export const SCOPE_SAMPLE_MAX_WIDTH = 256;
export const SCOPE_SAMPLE_MAX_HEIGHT = 144;
export const SCOPE_MAX_FPS = 20;
export const SCOPE_MIN_INTERVAL_MS = Math.round(1000 / SCOPE_MAX_FPS);
export const SCOPE_VECTOR_SIZE = 128;
export const SCOPE_HIGHLIGHT_THRESHOLD = 254;
export const SCOPE_SHADOW_THRESHOLD = 1;
export const SCOPE_TRACE_MIN = 0.4;
export const SCOPE_TRACE_MAX = 1.6;
export const SCOPE_TRACE_DEFAULT = 1.0;

// Rec. 709 skin-tone I-line angle in canvas coordinates (Cb right, Cr up => -123 deg).
export const REC709_SKIN_LINE_DEG = -123;

let nextDrawerUid = 0;

function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

export function normalizeScopeMode(mode) {
  const key = String(mode ?? '').trim().toLowerCase();
  return SCOPE_MODES.includes(key) ? key : 'parade';
}

export function normalizeCompareScopeSource(source) {
  const key = String(source ?? '').trim().toLowerCase();
  return COMPARE_SCOPE_SOURCES.includes(key) ? key : 'both';
}

export function normalizeTraceBrightness(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return SCOPE_TRACE_DEFAULT;
  return clamp(Math.round(num * 20) / 20, SCOPE_TRACE_MIN, SCOPE_TRACE_MAX);
}

/**
 * Convert 8-bit sRGB/Rec. 709 [0..255] to ITU-R BT.709 normalized Y [0..1], Cb [-0.5..0.5], Cr [-0.5..0.5].
 */
export function rgbToRec709YCbCr(r, g, b) {
  const rn = clamp(Number(r) || 0, 0, 255) / 255;
  const gn = clamp(Number(g) || 0, 0, 255) / 255;
  const bn = clamp(Number(b) || 0, 0, 255) / 255;
  const y = 0.2126 * rn + 0.7152 * gn + 0.0722 * bn;
  const cb = (bn - y) / 1.8556;
  const cr = (rn - y) / 1.5748;
  return { y, cb, cr };
}

// Canonical Rec. 709 75% saturation color bar targets in (cb, cr) space.
export const REC709_TARGETS = Object.freeze([
  { label: 'R', color: '#ff5c5c', rgb: [191, 0, 0] },
  { label: 'Mg', color: '#e879f9', rgb: [191, 0, 191] },
  { label: 'B', color: '#60a5fa', rgb: [0, 0, 191] },
  { label: 'Cy', color: '#22d3ee', rgb: [0, 191, 191] },
  { label: 'G', color: '#4ade80', rgb: [0, 191, 0] },
  { label: 'Yl', color: '#facc15', rgb: [191, 191, 0] },
].map((entry) => {
  const { cb, cr } = rgbToRec709YCbCr(entry.rgb[0], entry.rgb[1], entry.rgb[2]);
  return Object.freeze({
    label: entry.label,
    color: entry.color,
    cb,
    cr,
  });
}));

/**
 * Compute downsampled capture dimensions bounded by 256x144 while preserving aspect ratio.
 */
export function computeSampleDimensions(
  videoWidth,
  videoHeight,
  maxWidth = SCOPE_SAMPLE_MAX_WIDTH,
  maxHeight = SCOPE_SAMPLE_MAX_HEIGHT,
) {
  const vw = Number(videoWidth) || 0;
  const vh = Number(videoHeight) || 0;
  if (vw <= 0 || vh <= 0) return { width: 0, height: 0 };
  const scale = Math.min(1, maxWidth / vw, maxHeight / vh);
  return {
    width: Math.max(1, Math.round(vw * scale)),
    height: Math.max(1, Math.round(vh * scale)),
  };
}

/**
 * Accumulate Rec. 709 Luma Waveform, RGB Parade, RGB+Luma Histogram, Cb/Cr Vectorscope,
 * and highlight/shadow clipping counters from a packed RGBA buffer.
 */
export function computeScopeStats(rgba, width, height, options = {}) {
  const w = Math.max(0, Math.trunc(Number(width) || 0));
  const h = Math.max(0, Math.trunc(Number(height) || 0));
  const vectorSize = Math.max(16, Math.trunc(Number(options.vectorSize) || SCOPE_VECTOR_SIZE));
  const hiThresh = Number.isFinite(Number(options.highlightThreshold))
    ? clamp(Math.trunc(Number(options.highlightThreshold)), 0, 255)
    : SCOPE_HIGHLIGHT_THRESHOLD;
  const loThresh = Number.isFinite(Number(options.shadowThreshold))
    ? clamp(Math.trunc(Number(options.shadowThreshold)), 0, 255)
    : SCOPE_SHADOW_THRESHOLD;

  const pixelCount = w * h;
  const waveform = new Uint16Array(w * 256);
  const paradeR = new Uint16Array(w * 256);
  const paradeG = new Uint16Array(w * 256);
  const paradeB = new Uint16Array(w * 256);
  const histR = new Uint32Array(256);
  const histG = new Uint32Array(256);
  const histB = new Uint32Array(256);
  const histLuma = new Uint32Array(256);
  const vector = new Uint32Array(vectorSize * vectorSize);

  if (!rgba || pixelCount === 0 || rgba.length < pixelCount * 4) {
    return {
      width: w,
      height: h,
      pixelCount: 0,
      vectorSize,
      waveform,
      paradeR,
      paradeG,
      paradeB,
      histR,
      histG,
      histB,
      histLuma,
      vector,
      clipHighCount: 0,
      clipLowCount: 0,
      clipHighPct: 0,
      clipLowPct: 0,
      peakWaveform: 0,
      peakParade: 0,
      peakHist: 0,
      peakVector: 0,
    };
  }

  let clipHighCount = 0;
  let clipLowCount = 0;
  let peakWaveform = 0;
  let peakParade = 0;
  let peakVector = 0;
  const vMax = vectorSize - 1;
  const inv255 = 1 / 255;

  for (let y = 0; y < h; y += 1) {
    const rowOffset = y * w * 4;
    for (let x = 0; x < w; x += 1) {
      const idx = rowOffset + x * 4;
      const r = rgba[idx];
      const g = rgba[idx + 1];
      const b = rgba[idx + 2];

      const rn = r * inv255;
      const gn = g * inv255;
      const bn = b * inv255;
      const yNorm = 0.2126 * rn + 0.7152 * gn + 0.0722 * bn;
      const yBin = Math.min(255, Math.max(0, Math.round(yNorm * 255)));

      const colBase = x * 256;
      const wVal = waveform[colBase + yBin] + 1;
      waveform[colBase + yBin] = wVal;
      if (wVal > peakWaveform) peakWaveform = wVal;

      const rVal = paradeR[colBase + r] + 1;
      paradeR[colBase + r] = rVal;
      if (rVal > peakParade) peakParade = rVal;

      const gVal = paradeG[colBase + g] + 1;
      paradeG[colBase + g] = gVal;
      if (gVal > peakParade) peakParade = gVal;

      const bVal = paradeB[colBase + b] + 1;
      paradeB[colBase + b] = bVal;
      if (bVal > peakParade) peakParade = bVal;

      histR[r] += 1;
      histG[g] += 1;
      histB[b] += 1;
      histLuma[yBin] += 1;

      const cb = (bn - yNorm) / 1.8556;
      const cr = (rn - yNorm) / 1.5748;
      const vx = Math.min(vMax, Math.max(0, Math.round((cb + 0.5) * vMax)));
      const vy = Math.min(vMax, Math.max(0, Math.round((0.5 - cr) * vMax)));
      const vIdx = vy * vectorSize + vx;
      const vVal = vector[vIdx] + 1;
      vector[vIdx] = vVal;
      if (vVal > peakVector) peakVector = vVal;

      if (r >= hiThresh || g >= hiThresh || b >= hiThresh) {
        clipHighCount += 1;
      }
      if (r <= loThresh && g <= loThresh && b <= loThresh) {
        clipLowCount += 1;
      }
    }
  }

  let peakHist = 0;
  for (let i = 0; i < 256; i += 1) {
    if (histR[i] > peakHist) peakHist = histR[i];
    if (histG[i] > peakHist) peakHist = histG[i];
    if (histB[i] > peakHist) peakHist = histB[i];
    if (histLuma[i] > peakHist) peakHist = histLuma[i];
  }

  return {
    width: w,
    height: h,
    pixelCount,
    vectorSize,
    waveform,
    paradeR,
    paradeG,
    paradeB,
    histR,
    histG,
    histB,
    histLuma,
    vector,
    clipHighCount,
    clipLowCount,
    clipHighPct: (clipHighCount / pixelCount) * 100,
    clipLowPct: (clipLowCount / pixelCount) * 100,
    peakWaveform,
    peakParade,
    peakHist,
    peakVector,
  };
}

// ============================================================================
// Web Worker Offloading (with automatic synchronous fallback)
// ============================================================================

const WORKER_SCRIPT = `
self.onmessage = function(ev) {
  const msg = ev.data || {};
  const id = msg.id;
  const rgba = new Uint8ClampedArray(msg.buffer);
  const w = msg.width | 0;
  const h = msg.height | 0;
  const vectorSize = msg.vectorSize | 0;
  const hiThresh = msg.highlightThreshold | 0;
  const loThresh = msg.shadowThreshold | 0;
  const pixelCount = w * h;
  const waveform = new Uint16Array(w * 256);
  const paradeR = new Uint16Array(w * 256);
  const paradeG = new Uint16Array(w * 256);
  const paradeB = new Uint16Array(w * 256);
  const histR = new Uint32Array(256);
  const histG = new Uint32Array(256);
  const histB = new Uint32Array(256);
  const histLuma = new Uint32Array(256);
  const vector = new Uint32Array(vectorSize * vectorSize);

  let clipHighCount = 0;
  let clipLowCount = 0;
  let peakWaveform = 0;
  let peakParade = 0;
  let peakVector = 0;
  const vMax = vectorSize - 1;
  const inv255 = 1 / 255;

  for (let y = 0; y < h; y += 1) {
    const rowOffset = y * w * 4;
    for (let x = 0; x < w; x += 1) {
      const idx = rowOffset + x * 4;
      const r = rgba[idx];
      const g = rgba[idx + 1];
      const b = rgba[idx + 2];
      const rn = r * inv255;
      const gn = g * inv255;
      const bn = b * inv255;
      const yNorm = 0.2126 * rn + 0.7152 * gn + 0.0722 * bn;
      const yBin = Math.min(255, Math.max(0, Math.round(yNorm * 255)));

      const colBase = x * 256;
      const wVal = waveform[colBase + yBin] + 1;
      waveform[colBase + yBin] = wVal;
      if (wVal > peakWaveform) peakWaveform = wVal;

      const rVal = paradeR[colBase + r] + 1;
      paradeR[colBase + r] = rVal;
      if (rVal > peakParade) peakParade = rVal;

      const gVal = paradeG[colBase + g] + 1;
      paradeG[colBase + g] = gVal;
      if (gVal > peakParade) peakParade = gVal;

      const bVal = paradeB[colBase + b] + 1;
      paradeB[colBase + b] = bVal;
      if (bVal > peakParade) peakParade = bVal;

      histR[r] += 1;
      histG[g] += 1;
      histB[b] += 1;
      histLuma[yBin] += 1;

      const cb = (bn - yNorm) / 1.8556;
      const cr = (rn - yNorm) / 1.5748;
      const vx = Math.min(vMax, Math.max(0, Math.round((cb + 0.5) * vMax)));
      const vy = Math.min(vMax, Math.max(0, Math.round((0.5 - cr) * vMax)));
      const vIdx = vy * vectorSize + vx;
      const vVal = vector[vIdx] + 1;
      vector[vIdx] = vVal;
      if (vVal > peakVector) peakVector = vVal;

      if (r >= hiThresh || g >= hiThresh || b >= hiThresh) clipHighCount += 1;
      if (r <= loThresh && g <= loThresh && b <= loThresh) clipLowCount += 1;
    }
  }

  let peakHist = 0;
  for (let i = 0; i < 256; i += 1) {
    if (histR[i] > peakHist) peakHist = histR[i];
    if (histG[i] > peakHist) peakHist = histG[i];
    if (histB[i] > peakHist) peakHist = histB[i];
    if (histLuma[i] > peakHist) peakHist = histLuma[i];
  }

  self.postMessage({
    id,
    stats: {
      width: w,
      height: h,
      pixelCount,
      vectorSize,
      waveform,
      paradeR,
      paradeG,
      paradeB,
      histR,
      histG,
      histB,
      histLuma,
      vector,
      clipHighCount,
      clipLowCount,
      clipHighPct: pixelCount > 0 ? (clipHighCount / pixelCount) * 100 : 0,
      clipLowPct: pixelCount > 0 ? (clipLowCount / pixelCount) * 100 : 0,
      peakWaveform,
      peakParade,
      peakHist,
      peakVector,
    },
  }, [
    waveform.buffer,
    paradeR.buffer,
    paradeG.buffer,
    paradeB.buffer,
    histR.buffer,
    histG.buffer,
    histB.buffer,
    histLuma.buffer,
    vector.buffer,
  ]);
};
`;

export class ScopeWorkerClient {
  constructor() {
    this._worker = null;
    this._blobUrl = null;
    this._workerFailed = false;
    this._destroyed = false;
    this._nextId = 0;
    this._pending = new Map();
  }

  get usingWorker() {
    return Boolean(this._worker && !this._workerFailed && !this._destroyed);
  }

  get isBusy() {
    return this._pending.size > 0;
  }

  _ensureWorker() {
    if (this._destroyed || this._workerFailed || this._worker) return this._worker;
    if (
      typeof Worker !== 'function'
      || typeof Blob !== 'function'
      || typeof URL?.createObjectURL !== 'function'
    ) {
      this._workerFailed = true;
      return null;
    }
    try {
      const blob = new Blob([WORKER_SCRIPT], { type: 'application/javascript' });
      const url = URL.createObjectURL(blob);
      const worker = new Worker(url);
      this._blobUrl = url;
      this._worker = worker;
      worker.onmessage = (ev) => {
        const msg = ev?.data;
        if (!msg || !this._pending.has(msg.id)) return;
        const resolve = this._pending.get(msg.id);
        this._pending.delete(msg.id);
        resolve(msg.stats);
      };
      worker.onerror = () => {
        this._workerFailed = true;
        this._teardownWorker();
      };
      return worker;
    } catch {
      this._workerFailed = true;
      this._teardownWorker();
      return null;
    }
  }

  _teardownWorker() {
    if (this._worker) {
      try { this._worker.terminate(); } catch {}
      this._worker = null;
    }
    if (this._blobUrl && typeof URL?.revokeObjectURL === 'function') {
      try { URL.revokeObjectURL(this._blobUrl); } catch {}
      this._blobUrl = null;
    }
    for (const resolve of this._pending.values()) {
      resolve(null);
    }
    this._pending.clear();
  }

  compute(rgba, width, height, options = {}) {
    if (this._destroyed) return Promise.resolve(null);
    const worker = this._ensureWorker();
    if (!worker) {
      return Promise.resolve(computeScopeStats(rgba, width, height, options));
    }
    const id = ++this._nextId;
    const vectorSize = Math.max(16, Math.trunc(Number(options.vectorSize) || SCOPE_VECTOR_SIZE));
    const highlightThreshold = Number.isFinite(Number(options.highlightThreshold))
      ? clamp(Math.trunc(Number(options.highlightThreshold)), 0, 255)
      : SCOPE_HIGHLIGHT_THRESHOLD;
    const shadowThreshold = Number.isFinite(Number(options.shadowThreshold))
      ? clamp(Math.trunc(Number(options.shadowThreshold)), 0, 255)
      : SCOPE_SHADOW_THRESHOLD;

    // Copy into a dedicated buffer for safe transfer if caller passed a subarray view.
    const transferable = (rgba.byteOffset === 0 && rgba.byteLength === rgba.buffer.byteLength)
      ? rgba.buffer
      : rgba.slice().buffer;

    return new Promise((resolve) => {
      this._pending.set(id, resolve);
      try {
        worker.postMessage({
          id,
          buffer: transferable,
          width,
          height,
          vectorSize,
          highlightThreshold,
          shadowThreshold,
        }, [transferable]);
      } catch {
        this._pending.delete(id);
        this._workerFailed = true;
        this._teardownWorker();
        resolve(computeScopeStats(rgba, width, height, options));
      }
    });
  }

  destroy() {
    this._destroyed = true;
    this._teardownWorker();
  }
}

// ============================================================================
// 2D Canvas Renderers
// ============================================================================

function setupCanvas(canvas) {
  if (!canvas || typeof canvas.getContext !== 'function') return null;
  const rect = canvas.getBoundingClientRect?.() ?? { width: canvas.width || 320, height: canvas.height || 160 };
  const w = Math.max(1, Math.floor(rect.width || 320));
  const h = Math.max(1, Math.floor(rect.height || 160));
  const dpr = Math.min(2, Math.max(1, Number(globalThis.devicePixelRatio) || 1));
  const targetW = Math.max(1, Math.floor(w * dpr));
  const targetH = Math.max(1, Math.floor(h * dpr));
  if (canvas.width !== targetW) canvas.width = targetW;
  if (canvas.height !== targetH) canvas.height = targetH;
  const ctx = canvas.getContext('2d');
  if (!ctx) return null;
  ctx.setTransform?.(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  return { ctx, w, h };
}

function drawIreGraticule(ctx, padLeft, padTop, plotW, plotH) {
  const levels = [0, 25, 50, 75, 100];
  ctx.font = '10px ui-monospace, SFMono-Regular, Menlo, monospace';
  ctx.textAlign = 'right';
  ctx.textBaseline = 'middle';
  ctx.lineWidth = 1;
  for (const ire of levels) {
    const y = Math.round(padTop + plotH - (ire / 100) * plotH) + 0.5;
    ctx.strokeStyle = ire === 0 || ire === 100
      ? 'rgba(156, 165, 181, 0.30)'
      : 'rgba(107, 118, 140, 0.28)';
    ctx.beginPath();
    ctx.moveTo(padLeft, y);
    ctx.lineTo(padLeft + plotW, y);
    ctx.stroke();
    ctx.fillStyle = '#9ca5b5';
    ctx.fillText(String(ire), padLeft - 6, y);
  }
}

// Reusable offscreen scratch surface for single-pass ImageData trace rasterization.
let _traceScratchCanvas = null;
let _traceScratchCtx = null;
let _traceScratchImg = null;
let _traceScratchW = 0;
let _traceScratchH = 0;

function getTraceImageBuffer(width, height) {
  if (typeof document === 'undefined' || width <= 0 || height <= 0) return null;
  if (!_traceScratchCanvas) {
    _traceScratchCanvas = document.createElement('canvas');
    _traceScratchCtx = typeof _traceScratchCanvas.getContext === 'function'
      ? _traceScratchCanvas.getContext('2d')
      : null;
  }
  const ctx = _traceScratchCtx;
  if (!ctx || typeof ctx.createImageData !== 'function' || typeof ctx.putImageData !== 'function') {
    return null;
  }
  if (!_traceScratchImg || _traceScratchW !== width || _traceScratchH !== height) {
    _traceScratchCanvas.width = width;
    _traceScratchCanvas.height = height;
    _traceScratchImg = ctx.createImageData(width, height);
    _traceScratchW = width;
    _traceScratchH = height;
  } else {
    _traceScratchImg.data.fill(0);
  }
  return { canvas: _traceScratchCanvas, ctx, imageData: _traceScratchImg, data: _traceScratchImg.data };
}

export function renderWaveform(canvas, stats, { trace = SCOPE_TRACE_DEFAULT } = {}) {
  const surface = setupCanvas(canvas);
  if (!surface) return;
  const { ctx, w, h } = surface;
  const padLeft = 28;
  const padRight = 8;
  const padTop = 8;
  const padBottom = 10;
  const plotW = Math.max(1, w - padLeft - padRight);
  const plotH = Math.max(1, h - padTop - padBottom);

  drawIreGraticule(ctx, padLeft, padTop, plotW, plotH);
  if (!stats || !stats.width || !stats.peakWaveform) return;

  const cols = stats.width;
  const rows = 128;
  const gain = normalizeTraceBrightness(trace);
  const norm = Math.max(1, Math.log1p(stats.peakWaveform));
  const data = stats.waveform;

  const traceBuf = typeof ctx.drawImage === 'function' ? getTraceImageBuffer(cols, rows) : null;
  if (traceBuf) {
    const out = traceBuf.data;
    for (let x = 0; x < cols; x += 1) {
      const colBase = x * 256;
      for (let row = 0; row < rows; row += 1) {
        const bin = row * 2;
        const count = data[colBase + bin] + data[colBase + bin + 1];
        if (count === 0) continue;
        const intensity = Math.min(1, (Math.log1p(count) / norm) * gain);
        const alpha = Math.min(242, Math.round((0.14 + intensity * 0.82) * 255));
        const y = rows - 1 - row;
        const idx = (y * cols + x) * 4;
        if (intensity > 0.72) {
          out[idx] = 215;
          out[idx + 1] = 240;
          out[idx + 2] = 255;
        } else {
          out[idx] = 110;
          out[idx + 1] = 186;
          out[idx + 2] = 255;
        }
        out[idx + 3] = alpha;
      }
    }
    traceBuf.ctx.putImageData(traceBuf.imageData, 0, 0);
    ctx.drawImage(traceBuf.canvas, 0, 0, cols, rows, padLeft, padTop, plotW, plotH);
    return;
  }

  const stepX = plotW / cols;
  const pxW = Math.max(1, Math.ceil(stepX));
  const pxH = Math.max(1, Math.ceil(plotH / rows));
  for (let x = 0; x < cols; x += 1) {
    const colBase = x * 256;
    const drawX = padLeft + x * stepX;
    for (let bin = 0; bin < 256; bin += 2) {
      const count = data[colBase + bin] + data[colBase + bin + 1];
      if (count === 0) continue;
      const intensity = Math.min(1, (Math.log1p(count) / norm) * gain);
      const drawY = padTop + plotH - ((bin + 1) / 255) * plotH;
      const alpha = Math.min(0.95, 0.14 + intensity * 0.82);
      ctx.fillStyle = intensity > 0.72
        ? `rgba(215, 240, 255, ${alpha.toFixed(3)})`
        : `rgba(110, 186, 255, ${alpha.toFixed(3)})`;
      ctx.fillRect(drawX, drawY, pxW, pxH);
    }
  }
}

export function renderParade(canvas, stats, { trace = SCOPE_TRACE_DEFAULT } = {}) {
  const surface = setupCanvas(canvas);
  if (!surface) return;
  const { ctx, w, h } = surface;
  const padLeft = 28;
  const padRight = 8;
  const padTop = 8;
  const padBottom = 10;
  const plotW = Math.max(1, w - padLeft - padRight);
  const plotH = Math.max(1, h - padTop - padBottom);

  drawIreGraticule(ctx, padLeft, padTop, plotW, plotH);

  const channelW = plotW / 3;
  // Subtle vertical separators between R, G, B columns
  ctx.strokeStyle = 'rgba(107, 118, 140, 0.30)';
  ctx.lineWidth = 1;
  for (let c = 1; c < 3; c += 1) {
    const sx = Math.round(padLeft + c * channelW) + 0.5;
    ctx.beginPath();
    ctx.moveTo(sx, padTop);
    ctx.lineTo(sx, padTop + plotH);
    ctx.stroke();
  }

  if (!stats || !stats.width || !stats.peakParade) return;

  const cols = stats.width;
  const rows = 128;
  const gain = normalizeTraceBrightness(trace);
  const norm = Math.max(1, Math.log1p(stats.peakParade));
  const channels = [
    { data: stats.paradeR, base: [255, 78, 78], peak: [255, 148, 148] },
    { data: stats.paradeG, base: [74, 222, 128], peak: [152, 248, 185] },
    { data: stats.paradeB, base: [72, 148, 255], peak: [162, 206, 255] },
  ];
  const innerPad = 3;
  const usableW = Math.max(1, channelW - innerPad * 2);

  const traceBuf = typeof ctx.drawImage === 'function' ? getTraceImageBuffer(cols, rows) : null;
  if (traceBuf) {
    const out = traceBuf.data;
    for (let c = 0; c < channels.length; c += 1) {
      if (c > 0) out.fill(0);
      const ch = channels[c];
      const xOrigin = padLeft + c * channelW + innerPad;
      const data = ch.data;
      const [br, bg, bb] = ch.base;
      const [pr, pg, pb] = ch.peak;
      for (let x = 0; x < cols; x += 1) {
        const colBase = x * 256;
        for (let row = 0; row < rows; row += 1) {
          const bin = row * 2;
          const count = data[colBase + bin] + data[colBase + bin + 1];
          if (count === 0) continue;
          const intensity = Math.min(1, (Math.log1p(count) / norm) * gain);
          const alpha = Math.min(242, Math.round((0.14 + intensity * 0.80) * 255));
          const y = rows - 1 - row;
          const idx = (y * cols + x) * 4;
          if (intensity > 0.72) {
            out[idx] = pr;
            out[idx + 1] = pg;
            out[idx + 2] = pb;
          } else {
            out[idx] = br;
            out[idx + 1] = bg;
            out[idx + 2] = bb;
          }
          out[idx + 3] = alpha;
        }
      }
      traceBuf.ctx.putImageData(traceBuf.imageData, 0, 0);
      ctx.drawImage(traceBuf.canvas, 0, 0, cols, rows, xOrigin, padTop, usableW, plotH);
    }
    return;
  }

  const stepX = usableW / cols;
  const pxW = Math.max(1, Math.ceil(stepX));
  const pxH = Math.max(1, Math.ceil(plotH / rows));

  for (let c = 0; c < channels.length; c += 1) {
    const ch = channels[c];
    const xOrigin = padLeft + c * channelW + innerPad;
    const data = ch.data;
    for (let x = 0; x < cols; x += 1) {
      const colBase = x * 256;
      const drawX = xOrigin + x * stepX;
      for (let bin = 0; bin < 256; bin += 2) {
        const count = data[colBase + bin] + data[colBase + bin + 1];
        if (count === 0) continue;
        const intensity = Math.min(1, (Math.log1p(count) / norm) * gain);
        const drawY = padTop + plotH - ((bin + 1) / 255) * plotH;
        const alpha = Math.min(0.95, 0.14 + intensity * 0.80);
        const rgb = intensity > 0.72 ? ch.peak : ch.base;
        ctx.fillStyle = `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, ${alpha.toFixed(3)})`;
        ctx.fillRect(drawX, drawY, pxW, pxH);
      }
    }
  }
}

export function renderHistogram(canvas, stats, { trace = SCOPE_TRACE_DEFAULT } = {}) {
  const surface = setupCanvas(canvas);
  if (!surface) return;
  const { ctx, w, h } = surface;
  const padLeft = 10;
  const padRight = 10;
  const padTop = 8;
  const padBottom = 18;
  const plotW = Math.max(1, w - padLeft - padRight);
  const plotH = Math.max(1, h - padTop - padBottom);

  // Vertical IRE ticks (0, 25, 50, 75, 100)
  const ticks = [0, 25, 50, 75, 100];
  ctx.font = '10px ui-monospace, SFMono-Regular, Menlo, monospace';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'top';
  ctx.lineWidth = 1;
  for (const ire of ticks) {
    const x = Math.round(padLeft + (ire / 100) * plotW) + 0.5;
    ctx.strokeStyle = ire === 0 || ire === 100
      ? 'rgba(156, 165, 181, 0.30)'
      : 'rgba(107, 118, 140, 0.25)';
    ctx.beginPath();
    ctx.moveTo(x, padTop);
    ctx.lineTo(x, padTop + plotH);
    ctx.stroke();
    ctx.fillStyle = '#9ca5b5';
    ctx.fillText(String(ire), x, padTop + plotH + 4);
  }
  // Baseline
  ctx.strokeStyle = 'rgba(156, 165, 181, 0.30)';
  ctx.beginPath();
  ctx.moveTo(padLeft, padTop + plotH + 0.5);
  ctx.lineTo(padLeft + plotW, padTop + plotH + 0.5);
  ctx.stroke();

  if (!stats || !stats.peakHist) return;

  const gain = normalizeTraceBrightness(trace);
  const norm = Math.max(1, Math.log1p(stats.peakHist));
  const series = [
    { data: stats.histR, fill: `rgba(255, 78, 78, ${Math.min(0.45, 0.24 * gain).toFixed(3)})`, stroke: 'rgba(255, 108, 108, 0.85)' },
    { data: stats.histG, fill: `rgba(74, 222, 128, ${Math.min(0.45, 0.24 * gain).toFixed(3)})`, stroke: 'rgba(104, 232, 152, 0.85)' },
    { data: stats.histB, fill: `rgba(72, 148, 255, ${Math.min(0.45, 0.24 * gain).toFixed(3)})`, stroke: 'rgba(116, 174, 255, 0.85)' },
    { data: stats.histLuma, fill: `rgba(223, 227, 234, ${Math.min(0.32, 0.16 * gain).toFixed(3)})`, stroke: 'rgba(235, 240, 248, 0.92)' },
  ];

  for (const s of series) {
    ctx.beginPath();
    ctx.moveTo(padLeft, padTop + plotH);
    for (let i = 0; i < 256; i += 1) {
      const x = padLeft + (i / 255) * plotW;
      const v = Math.min(1, (Math.log1p(s.data[i]) / norm) * Math.min(1.2, gain));
      const y = padTop + plotH - v * plotH;
      ctx.lineTo(x, y);
    }
    ctx.lineTo(padLeft + plotW, padTop + plotH);
    ctx.closePath();
    ctx.fillStyle = s.fill;
    ctx.fill();

    ctx.beginPath();
    for (let i = 0; i < 256; i += 1) {
      const x = padLeft + (i / 255) * plotW;
      const v = Math.min(1, (Math.log1p(s.data[i]) / norm) * Math.min(1.2, gain));
      const y = padTop + plotH - v * plotH;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.strokeStyle = s.stroke;
    ctx.lineWidth = 1.25;
    ctx.stroke();
  }
}

export function renderVectorscope(canvas, stats, { trace = SCOPE_TRACE_DEFAULT } = {}) {
  const surface = setupCanvas(canvas);
  if (!surface) return;
  const { ctx, w, h } = surface;
  const cx = w / 2;
  const cy = h / 2;
  const radius = Math.max(14, Math.min(w, h) * 0.36 - 6);

  // Concentric graticule rings
  ctx.strokeStyle = 'rgba(107, 118, 140, 0.36)';
  ctx.lineWidth = 1;
  for (const r of [1, 0.75, 0.5, 0.25]) {
    ctx.beginPath();
    ctx.arc(cx, cy, radius * r, 0, Math.PI * 2);
    ctx.stroke();
  }

  // Crosshairs
  ctx.strokeStyle = 'rgba(107, 118, 140, 0.32)';
  ctx.beginPath();
  ctx.moveTo(cx - radius, cy);
  ctx.lineTo(cx + radius, cy);
  ctx.moveTo(cx, cy - radius);
  ctx.lineTo(cx, cy + radius);
  ctx.stroke();

  // Skin-tone I-line (~123 deg in Cb/Cr)
  const skinRad = (REC709_SKIN_LINE_DEG * Math.PI) / 180;
  ctx.save?.();
  ctx.strokeStyle = 'rgba(255, 185, 95, 0.55)';
  ctx.setLineDash?.([3, 3]);
  ctx.beginPath();
  ctx.moveTo(cx, cy);
  ctx.lineTo(cx + Math.cos(skinRad) * radius, cy + Math.sin(skinRad) * radius);
  ctx.stroke();
  ctx.setLineDash?.([]);
  ctx.restore?.();

  // Rec. 709 75% color target boxes (R, Mg, B, Cy, G, Yl)
  ctx.font = '10px ui-monospace, SFMono-Regular, Menlo, monospace';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  for (const t of REC709_TARGETS) {
    const tx = cx + t.cb * 2 * radius;
    const ty = cy - t.cr * 2 * radius;
    ctx.strokeStyle = t.color;
    ctx.lineWidth = 1;
    ctx.strokeRect(tx - 4.5, ty - 4.5, 9, 9);
    const len = Math.hypot(t.cb, t.cr) || 1;
    const lx = tx + (t.cb / len) * 12;
    const ly = ty - (t.cr / len) * 12;
    ctx.fillStyle = '#c1c6d5';
    ctx.fillText(t.label, lx, ly);
  }

  if (!stats || !stats.peakVector || !stats.vectorSize) return;

  const size = stats.vectorSize;
  const gain = normalizeTraceBrightness(trace);
  const norm = Math.max(1, Math.log1p(stats.peakVector));
  const data = stats.vector;
  const maxRadiusSq = 0.37;

  const traceBuf = typeof ctx.drawImage === 'function' ? getTraceImageBuffer(size, size) : null;
  if (traceBuf) {
    const out = traceBuf.data;
    for (let vy = 0; vy < size; vy += 1) {
      const rowBase = vy * size;
      const cr = 0.5 - vy / (size - 1);
      for (let vx = 0; vx < size; vx += 1) {
        const count = data[rowBase + vx];
        if (count === 0) continue;
        const cb = vx / (size - 1) - 0.5;
        if (cb * cb + cr * cr > maxRadiusSq) continue;
        const intensity = Math.min(1, (Math.log1p(count) / norm) * gain);
        const alpha = Math.min(242, Math.round((0.16 + intensity * 0.80) * 255));
        const idx = (rowBase + vx) * 4;
        out[idx] = Math.round(clamp(160 + cr * 190, 90, 255));
        out[idx + 1] = Math.round(clamp(178 - cr * 50 - cb * 40, 110, 240));
        out[idx + 2] = Math.round(clamp(175 + cb * 180, 100, 255));
        out[idx + 3] = alpha;
      }
    }
    traceBuf.ctx.putImageData(traceBuf.imageData, 0, 0);
    ctx.drawImage(traceBuf.canvas, 0, 0, size, size, cx - radius, cy - radius, radius * 2, radius * 2);
    return;
  }

  const cellSize = Math.max(1.5, (radius * 2) / size);
  for (let vy = 0; vy < size; vy += 1) {
    const rowBase = vy * size;
    const cr = 0.5 - vy / (size - 1);
    const py = cy - cr * 2 * radius;
    for (let vx = 0; vx < size; vx += 1) {
      const count = data[rowBase + vx];
      if (count === 0) continue;
      const cb = vx / (size - 1) - 0.5;
      if (cb * cb + cr * cr > maxRadiusSq) continue;
      const px = cx + cb * 2 * radius;
      const intensity = Math.min(1, (Math.log1p(count) / norm) * gain);
      const alpha = Math.min(0.95, 0.16 + intensity * 0.80);
      // Tint points softly by chroma quadrant (warm Cr+ amber vs cool Cb+ cyan-blue)
      const rTint = Math.round(clamp(160 + cr * 190, 90, 255));
      const gTint = Math.round(clamp(178 - cr * 50 - cb * 40, 110, 240));
      const bTint = Math.round(clamp(175 + cb * 180, 100, 255));
      ctx.fillStyle = `rgba(${rTint}, ${gTint}, ${bTint}, ${alpha.toFixed(3)})`;
      ctx.fillRect(px - cellSize * 0.5, py - cellSize * 0.5, cellSize, cellSize);
    }
  }
}

// ============================================================================
// Storage & CSS
// ============================================================================

function storageKey(namespace, field) {
  return `h3c.scopes.${namespace || 'default'}.${field}`;
}

function readStorage(key, fallback) {
  try {
    const val = globalThis.localStorage?.getItem?.(key);
    return val == null ? fallback : val;
  } catch {
    return fallback;
  }
}

function writeStorage(key, value) {
  try {
    globalThis.localStorage?.setItem?.(key, String(value));
  } catch {
    // Ignore storage quota or private-mode restrictions.
  }
}

const CSS = `
.h3csc-drawer {
  flex: 0 0 auto;
  display: flex;
  flex-direction: column;
  height: 248px;
  min-height: min(180px, 45%);
  max-height: 45%;
  background: var(--h3c-surface-recessed, #12151b);
  border-top: 1px solid var(--h3c-border, #2c313c);
  color: var(--h3c-text, #dfe3ea);
  font: 11px/1.3 system-ui, sans-serif;
  user-select: none;
  z-index: 5;
}
.h3csc-drawer[data-mode="quad"] {
  height: 304px;
}
.h3csc-drawer[hidden] {
  display: none !important;
}
.h3csc-drawer * {
  box-sizing: border-box;
}
.h3csc-header {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding: 5px 10px;
  background: var(--h3c-surface-low, #181c23);
  border-bottom: 1px solid var(--h3c-border, #2c313c);
}
.h3csc-header-left,
.h3csc-header-right {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
  max-width: 100%;
}
.h3csc-tabs,
.h3csc-sources {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 2px;
  padding: 2px;
  max-width: 100%;
  border-radius: var(--h3c-control-radius, 6px);
  background: var(--h3c-surface-recessed, #12151b);
  border: 1px solid var(--h3c-border, #2c313c);
}
.h3csc-tab,
.h3csc-source-btn {
  min-width: var(--h3c-target-min, 24px);
  min-height: var(--h3c-target-min, 24px);
  padding: 2px 8px;
  border: 1px solid transparent;
  border-radius: 4px;
  background: transparent;
  color: var(--h3c-text-muted, #9ca5b5);
  font: 500 11px/1.2 system-ui, sans-serif;
  cursor: pointer;
  white-space: nowrap;
}
.h3csc-tab:hover:not(:disabled),
.h3csc-source-btn:hover:not(:disabled) {
  color: var(--h3c-text-strong, #f0f3f8);
  background: var(--h3c-surface-hover, #252a33);
}
.h3csc-tab[aria-selected="true"],
.h3csc-source-btn[aria-pressed="true"] {
  background: var(--h3b-accent, #3d6bb8);
  border-color: var(--h3b-accent-line, #5283d6);
  color: var(--h3c-text-on-accent, #ffffff);
  font-weight: 600;
}
.h3csc-tab:focus-visible,
.h3csc-source-btn:focus-visible,
.h3csc-trace-slider:focus-visible {
  outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color, #8fbcff);
  outline-offset: var(--h3c-focus-offset, 1px);
}
.h3csc-trace-wrap {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.h3csc-trace-label {
  font-size: 10px;
  font-weight: 600;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--h3c-text-muted, #9ca5b5);
}
.h3csc-trace-slider {
  width: 86px;
  min-height: var(--h3c-target-min, 24px);
  margin: 0;
  accent-color: var(--h3b-accent);
  cursor: pointer;
}
.h3csc-divider {
  width: 1px;
  height: 14px;
  background: var(--h3c-border-strong, #414754);
}
.h3csc-clip-readouts {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  font: 500 11px/1.2 ui-monospace, SFMono-Regular, Menlo, monospace;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.h3csc-clip-item {
  color: var(--h3c-text-muted, #9ca5b5);
}
.h3csc-clip-val {
  color: var(--h3c-text-strong, #f0f3f8);
  margin-left: 3px;
}
.h3csc-clip-val.is-warn {
  color: var(--h3c-warning-accent, #ffb95f);
}
.h3csc-notice {
  flex: 0 0 auto;
  padding: 6px 10px;
  background: var(--h3c-warning-surface, #3b2d15);
  border-bottom: 1px solid var(--h3c-warning-border, #b58632);
  color: var(--h3c-warning-text, #f5cf82);
  font-size: 11px;
}
.h3csc-body {
  flex: 1 1 auto;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  background: var(--h3c-media-backdrop, #0b0e14);
}
.h3csc-body[data-layout="quad"] {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  grid-template-rows: repeat(2, minmax(0, 1fr));
}
.h3csc-body[data-layout="compare"] {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}
.h3csc-body[data-layout="compare-quad"] {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}
.h3csc-pane {
  position: relative;
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  padding: 6px 8px;
  border-right: 1px solid var(--h3c-border-subtle, #262b36);
  border-bottom: 1px solid var(--h3c-border-subtle, #262b36);
}
.h3csc-pane-head {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 3px;
  padding: 0 2px;
}
.h3csc-pane-title {
  font-size: 10px;
  font-weight: 600;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--h3c-text-muted, #9ca5b5);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.h3csc-pane-meta {
  font: 500 10px/1.2 ui-monospace, SFMono-Regular, Menlo, monospace;
  font-variant-numeric: tabular-nums;
  color: var(--h3c-text-subtle, #8e98ab);
  white-space: nowrap;
}
.h3csc-canvas-wrap {
  position: relative;
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
}
.h3csc-canvas {
  display: block;
  width: 100%;
  height: 100%;
}
.h3csc-compare-col {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  border-right: 1px solid var(--h3c-border, #2c313c);
}
.h3csc-compare-col:last-child {
  border-right: none;
}
.h3csc-compare-col-head {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 3px 8px;
  background: var(--h3c-surface-recessed, #12151b);
  border-bottom: 1px solid var(--h3c-border-subtle, #262b36);
  font-size: 10px;
  font-weight: 600;
  color: var(--h3c-text, #dfe3ea);
}
.h3csc-compare-col-head[data-slot="a"] {
  color: var(--h3c-accent-text, #e3edff);
}
.h3csc-compare-col-head[data-slot="b"] {
  color: var(--h3c-success-text, #9de2be);
}
.h3csc-compare-quad-grid {
  flex: 1 1 auto;
  min-height: 0;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  grid-template-rows: repeat(2, minmax(0, 1fr));
}
@media (pointer: coarse) {
  .h3csc-tab,
  .h3csc-source-btn {
    min-height: 36px;
    padding: 4px 10px;
  }
}
@media (max-width: 600px) {
  .h3csc-header {
    padding: 4px 8px;
    gap: 6px;
  }
  .h3csc-header-left,
  .h3csc-header-right {
    gap: 6px;
  }
  .h3csc-tab,
  .h3csc-source-btn {
    padding: 4px 8px;
  }
}
@media (forced-colors: active) {
  .h3csc-drawer {
    border-top: 1px solid var(--h3c-forced-border, ButtonBorder);
  }
  .h3csc-tab[aria-selected="true"],
  .h3csc-source-btn[aria-pressed="true"] {
    background: var(--h3c-forced-active-bg, Highlight);
    color: var(--h3c-forced-active-text, HighlightText);
    border-color: var(--h3c-state-active-border, Highlight);
  }
  .h3csc-pane {
    border-color: var(--h3c-forced-border, ButtonBorder);
  }
}
`;

function ensureScopeStyle() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head || document.getElementById(SCOPE_STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = SCOPE_STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function el(tag, className = '', text = '') {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

// ============================================================================
// Docked Multi-Scope Drawer Controller
// ============================================================================

export class VideoScopesDrawer {
  constructor({
    storageNamespace = 'sequence',
    compareMode = false,
    getSources = () => [],
    isPlaying = () => false,
    onToggle = null,
    onModeChange = null,
    onSourceChange = null,
  } = {}) {
    ensureScopeStyle();
    this._uid = ++nextDrawerUid;
    this._storageNamespace = String(storageNamespace || 'sequence');
    this._compareMode = Boolean(compareMode);
    this._getSources = typeof getSources === 'function' ? getSources : () => [];
    this._isPlaying = typeof isPlaying === 'function' ? isPlaying : () => false;
    this._onToggle = typeof onToggle === 'function' ? onToggle : null;
    this._onModeChange = typeof onModeChange === 'function' ? onModeChange : null;
    this._onSourceChange = typeof onSourceChange === 'function' ? onSourceChange : null;

    this._destroyed = false;
    this._open = readStorage(storageKey(this._storageNamespace, 'visible'), 'false') === 'true';
    this._mode = normalizeScopeMode(readStorage(storageKey(this._storageNamespace, 'mode'), 'parade'));
    this._trace = normalizeTraceBrightness(readStorage(storageKey(this._storageNamespace, 'trace'), String(SCOPE_TRACE_DEFAULT)));
    this._compareSource = normalizeCompareScopeSource(
      readStorage(storageKey(this._storageNamespace, 'compareSource'), 'both'),
    );

    this._workerClient = null;
    this._sampleCanvas = null;
    this._sampleCtx = null;
    this._lastSampleMs = -Infinity;
    this._rafId = null;
    this._rvfcHandle = null;
    this._resizeObserver = null;
    this._listeners = [];
    this._latestEntries = [];
    this._taintError = '';
    this._sampleCount = 0;
    this._sampleSeq = 0;
    this._samplingInFlight = false;
    this._pendingSamplePromise = null;
    this._resamplingNeeded = false;
    this._resampleWaiters = [];

    // Build DOM
    this.id = `h3c-scopes-drawer-${this._uid}`;
    this.root = el('section', 'h3csc-drawer');
    this.root.id = this.id;
    this.root.dataset.mode = this._mode;
    this.root.setAttribute('aria-label', 'Live video scopes');
    this.root.hidden = !this._open;

    this.header = el('div', 'h3csc-header');
    const headerLeft = el('div', 'h3csc-header-left');
    const headerRight = el('div', 'h3csc-header-right');

    // Mode tablist
    this.tablist = el('div', 'h3csc-tabs');
    this.modeButtons = new Map();
    const tabEntries = SCOPE_MODES.map((mode) => {
      const btn = el('button', 'h3csc-tab', SCOPE_MODE_LABELS[mode]);
      btn.type = 'button';
      btn.dataset.scopeMode = mode;
      this.tablist.append(btn);
      this.modeButtons.set(mode, btn);
      return { key: mode, tab: btn };
    });
    headerLeft.append(this.tablist);

    // Optional Compare source selector (A + B / Take A / Take B)
    this.sourceGroup = null;
    this.sourceButtons = new Map();
    if (this._compareMode) {
      this.sourceGroup = el('div', 'h3csc-sources');
      this.sourceGroup.setAttribute('role', 'group');
      this.sourceGroup.setAttribute('aria-label', 'Scope source');
      for (const src of COMPARE_SCOPE_SOURCES) {
        const btn = el('button', 'h3csc-source-btn', COMPARE_SCOPE_SOURCE_LABELS[src]);
        btn.type = 'button';
        btn.dataset.scopeSource = src;
        btn.setAttribute('aria-pressed', String(src === this._compareSource));
        const onClick = () => this.setCompareSource(src);
        btn.addEventListener('click', onClick);
        this._listeners.push([btn, 'click', onClick]);
        this.sourceGroup.append(btn);
        this.sourceButtons.set(src, btn);
      }
      headerLeft.append(this.sourceGroup);
    }

    // Trace brightness slider
    const traceWrap = el('label', 'h3csc-trace-wrap');
    const traceLabel = el('span', 'h3csc-trace-label', 'Trace');
    this.traceSlider = el('input', 'h3csc-trace-slider');
    this.traceSlider.type = 'range';
    this.traceSlider.min = String(SCOPE_TRACE_MIN);
    this.traceSlider.max = String(SCOPE_TRACE_MAX);
    this.traceSlider.step = '0.05';
    this.traceSlider.value = String(this._trace);
    this.traceSlider.setAttribute('aria-label', 'Scope trace brightness');
    const onTraceInput = () => {
      this.setTrace(Number(this.traceSlider.value));
    };
    this.traceSlider.addEventListener('input', onTraceInput);
    this._listeners.push([this.traceSlider, 'input', onTraceInput]);
    traceWrap.append(traceLabel, this.traceSlider);

    const divider = el('span', 'h3csc-divider');
    divider.setAttribute('aria-hidden', 'true');

    // Clipping readouts
    this.clipReadouts = el('div', 'h3csc-clip-readouts');
    const hiWrap = el('span', 'h3csc-clip-item', 'Clip Hi');
    this.clipHighEl = el('span', 'h3csc-clip-val', '0.0%');
    hiWrap.append(this.clipHighEl);
    const loWrap = el('span', 'h3csc-clip-item', 'Clip Lo');
    this.clipLowEl = el('span', 'h3csc-clip-val', '0.0%');
    loWrap.append(this.clipLowEl);
    this.clipReadouts.append(hiWrap, loWrap);

    headerRight.append(traceWrap, divider, this.clipReadouts);
    this.header.append(headerLeft, headerRight);

    this.noticeEl = el('div', 'h3csc-notice');
    this.noticeEl.setAttribute('role', 'status');
    this.noticeEl.hidden = true;

    this.body = el('div', 'h3csc-body');

    this.root.append(this.header, this.noticeEl, this.body);

    this._tabController = bindTablist({
      container: this.tablist,
      tabs: tabEntries,
      panel: this.body,
      activeKey: this._mode,
      prefix: `h3c-scopes-${this._uid}`,
      label: 'Video scope mode',
      onSelect: (key) => this.setMode(key),
    });

    this._rebuildCanvases([]);
    if (this._open) {
      this._ensureResizeObserver();
      this._startOrStopLoop();
    }
  }

  _ensureResizeObserver() {
    if (this._destroyed || this._resizeObserver || typeof ResizeObserver !== 'function') return;
    this._resizeObserver = new ResizeObserver(() => {
      if (!this._destroyed && this._open) this._redrawLatest();
    });
    this._resizeObserver.observe(this.body);
  }

  _disconnectResizeObserver() {
    if (!this._resizeObserver) return;
    try { this._resizeObserver.disconnect(); } catch {}
    this._resizeObserver = null;
  }

  get open() { return this._open; }
  get mode() { return this._mode; }
  get trace() { return this._trace; }
  get compareSource() { return this._compareSource; }
  get sampleCount() { return this._sampleCount; }
  get taintError() { return this._taintError; }

  setOpen(open, { emit = true } = {}) {
    if (this._destroyed) return;
    const next = Boolean(open);
    if (next === this._open) return;
    this._open = next;
    this.root.hidden = !next;
    writeStorage(storageKey(this._storageNamespace, 'visible'), String(next));
    if (next) {
      this._ensureResizeObserver();
      this.sampleNow();
      this._startOrStopLoop();
    } else {
      this._stopLoop();
      this._disconnectResizeObserver();
      this._sampleSeq += 1;
      this._resamplingNeeded = false;
      this._pendingSamplePromise = null;
      this._resolveResampleWaiters(false);
    }
    if (emit) this._onToggle?.(next);
  }

  toggle() {
    this.setOpen(!this._open);
    return this._open;
  }

  setMode(mode) {
    if (this._destroyed) return;
    const next = normalizeScopeMode(mode);
    if (next === this._mode) return;
    this._mode = next;
    this.root.dataset.mode = next;
    writeStorage(storageKey(this._storageNamespace, 'mode'), next);
    this._tabController?.sync(next);
    this._rebuildCanvases(this._latestEntries);
    this._redrawLatest();
    this._onModeChange?.(next);
  }

  setCompareSource(source) {
    if (this._destroyed || !this._compareMode) return;
    const next = normalizeCompareScopeSource(source);
    if (next === this._compareSource) return;
    this._compareSource = next;
    writeStorage(storageKey(this._storageNamespace, 'compareSource'), next);
    for (const [key, btn] of this.sourceButtons.entries()) {
      btn.setAttribute('aria-pressed', String(key === next));
    }
    if (this._open) {
      this.sampleNow();
      this._startOrStopLoop();
    }
    this._onSourceChange?.(next);
  }

  setTrace(value) {
    if (this._destroyed) return;
    const next = normalizeTraceBrightness(value);
    this._trace = next;
    if (this.traceSlider) this.traceSlider.value = String(next);
    writeStorage(storageKey(this._storageNamespace, 'trace'), String(next));
    this._redrawLatest();
  }

  notifyPlaybackState(playing) {
    if (this._destroyed) return;
    if (!this._open) {
      this._stopLoop();
      return;
    }
    if (playing) {
      this._startOrStopLoop();
    } else {
      this._stopLoop();
    }
  }

  _resolveResampleWaiters(value) {
    if (!this._resampleWaiters.length) return;
    const waiters = this._resampleWaiters;
    this._resampleWaiters = [];
    for (const resolve of waiters) resolve(value);
  }

  clear() {
    this._sampleSeq += 1;
    this._resamplingNeeded = false;
    this._pendingSamplePromise = null;
    this._resolveResampleWaiters(false);
    this._latestEntries = [];
    this._setTaintError('');
    this._updateClipReadout(null);
    this._rebuildCanvases([]);
  }

  _setTaintError(message) {
    const next = String(message || '');
    if (this._taintError === next) return;
    this._taintError = next;
    this.noticeEl.hidden = !next;
    setText(this.noticeEl, next);
  }

  _ensureSampleCanvas() {
    if (this._sampleCanvas) return this._sampleCtx;
    if (typeof document === 'undefined') return null;
    this._sampleCanvas = document.createElement('canvas');
    this._sampleCtx = typeof this._sampleCanvas.getContext === 'function'
      ? this._sampleCanvas.getContext('2d', { willReadFrequently: true })
      : null;
    return this._sampleCtx;
  }

  _ensureWorkerClient() {
    if (!this._workerClient && !this._destroyed) {
      this._workerClient = new ScopeWorkerClient();
    }
    return this._workerClient;
  }

  _captureSourcePixels(source) {
    const video = source?.video;
    if (!video) return { ok: false, reason: 'no_video' };
    const vw = Number(video.videoWidth) || Number(video.width) || 0;
    const vh = Number(video.videoHeight) || Number(video.height) || 0;
    const ready = video.readyState == null ? 2 : Number(video.readyState);
    if (vw <= 0 || vh <= 0 || ready < 2) {
      return { ok: false, reason: 'not_ready' };
    }
    const ctx = this._ensureSampleCanvas();
    if (!ctx) return { ok: false, reason: 'no_canvas' };
    const { width, height } = computeSampleDimensions(vw, vh);
    if (width <= 0 || height <= 0) return { ok: false, reason: 'empty' };

    if (this._sampleCanvas.width !== width) this._sampleCanvas.width = width;
    if (this._sampleCanvas.height !== height) this._sampleCanvas.height = height;
    try {
      ctx.drawImage(video, 0, 0, width, height);
      const imageData = ctx.getImageData(0, 0, width, height);
      return { ok: true, rgba: imageData.data, width, height };
    } catch (err) {
      const name = err?.name || '';
      const msg = String(err?.message || '');
      if (name === 'SecurityError' || /tainted|cross-origin|insecure/i.test(msg)) {
        if (this._sampleCanvas) {
          this._sampleCanvas.width = 0;
          this._sampleCanvas.height = 0;
          this._sampleCanvas = null;
          this._sampleCtx = null;
        }
        return {
          ok: false,
          reason: 'tainted',
          message: 'Scopes unavailable: video frame is cross-origin tainted and cannot be read.',
        };
      }
      return { ok: false, reason: 'capture_error' };
    }
  }

  /**
   * Immediately capture and render a single frame (used on seek, pause, frame step, take switch, or open).
   * Rapid bursts within the same tick or while a worker job is in-flight are coalesced into a single capture.
   * Strictly no-op when the drawer is closed or destroyed.
   */
  sampleNow() {
    if (this._destroyed || !this._open) return Promise.resolve(false);
    if (this._samplingInFlight) {
      this._resamplingNeeded = true;
      return new Promise((resolve) => {
        this._resampleWaiters.push(resolve);
      });
    }
    if (!this._pendingSamplePromise) {
      const queuedSeq = this._sampleSeq;
      this._pendingSamplePromise = Promise.resolve().then(() => {
        this._pendingSamplePromise = null;
        if (this._destroyed || !this._open || queuedSeq !== this._sampleSeq) return false;
        return this._sampleFrame({ force: true });
      });
    }
    return this._pendingSamplePromise;
  }

  async _sampleFrame({ force = false } = {}) {
    if (this._destroyed || !this._open) return false;
    const now = typeof performance !== 'undefined' && typeof performance.now === 'function'
      ? performance.now()
      : Date.now();
    if (!force && (now - this._lastSampleMs) < SCOPE_MIN_INTERVAL_MS) {
      return false;
    }

    const client = this._ensureWorkerClient();
    if (!force && (this._samplingInFlight || client?.isBusy)) return false;

    const rawSources = this._getSources(this._compareSource) ?? [];
    const sources = Array.isArray(rawSources) ? rawSources.filter((s) => s && s.video) : [];
    this._lastSampleMs = now;
    const seq = ++this._sampleSeq;

    if (!sources.length) {
      this._latestEntries = [];
      this._setTaintError('');
      this._updateClipReadout(null);
      this._rebuildCanvases([]);
      return false;
    }

    this._samplingInFlight = true;
    try {
      const results = [];
      let taintMsg = '';
      for (const src of sources) {
        const captured = this._captureSourcePixels(src);
        if (captured.reason === 'tainted') {
          taintMsg = captured.message;
          continue;
        }
        if (!captured.ok) {
          results.push({ id: src.id || 'main', slot: src.slot || '', label: src.label || '', stats: null });
          continue;
        }
        this._sampleCount += 1;
        const stats = await client.compute(captured.rgba, captured.width, captured.height);
        if (this._destroyed || !this._open || seq !== this._sampleSeq) return false;
        results.push({ id: src.id || 'main', slot: src.slot || '', label: src.label || '', stats });
      }

      if (seq !== this._sampleSeq) return false;
      this._setTaintError(taintMsg);
      this._latestEntries = results;
      this._rebuildCanvases(results);
      this._redrawLatest();
      return results.length > 0;
    } finally {
      this._samplingInFlight = false;
      if (this._resamplingNeeded && !this._destroyed && this._open) {
        this._resamplingNeeded = false;
        const waiters = this._resampleWaiters;
        this._resampleWaiters = [];
        this._sampleFrame({ force: true }).then((ok) => {
          for (const resolve of waiters) resolve(ok);
        });
      } else if (this._resampleWaiters.length) {
        this._resolveResampleWaiters(false);
      }
    }
  }

  _startOrStopLoop() {
    if (this._destroyed || !this._open || !this._isPlaying()) {
      this._stopLoop();
      return;
    }

    const rawSources = this._getSources(this._compareSource) ?? [];
    const sources = Array.isArray(rawSources) ? rawSources.filter((s) => s && s.video) : [];
    const primaryVideo = sources.find((s) => !s.video.paused)?.video ?? sources[0]?.video ?? null;
    const canUseRvfc = Boolean(
      primaryVideo
      && !primaryVideo.paused
      && typeof primaryVideo.requestVideoFrameCallback === 'function',
    );

    if (canUseRvfc) {
      if (this._rvfcHandle?.video === primaryVideo) return;
      this._stopLoop();
      const onVideoFrame = () => {
        this._rvfcHandle = null;
        if (this._destroyed || !this._open || !this._isPlaying()) return;
        void this._sampleFrame({ force: false });
        this._startOrStopLoop();
      };
      const id = primaryVideo.requestVideoFrameCallback(onVideoFrame);
      this._rvfcHandle = { video: primaryVideo, id };
      return;
    }

    if (this._rvfcHandle) this._stopLoop();
    if (this._rafId != null) return;
    if (typeof globalThis.requestAnimationFrame === 'function') {
      const onRaf = () => {
        this._rafId = null;
        if (this._destroyed || !this._open || !this._isPlaying()) return;
        void this._sampleFrame({ force: false });
        this._startOrStopLoop();
      };
      this._rafId = globalThis.requestAnimationFrame(onRaf);
    }
  }

  _stopLoop() {
    if (this._rvfcHandle) {
      try {
        this._rvfcHandle.video?.cancelVideoFrameCallback?.(this._rvfcHandle.id);
      } catch {}
      this._rvfcHandle = null;
    }
    if (this._rafId != null && typeof globalThis.cancelAnimationFrame === 'function') {
      globalThis.cancelAnimationFrame(this._rafId);
      this._rafId = null;
    }
  }

  _updateClipReadout(entries) {
    if (!entries || !entries.length) {
      setText(this.clipHighEl, '0.0%');
      setText(this.clipLowEl, '0.0%');
      this.clipHighEl.classList.remove('is-warn');
      this.clipLowEl.classList.remove('is-warn');
      return;
    }
    const valid = entries.filter((e) => e.stats);
    if (!valid.length) {
      setText(this.clipHighEl, '0.0%');
      setText(this.clipLowEl, '0.0%');
      this.clipHighEl.classList.remove('is-warn');
      this.clipLowEl.classList.remove('is-warn');
      return;
    }
    const hiPct = Math.max(...valid.map((e) => e.stats.clipHighPct || 0));
    const loPct = Math.max(...valid.map((e) => e.stats.clipLowPct || 0));
    setText(this.clipHighEl, `${hiPct.toFixed(1)}%`);
    setText(this.clipLowEl, `${loPct.toFixed(1)}%`);
    this.clipHighEl.classList.toggle('is-warn', hiPct >= 0.1);
    this.clipLowEl.classList.toggle('is-warn', loPct >= 0.5);
  }

  _scopeMeta(scopeKey) {
    if (scopeKey === 'waveform') return { title: 'LUMA WAVEFORM', meta: 'IRE 0–100' };
    if (scopeKey === 'parade') return { title: 'RGB PARADE', meta: 'IRE 0–100' };
    if (scopeKey === 'histogram') return { title: 'HISTOGRAM', meta: 'RGB + Y' };
    return { title: 'VECTORSCOPE', meta: 'Rec. 709' };
  }

  _createScopePane(scopeKey, titlePrefix = '') {
    const { title, meta } = this._scopeMeta(scopeKey);
    const pane = el('div', 'h3csc-pane');
    pane.dataset.scopePlot = scopeKey;
    const head = el('div', 'h3csc-pane-head');
    const titleEl = el('span', 'h3csc-pane-title', titlePrefix ? `${titlePrefix} · ${title}` : title);
    const metaEl = el('span', 'h3csc-pane-meta', meta);
    head.append(titleEl, metaEl);
    const wrap = el('div', 'h3csc-canvas-wrap');
    const canvas = el('canvas', 'h3csc-canvas');
    canvas.dataset.scopeKind = scopeKey;
    wrap.append(canvas);
    pane.append(head, wrap);
    return { pane, canvas, scopeKey, titleEl, metaEl };
  }

  _rebuildCanvases(entries) {
    const isPaired = entries.length >= 2;
    const layoutKey = isPaired
      ? (this._mode === 'quad' ? 'compare-quad' : 'compare')
      : (this._mode === 'quad' ? 'quad' : 'single');
    const signature = `${layoutKey}|${this._mode}|${entries.map((e) => `${e.id}:${e.slot}`).join(',')}`;
    if (this._canvasSignature === signature && this._plotSlots) {
      // Update dynamic labels if needed
      for (const slot of this._plotSlots) {
        const entry = entries[slot.entryIndex];
        if (slot.colLabelEl && entry) setText(slot.colLabelEl, entry.label || '');
        if (slot.titleEl) {
          const { title } = this._scopeMeta(slot.scopeKey);
          const prefix = entry?.label || '';
          setText(slot.titleEl, prefix ? `${prefix} · ${title}` : title);
        }
        if (slot.colClipEl && entry?.stats) {
          setText(slot.colClipEl, `Hi ${entry.stats.clipHighPct.toFixed(1)}% · Lo ${entry.stats.clipLowPct.toFixed(1)}%`);
        }
      }
      return;
    }
    this._canvasSignature = signature;
    this._plotSlots = [];
    this.body.dataset.layout = layoutKey;

    const nodes = [];
    const quadOrder = ['waveform', 'parade', 'histogram', 'vectorscope'];

    if (isPaired) {
      for (let i = 0; i < 2; i += 1) {
        const entry = entries[i];
        const col = el('div', 'h3csc-compare-col');
        const colHead = el('div', 'h3csc-compare-col-head');
        if (entry.slot) colHead.dataset.slot = entry.slot;
        const colLabelEl = el('span', '', entry.label || (i === 0 ? 'Take A' : 'Take B'));
        const colClipEl = el('span', 'h3csc-pane-meta', 'Hi 0.0% · Lo 0.0%');
        colHead.append(colLabelEl, colClipEl);
        col.append(colHead);

        if (this._mode === 'quad') {
          const grid = el('div', 'h3csc-compare-quad-grid');
          for (const key of quadOrder) {
            const p = this._createScopePane(key);
            grid.append(p.pane);
            this._plotSlots.push({ entryIndex: i, scopeKey: key, canvas: p.canvas, colLabelEl, colClipEl });
          }
          col.append(grid);
        } else {
          const p = this._createScopePane(this._mode);
          col.append(p.pane);
          this._plotSlots.push({ entryIndex: i, scopeKey: this._mode, canvas: p.canvas, colLabelEl, colClipEl });
        }
        nodes.push(col);
      }
    } else {
      const prefix = entries[0]?.label || '';
      if (this._mode === 'quad') {
        for (const key of quadOrder) {
          const p = this._createScopePane(key, prefix);
          nodes.push(p.pane);
          this._plotSlots.push({ entryIndex: 0, scopeKey: key, canvas: p.canvas, titleEl: p.titleEl });
        }
      } else {
        const p = this._createScopePane(this._mode, prefix);
        nodes.push(p.pane);
        this._plotSlots.push({ entryIndex: 0, scopeKey: this._mode, canvas: p.canvas, titleEl: p.titleEl });
      }
    }
    this.body.replaceChildren(...nodes);
  }

  _redrawLatest() {
    if (this._destroyed || !this._open) return;
    this._updateClipReadout(this._latestEntries);
    const opts = { trace: this._trace };
    for (const slot of this._plotSlots ?? []) {
      const entry = this._latestEntries[slot.entryIndex] ?? null;
      const stats = entry?.stats ?? null;
      if (slot.colClipEl) {
        setText(
          slot.colClipEl,
          stats
            ? `Hi ${stats.clipHighPct.toFixed(1)}% · Lo ${stats.clipLowPct.toFixed(1)}%`
            : 'Hi 0.0% · Lo 0.0%',
        );
      }
      if (slot.scopeKey === 'waveform') renderWaveform(slot.canvas, stats, opts);
      else if (slot.scopeKey === 'parade') renderParade(slot.canvas, stats, opts);
      else if (slot.scopeKey === 'histogram') renderHistogram(slot.canvas, stats, opts);
      else if (slot.scopeKey === 'vectorscope') renderVectorscope(slot.canvas, stats, opts);
    }
  }

  destroy() {
    if (this._destroyed) return;
    this._destroyed = true;
    this._sampleSeq += 1;
    this._resamplingNeeded = false;
    this._pendingSamplePromise = null;
    this._resolveResampleWaiters(false);
    this._stopLoop();
    if (this._resizeObserver) {
      try { this._resizeObserver.disconnect(); } catch {}
      this._resizeObserver = null;
    }
    if (this._tabController) {
      try { this._tabController.destroy?.(); } catch {}
      this._tabController = null;
    }
    for (const [node, type, fn] of this._listeners) {
      node?.removeEventListener?.(type, fn);
    }
    this._listeners = [];
    if (this._workerClient) {
      this._workerClient.destroy();
      this._workerClient = null;
    }
    if (this._sampleCanvas) {
      this._sampleCanvas.width = 0;
      this._sampleCanvas.height = 0;
      this._sampleCanvas = null;
      this._sampleCtx = null;
    }
    this._latestEntries = [];
    this._plotSlots = null;
    this.root.remove?.();
  }
}
