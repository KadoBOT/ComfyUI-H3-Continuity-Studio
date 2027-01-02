// Instant client-side sequential full-video player (<= 2 concurrent <video> elements + synced soundtrack <audio>).
// Zero ComfyUI imports: pure DOM + timeline model so it runs cleanly in both browsers and Node tests.
import {
  FPS,
  visibleFrames,
  isClipRetimed,
  isLoopTrimActive,
  clipAudioPitchPreserve,
  clipCropX,
  AUDIO_VOLUME_KEYFRAMES_MAX,
  keptCutTransitions,
  isCutTransitionAudioActive,
} from './h3c_timeline_model.mjs?v=8d5e03757ae6';
import {applyVideoPitchPreserve} from './h3c_partial_video.mjs?v=518cf47e3c98';
import * as tracks from './h3c_tracks.mjs?v=9ff01949afc2';
import {timelineAudioParts, resolveWindows, indexAudioParts, outputWindows, coalesceWindows} from './h3c_audio_windows.mjs?v=4a4a6c17f938';
import {icon} from './h3c_icons.mjs?v=9c4c93a4ede6';
import {setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import {bindActionButton, syncToggleButton} from './h3c_a11y.mjs?v=07682f0adb7b';
import {closeSequencePlayerFrameCapture, openSequencePlayerFrameCapture, registerSequencePlayer} from './h3c_frame_capture.mjs?v=f86edb88fbc4';
import {VideoScopesDrawer} from './h3c_video_scopes.mjs?v=96af25537cd6';
import {
  VIEWER_ZOOM_MIN,
  VIEWER_ZOOM_MAX,
  VIEWER_ZOOM_PRESETS,
  VIEWER_GUIDE_MODES,
  normalizeViewerZoom,
  normalizeViewerGuide,
  computeViewerContentRect,
  computeCropGuideRect,
  clampViewerPan,
  createGuideSvgElement,
  StageViewportController,
} from './h3c_stage_viewport.mjs?v=19b6361a6830';
import {
  normalizeColorGrade,
  isColorGradeActive,
  normalizeLookLut,
  isLookLutActive,
  parseCubeLut,
  buildCssFilterFallback,
  WebGL2ColorGradeRenderer,
} from './h3c_color_grade.mjs?v=97d2bdafdae5';

export {
  VIEWER_ZOOM_MIN,
  VIEWER_ZOOM_MAX,
  VIEWER_ZOOM_PRESETS,
  VIEWER_GUIDE_MODES,
  normalizeViewerZoom,
  normalizeViewerGuide,
  computeViewerContentRect,
  computeCropGuideRect,
  clampViewerPan,
};

const STYLE_ID = 'h3csp-style';
const PRELOAD_REMAINING_SEC = 2.5;
const SEGMENT_END_EPSILON_SEC = 0.012;
const REGION_END_EPSILON_SEC = 0.015;
const GAP_END_EPSILON_SEC = 0.005;
const AUDIO_SYNC_INTERVAL_MS = 100;
const AUDIO_DRIFT_TOLERANCE_SEC = 0.12;
const AUDIO_HARD_DRIFT_SEC = 0.5;
const AUDIO_BOUNDARY_HOLD_MAX_SEC = 0.18;
const VIDEO_RATE_CATCHUP_DEADBAND_SEC = 0.025;
const MAX_AUDIO_ELEMENTS = 2;
const DEFAULT_VIDEO_WIDTH = 1280;
const DEFAULT_VIDEO_HEIGHT = 720;
const CUT_AUDIO_SAMPLE_RATE = 48000;
const CUT_CURVE_STEPS = 65;
const CUT_AUDIO_DRIFT_SEC = 0.08;

export const METER_FLOOR_DB = -60;
export const METER_CEIL_DB = 0;
export const METER_CLIP_OVERSHOOT = 1.0001;
export const METER_FULL_SCALE_THRESHOLD = 0.9999;
export const METER_CLIP_CONSECUTIVE = 3;

export function linearToDbfs(linear, floorDb = METER_FLOOR_DB, ceilDb = METER_CEIL_DB) {
  const value = Number(linear);
  if (!Number.isFinite(value) || value <= 0) return floorDb;
  const db = 20 * Math.log10(value);
  if (!Number.isFinite(db)) return floorDb;
  return Math.max(floorDb, Math.min(ceilDb, db));
}

export function computeChannelLevel(samples) {
  if (!samples || !samples.length) {
    return {peakDb: METER_FLOOR_DB, rmsDb: METER_FLOOR_DB, clipped: false};
  }
  let peak = 0;
  let sumSq = 0;
  let overFullScale = false;
  let fullScaleRun = 0;
  let maxFullScaleRun = 0;
  const len = samples.length;
  for (let i = 0; i < len; i += 1) {
    const s = Number(samples[i]) || 0;
    const a = Math.abs(s);
    if (a > peak) peak = a;
    if (a > METER_CLIP_OVERSHOOT) overFullScale = true;
    if (a >= METER_FULL_SCALE_THRESHOLD) {
      fullScaleRun += 1;
      if (fullScaleRun > maxFullScaleRun) maxFullScaleRun = fullScaleRun;
    } else {
      fullScaleRun = 0;
    }
    sumSq += s * s;
  }
  const rms = Math.sqrt(sumSq / len);
  return {
    peakDb: linearToDbfs(peak),
    rmsDb: linearToDbfs(rms),
    // Avoid false CLIP latches on isolated standard full-scale -1.0 signed PCM samples;
    // latch on float overshoot (> 1.0) or >= 3 consecutive full-scale samples.
    clipped: overFullScale || maxFullScaleRun >= METER_CLIP_CONSECUTIVE,
  };
}

export function createSilentAudioLevel() {
  return {
    leftPeakDb: METER_FLOOR_DB,
    rightPeakDb: METER_FLOOR_DB,
    leftRmsDb: METER_FLOOR_DB,
    rightRmsDb: METER_FLOOR_DB,
    leftClip: false,
    rightClip: false,
    clipped: false,
    active: false,
  };
}

export const PLAYBACK_RESOLUTIONS = Object.freeze(['full', 'half', 'quarter']);

export function normalizePlaybackResolution(value) {
  const key = String(value ?? '').trim().toLowerCase();
  return PLAYBACK_RESOLUTIONS.includes(key) ? key : 'full';
}

const CSS = `
.h3csp-root {
  position: relative; display: flex; flex-direction: column;
  width: 100%; height: 100%; min-width: 0; min-height: 0;
  background: #000; color: #dfe3ea; font: 12px/1.3 system-ui, sans-serif;
  user-select: none;
}
.h3csp-root * { box-sizing: border-box; }
.h3csp-root [hidden] { display: none !important; }
.h3csp-stage {
  position: relative; flex: 1 1 auto; min-width: 0; min-height: 0;
  overflow: hidden; background: #000; cursor: pointer;
  touch-action: none;
}
.h3csp-stage.is-pannable { cursor: grab; }
.h3csp-stage.is-panning { cursor: grabbing; }
.h3csp-viewport {
  position: absolute; inset: 0; width: 100%; height: 100%;
  transform-origin: center center; will-change: transform;
}
.h3csp-video {
  position: absolute; inset: 0; width: 100%; height: 100%;
  object-fit: contain; background: #000;
}
.h3csp-grade-canvas {
  position: absolute; inset: 0; width: 100%; height: 100%;
  object-fit: contain; z-index: 2; pointer-events: none;
}
.h3csp-active { opacity: 1; z-index: 2; }
.h3csp-standby { opacity: 0; z-index: 1; pointer-events: none; }
.h3csp-gap-overlay {
  position: absolute; inset: 0; z-index: 3; background: #000; pointer-events: none;
}
.h3csp-controls {
  flex: 0 0 auto; display: flex; align-items: center; gap: 6px;
  padding: 5px 8px; background: rgba(20, 22, 28, 0.94);
  border-top: 1px solid #2c313c; z-index: 4;
}
.h3csp-root:fullscreen .h3csp-controls { padding: 8px 12px; }
.h3csp-btn {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 28px; min-height: 28px; padding: 4px;
  border: 1px solid transparent; border-radius: 5px;
  background: transparent; color: #dfe3ea; cursor: pointer;
}
.h3csp-btn:hover:not(:disabled) { background: rgba(255, 255, 255, 0.1); }
.h3csp-btn:focus-visible { outline: 2px solid #8fbcff; outline-offset: 1px; }
.h3csp-btn svg { width: 16px; height: 16px; }
.h3csp-btn.is-muted { color: #e28b8b; }
.h3csp-btn.h3csp-scopes {
  gap: 5px; padding: 3px 8px;
  border-color: var(--h3c-border-control, #3a4150);
  background: var(--h3c-surface-low, #1b1f27);
  color: var(--h3c-text, #dfe3ea);
  font: 500 11px/1.2 system-ui, sans-serif;
  white-space: nowrap;
}
.h3csp-btn.h3csp-scopes:hover:not(:disabled) {
  border-color: var(--h3c-border-strong, #5b667a);
  background: var(--h3c-surface-hover, #242a35);
}
.h3csp-btn.h3csp-scopes[aria-pressed="true"],
.h3csp-btn.h3csp-scopes[aria-pressed="true"]:hover:not(:disabled) {
  background: var(--h3b-accent, #3d6bb8);
  border-color: var(--h3b-accent-line, #5283d6);
  color: var(--h3c-text-on-accent, #ffffff);
  font-weight: 600;
}
@media (forced-colors: active) {
  .h3csp-btn.h3csp-scopes[aria-pressed="true"] {
    background: var(--h3c-forced-active-bg, Highlight);
    color: var(--h3c-forced-active-text, HighlightText);
    border-color: var(--h3c-state-active-border, Highlight);
  }
}
.h3csp-scrubber-wrap {
  position: relative; flex: 1 1 auto; min-width: 60px;
  display: flex; align-items: center; height: 24px;
}
.h3csp-ticks {
  position: absolute; inset: 0; pointer-events: none; overflow: hidden;
}
.h3csp-tick {
  position: absolute; top: 4px; bottom: 4px; width: 1px;
  background: rgba(223, 227, 234, 0.32); transform: translateX(-0.5px);
}
.h3csp-tick-bridge { background: rgba(114, 156, 221, 0.65); width: 2px; }
.h3csp-tick-gap { background: rgba(230, 192, 123, 0.45); }
.h3csp-scrubber {
  position: relative; z-index: 1; width: 100%; margin: 0;
  accent-color: var(--h3b-accent); cursor: pointer;
}
.h3csp-time, .h3csp-clip {
  flex: 0 0 auto; white-space: nowrap; font-variant-numeric: tabular-nums;
  color: #c3cad4; font-size: 11px;
}
.h3csp-clip { color: #9aa3b2; }
.h3csp-clip:empty { display: none; }
.h3csp-resolution {
  flex: 0 0 auto; min-height: 28px; padding: 2px 6px;
  border: 1px solid #3a4150; border-radius: 5px;
  background: #1b1f27; color: #dfe3ea; color-scheme: dark;
  font: 500 11px/1.2 system-ui, sans-serif; cursor: pointer;
}
.h3csp-resolution:hover:not(:disabled) {
  border-color: #5b667a; background: #242a35;
}
.h3csp-resolution:focus-visible { outline: 2px solid #8fbcff; outline-offset: 1px; }
.h3csp-resolution.is-proxy {
  border-color: #6ea8fe; color: #b8d6ff; background: #1b2535;
}
.h3csp-audio-bin { display: none; }
@media (pointer: coarse) {
  .h3csp-btn { min-width: 40px; min-height: 40px; }
  .h3csp-resolution { min-height: 40px; padding: 4px 8px; }
  .h3csp-select { min-height: 40px; height: 40px; }
}
@media (max-width: 600px) {
  .h3csp-root .h3csp-controls {
    flex-wrap: wrap; gap: 4px; padding: 6px 8px;
  }
  .h3csp-root .h3csp-scrubber-wrap {
    flex: 1 1 100%; order: -1; min-width: 0; height: auto; min-height: 36px;
  }
  .h3csp-root .h3csp-scrubber-wrap .h3csp-scrubber {
    height: 36px; min-height: 36px; padding: 0;
  }
  .h3csp-root .h3csp-btn {
    min-width: 44px; min-height: 44px; padding: 6px;
  }
  .h3csp-root .h3csp-resolution {
    min-height: 44px; padding: 4px 8px;
  }
  .h3csp-root .h3csp-select {
    min-height: 44px; height: 44px; font-size: 12px;
  }
  .h3csp-root .h3csp-mute {
    margin-left: auto;
  }
}
`;

function ensureStyle() {
  if (typeof document === 'undefined' || !document.head || document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function slotNumber(slot) {
  const match = /\d+/.exec(String(slot ?? ''));
  return match ? Number(match[0]) : 0;
}

function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

function formatTime(sec) {
  const safe = Math.max(0, Math.floor(Number.isFinite(sec) ? sec : 0));
  const mins = Math.floor(safe / 60);
  const rem = safe % 60;
  return `${mins}:${String(rem).padStart(2, '0')}`;
}

function emptyPlaylist(totalBoxes = 0) {
  return {
    mode: 'none',
    segments: [],
    audioTracks: [],
    cutTransitions: [],
    replacesClipAudio: false,
    totalDuration: 0,
    totalFrames: 0,
    renderedBoxes: 0,
    totalBoxes,
    hasOverlapApprox: false,
    hasPendingBridge: false,
    clock: [],
    key: `none|${totalBoxes}`,
  };
}

/**
 * Pure JS mirror of `h3_continuity/cut_transitions.py:resolve_audio_cut`.
 * Computes clamped audio split-edit shift (J/L cut) and raised-cosine crossfade width
 * against visible segment durations and available source handles.
 */
export function resolveAudioCut(
  offsetFrames,
  crossfadeFrames,
  prevVisibleFrames,
  currVisibleFrames,
  prevTailHandleFrames,
  currHeadHandleFrames,
  {sampleRate = CUT_AUDIO_SAMPLE_RATE, fps = FPS} = {},
) {
  const sr = Math.max(1, Math.trunc(Number(sampleRate) || CUT_AUDIO_SAMPLE_RATE));
  const rate = Number.isFinite(Number(fps)) && Number(fps) > 0 ? Number(fps) : FPS;
  const prevVis = Math.max(0, Math.round((Number(prevVisibleFrames) || 0) * sr / rate));
  const currVis = Math.max(0, Math.round((Number(currVisibleFrames) || 0) * sr / rate));
  const prevHandle = Math.max(0, Math.round((Number(prevTailHandleFrames) || 0) * sr / rate));
  const currHandle = Math.max(0, Math.round((Number(currHeadHandleFrames) || 0) * sr / rate));

  if (prevVis <= 0 || currVis <= 0) {
    return {
      shiftSamples: 0,
      fadeSamples: 0,
      fadeLeftSamples: 0,
      fadeRightSamples: 0,
      usedHandleSamples: 0,
      shiftSec: 0,
      fadeSec: 0,
      fadeLeftSec: 0,
      fadeRightSec: 0,
      usedHandleSec: 0,
    };
  }

  const rawShift = Math.round((Number(offsetFrames) || 0) * sr / rate);
  let shift = 0;
  let usedHandle = 0;
  if (rawShift < 0) {
    const maxEarlier = Math.min(Math.max(0, prevVis - 1), currHandle);
    const amt = Math.min(-rawShift, maxEarlier);
    shift = amt > 0 ? -amt : 0;
    usedHandle = amt;
  } else if (rawShift > 0) {
    const maxLater = Math.min(Math.max(0, currVis - 1), prevHandle);
    shift = Math.min(rawShift, maxLater);
    usedHandle = shift;
  }

  const wantFade = Math.max(0, Math.round((Number(crossfadeFrames) || 0) * sr / rate));
  const leftSpan = Math.max(0, prevVis + shift);
  const rightSpan = Math.max(0, currVis - shift);
  const maxLeft = Math.min(leftSpan, Math.max(0, currHandle + shift));
  const maxRight = Math.min(rightSpan, Math.max(0, prevHandle - shift));
  let fadeSamples = Math.min(wantFade, maxLeft + maxRight);
  let fadeLeft = 0;
  let fadeRight = 0;
  if (fadeSamples > 0) {
    const halfL = Math.floor(fadeSamples / 2);
    const halfR = fadeSamples - halfL;
    fadeLeft = Math.min(halfL, maxLeft);
    fadeRight = Math.min(halfR, maxRight);
    let rem = fadeSamples - (fadeLeft + fadeRight);
    if (rem > 0 && fadeLeft < maxLeft) {
      const add = Math.min(rem, maxLeft - fadeLeft);
      fadeLeft += add;
      rem -= add;
    }
    if (rem > 0 && fadeRight < maxRight) {
      const add = Math.min(rem, maxRight - fadeRight);
      fadeRight += add;
    }
    fadeSamples = fadeLeft + fadeRight;
  }

  return {
    shiftSamples: shift,
    fadeSamples,
    fadeLeftSamples: fadeLeft,
    fadeRightSamples: fadeRight,
    usedHandleSamples: usedHandle,
    shiftSec: shift / sr,
    fadeSec: fadeSamples / sr,
    fadeLeftSec: fadeLeft / sr,
    fadeRightSec: fadeRight / sr,
    usedHandleSec: usedHandle / sr,
  };
}

/**
 * Complementary raised-cosine weights `(wOut, wIn)` summing to 1.0,
 * matching `h3_continuity/cut_transitions.py:raised_cosine_weights`.
 */
export function raisedCosineWeightsAt(progress) {
  const u = clamp(Number(progress) || 0, 0, 1);
  const wIn = 0.5 * (1 - Math.cos(Math.PI * u));
  const wOut = 1 - wIn;
  return {wOut, wIn};
}

export function buildRaisedCosineCurve(startProgress, endProgress, direction = 'in', steps = CUT_CURVE_STEPS) {
  const n = Math.max(2, Math.trunc(Number(steps) || CUT_CURVE_STEPS));
  const p0 = clamp(Number.isFinite(Number(startProgress)) ? Number(startProgress) : 0, 0, 1);
  const p1 = clamp(endProgress != null && Number.isFinite(Number(endProgress)) ? Number(endProgress) : 1, 0, 1);
  const curve = new Float32Array(n);
  for (let i = 0; i < n; i += 1) {
    const frac = i / (n - 1);
    const u = p0 + (p1 - p0) * frac;
    const {wOut, wIn} = raisedCosineWeightsAt(u);
    curve[i] = direction === 'out' ? wOut : wIn;
  }
  return curve;
}

function extractBoxFile(entry) {
  if (!entry || typeof entry !== 'object') return null;
  if (entry.status === 'missing') return null;
  const stackFile = entry.stack?.file ?? (entry.stack?.filename ? entry.stack : null);
  if (stackFile) return {file: stackFile, stacked: true};
  const videoFile = entry.video?.file ?? (entry.video?.filename ? entry.video : null);
  if (videoFile) return {file: videoFile, stacked: false};
  return null;
}

function extractBridgeFile(entry) {
  if (!entry || typeof entry !== 'object') return null;
  if (entry.status !== 'done' || entry.edge_stale === true) return null;
  return entry.video?.file ?? (entry.video?.filename ? entry.video : null);
}

function resolveSoundtrackFile(state, status, clip) {
  const slot = clip?.slot;
  if (!slot) return null;
  const fromStatus = status?.soundtrack_files?.[slot];
  if (fromStatus && typeof fromStatus === 'object' && (fromStatus.filename || fromStatus.download_url)) {
    return fromStatus;
  }
  const replacements = state?.reference_replacements;
  if (replacements && Object.hasOwn(replacements, slot)) {
    let cur = slot;
    const seen = new Set();
    while (replacements[cur] && !seen.has(cur)) {
      seen.add(cur);
      const rep = replacements[cur];
      if (rep?.file) return rep.file;
      if (!rep?.source) return null;
      cur = rep.source;
    }
    const found = [...(state.audio_clips ?? []), ...(state.voice_clips ?? [])].find((c) => c?.slot === cur)?.file;
    return found ?? null;
  }
  return clip.file ?? null;
}

function buildAudioBoxSpans(state, trackIndex) {
  const beforePos = new Map();
  const disabledIds = new Set();
  for (let i = 0; i < state.boxes.length; i++) {
    const box = state.boxes[i];
    if (box?.disabled === true) disabledIds.add(box.id);
    if (box?.cut) beforePos.set(box.id, trackIndex.placements[i].start);
  }
  const bridgeAdjacentDisabled = (bid) => {
    if (!disabledIds.size) return false;
    if (disabledIds.has(bid)) return true;
    const afterIdx = trackIndex.indexById?.get(bid);
    if (afterIdx == null) return false;
    const prevIdx = tracks.previousIndex(state, afterIdx, true, trackIndex);
    return prevIdx != null && disabledIds.has(state.boxes[prevIdx]?.id);
  };
  const cutBridges = [];
  for (const br of state.bridges ?? []) {
    if (!br || !br.before || br.bypass === true || br.mode === 'replace' || br.mode === 'edit') continue;
    if (bridgeAdjacentDisabled(br.before)) continue;
    const frames = Number(br.frames);
    if (!Number.isFinite(frames) || frames <= 0) continue;
    const cutAt = beforePos.get(br.before);
    if (cutAt !== undefined) cutBridges.push({cutAt, frames});
  }
  cutBridges.sort((a, b) => a.cutAt - b.cutAt);
  const prefixFrames = new Array(cutBridges.length + 1);
  prefixFrames[0] = 0;
  for (let i = 0; i < cutBridges.length; i++) {
    prefixFrames[i + 1] = prefixFrames[i] + cutBridges[i].frames;
  }
  const isTracks = tracks.enabled(state);
  return state.boxes.map((box, index) => {
    const p = trackIndex.placements[index];
    const vis = Math.max(0, p.end - p.start);
    const retimed = isClipRetimed(box);
    const trimIn = !retimed && isTracks && Number.isInteger(box?.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const isFreeze = Boolean(Number.isInteger(box.freeze?.frames) && box.freeze.frames > 0);
    const renderedFrames = isFreeze ? box.freeze.frames : (Number(box.frames) || vis);
    const baseFrames = retimed ? vis : renderedFrames;
    let insertedFrames = 0;
    if (cutBridges.length) {
      let lo = 0, hi = cutBridges.length;
      while (lo < hi) {
        const mid = (lo + hi) >>> 1;
        if (cutBridges[mid].cutAt <= p.start) lo = mid + 1;
        else hi = mid;
      }
      insertedFrames = prefixFrames[lo];
    }
    return {
      id: box.id,
      start: (p.start - trimIn) / FPS,
      duration: baseFrames / FPS,
      ...(retimed && renderedFrames !== vis ? {base_duration: renderedFrames / FPS} : {}),
      ...(insertedFrames ? {inserted: insertedFrames / FPS} : {}),
    };
  });
}

function buildBoxAudioCover(box, placement, spanOffset, frames) {
  const tIn = Number.isInteger(box?.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const isFreeze = Boolean(Number.isInteger(box?.freeze?.frames) && box.freeze.frames > 0);
  const rendered = isFreeze ? box.freeze.frames : (Number(box?.frames) || frames);
  const tOut = Number.isInteger(box?.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
  const spd = (!isFreeze && typeof box?.speed === 'number' && Number.isFinite(box.speed) && box.speed >= 0.25 && box.speed <= 4.0)
    ? box.speed
    : 1.0;
  const rev = !isFreeze && box?.reverse === true;
  if (spd !== 1.0 || rev) {
    const vis = Math.max(0, placement.end - placement.start);
    return {
      box: box.id,
      first: spanOffset,
      frames,
      speed: spd,
      reverse: rev,
      source_start: tIn,
      source_end: tOut,
      visible_frames: vis,
    };
  }
  return {box: box.id, first: tIn + spanOffset, frames};
}

export function dbToLinear(db) {
  const num = Number(db);
  if (!Number.isFinite(num)) return 1;
  return Math.pow(10, clamp(num, -60, 24) / 20);
}

export function clampFadeDurations(fadeInSec, fadeOutSec, durationSec) {
  const dur = Number.isFinite(Number(durationSec)) && Number(durationSec) > 0 ? Number(durationSec) : 0;
  let fin = Number.isFinite(Number(fadeInSec)) && Number(fadeInSec) > 0 ? Number(fadeInSec) : 0;
  let fout = Number.isFinite(Number(fadeOutSec)) && Number(fadeOutSec) > 0 ? Number(fadeOutSec) : 0;
  if (dur <= 0) return {fadeInSec: 0, fadeOutSec: 0};
  const total = fin + fout;
  if (total > dur && total > 0) {
    const scale = dur / total;
    fin *= scale;
    fout *= scale;
  }
  return {fadeInSec: fin, fadeOutSec: fout};
}

export function isAudioTrackAudible(track, tracksList = []) {
  if (!track || track.muted === true || track.disabled === true) return false;
  const anySolo = Array.isArray(tracksList) && tracksList.some((t) => t && t.solo === true);
  if (anySolo && track.solo !== true) return false;
  return true;
}

export function normalizeTrackVolumeKeyframes(raw, durationSec = null) {
  if (!Array.isArray(raw) || raw.length === 0) return [];
  const hasDur = durationSec !== null && durationSec !== undefined && Number.isFinite(Number(durationSec)) && Number(durationSec) > 0;
  const dur = hasDur ? Number(durationSec) : null;
  const pts = [];
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue;
    if (typeof item.t_sec === 'boolean' || typeof item.gain_db === 'boolean') continue;
    const rawT = Number(item.t_sec ?? item.tSec);
    const rawDb = Number(item.gain_db ?? item.gainDb);
    if (!Number.isFinite(rawT) || !Number.isFinite(rawDb)) continue;
    const tSec = dur !== null ? clamp(rawT, 0, dur) : Math.max(0, rawT);
    const gainDb = clamp(rawDb, -60, 24);
    pts.push({tSec, gainDb, gain: dbToLinear(gainDb)});
  }
  pts.sort((a, b) => a.tSec - b.tSec);
  return pts.length > AUDIO_VOLUME_KEYFRAMES_MAX ? pts.slice(0, AUDIO_VOLUME_KEYFRAMES_MAX) : pts;
}

export function evaluateVolumeKeyframesGain(kfs, localTimeSec, {side = 'right'} = {}) {
  if (!Array.isArray(kfs) || kfs.length === 0) return null;
  const t = Number.isFinite(Number(localTimeSec)) ? Number(localTimeSec) : 0;
  if (side === 'left') {
    if (kfs.length === 1 || t <= kfs[0].tSec) return kfs[0].gain;
    if (t > kfs[kfs.length - 1].tSec) return kfs[kfs.length - 1].gain;
    let lo = 0;
    let hi = kfs.length - 1;
    while (lo + 1 < hi) {
      const mid = (lo + hi) >> 1;
      if (kfs[mid].tSec < t) lo = mid;
      else hi = mid;
    }
    const p0 = kfs[lo];
    const p1 = kfs[hi];
    const dt = p1.tSec - p0.tSec;
    if (dt <= 1e-12) return p0.gain;
    return p0.gain + (p1.gain - p0.gain) * ((t - p0.tSec) / dt);
  }
  if (kfs.length === 1 || t < kfs[0].tSec) return kfs[0].gain;
  if (t >= kfs[kfs.length - 1].tSec) return kfs[kfs.length - 1].gain;
  let lo = 0;
  let hi = kfs.length - 1;
  while (lo + 1 < hi) {
    const mid = (lo + hi) >> 1;
    if (kfs[mid].tSec <= t) lo = mid;
    else hi = mid;
  }
  const p0 = kfs[lo];
  const p1 = kfs[hi];
  const dt = p1.tSec - p0.tSec;
  if (dt <= 1e-12) return p1.gain;
  return p0.gain + (p1.gain - p0.gain) * ((t - p0.tSec) / dt);
}

function _windowLocalKeyframeTime(win, fallbackClipSourceStart, t, side) {
  const baseSrc = Number.isFinite(Number(win.clipSourceStartSec))
    ? Number(win.clipSourceStartSec)
    : fallbackClipSourceStart;
  const winSrc = Number.isFinite(Number(win.sourceStartSec)) ? Number(win.sourceStartSec) : baseSrc;
  const winStart = Number(win.outputStartSec) || 0;
  const winEnd = Number(win.outputEndSec) || winStart;
  const winDur = Math.max(0, winEnd - winStart);
  const elapsed = t - winStart;
  const speed = Number.isFinite(Number(win.speed)) && Number(win.speed) > 0 ? Number(win.speed) : 1;
  if (win.reverse) {
    const localTimeSec = (winSrc - baseSrc) + (winDur - elapsed) * speed;
    return {localTimeSec, effectiveSide: side === 'left' ? 'right' : 'left'};
  }
  return {localTimeSec: (winSrc - baseSrc) + elapsed * speed, effectiveSide: side};
}

function resolveTrackKeyframeTime(windows, spanStart, clipSourceStartSec, outputTimeSec, {side = 'right'} = {}) {
  const len = Array.isArray(windows) ? windows.length : 0;
  if (!len) {
    return {localTimeSec: outputTimeSec - spanStart, effectiveSide: side};
  }
  const fallbackBase = Number.isFinite(Number(clipSourceStartSec))
    ? Number(clipSourceStartSec)
    : (Number.isFinite(Number(windows[0]?.clipSourceStartSec))
      ? Number(windows[0].clipSourceStartSec)
      : (Number.isFinite(Number(windows[0]?.sourceStartSec)) ? Number(windows[0].sourceStartSec) : 0));
  let win = null;
  if (side === 'left') {
    for (let i = 0; i < len; i++) {
      const w = windows[i];
      if (outputTimeSec > w.outputStartSec - 1e-6 && outputTimeSec <= w.outputEndSec + 1e-6) {
        win = w;
        if (outputTimeSec <= w.outputEndSec + 1e-9 && outputTimeSec > w.outputStartSec + 1e-9) break;
      }
    }
  } else {
    win = findAudioWindow(windows, outputTimeSec, 1e-6, -1e-9) || findAudioWindow(windows, outputTimeSec, 1e-6, 1e-6);
  }
  if (!win) {
    let fallback = null;
    for (let i = 0; i < len; i++) {
      if (windows[i].outputStartSec <= outputTimeSec) fallback = windows[i];
      else break;
    }
    if (!fallback) fallback = windows[0];
    const clampedT = clamp(outputTimeSec, fallback.outputStartSec, fallback.outputEndSec);
    return _windowLocalKeyframeTime(fallback, fallbackBase, clampedT, side);
  }
  return _windowLocalKeyframeTime(win, fallbackBase, outputTimeSec, side);
}

export function computeTrackMixGain(track, tracksList, outputTimeSec, options = {}) {
  if (!isAudioTrackAudible(track, tracksList)) return 0;
  const windows = Array.isArray(track.windows) ? track.windows : [];
  const spanStart = Number.isFinite(Number(track.spanStartSec))
    ? Number(track.spanStartSec)
    : (windows[0]?.outputStartSec ?? 0);
  const spanEnd = Number.isFinite(Number(track.spanEndSec))
    ? Number(track.spanEndSec)
    : (windows[windows.length - 1]?.outputEndSec ?? spanStart);
  const dur = Math.max(0, spanEnd - spanStart);
  const t = Number.isFinite(Number(outputTimeSec)) ? Number(outputTimeSec) : spanStart;
  const kfs = Array.isArray(track.volumeKeyframes) && track.volumeKeyframes.length > 0
    ? track.volumeKeyframes
    : null;
  let baseGain;
  if (kfs) {
    const {localTimeSec, effectiveSide} = resolveTrackKeyframeTime(
      windows,
      spanStart,
      track.clipSourceStartSec,
      t,
      options,
    );
    baseGain = evaluateVolumeKeyframesGain(kfs, localTimeSec, {side: effectiveSide});
  } else {
    baseGain = dbToLinear(track.gainDb ?? 0);
  }
  const {fadeInSec, fadeOutSec} = clampFadeDurations(track.fadeInSec ?? 0, track.fadeOutSec ?? 0, dur);
  if (fadeInSec <= 1e-9 && fadeOutSec <= 1e-9) return baseGain;
  let env = 1;
  if (fadeInSec > 1e-9 && t < spanStart + fadeInSec) {
    env *= clamp((t - spanStart) / fadeInSec, 0, 1);
  }
  if (fadeOutSec > 1e-9 && t > spanEnd - fadeOutSec) {
    env *= clamp((spanEnd - t) / fadeOutSec, 0, 1);
  }
  return baseGain * env;
}

const AUDIO_VALUE_EPSILON = 1e-4;

/**
 * Finds the first window in a sorted, non-overlapping `windows` array satisfying
 * `timeSec >= w.outputStartSec - leadTolerance && timeSec < w.outputEndSec + tailTolerance`.
 * Accepts an optional `{index}` hint object (or Map + slot) for O(1) monotonic forward playback,
 * falling back to O(log N) binary search while preserving exact Array.prototype.find semantics.
 */
export function findAudioWindow(windows, timeSec, leadTolerance = 0, tailTolerance = 0, hintMap = null, hintKey = null) {
  const len = Array.isArray(windows) ? windows.length : 0;
  if (!len) return null;

  let idx = -1;
  if (hintMap && hintKey != null) {
    const rawHint = hintMap.get(hintKey);
    if (rawHint !== undefined && rawHint >= 0 && rawHint < len) {
      if (timeSec < windows[rawHint].outputEndSec + tailTolerance) {
        if (rawHint === 0 || timeSec >= windows[rawHint - 1].outputEndSec + tailTolerance) {
          idx = rawHint;
        }
      } else {
        const next = rawHint + 1;
        if (next < len && timeSec < windows[next].outputEndSec + tailTolerance) {
          idx = next;
        }
      }
    }
  }

  if (idx < 0) {
    let lo = 0;
    let hi = len;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (timeSec < windows[mid].outputEndSec + tailTolerance) hi = mid;
      else lo = mid + 1;
    }
    idx = lo;
  }

  if (hintMap && hintKey != null) {
    hintMap.set(hintKey, idx < len ? idx : len - 1);
  }
  if (idx < len && timeSec >= windows[idx].outputStartSec - leadTolerance) {
    return windows[idx];
  }
  return null;
}

function computeUnslicedSpanSec(clip, resolved, spanProjected, isFullOutput) {
  if (!spanProjected.length) return {spanStartSec: 0, spanEndSec: 0};
  let firstW = spanProjected[0];
  let lastW = spanProjected[0];
  let lastEnd = (Number(lastW.start) || 0) + (Number(lastW.duration) || 0);
  for (let i = 1; i < spanProjected.length; i++) {
    const w = spanProjected[i];
    const wStart = Number(w.start) || 0;
    const wEnd = wStart + (Number(w.duration) || 0);
    if (wStart < (Number(firstW.start) || 0)) firstW = w;
    if (wEnd > lastEnd) {
      lastW = w;
      lastEnd = wEnd;
    }
  }
  const firstSpeed = typeof firstW.speed === 'number' && Number.isFinite(firstW.speed) && firstW.speed > 0 ? firstW.speed : 1;
  const lastSpeed = typeof lastW.speed === 'number' && Number.isFinite(lastW.speed) && lastW.speed > 0 ? lastW.speed : 1;
  const firstSrcDur = typeof firstW.source_duration === 'number' && Number.isFinite(firstW.source_duration)
    ? firstW.source_duration
    : (Number(firstW.duration) || 0) * firstSpeed;
  const lastSrcDur = typeof lastW.source_duration === 'number' && Number.isFinite(lastW.source_duration)
    ? lastW.source_duration
    : (Number(lastW.duration) || 0) * lastSpeed;
  const boxResolved = Array.isArray(resolved) ? resolved.filter((w) => w && w.box != null) : [];
  if (boxResolved.length > 0) {
    if (isFullOutput) {
      return {spanStartSec: Number(firstW.start) || 0, spanEndSec: lastEnd};
    }
    const byBox = new Map(boxResolved.map((w) => [w.box, w]));
    const resStart = Math.min(...boxResolved.map((w) => Number(w.start) || 0));
    const rFirst = byBox.get(firstW.box);
    let spanStartSec;
    if (rFirst) {
      const earlierBoxes = Math.max(0, (Number(rFirst.start) || 0) - resStart);
      let headInBoxSrc;
      if (firstW.reverse) {
        const rFirstEndOff = (Number(rFirst.offset) || 0) + (Number(rFirst.duration) || 0);
        const wFirstEndOff = (Number(firstW.offset) || 0) + firstSrcDur;
        headInBoxSrc = rFirstEndOff - wFirstEndOff;
      } else {
        headInBoxSrc = (Number(firstW.offset) || 0) - (Number(rFirst.offset) || 0);
      }
      spanStartSec = (Number(firstW.start) || 0) - earlierBoxes - (headInBoxSrc / firstSpeed);
    } else {
      const resSrcStart = Math.min(...boxResolved.map((w) => Number(w.source_start) || 0));
      spanStartSec = (Number(firstW.start) || 0) - (((Number(firstW.source_start) || 0) - resSrcStart) / firstSpeed);
    }
    const rLast = byBox.get(lastW.box);
    let spanEndSec;
    if (rLast) {
      let tailInBoxSrc;
      if (lastW.reverse) {
        tailInBoxSrc = (Number(lastW.offset) || 0) - (Number(rLast.offset) || 0);
      } else {
        const rLastEndOff = (Number(rLast.offset) || 0) + (Number(rLast.duration) || 0);
        const wLastEndOff = (Number(lastW.offset) || 0) + lastSrcDur;
        tailInBoxSrc = rLastEndOff - wLastEndOff;
      }
      const rLastStart = Number(rLast.start) || 0;
      const laterBoxes = boxResolved.filter((w) => (Number(w.start) || 0) > rLastStart + 1e-9);
      let laterSec = 0;
      if (laterBoxes.length > 0) {
        const laterStart = Math.min(...laterBoxes.map((w) => Number(w.start) || 0));
        const laterEnd = Math.max(...laterBoxes.map((w) => (Number(w.start) || 0) + (Number(w.duration) || 0)));
        laterSec = Math.max(0, laterEnd - laterStart);
      }
      spanEndSec = lastEnd + (tailInBoxSrc / lastSpeed) + laterSec;
    } else {
      const resSrcEnd = Math.max(...boxResolved.map((w) => (Number(w.source_start) || 0) + (Number(w.duration) || 0)));
      spanEndSec = lastEnd + ((resSrcEnd - ((Number(lastW.source_start) || 0) + lastSrcDur)) / lastSpeed);
    }
    return {spanStartSec, spanEndSec};
  }
  const clipSrcStart = Number(clip.source_start) || 0;
  const clipSrcEnd = clipSrcStart + (Number(clip.duration) || 0);
  const elapsedBefore = ((Number(firstW.source_start) || 0) - clipSrcStart) / firstSpeed;
  const remainingAfter = (clipSrcEnd - ((Number(lastW.source_start) || 0) + lastSrcDur)) / lastSpeed;
  return {
    spanStartSec: (Number(firstW.start) || 0) - elapsedBefore,
    spanEndSec: lastEnd + remainingAfter,
  };
}

function buildAudioTracks(state, status, viewUrl, trackIndex, parts, totalDuration, isTimelineParts = false) {
  const marked = [...(state.audio_clips ?? [])]
    .filter((clip) => clip && clip.in_full_video === true)
    .sort((a, b) => slotNumber(a.slot) - slotNumber(b.slot));
  if (!marked.length) return {audioTracks: [], replacesClipAudio: false};

  const boxSpans = buildAudioBoxSpans(state, trackIndex);
  const fullParts = !tracks.enabled(state) ? (isTimelineParts ? parts : timelineAudioParts(state)) : null;
  const partsIndex = indexAudioParts(parts);
  const fullPartsIndex = fullParts ? (fullParts === parts ? partsIndex : indexAudioParts(fullParts)) : null;
  const audioTracks = [];
  for (const clip of marked) {
    const file = resolveSoundtrackFile(state, status, clip);
    if (!file) continue;
    const url = viewUrl(file);
    if (!url) continue;
    const resolved = resolveWindows(clip, boxSpans);
    const projected = coalesceWindows(outputWindows(clip, resolved, parts, partsIndex));
    const fullProjected = fullParts
      ? (fullParts === parts ? projected : coalesceWindows(outputWindows(clip, resolved, fullParts, fullPartsIndex)))
      : null;
    const useFull = Boolean(fullProjected && fullProjected.length > 0);
    const {spanStartSec, spanEndSec} = computeUnslicedSpanSec(
      clip,
      resolved,
      useFull ? fullProjected : projected,
      useFull,
    );
    const clipSourceStartSec = Number.isFinite(Number(clip.source_start)) ? Number(clip.source_start) : 0;
    const clipDurationSec = Number.isFinite(Number(clip.duration)) && Number(clip.duration) > 0
      ? Number(clip.duration)
      : Math.max(0, spanEndSec - spanStartSec);
    const volumeKeyframes = normalizeTrackVolumeKeyframes(clip.volume_keyframes, clipDurationSec);
    const hasKeyframes = volumeKeyframes.length > 0;
    const windows = [];
    for (const w of projected) {
      const rawStart = Number(w.start) || 0;
      const rawDur = Number(w.duration) || 0;
      const rawEnd = rawStart + rawDur;
      const outputStartSec = clamp(rawStart, 0, totalDuration);
      const outputEndSec = clamp(rawEnd, 0, totalDuration);
      if (outputEndSec <= outputStartSec + 1e-6) continue;
      const reverse = Boolean(w.reverse);
      const speed = typeof w.speed === 'number' && Number.isFinite(w.speed) && w.speed > 0 ? w.speed : 1.0;
      const sourceStartSec = reverse
        ? (Number(w.source_start) || 0) + (rawEnd - outputEndSec) * speed
        : (Number(w.source_start) || 0) + (outputStartSec - rawStart) * speed;
      const winObj = {outputStartSec, outputEndSec, sourceStartSec};
      if (speed !== 1.0) {
        winObj.speed = speed;
        winObj.sourceDurationSec = (outputEndSec - outputStartSec) * speed;
      }
      if (reverse || hasKeyframes) {
        winObj.reverse = reverse;
        winObj.clipSourceStartSec = clipSourceStartSec;
      }
      windows.push(winObj);
    }
    const gainDb = Number.isFinite(Number(clip.gain_db)) ? clamp(Number(clip.gain_db), -60, 24) : 0;
    const fadeInSec = Number.isFinite(Number(clip.fade_in_sec)) && Number(clip.fade_in_sec) > 0 ? Number(clip.fade_in_sec) : 0;
    const fadeOutSec = Number.isFinite(Number(clip.fade_out_sec)) && Number(clip.fade_out_sec) > 0 ? Number(clip.fade_out_sec) : 0;
    audioTracks.push({
      slot: clip.slot,
      url,
      windows,
      spanStartSec,
      spanEndSec,
      clipSourceStartSec,
      gainDb,
      fadeInSec,
      fadeOutSec,
      volumeKeyframes,
      muted: clip.muted === true,
      solo: clip.solo === true,
    });
  }
  return {audioTracks, replacesClipAudio: audioTracks.length > 0};
}

function findBoxStatus(statusBoxes, box, index) {
  const positional = statusBoxes[index];
  if (positional && typeof positional === 'object' && positional.id === box.id) return positional;
  if (box.id) {
    for (let j = statusBoxes.length - 1; j >= 0; j--) {
      const item = statusBoxes[j];
      if (item && typeof item === 'object' && item.id === box.id) return item;
    }
  }
  return positional && typeof positional === 'object' && !positional.id ? positional : null;
}

/**
 * Lightweight playability check matching buildSequencePlaylist(state, status).segments.length > 0
 * without building status maps, splicing bridges, projecting audio windows, or formatting keys.
 */
export function hasPlayableSequence(state, status) {
  if (!status || status.ok === false) return false;
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  const statusBoxes = Array.isArray(status.boxes) ? status.boxes : [];
  if (!boxes.length || !statusBoxes.length) return false;

  if (!tracks.enabled(state)) {
    for (let i = 0; i < boxes.length; i++) {
      if (boxes[i]?.disabled === true) continue;
      if (visibleFrames(state, i) > 0) {
        return Boolean(extractBoxFile(findBoxStatus(statusBoxes, boxes[i], i)));
      }
    }
    return false;
  }

  let anyFile = false;
  for (let i = 0; i < statusBoxes.length; i++) {
    if (extractBoxFile(statusBoxes[i])) {
      anyFile = true;
      break;
    }
  }
  if (!anyFile) return false;

  const trackIndex = tracks.buildIndex(state, (box, index, ti) => visibleFrames(state, index, ti));
  const rawSpans = tracks.visibleSpans(state, trackIndex);
  for (const span of rawSpans) {
    if (span.end <= span.start || span.id == null) continue;
    const idx = trackIndex.indexById.get(span.id) ?? -1;
    return idx >= 0 && Boolean(extractBoxFile(findBoxStatus(statusBoxes, boxes[idx], idx)));
  }
  return false;
}

/**
 * Pure playlist builder mirroring timeline playback order, trims, stacks, bridges, loop trim,
 * multi-track visibleSpans (gaps & overlap switches), contiguous rendered prefix, and soundtrack windows.
 */
export function buildSequencePlaylist(state, status, viewUrl, options = {}) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  if (!boxes.length) return emptyPlaylist(0);
  const toUrl = typeof viewUrl === 'function' ? viewUrl : (file) => file?.download_url ?? file?.filename ?? '';
  const toFullUrl = typeof options?.fullViewUrl === 'function' ? options.fullViewUrl : toUrl;

  const statusById = new Map();
  const statusBoxes = Array.isArray(status?.boxes) ? status.boxes : [];
  for (const item of statusBoxes) {
    if (item && typeof item === 'object' && item.id) statusById.set(item.id, item);
  }
  const boxFilesById = new Map();
  const boxEntryById = new Map();
  for (let i = 0; i < boxes.length; i++) {
    const box = boxes[i];
    const positional = statusBoxes[i];
    const entry = statusById.get(box.id) ?? (positional && (!positional.id || positional.id === box.id) ? positional : null);
    if (entry) boxEntryById.set(box.id, entry);
    const media = extractBoxFile(entry);
    if (media) boxFilesById.set(box.id, media);
  }

  const bridgeStatusByBoxId = new Map();
  for (const item of Array.isArray(status?.bridges) ? status.bridges : []) {
    if (item && typeof item === 'object' && item.box) bridgeStatusByBoxId.set(item.box, item);
  }

  const durationFn = (box, index, partialIndex) => visibleFrames(state, index, partialIndex);
  const trackIndex = tracks.buildIndex(state, durationFn);
  const rawSpans = tracks.visibleSpans(state, trackIndex, {includeSound: true});
  trackIndex.visibleSpans = rawSpans;

  // 1. Collect contiguous rendered prefix along playback order.
  const prefixSpans = [];
  const coveredBoxIds = new Set();
  let stoppedEarly = false;
  for (const span of rawSpans) {
    if (span.end <= span.start) continue;
    if (span.id == null) {
      prefixSpans.push({kind: 'gap', start: span.start, end: span.end, boxId: null, soundId: null});
      continue;
    }
    if (!boxFilesById.has(span.id)) {
      stoppedEarly = true;
      break;
    }
    coveredBoxIds.add(span.id);
    prefixSpans.push({kind: 'box', start: span.start, end: span.end, boxId: span.id, soundId: span.soundId ?? span.id});
  }
  if (stoppedEarly) {
    while (prefixSpans.length && prefixSpans[prefixSpans.length - 1].kind === 'gap') {
      prefixSpans.pop();
    }
  }
  if (coveredBoxIds.size === 0 || prefixSpans.length === 0) {
    return emptyPlaylist(boxes.length);
  }

  const prefixTimelineEnd = prefixSpans[prefixSpans.length - 1].end;

  // 2. Partition active bridges into rendered insertion bridges, rendered edit bridges, or pending bridges.
  const insertBridges = [];
  const editBridges = [];
  let hasPendingBridge = false;

  for (const bridge of Array.isArray(state.bridges) ? state.bridges : []) {
    if (!bridge || !bridge.before || bridge.bypass === true) continue;
    const bMode = bridge.mode ?? 'insert';
    if (bMode === 'replace') continue;
    const targetIdx = trackIndex.indexById.get(bridge.before);
    if (targetIdx == null) continue;
    const seamFrame = trackIndex.startById.get(bridge.before);
    const bStatus = bridgeStatusByBoxId.get(bridge.before);
    const bFile = extractBridgeFile(bStatus);

    if (bMode === 'edit') {
      const prevIdx = tracks.previousIndex(state, targetIdx, true, trackIndex);
      if (prevIdx == null) continue;
      const prevId = boxes[prevIdx].id;
      if (!coveredBoxIds.has(prevId) || !coveredBoxIds.has(bridge.before)) continue;
      if (!bFile) {
        hasPendingBridge = true;
        continue;
      }
      const left = Math.max(0, Math.round(Number(bridge.left) || 0));
      const right = Math.max(0, Math.round(Number(bridge.right) || 0));
      if (left + right <= 0) continue;
      const prevP = trackIndex.placementById.get(prevId);
      const afterP = trackIndex.placementById.get(bridge.before);
      if (!prevP || !afterP || (prevP.end - prevP.start) < left || (afterP.end - afterP.start) < right) continue;
      editBridges.push({
        beforeId: prevId,
        afterId: bridge.before,
        clipNumber: targetIdx + 1,
        seamFrame,
        ebStart: seamFrame - left,
        ebEnd: seamFrame + right,
        left,
        right,
        url: toUrl(bFile),
        fullUrl: toFullUrl(bFile),
      });
    } else {
      if (boxes[targetIdx]?.disabled === true) continue;
      const prevIdx = tracks.previousIndex(state, targetIdx, true, trackIndex);
      if (prevIdx != null && boxes[prevIdx]?.disabled === true) continue;
      if (tracks.isBridgeOccluded(state, bridge.before, trackIndex)) continue;
      if (!coveredBoxIds.has(bridge.before) || seamFrame > prefixTimelineEnd) continue;
      const frames = Number.isFinite(Number(bridge.frames)) && Number(bridge.frames) > 0
        ? Math.round(Number(bridge.frames))
        : Math.round(Number(bStatus?.video?.frames) || 0);
      if (!bFile || frames <= 0) {
        hasPendingBridge = true;
        continue;
      }
      insertBridges.push({
        boxId: bridge.before,
        clipNumber: targetIdx + 1,
        seamFrame,
        frames,
        url: toUrl(bFile),
        fullUrl: toFullUrl(bFile),
      });
    }
  }
  insertBridges.sort((a, b) => a.seamFrame - b.seamFrame || a.clipNumber - b.clipNumber);

  // 3. Splice rendered edit bridges into prefixSpans (trimming preceding clip by left & advancing following clip by right).
  let mergedPieces = prefixSpans;
  const editBridgesByBoxId = new Map();
  let hasOverlapAudioApprox = false;
  if (editBridges.length > 0) {
    for (const eb of editBridges) {
      let beforeList = editBridgesByBoxId.get(eb.beforeId);
      if (!beforeList) {
        beforeList = [];
        editBridgesByBoxId.set(eb.beforeId, beforeList);
      }
      beforeList.push(eb);
      if (eb.afterId !== eb.beforeId) {
        let afterList = editBridgesByBoxId.get(eb.afterId);
        if (!afterList) {
          afterList = [];
          editBridgesByBoxId.set(eb.afterId, afterList);
        }
        afterList.push(eb);
      }
    }
    const splicedPieces = [];
    for (const span of prefixSpans) {
      if (span.kind !== 'box') {
        splicedPieces.push(span);
        continue;
      }
      const candidates = editBridgesByBoxId.get(span.boxId);
      if (!candidates) {
        splicedPieces.push(span);
        continue;
      }
      const matching = candidates
        .filter((eb) => eb.ebStart < span.end && eb.ebEnd > span.start)
        .sort((a, b) => a.ebStart - b.ebStart);
      if (!matching.length) {
        splicedPieces.push(span);
        continue;
      }
      let cursor = span.start;
      for (const eb of matching) {
        const ovStart = Math.max(cursor, eb.ebStart);
        const ovEnd = Math.min(span.end, eb.ebEnd);
        if (ovStart > cursor) {
          splicedPieces.push({kind: 'box', start: cursor, end: ovStart, boxId: span.boxId, soundId: span.soundId});
        }
        if (ovEnd > ovStart) {
          if (span.soundId && span.soundId !== span.boxId) {
            hasOverlapAudioApprox = true;
          }
          splicedPieces.push({
            kind: 'edit_bridge',
            start: ovStart,
            end: ovEnd,
            boxId: eb.afterId,
            clipNumber: eb.clipNumber,
            url: eb.url,
            fullUrl: eb.fullUrl,
            sourceStartFrames: ovStart - eb.ebStart,
            eb,
          });
          cursor = ovEnd;
        }
      }
      if (cursor < span.end) {
        splicedPieces.push({kind: 'box', start: cursor, end: span.end, boxId: span.boxId, soundId: span.soundId});
      }
    }

    // Coalesce contiguous edit_bridge slices belonging to the same edit bridge.
    mergedPieces = [];
    for (const piece of splicedPieces) {
      const prev = mergedPieces.length ? mergedPieces[mergedPieces.length - 1] : null;
      if (prev && prev.kind === 'edit_bridge' && piece.kind === 'edit_bridge'
        && prev.eb === piece.eb && prev.end === piece.start
        && prev.sourceStartFrames + (prev.end - prev.start) === piece.sourceStartFrames) {
        prev.end = piece.end;
      } else {
        mergedPieces.push({...piece});
      }
    }
  }

  // 4. Interleave insertion bridges at their exact seamFrame (splitting any spanning piece if needed).
  let orderedPieces = mergedPieces;
  if (insertBridges.length > 0) {
    orderedPieces = [];
    let bridgeCursor = 0;
    for (const piece of mergedPieces) {
      while (bridgeCursor < insertBridges.length && insertBridges[bridgeCursor].seamFrame <= piece.start) {
        orderedPieces.push({kind: 'insert_bridge', bridge: insertBridges[bridgeCursor++]});
      }
      let cur = piece;
      while (bridgeCursor < insertBridges.length && insertBridges[bridgeCursor].seamFrame < cur.end) {
        const ib = insertBridges[bridgeCursor++];
        const splitAt = ib.seamFrame;
        if (splitAt > cur.start) {
          orderedPieces.push({...cur, end: splitAt});
        }
        orderedPieces.push({kind: 'insert_bridge', bridge: ib});
        const delta = splitAt - cur.start;
        cur = cur.kind === 'edit_bridge'
          ? {...cur, start: splitAt, sourceStartFrames: cur.sourceStartFrames + delta}
          : {...cur, start: splitAt};
      }
      if (cur.end > cur.start) orderedPieces.push(cur);
    }
  }

  // Count box spans per boxId so unsplit clips always keep clean "box:<id>" IDs.
  const boxSpanCounts = new Map();
  for (const piece of orderedPieces) {
    if (piece.kind === 'box') boxSpanCounts.set(piece.boxId, (boxSpanCounts.get(piece.boxId) ?? 0) + 1);
  }

  const resolveBoxSourceSlice = (boxId, sliceStart, sliceEnd) => {
    const frames = sliceEnd - sliceStart;
    const boxIdx = trackIndex.indexById.get(boxId);
    const box = boxIdx != null ? boxes[boxIdx] : null;
    const placement = trackIndex.placementById.get(boxId);
    const fileEntry = boxFilesById.get(boxId);
    if (boxIdx == null || !box || !placement || !fileEntry) return null;
    const {file, stacked} = fileEntry;
    const statusEntry = boxEntryById.get(boxId);
    const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const rendered = Number.isInteger(box.freeze?.frames) && box.freeze.frames > 0
      ? box.freeze.frames
      : (Number(box.frames) || frames);
    const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
    const spd = (!box.freeze && typeof box.speed === 'number' && Number.isFinite(box.speed) && box.speed >= 0.25 && box.speed <= 4.0)
      ? box.speed
      : 1.0;
    const rev = !box.freeze && box.reverse === true;
    const pitchPreserve = (!stacked && !box.freeze) ? clipAudioPitchPreserve(box) : true;
    const spanOffset = sliceStart - placement.start;
    const hasStackTailHandle = stacked && statusEntry?.stack?.tail_handle_frames != null;
    const stackHeadHandle = stacked
      ? Math.max(0, Math.trunc(Number(statusEntry?.stack?.head_handle_frames) || 0))
      : 0;
    const stackTailHandle = hasStackTailHandle
      ? Math.max(0, Math.trunc(Number(statusEntry.stack.tail_handle_frames) || 0))
      : 0;
    let srcStart;
    let srcEnd;
    if (stacked) {
      srcStart = stackHeadHandle + spanOffset;
      srcEnd = srcStart + frames;
    } else if (spd !== 1.0 || rev) {
      const scaledOffset = spd === 1.0 ? spanOffset : Math.floor(spanOffset * spd + 0.5);
      const scaledDur = spd === 1.0 ? frames : Math.max(1, Math.floor(frames * spd + 0.5));
      if (rev) {
        srcEnd = Math.max(tIn + 1, Math.min(tOut, tOut - scaledOffset));
        srcStart = Math.max(tIn, srcEnd - scaledDur);
      } else {
        srcStart = Math.max(tIn, Math.min(tOut - 1, tIn + scaledOffset));
        srcEnd = Math.min(tOut, srcStart + scaledDur);
      }
    } else {
      srcStart = tIn + spanOffset;
      srcEnd = srcStart + frames;
    }
    const statusFrames = stacked
      ? (Number(statusEntry?.stack?.frames) || 0)
      : (Number(statusEntry?.video?.frames) || 0);
    const clipVisible = Math.max(frames, (placement.end ?? (sliceStart + frames)) - (placement.start ?? sliceStart));
    const totalSourceFrames = stacked
      ? (hasStackTailHandle
        ? Math.max(srcEnd, stackHeadHandle + clipVisible + stackTailHandle)
        : Math.max(srcEnd, statusFrames))
      : Math.max(rendered, srcEnd, statusFrames);
    const effRate = !stacked ? spd : 1.0;
    const headHandleFrames = rev ? 0 : Math.max(0, Math.round(srcStart / effRate));
    const tailHandleFrames = rev ? 0 : Math.max(0, Math.round(Math.max(0, totalSourceFrames - srcEnd) / effRate));
    return {
      boxIdx,
      box,
      placement,
      file,
      stacked,
      spd,
      rev,
      pitchPreserve,
      spanOffset,
      srcStart,
      srcEnd,
      totalSourceFrames,
      headHandleFrames,
      tailHandleFrames,
      url: toUrl(file),
      fullUrl: toFullUrl(file),
    };
  };

  // 5. Emit segments, unified 24fps clock, and per-segment audio coverage parts.
  const segments = [];
  const segmentMeta = [];
  const clock = [];
  const segmentAudioParts = [];
  let outputFrameCursor = 0;
  const boxEmitSeen = new Map();

  for (const piece of orderedPieces) {
    if (piece.kind === 'insert_bridge') {
      const ib = piece.bridge;
      const frames = ib.frames;
      segments.push({
        id: `bridge:${ib.boxId}`,
        kind: 'bridge',
        boxId: ib.boxId,
        clipNumber: ib.clipNumber,
        url: ib.url,
        fullUrl: ib.fullUrl ?? ib.url,
        sourceStartSec: 0,
        sourceEndSec: frames / FPS,
        outputStartSec: outputFrameCursor / FPS,
        outputEndSec: (outputFrameCursor + frames) / FPS,
        timelineStartFrame: ib.seamFrame,
        timelineFrames: 0,
        movesTimeline: false,
      });
      segmentMeta.push(null);
      clock.push([outputFrameCursor, frames, ib.seamFrame, 0]);
      segmentAudioParts.push({frames, coverage: []});
      outputFrameCursor += frames;
    } else if (piece.kind === 'edit_bridge') {
      const frames = piece.end - piece.start;
      const srcStart = piece.sourceStartFrames;
      segments.push({
        id: `bridge:${piece.boxId}`,
        kind: 'bridge',
        boxId: piece.boxId,
        clipNumber: piece.clipNumber,
        url: piece.url,
        fullUrl: piece.fullUrl ?? piece.url,
        sourceStartSec: srcStart / FPS,
        sourceEndSec: (srcStart + frames) / FPS,
        outputStartSec: outputFrameCursor / FPS,
        outputEndSec: (outputFrameCursor + frames) / FPS,
        timelineStartFrame: piece.start,
        timelineFrames: frames,
        movesTimeline: true,
      });
      segmentMeta.push(null);
      clock.push([outputFrameCursor, frames, piece.start, 1]);
      // Map edit bridge coverage back to the underlying boxes for box-bound audio windows.
      const eb = piece.eb;
      const coverage = [];
      const leftEnd = Math.min(piece.end, eb.seamFrame);
      if (leftEnd > piece.start) {
        const bIdx = trackIndex.indexById.get(eb.beforeId);
        const bBox = boxes[bIdx];
        const bPlacement = trackIndex.placementById.get(eb.beforeId);
        coverage.push(buildBoxAudioCover(bBox, bPlacement, piece.start - bPlacement.start, leftEnd - piece.start));
      }
      const rightStart = Math.max(piece.start, eb.seamFrame);
      if (piece.end > rightStart) {
        const aIdx = trackIndex.indexById.get(eb.afterId);
        const aBox = boxes[aIdx];
        const aPlacement = trackIndex.placementById.get(eb.afterId);
        coverage.push(buildBoxAudioCover(aBox, aPlacement, rightStart - aPlacement.start, piece.end - rightStart));
      }
      segmentAudioParts.push({frames, coverage});
      outputFrameCursor += frames;
    } else if (piece.kind === 'box') {
      const frames = piece.end - piece.start;
      const slice = resolveBoxSourceSlice(piece.boxId, piece.start, piece.end);
      const {
        boxIdx,
        box,
        placement,
        stacked,
        spd,
        rev,
        pitchPreserve,
        spanOffset,
        srcStart,
        srcEnd,
        totalSourceFrames,
        headHandleFrames,
        tailHandleFrames,
        url,
        fullUrl,
      } = slice;
      const seenCount = boxEmitSeen.get(piece.boxId) ?? 0;
      boxEmitSeen.set(piece.boxId, seenCount + 1);
      const multiSpan = (boxSpanCounts.get(piece.boxId) ?? 1) > 1;
      const seg = {
        id: multiSpan && seenCount > 0 ? `box:${piece.boxId}@${spanOffset}` : `box:${piece.boxId}`,
        kind: 'box',
        boxId: piece.boxId,
        clipNumber: boxIdx + 1,
        url,
        fullUrl,
        sourceStartSec: srcStart / FPS,
        sourceEndSec: srcEnd / FPS,
        sourceDurationSec: totalSourceFrames / FPS,
        outputStartSec: outputFrameCursor / FPS,
        outputEndSec: (outputFrameCursor + frames) / FPS,
        timelineStartFrame: piece.start,
        timelineFrames: frames,
        movesTimeline: true,
      };
      if (!stacked && spd !== 1.0) seg.playbackRate = spd;
      if (!stacked && rev) seg.reverse = true;
      if (!stacked && !box.freeze && !pitchPreserve) seg.audioPitchPreserve = false;
      const cropX = clipCropX(box);
      if (cropX !== 0) seg.cropX = cropX;
      const boxGrade = normalizeColorGrade(box.color_grade);
      if (boxGrade && isColorGradeActive(boxGrade)) seg.colorGrade = boxGrade;
      if (piece.soundId && piece.soundId !== piece.boxId) {
        const soundBridges = editBridgesByBoxId.get(piece.soundId);
        const soundReplacedByBridge = Boolean(
          soundBridges && soundBridges.some((eb) => eb.ebStart < piece.end && eb.ebEnd > piece.start),
        );
        const soundSlice = soundReplacedByBridge
          ? null
          : resolveBoxSourceSlice(piece.soundId, piece.start, piece.end);
        if (!soundSlice || (!soundSlice.stacked && soundSlice.rev)) {
          hasOverlapAudioApprox = true;
        } else {
          const audioSource = {
            boxId: piece.soundId,
            url: soundSlice.url,
            fullUrl: soundSlice.fullUrl,
            sourceStartSec: soundSlice.srcStart / FPS,
            sourceEndSec: soundSlice.srcEnd / FPS,
            sourceDurationSec: soundSlice.totalSourceFrames / FPS,
            outputStartSec: seg.outputStartSec,
            outputEndSec: seg.outputEndSec,
          };
          if (!soundSlice.stacked && soundSlice.spd !== 1.0) audioSource.playbackRate = soundSlice.spd;
          if (!soundSlice.stacked && !soundSlice.box.freeze && !soundSlice.pitchPreserve) {
            audioSource.audioPitchPreserve = false;
          }
          seg.audioSource = audioSource;
        }
      }
      segments.push(seg);
      segmentMeta.push({
        isFirstSpan: spanOffset === 0 && seenCount === 0,
        headHandleFrames,
        tailHandleFrames,
      });
      clock.push([outputFrameCursor, frames, piece.start, 1]);
      segmentAudioParts.push({frames, coverage: [buildBoxAudioCover(box, placement, spanOffset, frames)]});
      outputFrameCursor += frames;
    } else {
      const frames = piece.end - piece.start;
      segments.push({
        id: `gap:${piece.start}`,
        kind: 'gap',
        boxId: null,
        clipNumber: null,
        url: null,
        sourceStartSec: 0,
        sourceEndSec: frames / FPS,
        outputStartSec: outputFrameCursor / FPS,
        outputEndSec: (outputFrameCursor + frames) / FPS,
        timelineStartFrame: piece.start,
        timelineFrames: frames,
        movesTimeline: true,
      });
      segmentMeta.push(null);
      clock.push([outputFrameCursor, frames, piece.start, 1]);
      segmentAudioParts.push({frames, coverage: [{box: null, first: 0, frames}]});
      outputFrameCursor += frames;
    }
  }

  // 6. Apply 1-frame loop-to-start trim on the final segment when the final box is included.
  let loopTrimApplied = false;
  if (!stoppedEarly && segments.length > 0 && isLoopTrimActive(state, trackIndex)) {
    const lastSeg = segments[segments.length - 1];
    const lastRow = clock[clock.length - 1];
    const lastPart = segmentAudioParts[segmentAudioParts.length - 1];
    if (lastRow && lastRow[3] === 1) {
      if (lastRow[1] > 1) {
        const lastRate = Number.isFinite(Number(lastSeg.playbackRate)) && Number(lastSeg.playbackRate) > 0
          ? Number(lastSeg.playbackRate)
          : 1;
        lastRow[1] -= 1;
        if (lastSeg.reverse) {
          lastSeg.sourceStartSec = Math.min(lastSeg.sourceEndSec, lastSeg.sourceStartSec + lastRate / FPS);
        } else {
          lastSeg.sourceEndSec = Math.max(lastSeg.sourceStartSec, lastSeg.sourceEndSec - lastRate / FPS);
        }
        lastSeg.outputEndSec = Math.max(lastSeg.outputStartSec, lastSeg.outputEndSec - 1 / FPS);
        lastSeg.timelineFrames = Math.max(0, lastSeg.timelineFrames - 1);
        if (lastSeg.audioSource) {
          const audioRate = Number.isFinite(Number(lastSeg.audioSource.playbackRate)) && Number(lastSeg.audioSource.playbackRate) > 0
            ? Number(lastSeg.audioSource.playbackRate)
            : 1;
          lastSeg.audioSource.sourceEndSec = Math.max(
            lastSeg.audioSource.sourceStartSec,
            lastSeg.audioSource.sourceEndSec - audioRate / FPS,
          );
          lastSeg.audioSource.outputEndSec = lastSeg.outputEndSec;
        }
        lastPart.frames -= 1;
        if (lastPart.coverage.length) {
          const cov = lastPart.coverage[lastPart.coverage.length - 1];
          if (cov.frames > 1) cov.frames -= 1;
        }
        outputFrameCursor -= 1;
        loopTrimApplied = true;
      } else if (segments.length > 1 && lastRow[1] === 1) {
        segments.pop();
        segmentMeta.pop();
        clock.pop();
        segmentAudioParts.pop();
        outputFrameCursor -= 1;
        loopTrimApplied = true;
      }
    }
  }

  const enabledBoxCount = boxes.filter((b) => b?.disabled !== true).length;
  const totalBoxes = enabledBoxCount;
  const renderedBoxes = coveredBoxIds.size;
  const mode = renderedBoxes === 0 ? 'none' : (!stoppedEarly && renderedBoxes === enabledBoxCount) ? 'full' : 'so_far';
  const totalFrames = outputFrameCursor;
  const totalDuration = totalFrames / FPS;

  // 7. Resolve active audio cut transitions (J-cut, L-cut, raised-cosine crossfade) on adjacent box boundaries.
  const activeBridgeBoxes = new Set();
  for (const bridge of Array.isArray(state.bridges) ? state.bridges : []) {
    if (bridge && bridge.before && bridge.bypass !== true) {
      activeBridgeBoxes.add(bridge.before);
    }
  }
  const activeCutByBefore = new Map();
  for (const tr of keptCutTransitions(state)) {
    if (isCutTransitionAudioActive(tr)) activeCutByBefore.set(tr.before, tr);
  }
  const cutTransitions = [];
  if (activeCutByBefore.size > 0 && segments.length > 1) {
    const spf = CUT_AUDIO_SAMPLE_RATE / FPS;
    const origStarts = segments.map((s) => Math.round(s.outputStartSec * CUT_AUDIO_SAMPLE_RATE));
    const origEnds = segments.map((s) => Math.round(s.outputEndSec * CUT_AUDIO_SAMPLE_RATE));
    const cuts = [...origStarts, origEnds[origEnds.length - 1]];
    const candidates = [];
    for (let i = 1; i < segments.length; i += 1) {
      const prevSeg = segments[i - 1];
      const currSeg = segments[i];
      const prevMeta = segmentMeta[i - 1];
      const currMeta = segmentMeta[i];
      if (!prevSeg || !currSeg || prevSeg.kind !== 'box' || currSeg.kind !== 'box') continue;
      if (prevSeg.audioSource || currSeg.audioSource) {
        const prevSoundId = prevSeg.audioSource?.boxId ?? prevSeg.boxId;
        const currSoundId = currSeg.audioSource?.boxId ?? currSeg.boxId;
        if (prevSoundId && currSoundId && prevSoundId !== currSoundId && !activeBridgeBoxes.has(currSoundId)) {
          const prevSoundIdx = trackIndex.indexById.get(prevSoundId);
          const currSoundIdx = trackIndex.indexById.get(currSoundId);
          if (prevSoundIdx != null && currSoundIdx != null
            && tracks.previousIndex(state, currSoundIdx, true, trackIndex) === prevSoundIdx
            && activeCutByBefore.has(currSoundId)) {
            hasOverlapAudioApprox = true;
          }
        }
        continue;
      }
      if (!currMeta?.isFirstSpan) continue;
      if (activeBridgeBoxes.has(currSeg.boxId)) continue;
      const prevIdx = trackIndex.indexById.get(prevSeg.boxId);
      const currIdx = trackIndex.indexById.get(currSeg.boxId);
      if (prevIdx == null || currIdx == null) continue;
      if (tracks.previousIndex(state, currIdx, true, trackIndex) !== prevIdx) continue;
      const tr = activeCutByBefore.get(currSeg.boxId);
      if (!tr) continue;
      const prevVisSamples = Math.max(0, origEnds[i - 1] - cuts[i - 1]);
      const currVisSamples = Math.max(0, origEnds[i] - origStarts[i]);
      const resolved = resolveAudioCut(
        tr.audio_offset,
        tr.audio_crossfade,
        prevVisSamples / spf,
        currVisSamples / spf,
        prevMeta?.tailHandleFrames ?? 0,
        currMeta?.headHandleFrames ?? 0,
      );
      if (resolved.shiftSamples === 0 && resolved.fadeSamples === 0) continue;
      const cutPos = clamp(origStarts[i] + resolved.shiftSamples, cuts[i - 1], origEnds[i]);
      cuts[i] = cutPos;
      candidates.push({i, prevSeg, currSeg, tr, resolved, cutPos});
    }
    for (const cand of candidates) {
      const {i, resolved, cutPos} = cand;
      const leftCap = Math.max(0, cutPos - cuts[i - 1]);
      const rightCap = Math.max(0, cuts[i + 1] - cutPos);
      cand.fadeL = Math.min(resolved.fadeLeftSamples, leftCap);
      cand.fadeR = Math.min(resolved.fadeRightSamples, rightCap);
    }
    // Keep adjacent cut crossfade windows disjoint (`fadeEnd[k] <= fadeStart[k + 1]`).
    for (let k = 0; k < candidates.length - 1; k += 1) {
      const leftCand = candidates[k];
      const rightCand = candidates[k + 1];
      if (rightCand.i !== leftCand.i + 1) continue;
      const spanMid = Math.max(0, rightCand.cutPos - leftCand.cutPos);
      const r = leftCand.fadeR;
      const l = rightCand.fadeL;
      if (r > 0 && l > 0 && r + l > spanMid) {
        const newR = Math.floor((spanMid * r) / (r + l));
        const newL = Math.min(l, spanMid - newR);
        leftCand.fadeR = newR;
        rightCand.fadeL = newL;
      }
    }
    for (const cand of candidates) {
      const {i, prevSeg, currSeg, tr, resolved, cutPos} = cand;
      let fadeL = cand.fadeL;
      let fadeR = cand.fadeR;
      if (fadeL + fadeR < 2) {
        fadeL = 0;
        fadeR = 0;
      }
      const shiftSamples = cutPos - origStarts[i];
      const fadeSamples = fadeL + fadeR;
      if (shiftSamples === 0 && fadeSamples === 0) continue;
      const cutSec = origStarts[i] / CUT_AUDIO_SAMPLE_RATE;
      const audioCutSec = cutPos / CUT_AUDIO_SAMPLE_RATE;
      const fadeStartSec = (cutPos - fadeL) / CUT_AUDIO_SAMPLE_RATE;
      const fadeEndSec = (cutPos + fadeR) / CUT_AUDIO_SAMPLE_RATE;
      const windowStartSec = Math.min(cutSec, fadeStartSec);
      const windowEndSec = Math.max(cutSec, fadeEndSec);
      const entry = {
        boundaryIndex: i,
        prevIndex: i - 1,
        currIndex: i,
        prevBoxId: prevSeg.boxId,
        currBoxId: currSeg.boxId,
        before: tr.before,
        audioOffsetFrames: tr.audio_offset,
        audioCrossfadeFrames: tr.audio_crossfade,
        cutSec,
        audioCutSec,
        fadeStartSec,
        fadeEndSec,
        windowStartSec,
        windowEndSec,
        shiftSec: shiftSamples / CUT_AUDIO_SAMPLE_RATE,
        fadeSec: fadeSamples / CUT_AUDIO_SAMPLE_RATE,
        fadeLeftSec: fadeL / CUT_AUDIO_SAMPLE_RATE,
        fadeRightSec: fadeR / CUT_AUDIO_SAMPLE_RATE,
        usedHandleSec: resolved.usedHandleSec,
      };
      cutTransitions.push(entry);
      currSeg.audioTransition = entry;
    }
  }

  const hasOverlapApprox = Boolean(
    hasOverlapAudioApprox
    || (
      tracks.enabled(state)
      && Array.isArray(state.overlap_switches)
      && state.overlap_switches.some((sw) => (Number(sw?.fade) || 0) > 0
        && (coveredBoxIds.has(sw.from) || coveredBoxIds.has(sw.to)))
    ),
  );

  // 8. Resolve in_full_video soundtracks & output playback windows.
  const hasMarkedAudio = Array.isArray(state.audio_clips)
    && state.audio_clips.some((clip) => clip && clip.in_full_video === true);
  const canUseTimelineParts = !tracks.enabled(state) && mode === 'full' && enabledBoxCount === boxes.length
    && !hasPendingBridge && editBridges.length === 0 && !loopTrimApplied;
  const audioParts = hasMarkedAudio && canUseTimelineParts ? timelineAudioParts(state) : segmentAudioParts;
  const {audioTracks, replacesClipAudio} = hasMarkedAudio
    ? buildAudioTracks(state, status, toFullUrl, trackIndex, audioParts, totalDuration, canUseTimelineParts)
    : {audioTracks: [], replacesClipAudio: false};

  // 9. Deterministic signature for live updatePlaylist() diffing.
  const keyParts = [
    `${mode}|${replacesClipAudio ? 1 : 0}|${hasOverlapApprox ? 1 : 0}|${hasPendingBridge ? 1 : 0}|`,
  ];
  for (let i = 0; i < segments.length; i++) {
    const s = segments[i];
    if (i > 0) keyParts.push(';');
    const as = s.audioSource;
    const audioKey = as
      ? `|as:${as.boxId}|${as.url ?? ''}|${Math.round(as.sourceStartSec * 10000)}|${Math.round(as.sourceEndSec * 10000)}|`
        + `${Math.round((Number(as.playbackRate) || 1) * 10000)}|${as.audioPitchPreserve === false ? 0 : 1}`
      : '';
    keyParts.push(
      `${s.id}|${s.kind}|${s.url ?? ''}|${Math.round(s.sourceStartSec * 10000)}|${Math.round(s.sourceEndSec * 10000)}|`
      + `${Math.round(s.outputStartSec * 10000)}|${Math.round(s.outputEndSec * 10000)}|${s.timelineStartFrame}|${s.timelineFrames}|${s.movesTimeline ? 1 : 0}|`
      + `${Math.round((Number(s.playbackRate) || 1) * 10000)}|${s.reverse ? 1 : 0}|${s.audioPitchPreserve === false ? 0 : 1}${audioKey}`,
    );
  }
  keyParts.push('||');
  for (let i = 0; i < audioTracks.length; i++) {
    const t = audioTracks[i];
    if (i > 0) keyParts.push(';');
    keyParts.push(
      `${t.slot}|${t.url}|${Math.round((t.gainDb ?? 0) * 1000)}|${Math.round((t.fadeInSec ?? 0) * 10000)}|${Math.round((t.fadeOutSec ?? 0) * 10000)}|`,
    );
    const kfs = t.volumeKeyframes;
    if (kfs && kfs.length) {
      for (let j = 0; j < kfs.length; j++) {
        const kf = kfs[j];
        if (j > 0) keyParts.push(',');
        keyParts.push(`${Math.round(kf.tSec * 10000)}:${Math.round(kf.gainDb * 1000)}`);
      }
    }
    keyParts.push(
      `|${Math.round((t.spanStartSec ?? 0) * 10000)}:${Math.round((t.spanEndSec ?? 0) * 10000)}|`
      + `${t.muted ? 1 : 0}|${t.solo ? 1 : 0}|`,
    );
    const wins = t.windows;
    for (let j = 0; j < wins.length; j++) {
      const w = wins[j];
      if (j > 0) keyParts.push(',');
      keyParts.push(
        `${Math.round(w.outputStartSec * 10000)}:${Math.round(w.outputEndSec * 10000)}:${Math.round(w.sourceStartSec * 10000)}`,
      );
    }
  }
  keyParts.push('||');
  for (let i = 0; i < cutTransitions.length; i++) {
    const ct = cutTransitions[i];
    if (i > 0) keyParts.push(';');
    keyParts.push(
      `${ct.boundaryIndex}|${ct.before}|${ct.audioOffsetFrames}|${ct.audioCrossfadeFrames}|`
      + `${Math.round(ct.shiftSec * 100000)}|${Math.round(ct.fadeStartSec * 100000)}:${Math.round(ct.fadeEndSec * 100000)}`,
    );
  }
  const key = keyParts.join('');

  const lookLut = normalizeLookLut(state?.look_lut);
  return {
    mode,
    segments,
    audioTracks,
    cutTransitions,
    replacesClipAudio,
    totalDuration,
    totalFrames,
    renderedBoxes,
    totalBoxes,
    hasOverlapApprox,
    hasPendingBridge,
    ...(lookLut ? {lookLut} : {}),
    clock,
    key,
  };
}

// ============================================================================
// Dual-<video> Sequential Player Controller
// ============================================================================

function setMediaSrc(el, url) {
  if (!el) return;
  if (el.getAttribute('src') === url) return;
  const isNative = typeof HTMLMediaElement !== 'undefined' && el instanceof HTMLMediaElement;
  if (isNative) {
    el.src = url;
  } else {
    const desc = Object.getOwnPropertyDescriptor(el, 'src');
    if (desc && typeof desc.set === 'function') {
      el.src = url;
    } else {
      el.setAttribute('src', url);
      el.src = url;
    }
  }
}

function releaseMediaElement(el) {
  if (!el) return;
  el.pause?.();
  el.removeAttribute('src');
  const isNative = typeof HTMLMediaElement !== 'undefined' && el instanceof HTMLMediaElement;
  if (!isNative) {
    const desc = Object.getOwnPropertyDescriptor(el, 'src');
    if (desc && !desc.set && !desc.get) delete el.src;
  }
  el.load?.();
}

function safeSetCurrentTime(el, sec) {
  if (!el || !Number.isFinite(sec)) return;
  try {
    el.currentTime = Math.max(0, sec);
  } catch { /* ignore browsers throwing before loadedmetadata */ }
}

function safePlay(el) {
  if (!el || typeof el.play !== 'function') return;
  try {
    const res = el.play();
    if (res && typeof res.catch === 'function') res.catch(() => {});
  } catch { /* ignore autoplay policy rejections */ }
}

function scheduleRaf(cb) {
  if (typeof globalThis.requestAnimationFrame === 'function') {
    return {kind: 'raf', id: globalThis.requestAnimationFrame(cb)};
  }
  const timer = setTimeout(() => cb(performance.now()), 16);
  timer.unref?.();
  return {kind: 'timeout', id: timer};
}

function cancelRaf(handle) {
  if (!handle) return;
  if (handle.kind === 'raf' && typeof globalThis.cancelAnimationFrame === 'function') {
    globalThis.cancelAnimationFrame(handle.id);
  } else {
    clearTimeout(handle.id);
  }
}

const SCRUB_SETTLE_MS = 120;
const SCRUB_GRAIN_DURATION_SEC = 0.06;
const SCRUB_MIN_GRAIN_SEC = 0.005;
const SCRUB_FADE_OUT_SEC = 0.004;
const SCRUB_THROTTLE_MS = 35;
const SCRUB_BUFFER_CACHE_LIMIT = 12;
const SCRUB_MAX_CONCURRENT_FETCHES = 2;
const SCRUB_HANN_POINTS = 17;
const SCRUB_HANN_WINDOW = (() => {
  const curve = new Float32Array(SCRUB_HANN_POINTS);
  for (let i = 0; i < SCRUB_HANN_POINTS; i++) {
    if (i === 0 || i === SCRUB_HANN_POINTS - 1) {
      curve[i] = 0;
    } else {
      curve[i] = 0.5 * (1 - Math.cos((2 * Math.PI * i) / (SCRUB_HANN_POINTS - 1)));
    }
  }
  return curve;
})();

export class SequencePlayer {
  constructor(playlist, options = {}) {
    ensureStyle();
    this.playlist = playlist ?? emptyPlaylist(0);
    this.onTimeUpdate = typeof options.onTimeUpdate === 'function' ? options.onTimeUpdate : null;
    this.onPlayStateChange = typeof options.onPlayStateChange === 'function' ? options.onPlayStateChange : null;
    this.onEnded = typeof options.onEnded === 'function' ? options.onEnded : null;
    this.onAudioLevel = typeof options.onAudioLevel === 'function' ? options.onAudioLevel : null;
    this.onPlaybackResolutionChange = typeof options.onPlaybackResolutionChange === 'function'
      ? options.onPlaybackResolutionChange : null;
    this.onViewerPrefsChange = typeof options.onViewerPrefsChange === 'function' ? options.onViewerPrefsChange : null;
    this.onViewerTransformChange = typeof options.onViewerTransformChange === 'function'
      ? options.onViewerTransformChange
      : null;
    this.isViewerInteractionBlocked = typeof options.isViewerInteractionBlocked === 'function'
      ? options.isViewerInteractionBlocked
      : null;

    const width = Number.isInteger(options.width) && options.width > 0 ? options.width : DEFAULT_VIDEO_WIDTH;
    const height = Number.isInteger(options.height) && options.height > 0 ? options.height : DEFAULT_VIDEO_HEIGHT;
    this._defaultWidth = width;
    this._defaultHeight = height;
    this._viewportController = null;

    this._playing = false;
    this._destroyed = false;
    this._loop = Boolean(options.loop);
    this._muted = Boolean(options.muted);
    this._audioScrubbing = Boolean(options.audioScrubbing);
    this._volume = Number.isFinite(Number(options.volume)) ? clamp(Number(options.volume), 0, 1) : 1;
    this._playbackRate = Number.isFinite(Number(options.playbackRate)) && Number(options.playbackRate) > 0
      ? clamp(Number(options.playbackRate), 0.25, 4) : 1;
    this._playbackResolution = normalizePlaybackResolution(options.playbackResolution);

    this._outputTime = 0;
    this._activeIndex = -1;
    this._activeSlotIdx = 0;
    this._standbyMeta = null;
    this._trailingCutTransition = null;
    this._scheduledEnvelopeKey = null;
    this._pendingActiveSeek = null;
    this._region = null;
    this._rafHandle = null;
    this._scrubRafHandle = null;
    this._scrubPendingTarget = null;
    this._scrubSettleTimer = null;
    this._scrubDeferredTarget = null;
    this._scrubbing = false;
    this._gapAnchorPerfMs = 0;
    this._gapAnchorTime = 0;
    this._revAnchorPerfMs = 0;
    this._revAnchorTime = 0;
    this._lastAudioSyncMs = -Infinity;
    this._audioElements = new Map();
    this._audioNodes = new Map();
    this._videoNodes = new Map();
    this._cachedAudioTracks = [];
    this._cachedAudioTracksBySlot = new Map();
    this._anyAudioSolo = false;
    this._hasActiveAudioFades = false;
    this._audioMixDirty = true;
    this._audioLastApplied = new Map();
    this._lastGainValues = new WeakMap();
    this._masterWindowHints = new Map();
    this._syncWindowHints = new Map();
    this._audioCtx = null;
    this._mixBus = null;
    this._masterGain = null;
    this._splitter = null;
    this._analysers = null;
    this._meterBuffers = null;
    this._webAudioArmed = false;
    this._webAudioUnavailable = false;
    this._scrubAudioCache = new Map();
    this._scrubAudioPending = new Map();
    this._scrubAudioFailed = new Set();
    this._activeScrubGrains = new Set();
    this._lastScrubGrainMs = -Infinity;
    this._scrubPlaylistEpoch = 0;
    this._slotListeners = [];
    this._failedProxyUrls = new Set();
    this._gradeOverrides = new Map();
    this._lookLutOverride = undefined;
    this._gradeBypass = false;
    this._lutCache = new Map();
    this._fetchImpl = typeof options.fetchImpl === 'function'
      ? options.fetchImpl
      : (typeof fetch === 'function' ? fetch.bind(globalThis) : null);

    // Build DOM: .h3csp-root > (.h3csp-stage + .h3csp-controls + hidden .h3csp-audio-bin)
    this.root = document.createElement('div');
    this.root.className = 'h3csp-root';
    this.root.dataset.view = 'full';
    this.dataset = this.root.dataset;

    this._stage = document.createElement('div');
    this._stage.className = 'h3csp-stage';
    const onStageClick = () => {
      if (this._viewportController?.consumeSuppressedStageClick()) return;
      if (this._isPanInteractionBlocked()) return;
      if (this._playing) this.pause();
      else this.play();
    };
    this._stage.addEventListener('click', onStageClick);
    this._slotListeners.push([this._stage, 'click', onStageClick]);

    // Transform viewport layer wrapping video slots, gap overlay, and framing guides SVG.
    this._viewport = document.createElement('div');
    this._viewport.className = 'h3csp-viewport';

    // Strictly 2 <video> elements (active + standby preloader) with explicit integer width/height.
    this._slots = [this._createVideoSlot(width, height, true), this._createVideoSlot(width, height, false)];
    this._gradeCanvas = document.createElement('canvas');
    this._gradeCanvas.className = 'h3csp-grade-canvas';
    this._gradeCanvas.hidden = true;
    this._gradeCanvas.setAttribute('aria-hidden', 'true');
    this._gradeRenderer = new WebGL2ColorGradeRenderer(this._gradeCanvas, {
      onContextLost: () => this.renderColorGradeFrame(),
      onContextRestored: () => this.renderColorGradeFrame(),
    });
    this._lutFailedAt = new Map();
    this._gapOverlay = document.createElement('div');
    this._gapOverlay.className = 'h3csp-gap-overlay';
    this._gapOverlay.hidden = true;

    this._guidesSvg = createGuideSvgElement('h3csp-guides');

    this._viewport.append(this._slots[0], this._slots[1], this._gradeCanvas, this._gapOverlay, this._guidesSvg);
    this._stage.append(this._viewport);

    this._cropXOverride = null;
    this._getActiveCropX = typeof options.getActiveCropX === 'function' ? options.getActiveCropX : null;

    this._viewportController = new StageViewportController({
      root: this.root,
      stage: this._stage,
      getTransformTargets: () => [this._viewport],
      getGuideTargets: () => {
        const dims = this._activeVideoDims();
        return [{
          svg: this._guidesSvg,
          container: this._stage,
          videoWidth: dims.width,
          videoHeight: dims.height,
        }];
      },
      getActiveVideoDims: () => this._activeVideoDims(),
      getActiveCropX: () => this._activeCropX(),
      defaultWidth: width,
      defaultHeight: height,
      viewerZoom: options.viewerZoom,
      viewerGuide: options.viewerGuide,
      isInteractionBlocked: () => this._isPanInteractionBlocked(),
      onTransformChange: (info) => this.onViewerTransformChange?.(info),
      onPrefsChange: (prefs) => this.onViewerPrefsChange?.(prefs),
      observeFullscreen: false,
    });

    // Compact unified control bar
    this._controls = document.createElement('div');
    this._controls.className = 'h3csp-controls';

    this._playBtn = document.createElement('button');
    this._playBtn.type = 'button';
    this._playBtn.className = 'h3csp-btn h3csp-play';
    syncToggleButton(this._playBtn, {
      pressed: false,
      label: 'Play',
      title: 'Play',
      iconKey: 'play',
      createIcon: icon,
    });
    bindActionButton(this._playBtn, () => {
      if (this._playing) this.pause();
      else this.play();
    });

    this._scrubberWrap = document.createElement('div');
    this._scrubberWrap.className = 'h3csp-scrubber-wrap';
    this._ticksEl = document.createElement('div');
    this._ticksEl.className = 'h3csp-ticks';
    this._scrubber = document.createElement('input');
    this._scrubber.type = 'range';
    this._scrubber.className = 'h3csp-scrubber';
    this._scrubber.min = '0';
    this._scrubber.max = String(this.duration);
    this._scrubber.step = String(1 / FPS);
    this._scrubber.value = '0';
    this._scrubber.setAttribute('aria-label', 'Seek timeline');
    const onScrubInput = () => {
      this._scheduleScrubSeek(Number(this._scrubber.value), { audition: true });
    };
    const onScrubChange = () => {
      const target = Number(this._scrubber.value);
      this._cancelPendingScrub();
      if (Number.isFinite(target)) this.seek(target, { audition: true });
    };
    const onScrubKeyDown = (event) => {
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      const key = event.key;
      let target = null;
      const jump = event.shiftKey ? 5 : 1;
      if (key === 'ArrowRight' || key === 'ArrowUp') target = clamp(this._outputTime + jump, 0, this.duration);
      else if (key === 'ArrowLeft' || key === 'ArrowDown') target = clamp(this._outputTime - jump, 0, this.duration);
      else if (key === 'PageUp') target = clamp(this._outputTime + 5, 0, this.duration);
      else if (key === 'PageDown') target = clamp(this._outputTime - 5, 0, this.duration);
      else if (key === 'Home') target = 0;
      else if (key === 'End') target = this.duration;
      if (target == null) return;
      event.preventDefault?.();
      event.stopPropagation?.();
      this._cancelPendingScrub();
      this.seek(target, { audition: true });
    };
    this._scrubber.addEventListener('input', onScrubInput);
    this._scrubber.addEventListener('change', onScrubChange);
    this._scrubber.addEventListener('keydown', onScrubKeyDown);
    this._slotListeners.push(
      [this._scrubber, 'input', onScrubInput],
      [this._scrubber, 'change', onScrubChange],
      [this._scrubber, 'keydown', onScrubKeyDown],
    );
    this._scrubberWrap.append(this._ticksEl, this._scrubber);

    this._timeEl = document.createElement('span');
    this._timeEl.className = 'h3csp-time';

    this._clipEl = document.createElement('span');
    this._clipEl.className = 'h3csp-clip';

    this._resolutionSelect = document.createElement('select');
    this._resolutionSelect.className = 'h3csp-resolution';
    this._resolutionSelect.setAttribute('aria-label', 'Playback resolution');
    this._resolutionSelect.title = 'Playback resolution (Full, Half, or Quarter proxy)';
    for (const [value, label] of [['full', 'Full'], ['half', 'Half'], ['quarter', 'Quarter']]) {
      const opt = document.createElement('option');
      opt.value = value;
      opt.textContent = label;
      this._resolutionSelect.append(opt);
    }
    this._syncResolutionControl();
    const onResolutionChange = () => {
      const next = normalizePlaybackResolution(this._resolutionSelect.value);
      if (next === this._playbackResolution) {
        this._syncResolutionControl();
        return;
      }
      this._playbackResolution = next;
      this._syncResolutionControl();
      this.onPlaybackResolutionChange?.(next);
    };
    this._resolutionSelect.addEventListener('change', onResolutionChange);
    this._slotListeners.push([this._resolutionSelect, 'change', onResolutionChange]);

    this._zoomSelect = this._viewportController.zoomSelect;
    this._zoomCustomOption = this._viewportController.zoomCustomOption;
    this._guideSelect = this._viewportController.guideSelect;

    this._scopesDrawer = new VideoScopesDrawer({
      storageNamespace: 'sequence',
      compareMode: false,
      getSources: () => this._getScopeSources(),
      isPlaying: () => this._playing,
      onToggle: () => {
        this._syncScopesButton();
        this.syncViewerLayout();
      },
    });

    this._scopesBtn = document.createElement('button');
    this._scopesBtn.type = 'button';
    this._scopesBtn.className = 'h3csp-btn h3csp-scopes';
    this._scopesBtn.setAttribute('aria-controls', this._scopesDrawer.id);
    const scopesLabel = document.createElement('span');
    scopesLabel.textContent = 'Scopes';
    this._scopesBtn.append(icon('scopes'), scopesLabel);
    this._syncScopesButton();
    bindActionButton(this._scopesBtn, () => {
      this.toggleScopes();
    });

    this._captureBtn = document.createElement('button');
    this._captureBtn.type = 'button';
    this._captureBtn.className = 'h3csp-btn h3csp-capture';
    this._captureBtn.setAttribute('aria-label', 'Match and capture frame');
    this._captureBtn.title = 'Match Frame & Playhead Capture (F)';
    this._captureBtn.append(icon('camera'));
    this._captureBtn.addEventListener('click', (ev) => {
      ev.preventDefault?.();
      ev.stopPropagation?.();
      openSequencePlayerFrameCapture(this, this._captureBtn);
    });

    this._muteBtn = document.createElement('button');
    this._muteBtn.type = 'button';
    this._muteBtn.className = 'h3csp-btn h3csp-mute';
    syncToggleButton(this._muteBtn, {
      pressed: this._muted,
      label: 'Mute',
      title: this._muted ? 'Unmute' : 'Mute',
      iconKey: this._muted ? 'soundOff' : 'sound',
      createIcon: icon,
      activeClass: 'is-muted',
    });
    bindActionButton(this._muteBtn, () => {
      this.muted = !this._muted;
    });

    this._fullscreenBtn = document.createElement('button');
    this._fullscreenBtn.type = 'button';
    this._fullscreenBtn.className = 'h3csp-btn h3csp-fullscreen';
    this._syncFullscreenButton();
    bindActionButton(this._fullscreenBtn, () => {
      if (this._isFullscreen()) {
        document.exitFullscreen?.();
      } else {
        this.root.requestFullscreen?.();
      }
    });

    this._onFullscreenChange = () => {
      if (this._destroyed) return;
      this._syncFullscreenButton();
      this.syncViewerLayout();
    };
    if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
      document.addEventListener('fullscreenchange', this._onFullscreenChange);
    }

    this._controls.append(
      this._playBtn,
      this._scrubberWrap,
      this._timeEl,
      this._clipEl,
      this._resolutionSelect,
      this._zoomSelect,
      this._guideSelect,
      this._scopesBtn,
      this._captureBtn,
      this._muteBtn,
      this._fullscreenBtn,
    );

    this._audioBin = document.createElement('div');
    this._audioBin.className = 'h3csp-audio-bin';
    this._audioBin.hidden = true;

    this.root.append(this._stage, this._controls, this._scopesDrawer.root, this._audioBin);
    registerSequencePlayer(this);

    this._syncAudioElements();
    this._renderTicks();
    if (this.playlist.segments.length > 0) {
      this._seekInternal(0, {fromRegion: true, emit: false});
    } else {
      this._syncControls();
    }
    this._viewportController?.syncControls();
    this.syncViewerLayout();
  }

  _createVideoSlot(width, height, isActive) {
    const video = document.createElement('video');
    video.className = `h3csp-video ${isActive ? 'h3csp-active' : 'h3csp-standby'}`;
    video.playsInline = true;
    video.controls = false;
    video.muted = !isActive;
    video.preload = isActive ? 'auto' : 'none';
    video.setAttribute('width', String(width));
    video.setAttribute('height', String(height));

    const onLoadedMetadata = () => {
      if (video.videoWidth > 0 && video.videoHeight > 0) {
        video.setAttribute('width', String(video.videoWidth));
        video.setAttribute('height', String(video.videoHeight));
      }
      if (video === this._activeSlot() && this._pendingActiveSeek != null) {
        const target = this._pendingActiveSeek;
        this._pendingActiveSeek = null;
        safeSetCurrentTime(video, target);
      } else if (video === this._standbySlot() && this._standbyMeta
        && video.getAttribute('src') === this._standbyMeta.url) {
        safeSetCurrentTime(video, this._standbyMeta.sourceStartSec);
      }
      if (video === this._activeSlot() && !this._destroyed) {
        this.syncViewerLayout();
      }
    };
    const onReady = () => {
      if (video === this._activeSlot()) {
        this._maybePreloadStandby();
        this.renderColorGradeFrame();
        this._scopesDrawer?.sampleNow();
      }
    };
    const onSeeked = () => {
      if (video === this._activeSlot() && !this._destroyed) {
        this._scopesDrawer?.sampleNow();
      }
    };
    const onFrameUpdate = () => {
      if (video === this._activeSlot() && !this._destroyed) {
        this.renderColorGradeFrame();
      }
    };
    video.addEventListener('seeked', onFrameUpdate);
    video.addEventListener('timeupdate', onFrameUpdate);
    this._slotListeners.push([video, 'seeked', onFrameUpdate], [video, 'timeupdate', onFrameUpdate]);
    const onEnded = () => {
      if (video === this._activeSlot() && this._playing && !this._destroyed) {
        const segments = this.playlist?.segments ?? [];
        const seg = segments[this._activeIndex];
        const hasNext = this._activeIndex >= 0 && this._activeIndex + 1 < segments.length;
        const atRegionEnd = Boolean(this._region && seg && seg.outputEndSec >= this._region.end - REGION_END_EPSILON_SEC);
        if (seg && seg.kind !== 'gap' && hasNext && !atRegionEnd) {
          const masterAudioTime = this._masterAudioOutputTime();
          if (masterAudioTime != null && masterAudioTime < seg.outputEndSec - 0.005
            && (seg.outputEndSec - masterAudioTime) <= AUDIO_BOUNDARY_HOLD_MAX_SEC) {
            this._outputTime = clamp(masterAudioTime, seg.outputStartSec, seg.outputEndSec);
            this._startTick();
            return;
          }
        }
        if (seg && seg.kind !== 'gap') {
          this._outputTime = seg.outputEndSec;
        }
        this._advanceSegment();
        if (this._playing) this._startTick();
      }
    };
    const onError = () => {
      if (this._destroyed) return;
      const currentSrc = video.getAttribute('src') || '';
      if (!currentSrc) return;
      if (video === this._activeSlot()) {
        const seg = this.playlist?.segments?.[this._activeIndex];
        if (!seg || seg.kind === 'gap' || !seg.fullUrl || currentSrc === seg.fullUrl) return;
        if (seg.url && currentSrc === seg.url) {
          this._failedProxyUrls.add(seg.url);
        }
        const targetSourceSec = this._pendingActiveSeek
          ?? this._segOutputToSource(seg, Math.max(0, this._outputTime - seg.outputStartSec));
        this._pendingActiveSeek = targetSourceSec;
        setMediaSrc(video, seg.fullUrl);
        safeSetCurrentTime(video, targetSourceSec);
        if (this._playing && !seg.reverse) {
          safePlay(video);
        }
      } else if (video === this._standbySlot() && this._standbyMeta) {
        const rawSeg = this.playlist?.segments?.[this._standbyMeta.index];
        const seg = this._standbyMeta.role === 'overlap_audio'
          ? (this._standbyMeta.audioSource ?? rawSeg?.audioSource ?? null)
          : rawSeg;
        if (!seg || seg.kind === 'gap' || !seg.fullUrl || currentSrc === seg.fullUrl) return;
        if (seg.url && currentSrc === seg.url) {
          this._failedProxyUrls.add(seg.url);
        }
        this._standbyMeta.url = seg.fullUrl;
        setMediaSrc(video, seg.fullUrl);
        if ((video.readyState ?? 0) >= 1) safeSetCurrentTime(video, this._standbyMeta.sourceStartSec);
        if (this._playing && this._standbyMeta.role === 'overlap_audio') {
          safePlay(video);
        }
      }
    };
    video.addEventListener('loadedmetadata', onLoadedMetadata);
    video.addEventListener('loadeddata', onReady);
    video.addEventListener('canplay', onReady);
    video.addEventListener('seeked', onSeeked);
    video.addEventListener('ended', onEnded);
    video.addEventListener('error', onError);
    this._slotListeners.push([video, 'loadedmetadata', onLoadedMetadata],
      [video, 'loadeddata', onReady],
      [video, 'canplay', onReady],
      [video, 'seeked', onSeeked],
      [video, 'ended', onEnded],
      [video, 'error', onError]);
    return video;
  }

  _activeSlot() { return this._slots[this._activeSlotIdx]; }
  _standbySlot() { return this._slots[1 - this._activeSlotIdx]; }

  _segUrl(seg) {
    if (!seg) return '';
    if (seg.fullUrl && seg.url && this._failedProxyUrls.has(seg.url)) {
      return seg.fullUrl;
    }
    return seg.url ?? '';
  }

  get currentTime() { return this._outputTime; }
  set currentTime(sec) { this.seek(sec); }

  get duration() { return this.playlist?.totalDuration ?? 0; }
  get paused() { return !this._playing; }

  get playbackResolution() { return this._playbackResolution; }
  set playbackResolution(value) {
    const next = normalizePlaybackResolution(value);
    this._playbackResolution = next;
    this._syncResolutionControl();
  }

  _syncResolutionControl() {
    if (this.root?.dataset) {
      this.root.dataset.playbackResolution = this._playbackResolution;
    }
    if (!this._resolutionSelect) return;
    this._resolutionSelect.value = this._playbackResolution;
    this._resolutionSelect.classList?.toggle?.('is-proxy', this._playbackResolution !== 'full');
  }

  get playbackRate() { return this._playbackRate; }
  set playbackRate(rate) {
    const num = Number(rate);
    if (!Number.isFinite(num) || num <= 0) return;
    const prevRate = this._playbackRate;
    this._playbackRate = clamp(num, 0.25, 4);
    const seg = this.playlist?.segments?.[this._activeIndex];
    if ((seg?.kind === 'gap' || seg?.reverse) && this._playing && prevRate !== this._playbackRate) {
      const now = performance.now();
      if (seg.kind === 'gap') {
        this._gapAnchorTime = this._outputTime;
        this._gapAnchorPerfMs = now;
      } else {
        this._revAnchorTime = this._outputTime;
        this._revAnchorPerfMs = now;
      }
    }
    this._invalidateAudioMixCache();
    if (prevRate !== this._playbackRate) {
      this._cancelVideoEnvelopes();
    }
    this._applyAudioSettings();
  }

  get loop() { return this._loop; }
  set loop(value) {
    this._loop = Boolean(value);
    this._maybePreloadStandby();
  }

  get muted() { return this._muted; }
  set muted(value) {
    this._muted = Boolean(value);
    if (this._muted) this._cancelScrubGrains();
    this._invalidateAudioMixCache();
    this._applyAudioSettings();
    this._syncControls();
  }

  get audioScrubbing() { return this._audioScrubbing; }
  set audioScrubbing(value) {
    const next = Boolean(value);
    this._audioScrubbing = next;
    if (!next) this._cancelScrubGrains();
  }

  get volume() { return this._volume; }
  set volume(value) {
    const num = Number(value);
    if (!Number.isFinite(num)) return;
    this._volume = clamp(num, 0, 1);
    this._invalidateAudioMixCache();
    this._applyAudioSettings();
  }

  _isWebAudioOriginAllowed(el) {
    if (!el) return false;
    const rawUrl = String(el.currentSrc || el.getAttribute?.('src') || el.src || '').trim();
    if (!rawUrl) return false;
    if (
      (rawUrl.startsWith('/') && !rawUrl.startsWith('//'))
      || rawUrl.startsWith('./')
      || rawUrl.startsWith('../')
      || rawUrl.startsWith('blob:')
      || rawUrl.startsWith('data:')
    ) {
      return true;
    }
    const pageOrigin = globalThis.location?.origin;
    if (!pageOrigin || pageOrigin === 'null') return true;
    try {
      const parsed = new URL(rawUrl, globalThis.location?.href);
      if (parsed.origin === pageOrigin) return true;
      return Boolean(el.crossOrigin || el.getAttribute?.('crossorigin'));
    } catch {
      return false;
    }
  }

  _ensureAudioContext() {
    if (this._webAudioUnavailable) return null;
    if (this._audioCtx) return this._audioCtx;
    const AudioCtx = globalThis.AudioContext ?? globalThis.webkitAudioContext;
    if (typeof AudioCtx !== 'function') {
      this._webAudioUnavailable = true;
      return null;
    }
    try {
      const ctx = new AudioCtx();
      if (typeof ctx.createMediaElementSource !== 'function' || typeof ctx.createGain !== 'function') {
        try { void ctx.close?.()?.catch?.(() => {}); } catch { /* ignore */ }
        this._webAudioUnavailable = true;
        return null;
      }
      this._audioCtx = ctx;
      this._mixBus = null;
      this._masterGain = null;

      if (typeof ctx.createChannelSplitter === 'function' && typeof ctx.createAnalyser === 'function') {
        let mixBus = null;
        let masterGain = null;
        let splitter = null;
        let left = null;
        let right = null;
        try {
          // Pre-fader mix bus feeds the stereo meter before _masterGain applies monitor volume/mute.
          mixBus = ctx.createGain();
          masterGain = ctx.createGain();
          try {
            mixBus.channelCount = 2;
            mixBus.channelCountMode = 'explicit';
            mixBus.channelInterpretation = 'speakers';
          } catch { /* ignore read-only properties on stub nodes */ }
          splitter = ctx.createChannelSplitter(2);
          left = ctx.createAnalyser();
          right = ctx.createAnalyser();
          left.fftSize = 1024;
          right.fftSize = 1024;
          left.smoothingTimeConstant = 0;
          right.smoothingTimeConstant = 0;
          mixBus.connect(masterGain);
          masterGain.connect(ctx.destination);
          mixBus.connect(splitter);
          splitter.connect(left, 0);
          splitter.connect(right, 1);
          this._mixBus = mixBus;
          this._masterGain = masterGain;
          this._splitter = splitter;
          this._analysers = [left, right];
          const size = Math.max(256, Number(left.fftSize) || 1024);
          this._meterBuffers = [new Float32Array(size), new Float32Array(size)];
          this._invalidateAudioMixCache();
          this._setGainValue(masterGain, this._muted ? 0 : clamp(this._volume, 0, 1));
        } catch {
          try { left?.disconnect?.(); } catch { /* ignore */ }
          try { right?.disconnect?.(); } catch { /* ignore */ }
          try { splitter?.disconnect?.(); } catch { /* ignore */ }
          try { masterGain?.disconnect?.(); } catch { /* ignore */ }
          try { mixBus?.disconnect?.(); } catch { /* ignore */ }
          this._mixBus = null;
          this._masterGain = null;
          this._splitter = null;
          this._analysers = null;
          this._meterBuffers = null;
        }
      }
      return ctx;
    } catch {
      this._webAudioUnavailable = true;
      return null;
    }
  }

  _ensureAudioChain(slot, audio) {
    if (this._audioNodes.has(slot)) return this._audioNodes.get(slot);
    if (!this._webAudioArmed || !this._isWebAudioOriginAllowed(audio)) return null;
    const ctx = this._ensureAudioContext();
    if (!ctx) return null;
    let source = null;
    let gainNode = null;
    try {
      source = ctx.createMediaElementSource(audio);
      gainNode = ctx.createGain();
      source.connect(gainNode);
      gainNode.connect(this._mixBus ?? ctx.destination);
      const chain = {source, gainNode};
      this._audioNodes.set(slot, chain);
      this._audioLastApplied.delete(slot);
      this._audioMixDirty = true;
      return chain;
    } catch {
      try { source?.disconnect?.(); } catch { /* ignore */ }
      try { gainNode?.disconnect?.(); } catch { /* ignore */ }
      return null;
    }
  }

  _ensureVideoAudioChain(video) {
    if (!video) return null;
    if (this._videoNodes.has(video)) return this._videoNodes.get(video);
    if (!this._webAudioArmed || !this._isWebAudioOriginAllowed(video)) return null;
    const ctx = this._ensureAudioContext();
    if (!ctx || !this._mixBus) return null;
    let source = null;
    let gainNode = null;
    try {
      source = ctx.createMediaElementSource(video);
      gainNode = ctx.createGain();
      source.connect(gainNode);
      gainNode.connect(this._mixBus);
      const chain = {source, gainNode};
      this._videoNodes.set(video, chain);
      return chain;
    } catch {
      try { source?.disconnect?.(); } catch { /* ignore */ }
      try { gainNode?.disconnect?.(); } catch { /* ignore */ }
      return null;
    }
  }

  _disconnectAudioChain(slot) {
    const chain = this._audioNodes.get(slot);
    if (!chain) return;
    try { chain.source?.disconnect?.(); } catch { /* ignore */ }
    try { chain.gainNode?.disconnect?.(); } catch { /* ignore */ }
    if (chain.gainNode) this._lastGainValues.delete(chain.gainNode);
    this._audioNodes.delete(slot);
    this._audioLastApplied.delete(slot);
    this._audioMixDirty = true;
  }

  _setGainValue(gainNode, targetGain, {cancelScheduled = false} = {}) {
    if (!gainNode?.gain) return;
    if (!cancelScheduled) {
      const prev = this._lastGainValues.get(gainNode);
      if (
        prev !== undefined
        && (targetGain === 0) === (prev === 0)
        && Math.abs(prev - targetGain) < AUDIO_VALUE_EPSILON
      ) {
        return;
      }
    }
    const now = this._audioCtx?.currentTime ?? 0;
    try {
      if (cancelScheduled && typeof gainNode.gain.cancelScheduledValues === 'function') {
        gainNode.gain.cancelScheduledValues(now);
      }
      if (typeof gainNode.gain.setValueAtTime === 'function') {
        gainNode.gain.setValueAtTime(targetGain, now);
      }
    } catch { /* ignore */ }
    gainNode.gain.value = targetGain;
    this._lastGainValues.set(gainNode, targetGain);
  }

  _scheduleTrackGainAutomation(gainNode, track, tracksList, outputTimeSec, scale) {
    if (!gainNode?.gain) return;
    const now = this._audioCtx?.currentTime ?? 0;
    const t0 = Number.isFinite(Number(outputTimeSec)) ? Number(outputTimeSec) : 0;
    const currentGain = Math.max(0, computeTrackMixGain(track, tracksList, t0) * scale);
    this._setGainValue(gainNode, currentGain, {cancelScheduled: true});
    if (!this._playing || scale <= 0 || !isAudioTrackAudible(track, tracksList)) return;
    if (typeof gainNode.gain.linearRampToValueAtTime !== 'function') return;
    const spanStart = Number.isFinite(Number(track.spanStartSec))
      ? Number(track.spanStartSec)
      : (track.windows?.[0]?.outputStartSec ?? 0);
    const spanEnd = Number.isFinite(Number(track.spanEndSec))
      ? Number(track.spanEndSec)
      : (track.windows?.[track.windows.length - 1]?.outputEndSec ?? spanStart);
    const dur = Math.max(0, spanEnd - spanStart);
    const {fadeInSec, fadeOutSec} = clampFadeDurations(track.fadeInSec ?? 0, track.fadeOutSec ?? 0, dur);
    const kfs = Array.isArray(track.volumeKeyframes) ? track.volumeKeyframes : [];
    if (kfs.length === 0 && fadeInSec <= 1e-9 && fadeOutSec <= 1e-9) return;
    const horizon = this._region ? Math.min(this._region.end, spanEnd) : Math.min(this.duration || spanEnd, spanEnd);
    if (horizon <= t0 + 1e-4) return;
    const rate = Math.max(0.0625, Number(this._playbackRate) || 1);
    const eventTimes = [];
    const pushTime = (val) => {
      if (Number.isFinite(val) && val > t0 + 1e-4 && val <= horizon + 1e-6) {
        eventTimes.push(Math.min(val, horizon));
      }
    };
    if (fadeInSec > 1e-9) {
      pushTime(spanStart);
      pushTime(spanStart + fadeInSec);
    }
    if (fadeOutSec > 1e-9) {
      pushTime(spanEnd - fadeOutSec);
      pushTime(spanEnd);
    }
    const windows = Array.isArray(track.windows) ? track.windows : [];
    if (windows.length > 0 && kfs.length > 0) {
      const fallbackBase = Number.isFinite(Number(track.clipSourceStartSec))
        ? Number(track.clipSourceStartSec)
        : (Number.isFinite(Number(windows[0]?.clipSourceStartSec))
          ? Number(windows[0].clipSourceStartSec)
          : (Number.isFinite(Number(windows[0]?.sourceStartSec)) ? Number(windows[0].sourceStartSec) : 0));
      for (const w of windows) {
        const wStart = Number(w.outputStartSec) || 0;
        const wEnd = Number(w.outputEndSec) || wStart;
        const wDur = Math.max(0, wEnd - wStart);
        if (wDur <= 1e-9) continue;
        pushTime(wStart);
        pushTime(wEnd);
        const baseSrc = Number.isFinite(Number(w.clipSourceStartSec)) ? Number(w.clipSourceStartSec) : fallbackBase;
        const winSrc = Number.isFinite(Number(w.sourceStartSec)) ? Number(w.sourceStartSec) : baseSrc;
        const speed = Number.isFinite(Number(w.speed)) && Number(w.speed) > 0 ? Number(w.speed) : 1;
        const localStart = winSrc - baseSrc;
        const localEnd = localStart + wDur * speed;
        for (const kf of kfs) {
          if (kf.tSec < localStart - 1e-6 || kf.tSec > localEnd + 1e-6) continue;
          const outT = w.reverse
            ? wStart + (localEnd - kf.tSec) / speed
            : wStart + (kf.tSec - localStart) / speed;
          pushTime(clamp(outT, wStart, wEnd));
        }
      }
    } else {
      for (const kf of kfs) {
        pushTime(spanStart + kf.tSec);
      }
    }
    pushTime(horizon);
    eventTimes.sort((a, b) => a - b);
    let lastScheduled = t0;
    for (const evT of eventTimes) {
      if (evT - lastScheduled < 1e-4) continue;
      lastScheduled = evT;
      const ctxTime = now + (evT - t0) / rate;
      const leftGain = Math.max(0, computeTrackMixGain(track, tracksList, evT, {side: 'left'}) * scale);
      const rightGain = Math.max(0, computeTrackMixGain(track, tracksList, evT, {side: 'right'}) * scale);
      try {
        gainNode.gain.linearRampToValueAtTime(leftGain, ctxTime);
        if (Math.abs(rightGain - leftGain) > 1e-6 && typeof gainNode.gain.setValueAtTime === 'function') {
          gainNode.gain.setValueAtTime(rightGain, ctxTime);
        }
        this._lastGainValues.delete(gainNode);
      } catch { /* ignore */ }
    }
  }

  _cancelVideoEnvelopes() {
    for (const slot of this._slots) {
      const chain = this._videoNodes.get(slot);
      if (chain?.gainNode) this._lastGainValues.delete(chain.gainNode);
      if (chain?.gainNode?.gain && typeof chain.gainNode.gain.cancelScheduledValues === 'function') {
        try {
          chain.gainNode.gain.cancelScheduledValues(0);
        } catch { /* ignore */ }
      }
    }
    this._scheduledEnvelopeKey = null;
  }

  _cutTransitionAtBoundary(boundaryIdx) {
    const list = this.playlist?.cutTransitions;
    if (!Array.isArray(list) || !list.length) return null;
    for (const tr of list) {
      if (tr && tr.boundaryIndex === boundaryIdx) return tr;
    }
    return null;
  }

  _evaluateCutTransition(tr, outputSec) {
    if (!tr) return {prevGain: 1, currGain: 0, inFade: false, progress: 0};
    const t = Number.isFinite(Number(outputSec)) ? Number(outputSec) : tr.cutSec;
    const fadeDur = tr.fadeEndSec - tr.fadeStartSec;
    if (fadeDur > 1e-6) {
      if (t <= tr.fadeStartSec + 1e-6) {
        return {prevGain: 1, currGain: 0, inFade: false, progress: 0};
      }
      if (t >= tr.fadeEndSec - 1e-6) {
        return {prevGain: 0, currGain: 1, inFade: false, progress: 1};
      }
      const progress = clamp((t - tr.fadeStartSec) / fadeDur, 0, 1);
      const {wOut, wIn} = raisedCosineWeightsAt(progress);
      return {prevGain: wOut, currGain: wIn, inFade: true, progress};
    }
    if (t < tr.audioCutSec - 1e-6) {
      return {prevGain: 1, currGain: 0, inFade: false, progress: 0};
    }
    return {prevGain: 0, currGain: 1, inFade: false, progress: 1};
  }

  _transitionSourceState(seg, outputSec) {
    const rate = this._segRate(seg);
    const raw = seg.sourceStartSec + (outputSec - seg.outputStartSec) * rate;
    const maxDur = Number.isFinite(Number(seg.sourceDurationSec)) && Number(seg.sourceDurationSec) > 0
      ? Number(seg.sourceDurationSec)
      : Math.max(seg.sourceEndSec, raw);
    const atEof = raw >= maxDur - 1e-3;
    const beforeBof = raw < -1e-3;
    return {
      sourceSec: clamp(raw, 0, maxDur),
      raw,
      maxDur,
      atEof,
      beforeBof,
    };
  }

  _transitionSourceTime(seg, outputSec) {
    return this._transitionSourceState(seg, outputSec).sourceSec;
  }

  _activeCutTransitionContext(outputSec = this._outputTime, activeIdx = this._activeIndex) {
    if (this.playlist?.replacesClipAudio) return null;
    if (activeIdx < 0) return null;
    const segments = this.playlist?.segments ?? [];
    const activeSeg = segments[activeIdx];
    if (activeSeg?.audioSource?.url) {
      return {
        tr: null,
        role: 'overlap_audio',
        activeSeg,
        standbySeg: activeSeg.audioSource,
        standbyIndex: activeIdx,
        activeGain: 0,
        standbyGain: 1,
        activeDir: 'out',
        standbyDir: 'in',
        inFade: false,
        progress: 1,
      };
    }
    const list = this.playlist?.cutTransitions;
    if (!Array.isArray(list) || !list.length) return null;

    // 1. Incoming boundary (post-cut L-cut or crossfade tail).
    const trIn = this._cutTransitionAtBoundary(activeIdx);
    if (trIn && trIn.windowEndSec > trIn.cutSec + 1e-6
      && outputSec >= trIn.cutSec - 1e-4 && outputSec < trIn.windowEndSec - 1e-4) {
      const prevSeg = segments[trIn.prevIndex];
      const currSeg = segments[trIn.currIndex];
      if (prevSeg?.url && currSeg?.url && !prevSeg.reverse && !currSeg.reverse) {
        const evalRes = this._evaluateCutTransition(trIn, outputSec);
        return {
          tr: trIn,
          role: 'post',
          activeSeg: currSeg,
          standbySeg: prevSeg,
          standbyIndex: trIn.prevIndex,
          activeGain: evalRes.currGain,
          standbyGain: evalRes.prevGain,
          activeDir: 'in',
          standbyDir: 'out',
          inFade: evalRes.inFade,
          progress: evalRes.progress,
        };
      }
    }

    // 2. Outgoing boundary (pre-cut J-cut or crossfade head).
    const trOut = this._cutTransitionAtBoundary(activeIdx + 1);
    if (trOut && trOut.windowStartSec < trOut.cutSec - 1e-6
      && outputSec >= trOut.windowStartSec - 1e-4 && outputSec < trOut.cutSec + 1e-4) {
      const prevSeg = segments[trOut.prevIndex];
      const currSeg = segments[trOut.currIndex];
      if (prevSeg?.url && currSeg?.url && !prevSeg.reverse && !currSeg.reverse) {
        const evalRes = this._evaluateCutTransition(trOut, outputSec);
        return {
          tr: trOut,
          role: 'pre',
          activeSeg: prevSeg,
          standbySeg: currSeg,
          standbyIndex: trOut.currIndex,
          activeGain: evalRes.prevGain,
          standbyGain: evalRes.currGain,
          activeDir: 'out',
          standbyDir: 'in',
          inFade: evalRes.inFade,
          progress: evalRes.progress,
        };
      }
    }
    return null;
  }

  _setVideoSlotGain(video, gain, replaces, {cancel = true} = {}) {
    if (!video) return;
    const clampedGain = replaces ? 0 : clamp(Number(gain) || 0, 0, 1);
    const hasPreFaderBus = Boolean(this._mixBus && this._masterGain);
    const chain = this._videoNodes.get(video) ?? (this._webAudioArmed ? this._ensureVideoAudioChain(video) : null);
    if (chain?.gainNode?.gain) {
      const targetGain = hasPreFaderBus
        ? clampedGain
        : ((replaces || this._muted) ? 0 : clamp(this._volume * clampedGain, 0, 1));
      if (cancel && typeof chain.gainNode.gain.cancelScheduledValues === 'function') {
        this._lastGainValues.delete(chain.gainNode);
        try {
          chain.gainNode.gain.cancelScheduledValues(0);
        } catch { /* ignore */ }
      }
      video.muted = false;
      video.volume = 1;
      this._setGainValue(chain.gainNode, targetGain);
    } else {
      video.muted = replaces || this._muted || clampedGain <= 1e-4;
      video.volume = clamp(this._volume * clampedGain, 0, 1);
    }
  }

  _applyCutTransitionGains(ctx, outputSec = this._outputTime, {allowCurve = false} = {}) {
    const replaces = Boolean(this.playlist?.replacesClipAudio);
    const active = this._activeSlot();
    const standby = this._standbySlot();
    if (!ctx || replaces) {
      if (this._scheduledEnvelopeKey != null) this._cancelVideoEnvelopes();
      this._setVideoSlotGain(active, replaces ? 0 : 1, replaces, {cancel: false});
      this._setVideoSlotGain(standby, 0, replaces, {cancel: false});
      return;
    }

    const hasPreFaderBus = Boolean(this._mixBus && this._masterGain);
    const activeChain = active ? (this._videoNodes.get(active) ?? (this._webAudioArmed ? this._ensureVideoAudioChain(active) : null)) : null;
    const standbyChain = standby ? (this._videoNodes.get(standby) ?? (this._webAudioArmed ? this._ensureVideoAudioChain(standby) : null)) : null;
    const canScheduleCurve = Boolean(
      allowCurve
      && this._playing
      && ctx.inFade
      && activeChain?.gainNode?.gain
      && standbyChain?.gainNode?.gain
      && typeof activeChain.gainNode.gain.setValueCurveAtTime === 'function'
      && typeof standbyChain.gainNode.gain.setValueCurveAtTime === 'function',
    );

    if (canScheduleCurve) {
      const scale = hasPreFaderBus ? 1 : (this._muted ? 0 : clamp(this._volume, 0, 1));
      const envKey = `${ctx.tr.boundaryIndex}|${ctx.role}|${this._activeSlotIdx}|${this._playbackRate.toFixed(4)}|${scale.toFixed(4)}`;
      if (this._scheduledEnvelopeKey === envKey) return;
      this._cancelVideoEnvelopes();
      const now = this._audioCtx?.currentTime ?? 0;
      const remDur = Math.max(0.002, (ctx.tr.fadeEndSec - outputSec) / this._playbackRate);
      const activeCurve = buildRaisedCosineCurve(ctx.progress, 1, ctx.activeDir);
      const standbyCurve = buildRaisedCosineCurve(ctx.progress, 1, ctx.standbyDir);
      if (scale !== 1) {
        for (let i = 0; i < activeCurve.length; i += 1) {
          activeCurve[i] *= scale;
          standbyCurve[i] *= scale;
        }
      }
      active.muted = false;
      active.volume = 1;
      standby.muted = false;
      standby.volume = 1;
      try {
        activeChain.gainNode.gain.setValueCurveAtTime(activeCurve, now, remDur);
        standbyChain.gainNode.gain.setValueCurveAtTime(standbyCurve, now, remDur);
        this._lastGainValues.delete(activeChain.gainNode);
        this._lastGainValues.delete(standbyChain.gainNode);
        this._scheduledEnvelopeKey = envKey;
        return;
      } catch {
        this._cancelVideoEnvelopes();
      }
    }

    if (this._scheduledEnvelopeKey != null) this._cancelVideoEnvelopes();
    this._setVideoSlotGain(active, ctx.activeGain, replaces, {cancel: false});
    this._setVideoSlotGain(standby, ctx.standbyGain, replaces, {cancel: false});
  }

  _syncCutTransitionAudio({forceSeek = false, allowCurve = false} = {}) {
    const ctx = this._activeCutTransitionContext(this._outputTime, this._activeIndex);
    const standby = this._standbySlot();
    if (!ctx) {
      const hadTransitionStandby = Boolean(
        this._trailingCutTransition
        || this._standbyMeta?.role === 'trailing'
        || this._standbyMeta?.role === 'pre_cut'
        || this._standbyMeta?.role === 'overlap_audio',
      );
      if (hadTransitionStandby) {
        standby?.pause?.();
        this._trailingCutTransition = null;
        this._standbyMeta = null;
      }
      this._applyCutTransitionGains(null, this._outputTime, {allowCurve: false});
      return false;
    }

    const roleTag = ctx.role === 'overlap_audio'
      ? 'overlap_audio'
      : (ctx.role === 'post' ? 'trailing' : 'pre_cut');
    this._trailingCutTransition = ctx.role === 'post' ? ctx.tr : null;
    const srcState = this._transitionSourceState(ctx.standbySeg, this._outputTime);
    const targetStandbySource = srcState.sourceSec;
    const standbyAtEof = srcState.atEof;
    const standbyBeforeBof = srcState.beforeBof;
    const standbyRate = clamp(this._playbackRate * this._segRate(ctx.standbySeg), 0.0625, 16);
    if (standby) {
      standby.playbackRate = standbyRate;
      applyVideoPitchPreserve(standby, ctx.standbySeg?.audioPitchPreserve !== false);
      const standbyUrl = this._segUrl(ctx.standbySeg);
      const sameUrl = standby.getAttribute('src') === standbyUrl;
      const sameRole = this._standbyMeta?.index === ctx.standbyIndex
        && this._standbyMeta?.role === roleTag
        && (roleTag !== 'overlap_audio' || this._standbyMeta?.boxId === ctx.standbySeg?.boxId);
      if (!sameUrl) {
        standby.preload = 'auto';
        setMediaSrc(standby, standbyUrl);
        safeSetCurrentTime(standby, targetStandbySource);
      } else if (forceSeek || !sameRole || !this._playing) {
        if (forceSeek || Math.abs((Number(standby.currentTime) || 0) - targetStandbySource) > 0.02) {
          safeSetCurrentTime(standby, targetStandbySource);
        }
      } else if (!standbyAtEof && !standbyBeforeBof && !standby.seeking
        && (standby.paused !== false || (standby.readyState ?? 0) >= 2)
        && Math.abs((Number(standby.currentTime) || 0) - targetStandbySource) > CUT_AUDIO_DRIFT_SEC) {
        safeSetCurrentTime(standby, targetStandbySource);
      }
      this._standbyMeta = {
        index: ctx.standbyIndex,
        url: standbyUrl,
        sourceStartSec: targetStandbySource,
        role: roleTag,
        ...(roleTag === 'overlap_audio' ? {boxId: ctx.standbySeg?.boxId ?? null, audioSource: ctx.standbySeg} : {}),
      };
    }

    const effectiveCtx = standbyAtEof ? {...ctx, standbyGain: 0, inFade: false} : ctx;
    this._applyCutTransitionGains(effectiveCtx, this._outputTime, {allowCurve: allowCurve && !standbyAtEof});

    if (standby) {
      if (this._playing && !standbyAtEof) {
        if (standby.paused !== false) safePlay(standby);
      } else {
        standby.pause?.();
      }
    }
    return true;
  }

  _readAnalyserChannel(analyser, buffer) {
    if (!analyser || !buffer) return computeChannelLevel(null);
    if (typeof analyser.getFloatTimeDomainData === 'function') {
      analyser.getFloatTimeDomainData(buffer);
      return computeChannelLevel(buffer);
    }
    if (typeof analyser.getByteTimeDomainData === 'function') {
      const byteBuf = new Uint8Array(buffer.length);
      analyser.getByteTimeDomainData(byteBuf);
      for (let i = 0; i < byteBuf.length; i += 1) {
        buffer[i] = (byteBuf[i] - 128) / 128;
      }
      return computeChannelLevel(buffer);
    }
    return computeChannelLevel(null);
  }

  readAudioLevel() {
    if (!this._playing || this._destroyed || !this._analysers || !this._meterBuffers) {
      return createSilentAudioLevel();
    }
    const left = this._readAnalyserChannel(this._analysers[0], this._meterBuffers[0]);
    const right = this._readAnalyserChannel(this._analysers[1], this._meterBuffers[1]);
    return {
      leftPeakDb: left.peakDb,
      rightPeakDb: right.peakDb,
      leftRmsDb: left.rmsDb,
      rightRmsDb: right.rmsDb,
      leftClip: left.clipped,
      rightClip: right.clipped,
      clipped: left.clipped || right.clipped,
      active: true,
    };
  }

  _emitAudioLevel() {
    if (!this.onAudioLevel) return;
    this.onAudioLevel(this.readAudioLevel());
  }

  _emitSilentAudioLevel() {
    if (!this.onAudioLevel) return;
    this.onAudioLevel(createSilentAudioLevel());
  }

  _invalidateAudioMixCache() {
    this._audioMixDirty = true;
    this._audioLastApplied.clear();
    this._lastGainValues = new WeakMap();
  }

  _rebuildAudioTrackCache() {
    const tracksList = (this.playlist?.audioTracks ?? []).slice(0, MAX_AUDIO_ELEMENTS);
    const anySolo = tracksList.some((t) => t && t.solo === true);
    const bySlot = new Map();
    let hasActiveFades = false;
    for (const track of tracksList) {
      if (!track) continue;
      const audible = track.muted !== true && track.disabled !== true && (!anySolo || track.solo === true);
      const kfs = Array.isArray(track.volumeKeyframes) && track.volumeKeyframes.length > 0
        ? track.volumeKeyframes
        : null;
      const baseGain = audible
        ? (kfs && kfs.length === 1 ? kfs[0].gain : dbToLinear(track.gainDb ?? 0))
        : 0;
      const volumeKeyframes = kfs && kfs.length > 1 ? kfs : null;
      const windows = Array.isArray(track.windows) ? track.windows : [];
      const spanStart = Number.isFinite(Number(track.spanStartSec))
        ? Number(track.spanStartSec)
        : (windows[0]?.outputStartSec ?? 0);
      const spanEnd = Number.isFinite(Number(track.spanEndSec))
        ? Number(track.spanEndSec)
        : (windows[windows.length - 1]?.outputEndSec ?? spanStart);
      const dur = Math.max(0, spanEnd - spanStart);
      const {fadeInSec, fadeOutSec} = clampFadeDurations(track.fadeInSec ?? 0, track.fadeOutSec ?? 0, dur);
      const hasFade = audible && (fadeInSec > 1e-9 || fadeOutSec > 1e-9);
      if (hasFade || (audible && volumeKeyframes !== null)) hasActiveFades = true;
      bySlot.set(track.slot, {
        track,
        windows,
        clipSourceStartSec: track.clipSourceStartSec,
        audible,
        baseGain,
        volumeKeyframes,
        spanStart,
        spanEnd,
        fadeInSec,
        fadeOutSec,
        fadeInEnd: spanStart + fadeInSec,
        fadeOutStart: spanEnd - fadeOutSec,
        hasFade,
      });
    }
    this._cachedAudioTracks = tracksList;
    this._cachedAudioTracksBySlot = bySlot;
    this._anyAudioSolo = anySolo;
    this._hasActiveAudioFades = hasActiveFades;
    this._masterWindowHints.clear();
    this._syncWindowHints.clear();
    this._invalidateAudioMixCache();
  }

  _computeCachedTrackGain(meta, outputTimeSec, options = {}) {
    if (!meta) return 1;
    if (!meta.audible) return 0;
    if (!meta.hasFade && !meta.volumeKeyframes) return meta.baseGain;
    const t = Number.isFinite(Number(outputTimeSec)) ? Number(outputTimeSec) : meta.spanStart;
    let baseGain;
    if (meta.volumeKeyframes) {
      const {localTimeSec, effectiveSide} = resolveTrackKeyframeTime(
        meta.windows,
        meta.spanStart,
        meta.clipSourceStartSec,
        t,
        options,
      );
      baseGain = evaluateVolumeKeyframesGain(meta.volumeKeyframes, localTimeSec, {side: effectiveSide});
    } else {
      baseGain = meta.baseGain;
    }
    if (!meta.hasFade) return baseGain;
    let env = 1;
    if (meta.fadeInSec > 1e-9 && t < meta.fadeInEnd) {
      env *= clamp((t - meta.spanStart) / meta.fadeInSec, 0, 1);
    }
    if (meta.fadeOutSec > 1e-9 && t > meta.fadeOutStart) {
      env *= clamp((meta.spanEnd - t) / meta.fadeOutSec, 0, 1);
    }
    return baseGain * env;
  }

  _applyAudioMixAt(outputTimeSec = this._outputTime, {reschedule = true} = {}) {
    const tracksList = this._cachedAudioTracks;
    const tracksBySlot = this._cachedAudioTracksBySlot;
    const hasPreFaderBus = Boolean(this._mixBus && this._masterGain);
    const baseRate = this._playbackRate;
    for (const [slot, audio] of this._audioElements.entries()) {
      const meta = tracksBySlot.get(slot);
      const track = meta?.track ?? null;
      const activeWin = track ? findAudioWindow(track.windows, outputTimeSec, 0.005, -0.005, this._syncWindowHints, slot) : null;
      const winSpeed = activeWin && Number.isFinite(Number(activeWin.speed)) && Number(activeWin.speed) > 0
        ? Number(activeWin.speed)
        : 1;
      const rate = clamp(baseRate * winSpeed, 0.0625, 16);
      const chain = this._audioNodes.get(slot) ?? (this._webAudioArmed ? this._ensureAudioChain(slot, audio) : null);
      let last = this._audioLastApplied.get(slot);
      if (!last) {
        last = {playbackRate: NaN, muted: null, volume: NaN};
        this._audioLastApplied.set(slot, last);
      }
      if (!Number.isFinite(last.playbackRate) || Math.abs(last.playbackRate - rate) >= AUDIO_VALUE_EPSILON) {
        audio.playbackRate = rate;
        last.playbackRate = rate;
      }
      const audible = meta ? meta.audible : true;
      const trackGain = meta ? this._computeCachedTrackGain(meta, outputTimeSec) : 1;
      if (chain?.gainNode?.gain) {
        const scale = hasPreFaderBus ? 1 : (this._muted ? 0 : Math.max(0, this._volume));
        if (last.muted !== false) {
          audio.muted = false;
          last.muted = false;
        }
        if (!Number.isFinite(last.volume) || Math.abs(last.volume - 1) >= AUDIO_VALUE_EPSILON) {
          audio.volume = 1;
          last.volume = 1;
        }
        if (track && (reschedule || !this._playing)) {
          this._scheduleTrackGainAutomation(chain.gainNode, track, tracksList, outputTimeSec, scale);
        } else if (!track || typeof chain.gainNode.gain.linearRampToValueAtTime !== 'function') {
          this._setGainValue(chain.gainNode, Math.max(0, scale * trackGain), {cancelScheduled: reschedule});
        }
      } else {
        const targetMuted = this._muted || !audible;
        const targetVolume = clamp(this._volume * trackGain, 0, 1);
        if (last.muted !== targetMuted) {
          audio.muted = targetMuted;
          last.muted = targetMuted;
        }
        if (
          !Number.isFinite(last.volume)
          || (targetVolume === 0) !== (last.volume === 0)
          || Math.abs(last.volume - targetVolume) >= AUDIO_VALUE_EPSILON
        ) {
          audio.volume = targetVolume;
          last.volume = targetVolume;
        }
      }
    }
    this._audioMixDirty = false;
  }

  _segRate(seg) {
    const r = Number(seg?.playbackRate);
    return Number.isFinite(r) && r > 0 ? r : 1;
  }

  _segOutputToSource(seg, localOffsetSec) {
    const rate = this._segRate(seg);
    const offset = Math.max(0, Number(localOffsetSec) || 0);
    const raw = seg?.reverse
      ? (seg.sourceEndSec - offset * rate)
      : (seg.sourceStartSec + offset * rate);
    return clamp(raw, seg.sourceStartSec, seg.sourceEndSec);
  }

  _applyAudioSettings({applyTransitionGains = true} = {}) {
    const active = this._activeSlot();
    const standby = this._standbySlot();
    const activeSeg = this.playlist?.segments?.[this._activeIndex] ?? null;
    const standbySeg = this._standbyMeta
      ? (this._standbyMeta.role === 'overlap_audio'
        ? (this._standbyMeta.audioSource ?? this.playlist?.segments?.[this._standbyMeta.index]?.audioSource ?? null)
        : (this.playlist?.segments?.[this._standbyMeta.index] ?? null))
      : null;
    const activeRate = clamp(this._playbackRate * this._segRate(activeSeg), 0.0625, 16);
    const standbyRate = clamp(this._playbackRate * this._segRate(standbySeg), 0.0625, 16);
    if (this._masterGain) {
      this._setGainValue(this._masterGain, this._muted ? 0 : clamp(this._volume, 0, 1));
    }
    if (active) {
      active.playbackRate = activeRate;
      applyVideoPitchPreserve(active, activeSeg?.audioPitchPreserve !== false);
    }
    if (standby) {
      standby.playbackRate = standbyRate;
      applyVideoPitchPreserve(standby, standbySeg?.audioPitchPreserve !== false);
    }
    if (applyTransitionGains) {
      const ctx = this._activeCutTransitionContext(this._outputTime, this._activeIndex);
      const standbyAtEof = Boolean(ctx && this._transitionSourceState(ctx.standbySeg, this._outputTime).atEof);
      const effectiveCtx = (ctx && standbyAtEof) ? {...ctx, standbyGain: 0, inFade: false} : ctx;
      this._applyCutTransitionGains(effectiveCtx, this._outputTime, {allowCurve: this._playing && !standbyAtEof});
    }
    this._applyAudioMixAt(this._outputTime);
  }

  _syncAudioElements() {
    this._rebuildAudioTrackCache();
    const desired = this._cachedAudioTracks;
    const desiredBySlot = this._cachedAudioTracksBySlot;

    for (const [slot, el] of [...this._audioElements.entries()]) {
      const next = desiredBySlot.get(slot)?.track;
      if (!next) {
        this._disconnectAudioChain(slot);
        releaseMediaElement(el);
        el.remove?.();
        this._audioElements.delete(slot);
        this._audioLastApplied.delete(slot);
        this._masterWindowHints.delete(slot);
        this._syncWindowHints.delete(slot);
      } else if (el.getAttribute('src') !== next.url) {
        el.pause?.();
        setMediaSrc(el, next.url);
      }
    }
    for (const track of desired) {
      if (this._audioElements.has(track.slot)) continue;
      const audio = document.createElement('audio');
      audio.preload = 'metadata';
      audio.hidden = true;
      audio.muted = this._muted;
      audio.volume = this._volume;
      audio.playbackRate = this._playbackRate;
      setMediaSrc(audio, track.url);
      this._audioBin.append(audio);
      this._audioElements.set(track.slot, audio);
      if (this._webAudioArmed) this._ensureAudioChain(track.slot, audio);
    }
    this._applyAudioSettings();
  }

  _syncVideoToMasterAudio(active, seg, masterAudioTime) {
    if (!active || !seg || seg.kind === 'gap') return;
    if (seg.reverse) {
      if (masterAudioTime != null && Math.abs(masterAudioTime - this._outputTime) > 0.1) {
        this._outputTime = clamp(masterAudioTime, seg.outputStartSec, seg.outputEndSec);
        this._revAnchorTime = this._outputTime;
        this._revAnchorPerfMs = performance.now();
        if (!active.seeking && (active.readyState ?? 0) >= 2) {
          safeSetCurrentTime(active, this._segOutputToSource(seg, this._outputTime - seg.outputStartSec));
        }
      }
      return;
    }
    const segRate = this._segRate(seg);
    const baseRate = clamp(this._playbackRate * segRate, 0.0625, 16);
    if (masterAudioTime == null) {
      if (Math.abs((Number(active.playbackRate) || baseRate) - baseRate) > 0.005) {
        active.playbackRate = baseRate;
      }
      return;
    }
    const drift = masterAudioTime - this._outputTime; // > 0 means audio is ahead of video
    if (drift > 0.25 && !active.seeking && (active.readyState ?? 0) >= 2) {
      const targetSource = seg.sourceStartSec + Math.max(0, masterAudioTime - seg.outputStartSec) * segRate;
      if (targetSource < seg.sourceEndSec - 0.05) {
        safeSetCurrentTime(active, targetSource);
        this._outputTime = clamp(masterAudioTime, seg.outputStartSec, seg.outputEndSec);
      }
      if (Math.abs((Number(active.playbackRate) || baseRate) - baseRate) > 0.005) {
        active.playbackRate = baseRate;
      }
      return;
    }
    let desiredRate = baseRate;
    if (drift > VIDEO_RATE_CATCHUP_DEADBAND_SEC) {
      desiredRate = clamp(baseRate * (1 + Math.min(0.25, drift * 1.5)), 0.0625, 16);
    } else if (drift < -VIDEO_RATE_CATCHUP_DEADBAND_SEC) {
      desiredRate = clamp(baseRate * Math.max(0.92, 1 + drift * 0.8), 0.0625, 16);
    }
    if (Math.abs((Number(active.playbackRate) || baseRate) - desiredRate) > 0.005) {
      active.playbackRate = desiredRate;
    }
  }

  _masterAudioOutputTime() {
    if (!this._playing || !this._audioElements.size) return null;
    const tracksList = this._cachedAudioTracks;
    const t = this._outputTime;
    for (const track of tracksList) {
      const audio = this._audioElements.get(track.slot);
      if (!audio || audio.paused !== false || audio.seeking || audio.ended) continue;
      if ((audio.readyState ?? 0) < 2) continue;
      const win = findAudioWindow(track.windows, t, 0.05, 0.15, this._masterWindowHints, track.slot);
      if (!win || win.reverse) continue;
      const winSpeed = Number.isFinite(Number(win.speed)) && Number(win.speed) > 0 ? Number(win.speed) : 1;
      const audioOut = win.outputStartSec + ((Number(audio.currentTime) || 0) - win.sourceStartSec) / winSpeed;
      if (Number.isFinite(audioOut) && Math.abs(audioOut - t) <= AUDIO_HARD_DRIFT_SEC) return audioOut;
    }
    return null;
  }

  _syncAudio(force = false, {bypassThrottle = false} = {}) {
    if (!this._audioElements.size) return;
    const t = this._outputTime;
    const reschedule = force || !this._playing;
    if (reschedule || this._audioMixDirty || this._hasActiveAudioFades) {
      this._applyAudioMixAt(t, {reschedule: reschedule || this._audioMixDirty});
    }
    const now = performance.now();
    if (!force && !bypassThrottle && now - this._lastAudioSyncMs < AUDIO_SYNC_INTERVAL_MS) return;
    this._lastAudioSyncMs = now;
    const tracksList = this._cachedAudioTracks;
    for (const track of tracksList) {
      const audio = this._audioElements.get(track.slot);
      if (!audio) continue;
      const win = findAudioWindow(track.windows, t, 0.005, -0.005, this._syncWindowHints, track.slot);
      if (win && win.reverse) {
        // HTML <audio> cannot natively play backwards; cleanly pause/mute during reversed locked windows.
        audio.pause?.();
        if (force) {
          const winSpeed = Number.isFinite(Number(win.speed)) && Number(win.speed) > 0 ? Number(win.speed) : 1;
          safeSetCurrentTime(audio, Math.max(0, win.sourceStartSec + Math.max(0, win.outputEndSec - t) * winSpeed));
        }
        continue;
      }
      if (win && this._playing) {
        const winSpeed = Number.isFinite(Number(win.speed)) && Number(win.speed) > 0 ? Number(win.speed) : 1;
        const targetRate = clamp(this._playbackRate * winSpeed, 0.0625, 16);
        if (Math.abs((Number(audio.playbackRate) || 1) - targetRate) >= AUDIO_VALUE_EPSILON) {
          audio.playbackRate = targetRate;
          const last = this._audioLastApplied.get(track.slot);
          if (last) last.playbackRate = targetRate;
        }
        const expected = Math.max(0, win.sourceStartSec + Math.max(0, t - win.outputStartSec) * winSpeed);
        const cur = Number(audio.currentTime) || 0;
        const wasPaused = audio.paused !== false;
        const canDriftSeek = (audio.readyState ?? 1) >= 1 && !audio.seeking;
        const drift = Math.abs(cur - expected);
        // Never yank an actively playing continuous soundtrack for normal swap latency;
        // muted video tracks the audio clock instead, reserving audio seeks for hard desync.
        const maxDrift = (!wasPaused && (audio.readyState ?? 0) >= 2 && !audio.ended)
          ? AUDIO_HARD_DRIFT_SEC
          : AUDIO_DRIFT_TOLERANCE_SEC;
        if (force) {
          safeSetCurrentTime(audio, expected);
        } else if (wasPaused && canDriftSeek && drift > 0.03) {
          safeSetCurrentTime(audio, expected);
        } else if (canDriftSeek && drift > maxDrift) {
          safeSetCurrentTime(audio, expected);
        }
        if (wasPaused) safePlay(audio);
      } else {
        audio.pause?.();
        if (win && force) {
          const winSpeed = Number.isFinite(Number(win.speed)) && Number(win.speed) > 0 ? Number(win.speed) : 1;
          safeSetCurrentTime(audio, Math.max(0, win.sourceStartSec + Math.max(0, t - win.outputStartSec) * winSpeed));
        }
      }
    }
  }

  _findSegmentIndex(outputSec) {
    const segments = this.playlist?.segments ?? [];
    const len = segments.length;
    if (!len) return -1;
    const clamped = clamp(outputSec, 0, this.duration);
    let lo = 0;
    let hi = len;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (clamped < segments[mid].outputEndSec) hi = mid;
      else lo = mid + 1;
    }
    if (lo < len && clamped >= segments[lo].outputStartSec) return lo;
    return len - 1;
  }

  _nextPreloadIndex() {
    const segments = this.playlist?.segments ?? [];
    if (segments.length <= 1 || this._activeIndex < 0) return -1;
    const nextIdx = this._activeIndex + 1;
    if (nextIdx < segments.length) {
      return segments[nextIdx].kind === 'gap' ? -1 : nextIdx;
    }
    if (this._loop && segments[0]?.kind !== 'gap') return 0;
    return -1;
  }

  _clearStandby() {
    const standby = this._standbySlot();
    this._standbyMeta = null;
    this._trailingCutTransition = null;
    this._cancelVideoEnvelopes();
    if (!standby) return;
    standby.pause?.();
    standby.muted = true;
    standby.preload = 'none';
    if (standby.getAttribute('src') != null) {
      releaseMediaElement(standby);
    }
  }

  _maybePreloadStandby() {
    if (this._destroyed) return;
    if (this._trailingCutTransition && this._outputTime < this._trailingCutTransition.windowEndSec - 1e-4) {
      return;
    }
    if (this._standbyMeta?.role === 'overlap_audio') {
      return;
    }
    const segments = this.playlist?.segments ?? [];
    if (segments.length <= 1 || this._activeIndex < 0) {
      this._clearStandby();
      return;
    }
    const activeSeg = segments[this._activeIndex];
    if (!this.playlist?.replacesClipAudio && activeSeg?.audioSource?.url) {
      return;
    }
    const activeSlot = this._activeSlot();
    if (activeSeg && activeSeg.kind !== 'gap') {
      const ready = (activeSlot?.readyState ?? 0) >= 2;
      const remaining = Math.max(0, activeSeg.outputEndSec - this._outputTime);
      if (!ready && remaining > PRELOAD_REMAINING_SEC) return;
    }

    const nextIdx = this._nextPreloadIndex();
    if (nextIdx < 0) {
      this._clearStandby();
      return;
    }
    const nextSeg = segments[nextIdx];
    const nextUrl = this._segUrl(nextSeg);
    if (!nextUrl) {
      this._clearStandby();
      return;
    }
    if (this._standbyMeta && this._standbyMeta.role === 'pre_cut'
      && this._standbyMeta.index === nextIdx
      && this._standbyMeta.url === nextUrl) {
      return;
    }
    const nextInitialSource = this._segOutputToSource(nextSeg, 0);
    if (this._standbyMeta && this._standbyMeta.index === nextIdx
      && this._standbyMeta.url === nextUrl
      && Math.abs(this._standbyMeta.sourceStartSec - nextInitialSource) < 1e-4) {
      return;
    }

    const standby = this._standbySlot();
    standby.pause?.();
    standby.muted = true;
    standby.preload = 'auto';
    applyVideoPitchPreserve(standby, nextSeg.audioPitchPreserve !== false);
    this._standbyMeta = {index: nextIdx, url: nextUrl, sourceStartSec: nextInitialSource};
    if (standby.getAttribute('src') === nextUrl) {
      safeSetCurrentTime(standby, nextInitialSource);
    } else {
      setMediaSrc(standby, nextUrl);
      if ((standby.readyState ?? 0) >= 1) safeSetCurrentTime(standby, nextInitialSource);
    }
  }

  _applySlotClasses() {
    const active = this._activeSlot();
    const standby = this._standbySlot();
    active.classList.add('h3csp-active');
    active.classList.remove('h3csp-standby');
    standby.classList.add('h3csp-standby');
    standby.classList.remove('h3csp-active');
    this.syncViewerLayout();
  }

  _loadSegmentIntoActive(seg, idx, localOffsetSec, {deferSync = false} = {}) {
    const active = this._activeSlot();
    const targetSourceSec = this._segOutputToSource(seg, localOffsetSec);
    this._activeIndex = idx;
    if (seg.kind === 'gap') {
      active.pause?.();
      this._gapOverlay.hidden = false;
      this._gapAnchorPerfMs = performance.now();
      this._gapAnchorTime = seg.outputStartSec + localOffsetSec;
      this._applyAudioSettings({applyTransitionGains: !deferSync});
      if (!deferSync) {
        this._syncCutTransitionAudio({forceSeek: true, allowCurve: false});
        this._maybePreloadStandby();
      }
      this.syncViewerLayout();
      if (this._playing) this._scopesDrawer?.notifyPlaybackState(true);
      return;
    }
    this._gapOverlay.hidden = true;
    const segUrl = this._segUrl(seg);
    const sameUrl = active.getAttribute('src') === segUrl;
    active.preload = 'auto';
    if (!sameUrl) {
      setMediaSrc(active, segUrl);
      this._pendingActiveSeek = (active.readyState ?? 0) === 0 ? targetSourceSec : null;
      safeSetCurrentTime(active, targetSourceSec);
    } else {
      this._pendingActiveSeek = (active.readyState ?? 0) === 0 ? targetSourceSec : null;
      safeSetCurrentTime(active, targetSourceSec);
    }
    this._applyAudioSettings({applyTransitionGains: !deferSync});
    if (seg.reverse) {
      active.pause?.();
      this._revAnchorPerfMs = performance.now();
      this._revAnchorTime = seg.outputStartSec + localOffsetSec;
    } else if (this._playing) {
      safePlay(active);
    }
    if (!deferSync) {
      const inTransition = this._syncCutTransitionAudio({forceSeek: true, allowCurve: this._playing});
      if (!inTransition) this._maybePreloadStandby();
    }
    this.syncViewerLayout();
    if (this._playing) this._scopesDrawer?.notifyPlaybackState(true);
  }

  _swapToStandby(seg, idx, localOffsetSec, {deferSync = false} = {}) {
    const prevIdx = this._activeIndex;
    const oldActive = this._activeSlot();
    const trIn = (!this.playlist?.replacesClipAudio && prevIdx === idx - 1)
      ? this._cutTransitionAtBoundary(idx)
      : null;
    const prevSeg = prevIdx >= 0 ? (this.playlist?.segments?.[prevIdx] ?? null) : null;
    const prevUrl = this._segUrl(prevSeg);
    const outSec = seg.outputStartSec + localOffsetSec;
    const overlapAudio = (!this.playlist?.replacesClipAudio && seg?.audioSource?.url)
      ? seg.audioSource
      : null;
    const overlapAudioUrl = overlapAudio ? this._segUrl(overlapAudio) : null;
    const expectedOverlapSourceSec = overlapAudio ? this._transitionSourceTime(overlapAudio, outSec) : null;
    const oldActiveTime = Number(oldActive.currentTime);
    const keepOverlapAudio = Boolean(
      overlapAudio
      && overlapAudioUrl
      && prevSeg?.kind === 'box'
      && prevSeg.boxId === overlapAudio.boxId
      && !prevSeg.reverse
      && oldActive.getAttribute('src') === overlapAudioUrl
      && Number.isFinite(oldActiveTime)
      && Math.abs(oldActiveTime - expectedOverlapSourceSec) <= CUT_AUDIO_DRIFT_SEC,
    );
    const keepTrailing = Boolean(
      !overlapAudio
      && trIn
      && prevUrl && !prevSeg.reverse && !seg?.reverse
      && trIn.windowEndSec > trIn.cutSec + 1e-6
      && outSec < trIn.windowEndSec - 1e-4,
    );

    if (!keepTrailing && !keepOverlapAudio) {
      oldActive.pause?.();
      oldActive.muted = true;
    }

    this._activeSlotIdx = 1 - this._activeSlotIdx;
    this._activeIndex = idx;
    this._trailingCutTransition = keepTrailing ? trIn : null;
    this._standbyMeta = keepOverlapAudio
      ? {
          index: idx,
          url: overlapAudioUrl,
          sourceStartSec: this._transitionSourceTime(overlapAudio, outSec),
          role: 'overlap_audio',
          boxId: overlapAudio.boxId ?? null,
          audioSource: overlapAudio,
        }
      : (keepTrailing
        ? {
            index: prevIdx,
            url: prevUrl,
            sourceStartSec: this._transitionSourceTime(prevSeg, outSec),
            role: 'trailing',
          }
        : null);
    this._cancelVideoEnvelopes();
    this._gapOverlay.hidden = true;
    this._applySlotClasses();

    const newActive = this._activeSlot();
    const targetSourceSec = this._segOutputToSource(seg, localOffsetSec);
    this._pendingActiveSeek = (newActive.readyState ?? 0) === 0 ? targetSourceSec : null;
    if (Math.abs((Number(newActive.currentTime) || 0) - targetSourceSec) > 0.03) {
      safeSetCurrentTime(newActive, targetSourceSec);
    }
    this._applyAudioSettings({applyTransitionGains: !deferSync && !keepTrailing && !overlapAudio});
    if (seg.reverse) {
      newActive.pause?.();
      this._revAnchorPerfMs = performance.now();
      this._revAnchorTime = outSec;
    } else if (this._playing) {
      safePlay(newActive);
    }
    if (!deferSync) {
      if (keepTrailing || overlapAudio) {
        this._syncCutTransitionAudio({forceSeek: Boolean(overlapAudio && !keepOverlapAudio), allowCurve: this._playing});
      } else {
        this._maybePreloadStandby();
      }
    }
    this.syncViewerLayout();
    if (this._playing) this._scopesDrawer?.notifyPlaybackState(true);
  }

  _cancelPendingScrub() {
    if (this._scrubRafHandle) {
      cancelRaf(this._scrubRafHandle);
      this._scrubRafHandle = null;
    }
    this._scrubPendingTarget = null;
    if (this._scrubSettleTimer != null) {
      clearTimeout(this._scrubSettleTimer);
      this._scrubSettleTimer = null;
    }
    this._scrubDeferredTarget = null;
    this._scrubbing = false;
  }

  _updateScrubReadout(target) {
    const clamped = clamp(Number(target) || 0, 0, this.duration);
    this._outputTime = clamped;
    setText(this._timeEl, `${formatTime(this._outputTime)} / ${formatTime(this.duration)}`);
    const segments = this.playlist?.segments ?? [];
    const displayIdx = segments.length ? this._findSegmentIndex(clamped) : -1;
    const seg = segments[displayIdx] ?? null;
    const totalBoxes = this.playlist?.totalBoxes ?? 0;
    const clipText = !seg ? ''
      : seg.kind === 'gap' ? 'Gap'
      : seg.kind === 'bridge' ? `Bridge ${seg.clipNumber ?? ''}`.trim()
      : `Clip ${seg.clipNumber ?? 1}/${totalBoxes || 1}`;
    setText(this._clipEl, clipText);
    this._syncScrubberA11y(this._outputTime, clipText);
    this.onTimeUpdate?.(this._outputTime);
  }

  _cancelScrubGrains({ immediate = false } = {}) {
    if (!this._activeScrubGrains?.size) return;
    const ctx = this._audioCtx;
    const canRamp = !immediate && ctx && ctx.state === 'running';
    const now = Number.isFinite(Number(ctx?.currentTime)) ? Number(ctx.currentTime) : 0;
    const grains = [...this._activeScrubGrains];
    this._activeScrubGrains.clear();
    for (const grain of grains) {
      const gainParam = grain.gainNode?.gain;
      if (canRamp && gainParam && typeof gainParam.linearRampToValueAtTime === 'function') {
        try {
          if (typeof gainParam.cancelAndHoldAtTime === 'function') {
            gainParam.cancelAndHoldAtTime(now);
          } else {
            const currentVal = Number.isFinite(Number(gainParam.value)) ? Number(gainParam.value) : (grain.peakGain ?? 0);
            if (typeof gainParam.cancelScheduledValues === 'function') {
              gainParam.cancelScheduledValues(0);
            }
            if (typeof gainParam.setValueAtTime === 'function') {
              gainParam.setValueAtTime(currentVal, now);
            }
          }
          gainParam.linearRampToValueAtTime(0, now + SCRUB_FADE_OUT_SEC);
          grain.source.stop?.(now + SCRUB_FADE_OUT_SEC);
          continue;
        } catch {
          // Fall through to immediate cleanup if scheduling fails
        }
      }
      try { grain.source.onended = null; } catch { /* ignore */ }
      try { grain.source.stop?.(); } catch { /* ignore */ }
      try { grain.source.disconnect?.(); } catch { /* ignore */ }
      try { grain.gainNode.disconnect?.(); } catch { /* ignore */ }
    }
  }

  _evictStaleScrubBuffers() {
    this._scrubPlaylistEpoch += 1;
    if (!this._scrubAudioCache?.size && !this._scrubAudioFailed?.size && !this._scrubAudioPending?.size) return;
    const activeUrls = new Set();
    for (const track of this.playlist?.audioTracks ?? []) {
      if (track?.url) activeUrls.add(track.url);
    }
    for (const seg of this.playlist?.segments ?? []) {
      if (!seg || seg.kind === 'gap') continue;
      const resolved = this._segUrl(seg);
      if (resolved) activeUrls.add(resolved);
      if (seg.url) activeUrls.add(seg.url);
      if (seg.fullUrl) activeUrls.add(seg.fullUrl);
      if (seg.audioSource) {
        const resolvedAudio = this._segUrl(seg.audioSource);
        if (resolvedAudio) activeUrls.add(resolvedAudio);
        if (seg.audioSource.url) activeUrls.add(seg.audioSource.url);
        if (seg.audioSource.fullUrl) activeUrls.add(seg.audioSource.fullUrl);
      }
    }
    for (const url of [...this._scrubAudioCache.keys()]) {
      if (!activeUrls.has(url)) this._scrubAudioCache.delete(url);
    }
    for (const url of [...this._scrubAudioFailed]) {
      if (!activeUrls.has(url)) this._scrubAudioFailed.delete(url);
    }
    for (const [url, pending] of [...this._scrubAudioPending.entries()]) {
      if (!activeUrls.has(url)) {
        pending.stale = true;
        try { pending.controller?.abort?.(); } catch { /* ignore */ }
        this._scrubAudioPending.delete(url);
      }
    }
  }

  _ensureScrubBuffer(url) {
    if (!url || this._destroyed || this._webAudioUnavailable) return null;
    if (this._scrubAudioCache.has(url)) {
      const cached = this._scrubAudioCache.get(url);
      this._scrubAudioCache.delete(url);
      this._scrubAudioCache.set(url, cached);
      return cached;
    }
    if (this._scrubAudioFailed.has(url) || this._scrubAudioPending.has(url)) return null;
    if (this._scrubAudioPending.size >= SCRUB_MAX_CONCURRENT_FETCHES) return null;
    if (typeof globalThis.fetch !== 'function') return null;
    const ctx = this._ensureAudioContext();
    if (!ctx || ctx.state === 'closed' || typeof ctx.decodeAudioData !== 'function') return null;
    const controller = typeof AbortController === 'function' ? new AbortController() : null;
    const pending = { promise: null, controller, stale: false, epoch: this._scrubPlaylistEpoch };
    const promise = (async () => {
      try {
        const res = controller
          ? await globalThis.fetch(url, { signal: controller.signal })
          : await globalThis.fetch(url);
        if (this._destroyed || pending.stale) return null;
        if (!res || !res.ok || typeof res.arrayBuffer !== 'function') {
          this._scrubAudioFailed.add(url);
          return null;
        }
        const raw = await res.arrayBuffer();
        if (this._destroyed || pending.stale || !this._audioCtx || this._audioCtx.state === 'closed') return null;
        const decoded = await ctx.decodeAudioData(raw);
        if (this._destroyed || pending.stale || !this._audioCtx || this._audioCtx.state === 'closed') return null;
        if (!decoded || !(Number(decoded.duration) > 0)) {
          this._scrubAudioFailed.add(url);
          return null;
        }
        if (this._scrubAudioCache.has(url)) this._scrubAudioCache.delete(url);
        this._scrubAudioCache.set(url, decoded);
        while (this._scrubAudioCache.size > SCRUB_BUFFER_CACHE_LIMIT) {
          const oldestKey = this._scrubAudioCache.keys().next().value;
          if (oldestKey === undefined) break;
          this._scrubAudioCache.delete(oldestKey);
        }
        return decoded;
      } catch (err) {
        if (!this._destroyed && !pending.stale && err?.name !== 'AbortError') {
          this._scrubAudioFailed.add(url);
        }
        return null;
      } finally {
        if (this._scrubAudioPending.get(url) === pending) {
          this._scrubAudioPending.delete(url);
        }
      }
    })();
    pending.promise = promise;
    this._scrubAudioPending.set(url, pending);
    return null;
  }

  _auditionScrubAt(outputSec, { seg = null, localOffset = 0, scrubbing = false } = {}) {
    if (this._destroyed || this._playing || !this._audioScrubbing || this._muted || this._volume <= 0) {
      if (!scrubbing) this._cancelScrubGrains();
      return false;
    }
    const nowMs = typeof performance !== 'undefined' && typeof performance.now === 'function' ? performance.now() : Date.now();
    if (scrubbing && nowMs - this._lastScrubGrainMs < SCRUB_THROTTLE_MS) return false;

    const ctx = this._ensureAudioContext();
    if (!ctx || ctx.state === 'closed' || typeof ctx.createBufferSource !== 'function' || typeof ctx.createGain !== 'function') {
      return false;
    }
    if (ctx.state === 'suspended' && typeof ctx.resume === 'function') {
      try { void ctx.resume()?.catch?.(() => {}); } catch { /* ignore */ }
    }
    if (ctx.state !== 'running') return false;
    if (this._masterGain) {
      this._setGainValue(this._masterGain, this._muted ? 0 : clamp(this._volume, 0, 1));
    }

    const candidates = [];
    const tracksList = this._cachedAudioTracks;
    if (tracksList.length > 0) {
      for (const track of tracksList) {
        if (!track?.url) continue;
        const meta = this._cachedAudioTracksBySlot.get(track.slot);
        if (meta && !meta.audible) continue;
        const win = findAudioWindow(track.windows, outputSec, 0.005, -0.005);
        if (!win) continue;
        const trackGain = meta
          ? this._computeCachedTrackGain(meta, outputSec)
          : computeTrackMixGain(track, tracksList, outputSec);
        if (!(trackGain > 1e-4)) continue;
        const sourceOffset = Math.max(0, win.sourceStartSec + Math.max(0, outputSec - win.outputStartSec));
        const remaining = Math.max(0, win.outputEndSec - outputSec);
        candidates.push({ url: track.url, sourceOffset, remaining, gain: trackGain });
      }
    }
    if (!this.playlist?.replacesClipAudio && seg && seg.kind !== 'gap') {
      const audioSeg = (seg.audioSource?.url || seg.audioSource?.fullUrl) ? seg.audioSource : seg;
      const url = this._segUrl(audioSeg);
      if (url) {
        const sourceOffset = this._segOutputToSource(audioSeg, localOffset);
        if (audioSeg.reverse) {
          const clipStart = Math.max(0, Number(audioSeg.sourceStartSec) || 0);
          const clipEnd = Math.max(clipStart, Number(audioSeg.sourceEndSec) || 0);
          const availBack = Math.max(0, sourceOffset - clipStart);
          const grainSpan = Math.min(SCRUB_GRAIN_DURATION_SEC, availBack);
          if (grainSpan >= SCRUB_MIN_GRAIN_SEC) {
            const shiftedOffset = clamp(sourceOffset - grainSpan, clipStart, Math.max(clipStart, clipEnd - grainSpan));
            const remaining = Math.min(grainSpan, Math.max(0, clipEnd - shiftedOffset));
            candidates.push({ url, sourceOffset: shiftedOffset, remaining, gain: 1 });
          }
        } else {
          const remaining = Math.max(0, audioSeg.sourceEndSec - sourceOffset);
          candidates.push({ url, sourceOffset, remaining, gain: 1 });
        }
      }
    }
    if (!candidates.length) {
      this._cancelScrubGrains();
      if (scrubbing) this._lastScrubGrainMs = nowMs;
      return false;
    }

    const dest = this._mixBus ?? this._masterGain ?? ctx.destination;
    if (!dest) return false;
    const masterScale = (dest === this._mixBus || dest === this._masterGain) ? 1 : clamp(this._volume, 0, 1);
    const startTime = Number.isFinite(Number(ctx.currentTime)) ? Number(ctx.currentTime) : 0;
    this._lastScrubGrainMs = nowMs;

    const playable = [];
    for (const cand of candidates) {
      const buffer = this._ensureScrubBuffer(cand.url);
      if (!buffer) continue;
      const bufDur = Number(buffer.duration) || 0;
      if (bufDur < SCRUB_MIN_GRAIN_SEC) continue;
      const maxOffset = Math.max(0, bufDur - SCRUB_MIN_GRAIN_SEC);
      const offset = clamp(cand.sourceOffset, 0, maxOffset);
      const boundaryCap = cand.remaining > 0 ? Math.min(bufDur - offset, cand.remaining) : (bufDur - offset);
      const grainDur = Math.min(SCRUB_GRAIN_DURATION_SEC, Math.max(0, boundaryCap));
      if (grainDur < SCRUB_MIN_GRAIN_SEC) continue;

      const peakGain = Math.max(0, cand.gain * masterScale);
      if (!(peakGain > 1e-4)) continue;
      playable.push({ buffer, offset, grainDur, peakGain });
    }

    if (!playable.length) {
      if (!scrubbing) this._cancelScrubGrains();
      return false;
    }

    this._cancelScrubGrains();
    let startedAny = false;
    for (const item of playable) {
      let source = null;
      let gainNode = null;
      try {
        source = ctx.createBufferSource();
        gainNode = ctx.createGain();
        source.buffer = item.buffer;
        source.connect(gainNode);
        gainNode.connect(dest);
        if (gainNode.gain && typeof gainNode.gain.setValueCurveAtTime === 'function') {
          const curve = new Float32Array(SCRUB_HANN_POINTS);
          for (let i = 0; i < SCRUB_HANN_POINTS; i++) {
            curve[i] = SCRUB_HANN_WINDOW[i] * item.peakGain;
          }
          gainNode.gain.setValueCurveAtTime(curve, startTime, item.grainDur);
        } else if (gainNode.gain) {
          if (typeof gainNode.gain.setValueAtTime === 'function') {
            gainNode.gain.setValueAtTime(0, startTime);
          }
          if (typeof gainNode.gain.linearRampToValueAtTime === 'function') {
            gainNode.gain.linearRampToValueAtTime(item.peakGain, startTime + item.grainDur * 0.5);
            gainNode.gain.linearRampToValueAtTime(0, startTime + item.grainDur);
          } else {
            gainNode.gain.value = item.peakGain;
          }
        }
        const entry = { source, gainNode, peakGain: item.peakGain };
        this._activeScrubGrains.add(entry);
        source.onended = () => {
          this._activeScrubGrains.delete(entry);
          try { source.disconnect?.(); } catch { /* ignore */ }
          try { gainNode.disconnect?.(); } catch { /* ignore */ }
        };
        source.start(startTime, item.offset, item.grainDur);
        startedAny = true;
      } catch {
        try { source?.disconnect?.(); } catch { /* ignore */ }
        try { gainNode?.disconnect?.(); } catch { /* ignore */ }
      }
    }
    return startedAny;
  }

  _seekInternal(outputSec, {fromRegion = false, emit = true, scrubbing = false, audition = false} = {}) {
    if (!scrubbing) {
      this._cancelPendingScrub();
      if (!audition || this._playing || !this._audioScrubbing || this._muted || this._volume <= 0) {
        this._cancelScrubGrains();
      }
    }
    const segments = this.playlist?.segments ?? [];
    if (!segments.length) {
      this._cancelScrubGrains();
      this._outputTime = 0;
      this._activeIndex = -1;
      this._syncControls();
      return;
    }
    const target = clamp(Number(outputSec) || 0, 0, this.duration);
    if (!fromRegion && this._region && (target < this._region.start - 0.001 || target > this._region.end + 0.001)) {
      this._region = null;
    }
    const idx = this._findSegmentIndex(target);
    const seg = segments[idx];
    const segDur = Math.max(0, seg.outputEndSec - seg.outputStartSec);
    const localOffset = clamp(target - seg.outputStartSec, 0, segDur);
    this._outputTime = target;
    this._cancelVideoEnvelopes();

    if ((this.playlist?.audioTracks?.length ?? 0) > 0 && this._audioElements.size === 0) {
      this._syncAudioElements();
    }
    const segUrl = this._segUrl(seg);
    if (seg.kind === 'gap') {
      if (this._scrubSettleTimer != null) {
        clearTimeout(this._scrubSettleTimer);
        this._scrubSettleTimer = null;
        this._scrubDeferredTarget = null;
      }
      this._loadSegmentIntoActive(seg, idx, localOffset, {deferSync: true});
    } else if (idx === this._activeIndex && this._activeSlot().getAttribute('src') === segUrl) {
      if (this._scrubSettleTimer != null) {
        clearTimeout(this._scrubSettleTimer);
        this._scrubSettleTimer = null;
        this._scrubDeferredTarget = null;
      }
      const active = this._activeSlot();
      const targetSourceSec = this._segOutputToSource(seg, localOffset);
      this._gapOverlay.hidden = true;
      this._pendingActiveSeek = (active.readyState ?? 0) === 0 ? targetSourceSec : null;
      safeSetCurrentTime(active, targetSourceSec);
      this._applyAudioSettings({applyTransitionGains: false});
      if (seg.reverse) {
        active.pause?.();
        this._revAnchorPerfMs = performance.now();
        this._revAnchorTime = seg.outputStartSec + localOffset;
      } else if (this._playing) {
        safePlay(active);
      }
    } else if (scrubbing) {
      this._scrubDeferredTarget = target;
      const auditionedNow = Boolean(audition && !this._playing && this._auditionScrubAt(target, { seg, localOffset, scrubbing: true }));
      if (this._scrubSettleTimer != null) clearTimeout(this._scrubSettleTimer);
      this._scrubSettleTimer = setTimeout(() => {
        this._scrubSettleTimer = null;
        const deferred = this._scrubDeferredTarget;
        this._scrubDeferredTarget = null;
        this._scrubbing = false;
        if (!this._destroyed && deferred != null) {
          this._seekInternal(deferred, {fromRegion: false, emit: true, scrubbing: false, audition: Boolean(audition && !auditionedNow)});
        }
      }, SCRUB_SETTLE_MS);
      this._scrubSettleTimer.unref?.();
      this._syncControls(idx);
      if (emit) this.onTimeUpdate?.(this._outputTime);
      return;
    } else if (this._standbyMeta && this._standbyMeta.role !== 'overlap_audio'
      && this._standbyMeta.index === idx && this._standbyMeta.url === segUrl) {
      this._swapToStandby(seg, idx, localOffset, {deferSync: true});
    } else {
      this._clearStandby();
      this._loadSegmentIntoActive(seg, idx, localOffset, {deferSync: true});
    }

    const inTransition = this._syncCutTransitionAudio({forceSeek: true, allowCurve: this._playing});
    if (!inTransition) {
      this._maybePreloadStandby();
    }
    this._syncAudio(true);
    if (audition && !this._playing) {
      this._auditionScrubAt(target, { seg, localOffset, scrubbing });
    }
    this._syncControls();
    if (this._playing) this._scopesDrawer?.notifyPlaybackState(true);
    this._scopesDrawer?.sampleNow();
    if (emit) this.onTimeUpdate?.(this._outputTime);
  }

  _scheduleScrubSeek(outputSec, {audition = false} = {}) {
    const target = Number(outputSec);
    if (!Number.isFinite(target)) return;
    this._scrubbing = true;
    this._scrubPendingTarget = clamp(target, 0, this.duration);
    this._updateScrubReadout(this._scrubPendingTarget);
    if (!this._scrubRafHandle) {
      this._scrubRafHandle = scheduleRaf(() => {
        this._scrubRafHandle = null;
        if (this._destroyed || this._scrubPendingTarget == null) return;
        const pending = this._scrubPendingTarget;
        this._scrubPendingTarget = null;
        this._seekInternal(pending, {fromRegion: false, emit: true, scrubbing: true, audition});
      });
    }
  }

  seek(outputSec, options = {}) {
    const audition = Boolean(options?.audition);
    if (options?.scrubbing) {
      this._scheduleScrubSeek(outputSec, {audition});
      return;
    }
    this._cancelPendingScrub();
    this._seekInternal(outputSec, {fromRegion: false, emit: true, scrubbing: false, audition});
  }

  play() {
    if (this._destroyed) return Promise.resolve();
    this._cancelScrubGrains();
    const segments = this.playlist?.segments ?? [];
    if (!segments.length) return Promise.resolve();
    const wasWebAudioArmed = this._webAudioArmed;
    this._webAudioArmed = true;
    if (!wasWebAudioArmed) this._invalidateAudioMixCache();
    const ctx = this._ensureAudioContext();
    if ((this.playlist?.audioTracks?.length ?? 0) > 0 && this._audioElements.size === 0) {
      this._syncAudioElements();
    }
    if (ctx?.state === 'suspended' && typeof ctx.resume === 'function') {
      try { void ctx.resume()?.catch?.(() => {}); } catch { /* ignore */ }
    }
    if (!this._region && this._outputTime >= this.duration - 0.005) {
      this._seekInternal(0, {fromRegion: true, emit: false});
    }
    const wasPlaying = this._playing;
    this._playing = true;
    const seg = segments[this._activeIndex];
    if (!seg) {
      this._seekInternal(this._outputTime, {fromRegion: true, emit: false});
    } else if (seg.kind === 'gap') {
      this._gapAnchorPerfMs = performance.now();
      this._gapAnchorTime = this._outputTime;
      this._maybePreloadStandby();
    } else {
      const active = this._activeSlot();
      if (!active.getAttribute('src')) {
        this._loadSegmentIntoActive(seg, this._activeIndex, Math.max(0, this._outputTime - seg.outputStartSec), {deferSync: true});
      } else if (seg.reverse) {
        active.pause?.();
        this._revAnchorPerfMs = performance.now();
        this._revAnchorTime = this._outputTime;
        this._applyAudioSettings({applyTransitionGains: false});
      } else {
        this._applyAudioSettings({applyTransitionGains: false});
        safePlay(active);
      }
    }
    const inTransition = this._syncCutTransitionAudio({forceSeek: false, allowCurve: true});
    if (!inTransition) this._maybePreloadStandby();
    this._syncAudio(true);
    if (this._audioCtx?.state === 'suspended') {
      try { void this._audioCtx.resume?.()?.catch?.(() => {}); } catch { /* ignore */ }
    }
    this._startTick();
    this._syncControls();
    this._scopesDrawer?.notifyPlaybackState(true);
    if (!wasPlaying) this.onPlayStateChange?.(true);
    return Promise.resolve();
  }

  pause() {
    const wasPlaying = this._playing;
    this._playing = false;
    this._stopTick();
    this._cancelVideoEnvelopes();
    this._trailingCutTransition = null;
    if (this._standbyMeta?.role === 'trailing'
      || this._standbyMeta?.role === 'pre_cut'
      || this._standbyMeta?.role === 'overlap_audio') {
      this._standbyMeta = null;
    }
    for (const slot of this._slots) slot.pause?.();
    for (const audio of this._audioElements.values()) audio.pause?.();
    this._applyAudioMixAt(this._outputTime, {reschedule: true});
    const replaces = Boolean(this.playlist?.replacesClipAudio);
    this._setVideoSlotGain(this._activeSlot(), replaces ? 0 : 1, replaces, {cancel: false});
    this._setVideoSlotGain(this._standbySlot(), 0, replaces, {cancel: false});
    this._emitSilentAudioLevel();
    this._syncControls();
    this._scopesDrawer?.notifyPlaybackState(false);
    this._scopesDrawer?.sampleNow();
    if (wasPlaying) this.onPlayStateChange?.(false);
  }

  playRegion({start, end, loop = false} = {}) {
    if (!Number.isFinite(start) || !Number.isFinite(end)) return;
    const clampedStart = clamp(start, 0, this.duration);
    const clampedEnd = clamp(end, 0, this.duration);
    if (clampedEnd <= clampedStart) return;
    this._region = {start: clampedStart, end: clampedEnd, loop: Boolean(loop)};
    this._seekInternal(clampedStart, {fromRegion: true, emit: true});
    this.play();
  }

  clearRegion() {
    const hadRegion = this._region !== null;
    this._region = null;
    if (hadRegion && this._playing) {
      this._applyAudioMixAt(this._outputTime, {reschedule: true});
    }
  }

  _startTick() {
    if (this._rafHandle != null || !this._playing || this._destroyed) return;
    const step = () => {
      this._rafHandle = null;
      this._tick();
    };
    this._rafHandle = scheduleRaf(step);
  }

  _stopTick() {
    if (this._rafHandle != null) {
      cancelRaf(this._rafHandle);
      this._rafHandle = null;
    }
  }

  _tick() {
    if (!this._playing || this._destroyed) return;
    const segments = this.playlist?.segments ?? [];
    const seg = segments[this._activeIndex];
    if (!seg) {
      this.pause();
      return;
    }

    const active = this._activeSlot();
    if (seg.kind === 'gap') {
      const elapsed = Math.max(0, (performance.now() - this._gapAnchorPerfMs) / 1000) * this._playbackRate;
      this._outputTime = Math.min(seg.outputEndSec, this._gapAnchorTime + elapsed);
    } else if (seg.reverse) {
      const elapsed = Math.max(0, (performance.now() - this._revAnchorPerfMs) / 1000) * this._playbackRate;
      this._outputTime = Math.min(seg.outputEndSec, this._revAnchorTime + elapsed);
      const targetSource = this._segOutputToSource(seg, this._outputTime - seg.outputStartSec);
      if (!active.seeking && Math.abs((Number(active.currentTime) || 0) - targetSource) >= 0.5 / FPS) {
        safeSetCurrentTime(active, targetSource);
      }
    } else {
      const pendingSeek = this._pendingActiveSeek;
      const curSource = Number(active.currentTime) || 0;
      const awaitingMetadata = pendingSeek != null
        && (active.readyState ?? 0) === 0
        && (
          curSource < pendingSeek - 0.03
          || (pendingSeek === 0 && Boolean(active.ended) && curSource < seg.sourceEndSec - SEGMENT_END_EPSILON_SEC)
        );
      if (awaitingMetadata) {
        this._maybePreloadStandby();
        this._syncControls();
        if (this._playing) this._startTick();
        return;
      }
      const segRate = this._segRate(seg);
      const outputDur = Math.max(0, seg.outputEndSec - seg.outputStartSec);
      const rawLocal = (curSource - seg.sourceStartSec) / segRate;
      const clampedLocal = clamp(rawLocal, 0, outputDur);
      this._outputTime = seg.outputStartSec + clampedLocal;
    }
    this.renderColorGradeFrame();

    // Check active playRegion boundary first.
    if (this._region && this._outputTime >= this._region.end - REGION_END_EPSILON_SEC) {
      if (this._region.loop) {
        this._seekInternal(this._region.start, {fromRegion: true, emit: true});
        if (this._playing) this._startTick();
        return;
      }
      this._outputTime = this._region.end;
      this.clearRegion();
      this.pause();
      this._syncControls();
      this.onTimeUpdate?.(this._outputTime);
      return;
    }

    // Check segment end boundary.
    const masterAudioTime = this._masterAudioOutputTime();
    const audioPassedEnd = masterAudioTime != null && masterAudioTime >= seg.outputEndSec - 0.005;
    const atSegEnd = (seg.kind === 'gap' || seg.reverse)
      ? (this._outputTime >= seg.outputEndSec - GAP_END_EPSILON_SEC || audioPassedEnd)
      : ((Number(active.currentTime) || 0) >= seg.sourceEndSec - SEGMENT_END_EPSILON_SEC || Boolean(active.ended) || audioPassedEnd);

    if (atSegEnd) {
      const hasNext = this._activeIndex + 1 < segments.length;
      const atRegionEnd = Boolean(this._region && seg.outputEndSec >= this._region.end - REGION_END_EPSILON_SEC);
      if (hasNext && !atRegionEnd) {
        if (masterAudioTime != null && masterAudioTime < seg.outputEndSec - 0.005
          && (seg.outputEndSec - masterAudioTime) <= AUDIO_BOUNDARY_HOLD_MAX_SEC) {
          this._outputTime = clamp(masterAudioTime, seg.outputStartSec, seg.outputEndSec);
          this._maybePreloadStandby();
          this._syncControls();
          this.onTimeUpdate?.(this._outputTime);
          if (this._playing) this._startTick();
          return;
        }
      }
      this._advanceSegment();
      if (this._playing) this._startTick();
      return;
    }

    this._syncVideoToMasterAudio(active, seg, masterAudioTime);
    this._syncCutTransitionAudio({forceSeek: false, allowCurve: true});
    this._maybePreloadStandby();
    this._syncAudio(false);
    this._emitAudioLevel();
    this._syncControls();
    this.onTimeUpdate?.(this._outputTime);
    if (this._playing) this._startTick();
  }

  _advanceSegment() {
    const segments = this.playlist?.segments ?? [];
    if (this._region && this._outputTime >= this._region.end - SEGMENT_END_EPSILON_SEC) {
      if (this._region.loop) {
        this._seekInternal(this._region.start, {fromRegion: true, emit: true});
        return;
      }
      this._outputTime = this._region.end;
      this.clearRegion();
      this.pause();
      this._syncControls();
      this.onTimeUpdate?.(this._outputTime);
      return;
    }

    const nextIdx = this._activeIndex + 1;
    if (nextIdx < segments.length) {
      const nextSeg = segments[nextIdx];
      const nextUrl = this._segUrl(nextSeg);
      this._outputTime = nextSeg.outputStartSec;
      const trIn = !this.playlist?.replacesClipAudio ? this._cutTransitionAtBoundary(nextIdx) : null;
      const needsTrailingSwap = Boolean(
        trIn && trIn.windowEndSec > trIn.cutSec + 1e-6 && nextSeg.kind !== 'gap' && nextUrl,
      );
      const canSwapOverlapAudio = Boolean(
        this._standbyMeta
        && this._standbyMeta.role === 'overlap_audio'
        && nextSeg.kind === 'box'
        && this._standbyMeta.boxId === nextSeg.boxId
        && this._standbyMeta.url === nextUrl
        && !nextSeg.reverse,
      );
      if (nextSeg.kind === 'gap') {
        this._loadSegmentIntoActive(nextSeg, nextIdx, 0);
      } else if ((this._standbyMeta && this._standbyMeta.role !== 'overlap_audio'
        && this._standbyMeta.index === nextIdx && this._standbyMeta.url === nextUrl)
        || canSwapOverlapAudio) {
        this._swapToStandby(nextSeg, nextIdx, 0);
      } else if (needsTrailingSwap) {
        const standby = this._standbySlot();
        const nextInitialSource = this._segOutputToSource(nextSeg, 0);
        standby.preload = 'auto';
        setMediaSrc(standby, nextUrl);
        safeSetCurrentTime(standby, nextInitialSource);
        this._standbyMeta = {index: nextIdx, url: nextUrl, sourceStartSec: nextInitialSource};
        this._swapToStandby(nextSeg, nextIdx, 0);
      } else {
        this._clearStandby();
        this._loadSegmentIntoActive(nextSeg, nextIdx, 0);
      }
      this._syncAudio(false, {bypassThrottle: true});
      this._syncControls();
      if (this._playing) this._scopesDrawer?.notifyPlaybackState(true);
      this._scopesDrawer?.sampleNow();
      this.onTimeUpdate?.(this._outputTime);
      return;
    }

    // End of final segment.
    if (this._region?.loop) {
      this._seekInternal(this._region.start, {fromRegion: true, emit: true});
      return;
    }
    if (this._loop && !this._region) {
      this._seekInternal(0, {fromRegion: true, emit: true});
      return;
    }
    this._outputTime = this.duration;
    this.clearRegion();
    this.pause();
    this._syncControls();
    this.onTimeUpdate?.(this._outputTime);
    this.onEnded?.();
  }

  updatePlaylist(nextPlaylist) {
    if (!nextPlaylist || this._destroyed) return;
    // Authoritative playlist updates (commit, undo/redo, checkpoint restore, project switch, MCP sync)
    // supersede any transient live-drag overrides.
    this._gradeOverrides.clear();
    this._lookLutOverride = undefined;
    // Always sync non-destructive color grades / look_lut without reloading video slots.
    if (this.playlist && nextPlaylist.key === this.playlist.key) {
      this.playlist.lookLut = nextPlaylist.lookLut ?? null;
      const curSegs = this.playlist.segments ?? [];
      const nextSegs = nextPlaylist.segments ?? [];
      for (let i = 0; i < Math.min(curSegs.length, nextSegs.length); i += 1) {
        curSegs[i].colorGrade = nextSegs[i].colorGrade ?? null;
      }
      this.renderColorGradeFrame();
      return;
    }

    const prevPlaylist = this.playlist;
    const prevTime = this._outputTime;
    const wasPlaying = this._playing;
    const prevActiveSeg = prevPlaylist?.segments?.[this._activeIndex] ?? null;

    this.playlist = nextPlaylist;
    this._evictStaleScrubBuffers();
    this._syncAudioElements();
    this._renderTicks();

    if (!nextPlaylist.segments.length) {
      this.release();
      this._outputTime = 0;
      this._syncControls();
      return;
    }

    let pauseAfterRegionClear = false;
    if (this._region) {
      const clampedStart = clamp(this._region.start, 0, this.duration);
      const clampedEnd = clamp(this._region.end, 0, this.duration);
      if (clampedEnd <= clampedStart + REGION_END_EPSILON_SEC) {
        this.clearRegion();
        pauseAfterRegionClear = wasPlaying;
      } else {
        this._region = {start: clampedStart, end: clampedEnd, loop: this._region.loop};
      }
    }

    const clampedTime = clamp(prevTime, 0, this.duration);
    let targetTime = clampedTime;
    if (this._region && clampedTime >= this._region.end - REGION_END_EPSILON_SEC) {
      if (this._region.loop) {
        targetTime = this._region.start;
      } else {
        targetTime = this._region.end;
        this.clearRegion();
        pauseAfterRegionClear = wasPlaying;
      }
    }
    if (pauseAfterRegionClear) {
      this.pause();
    }
    const shouldResume = wasPlaying && !pauseAfterRegionClear;

    const newIdx = this._findSegmentIndex(targetTime);
    const newSeg = nextPlaylist.segments[newIdx];
    const sameActive = Boolean(
      prevActiveSeg && newSeg
      && Math.abs(targetTime - prevTime) < 1e-4
      && prevActiveSeg.kind === newSeg.kind
      && this._segUrl(prevActiveSeg) === this._segUrl(newSeg)
      && Math.abs(prevActiveSeg.sourceStartSec - newSeg.sourceStartSec) < 1e-4
      && Math.abs(prevActiveSeg.sourceEndSec - newSeg.sourceEndSec) < 1e-4
      && Math.abs(prevActiveSeg.outputStartSec - newSeg.outputStartSec) < 1e-4
      && Math.abs(this._segRate(prevActiveSeg) - this._segRate(newSeg)) < 1e-4
      && Boolean(prevActiveSeg.reverse) === Boolean(newSeg.reverse),
    );

    if (sameActive) {
      const prevAs = prevActiveSeg?.audioSource ?? null;
      const nextAs = newSeg?.audioSource ?? null;
      const sameAudioSource = (!prevAs && !nextAs) || Boolean(
        prevAs && nextAs
        && prevAs.boxId === nextAs.boxId
        && this._segUrl(prevAs) === this._segUrl(nextAs)
        && Math.abs(prevAs.sourceStartSec - nextAs.sourceStartSec) < 1e-4
        && Math.abs(prevAs.sourceEndSec - nextAs.sourceEndSec) < 1e-4
        && Math.abs(this._segRate(prevAs) - this._segRate(nextAs)) < 1e-4,
      );
      this._activeIndex = newIdx;
      this._outputTime = targetTime;
      this._cancelVideoEnvelopes();
      const inTransition = this._syncCutTransitionAudio({forceSeek: !sameAudioSource, allowCurve: this._playing});
      if (!inTransition) {
        const expectedNext = this._nextPreloadIndex();
        const expectedSeg = expectedNext >= 0 ? nextPlaylist.segments[expectedNext] : null;
        if (!expectedSeg || !this._standbyMeta || this._standbyMeta.index !== expectedNext
          || this._standbyMeta.url !== this._segUrl(expectedSeg)
          || Math.abs(this._standbyMeta.sourceStartSec - this._segOutputToSource(expectedSeg, 0)) >= 1e-4) {
          this._standbyMeta = null;
          this._maybePreloadStandby();
        }
      }
      this._applyAudioSettings();
      this._syncAudio(false);
      this._applyAudioMixAt(this._outputTime, {reschedule: true});
      this._syncControls();
      return;
    }

    this._clearStandby();
    this._activeIndex = -1;
    this._seekInternal(targetTime, {fromRegion: true, emit: true});
    if (shouldResume) this.play();
  }

  _renderTicks() {
    this._scrubber.max = String(this.duration);
    const segments = this.playlist?.segments ?? [];
    const total = this.duration;
    const nodes = [];
    if (total > 0) {
      for (let i = 1; i < segments.length; i++) {
        const seg = segments[i];
        const pct = clamp((seg.outputStartSec / total) * 100, 0, 100);
        const tick = document.createElement('span');
        tick.className = seg.kind === 'bridge' ? 'h3csp-tick h3csp-tick-bridge'
          : seg.kind === 'gap' ? 'h3csp-tick h3csp-tick-gap' : 'h3csp-tick';
        tick.style.left = `${pct.toFixed(3)}%`;
        nodes.push(tick);
      }
    }
    this._ticksEl.replaceChildren(...nodes);
  }

  _isFullscreen() {
    return typeof document !== 'undefined' && Boolean(this.root) && document.fullscreenElement === this.root;
  }

  _syncFullscreenButton() {
    const active = this._isFullscreen();
    syncToggleButton(this._fullscreenBtn, {
      pressed: active,
      label: 'Fullscreen',
      title: active ? 'Exit fullscreen' : 'Fullscreen',
      iconKey: active ? 'minimize' : 'maximize',
      createIcon: icon,
    });
  }

  _syncScrubberA11y(timeSec, clipText = '') {
    const base = `${formatTime(timeSec)} of ${formatTime(this.duration)}`;
    const valueText = clipText ? `${base}, ${clipText}` : base;
    if (this._scrubber.getAttribute('aria-valuetext') !== valueText) {
      this._scrubber.setAttribute('aria-valuetext', valueText);
    }
  }

  _syncControls(displayIdx = null) {
    const playing = this._playing;
    syncToggleButton(this._playBtn, {
      pressed: playing,
      label: 'Play',
      title: playing ? 'Pause' : 'Play',
      iconKey: playing ? 'pause' : 'play',
      createIcon: icon,
    });
    this._scrubber.max = String(this.duration);
    this._scrubber.value = String(this._outputTime);
    setText(this._timeEl, `${formatTime(this._outputTime)} / ${formatTime(this.duration)}`);

    const segIdx = displayIdx != null ? displayIdx : this._activeIndex;
    const seg = this.playlist?.segments?.[segIdx] ?? null;
    const totalBoxes = this.playlist?.totalBoxes ?? 0;
    const clipText = !seg ? ''
      : seg.kind === 'gap' ? 'Gap'
      : seg.kind === 'bridge' ? `Bridge ${seg.clipNumber ?? ''}`.trim()
      : `Clip ${seg.clipNumber ?? 1}/${totalBoxes || 1}`;
    setText(this._clipEl, clipText);
    this._syncScrubberA11y(this._outputTime, clipText);

    syncToggleButton(this._muteBtn, {
      pressed: this._muted,
      label: 'Mute',
      title: this._muted ? 'Unmute' : 'Mute',
      iconKey: this._muted ? 'soundOff' : 'sound',
      createIcon: icon,
      activeClass: 'is-muted',
    });
    this._syncFullscreenButton();
  }

  release() {
    closeSequencePlayerFrameCapture(this);
    this._cancelScrubGrains({ immediate: true });
    this._cancelPendingScrub();
    this._cancelPanDrag();
    this._clearStageClickSuppression();
    const wasPlaying = this._playing;
    this._playing = false;
    this._stopTick();
    this._cancelVideoEnvelopes();
    this._region = null;
    this._standbyMeta = null;
    this._trailingCutTransition = null;
    this._pendingActiveSeek = null;
    this._activeIndex = -1;
    this._gapOverlay.hidden = true;
    for (const slot of this._slots) {
      releaseMediaElement(slot);
      const chain = this._videoNodes.get(slot);
      if (chain?.gainNode) this._setGainValue(chain.gainNode, 0);
    }
    for (const slot of [...this._audioNodes.keys()]) this._disconnectAudioChain(slot);
    for (const audio of this._audioElements.values()) {
      releaseMediaElement(audio);
      audio.remove?.();
    }
    this._audioElements.clear();
    this._masterWindowHints.clear();
    this._syncWindowHints.clear();
    this._invalidateAudioMixCache();
    this._emitSilentAudioLevel();
    this._syncControls();
    this._scopesDrawer?.notifyPlaybackState(false);
    this._scopesDrawer?.clear();
    if (wasPlaying) this.onPlayStateChange?.(false);
  }

  get scopesOpen() { return Boolean(this._scopesDrawer?.open); }
  get scopesDrawer() { return this._scopesDrawer ?? null; }

  setScopesOpen(open) {
    this._scopesDrawer?.setOpen(Boolean(open));
  }

  toggleScopes() {
    return this._scopesDrawer?.toggle() ?? false;
  }

  _syncScopesButton() {
    if (!this._scopesBtn) return;
    const open = Boolean(this._scopesDrawer?.open);
    this._scopesBtn.setAttribute('aria-pressed', String(open));
    this._scopesBtn.setAttribute('aria-label', 'Video scopes');
    this._scopesBtn.title = open ? 'Hide live video scopes' : 'Show live video scopes';
  }

  _getScopeSources() {
    if (this._destroyed) return [];
    const seg = this.playlist?.segments?.[this._activeIndex] ?? null;
    if (!seg || seg.kind === 'gap') return [];
    const video = this._activeSlot?.();
    if (!video) return [];
    const totalBoxes = this.playlist?.totalBoxes ?? 0;
    const label = seg.kind === 'bridge'
      ? `Bridge ${seg.clipNumber ?? ''}`.trim()
      : `Clip ${seg.clipNumber ?? 1}/${totalBoxes || 1}`;
    const gradedCanvas = (
      this._gradeCanvas
      && !this._gradeCanvas.hidden
      && Number(this._gradeCanvas.width) > 0
      && Number(this._gradeCanvas.height) > 0
    ) ? this._gradeCanvas : null;
    return [{ id: 'active', slot: 'a', label, video: gradedCanvas || video }];
  }

  get viewerZoom() { return this._viewportController?.viewerZoom ?? 'fit'; }
  get viewerGuide() { return this._viewportController?.viewerGuide ?? 'off'; }
  get panX() { return this._viewportController?.panX ?? 0; }
  get panY() { return this._viewportController?.panY ?? 0; }
  get _panDragging() { return this._viewportController?.isPanDragging ?? false; }

  getGuideRect() {
    return this._viewportController?.getGuideRect() ?? {left: 0, top: 0, width: this._defaultWidth, height: this._defaultHeight};
  }

  _activeCropX() {
    if (this._cropXOverride != null) return this._cropXOverride;
    const seg = this.playlist?.segments?.[this._activeIndex];
    if (seg) {
      if (seg.cropX != null) {
        const segCrop = Number(seg.cropX);
        if (Number.isFinite(segCrop)) return Math.max(-1, Math.min(1, segCrop));
      }
      return 0;
    }
    if (this._getActiveCropX) {
      const val = Number(this._getActiveCropX());
      if (Number.isFinite(val)) return Math.max(-1, Math.min(1, val));
    }
    return 0;
  }

  setActiveCropX(cropX) {
    if (cropX == null) {
      this._cropXOverride = null;
    } else {
      const num = Number(cropX);
      this._cropXOverride = Number.isFinite(num) ? Math.max(-1, Math.min(1, num)) : 0;
    }
    this.syncViewerLayout();
  }

  getCropGuideRect() {
    return this._viewportController?.getCropGuideRect() ?? null;
  }

  _isPanInteractionBlocked() {
    try {
      return Boolean(this.isViewerInteractionBlocked?.());
    } catch {
      return false;
    }
  }

  _activeVideoDims() {
    const active = this._activeSlot?.();
    const vw = Number(active?.videoWidth) || 0;
    const vh = Number(active?.videoHeight) || 0;
    if (vw > 0 && vh > 0) return {width: vw, height: vh};
    return {width: 0, height: 0};
  }

  setViewerZoom(zoom, opts) {
    this._viewportController?.setViewerZoom(zoom, opts);
  }

  _cancelPanDrag() {
    this._viewportController?.cancelPanDrag();
  }

  _clearStageClickSuppression() {
    this._viewportController?.clearStageClickSuppression();
  }

  resetViewerZoom(opts) {
    return this._viewportController?.resetViewerZoom(opts) ?? false;
  }

  setViewerGuide(guide, opts) {
    this._viewportController?.setViewerGuide(guide, opts);
  }

  syncViewerLayout() {
    this._viewportController?.syncLayout();
  }

  // -------------------------------------------------------------------------
  // Real-time WebGL2 primary color grading & 3D LUT preview (+ CSS fallback)
  // -------------------------------------------------------------------------

  get webgl2GradingAvailable() {
    return Boolean(this._gradeRenderer?.webgl2Available);
  }

  setSegmentGrade(boxId, grade) {
    if (!boxId || this._destroyed) return;
    if (grade == null) {
      this._gradeOverrides.delete(boxId);
    } else {
      const norm = normalizeColorGrade(grade);
      if (!norm) this._gradeOverrides.delete(boxId);
      else this._gradeOverrides.set(boxId, norm);
      if (norm?.lut_name) this._ensureLutLoaded(norm.lut_name);
    }
    this.renderColorGradeFrame();
  }

  setLookLut(lookLut) {
    if (this._destroyed) return;
    this._lookLutOverride = lookLut === undefined ? undefined : normalizeLookLut(lookLut);
    if (this._lookLutOverride?.lut_name) this._ensureLutLoaded(this._lookLutOverride.lut_name);
    this.renderColorGradeFrame();
  }

  clearGradeOverrides() {
    if (this._destroyed) return;
    this._gradeOverrides.clear();
    this._lookLutOverride = undefined;
    this.renderColorGradeFrame();
  }

  invalidateLutCache() {
    if (this._destroyed) return;
    this._lutCache.clear();
    this._lutFailedAt?.clear();
    this._gradeRenderer?.invalidateLuts?.();
    this.renderColorGradeFrame();
  }

  setGradeBypass(bypass) {
    if (this._destroyed) return;
    this._gradeBypass = Boolean(bypass);
    this.renderColorGradeFrame();
  }

  setParsedLut(lutName, parsedLut) {
    if (!lutName) return;
    if (parsedLut) this._lutCache.set(lutName, parsedLut);
    else this._lutCache.delete(lutName);
    this.renderColorGradeFrame();
  }

  _effectiveLookLut() {
    return this._lookLutOverride !== undefined ? this._lookLutOverride : (this.playlist?.lookLut ?? null);
  }

  _effectiveGradeForSegment(seg) {
    if (!seg || seg.kind !== 'box') return null;
    if (seg.boxId && this._gradeOverrides.has(seg.boxId)) {
      return this._gradeOverrides.get(seg.boxId);
    }
    return seg.colorGrade ?? null;
  }

  _ensureLutLoaded(lutName) {
    if (!lutName || this._lutCache.has(lutName) || !this._fetchImpl) return;
    const failedAt = this._lutFailedAt?.get(lutName);
    if (failedAt != null && (Date.now() - failedAt) < 5000) return;
    this._lutFailedAt?.delete(lutName);
    this._lutCache.set(lutName, 'loading');
    const url = `/h3c/api/v1/luts/${encodeURIComponent(lutName)}`;
    Promise.resolve(this._fetchImpl(url))
      .then((res) => (res && res.ok ? res.text() : null))
      .then((text) => {
        if (this._destroyed) return;
        if (!text) {
          this._lutCache.delete(lutName);
          this._lutFailedAt?.set(lutName, Date.now());
          return;
        }
        try {
          const parsed = parseCubeLut(text, {name: lutName});
          this._lutFailedAt?.delete(lutName);
          this._lutCache.set(lutName, parsed);
          this.renderColorGradeFrame();
        } catch {
          this._lutCache.delete(lutName);
          this._lutFailedAt?.set(lutName, Date.now());
        }
      })
      .catch(() => {
        if (!this._destroyed) {
          this._lutCache.delete(lutName);
          this._lutFailedAt?.set(lutName, Date.now());
        }
      });
  }

  renderColorGradeFrame() {
    if (this._destroyed || !this._gradeCanvas) return;
    const segments = this.playlist?.segments ?? [];
    const seg = segments[this._activeIndex] ?? null;
    const active = this._activeSlot();
    const standby = this._standbySlot();
    if (standby?.style) standby.style.filter = '';

    if (this._gradeBypass || !seg || seg.kind === 'gap' || !active) {
      this._gradeCanvas.hidden = true;
      if (active?.style) active.style.filter = '';
      return;
    }

    const grade = this._effectiveGradeForSegment(seg);
    const lookLut = this._effectiveLookLut();
    const gradeActive = isColorGradeActive(grade);
    const lookActive = isLookLutActive(lookLut);

    if (!gradeActive && !lookActive) {
      this._gradeCanvas.hidden = true;
      if (active.style) active.style.filter = '';
      return;
    }

    if (gradeActive && grade?.lut_name) this._ensureLutLoaded(grade.lut_name);
    if (lookActive && lookLut?.lut_name) this._ensureLutLoaded(lookLut.lut_name);

    const clipLutObj = gradeActive && grade?.lut_name ? this._lutCache.get(grade.lut_name) : null;
    const lookLutObj = lookActive && lookLut?.lut_name ? this._lutCache.get(lookLut.lut_name) : null;
    const clipLut = clipLutObj && clipLutObj !== 'loading' ? clipLutObj : null;
    const lookLutParsed = lookLutObj && lookLutObj !== 'loading' ? lookLutObj : null;

    if (this._gradeRenderer?.webgl2Available) {
      const rendered = this._gradeRenderer.renderFrame(active, {
        grade: gradeActive ? grade : null,
        clipLut,
        lookLut: lookLutParsed,
        lookLutIntensity: lookActive ? Number(lookLut.lut_intensity ?? 1) : 0,
      });
      if (rendered) {
        this._gradeCanvas.hidden = false;
        if (active.style) active.style.filter = '';
        if (this._scopesDrawer?.open) this._scopesDrawer.requestSample?.();
        return;
      }
    }

    // Graceful CSS filter fallback when WebGL2 is unavailable or video frame not yet decoded
    this._gradeCanvas.hidden = true;
    if (active.style) {
      active.style.filter = gradeActive ? buildCssFilterFallback(grade) : '';
    }
    if (this._scopesDrawer?.open) this._scopesDrawer.requestSample?.();
  }

  destroy() {
    this._destroyed = true;
    this._scrubPlaylistEpoch += 1;
    this._cancelScrubGrains({ immediate: true });
    for (const pending of this._scrubAudioPending.values()) {
      pending.stale = true;
      try { pending.controller?.abort?.(); } catch { /* ignore */ }
    }
    this._scrubAudioCache.clear();
    this._scrubAudioPending.clear();
    this._scrubAudioFailed.clear();
    this.release();
    this._gradeRenderer?.destroy();
    this._gradeRenderer = null;
    this._lutCache.clear();
    this._gradeOverrides.clear();
    this._scopesDrawer?.destroy();
    this._scopesDrawer = null;
    this._viewportController?.destroy();
    this._viewportController = null;
    for (const chain of this._videoNodes.values()) {
      try { chain.source?.disconnect?.(); } catch { /* ignore */ }
      try { chain.gainNode?.disconnect?.(); } catch { /* ignore */ }
    }
    this._videoNodes.clear();
    if (this._analysers) {
      for (const node of this._analysers) {
        try { node?.disconnect?.(); } catch { /* ignore */ }
      }
      this._analysers = null;
    }
    if (this._splitter) {
      try { this._splitter.disconnect?.(); } catch { /* ignore */ }
      this._splitter = null;
    }
    if (this._masterGain) {
      try { this._masterGain.disconnect?.(); } catch { /* ignore */ }
      this._masterGain = null;
    }
    if (this._mixBus) {
      try { this._mixBus.disconnect?.(); } catch { /* ignore */ }
      this._mixBus = null;
    }
    this._meterBuffers = null;
    if (this._audioCtx) {
      try { void this._audioCtx.close?.()?.catch?.(() => {}); } catch { /* ignore */ }
      this._audioCtx = null;
    }
    if (typeof document !== 'undefined' && typeof document.removeEventListener === 'function' && this._onFullscreenChange) {
      document.removeEventListener('fullscreenchange', this._onFullscreenChange);
    }
    for (const [el, type, fn] of this._slotListeners) el.removeEventListener(type, fn);
    this._slotListeners.length = 0;
    this._failedProxyUrls.clear();
    this.root.remove?.();
  }
}
