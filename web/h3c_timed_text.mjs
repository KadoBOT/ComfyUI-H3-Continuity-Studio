// Exact transcript import and source/movie clocks; mirrors h3_continuity/timed_text.py.
import { FPS, resolvedAudio } from './h3c_timeline_model.mjs?v=c3bf39c62a91';
import {coalesceWindows} from './h3c_audio_windows.mjs?v=cfbd7df62e4f';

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
