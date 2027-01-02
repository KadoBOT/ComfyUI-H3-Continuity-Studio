// Zero-GPU AI Rough-Cut Pacing Analyzer, Dead-Air / Frozen-Seam Trim Advisor & 1-Click Undoable Tighten Engine.
// Pure rules aligned 1:1 with `h3_continuity/pacing_rough_cut.py`; zero top-level DOM side effects.
import { ensureThemeStyle } from './h3c_theme.mjs?v=51de5e61ad5a';
import { createModalFocusManager } from './h3c_focus_trap.mjs?v=b350e23a78be';
import * as model from './h3c_timeline_model.mjs?v=95f0aca13ff0';
import * as tracks from './h3c_tracks.mjs?v=9ff01949afc2';
import { icon } from './h3c_icons.mjs?v=16b364896c84';
import { commitWithUndoToast } from './h3c_history.mjs?v=1a2630e754ae';

export const STYLE_ID = 'h3c-rough-cut-advisor-style';
export const DEFAULT_FPS = 24;
export const H3_CARRY_GRID = 17;
export const H3_FRESH_OFFSET = 5;
export const MIN_CLIP_SPEED = 0.25;
export const MAX_CLIP_SPEED = 4.0;
export const DEFAULT_CLIP_SPEED = 1.0;
export const DEFAULT_CONTEXT_FRAMES = 22;
export const DEFAULT_SPEECH_PAD_FRAMES = 4;
export const DEFAULT_MIN_VISIBLE_FRAMES = 17;
export const DEFAULT_MIN_TRIM_FRAMES = 3;
export const DEFAULT_OUTLIER_RATIO_THRESHOLD = 2.2;
export const DEFAULT_SEAM_FREEZE_FRAMES = 4;
export const HOLD_HEAD_SETTLE_FRAMES = 2;
export const HOLD_TAIL_SETTLE_FRAMES = 3;
export const PRE_SPEECH_DEAD_AIR_MIN_FRAMES = 10;
export const POST_SPEECH_DEAD_AIR_MIN_FRAMES = 12;
export const SPEED_RATIO_LOW = 0.5;
export const SPEED_RATIO_HIGH = 2.0;

const EPSILON = 1e-6;
const SVG_NS = 'http://www.w3.org/2000/svg';
const PROMPT_CLOCK_RE = /From\s+(\d{2}):(\d{2})\.(\d{3})\s+to\s+(\d{2}):(\d{2})\.(\d{3}):/g;
const BRIDGE_MODES = new Set(['insert', 'flf2va', 'edit', 'replace']);

const REASON_LABELS = {
  seam_freeze: 'Seam freeze',
  sluggish_cut_entry: 'Sluggish cut entry',
  opening_hold: 'Opening hold',
  opening_dead_start: 'Dead start',
  pre_speech_dead_air: 'Pre-speech dead air',
  trailing_hold: 'Trailing hold',
  post_dialogue_dead_air: 'Post-dialogue dead air',
  pacing_outlier: 'Dragging outlier',
};

let dialogSeq = 0;

function halfUpRound(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return 0;
  return num >= 0 ? Math.floor(num + 0.5) : -Math.floor(-num + 0.5);
}

function roundDec(value, digits = 3) {
  const scale = 10 ** digits;
  return halfUpRound(Number(value) * scale) / scale;
}

function isRecord(value) {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function isInt(value) {
  return Number.isInteger(value);
}

function isNum(value) {
  return typeof value === 'number' && Number.isFinite(value);
}

function playedFramesPure(frames, exact, fresh) {
  const num = isNum(frames) ? frames : (Number.isFinite(Number(frames)) ? Number(frames) : 0);
  if (exact) return Math.max(1, halfUpRound(num));
  const offset = fresh ? H3_FRESH_OFFSET : 0;
  const steps = Math.max(1, halfUpRound((num - offset) / H3_CARRY_GRID));
  return H3_CARRY_GRID * steps + offset;
}

function renderedFramesOfBox(box, fresh) {
  const freeze = box?.freeze;
  if (isRecord(freeze) && isInt(freeze.frames) && freeze.frames > 0) return freeze.frames;
  const raw = box?.frames;
  if (raw === null || raw === undefined || typeof raw === 'boolean' || !Number.isFinite(Number(raw))) return 0;
  const exact = Boolean(box.exact) || box.imported === true;
  return playedFramesPure(Number(raw), exact, fresh);
}

function clipSpeedOf(box) {
  if (isRecord(box?.freeze)) return DEFAULT_CLIP_SPEED;
  const raw = box?.speed;
  if (!isNum(raw) || raw < MIN_CLIP_SPEED || raw > MAX_CLIP_SPEED) return DEFAULT_CLIP_SPEED;
  return raw;
}

function clipReverseOf(box) {
  if (isRecord(box?.freeze)) return false;
  return box?.reverse === true;
}

function clipDisabledOf(box) {
  return box?.disabled === true;
}

function retimedFramesPure(trimmedFrames, speed = DEFAULT_CLIP_SPEED) {
  if (trimmedFrames <= 0) return 0;
  const rate = Number(speed);
  if (rate === DEFAULT_CLIP_SPEED) return Math.trunc(trimmedFrames);
  return Math.max(1, Math.floor(trimmedFrames / rate + 0.5));
}

function visForTrimmed(trimmedFrames, speed, isFreeze) {
  if (trimmedFrames <= 0) return 0;
  if (isFreeze) return Math.trunc(trimmedFrames);
  return retimedFramesPure(trimmedFrames, speed);
}

function minSourceFramesForVisible(targetVis, maxTrimmed, speed, isFreeze) {
  if (targetVis <= 0 || maxTrimmed <= 0) return 0;
  if (isFreeze || speed === DEFAULT_CLIP_SPEED) return Math.min(maxTrimmed, Math.trunc(targetVis));
  let guess = Math.max(1, Math.min(maxTrimmed, Math.ceil((targetVis - 0.5) * speed)));
  while (guess > 1 && retimedFramesPure(guess - 1, speed) >= targetVis) guess -= 1;
  while (guess < maxTrimmed && retimedFramesPure(guess, speed) < targetVis) guess += 1;
  return guess;
}

function boxTrimBounds(box, rendered) {
  if (rendered <= 0) return [0, 0, 0];
  let tIn = isInt(box?.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  tIn = Math.max(0, Math.min(tIn, rendered - 1));
  let tOut = isInt(box?.trim_out) && box.trim_out > 0 ? Math.min(rendered, box.trim_out) : rendered;
  tOut = Math.max(tIn + 1, tOut);
  const trimmed = Math.max(0, tOut - tIn);
  const isFreeze = isRecord(box?.freeze);
  const vis = visForTrimmed(trimmed, clipSpeedOf(box), isFreeze);
  return [tIn, tOut, vis];
}

function normalizeTimelineObject(stateOrJson) {
  if (typeof stateOrJson === 'string') {
    try {
      const parsed = JSON.parse(stateOrJson || '{}');
      return isRecord(parsed) ? parsed : {};
    } catch {
      return {};
    }
  }
  return isRecord(stateOrJson) ? stateOrJson : {};
}

function bridgeModeOf(bridge) {
  if (BRIDGE_MODES.has(bridge?.mode)) return bridge.mode;
  if (bridge && ('options' in bridge || 'region' in bridge)) return 'replace';
  return 'insert';
}

function isZeroTimeBridge(bridge) {
  const m = bridgeModeOf(bridge);
  return m === 'edit' || m === 'replace';
}

function computeClipTopology(state) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes.filter(isRecord) : [];
  const n = boxes.length;
  const isTracks = Array.isArray(state?.tracks);

  const prevAdj = new Array(n).fill(null);
  const nextAdj = new Array(n).fill(null);
  const freshFlags = new Array(n).fill(false);
  const disabledFlags = boxes.map((b) => clipDisabledOf(b));
  const speedList = boxes.map((b) => clipSpeedOf(b));
  const reverseList = boxes.map((b) => clipReverseOf(b));
  const renderedList = new Array(n).fill(0);
  const trimInList = new Array(n).fill(0);
  const trimOutList = new Array(n).fill(0);
  const visibleList = new Array(n).fill(0);
  const structEnds = new Array(n).fill(0);
  const placements = new Array(n);
  const indexById = new Map();

  for (let i = 0; i < n; i += 1) {
    const boxId = String(boxes[i].id || `box_${i + 1}`);
    indexById.set(boxId, i);
    placements[i] = { id: boxId, track: boxes[i].track || 'legacy', start: 0, end: 0 };
  }

  if (!isTracks) {
    let cursor = 0;
    for (let i = 0; i < n; i += 1) {
      const box = boxes[i];
      prevAdj[i] = i > 0 ? i - 1 : null;
      nextAdj[i] = i + 1 < n ? i + 1 : null;
      const fresh = Boolean(box.cut) || i === 0;
      freshFlags[i] = fresh;
      const rendered = renderedFramesOfBox(box, fresh);
      const [tIn, tOut, rawVis] = boxTrimBounds(box, rendered);
      const vis = disabledFlags[i] ? 0 : rawVis;
      renderedList[i] = rendered;
      trimInList[i] = tIn;
      trimOutList[i] = tOut;
      visibleList[i] = vis;
      const start = cursor;
      const end = start + vis;
      cursor = start + rawVis;
      placements[i] = {
        id: String(box.id || `box_${i + 1}`),
        track: box.track || 'legacy',
        start,
        end,
      };
    }
  } else {
    const byTrack = new Map();
    for (let i = 0; i < n; i += 1) {
      const key = String(boxes[i].track || 'legacy');
      if (!byTrack.has(key)) byTrack.set(key, []);
      byTrack.get(key).push(i);
    }
    for (const group of byTrack.values()) {
      group.sort((a, b) => {
        const sa = isNum(boxes[a].start) ? Math.trunc(boxes[a].start) : 0;
        const sb = isNum(boxes[b].start) ? Math.trunc(boxes[b].start) : 0;
        return (sa - sb) || (a - b);
      });
      for (let pos = 0; pos < group.length; pos += 1) {
        const i = group[pos];
        const box = boxes[i];
        const start = isNum(box.start) ? Math.trunc(box.start) : 0;
        const before = pos > 0 ? group[pos - 1] : null;
        const adjBefore = before !== null && structEnds[before] === start ? before : null;
        prevAdj[i] = adjBefore;
        if (adjBefore !== null) nextAdj[adjBefore] = i;
        const fresh = Boolean(box.cut) || adjBefore === null;
        freshFlags[i] = fresh;
        const rendered = renderedFramesOfBox(box, fresh);
        const [tIn, tOut, rawVis] = boxTrimBounds(box, rendered);
        const vis = disabledFlags[i] ? 0 : rawVis;
        structEnds[i] = start + rawVis;
        renderedList[i] = rendered;
        trimInList[i] = tIn;
        trimOutList[i] = tOut;
        visibleList[i] = vis;
        placements[i] = {
          id: String(box.id || `box_${i + 1}`),
          track: box.track || 'legacy',
          start,
          end: start + vis,
        };
      }
    }
  }

  const keptBridges = [];
  const bridgeByBefore = new Map();
  if (Array.isArray(state?.bridges)) {
    for (const item of state.bridges) {
      if (!isRecord(item)) continue;
      const beforeId = item.before;
      if (typeof beforeId !== 'string' || !beforeId || bridgeByBefore.has(beforeId)) continue;
      const bi = indexById.get(beforeId);
      if (bi === undefined || !boxes[bi].cut || prevAdj[bi] === null) continue;
      if (disabledFlags[bi] || disabledFlags[prevAdj[bi]]) continue;
      bridgeByBefore.set(beforeId, item);
      keptBridges.push(item);
    }
  }

  const inserting = [];
  for (const br of keptBridges) {
    if (isZeroTimeBridge(br) || br.bypass === true) continue;
    const brFrames = isNum(br.frames) ? Math.trunc(br.frames) : 0;
    if (brFrames <= 0) continue;
    const bi = indexById.get(String(br.before));
    const at = placements[bi].start;
    inserting.push({ bridge: br, boxIndex: bi, at, frames: brFrames });
  }
  inserting.sort((a, b) => (a.at - b.at) || (a.boxIndex - b.boxIndex));

  const shiftForClip = (baseStart, frames, clipIndex) => {
    let total = 0;
    for (const item of inserting) {
      if (item.at < baseStart || (item.at === baseStart && (frames > 0 || clipIndex >= item.boxIndex))) {
        total += item.frames;
      }
    }
    return total;
  };

  const movieStarts = new Array(n).fill(0);
  const movieEnds = new Array(n).fill(0);
  let baseMax = 0;
  for (let i = 0; i < n; i += 1) {
    if (disabledFlags[i]) continue;
    const baseStart = placements[i].start;
    const vis = visibleList[i];
    if (baseStart + vis > baseMax) baseMax = baseStart + vis;
    const mStart = baseStart + shiftForClip(baseStart, vis, i);
    movieStarts[i] = mStart;
    movieEnds[i] = mStart + vis;
  }

  const insertedTotal = inserting.reduce((acc, it) => acc + it.frames, 0);
  const activeMovieEnds = [];
  for (let i = 0; i < n; i += 1) if (!disabledFlags[i]) activeMovieEnds.push(movieEnds[i]);
  const totalFrames = activeMovieEnds.length ? Math.max(baseMax + insertedTotal, ...activeMovieEnds, 0) : 0;

  let lastClipIdx = null;
  if (n > 0) {
    if (!isTracks) {
      lastClipIdx = n - 1;
    } else {
      let maxEnd = -Infinity;
      for (let i = 0; i < n; i += 1) if (structEnds[i] > maxEnd) maxEnd = structEnds[i];
      const trackPrio = new Map(
        (state.tracks ?? []).filter(isRecord).map((t, idx) => [String(t.id), idx]),
      );
      const atEnd = [];
      for (let i = 0; i < n; i += 1) {
        if (
          structEnds[i] === maxEnd
          && !(nextAdj[i] !== null && !freshFlags[nextAdj[i]])
        ) {
          atEnd.push(i);
        }
      }
      if (atEnd.length) {
        lastClipIdx = atEnd.reduce((best, idx) => {
          const bp = trackPrio.get(String(placements[best].track)) ?? -1;
          const ip = trackPrio.get(String(placements[idx].track)) ?? -1;
          return (ip > bp || (ip === bp && idx > best)) ? idx : best;
        }, atEnd[0]);
      }
    }
  }

  return {
    boxes,
    isTracks,
    prevAdj,
    nextAdj,
    fresh: freshFlags,
    disabled: disabledFlags,
    speed: speedList,
    reverse: reverseList,
    rendered: renderedList,
    trimIn: trimInList,
    trimOut: trimOutList,
    visible: visibleList,
    placements,
    indexById,
    bridgeByBefore,
    inserting,
    insertedTotal,
    movieStarts,
    movieEnds,
    totalFrames,
    lastClipIdx,
  };
}

function resolveStatusMaps(boxes, status, statusOf = null) {
  const boxStatusById = new Map();
  const bridgeStatusByBefore = new Map();

  if (isRecord(status)) {
    const rawBoxes = status.boxes;
    if (Array.isArray(rawBoxes)) {
      for (const item of rawBoxes) {
        if (isRecord(item) && typeof item.id === 'string' && item.id) {
          boxStatusById.set(item.id, item);
        }
      }
      for (let idx = 0; idx < boxes.length; idx += 1) {
        const boxId = String(boxes[idx].id || `box_${idx + 1}`);
        if (!boxStatusById.has(boxId) && idx < rawBoxes.length && isRecord(rawBoxes[idx])) {
          const cand = rawBoxes[idx];
          if (!cand.id || cand.id === boxId) boxStatusById.set(boxId, cand);
        }
      }
    } else if (isRecord(rawBoxes)) {
      for (const [key, item] of Object.entries(rawBoxes)) {
        if (isRecord(item)) boxStatusById.set(String(key), item);
      }
      for (let idx = 0; idx < boxes.length; idx += 1) {
        const boxId = String(boxes[idx].id || `box_${idx + 1}`);
        if (!boxStatusById.has(boxId) && isRecord(rawBoxes[String(idx)])) {
          boxStatusById.set(boxId, rawBoxes[String(idx)]);
        }
      }
    }

    const rawBridges = status.bridges;
    if (Array.isArray(rawBridges)) {
      for (const item of rawBridges) {
        if (isRecord(item)) {
          const key = item.box || item.before || item.id;
          if (typeof key === 'string' && key) bridgeStatusByBefore.set(key, item);
        }
      }
    } else if (isRecord(rawBridges)) {
      for (const [key, item] of Object.entries(rawBridges)) {
        if (isRecord(item)) bridgeStatusByBefore.set(String(key), item);
      }
    }
  }

  if (typeof statusOf === 'function') {
    for (let idx = 0; idx < boxes.length; idx += 1) {
      const boxId = String(boxes[idx].id || `box_${idx + 1}`);
      if (!boxStatusById.has(boxId)) {
        const found = statusOf(boxes[idx], idx);
        if (isRecord(found)) boxStatusById.set(boxId, found);
      }
    }
  }

  return { boxStatusById, bridgeStatusByBefore };
}

function projectItemsWithClock(items, clockHolder, audioBySlot, disabledRefs, topo, fps) {
  const spans = [];
  const syncAudio = clockHolder?.sync_audio === true;
  const slot = typeof clockHolder?.audio_slot === 'string' ? clockHolder.audio_slot : '';
  let audioClip = null;
  if (syncAudio && slot) {
    if (disabledRefs.has(slot)) return spans;
    audioClip = audioBySlot.get(slot) ?? null;
  }

  const addProjected = (rawItems, movAnchor, srcStart, dur, reverse = false) => {
    const srcLo = srcStart;
    const srcHi = dur !== null && dur > 0 ? srcStart + dur : Infinity;
    for (const entry of rawItems) {
      if (!isRecord(entry)) continue;
      const text = String(entry.text ?? entry.word ?? '').trim();
      const rawS = entry.start;
      const rawE = entry.end;
      if (!text || !isNum(rawS) || !isNum(rawE)) continue;
      const s = Math.max(rawS, srcLo);
      const e = Math.min(rawE, srcHi);
      if (e - s <= EPSILON) continue;
      const mS = reverse ? movAnchor - (e - srcStart) : movAnchor + (s - srcStart);
      const mE = reverse ? movAnchor - (s - srcStart) : movAnchor + (e - srcStart);
      if (mE <= EPSILON) continue;
      spans.push({ start: Math.max(0, mS), end: mE, text });
    }
  };

  if (audioClip && isRecord(audioClip.box_windows)) {
    const bwRaw = audioClip.box_windows;
    const bwMap = isRecord(bwRaw.by_box) ? bwRaw.by_box : bwRaw;
    for (let bi = 0; bi < topo.boxes.length; bi += 1) {
      if (topo.disabled[bi]) continue;
      const boxId = String(topo.boxes[bi].id || '');
      const win = bwMap[boxId];
      if (!isRecord(win)) continue;
      const spd = topo.speed[bi];
      const rev = topo.reverse[bi];
      const isRetimed = spd !== DEFAULT_CLIP_SPEED || rev;
      const wOff = isNum(win.offset) ? win.offset : 0;
      const wSrc = isNum(win.source_start) ? win.source_start : 0;
      const plStartSec = topo.placements[bi].start / fps;
      if (isRetimed) {
        const visSec = topo.visible[bi] / fps;
        const wDur = isNum(win.duration) ? win.duration : Math.max(0, visSec - wOff);
        const left = Math.max(0, wOff);
        const right = Math.min(visSec, wOff + Math.max(0, wDur));
        if (right - left <= EPSILON) continue;
        const movAnchor = rev ? plStartSec + (visSec - left) : plStartSec + left;
        addProjected(items, movAnchor, wSrc + (left - wOff), right - left, rev);
      } else {
        const first = topo.trimIn[bi] / fps;
        const last = topo.trimOut[bi] / fps;
        const wDur = isNum(win.duration) ? win.duration : Math.max(0, topo.rendered[bi] / fps - wOff);
        const left = Math.max(first, wOff);
        const right = Math.min(last, wOff + Math.max(0, wDur));
        if (right - left <= EPSILON) continue;
        addProjected(items, plStartSec + (left - first), wSrc + (left - wOff), right - left);
      }
    }
    return spans;
  }

  const source = audioClip ?? clockHolder;
  const movStart = isNum(source?.start) ? source.start : 0;
  const srcStart = isNum(source?.source_start) ? source.source_start : 0;
  const dur = isNum(source?.duration) && source.duration > 0 ? source.duration : null;
  addProjected(items, movStart, srcStart, dur);
  return spans;
}

function collectSpeechSpans(state, topo, fps) {
  const spans = [];
  const disabledRefs = new Set(
    (Array.isArray(state?.disabled_refs) ? state.disabled_refs : []).filter((r) => typeof r === 'string'),
  );
  const audioBySlot = new Map();
  for (const clip of Array.isArray(state?.audio_clips) ? state.audio_clips : []) {
    if (isRecord(clip) && typeof clip.slot === 'string' && clip.slot) {
      audioBySlot.set(clip.slot, clip);
    }
  }

  const tt = state?.timed_text;
  if (Array.isArray(tt)) {
    for (const entry of tt) {
      if (!isRecord(entry)) continue;
      const text = String(entry.text ?? entry.word ?? '').trim();
      if (text && isNum(entry.start) && isNum(entry.end) && entry.end > entry.start + EPSILON && entry.end > EPSILON) {
        spans.push({ start: Math.max(0, entry.start), end: entry.end, text });
      }
    }
  } else if (isRecord(tt) && tt.enabled !== false) {
    const chosen = Array.isArray(tt.words) && tt.words.length > 0
      ? tt.words
      : (Array.isArray(tt.cues) ? tt.cues : []);
    if (chosen.length) {
      spans.push(...projectItemsWithClock(chosen, tt, audioBySlot, disabledRefs, topo, fps));
    }
  }

  if (Array.isArray(state?.text_lanes)) {
    for (const lane of state.text_lanes) {
      if (!isRecord(lane)) continue;
      const att = isRecord(lane.attachment) ? lane.attachment : lane;
      if (att.enabled === false) continue;
      const words = Array.isArray(lane.words) ? lane.words : att.words;
      const cues = Array.isArray(lane.cues) ? lane.cues : att.cues;
      const chosen = Array.isArray(words) && words.length > 0
        ? words
        : (Array.isArray(cues) ? cues : []);
      if (chosen.length) {
        spans.push(...projectItemsWithClock(chosen, att, audioBySlot, disabledRefs, topo, fps));
      }
    }
  }

  if (isRecord(state?.dialogue) && Array.isArray(state.dialogue.cues)) {
    for (const cue of state.dialogue.cues) {
      if (!isRecord(cue)) continue;
      const text = String(cue.text ?? '').trim();
      if (!text || !isNum(cue.start) || !isNum(cue.end)) continue;
      const rec = cue.recording;
      const slot = isRecord(rec) ? rec.slot : cue.slot;
      if (typeof slot === 'string' && slot) {
        if (disabledRefs.has(slot)) continue;
        const ac = audioBySlot.get(slot);
        if (ac) {
          spans.push(...projectItemsWithClock([cue], { sync_audio: true, audio_slot: slot }, audioBySlot, disabledRefs, topo, fps));
        } else if (!isRecord(rec) && cue.end > cue.start + EPSILON && cue.end > EPSILON) {
          spans.push({ start: Math.max(0, cue.start), end: cue.end, text });
        }
      } else if (cue.end > cue.start + EPSILON && cue.end > EPSILON) {
        spans.push({ start: Math.max(0, cue.start), end: cue.end, text });
      }
    }
  }

  return spans;
}

function extractPromptClockSpeechFrames(box, fresh, contextFrames, curIn, curOut, fps) {
  const prompt = box?.prompt;
  if (typeof prompt !== 'string' || !prompt.includes('From ')) return [];
  const carrySec = fresh ? 0 : (contextFrames / fps);
  const found = [];
  PROMPT_CLOCK_RE.lastIndex = 0;
  let match;
  while ((match = PROMPT_CLOCK_RE.exec(prompt)) !== null) {
    const m1 = Number(match[1]);
    const s1 = Number(match[2]);
    const ms1 = Number(match[3]);
    const m2 = Number(match[4]);
    const s2 = Number(match[5]);
    const ms2 = Number(match[6]);
    const t1 = m1 * 60 + s1 + ms1 / 1000 - carrySec;
    const t2 = m2 * 60 + s2 + ms2 / 1000 - carrySec;
    if (t2 <= t1 + EPSILON || t2 <= EPSILON) continue;
    const fStart = Math.max(curIn, Math.floor(Math.max(0, t1) * fps + EPSILON));
    const fEnd = Math.min(curOut, Math.ceil(t2 * fps - EPSILON));
    if (fEnd > fStart) found.push([fStart, fEnd, 'prompt_dialogue']);
  }
  return found;
}

function parseBoxCheck(check, curVisible, fps) {
  const empty = {
    seamFreeze: false,
    seamFreezeFrames: 0,
    speedRatio: null,
    sluggishEntry: false,
    abruptEntry: false,
    holds: [],
    openingHold: null,
    trailingHold: null,
  };
  if (!isRecord(check) || check.stale === true) return empty;

  const continuity = isRecord(check.continuity) ? check.continuity : {};
  const rawSf = 'seam_freeze' in check ? check.seam_freeze : continuity.seam_freeze;
  let isFrozen = false;
  let sfFrames = 0;
  if (typeof rawSf === 'boolean') {
    isFrozen = rawSf;
    sfFrames = rawSf ? DEFAULT_SEAM_FREEZE_FRAMES : 0;
  } else if (isNum(rawSf)) {
    const val = halfUpRound(rawSf);
    isFrozen = val > 0;
    sfFrames = Math.max(0, val);
  } else if (isRecord(rawSf)) {
    isFrozen = Boolean(
      rawSf.frozen
      || rawSf.head_duplicate
      || rawSf.seam_duplicate
      || rawSf.tail_duplicate,
    );
    if (isInt(rawSf.frames) && rawSf.frames > 0) sfFrames = rawSf.frames;
    else if (isFrozen) sfFrames = DEFAULT_SEAM_FREEZE_FRAMES;
  }

  const rawSr = 'speed_ratio' in check ? check.speed_ratio : continuity.speed_ratio;
  let speedRatio = null;
  if (isNum(rawSr)) speedRatio = roundDec(rawSr, 3);
  else if (isRecord(rawSr) && isNum(rawSr.ratio)) speedRatio = roundDec(rawSr.ratio, 3);

  const sluggishEntry = speedRatio !== null && speedRatio <= SPEED_RATIO_LOW;
  const abruptEntry = speedRatio !== null && speedRatio >= SPEED_RATIO_HIGH;

  const holdsNorm = [];
  if (Array.isArray(check.holds) && curVisible > 0) {
    for (const item of check.holds) {
      if (!isRecord(item)) continue;
      let relStart = 0;
      if (isInt(item.start_frame)) relStart = Math.max(0, item.start_frame);
      else if (isNum(item.start_ms)) relStart = Math.max(0, halfUpRound((item.start_ms * fps) / 1000));
      const count = isNum(item.frames) ? Math.max(0, halfUpRound(item.frames)) : 0;
      if (count <= 0 || relStart >= curVisible) continue;
      const relEnd = Math.min(curVisible, relStart + count);
      if (relEnd <= relStart) continue;
      holdsNorm.push({
        start_frame: relStart,
        end_frame: relEnd,
        frames: relEnd - relStart,
        join: Boolean(item.join),
      });
    }
  }

  let openingHold = null;
  let trailingHold = null;
  for (const h of holdsNorm) {
    if (h.start_frame <= 2) {
      if (!openingHold || h.end_frame > openingHold.end_frame) openingHold = h;
    }
    if (h.end_frame >= curVisible - 2) {
      if (!trailingHold || h.start_frame < trailingHold.start_frame) trailingHold = h;
    }
  }

  if (isFrozen && openingHold && openingHold.frames > sfFrames) {
    sfFrames = openingHold.frames;
  }

  return {
    seamFreeze: isFrozen,
    seamFreezeFrames: sfFrames,
    speedRatio,
    sluggishEntry,
    abruptEntry,
    holds: holdsNorm,
    openingHold,
    trailingHold,
  };
}

function medianOf(values) {
  if (!values.length) return 0;
  const ordered = [...values].map(Number).sort((a, b) => a - b);
  const mid = Math.floor(ordered.length / 2);
  return ordered.length % 2 === 1 ? ordered[mid] : (ordered[mid - 1] + ordered[mid]) / 2;
}

function lateReactionShotPlayFloor(box, curIn, curOut, lastSpeechPlay, minVis, fps, speed, reverse) {
  const spec = box?.prompt_spec;
  if (!isRecord(spec) || !Array.isArray(spec.shots) || spec.shots.length < 2) return 0;
  let floorPlay = 0;
  const rate = speed > 0 ? speed : DEFAULT_CLIP_SPEED;
  for (let idx = 1; idx < spec.shots.length; idx += 1) {
    const sh = spec.shots[idx];
    if (!isRecord(sh) || !isNum(sh.start_ms)) continue;
    const shotSrc = halfUpRound((sh.start_ms * fps) / 1000);
    const shotPlay = reverse ? halfUpRound((curOut - shotSrc) / rate) : halfUpRound((shotSrc - curIn) / rate);
    if (shotPlay >= lastSpeechPlay) {
      floorPlay = Math.max(floorPlay, shotPlay + Math.min(12, minVis));
    }
  }
  return floorPlay;
}

export function analyzeSequencePacing(stateOrJson, status = null, options = {}) {
  const fpsVal = Math.max(1, Math.trunc(Number(options.fps ?? DEFAULT_FPS) || DEFAULT_FPS));
  const rawCtx = options.contextFrames ?? options.context_frames ?? DEFAULT_CONTEXT_FRAMES;
  const ctxFrames = Math.max(0, Math.trunc(Number(rawCtx)));
  const rawPad = options.speechPadFrames ?? options.speech_pad_frames ?? DEFAULT_SPEECH_PAD_FRAMES;
  const padFrames = Math.max(0, Math.trunc(Number(rawPad)));
  const rawMinVis = options.minVisibleFrames ?? options.min_visible_frames ?? DEFAULT_MIN_VISIBLE_FRAMES;
  const minVis = Math.max(1, Math.trunc(Number(rawMinVis)));
  const rawMinTrim = options.minTrimFrames ?? options.min_trim_frames ?? DEFAULT_MIN_TRIM_FRAMES;
  const minTrim = Math.max(1, Math.trunc(Number(rawMinTrim)));
  const rawOutlier = options.outlierRatioThreshold ?? options.outlier_ratio_threshold ?? DEFAULT_OUTLIER_RATIO_THRESHOLD;
  const outlierThresh = Number(rawOutlier) || DEFAULT_OUTLIER_RATIO_THRESHOLD;
  const allowRenderedContinueTailTrim = Boolean(
    options.allowRenderedContinueTailTrim ?? options.allow_rendered_continue_tail_trim ?? false,
  );

  const state = normalizeTimelineObject(stateOrJson);
  const topo = computeClipTopology(state);
  const { boxes } = topo;
  const n = boxes.length;

  if (n === 0) {
    return {
      fps: fpsVal,
      is_tracks: Boolean(topo.isTracks),
      inserted_bridge_frames: 0,
      speech_pad_frames: padFrames,
      context_frames: ctxFrames,
      min_visible_frames: minVis,
      min_trim_frames: minTrim,
      outlier_ratio_threshold: roundDec(outlierThresh, 2),
      total_frames: 0,
      total_seconds: 0,
      tightened_total_frames: 0,
      tightened_total_seconds: 0,
      total_frames_saved: 0,
      total_seconds_saved: 0,
      pacing_metrics: {
        clip_count: 0,
        shot_count: 0,
        cut_count: 0,
        scene_count: 0,
        asl_frames: 0,
        asl_seconds: 0,
        tightened_asl_frames: 0,
        tightened_asl_seconds: 0,
        cuts_per_minute: 0,
        tightened_cuts_per_minute: 0,
        shots_per_minute: 0,
        tightened_shots_per_minute: 0,
        sequence_median_frames: 0,
        sequence_median_seconds: 0,
        outlier_count: 0,
        opportunity_count: 0,
      },
      scenes: [],
      clips: [],
      opportunities: [],
      pacing_outliers: [],
    };
  }

  const { boxStatusById } = resolveStatusMaps(boxes, status, options.statusOf ?? null);
  const speechSpans = collectSpeechSpans(state, topo, fpsVal);

  const activeIndices = [];
  for (let i = 0; i < n; i += 1) if (!topo.disabled[i]) activeIndices.push(i);
  const activeCount = activeIndices.length;

  const sceneGroups = [];
  const clipSceneIdx = new Array(n).fill(0);
  let pendingNewScene = false;
  for (let i = 0; i < n; i += 1) {
    const isNewSceneFlag = topo.fresh[i] && Boolean(boxes[i].new_scene);
    if (topo.disabled[i]) {
      if (isNewSceneFlag) pendingNewScene = true;
      clipSceneIdx[i] = Math.max(0, sceneGroups.length - 1);
      continue;
    }
    const isNewScene = !sceneGroups.length || isNewSceneFlag || pendingNewScene;
    pendingNewScene = false;
    if (isNewScene) sceneGroups.push([i]);
    else sceneGroups[sceneGroups.length - 1].push(i);
    clipSceneIdx[i] = sceneGroups.length - 1;
  }

  const allVis = activeIndices.map((idx) => topo.visible[idx]);
  const seqMedianFrames = medianOf(allVis);
  const sceneMedians = sceneGroups.map((grp) => medianOf(grp.map((idx) => topo.visible[idx])));

  const clipsOut = [];
  const opportunities = [];
  const pacingOutliers = [];

  for (let i = 0; i < n; i += 1) {
    const box = boxes[i];
    const boxId = String(box.id || `box_${i + 1}`);
    const fresh = topo.fresh[i];
    const isDisabled = topo.disabled[i];
    const speed = topo.speed[i];
    const reverse = topo.reverse[i];
    const isFreeze = isRecord(box.freeze);
    const rendered = topo.rendered[i];
    const curIn = topo.trimIn[i];
    const curOut = topo.trimOut[i];
    const curVis = topo.visible[i];
    const mStart = topo.movieStarts[i];
    const mEnd = topo.movieEnds[i];
    const tlStartSec = topo.placements[i].start / fpsVal;
    const tlEndSec = topo.placements[i].end / fpsVal;

    const joinKind = fresh && (i === 0 || box.new_scene) ? 'new_scene' : (fresh ? 'cut' : 'continue');
    const sIdx = clipSceneIdx[i];
    const sGroup = sIdx < sceneGroups.length ? sceneGroups[sIdx] : [];
    const sMed = sIdx < sceneMedians.length ? sceneMedians[sIdx] : 0;

    if (isDisabled) {
      const mSec = roundDec(mStart / fpsVal, 3);
      clipsOut.push({
        clip_index: i,
        clip_number: i + 1,
        box_id: boxId,
        scene_index: sIdx,
        scene_number: sIdx + 1,
        is_fresh: fresh,
        join_kind: joinKind,
        disabled: true,
        track_start_frame: topo.placements[i].start,
        rendered_frames: rendered,
        current_trim_in: curIn,
        current_trim_out: curOut,
        current_visible_frames: 0,
        current_duration_seconds: 0,
        suggested_trim_in: curIn,
        suggested_trim_out: curOut,
        suggested_visible_frames: 0,
        suggested_duration_seconds: 0,
        head_trim_frames: 0,
        tail_trim_frames: 0,
        frames_saved: 0,
        seconds_saved: 0,
        movie_start_frame: mStart,
        movie_end_frame: mStart,
        before_region: { start: mSec, end: mSec },
        tightened_region: { start: mSec, end: mSec },
        scene_median_frames: roundDec(sMed, 2),
        pacing_ratio: 0,
        outlier_reference: 'scene_median',
        is_pacing_outlier: false,
        has_speech: false,
        first_speech_frame: null,
        last_speech_frame: null,
        speech_protected: false,
        head_blocked_reason: 'disabled_clip',
        tail_blocked_reason: 'disabled_clip',
        active_patch_count: 0,
        seam_freeze: false,
        speed_ratio: null,
        reasons: [],
        safety_notes: ['Clip is disabled (excluded from sequence pacing)'],
        summary: 'Disabled clip — excluded from pacing analysis.',
      });
      continue;
    }

    const useSeqRef = sGroup.length < 2 && activeCount >= 3 && seqMedianFrames > 0;
    const refMedian = useSeqRef ? seqMedianFrames : sMed;
    const outlierRefName = useSeqRef ? 'sequence_median' : 'scene_median';
    const canMeasureOutlier = (sGroup.length >= 2 || (useSeqRef && activeCount >= 3)) && refMedian > 0;
    const pacingRatio = refMedian > 0 ? roundDec(curVis / refMedian, 2) : 1;
    const isOutlier = Boolean(canMeasureOutlier && curVis > outlierThresh * refMedian + EPSILON);

    const bStatus = boxStatusById.get(boxId) ?? {};
    const chk = parseBoxCheck(bStatus.check, curVis, fpsVal);

    // Each tuple is [srcStart, srcEnd, playStart, playEnd, text].
    const localWords = [];
    if (curVis > 0) {
      for (const sp of speechSpans) {
        if (sp.end > tlStartSec + EPSILON && sp.start < tlEndSec - EPSILON) {
          const dtS = Math.max(0, sp.start - tlStartSec);
          const dtE = Math.min(curVis / fpsVal, sp.end - tlStartSec);
          const relS = Math.floor(dtS * fpsVal + EPSILON);
          const relE = Math.ceil(dtE * fpsVal - EPSILON);
          const pStart = Math.max(0, Math.min(curVis, relS));
          const pEnd = Math.max(pStart, Math.min(curVis, Math.max(relS + 1, relE)));
          const srcLo = reverse ? curOut - dtE * fpsVal * speed : curIn + dtS * fpsVal * speed;
          const srcHi = reverse ? curOut - dtS * fpsVal * speed : curIn + dtE * fpsVal * speed;
          const wStart = Math.max(curIn, Math.min(curOut, Math.floor(srcLo + EPSILON)));
          const wEnd = Math.max(wStart, Math.min(curOut, Math.max(wStart + 1, Math.ceil(srcHi - EPSILON))));
          if (wEnd > wStart && pEnd > pStart) localWords.push([wStart, wEnd, pStart, pEnd, sp.text]);
        }
      }
      if (!localWords.length) {
        for (const [srcS, srcE, txt] of extractPromptClockSpeechFrames(box, fresh, ctxFrames, curIn, curOut, fpsVal)) {
          const pLo = reverse ? (curOut - srcE) / speed : (srcS - curIn) / speed;
          const pHi = reverse ? (curOut - srcS) / speed : (srcE - curIn) / speed;
          const pStart = Math.max(0, Math.min(curVis, Math.floor(pLo + EPSILON)));
          const pEnd = Math.max(pStart, Math.min(curVis, Math.max(pStart + 1, Math.ceil(pHi - EPSILON))));
          if (pEnd > pStart) localWords.push([srcS, srcE, pStart, pEnd, txt]);
        }
      }
    }

    const hasSpeech = localWords.length > 0;
    let firstSpeechFrame = null;
    let lastSpeechFrame = null;
    let firstSpeechPlay = null;
    let lastSpeechPlay = null;
    let lastSpeechWord = '';
    if (hasSpeech) {
      firstSpeechFrame = localWords.reduce((m, w) => Math.min(m, w[0]), Infinity);
      lastSpeechFrame = localWords.reduce((m, w) => Math.max(m, w[1]), -Infinity);
      firstSpeechPlay = localWords.reduce((m, w) => Math.min(m, w[2]), Infinity);
      for (const w of localWords) {
        if (lastSpeechPlay === null || w[3] > lastSpeechPlay) {
          lastSpeechPlay = w[3];
          lastSpeechWord = w[4];
        }
      }
    }

    const activePatches = [];
    if (Array.isArray(box.patches)) {
      for (const p of box.patches) {
        if (!isRecord(p) || p.bypass === true) continue;
        if (isInt(p.in_frame) && isInt(p.out_frame) && p.out_frame > p.in_frame && p.in_frame < curOut && p.out_frame > curIn) {
          activePatches.push(p);
        }
      }
    }
    const patchMaxIn = activePatches.length
      ? activePatches.reduce((m, p) => Math.min(m, Math.max(curIn, p.in_frame)), curOut)
      : curOut;
    const patchMinOut = activePatches.length
      ? activePatches.reduce((m, p) => Math.max(m, Math.min(curOut, p.out_frame)), curIn)
      : curIn;

    const incomingBr = topo.bridgeByBefore.get(boxId);
    const hasActiveInBridge = isRecord(incomingBr) && incomingBr.bypass !== true;

    const nextIdx = topo.nextAdj[i];
    const nextBox = nextIdx !== null ? boxes[nextIdx] : null;
    const nextId = nextBox ? String(nextBox.id || '') : '';
    const outgoingBr = nextBox && nextBox.cut ? topo.bridgeByBefore.get(nextId) : null;
    const hasActiveOutBridge = isRecord(outgoingBr) && outgoingBr.bypass !== true;

    const continuingFollower = nextIdx !== null && !topo.fresh[nextIdx] ? nextIdx : null;
    let followerRendered = false;
    if (continuingFollower !== null) {
      const fId = String(boxes[continuingFollower].id || `box_${continuingFollower + 1}`);
      const fSt = boxStatusById.get(fId) ?? {};
      followerRendered = Boolean(
        fSt.status === 'done'
        || fSt.status === 'outdated'
        || isRecord(fSt.video),
      );
    }

    const isLoopClosing = Boolean(
      box.loop_to_start === true
      && topo.lastClipIdx === i
      && box.imported !== true
      && !isFreeze
      && !(Array.isArray(box.layers) && box.layers.length > 0)
      && curOut >= rendered,
    );

    let headBlockedReason = null;
    if (isFreeze) headBlockedReason = 'freeze_clip';
    else if (!fresh) headBlockedReason = 'continuing_clip_head';
    else if (hasActiveInBridge) headBlockedReason = 'active_incoming_bridge';

    let tailBlockedReason = null;
    if (isFreeze) tailBlockedReason = 'freeze_clip';
    else if (hasActiveOutBridge) tailBlockedReason = 'active_outgoing_bridge';
    else if (continuingFollower !== null && followerRendered && !allowRenderedContinueTailTrim) {
      tailBlockedReason = 'rendered_downstream_continuation';
    } else if (topo.isTracks && continuingFollower !== null) {
      tailBlockedReason = 'tracks_downstream_continuation';
    } else if (isLoopClosing) {
      tailBlockedReason = 'loop_to_start_anchor';
    }

    const carryFloor = continuingFollower !== null ? Math.max(H3_CARRY_GRID, ctxFrames, minVis) : minVis;
    const effectiveMinVis = Math.min(curVis, carryFloor);

    const safetyNotes = [];
    if (hasSpeech) safetyNotes.push(`Dialogue word boundaries protected (${padFrames}f speech pad)`);
    if (activePatches.length) safetyNotes.push(`Active patch range [${patchMaxIn}..${patchMinOut}) preserved`);
    if (continuingFollower !== null) {
      if (followerRendered && !allowRenderedContinueTailTrim) {
        safetyNotes.push(`Downstream Clip ${continuingFollower + 1} continues from rendered tail (17f/${ctxFrames}f carry locked)`);
      } else if (topo.isTracks) {
        safetyNotes.push(`Downstream Clip ${continuingFollower + 1} continues on track (non-ripple tail locked; ${carryFloor}f carry floor enforced)`);
      } else {
        safetyNotes.push(`Downstream Clip ${continuingFollower + 1} continue carry floor (${carryFloor}f) enforced`);
      }
    }
    if (hasActiveInBridge) safetyNotes.push('Opening edge protected by active Join Bridge');
    if (hasActiveOutBridge) safetyNotes.push('Closing edge protected by active Join Bridge');
    if (isLoopClosing) safetyNotes.push('Closing loop_to_start anchor preserved');

    const curTrimmed = Math.max(0, curOut - curIn);

    let rawHeadPlay = 0;
    let hasOpeningHoldTrigger = false;
    let hasPreSpeechTrigger = false;

    if (headBlockedReason === null && curVis > effectiveMinVis) {
      let visualHead = 0;
      if (chk.openingHold !== null) {
        const oh = chk.openingHold;
        const holdTrim = oh.start_frame === 0 && chk.seamFreeze
          ? oh.frames
          : Math.max(0, oh.end_frame - HOLD_HEAD_SETTLE_FRAMES);
        if (holdTrim > 0) {
          visualHead = Math.max(visualHead, holdTrim);
          hasOpeningHoldTrigger = true;
        }
      }
      if (chk.seamFreeze) {
        const freezeTrim = Math.max(chk.seamFreezeFrames, chk.sluggishEntry ? 6 : DEFAULT_SEAM_FREEZE_FRAMES);
        visualHead = Math.max(visualHead, freezeTrim);
      }

      let speechHead = 0;
      if (hasSpeech && firstSpeechPlay !== null) {
        const leadSilence = firstSpeechPlay;
        const deadAirMin = Math.max(
          (chk.seamFreeze || chk.sluggishEntry) ? 8 : PRE_SPEECH_DEAD_AIR_MIN_FRAMES,
          padFrames + minTrim,
        );
        if (leadSilence >= deadAirMin) {
          speechHead = Math.max(0, leadSilence - padFrames);
          if (speechHead > 0) hasPreSpeechTrigger = true;
        }
      }

      rawHeadPlay = Math.max(visualHead, speechHead);
    }

    const rawHeadSrc = rawHeadPlay > 0 ? halfUpRound(rawHeadPlay * speed) : 0;
    let maxHeadSrc = 0;
    if (headBlockedReason === null && curTrimmed > 1) {
      const speechHeadSrcLimit = hasSpeech && firstSpeechPlay !== null
        ? Math.floor(Math.max(0, firstSpeechPlay - padFrames) * speed + EPSILON)
        : curTrimmed - 1;
      const patchHeadSrcLimit = reverse ? Math.max(0, curOut - patchMinOut) : Math.max(0, patchMaxIn - curIn);
      maxHeadSrc = Math.max(0, Math.min(curTrimmed - 1, speechHeadSrcLimit, patchHeadSrcLimit));
    }
    let candHeadSrc = Math.min(rawHeadSrc, maxHeadSrc);

    let rawTailPlay = 0;
    let hasTrailingHoldTrigger = false;
    let hasPostSpeechTrigger = false;
    let hasOutlierTrimTrigger = false;

    if (tailBlockedReason === null && curVis > effectiveMinVis) {
      let visualTail = 0;
      if (chk.trailingHold !== null) {
        const th = chk.trailingHold;
        const holdTail = Math.max(0, curVis - (th.start_frame + HOLD_TAIL_SETTLE_FRAMES));
        if (holdTail > 0) {
          visualTail = Math.max(visualTail, holdTail);
          hasTrailingHoldTrigger = true;
        }
      }

      let speechTail = 0;
      if (hasSpeech && lastSpeechPlay !== null) {
        const tailSilence = curVis - lastSpeechPlay;
        const postDeadMin = Math.max(POST_SPEECH_DEAD_AIR_MIN_FRAMES, padFrames + minTrim);
        if (tailSilence >= postDeadMin) {
          const lateShotFloor = lateReactionShotPlayFloor(
            box, curIn, curOut, lastSpeechPlay, minVis, fpsVal, speed, reverse,
          );
          let targetEndPlay = Math.max(lastSpeechPlay + padFrames, lateShotFloor);
          if (chk.trailingHold !== null) {
            targetEndPlay = Math.max(
              lastSpeechPlay + padFrames,
              Math.min(curVis, chk.trailingHold.start_frame + HOLD_TAIL_SETTLE_FRAMES),
            );
          }
          speechTail = Math.max(0, curVis - targetEndPlay);
          if (speechTail > 0) hasPostSpeechTrigger = true;
        }
      }

      rawTailPlay = Math.max(visualTail, speechTail);

      if (isOutlier && rawTailPlay === 0 && !hasSpeech) {
        const targetVis = Math.max(effectiveMinVis, halfUpRound(1.6 * refMedian));
        const alreadyHeadPlay = curVis - visForTrimmed(curTrimmed - candHeadSrc, speed, isFreeze);
        if (curVis - alreadyHeadPlay > targetVis) {
          rawTailPlay = (curVis - alreadyHeadPlay) - targetVis;
          hasOutlierTrimTrigger = rawTailPlay > 0;
        }
      }
    }

    const rawTailSrc = rawTailPlay > 0 ? halfUpRound(rawTailPlay * speed) : 0;
    let maxTailSrc = 0;
    if (tailBlockedReason === null && curTrimmed > 1) {
      const speechTailSrcLimit = hasSpeech && lastSpeechPlay !== null
        ? Math.floor(Math.max(0, (curVis - lastSpeechPlay) - padFrames) * speed + EPSILON)
        : curTrimmed - 1;
      const patchTailSrcLimit = reverse ? Math.max(0, patchMaxIn - curIn) : Math.max(0, curOut - patchMinOut);
      maxTailSrc = Math.max(0, Math.min(curTrimmed - 1, speechTailSrcLimit, patchTailSrcLimit));
    }
    let candTailSrc = Math.min(rawTailSrc, maxTailSrc);

    const minSrcNeeded = minSourceFramesForVisible(effectiveMinVis, curTrimmed, speed, isFreeze);
    const srcBudget = Math.max(0, curTrimmed - minSrcNeeded);
    if (candHeadSrc + candTailSrc > srcBudget) {
      if (chk.seamFreeze && candHeadSrc > 0) {
        candHeadSrc = Math.min(candHeadSrc, srcBudget);
        candTailSrc = Math.min(candTailSrc, Math.max(0, srcBudget - candHeadSrc));
      } else {
        candTailSrc = Math.min(candTailSrc, srcBudget);
        candHeadSrc = Math.min(candHeadSrc, Math.max(0, srcBudget - candTailSrc));
      }
    }

    const headMinReq = chk.seamFreeze ? Math.min(2, minTrim) : minTrim;
    const headPlayEst = candHeadSrc > 0 ? curVis - visForTrimmed(curTrimmed - candHeadSrc, speed, isFreeze) : 0;
    const tailPlayEst = candTailSrc > 0 ? curVis - visForTrimmed(curTrimmed - candTailSrc, speed, isFreeze) : 0;
    if (headPlayEst < headMinReq) candHeadSrc = 0;
    if (tailPlayEst < minTrim) candTailSrc = 0;

    const candIn = reverse ? curIn + candTailSrc : curIn + candHeadSrc;
    const candOut = reverse ? curOut - candHeadSrc : curOut - candTailSrc;

    const nextVis = visForTrimmed(candOut - candIn, speed, isFreeze);
    const saved = Math.max(0, curVis - nextVis);
    let headTrim = 0;
    let tailTrim = 0;
    if (candHeadSrc > 0 && candTailSrc === 0) {
      headTrim = saved;
      tailTrim = 0;
    } else if (candTailSrc > 0 && candHeadSrc === 0) {
      headTrim = 0;
      tailTrim = saved;
    } else if (candHeadSrc > 0 && candTailSrc > 0) {
      headTrim = Math.max(0, Math.min(saved, curVis - visForTrimmed(curTrimmed - candHeadSrc, speed, isFreeze)));
      tailTrim = Math.max(0, saved - headTrim);
    }

    const reasons = [];
    if (headTrim > 0) {
      if (chk.seamFreeze) reasons.push('seam_freeze');
      else if (chk.sluggishEntry) reasons.push('sluggish_cut_entry');
      if (hasOpeningHoldTrigger) reasons.push('opening_hold');
      if (hasPreSpeechTrigger) reasons.push('pre_speech_dead_air');
      if (!reasons.length) reasons.push('opening_dead_start');
    }
    if (tailTrim > 0) {
      if (hasTrailingHoldTrigger) reasons.push('trailing_hold');
      if (hasPostSpeechTrigger) reasons.push('post_dialogue_dead_air');
      if (hasOutlierTrimTrigger && !reasons.includes('pacing_outlier')) reasons.push('pacing_outlier');
    }
    if (isOutlier && !reasons.includes('pacing_outlier')) reasons.push('pacing_outlier');

    const summaryParts = [];
    const headEdgeLabel = reverse ? `-${headTrim}f trim_out` : `+${headTrim}f trim_in`;
    if (headTrim > 0) {
      if (reasons.includes('seam_freeze')) {
        summaryParts.push(`Opening seam freeze on cut (${headEdgeLabel})`);
      } else if (reasons.includes('pre_speech_dead_air')) {
        summaryParts.push(`Leading pre-speech dead air (${headEdgeLabel}, keeping ${padFrames}f speech pad)`);
      } else {
        summaryParts.push(`Static opening hold on cut (${headEdgeLabel})`);
      }
    }
    if (tailTrim > 0) {
      if (reasons.includes('post_dialogue_dead_air')) {
        const wordHint = lastSpeechWord && lastSpeechWord.length <= 24 ? ` '${lastSpeechWord}'` : '';
        summaryParts.push(`Post-dialogue dead air past final word${wordHint} (-${tailTrim}f tail, keeping ${padFrames}f speech pad)`);
      } else if (reasons.includes('trailing_hold')) {
        summaryParts.push(`Trailing static hold (-${tailTrim}f tail)`);
      } else if (reasons.includes('pacing_outlier')) {
        summaryParts.push(`Dragging shot (${pacingRatio.toFixed(1)}x ${outlierRefName.replaceAll('_', ' ')}) tightened (-${tailTrim}f tail)`);
      }
    }
    if (isOutlier && saved === 0) {
      const refLabel = outlierRefName.replaceAll('_', ' ');
      const speechSpansClip = (
        hasSpeech
        && firstSpeechPlay !== null
        && lastSpeechPlay !== null
        && (firstSpeechPlay - padFrames) <= minTrim
        && (curVis - lastSpeechPlay - padFrames) <= minTrim
      );
      if (speechSpansClip) {
        summaryParts.push(`Dragging shot (${pacingRatio.toFixed(1)}x ${refLabel}) — active dialogue spans clip`);
      } else if (tailBlockedReason === 'rendered_downstream_continuation') {
        summaryParts.push(`Dragging shot (${pacingRatio.toFixed(1)}x ${refLabel}) — tail locked by rendered continuation`);
      } else if (tailBlockedReason === 'tracks_downstream_continuation') {
        summaryParts.push(`Dragging shot (${pacingRatio.toFixed(1)}x ${refLabel}) — tail locked by track continuation`);
      } else {
        summaryParts.push(`Dragging shot (${pacingRatio.toFixed(1)}x ${refLabel})`);
      }
    }
    const summaryText = summaryParts.length ? summaryParts.join('; ') : 'Balanced shot pacing.';

    const beforeStartSec = roundDec(mStart / fpsVal, 3);
    const beforeEndSec = roundDec(Math.max(mStart + 1, mEnd) / fpsVal, 3);
    const tightStartFrame = mStart + headTrim;
    const tightEndFrame = Math.max(tightStartFrame + 1, mEnd - tailTrim);
    const tightStartSec = roundDec(tightStartFrame / fpsVal, 3);
    const tightEndSec = roundDec(tightEndFrame / fpsVal, 3);

    const clipRecord = {
      clip_index: i,
      clip_number: i + 1,
      box_id: boxId,
      scene_index: sIdx,
      scene_number: sIdx + 1,
      is_fresh: fresh,
      join_kind: joinKind,
      track_start_frame: topo.placements[i].start,
      rendered_frames: rendered,
      current_trim_in: curIn,
      current_trim_out: curOut,
      current_visible_frames: curVis,
      current_duration_seconds: roundDec(curVis / fpsVal, 3),
      suggested_trim_in: candIn,
      suggested_trim_out: candOut,
      suggested_visible_frames: nextVis,
      suggested_duration_seconds: roundDec(nextVis / fpsVal, 3),
      head_trim_frames: headTrim,
      tail_trim_frames: tailTrim,
      frames_saved: saved,
      seconds_saved: roundDec(saved / fpsVal, 3),
      movie_start_frame: mStart,
      movie_end_frame: mEnd,
      before_region: { start: beforeStartSec, end: beforeEndSec },
      tightened_region: { start: tightStartSec, end: tightEndSec },
      scene_median_frames: roundDec(sMed, 2),
      pacing_ratio: pacingRatio,
      outlier_reference: outlierRefName,
      is_pacing_outlier: isOutlier,
      has_speech: hasSpeech,
      first_speech_frame: firstSpeechFrame,
      last_speech_frame: lastSpeechFrame,
      speech_protected: hasSpeech,
      head_blocked_reason: headBlockedReason,
      tail_blocked_reason: tailBlockedReason,
      active_patch_count: activePatches.length,
      seam_freeze: chk.seamFreeze,
      speed_ratio: chk.speedRatio,
      reasons,
      safety_notes: safetyNotes,
      summary: summaryText,
    };
    clipsOut.push(clipRecord);

    if (isOutlier) {
      pacingOutliers.push({
        clip_index: i,
        clip_number: i + 1,
        box_id: boxId,
        scene_number: sIdx + 1,
        visible_frames: curVis,
        duration_seconds: clipRecord.current_duration_seconds,
        reference_median_frames: roundDec(refMedian, 2),
        outlier_reference: outlierRefName,
        pacing_ratio: pacingRatio,
        trimmable: saved > 0,
        frames_saved: saved,
        summary: summaryText,
      });
    }

    if (saved > 0) {
      let oppKind;
      if (headTrim > 0 && tailTrim > 0) oppKind = 'both_trim';
      else if (headTrim > 0) oppKind = 'opening_trim';
      else if (reasons.includes('trailing_hold') || reasons.includes('post_dialogue_dead_air')) oppKind = 'trailing_trim';
      else oppKind = 'pacing_outlier_trim';

      let baseWeight;
      if (reasons.includes('seam_freeze')) baseWeight = 40;
      else if (reasons.includes('opening_hold') || reasons.includes('trailing_hold')) baseWeight = 28;
      else if (reasons.includes('pre_speech_dead_air') || reasons.includes('post_dialogue_dead_air')) baseWeight = 24;
      else baseWeight = 12;

      let bonus = Math.min(60, saved);
      if (reasons.includes('pacing_outlier') && baseWeight > 12) bonus += 8;
      if (chk.sluggishEntry) bonus += 5;
      const score = baseWeight + bonus;

      let severity;
      if (reasons.includes('seam_freeze') || saved >= 24) severity = 'high';
      else if (
        saved >= 10
        || reasons.includes('opening_hold')
        || reasons.includes('trailing_hold')
        || reasons.includes('pre_speech_dead_air')
        || reasons.includes('post_dialogue_dead_air')
      ) severity = 'medium';
      else severity = 'low';

      opportunities.push({
        id: `trim:${boxId}`,
        kind: oppKind,
        score,
        severity,
        recommended: true,
        clip_index: i,
        clip_number: i + 1,
        box_id: boxId,
        scene_index: sIdx,
        scene_number: sIdx + 1,
        rendered_frames: rendered,
        current_trim_in: curIn,
        current_trim_out: curOut,
        current_visible_frames: curVis,
        suggested_trim_in: candIn,
        suggested_trim_out: candOut,
        suggested_visible_frames: nextVis,
        head_trim_frames: headTrim,
        tail_trim_frames: tailTrim,
        frames_saved: saved,
        seconds_saved: clipRecord.seconds_saved,
        before_region: clipRecord.before_region,
        tightened_region: clipRecord.tightened_region,
        is_pacing_outlier: isOutlier,
        pacing_ratio: pacingRatio,
        reasons: [...reasons],
        safety_notes: [...safetyNotes],
        summary: summaryText,
      });
    }
  }

  opportunities.sort((a, b) => (b.score - a.score) || (a.clip_index - b.clip_index));

  const scenesOut = sceneGroups.map((grp, sIdx) => {
    const sFrames = grp.reduce((acc, idx) => acc + topo.visible[idx], 0);
    const sMed = sceneMedians[sIdx];
    let sCuts = 0;
    for (let pos = 1; pos < grp.length; pos += 1) {
      if (topo.fresh[grp[pos]]) sCuts += 1;
    }
    const sShots = grp.length ? 1 + sCuts : 0;
    const sSec = sFrames / fpsVal;
    const sCpm = sSec > EPSILON ? roundDec((sCuts / sSec) * 60, 2) : 0;
    return {
      scene_index: sIdx,
      scene_number: sIdx + 1,
      clip_indices: [...grp],
      box_ids: grp.map((idx) => clipsOut[idx].box_id),
      total_frames: sFrames,
      total_seconds: roundDec(sSec, 3),
      median_frames: roundDec(sMed, 2),
      median_seconds: roundDec(sMed / fpsVal, 3),
      asl_frames: roundDec(sFrames / Math.max(1, sShots), 2),
      asl_seconds: roundDec((sFrames / Math.max(1, sShots)) / fpsVal, 3),
      cuts_per_minute: sCpm,
      outlier_box_ids: grp.filter((idx) => clipsOut[idx].is_pacing_outlier).map((idx) => clipsOut[idx].box_id),
    };
  });

  let cutCount = 0;
  for (let pos = 1; pos < activeIndices.length; pos += 1) {
    if (topo.fresh[activeIndices[pos]]) cutCount += 1;
  }
  const shotCount = activeCount > 0 ? 1 + cutCount : 0;
  const totalFrames = topo.totalFrames;
  const totalClipFrames = allVis.reduce((acc, v) => acc + v, 0);
  const totalFramesSaved = opportunities.reduce((acc, opp) => acc + opp.frames_saved, 0);
  const tightenedClipFrames = Math.max(0, totalClipFrames - totalFramesSaved);

  let tightenedTotalFrames;
  if (!topo.isTracks) {
    tightenedTotalFrames = Math.max(0, totalFrames - totalFramesSaved);
  } else {
    let maxTightEnd = 0;
    for (const idx of activeIndices) {
      const plStart = topo.placements[idx].start;
      const cRec = clipsOut[idx];
      const endAfter = plStart + cRec.head_trim_frames + cRec.suggested_visible_frames;
      if (endAfter > maxTightEnd) maxTightEnd = endAfter;
    }
    tightenedTotalFrames = activeIndices.length ? maxTightEnd + topo.insertedTotal : 0;
  }

  const totalSec = totalFrames / fpsVal;
  const tightSec = tightenedTotalFrames / fpsVal;

  return {
    fps: fpsVal,
    is_tracks: Boolean(topo.isTracks),
    inserted_bridge_frames: topo.insertedTotal,
    speech_pad_frames: padFrames,
    context_frames: ctxFrames,
    min_visible_frames: minVis,
    min_trim_frames: minTrim,
    outlier_ratio_threshold: roundDec(outlierThresh, 2),
    total_frames: totalFrames,
    total_seconds: roundDec(totalSec, 3),
    tightened_total_frames: tightenedTotalFrames,
    tightened_total_seconds: roundDec(tightSec, 3),
    total_frames_saved: totalFramesSaved,
    total_seconds_saved: roundDec(totalFramesSaved / fpsVal, 3),
    pacing_metrics: {
      clip_count: activeCount,
      shot_count: shotCount,
      cut_count: cutCount,
      scene_count: scenesOut.length,
      asl_frames: shotCount > 0 ? roundDec(totalClipFrames / shotCount, 2) : 0,
      asl_seconds: shotCount > 0 ? roundDec((totalClipFrames / shotCount) / fpsVal, 3) : 0,
      tightened_asl_frames: shotCount > 0 ? roundDec(tightenedClipFrames / shotCount, 2) : 0,
      tightened_asl_seconds: shotCount > 0 ? roundDec((tightenedClipFrames / shotCount) / fpsVal, 3) : 0,
      cuts_per_minute: totalSec > EPSILON ? roundDec((cutCount / totalSec) * 60, 2) : 0,
      tightened_cuts_per_minute: tightSec > EPSILON ? roundDec((cutCount / tightSec) * 60, 2) : 0,
      shots_per_minute: totalSec > EPSILON ? roundDec((shotCount / totalSec) * 60, 2) : 0,
      tightened_shots_per_minute: tightSec > EPSILON ? roundDec((shotCount / tightSec) * 60, 2) : 0,
      sequence_median_frames: roundDec(seqMedianFrames, 2),
      sequence_median_seconds: roundDec(seqMedianFrames / fpsVal, 3),
      outlier_count: pacingOutliers.length,
      opportunity_count: opportunities.length,
    },
    scenes: scenesOut,
    clips: clipsOut,
    opportunities,
    pacing_outliers: pacingOutliers,
  };
}

export function summarizeSelectedTrims(analysis, selectedBoxIds = null) {
  const fpsVal = Math.max(1, Math.trunc(Number(analysis?.fps) || DEFAULT_FPS));
  const opps = Array.isArray(analysis?.opportunities) ? analysis.opportunities : [];
  const clips = Array.isArray(analysis?.clips) ? analysis.clips : [];
  const metrics = isRecord(analysis?.pacing_metrics) ? analysis.pacing_metrics : {};

  const selected = selectedBoxIds == null
    ? new Set(opps.filter((o) => o.recommended !== false).map((o) => String(o.box_id)))
    : new Set(Array.from(selectedBoxIds, (x) => String(x)));

  const selectedOpps = opps.filter((o) => selected.has(String(o.box_id)));
  const framesSaved = selectedOpps.reduce((acc, o) => acc + (Number(o.frames_saved) || 0), 0);
  const totalFrames = Number(analysis?.total_frames) || 0;
  const activeClips = clips.filter((c) => !c.disabled);
  let tightenedTotal;
  if (analysis?.is_tracks) {
    let maxEnd = 0;
    for (const c of activeClips) {
      const cId = String(c.box_id || '');
      const tStart = Number(c.track_start_frame) || 0;
      const endF = (selected.has(cId) && (Number(c.frames_saved) || 0) > 0)
        ? tStart + (Number(c.head_trim_frames) || 0) + (Number(c.suggested_visible_frames) || 0)
        : tStart + (Number(c.current_visible_frames) || 0);
      if (endF > maxEnd) maxEnd = endF;
    }
    tightenedTotal = activeClips.length ? maxEnd + (Number(analysis.inserted_bridge_frames) || 0) : 0;
  } else {
    tightenedTotal = Math.max(0, totalFrames - framesSaved);
  }
  const rawShotCount = 'shot_count' in metrics ? Number(metrics.shot_count) : activeClips.length;
  const shotCount = activeClips.length ? Math.max(1, rawShotCount || 0) : 0;
  const cutCount = Number(metrics.cut_count) || 0;
  const totalClipFrames = activeClips.reduce((acc, c) => acc + (Number(c.current_visible_frames) || 0), 0);
  const tightClipFrames = Math.max(0, totalClipFrames - framesSaved);
  const tightSec = tightenedTotal / fpsVal;

  return {
    selected_count: selectedOpps.length,
    selected_box_ids: selectedOpps.map((o) => String(o.box_id)),
    frames_saved: framesSaved,
    seconds_saved: roundDec(framesSaved / fpsVal, 3),
    total_frames: totalFrames,
    total_seconds: roundDec(totalFrames / fpsVal, 3),
    tightened_total_frames: tightenedTotal,
    tightened_total_seconds: roundDec(tightSec, 3),
    tightened_asl_frames: shotCount > 0 ? roundDec(tightClipFrames / shotCount, 2) : 0,
    tightened_asl_seconds: shotCount > 0 ? roundDec((tightClipFrames / shotCount) / fpsVal, 3) : 0,
    tightened_cuts_per_minute: tightSec > EPSILON ? roundDec((cutCount / tightSec) * 60, 2) : 0,
  };
}

export function applyRoughCutTrims(state, trims, { editor = null, inPlace = false } = {}) {
  const target = editor?.state ?? (inPlace ? state : structuredClone(state));
  if (!isRecord(target) || !Array.isArray(target.boxes)) {
    throw new Error('applyRoughCutTrims requires a valid Timeline state object.');
  }
  const list = Array.isArray(trims) ? trims : [];
  const applied = [];
  const skippedLocked = [];

  const mutate = () => {
    for (const item of list) {
      if (!isRecord(item)) continue;
      let idx = -1;
      if (typeof item.box_id === 'string') {
        idx = target.boxes.findIndex((b) => b?.id === item.box_id);
      }
      if (idx < 0 && isInt(item.clip_index) && item.clip_index >= 0 && item.clip_index < target.boxes.length) {
        idx = item.clip_index;
      }
      if (idx < 0) continue;
      const box = target.boxes[idx];
      if (tracks.isBoxOnLockedTrack(target, box)) {
        const track = tracks.trackForBox(target, box);
        skippedLocked.push({
          clip_index: idx,
          box_id: String(box?.id || `box_${idx + 1}`),
          track_id: track?.id ?? box?.track ?? null,
          track_name: track?.name || box?.track || 'Locked track',
        });
        continue;
      }
      const rendered = model.renderedFrames(target, idx);
      const prevIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
      const prevOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
      const rawIn = 'suggested_trim_in' in item ? item.suggested_trim_in : item.trim_in;
      const rawOut = 'suggested_trim_out' in item ? item.suggested_trim_out : item.trim_out;
      const nextIn = rawIn === undefined ? prevIn : rawIn === null ? 0 : Math.round(Number(rawIn));
      const nextOut = rawOut === undefined ? prevOut : rawOut === null ? rendered : Math.round(Number(rawOut));
      const inChanged = rawIn !== undefined && Number.isFinite(nextIn) && nextIn !== prevIn;
      const outChanged = rawOut !== undefined && Number.isFinite(nextOut) && nextOut !== prevOut;
      const isRetimedOrRev = !isRecord(box.freeze) && (clipSpeedOf(box) !== DEFAULT_CLIP_SPEED || clipReverseOf(box));
      let res;
      if (inChanged && !outChanged) {
        res = model.trimClip(target, idx, { trim_in: rawIn });
      } else if (outChanged && !inChanged) {
        res = model.trimClip(target, idx, { trim_out: rawOut });
      } else if (inChanged && outChanged && Array.isArray(target.tracks) && isRetimedOrRev) {
        const rev = clipReverseOf(box);
        if (rev && nextOut > prevIn) {
          model.trimClip(target, idx, { trim_out: rawOut });
          res = model.trimClip(target, idx, { trim_in: rawIn });
        } else if (!rev && nextIn < prevOut) {
          model.trimClip(target, idx, { trim_in: rawIn });
          res = model.trimClip(target, idx, { trim_out: rawOut });
        } else {
          res = model.trimClip(target, idx, { trim_in: rawIn, trim_out: rawOut });
        }
      } else {
        res = model.trimClip(target, idx, {
          ...(rawIn !== undefined ? { trim_in: rawIn } : {}),
          ...(rawOut !== undefined ? { trim_out: rawOut } : {}),
        });
      }
      applied.push({
        clip_index: idx,
        box_id: String(target.boxes[idx].id || `box_${idx + 1}`),
        trim_in: res.trim_in,
        trim_out: res.trim_out,
        visible_frames: res.visible,
        ...(res.start !== undefined ? { start: res.start } : {}),
      });
    }
  };

  if (editor) {
    commitWithUndoToast(editor, () => {
      mutate();
      return applied.length;
    }, {
      shouldCommit: (count) => count > 0,
      toast: (count) => {
        const base = `Applied rough-cut tighten to ${count} clip${count === 1 ? '' : 's'}`;
        if (!skippedLocked.length) return base;
        return `${base} (skipped ${skippedLocked.length} locked clip${skippedLocked.length === 1 ? '' : 's'})`;
      },
    });
    if (skippedLocked.length > 0 && applied.length === 0) {
      const first = skippedLocked[0];
      const msg = tracks.trackLockedMessage(target, first.track_id, first.track_name);
      if (typeof editor.notifyTrackLocked === 'function') editor.notifyTrackLocked(msg);
      else editor.host?.showStatusToast?.(msg, { error: true });
    }
  } else {
    mutate();
  }

  return {
    timeline: target,
    applied,
    applied_count: applied.length,
    ...(skippedLocked.length ? { skipped_locked: skippedLocked, skipped_locked_count: skippedLocked.length } : {}),
  };
}

const CSS = `
.h3crc-dialog {
  width: min(860px, calc(100vw - 28px));
  max-height: min(86vh, 840px);
  margin: auto;
  padding: 0;
  border: 1px solid var(--h3c-border);
  border-radius: var(--h3c-dialog-radius);
  background: var(--h3c-bg);
  color: var(--h3c-text);
  box-shadow: var(--h3c-dialog-shadow);
  font-family: inherit;
  font-size: 12.5px;
  overflow: hidden;
}
.h3crc-dialog[open] {
  display: flex;
  flex-direction: column;
}
.h3crc-dialog::backdrop {
  background: var(--h3c-backdrop);
  backdrop-filter: var(--h3c-backdrop-blur);
}
.h3crc-dialog [hidden] {
  display: none !important;
}
.h3crc-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 16px 12px;
  background: var(--h3c-surface-low);
  border-bottom: 1px solid var(--h3c-border);
  flex-shrink: 0;
}
.h3crc-title-wrap {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.h3crc-title {
  margin: 0;
  font-size: 15px;
  font-weight: 650;
  color: var(--h3c-text-strong);
  display: flex;
  align-items: center;
  gap: 7px;
}
.h3crc-title svg {
  width: 16px;
  height: 16px;
  color: var(--h3c-accent-muted);
  flex-shrink: 0;
}
.h3crc-subtitle {
  margin: 0;
  font-size: 11.5px;
  color: var(--h3c-text-muted);
}
.h3crc-head-right {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  flex-shrink: 0;
}
.h3crc-pad-ctrl {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  color: var(--h3c-text);
  background: var(--h3c-surface-recessed);
  border: 1px solid var(--h3c-border);
  border-radius: var(--h3c-control-radius);
  padding: 3px 8px;
}
.h3crc-pad-input {
  width: 48px;
  min-height: var(--h3c-target-min, 24px);
  background: var(--h3c-surface);
  border: 1px solid var(--h3c-border-strong);
  border-radius: 4px;
  color: var(--h3c-text-strong);
  font-size: 11.5px;
  padding: 2px 5px;
  text-align: right;
}
.h3crc-pad-input:focus-visible,
.h3crc-close:focus-visible,
.h3crc-btn:focus-visible {
  outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset, 1px);
}
.h3crc-close {
  border: 1px solid var(--h3b-line);
  background: var(--h3b-bg);
  color: var(--h3c-text-muted);
  border-radius: var(--h3c-control-radius);
  width: 28px;
  height: 28px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}
.h3crc-close:hover {
  background: var(--h3b-hover);
  color: var(--h3c-text-strong);
}
.h3crc-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 14px 16px;
  overflow-y: auto;
  flex: 1 1 auto;
  min-height: 0;
}
.h3crc-kpis {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
  gap: 8px;
}
.h3crc-kpi {
  background: var(--h3c-surface-card);
  border: 1px solid var(--h3c-border);
  border-radius: 8px;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.h3crc-kpi-lbl {
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--h3c-text-muted);
}
.h3crc-kpi-val {
  font-size: 14px;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
  color: var(--h3c-text-strong);
}
.h3crc-kpi-val.is-saving {
  color: var(--h3c-success-text);
}
.h3crc-kpi-sub {
  font-size: 11px;
  color: var(--h3c-text-muted);
  font-variant-numeric: tabular-nums;
}
.h3crc-chart-box {
  background: var(--h3c-surface-low);
  border: 1px solid var(--h3c-border);
  border-radius: 8px;
  padding: 9px 11px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.h3crc-chart-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}
.h3crc-chart-title {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--h3c-text-strong);
}
.h3crc-chart-legend {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  font-size: 11px;
  color: var(--h3c-text-muted);
}
.h3crc-leg-dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 2px;
  margin-right: 4px;
  vertical-align: middle;
}
.h3crc-rhythm-svg {
  width: 100%;
  height: 108px;
  display: block;
}
.h3crc-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.h3crc-toolbar-lbl {
  font-size: 12px;
  font-weight: 600;
  color: var(--h3c-text-strong);
}
.h3crc-toolbar-btns {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.h3crc-cards {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.h3crc-card {
  background: var(--h3c-surface-card);
  border: 1px solid var(--h3c-border);
  border-radius: 8px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.h3crc-card.is-unchecked {
  opacity: 0.68;
  border-color: var(--h3c-border-subtle);
}
.h3crc-card.is-outlier {
  border-color: var(--h3c-warning-border);
}
.h3crc-card-top {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.h3crc-check-lbl {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-weight: 600;
  color: var(--h3c-text-strong);
  cursor: pointer;
}
.h3crc-scene-pill, .h3crc-reason-pill, .h3crc-delta-pill {
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 999px;
  white-space: nowrap;
  font-weight: 550;
}
.h3crc-scene-pill {
  background: var(--h3c-surface-elevated);
  color: var(--h3c-text);
  border: 1px solid var(--h3c-border-strong);
}
.h3crc-reason-pill {
  background: var(--h3c-accent-surface);
  color: var(--h3c-accent-text);
  border: 1px solid var(--h3b-pressed-line);
}
.h3crc-reason-pill.is-high {
  background: var(--h3c-danger-surface);
  color: var(--h3c-danger-text);
  border-color: var(--h3c-danger-surface-border);
}
.h3crc-reason-pill.is-outlier {
  background: var(--h3c-warning-surface);
  color: var(--h3c-warning-text);
  border-color: var(--h3c-warning-border);
}
.h3crc-delta-pill {
  margin-left: auto;
  background: var(--h3c-success-surface);
  color: var(--h3c-success-text);
  border: 1px solid var(--h3c-success-border);
  font-variant-numeric: tabular-nums;
}
.h3crc-summary {
  margin: 0;
  font-size: 12px;
  color: var(--h3c-text);
  line-height: 1.4;
}
.h3crc-meta-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}
.h3crc-guards {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.h3crc-guard-tag {
  font-size: 11px;
  color: var(--h3c-text-muted);
  background: var(--h3c-surface-recessed);
  border: 1px solid var(--h3c-border-subtle);
  border-radius: 4px;
  padding: 2px 6px;
}
.h3crc-audition-group {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-left: auto;
}
.h3crc-preview-slot {
  border-radius: var(--h3c-control-radius);
  overflow: hidden;
  background: var(--h3c-media-backdrop);
  border: 1px solid var(--h3c-border-strong);
  max-height: 180px;
}
.h3crc-preview-slot video {
  width: 100%;
  max-height: 180px;
  display: block;
  object-fit: contain;
  background: var(--h3c-media-bg);
}
.h3crc-empty {
  padding: 16px;
  text-align: center;
  background: var(--h3c-surface-low);
  border: 1px dashed var(--h3c-border-strong);
  border-radius: 8px;
  color: var(--h3c-text-muted);
  font-size: 12.5px;
}
.h3crc-notes-box {
  background: var(--h3c-surface-low);
  border: 1px solid var(--h3c-border);
  border-radius: 8px;
  padding: 8px 11px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.h3crc-notes-title {
  font-size: 11px;
  font-weight: 600;
  color: var(--h3c-warning-text);
}
.h3crc-note-line {
  font-size: 11.5px;
  color: var(--h3c-text-muted);
}
.h3crc-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 11px 16px;
  background: var(--h3c-surface-low);
  border-top: 1px solid var(--h3c-border);
  flex-shrink: 0;
  flex-wrap: wrap;
}
.h3crc-foot-hint {
  font-size: 11px;
  color: var(--h3c-text-muted);
}
.h3crc-foot-actions {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin-left: auto;
}
.h3crc-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 28px;
  border: 1px solid var(--h3b-line);
  background: var(--h3b-bg);
  color: var(--h3b-text);
  border-radius: var(--h3c-control-radius);
  padding: 5px 10px;
  font-family: inherit;
  font-size: 11.5px;
  font-weight: 550;
  cursor: pointer;
  white-space: nowrap;
}
.h3crc-btn svg {
  width: 13px;
  height: 13px;
  flex-shrink: 0;
}
.h3crc-btn:hover:not(:disabled) {
  background: var(--h3b-hover);
  border-color: var(--h3b-hover-line);
  color: var(--h3c-text-on-accent);
}
.h3crc-btn:disabled {
  opacity: 0.44;
  cursor: default;
}
.h3crc-btn.is-accent {
  background: var(--h3c-accent-surface);
  border-color: var(--h3b-pressed-line);
  color: var(--h3c-accent-text);
}
.h3crc-btn.is-primary {
  background: var(--h3b-accent);
  border-color: var(--h3b-accent-line);
  color: var(--h3c-text-on-accent);
  font-weight: 600;
}
.h3crc-btn.is-primary:hover:not(:disabled) {
  background: var(--h3b-accent-hover);
}
`;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = String(text);
  return node;
}

function svgEl(tag, attrs = {}) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v != null) node.setAttribute(k, String(v));
  }
  return node;
}

function ensureStyle() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head) return;
  if (document.getElementById?.(STYLE_ID)) return;
  const style = el('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function rootAncestorOf(node) {
  let cur = node;
  while (cur?.parentNode) cur = cur.parentNode;
  return cur;
}

function buildShotRhythmSvg(analysis, selectedIds) {
  const clips = Array.isArray(analysis?.clips) ? analysis.clips : [];
  const scenes = Array.isArray(analysis?.scenes) ? analysis.scenes : [];
  const width = 780;
  const height = 108;
  const padL = 28;
  const padR = 14;
  const padT = 14;
  const padB = 22;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const svg = svgEl('svg', {
    class: 'h3crc-rhythm-svg',
    viewBox: `0 0 ${width} ${height}`,
    role: 'img',
    'aria-label': 'Shot rhythm and scene tempo bar strip',
  });

  if (!clips.length) return svg;

  const maxFrames = Math.max(
    24,
    ...clips.map((c) => c.current_visible_frames),
    ...scenes.map((s) => Math.ceil((s.median_frames || 0) * (analysis.outlier_ratio_threshold || 2.2))),
  );

  const yOf = (frames) => padT + plotH - Math.min(1, Math.max(0, frames / maxFrames)) * plotH;

  // Scene median & 2.2x outlier dashed guides
  const slotW = plotW / clips.length;
  for (const scene of scenes) {
    if (!scene.clip_indices?.length) continue;
    const firstIdx = scene.clip_indices[0];
    const lastIdx = scene.clip_indices[scene.clip_indices.length - 1];
    const x1 = padL + firstIdx * slotW + 2;
    const x2 = padL + (lastIdx + 1) * slotW - 2;
    if (scene.scene_index > 0) {
      svg.append(svgEl('line', {
        x1: roundDec(padL + firstIdx * slotW, 1),
        y1: padT - 6,
        x2: roundDec(padL + firstIdx * slotW, 1),
        y2: padT + plotH + 4,
        stroke: 'var(--h3c-border-strong)',
        'stroke-width': '1',
      }));
    }
    if (scene.median_frames > 0) {
      const yMed = roundDec(yOf(scene.median_frames), 1);
      svg.append(svgEl('line', {
        x1: roundDec(x1, 1),
        y1: yMed,
        x2: roundDec(x2, 1),
        y2: yMed,
        stroke: 'var(--h3b-pressed-line)',
        'stroke-width': '1',
        'stroke-dasharray': '3 3',
      }));
      const outFrames = scene.median_frames * (analysis.outlier_ratio_threshold || 2.2);
      if (outFrames <= maxFrames) {
        const yOut = roundDec(yOf(outFrames), 1);
        svg.append(svgEl('line', {
          x1: roundDec(x1, 1),
          y1: yOut,
          x2: roundDec(x2, 1),
          y2: yOut,
          stroke: 'var(--h3c-warning-border)',
          'stroke-width': '1',
          'stroke-dasharray': '2 4',
        }));
      }
    }
  }

  const barGap = Math.min(8, Math.max(2, slotW * 0.18));
  const barW = Math.max(6, Math.min(44, slotW - barGap));
  const curvePoints = [];

  for (let i = 0; i < clips.length; i += 1) {
    const c = clips[i];
    const isSel = selectedIds.has(c.box_id) && c.frames_saved > 0;
    const effVis = isSel ? c.suggested_visible_frames : c.current_visible_frames;
    const cx = padL + i * slotW + slotW / 2;
    const bx = cx - barW / 2;

    if (isSel && c.current_visible_frames > effVis) {
      const yFull = yOf(c.current_visible_frames);
      const hFull = Math.max(2, padT + plotH - yFull);
      svg.append(svgEl('rect', {
        x: roundDec(bx, 1),
        y: roundDec(yFull, 1),
        width: roundDec(barW, 1),
        height: roundDec(hFull, 1),
        rx: '3',
        fill: 'var(--h3c-success-surface)',
        stroke: 'var(--h3c-success-border)',
        'stroke-width': '1',
        'stroke-dasharray': '2 2',
      }));
    }

    const yEff = yOf(effVis);
    const hEff = Math.max(2, padT + plotH - yEff);
    const fill = c.is_pacing_outlier
      ? (isSel ? 'var(--h3c-warning-border)' : 'var(--h3c-status-warn)')
      : (isSel ? 'var(--h3b-accent)' : 'var(--h3c-border-control)');

    const rect = svgEl('rect', {
      x: roundDec(bx, 1),
      y: roundDec(yEff, 1),
      width: roundDec(barW, 1),
      height: roundDec(hEff, 1),
      rx: '3',
      fill,
      'data-clip-bar': String(c.clip_number),
    });
    const tip = svgEl('title');
    tip.textContent = c.disabled
      ? `Clip ${c.clip_number} (Scene ${c.scene_number}): Disabled`
      : `Clip ${c.clip_number} (Scene ${c.scene_number}): ${c.current_visible_frames}f (${c.current_duration_seconds}s)`
        + (isSel ? ` -> ${effVis}f (${c.suggested_duration_seconds}s)` : '')
        + ` · ${c.pacing_ratio}x median`;
    rect.append(tip);
    svg.append(rect);

    if (!c.disabled) curvePoints.push(`${roundDec(cx, 1)},${roundDec(yEff, 1)}`);

    if (clips.length <= 24 || i % Math.ceil(clips.length / 20) === 0) {
      const lbl = svgEl('text', {
        x: roundDec(cx, 1),
        y: height - 5,
        'text-anchor': 'middle',
        fill: c.is_pacing_outlier ? 'var(--h3c-warning-text)' : 'var(--h3c-text-muted)',
        'font-size': '11',
      });
      lbl.textContent = `C${c.clip_number}`;
      svg.append(lbl);
    }
  }

  if (curvePoints.length >= 2) {
    svg.append(svgEl('polyline', {
      class: 'h3crc-tempo-curve',
      points: curvePoints.join(' '),
      fill: 'none',
      stroke: 'var(--h3c-focus-color)',
      'stroke-width': '1.5',
      'stroke-linejoin': 'round',
      'stroke-linecap': 'round',
    }));
  }

  return svg;
}

export function openRoughCutAdvisorModal({
  editor = null,
  state = null,
  status = null,
  contextFrames = null,
  speechPadFrames = DEFAULT_SPEECH_PAD_FRAMES,
  mount = null,
  dispatcher = null,
  opener = null,
  onAudition = null,
  onOpen = null,
} = {}) {
  ensureStyle();

  const getLiveState = () => editor?.state ?? state ?? { boxes: [] };
  const getLiveStatus = () => editor?.status ?? status ?? null;
  const getStatusOf = () => (typeof editor?.statusOf === 'function' ? (b) => editor.statusOf(b) : null);
  const resolvedCtx = contextFrames ?? (typeof editor?.host?.context === 'function' ? editor.host.context() : DEFAULT_CONTEXT_FRAMES);

  let currentPadFrames = Math.max(0, Math.min(48, Math.trunc(Number(speechPadFrames) || DEFAULT_SPEECH_PAD_FRAMES)));
  let analysis = analyzeSequencePacing(getLiveState(), getLiveStatus(), {
    contextFrames: resolvedCtx,
    speechPadFrames: currentPadFrames,
    statusOf: getStatusOf(),
  });
  let selectedIds = new Set(analysis.opportunities.map((o) => o.box_id));

  const resolvedMount = mount
    ?? opener?.closest?.('.h3cx-studio')
    ?? editor?.expandedTimeline?.root?.closest?.('.h3cx-studio')
    ?? editor?.root?.closest?.('.h3cx-studio')
    ?? (typeof document !== 'undefined' ? document.body : null);

  const restoreFocus = opener ?? (typeof document !== 'undefined' ? document.activeElement : null);
  const titleId = `h3crc-title-${++dialogSeq}`;
  const dialog = el('dialog', 'h3c-dialog h3crc-dialog');
  dialog.setAttribute('data-h3c-surface', '');
  dialog.setAttribute('aria-labelledby', titleId);
  dialog.setAttribute('closedby', 'any');
  dialog.tabIndex = -1;

  // Header
  const head = el('div', 'h3crc-head');
  const titleWrap = el('div', 'h3crc-title-wrap');
  const titleEl = el('h1', 'h3crc-title');
  titleEl.id = titleId;
  titleEl.append(icon('scissors'), el('span', null, 'Rough-Cut Pacing & Trim Advisor'));
  const subtitleEl = el(
    'p',
    'h3crc-subtitle',
    'Zero-GPU non-destructive trim & rhythm analysis · preserves dialogue word boundaries & 17f continuation carry',
  );
  titleWrap.append(titleEl, subtitleEl);

  const headRight = el('div', 'h3crc-head-right');
  const padLabel = el('label', 'h3crc-pad-ctrl');
  padLabel.append(el('span', null, 'Speech pad'));
  const padInput = el('input', 'h3crc-pad-input');
  padInput.type = 'number';
  padInput.min = '0';
  padInput.max = '48';
  padInput.step = '1';
  padInput.value = String(currentPadFrames);
  padInput.setAttribute('aria-label', 'Speech pad frames');
  padLabel.append(padInput, el('span', null, 'f'));

  const closeBtn = el('button', 'h3crc-close');
  closeBtn.type = 'button';
  closeBtn.dataset.action = 'close-rough-cut';
  closeBtn.setAttribute('aria-label', 'Close Rough-Cut Advisor');
  closeBtn.title = 'Close (Esc)';
  closeBtn.append(icon('close'));
  headRight.append(padLabel, closeBtn);
  head.append(titleWrap, headRight);

  // Body sections
  const bodyEl = el('div', 'h3crc-body');
  const kpisEl = el('div', 'h3crc-kpis');
  const chartBox = el('div', 'h3crc-chart-box');
  const toolbarEl = el('div', 'h3crc-toolbar');
  const cardsEl = el('div', 'h3crc-cards');
  const notesEl = el('div', 'h3crc-notes-box');
  bodyEl.append(kpisEl, chartBox, toolbarEl, cardsEl, notesEl);

  // Footer
  const foot = el('div', 'h3crc-foot');
  const footHint = el('span', 'h3crc-foot-hint', 'Non-destructive trim_in / trim_out · 0 GPU re-renders · Single Ctrl+Z undo');
  const footActions = el('div', 'h3crc-foot-actions');
  const cancelBtn = el('button', 'h3crc-btn', 'Cancel');
  cancelBtn.type = 'button';
  cancelBtn.dataset.action = 'cancel-rough-cut';
  const applyBtn = el('button', 'h3crc-btn is-primary', 'Apply Selected Trims');
  applyBtn.type = 'button';
  applyBtn.dataset.action = 'apply-rough-cut';
  footActions.append(cancelBtn, applyBtn);
  foot.append(footHint, footActions);

  dialog.append(head, bodyEl, foot);

  let activeInlineVideo = null;
  let activeInlineSlot = null;

  const stopInlineAudition = () => {
    if (activeInlineVideo) {
      try { activeInlineVideo.pause?.(); } catch { /* ignore */ }
      try { activeInlineVideo.removeAttribute?.('src'); activeInlineVideo.load?.(); } catch { /* ignore */ }
      activeInlineVideo.remove?.();
      activeInlineVideo = null;
    }
    if (activeInlineSlot) {
      activeInlineSlot.hidden = true;
      activeInlineSlot.replaceChildren();
      activeInlineSlot = null;
    }
  };

  const triggerAudition = (opp, mode, previewSlot) => {
    stopInlineAudition();
    const region = mode === 'tightened' ? opp.tightened_region : opp.before_region;
    const tIn = mode === 'tightened' ? opp.suggested_trim_in : opp.current_trim_in;
    const tOut = mode === 'tightened' ? opp.suggested_trim_out : opp.current_trim_out;
    const liveState = getLiveState();
    const box = liveState?.boxes?.[opp.clip_index];
    const directSt = box && typeof editor?.statusOf === 'function' ? editor.statusOf(box) : null;
    const boxSt = isRecord(directSt)
      ? directSt
      : (resolveStatusMaps(liveState?.boxes ?? [], getLiveStatus(), getStatusOf()).boxStatusById.get(opp.box_id) ?? null);
    const videoFile = boxSt?.video?.file ?? null;
    const canInline = Boolean(videoFile && typeof editor?.host?.viewUrl === 'function' && previewSlot);

    if (canInline) {
      const vid = el('video');
      vid.src = editor.host.viewUrl(videoFile);
      vid.controls = true;
      vid.autoplay = true;
      vid.playsInline = true;
      const inSec = tIn / analysis.fps;
      const outSec = tOut / analysis.fps;
      const seekIn = () => { try { vid.currentTime = inSec; } catch { /* ignore */ } };
      if ((vid.readyState ?? 0) >= 1) seekIn();
      else vid.addEventListener('loadedmetadata', seekIn, { once: true });
      vid.addEventListener('timeupdate', () => {
        if (activeInlineVideo !== vid) return;
        if ((Number(vid.currentTime) || 0) >= outSec - 0.01) {
          try { vid.pause?.(); vid.currentTime = inSec; } catch { /* ignore */ }
        }
      });
      previewSlot.replaceChildren(vid);
      previewSlot.hidden = false;
      vid.play?.()?.catch?.(() => {});
      activeInlineVideo = vid;
      activeInlineSlot = previewSlot;
    }

    const isExpandedActive = Boolean(editor?.expandedTimeline?.active);
    const insideStudio = Boolean(dialog.closest?.('.h3cx-studio'));
    const detail = {
      start: region.start,
      end: region.end,
      view: 'full',
      loop: false,
      inline: Boolean(canInline || isExpandedActive),
      mode,
      boxId: opp.box_id,
      clipIndex: opp.clip_index,
      trim_in: tIn,
      trim_out: tOut,
    };

    onAudition?.(detail);
    const shouldBubble = !(canInline && insideStudio && !isExpandedActive);
    const makeEv = () => new CustomEvent('h3c-play-region', { bubbles: shouldBubble, detail });
    dialog.dispatchEvent(makeEv());
    if (shouldBubble && dispatcher && dispatcher !== dialog && rootAncestorOf(dispatcher) !== rootAncestorOf(dialog)) {
      dispatcher.dispatchEvent(makeEv());
    }
  };

  const renderSummaryAndChart = () => {
    const sum = summarizeSelectedTrims(analysis, selectedIds);
    const pm = analysis.pacing_metrics;
    const readOnly = Boolean(editor?.readOnly?.length || editor?.promptDraftsReady?.() === false);

    // KPI 1: Frames & Seconds Saved
    const kpiSave = el('div', 'h3crc-kpi');
    kpiSave.append(
      el('span', 'h3crc-kpi-lbl', 'Selected Tighten Savings'),
      el('span', `h3crc-kpi-val${sum.frames_saved > 0 ? ' is-saving' : ''}`, `${sum.frames_saved}f (${sum.seconds_saved.toFixed(2)} s)`),
      el('span', 'h3crc-kpi-sub', `${sum.total_seconds.toFixed(2)} s → ${sum.tightened_total_seconds.toFixed(2)} s`),
    );

    // KPI 2: ASL
    const kpiAsl = el('div', 'h3crc-kpi');
    kpiAsl.append(
      el('span', 'h3crc-kpi-lbl', 'Average Shot Length (ASL)'),
      el('span', 'h3crc-kpi-val', `${pm.asl_seconds.toFixed(2)} s → ${sum.tightened_asl_seconds.toFixed(2)} s`),
      el('span', 'h3crc-kpi-sub', `${pm.asl_frames}f → ${sum.tightened_asl_frames}f across ${pm.shot_count} ${pm.shot_count === 1 ? 'shot' : 'shots'}`),
    );

    // KPI 3: Cuts / Minute
    const kpiTempo = el('div', 'h3crc-kpi');
    kpiTempo.append(
      el('span', 'h3crc-kpi-lbl', 'Sequence Tempo'),
      el('span', 'h3crc-kpi-val', `${pm.cuts_per_minute.toFixed(1)} → ${sum.tightened_cuts_per_minute.toFixed(1)} cuts/min`),
      el('span', 'h3crc-kpi-sub', `${pm.scene_count} ${pm.scene_count === 1 ? 'scene' : 'scenes'} · median ${pm.sequence_median_frames}f`),
    );

    // KPI 4: Safety & Outliers
    const speechProtectedCount = analysis.clips.filter((c) => c.speech_protected).length;
    const kpiSafe = el('div', 'h3crc-kpi');
    kpiSafe.append(
      el('span', 'h3crc-kpi-lbl', 'Dialogue & Carry Guards'),
      el('span', 'h3crc-kpi-val', `${currentPadFrames}f speech pad · 17f carry`),
      el('span', 'h3crc-kpi-sub', `${speechProtectedCount} dialogue ${speechProtectedCount === 1 ? 'clip' : 'clips'} · ${pm.outlier_count} ${pm.outlier_count === 1 ? 'outlier' : 'outliers'}`),
    );
    kpisEl.replaceChildren(kpiSave, kpiAsl, kpiTempo, kpiSafe);

    // Shot Rhythm SVG Chart
    const chartHead = el('div', 'h3crc-chart-head');
    chartHead.append(el('span', 'h3crc-chart-title', 'Shot Rhythm & Scene Tempo Profile'));
    const legend = el('div', 'h3crc-chart-legend');
    const makeLeg = (color, label) => {
      const item = el('span');
      const dot = el('span', 'h3crc-leg-dot');
      dot.style.background = color;
      item.append(dot, el('span', null, label));
      return item;
    };
    legend.append(
      makeLeg('var(--h3b-accent)', 'Tightened'),
      makeLeg('var(--h3c-success-border)', 'Trimmed frames'),
      makeLeg('var(--h3c-status-warn)', `Outlier (>${analysis.outlier_ratio_threshold}x median)`),
    );
    chartHead.append(legend);
    chartBox.replaceChildren(chartHead, buildShotRhythmSvg(analysis, selectedIds));

    // Apply button state
    applyBtn.disabled = readOnly || sum.selected_count === 0;
    applyBtn.textContent = sum.selected_count > 0
      ? `Apply Selected Trims (${sum.selected_count})`
      : 'Apply Selected Trims';
  };

  const renderCards = () => {
    stopInlineAudition();
    const opps = analysis.opportunities;

    if (!opps.length) {
      toolbarEl.hidden = true;
      toolbarEl.replaceChildren();
      cardsEl.replaceChildren(
        el(
          'div',
          'h3crc-empty',
          'Sequence pacing is tight — no frozen cut seams, unprotected dead-air holds, or safe non-destructive trim opportunities found.',
        ),
      );
    } else {
      toolbarEl.hidden = false;
      const countLbl = el(
        'span',
        'h3crc-toolbar-lbl',
        `${selectedIds.size} of ${opps.length} trim ${opps.length === 1 ? 'opportunity' : 'opportunities'} selected`,
      );
      const tbBtns = el('div', 'h3crc-toolbar-btns');
      const cardRefs = [];
      const syncSelectionUi = () => {
        countLbl.textContent = `${selectedIds.size} of ${opps.length} trim ${opps.length === 1 ? 'opportunity' : 'opportunities'} selected`;
        selAllBtn.disabled = selectedIds.size === opps.length;
        clrAllBtn.disabled = selectedIds.size === 0;
        for (const ref of cardRefs) {
          const on = selectedIds.has(ref.boxId);
          ref.cb.checked = on;
          ref.card.classList.toggle('is-unchecked', !on);
        }
        renderSummaryAndChart();
      };

      const selAllBtn = el('button', 'h3crc-btn', 'Select all');
      selAllBtn.type = 'button';
      selAllBtn.dataset.action = 'select-all-trims';
      selAllBtn.disabled = selectedIds.size === opps.length;
      selAllBtn.addEventListener('click', () => {
        selectedIds = new Set(opps.map((o) => o.box_id));
        syncSelectionUi();
      });
      const clrAllBtn = el('button', 'h3crc-btn', 'Clear all');
      clrAllBtn.type = 'button';
      clrAllBtn.dataset.action = 'clear-all-trims';
      clrAllBtn.disabled = selectedIds.size === 0;
      clrAllBtn.addEventListener('click', () => {
        selectedIds = new Set();
        syncSelectionUi();
      });
      tbBtns.append(selAllBtn, clrAllBtn);
      toolbarEl.replaceChildren(countLbl, tbBtns);

      const cardNodes = opps.map((opp) => {
        const checked = selectedIds.has(opp.box_id);
        const card = el(
          'div',
          `h3crc-card${checked ? '' : ' is-unchecked'}${opp.is_pacing_outlier ? ' is-outlier' : ''}`,
        );
        card.dataset.boxId = opp.box_id;
        card.dataset.clipIndex = String(opp.clip_index);

        const top = el('div', 'h3crc-card-top');
        const checkLbl = el('label', 'h3crc-check-lbl');
        const cb = el('input', 'h3crc-card-toggle');
        cb.type = 'checkbox';
        cb.checked = checked;
        cb.dataset.boxId = opp.box_id;
        cb.setAttribute('aria-label', `Include Clip ${opp.clip_number} trim`);
        cardRefs.push({ boxId: opp.box_id, card, cb });
        cb.addEventListener('change', () => {
          if (cb.checked) selectedIds.add(opp.box_id);
          else selectedIds.delete(opp.box_id);
          syncSelectionUi();
        });
        checkLbl.append(cb, el('span', null, `Clip ${opp.clip_number}`));
        top.append(checkLbl, el('span', 'h3crc-scene-pill', `Scene ${opp.scene_number}`));

        for (const r of opp.reasons) {
          const pillCls = r === 'seam_freeze'
            ? 'h3crc-reason-pill is-high'
            : (r === 'pacing_outlier' ? 'h3crc-reason-pill is-outlier' : 'h3crc-reason-pill');
          const txt = r === 'pacing_outlier'
            ? `Outlier ${opp.pacing_ratio.toFixed(1)}x`
            : (REASON_LABELS[r] || r.replaceAll('_', ' '));
          top.append(el('span', pillCls, txt));
        }

        const isRev = clipReverseOf(getLiveState()?.boxes?.[opp.clip_index]);
        const trimParts = [];
        if (opp.head_trim_frames > 0) trimParts.push(isRev ? `out -${opp.head_trim_frames}f` : `in +${opp.head_trim_frames}f`);
        if (opp.tail_trim_frames > 0) trimParts.push(isRev ? `in +${opp.tail_trim_frames}f` : `out -${opp.tail_trim_frames}f`);
        const deltaTxt = `-${opp.frames_saved}f (-${opp.seconds_saved.toFixed(2)}s) · ${opp.current_visible_frames}f → ${opp.suggested_visible_frames}f (${trimParts.join(', ')})`;
        top.append(el('span', 'h3crc-delta-pill', deltaTxt));

        const summaryP = el('p', 'h3crc-summary', opp.summary);

        const previewSlot = el('div', 'h3crc-preview-slot');
        previewSlot.hidden = true;

        const metaRow = el('div', 'h3crc-meta-row');
        const guardsWrap = el('div', 'h3crc-guards');
        for (const note of opp.safety_notes) {
          guardsWrap.append(el('span', 'h3crc-guard-tag', note));
        }

        const auditionGroup = el('div', 'h3crc-audition-group');
        const beforeBtn = el('button', 'h3crc-btn');
        beforeBtn.type = 'button';
        beforeBtn.dataset.action = 'audition-before';
        beforeBtn.dataset.boxId = opp.box_id;
        beforeBtn.title = `Play current untrimmed clip (${opp.before_region.start.toFixed(2)}s – ${opp.before_region.end.toFixed(2)}s)`;
        beforeBtn.append(icon('play'), el('span', null, 'Audition Before'));
        beforeBtn.addEventListener('click', () => triggerAudition(opp, 'before', previewSlot));

        const tightBtn = el('button', 'h3crc-btn is-accent');
        tightBtn.type = 'button';
        tightBtn.dataset.action = 'audition-tightened';
        tightBtn.dataset.boxId = opp.box_id;
        tightBtn.title = `Play tightened preview (${opp.tightened_region.start.toFixed(2)}s – ${opp.tightened_region.end.toFixed(2)}s)`;
        tightBtn.append(icon('play'), el('span', null, 'Audition Tightened'));
        tightBtn.addEventListener('click', () => triggerAudition(opp, 'tightened', previewSlot));

        auditionGroup.append(beforeBtn, tightBtn);
        metaRow.append(guardsWrap, auditionGroup);

        card.append(top, summaryP, metaRow, previewSlot);
        return card;
      });
      cardsEl.replaceChildren(...cardNodes);
    }

    const protectedOutliers = analysis.pacing_outliers.filter((o) => !o.trimmable);
    if (protectedOutliers.length > 0) {
      notesEl.hidden = false;
      const lines = [el('span', 'h3crc-notes-title', 'Protected Pacing Outliers (Kept Intact)')];
      for (const out of protectedOutliers) {
        lines.push(el('div', 'h3crc-note-line', `Clip ${out.clip_number} (Scene ${out.scene_number}): ${out.summary}`));
      }
      notesEl.replaceChildren(...lines);
    } else {
      notesEl.hidden = true;
      notesEl.replaceChildren();
    }
  };

  const renderAll = () => {
    renderSummaryAndChart();
    renderCards();
  };

  padInput.addEventListener('change', () => {
    const val = Number(padInput.value);
    currentPadFrames = Number.isFinite(val) ? Math.max(0, Math.min(48, Math.round(val))) : DEFAULT_SPEECH_PAD_FRAMES;
    padInput.value = String(currentPadFrames);
    const prevUnchecked = new Set(
      analysis.opportunities.filter((o) => !selectedIds.has(o.box_id)).map((o) => o.box_id),
    );
    analysis = analyzeSequencePacing(getLiveState(), getLiveStatus(), {
      contextFrames: resolvedCtx,
      speechPadFrames: currentPadFrames,
      statusOf: getStatusOf(),
    });
    selectedIds = new Set(
      analysis.opportunities.filter((o) => !prevUnchecked.has(o.box_id)).map((o) => o.box_id),
    );
    renderAll();
  });

  renderAll();

  return new Promise((resolve) => {
    let settled = false;
    const focusManager = createModalFocusManager({
      container: dialog,
      initialFocus: () => (applyBtn.disabled ? cancelBtn : applyBtn),
      restoreFocus: false,
    });
    const winTarget = typeof globalThis.window !== 'undefined' && globalThis.window && globalThis.window !== document
      ? globalThis.window
      : null;
    const docTarget = typeof document !== 'undefined' ? document : null;

    const finish = (result) => {
      if (settled) return;
      settled = true;
      focusManager.deactivate({ restoreFocus: false });
      stopInlineAudition();
      winTarget?.removeEventListener?.('keydown', onCaptureKeyDown, true);
      docTarget?.removeEventListener?.('keydown', onCaptureKeyDown, true);
      if (dialog.open) {
        if (typeof dialog.close === 'function') dialog.close();
        else dialog.open = false;
      }
      dialog.returnValue = '';
      dialog.remove();
      restoreFocus?.focus?.();
      resolve(result);
    };

    function onCaptureKeyDown(event) {
      if (settled || !dialog.open) return;
      if (event.key === 'Escape') {
        event.preventDefault?.();
        event.stopImmediatePropagation?.();
        event.stopPropagation?.();
        finish({ action: 'cancel' });
        return;
      }
      const tgt = event.target;
      const outsideDialog = !tgt
        || tgt === docTarget
        || tgt === winTarget
        || (docTarget && (tgt === docTarget.body || tgt === docTarget.documentElement))
        || (typeof dialog.contains === 'function' && !dialog.contains(tgt));
      if (outsideDialog) {
        event.stopImmediatePropagation?.();
        event.stopPropagation?.();
        const key = String(event.key || '');
        const lower = key.toLowerCase();
        if (
          key === ' '
          || key === 'Spacebar'
          || key === 'Backspace'
          || key === 'Delete'
          || key === 'Enter'
          || key.startsWith('Arrow')
          || lower === 'k'
          || lower === 's'
          || lower === 'j'
          || lower === 'l'
          || lower === 'i'
          || lower === 'o'
          || ((event.ctrlKey || event.metaKey) && (lower === 'z' || lower === 'y'))
        ) {
          event.preventDefault?.();
        }
        dialog.focus?.({ preventScroll: true });
      }
    }

    winTarget?.addEventListener?.('keydown', onCaptureKeyDown, true);
    docTarget?.addEventListener?.('keydown', onCaptureKeyDown, true);

    closeBtn.addEventListener('click', () => finish({ action: 'cancel' }));
    cancelBtn.addEventListener('click', () => finish({ action: 'cancel' }));

    applyBtn.addEventListener('click', () => {
      if (applyBtn.disabled) return;
      const chosen = analysis.opportunities.filter((o) => selectedIds.has(o.box_id));
      if (!chosen.length) return;
      const targetState = getLiveState();
      const outcome = applyRoughCutTrims(targetState, chosen, {
        editor,
        inPlace: !editor && isRecord(state),
      });
      const summary = summarizeSelectedTrims(analysis, selectedIds);
      finish({
        action: 'apply',
        applied: outcome.applied,
        frames_saved: summary.frames_saved,
        seconds_saved: summary.seconds_saved,
        speech_pad_frames: currentPadFrames,
      });
    });

    dialog.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault?.();
        event.stopImmediatePropagation?.();
        event.stopPropagation?.();
        finish({ action: 'cancel' });
        return;
      }
      if (event.target === dialog) {
        const k = String(event.key || '');
        const low = k.toLowerCase();
        if (k === ' ' || k === 'Backspace' || k === 'Delete' || ((event.ctrlKey || event.metaKey) && (low === 'z' || low === 'y'))) {
          event.preventDefault?.();
        }
      }
      event.stopPropagation?.();
    });

    dialog.addEventListener('cancel', (event) => {
      event.preventDefault?.();
      event.stopImmediatePropagation?.();
      event.stopPropagation?.();
      finish({ action: 'cancel' });
    });

    dialog.addEventListener('close', () => {
      finish({ action: 'cancel' });
    });

    // Fallback light-dismiss where <dialog closedby="any"> is unsupported (Safari / fake_dom).
    if (!('closedBy' in (globalThis.HTMLDialogElement?.prototype ?? {}))) {
      dialog.addEventListener('click', (event) => {
        if (event.target !== dialog) return;
        if (typeof dialog.getBoundingClientRect === 'function') {
          const r = dialog.getBoundingClientRect();
          if (r && r.width > 0 && r.height > 0 && isNum(event.clientX) && isNum(event.clientY)) {
            const inside = event.clientY >= r.top && event.clientY <= r.top + r.height
              && event.clientX >= r.left && event.clientX <= r.left + r.width;
            if (inside) return;
          }
        }
        finish({ action: 'cancel' });
      });
    }

    resolvedMount?.append?.(dialog);
    if (typeof dialog.showModal === 'function') {
      try { dialog.showModal(); } catch { dialog.open = true; }
    } else {
      dialog.open = true;
    }
    focusManager.activate({ focus: false });
    onOpen?.(() => finish({ action: 'cancel' }));
    (applyBtn.disabled ? cancelBtn : applyBtn).focus?.();
  });
}
