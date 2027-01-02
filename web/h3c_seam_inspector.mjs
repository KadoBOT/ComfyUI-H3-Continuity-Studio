// Client-side Seam A/B Frame Inspector: pure RGBA continuity metrics, 4 comparison modes
// (Split-Wipe, 50/50 Onion-Skin, Pixel-Diff Heatmap, Side-by-Side), boundary frame resolution
// across clips, bridges, and multi-track overlap switches, and quick seam loop / bridge actions.
import { ensureThemeStyle } from './h3c_theme.mjs?v=51de5e61ad5a';
import { openAccessibleModalDialog } from './h3c_focus_trap.mjs?v=b350e23a78be';
import * as model from './h3c_timeline_model.mjs?v=8c63eb7e0297';
import * as tracks from './h3c_tracks.mjs?v=b260649e5924';
import { exportedVideo, joinRegion, videoClock, videoSeconds } from './h3c_partial_video.mjs?v=5443fe82f2be';
import { decorateIcon, icon } from './h3c_icons.mjs?v=614983894ecd';
import { SEAM_METRIC_COPY } from './h3c_copy.mjs?v=57ebc74834cd';

const STYLE_ID = 'h3csi-style';

export const SEAM_VIEW_MODES = [
  { id: 'split', label: 'Split-Wipe', key: '1', title: 'Draggable A/B split curtain across aligned boundary frames (1)' },
  { id: 'onion', label: '50/50 Onion-Skin', key: '2', title: 'Adjustable opacity overlay to spot subject teleportation & framing jumps (2)' },
  { id: 'diff', label: 'Pixel-Diff Heatmap', key: '3', title: 'Amplified RGB/luma delta highlighting exact regions that popped or shifted (3)' },
  { id: 'side_by_side', label: 'Side-by-Side', key: '4', title: 'Full 2-up outgoing A vs incoming B comparison (4)' },
];

export const SEAM_PAIR_OPTIONS = [
  { id: 'clip_to_clip', label: 'Raw Cut (A → B)', title: 'Compare outgoing Clip A directly against incoming Clip B' },
  { id: 'bridge_in', label: 'Bridge In (A → Bridge)', title: 'Compare outgoing Clip A against the rendered bridge’s opening frame' },
  { id: 'bridge_out', label: 'Bridge Out (Bridge → B)', title: 'Compare the rendered bridge’s closing frame against incoming Clip B' },
];

const JOIN_DISPLAY = {
  continue: 'Continue',
  transition: 'Transition',
  cut: 'Cut',
  new_scene: 'New scene',
  overlap: 'Overlap switch',
};

const CSS = `
.h3csi-dialog:not([open]) { display: none !important; }
.h3csi-dialog[open] {
  position: fixed; inset: 0; margin: auto; padding: 0;
  width: min(1040px, calc(100vw - 24px)); max-width: calc(100vw - 24px);
  max-height: min(92dvh, 880px);
  background: var(--h3c-surface); color: var(--h3c-text);
  border: 1px solid var(--h3c-border-strong); border-radius: var(--h3c-dialog-radius);
  box-shadow: var(--h3c-dialog-shadow);
  font: 13px/1.45 system-ui, -apple-system, sans-serif;
  display: flex; flex-direction: column; overflow: hidden;
}
.h3csi-dialog::backdrop { background: var(--h3c-backdrop); backdrop-filter: var(--h3c-backdrop-blur); }
.h3csi-dialog [hidden] { display: none !important; }
.h3csi-dialog * { box-sizing: border-box; }
.h3csi-head { display: flex; flex-direction: column; gap: 8px; padding: 11px 16px; border-bottom: 1px solid var(--h3c-border);
  background: var(--h3c-surface-low); flex: none; }
.h3csi-head-top { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.h3csi-title-group { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
.h3csi-title { margin: 0; font-size: 15px; font-weight: 600; color: var(--h3c-text-strong); }
.h3csi-join-pill { font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: 999px; border: 1px solid var(--h3b-pressed-line);
  background: var(--h3c-accent-surface); color: var(--h3c-accent-text); white-space: nowrap; }
.h3csi-join-pill.new_scene { border-color: var(--h3c-warning-border); background: var(--h3c-warning-surface); color: var(--h3c-warning-text); }
.h3csi-join-pill.continue { border-color: var(--h3c-success-border); background: var(--h3c-success-surface); color: var(--h3c-success-text); }
.h3csi-nav { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-left: auto; }
.h3csi-select { height: 28px; padding: 0 8px; border-radius: var(--h3c-control-radius); border: 1px solid var(--h3c-border-control);
  background: var(--h3c-surface-recessed); color: var(--h3c-text); font: 12px/1.3 inherit; max-width: 280px; color-scheme: dark; }
.h3csi-icon-btn, .h3csi-btn { display: inline-flex; align-items: center; justify-content: center; gap: 5px;
  min-height: 28px; padding: 3px 10px; border-radius: var(--h3c-control-radius); border: 1px solid var(--h3b-line); background: var(--h3b-bg);
  color: var(--h3b-text); font: 12px/1.3 inherit; font-weight: 500; cursor: pointer; white-space: nowrap; }
.h3csi-icon-btn { padding: 3px 7px; min-width: 28px; }
.h3csi-icon-btn svg, .h3csi-btn svg { width: 14px; height: 14px; flex: 0 0 14px; }
.h3csi-icon-btn:hover:not(:disabled), .h3csi-btn:hover:not(:disabled) { border-color: var(--h3b-hover-line); background: var(--h3b-hover); color: var(--h3c-text-strong); }
.h3csi-icon-btn:disabled, .h3csi-btn:disabled { opacity: 0.42; cursor: default; }
.h3csi-btn.primary { border-color: var(--h3b-accent-line); background: var(--h3b-accent); color: var(--h3c-text-on-accent); font-weight: 600; }
.h3csi-btn.primary:hover:not(:disabled) { background: var(--h3b-accent-hover); border-color: var(--h3b-accent-hover-line); }
.h3csi-metrics { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
.h3csi-metric { display: inline-flex; align-items: baseline; gap: 6px; padding: 3px 9px; border-radius: var(--h3c-control-radius);
  border: 1px solid var(--h3c-border); background: var(--h3c-surface-recessed); font-size: 12px; font-variant-numeric: tabular-nums; }
.h3csi-metric-k { color: var(--h3c-text-muted); font-size: 11px; font-weight: 600; letter-spacing: 0.02em; }
.h3csi-metric-v { color: var(--h3c-text-strong); font-weight: 600; }
.h3csi-metric.ok { border-color: var(--h3c-success-border); background: var(--h3c-success-surface); }
.h3csi-metric.ok .h3csi-metric-v { color: var(--h3c-success-text); }
.h3csi-metric.warn { border-color: var(--h3c-warning-border); background: var(--h3c-warning-surface); }
.h3csi-metric.warn .h3csi-metric-v { color: var(--h3c-warning-text); }
.h3csi-metric.alert { border-color: var(--h3c-danger-surface-border); background: var(--h3c-danger-surface); }
.h3csi-metric.alert .h3csi-metric-v { color: var(--h3c-danger-text); }
.h3csi-metric.muted .h3csi-metric-v { color: var(--h3c-text-muted); }
.h3csi-callout { padding: 6px 10px; border-radius: var(--h3c-control-radius); border: 1px solid var(--h3c-danger-surface-border);
  background: var(--h3c-danger-surface); color: var(--h3c-danger-text); font-size: 12px; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.h3csi-callout.warn { border-color: var(--h3c-warning-border); background: var(--h3c-warning-surface); color: var(--h3c-warning-text); }
.h3csi-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 9px 16px; border-bottom: 1px solid var(--h3c-border); background: var(--h3c-bg); flex: none; }
.h3csi-modes, .h3csi-pairs { display: inline-flex; align-items: center; gap: var(--h3c-target-gap, 4px); padding: 3px; border-radius: 7px;
  background: var(--h3c-surface-recessed); border: 1px solid var(--h3c-border); flex-wrap: wrap; }
.h3csi-tab { min-height: 26px; padding: 4px 10px; border: 1px solid transparent; border-radius: 5px; background: transparent; color: var(--h3c-text-muted);
  font: 12px/1.25 inherit; font-weight: 500; cursor: pointer; white-space: nowrap; }
.h3csi-tab:hover:not(:disabled) { color: var(--h3c-text-strong); background: var(--h3c-surface-hover); }
.h3csi-tab[aria-pressed="true"] { background: var(--h3b-pressed); color: var(--h3c-accent-text); border-color: var(--h3c-state-active-border); }
.h3csi-tab:disabled { opacity: 0.4; cursor: default; }
.h3csi-controls { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.h3csi-control-field { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--h3c-text);
  font-variant-numeric: tabular-nums; }
.h3csi-range { width: 130px; min-height: var(--h3c-target-min, 24px); height: var(--h3c-target-min, 24px); accent-color: var(--h3b-accent); cursor: pointer; }
.h3csi-stage-wrap { position: relative; flex: 1 1 auto; min-height: 280px; background: var(--h3c-media-backdrop);
  display: flex; align-items: center; justify-content: center; overflow: hidden; padding: 10px 14px; user-select: none; }
.h3csi-canvas-box { position: relative; display: inline-flex; align-items: center; justify-content: center;
  max-width: 100%; max-height: 100%; border: 1px solid var(--h3c-border); border-radius: var(--h3c-control-radius); overflow: hidden; background: var(--h3c-media-bg); }
.h3csi-canvas { display: block; max-width: 100%; max-height: min(56vh, 520px); width: auto; height: auto; touch-action: none; }
.h3csi-canvas.split-vertical { cursor: ew-resize; }
.h3csi-canvas.split-horizontal { cursor: ns-resize; }
.h3csi-tag { position: absolute; z-index: 2; padding: 3px 8px; border-radius: 5px; background: var(--h3c-overlay-scrim);
  border: 1px solid var(--h3c-border-strong); color: var(--h3c-text-strong); font-size: 11px; font-weight: 600; pointer-events: none;
  max-width: 46%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3csi-tag.tag-a { top: 8px; left: 8px; }
.h3csi-tag.tag-b { top: 8px; right: 8px; }
.h3csi-tag.tag-b.horizontal-bottom { top: auto; bottom: 8px; left: 8px; right: auto; }
.h3csi-empty { display: flex; flex-direction: column; align-items: center; gap: 10px;
  padding: 28px 20px; text-align: center; color: var(--h3c-text-muted); border: 1px dashed var(--h3c-border-strong); border-radius: 8px;
  max-width: 520px; background: var(--h3c-surface-recessed); }
.h3csi-foot { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 10px 16px; border-top: 1px solid var(--h3c-border); background: var(--h3c-surface-low); flex: none; }
.h3csi-source-note { font-size: 12px; color: var(--h3c-text-muted); min-width: 0; overflow-wrap: anywhere; }
.h3csi-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-left: auto; }
.h3csi-dialog :is(button, input, select):focus-visible { outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: 2px; }
@media (max-width: 680px) {
  .h3csi-head, .h3csi-toolbar, .h3csi-foot { padding: 8px 10px; }
  .h3csi-select { max-width: 100%; }
  .h3csi-range { width: 100px; }
}
`;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function injectStyle() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || document.getElementById?.(STYLE_ID)) return;
  const style = el('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head?.append?.(style);
}

const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

// BT.709 luma matching h3_continuity/seam_checks.py (_BT709 = [0.2126, 0.7152, 0.0722]).
export function lumaBt709(r, g, b) {
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function samplePixelNearest(frame, x, y, targetW, targetH) {
  const srcX = frame.width === targetW ? x : Math.min(frame.width - 1, Math.floor((x + 0.5) * frame.width / targetW));
  const srcY = frame.height === targetH ? y : Math.min(frame.height - 1, Math.floor((y + 0.5) * frame.height / targetH));
  return (srcY * frame.width + srcX) * 4;
}

// 4-corner darkening relative to adjacent mid-edges (positive = darker corners), matching seam_checks._frame_vignette_drop.
export function computeCornerVignette(frame) {
  const width = Math.floor(Number(frame?.width) || 0);
  const height = Math.floor(Number(frame?.height) || 0);
  const data = frame?.data;
  if (!data || width <= 0 || height <= 0 || data.length < width * height * 4) return 0;

  const ph = Math.max(1, Math.floor(height / 8));
  const pw = Math.max(1, Math.floor(width / 8));
  const regionMeanLuma = (x0, y0, x1, y1) => {
    let sum = 0;
    let count = 0;
    for (let y = y0; y < y1; y += 1) {
      let rowOffset = (y * width + x0) * 4;
      for (let x = x0; x < x1; x += 1) {
        sum += lumaBt709(data[rowOffset], data[rowOffset + 1], data[rowOffset + 2]);
        count += 1;
        rowOffset += 4;
      }
    }
    return count > 0 ? sum / count : 0;
  };

  const corners = 0.25 * (
    regionMeanLuma(0, 0, pw, ph)
    + regionMeanLuma(width - pw, 0, width, ph)
    + regionMeanLuma(0, height - ph, pw, height)
    + regionMeanLuma(width - pw, height - ph, width, height)
  );

  let edges;
  if (width >= 4 && height >= 4 && height > 2 * ph && width > 2 * pw) {
    let edgeSum = 0;
    let edgeCount = 0;
    const accum = (x0, y0, x1, y1) => {
      for (let y = y0; y < y1; y += 1) {
        let off = (y * width + x0) * 4;
        for (let x = x0; x < x1; x += 1) {
          edgeSum += lumaBt709(data[off], data[off + 1], data[off + 2]);
          edgeCount += 1;
          off += 4;
        }
      }
    };
    accum(pw, 0, width - pw, ph);
    accum(pw, height - ph, width - pw, height);
    accum(0, ph, pw, height - ph);
    accum(width - pw, ph, width, height - ph);
    edges = edgeCount > 0 ? edgeSum / edgeCount : corners;
  } else {
    edges = regionMeanLuma(0, 0, width, height);
  }
  return edges - corners;
}

function medianOf(values) {
  if (!values.length) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1 ? sorted[mid] : 0.5 * (sorted[mid - 1] + sorted[mid]);
}

function describeHotspotRegion(xNorm, yNorm) {
  const v = yNorm < 0.34 ? 'upper' : yNorm > 0.66 ? 'lower' : 'center';
  const h = xNorm < 0.34 ? 'left' : xNorm > 0.66 ? 'right' : 'center';
  return v === 'center' && h === 'center' ? 'center' : `${v}-${h}`;
}

// Computes live client-side continuity metrics between outgoing frameA and incoming frameB.
export function computeSeamMetrics(frameA, frameB, {
  join = 'cut',
  popDeltaThreshold = 38,
  gridCols = 16,
  gridRows = 9,
} = {}) {
  const width = Math.floor(Number(frameA?.width) || 0);
  const height = Math.floor(Number(frameA?.height) || 0);
  const widthB = Math.floor(Number(frameB?.width) || 0);
  const heightB = Math.floor(Number(frameB?.height) || 0);
  if (!frameA?.data || !frameB?.data || width <= 0 || height <= 0 || widthB <= 0 || heightB <= 0) {
    return { ok: false, reason: 'Both boundary frames are required to compute seam metrics.' };
  }
  if (frameA.data.length < width * height * 4 || frameB.data.length < widthB * heightB * 4) {
    return { ok: false, reason: 'Frame RGBA buffer is incomplete.' };
  }

  const totalPixels = width * height;
  const sameSize = width === widthB && height === heightB;
  let sumRA = 0, sumGA = 0, sumBA = 0, sumYA = 0;
  let sumRB = 0, sumGB = 0, sumBB = 0, sumYB = 0;
  let sumAbsDeltaY = 0;
  let sumRgbMae = 0;
  let rawHighDeltaCount = 0;

  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const idxA = (y * width + x) * 4;
      const idxB = sameSize ? idxA : samplePixelNearest(frameB, x, y, width, height);
      const rA = frameA.data[idxA], gA = frameA.data[idxA + 1], bA = frameA.data[idxA + 2];
      const rB = frameB.data[idxB], gB = frameB.data[idxB + 1], bB = frameB.data[idxB + 2];
      const yA = lumaBt709(rA, gA, bA);
      const yB = lumaBt709(rB, gB, bB);

      sumRA += rA; sumGA += gA; sumBA += bA; sumYA += yA;
      sumRB += rB; sumGB += gB; sumBB += bB; sumYB += yB;

      const absDy = Math.abs(yB - yA);
      const rgbL1 = (Math.abs(rB - rA) + Math.abs(gB - gA) + Math.abs(bB - bA)) / 3;
      sumAbsDeltaY += absDy;
      sumRgbMae += rgbL1;
      if (Math.max(absDy, rgbL1) >= popDeltaThreshold) rawHighDeltaCount += 1;
    }
  }

  const meanRA = sumRA / totalPixels, meanGA = sumGA / totalPixels, meanBA = sumBA / totalPixels;
  const meanRB = sumRB / totalPixels, meanGB = sumGB / totalPixels, meanBB = sumBB / totalPixels;
  const meanLumaA = sumYA / totalPixels;
  const meanLumaB = sumYB / totalPixels;
  const meanDeltaLuma = meanLumaB - meanLumaA;
  const absDeltaLuma = sumAbsDeltaY / totalPixels;

  const dR = meanRB - meanRA;
  const dG = meanGB - meanGA;
  const dB = meanBB - meanBA;
  const rgbShiftMagnitude = Math.hypot(dR, dG, dB);
  const pixelRgbMae = sumRgbMae / totalPixels;

  // Exposure-compensated spatial grid + structural high-delta area so localized subject pop-ins stand out
  // cleanly from uniform global dimming/brightening.
  const cols = clamp(Math.min(gridCols, width), 1, 32);
  const rows = clamp(Math.min(gridRows, height), 1, 32);
  const cellSums = new Float64Array(cols * rows);
  const cellCounts = new Int32Array(cols * rows);
  let residualHighDeltaCount = 0;

  for (let y = 0; y < height; y += 1) {
    const row = Math.min(rows - 1, Math.floor((y * rows) / height));
    for (let x = 0; x < width; x += 1) {
      const col = Math.min(cols - 1, Math.floor((x * cols) / width));
      const idxA = (y * width + x) * 4;
      const idxB = sameSize ? idxA : samplePixelNearest(frameB, x, y, width, height);
      const resR = Math.abs((frameB.data[idxB] - frameA.data[idxA]) - dR);
      const resG = Math.abs((frameB.data[idxB + 1] - frameA.data[idxA + 1]) - dG);
      const resB = Math.abs((frameB.data[idxB + 2] - frameA.data[idxA + 2]) - dB);
      const resY = Math.abs((lumaBt709(frameB.data[idxB], frameB.data[idxB + 1], frameB.data[idxB + 2])
        - lumaBt709(frameA.data[idxA], frameA.data[idxA + 1], frameA.data[idxA + 2])) - meanDeltaLuma);
      const residual = Math.max(resY, (resR + resG + resB) / 3);
      if (residual >= popDeltaThreshold) residualHighDeltaCount += 1;
      const cellIdx = row * cols + col;
      cellSums[cellIdx] += residual;
      cellCounts[cellIdx] += 1;
    }
  }

  const cellMeans = [];
  let maxCellResidual = 0;
  let maxCellCol = 0;
  let maxCellRow = 0;
  for (let r = 0; r < rows; r += 1) {
    for (let c = 0; c < cols; c += 1) {
      const idx = r * cols + c;
      const mean = cellCounts[idx] > 0 ? cellSums[idx] / cellCounts[idx] : 0;
      cellMeans.push(mean);
      if (mean > maxCellResidual) {
        maxCellResidual = mean;
        maxCellCol = c;
        maxCellRow = r;
      }
    }
  }
  const medianCellResidual = medianOf(cellMeans);
  const localizedPopRatio = maxCellResidual / Math.max(2.0, medianCellResidual);
  const rawHighDeltaAreaPct = (rawHighDeltaCount / totalPixels) * 100;
  const residualHighDeltaAreaPct = (residualHighDeltaCount / totalPixels) * 100;
  const highDeltaAreaPct = rawHighDeltaAreaPct;

  const vignetteA = computeCornerVignette(frameA);
  const vignetteB = computeCornerVignette(frameB);
  const cornerVignetteDelta = vignetteB - vignetteA;

  const isNewScene = join === 'new_scene';
  const isContinue = join === 'continue';

  const localizedForegroundPop = !isNewScene
    && residualHighDeltaAreaPct >= 2.5
    && residualHighDeltaAreaPct <= 68
    && localizedPopRatio >= 2.6
    && maxCellResidual >= 22;
  const wideStructuralJump = !isNewScene
    && (isContinue ? residualHighDeltaAreaPct >= 10 : residualHighDeltaAreaPct >= 22);
  const suspiciousPop = Boolean(localizedForegroundPop || wideStructuralJump);

  const hotspotX = (maxCellCol + 0.5) / cols;
  const hotspotY = (maxCellRow + 0.5) / rows;
  const popHotspot = {
    col: maxCellCol,
    row: maxCellRow,
    xNorm: hotspotX,
    yNorm: hotspotY,
    region: describeHotspotRegion(hotspotX, hotspotY),
    maxCellResidual,
    medianCellResidual,
  };

  const severityFor = (absVal, warnAt, alertAt) => {
    if (isNewScene) return 'muted';
    if (absVal >= alertAt) return 'alert';
    if (absVal >= warnAt) return 'warn';
    return 'ok';
  };

  const lumaSeverity = severityFor(Math.abs(meanDeltaLuma), isContinue ? 7 : 18, isContinue ? 15 : 32);
  const rgbSeverity = severityFor(rgbShiftMagnitude, isContinue ? 9 : 20, isContinue ? 18 : 35);
  const vignetteSeverity = severityFor(Math.abs(cornerVignetteDelta), isContinue ? 5 : 11, isContinue ? 10 : 20);
  let popSeverity = 'ok';
  if (isNewScene) popSeverity = 'muted';
  else if (suspiciousPop) popSeverity = 'alert';
  else if (residualHighDeltaAreaPct >= (isContinue ? 5 : 12)) popSeverity = 'warn';

  let popReason = '';
  if (suspiciousPop) {
    if (localizedForegroundPop) {
      popReason = `Sudden foreground mass shift (${residualHighDeltaAreaPct.toFixed(1)}% high-Δ area, ${localizedPopRatio.toFixed(1)}× hotspot in ${popHotspot.region}) on a ${JOIN_DISPLAY[join] ?? join} seam — check for an unannounced person/prop pop-in.`;
    } else {
      popReason = `Large structural jump (${highDeltaAreaPct.toFixed(1)}% high-Δ pixels) across a ${JOIN_DISPLAY[join] ?? join} seam — consider an In-Place Seam Bridge (0s) or New scene.`;
    }
  }

  return {
    ok: true,
    width,
    height,
    join,
    meanLumaA,
    meanLumaB,
    meanDeltaLuma,
    absDeltaLuma,
    rgbColorShift: {
      dR,
      dG,
      dB,
      magnitude: rgbShiftMagnitude,
      pixelMae: pixelRgbMae,
    },
    vignetteA,
    vignetteB,
    cornerVignetteDelta,
    highDeltaAreaPct,
    residualHighDeltaAreaPct,
    localizedPopRatio,
    popHotspot,
    suspiciousPop,
    popReason,
    severities: {
      luma: lumaSeverity,
      rgb: rgbSeverity,
      vignette: vignetteSeverity,
      pop: popSeverity,
    },
  };
}

// Perceptual thermal LUT (0..1): dark indigo -> cyan -> gold -> hot coral/white.
function heatmapColor(t) {
  const v = clamp(t, 0, 1);
  if (v < 0.25) {
    const k = v / 0.25;
    return [Math.round(10 + 18 * k), Math.round(14 + 76 * k), Math.round(28 + 132 * k)];
  }
  if (v < 0.55) {
    const k = (v - 0.25) / 0.30;
    return [Math.round(28 + 212 * k), Math.round(90 + 100 * k), Math.round(160 - 130 * k)];
  }
  if (v < 0.85) {
    const k = (v - 0.55) / 0.30;
    return [Math.round(240 + 15 * k), Math.round(190 - 125 * k), Math.round(30 + 60 * k)];
  }
  const k = (v - 0.85) / 0.15;
  return [255, Math.round(65 + 190 * k), Math.round(90 + 165 * k)];
}

// Builds an amplified Pixel-Diff Heatmap RGBA buffer highlighting exact regions that popped or shifted.
export function buildDiffHeatmapRgba(frameA, frameB, { gain = 3, structureUnderlay = 0.14 } = {}) {
  const width = Math.floor(Number(frameA?.width) || 0);
  const height = Math.floor(Number(frameA?.height) || 0);
  if (!frameA?.data || !frameB?.data || width <= 0 || height <= 0) {
    return { data: new Uint8ClampedArray(0), width: 0, height: 0 };
  }
  const out = new Uint8ClampedArray(width * height * 4);
  const amp = clamp(Number(gain) || 3, 0.5, 12);
  const underlay = clamp(Number(structureUnderlay) || 0, 0, 0.5);
  const sameSize = width === frameB.width && height === frameB.height;

  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const idxA = (y * width + x) * 4;
      const idxB = sameSize ? idxA : samplePixelNearest(frameB, x, y, width, height);
      const rA = frameA.data[idxA], gA = frameA.data[idxA + 1], bA = frameA.data[idxA + 2];
      const rB = frameB.data[idxB], gB = frameB.data[idxB + 1], bB = frameB.data[idxB + 2];
      const dy = Math.abs(lumaBt709(rB, gB, bB) - lumaBt709(rA, gA, bA));
      const dRgb = (Math.abs(rB - rA) + Math.abs(gB - gA) + Math.abs(bB - bA)) / 3;
      const norm = clamp((Math.max(dy, dRgb) / 255) * amp, 0, 1);
      const [hr, hg, hb] = heatmapColor(norm);
      const baseGray = 0.5 * (lumaBt709(rA, gA, bA) + lumaBt709(rB, gB, bB));
      const mix = 1 - underlay * (1 - norm);
      out[idxA] = Math.round(clamp(hr * mix + baseGray * (1 - mix), 0, 255));
      out[idxA + 1] = Math.round(clamp(hg * mix + baseGray * (1 - mix), 0, 255));
      out[idxA + 2] = Math.round(clamp(hb * mix + baseGray * (1 - mix), 0, 255));
      out[idxA + 3] = 255;
    }
  }
  return { data: out, width, height };
}

// Pure RGBA compositor for all 4 viewing modes ('split', 'onion', 'diff', 'side_by_side').
export function composeComparisonRgba(frameA, frameB, {
  mode = 'split',
  wipe = 0.5,
  orientation = 'vertical',
  opacity = 0.5,
  gain = 3,
} = {}) {
  const width = Math.floor(Number(frameA?.width) || 0);
  const height = Math.floor(Number(frameA?.height) || 0);
  if (!frameA?.data || !frameB?.data || width <= 0 || height <= 0) {
    return { data: new Uint8ClampedArray(0), width: 0, height: 0 };
  }
  if (mode === 'diff') return buildDiffHeatmapRgba(frameA, frameB, { gain });

  if (mode === 'side_by_side') {
    const gap = width >= 32 ? 4 : (width >= 4 ? 2 : 0);
    const outW = width * 2 + gap;
    const out = new Uint8ClampedArray(outW * height * 4);
    for (let y = 0; y < height; y += 1) {
      for (let x = 0; x < width; x += 1) {
        const srcA = (y * width + x) * 4;
        const dstA = (y * outW + x) * 4;
        out[dstA] = frameA.data[srcA];
        out[dstA + 1] = frameA.data[srcA + 1];
        out[dstA + 2] = frameA.data[srcA + 2];
        out[dstA + 3] = 255;

        const srcB = samplePixelNearest(frameB, x, y, width, height);
        const dstB = (y * outW + (width + gap + x)) * 4;
        out[dstB] = frameB.data[srcB];
        out[dstB + 1] = frameB.data[srcB + 1];
        out[dstB + 2] = frameB.data[srcB + 2];
        out[dstB + 3] = 255;
      }
      for (let g = 0; g < gap; g += 1) {
        const dstG = (y * outW + width + g) * 4;
        out[dstG] = 32;
        out[dstG + 1] = 39;
        out[dstG + 2] = 52;
        out[dstG + 3] = 255;
      }
    }
    return { data: out, width: outW, height };
  }

  const out = new Uint8ClampedArray(width * height * 4);
  const sameSize = width === frameB.width && height === frameB.height;

  if (mode === 'onion') {
    const alpha = clamp(Number(opacity ?? 0.5), 0, 1);
    const inv = 1 - alpha;
    for (let y = 0; y < height; y += 1) {
      for (let x = 0; x < width; x += 1) {
        const idxA = (y * width + x) * 4;
        const idxB = sameSize ? idxA : samplePixelNearest(frameB, x, y, width, height);
        out[idxA] = Math.round(frameA.data[idxA] * inv + frameB.data[idxB] * alpha);
        out[idxA + 1] = Math.round(frameA.data[idxA + 1] * inv + frameB.data[idxB + 1] * alpha);
        out[idxA + 2] = Math.round(frameA.data[idxA + 2] * inv + frameB.data[idxB + 2] * alpha);
        out[idxA + 3] = 255;
      }
    }
    return { data: out, width, height };
  }

  // Default: Split-Wipe ('split')
  const pos = clamp(Number(wipe ?? 0.5), 0, 1);
  const splitX = Math.round(pos * width);
  const splitY = Math.round(pos * height);
  const horiz = orientation === 'horizontal';
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const dst = (y * width + x) * 4;
      const onLine = horiz ? (y === splitY && splitY > 0 && splitY < height) : (x === splitX && splitX > 0 && splitX < width);
      if (onLine) {
        out[dst] = 110;
        out[dst + 1] = 165;
        out[dst + 2] = 255;
        out[dst + 3] = 255;
        continue;
      }
      const useA = horiz ? y < splitY : x < splitX;
      if (useA) {
        out[dst] = frameA.data[dst];
        out[dst + 1] = frameA.data[dst + 1];
        out[dst + 2] = frameA.data[dst + 2];
      } else {
        const idxB = sameSize ? dst : samplePixelNearest(frameB, x, y, width, height);
        out[dst] = frameB.data[idxB];
        out[dst + 1] = frameB.data[idxB + 1];
        out[dst + 2] = frameB.data[idxB + 2];
      }
      out[dst + 3] = 255;
    }
  }
  return { data: out, width, height };
}

export function resolveMediaUrl(file, viewUrl = null) {
  if (!file) return null;
  if (typeof file === 'string') return file;
  if (!file.filename) return null;
  if (typeof viewUrl === 'function') return viewUrl(file);
  const params = new URLSearchParams({ filename: file.filename });
  if (file.subfolder) params.set('subfolder', file.subfolder);
  if (file.type) params.set('type', file.type);
  if (file.v != null && file.v !== '') params.set('v', String(file.v));
  return `/view?${params.toString()}`;
}

function lookupBoxStatus(status, box, index, statusOf = null) {
  if (!box) return null;
  if (typeof statusOf === 'function') {
    const found = statusOf(box);
    if (found) return found;
  }
  const list = status?.boxes;
  if (!Array.isArray(list)) return null;
  return list.find((item) => item && item.id === box.id)
    ?? (list[index] && (!list[index].id || list[index].id === box.id) ? list[index] : null);
}

function lookupBridgeStatus(status, boxId, bridgeStatusOf = null) {
  if (!boxId) return null;
  if (typeof bridgeStatusOf === 'function') {
    const found = bridgeStatusOf(boxId);
    if (found) return found;
  }
  return Array.isArray(status?.bridges)
    ? status.bridges.find((item) => item && item.box === boxId) ?? null
    : null;
}

function hasAnyBoxMedia(statusEntry) {
  if (!statusEntry || statusEntry.status === 'missing') return false;
  return Boolean(
    statusEntry.thumb
    || statusEntry.first_thumb
    || statusEntry.stack?.file
    || statusEntry.stack?.filename
    || statusEntry.video?.file
    || statusEntry.video?.filename,
  );
}

function resolveClipBoundaryDescriptor(state, status, boxIndex, side, {
  statusOf = null,
  viewUrl = null,
  localFrameOverride = null,
  edgeOffsetFrames = 0,
} = {}) {
  const box = state?.boxes?.[boxIndex];
  const st = lookupBoxStatus(status, box, boxIndex, statusOf);
  if (!box || !st || st.status === 'missing') {
    return {
      ready: false,
      label: box ? `Clip ${boxIndex + 1}` : 'Missing clip',
      imageUrl: null,
      videoUrl: null,
      seekSeconds: 0,
      preferVideo: false,
    };
  }
  const rendered = model.renderedFrames(state, boxIndex);
  const trimIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const trimOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
  const stackFile = st.stack?.file ?? (st.stack?.filename ? st.stack : null);
  const videoFile = st.video?.file ?? (st.video?.filename ? st.video : null);
  const stackFps = Number(st.stack?.fps) || model.FPS;
  const stackHeadHandle = Math.max(0, Math.trunc(Number(st.stack?.head_handle_frames) || 0));
  const stackMaxSec = Math.max(0, ((Number(st.stack?.frames) || 1) - 0.5) / stackFps);
  const videoFps = Number(st.video?.fps) || model.FPS;
  const stackUrl = resolveMediaUrl(stackFile, viewUrl);
  const videoUrl = resolveMediaUrl(videoFile, viewUrl);
  const lastThumbUrl = resolveMediaUrl(st.thumb, viewUrl);
  const firstThumbUrl = resolveMediaUrl(st.first_thumb, viewUrl);

  if (side === 'out') {
    const tailTrimmed = trimOut < rendered;
    const hasTailPatch = (box.patches ?? []).some((p) => !p?.bypass && p.kind !== 'audio_patch' && Number(p.out_frame) >= trimOut);
    const targetRawFrame = localFrameOverride != null
      ? Math.max(0, localFrameOverride)
      : Math.max(trimIn, trimOut - 1 - Math.max(0, edgeOffsetFrames));
    const useVideoFirst = Boolean(
      (localFrameOverride != null || edgeOffsetFrames > 0 || tailTrimmed || hasTailPatch || Boolean(stackUrl))
      && (stackUrl || videoUrl),
    );
    const activeVideoUrl = stackUrl || videoUrl;
    const activeSeek = stackUrl
      ? Math.max(0, Math.min(stackMaxSec, (stackHeadHandle + targetRawFrame - trimIn + 0.05) / model.FPS))
      : Math.max(0, targetRawFrame + 0.05) / videoFps;
    return {
      ready: Boolean(lastThumbUrl || activeVideoUrl || firstThumbUrl),
      label: `Clip ${boxIndex + 1} · Outgoing`,
      imageUrl: lastThumbUrl || (!activeVideoUrl ? firstThumbUrl : null),
      videoUrl: activeVideoUrl,
      seekSeconds: activeSeek,
      preferVideo: useVideoFirst,
      frameNote: edgeOffsetFrames > 0 ? `−${edgeOffsetFrames}f edit edge` : (tailTrimmed ? `trim_out ${trimOut}f` : 'end frame'),
    };
  }

  // Incoming ('in')
  const headTrimmed = trimIn > 0;
  const hasHeadPatch = (box.patches ?? []).some((p) => !p?.bypass && p.kind !== 'audio_patch' && Number(p.in_frame) <= trimIn);
  const targetRawFrame = localFrameOverride != null
    ? Math.max(0, localFrameOverride)
    : trimIn + Math.max(0, edgeOffsetFrames);
  const useVideoFirst = Boolean(
    (localFrameOverride != null || edgeOffsetFrames > 0 || headTrimmed || hasHeadPatch || Boolean(stackUrl))
    && (stackUrl || videoUrl),
  );
  const activeVideoUrl = stackUrl || videoUrl;
  const activeSeek = stackUrl
    ? Math.max(0, Math.min(stackMaxSec, (stackHeadHandle + targetRawFrame - trimIn + 0.02) / model.FPS))
    : Math.max(0, targetRawFrame + 0.02) / videoFps;
  return {
    ready: Boolean(firstThumbUrl || activeVideoUrl || lastThumbUrl),
    label: `Clip ${boxIndex + 1} · Incoming`,
    imageUrl: firstThumbUrl || (!activeVideoUrl ? lastThumbUrl : null),
    videoUrl: activeVideoUrl,
    seekSeconds: activeSeek,
    preferVideo: useVideoFirst,
    frameNote: edgeOffsetFrames > 0 ? `+${edgeOffsetFrames}f edit edge` : (headTrimmed ? `trim_in ${trimIn}f` : 'frame 0'),
  };
}

// Lists all clip-to-clip incoming seams across the timeline in playback/track order.
export function listTimelineSeams(state) {
  const boxes = state?.boxes;
  if (!Array.isArray(boxes) || boxes.length < 2) return [];
  const isTracks = tracks.enabled(state);
  const ti = isTracks ? tracks.buildIndex(state, (_, idx) => model.visibleFrames(state, idx)) : null;
  const seams = [];
  for (let i = 0; i < boxes.length; i += 1) {
    const prevIdx = isTracks
      ? (ti.prevIndex[i] ?? ti.prevAnyIndex[i] ?? null)
      : (i > 0 ? i - 1 : null);
    if (prevIdx === null || prevIdx < 0) continue;
    const box = boxes[i];
    const join = model.joinKind(box);
    const bridge = box.cut ? model.bridgeOf(state, i) : null;
    const seamFrame = isTracks ? (ti.startById.get(box.id) ?? 0) : i;
    seams.push({
      key: `box:${box.id}`,
      fromIndex: prevIdx,
      toIndex: i,
      fromId: boxes[prevIdx].id,
      toId: box.id,
      seamFrame,
      join,
      hasBridge: Boolean(bridge && !model.isReplacement(bridge)),
      bridgeMode: bridge ? model.bridgeMode(bridge) : null,
      label: `Clip ${prevIdx + 1} → Clip ${i + 1} · ${JOIN_DISPLAY[join] ?? join}${bridge && bridge.bypass !== true ? ` (${model.bridgeMode(bridge)})` : ''}`,
    });
  }
  if (isTracks) {
    seams.sort((a, b) => (a.seamFrame - b.seamFrame) || (a.toIndex - b.toIndex));
  }
  return seams;
}

// Checks whether clip `index` (or an overlap pair) currently has boundary media ready to inspect.
export function canInspectSeam(editor, index = editor?.selected) {
  const state = editor?.state;
  const boxes = state?.boxes;
  if (!Array.isArray(boxes) || index == null || index < 0 || index >= boxes.length) {
    return { ok: false, reason: 'Select a clip seam to inspect.' };
  }
  const prevIdx = tracks.enabled(state)
    ? (tracks.previousIndex(state, index, true) ?? tracks.previousIndex(state, index, false))
    : (index > 0 ? index - 1 : null);
  if (prevIdx === null || prevIdx < 0) {
    return { ok: false, reason: 'The first clip on a track has no incoming seam to inspect.' };
  }
  if (editor?.stale) {
    return { ok: false, reason: "Wait for the Timeline's status to catch up with the last edit." };
  }
  if (!editor?.status?.ok) {
    return { ok: false, reason: editor?.status?.error || "Waiting for the Timeline's status." };
  }
  const prevSt = lookupBoxStatus(editor.status, boxes[prevIdx], prevIdx, (b) => editor.statusOf?.(b));
  const curSt = lookupBoxStatus(editor.status, boxes[index], index, (b) => editor.statusOf?.(b));
  const missing = [];
  if (!hasAnyBoxMedia(prevSt)) missing.push(`box ${prevIdx + 1}`);
  if (!hasAnyBoxMedia(curSt)) missing.push(`box ${index + 1}`);
  if (missing.length) {
    return { ok: false, reason: `Render ${missing.join(' and ')} first to inspect boundary frames.` };
  }
  return { ok: true, reason: '', fromIndex: prevIdx, toIndex: index };
}

// Resolves outgoing Frame A and incoming Frame B descriptors for a clip seam or cross-track overlap switch.
export function resolveSeamSources(state, status, {
  index = 1,
  overlap = null,
  pair = 'auto',
  statusOf = null,
  bridgeStatusOf = null,
  viewUrl = null,
} = {}) {
  const boxes = state?.boxes ?? [];
  if (overlap && overlap.from && overlap.to) {
    const fromIndex = boxes.findIndex((b) => b.id === overlap.from);
    const toIndex = boxes.findIndex((b) => b.id === overlap.to);
    if (fromIndex < 0 || toIndex < 0) {
      return { ok: false, reason: 'Overlap clips were not found in the timeline.' };
    }
    const at = Number.isFinite(Number(overlap.at)) ? Math.round(Number(overlap.at)) : tracks.startFrame(state, overlap.to);
    const startFrom = tracks.startFrame(state, overlap.from);
    const startTo = tracks.startFrame(state, overlap.to);
    const trimInFrom = Number.isInteger(boxes[fromIndex].trim_in) && boxes[fromIndex].trim_in > 0 ? boxes[fromIndex].trim_in : 0;
    const trimInTo = Number.isInteger(boxes[toIndex].trim_in) && boxes[toIndex].trim_in > 0 ? boxes[toIndex].trim_in : 0;
    const localFrom = Math.max(0, trimInFrom + (at - startFrom) - 1);
    const localTo = Math.max(0, trimInTo + (at - startTo));
    const frameA = resolveClipBoundaryDescriptor(state, status, fromIndex, 'out', { statusOf, viewUrl, localFrameOverride: localFrom });
    const frameB = resolveClipBoundaryDescriptor(state, status, toIndex, 'in', { statusOf, viewUrl, localFrameOverride: localTo });
    frameA.label = `Clip ${fromIndex + 1} · Outgoing @ f${Math.max(0, at - 1)}`;
    frameB.label = `Clip ${toIndex + 1} · Incoming @ f${at}`;
    const ready = frameA.ready && frameB.ready;
    return {
      ok: ready,
      reason: ready ? '' : `Render Clip ${fromIndex + 1} and Clip ${toIndex + 1} first to compare overlap frames.`,
      kind: 'overlap',
      fromIndex,
      toIndex,
      seamFrame: at,
      join: 'overlap',
      joinLabel: `Overlap switch @ ${(at / model.FPS).toFixed(2)} s`,
      bridge: null,
      bridgeReady: false,
      availablePairs: ['clip_to_clip'],
      activePair: 'clip_to_clip',
      frameA,
      frameB,
      warnings: [],
    };
  }

  const box = boxes[index];
  if (!box) return { ok: false, reason: 'Select a clip to inspect its incoming seam.' };
  const prevIdx = tracks.enabled(state)
    ? (tracks.previousIndex(state, index, true) ?? tracks.previousIndex(state, index, false))
    : (index > 0 ? index - 1 : null);
  if (prevIdx === null || prevIdx < 0) {
    return { ok: false, reason: `Clip ${index + 1} has no preceding clip on this track.` };
  }

  const join = model.joinKind(box);
  const bridge = box.cut ? model.bridgeOf(state, index) : null;
  const bridgeMode = bridge ? model.bridgeMode(bridge) : null;
  const bridgeSt = bridge ? lookupBridgeStatus(status, box.id, bridgeStatusOf) : null;
  const bridgeVideoFile = bridgeSt?.video?.file ?? (bridgeSt?.video?.filename ? bridgeSt.video : null);
  const bridgeVideoUrl = resolveMediaUrl(bridgeVideoFile, viewUrl);
  const bridgeFirstUrl = resolveMediaUrl(bridgeSt?.first_thumb, viewUrl);
  const bridgeLastUrl = resolveMediaUrl(bridgeSt?.thumb, viewUrl);
  const bridgeFps = Number(bridgeSt?.video?.fps) || model.FPS;
  const bridgeFrames = Number(bridgeSt?.video?.frames)
    || (model.isEditBridge(bridge) ? (Number(bridge.left) || 14) + (Number(bridge.right) || 15) : Number(bridge?.frames) || 29);

  const bridgeReady = Boolean(
    bridge
    && !model.isReplacement(bridge)
    && bridge.bypass !== true
    && bridgeSt?.status === 'done'
    && (bridgeFirstUrl || bridgeLastUrl || bridgeVideoUrl),
  );

  const availablePairs = bridgeReady ? ['clip_to_clip', 'bridge_in', 'bridge_out'] : ['clip_to_clip'];
  let activePair = pair;
  if (activePair === 'auto') {
    activePair = bridgeReady ? 'bridge_out' : 'clip_to_clip';
  }
  if (!availablePairs.includes(activePair)) activePair = 'clip_to_clip';

  const isEdit = bridgeReady && bridgeMode === 'edit';
  const editLeft = isEdit ? Math.max(0, Number(bridge.left ?? bridgeSt?.left) || 0) : 0;
  const editRight = isEdit ? Math.max(0, Number(bridge.right ?? bridgeSt?.right) || 0) : 0;

  let frameA;
  let frameB;
  if (activePair === 'bridge_in' && bridgeReady) {
    frameA = resolveClipBoundaryDescriptor(state, status, prevIdx, 'out', {
      statusOf,
      viewUrl,
      edgeOffsetFrames: editLeft,
    });
    frameB = {
      ready: Boolean(bridgeFirstUrl || bridgeVideoUrl),
      label: `Bridge (${bridgeMode}) · First frame`,
      imageUrl: bridgeFirstUrl,
      videoUrl: bridgeVideoUrl,
      seekSeconds: 0.01,
      preferVideo: !bridgeFirstUrl && Boolean(bridgeVideoUrl),
      frameNote: 'bridge start',
    };
  } else if (activePair === 'bridge_out' && bridgeReady) {
    frameA = {
      ready: Boolean(bridgeLastUrl || bridgeVideoUrl),
      label: `Bridge (${bridgeMode}) · Last frame`,
      imageUrl: bridgeLastUrl,
      videoUrl: bridgeVideoUrl,
      seekSeconds: Math.max(0, bridgeFrames - 0.5) / bridgeFps,
      preferVideo: !bridgeLastUrl && Boolean(bridgeVideoUrl),
      frameNote: 'bridge end',
    };
    frameB = resolveClipBoundaryDescriptor(state, status, index, 'in', {
      statusOf,
      viewUrl,
      edgeOffsetFrames: editRight,
    });
  } else {
    frameA = resolveClipBoundaryDescriptor(state, status, prevIdx, 'out', { statusOf, viewUrl });
    frameB = resolveClipBoundaryDescriptor(state, status, index, 'in', { statusOf, viewUrl });
  }

  const curSt = lookupBoxStatus(status, box, index, statusOf);
  const warnings = [
    ...((curSt?.seam_warnings ?? []).map((w) => w?.message).filter(Boolean)),
    ...((curSt?.check?.continuity?.warnings ?? []).filter(Boolean)),
  ];

  const missing = [];
  if (!frameA.ready) missing.push(`Clip ${prevIdx + 1}`);
  if (!frameB.ready) missing.push(`Clip ${index + 1}`);
  const seamFrame = tracks.startFrame(state, box.id, (_, i) => model.visibleFrames(state, i));

  return {
    ok: missing.length === 0,
    reason: missing.length ? `Render ${missing.join(' and ')} first to compare seam boundary frames.` : '',
    kind: 'seam',
    fromIndex: prevIdx,
    toIndex: index,
    seamFrame,
    join,
    joinLabel: JOIN_DISPLAY[join] ?? join,
    bridge,
    bridgeMode,
    bridgeStatus: bridgeSt,
    bridgeReady,
    availablePairs,
    activePair,
    frameA,
    frameB,
    warnings,
  };
}

// Computes a ±radiusSeconds (default ±1.5s) loop playback region on the sequence clock around the inspected seam.
export function computeSeamLoopRegion(editor, resolved, { radiusSeconds = 1.5 } = {}) {
  const state = editor?.state;
  const status = editor?.status;
  if (!state || !status?.ok || !resolved) return null;

  if (resolved.kind === 'overlap') {
    const shown = exportedVideo(status);
    if (!shown?.file && !status.video_export?.can_build) return null;
    const clock = shown?.clock?.length ? shown.clock : videoClock(state);
    const center = videoSeconds(clock, resolved.seamFrame) ?? (resolved.seamFrame / model.FPS);
    return {
      start: Number(Math.max(0, center - radiusSeconds).toFixed(3)),
      end: Number((center + radiusSeconds).toFixed(3)),
      loop: true,
    };
  }

  const base = typeof editor.joinPreviewRegion === 'function'
    ? editor.joinPreviewRegion(resolved.toIndex)
    : joinRegion(state, status, resolved.toIndex, {
      statusOf: editor?.statusOf ? (b) => editor.statusOf(b) : null,
      bridgeStatusOf: editor?.bridgeStatusOf ? (id) => editor.bridgeStatusOf(id) : null,
    });
  if (!base) return null;
  const half = Math.max(0.5, Number(radiusSeconds) || 1.5);
  if (base.end - base.start > 2 * half + 0.51) {
    return { start: base.start, end: base.end, loop: true };
  }
  const seamSec = !resolved.bridgeReady ? Math.max(0, base.end - 1.75) : 0.5 * (base.start + base.end);
  return {
    start: Number(Math.max(0, seamSec - half).toFixed(3)),
    end: Number(Math.max(0.25, seamSec + half).toFixed(3)),
    loop: true,
  };
}

// Prepares or focuses an In-Place Seam Bridge (0s) (`mode: 'edit'`) across clip `index` with undo safety.
export function ensureInPlaceSeamBridge(editor, index) {
  const state = editor?.state;
  const box = state?.boxes?.[index];
  if (!state || !box) return { ok: false, error: 'Clip not found.' };
  if (editor?.readOnly?.length) return { ok: false, error: 'Timeline is read-only.' };

  const existing = box.cut ? model.bridgeOf(state, index) : null;
  if (existing && !model.isReplacement(existing)) {
    editor.openBridgeFor?.(index);
    return { ok: true, action: 'focused', bridge: existing };
  }

  const context = editor.host?.context?.() ?? 39;
  const trial = structuredClone(state);
  if (!trial.boxes[index].cut) {
    if (trial.bible) model.setJoin(trial, index, 'cut', '', context);
    else model.setCut(trial, index, true, context);
  }
  const problem = model.bridgeProblem(trial, index, 'edit');
  if (problem) return { ok: false, error: problem };

  editor.host?.undoStep?.();
  if (!box.cut) {
    if (state.bible) model.setJoin(state, index, 'cut', '', context);
    else model.setCut(state, index, true, context);
  }
  let bridge;
  if (existing && model.isReplacement(existing)) {
    bridge = model.setBridgeMode(state, index, 'edit');
  } else {
    bridge = model.insertBridge(state, index, 'edit');
  }
  editor.commit?.();
  editor.host?.undoStep?.();
  editor.openBridgeFor?.(index);
  return { ok: true, action: 'created', bridge };
}

function shouldSetAnonymousCors(url) {
  if (!url || typeof url !== 'string') return false;
  if (!/^https?:\/\//i.test(url)) return false;
  if (typeof location !== 'undefined' && location?.origin && url.startsWith(location.origin)) return false;
  return true;
}

function extractDrawableRgba(drawable, naturalWidth, naturalHeight, maxWidth = 480) {
  const srcW = Math.max(1, Math.round(naturalWidth || drawable?.naturalWidth || drawable?.videoWidth || drawable?.width || 0));
  const srcH = Math.max(1, Math.round(naturalHeight || drawable?.naturalHeight || drawable?.videoHeight || drawable?.height || 0));
  const scale = srcW > maxWidth ? maxWidth / srcW : 1;
  const width = Math.max(1, Math.round(srcW * scale));
  const height = Math.max(1, Math.round(srcH * scale));
  const off = document.createElement('canvas');
  off.width = width;
  off.height = height;
  const ctx = off.getContext?.('2d', { willReadFrequently: true }) ?? off.getContext?.('2d');
  if (!ctx || typeof ctx.drawImage !== 'function' || typeof ctx.getImageData !== 'function') {
    return { data: null, width, height, drawable, naturalWidth: srcW, naturalHeight: srcH };
  }
  ctx.drawImage(drawable, 0, 0, width, height);
  try {
    const imgData = ctx.getImageData(0, 0, width, height);
    return { data: imgData.data, width, height, drawable, naturalWidth: srcW, naturalHeight: srcH };
  } catch {
    return { data: null, width, height, drawable, naturalWidth: srcW, naturalHeight: srcH };
  }
}

function loadViaImage(url, maxWidth = 480) {
  return new Promise((resolve, reject) => {
    if (!url || typeof Image === 'undefined') {
      reject(new Error('Image loader unavailable.'));
      return;
    }
    const img = new Image();
    if (shouldSetAnonymousCors(url)) img.crossOrigin = 'anonymous';
    img.onload = () => resolve(extractDrawableRgba(img, img.naturalWidth || img.width, img.naturalHeight || img.height, maxWidth));
    img.onerror = () => reject(new Error(`Could not load thumbnail: ${url}`));
    img.src = url;
  });
}

function loadViaVideoSeek(url, seekSeconds = 0, maxWidth = 480) {
  return new Promise((resolve, reject) => {
    if (!url || typeof document === 'undefined') {
      reject(new Error('Video frame seek unavailable.'));
      return;
    }
    const video = document.createElement('video');
    if (!('src' in video) || typeof video.addEventListener !== 'function') {
      reject(new Error('HTMLVideoElement unavailable.'));
      return;
    }
    if (shouldSetAnonymousCors(url)) video.crossOrigin = 'anonymous';
    video.muted = true;
    video.playsInline = true;
    video.preload = 'auto';

    let settled = false;
    const cleanup = () => {
      try {
        video.pause?.();
        video.removeAttribute?.('src');
        video.load?.();
      } catch { /* ignore cleanup errors */ }
    };
    const timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(new Error('Timed out seeking boundary video frame.'));
    }, 8000);

    const finish = () => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      const frame = extractDrawableRgba(video, video.videoWidth, video.videoHeight, maxWidth);
      // Snapshot onto an offscreen canvas so cleaning up the <video> decoder keeps the visual bitmap intact.
      const snap = document.createElement('canvas');
      snap.width = frame.naturalWidth;
      snap.height = frame.naturalHeight;
      const sctx = snap.getContext?.('2d');
      if (sctx?.drawImage) sctx.drawImage(video, 0, 0, snap.width, snap.height);
      cleanup();
      resolve({ ...frame, drawable: sctx?.drawImage ? snap : frame.drawable });
    };
    const fail = (msg) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      cleanup();
      reject(new Error(msg));
    };

    video.addEventListener('error', () => fail(`Could not decode video: ${url}`));
    video.addEventListener('loadedmetadata', () => {
      const dur = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : null;
      const target = dur != null ? clamp(seekSeconds, 0, Math.max(0, dur - 0.01)) : Math.max(0, seekSeconds);
      if (Math.abs((video.currentTime || 0) - target) < 1e-3 && video.readyState >= 2) {
        finish();
        return;
      }
      video.addEventListener('seeked', finish, { once: true });
      try {
        video.currentTime = target;
      } catch (err) {
        fail(err?.message || 'Video seek failed.');
      }
    }, { once: true });
    video.src = url;
    video.load?.();
  });
}

export async function defaultFrameLoader(descriptor, { maxWidth = 480 } = {}) {
  if (!descriptor?.ready) throw new Error('Boundary frame source is not rendered yet.');
  const tryVideo = () => loadViaVideoSeek(descriptor.videoUrl, descriptor.seekSeconds, maxWidth);
  const tryImage = () => loadViaImage(descriptor.imageUrl, maxWidth);

  if (descriptor.preferVideo && descriptor.videoUrl) {
    try {
      return await tryVideo();
    } catch (err) {
      if (descriptor.imageUrl) return await tryImage();
      throw err;
    }
  }
  if (descriptor.imageUrl) {
    try {
      return await tryImage();
    } catch (err) {
      if (descriptor.videoUrl) return await tryVideo();
      throw err;
    }
  }
  if (descriptor.videoUrl) return await tryVideo();
  throw new Error('No boundary thumbnail or video URL available.');
}

export class SeamInspectorModal {
  constructor(editor, {
    mount = null,
    eventTarget = null,
    frameLoader = defaultFrameLoader,
    onClose = null,
  } = {}) {
    injectStyle();
    this.editor = editor;
    this.mount = mount;
    this.eventTarget = eventTarget;
    this.frameLoader = frameLoader;
    this.onClose = onClose;

    this._open = false;
    this._loadToken = 0;
    this._restoreFocus = null;
    this._draggingWipe = false;
    this._handledEvents = new WeakSet();

    this.target = { index: 1, overlap: null };
    this.mode = 'split';
    this.pair = 'auto';
    this.wipe = 0.5;
    this.orientation = 'vertical';
    this.opacity = 0.5;
    this.gain = 3;

    this.resolved = null;
    this.frameA = null;
    this.frameB = null;
    this.metrics = null;
    this.loadError = '';
    this.loading = false;
    this.lastRenderedFrame = null;

    this._onKeyDown = (event) => this._handleKeyDown(event);
    this._buildDom();
  }

  _buildDom() {
    this.dialogEl = el('dialog', 'h3c-dialog h3csi-dialog');
    this.dialogEl.setAttribute('data-h3c-surface', '');
    this.dialogEl.tabIndex = -1;
    this.dialogEl.setAttribute('aria-modal', 'true');
    this.dialogEl.setAttribute('aria-label', 'Seam A/B Frame Inspector');
    this.root = this.dialogEl;

    this.dialogEl.addEventListener('pointerdown', (event) => {
      event.stopPropagation?.();
      const tag = event.target?.tagName;
      if (tag === 'BUTTON' || tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return;
      if (event.target?.closest?.('button, input, select, textarea')) return;
      this.dialogEl.focus?.({ preventScroll: true });
    });
    this.dialogEl.addEventListener('keydown', (event) => {
      this._handleKeyDown(event);
      if (this._open && event.key !== 'Tab') event.stopPropagation?.();
    });

    // Header
    this.titleEl = el('h3', 'h3csi-title', 'Seam A/B Frame Inspector');
    this.joinPillEl = el('span', 'h3csi-join-pill');
    const titleGroup = el('div', 'h3csi-title-group');
    titleGroup.append(this.titleEl, this.joinPillEl);

    this.prevSeamBtn = el('button', 'h3csi-icon-btn');
    this.prevSeamBtn.type = 'button';
    decorateIcon(this.prevSeamBtn, 'left', 'Previous seam');
    this.prevSeamBtn.addEventListener('click', () => this.stepSeam(-1));

    this.seamSelectEl = el('select', 'h3csi-select');
    this.seamSelectEl.setAttribute('aria-label', 'Inspected seam');
    this.seamSelectEl.addEventListener('change', () => {
      const nextIdx = Number(this.seamSelectEl.value);
      if (Number.isInteger(nextIdx) && nextIdx >= 0) {
        this.target = { index: nextIdx, overlap: null };
        this.pair = 'auto';
        this.refresh();
      }
    });

    this.nextSeamBtn = el('button', 'h3csi-icon-btn');
    this.nextSeamBtn.type = 'button';
    decorateIcon(this.nextSeamBtn, 'right', 'Next seam');
    this.nextSeamBtn.addEventListener('click', () => this.stepSeam(1));

    this.closeBtn = el('button', 'h3csi-icon-btn');
    this.closeBtn.type = 'button';
    decorateIcon(this.closeBtn, 'close', 'Close seam inspector');
    this.closeBtn.addEventListener('click', () => this.close());

    const nav = el('div', 'h3csi-nav');
    nav.append(this.prevSeamBtn, this.seamSelectEl, this.nextSeamBtn, this.closeBtn);

    const headTop = el('div', 'h3csi-head-top');
    headTop.append(titleGroup, nav);

    this.metricsEl = el('div', 'h3csi-metrics');
    this.metricsEl.setAttribute('aria-label', 'Live seam continuity metrics');
    this.calloutEl = el('div', 'h3csi-callout');
    this.calloutEl.hidden = true;

    const head = el('div', 'h3csi-head');
    head.append(headTop, this.metricsEl, this.calloutEl);

    // Toolbar: 4 modes + mode-specific sliders + bridge pair pills
    this.modeButtons = new Map();
    const modesBar = el('div', 'h3csi-modes');
    modesBar.setAttribute('role', 'group');
    modesBar.setAttribute('aria-label', 'Comparison viewing mode');
    for (const item of SEAM_VIEW_MODES) {
      const btn = el('button', 'h3csi-tab', item.label);
      btn.type = 'button';
      btn.title = item.title;
      btn.dataset.mode = item.id;
      btn.setAttribute('aria-pressed', String(this.mode === item.id));
      btn.addEventListener('click', () => this.setMode(item.id));
      this.modeButtons.set(item.id, btn);
      modesBar.append(btn);
    }

    // Mode-specific controls
    this.wipeSlider = el('input', 'h3csi-range');
    this.wipeSlider.type = 'range';
    this.wipeSlider.min = '0';
    this.wipeSlider.max = '100';
    this.wipeSlider.step = '1';
    this.wipeSlider.value = '50';
    this.wipeSlider.setAttribute('aria-label', 'Split-wipe position');
    this.wipeValueEl = el('span', null, '50%');
    this.wipeSlider.addEventListener('input', () => {
      this.wipe = clamp(Number(this.wipeSlider.value) / 100, 0, 1);
      this.wipeValueEl.textContent = `${Math.round(this.wipe * 100)}%`;
      this.drawCanvas();
    });
    this.orientationBtn = el('button', 'h3csi-btn', 'Vertical');
    this.orientationBtn.type = 'button';
    this.orientationBtn.title = 'Toggle vertical vs horizontal split-wipe axis';
    this.orientationBtn.addEventListener('click', () => {
      this.orientation = this.orientation === 'vertical' ? 'horizontal' : 'vertical';
      this._syncToolbar();
      this.drawCanvas();
    });
    this.splitControlsEl = el('div', 'h3csi-controls');
    const wipeLabel = el('label', 'h3csi-control-field');
    wipeLabel.append(el('span', null, 'Wipe'), this.wipeSlider, this.wipeValueEl);
    this.splitControlsEl.append(wipeLabel, this.orientationBtn);

    this.opacitySlider = el('input', 'h3csi-range');
    this.opacitySlider.type = 'range';
    this.opacitySlider.min = '0';
    this.opacitySlider.max = '100';
    this.opacitySlider.step = '1';
    this.opacitySlider.value = '50';
    this.opacitySlider.setAttribute('aria-label', 'Onion-skin incoming opacity');
    this.opacityValueEl = el('span', null, '50%');
    this.opacitySlider.addEventListener('input', () => {
      this.opacity = clamp(Number(this.opacitySlider.value) / 100, 0, 1);
      this.opacityValueEl.textContent = `${Math.round(this.opacity * 100)}%`;
      this.drawCanvas();
    });
    this.resetOnionBtn = el('button', 'h3csi-btn', '50/50');
    this.resetOnionBtn.type = 'button';
    this.resetOnionBtn.title = 'Reset onion-skin blend to equal 50/50 mix';
    this.resetOnionBtn.addEventListener('click', () => {
      this.opacity = 0.5;
      this.opacitySlider.value = '50';
      this.opacityValueEl.textContent = '50%';
      this.drawCanvas();
    });
    this.onionControlsEl = el('div', 'h3csi-controls');
    const onionLabel = el('label', 'h3csi-control-field');
    onionLabel.append(el('span', null, 'B Opacity'), this.opacitySlider, this.opacityValueEl);
    this.onionControlsEl.append(onionLabel, this.resetOnionBtn);

    this.gainSlider = el('input', 'h3csi-range');
    this.gainSlider.type = 'range';
    this.gainSlider.min = '1';
    this.gainSlider.max = '8';
    this.gainSlider.step = '0.5';
    this.gainSlider.value = '3';
    this.gainSlider.setAttribute('aria-label', 'Pixel-diff amplification gain');
    this.gainValueEl = el('span', null, '3.0×');
    this.gainSlider.addEventListener('input', () => {
      this.gain = clamp(Number(this.gainSlider.value) || 3, 1, 8);
      this.gainValueEl.textContent = `${this.gain.toFixed(1)}×`;
      this.drawCanvas();
    });
    this.diffControlsEl = el('div', 'h3csi-controls');
    const diffLabel = el('label', 'h3csi-control-field');
    diffLabel.append(el('span', null, 'Amplify'), this.gainSlider, this.gainValueEl);
    this.diffControlsEl.append(diffLabel);

    this.pairButtons = new Map();
    this.pairsBarEl = el('div', 'h3csi-pairs');
    this.pairsBarEl.setAttribute('role', 'group');
    this.pairsBarEl.setAttribute('aria-label', 'Seam boundary pair');
    for (const opt of SEAM_PAIR_OPTIONS) {
      const btn = el('button', 'h3csi-tab', opt.label);
      btn.type = 'button';
      btn.title = opt.title;
      btn.dataset.pair = opt.id;
      btn.addEventListener('click', () => {
        this.pair = opt.id;
        this.refresh();
      });
      this.pairButtons.set(opt.id, btn);
      this.pairsBarEl.append(btn);
    }

    const toolbar = el('div', 'h3csi-toolbar');
    toolbar.append(modesBar, this.splitControlsEl, this.onionControlsEl, this.diffControlsEl, this.pairsBarEl);

    // Stage
    this.canvasEl = el('canvas', 'h3csi-canvas split-vertical');
    this.canvasEl.width = 640;
    this.canvasEl.height = 360;
    this.canvasEl.setAttribute('aria-label', 'Seam A/B comparison canvas');
    this._bindCanvasPointer();

    this.tagAEl = el('span', 'h3csi-tag tag-a', 'A');
    this.tagBEl = el('span', 'h3csi-tag tag-b', 'B');
    this.canvasBoxEl = el('div', 'h3csi-canvas-box');
    this.canvasBoxEl.append(this.canvasEl, this.tagAEl, this.tagBEl);

    this.emptyEl = el('div', 'h3csi-empty');
    this.emptyEl.hidden = true;

    const stageWrap = el('div', 'h3csi-stage-wrap');
    stageWrap.append(this.canvasBoxEl, this.emptyEl);

    // Footer / Quick actions
    this.sourceNoteEl = el('div', 'h3csi-source-note');
    this.loopSeamBtn = el('button', 'h3csi-btn');
    this.loopSeamBtn.type = 'button';
    this.loopSeamBtn.append(icon('loop'), el('span', null, 'Loop Seam (±1.5s)'));
    this.loopSeamBtn.addEventListener('click', () => this.loopSeam());

    this.bridgeActionBtn = el('button', 'h3csi-btn primary', 'Create In-Place Seam Bridge (0s)');
    this.bridgeActionBtn.type = 'button';
    this.bridgeActionBtn.addEventListener('click', () => this.triggerBridgeAction());

    const actions = el('div', 'h3csi-actions');
    actions.append(this.loopSeamBtn, this.bridgeActionBtn);

    const foot = el('div', 'h3csi-foot');
    foot.append(this.sourceNoteEl, actions);

    this.dialogEl.append(head, toolbar, stageWrap, foot);
  }

  _bindCanvasPointer() {
    const updateFromPointer = (event) => {
      if (this.mode !== 'split') return;
      const rect = this.canvasEl.getBoundingClientRect?.() ?? { left: 0, top: 0, width: this.canvasEl.width || 640, height: this.canvasEl.height || 360 };
      const raw = this.orientation === 'horizontal'
        ? ((Number(event.clientY) || 0) - rect.top) / Math.max(1, rect.height)
        : ((Number(event.clientX) || 0) - rect.left) / Math.max(1, rect.width);
      this.wipe = clamp(raw, 0.02, 0.98);
      this.wipeSlider.value = String(Math.round(this.wipe * 100));
      this.wipeValueEl.textContent = `${Math.round(this.wipe * 100)}%`;
      this.drawCanvas();
    };
    this.canvasEl.addEventListener('pointerdown', (event) => {
      this.dialogEl.focus?.({ preventScroll: true });
      if (this.mode !== 'split') return;
      this._draggingWipe = true;
      this.canvasEl.setPointerCapture?.(event.pointerId);
      updateFromPointer(event);
    });
    this.canvasEl.addEventListener('pointermove', (event) => {
      if (!this._draggingWipe) return;
      updateFromPointer(event);
    });
    const stop = () => {
      this._draggingWipe = false;
      if (this._open && typeof document !== 'undefined' && !this.dialogEl.contains(document.activeElement)) {
        this.dialogEl.focus?.({ preventScroll: true });
      }
    };
    this.canvasEl.addEventListener('pointerup', stop);
    this.canvasEl.addEventListener('pointercancel', stop);
  }

  isOpen() {
    return this._open;
  }

  open({ index = this.editor?.selected ?? 1, overlap = null, mode = null, pair = 'auto' } = {}) {
    injectStyle();
    this.target = { index, overlap: overlap ? { ...overlap } : null };
    if (mode && SEAM_VIEW_MODES.some((m) => m.id === mode)) this.mode = mode;
    this.pair = pair;
    const previousFocus = typeof document !== 'undefined' ? document.activeElement : null;
    this._open = true;

    const host = this.mount ?? (typeof document !== 'undefined' ? (document.body ?? document.head) : null);
    this._dialogController?.close?.({ restoreFocus: false });
    this._dialogController = openAccessibleModalDialog(this.dialogEl, {
      mount: host,
      previousFocus,
      initialFocus: () => this.closeBtn ?? this.dialogEl,
      fallbackFocus: () => this.editor?.root,
      closeOnBackdrop: true,
      removeOnClose: true,
      restoreFocus: true,
      onClose: () => {
        this._cleanupAfterClose();
      },
    });
    globalThis.addEventListener?.('keydown', this._onKeyDown, true);
    if (typeof document !== 'undefined' && document !== globalThis) {
      document.addEventListener?.('keydown', this._onKeyDown, true);
    }

    return this.refresh();
  }

  _cleanupAfterClose() {
    const wasOpen = this._open;
    this._open = false;
    this.loading = false;
    this._dialogController = null;
    this._loadToken += 1;
    this._draggingWipe = false;
    globalThis.removeEventListener?.('keydown', this._onKeyDown, true);
    if (typeof document !== 'undefined' && document !== globalThis) {
      document.removeEventListener?.('keydown', this._onKeyDown, true);
    }
    if (wasOpen) this.onClose?.();
  }

  close({ restoreFocus = true } = {}) {
    if (!this._open && !this._dialogController) return;
    const controller = this._dialogController;
    this._dialogController = null;
    if (controller) {
      controller.close({ restoreFocus });
      return;
    }
    this._cleanupAfterClose();
    if (typeof this.dialogEl?.close === 'function' && this.dialogEl.open) {
      try { this.dialogEl.close(); } catch { this.dialogEl.open = false; }
    } else if (this.dialogEl) {
      this.dialogEl.open = false;
    }
    this.dialogEl?.remove?.();
  }

  destroy() {
    this.close();
  }

  setMode(mode) {
    if (!SEAM_VIEW_MODES.some((m) => m.id === mode)) return;
    this.mode = mode;
    this._syncToolbar();
    this.drawCanvas();
  }

  stepSeam(delta) {
    const seams = listTimelineSeams(this.editor?.state);
    if (!seams.length) return;
    const curPos = seams.findIndex((s) => s.toIndex === this.target.index);
    const nextPos = curPos < 0 ? 0 : clamp(curPos + delta, 0, seams.length - 1);
    if (seams[nextPos]) {
      this.target = { index: seams[nextPos].toIndex, overlap: null };
      this.pair = 'auto';
      this.refresh();
    }
  }

  async refresh() {
    const token = ++this._loadToken;
    const state = this.editor?.state;
    const status = this.editor?.stale ? null : this.editor?.status;

    this.resolved = resolveSeamSources(state, status, {
      index: this.target.index,
      overlap: this.target.overlap,
      pair: this.pair,
      statusOf: this.editor?.statusOf ? (b) => this.editor.statusOf(b) : null,
      bridgeStatusOf: this.editor?.bridgeStatusOf ? (id) => this.editor.bridgeStatusOf(id) : null,
      viewUrl: this.editor?.host?.viewUrl ? (f) => this.editor.host.viewUrl(f) : null,
    });

    this.frameA = null;
    this.frameB = null;
    this.metrics = null;
    this.loadError = '';
    this.lastRenderedFrame = null;

    this._syncHeaderAndNav();
    this._syncToolbar();
    this._syncFooter();

    if (!this.resolved.ok) {
      this.loading = false;
      this.loadError = this.resolved.reason || 'Seam frames are not available yet.';
      this._renderMetrics();
      this.drawCanvas();
      return;
    }

    this.loading = true;
    this._renderMetrics();
    this.drawCanvas();

    try {
      const [loadedA, loadedB] = await Promise.all([
        this.frameLoader(this.resolved.frameA),
        this.frameLoader(this.resolved.frameB),
      ]);
      if (token !== this._loadToken || !this._open) return;
      this.frameA = loadedA;
      this.frameB = loadedB;
      this.loading = false;
      if (loadedA?.data && loadedB?.data) {
        this.metrics = computeSeamMetrics(loadedA, loadedB, { join: this.resolved.join });
      }
      this._renderMetrics();
      this.drawCanvas();
    } catch (err) {
      if (token !== this._loadToken || !this._open) return;
      this.loading = false;
      this.loadError = err?.message || String(err);
      this._renderMetrics();
      this.drawCanvas();
    }
  }

  _syncHeaderAndNav() {
    const seams = listTimelineSeams(this.editor?.state);
    const res = this.resolved;
    if (res?.fromIndex != null && res?.toIndex != null) {
      this.titleEl.textContent = `Seam A/B · Clip ${res.fromIndex + 1} → Clip ${res.toIndex + 1}`;
    } else {
      this.titleEl.textContent = 'Seam A/B Frame Inspector';
    }

    const joinKind = res?.join ?? 'cut';
    this.joinPillEl.className = `h3csi-join-pill ${joinKind}`;
    this.joinPillEl.textContent = res?.joinLabel ?? 'Seam';
    this.joinPillEl.hidden = !res?.joinLabel;

    if (res?.kind === 'overlap') {
      const opt = el('option', null, `Overlap: Clip ${res.fromIndex + 1} → Clip ${res.toIndex + 1}`);
      opt.value = 'overlap';
      const seamOpts = seams.map((s) => {
        const o = el('option', null, s.label);
        o.value = String(s.toIndex);
        return o;
      });
      this.seamSelectEl.replaceChildren(opt, ...seamOpts);
      this.seamSelectEl.value = 'overlap';
      this.seamSelectEl.disabled = seamOpts.length === 0;
      this.prevSeamBtn.disabled = true;
      this.nextSeamBtn.disabled = seamOpts.length === 0;
      return;
    }

    this.seamSelectEl.disabled = seams.length <= 1;
    this.seamSelectEl.replaceChildren(...seams.map((s) => {
      const opt = el('option', null, s.label);
      opt.value = String(s.toIndex);
      return opt;
    }));
    const activePos = seams.findIndex((s) => s.toIndex === this.target.index);
    if (activePos >= 0) this.seamSelectEl.value = String(seams[activePos].toIndex);
    this.prevSeamBtn.disabled = activePos <= 0;
    this.nextSeamBtn.disabled = activePos < 0 || activePos >= seams.length - 1;
  }

  _syncToolbar() {
    for (const [id, btn] of this.modeButtons) {
      btn.setAttribute('aria-pressed', String(this.mode === id));
    }
    this.splitControlsEl.hidden = this.mode !== 'split';
    this.onionControlsEl.hidden = this.mode !== 'onion';
    this.diffControlsEl.hidden = this.mode !== 'diff';
    this.orientationBtn.textContent = this.orientation === 'vertical' ? 'Vertical wipe' : 'Horizontal wipe';
    this.canvasEl.classList.toggle('split-vertical', this.mode === 'split' && this.orientation === 'vertical');
    this.canvasEl.classList.toggle('split-horizontal', this.mode === 'split' && this.orientation === 'horizontal');

    const bridgeReady = Boolean(this.resolved?.bridgeReady);
    this.pairsBarEl.hidden = !bridgeReady;
    if (bridgeReady) {
      for (const [id, btn] of this.pairButtons) {
        btn.setAttribute('aria-pressed', String(this.resolved.activePair === id));
      }
    }
  }

  _renderMetrics() {
    this.metricsEl.replaceChildren();
    this.calloutEl.hidden = true;
    this.calloutEl.classList.remove('warn');

    const chip = (label, value, severity = 'muted', title = '') => {
      const node = el('div', `h3csi-metric ${severity}`);
      if (title) node.title = title;
      node.append(el('span', 'h3csi-metric-k', label), el('span', 'h3csi-metric-v', value));
      return node;
    };

    if (this.loading) {
      this.metricsEl.append(chip('Status', 'Analyzing boundary frames…', 'muted'));
      return;
    }

    const m = this.metrics;
    if (!m?.ok) {
      this.metricsEl.append(chip('Metrics', this.loadError ? 'Unavailable' : 'Waiting for frames', 'muted', this.loadError));
    } else {
      const sign = (n, digits = 1) => `${n >= 0 ? '+' : '−'}${Math.abs(n).toFixed(digits)}`;
      this.metricsEl.append(
        chip(
          SEAM_METRIC_COPY.meanBrightnessShiftLabel,
          `${sign(m.meanDeltaLuma)} (|Δ| ${m.absDeltaLuma.toFixed(1)})`,
          m.severities.luma,
          `Outgoing Y=${m.meanLumaA.toFixed(1)} → Incoming Y=${m.meanLumaB.toFixed(1)} (BT.709 0–255)`,
        ),
        chip(
          'RGB Color Shift',
          `${m.rgbColorShift.magnitude.toFixed(1)} (R${sign(m.rgbColorShift.dR, 0)} G${sign(m.rgbColorShift.dG, 0)} B${sign(m.rgbColorShift.dB, 0)})`,
          m.severities.rgb,
          `Mean RGB vector shift=${m.rgbColorShift.magnitude.toFixed(2)}, per-pixel RGB MAE=${m.rgbColorShift.pixelMae.toFixed(1)}`,
        ),
        chip(
          'Corner Vignette Δ',
          sign(m.cornerVignetteDelta),
          m.severities.vignette,
          `4-corner darkening: A=${m.vignetteA.toFixed(1)} → B=${m.vignetteB.toFixed(1)} (positive = darker corners)`,
        ),
        chip(
          'Structural Pop / High-Δ',
          `${m.highDeltaAreaPct.toFixed(1)}%${m.suspiciousPop ? ' · Pop risk' : ''}`,
          m.severities.pop,
          m.popReason || `Exposure-adjusted high-Δ area=${m.residualHighDeltaAreaPct.toFixed(1)}%, hotspot=${m.popHotspot.region} (${m.localizedPopRatio.toFixed(1)}× median)`,
        ),
      );
    }

    const messages = [];
    if (m?.suspiciousPop && m.popReason) messages.push(m.popReason);
    for (const w of this.resolved?.warnings ?? []) messages.push(w);
    if (messages.length) {
      this.calloutEl.textContent = messages.join(' · ');
      this.calloutEl.classList.toggle('warn', !m?.suspiciousPop);
      this.calloutEl.hidden = false;
    }
  }

  _syncFooter() {
    const res = this.resolved;
    if (res?.ok) {
      this.sourceNoteEl.textContent = `A: ${res.frameA.label} (${res.frameA.frameNote ?? 'boundary'})  ·  B: ${res.frameB.label} (${res.frameB.frameNote ?? 'boundary'})`;
    } else {
      this.sourceNoteEl.textContent = res?.reason || '';
    }

    const loopRegion = computeSeamLoopRegion(this.editor, res, { radiusSeconds: 1.5 });
    this.loopSeamBtn.disabled = !loopRegion;
    this.loopSeamBtn.title = loopRegion
      ? `Loop ${loopRegion.start.toFixed(2)}–${loopRegion.end.toFixed(2)} s across this seam in the Studio viewer`
      : 'Render sequence or adjacent clip videos first to loop across this seam';

    if (res?.kind === 'overlap') {
      this.bridgeActionBtn.hidden = true;
      return;
    }
    this.bridgeActionBtn.hidden = false;
    const toIndex = res?.toIndex ?? this.target.index;
    const box = this.editor?.state?.boxes?.[toIndex];
    const existing = box?.cut ? model.bridgeOf(this.editor.state, toIndex) : null;
    const readOnly = (this.editor?.readOnly?.length ?? 0) > 0;

    if (existing && !model.isReplacement(existing)) {
      this.bridgeActionBtn.textContent = 'Jump to Bridge Controls';
      this.bridgeActionBtn.disabled = !box;
      this.bridgeActionBtn.title = 'Focus the active Join Bridge controls for this seam';
    } else {
      this.bridgeActionBtn.textContent = 'Create In-Place Seam Bridge (0s)';
      let blockedReason = '';
      if (!box || (res?.fromIndex == null)) blockedReason = 'Select a clip seam first.';
      else if (readOnly) blockedReason = 'Timeline is read-only.';
      else {
        const trial = structuredClone(this.editor.state);
        const context = this.editor.host?.context?.() ?? 39;
        if (!trial.boxes[toIndex].cut) {
          if (trial.bible) model.setJoin(trial, toIndex, 'cut', '', context);
          else model.setCut(trial, toIndex, true, context);
        }
        blockedReason = model.bridgeProblem(trial, toIndex, 'edit');
      }
      this.bridgeActionBtn.disabled = Boolean(blockedReason);
      this.bridgeActionBtn.title = blockedReason
        || 'Configure a zero-time In-Place Replace (0s) seam bridge across this cut without changing sequence duration';
    }
  }

  drawCanvas() {
    const res = this.resolved;
    if (this.loading) {
      this.canvasBoxEl.hidden = true;
      this.emptyEl.hidden = false;
      this.emptyEl.replaceChildren('Loading boundary frames…');
      return;
    }
    if (!res?.ok || this.loadError || !this.frameA || !this.frameB) {
      this.canvasBoxEl.hidden = true;
      this.emptyEl.hidden = false;
      const msg = this.loadError || res?.reason || 'Render both adjacent clips to inspect their boundary frames.';
      const children = [el('div', 'h3csi-empty-msg', msg)];
      if (res?.ok && this.loadError) {
        const retryBtn = el('button', 'h3csi-btn', 'Retry');
        retryBtn.type = 'button';
        retryBtn.dataset.action = 'retry-seam-frames';
        retryBtn.addEventListener('click', (event) => {
          event.preventDefault?.();
          event.stopPropagation?.();
          if (this.loading) return;
          retryBtn.disabled = true;
          if (typeof document !== 'undefined' && document.activeElement === retryBtn) {
            this.dialogEl?.focus?.({ preventScroll: true });
          }
          void this.refresh();
        });
        children.push(retryBtn);
      }
      this.emptyEl.replaceChildren(...children);
      return;
    }

    this.emptyEl.hidden = true;
    this.canvasBoxEl.hidden = false;
    this.tagAEl.textContent = `A · ${res.frameA.label}`;
    this.tagBEl.textContent = this.mode === 'diff'
      ? `Δ Heatmap (${this.gain.toFixed(1)}×)`
      : `B · ${res.frameB.label}`;
    this.tagBEl.classList.toggle('horizontal-bottom', this.mode === 'split' && this.orientation === 'horizontal');

    const ctx = this.canvasEl.getContext?.('2d');
    const drawA = this.frameA.drawable;
    const drawB = this.frameB.drawable;
    const canHardwareDraw = Boolean(
      ctx
      && this.mode !== 'diff'
      && drawA && drawB
      && typeof ctx.drawImage === 'function'
      && typeof ctx.save === 'function'
      && typeof ctx.beginPath === 'function'
      && typeof ctx.clip === 'function',
    );

    if (canHardwareDraw) {
      this.lastRenderedFrame = null;
      const baseW = Math.max(1, this.frameA.naturalWidth || this.frameA.width || 640);
      const baseH = Math.max(1, this.frameA.naturalHeight || this.frameA.height || 360);
      if (this.mode === 'side_by_side') {
        const gap = 6;
        this.canvasEl.width = baseW * 2 + gap;
        this.canvasEl.height = baseH;
        ctx.clearRect?.(0, 0, this.canvasEl.width, this.canvasEl.height);
        ctx.drawImage(drawA, 0, 0, baseW, baseH);
        ctx.fillStyle = '#202734';
        ctx.fillRect?.(baseW, 0, gap, baseH);
        ctx.drawImage(drawB, baseW + gap, 0, baseW, baseH);
      } else if (this.mode === 'onion') {
        this.canvasEl.width = baseW;
        this.canvasEl.height = baseH;
        ctx.save();
        ctx.globalAlpha = 1;
        ctx.drawImage(drawA, 0, 0, baseW, baseH);
        ctx.globalAlpha = clamp(this.opacity, 0, 1);
        ctx.drawImage(drawB, 0, 0, baseW, baseH);
        ctx.restore();
      } else {
        // Split-Wipe
        this.canvasEl.width = baseW;
        this.canvasEl.height = baseH;
        ctx.drawImage(drawB, 0, 0, baseW, baseH);
        ctx.save();
        ctx.beginPath();
        if (this.orientation === 'horizontal') {
          const ySplit = Math.round(this.wipe * baseH);
          ctx.rect(0, 0, baseW, ySplit);
          ctx.clip();
          ctx.drawImage(drawA, 0, 0, baseW, baseH);
          ctx.restore();
          ctx.fillStyle = '#6ea5ff';
          ctx.fillRect?.(0, Math.max(0, ySplit - 1), baseW, 2);
        } else {
          const xSplit = Math.round(this.wipe * baseW);
          ctx.rect(0, 0, xSplit, baseH);
          ctx.clip();
          ctx.drawImage(drawA, 0, 0, baseW, baseH);
          ctx.restore();
          ctx.fillStyle = '#6ea5ff';
          ctx.fillRect?.(Math.max(0, xSplit - 1), 0, 2, baseH);
        }
      }
      return;
    }

    const hasRgba = Boolean(this.frameA.data && this.frameB.data);
    const composed = hasRgba
      ? composeComparisonRgba(this.frameA, this.frameB, {
        mode: this.mode,
        wipe: this.wipe,
        orientation: this.orientation,
        opacity: this.opacity,
        gain: this.gain,
      })
      : null;
    this.lastRenderedFrame = composed;
    if (!ctx) return;

    if (composed && composed.width > 0 && composed.height > 0 && typeof ctx.putImageData === 'function') {
      this.canvasEl.width = composed.width;
      this.canvasEl.height = composed.height;
      const imageData = typeof ImageData === 'function'
        ? new ImageData(composed.data, composed.width, composed.height)
        : (ctx.createImageData
          ? (() => {
            const d = ctx.createImageData(composed.width, composed.height);
            d.data.set(composed.data);
            return d;
          })()
          : { data: composed.data, width: composed.width, height: composed.height });
      ctx.putImageData(imageData, 0, 0);
    }
  }

  loopSeam() {
    const region = computeSeamLoopRegion(this.editor, this.resolved, { radiusSeconds: 1.5 });
    if (!region) return false;
    const target = this.eventTarget ?? this.editor?.root ?? this.root;
    this.close();
    target?.dispatchEvent?.(new CustomEvent('h3c-play-region', { bubbles: true, detail: region }));
    return true;
  }

  triggerBridgeAction() {
    if (!this.resolved || this.resolved.kind === 'overlap') return { ok: false, error: 'Not a single-track seam.' };
    const result = ensureInPlaceSeamBridge(this.editor, this.resolved.toIndex);
    if (result.ok) this.close();
    return result;
  }

  _focusables() {
    const out = [];
    const walk = (node) => {
      if (!node || node.hidden) return;
      const tag = node.tagName;
      if ((tag === 'BUTTON' || tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') && !node.disabled) {
        out.push(node);
      }
      for (const child of node.children ?? []) walk(child);
    };
    walk(this.dialogEl);
    return out;
  }

  _handleKeyDown(event) {
    if (!this._open || !event) return;
    if (event.key === 'Tab') return;
    if (this._handledEvents.has(event)) return;
    this._handledEvents.add(event);

    const stopAll = () => {
      event.stopImmediatePropagation?.();
      event.stopPropagation?.();
    };

    if (event.key === 'Escape') {
      event.preventDefault?.();
      stopAll();
      this.close();
      return;
    }

    const hasModifier = Boolean(event.ctrlKey || event.metaKey || event.altKey);
    const target = event.target;
    const insideDialog = Boolean(target && this.dialogEl.contains(target));
    const tag = target?.tagName;
    const isFormControl = insideDialog && (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA');

    if (!hasModifier && !isFormControl) {
      const byKey = SEAM_VIEW_MODES.find((m) => m.key === event.key);
      if (byKey) {
        event.preventDefault?.();
        stopAll();
        if (!insideDialog) this.dialogEl.focus?.({ preventScroll: true });
        this.setMode(byKey.id);
        return;
      }
    }

    if (!insideDialog) {
      this.dialogEl.focus?.({ preventScroll: true });
      if (!hasModifier) {
        if (event.key === ' ' || event.key === 'Spacebar' || event.key === 'Delete' || event.key === 'Backspace'
          || event.key?.startsWith?.('Arrow')) {
          event.preventDefault?.();
        }
        stopAll();
      }
      return;
    }

    if (!hasModifier && !isFormControl && !(tag === 'BUTTON' && (event.key === 'Enter' || event.key === ' '))) {
      if (event.key === ' ' || event.key === 'Delete' || event.key === 'Backspace') {
        event.preventDefault?.();
      }
      stopAll();
    }
  }
}
