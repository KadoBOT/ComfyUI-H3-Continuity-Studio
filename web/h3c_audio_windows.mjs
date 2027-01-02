// Mirrors audio_windows.py; source ownership never depends on current box order.
import { CACHED_REF_COPY } from './h3c_copy.mjs?v=57ebc74834cd';
export const AUDIO_WINDOWS_FEATURE = 'box-audio-windows-1';
// A clip with "through_bridges" keeps running while an inserted bridge plays, as audio_windows.THROUGH names it.
export const THROUGH_BRIDGES_FEATURE = 'audio-through-bridges-1';
const keys = ['start', 'source_start', 'duration'];
const placement = clip => Object.fromEntries(keys.map(key => [key, clip[key]]));
const stable = value => JSON.stringify(value, (_, item) => item && typeof item === 'object' && !Array.isArray(item)
  ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => a.localeCompare(b))) : item);

export function validateWindows(clip, boxes, origin) {
  if (!Object.hasOwn(clip, 'box_windows')) return;
  const saved = clip.box_windows;
  if (!saved || typeof saved !== 'object' || saved.version !== 1) throw Error('Unsupported audio windows version.');
  if (stable(saved.source) !== stable(origin) || stable(saved.placement) !== stable(placement(clip))) {
    throw Error('Unlock audio windows before changing the source or placement.');
  }
  if (!saved.by_box || typeof saved.by_box !== 'object' || Array.isArray(saved.by_box)) throw Error('Audio windows need a clip mapping.');
  const ids = new Set(boxes.map(box => box.id));
  for (const [id, window] of Object.entries(saved.by_box)) {
    if (!ids.has(id) || !window || typeof window !== 'object') throw Error('Audio window refers to an unknown clip.');
    for (const key of ['offset', 'source_start', 'duration']) {
      if (typeof window[key] !== 'number' || !Number.isFinite(window[key]) || window[key] < 0 || (key === 'duration' && window[key] === 0)) {
        throw Error('Audio windows need finite nonnegative times and positive durations.');
      }
    }
    if (window.source_start < clip.source_start - 1e-9 || window.source_start + window.duration > clip.source_start + clip.duration + 1e-9) {
      throw Error('Audio window is outside its captured source selection.');
    }
  }
}

export function captureWindows(clip, boxes, origin) {
  const bindings = [];
  for (const box of boxes) {
    const first = Math.max(box.start, clip.start), last = Math.min(box.start + box.duration, clip.start + clip.duration);
    if (last > first) bindings.push([box.id,{offset:first-box.start, source_start:clip.source_start+first-clip.start, duration:last-first}]);
  }
  return {version:1, source:structuredClone(origin), placement:placement(clip), by_box:Object.fromEntries(bindings)};
}

// What each of `boxes` ({id, start, duration[, inserted]}) hears of `clip`, as audio_windows.resolve has it. A clip
// that plays through bridges runs on while an inserted bridge plays, so a box hears it later by the bridge time
// `inserted` since the clip began; such a clip has a window per box even when it is not locked to its boxes.
export function resolveWindows(clip, boxes) {
  const through = clip.through_bridges === true && boxes.some(box => box.inserted);
  if (!Object.hasOwn(clip, 'box_windows') && !through) return [{box:null, offset:0, ...placement(clip)}];
  return boxWindows(clip, boxes);
}

// The same with a window per box for every clip: one not locked to its boxes is cut where the boxes meet.
export function boxWindows(clip, boxes) {
  const locked = Object.hasOwn(clip, 'box_windows');
  const byBox = locked ? clip.box_windows?.by_box : captureWindows(clip, boxes, null).by_box;
  if (!byBox || typeof byBox !== 'object' || Array.isArray(byBox)) return [];
  const result = [];
  for (let i = 0; i < boxes.length; i++) {
    const box = boxes[i];
    const window = Object.hasOwn(byBox, box.id) ? byBox[box.id] : null;
    if (!window) continue;
    const boxDur = locked && typeof box.base_duration === 'number' ? box.base_duration : box.duration;
    const duration = Math.min(window.duration, boxDur - window.offset);
    if (duration > 0) result.push({box: box.id, ...window, start: box.start + window.offset, duration});
  }
  if (clip.through_bridges === true && result.length) {
    const inserted = new Map();
    for (let i = 0; i < boxes.length; i++) inserted.set(boxes[i].id, boxes[i].inserted ?? 0);
    let first = result[0];
    for (let i = 1; i < result.length; i++) {
      if (result[i].start < first.start) first = result[i];
    }
    const began = inserted.get(first.box);
    for (let i = 0; i < result.length; i++) result[i].source_start += inserted.get(result[i].box) - began;
  }
  return result;
}

export function pruneWindows(state) {
  const ids = new Set(state.boxes.map(box => box.id));
  for (const clip of state.audio_clips ?? []) if (clip?.box_windows?.by_box && typeof clip.box_windows.by_box === 'object') {
    clip.box_windows.by_box = Object.fromEntries(Object.entries(clip.box_windows.by_box).filter(([id]) => ids.has(id)));
  }
}

export function splitWindows(state, oldId, leftId, rightId, cutSeconds, { preserveOffset = false } = {}) {
  for (const clip of state.audio_clips ?? []) {
    const map = clip.box_windows?.by_box;
    if (!map || !Object.hasOwn(map, oldId)) continue;
    const window = map[oldId], trim = Math.max(0, cutSeconds - window.offset);
    const left = Math.min(window.duration, trim), right = window.duration - trim;
    const rightOffset = preserveOffset ? Math.max(window.offset, cutSeconds) : Math.max(0, window.offset - cutSeconds);
    delete map[oldId];
    clip.box_windows.by_box = {...map,
      ...(leftId && left > 0 ? {[leftId]:{...window, duration:left}} : {}),
      ...(rightId && right > 0 ? {[rightId]:{offset:rightOffset, source_start:window.source_start+trim, duration:right}} : {})};
  }
}

export function unlockWindows(clip) {
  if (!clip.box_windows) return;
  Object.assign(clip, clip.box_windows.placement);
  delete clip.box_windows;
}

export function coalesceWindows(windows) {
  const result = [];
  for (const window of [...windows].sort((a,b)=>a.start-b.start)) {
    const last = result.at(-1);
    if (last) {
      const lastSpeed = last.speed ?? 1.0;
      const curSpeed = window.speed ?? 1.0;
      const lastSrcDur = last.source_duration ?? last.duration;
      if (last.slot === window.slot
          && !last.reverse && !window.reverse
          && Math.abs(lastSpeed - curSpeed) < 1e-9
          && Math.abs(last.start + last.duration - window.start) < 1e-9
          && Math.abs(last.source_start + lastSrcDur - window.source_start) < 1e-9) {
        last.duration += window.duration;
        if (Object.hasOwn(last, 'source_duration') || Object.hasOwn(window, 'source_duration')) {
          last.source_duration = lastSrcDur + (window.source_duration ?? window.duration);
        }
        continue;
      }
    }
    result.push({...window});
  }
  return result;
}

function coverVisibleFrames(cover, speed) {
  if (typeof cover.visible_frames === 'number' && Number.isFinite(cover.visible_frames) && cover.visible_frames >= 0) {
    return cover.visible_frames;
  }
  if (typeof cover.source_start === 'number' && Number.isFinite(cover.source_start)
      && typeof cover.source_end === 'number' && Number.isFinite(cover.source_end)) {
    const trimmed = Math.max(0, cover.source_end - cover.source_start);
    if (trimmed <= 0) return 0;
    return speed === 1 ? trimmed : Math.max(1, Math.floor(trimmed / speed + 0.5));
  }
  return cover.first + cover.frames;
}

export function indexAudioParts(parts) {
  const n = parts.length;
  const byBox = new Map();
  const empty = [];
  const movie = new Float64Array(n + 1);
  const output = new Float64Array(n + 1);
  let movieFrames = 0;
  let outputFrames = 0;
  let outputSec = 0;
  let order = 0;
  let monotonic = true;

  for (let i = 0; i < n; i++) {
    const part = parts[i];
    const frames = part.frames;
    if (!(frames >= 0)) monotonic = false;
    const coverage = part.coverage;
    let cursor = 0;
    for (let j = 0; j < coverage.length; j++) {
      const cover = coverage[j];
      let list = byBox.get(cover.box);
      if (!list) {
        list = [];
        byBox.set(cover.box, list);
      }
      list.push({ output: outputSec, cursor, cover, order: order++ });
      cursor += cover.frames;
    }
    if (!coverage.length && frames && part.inserted !== false) empty.push([outputSec, frames / 24]);
    outputSec += frames / 24;
    if (!(part.inserted ?? !coverage.length)) movieFrames += frames;
    outputFrames += frames;
    movie[i + 1] = movieFrames;
    output[i + 1] = outputFrames;
  }

  return { parts, byBox, empty, movie, output, monotonic };
}

function appendCoverWindows(result, output, cursor, cover, boxWindowsList, isLocked) {
  const speed = typeof cover.speed === 'number' && Number.isFinite(cover.speed) && cover.speed > 0 ? cover.speed : 1.0;
  const reverse = cover.reverse === true;
  const first = cover.first / 24, last = (cover.first + cover.frames) / 24;
  if (isLocked && (reverse || speed !== 1.0)) {
    const hasSrcS = typeof cover.source_start === 'number' && Number.isFinite(cover.source_start);
    const hasSrcE = typeof cover.source_end === 'number' && Number.isFinite(cover.source_end);
    const srcStartSec = hasSrcS ? cover.source_start / 24 : 0.0;
    const srcEndSec = hasSrcE ? cover.source_end / 24 : srcStartSec + (coverVisibleFrames(cover, speed) / 24) * speed;
    const baseFirst = reverse
      ? Math.max(srcStartSec, srcEndSec - last * speed)
      : Math.min(srcEndSec, srcStartSec + first * speed);
    const baseLast = reverse
      ? Math.max(srcStartSec, srcEndSec - first * speed)
      : Math.min(srcEndSec, srcStartSec + last * speed);
    for (let i = 0; i < boxWindowsList.length; i++) {
      const window = boxWindowsList[i];
      const left = Math.max(baseFirst, window.offset), right = Math.min(baseLast, window.offset + window.duration);
      if (right > left) {
        const srcDur = right - left;
        const outDur = srcDur / speed;
        const outStart = output + cursor / 24 + (reverse ? (baseLast - right) : (left - baseFirst)) / speed;
        const entry = {
          box: window.box,
          offset: left,
          start: outStart,
          source_start: window.source_start + left - window.offset,
          duration: outDur,
        };
        if (speed !== 1.0) {
          entry.source_duration = srcDur;
          entry.speed = speed;
        }
        if (reverse) {
          entry.reverse = true;
        }
        result.push(entry);
      }
    }
  } else {
    for (let i = 0; i < boxWindowsList.length; i++) {
      const window = boxWindowsList[i];
      const left = Math.max(first, window.offset), right = Math.min(last, window.offset + window.duration);
      if (right > left) result.push({box: window.box, offset: left, start: output + cursor / 24 + left - first, source_start: window.source_start + left - window.offset, duration: right - left});
    }
  }
}

// Where `clip` plays in the full video, whose `parts` ({frames, coverage[, inserted]}) are its boxes and inserted
// bridges in order, as audio_windows.on_output places it. A part with no coverage is an inserted bridge, unless
// `inserted` says it is Timeline time with no picture. A clip plays over the Timeline time it lies over: it stops
// where an inserted bridge plays and goes on after it from where it stopped, and it is cut at the last frame. A clip
// that plays through bridges plays on over a part with no coverage it plays on both sides of, with the source that
// leads into what it plays next.
export function outputWindows(clip, windows, parts, partsIndex = null) {
  const hasIndex = Boolean(partsIndex && partsIndex.byBox && partsIndex.movie && partsIndex.output);
  if (!Object.hasOwn(clip,'box_windows') && !Object.hasOwn(clip,'windows') && windows.every(window=>window.box===null)) {
    // `movie` counts the Timeline's frames, `output` the bridges' as well. `began` is where in the clip the window
    // still playing started, null once a bridge has stopped it.
    if (hasIndex && partsIndex.monotonic) {
      const movieArr = partsIndex.movie;
      const outputArr = partsIndex.output;
      const n = movieArr.length - 1;
      if (n <= 0 || !(clip.duration > 0) || movieArr[n] / 24 - clip.start <= 0) return [];
      let lo = 0, hi = n;
      while (lo < hi) {
        const mid = (lo + hi) >>> 1;
        if (movieArr[mid + 1] / 24 - clip.start <= 0) lo = mid + 1;
        else hi = mid;
      }
      const result = [];
      let began = null;
      for (let i = lo; i < n; i++) {
        const m0 = movieArr[i], m1 = movieArr[i + 1];
        if (m1 > m0) {
          const begin = Math.max(0, m0 / 24 - clip.start);
          if (begin >= clip.duration) break;
          const stop = Math.min(clip.duration, m1 / 24 - clip.start);
          if (stop > begin && began === null) {
            began = begin;
            const out0 = outputArr[i];
            result.push({box:null,offset:0,start:begin?out0/24:clip.start+(out0-m0)/24,source_start:clip.source_start+begin,duration:stop-begin});
          } else if (stop > begin) {
            result[result.length - 1].duration = stop - began;
          }
        } else if (outputArr[i + 1] > outputArr[i]) {
          began = null;
        }
      }
      return result;
    }
    const result=[];let movie=0,output=0,began=null;
    for(const part of parts) {
      const frames=part.frames;
      if(!(part.inserted??!part.coverage.length)) {
        const begin=Math.max(0,movie/24-clip.start),stop=Math.min(clip.duration,(movie+frames)/24-clip.start);
        if(stop>begin && began===null) {
          began=begin;
          result.push({box:null,offset:0,start:begin?output/24:clip.start+(output-movie)/24,source_start:clip.source_start+begin,duration:stop-begin});
        } else if(stop>begin) result.at(-1).duration=stop-began;
        movie+=frames;
      } else if(frames) began=null;
      output+=frames;
    }
    return result;
  }
  const windowsByBox = new Map();
  for (let i = 0; i < windows.length; i++) {
    const window = windows[i];
    let list = windowsByBox.get(window.box);
    if (!list) {
      list = [];
      windowsByBox.set(window.box, list);
    }
    list.push(window);
  }
  const isLocked = Object.hasOwn(clip, 'box_windows')
    || clip.box_locked === true
    || (Object.hasOwn(clip, 'windows') && clip.through_bridges !== true);
  const result = [];
  let empty;
  if (hasIndex) {
    empty = partsIndex.empty;
    const byBox = partsIndex.byBox;
    if (windowsByBox.size === 1) {
      for (const [boxId, boxWindowsList] of windowsByBox) {
        const recs = byBox.get(boxId);
        if (recs) {
          for (let i = 0; i < recs.length; i++) {
            const rec = recs[i];
            appendCoverWindows(result, rec.output, rec.cursor, rec.cover, boxWindowsList, isLocked);
          }
        }
      }
    } else if (windowsByBox.size > 1) {
      const matched = [];
      let inOrder = true;
      let prevOrder = -1;
      for (const [boxId, boxWindowsList] of windowsByBox) {
        const recs = byBox.get(boxId);
        if (!recs) continue;
        for (let i = 0; i < recs.length; i++) {
          const rec = recs[i];
          if (rec.order < prevOrder) inOrder = false;
          prevOrder = rec.order;
          matched.push(rec, boxWindowsList);
        }
      }
      if (!inOrder) {
        const pairs = new Array(matched.length >> 1);
        for (let i = 0, p = 0; i < matched.length; i += 2, p++) {
          pairs[p] = { rec: matched[i], list: matched[i + 1] };
        }
        pairs.sort((a, b) => a.rec.order - b.rec.order);
        for (let i = 0; i < pairs.length; i++) {
          const { rec, list } = pairs[i];
          appendCoverWindows(result, rec.output, rec.cursor, rec.cover, list, isLocked);
        }
      } else {
        for (let i = 0; i < matched.length; i += 2) {
          const rec = matched[i];
          appendCoverWindows(result, rec.output, rec.cursor, rec.cover, matched[i + 1], isLocked);
        }
      }
    }
  } else {
    empty = [];
    let output = 0;
    for (const part of parts) {
      let cursor = 0;
      for (const cover of part.coverage) {
        const boxWindowsList = windowsByBox.get(cover.box);
        if (boxWindowsList) appendCoverWindows(result, output, cursor, cover, boxWindowsList, isLocked);
        cursor += cover.frames;
      }
      if (!part.coverage.length && part.frames && part.inserted !== false) empty.push([output, part.frames / 24]);
      output += part.frames / 24;
    }
  }
  if (clip.through_bridges === true) {
    if (empty.length && result.length) {
      let startSorted = true, endSorted = true;
      for (let i = 1; i < result.length; i++) {
        if (result[i].start < result[i - 1].start) startSorted = false;
        if (result[i].start + result[i].duration < result[i - 1].start + result[i - 1].duration) endSorted = false;
      }
      const byStart = startSorted
        ? null
        : result.map((w, idx) => ({w, idx})).sort((a, b) => a.w.start - b.w.start || a.idx - b.idx);
      const byEnd = endSorted
        ? null
        : result.map(w => w.start + w.duration).sort((a, b) => a - b);
      const len = result.length;
      const minEnd = endSorted ? result[0].start + result[0].duration : byEnd[0];
      const maxEnd = endSorted ? result[len - 1].start + result[len - 1].duration : byEnd[len - 1];
      let startPtr = 0, endPtr = 0;
      let eStart = 0;
      const emptyMonotonic = !hasIndex || partsIndex.monotonic;
      if (emptyMonotonic && empty.length > 8) {
        let lo = 0, hi = empty.length;
        const limit = minEnd - 2e-9;
        while (lo < hi) {
          const mid = (lo + hi) >>> 1;
          if (empty[mid][0] < limit) lo = mid + 1;
          else hi = mid;
        }
        eStart = lo;
      }
      const added = [];
      for (let e = eStart; e < empty.length; e++) {
        const [start, duration] = empty[e];
        if (emptyMonotonic && start > maxEnd + 2e-9) break;
        const targetAfter = start + duration;
        let after = null;
        if (startSorted) {
          while (startPtr < len && result[startPtr].start <= targetAfter - 2e-9) startPtr++;
          for (let k = startPtr; k < len && result[k].start < targetAfter + 2e-9; k++) {
            if (Math.abs(result[k].start - start - duration) < 1e-9) {
              after = result[k];
              break;
            }
          }
        } else {
          while (startPtr < len && byStart[startPtr].w.start <= targetAfter - 2e-9) startPtr++;
          let afterIdx = Infinity;
          for (let k = startPtr; k < len && byStart[k].w.start < targetAfter + 2e-9; k++) {
            const item = byStart[k];
            if (Math.abs(item.w.start - start - duration) < 1e-9 && item.idx < afterIdx) {
              after = item.w;
              afterIdx = item.idx;
            }
          }
        }
        if (!after) continue;
        let hasBefore = false;
        if (endSorted) {
          while (endPtr < len && result[endPtr].start + result[endPtr].duration <= start - 2e-9) endPtr++;
          for (let k = endPtr; k < len && result[k].start + result[k].duration < start + 2e-9; k++) {
            if (Math.abs(result[k].start + result[k].duration - start) < 1e-9) {
              hasBefore = true;
              break;
            }
          }
        } else {
          while (endPtr < len && byEnd[endPtr] <= start - 2e-9) endPtr++;
          for (let k = endPtr; k < len && byEnd[k] < start + 2e-9; k++) {
            if (Math.abs(byEnd[k] - start) < 1e-9) {
              hasBefore = true;
              break;
            }
          }
        }
        if (hasBefore) added.push({box: null, offset: 0, start, source_start: after.source_start - duration, duration});
      }
      if (added.length) result.push(...added);
    }
    result.sort((a, b) => a.start - b.start);
  }
  return result;
}

export function equivalentWindows(left,right) {
  left=coalesceWindows(left);right=coalesceWindows(right);
  return left.length===right.length && left.every((a,i)=>{
    const b = right[i];
    return keys.every(key=>Math.abs(a[key]-b[key])<1e-9)
      && Math.abs((a.speed ?? 1.0) - (b.speed ?? 1.0)) < 1e-9
      && Boolean(a.reverse) === Boolean(b.reverse)
      && Math.abs((a.source_duration ?? a.duration) - (b.source_duration ?? b.duration)) < 1e-9;
  });
}

function visibleBoxFrames(box) {
  if (!box) return 0;
  const isFreeze = Boolean(box.freeze && Number.isInteger(box.freeze.frames));
  const rendered = isFreeze ? box.freeze.frames : (Number(box.frames) || 0);
  const trimIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const trimOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
  const trimmed = Math.max(0, trimOut - trimIn);
  if (trimmed <= 0 || isFreeze) return trimmed;
  const spd = typeof box.speed === 'number' && Number.isFinite(box.speed) && box.speed >= 0.25 && box.speed <= 4.0
    ? box.speed
    : 1.0;
  return spd === 1.0 ? trimmed : Math.max(1, Math.floor(trimmed / spd + 0.5));
}

function isBridgeAdjacentDisabled(state, index, hasDisabled) {
  if (!hasDisabled) return false;
  const box = state.boxes[index];
  if (!box) return false;
  if (box.disabled === true) return true;
  if (Array.isArray(state.tracks)) {
    for (let i = 0; i < state.boxes.length; i++) {
      if (i === index) continue;
      const other = state.boxes[i];
      if (other?.track === box.track && other.start + visibleBoxFrames(other) === box.start) {
        return other.disabled === true;
      }
    }
    return false;
  }
  return index > 0 && state.boxes[index - 1]?.disabled === true;
}

export function timelineAudioParts(state) {
  const bridgeByBefore = new Map();
  for (const b of state.bridges ?? []) {
    if (b && b.mode !== 'replace' && b.mode !== 'edit' && b.bypass !== true && !bridgeByBefore.has(b.before)) {
      bridgeByBefore.set(b.before, b);
    }
  }
  const hasDisabled = state.boxes.some((b) => b?.disabled === true);
  const parts = [];
  for (let index = 0; index < state.boxes.length; index++) {
    const box = state.boxes[index];
    const bridge = index > 0 && box.cut && !isBridgeAdjacentDisabled(state, index, hasDisabled)
      ? (bridgeByBefore.get(box.id) ?? null)
      : null;
    const vis = visibleBoxFrames(box);
    const isFreeze = Boolean(box.freeze && Number.isInteger(box.freeze.frames));
    const rendered = isFreeze ? box.freeze.frames : (Number(box.frames) || 0);
    const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
    const spd = !isFreeze && typeof box.speed === 'number' && Number.isFinite(box.speed) && box.speed >= 0.25 && box.speed <= 4.0
      ? box.speed
      : 1.0;
    const rev = !isFreeze && box.reverse === true;
    if (bridge) parts.push({frames: bridge.frames, coverage: []});
    if (spd !== 1.0 || rev) {
      parts.push({frames: vis, coverage: [{box: box.id, first: 0, frames: vis, speed: spd, reverse: rev, source_start: tIn, source_end: tOut, visible_frames: vis}]});
    } else {
      parts.push({frames: vis, coverage: [{box: box.id, first: tIn, frames: vis}]});
    }
  }
  return parts;
}

export function sourceOrigin(state, clip) {
  let slot=clip.slot;const seen=new Set();
  while(state.reference_replacements?.[slot]) {
    if(seen.has(slot))throw Error('Audio replacement cycle.');seen.add(slot);
    const replacement=state.reference_replacements[slot];
    if(replacement.file)return {file:structuredClone(replacement.file)};
    slot=replacement.source;
  }
  const file=[...(state.audio_clips??[]),...(state.voice_clips??[])].find(c=>c.slot===slot)?.file;
  return file?{file:structuredClone(file)}:{source:slot};
}

export function audioSourceLocked(state, slot) {
  return (state.audio_clips??[]).some(clip=>{
    if(!clip.box_windows)return false;
    let name=clip.slot;const seen=new Set();
    while(!seen.has(name)) {
      if(name===slot)return true;seen.add(name);
      const source=state.reference_replacements?.[name]?.source;
      if(!source)return false;name=source;
    }
    return false;
  });
}

export function lockEligibility(state, clip) {
  if(!state.boxes.length)return {ok:false,conflicts:['Add clips before locking their audio ranges.']};
  const parts=timelineAudioParts(state);let start=0,inserted=0;
  const hasDisabled = state.boxes.some((b) => b?.disabled === true);
  const boxes=state.boxes.map((box,index)=>{
    if(index>0 && box.cut && !isBridgeAdjacentDisabled(state, index, hasDisabled))inserted+=(state.bridges??[]).find(b=>b.before===box.id && b.mode!=='replace' && b.mode!=='edit' && b.bypass!==true)?.frames??0;
    const vis=visibleBoxFrames(box);const span={id:box.id,start,duration:vis/24,...(inserted?{inserted:inserted/24}:{})};start+=span.duration;return span;
  });
  const candidate={...clip,box_windows:captureWindows(clip,boxes,sourceOrigin(state,clip))};
  const conflicts=[];
  let resolvedSlot=clip.slot,replacedByFile=false;const seen=new Set();
  while(state.reference_replacements?.[resolvedSlot] && !seen.has(resolvedSlot)) {
    seen.add(resolvedSlot);
    const replacement=state.reference_replacements[resolvedSlot];
    if(replacement.file){replacedByFile=true;break;}
    resolvedSlot=replacement.source;
  }
  if(!replacedByFile && (state.refmods??[]).some(ref=>ref.slot===resolvedSlot && (ref.strength??1)>0)) {
    conflicts.push(CACHED_REF_COPY.lockedAudioAliasConflict);
  }
  if(clip.in_full_video && !equivalentWindows(outputWindows(clip,resolveWindows(clip,boxes),parts),outputWindows(candidate,resolveWindows(candidate,boxes),parts))) {
    for(let index=1;index<state.boxes.length;index++)if(!isBridgeAdjacentDisabled(state, index, hasDisabled) && (state.bridges??[]).some(b=>b.before===state.boxes[index].id && b.mode!=='replace' && b.mode!=='edit' && b.bypass!==true)) {
      conflicts.push(`Resolve the inserted bridge before clip ${index+1} before locking: locking would change this soundtrack's playback.`);
    }
  }
  return {ok:!conflicts.length,conflicts};
}
