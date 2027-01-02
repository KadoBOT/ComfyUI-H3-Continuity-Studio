// Exact transcript import and source/movie clocks; mirrors h3_continuity/timed_text.py.
import * as tracks from './h3c_tracks.mjs?v=9ff01949afc2';
import {
  FPS,
  resolvedAudio,
  visibleFrames,
  renderedFrames,
  isClipRetimed,
  timelineOffsetToSourceFrame,
  keptBridges,
  bridgeMode,
  isZeroTimeBridge,
  isBypassedBridge,
  isLoopTrimActive,
} from './h3c_timeline_model.mjs?v=464af6da0b19';
import {coalesceWindows, outputWindows, resolveWindows} from './h3c_audio_windows.mjs?v=4a4a6c17f938';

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

export function importWhisper(data, sourceName, sourceSha256) {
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
  const value = validateTimedText({version:1, source_name:sourceName, source_sha256:sourceSha256,
    enabled:true, audio_slot:'audio1', sync_audio:false, start:0, source_start:0,
    duration:1, direction:'', cues, ...(words.length ? {words} : {})});
  value.duration = cues.concat(words).reduce((end, item) => Math.max(end, item.end), 0);
  return value;
}

export const MAX_SUBTITLE_BYTES = 10 * 1024 * 1024;
export const MAX_SUBTITLE_CUES = 10000;

const CONTROL_RE = /<\/?d>|<\|[^>]*\|>|<\/?(?:scenetrans|cutoff)>/;
const TS_RE = /^(-)?(?:([0-9]+):)?([0-9]{1,2}):([0-9]{1,2})([,.])([0-9]{1,3})$/;
const SRT_INDEX_RE = /^[0-9]+$/;
const VTT_VOICE_OPEN_RE = /<v(?:\.[^.<>\s]+)*[ \t]+([^\s<>\n][^<>\n]*)>/i;
const VTT_INLINE_TAG_RE = /<\/?(?:v|c|i|b|u|ruby|rt|lang|font)(?:\.[^.<>\s]*)*(?:\s[^<>]*)?>|<[0-9]{1,2}:[0-9]{2}(?::[0-9]{2})?\.[0-9]{1,3}>/gi;
const SRT_INLINE_TAG_RE = /<\/?(?:i|b|u|font)(?:\s[^<>]*)?>/gi;
const SPEAKER_PREFIX_RE = /^([\p{L}][\p{L}\p{N} .'\-]{0,39}):\s+([\s\S]+)$/u;
const SUBTITLE_EXT_RE = /\.(json|srt|vtt)$/i;
const SUBTITLE_MIME_TYPES = new Set([
  'application/json',
  'text/vtt',
  'application/x-subrip',
  'text/srt',
  'application/srt',
]);

export function isSubtitleFile(file) {
  if (!file) return false;
  const type = typeof file.type === 'string' ? file.type.split(';')[0].trim().toLowerCase() : '';
  return SUBTITLE_MIME_TYPES.has(type) || SUBTITLE_EXT_RE.test(String(file.name ?? ''));
}

function stripBomAndNormalize(text) {
  if (typeof text !== 'string') throw new Error('H3 Subtitles: subtitle content must be UTF-8 text.');
  if (new TextEncoder().encode(text).byteLength > MAX_SUBTITLE_BYTES) {
    throw new Error(`H3 Subtitles: subtitle content exceeds maximum size of ${MAX_SUBTITLE_BYTES / (1024 * 1024)} MiB.`);
  }
  const noBom = text.startsWith('\uFEFF') ? text.slice(1) : text;
  return noBom.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
}

function unescapeVttEntities(text) {
  return text
    .replaceAll('&nbsp;', '\u00A0')
    .replaceAll('&lrm;', '\u200E')
    .replaceAll('&rlm;', '\u200F')
    .replaceAll('&lt;', '<')
    .replaceAll('&gt;', '>')
    .replaceAll('&amp;', '&');
}

function parseTimestampMs(token, lineNo, allowComma = true) {
  const raw = token.trim();
  const match = TS_RE.exec(raw);
  if (!match) throw new Error(`H3 Subtitles: line ${lineNo}: invalid timestamp ${JSON.stringify(raw)}.`);
  if (match[1]) throw new Error(`H3 Subtitles: line ${lineNo}: negative timestamp ${JSON.stringify(raw)} is not allowed.`);
  if (!allowComma && match[5] === ',') {
    throw new Error(`H3 Subtitles: line ${lineNo}: WebVTT timestamp must use '.' not ',' (${JSON.stringify(raw)}).`);
  }
  const hours = match[2] !== undefined ? Number(match[2]) : 0;
  const minutes = Number(match[3]);
  const seconds = Number(match[4]);
  if (minutes >= 60 || seconds >= 60) {
    throw new Error(`H3 Subtitles: line ${lineNo}: timestamp minutes/seconds out of range (${JSON.stringify(raw)}).`);
  }
  const millis = Number(match[6].padEnd(3, '0'));
  return ((hours * 60 + minutes) * 60 + seconds) * 1000 + millis;
}

function parseTimingLine(timingLine, lineNo, vtt = false) {
  const arrow = timingLine.indexOf('-->');
  if (arrow === -1) throw new Error(`H3 Subtitles: line ${lineNo}: expected '-->' cue timing line.`);
  const startTok = timingLine.slice(0, arrow).trim();
  const rightParts = timingLine.slice(arrow + 3).trim().split(/\s+/).filter(Boolean);
  if (!startTok || !rightParts.length) {
    throw new Error(`H3 Subtitles: line ${lineNo}: incomplete cue timing line ${JSON.stringify(timingLine)}.`);
  }
  const endTok = rightParts[0];
  const startMs = parseTimestampMs(startTok, lineNo, !vtt);
  const endMs = parseTimestampMs(endTok, lineNo, !vtt);
  if (endMs <= startMs) {
    throw new Error(`H3 Subtitles: line ${lineNo}: cue end (${endTok}) must be after start (${startTok}).`);
  }
  return [startMs, endMs];
}

function cleanCueBody(lines, lineNo, cueIndex, vtt = false, extractSpeakers = true) {
  const rawText = lines.map((line) => line.trim()).filter(Boolean).join('\n').trim();
  let speaker = '';
  let cleaned;
  if (vtt) {
    if (extractSpeakers) {
      const voiceMatch = VTT_VOICE_OPEN_RE.exec(rawText);
      if (voiceMatch) speaker = unescapeVttEntities(voiceMatch[1]).trim();
    }
    cleaned = unescapeVttEntities(rawText.replace(VTT_INLINE_TAG_RE, ''));
  } else {
    cleaned = rawText.replace(SRT_INLINE_TAG_RE, '');
  }
  cleaned = cleaned.split('\n').map((part) => part.trim()).filter(Boolean).join('\n').trim();
  if (!cleaned) throw new Error(`H3 Subtitles: line ${lineNo}: cue ${cueIndex} has empty text.`);
  const token = CONTROL_RE.exec(cleaned)?.[0];
  if (token) {
    throw new Error(`H3 Subtitles: line ${lineNo}: cue ${cueIndex} contains unsupported H3 control token ${token}.`);
  }
  if (speaker) {
    const speakerToken = CONTROL_RE.exec(speaker)?.[0];
    if (speakerToken) {
      throw new Error(`H3 Subtitles: line ${lineNo}: cue ${cueIndex} speaker contains unsupported H3 control token ${speakerToken}.`);
    }
  }
  if (extractSpeakers && !speaker) {
    const prefix = SPEAKER_PREFIX_RE.exec(cleaned);
    if (prefix && !cleaned.slice(0, prefix[1].length + 3).includes('://')) {
      const candidate = prefix[1].trim();
      const remainder = prefix[2].trim();
      if (candidate && remainder) {
        speaker = candidate;
        cleaned = remainder;
      }
    }
  }
  if (!cleaned) throw new Error(`H3 Subtitles: line ${lineNo}: cue ${cueIndex} has empty text.`);
  return { text: cleaned, speaker };
}

function splitBlocksWithLines(normalized) {
  const blocks = [];
  let current = [];
  let blockStart = 1;
  const lines = normalized.split('\n');
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (line.trim() === '') {
      if (current.length) {
        blocks.push([blockStart, current]);
        current = [];
      }
    } else {
      if (!current.length) blockStart = i + 1;
      current.push(line);
    }
  }
  if (current.length) blocks.push([blockStart, current]);
  return blocks;
}

export function detectSubtitleFormat(text, filename = '') {
  const normalized = stripBomAndNormalize(text);
  const stripped = normalized.trimStart();
  if (stripped.startsWith('{') || stripped.startsWith('[')) return 'json';
  if (stripped === 'WEBVTT' || /^WEBVTT(?:[ \t\n]|$)/.test(stripped)) return 'vtt';
  const lower = String(filename ?? '').trim().toLowerCase();
  if (lower.endsWith('.vtt')) return 'vtt';
  if (lower.endsWith('.srt')) return 'srt';
  if (lower.endsWith('.json')) return 'json';
  return 'srt';
}

export function parseSrt(text, { extractSpeakers = true } = {}) {
  const normalized = stripBomAndNormalize(text);
  const blocks = splitBlocksWithLines(normalized);
  if (!blocks.length) throw new Error('H3 Subtitles: SRT content contains no subtitle cues.');
  const cues = [];
  for (const [startLine, lines] of blocks) {
    let timingIdx = 0;
    if (!lines[0].includes('-->')) {
      if (lines.length >= 2 && lines[1].includes('-->')) {
        if (!SRT_INDEX_RE.test(lines[0].trim())) {
          throw new Error(`H3 Subtitles: line ${startLine}: invalid SRT cue index ${JSON.stringify(lines[0].trim())}.`);
        }
        timingIdx = 1;
      } else {
        throw new Error(`H3 Subtitles: line ${startLine}: expected SRT cue timing line ('-->').`);
      }
    }
    if (cues.length >= MAX_SUBTITLE_CUES) {
      throw new Error(`H3 Subtitles: subtitle content exceeds maximum of ${MAX_SUBTITLE_CUES} cues.`);
    }
    const timingLineNo = startLine + timingIdx;
    const [startMs, endMs] = parseTimingLine(lines[timingIdx], timingLineNo, false);
    const bodyLines = lines.slice(timingIdx + 1);
    if (!bodyLines.length) throw new Error(`H3 Subtitles: line ${timingLineNo}: cue ${cues.length + 1} has empty text.`);
    const { text: cleanText, speaker } = cleanCueBody(bodyLines, timingLineNo + 1, cues.length + 1, false, extractSpeakers);
    cues.push({
      id: `cue${cues.length + 1}`,
      start: startMs / 1000,
      end: endMs / 1000,
      start_ms: startMs,
      end_ms: endMs,
      text: cleanText,
      speaker,
    });
  }
  if (!cues.length) throw new Error('H3 Subtitles: SRT content contains no subtitle cues.');
  return cues;
}

export function parseVtt(text, { extractSpeakers = true } = {}) {
  const normalized = stripBomAndNormalize(text);
  const blocks = splitBlocksWithLines(normalized);
  if (!blocks.length) throw new Error('H3 Subtitles: WebVTT content is empty (missing WEBVTT header).');
  const [headerLineNo, headerLines] = blocks[0];
  const firstHeader = headerLines[0].trim();
  if (!(firstHeader === 'WEBVTT' || firstHeader.startsWith('WEBVTT ') || firstHeader.startsWith('WEBVTT\t'))) {
    throw new Error(`H3 Subtitles: line ${headerLineNo}: WebVTT file must begin with 'WEBVTT' header.`);
  }
  const cues = [];
  for (const [startLine, lines] of blocks.slice(1)) {
    const head = lines[0].trim();
    if (/^(?:NOTE|STYLE|REGION)(?:[ \t]|$)/.test(head)) continue;
    let timingIdx = 0;
    if (!lines[0].includes('-->')) {
      if (lines.length >= 2 && lines[1].includes('-->')) timingIdx = 1;
      else throw new Error(`H3 Subtitles: line ${startLine}: expected WebVTT cue timing line ('-->').`);
    }
    const timingLineNo = startLine + timingIdx;
    if (cues.length >= MAX_SUBTITLE_CUES) {
      throw new Error(`H3 Subtitles: subtitle content exceeds maximum of ${MAX_SUBTITLE_CUES} cues.`);
    }
    const [startMs, endMs] = parseTimingLine(lines[timingIdx], timingLineNo, true);
    const bodyLines = lines.slice(timingIdx + 1);
    if (!bodyLines.length) throw new Error(`H3 Subtitles: line ${timingLineNo}: cue ${cues.length + 1} has empty text.`);
    const { text: cleanText, speaker } = cleanCueBody(bodyLines, timingLineNo + 1, cues.length + 1, true, extractSpeakers);
    cues.push({
      id: `cue${cues.length + 1}`,
      start: startMs / 1000,
      end: endMs / 1000,
      start_ms: startMs,
      end_ms: endMs,
      text: cleanText,
      speaker,
    });
  }
  if (!cues.length) throw new Error('H3 Subtitles: WebVTT content contains no subtitle cues.');
  return cues;
}

export function parseSubtitles(text, { format = 'auto', filename = '', extractSpeakers = true } = {}) {
  const norm = String(format ?? 'auto').trim().toLowerCase();
  const resolved = (!norm || norm === 'auto')
    ? detectSubtitleFormat(text, filename)
    : (norm === 'subrip' ? 'srt' : norm === 'webvtt' ? 'vtt' : norm);
  if (resolved === 'vtt') return parseVtt(text, { extractSpeakers });
  if (resolved === 'srt') return parseSrt(text, { extractSpeakers });
  throw new Error(`H3 Subtitles: unsupported subtitle format ${JSON.stringify(format)}; choose srt or vtt.`);
}

export function importSubtitles(raw, sourceName, sourceSha256, { format = 'auto' } = {}) {
  if (Array.isArray(raw) || object(raw)) {
    const result = importWhisper(raw, sourceName, sourceSha256);
    if ((result.cues?.length ?? 0) > MAX_SUBTITLE_CUES) {
      throw error('import', `exceeds maximum of ${MAX_SUBTITLE_CUES} cues`);
    }
    return result;
  }
  if (typeof raw !== 'string') throw error('import', 'must be UTF-8 text or a JSON timing object/array');
  if (new TextEncoder().encode(raw).byteLength > MAX_SUBTITLE_BYTES) {
    throw error('import', `exceeds maximum size of ${MAX_SUBTITLE_BYTES / (1024 * 1024)} MiB`);
  }
  const norm = String(format ?? 'auto').trim().toLowerCase();
  const resolved = (!norm || norm === 'auto')
    ? detectSubtitleFormat(raw, sourceName)
    : (norm === 'whisper' ? 'json' : norm === 'subrip' ? 'srt' : norm === 'webvtt' ? 'vtt' : norm);
  if (resolved === 'json') {
    const cleanJson = raw.startsWith('\uFEFF') ? raw.slice(1) : raw;
    const result = importWhisper(JSON.parse(cleanJson), sourceName, sourceSha256);
    if ((result.cues?.length ?? 0) > MAX_SUBTITLE_CUES) {
      throw error('import', `exceeds maximum of ${MAX_SUBTITLE_CUES} cues`);
    }
    return result;
  }
  if (resolved !== 'srt' && resolved !== 'vtt') {
    throw error('import', `unsupported format ${JSON.stringify(format)}; expected json, srt, or vtt`);
  }
  const parsed = parseSubtitles(raw, { format: resolved, filename: sourceName, extractSpeakers: false });
  const cues = parsed.map((item, index) => ({ id: `cue${index + 1}`, start: item.start, end: item.end, text: item.text }));
  if (!cues.length) throw error('import', 'contains no timed text');
  const value = validateTimedText({
    version: 1,
    source_name: sourceName,
    source_sha256: sourceSha256,
    enabled: true,
    audio_slot: 'audio1',
    sync_audio: false,
    start: 0,
    source_start: 0,
    duration: 1,
    direction: '',
    cues,
  });
  value.duration = cues.reduce((end, item) => Math.max(end, item.end), 0);
  return value;
}

export function textClock(value, audioClips, placements = null) {
  if (value == null) return {start:0, source_start:0, duration:0, resolved:false};
  const lane = value.sync_audio ? audioClips.find(clip => clip.slot === value.audio_slot) : value;
  const source = lane ?? value;
  // What each box hears is part of the clock when the boxes each hear their own window.
  const own = value.sync_audio && placements && (source.box_windows || placements.some(w=>w.slot===value.audio_slot && w.box!==null));
  return {start:source.start, source_start:source.source_start, duration:source.duration, resolved:!!lane,
    ...(value.sync_audio && source.box_windows ? {box_windows:structuredClone(source.box_windows)} : {}),
    ...(own ? {placements:placements.filter(w=>w.slot===value.audio_slot)} : {})};
}

// The windows a synced lane's text follows when the boxes each hear their own window of its audio, as
// timed_text._per_box: the audio is locked to them, or plays through a bridge. null for audio heard as one window.
function perBox(value, effective, placements) {
  if (effective.box_windows) {
    if (!placements) throw Error('Bound timed text needs resolved audio windows.');
  } else if (!(value.sync_audio && effective.resolved && (placements ?? []).some(w=>w.slot===value.audio_slot && w.box!==null))) return null;
  return coalesceWindows(placements.filter(w=>w.slot===value.audio_slot));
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
    source_start:null, source_end:null, generated_origin:origin, replay_end_ms:milliseconds(carried / FPS), cues:[], words:[]};
  if (!value?.enabled || !effective.resolved) return result;
  const windows = perBox(value, effective, placements);
  if (windows) {
    result.source_windows = [];
    for (const window of windows) {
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
        end_ms:milliseconds(Math.max(0, cue.movie_end - origin)), continuing, replay_only:replayOnly, continues_after:continuesAfter});
    }
  }
  return result;
}

export function setTextSync(state, sync, audioSlot) {
  if (!state.timed_text) return;
  const value = state.timed_text;
  if (!sync && value.sync_audio) {
    let effective = textClock(value, state.audio_clips ?? []);
    const windows=perBox(value,effective,resolvedAudio(state));
    if(windows) {
      if(windows.length!==1)throw Error(effective.box_windows?'Unlock audio from boxes before detaching text: its ranges do not form one continuous clock.'
        :'Turn off Plays through bridges before detaching text: the audio does not run on one continuous clock.');
      effective={...windows[0],resolved:true};
    }
    if (effective.resolved) {
      value.start = effective.start; value.source_start = effective.source_start; value.duration = effective.duration;
    }
  }
  value.sync_audio = sync;
  if (audioSlot !== undefined) value.audio_slot = audioSlot;
}

// ============================================================================
// Sequence-Conformed Transcript Projection & .srt / .vtt Subtitle Formatting
// ============================================================================

const TIME_EPSILON = 1e-7;
const MERGE_EPSILON = 1e-4;

function formatSubtitleTimestamp(seconds, decimalSeparator) {
  const totalMs = Math.max(0, Math.round((Number(seconds) || 0) * 1000));
  const hours = Math.floor(totalMs / 3600000);
  const remAfterHours = totalMs - hours * 3600000;
  const mins = Math.floor(remAfterHours / 60000);
  const remAfterMins = remAfterHours - mins * 60000;
  const secs = Math.floor(remAfterMins / 1000);
  const ms = remAfterMins - secs * 1000;
  const hh = String(hours).padStart(2, '0');
  const mm = String(mins).padStart(2, '0');
  const ss = String(secs).padStart(2, '0');
  const mmm = String(ms).padStart(3, '0');
  return `${hh}:${mm}:${ss}${decimalSeparator}${mmm}`;
}

export function formatSrtTime(seconds) {
  return formatSubtitleTimestamp(seconds, ',');
}

export function formatVttTime(seconds) {
  return formatSubtitleTimestamp(seconds, '.');
}

function cleanCueLines(rawText) {
  return String(rawText ?? '')
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .join('\n');
}

function resolveExportCues(cuesOrState, attachment) {
  if (Array.isArray(cuesOrState)) return cuesOrState;
  if (cuesOrState && typeof cuesOrState === 'object') {
    if (Array.isArray(cuesOrState.boxes)) {
      const conformed = conformTimedText(cuesOrState, attachment);
      return conformed.cues.length ? conformed.cues : conformed.words;
    }
    if (Array.isArray(cuesOrState.cues)) {
      return cuesOrState.cues.length ? cuesOrState.cues : (cuesOrState.words ?? []);
    }
  }
  return [];
}

function normalizeSubtitleItems(cuesOrState, attachment) {
  const rawList = resolveExportCues(cuesOrState, attachment);
  const entries = [];
  for (const item of rawList) {
    if (!object(item)) continue;
    const text = cleanCueLines(item.text);
    if (!text) continue;
    const startSec = Number(item.outputStartSec ?? item.start);
    const endSec = Number(item.outputEndSec ?? item.end);
    if (!Number.isFinite(startSec) || !Number.isFinite(endSec) || endSec <= startSec + TIME_EPSILON) continue;
    const startMs = Math.max(0, Math.round(startSec * 1000));
    const endMs = Math.max(startMs + 1, Math.round(endSec * 1000));
    entries.push({startSec: startMs / 1000, endSec: endMs / 1000, text});
  }
  return entries;
}

export function formatSrt(cuesOrState, attachment = undefined) {
  const entries = normalizeSubtitleItems(cuesOrState, attachment);
  if (!entries.length) return '';
  return entries
    .map((entry, idx) => (
      `${idx + 1}\n${formatSrtTime(entry.startSec)} --> ${formatSrtTime(entry.endSec)}\n${entry.text}`
    ))
    .join('\n\n') + '\n';
}

export function formatVtt(cuesOrState, attachment = undefined) {
  const entries = normalizeSubtitleItems(cuesOrState, attachment);
  if (!entries.length) return 'WEBVTT\n';
  const body = entries
    .map((entry, idx) => {
      const safeText = entry.text.replace(/-->/g, '->');
      return `${idx + 1}\n${formatVttTime(entry.startSec)} --> ${formatVttTime(entry.endSec)}\n${safeText}`;
    })
    .join('\n\n');
  return `WEBVTT\n\n${body}\n`;
}

function buildSourceWordTokens(value) {
  const rawWords = Array.isArray(value?.words) ? value.words : [];
  const rawCues = Array.isArray(value?.cues) ? value.cues : [];
  if (rawWords.length) {
    const indexedCues = rawCues
      .map((cue, origIndex) => ({cue, origIndex}))
      .sort((a, b) => a.cue.start - b.cue.start || a.origIndex - b.origIndex);
    const cuePrefixMaxEnd = new Array(indexedCues.length);
    let maxCueEnd = -Infinity;
    for (let i = 0; i < indexedCues.length; i += 1) {
      const end = indexedCues[i].cue.end;
      if (end > maxCueEnd) maxCueEnd = end;
      cuePrefixMaxEnd[i] = maxCueEnd;
    }
    const findParentCue = (mid) => {
      const len = indexedCues.length;
      if (!len) return null;
      const upperBound = mid + MERGE_EPSILON;
      let lo = 0;
      let hi = len;
      while (lo < hi) {
        const midIdx = (lo + hi) >>> 1;
        if (indexedCues[midIdx].cue.start <= upperBound) lo = midIdx + 1;
        else hi = midIdx;
      }
      const lowerBound = mid - MERGE_EPSILON;
      let best = null;
      for (let i = lo - 1; i >= 0 && cuePrefixMaxEnd[i] >= lowerBound; i -= 1) {
        const entry = indexedCues[i];
        if (entry.cue.start - MERGE_EPSILON <= mid && mid <= entry.cue.end + MERGE_EPSILON) {
          if (!best || entry.origIndex < best.origIndex) best = entry;
        }
      }
      return best ? best.cue : null;
    };
    return rawWords
      .map((item) => {
        const text = String(item?.text ?? '').trim();
        if (!text) return null;
        const mid = (item.start + item.end) / 2;
        const parentCue = findParentCue(mid);
        return {
          id: item.id,
          cueId: parentCue?.id ?? null,
          text,
          rawText: item.text,
          start: item.start,
          end: item.end,
          interpolated: false,
        };
      })
      .filter(Boolean);
  }
  const synthesized = [];
  for (const cue of rawCues) {
    const tokens = String(cue?.text ?? '').trim().split(/\s+/).filter(Boolean);
    if (!tokens.length) continue;
    const span = cue.end - cue.start;
    if (!(span > 0)) continue;
    const weights = tokens.map((tok) => Math.max(1, tok.length));
    const totalWeight = weights.reduce((a, b) => a + b, 0);
    let acc = 0;
    tokens.forEach((tok, idx) => {
      const s0 = cue.start + (acc / totalWeight) * span;
      acc += weights[idx];
      const s1 = idx === tokens.length - 1 ? cue.end : cue.start + (acc / totalWeight) * span;
      if (s1 > s0) {
        synthesized.push({
          id: `${cue.id}:w${idx + 1}`,
          cueId: cue.id,
          text: tok,
          rawText: tok,
          start: s0,
          end: s1,
          interpolated: true,
        });
      }
    });
  }
  return synthesized;
}

function buildSequenceLayout(state) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  if (!boxes.length) {
    return {boxes: [], trackIndex: null, parts: [], bridges: [], clipsMeta: [], totalTimelineFrames: 0, totalOutputSec: 0};
  }
  const durationFn = (box, i) => visibleFrames(state, i);
  const trackIndex = tracks.buildIndex(state, durationFn);
  const activeBridges = keptBridges(state)
    .filter((b) => !isZeroTimeBridge(b) && !isBypassedBridge(b) && Number.isFinite(Number(b.frames)) && Number(b.frames) > 0 && !tracks.isBridgeOccluded(state, b.before, trackIndex))
    .map((b) => ({
      before: b.before,
      mode: bridgeMode(b),
      frames: Math.round(Number(b.frames)),
      seamFrame: trackIndex.startById.get(b.before) ?? 0,
    }))
    .sort((a, b) => a.seamFrame - b.seamFrame);

  const rawPieces = tracks.visibleSpans(state, trackIndex)
    .filter((s) => s.end > s.start)
    .map((s) => ({kind: s.id == null ? 'gap' : 'box', start: s.start, end: s.end, boxId: s.id}));

  const orderedPieces = [];
  let bridgeCursor = 0;
  for (const piece of rawPieces) {
    while (bridgeCursor < activeBridges.length && activeBridges[bridgeCursor].seamFrame <= piece.start) {
      orderedPieces.push({kind: 'bridge', bridge: activeBridges[bridgeCursor++]});
    }
    let cur = piece;
    while (bridgeCursor < activeBridges.length && activeBridges[bridgeCursor].seamFrame < cur.end) {
      const ib = activeBridges[bridgeCursor++];
      if (ib.seamFrame > cur.start) {
        orderedPieces.push({...cur, end: ib.seamFrame});
      }
      orderedPieces.push({kind: 'bridge', bridge: ib});
      cur = {...cur, start: ib.seamFrame};
    }
    if (cur.end > cur.start) orderedPieces.push(cur);
  }
  while (bridgeCursor < activeBridges.length) {
    orderedPieces.push({kind: 'bridge', bridge: activeBridges[bridgeCursor++]});
  }

  if (isLoopTrimActive(state, trackIndex) && orderedPieces.length) {
    for (let i = orderedPieces.length - 1; i >= 0; i -= 1) {
      const last = orderedPieces[i];
      if (last.kind !== 'bridge') {
        if (last.end - last.start > 1) last.end -= 1;
        else if (orderedPieces.length > 1) orderedPieces.splice(i, 1);
        break;
      }
    }
  }

  const parts = [];
  const bridgesOut = [];
  const firstPartOutStart = new Array(boxes.length).fill(-1);
  const lastPartOutEnd = new Array(boxes.length).fill(-1);
  let outputFrameCursor = 0;

  for (const piece of orderedPieces) {
    if (piece.kind === 'bridge') {
      const ib = piece.bridge;
      const outStart = outputFrameCursor;
      const outEnd = outputFrameCursor + ib.frames;
      parts.push({
        kind: 'bridge',
        frames: ib.frames,
        seamFrame: ib.seamFrame,
        bridge: ib,
        outputStartFrame: outStart,
        outputEndFrame: outEnd,
        coverage: [],
      });
      bridgesOut.push({
        ...ib,
        outputStartSec: outStart / FPS,
        outputEndSec: outEnd / FPS,
      });
      outputFrameCursor = outEnd;
    } else if (piece.kind === 'gap') {
      const frames = piece.end - piece.start;
      const outStart = outputFrameCursor;
      const outEnd = outputFrameCursor + frames;
      parts.push({
        kind: 'gap',
        frames,
        timelineStartFrame: piece.start,
        timelineEndFrame: piece.end,
        outputStartFrame: outStart,
        outputEndFrame: outEnd,
        inserted: false,
        coverage: [],
      });
      outputFrameCursor = outEnd;
    } else {
      const frames = piece.end - piece.start;
      const boxIndex = trackIndex.indexById.get(piece.boxId);
      const box = boxes[boxIndex];
      const placement = trackIndex.placementById.get(piece.boxId);
      const isFreeze = Boolean(box.freeze && Number.isInteger(box.freeze.frames));
      const rendered = renderedFrames(state, boxIndex, trackIndex);
      const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
      const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
      const spd = (!isFreeze && typeof box.speed === 'number' && Number.isFinite(box.speed) && box.speed >= 0.25 && box.speed <= 4.0)
        ? box.speed
        : 1.0;
      const rev = !isFreeze && box.reverse === true;
      const retimed = spd !== 1.0 || rev;
      const spanOffset = piece.start - placement.start;
      const vis = Math.max(0, placement.end - placement.start);
      const localFirst = tIn + (retimed ? spanOffset * spd : spanOffset);
      const sourceStartFrame = rev
        ? Math.max(tIn, tOut - (spanOffset + frames) * spd)
        : Math.min(tOut, tIn + spanOffset * spd);
      const sourceEndFrame = rev
        ? Math.max(tIn, tOut - spanOffset * spd)
        : Math.min(tOut, tIn + (spanOffset + frames) * spd);
      const cov = retimed
        ? {box: box.id, first: spanOffset, frames, speed: spd, reverse: rev, source_start: tIn, source_end: tOut, visible_frames: vis}
        : {box: box.id, first: localFirst, frames};
      const outStart = outputFrameCursor;
      const outEnd = outputFrameCursor + frames;
      parts.push({
        kind: 'box',
        frames,
        boxIndex,
        boxId: box.id,
        timelineStartFrame: piece.start,
        timelineEndFrame: piece.end,
        localFirstFrame: localFirst,
        sourceStartFrame,
        sourceEndFrame,
        speed: spd,
        reverse: rev,
        outputStartFrame: outStart,
        outputEndFrame: outEnd,
        coverage: [cov],
      });
      if (firstPartOutStart[boxIndex] < 0) firstPartOutStart[boxIndex] = outStart;
      lastPartOutEnd[boxIndex] = outEnd;
      outputFrameCursor = outEnd;
    }
  }

  const clipsMeta = boxes.map((box, boxIndex) => {
    const p = trackIndex.placements[boxIndex];
    const rendered = renderedFrames(state, boxIndex, trackIndex);
    const trimIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const trimOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
    let outStartSec;
    let outEndSec;
    if (firstPartOutStart[boxIndex] >= 0) {
      outStartSec = firstPartOutStart[boxIndex] / FPS;
      outEndSec = lastPartOutEnd[boxIndex] / FPS;
    } else {
      const insBefore = activeBridges
        .filter((br) => br.seamFrame <= p.start)
        .reduce((acc, br) => acc + br.frames, 0);
      outStartSec = (p.start + insBefore) / FPS;
      outEndSec = (p.end + insBefore) / FPS;
    }
    return {
      boxIndex,
      boxId: box.id,
      clipNumber: boxIndex + 1,
      timelineStartFrame: p.start,
      timelineEndFrame: p.end,
      outputStartSec: outStartSec,
      outputEndSec: outEndSec,
      trimIn,
      trimOut,
      renderedFrames: rendered,
      cues: [],
      words: [],
    };
  });

  return {
    boxes,
    trackIndex,
    parts,
    activeBridges,
    bridges: bridgesOut,
    clipsMeta,
    totalTimelineFrames: trackIndex.durationFrames,
    totalOutputSec: outputFrameCursor / FPS,
  };
}

function conformSingleAttachment(state, value, layout) {
  const audioClips = Array.isArray(state?.audio_clips) ? state.audio_clips : [];
  const clock = textClock(value, audioClips);
  if (!value || !value.enabled || !clock.resolved || !layout.boxes.length) {
    return {resolved: clock.resolved, enabled: Boolean(value?.enabled), cues: [], words: [], slices: []};
  }

  const {boxes, trackIndex, parts, activeBridges} = layout;
  const slices = [];

  if (value.sync_audio) {
    const audioClip = audioClips.find((c) => c?.slot === value.audio_slot);
    if (!audioClip) return {resolved: false, enabled: Boolean(value.enabled), cues: [], words: [], slices: []};
    const isTracks = tracks.enabled(state);
    const boxSpans = boxes.map((box, i) => {
      const p = trackIndex.placements[i];
      const retimed = isClipRetimed(box);
      const trimIn = !retimed && isTracks && Number.isInteger(box?.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
      const rendered = layout.clipsMeta[i]?.renderedFrames ?? renderedFrames(state, i, trackIndex);
      const vis = Math.max(0, p.end - p.start);
      const dur = retimed ? vis : rendered;
      const inserted = activeBridges.reduce((acc, br) => (br.seamFrame <= p.start ? acc + br.frames : acc), 0);
      return {
        id: box.id,
        start: (p.start - trimIn) / FPS,
        duration: dur / FPS,
        ...(retimed && rendered !== vis ? {base_duration: rendered / FPS} : {}),
        ...(inserted ? {inserted: inserted / FPS} : {}),
      };
    });
    const resolved = resolveWindows(audioClip, boxSpans);
    const outWins = coalesceWindows(outputWindows(audioClip, resolved, parts));
    for (const part of parts) {
      const partOut0 = part.outputStartFrame / FPS;
      const partOut1 = part.outputEndFrame / FPS;
      for (const w of outWins) {
        const w0 = Number(w.start) || 0;
        const w1 = w0 + (Number(w.duration) || 0);
        const ov0 = Math.max(partOut0, w0);
        const ov1 = Math.min(partOut1, w1);
        if (ov1 <= ov0 + TIME_EPSILON) continue;
        const wSrc = Number(w.source_start) || 0;
        const wSpeed = typeof w.speed === 'number' && Number.isFinite(w.speed) && w.speed > 0 ? w.speed : 1.0;
        const isRev = w.reverse === true;
        const src0 = isRev ? wSrc + (w1 - ov1) * wSpeed : wSrc + (ov0 - w0) * wSpeed;
        const src1 = isRev ? wSrc + (w1 - ov0) * wSpeed : wSrc + (ov1 - w0) * wSpeed;
        const moves = part.kind !== 'bridge';
        const tl0 = moves ? part.timelineStartFrame / FPS + (ov0 - partOut0) : part.seamFrame / FPS;
        const tl1 = moves ? part.timelineStartFrame / FPS + (ov1 - partOut0) : part.seamFrame / FPS;
        slices.push({
          sourceStartSec: src0,
          sourceEndSec: src1,
          outputStartSec: ov0,
          outputEndSec: ov1,
          timelineStartSec: tl0,
          timelineEndSec: tl1,
          movesTimeline: moves,
          boxIndex: part.boxIndex ?? null,
          boxId: part.boxId ?? null,
          ...(isRev ? {reverse: true} : {}),
          ...(wSpeed !== 1.0 ? {speed: wSpeed} : {}),
        });
      }
    }
  } else {
    const isTracks = tracks.enabled(state);
    const baseOriginFrames = new Array(boxes.length).fill(0);
    if (isTracks) {
      for (let i = 0; i < boxes.length; i += 1) {
        const tIn = Number.isInteger(boxes[i].trim_in) && boxes[i].trim_in > 0 ? boxes[i].trim_in : 0;
        baseOriginFrames[i] = trackIndex.placements[i].start - tIn;
      }
    } else {
      let cursor = 0;
      const originByRoot = new Map();
      for (let i = 0; i < boxes.length; i += 1) {
        const box = boxes[i];
        const rootId = typeof box.source_box === 'string' && box.source_box.trim()
          ? box.source_box.trim()
          : box.id;
        if (originByRoot.has(rootId)) {
          baseOriginFrames[i] = originByRoot.get(rootId);
        } else {
          baseOriginFrames[i] = cursor;
          originByRoot.set(rootId, cursor);
          cursor += layout.clipsMeta[i]?.renderedFrames ?? renderedFrames(state, i, trackIndex);
        }
      }
    }

    const vStart = Number(value.start) || 0;
    const vSourceStart = Number(value.source_start) || 0;
    const vEnd = vStart + (Number(value.duration) || 0);

    for (const part of parts) {
      if (part.kind !== 'box') continue;
      const spd = part.speed ?? 1.0;
      const rev = part.reverse === true;
      const partOut0 = part.outputStartFrame / FPS;
      const movie0 = (baseOriginFrames[part.boxIndex] + part.sourceStartFrame) / FPS;
      const movie1 = (baseOriginFrames[part.boxIndex] + part.sourceEndFrame) / FPS;
      const ov0 = Math.max(movie0, vStart);
      const ov1 = Math.min(movie1, vEnd);
      if (ov1 <= ov0 + TIME_EPSILON) continue;
      const off0 = rev ? (movie1 - ov1) / spd : (ov0 - movie0) / spd;
      const off1 = rev ? (movie1 - ov0) / spd : (ov1 - movie0) / spd;
      slices.push({
        sourceStartSec: vSourceStart + (ov0 - vStart),
        sourceEndSec: vSourceStart + (ov1 - vStart),
        outputStartSec: partOut0 + off0,
        outputEndSec: partOut0 + off1,
        timelineStartSec: part.timelineStartFrame / FPS + off0,
        timelineEndSec: part.timelineStartFrame / FPS + off1,
        movesTimeline: true,
        boxIndex: part.boxIndex,
        boxId: part.boxId,
        ...(spd !== 1.0 ? {speed: spd} : {}),
        ...(rev ? {reverse: true} : {}),
      });
    }
  }

  const computeFrames = (slice, tl0, tl1) => {
    if (!slice.movesTimeline) {
      const f = Math.max(0, Math.round(tl0 * FPS));
      return {inFrame: f, outFrame: f, localInFrame: null, localOutFrame: null};
    }
    if (slice.boxIndex != null) {
      const p = trackIndex.placements[slice.boxIndex];
      const box = boxes[slice.boxIndex];
      const visStart = p.start;
      const visEnd = p.end;
      if (visEnd > visStart) {
        const inFrame = Math.max(visStart, Math.min(visEnd - 1, Math.round(tl0 * FPS)));
        const outFrame = Math.max(inFrame + 1, Math.min(visEnd, Math.round(tl1 * FPS)));
        const rendered = layout.clipsMeta[slice.boxIndex]?.renderedFrames ?? renderedFrames(state, slice.boxIndex, trackIndex);
        const tIn = Number.isInteger(box?.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
        const tOut = Number.isInteger(box?.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
        const srcA = timelineOffsetToSourceFrame(state, slice.boxIndex, inFrame - visStart, {trackIndex});
        const srcB = timelineOffsetToSourceFrame(state, slice.boxIndex, outFrame - visStart, {trackIndex});
        const rawLo = Math.min(srcA, srcB);
        const rawHi = Math.max(srcA, srcB);
        const localInFrame = tOut > tIn ? Math.max(tIn, Math.min(tOut - 1, rawLo)) : rawLo;
        const localOutFrame = tOut > tIn ? Math.max(localInFrame + 1, Math.min(tOut, rawHi)) : rawHi;
        return {
          inFrame,
          outFrame,
          localInFrame,
          localOutFrame,
        };
      }
    }
    const inFrame = Math.max(0, Math.round(tl0 * FPS));
    const outFrame = Math.max(inFrame + 1, Math.round(tl1 * FPS));
    return {inFrame, outFrame, localInFrame: null, localOutFrame: null};
  };

  const indexedSlices = slices
    .map((slice, origIndex) => ({slice, origIndex}))
    .sort((a, b) => a.slice.sourceStartSec - b.slice.sourceStartSec || a.origIndex - b.origIndex);
  const prefixMaxEnd = new Array(indexedSlices.length);
  let runningMaxEnd = -Infinity;
  for (let i = 0; i < indexedSlices.length; i += 1) {
    const end = indexedSlices[i].slice.sourceEndSec;
    if (end > runningMaxEnd) runningMaxEnd = end;
    prefixMaxEnd[i] = runningMaxEnd;
  }

  const forEachOverlappingSlice = (itemStart, itemEnd, visit) => {
    const len = indexedSlices.length;
    if (!len || !(itemEnd > itemStart + TIME_EPSILON)) return;
    const upperBound = itemEnd - TIME_EPSILON;
    let lo = 0;
    let hi = len;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (indexedSlices[mid].slice.sourceStartSec < upperBound) lo = mid + 1;
      else hi = mid;
    }
    const lowerBound = itemStart + TIME_EPSILON;
    for (let i = lo - 1; i >= 0 && prefixMaxEnd[i] > lowerBound; i -= 1) {
      const {slice} = indexedSlices[i];
      const s0 = Math.max(itemStart, slice.sourceStartSec);
      const s1 = Math.min(itemEnd, slice.sourceEndSec);
      if (s1 <= s0 + TIME_EPSILON) continue;
      visit(slice, s0, s1);
    }
  };

  const rawCueSlices = [];
  for (const cue of value.cues ?? []) {
    forEachOverlappingSlice(cue.start, cue.end, (slice, s0, s1) => {
      const spd = slice.speed ?? 1.0;
      const off0 = (slice.reverse ? (slice.sourceEndSec - s1) : (s0 - slice.sourceStartSec)) / spd;
      const off1 = (slice.reverse ? (slice.sourceEndSec - s0) : (s1 - slice.sourceStartSec)) / spd;
      const out0 = slice.outputStartSec + off0;
      const out1 = slice.outputStartSec + off1;
      const tl0 = slice.movesTimeline ? slice.timelineStartSec + off0 : slice.timelineStartSec;
      const tl1 = slice.movesTimeline ? slice.timelineStartSec + off1 : slice.timelineStartSec;
      const frames = computeFrames(slice, tl0, tl1);
      rawCueSlices.push({
        id: cue.id,
        text: cue.text,
        sourceStartSec: s0,
        sourceEndSec: s1,
        outputStartSec: out0,
        outputEndSec: out1,
        timelineStartSec: tl0,
        timelineEndSec: tl1,
        inFrame: frames.inFrame,
        outFrame: frames.outFrame,
        boxIndex: slice.boxIndex,
        boxId: slice.boxId,
        clipNumber: slice.boxIndex != null ? slice.boxIndex + 1 : null,
      });
    });
  }
  rawCueSlices.sort((a, b) => a.outputStartSec - b.outputStartSec || a.sourceStartSec - b.sourceStartSec);

  const coalescedCues = [];
  for (const item of rawCueSlices) {
    const prev = coalescedCues.length ? coalescedCues[coalescedCues.length - 1] : null;
    if (prev && prev.id === item.id && Math.abs(prev.outputEndSec - item.outputStartSec) < MERGE_EPSILON) {
      prev.outputEndSec = item.outputEndSec;
      prev.sourceStartSec = Math.min(prev.sourceStartSec, item.sourceStartSec);
      prev.sourceEndSec = Math.max(prev.sourceEndSec, item.sourceEndSec);
      prev.timelineEndSec = Math.max(prev.timelineEndSec, item.timelineEndSec);
      prev.outFrame = Math.max(prev.outFrame, item.outFrame);
    } else {
      coalescedCues.push({...item});
    }
  }

  const sourceWords = buildSourceWordTokens(value);
  const rawWordSlices = [];
  for (const word of sourceWords) {
    forEachOverlappingSlice(word.start, word.end, (slice, s0, s1) => {
      const spd = slice.speed ?? 1.0;
      const off0 = (slice.reverse ? (slice.sourceEndSec - s1) : (s0 - slice.sourceStartSec)) / spd;
      const off1 = (slice.reverse ? (slice.sourceEndSec - s0) : (s1 - slice.sourceStartSec)) / spd;
      const out0 = slice.outputStartSec + off0;
      const out1 = slice.outputStartSec + off1;
      const tl0 = slice.movesTimeline ? slice.timelineStartSec + off0 : slice.timelineStartSec;
      const tl1 = slice.movesTimeline ? slice.timelineStartSec + off1 : slice.timelineStartSec;
      const frames = computeFrames(slice, tl0, tl1);
      rawWordSlices.push({
        id: word.id,
        cueId: word.cueId,
        text: word.text,
        rawText: word.rawText,
        interpolated: word.interpolated,
        sourceStartSec: s0,
        sourceEndSec: s1,
        outputStartSec: out0,
        outputEndSec: out1,
        timelineStartSec: tl0,
        timelineEndSec: tl1,
        inFrame: frames.inFrame,
        outFrame: frames.outFrame,
        localInFrame: frames.localInFrame,
        localOutFrame: frames.localOutFrame,
        boxIndex: slice.boxIndex,
        boxId: slice.boxId,
        clipNumber: slice.boxIndex != null ? slice.boxIndex + 1 : null,
      });
    });
  }
  rawWordSlices.sort((a, b) => a.outputStartSec - b.outputStartSec || a.sourceStartSec - b.sourceStartSec);

  const coalescedWords = [];
  let prevSliceDur = 0;
  for (const item of rawWordSlices) {
    const prev = coalescedWords.length ? coalescedWords[coalescedWords.length - 1] : null;
    const itemSliceDur = item.outputEndSec - item.outputStartSec;
    if (
      prev
      && prev.id === item.id
      && Math.abs(prev.outputEndSec - item.outputStartSec) < MERGE_EPSILON
      && Math.abs(prev.sourceEndSec - item.sourceStartSec) < MERGE_EPSILON
    ) {
      if (itemSliceDur > prevSliceDur && item.boxIndex != null) {
        prev.boxIndex = item.boxIndex;
        prev.boxId = item.boxId;
        prev.clipNumber = item.clipNumber;
        prev.inFrame = item.inFrame;
        prev.outFrame = item.outFrame;
        prev.localInFrame = item.localInFrame;
        prev.localOutFrame = item.localOutFrame;
        prevSliceDur = itemSliceDur;
      }
      prev.outputEndSec = item.outputEndSec;
      prev.sourceEndSec = item.sourceEndSec;
      prev.timelineEndSec = Math.max(prev.timelineEndSec, item.timelineEndSec);
    } else {
      coalescedWords.push({...item});
      prevSliceDur = itemSliceDur;
    }
  }

  return {
    resolved: true,
    enabled: true,
    cues: coalescedCues,
    rawCueSlices,
    words: coalescedWords,
    slices,
  };
}

/**
 * Projects `attachment` (or `state.timed_text` / `state.text_lanes`) onto the edited sequence clock,
 * accounting for non-destructive `trim_in` / `trim_out`, clip offsets, `box_windows`, `through_bridges`,
 * multi-track `visibleSpans`, `loop_to_start` trim, and inserted `insert` / `flf2va` bridge durations.
 */
export function conformTimedText(state, attachment = undefined) {
  const layout = buildSequenceLayout(state);
  const clips = layout.clipsMeta.map((c) => ({...c, cues: [], words: []}));

  let attachments = [];
  if (attachment !== undefined) {
    if (attachment != null) attachments = [attachment];
  } else if (state?.timed_text != null) {
    attachments = [state.timed_text];
  } else if (Array.isArray(state?.text_lanes) && state.text_lanes.length) {
    attachments = state.text_lanes.map((lane) => lane?.attachment).filter(Boolean);
  }

  if (!attachments.length) {
    return {
      resolved: false,
      enabled: false,
      cues: [],
      words: [],
      clips,
      bridges: layout.bridges,
      totalTimelineFrames: layout.totalTimelineFrames,
      totalOutputSec: layout.totalOutputSec,
    };
  }

  const allCues = [];
  const allWords = [];
  let anyResolved = false;
  let anyEnabled = false;

  for (let aIdx = 0; aIdx < attachments.length; aIdx += 1) {
    const part = conformSingleAttachment(state, attachments[aIdx], layout);
    if (part.resolved) anyResolved = true;
    if (part.enabled) anyEnabled = true;
    for (const c of part.cues) allCues.push(c);
    for (const rc of part.rawCueSlices ?? []) {
      if (rc.boxIndex != null && clips[rc.boxIndex]) clips[rc.boxIndex].cues.push(rc);
    }
    for (const w of part.words) {
      allWords.push(w);
    }
  }

  allCues.sort((a, b) => a.outputStartSec - b.outputStartSec || a.sourceStartSec - b.sourceStartSec);
  allWords.sort((a, b) => a.outputStartSec - b.outputStartSec || a.sourceStartSec - b.sourceStartSec);
  allWords.forEach((word, index) => {
    word.index = index;
    if (word.boxIndex != null && clips[word.boxIndex]) {
      clips[word.boxIndex].words.push(word);
    }
  });

  return {
    resolved: anyResolved,
    enabled: anyEnabled,
    cues: allCues,
    words: allWords,
    clips,
    bridges: layout.bridges,
    totalTimelineFrames: layout.totalTimelineFrames,
    totalOutputSec: layout.totalOutputSec,
  };
}
