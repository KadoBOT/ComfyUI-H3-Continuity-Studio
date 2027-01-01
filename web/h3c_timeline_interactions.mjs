// Shared timeline interaction, snap resolver, H3 frame-grid fitting, and view adapters.
import * as tracks from './h3c_tracks.mjs?v=59007ed75699';
import * as model from './h3c_timeline_model.mjs?v=9eaece9545c2';

export const SNAP_BYPASS_KEY = 'Alt';

// Dedicated snap-bypass modifier (Alt/Option) kept separate from Shift+Drag seam sliding and slipping.
export function isSnapBypass(event) {
  return Boolean(event?.altKey);
}

/**
 * Collect candidate timeline snap points (other clip edges, markers, playhead, and audio beats).
 * Returns an array of `{ frame: number, kind: 'clip' | 'marker' | 'playhead' | 'beat' }`.
 */
export function collectSnapPoints(
  state,
  {
    id = null,
    excludeIds = null,
    playhead = null,
    audioLanes = null,
    includeClipEdges = true,
    includeMarkers = true,
    includePlayhead = true,
    includeBeats = true,
  } = {},
) {
  const points = [];
  const excluded = excludeIds ? new Set(excludeIds) : (id != null ? new Set([id]) : new Set());

  if (includeClipEdges && state?.boxes?.length) {
    for (const p of tracks.placements(state)) {
      if (excluded.has(p.id)) continue;
      if (Number.isFinite(p.start)) points.push({ frame: Math.round(p.start), kind: 'clip' });
      if (Number.isFinite(p.end)) points.push({ frame: Math.round(p.end), kind: 'clip' });
    }
  }

  if (includeMarkers && Array.isArray(state?.markers)) {
    for (const m of state.markers) {
      if (Number.isFinite(m?.frame)) points.push({ frame: Math.round(m.frame), kind: 'marker' });
    }
  }

  if (includePlayhead && Number.isFinite(playhead)) {
    points.push({ frame: Math.max(0, Math.round(playhead)), kind: 'playhead' });
  }

  if (includeBeats && audioLanes) {
    const beats = typeof audioLanes.snapBeatFrames === 'function'
      ? audioLanes.snapBeatFrames()
      : (audioLanes.snapping && typeof audioLanes.beatFrames === 'function' ? audioLanes.beatFrames() : null);
    for (const beat of beats ?? []) {
      if (Number.isFinite(beat)) points.push({ frame: Math.max(0, Math.round(beat)), kind: 'beat' });
    }
  }

  return points;
}

/**
 * Fit a frame count to the H3 frame grid (`model.snapFrames` or `model.fitExact`),
 * optionally clamping to `maxDuration` while staying on the 17-frame grid.
 */
export function fitGridDuration(rawFrames, grid = {}) {
  const {
    exact = false,
    fresh = false,
    context = 39,
    maxFrames = model.MAX_FRAMES,
    maxDuration = Infinity,
    fallbackFrames = null,
  } = grid;

  if (exact) {
    const fitted = model.fitExact(rawFrames, fresh, context, maxFrames);
    return Number.isFinite(maxDuration) ? Math.max(1, Math.min(Math.floor(maxDuration), fitted)) : fitted;
  }

  let snapped = model.snapFrames(rawFrames, fresh, context, maxFrames);
  if (Number.isFinite(maxDuration) && snapped > maxDuration) {
    const offset = fresh ? model.GRID_BASE : 0;
    const maxSteps = Math.floor((maxDuration - offset) / model.GRID);
    if (maxSteps >= 1) {
      snapped = model.GRID * maxSteps + offset;
    } else if (Number.isFinite(fallbackFrames) && fallbackFrames > 0) {
      snapped = fallbackFrames;
    } else {
      snapped = Math.max(1, Math.floor(maxDuration));
    }
  }
  return snapped;
}

/**
 * Shared snap resolver for move, trim, resize, and range drags.
 * When `grid` is provided for an `'end'` resize, integrates H3 frame-grid fitting so
 * `guide` ALWAYS matches the exact final committed edge frame.
 */
export function resolveSnap(
  state,
  {
    id = null,
    track = null,
    start = 0,
    end = 1,
    tolerance = 4,
    bypass = false,
    playhead = null,
    audioLanes = null,
    edge = 'move',
    excludeIds = null,
    minDuration = 1,
    grid = null,
    includeClipEdges = true,
    includeMarkers = true,
    includePlayhead = true,
    includeBeats = true,
  } = {},
) {
  const minDur = Math.max(1, Math.round(minDuration) || 1);
  const rawDuration = Math.max(minDur, Math.round(end - start));
  let nextStart = Math.max(0, Math.round(start));
  let nextEnd = edge === 'move' ? nextStart + rawDuration : Math.max(nextStart + minDur, Math.round(end));
  let guide = null;
  let guideKind = null;
  let snappedTo = null;

  if (!bypass) {
    const points = collectSnapPoints(state, {
      id,
      excludeIds,
      playhead,
      audioLanes,
      includeClipEdges,
      includeMarkers,
      includePlayhead,
      includeBeats,
    });
    const anchors = edge === 'end' ? [nextEnd] : edge === 'start' ? [nextStart] : [nextStart, nextEnd];
    let best = null;
    for (const pt of points) {
      for (const anchor of anchors) {
        const delta = pt.frame - anchor;
        const abs = Math.abs(delta);
        if (abs <= tolerance && (!best || abs < Math.abs(best.delta))) {
          best = { delta, point: pt.frame, kind: pt.kind };
        }
      }
    }
    if (best) {
      snappedTo = best.point;
      guideKind = best.kind;
      if (edge === 'end') {
        nextEnd = Math.max(nextStart + minDur, nextEnd + best.delta);
        guide = nextEnd;
      } else if (edge === 'start') {
        nextStart = Math.max(0, Math.min(nextEnd - minDur, nextStart + best.delta));
        guide = nextStart;
      } else {
        const moved = Math.max(0, nextStart + best.delta);
        const appliedDelta = moved - nextStart;
        nextStart = moved;
        nextEnd = nextStart + rawDuration;
        guide = best.delta === appliedDelta ? best.point : nextStart;
      }
    }
  }

  if (grid && edge === 'end') {
    const maxF = grid.maxFrames ?? model.maxFrames(state);
    const fitted = fitGridDuration(nextEnd - nextStart, { ...grid, maxFrames: maxF });
    nextEnd = nextStart + fitted;
    if (guide !== null) {
      // Align the guide to the exact final committed frame after H3 grid fitting.
      guide = nextEnd;
    } else if (!bypass && grid.showGridGuide) {
      guide = nextEnd;
      guideKind = 'grid';
    }
  }

  return { start: nextStart, end: nextEnd, guide, guideKind, snappedTo, track };
}

/**
 * Resolve snap for a single frame position (e.g. ruler In/Out range handle or audio edge).
 */
export function resolveSnapFrame(
  state,
  frame,
  {
    id = null,
    excludeIds = null,
    tolerance = 4,
    bypass = false,
    playhead = null,
    audioLanes = null,
    minFrame = 0,
    maxFrame = Infinity,
    includeClipEdges = true,
    includeMarkers = true,
    includePlayhead = true,
    includeBeats = true,
  } = {},
) {
  const clamped = Math.max(minFrame, Math.min(maxFrame, Math.round(frame)));
  if (bypass) return { frame: clamped, guide: null, guideKind: null };
  const res = resolveSnap(state, {
    id,
    excludeIds,
    start: clamped,
    end: clamped + Math.max(1, Math.ceil(Number(tolerance) || 0)) + 1,
    tolerance,
    bypass: false,
    playhead,
    audioLanes,
    edge: 'start',
    minDuration: 1,
    includeClipEdges,
    includeMarkers,
    includePlayhead,
    includeBeats,
  });
  const finalFrame = Math.max(minFrame, Math.min(maxFrame, res.start));
  return {
    frame: finalFrame,
    guide: res.guide !== null ? finalFrame : null,
    guideKind: res.guide !== null ? res.guideKind : null,
  };
}

/**
 * Thin percentage-coordinate view adapter for `TrackEditor` (`web/h3c_track_editor.mjs`).
 */
export function createPercentTrackAdapter({ span, widthPx }) {
  const safeSpan = Math.max(1, Number(span) || 1);
  const safeWidth = Math.max(1, Number(widthPx) || 1);
  return {
    span: safeSpan,
    widthPx: safeWidth,
    frameToPos(frame) {
      return `${(100 * (Number(frame) || 0)) / safeSpan}%`;
    },
    durationToSize(frames) {
      return `${(100 * Math.max(0, Number(frames) || 0)) / safeSpan}%`;
    },
    deltaPxToFrames(dx) {
      return Math.round(((Number(dx) || 0) * safeSpan) / safeWidth);
    },
    toleranceFrames(px = 7) {
      return Math.max(1, Math.ceil(((Number(px) || 7) * safeSpan) / safeWidth));
    },
    applyGeometry(el, { start, frames } = {}) {
      if (!el?.style) return;
      if (start !== undefined) el.style.left = `${(100 * start) / safeSpan}%`;
      if (frames !== undefined) el.style.width = `${(100 * Math.max(0, frames)) / safeSpan}%`;
    },
    placeGuide(guideEl, frame) {
      if (!guideEl) return;
      if (frame == null) {
        guideEl.hidden = true;
        return;
      }
      guideEl.hidden = false;
      guideEl.style.left = `${(100 * frame) / safeSpan}%`;
    },
  };
}

/**
 * Thin pixel-coordinate view adapter for `ExpandedTimeline` (`web/h3c_expanded_timeline.mjs`).
 */
export function createPixelTrackAdapter({ frameToX, xToFrame = null, pxPerFrame = 1, trackPadX = 0, guideOffsetX = 0 }) {
  const safePpf = Math.max(0.1, Number(pxPerFrame) || 1);
  return {
    pxPerFrame: safePpf,
    trackPadX,
    frameToX(frame) {
      return typeof frameToX === 'function' ? frameToX(frame) : trackPadX + (Number(frame) || 0) * safePpf;
    },
    xToFrame(x) {
      if (typeof xToFrame === 'function') return xToFrame(x);
      return Math.max(0, Math.round(((Number(x) || 0) - trackPadX) / safePpf));
    },
    frameToPos(frame) {
      return `${this.frameToX(frame)}px`;
    },
    deltaPxToFrames(dx) {
      return Math.round((Number(dx) || 0) / safePpf);
    },
    toleranceFrames(px = 8) {
      return Math.max(1, Math.ceil((Number(px) || 8) / safePpf));
    },
    applyCardGeometry(colEl, { leftPx, widthPx } = {}) {
      if (!colEl?.style) return;
      if (leftPx !== undefined) colEl.style.left = `${Math.round(leftPx)}px`;
      if (widthPx !== undefined) colEl.style.width = `${Math.max(44, Math.round(widthPx))}px`;
    },
    placeGuide(guideEl, frame) {
      if (!guideEl) return;
      if (frame == null) {
        guideEl.hidden = true;
        return;
      }
      guideEl.hidden = false;
      guideEl.style.left = `${Math.round(this.frameToX(frame) + guideOffsetX)}px`;
    },
  };
}

/**
 * Shared pointer drag lifecycle helper with pointer capture, drag-threshold disambiguation,
 * pointercancel handling, and Escape key cancellation.
 * Returns an `abort()` function that cancels the drag cleanly.
 */
export function bindPointerDrag({
  target,
  listenerTarget = null,
  event,
  dragThresholdPx = 0,
  onStart = null,
  onMove = null,
  onEnd = null,
  onCancel = null,
} = {}) {
  const pointerId = event?.pointerId;
  const originX = event?.clientX ?? 0;
  const originY = event?.clientY ?? 0;
  const host = listenerTarget ?? target ?? globalThis.window;
  const keyHost = globalThis.window ?? globalThis.document;
  let active = dragThresholdPx <= 0;
  let ended = false;

  if (active && target?.setPointerCapture && pointerId !== undefined) {
    try { target.setPointerCapture(pointerId); } catch {}
  }
  if (active) onStart?.(event);

  const cleanup = () => {
    if (ended) return;
    ended = true;
    host?.removeEventListener?.('pointermove', handleMove);
    host?.removeEventListener?.('pointerup', handleUp);
    host?.removeEventListener?.('pointercancel', handleCancel);
    keyHost?.removeEventListener?.('keydown', handleKeyDown, true);
    if (target?.releasePointerCapture && pointerId !== undefined) {
      try { target.releasePointerCapture(pointerId); } catch {}
    }
  };

  const handleMove = (e) => {
    if (ended) return;
    if (pointerId !== undefined && e.pointerId !== undefined && e.pointerId !== pointerId) return;
    const dx = (e.clientX ?? originX) - originX;
    const dy = (e.clientY ?? originY) - originY;
    if (!active) {
      if (Math.hypot(dx, dy) < dragThresholdPx) return;
      active = true;
      if (target?.setPointerCapture && pointerId !== undefined) {
        try { target.setPointerCapture(pointerId); } catch {}
      }
      onStart?.(e);
    }
    onMove?.(e, { dx, dy, originX, originY });
  };

  const handleUp = (e) => {
    if (ended) return;
    if (pointerId !== undefined && e.pointerId !== undefined && e.pointerId !== pointerId) return;
    const wasActive = active;
    cleanup();
    onEnd?.(e, { dragged: wasActive });
  };

  const handleCancel = (e) => {
    if (ended) return;
    if (pointerId !== undefined && e?.pointerId !== undefined && e.pointerId !== pointerId) return;
    const wasActive = active;
    cleanup();
    if (wasActive) onCancel?.(e);
  };

  const handleKeyDown = (e) => {
    if (ended || e?.key !== 'Escape') return;
    e.preventDefault?.();
    e.stopPropagation?.();
    const wasActive = active;
    cleanup();
    if (wasActive) onCancel?.(e);
  };

  host?.addEventListener?.('pointermove', handleMove);
  host?.addEventListener?.('pointerup', handleUp);
  host?.addEventListener?.('pointercancel', handleCancel);
  keyHost?.addEventListener?.('keydown', handleKeyDown, true);

  return function abort() {
    if (ended) return;
    const wasActive = active;
    cleanup();
    if (wasActive) onCancel?.(null);
  };
}
