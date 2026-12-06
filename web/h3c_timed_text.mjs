// Exact transcript import and source/movie clocks; mirrors h3_continuity/timed_text.py.
import { FPS, resolvedAudio } from './h3c_timeline_model.mjs?v=3734c7e02e96';
import {coalesceWindows} from './h3c_audio_windows.mjs?v=31dcd8454416';

function error(field, message) {
  return new Error(`timed_text.${field} ${message}`);
}

function object(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function number(value, field, positive = false) {
  if (typeof value !== 'number' || !Number.isFinite(value)) throw error(field, 'must be a finite number');
  if (value < 0 || (positive && value === 0)) throw error(field, positive ? 'must be positive' : 'must be nonnegative');
  return value;
}

export function validateTimedText(value) {
  if (value == null) return null;
  if (!object(value)) throw error('attachment', 'must be an object');
  if (value.version !== 1) throw error('version', 'must be 1');
  for (const key of ['source_name', 'direction']) {
    if (typeof value[key] !== 'string') throw error(key, 'must be text');
  }
  for (const key of ['source_sha256', 'audio_sha256']) {
    if (key === 'audio_sha256' && !(key in value)) continue;
    if (typeof value[key] !== 'string' || !/^[0-9a-fA-F]{64}$/.test(value[key])) throw error(key, 'must be a SHA-256 hex digest');
  }
  for (const key of ['enabled', 'sync_audio']) {
    if (typeof value[key] !== 'boolean') throw error(key, 'must be a boolean');
  }
  if ('mode' in value && value.mode !== 'lettering' && value.mode !== 'lyrics') {
    throw error('mode', "must be 'lettering' or 'lyrics'");
  }
  if ('granularity' in value && value.granularity !== 'phrase' && value.granularity !== 'word') {
    throw error('granularity', "must be 'phrase' or 'word'");
  }
  if ('only_when_vocals_on_screen' in value && typeof value.only_when_vocals_on_screen !== 'boolean') {
    throw error('only_when_vocals_on_screen', 'must be a boolean');
  }
  if (typeof value.audio_slot !== 'string' || !/^audio[1-9]\d*$/.test(value.audio_slot)) throw error('audio_slot', 'must be a canonical audio slot such as audio1 or audio4');
  for (const key of ['start', 'source_start', 'duration']) number(value[key], key, key === 'duration');
  for (const key of ['cues', 'words']) {
    if (key === 'words' && !(key in value)) continue;
    if (!Array.isArray(value[key])) throw error(key, 'must be a list');
    const ids = new Set();
    value[key].forEach((item, index) => {
      const field = `${key}[${index}]`;
      if (!object(item)) throw error(field, 'must be an object');
      if (typeof item.id !== 'string' || !item.id || ids.has(item.id)) throw error(`${field}.id`, 'must be unique nonempty text');
      ids.add(item.id);
      if (typeof item.text !== 'string') throw error(`${field}.text`, 'must be text');
      const token = /<\/?d>|<\|[^>]*\|>|<\/?(?:scenetrans|cutoff)>/.exec(item.text)?.[0];
      if (token) throw error(`${field}.text`, `contains unsupported H3 control token ${token}`);
      const start = number(item.start, `${field}.start`);
      const end = number(item.end, `${field}.end`);
      if (end <= start) throw error(`${field}.end`, 'must be after start');
    });
  }
  return structuredClone(value);
}

function items(raw, prefix) {
  if (!Array.isArray(raw)) throw error(prefix, 'must be a list');
  return raw.map((item, index) => {
    if (!object(item)) throw error(`${prefix}[${index}]`, 'must be an object');
    let { start, end } = item;
    if ('timestamp' in item) {
      if (!Array.isArray(item.timestamp) || item.timestamp.length !== 2) throw error(`${prefix}[${index}].timestamp`, 'must contain start and end');
      [start, end] = item.timestamp;
    }
    const text = 'word' in item ? item.word : 'text' in item ? item.text : item.value;
    return {id: `${prefix}${index + 1}`, start, end, text};
  });
}

export function importWhisper(data, sourceName, sourceSha256, options = {}) {
  let cues, words = [];
  if (Array.isArray(data)) cues = items(data, 'cue');
  else if (object(data)) {
    if ('words' in data) words = items(data.words, 'word');
    if ('segments' in data) {
      cues = items(data.segments, 'cue');
      if (!('words' in data)) {
        const nested = [];
        for (const segment of data.segments) {
          if ('words' in segment) {
            if (!Array.isArray(segment.words)) throw error('words', 'must be a list');
            for (const word of segment.words) nested.push(word);
          }
        }
        words = items(nested, 'word');
      }
    } else if ('chunks' in data) cues = items(data.chunks, 'cue');
    else if ('words' in data) cues = items(data.words, 'cue');
    else throw error('import', 'needs segments, chunks, words or a timing array');
  } else throw error('import', 'must be an object or timing array');
  if (!cues.length && !words.length) throw error('import', 'contains no timed text');
  const syncAudio = options.syncAudio === true;
  const audioSlot = options.audioSlot || 'audio1';
  const value = validateTimedText({version:1, source_name:sourceName, source_sha256:sourceSha256,
    enabled:true, audio_slot:audioSlot, sync_audio:syncAudio, start:0, source_start:0,
    duration:1, direction:'', cues, ...(words.length ? {words} : {}),
    ...(options.mode ? {mode: options.mode} : {}),
    ...(options.granularity ? {granularity: options.granularity} : {}),
    ...(typeof options.onlyWhenVocalsOnScreen === 'boolean' ? {only_when_vocals_on_screen: options.onlyWhenVocalsOnScreen} : {})});
  value.duration = cues.concat(words).reduce((end, item) => Math.max(end, item.end), 0);
  return value;
}

const LRC_TIME = /\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]/g;
const SRT_TIME = /(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2})[,.](\d{3})/;
const LYRICS_TAG = /<\|lyrics_start\|>[\s\S]*?<\|lyrics_end\|>/g;

export function parseLrc(text) {
  const entries = [];
  for (const rawLine of String(text ?? '').split(/\r?\n/)) {
    const times = [];
    let match;
    LRC_TIME.lastIndex = 0;
    while ((match = LRC_TIME.exec(rawLine)) !== null) {
      const min = Number(match[1]);
      const sec = Number(match[2]);
      const fracRaw = match[3] ?? '0';
      const frac = Number(fracRaw) / (fracRaw.length === 3 ? 1000 : fracRaw.length === 2 ? 100 : 10);
      times.push(min * 60 + sec + frac);
    }
    if (!times.length) continue;
    const words = rawLine.replace(LRC_TIME, '').trim();
    if (!words) continue;
    for (const start of times) entries.push({start, text: words});
  }
  entries.sort((a, b) => a.start - b.start);
  return entries.map((item, idx) => {
    const nextStart = entries[idx + 1]?.start;
    const end = nextStart != null && nextStart > item.start + 0.05
      ? nextStart
      : item.start + 3.0;
    return {id: `cue${idx + 1}`, start: Number(item.start.toFixed(3)), end: Number(end.toFixed(3)), text: item.text};
  });
}

export function parseSrt(text) {
  const cues = [];
  const blocks = String(text ?? '').trim().split(/\r?\n\s*\r?\n/);
  for (const block of blocks) {
    const lines = block.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
    const timeIdx = lines.findIndex((l) => SRT_TIME.test(l));
    if (timeIdx < 0) continue;
    const m = SRT_TIME.exec(lines[timeIdx]);
    const start = Number(m[1]) * 3600 + Number(m[2]) * 60 + Number(m[3]) + Number(m[4]) / 1000;
    const end = Number(m[5]) * 3600 + Number(m[6]) * 60 + Number(m[7]) + Number(m[8]) / 1000;
    const words = lines.slice(timeIdx + 1).join(' ').replace(/<[^>]+>/g, '').trim();
    if (!words || end <= start) continue;
    cues.push({id: `cue${cues.length + 1}`, start: Number(start.toFixed(3)), end: Number(end.toFixed(3)), text: words});
  }
  return cues;
}

export function importLyrics(rawText, sourceName, sourceSha256, options = {}) {
  const lower = String(sourceName ?? '').toLowerCase();
  const trimmed = String(rawText ?? '').trim();
  if (lower.endsWith('.json') || (!lower.endsWith('.lrc') && !lower.endsWith('.srt') && trimmed.startsWith('{'))) {
    return importWhisper(JSON.parse(trimmed), sourceName, sourceSha256, options);
  }
  const cues = lower.endsWith('.srt') || SRT_TIME.test(trimmed) ? parseSrt(trimmed) : parseLrc(trimmed);
  if (!cues.length) throw error('import', 'contains no timed lyric lines');
  const duration = cues.reduce((max, item) => Math.max(max, item.end), 0);
  return validateTimedText({
    version: 1,
    source_name: sourceName,
    source_sha256: sourceSha256,
    enabled: true,
    audio_slot: options.audioSlot || 'audio1',
    sync_audio: options.syncAudio === true,
    start: 0,
    source_start: 0,
    duration,
    direction: '',
    cues,
    ...(options.mode ? {mode: options.mode} : {}),
    ...(options.granularity ? {granularity: options.granularity} : {}),
    ...(typeof options.onlyWhenVocalsOnScreen === 'boolean' ? {only_when_vocals_on_screen: options.onlyWhenVocalsOnScreen} : {}),
  });
}

export function formatSecLabel(ms) {
  const sec = (Number(ms) || 0) / 1000;
  return `${sec.toFixed(2).replace(/\.?0+$/, '') || '0'}s`;
}

export function sliceTimedLyricsForBox(timedText, audioClips, boxStartSec, durationFrames, {carried = 0, placements = null} = {}) {
  const win = projectTimedText(timedText, audioClips ?? [], boxStartSec, durationFrames, carried, placements);
  const granularity = timedText?.granularity ?? 'phrase';
  const items = granularity === 'word' && win.words?.length ? win.words : win.cues;
  return items
    .filter((item) => !item.replay_only && String(item.text ?? '').trim())
    .map((item) => ({
      id: item.id,
      text: String(item.text).trim(),
      clip_start_ms: item.clip_start_ms ?? item.start_ms,
      clip_end_ms: item.clip_end_ms ?? item.end_ms,
      start_ms: item.start_ms,
      end_ms: item.end_ms,
      continuing: Boolean(item.continuing),
    }));
}

export function formatClipLocalLyricsPrompt(timedCues) {
  if (!timedCues?.length) return '';
  return timedCues
    .map((cue) => {
      const label = cue.continuing
        ? 'continuing'
        : `${formatSecLabel(cue.clip_start_ms)}-${formatSecLabel(cue.clip_end_ms)}`;
      return `[${label}] <|lyrics_start|>${cue.text}<|lyrics_end|>`;
    })
    .join(' ');
}

export function sliceLyricsForBox(timedText, audioClips, boxStartSec, durationSec) {
  if (!timedText?.cues?.length) return [];
  const effective = textClock(timedText, audioClips ?? []);
  if (!effective.resolved) return [];
  const srcStart = Number(effective.source_start) || 0;
  const srcEnd = srcStart + Math.max(0, Number(effective.duration) || 0);
  const boxEndSec = boxStartSec + durationSec;
  const matched = [];
  for (const cue of timedText.cues) {
    const cStart = Math.max(Number(cue.start) || 0, srcStart);
    const cEnd = Math.min(Number(cue.end) || 0, srcEnd);
    if (cEnd <= cStart) continue;
    const start = effective.start + (cStart - srcStart);
    const end = effective.start + (cEnd - srcStart);
    if (end > boxStartSec + 1e-4 && start < boxEndSec - 1e-4) {
      const words = String(cue.text ?? '').trim();
      if (words) matched.push(words);
    }
  }
  return matched;
}

export function applyLyricsToBox(box, lines, {vocalsOnScreen = true} = {}) {
  const words = (lines ?? []).map((s) => String(s ?? '').trim()).filter(Boolean).join(' ');
  const current = String(box.prompt ?? '');
  if (!vocalsOnScreen || !words) {
    box.prompt = current.replace(LYRICS_TAG, '').replace(/[ \t]{2,}/g, ' ').trim();
    delete box.vocals_on_screen;
    return false;
  }
  const tag = `<|lyrics_start|>${words}<|lyrics_end|>`;
  if (LYRICS_TAG.test(current)) {
    box.prompt = current.replace(LYRICS_TAG, tag);
  } else {
    box.prompt = current.trim() ? `${current.trim()} ${tag}` : tag;
  }
  box.vocals_on_screen = true;
  return true;
}

export function textClock(value, audioClips, placements = null) {
  if (value == null) return {start:0, source_start:0, duration:0, resolved:false};
  const lane = value.sync_audio ? audioClips.find(clip => clip.slot === value.audio_slot) : value;
  const source = lane ?? value;
  return {start:source.start, source_start:source.source_start, duration:source.duration, resolved:!!lane,
    ...(value.sync_audio && source.box_windows ? {box_windows:structuredClone(source.box_windows),
      ...(placements ? {placements:placements.filter(w=>w.slot===value.audio_slot)} : {})} : {})};
}

function ranges(items, effective, sourceStart, sourceEnd) {
  const result = [];
  for (const item of items) {
    const start = Math.max(item.start, sourceStart), end = Math.min(item.end, sourceEnd);
    if (start < end) result.push({id:item.id, text:item.text, source_start:start, source_end:end,
      movie_start:effective.start + (start - effective.source_start), movie_end:effective.start + (end - effective.source_start)});
  }
  return result;
}

function milliseconds(seconds) { return Math.round(seconds * 1000); }

export function projectTimedText(value, audioClips, boxStart, frames, carried = 0, placements = null) {
  const effective = textClock(value, audioClips);
  const origin = boxStart - carried / FPS;
  const result = {direction:value?.direction ?? '', resolved:effective.resolved,
    mode:value?.mode ?? 'lettering', granularity:value?.granularity ?? 'phrase',
    only_when_vocals_on_screen: Boolean(value?.only_when_vocals_on_screen),
    source_start:null, source_end:null, generated_origin:origin, box_start:boxStart, replay_end_ms:milliseconds(carried / FPS), cues:[], words:[]};
  if (!value?.enabled || !effective.resolved) return result;
  if (effective.box_windows) {
    if (!placements) throw Error('Bound timed text needs resolved audio windows.');
    result.source_windows = [];
    for (const window of coalesceWindows(placements.filter(w=>w.slot===value.audio_slot))) {
      const part = projectTimedText({...value,sync_audio:false,start:window.start,source_start:window.source_start,duration:window.duration},[],boxStart,frames,carried);
      if (part.source_start != null) {
        result.source_windows.push({source_start:part.source_start,source_end:part.source_end});
        for (const key of ['cues','words']) result[key].push(...part[key]);
      }
    }
    if (result.source_windows.length) {
      result.source_start=Math.min(...result.source_windows.map(w=>w.source_start));
      result.source_end=Math.max(...result.source_windows.map(w=>w.source_end));
    }
    for (const key of ['cues','words']) result[key].sort((a,b)=>a.start_ms-b.start_ms);
    return result;
  }
  const sourceStart = Math.max(effective.source_start, effective.source_start + (origin - effective.start));
  const sourceEnd = Math.min(effective.source_start + effective.duration, effective.source_start + (boxStart + frames / FPS - effective.start));
  if (sourceStart >= sourceEnd) return result;
  result.source_start = sourceStart; result.source_end = sourceEnd;
  for (const key of ['cues', 'words']) {
    const selected = ranges(value[key] ?? [], effective, effective.source_start, effective.source_start + effective.duration);
    for (const item of selected) {
      const continuing = item.movie_start < boxStart && boxStart < item.movie_end;
      const replayOnly = item.movie_end <= boxStart;
      const continuesAfter = item.source_end > sourceEnd;
      const [cue] = ranges([{id:item.id, text:item.text, start:item.source_start, end:item.source_end}], effective, sourceStart, sourceEnd);
      if (!cue) continue;
      result[key].push({...cue, start_ms:milliseconds(Math.max(0, cue.movie_start - origin)),
        end_ms:milliseconds(Math.max(0, cue.movie_end - origin)),
        clip_start_ms:milliseconds(Math.max(0, cue.movie_start - boxStart)),
        clip_end_ms:milliseconds(Math.max(0, cue.movie_end - boxStart)),
        continuing, replay_only:replayOnly, continues_after:continuesAfter});
    }
  }
  return result;
}

export function setTextSync(state, sync, audioSlot) {
  if (!state.timed_text) return;
  const value = state.timed_text;
  if (!sync && value.sync_audio) {
    let effective = textClock(value, state.audio_clips ?? []);
    if(effective.box_windows) {
      const windows=coalesceWindows(resolvedAudio(state).filter(w=>w.slot===value.audio_slot));
      if(windows.length!==1)throw Error('Unlock audio from boxes before detaching text: its ranges do not form one continuous clock.');
      effective={...windows[0],resolved:true};
    }
    if (effective.resolved) {
      value.start = effective.start; value.source_start = effective.source_start; value.duration = effective.duration;
    }
  }
  value.sync_audio = sync;
  if (audioSlot !== undefined) value.audio_slot = audioSlot;
}
