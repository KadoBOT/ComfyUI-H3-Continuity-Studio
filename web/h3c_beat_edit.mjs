// NLE rhythmic editing & split-edit toolkit:
// 1. Stamp / clear musical beat & bar markers on the Timeline ruler (preserving manual user markers).
// 2. Auto-conform or subdivide unrendered/selected clips to detected beat/bar intervals (H3 17k+5/17k grid or exact: true).
// 3. 1-click J-Cut & L-Cut split-edit presets (±0.25s / 6f, ±0.5s / 12f, ±1.0s / 24f) across multi-track overlaps & adjacent cuts.
import {ensureThemeStyle} from './h3c_theme.mjs?v=51de5e61ad5a';
import * as tracks from './h3c_tracks.mjs?v=379e53bb6cfc';
import * as model from './h3c_timeline_model.mjs?v=7a078ca25338';
import {pruneWindows, resolveWindows} from './h3c_audio_windows.mjs?v=33fd225a7b54';
import {setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import {commitWithUndoToast, isEditorReadOnly} from './h3c_history.mjs?v=a95ce4ce3274';

export const STYLE_ID = 'h3c-beat-edit-style';
export const BEAT_MARKER_PREFIX = 'm_beat_';
export const SPLIT_EDIT_PATCH_PREFIX = 'p_split_';
export const DOWNBEAT_COLOR = '#F2C96D';
export const SUBBEAT_COLOR = '#C6953B';
export const BEAT_MARKER_INTERVALS = [1, 2, 4];
export const BEAT_CUT_INTERVALS = [1, 2, 4, 8, 16];
export const BEAT_TIMING_MODES = ['grid', 'exact'];
export const SPLIT_EDIT_PRESETS = [
  {frames: 6, seconds: 0.25, label: '0.25s', detail: '0.25s (6f)'},
  {frames: 12, seconds: 0.5, label: '0.5s', detail: '0.5s (12f)'},
  {frames: 24, seconds: 1.0, label: '1.0s', detail: '1.0s (24f)'},
];

const BEAT_LABEL_RE = /^(?:Bar \d+(?:\s*·.*)?|Beat \d+(?:\.\d+)?(?:\s*·.*)?)$/i;

const CSS = `
.h3cbe-panel { display: flex; flex-direction: column; gap: 5px; padding: 6px 8px; margin: 2px 0 4px;
  border: 1px solid var(--h3c-border); border-radius: 5px; background: var(--h3c-surface-low); }
.h3cbe-row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; min-width: 0; }
.h3cbe-tag { font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: .04em; color: var(--h3c-text); white-space: nowrap; }
.h3cbe-sep { width: 1px; height: 16px; background: var(--h3c-border); flex: 0 0 1px; }
.h3cbe-btn.is-active, .h3cbe-btn[aria-pressed="true"] { background: var(--h3b-pressed); border-color: var(--h3b-accent-line); color: var(--h3c-text-strong); }
.h3cbe-split-bar { display: flex; flex-direction: column; gap: 4px; margin: 4px 0; padding: 5px 6px;
  border: 1px solid var(--h3c-border); border-radius: 5px; background: var(--h3c-surface-low); }
.h3cbe-split-group { display: inline-flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.h3cbe-split-caption { font-size: 11px; color: var(--h3c-text-muted); min-width: 38px; font-weight: 600; }
.h3cbe-status { margin: 0; font-size: 11px; color: var(--h3c-text-muted); }
.h3cbe-status:empty { display: none; }
`;

export function ensureBeatEditStyles() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head) return;
  if (document.getElementById?.(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
};

function allUsedIds(state) {
  const used = new Set();
  for (const box of state?.boxes ?? []) {
    if (box?.id) used.add(box.id);
    for (const layer of box?.layers ?? []) if (layer?.id) used.add(layer.id);
    for (const patch of box?.patches ?? []) if (patch?.id) used.add(patch.id);
  }
  for (const track of state?.tracks ?? []) if (track?.id) used.add(track.id);
  for (const sw of state?.overlap_switches ?? []) if (sw?.id) used.add(sw.id);
  for (const marker of state?.markers ?? []) if (marker?.id) used.add(marker.id);
  return used;
}

function allocatePrefixedId(used, prefix) {
  let n = 1;
  while (used.has(`${prefix}${n}`)) n += 1;
  const id = `${prefix}${n}`;
  used.add(id);
  return id;
}

// A stamped beat marker carries `m_beat_*` and an unmodified Bar/Beat label.
// If a user renames a beat marker into a custom note, it stops matching so Clear Beat Markers preserves their note.
export function isBeatMarker(marker) {
  if (!marker || typeof marker.id !== 'string' || !marker.id.startsWith(BEAT_MARKER_PREFIX)) return false;
  const label = String(marker.label ?? '').trim();
  return label === '' || BEAT_LABEL_RE.test(label);
}

export function countBeatMarkers(state) {
  return (state?.markers ?? []).filter(isBeatMarker).length;
}

export function isSplitEditPatch(patch) {
  return Boolean(
    patch
    && typeof patch.id === 'string'
    && patch.id.startsWith(SPLIT_EDIT_PATCH_PREFIX)
    && patch.kind === 'audio_patch',
  );
}

// Map source-audio `beatSeconds` (from h3c_waveform.mjs:beatTimes) through `clip`'s active Timeline window(s)
// into sorted, frame-deduplicated musical beat & downbeat events.
export function resolveClipBeatEvents(
  state,
  clip,
  beatSeconds,
  {beatsPerBar = 4, phaseOffset = 0, fps = model.FPS} = {},
) {
  if (!clip || !Array.isArray(beatSeconds) || !beatSeconds.length) return [];
  const barLen = Math.max(1, Math.round(Number(beatsPerBar) || 4));
  const phase = Math.max(0, Math.round(Number(phaseOffset) || 0));
  const boxSpans = Array.isArray(state?.boxes) ? model.audioBoxSpans(state) : [];
  const windows = resolveWindows(clip, boxSpans);
  const raw = [];
  for (const sourceSec of beatSeconds) {
    if (!Number.isFinite(sourceSec) || sourceSec < 0) continue;
    for (const win of windows) {
      if (sourceSec + 1e-9 >= win.source_start && sourceSec < win.source_start + win.duration + 1e-6) {
        const timeSec = win.start + (sourceSec - win.source_start);
        if (timeSec >= -1e-6) {
          raw.push({
            timeSec: Math.max(0, timeSec),
            sourceSec,
            frame: Math.max(0, Math.round(Math.max(0, timeSec) * fps)),
          });
        }
      }
    }
  }
  raw.sort((a, b) => a.timeSec - b.timeSec || a.sourceSec - b.sourceSec);

  const byFrame = new Map();
  raw.forEach((item, idx) => {
    const musicalIndex = idx + phase;
    const bar = Math.floor(musicalIndex / barLen) + 1;
    const beatInBar = (musicalIndex % barLen) + 1;
    const isDownbeat = beatInBar === 1;
    const event = {
      index: idx,
      bar,
      beatInBar,
      isDownbeat,
      label: isDownbeat ? `Bar ${bar}` : `Beat ${bar}.${beatInBar}`,
      timeSec: item.timeSec,
      sourceSec: item.sourceSec,
      frame: item.frame,
      slot: clip.slot ?? null,
    };
    const prev = byFrame.get(event.frame);
    if (!prev || (!prev.isDownbeat && event.isDownbeat)) {
      byFrame.set(event.frame, event);
    }
  });
  return [...byFrame.values()].sort((a, b) => a.frame - b.frame);
}

// Stamp undo-safe musical beat/bar markers onto `state.markers` without overwriting manual user markers.
export function stampBeatMarkers(state, beatEvents, {every = 1, clearExisting = true} = {}) {
  if (!state || typeof state !== 'object') throw new Error('Timeline state is required.');
  const step = Math.max(1, Math.round(Number(every) || 1));
  const events = Array.isArray(beatEvents) ? beatEvents : [];
  const existing = Array.isArray(state.markers) ? state.markers : [];

  let cleared = 0;
  const kept = [];
  for (const marker of existing) {
    if (clearExisting && isBeatMarker(marker)) {
      cleared += 1;
    } else {
      kept.push(marker);
    }
  }

  const userFrames = new Set(kept.filter((m) => !isBeatMarker(m)).map((m) => m.frame));
  const stampedFrames = new Set(kept.map((m) => m.frame));
  const used = allUsedIds({...state, markers: kept});

  const addedMarkers = [];
  let skippedUser = 0;
  for (const ev of events) {
    if (!ev || !Number.isFinite(ev.frame) || ev.frame < 0) continue;
    if ((ev.index % step) !== 0) continue;
    const frame = Math.max(0, Math.round(ev.frame));
    if (userFrames.has(frame)) {
      skippedUser += 1;
      continue;
    }
    if (stampedFrames.has(frame)) continue;
    stampedFrames.add(frame);
    const marker = {
      id: allocatePrefixedId(used, BEAT_MARKER_PREFIX),
      frame,
      label: ev.label || (ev.isDownbeat ? `Bar ${ev.bar ?? 1}` : `Beat ${ev.bar ?? 1}.${ev.beatInBar ?? 1}`),
      color: ev.isDownbeat ? DOWNBEAT_COLOR : SUBBEAT_COLOR,
    };
    kept.push(marker);
    addedMarkers.push(marker);
  }

  kept.sort((a, b) => a.frame - b.frame || String(a.id).localeCompare(String(b.id)));
  if (kept.length) state.markers = kept;
  else delete state.markers;

  return {
    added: addedMarkers.length,
    cleared,
    skippedUser,
    totalBeatMarkers: kept.filter(isBeatMarker).length,
    markers: addedMarkers,
  };
}

// Clear only stamped beat/bar markers, keeping manual user notes/markers 100% intact.
export function clearBeatMarkers(state) {
  if (!state?.markers?.length) return {cleared: 0, remaining: 0};
  const kept = [];
  let cleared = 0;
  for (const marker of state.markers) {
    if (isBeatMarker(marker)) cleared += 1;
    else kept.push(marker);
  }
  if (kept.length) state.markers = kept;
  else delete state.markers;
  return {cleared, remaining: kept.length};
}

function medianStepFrames(points, fallback = 48) {
  if (points.length < 2) return fallback;
  const diffs = [];
  for (let i = 1; i < points.length; i += 1) {
    const d = points[i] - points[i - 1];
    if (d > 0) diffs.push(d);
  }
  if (!diffs.length) return fallback;
  diffs.sort((a, b) => a - b);
  return diffs[Math.floor(diffs.length / 2)];
}

// Compute musical cut boundary frames (every `beatsPerCut` beats), optionally covering `[startFrame, endFrame]`.
export function buildBeatCutBoundaries(
  beatEvents,
  {beatsPerCut = 4, startFrame = 0, endFrame = null} = {},
) {
  const step = Math.max(1, Math.round(Number(beatsPerCut) || 4));
  const events = (Array.isArray(beatEvents) ? beatEvents : [])
    .filter((ev) => ev && Number.isFinite(ev.frame) && ev.frame >= 0)
    .sort((a, b) => a.frame - b.frame);
  if (!events.length) return [];

  const chosen = events.filter((ev) => (ev.index % step) === 0).map((ev) => Math.round(ev.frame));
  if (!chosen.length) chosen.push(Math.round(events[0].frame));

  const points = [];
  const start = Math.max(0, Math.round(Number(startFrame) || 0));
  if (chosen[0] > start) points.push(start);
  for (const f of chosen) {
    if (f < start) continue;
    if (!points.length || f > points[points.length - 1]) points.push(f);
  }

  const period = Math.max(4, medianStepFrames(chosen, step * 12));
  if (Number.isFinite(endFrame) && endFrame > (points[points.length - 1] ?? start)) {
    const targetEnd = Math.round(endFrame);
    while ((points[points.length - 1] ?? start) + period < targetEnd - 2) {
      points.push(points[points.length - 1] + period);
    }
    if (targetEnd > (points[points.length - 1] ?? start)) points.push(targetEnd);
  } else if (points.length === 1) {
    points.push(points[0] + period);
  }
  return points;
}

function splitLongSpan(totalFramesCount, maxLimit) {
  const chunks = [];
  let rem = Math.max(1, Math.round(totalFramesCount));
  const cap = Math.max(22, maxLimit);
  while (rem > cap) {
    const take = rem - cap < 22 ? Math.floor(rem / 2) : cap;
    chunks.push(take);
    rem -= take;
  }
  chunks.push(rem);
  return chunks;
}

function boxIsProtected(state, index, isRendered = null) {
  const box = state?.boxes?.[index];
  if (!box) return true;
  if (tracks.isBoxOnLockedTrack(state, box)) return true;
  if (box.imported === true || Boolean(box.freeze)) return true;
  if (typeof box.source_take === 'string' && box.source_take.trim()) return true;
  if (typeof isRendered === 'function' && isRendered(index, box)) return true;
  return false;
}

function cloneSubdividedBoxMeta(box, {keepFirst = false, keepLast = false} = {}) {
  const copy = {};
  for (const key of [
    'prompt', 'prompt_spec', 'flf_refmods', 'memory', 'cast', 'schedule',
    'beat', 'prompt_origin', 'dialogue',
  ]) {
    if (Object.hasOwn(box, key) && box[key] !== undefined) {
      copy[key] = structuredClone(box[key]);
    }
  }
  copy.prompt ??= '';
  copy.first = keepFirst ? (box.first || '') : '';
  copy.last = keepLast ? (box.last || '') : '';
  return copy;
}

function applyTimingToLength(rawFrames, {timing, fresh, context, maxLim, minCarry = 0}) {
  const maxAllowed = model.limits(fresh, context, maxLim).max;
  if (timing === 'exact') {
    const frames = Math.max(minCarry, model.fitExact(rawFrames, fresh, context, maxLim));
    return {frames: Math.min(maxAllowed, Math.max(1, frames)), exact: true};
  }
  let snapped = model.snapFrames(Math.max(minCarry, rawFrames), fresh, context, maxLim);
  while (snapped < minCarry && snapped + model.GRID <= maxAllowed) {
    snapped += model.GRID;
  }
  return {frames: snapped, exact: false};
}

// Auto-conform existing unrendered/selected clips OR subdivide/generate beat-synced clips across beat intervals.
// Supports both H3 phase-grid timing (`'grid'`: 17k+5 / 17k with zero-drift cursor compensation)
// and exact beat frames (`'exact'`: `exact: true`).
export function conformClipsToBeats(
  state,
  beatEvents,
  {
    action = 'auto',
    beatsPerCut = 4,
    timing = 'grid',
    scope = 'unrendered',
    context = 39,
    selectedIds = null,
    isRendered = null,
    statusOf = null,
    audioEndFrame = null,
    trackId = null,
  } = {},
) {
  if (!state || !Array.isArray(state.boxes)) throw new Error('Timeline state with boxes is required.');
  if (!BEAT_TIMING_MODES.includes(timing)) {
    throw new Error(`Beat timing mode must be one of ${BEAT_TIMING_MODES.join(', ')}.`);
  }
  const events = (Array.isArray(beatEvents) ? beatEvents : [])
    .filter((ev) => ev && Number.isFinite(ev.frame) && ev.frame >= 0)
    .sort((a, b) => a.frame - b.frame);
  if (!events.length) throw new Error('Detect audio beats first before conforming clips to beats.');

  const step = Math.max(1, Math.round(Number(beatsPerCut) || 4));
  const ctx = Number.isInteger(context) && context >= 0 ? context : 39;
  const maxLim = model.maxFrames(state);
  const selectedSet = selectedIds instanceof Set
    ? selectedIds
    : Array.isArray(selectedIds) && selectedIds.length
      ? new Set(selectedIds)
      : null;

  const isBlankStarter = model.isStarterBlankTimeline(state, statusOf);
  const resolvedAction = action === 'auto' ? (isBlankStarter ? 'subdivide' : 'conform') : action;

  // Derive natural musical end frame from audio clips if not explicitly supplied.
  let inferredAudioEnd = Number.isFinite(audioEndFrame) && audioEndFrame > 0 ? Math.round(audioEndFrame) : null;
  if (inferredAudioEnd == null && Array.isArray(state.audio_clips) && state.audio_clips.length) {
    const maxAudioSec = Math.max(
      0,
      ...state.audio_clips.map((c) => (Number(c.start) || 0) + (Number(c.duration) || 0)),
    );
    if (maxAudioSec > 0) inferredAudioEnd = Math.round(maxAudioSec * model.FPS);
  }

  // Case 1: Blank or single-blank-box starter timeline -> generate beat-synced clips across the song/beat grid.
  if (resolvedAction === 'subdivide' && isBlankStarter) {
    const points = buildBeatCutBoundaries(events, {
      beatsPerCut: step,
      startFrame: 0,
      endFrame: inferredAudioEnd,
    });
    if (points.length < 2) throw new Error('Need at least two beat boundaries to generate clips.');

    const isTracks = tracks.enabled(state);
    let targetTrack = trackId;
    if (isTracks) {
      const vTrack = state.tracks.find((t) => t.id === targetTrack && t.type === 'video')
        ?? state.tracks.find((t) => t.type === 'video');
      targetTrack = vTrack ? vTrack.id : tracks.addTrack(state, 'video');
      if (tracks.isTrackLocked(state, targetTrack)) {
        throw new Error(tracks.trackLockedMessage(state, targetTrack));
      }
      const lockedBox = (state.boxes ?? []).find((b) => tracks.isBoxOnLockedTrack(state, b));
      if (lockedBox) {
        throw new Error(tracks.trackLockedMessage(state, lockedBox.track));
      }
    }

    const template = state.boxes[0] ?? null;
    const defaultMemory = template?.memory ?? (state.bible ? 'cast' : 'scene');
    const generated = [];
    const used = allUsedIds({...state, boxes: []});
    let cursor = points[0];

    for (let i = 1; i < points.length; i += 1) {
      const targetEnd = points[i];
      const rawSpan = Math.max(1, targetEnd - cursor);
      if (rawSpan < 1) continue;
      for (const piece of splitLongSpan(rawSpan, maxLim)) {
        const res = applyTimingToLength(piece, {timing, fresh: true, context: ctx, maxLim});
        const id = (generated.length === 0 && template?.id && !used.has(template.id))
          ? (used.add(template.id), template.id)
          : allocatePrefixedId(used, 'b_beat_');
        const box = {
          ...(isTracks ? {track: targetTrack, start: cursor} : {}),
          id,
          frames: res.frames,
          prompt: '',
          seed: generated.length === 0 && Number.isSafeInteger(template?.seed) ? template.seed : model.newSeed(),
          cut: true,
          first: generated.length === 0 ? (template?.first || '') : '',
          last: '',
          memory: defaultMemory,
          ...(res.exact ? {exact: true} : {}),
        };
        generated.push(box);
        cursor += res.frames;
      }
    }

    state.boxes = generated;
    pruneWindows(state);
    model.clearNonLastLoop(state);
    model.normalize(state, ctx);
    if (isTracks) tracks.validate(state, (_, i) => model.visibleFrames(state, i));
    return {
      changed: generated.length > 0,
      action: 'subdivide',
      conformedCount: 0,
      createdCount: generated.length,
      skippedRendered: 0,
      totalClips: state.boxes.length,
      frames: state.boxes.map((b) => b.frames),
    };
  }

  // Case 2: Subdivide existing target unrendered clip(s) along internal beat/bar boundaries.
  if (resolvedAction === 'subdivide') {
    const isTracks = tracks.enabled(state);
    const spans = tracks.placements(state, (_, i) => model.visibleFrames(state, i));
    const used = allUsedIds(state);
    let createdCount = 0;
    let conformedCount = 0;
    let skippedRendered = 0;
    const nextBoxes = [];
    const trackShiftByTrack = new Map();

    for (let i = 0; i < state.boxes.length; i += 1) {
      const box = state.boxes[i];
      const span = spans[i];
      const trackDelta = isTracks ? (trackShiftByTrack.get(box.track) ?? 0) : 0;
      const effStart = span.start + trackDelta;
      const vis = span.end - span.start;
      const effEnd = effStart + vis;

      const targeted = scope === 'selected' && selectedSet ? selectedSet.has(box.id) : true;
      if (!targeted) {
        if (isTracks && trackDelta) box.start = Math.max(0, box.start + trackDelta);
        nextBoxes.push(box);
        continue;
      }
      if (boxIsProtected(state, i, isRendered)) {
        skippedRendered += 1;
        if (isTracks && trackDelta) box.start = Math.max(0, box.start + trackDelta);
        nextBoxes.push(box);
        continue;
      }

      const internalCuts = events
        .filter((ev) => (ev.index % step) === 0 && ev.frame > effStart + 3 && ev.frame < effEnd - 3)
        .map((ev) => Math.round(ev.frame));
      const bounds = [effStart, ...internalCuts, effEnd];

      if (bounds.length <= 2) {
        // Single beat interval: conform this clip's length cleanly.
        const fresh = model.isFresh(state, i);
        const res = applyTimingToLength(effEnd - effStart, {timing, fresh, context: ctx, maxLim});
        box.frames = res.frames;
        if (res.exact) box.exact = true;
        else delete box.exact;
        delete box.trim_in;
        delete box.trim_out;
        if (isTracks) {
          box.start = effStart;
          trackShiftByTrack.set(box.track, trackDelta + (res.frames - vis));
        }
        nextBoxes.push(box);
        conformedCount += 1;
        continue;
      }

      const firstFresh = model.isFresh(state, i);
      let cursor = effStart;
      const pieces = [];
      for (let k = 1; k < bounds.length; k += 1) {
        const isFirst = k === 1;
        const isLast = k === bounds.length - 1;
        const targetEnd = bounds[k];
        const rawLen = Math.max(1, targetEnd - cursor);
        const pieceFresh = isFirst ? firstFresh : true;
        const res = applyTimingToLength(rawLen, {timing, fresh: pieceFresh, context: ctx, maxLim});
        const id = isFirst ? box.id : allocatePrefixedId(used, 'b_beat_');
        const subBox = {
          ...(isTracks ? {track: box.track, start: cursor} : {}),
          id,
          frames: res.frames,
          ...cloneSubdividedBoxMeta(box, {keepFirst: isFirst, keepLast: isLast}),
          seed: isFirst && Number.isSafeInteger(box.seed) ? box.seed : model.newSeed(),
          cut: isFirst ? !!box.cut : true,
          ...(isFirst && box.cut && box.new_scene ? {new_scene: true} : {}),
          ...(res.exact ? {exact: true} : {}),
        };
        pieces.push(subBox);
        cursor += res.frames;
      }
      if (isTracks) {
        trackShiftByTrack.set(box.track, trackDelta + ((cursor - effStart) - vis));
      }
      nextBoxes.push(...pieces);
      conformedCount += 1;
      createdCount += pieces.length - 1;
    }

    state.boxes = nextBoxes;
    pruneWindows(state);
    // Prevent dropConflict if an off-grid exact clip precedes a continuing unrendered clip.
    for (let i = 0; i < state.boxes.length; i += 1) {
      const nextIdx = tracks.followingIndex(state, i, (_, k) => model.visibleFrames(state, k));
      if (nextIdx != null && !model.isFresh(state, nextIdx) && model.droppedFrames(state, i) > 0) {
        if (!boxIsProtected(state, nextIdx, isRendered)) state.boxes[nextIdx].cut = true;
        else {
          delete state.boxes[i].exact;
          state.boxes[i].frames = model.snapFrames(state.boxes[i].frames, model.isFresh(state, i), ctx, maxLim);
        }
      }
    }
    if (isTracks) {
      tracks.resolveOverlaps(state, {duration: (_, i) => model.visibleFrames(state, i)});
    }
    model.clearNonLastLoop(state);
    model.normalize(state, ctx);
    if (isTracks) tracks.validate(state, (_, i) => model.visibleFrames(state, i));
    return {
      changed: conformedCount > 0 || createdCount > 0,
      action: 'subdivide',
      conformedCount,
      createdCount,
      skippedRendered,
      totalClips: state.boxes.length,
      frames: state.boxes.map((b) => b.frames),
    };
  }

  // Case 3: Conform existing unrendered/selected clip durations to consecutive beat/bar intervals.
  const isTracks = tracks.enabled(state);
  const cutFrames = events.filter((ev) => (ev.index % step) === 0).map((ev) => Math.round(ev.frame));
  if (!cutFrames.length) cutFrames.push(Math.round(events[0].frame));
  const fallbackPeriod = Math.max(4, medianStepFrames(cutFrames, step * 12));

  const nextTargetAfter = (cursorFrame) => {
    const minNext = cursorFrame + (timing === 'exact' ? 2 : 10);
    for (const f of cutFrames) {
      if (f >= minNext) return f;
    }
    const base = cutFrames[cutFrames.length - 1] ?? 0;
    const stepsAhead = Math.max(1, Math.ceil((minNext - base) / fallbackPeriod));
    return base + stepsAhead * fallbackPeriod;
  };

  let conformedCount = 0;
  let skippedRendered = 0;

  // Group clips in chronological order per track (or single linear sequence).
  const groups = isTracks
    ? (state.tracks ?? [])
      .filter((t) => t.type === 'video' && t.locked !== true)
      .map((t) => state.boxes
        .map((b, idx) => ({box: b, idx}))
        .filter((item) => item.box.track === t.id)
        .sort((a, b) => a.box.start - b.box.start || a.idx - b.idx))
    : [state.boxes.map((b, idx) => ({box: b, idx}))];

  for (const group of groups) {
    if (!group.length) continue;
    let cursor = isTracks ? group[0].box.start : 0;
    for (let g = 0; g < group.length; g += 1) {
      const {box, idx} = group[g];
      const prevVis = model.visibleFrames(state, idx);
      if (isTracks) {
        if (g > 0 && box.start > cursor) {
          // Preserve intentional timeline gaps before non-adjacent clips on a video lane.
          const origPrevEnd = group[g - 1]._origEnd ?? cursor;
          if (box.start > origPrevEnd) cursor = Math.max(cursor, box.start);
        }
        box._origEnd = box.start + prevVis;
      }

      const targeted = scope === 'selected' && selectedSet ? selectedSet.has(box.id) : true;
      if (!targeted) {
        if (isTracks) box.start = cursor;
        cursor += prevVis;
        continue;
      }
      if (boxIsProtected(state, idx, isRendered)) {
        skippedRendered += 1;
        if (isTracks) box.start = cursor;
        cursor += prevVis;
        continue;
      }

      if (model.hasRenderableClipEdits(state, idx)) {
        model.commitClipEditsForRender(state, idx, ctx);
      }

      const fresh = isTracks
        ? (!!box.cut || g === 0 || group[g - 1].box.start + model.visibleFrames(state, group[g - 1].idx) < cursor)
        : (!!box.cut || idx === 0);
      const nextInGroup = group[g + 1] ?? null;
      const hasContinuingNext = Boolean(nextInGroup && !nextInGroup.box.cut);
      const targetEnd = nextTargetAfter(cursor);
      const rawFrames = Math.max(1, targetEnd - cursor);

      if (timing === 'exact') {
        const res = applyTimingToLength(rawFrames, {
          timing: 'exact',
          fresh,
          context: ctx,
          maxLim,
          minCarry: hasContinuingNext ? ctx : 1,
        });
        box.frames = res.frames;
        box.exact = true;
        // Avoid dropConflict if an off-grid exact box is followed by a continuing box.
        if (hasContinuingNext && box.frames !== model.playedFrames(box.frames, false, fresh)) {
          if (!boxIsProtected(state, nextInGroup.idx, isRendered)) {
            nextInGroup.box.cut = true;
          } else {
            delete box.exact;
            box.frames = model.snapFrames(rawFrames, fresh, ctx, maxLim);
          }
        }
      } else {
        const res = applyTimingToLength(rawFrames, {
          timing: 'grid',
          fresh,
          context: ctx,
          maxLim,
          minCarry: hasContinuingNext ? ctx : 0,
        });
        box.frames = res.frames;
        delete box.exact;
      }

      if (isTracks) box.start = cursor;
      cursor += model.visibleFrames(state, idx);
      conformedCount += 1;
    }
    for (const {box} of group) delete box._origEnd;
  }

  if (isTracks) {
    tracks.resolveOverlaps(state, {duration: (_, i) => model.visibleFrames(state, i)});
  }
  model.clearNonLastLoop(state);
  model.normalize(state, ctx);
  if (isTracks) tracks.validate(state, (_, i) => model.visibleFrames(state, i));

  return {
    changed: conformedCount > 0,
    action: 'conform',
    conformedCount,
    createdCount: 0,
    skippedRendered,
    totalClips: state.boxes.length,
    frames: state.boxes.map((b) => b.frames),
  };
}

// ============================================================================
// J-Cut & L-Cut Split-Edit Helpers (Multi-Track Overlaps & Adjacent Cuts)
// ============================================================================

const matchesPair = (sw, a, b) => [a, b].includes(sw?.from) && [a, b].includes(sw?.to);

function computeOverlapWindow(state, fromId, toId) {
  const spans = tracks.placements(state, (_, i) => model.visibleFrames(state, i));
  const a = spans.find((p) => p.id === fromId);
  const b = spans.find((p) => p.id === toId);
  if (!a || !b || a.track === b.track) {
    throw new Error('Select clips on two different video lanes for an overlap split-edit.');
  }
  const start = Math.max(a.start, b.start);
  const end = Math.min(a.end, b.end);
  if (end - start < 2) {
    throw new Error('The clips need at least two overlapping frames for a split-edit.');
  }
  const existing = state.overlap_switches?.find((s) => matchesPair(s, fromId, toId)) ?? null;
  const chronologicalFrom = a.start <= b.start ? a.id : b.id;
  const chronologicalTo = chronologicalFrom === a.id ? b.id : a.id;
  const outgoingId = existing ? existing.from : chronologicalFrom;
  const incomingId = existing ? existing.to : chronologicalTo;
  return {spans, a, b, start, end, existing, outgoingId, incomingId};
}

export function detectOverlapSplitKind(state, fromId, toId) {
  if (!tracks.enabled(state)) return {active: false, kind: null, frames: 0};
  let info;
  try {
    info = computeOverlapWindow(state, fromId, toId);
  } catch {
    return {active: false, kind: null, frames: 0};
  }
  const sw = info.existing;
  if (!sw) return {active: false, kind: null, frames: 0, start: info.start, end: info.end};
  if (sw.sound === sw.to) {
    return {
      active: true,
      kind: 'j',
      frames: Math.max(1, sw.at - info.start),
      outgoingId: sw.from,
      incomingId: sw.to,
      at: sw.at,
    };
  }
  if (sw.sound === sw.from) {
    return {
      active: true,
      kind: 'l',
      frames: Math.max(1, info.end - sw.at),
      outgoingId: sw.from,
      incomingId: sw.to,
      at: sw.at,
    };
  }
  return {
    active: true,
    kind: 'straight',
    frames: 0,
    outgoingId: sw.from,
    incomingId: sw.to,
    at: sw.at,
  };
}

export function clearSplitEditPatches(state, boxIds = null) {
  const filterSet = boxIds ? new Set(boxIds) : null;
  let removed = 0;
  for (const box of state?.boxes ?? []) {
    if (!box || (filterSet && !filterSet.has(box.id)) || !Array.isArray(box.patches)) continue;
    if (tracks.isBoxOnLockedTrack(state, box)) continue;
    const kept = [];
    for (const p of box.patches) {
      if (isSplitEditPatch(p)) removed += 1;
      else kept.push(p);
    }
    if (kept.length) box.patches = kept;
    else delete box.patches;
  }
  return removed;
}

function tryAddDuckEnvelopePatch(state, boxIndex, localIn, localOut, {gainDb = -10, fadeIn = 0, fadeOut = 0, usedIds} = {}) {
  const box = state.boxes[boxIndex];
  if (!box) return null;
  const rendered = model.renderedFrames(state, boxIndex);
  const inF = Math.max(0, Math.round(localIn));
  const outF = Math.min(rendered, Math.round(localOut));
  if (outF - inF < 1) return null;
  // Never disturb or auto-bypass an existing active user patch.
  const hasConflict = (box.patches ?? []).some(
    (p) => !p.bypass && p.in_frame < outF && inF < p.out_frame,
  );
  if (hasConflict) return null;
  const span = outF - inF;
  const id = allocatePrefixedId(usedIds ?? allUsedIds(state), SPLIT_EDIT_PATCH_PREFIX);
  return model.addPatch(state, boxIndex, {
    id,
    kind: 'audio_patch',
    audio_mode: 'duck',
    in_frame: inF,
    out_frame: outF,
    gain_db: gainDb,
    fade_in: Math.min(model.MAX_PATCH_FADE, Math.min(span, Math.max(0, Math.round(fadeIn)))),
    fade_out: Math.min(model.MAX_PATCH_FADE, Math.min(span, Math.max(0, Math.round(fadeOut)))),
  });
}

// Configure a motivated J-Cut, L-Cut, or Straight Cut on an overlapping multi-track clip pair `(fromId, toId)`,
// plus smooth non-destructive CPU `audio_patch` ducking envelopes at the audio handoff.
export function applyOverlapSplitEdit(
  state,
  fromId,
  toId,
  {kind = 'j', frames = 12, duckDb = -10, fade = null, envelope = true} = {},
) {
  if (!['j', 'l', 'straight'].includes(kind)) {
    throw new Error(`Unsupported split-edit kind '${kind}' (expected 'j', 'l', or 'straight').`);
  }
  const fromBoxOrig = state?.boxes?.find((b) => b?.id === fromId);
  if (fromBoxOrig && tracks.isBoxOnLockedTrack(state, fromBoxOrig)) {
    throw new Error(tracks.trackLockedMessage(state, fromBoxOrig.track));
  }
  const toBoxOrig = state?.boxes?.find((b) => b?.id === toId);
  if (toBoxOrig && tracks.isBoxOnLockedTrack(state, toBoxOrig)) {
    throw new Error(tracks.trackLockedMessage(state, toBoxOrig.track));
  }
  const trial = structuredClone(state);
  const info = computeOverlapWindow(trial, fromId, toId);
  const {start, end, existing, outgoingId, incomingId} = info;
  const overlapLen = end - start;
  const requestedFrames = kind === 'straight' ? 0 : Math.max(1, Math.round(Number(frames) || 12));
  const appliedFrames = kind === 'straight' ? 0 : Math.max(1, Math.min(requestedFrames, overlapLen - 1));

  let at;
  let sound;
  if (kind === 'j') {
    // Incoming shot's audio starts at `start`, leading the picture cut `at` by `appliedFrames`.
    at = start + appliedFrames;
    sound = incomingId;
  } else if (kind === 'l') {
    // Picture cuts to incoming shot at `at`, while outgoing shot's audio trails until `end` (`appliedFrames`).
    at = end - appliedFrames;
    sound = outgoingId;
  } else {
    at = Math.floor((start + end) / 2);
    sound = 'screen';
  }

  let maxAllowedFade = Math.min(12, 2 * (at - start), 2 * (end - at));
  while (maxAllowedFade > 0 && (at - Math.floor(maxAllowedFade / 2) < start || at + Math.ceil(maxAllowedFade / 2) > end)) {
    maxAllowedFade -= 1;
  }
  const desiredFade = fade != null
    ? Math.max(0, Math.round(Number(fade) || 0))
    : (kind === 'straight' ? Math.min(6, overlapLen - 2) : 0);
  const finalFade = Math.max(0, Math.min(maxAllowedFade, desiredFade));

  const used = allUsedIds(trial);
  const switchId = existing?.id ?? allocatePrefixedId(used, 'sw_split_');
  const nextSwitch = {
    id: switchId,
    from: outgoingId,
    to: incomingId,
    at,
    fade: finalFade,
    sound,
  };

  trial.overlap_switches = (trial.overlap_switches ?? []).filter((s) => !matchesPair(s, outgoingId, incomingId));
  trial.overlap_switches.push(nextSwitch);

  clearSplitEditPatches(trial, [outgoingId, incomingId]);
  const patchesAdded = [];

  if (envelope && kind !== 'straight') {
    const outIdx = trial.boxes.findIndex((b) => b.id === outgoingId);
    const inIdx = trial.boxes.findIndex((b) => b.id === incomingId);
    const outSpan = info.spans.find((p) => p.id === outgoingId);
    const inSpan = info.spans.find((p) => p.id === incomingId);
    const outBox = trial.boxes[outIdx];
    const inBox = trial.boxes[inIdx];
    const outTrimIn = Number.isInteger(outBox?.trim_in) && outBox.trim_in > 0 ? outBox.trim_in : 0;
    const inTrimIn = Number.isInteger(inBox?.trim_in) && inBox.trim_in > 0 ? inBox.trim_in : 0;
    const envLen = Math.max(2, Math.min(6, appliedFrames));

    if (kind === 'j' && outIdx >= 0 && inIdx >= 0 && outSpan && inSpan) {
      // Handoff occurs at `start`: taper outgoing audio just before `start`, and soften incoming audio attack at `start`.
      const outHandoffLocal = outTrimIn + (start - outSpan.start);
      const pOut = tryAddDuckEnvelopePatch(trial, outIdx, outHandoffLocal - envLen, outHandoffLocal, {
        gainDb: duckDb,
        fadeIn: envLen,
        fadeOut: 0,
        usedIds: used,
      });
      if (pOut) patchesAdded.push({boxId: outgoingId, patchId: pOut});

      const inHandoffLocal = inTrimIn + (start - inSpan.start);
      const softLen = Math.max(2, Math.min(4, appliedFrames));
      const pIn = tryAddDuckEnvelopePatch(trial, inIdx, inHandoffLocal, inHandoffLocal + softLen, {
        gainDb: Math.max(-12, Math.round(duckDb / 2)),
        fadeIn: 0,
        fadeOut: softLen,
        usedIds: used,
      });
      if (pIn) patchesAdded.push({boxId: incomingId, patchId: pIn});
    } else if (kind === 'l' && outIdx >= 0 && inIdx >= 0 && outSpan && inSpan) {
      // Handoff occurs at `end`: taper outgoing trailing audio across its final `envLen` frames under incoming picture,
      // and gently ramp incoming audio up right as it takes over at `end`.
      const outEndLocal = outTrimIn + (end - outSpan.start);
      const pOut = tryAddDuckEnvelopePatch(trial, outIdx, outEndLocal - envLen, outEndLocal, {
        gainDb: duckDb,
        fadeIn: envLen,
        fadeOut: 0,
        usedIds: used,
      });
      if (pOut) patchesAdded.push({boxId: outgoingId, patchId: pOut});

      const inHandoffLocal = inTrimIn + (end - inSpan.start);
      const softLen = Math.max(2, Math.min(4, appliedFrames));
      const pIn = tryAddDuckEnvelopePatch(trial, inIdx, inHandoffLocal, inHandoffLocal + softLen, {
        gainDb: Math.max(-12, Math.round(duckDb / 2)),
        fadeIn: 0,
        fadeOut: softLen,
        usedIds: used,
      });
      if (pIn) patchesAdded.push({boxId: incomingId, patchId: pIn});
    }
  }

  tracks.validate(trial, (_, i) => model.visibleFrames(trial, i));
  state.overlap_switches = trial.overlap_switches;
  state.boxes = trial.boxes;

  return {
    kind,
    requestedFrames,
    appliedFrames,
    clamped: kind !== 'straight' && appliedFrames !== requestedFrames,
    outgoingId,
    incomingId,
    switch: structuredClone(nextSwitch),
    patchesAdded,
  };
}

function replaceStateInPlace(target, source) {
  for (const key of Object.keys(target)) delete target[key];
  Object.assign(target, source);
}

// Convert or update an adjacent cut `(leftIndex, rightIndex)` into a multi-track J-Cut or L-Cut split-edit!
// Automatically promotes linear timelines to tracks, picks/creates a clean 2nd video lane, uses non-destructive
// trim handles first (or ripples the overlap cleanly when untrimmed), and configures the overlap switch + duck envelope.
export function applyAdjacentSplitEdit(
  state,
  leftIndex,
  rightIndex = leftIndex + 1,
  {kind = 'j', frames = 12, duckDb = -10, envelope = true} = {},
) {
  const leftOrig = state?.boxes?.[leftIndex];
  const rightOrig = state?.boxes?.[rightIndex];
  if (!leftOrig || !rightOrig || leftIndex === rightIndex) {
    throw new Error('Split-edit requires two distinct clips across a cut.');
  }
  if (tracks.isBoxOnLockedTrack(state, leftOrig)) {
    throw new Error(tracks.trackLockedMessage(state, leftOrig.track));
  }
  if (tracks.isBoxOnLockedTrack(state, rightOrig)) {
    throw new Error(tracks.trackLockedMessage(state, rightOrig.track));
  }

  const trial = structuredClone(state);
  const leftBox = trial.boxes[leftIndex];
  const rightBox = trial.boxes[rightIndex];

  // If the two clips ALREADY overlap on two different video tracks, widen if needed or configure directly!
  if (tracks.enabled(trial) && leftBox.track !== rightBox.track) {
    const spans = tracks.placements(trial, (_, i) => model.visibleFrames(trial, i));
    const a = spans[leftIndex], b = spans[rightIndex];
    const curStart = Math.max(a.start, b.start), curEnd = Math.min(a.end, b.end);
    const curOverlap = curEnd - curStart;
    if (curOverlap >= 2) {
      if (kind === 'straight') {
        const res = applyOverlapSplitEdit(trial, leftBox.id, rightBox.id, {kind, frames, duckDb, envelope});
        replaceStateInPlace(state, trial);
        return {...res, trackId: rightBox.track};
      }
      const req = Math.max(1, Math.round(Number(frames) || 12));
      const wantOverlap = req + 1;
      if (curOverlap < wantOverlap && !model.lockedClips(trial).length) {
        const firstBox = a.start <= b.start ? leftBox : rightBox;
        const secondBox = firstBox === leftBox ? rightBox : leftBox;
        const firstSpan = firstBox === leftBox ? a : b;
        const secondSpan = firstBox === leftBox ? b : a;
        const maxExtra = Math.max(0, Math.min(firstSpan.end - firstSpan.start - 1, secondSpan.end - secondSpan.start - 1) - curOverlap);
        const extra = Math.min(wantOverlap - curOverlap, maxExtra);
        if (extra > 0) {
          for (const box of trial.boxes) {
            if (box.id === firstBox.id) continue;
            if (box.id === secondBox.id || box.start >= secondSpan.start) {
              box.start = Math.max(0, box.start - extra);
            }
          }
        }
      }
      const res = applyOverlapSplitEdit(trial, leftBox.id, rightBox.id, {kind, frames, duckDb, envelope});
      replaceStateInPlace(state, trial);
      return {...res, trackId: rightBox.track};
    }
  }

  if (model.keptBridges(trial).some((b) => b.before === rightBox.id)) {
    throw new Error('Remove the join bridge between these clips before applying a J-Cut or L-Cut.');
  }

  const spansBefore = tracks.placements(trial, (_, i) => model.visibleFrames(trial, i));
  const leftSpan = spansBefore[leftIndex];
  const rightSpan = spansBefore[rightIndex];
  if (tracks.enabled(trial)) {
    if (leftBox.track !== rightBox.track || leftSpan.end !== rightSpan.start) {
      throw new Error('Clips must be adjacent on the same lane (or already overlapping across two lanes) for a split-edit.');
    }
  } else if (rightIndex !== leftIndex + 1) {
    throw new Error('Clips must be adjacent for a split-edit.');
  }

  if (kind === 'straight') {
    clearSplitEditPatches(trial, [leftBox.id, rightBox.id]);
    if (trial.overlap_switches) {
      trial.overlap_switches = trial.overlap_switches.filter((s) => !matchesPair(s, leftBox.id, rightBox.id));
    }
    replaceStateInPlace(state, trial);
    return {
      kind: 'straight',
      requestedFrames: 0,
      appliedFrames: 0,
      clamped: false,
      outgoingId: leftBox.id,
      incomingId: rightBox.id,
      switch: null,
      patchesAdded: [],
    };
  }

  const requestedFrames = Math.max(1, Math.round(Number(frames) || 12));
  const leftRendered = model.renderedFrames(trial, leftIndex);
  const rightRendered = model.renderedFrames(trial, rightIndex);
  const leftIn = Number.isInteger(leftBox.trim_in) && leftBox.trim_in > 0 ? leftBox.trim_in : 0;
  const leftOut = Number.isInteger(leftBox.trim_out) ? Math.min(leftRendered, leftBox.trim_out) : leftRendered;
  const rightIn = Number.isInteger(rightBox.trim_in) && rightBox.trim_in > 0 ? rightBox.trim_in : 0;
  const rightOut = Number.isInteger(rightBox.trim_out) ? Math.min(rightRendered, rightBox.trim_out) : rightRendered;
  const leftVis = leftOut - leftIn;
  const rightVis = rightOut - rightIn;
  if (leftVis < 3 || rightVis < 3) {
    throw new Error('Both clips need at least 3 visible frames to form a J-Cut or L-Cut overlap.');
  }

  // Available non-destructive trim handles allow overlapping without changing overall sequence length!
  const leftTailHandle = Math.max(0, leftRendered - leftOut);
  const rightHeadHandle = Math.max(0, rightIn);

  tracks.enableTracks(trial);
  const cutFrame = trial.boxes[rightIndex].start;

  const maxByClips = Math.min(leftVis + leftTailHandle - 1, rightVis + rightHeadHandle - 1) - 1;
  const appliedFrames = Math.max(1, Math.min(requestedFrames, Math.max(1, maxByClips)));
  const needOverlap = appliedFrames + 1;

  // Use trim handles first before rippling `rightBox` earlier.
  let remaining = needOverlap;
  if (kind === 'j' && rightHeadHandle > 0) {
    const useHead = Math.min(remaining, rightHeadHandle);
    const nextRightIn = rightIn - useHead;
    if (nextRightIn > 0) rightBox.trim_in = nextRightIn;
    else delete rightBox.trim_in;
    rightBox.start = Math.max(0, rightBox.start - useHead);
    remaining -= useHead;
  }
  if (remaining > 0 && leftTailHandle > 0) {
    const useTail = Math.min(remaining, leftTailHandle);
    const nextLeftOut = leftOut + useTail;
    if (nextLeftOut < leftRendered) leftBox.trim_out = nextLeftOut;
    else delete leftBox.trim_out;
    remaining -= useTail;
  }
  if (remaining > 0 && kind === 'l' && rightHeadHandle > 0) {
    const useHead = Math.min(remaining, rightHeadHandle);
    const nextRightIn = rightIn - useHead;
    if (nextRightIn > 0) rightBox.trim_in = nextRightIn;
    else delete rightBox.trim_in;
    rightBox.start = Math.max(0, rightBox.start - useHead);
    remaining -= useHead;
  }

  // If handles didn't cover `needOverlap`, check locked audio guard and ripple `rightBox` (& later clips) earlier.
  if (remaining > 0) {
    if (model.lockedClips(trial).length) {
      throw new Error('Unlock sequence-clock audio or trim clip handles first so the split-edit overlap does not shift locked dialogue.');
    }
    for (const box of trial.boxes) {
      if (box.id === leftBox.id) continue;
      if (box.id === rightBox.id || box.start >= cutFrame) {
        box.start = Math.max(0, box.start - remaining);
      }
    }
  }

  // Move `rightBox` (plus any contiguous continuing chain attached directly after `rightBox`) onto a clean 2nd video track.
  rightBox.cut = true;
  const chainIndices = [rightIndex];
  const updatedSpans = tracks.placements(trial, (_, i) => model.visibleFrames(trial, i));
  let curIdx = rightIndex;
  while (true) {
    const curEnd = updatedSpans[curIdx].end;
    const nextIdx = trial.boxes.findIndex(
      (b, idx) => idx !== curIdx && b.track === rightBox.track && b.start === curEnd && !b.cut,
    );
    if (nextIdx < 0) break;
    chainIndices.push(nextIdx);
    curIdx = nextIdx;
  }
  const chainSet = new Set(chainIndices.map((idx) => trial.boxes[idx].id));
  const chainStart = updatedSpans[chainIndices[0]].start;
  const chainEnd = updatedSpans[chainIndices[chainIndices.length - 1]].end;

  let altTrack = trial.tracks.find((t) => {
    if (t.type !== 'video' || t.id === leftBox.track) return false;
    return !updatedSpans.some(
      (p) => p.track === t.id && !chainSet.has(p.id) && p.start < chainEnd && chainStart < p.end,
    );
  })?.id;
  if (!altTrack) altTrack = tracks.addTrack(trial, 'video');
  for (const idx of chainIndices) trial.boxes[idx].track = altTrack;

  model.clearNonLastLoop(trial);
  model.normalize(trial, 39);

  const res = applyOverlapSplitEdit(trial, leftBox.id, rightBox.id, {
    kind,
    frames: appliedFrames,
    duckDb,
    envelope,
  });

  replaceStateInPlace(state, trial);

  return {
    ...res,
    requestedFrames,
    clamped: appliedFrames !== requestedFrames,
    trackId: altTrack,
  };
}

// ============================================================================
// UI Components: OverlapInspector Split-Edit Bar & AudioLanes Beat Toolkit
// ============================================================================

export function renderOverlapSplitPresets({
  editor,
  state,
  from,
  to,
  readOnly = false,
  onApplied = null,
  onError = null,
} = {}) {
  ensureBeatEditStyles();
  const bar = el('div', 'h3cbe-split-bar');
  bar.setAttribute('aria-label', 'J-Cut and L-Cut split-edit presets');

  const current = detectOverlapSplitKind(state, from, to);
  const applyPreset = (kind, frames) => {
    if (readOnly) return;
    let outcome = null;
    const ok = editor.trackEditor.mutate((next) => {
      outcome = applyOverlapSplitEdit(next, from, to, {kind, frames});
    });
    if (ok) {
      onApplied?.(outcome);
    } else {
      onError?.(editor.trackEditor.message?.textContent || 'Could not apply split-edit.');
    }
  };

  const makeRow = (captionText, kind, titlePrefix) => {
    const row = el('div', 'h3cbe-split-group');
    row.append(el('span', 'h3cbe-split-caption', captionText));
    for (const preset of SPLIT_EDIT_PRESETS) {
      const active = current.active && current.kind === kind && current.frames === preset.frames;
      const btn = el('button', `h3ct-button h3cbe-btn${active ? ' is-active' : ''}`, `${kind.toUpperCase()} ${preset.label}`);
      btn.type = 'button';
      btn.disabled = readOnly;
      btn.dataset.splitKind = kind;
      btn.dataset.splitFrames = String(preset.frames);
      btn.setAttribute('aria-label', `${kind.toUpperCase()}-Cut ${preset.detail}`);
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
      btn.title = `${titlePrefix} by ${preset.detail} + smooth audio ducking ramp`;
      btn.addEventListener('click', () => applyPreset(kind, preset.frames));
      row.append(btn);
    }
    return row;
  };

  const headerRow = el('div', 'h3cbe-row');
  headerRow.append(el('span', 'h3cbe-tag', 'Split edit'));
  const isStraight = current.active && current.kind === 'straight';
  const resetBtn = el('button', `h3ct-button h3cbe-btn${isStraight ? ' is-active' : ''}`, 'Straight (0f)');
  resetBtn.type = 'button';
  resetBtn.disabled = readOnly;
  resetBtn.dataset.splitKind = 'straight';
  resetBtn.setAttribute('aria-label', 'Straight cut (reset split-edit)');
  resetBtn.setAttribute('aria-pressed', isStraight ? 'true' : 'false');
  resetBtn.title = 'Cut picture and audio together on the switch frame and clear split-edit ducking';
  resetBtn.addEventListener('click', () => applyPreset('straight', 0));
  headerRow.append(resetBtn);

  bar.append(
    headerRow,
    makeRow('J-Cut', 'j', 'Incoming shot audio leads picture cut'),
    makeRow('L-Cut', 'l', 'Outgoing shot audio trails under incoming picture'),
  );
  return bar;
}

export class BeatEditControls {
  constructor(audioLanes) {
    ensureBeatEditStyles();
    this.audioLanes = audioLanes;
    this.root = el('div', 'h3cbe-panel');
    this.root.setAttribute('aria-label', 'Musical beat grid and split-edit tools');

    // Row 1: Stamp / Clear Beat & Bar Ruler Markers
    this.markerRow = el('div', 'h3cbe-row');
    this.markerRow.append(el('span', 'h3cbe-tag', 'Beat markers'));

    this.markerIntervalSelect = el('select', 'h3ct-select');
    this.markerIntervalSelect.setAttribute('aria-label', 'Beat marker interval');
    for (const [val, text] of [
      ['1', 'Every beat'],
      ['2', 'Every 2 beats'],
      ['4', 'Every 4-beat bar'],
    ]) {
      const opt = el('option', null, text);
      opt.value = val;
      this.markerIntervalSelect.append(opt);
    }
    this.markerIntervalSelect.value = '4';

    this.stampButton = el('button', 'h3ct-button', 'Stamp markers');
    this.stampButton.type = 'button';
    this.stampButton.setAttribute('aria-label', 'Stamp beat markers to ruler');
    this.stampButton.title = 'Stamp undo-safe beat or bar markers onto the Timeline ruler without overwriting manual markers';
    this.stampButton.addEventListener('click', () => { void this.handleStampMarkers(); });

    this.clearButton = el('button', 'h3ct-button', 'Clear beat markers');
    this.clearButton.type = 'button';
    this.clearButton.setAttribute('aria-label', 'Clear beat markers');
    this.clearButton.title = 'Remove stamped beat/bar markers while keeping all manual notes and markers';
    this.clearButton.addEventListener('click', () => this.handleClearMarkers());

    this.markerRow.append(this.markerIntervalSelect, this.stampButton, this.clearButton);

    // Row 2: Auto-Conform / Subdivide Clips to Musical Beats
    this.conformRow = el('div', 'h3cbe-row');
    this.conformRow.append(el('span', 'h3cbe-tag', 'Cut to beats'));

    this.cutIntervalSelect = el('select', 'h3ct-select');
    this.cutIntervalSelect.setAttribute('aria-label', 'Beat cut interval');
    for (const [val, text] of [
      ['1', 'Every 1 beat'],
      ['2', 'Every 2 beats'],
      ['4', 'Every 1 bar (4 beats)'],
      ['8', 'Every 2 bars (8 beats)'],
      ['16', 'Every 4 bars (16 beats)'],
    ]) {
      const opt = el('option', null, text);
      opt.value = val;
      this.cutIntervalSelect.append(opt);
    }
    this.cutIntervalSelect.value = '4';

    this.timingSelect = el('select', 'h3ct-select');
    this.timingSelect.setAttribute('aria-label', 'Beat timing mode');
    for (const [val, text] of [
      ['grid', 'H3 grid (17k+5 / 17k)'],
      ['exact', 'Exact beat frames'],
    ]) {
      const opt = el('option', null, text);
      opt.value = val;
      this.timingSelect.append(opt);
    }
    this.timingSelect.value = 'grid';

    this.conformButton = el('button', 'h3ct-button', 'Conform clips');
    this.conformButton.type = 'button';
    this.conformButton.setAttribute('aria-label', 'Conform clips to beats');
    this.conformButton.title = 'Conform unrendered (or multi-selected) clip lengths to detected musical beats';
    this.conformButton.addEventListener('click', () => { void this.handleConform('auto'); });

    this.subdivideButton = el('button', 'h3ct-button', 'Subdivide to beats');
    this.subdivideButton.type = 'button';
    this.subdivideButton.setAttribute('aria-label', 'Subdivide clips to beats');
    this.subdivideButton.title = 'Subdivide unrendered clips (or populate a starter timeline) at beat/bar intervals';
    this.subdivideButton.addEventListener('click', () => { void this.handleConform('subdivide'); });

    this.conformRow.append(this.cutIntervalSelect, this.timingSelect, this.conformButton, this.subdivideButton);

    // Row 3: 1-Click J-Cut & L-Cut Split-Edit Presets for Adjacent Cuts
    this.splitRow = el('div', 'h3cbe-row');
    this.splitTag = el('span', 'h3cbe-tag', 'J/L split cut');
    this.splitRow.append(this.splitTag);
    this.splitButtons = [];
    for (const kind of ['j', 'l']) {
      for (const preset of SPLIT_EDIT_PRESETS) {
        const btn = el('button', 'h3ct-button h3cbe-btn', `${kind.toUpperCase()} ${preset.label}`);
        btn.type = 'button';
        btn.dataset.splitKind = kind;
        btn.dataset.splitFrames = String(preset.frames);
        btn.setAttribute('aria-label', `Adjacent ${kind.toUpperCase()}-Cut ${preset.detail}`);
        btn.title = kind === 'j'
          ? `J-Cut (${preset.detail}): next clip audio leads picture cut + smooth ducking ramp`
          : `L-Cut (${preset.detail}): outgoing clip audio trails under next clip picture + smooth ducking ramp`;
        btn.addEventListener('click', () => this.handleAdjacentSplit(kind, preset.frames));
        this.splitButtons.push(btn);
        this.splitRow.append(btn);
      }
    }

    this.statusEl = el('p', 'h3cbe-status');
    this.statusEl.setAttribute('role', 'status');

    this.root.append(this.markerRow, this.conformRow, this.splitRow, this.statusEl);
  }

  get editor() {
    return this.audioLanes.editor;
  }

  selectedAudioClip() {
    const clips = this.audioLanes.clips;
    return clips.find((c) => c.slot === this.audioLanes.selected) ?? clips[0] ?? null;
  }

  async ensureBeatsForSelected() {
    const clip = this.selectedAudioClip();
    if (!clip) {
      this.setStatus('Add an audio clip first.');
      return null;
    }
    const url = this.audioLanes.sourceUrl(clip);
    if (!url) {
      this.setStatus(`@${clip.slot} has no audio file to read.`);
      return null;
    }
    if (!this.audioLanes.beats.has(url)) {
      await this.audioLanes.detectBeats();
    }
    const beatSecs = this.audioLanes.beats.get(url);
    if (!beatSecs?.length) {
      this.setStatus(`No beats detected in @${clip.slot}.`);
      return null;
    }
    const events = resolveClipBeatEvents(this.editor.state, clip, beatSecs);
    if (!events.length) {
      this.setStatus(`No detected beats fall inside @${clip.slot}'s active Timeline window.`);
      return null;
    }
    return {clip, events};
  }

  setStatus(text) {
    setText(this.statusEl, text || '');
  }

  isReadOnly() {
    return isEditorReadOnly(this.editor);
  }

  isReadOnlyForRender() {
    if (this.editor?.readOnly?.length) return true;
    if (this.editor?.promptForm?.hasDrafts?.()) return true;
    if (typeof this.editor?.promptForm?.hasDrafts === 'function') return false;
    if (typeof this.editor?.promptDraftsReady === 'function' && Object.hasOwn(this.editor, 'promptDraftsReady')) {
      return this.editor.promptDraftsReady() === false;
    }
    return false;
  }

  runUndoable(mutator, options = {}) {
    const outcome = commitWithUndoToast(this.editor, (state) => mutator(state), options);
    if (!this.editor || outcome.readOnly || outcome.commitFailed) return false;
    if (outcome.committed) this.render();
    return outcome.result;
  }

  async handleStampMarkers() {
    if (this.isReadOnly() || this.audioLanes.findingBeats) return;
    const found = await this.ensureBeatsForSelected();
    if (!found) return;
    const every = Number(this.markerIntervalSelect.value) || 4;
    const unit = every === 4 ? 'bar' : 'beat';
    try {
      const res = this.runUndoable(
        (state) => stampBeatMarkers(state, found.events, {every, clearExisting: true}),
        {
          shouldCommit: (out) => Boolean(out && (out.added > 0 || out.cleared > 0)),
          toast: (out) => (out.added > 0
            ? `Stamped ${out.added} ${unit} marker${out.added === 1 ? '' : 's'} from @${found.clip.slot}`
            : `Cleared ${out.cleared} beat marker${out.cleared === 1 ? '' : 's'}`),
        },
      );
      if (res) {
        this.setStatus(
          `Stamped ${res.added} ${unit} marker${res.added === 1 ? '' : 's'} from @${found.clip.slot}`
          + (res.skippedUser ? ` (${res.skippedUser} manual marker frame${res.skippedUser === 1 ? '' : 's'} preserved).` : '.'),
        );
      }
    } catch (error) {
      this.setStatus(error?.message ?? String(error));
    }
  }

  handleClearMarkers() {
    if (this.isReadOnly()) return;
    const res = this.runUndoable((state) => clearBeatMarkers(state), {
      shouldCommit: (out) => Boolean(out && out.cleared > 0),
      toast: (out) => `Cleared ${out.cleared} beat marker${out.cleared === 1 ? '' : 's'}`,
    });
    if (res) {
      this.setStatus(
        `Cleared ${res.cleared} beat marker${res.cleared === 1 ? '' : 's'}`
        + (res.remaining ? ` (${res.remaining} manual marker${res.remaining === 1 ? '' : 's'} kept).` : '.'),
      );
    }
  }

  async handleConform(requestedAction) {
    if (this.isReadOnly() || this.audioLanes.findingBeats) return;
    const found = await this.ensureBeatsForSelected();
    if (!found) return;
    const beatsPerCut = Number(this.cutIntervalSelect.value) || 4;
    const timing = this.timingSelect.value === 'exact' ? 'exact' : 'grid';
    const hasMultiSelection = (this.editor.selectedIds?.size ?? 0) > 1;
    const scope = hasMultiSelection ? 'selected' : 'unrendered';
    const audioEndFrame = Math.round(((Number(found.clip.start) || 0) + (Number(found.clip.duration) || 0)) * model.FPS);
    const modeLabel = timing === 'exact' ? 'exact beat frames' : 'H3 phase grid';
    try {
      const res = this.runUndoable((state) => conformClipsToBeats(state, found.events, {
        action: requestedAction,
        beatsPerCut,
        timing,
        scope,
        context: this.editor.host?.context?.() ?? 39,
        selectedIds: hasMultiSelection ? this.editor.selectedIds : null,
        isRendered: (idx) => Boolean(this.editor.isClipRendered?.(idx)),
        statusOf: (box) => this.editor.statusOf?.(box) ?? null,
        audioEndFrame,
        trackId: this.editor.trackEditor?.selectedTrack ?? null,
      }), {
        shouldCommit: (out) => Boolean(out && (out.createdCount > 0 || out.conformedCount > 0)),
        toast: (out) => {
          if (out.action === 'subdivide' && out.createdCount > 0 && out.conformedCount === 0) {
            return `Generated ${out.createdCount} beat-synced clip${out.createdCount === 1 ? '' : 's'} (${modeLabel})`;
          }
          if (out.action === 'subdivide' && out.createdCount > 0) {
            return `Subdivided into ${out.totalClips} beat-synced clips (+${out.createdCount} cuts)`;
          }
          return `Conformed ${out.conformedCount} clip${out.conformedCount === 1 ? '' : 's'} to ${beatsPerCut}-beat intervals`;
        },
      });
      if (res) {
        if (this.editor.selected >= (this.editor.state.boxes?.length ?? 0)) {
          this.editor.selected = Math.max(0, (this.editor.state.boxes?.length ?? 1) - 1);
        }
        if (res.action === 'subdivide' && res.createdCount > 0 && res.conformedCount === 0) {
          this.setStatus(`Generated ${res.createdCount} beat-synced clip${res.createdCount === 1 ? '' : 's'} (${modeLabel}).`);
        } else if (res.action === 'subdivide' && res.createdCount > 0) {
          this.setStatus(`Subdivided into ${res.totalClips} beat-synced clips (+${res.createdCount} cuts, ${modeLabel}).`);
        } else if (res.conformedCount > 0) {
          this.setStatus(
            `Conformed ${res.conformedCount} clip${res.conformedCount === 1 ? '' : 's'} to ${beatsPerCut}-beat intervals (${modeLabel})`
            + (res.skippedRendered ? `; ${res.skippedRendered} rendered clip${res.skippedRendered === 1 ? '' : 's'} untouched.` : '.'),
          );
        } else {
          this.setStatus('No unrendered clips were eligible to conform (rendered clips are protected).');
        }
      }
    } catch (error) {
      this.setStatus(error?.message ?? String(error));
    }
  }

  resolveAdjacentCutPair() {
    const state = this.editor?.state;
    const boxes = state?.boxes ?? [];
    if (boxes.length < 2) return null;
    const sel = Number.isInteger(this.editor?.selected) && this.editor.selected >= 0 && this.editor.selected < boxes.length
      ? this.editor.selected
      : 0;
    if (tracks.enabled(state)) {
      const dur = (_, i) => model.visibleFrames(state, i);
      const prev = tracks.previousIndex(state, sel, true, dur);
      if (prev != null) return [prev, sel];
      const next = tracks.followingIndex(state, sel, dur);
      if (next != null) return [sel, next];
      // Also recognize an existing cross-track overlap involving the selected clip so editors can retune J/L presets!
      const spans = tracks.placements(state, dur);
      const cur = spans[sel];
      if (cur) {
        for (let i = 0; i < spans.length; i += 1) {
          if (i === sel || spans[i].track === cur.track) continue;
          if (Math.min(cur.end, spans[i].end) - Math.max(cur.start, spans[i].start) >= 2) {
            return spans[i].start <= cur.start ? [i, sel] : [sel, i];
          }
        }
      }
      return null;
    }
    if (sel > 0 && sel < boxes.length) return [sel - 1, sel];
    if (sel === 0 && boxes.length >= 2) return [0, 1];
    return null;
  }

  handleAdjacentSplit(kind, frames) {
    if (this.isReadOnly()) return;
    const pair = this.resolveAdjacentCutPair();
    if (!pair) {
      this.setStatus('Select two adjacent clips across a cut to apply a J-Cut or L-Cut.');
      return;
    }
    const [leftIdx, rightIdx] = pair;
    try {
      const res = this.runUndoable((state) => {
        const out = applyAdjacentSplitEdit(state, leftIdx, rightIdx, {kind, frames});
        if (this.editor.trackEditor) this.editor.trackEditor.expanded = true;
        return out;
      }, {
        toast: (out) => `Applied ${kind.toUpperCase()}-Cut ${out.appliedFrames}f between Clip ${leftIdx + 1} and Clip ${rightIdx + 1}`,
      });
      if (res) {
        this.setStatus(
          `Applied ${kind.toUpperCase()}-Cut ${res.appliedFrames}f (${(res.appliedFrames / model.FPS).toFixed(2)}s) between Clip ${leftIdx + 1} and Clip ${rightIdx + 1}.`,
        );
      }
    } catch (error) {
      this.setStatus(error?.message ?? String(error));
    }
  }

  render(clip = this.selectedAudioClip()) {
    const readOnly = this.isReadOnlyForRender();
    const busy = Boolean(this.audioLanes.findingBeats);
    const hasClip = Boolean(clip);
    const beatMarkerCount = countBeatMarkers(this.editor?.state);
    const cutPair = this.resolveAdjacentCutPair();

    this.markerIntervalSelect.disabled = readOnly || busy || !hasClip;
    this.stampButton.disabled = readOnly || busy || !hasClip;
    this.clearButton.disabled = readOnly || beatMarkerCount === 0;
    setText(
      this.clearButton,
      beatMarkerCount > 0 ? `Clear beat markers (${beatMarkerCount})` : 'Clear beat markers',
    );

    this.cutIntervalSelect.disabled = readOnly || busy || !hasClip;
    this.timingSelect.disabled = readOnly || busy || !hasClip;
    this.conformButton.disabled = readOnly || busy || !hasClip;
    this.subdivideButton.disabled = readOnly || busy || !hasClip;

    setText(
      this.splitTag,
      cutPair ? `J/L cut (${cutPair[0] + 1}→${cutPair[1] + 1})` : 'J/L split cut',
    );
    for (const btn of this.splitButtons) {
      btn.disabled = readOnly || !cutPair;
    }
  }
}
