// Independent typed tracks. This module has no model/DOM dependencies: frame lengths are supplied by callers.
export const FEATURE = 'timeline-tracks-1';
export const TYPES = ['video', 'audio', 'text'];
export const enabled = state => Array.isArray(state?.tracks);
const fail = message => { throw new Error(`Timeline tracks: ${message}`); };
const list = value => Array.isArray(value) ? value : fail('expected a list');
export function visibleLength(box) {
  if (!box) return 0;
  const isFreeze = Boolean(box.freeze && Number.isInteger(box.freeze.frames));
  const rendered = isFreeze ? box.freeze.frames : (Number(box.frames) || 0);
  const trimIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const trimOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
  const trimmed = Math.max(0, trimOut - trimIn);
  if (isFreeze || trimmed <= 0) return trimmed;
  const rawSpeed = box.speed;
  const speed = typeof rawSpeed === 'number' && Number.isFinite(rawSpeed) && rawSpeed >= 0.25 && rawSpeed <= 4.0 ? rawSpeed : 1;
  return speed === 1 ? trimmed : Math.max(1, Math.floor(trimmed / speed + 0.5));
}
const length = (box) => visibleLength(box);

export function placements(state, duration = length) {
  let cursor = 0;
  return state.boxes.map((box, index) => {
    const start = enabled(state) ? box.start : cursor, count = duration(box, index);
    cursor = start + count;
    return {id: box.id, track: box.track ?? 'legacy', start, end: start + count};
  });
}
export function buildIndex(state, duration = length) {
  const isTracks = enabled(state);
  const boxes = state.boxes;
  const n = boxes.length;
  const list = new Array(n);
  const placementById = new Map();
  const startById = new Map();
  const endById = new Map();
  const indexById = new Map();
  const byTrack = new Map();
  const posInTrack = new Array(n);
  const prevIndex = new Array(n).fill(null);
  const prevAnyIndex = new Array(n).fill(null);
  const nextIndex = new Array(n).fill(null);
  const prevById = new Map();
  const nextById = new Map();
  let maxEnd = 0;

  if (!isTracks) {
    const legacyGroup = new Array(n);
    for (let i = 0; i < n; i++) {
      legacyGroup[i] = i;
      posInTrack[i] = i;
      const before = i > 0 ? i - 1 : null;
      const after = i + 1 < n ? i + 1 : null;
      prevIndex[i] = before;
      prevAnyIndex[i] = before;
      nextIndex[i] = after;
      prevById.set(boxes[i].id, before != null ? boxes[before].id : null);
      nextById.set(boxes[i].id, after != null ? boxes[after].id : null);
    }
    if (n > 0) byTrack.set('legacy', legacyGroup);
    const partialIndex = {enabled: false, byTrack, posInTrack, prevIndex, prevAnyIndex, nextIndex};
    let cursor = 0;
    for (let i = 0; i < n; i++) {
      const box = boxes[i];
      const start = cursor;
      const count = duration(box, i, partialIndex);
      const end = start + count;
      cursor = end;
      if (end > maxEnd) maxEnd = end;
      const track = box.track ?? 'legacy';
      const item = {id: box.id, track, start, end};
      list[i] = item;
      placementById.set(box.id, item);
      startById.set(box.id, start);
      endById.set(box.id, end);
      indexById.set(box.id, i);
    }
  } else {
    for (let i = 0; i < n; i++) {
      const track = boxes[i].track ?? 'legacy';
      let group = byTrack.get(track);
      if (!group) { group = []; byTrack.set(track, group); }
      group.push(i);
    }
    for (const group of byTrack.values()) {
      group.sort((a, b) => boxes[a].start - boxes[b].start);
      for (let p = 0; p < group.length; p++) {
        const i = group[p];
        posInTrack[i] = p;
        prevAnyIndex[i] = p > 0 ? group[p - 1] : null;
      }
    }
    const partialIndex = {enabled: true, byTrack, posInTrack, prevAnyIndex};
    for (let i = 0; i < n; i++) {
      const box = boxes[i];
      const start = box.start;
      const count = duration(box, i, partialIndex);
      const end = start + count;
      if (end > maxEnd) maxEnd = end;
      const track = box.track ?? 'legacy';
      const item = {id: box.id, track, start, end};
      list[i] = item;
      placementById.set(box.id, item);
      startById.set(box.id, start);
      endById.set(box.id, end);
      indexById.set(box.id, i);
    }
    for (const group of byTrack.values()) {
      for (let p = 0; p < group.length; p++) {
        const i = group[p];
        const before = p > 0 ? group[p - 1] : null;
        const after = p + 1 < group.length ? group[p + 1] : null;
        const adjBefore = before != null && list[before].end === list[i].start ? before : null;
        const adjAfter = after != null && list[i].end === list[after].start ? after : null;
        prevIndex[i] = adjBefore;
        nextIndex[i] = adjAfter;
        prevById.set(boxes[i].id, adjBefore != null ? boxes[adjBefore].id : null);
        nextById.set(boxes[i].id, adjAfter != null ? boxes[adjAfter].id : null);
      }
    }
  }
  return {enabled: isTracks, placements: list, placementById, startById, endById, indexById, byTrack, posInTrack, prevIndex, prevAnyIndex, nextIndex, prevById, nextById, durationFrames: maxEnd};
}
export function durationFrames(state, duration, trackIndex = null) {
  if (duration && typeof duration === 'object' && 'durationFrames' in duration) return duration.durationFrames;
  if (!duration && trackIndex) return trackIndex.durationFrames;
  let maxEnd = 0;
  for (const p of placements(state, typeof duration === 'function' ? duration : length)) if (p.end > maxEnd) maxEnd = p.end;
  return maxEnd;
}
export function startFrame(state, id, durationOrIndex = null) {
  if (durationOrIndex && typeof durationOrIndex === 'object' && durationOrIndex.startById) return durationOrIndex.startById.get(id) ?? 0;
  const dur = typeof durationOrIndex === 'function' ? durationOrIndex : length;
  if (enabled(state)) return state.boxes.find(b => b.id === id)?.start ?? 0;
  let cursor = 0;
  for (let i = 0; i < state.boxes.length; i++) {
    const box = state.boxes[i];
    if (box.id === id) return cursor;
    cursor += dur(box, i);
  }
  return 0;
}
export function endFrame(state, id, durationOrIndex = null) {
  if (durationOrIndex && typeof durationOrIndex === 'object') {
    if (durationOrIndex.endById) return durationOrIndex.endById.get(id) ?? 0;
    if (durationOrIndex.placementById) return durationOrIndex.placementById.get(id)?.end ?? 0;
  }
  const dur = typeof durationOrIndex === 'function' ? durationOrIndex : length;
  if (enabled(state)) {
    const i = state.boxes.findIndex(b => b.id === id);
    return i < 0 ? 0 : state.boxes[i].start + dur(state.boxes[i], i);
  }
  let cursor = 0;
  for (let i = 0; i < state.boxes.length; i++) {
    const box = state.boxes[i];
    cursor += dur(box, i);
    if (box.id === id) return cursor;
  }
  return 0;
}
export function visibleSpans(state, durationOrIndex = null, options = null) {
  const includeSound = Boolean(options?.includeSound);
  const allSpans = durationOrIndex && typeof durationOrIndex === 'object' && durationOrIndex.placements
    ? durationOrIndex.placements
    : placements(state, typeof durationOrIndex === 'function' ? durationOrIndex : length);
  const boxes = state?.boxes;
  let disabledIds = null;
  if (Array.isArray(boxes)) {
    for (let i = 0; i < boxes.length; i++) {
      if (boxes[i]?.disabled === true) {
        if (!disabledIds) disabledIds = new Set();
        disabledIds.add(boxes[i].id);
      }
    }
  }
  const spans = disabledIds ? allSpans.filter((p) => !disabledIds.has(p.id)) : allSpans;
  const trackList = state.tracks;
  const priority = new Map();
  if (trackList) {
    for (let i = 0; i < trackList.length; i++) priority.set(trackList[i].id, i);
  } else {
    priority.set('legacy', 0);
  }
  const result = [];
  const switches = state.overlap_switches;
  const switchCount = switches ? switches.length : 0;
  const allSpanCount = allSpans.length;
  const spanCount = spans.length;
  const boundaries = new Float64Array(1 + allSpanCount * 2 + switchCount);
  let bLen = 0;
  boundaries[bLen++] = 0;
  for (let i = 0; i < allSpanCount; i++) {
    const p = allSpans[i];
    boundaries[bLen++] = p.start;
    boundaries[bLen++] = p.end;
  }
  for (let i = 0; i < switchCount; i++) {
    boundaries[bLen++] = switches[i].at;
  }
  boundaries.sort();
  let uniqueLen = 0;
  for (let i = 0; i < bLen; i++) {
    if (uniqueLen === 0 || boundaries[i] !== boundaries[uniqueLen - 1]) {
      boundaries[uniqueLen++] = boundaries[i];
    }
  }
  let alreadySorted = true;
  for (let i = 1; i < spanCount; i++) {
    if (spans[i].start < spans[i - 1].start) {
      alreadySorted = false;
      break;
    }
  }
  const sorted = alreadySorted ? spans : spans.slice().sort((a, b) => a.start - b.start);
  const active = [];
  let cursor = 0;
  for (let i = 0; i < uniqueLen - 1; i++) {
    const start = boundaries[i], end = boundaries[i + 1];
    while (cursor < spanCount && sorted[cursor].start <= start) {
      if (sorted[cursor].end > start) active.push(sorted[cursor]);
      cursor++;
    }
    let write = 0;
    for (let k = 0; k < active.length; k++) if (active[k].end > start) active[write++] = active[k];
    active.length = write;
    let top = null;
    if (write === 1) {
      top = active[0];
    } else if (write > 1) {
      top = active[0];
      let topPrio = priority.get(top.track) ?? -1;
      for (let k = 1; k < write; k++) {
        const p = active[k];
        const prio = priority.get(p.track) ?? -1;
        if (prio >= topPrio) {
          top = p;
          topPrio = prio;
        }
      }
    }
    let soundId = top ? top.id : null;
    if (top && switchCount > 0) {
      for (let s = 0; s < switchCount; s++) {
        const sw = switches[s];
        if (top && (top.id === sw.from || top.id === sw.to)) {
          let fromSpan = null;
          let toSpan = null;
          for (let k = 0; k < write; k++) {
            const p = active[k];
            if (fromSpan === null && p.id === sw.from) fromSpan = p;
            if (toSpan === null && p.id === sw.to) toSpan = p;
            if (fromSpan !== null && toSpan !== null) break;
          }
          if (fromSpan !== null && toSpan !== null) {
            top = start < sw.at ? fromSpan : toSpan;
            soundId = (sw.sound && sw.sound !== 'screen' && (sw.sound === sw.from || sw.sound === sw.to))
              ? sw.sound
              : top.id;
            break;
          }
        }
      }
    }
    const id = top ? top.id : null;
    const last = result.length > 0 ? result[result.length - 1] : null;
    if (includeSound) {
      const resolvedSoundId = top ? soundId : null;
      if (last && last.id === id && last.soundId === resolvedSoundId) last.end = end;
      else result.push({start, end, id, soundId: resolvedSoundId});
    } else if (last && last.id === id) {
      last.end = end;
    } else {
      result.push({start, end, id});
    }
  }
  return result;
}
export function isClipVisibleAtFrame(state, boxId, frame, durationOrIndex = null) {
  if (!boxId || !Number.isFinite(frame) || frame < 0) return false;
  return visibleClipAt(state, frame, durationOrIndex) === boxId;
}
export function trackIndices(state, index, trackIndex = null) {
  if (trackIndex?.byTrack) return trackIndex.byTrack.get(enabled(state) ? state.boxes[index]?.track : 'legacy') ?? [];
  if (!enabled(state)) return state.boxes.map((_,i)=>i);
  return state.boxes.map((_,i)=>i).filter(i=>state.boxes[i].track===state.boxes[index].track).sort((a,b)=>state.boxes[a].start-state.boxes[b].start);
}
export function moveBounds(state, selectedIndices, trackIndex = null) {
  const boxes = state?.boxes ?? [];
  if (!boxes.length) return { canMoveEarlier: false, canMoveLater: false };
  const valid = [];
  for (const idx of selectedIndices ?? []) {
    if (Number.isInteger(idx) && idx >= 0 && idx < boxes.length) valid.push(idx);
  }
  if (!valid.length) return { canMoveEarlier: false, canMoveLater: false };
  if (!enabled(state)) {
    let minIdx = valid[0], maxIdx = valid[0];
    for (let i = 1; i < valid.length; i++) {
      if (valid[i] < minIdx) minIdx = valid[i];
      if (valid[i] > maxIdx) maxIdx = valid[i];
    }
    return { canMoveEarlier: minIdx > 0, canMoveLater: maxIdx < boxes.length - 1 };
  }
  const selectedSet = new Set(valid);
  const seenTracks = new Set();
  let canMoveEarlier = false;
  let canMoveLater = false;
  for (const idx of valid) {
    const trackId = boxes[idx]?.track;
    if (seenTracks.has(trackId)) continue;
    seenTracks.add(trackId);
    const order = trackIndices(state, idx, trackIndex);
    let firstSelected = -1, lastSelected = -1, firstUnselected = -1, lastUnselected = -1;
    for (let pos = 0; pos < order.length; pos++) {
      if (selectedSet.has(order[pos])) {
        if (firstSelected < 0) firstSelected = pos;
        lastSelected = pos;
      } else {
        if (firstUnselected < 0) firstUnselected = pos;
        lastUnselected = pos;
      }
    }
    if (firstUnselected >= 0 && lastSelected > firstUnselected) canMoveEarlier = true;
    if (firstSelected >= 0 && lastUnselected > firstSelected) canMoveLater = true;
    if (canMoveEarlier && canMoveLater) break;
  }
  return { canMoveEarlier, canMoveLater };
}
export function previousIndex(state, index, adjacent = true, durationOrIndex = null) {
  if (durationOrIndex && typeof durationOrIndex === 'object') {
    if (adjacent && durationOrIndex.prevIndex) return durationOrIndex.prevIndex[index] ?? null;
    if (!adjacent && durationOrIndex.prevAnyIndex) return durationOrIndex.prevAnyIndex[index] ?? null;
  }
  if (!enabled(state)) return index ? index-1 : null;
  const dur = typeof durationOrIndex === 'function' ? durationOrIndex : length;
  const boxes = state.boxes, box = boxes[index];
  if (!box) return null;
  const track = box.track, targetStart = box.start;
  let before = -1, bestStart = -Infinity;
  for (let i = 0; i < boxes.length; i++) {
    const other = boxes[i];
    if (other.track !== track) continue;
    const s = other.start;
    if (s < targetStart || (s === targetStart && i < index)) {
      if (s > bestStart || (s === bestStart && i > before)) { before = i; bestStart = s; }
    }
  }
  if (before < 0) return null;
  return !adjacent || boxes[before].start + dur(boxes[before], before) === targetStart ? before : null;
}
export function followingIndex(state, index, durationOrIndex = null) {
  if (durationOrIndex && typeof durationOrIndex === 'object' && durationOrIndex.nextIndex) {
    return durationOrIndex.nextIndex[index] ?? null;
  }
  if (!enabled(state)) return index+1<state.boxes.length ? index+1 : null;
  const dur = typeof durationOrIndex === 'function' ? durationOrIndex : length;
  const boxes = state.boxes, box = boxes[index];
  if (!box) return null;
  const track = box.track, targetStart = box.start;
  let after = -1, bestStart = Infinity;
  for (let i = 0; i < boxes.length; i++) {
    const other = boxes[i];
    if (other.track !== track) continue;
    const s = other.start;
    if (s > targetStart || (s === targetStart && i > index)) {
      if (s < bestStart || (s === bestStart && i < after)) { after = i; bestStart = s; }
    }
  }
  if (after < 0) return null;
  return targetStart + dur(box, index) === boxes[after].start ? after : null;
}
function findVisibleSpanClip(spans, frame) {
  let lo = 0, hi = spans.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >>> 1;
    const s = spans[mid];
    if (frame < s.start) hi = mid - 1;
    else if (frame >= s.end) lo = mid + 1;
    else return s.id ?? null;
  }
  return null;
}
export function visibleClipAt(state, frame, durationOrIndex = null) {
  if (!Number.isFinite(frame) || frame < 0) return null;
  const isIdx = durationOrIndex !== null && typeof durationOrIndex === 'object';
  if (isIdx && Array.isArray(durationOrIndex.visibleSpans)) {
    return findVisibleSpanClip(durationOrIndex.visibleSpans, frame);
  }
  const allSpans = isIdx && durationOrIndex.placements
    ? durationOrIndex.placements
    : placements(state, typeof durationOrIndex === 'function' ? durationOrIndex : length);
  let disabledIds;
  if (isIdx && 'disabledIds' in durationOrIndex) {
    disabledIds = durationOrIndex.disabledIds;
  } else {
    disabledIds = null;
    const boxes = state?.boxes;
    if (Array.isArray(boxes)) {
      for (let i = 0; i < boxes.length; i++) {
        if (boxes[i]?.disabled === true) {
          if (!disabledIds) disabledIds = new Set();
          disabledIds.add(boxes[i].id);
        }
      }
    }
    if (isIdx) durationOrIndex.disabledIds = disabledIds;
  }
  let priority;
  if (isIdx && durationOrIndex.priority) {
    priority = durationOrIndex.priority;
  } else {
    priority = new Map();
    const trackList = state?.tracks;
    if (trackList) {
      for (let i = 0; i < trackList.length; i++) priority.set(trackList[i].id, i);
    } else {
      priority.set('legacy', 0);
    }
    if (isIdx) durationOrIndex.priority = priority;
  }
  const switches = state?.overlap_switches;
  const hasSwitches = Array.isArray(switches) && switches.length > 0;
  let top = null;
  let topPrio = -Infinity;
  let active = null;
  for (let i = 0; i < allSpans.length; i++) {
    const p = allSpans[i];
    if (p.start <= frame && frame < p.end && (!disabledIds || !disabledIds.has(p.id))) {
      const prio = priority.get(p.track) ?? -1;
      if (top === null || prio >= topPrio) {
        top = p;
        topPrio = prio;
      }
      if (hasSwitches) {
        if (!active) active = [];
        active.push(p);
      }
    }
  }
  if (!top) return null;
  if (hasSwitches && active.length > 1) {
    for (let s = 0; s < switches.length; s++) {
      const sw = switches[s];
      if (!sw) continue;
      if (top.id === sw.from || top.id === sw.to) {
        let fromSpan = null;
        let toSpan = null;
        for (let k = 0; k < active.length; k++) {
          const p = active[k];
          if (fromSpan === null && p.id === sw.from) fromSpan = p;
          if (toSpan === null && p.id === sw.to) toSpan = p;
          if (fromSpan !== null && toSpan !== null) break;
        }
        if (fromSpan !== null && toSpan !== null) {
          top = frame < sw.at ? fromSpan : toSpan;
          break;
        }
      }
    }
  }
  return top.id ?? null;
}
export function isBridgeOccluded(state, boxId, durationOrIndex = null) {
  const idx = typeof durationOrIndex === 'function'
    ? buildIndex(state, durationOrIndex)
    : (durationOrIndex && typeof durationOrIndex === 'object' && durationOrIndex.placementById ? durationOrIndex : buildIndex(state));
  const afterP = idx.placementById.get(boxId);
  if (!afterP) return true;
  const cut = afterP.start;
  if (visibleClipAt(state, cut, idx) !== boxId) return true;
  const predId = idx.prevById.get(boxId) ?? null;
  if (predId != null && cut > 0) {
    if (visibleClipAt(state, cut - 1, idx) !== predId) return true;
  }
  return false;
}
export function outputSpans(state, durationOrIndex = null, activeBridges = null) {
  const idx = typeof durationOrIndex === 'function' ? buildIndex(state, durationOrIndex) : (durationOrIndex ?? buildIndex(state));
  const active = activeBridges != null ? new Set(activeBridges) : null;
  const disabledIds = new Set((state?.boxes ?? []).filter(b => b?.disabled === true).map(b => b.id));
  const bridgeAdjacentDisabled = (b) => {
    if (!disabledIds.size) return false;
    const bid = b?.before;
    if (disabledIds.has(bid)) return true;
    const afterIdx = idx.indexById.get(bid);
    if (afterIdx == null) return false;
    const prevIdx = previousIndex(state, afterIdx, true, idx);
    return prevIdx != null && disabledIds.has(state.boxes[prevIdx]?.id);
  };
  const events=(state.bridges??[])
    .filter(b => (b.mode ?? 'insert') !== 'replace' && b.mode !== 'edit' && b.bypass !== true && !bridgeAdjacentDisabled(b) && (active === null || active.has(b.before)) && !isBridgeOccluded(state, b.before, idx))
    .map(b=>({at:startFrame(state,b.before,idx),frames:b.frames,id:b.before}))
    .sort((a,b)=>a.at-b.at);
  const result=[]; let frame=0, output=0;
  for (const event of events) {
    if (event.at>frame) { result.push({start:frame,end:event.at,outputStart:output,outputEnd:output+event.at-frame,bridgeId:null}); output+=event.at-frame; }
    result.push({start:event.at,end:event.at,outputStart:output,outputEnd:output+event.frames,bridgeId:event.id});
    output+=event.frames; frame=event.at;
  }
  const end=idx.durationFrames;
  if (end>frame) result.push({start:frame,end,outputStart:output,outputEnd:output+end-frame,bridgeId:null});
  return result;
}
export function outputFrame(state, frame, duration = length, activeBridges = null) {
  return frame+outputSpans(state, duration, activeBridges).filter(s=>s.bridgeId && s.start<=frame).reduce((n,s)=>n+s.outputEnd-s.outputStart,0);
}
export function timelineFrame(state, frame, duration = length, activeBridges = null) {
  const spans=outputSpans(state, duration, activeBridges), span=spans.find(s=>frame>=s.outputStart&&frame<s.outputEnd);
  return span ? {frame:span.start+(span.bridgeId?0:frame-span.outputStart),bridgeId:span.bridgeId} : {frame:durationFrames(state, duration),bridgeId:null};
}
export function predecessor(state, id, duration = length) {
  const spans = placements(state, duration), at = spans.find(p => p.id === id);
  return at ? spans.find(p => p.id !== id && p.track === at.track && p.end === at.start)?.id ?? null : null;
}
export function findOverlaps(state, duration = length) {
  if (!enabled(state)) return [];
  const spans = placements(state, duration).map((p, index) => ({ ...p, index }));
  const byTrack = new Map();
  for (const p of spans) {
    let items = byTrack.get(p.track);
    if (!items) { items = []; byTrack.set(p.track, items); }
    items.push(p);
  }
  const overlaps = [];
  for (const track of state.tracks) {
    if (track?.type !== 'video') continue;
    const sorted = (byTrack.get(track.id) ?? []).sort((a, b) => (a.start - b.start) || (a.index - b.index));
    if (sorted.length < 2) continue;
    let prev = sorted[0];
    for (let i = 1; i < sorted.length; i++) {
      const cur = sorted[i];
      if (cur.start < prev.end) {
        overlaps.push({
          trackId: track.id,
          trackName: track.name,
          leftId: prev.id,
          leftIndex: prev.index,
          rightId: cur.id,
          rightIndex: cur.index,
          overlap: prev.end - cur.start,
        });
      }
      if (cur.end > prev.end) prev = cur;
    }
  }
  return overlaps;
}
const lastReconcileByState = new WeakMap();
export function recordReconcileSummary(state, summary) {
  if (!state || typeof state !== 'object' || !summary) return;
  const clamped = Number(summary.clamped) || 0;
  const removed = Number(summary.removed) || 0;
  if (!clamped && !removed) return;
  const prev = lastReconcileByState.get(state);
  lastReconcileByState.set(state, {
    clamped: (prev?.clamped ?? 0) + clamped,
    removed: (prev?.removed ?? 0) + removed,
  });
}
export function consumeReconcileSummary(state) {
  if (!state || typeof state !== 'object') return null;
  const summary = lastReconcileByState.get(state) ?? null;
  lastReconcileByState.delete(state);
  return summary;
}
export function formatSwitchReconcileNotice(summary) {
  if (!summary) return '';
  const clamped = Number(summary.clamped) || 0;
  const removed = Number(summary.removed) || 0;
  if (!clamped && !removed) return '';
  const parts = [];
  if (clamped) parts.push(`adjusted ${clamped} overlap ${clamped === 1 ? 'switch' : 'switches'}`);
  if (removed) parts.push(`removed ${removed} invalid overlap ${removed === 1 ? 'switch' : 'switches'}`);
  return `Overlap switches updated: ${parts.join(' and ')}.`;
}
export function retargetSplitOverlapSwitches(state, originalId, targetOrLeftId, rightIdOrOpts, maybeOpts) {
  if (!enabled(state) || !Array.isArray(state.overlap_switches) || !state.overlap_switches.length) return 0;
  if (!originalId) return 0;
  const isList = Array.isArray(targetOrLeftId);
  const rawIds = isList ? targetOrLeftId : [targetOrLeftId, rightIdOrOpts];
  const opts = isList ? (rightIdOrOpts && typeof rightIdOrOpts === 'object' ? rightIdOrOpts : {}) : (maybeOpts && typeof maybeOpts === 'object' ? maybeOpts : {});
  const { duration = length } = opts;
  const byId = new Map(placements(state, duration).map((p) => [p.id, p]));
  const seen = new Set();
  const candidates = [];
  for (const id of rawIds) {
    if (typeof id !== 'string' || !id || seen.has(id)) continue;
    seen.add(id);
    const span = byId.get(id);
    if (span) candidates.push({ id, span });
  }
  if (!candidates.length || candidates.every((c) => c.id === originalId)) return 0;
  candidates.sort((a, b) => a.span.start - b.span.start);
  let retargeted = 0;
  for (const sw of state.overlap_switches) {
    if (!sw || (sw.from !== originalId && sw.to !== originalId)) continue;
    const partnerId = sw.from === originalId ? sw.to : sw.from;
    const partner = byId.get(partnerId);
    if (!partner) continue;
    const valid = candidates.filter((c) => c.span.track !== partner.track
      && Math.min(c.span.end, partner.end) - Math.max(c.span.start, partner.start) >= 2);
    if (!valid.length) continue;
    let target = valid[0];
    if (Number.isInteger(sw.at)) {
      for (const c of valid) {
        if (sw.at >= c.span.start) target = c;
      }
    }
    if (target.id !== originalId) {
      if (sw.from === originalId) sw.from = target.id;
      if (sw.to === originalId) sw.to = target.id;
      if (sw.sound === originalId) sw.sound = target.id;
      retargeted += 1;
    }
  }
  return retargeted;
}
export function reconcileOverlapSwitches(state, { duration = length, trackIndex = null } = {}) {
  if (!enabled(state) || !Array.isArray(state.overlap_switches) || !state.overlap_switches.length) {
    return { clamped: 0, removed: 0, changed: false };
  }
  const ti = trackIndex?.trackIndex ?? trackIndex ?? buildIndex(state, duration);
  const byId = ti.placementById;
  const usedIds = new Set([
    ...(state.tracks ?? []).map((t) => t?.id).filter((id) => typeof id === 'string' && id),
    ...(state.boxes ?? []).flatMap((b) => [b?.id, ...(b?.layers ?? []).map((l) => l?.id)]).filter((id) => typeof id === 'string' && id),
  ]);
  const windows = [];
  const kept = [];
  let clamped = 0;
  let removed = 0;
  for (const sw of state.overlap_switches) {
    if (!sw || typeof sw !== 'object' || typeof sw.id !== 'string' || !sw.id || usedIds.has(sw.id)) {
      removed += 1;
      continue;
    }
    const a = byId.get(sw.from), b = byId.get(sw.to);
    if (!a || !b || a.track === b.track) {
      removed += 1;
      continue;
    }
    const start = Math.max(a.start, b.start), end = Math.min(a.end, b.end);
    if (end - start < 2) {
      removed += 1;
      continue;
    }
    if (windows.some((w) => w.start < end && start < w.end && [sw.from, sw.to].some((id) => w.ids.includes(id)))) {
      removed += 1;
      continue;
    }
    const prevFade = sw.fade;
    const prevAt = sw.at;
    const prevSound = sw.sound;
    let fade = Math.max(0, Math.min(12, Number.isInteger(sw.fade) ? sw.fade : 0));
    let minAt = start + 1, maxAt = end - 1;
    while (fade >= 0) {
      minAt = Math.max(start + 1, start + Math.floor(fade / 2));
      maxAt = Math.min(end - 1, end - Math.ceil(fade / 2));
      if (minAt <= maxAt) break;
      fade -= 1;
    }
    if (fade < 0 || minAt > maxAt) {
      removed += 1;
      continue;
    }
    const baseAt = Number.isInteger(sw.at) ? sw.at : Math.floor((start + end) / 2);
    const nextAt = Math.max(minAt, Math.min(maxAt, baseAt));
    const nextSound = ['screen', sw.from, sw.to].includes(sw.sound) ? sw.sound : 'screen';
    if (fade !== prevFade || nextAt !== prevAt || nextSound !== prevSound) {
      sw.fade = fade;
      sw.at = nextAt;
      sw.sound = nextSound;
      clamped += 1;
    }
    usedIds.add(sw.id);
    windows.push({ start, end, ids: [sw.from, sw.to] });
    kept.push(sw);
  }
  state.overlap_switches = kept;
  const summary = { clamped, removed, changed: clamped > 0 || removed > 0 };
  if (summary.changed) recordReconcileSummary(state, summary);
  return summary;
}
export function resolveOverlaps(state, { trackId = null, trackIds = null, duration = length, trackIndex = null, reconcileSwitches = true } = {}) {
  if (!enabled(state)) return [];
  const allowedTracks = trackIds != null
    ? (trackIds instanceof Set ? trackIds : new Set(trackIds))
    : null;
  const suppliedTi = trackIndex?.trackIndex ?? trackIndex;
  const ti = suppliedTi ?? buildIndex(state, duration);
  const moved = [];
  for (const track of state.tracks) {
    if (track?.type !== 'video') continue;
    if (trackId != null && track.id !== trackId) continue;
    if (allowedTracks && !allowedTracks.has(track.id)) continue;
    const indices = ti.byTrack.get(track.id);
    if (!indices || !indices.length) continue;
    const items = [];
    for (let k = 0; k < indices.length; k++) {
      const i = indices[k];
      const box = state.boxes[i];
      if (box?.track === track.id && Number.isSafeInteger(box.start) && box.start >= 0) {
        items.push({ box, index: i });
      }
    }
    items.sort((a, b) => (a.box.start - b.box.start) || (a.index - b.index));
    let cursor = 0;
    for (const { box, index } of items) {
      if (box.start < cursor) {
        const from = box.start;
        box.start = cursor;
        moved.push({ id: box.id, index, track: track.id, trackName: track.name, from, to: cursor, delta: cursor - from });
      }
      cursor = box.start + Math.max(0, duration(box, index, ti));
    }
  }
  if (reconcileSwitches) {
    reconcileOverlapSwitches(state, { duration, trackIndex: (moved.length || suppliedTi) ? null : ti });
  }
  return moved;
}
export function validate(state, duration = length) {
  if (!enabled(state)) {
    if (state.boxes.some(b => 'track' in b || 'start' in b) || state.text_lanes || state.overlap_switches) fail('placement needs tracks');
    return;
  }
  const tracks = new Map(), ids = new Set();
  const identity = id => { if (typeof id !== 'string' || !id || ids.has(id)) fail('IDs must be nonempty and unique'); ids.add(id); };
  for (const track of list(state.tracks)) {
    if (!track || !TYPES.includes(track.type) || typeof track.name !== 'string') fail('invalid track');
    if ('locked' in track && typeof track.locked !== 'boolean') fail('track locked must be a boolean');
    identity(track.id); tracks.set(track.id, track.type);
  }
  const type = (id, wanted) => { if (tracks.get(id) !== wanted) fail(`unknown or wrong-type ${wanted} track ${id}`); };
  for (const box of state.boxes) {
    identity(box.id); type(box.track, 'video');
    if (!Number.isSafeInteger(box.start) || box.start < 0) fail(`clip ${box.id} start must be a nonnegative integer`);
    for (const layer of box.layers ?? []) identity(layer.id);
  }
  const spans = placements(state, duration);
  const byTrack = new Map(), byId = new Map();
  spans.forEach((p, index) => {
    const entry = { ...p, index };
    byId.set(p.id, entry);
    let items = byTrack.get(p.track);
    if (!items) { items = []; byTrack.set(p.track, items); }
    items.push(entry);
  });
  for (const track of state.tracks) {
    if (track.type !== 'video') continue;
    const sorted = (byTrack.get(track.id) ?? []).sort((a, b) => (a.start - b.start) || (a.index - b.index));
    for (let i = 1; i < sorted.length; i++) {
      if (sorted[i].start < sorted[i - 1].end) {
        const overlap = sorted[i - 1].end - sorted[i].start;
        fail(`clips overlap on ${track.name} (Clip ${sorted[i - 1].index + 1} and Clip ${sorted[i].index + 1} overlap by ${overlap} ${overlap === 1 ? 'frame' : 'frames'})`);
      }
    }
  }
  const occupied = new Set();
  for (const audio of state.audio_clips ?? []) {
    type(audio.track, 'audio'); if (occupied.has(audio.track)) fail('audio track already has a source'); occupied.add(audio.track);
  }
  for (const text of state.text_lanes ?? []) {
    type(text.track, 'text'); if (occupied.has(text.track)) fail('text track already has an attachment'); occupied.add(text.track);
  }
  const windows = [];
  for (const sw of list(state.overlap_switches ?? [])) {
    identity(sw.id);
    const a=byId.get(sw.from), b=byId.get(sw.to);
    if (!a || !b || a.track===b.track) fail('switch needs clips on different video tracks');
    const start=Math.max(a.start,b.start), end=Math.min(a.end,b.end);
    if (!Number.isInteger(sw.at) || !Number.isInteger(sw.fade) || sw.fade<0 || sw.fade>12
      || sw.at-Math.floor(sw.fade/2)<start || sw.at+Math.ceil(sw.fade/2)>end || sw.at>=end || sw.at<=start) fail('switch fade must fit its overlap');
    if (!['screen',sw.from,sw.to].includes(sw.sound)) fail('invalid switch sound');
    if (windows.some(w=>w.start<end && start<w.end && [sw.from,sw.to].some(id=>w.ids.includes(id)))) fail('conflicting overlap switches');
    windows.push({start,end,ids:[sw.from,sw.to]});
  }
}
function nextId(state, prefix) {
  const used = new Set([...(state.tracks ?? []).map(t=>t.id), ...state.boxes.flatMap(b=>[b.id,...(b.layers??[]).map(l=>l.id)]),...(state.overlap_switches??[]).map(s=>s.id)]);
  let n=1; while (used.has(`${prefix}${n}`)) n++;
  return `${prefix}${n}`;
}
export function enableTracks(state) {
  if (enabled(state)) return;
  const spans=placements(state); state.tracks=[];
  const video={id:nextId(state,'v'),type:'video',name:'Video 1'}; if(state.boxes.length)state.tracks.push(video);
  state.boxes.forEach((box,i)=>Object.assign(box,{track:video.id,start:spans[i].start}));
  for (const audio of state.audio_clips ?? []) { const id=addTrack(state,'audio'); audio.track=id; }
  if (state.timed_text) { const id=addTrack(state,'text'); state.text_lanes=[{track:id,attachment:state.timed_text}]; delete state.timed_text; }
}
export function addTrack(state, type) {
  if (!TYPES.includes(type)) fail('unknown track type');
  enableTracks(state);
  const id=nextId(state,type[0]), n=state.tracks.filter(t=>t.type===type).length+1;
  state.tracks.push({id,type,name:`${type[0].toUpperCase()+type.slice(1)} ${n}`}); return id;
}
export function trackContents(state, id) {
  return {clips:state.boxes.filter(b=>b.track===id).length,audio:(state.audio_clips??[]).filter(c=>c.track===id).length,text:(state.text_lanes??[]).filter(t=>t.track===id).length};
}
export function findTrack(state, id) {
  if (!state || !Array.isArray(state.tracks) || !id) return null;
  return state.tracks.find((t) => t && t.id === id) ?? null;
}
export function isTrackLocked(state, id) {
  return findTrack(state, id)?.locked === true;
}
export function setTrackLocked(state, id, locked) {
  const track = findTrack(state, id);
  if (!track) fail(`unknown track ${id}`);
  if (typeof locked !== 'boolean') fail('track locked must be a boolean');
  if (locked) track.locked = true;
  else delete track.locked;
  return track.locked === true;
}
export function trackForBox(state, boxOrId) {
  const box = typeof boxOrId === 'string' ? state?.boxes?.find((b) => b?.id === boxOrId) : boxOrId;
  return box?.track ? findTrack(state, box.track) : null;
}
export function isBoxOnLockedTrack(state, boxOrId) {
  return trackForBox(state, boxOrId)?.locked === true;
}
export function trackForAudioClip(state, clipOrSlot) {
  const clip = typeof clipOrSlot === 'string' ? state?.audio_clips?.find((c) => c?.slot === clipOrSlot) : clipOrSlot;
  return clip?.track ? findTrack(state, clip.track) : null;
}
export function isAudioClipOnLockedTrack(state, clipOrSlot) {
  return trackForAudioClip(state, clipOrSlot)?.locked === true;
}
export function trackLockedMessage(state, id, fallback = 'This track') {
  const name = findTrack(state, id)?.name || fallback;
  return `${name} is locked. Unlock it to edit.`;
}
export function stripAudioAuditionFields(clip) {
  if (!clip || typeof clip !== 'object') return clip;
  const out = {};
  for (const [k, v] of Object.entries(clip)) {
    if (k !== 'muted' && k !== 'solo') out[k] = v;
  }
  return out;
}
function lockedDeepEqual(a, b) {
  if (Object.is(a, b)) return true;
  if (!a || !b || typeof a !== 'object' || typeof b !== 'object') return false;
  if (Array.isArray(a) !== Array.isArray(b)) return false;
  if (Array.isArray(a)) {
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i += 1) {
      if (!lockedDeepEqual(a[i], b[i])) return false;
    }
    return true;
  }
  const keysA = Object.keys(a).filter((k) => a[k] !== undefined);
  const keysB = Object.keys(b).filter((k) => b[k] !== undefined);
  if (keysA.length !== keysB.length) return false;
  for (const k of keysA) {
    if (!Object.hasOwn(b, k) || !lockedDeepEqual(a[k], b[k])) return false;
  }
  return true;
}
function overlapSwitchesViolateLockedTrack(curSwitches, incSwitches, lockedIds, curBoxesById, incBoxesById) {
  if (lockedDeepEqual(curSwitches, incSwitches)) return false;
  const curById = new Map();
  for (const sw of curSwitches) {
    if (!sw || typeof sw.id !== 'string' || !sw.id || curById.has(sw.id)) return true;
    curById.set(sw.id, sw);
  }
  const incById = new Map();
  for (const sw of incSwitches) {
    if (!sw || typeof sw.id !== 'string' || !sw.id || incById.has(sw.id)) return true;
    incById.set(sw.id, sw);
  }
  // Any newly created switch referencing a locked clip is blocked.
  for (const sid of incById.keys()) {
    if (!curById.has(sid)) return true;
  }
  for (const [sid, curSw] of curById.entries()) {
    const incSw = incById.get(sid);
    if (incSw && lockedDeepEqual(curSw, incSw)) continue;
    const fromLocked = lockedIds.has(curSw.from);
    const toLocked = lockedIds.has(curSw.to);
    if (fromLocked && toLocked) return true;
    const otherId = fromLocked ? curSw.to : curSw.from;
    if (typeof otherId !== 'string' || !curBoxesById.has(otherId)) return true;
    if (incBoxesById.has(otherId) && lockedDeepEqual(curBoxesById.get(otherId), incBoxesById.get(otherId))) {
      return true;
    }
    if (incSw) {
      if (fromLocked && incSw.from !== curSw.from) return true;
      if (toLocked && incSw.to !== curSw.to) return true;
    }
  }
  return false;
}
export function findLockedTrackViolation(beforeState, afterState) {
  if (!beforeState || typeof beforeState !== 'object' || !afterState || typeof afterState !== 'object') return null;
  if (!Array.isArray(beforeState.tracks) || !beforeState.tracks.length) return null;
  const curLocked = beforeState.tracks.filter((t) => t && typeof t === 'object' && t.locked === true && typeof t.id === 'string');
  if (!curLocked.length) return null;
  const afterTracksList = Array.isArray(afterState.tracks) ? afterState.tracks : [];
  const afterTracks = new Map(
    afterTracksList
      .filter((t) => t && typeof t === 'object' && typeof t.id === 'string')
      .map((t) => [t.id, t]),
  );
  const curBoxesById = new Map(
    (beforeState.boxes ?? [])
      .filter((b) => b && typeof b === 'object' && typeof b.id === 'string' && b.id)
      .map((b) => [b.id, b]),
  );
  const incBoxesById = new Map(
    (afterState.boxes ?? [])
      .filter((b) => b && typeof b === 'object' && typeof b.id === 'string' && b.id)
      .map((b) => [b.id, b]),
  );
  for (const curTrack of curLocked) {
    const tid = curTrack.id;
    const trackName = curTrack.name || tid;
    const incTrack = afterTracks.get(tid);
    if (!incTrack) {
      return {
        code: 'track_locked',
        trackId: tid,
        trackName,
        path: '/timeline/tracks',
        message: trackLockedMessage(beforeState, tid),
      };
    }
    // Preserves canonical unlock semantics: omitting `locked` or setting `locked: false` unlocks the track.
    if (incTrack.locked !== true) continue;

    if (incTrack.name !== curTrack.name || incTrack.type !== curTrack.type) {
      return {
        code: 'track_locked',
        trackId: tid,
        trackName,
        path: '/timeline/tracks',
        message: trackLockedMessage(beforeState, tid),
      };
    }

    const curSameType = beforeState.tracks
      .filter((t) => t && typeof t === 'object' && t.type === curTrack.type && typeof t.id === 'string')
      .map((t) => t.id);
    const incSameType = afterTracksList
      .filter((t) => t && typeof t === 'object' && t.type === curTrack.type && typeof t.id === 'string')
      .map((t) => t.id);
    const incSameSet = new Set(incSameType);
    const curSameSet = new Set(curSameType);
    const curBefore = curSameType.slice(0, curSameType.indexOf(tid)).filter((id) => incSameSet.has(id));
    const incBefore = incSameType.slice(0, incSameType.indexOf(tid)).filter((id) => curSameSet.has(id));
    if (curBefore.length !== incBefore.length || curBefore.some((id) => !incBefore.includes(id))) {
      return {
        code: 'track_locked',
        trackId: tid,
        trackName,
        path: '/timeline/tracks',
        message: trackLockedMessage(beforeState, tid),
      };
    }

    if (curTrack.type === 'video') {
      const curBoxes = (beforeState.boxes ?? []).filter((b) => b && typeof b === 'object' && b.track === tid);
      const incBoxes = (afterState.boxes ?? []).filter((b) => b && typeof b === 'object' && b.track === tid);
      if (!lockedDeepEqual(curBoxes, incBoxes)) {
        return {
          code: 'track_locked',
          trackId: tid,
          trackName,
          path: '/timeline/boxes',
          message: trackLockedMessage(beforeState, tid),
        };
      }
      const lockedIds = new Set(curBoxes.map((b) => b.id).filter((id) => typeof id === 'string' && id));
      if (lockedIds.size) {
        const curBridges = (beforeState.bridges ?? []).filter((br) => br && typeof br === 'object' && lockedIds.has(br.before));
        const incBridges = (afterState.bridges ?? []).filter((br) => br && typeof br === 'object' && lockedIds.has(br.before));
        if (!lockedDeepEqual(curBridges, incBridges)) {
          return {
            code: 'track_locked',
            trackId: tid,
            trackName,
            path: '/timeline/bridges',
            message: trackLockedMessage(beforeState, tid),
          };
        }
        const curTransitions = (beforeState.cut_transitions ?? []).filter((ct) => ct && typeof ct === 'object' && lockedIds.has(ct.before));
        const incTransitions = (afterState.cut_transitions ?? []).filter((ct) => ct && typeof ct === 'object' && lockedIds.has(ct.before));
        if (!lockedDeepEqual(curTransitions, incTransitions)) {
          return {
            code: 'track_locked',
            trackId: tid,
            trackName,
            path: '/timeline/cut_transitions',
            message: trackLockedMessage(beforeState, tid),
          };
        }
        const curSwitches = (beforeState.overlap_switches ?? []).filter((sw) => sw && typeof sw === 'object' && (lockedIds.has(sw.from) || lockedIds.has(sw.to)));
        const incSwitches = (afterState.overlap_switches ?? []).filter((sw) => sw && typeof sw === 'object' && (lockedIds.has(sw.from) || lockedIds.has(sw.to)));
        if (overlapSwitchesViolateLockedTrack(curSwitches, incSwitches, lockedIds, curBoxesById, incBoxesById)) {
          return {
            code: 'track_locked',
            trackId: tid,
            trackName,
            path: '/timeline/overlap_switches',
            message: trackLockedMessage(beforeState, tid),
          };
        }
      }
    } else if (curTrack.type === 'audio') {
      const curAudio = (beforeState.audio_clips ?? [])
        .filter((c) => c && typeof c === 'object' && c.track === tid)
        .map(stripAudioAuditionFields);
      const incAudio = (afterState.audio_clips ?? [])
        .filter((c) => c && typeof c === 'object' && c.track === tid)
        .map(stripAudioAuditionFields);
      if (!lockedDeepEqual(curAudio, incAudio)) {
        return {
          code: 'track_locked',
          trackId: tid,
          trackName,
          path: '/timeline/audio_clips',
          message: trackLockedMessage(beforeState, tid),
        };
      }
      const lockedSlots = [...new Set(curAudio.map((c) => c.slot).filter((s) => typeof s === 'string' && s))];
      if (lockedSlots.length) {
        const curRepls = beforeState.reference_replacements && typeof beforeState.reference_replacements === 'object'
          ? beforeState.reference_replacements
          : {};
        const incRepls = afterState.reference_replacements && typeof afterState.reference_replacements === 'object'
          ? afterState.reference_replacements
          : {};
        const curSlotRepls = {};
        const incSlotRepls = {};
        for (const slot of lockedSlots) {
          if (Object.hasOwn(curRepls, slot)) curSlotRepls[slot] = curRepls[slot];
          if (Object.hasOwn(incRepls, slot)) incSlotRepls[slot] = incRepls[slot];
        }
        if (!lockedDeepEqual(curSlotRepls, incSlotRepls)) {
          return {
            code: 'track_locked',
            trackId: tid,
            trackName,
            path: '/timeline/reference_replacements',
            message: trackLockedMessage(beforeState, tid),
          };
        }
      }
    } else if (curTrack.type === 'text') {
      const curText = (beforeState.text_lanes ?? []).filter((t) => t && typeof t === 'object' && t.track === tid);
      const incText = (afterState.text_lanes ?? []).filter((t) => t && typeof t === 'object' && t.track === tid);
      if (!lockedDeepEqual(curText, incText)) {
        return {
          code: 'track_locked',
          trackId: tid,
          trackName,
          path: '/timeline/text_lanes',
          message: trackLockedMessage(beforeState, tid),
        };
      }
    }
  }
  return null;
}
export function removeTrack(state, id) {
  if (isTrackLocked(state, id)) fail(trackLockedMessage(state, id));
  const gone=new Set(state.boxes.filter(b=>b.track===id).map(b=>b.id));
  state.tracks=state.tracks.filter(t=>t.id!==id); state.boxes=state.boxes.filter(b=>!gone.has(b.id));
  if (state.audio_clips) {
    const removedClips = state.audio_clips.filter(c=>c.track===id);
    state.audio_clips=state.audio_clips.filter(c=>c.track!==id);
    for (const clip of removedClips) {
      if (clip.file) state.disabled_refs=[...new Set([...state.disabled_refs??[],clip.slot])];
      if (state.reference_replacements?.[clip.slot]) delete state.reference_replacements[clip.slot];
    }
    if (state.reference_replacements && !Object.keys(state.reference_replacements).length) delete state.reference_replacements;
  }
  if (state.text_lanes) state.text_lanes=state.text_lanes.filter(t=>t.track!==id);
  if (state.overlap_switches) state.overlap_switches=state.overlap_switches.filter(s=>!gone.has(s.from)&&!gone.has(s.to));
  if (state.bridges) state.bridges=state.bridges.filter(b=>!gone.has(b.before));
  for (const box of state.boxes) if (box.memories) box.memories=box.memories.filter(m=>!gone.has(m.box));
}
