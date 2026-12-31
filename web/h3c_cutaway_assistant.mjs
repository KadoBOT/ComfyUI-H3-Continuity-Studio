// Motivated Cutaway, Reaction & B-Roll Seam-Cover Layer Assistant (pure JS, zero GPU).
// 1-to-1 mirror of h3_continuity/cutaway_broll.py plus native <dialog> assistant UI.
// No ComfyUI imports so Node tests run directly with tests/web/fake_dom.mjs.
import { ensureThemeStyle } from './h3c_theme.mjs?v=51de5e61ad5a';
import { createModalFocusManager } from './h3c_focus_trap.mjs?v=b350e23a78be';

export const STYLE_ID = 'h3c-cutaway-assistant-style';
export const LAYERS_FEATURE = 'video-layers-1';
export const FPS = 24;
export const GRID = 17;
export const GRID_BASE = 5;
export const MAX_VIDEOS = 4;
export const MAX_LAYERS = 3;
export const MAX_FADE = 12;
export const DEFAULT_FADE = 6;
export const DEFAULT_CONTEXT_FRAMES = 39;
export const MIN_TAIL_GUARD = 17;
export const MAX_MEMORY_WINDOWS = 3;
const LETTERS = 'bcd';

export const RECIPE_KINDS = [
  'listener_reaction',
  'prop_or_hands_insert',
  'environment_cutaway',
  'reverse_angle_coverage',
];

export const PLACEMENT_MODES = [
  'mid_clip_insert',
  'head_seam_cover',
  'tail_bridge_lead',
];

const PLACEMENT_LABELS = {
  mid_clip_insert: 'Mid-Clip Reaction/Insert (keeps tail continuation)',
  head_seam_cover: 'Incoming Seam Cover',
  tail_bridge_lead: 'Outgoing Cut Lead',
};

const MEDIA_SLOT_RE = /^(?:image|audio|video|video_audio)\d+$/i;
const IMAGE_SLOT_RE = /^image[1-9]\d*$/i;
const AT_MENTION_RE = /(?<![\w@])@([A-Za-z][A-Za-z0-9_-]{0,39})(?![\w])/g;
const IMAGE_MENTION_RE = /(?<![\w@])@(image[1-9]\d*)(?!\w)/gi;
const SUBJECT_DEF_RE = /^[ \t]*(<Subject [1-9]\d*>)\s+is\s+([^\n]+)$/gm;
const DIALOGUE_TAG_RE = /<d>([\s\S]*?)(?:<\/d>|$)/gi;
const RECORDING_BLOCK_RE = /^[ \t]*(?:Dialogue from the recording:.*|From \d{2}:\d{2}\.\d{3} to \d{2}:\d{2}\.\d{3}:.*)$/gm;
const SHOT_HEADER_RE = /^[ \t]*\[Shot [1-9]\d*\][ \t]*/gm;
const SECTION_HEADER_RE = /^[ \t]*(?:subject_definitions|detailed_description|integrated_multimodal_description|overall_soundscape|non_diegetic_music|summary|retention_analysis|alignment|style)\s*:\s*/gim;
const NEGATION_CLAUSE_RE = /\b(?:no|not|never|without|avoid(?:ing)?|don't|do\s+not|doesn't|does\s+not|free\s+of)\b/i;
const BANNED_FX_RE = /\b(?:vignett(?:e|ed|ing)|film\s+grain|grain(?:y|iness)?|crackl(?:e|ed|ing)|35\s*mm|16\s*mm|anamorphic|vintage|analog(?:ue)?|scratch(?:es|ed|ing)?|light\s+leaks?|lens\s+flares?|letterbox(?:ed|ing)?|vhs|crt|flicker(?:s|ed|ing)?|overlays?)\b/gi;
const SPEECH_VERB_RE = /\b(?:speaks?|speaking|says?|saying|asks?|asking|tells?|telling|explains?|explaining|argues?|arguing|whispers?|whispering|shouts?|shouting|replies|replying|answers?|answering|talks?|talking|announces?|pleads?)\b/i;

const TACTILE_PROP_PATTERNS = [
  ['brass compass', /\b(?:brass\s+)?compass\b/i],
  ['pocket watch', /\b(?:pocket\s+|wrist)?watch\b/i],
  ['coffee mug', /\b(?:coffee\s+|ceramic\s+)?mug\b/i],
  ['teacup', /\b(?:tea)?cup\b/i],
  ['drinking glass', /\b(?:whiskey\s+|water\s+|wine\s+|drinking\s+)?glass\b/i],
  ['handwritten letter', /\b(?:handwritten\s+|folded\s+|sealed\s+)?letter\b/i],
  ['field notebook', /\b(?:field\s+|leather\s+)?(?:notebook|journal|ledger)\b/i],
  ['photograph', /\b(?:faded\s+|printed\s+|framed\s+)?photo(?:graph)?\b/i],
  ['folded map', /\b(?:folded\s+|paper\s+|nautical\s+)?map\b/i],
  ['metal keys', /\b(?:brass\s+|iron\s+|metal\s+|car\s+)?keys?\b/i],
  ['smartphone', /\b(?:smart)?phone\b/i],
  ['lantern', /\b(?:oil\s+|brass\s+|storm\s+)?lantern\b/i],
  ['candle flame', /\bcandles?\b/i],
  ['fountain pen', /\b(?:fountain\s+|ink\s+)?pen\b/i],
  ['manila dossier', /\b(?:manila\s+|case\s+)?(?:folder|dossier|envelope)\b/i],
  ['silver ring', /\b(?:silver\s+|gold\s+|wedding\s+|signet\s+)?ring\b/i],
  ['badge', /\b(?:detective\s+|metal\s+|id\s+)?badge\b/i],
  ['steering wheel', /\bsteering\s+wheel\b/i],
  ['hands', /\b(?:hands|fingers|knuckles|palms)\b/i],
];

const LIGHTING_PATTERNS = [
  ['warm amber tungsten light', /\b(?:amber|tungsten|warm\s+lamp|warm\s+glow|warm\s+key)\b/i],
  ['golden-hour sunlight', /\b(?:golden\s+hour|sunset\s+light|late-afternoon\s+sun\w*)\b/i],
  ['cool rain-streaked neon reflections', /\b(?:neon|rain-lit|rain-streaked)\b/i],
  ['cool blue moonlight', /\b(?:moonlit|moonlight|cool\s+night)\b/i],
  ['soft diffused daylight', /\b(?:daylight|window\s+light|overcast|morning\s+light|sunlit)\b/i],
  ['flickering hearth firelight', /\b(?:firelight|hearth|campfire|candlelit|candlelight)\b/i],
  ['crisp overhead fluorescent light', /\b(?:fluorescent|overhead\s+light\w*)\b/i],
  ['moody low-key directional light', /\b(?:low-key|shadowy|dimly\s+lit|chiaroscuro)\b/i],
];

const ENV_PATTERNS = [
  ['harbor diner booth', /\bdiner(?:\s+booth)?\b/i],
  ['rain-slicked city street', /\b(?:city\s+)?(?:street|alley|sidewalk|crosswalk)\b/i],
  ['wood-paneled study', /\b(?:study|library|office|desk)\b/i],
  ['kitchen counter', /\bkitchen\b/i],
  ['train compartment', /\b(?:train|compartment|carriage|subway)\b/i],
  ['harbor pier', /\b(?:harbor|pier|dock|wharf)\b/i],
  ['forest clearing', /\b(?:forest|woods|clearing|trail)\b/i],
  ['stone corridor', /\b(?:corridor|hallway|stairwell|chamber)\b/i],
  ['apartment living room', /\b(?:apartment|living\s+room|parlor|bedroom)\b/i],
  ['cockpit cabin', /\b(?:cockpit|bridge|cabin|helm)\b/i],
];

function halfUpRound(value) {
  return Math.floor(Number(value) + 0.5);
}

function isRecord(value) {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function escapeRegExp(text) {
  return String(text).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function trimChars(str, chars) {
  let s = String(str ?? '');
  let start = 0;
  let end = s.length;
  while (start < end && chars.includes(s[start])) start += 1;
  while (end > start && chars.includes(s[end - 1])) end -= 1;
  return s.slice(start, end);
}

function tracksEnabled(doc) {
  return Array.isArray(doc?.tracks) && doc.tracks.length > 0;
}

function rawBoxFrames(box) {
  if (typeof box?.frames === 'number' && Number.isFinite(box.frames)) {
    return Math.max(1, halfUpRound(box.frames));
  }
  if (typeof box?.seconds === 'number' && Number.isFinite(box.seconds)) {
    return Math.max(1, halfUpRound(box.seconds * FPS));
  }
  return 192;
}

function trackOrderIndices(doc, index) {
  const boxes = Array.isArray(doc?.boxes) ? doc.boxes : [];
  if (!(index >= 0 && index < boxes.length)) return [];
  if (!tracksEnabled(doc)) return boxes.map((_, i) => i);
  const targetTrack = boxes[index]?.track;
  const same = [];
  for (let i = 0; i < boxes.length; i += 1) {
    if (isRecord(boxes[i]) && boxes[i].track === targetTrack) {
      const startVal = Number.isInteger(boxes[i].start) ? boxes[i].start : 0;
      same.push([startVal, i]);
    }
  }
  same.sort((a, b) => (a[0] - b[0]) || (a[1] - b[1]));
  return same.map(([, i]) => i);
}

function playedFramesRaw(box, fresh) {
  const raw = rawBoxFrames(box);
  if (box?.exact === true || box?.imported === true) return Math.max(1, raw);
  const offset = fresh ? GRID_BASE : 0;
  return GRID * Math.max(1, halfUpRound((raw - offset) / GRID)) + offset;
}

function visibleFramesWithPlayed(box, played) {
  const freeze = box?.freeze;
  const rendered = isRecord(freeze) && Number.isInteger(freeze.frames) && freeze.frames > 0
    ? freeze.frames
    : played;
  const trimIn = Number.isInteger(box?.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const trimOut = Number.isInteger(box?.trim_out) && box.trim_out > 0 ? box.trim_out : rendered;
  return Math.max(0, Math.min(rendered, trimOut) - trimIn);
}

function computeClipTiming(doc) {
  const boxes = Array.isArray(doc?.boxes) ? doc.boxes : [];
  const n = boxes.length;
  if (!n) return [];
  const info = Array.from({ length: n }, (_, i) => ({
    index: i,
    is_fresh: true,
    played: 1,
    visible: 1,
    start_frame: 0,
    end_frame: 0,
    prev_on_track: null,
    prev_adjacent: null,
    next_adjacent: null,
  }));

  if (!tracksEnabled(doc)) {
    let cursor = 0;
    for (let i = 0; i < n; i += 1) {
      const b = isRecord(boxes[i]) ? boxes[i] : {};
      const fresh = Boolean(b.cut) || i === 0;
      const played = playedFramesRaw(b, fresh);
      const visible = visibleFramesWithPlayed(b, played);
      info[i].is_fresh = fresh;
      info[i].played = played;
      info[i].visible = visible;
      info[i].start_frame = cursor;
      info[i].end_frame = cursor + visible;
      info[i].prev_on_track = i > 0 ? i - 1 : null;
      info[i].prev_adjacent = i > 0 ? i - 1 : null;
      info[i].next_adjacent = i + 1 < n ? i + 1 : null;
      cursor += visible;
    }
    return info;
  }

  const tracksSeen = [];
  for (let i = 0; i < n; i += 1) {
    const tid = isRecord(boxes[i]) ? boxes[i].track : null;
    if (!tracksSeen.includes(tid)) tracksSeen.push(tid);
  }
  for (const tid of tracksSeen) {
    const ordered = [];
    for (let i = 0; i < n; i += 1) {
      if (isRecord(boxes[i]) && boxes[i].track === tid) {
        ordered.push([Number.isInteger(boxes[i].start) ? boxes[i].start : 0, i]);
      }
    }
    ordered.sort((a, b) => (a[0] - b[0]) || (a[1] - b[1]));
    let prevIdx = null;
    let prevEnd = -1;
    for (const [startVal, idx] of ordered) {
      const b = boxes[idx];
      const adjacentPrev = prevIdx !== null && prevEnd === startVal ? prevIdx : null;
      const fresh = Boolean(b.cut) || adjacentPrev === null;
      const played = playedFramesRaw(b, fresh);
      const visible = visibleFramesWithPlayed(b, played);
      info[idx].is_fresh = fresh;
      info[idx].played = played;
      info[idx].visible = visible;
      info[idx].start_frame = startVal;
      info[idx].end_frame = startVal + visible;
      info[idx].prev_on_track = prevIdx;
      info[idx].prev_adjacent = adjacentPrev;
      if (adjacentPrev !== null) info[adjacentPrev].next_adjacent = idx;
      prevIdx = idx;
      prevEnd = startVal + visible;
    }
  }
  return info;
}

function cleanPositivePhrase(text, maxLen = 120) {
  if (typeof text !== 'string' || !text.trim()) return '';
  let cleaned = text.replace(DIALOGUE_TAG_RE, ' ');
  cleaned = cleaned.replace(RECORDING_BLOCK_RE, ' ');
  cleaned = cleaned.replace(SHOT_HEADER_RE, ' ');
  cleaned = cleaned.replace(SECTION_HEADER_RE, ' ');
  const clauses = cleaned.split(/[.!?;]+|\n+/);
  const kept = [];
  for (const rawClause of clauses) {
    let clause = trimChars(rawClause.replace(/\s+/g, ' '), ' ,:-');
    if (!clause) continue;
    if (NEGATION_CLAUSE_RE.test(clause)) continue;
    clause = clause.replace(BANNED_FX_RE, '');
    clause = trimChars(clause.replace(/\s{2,}/g, ' '), ' ,:-');
    if (clause.length >= 4) kept.push(clause);
  }
  const joined = trimChars(kept.join(', '), ' ,.');
  if (joined.length > maxLen) {
    const prefix = joined.slice(0, maxLen);
    const sp = prefix.lastIndexOf(' ');
    const cut = trimChars(sp >= 0 ? prefix.slice(0, sp) : prefix, ' ,;:-');
    return cut || trimChars(prefix, ' ,;:-');
  }
  return joined;
}

function disabledSlots(doc) {
  const raw = isRecord(doc) && Array.isArray(doc.disabled_refs) ? doc.disabled_refs : [];
  return new Set(
    raw
      .filter((s) => typeof s === 'string' && s.trim())
      .map((s) => s.replace(/^@/, '').toLowerCase()),
  );
}

function resolveEntityAtClip(entity, boxPosById, clipIndex, disabledSet = null) {
  const disabled = disabledSet ?? new Set();
  const looks = Array.isArray(entity?.looks) ? entity.looks : [];
  let bestPos = -1;
  let activeLook = null;
  for (const look of looks) {
    if (!isRecord(look)) continue;
    const fromId = look.from;
    const pos = typeof fromId === 'string' && boxPosById.has(fromId) ? boxPosById.get(fromId) : -1;
    if (pos >= 0 && pos <= clipIndex && pos >= bestPos) {
      bestPos = pos;
      activeLook = look;
    }
  }
  const rawDesc = activeLook && typeof activeLook.description === 'string' && activeLook.description.trim()
    ? activeLook.description
    : (entity?.description ?? '');
  const rawPics = activeLook && Array.isArray(activeLook.pictures) && activeLook.pictures.length > 0
    ? activeLook.pictures
    : (Array.isArray(entity?.pictures) ? entity.pictures : []);
  const pics = rawPics
    .filter((p) => typeof p === 'string' && IMAGE_SLOT_RE.test(p.replace(/^@/, '')) && !disabled.has(p.replace(/^@/, '').toLowerCase()))
    .map((p) => p.replace(/^@/, '').toLowerCase());
  let cleanDesc = String(rawDesc || '').replace(/,?\s*(?:in|from)\s+@image\d+|@image\d+/gi, '');
  cleanDesc = cleanPositivePhrase(cleanDesc, 110);
  const pins = (Array.isArray(entity?.pins) ? entity.pins : [])
    .filter((pin) => isRecord(pin) && typeof pin.box === 'string' && Number.isInteger(pin.frame) && pin.frame >= 0)
    .map((pin) => ({ box: String(pin.box), frame: pin.frame }));
  return {
    id: String(entity?.id ?? ''),
    kind: String(entity?.kind ?? 'character'),
    name: String(entity?.name ?? '').trim() || String(entity?.id ?? ''),
    description: cleanDesc,
    pictures: pics,
    look_start_index: bestPos >= 0 ? bestPos : 0,
    pins,
  };
}

function boxMentionsEntity(box, entity) {
  const eid = entity.id;
  const schedule = box?.schedule;
  if (isRecord(schedule)) {
    if (Array.isArray(schedule.entities) && schedule.entities.includes(eid)) return true;
    if (schedule.place === eid) return true;
  }
  if (isRecord(box?.cast) && Object.values(box.cast).includes(eid)) return true;
  const text = String(box?.prompt ?? '');
  if (entity.name) {
    const nameRe = new RegExp(`(?<!\\w)@?${escapeRegExp(entity.name)}(?!\\w)`, 'i');
    if (nameRe.test(text)) return true;
  }
  for (const pic of entity.pictures) {
    const picRe = new RegExp(`(?<![\\w@])@${escapeRegExp(pic)}(?!\\w)`, 'i');
    if (picRe.test(text)) return true;
  }
  return false;
}

function extractSpeechInfo(doc, timingInfo, clipIndex) {
  const boxes = Array.isArray(doc?.boxes) ? doc.boxes : [];
  const box = clipIndex >= 0 && clipIndex < boxes.length && isRecord(boxes[clipIndex]) ? boxes[clipIndex] : {};
  const clipT = timingInfo[clipIndex];
  const startF = clipT.start_frame;
  const played = clipT.played;
  const endF = startF + played;
  const disabled = new Set(Array.isArray(doc?.disabled_refs) ? doc.disabled_refs : []);

  const speakers = [];
  const windows = [];

  const addSpeaker = (name) => {
    const clean = String(name ?? '').trim().replace(/^@/, '');
    if (clean && speakers.every((s) => s.toLowerCase() !== clean.toLowerCase())) {
      speakers.push(clean);
    }
  };

  if (box.dialogue !== 'manual' && isRecord(doc?.dialogue)) {
    const cues = Array.isArray(doc.dialogue.cues) ? doc.dialogue.cues : [];
    const audioClips = Array.isArray(doc?.audio_clips) ? doc.audio_clips : [];
    for (const cue of cues) {
      if (!isRecord(cue) || cue.portrayal === 'voiceover') continue;
      if (typeof cue.start !== 'number' || typeof cue.end !== 'number' || cue.end <= cue.start) continue;
      const rec = isRecord(cue.recording) ? cue.recording : {};
      const slot = rec.slot;
      if (typeof slot === 'string' && disabled.has(slot)) continue;
      const ac = typeof slot === 'string'
        ? audioClips.find((a) => isRecord(a) && a.slot === slot)
        : null;
      let seqS;
      let seqE;
      if (ac && typeof ac.start === 'number' && typeof ac.source_start === 'number' && typeof ac.duration === 'number') {
        const low = ac.source_start;
        const high = low + ac.duration;
        const ovS = Math.max(cue.start, low);
        const ovE = Math.min(cue.end, high);
        if (ovE - ovS <= 1e-6) continue;
        seqS = ac.start + (ovS - low);
        seqE = ac.start + (ovE - low);
      } else {
        seqS = cue.start;
        seqE = cue.end;
      }
      const f0 = Math.floor(seqS * FPS + 1e-6);
      const f1 = Math.ceil(seqE * FPS - 1e-6);
      if (f1 > startF && f0 < endF) {
        const loc0 = Math.max(0, Math.min(played - 1, f0 - startF));
        const loc1 = Math.max(loc0 + 1, Math.min(played, f1 - startF));
        const spk = String(cue.speaker ?? '').trim();
        addSpeaker(spk);
        windows.push({
          start_frame: loc0,
          end_frame: loc1,
          speaker: spk,
          text: String(cue.text ?? '').trim(),
        });
      }
    }
  }

  const ps = box.prompt_spec;
  if (isRecord(ps) && Array.isArray(ps.shots)) {
    const shots = ps.shots.filter(isRecord);
    for (let sIdx = 0; sIdx < shots.length; sIdx += 1) {
      const shot = shots[sIdx];
      const dList = Array.isArray(shot.dialogue) ? shot.dialogue : [];
      if (!dList.length) continue;
      const startMs = typeof shot.start_ms === 'number' ? shot.start_ms : 0;
      const nextMs = sIdx + 1 < shots.length && typeof shots[sIdx + 1].start_ms === 'number'
        ? shots[sIdx + 1].start_ms
        : (played * 1000.0 / FPS);
      const loc0 = Math.max(0, Math.min(played - 1, halfUpRound(startMs * FPS / 1000.0)));
      const loc1 = Math.max(loc0 + 1, Math.min(played, halfUpRound(nextMs * FPS / 1000.0)));
      for (const dItem of dList) {
        if (!isRecord(dItem) || dItem.voiceover === true) continue;
        const spk = String(dItem.speakers || dItem.identity || '').trim();
        const txt = String(dItem.text || '').trim();
        if (spk || txt) {
          addSpeaker(spk);
          windows.push({
            start_frame: loc0,
            end_frame: loc1,
            speaker: spk,
            text: txt,
          });
        }
      }
    }
  }

  const tt = doc?.timed_text;
  if (isRecord(tt)) {
    const segs = tt.segments ?? tt.lines ?? tt.cues ?? [];
    if (Array.isArray(segs)) {
      for (const seg of segs) {
        if (!isRecord(seg)) continue;
        if (typeof seg.start !== 'number' || typeof seg.end !== 'number' || seg.end <= seg.start) continue;
        const f0 = Math.floor(seg.start * FPS + 1e-6);
        const f1 = Math.ceil(seg.end * FPS - 1e-6);
        if (f1 > startF && f0 < endF) {
          const loc0 = Math.max(0, Math.min(played - 1, f0 - startF));
          const loc1 = Math.max(loc0 + 1, Math.min(played, f1 - startF));
          const spk = String(seg.speaker ?? '').trim();
          addSpeaker(spk);
          windows.push({
            start_frame: loc0,
            end_frame: loc1,
            speaker: spk,
            text: String(seg.text ?? '').trim(),
          });
        }
      }
    }
  }

  const promptText = String(box.prompt ?? '');
  const sharedText = String(doc?.prompt ?? '');
  const dMatches = [...promptText.matchAll(DIALOGUE_TAG_RE)]
    .map((m) => String(m[1] ?? '').trim())
    .filter(Boolean);
  const hasDTag = dMatches.length > 0 || sharedText.toLowerCase().includes('<d>');
  const hasSpeechVerb = SPEECH_VERB_RE.test(promptText);
  if (hasDTag && !windows.length) {
    windows.push({
      start_frame: Math.max(0, halfUpRound(played * 0.15)),
      end_frame: Math.max(1, halfUpRound(played * 0.82)),
      speaker: speakers[0] ?? '',
      text: dMatches[0] ?? '',
    });
  }

  if ((windows.length || hasDTag || hasSpeechVerb) && !speakers.length) {
    const m = promptText.match(/(?:@([A-Za-z][A-Za-z0-9_-]{1,30})|\b([A-Z][a-z]{1,20}))\s+(?:speaks?|says?|asks?|tells?|explains?|argues?|whispers?|shouts?|replies|talks?)\b/);
    if (m) addSpeaker(m[1] || m[2]);
  }

  windows.sort((a, b) => (a.start_frame - b.start_frame) || (a.end_frame - b.end_frame));
  const speaks = Boolean(windows.length || hasDTag || hasSpeechVerb);
  return [speaks, speakers, windows];
}

function extractEnvironmentAndLighting(doc, sceneBoxes, currentBox, placeEntity) {
  const envParts = [];
  const lightParts = [];

  if (placeEntity) {
    const pName = placeEntity.name;
    const pDesc = placeEntity.description;
    const pPics = placeEntity.pictures;
    const picTag = pPics.length ? ` (@${pPics[0]})` : '';
    if (pDesc && !pDesc.toLowerCase().includes(pName.toLowerCase())) {
      envParts.push(`${pName}${picTag}, ${pDesc}`);
    } else {
      envParts.push(`${pDesc || pName}${picTag}`);
    }
  }

  const orderedBoxes = [currentBox, ...sceneBoxes.filter((b) => b !== currentBox)];
  for (const candidate of orderedBoxes) {
    const ps = candidate?.prompt_spec;
    if (!isRecord(ps)) continue;
    const shots = Array.isArray(ps.shots) ? ps.shots : [];
    for (const shot of shots) {
      if (!isRecord(shot)) continue;
      const lt = shot.lighting;
      if (isRecord(lt)) {
        for (const key of ['lighting', 'light_direction', 'colour_contrast', 'atmosphere']) {
          const val = cleanPositivePhrase(String(lt[key] ?? ''), 70);
          if (val && !lightParts.includes(val)) lightParts.push(val);
        }
      }
      const ef = shot.environment_feedback;
      if (isRecord(ef)) {
        const val = cleanPositivePhrase(String(ef.physical_response ?? ''), 70);
        if (val && !envParts.length) envParts.push(val);
      }
    }
    if (lightParts.length && envParts.length) break;
  }

  const combinedPrompts = [
    String(currentBox?.prompt ?? ''),
    ...sceneBoxes.map((b) => String(b?.prompt ?? '')),
    String(doc?.prompt ?? ''),
  ].join(' ');

  if (!envParts.length) {
    for (const [label, pattern] of ENV_PATTERNS) {
      if (pattern.test(combinedPrompts)) {
        envParts.push(label);
        break;
      }
    }
  }

  if (!lightParts.length) {
    for (const [label, pattern] of LIGHTING_PATTERNS) {
      if (pattern.test(combinedPrompts)) {
        lightParts.push(label);
        if (lightParts.length >= 2) break;
      }
    }
  }

  if (!lightParts.length && isRecord(doc?.bible) && isRecord(doc.bible.style)) {
    const lookStyle = cleanPositivePhrase(String(doc.bible.style.look ?? ''), 70);
    if (lookStyle) lightParts.push(lookStyle);
  }

  const envSummary = envParts[0] || 'the active scene environment';
  const lightSummary = lightParts.length
    ? lightParts.slice(0, 2).join(', ')
    : 'consistent natural scene key and ambient fill lighting';
  return [envSummary, lightSummary];
}

function extractTactileFocus(currentBox, props) {
  const inClipProps = props.filter((p) => p.in_clip);
  const chosenProps = inClipProps.length ? inClipProps : props;
  if (chosenProps.length) {
    const top = chosenProps[0];
    const picTag = top.pictures.length ? ` (@${top.pictures[0]})` : '';
    const desc = top.description && !top.description.toLowerCase().includes(top.name.toLowerCase())
      ? `${top.name}${picTag}, ${top.description}`
      : `${top.description || top.name}${picTag}`;
    return [desc, top.id.startsWith('e') ? [top.id] : [], top.pictures.slice(0, 1)];
  }

  const ps = currentBox?.prompt_spec;
  if (isRecord(ps) && Array.isArray(ps.shots)) {
    for (const shot of ps.shots) {
      if (!isRecord(shot)) continue;
      const st = shot.subject_state;
      if (isRecord(st) && typeof st.hands === 'string' && st.hands.trim()) {
        const handsClean = cleanPositivePhrase(st.hands, 80);
        if (handsClean) return [handsClean, [], []];
      }
    }
  }

  const promptText = String(currentBox?.prompt ?? '');
  for (const [label, pattern] of TACTILE_PROP_PATTERNS) {
    if (pattern.test(promptText)) {
      if (label === 'hands') {
        return ['expressive hands resting with natural tactile detail in the foreground', [], []];
      }
      return [`the ${label} held in steady close detail`, [], []];
    }
  }

  return ['foreground hands and tabletop surface textures in quiet tactile stillness', [], []];
}

export function cutawayBlockedReason(stateOrDoc, clipIndex, contextFrames = DEFAULT_CONTEXT_FRAMES) {
  if (!isRecord(stateOrDoc)) return 'Timeline state is unavailable.';
  const boxes = stateOrDoc.boxes;
  if (!Array.isArray(boxes) || !(clipIndex >= 0 && clipIndex < boxes.length) || !isRecord(boxes[clipIndex])) {
    return 'Select a clip first.';
  }
  const box = boxes[clipIndex];
  if (box.imported === true) {
    return 'Imported video clips cannot host H3 cutaway layers; use a multi-track cutaway clip instead.';
  }
  if (isRecord(box.freeze)) {
    return 'Freeze-frame clips cannot host H3 cutaway layers.';
  }
  const layersList = Array.isArray(box.layers) ? box.layers : [];
  if (layersList.length >= MAX_LAYERS) {
    return `A clip holds at most ${MAX_VIDEOS} videos.`;
  }
  const timingInfo = computeClipTiming(stateOrDoc);
  const clipT = timingInfo[clipIndex];
  const following = clipT.next_adjacent;
  const downstreamContinues = Boolean(following !== null && !timingInfo[following].is_fresh);
  for (const testPlacement of PLACEMENT_MODES) {
    if (testPlacement === 'tail_bridge_lead' && downstreamContinues) continue;
    for (const testFade of [DEFAULT_FADE, 0]) {
      const win = planCutawayWindow(stateOrDoc, clipIndex, {
        placement: testPlacement,
        fade: testFade,
        context_frames: contextFrames,
      });
      if (win.ok) return '';
    }
  }
  return `Clip ${clipIndex + 1} (${clipT.played} frames) is too short for a cutaway swap.`;
}

export function analyzeCutawayContext(
  stateOrDoc,
  clipIndex,
  { context_frames: contextFramesArg = undefined, contextFrames = undefined } = {},
) {
  const effCtx = contextFramesArg ?? contextFrames ?? DEFAULT_CONTEXT_FRAMES;
  if (!isRecord(stateOrDoc)) {
    return { ok: false, blocked_reason: 'Timeline state is unavailable.' };
  }
  const boxes = stateOrDoc.boxes;
  if (!Array.isArray(boxes) || !(clipIndex >= 0 && clipIndex < boxes.length) || !isRecord(boxes[clipIndex])) {
    return { ok: false, blocked_reason: 'Select a clip first.' };
  }

  const box = boxes[clipIndex];
  const timingInfo = computeClipTiming(stateOrDoc);
  const clipT = timingInfo[clipIndex];
  const played = clipT.played;
  const existingLayers = Array.isArray(box.layers) ? box.layers : [];
  const existingCount = existingLayers.length;
  const nextLetter = existingCount < LETTERS.length ? LETTERS[existingCount] : 'x';
  const nextLabel = `${clipIndex + 1}${nextLetter}`;

  const trackIndices = trackOrderIndices(stateOrDoc, clipIndex);
  const posInTrack = Math.max(0, trackIndices.indexOf(clipIndex));

  let sceneStartPos = 0;
  for (let p = 0; p <= posInTrack; p += 1) {
    const idx = trackIndices[p];
    const b = boxes[idx];
    if (p === 0 || (Boolean(b.cut) && Boolean(b.new_scene)) || Boolean(b.plate_changes?.length)) {
      sceneStartPos = p;
    }
  }
  let sceneEndPos = posInTrack;
  for (let p = posInTrack + 1; p < trackIndices.length; p += 1) {
    const idx = trackIndices[p];
    const b = boxes[idx];
    if (Boolean(b.cut) && Boolean(b.new_scene)) break;
    sceneEndPos = p;
  }

  const sceneIndices = trackIndices.slice(sceneStartPos, sceneEndPos + 1);
  const sceneBoxes = sceneIndices.map((i) => boxes[i]);

  const followingIdx = clipT.next_adjacent;
  const downstreamContinues = Boolean(followingIdx !== null && !timingInfo[followingIdx].is_fresh);

  let [speaks, speakerNames, speechWindows] = extractSpeechInfo(stateOrDoc, timingInfo, clipIndex);
  const speakerLower = new Set(speakerNames.map((s) => s.toLowerCase()));

  const disabledSet = disabledSlots(stateOrDoc);
  const boxPosById = new Map();
  boxes.forEach((b, i) => {
    if (isRecord(b) && typeof b.id === 'string') boxPosById.set(b.id, i);
  });

  const bibleEntities = isRecord(stateOrDoc.bible) && Array.isArray(stateOrDoc.bible.entities)
    ? stateOrDoc.bible.entities
    : [];
  const resolvedEntities = bibleEntities
    .filter((ent) => isRecord(ent) && typeof ent.id === 'string')
    .map((ent) => resolveEntityAtClip(ent, boxPosById, clipIndex, disabledSet));

  const characters = [];
  const props = [];
  let placeEntity = null;

  for (const ent of resolvedEntities) {
    const inClip = boxMentionsEntity(box, ent);
    const inScene = inClip || sceneIndices.some((i) => i !== clipIndex && boxMentionsEntity(boxes[i], ent));
    if (!inScene) continue;
    if (ent.kind === 'character') {
      const lowName = ent.name.toLowerCase();
      const isSpk = speakerLower.has(lowName)
        || speakerNames.some((s) => s && (lowName.includes(s.toLowerCase()) || s.toLowerCase().includes(lowName)));
      characters.push({
        id: ent.id,
        name: ent.name,
        description: ent.description,
        pictures: ent.pictures,
        in_clip: inClip,
        is_speaker: isSpk,
        look_start_index: ent.look_start_index,
        pins: ent.pins,
      });
    } else if (ent.kind === 'prop') {
      props.push({
        id: ent.id,
        name: ent.name,
        description: ent.description,
        pictures: ent.pictures,
        in_clip: inClip,
        look_start_index: ent.look_start_index,
        pins: ent.pins,
      });
    } else if (ent.kind === 'place') {
      if (placeEntity === null || inClip) {
        placeEntity = {
          id: ent.id,
          name: ent.name,
          description: ent.description,
          pictures: ent.pictures,
          look_start_index: ent.look_start_index,
          pins: ent.pins,
        };
      }
    }
  }

  const knownNames = new Set([
    ...characters.map((c) => c.name.toLowerCase()),
    ...props.map((p) => p.name.toLowerCase()),
    ...(placeEntity ? [placeEntity.name.toLowerCase()] : []),
  ]);

  const neighborOrder = [clipIndex, ...sceneIndices.filter((i) => i !== clipIndex)];
  for (const idx of neighborOrder) {
    const b = boxes[idx];
    const pText = String(b?.prompt ?? '');

    for (const subjMatch of pText.matchAll(SUBJECT_DEF_RE)) {
      const rawLine = String(subjMatch[2] ?? '').trim().replace(/\.+$/, '');
      const pics = [...rawLine.matchAll(IMAGE_MENTION_RE)]
        .map((m) => m[1].toLowerCase())
        .filter((slot) => !disabledSet.has(slot));
      const nameMatch = rawLine.match(/^([A-Z][A-Za-z0-9' -]{1,24})(?:,|\s+\(@image|\s+in\s+@image)/);
      const candName = (nameMatch ? nameMatch[1].trim() : subjMatch[1]).trim();
      if (knownNames.has(candName.toLowerCase())) continue;
      knownNames.add(candName.toLowerCase());
      const descClean = cleanPositivePhrase(
        rawLine.replace(/,?\s*(?:in|from)\s+@image\d+|\(@image\d+\)|@image\d+/gi, ''),
        100,
      );
      characters.push({
        id: `subj_${characters.length + 1}`,
        name: candName,
        description: descClean,
        pictures: pics.slice(0, 1),
        in_clip: idx === clipIndex,
        is_speaker: speakerLower.has(candName.toLowerCase()),
        look_start_index: sceneIndices[0],
        pins: [],
      });
    }

    const ps = b?.prompt_spec;
    if (isRecord(ps) && Array.isArray(ps.subject_definitions)) {
      for (const sdef of ps.subject_definitions) {
        if (!isRecord(sdef)) continue;
        const target = String(sdef.target ?? '').trim();
        const rawDesc = String(sdef.description ?? '').trim();
        const srcs = (Array.isArray(sdef.sources) ? sdef.sources : [])
          .filter((s) => isRecord(s) && typeof s.slot === 'string' && IMAGE_SLOT_RE.test(s.slot.replace(/^@/, '')) && !disabledSet.has(s.slot.replace(/^@/, '').toLowerCase()))
          .map((s) => s.slot.replace(/^@/, '').toLowerCase());
        const nameM = rawDesc.match(/^([A-Z][A-Za-z0-9' -]{1,24})(?:,|$)/);
        const candName = nameM ? nameM[1].trim() : target;
        if (!candName || knownNames.has(candName.toLowerCase())) continue;
        knownNames.add(candName.toLowerCase());
        characters.push({
          id: `spec_${characters.length + 1}`,
          name: candName,
          description: cleanPositivePhrase(rawDesc, 100),
          pictures: srcs.slice(0, 1),
          in_clip: idx === clipIndex,
          is_speaker: speakerLower.has(candName.toLowerCase()),
          look_start_index: sceneIndices[0],
          pins: [],
        });
      }
    }

    for (const m of pText.matchAll(AT_MENTION_RE)) {
      const handle = m[1];
      const low = handle.toLowerCase();
      if (low === 'chunk' || MEDIA_SLOT_RE.test(low) || knownNames.has(low)) continue;
      knownNames.add(low);
      const display = handle.slice(0, 1).toUpperCase() + handle.slice(1);
      const isPropHandle = TACTILE_PROP_PATTERNS.some(([lbl, pat]) => lbl !== 'hands' && pat.test(handle));
      if (isPropHandle) {
        props.push({
          id: `mention_prop_${props.length + 1}`,
          name: display,
          description: display.replace(/_/g, ' ').replace(/-/g, ' '),
          pictures: [],
          in_clip: idx === clipIndex,
          look_start_index: sceneIndices[0],
          pins: [],
        });
      } else {
        characters.push({
          id: `mention_char_${characters.length + 1}`,
          name: display,
          description: display.replace(/_/g, ' ').replace(/-/g, ' '),
          pictures: [],
          in_clip: idx === clipIndex,
          is_speaker: speakerLower.has(low),
          look_start_index: sceneIndices[0],
          pins: [],
        });
      }
    }
  }

  if (speaks && characters.length && !characters.some((c) => c.is_speaker)) {
    const inClipChars = characters.filter((c) => c.in_clip);
    const primary = inClipChars.length ? inClipChars[0] : characters[0];
    primary.is_speaker = true;
    if (!speakerNames.length) speakerNames = [primary.name];
  }

  const [envSummary, lightSummary] = extractEnvironmentAndLighting(stateOrDoc, sceneBoxes, box, placeEntity);
  const [tactileDesc] = extractTactileFocus(box, props);

  const allowedPlacements = ['mid_clip_insert', 'head_seam_cover'];
  const placementNotes = {};
  if (downstreamContinues) {
    placementNotes.tail_bridge_lead =
      `Disabled because Clip ${followingIdx + 1} continues seamlessly from Clip ${clipIndex + 1}; `
      + `closing frames must return to ${clipIndex + 1} · main.`;
  } else {
    allowedPlacements.push('tail_bridge_lead');
  }

  const blocked = cutawayBlockedReason(stateOrDoc, clipIndex, effCtx);

  return {
    ok: blocked === '',
    blocked_reason: blocked,
    clip_index: clipIndex,
    clip_number: clipIndex + 1,
    box_id: String(box.id ?? `box${clipIndex + 1}`),
    played_frames: played,
    existing_layer_count: existingCount,
    next_layer_label: nextLabel,
    is_fresh: clipT.is_fresh,
    is_new_scene: Boolean(box.cut && box.new_scene),
    scene_start_index: sceneIndices[0],
    scene_end_index: sceneIndices[sceneIndices.length - 1],
    downstream_continues: downstreamContinues,
    following_index: followingIdx,
    speaks,
    speaker_names: speakerNames,
    speech_windows: speechWindows,
    characters: characters.map((c) => ({
      id: c.id,
      name: c.name,
      description: c.description,
      pictures: c.pictures,
      in_clip: c.in_clip,
      is_speaker: c.is_speaker,
    })),
    props: props.map((p) => ({
      id: p.id,
      name: p.name,
      description: p.description,
      pictures: p.pictures,
      in_clip: p.in_clip,
    })),
    place: placeEntity
      ? {
          id: placeEntity.id,
          name: placeEntity.name,
          description: placeEntity.description,
          pictures: placeEntity.pictures,
        }
      : null,
    environment_summary: envSummary,
    lighting_summary: lightSummary,
    tactile_focus: tactileDesc,
    allowed_placements: allowedPlacements,
    placement_notes: placementNotes,
  };
}

function onScreenBars(boxId, cuts, frames) {
  const bars = [{ id: boxId, start: 0, end: frames }];
  for (const cut of cuts) {
    bars[bars.length - 1].end = Math.trunc(cut.at);
    bars.push({ id: String(cut.to), start: Math.trunc(cut.at), end: frames });
  }
  return bars;
}

function room(fade, frames) {
  const lo = 1 + Math.floor(fade / 2);
  const hi = Math.min(frames - Math.floor((fade + 1) / 2), frames - 1);
  const gap = Math.max(fade, 1);
  return { lo, hi, gap };
}

function clampCutsInPlace(cuts, fade, frames) {
  const { lo, hi, gap } = room(fade, frames);
  for (let i = 0; i < cuts.length; i += 1) {
    const low = i > 0 ? cuts[i - 1].at + gap : lo;
    cuts[i].at = Math.max(Math.trunc(cuts[i].at), low);
  }
  for (let i = cuts.length - 1; i >= 0; i -= 1) {
    const high = i < cuts.length - 1 ? cuts[i + 1].at - gap : hi;
    cuts[i].at = Math.min(Math.trunc(cuts[i].at), high);
  }
  return cuts.every((cut, i) => cut.at >= lo && cut.at <= hi && (i === 0 || cut.at - cuts[i - 1].at >= gap));
}

function normalizeAlternatingCuts(boxId, cuts) {
  const sorted = [...cuts].sort((a, b) => Math.trunc(a.at) - Math.trunc(b.at));
  const out = [];
  let screen = boxId;
  for (const cut of sorted) {
    const toId = String(cut.to);
    const atVal = Math.trunc(cut.at);
    if (toId === screen) continue;
    if (out.length && out[out.length - 1].at === atVal) {
      out[out.length - 1] = { at: atVal, to: toId };
      const prevScreen = out.length >= 2 ? out[out.length - 2].to : boxId;
      if (out[out.length - 1].to === prevScreen) {
        out.pop();
        screen = prevScreen;
        continue;
      }
    } else {
      out.push({ at: atVal, to: toId });
    }
    screen = toId;
  }
  return out;
}

function cutsValid(boxId, allLayerIds, cuts, fade, frames, { requireMainClosing, tailGuard }) {
  if (!cuts.length) return false;
  const { lo, hi, gap } = room(fade, frames);
  let screen = boxId;
  const shown = new Set([boxId]);
  let lastAt = null;
  for (const cut of cuts) {
    const at = Math.trunc(cut.at);
    const to = String(cut.to);
    if (!(at >= lo && at <= hi)) return false;
    if (lastAt !== null && at - lastAt < gap) return false;
    if (to === screen) return false;
    screen = to;
    lastAt = at;
    shown.add(to);
  }
  for (const lid of allLayerIds) {
    if (!shown.has(lid)) return false;
  }
  if (requireMainClosing) {
    if (screen !== boxId) return false;
    if (lastAt !== null && frames - lastAt < tailGuard) return false;
  }
  return true;
}

function buildMergedCuts(
  boxId,
  allLayerIds,
  existingCuts,
  newLayerId,
  inFrame,
  outFrame,
  fade,
  played,
  { returnsToMain, tailGuard },
) {
  const { lo, hi, gap } = room(fade, played);
  const maxReturnAt = returnsToMain ? Math.min(hi, played - tailGuard) : hi;

  if (!existingCuts.length) {
    const raw = returnsToMain
      ? [{ at: inFrame, to: newLayerId }, { at: outFrame, to: boxId }]
      : [{ at: inFrame, to: newLayerId }];
    const trial = structuredClone(raw);
    if (
      clampCutsInPlace(trial, fade, played)
      && cutsValid(boxId, allLayerIds, trial, fade, played, { requireMainClosing: returnsToMain, tailGuard })
    ) {
      return trial;
    }
    return null;
  }

  const bars = onScreenBars(boxId, existingCuts, played);

  const attemptWindow = (wIn, wOut) => {
    const kept = existingCuts.filter((c) => !(c.at >= wIn && c.at <= wOut));
    let resumeId = boxId;
    for (const bar of bars) {
      if (bar.start <= wOut && wOut < bar.end) {
        resumeId = bar.id;
        break;
      }
    }
    const added = [{ at: wIn, to: newLayerId }];
    if (returnsToMain || wOut < played) {
      const targetAfter = returnsToMain && !kept.some((c) => c.at > wOut) ? boxId : resumeId;
      added.push({
        at: Math.min(wOut, targetAfter === boxId && returnsToMain ? maxReturnAt : hi),
        to: targetAfter,
      });
    }
    let combined = normalizeAlternatingCuts(boxId, [...kept, ...added]);
    if (returnsToMain && combined.length && combined[combined.length - 1].to !== boxId) {
      combined.push({ at: maxReturnAt, to: boxId });
      combined = normalizeAlternatingCuts(boxId, combined);
    }
    if (!clampCutsInPlace(combined, fade, played)) return null;
    if (returnsToMain && combined[combined.length - 1].to === boxId && played - combined[combined.length - 1].at < tailGuard) {
      combined[combined.length - 1].at = maxReturnAt;
      for (let i = combined.length - 2; i >= 0; i -= 1) {
        combined[i].at = Math.min(combined[i].at, combined[i + 1].at - gap);
      }
      if (!clampCutsInPlace(combined, fade, played)) return null;
    }
    if (cutsValid(boxId, allLayerIds, combined, fade, played, { requireMainClosing: returnsToMain, tailGuard })) {
      return combined;
    }
    return null;
  };

  const direct = attemptWindow(inFrame, outFrame);
  if (direct !== null) return direct;

  const rankedBars = [...bars].sort((a, b) => {
    const lenDiff = (b.end - b.start) - (a.end - a.start);
    if (lenDiff !== 0) return lenDiff;
    return (b.id === boxId ? 1 : 0) - (a.id === boxId ? 1 : 0);
  });
  for (const bar of rankedBars) {
    const bLo = Math.max(lo, bar.start + (bar.start > 0 ? gap : 0));
    const bHi = Math.min(returnsToMain ? maxReturnAt : hi, bar.end - (bar.end < played ? gap : 0));
    let cand = null;
    if (returnsToMain) {
      if (bHi - bLo < gap) continue;
      const midIn = bLo + Math.max(0, Math.floor((bHi - bLo - gap) / 3));
      const midOut = Math.min(bHi, Math.max(midIn + gap, midIn + Math.max(gap, Math.floor((bHi - bLo) / 2))));
      cand = attemptWindow(midIn, midOut);
    } else {
      if (bHi < bLo) continue;
      const midIn = Math.floor((bLo + bHi) / 2);
      cand = attemptWindow(midIn, played);
    }
    if (cand !== null) return cand;
  }
  return null;
}

function usedIds(doc) {
  const used = new Set();
  for (const key of ['boxes', 'bridges', 'markers', 'tracks', 'overlap_switches']) {
    const items = doc?.[key];
    if (!Array.isArray(items)) continue;
    for (const item of items) {
      if (isRecord(item) && typeof item.id === 'string' && item.id) used.add(item.id);
      if (key === 'boxes' && isRecord(item) && Array.isArray(item.layers)) {
        for (const layer of item.layers) {
          if (isRecord(layer) && typeof layer.id === 'string' && layer.id) used.add(layer.id);
        }
      }
    }
  }
  return used;
}

function nextLayerId(doc, clipIndex) {
  const boxes = Array.isArray(doc?.boxes) ? doc.boxes : [];
  const rawBoxId = clipIndex >= 0 && clipIndex < boxes.length
    ? String(boxes[clipIndex]?.id ?? `b${clipIndex + 1}`)
    : `b${clipIndex + 1}`;
  const stem = rawBoxId.toLowerCase().replace(/[^a-z0-9]/g, '').slice(0, 24) || `b${clipIndex + 1}`;
  const used = usedIds(doc);
  let n = 1;
  while (used.has(`${stem}c${n}`)) n += 1;
  return `${stem}c${n}`;
}

function deriveCutawaySeed(boxSeed, layerOrder) {
  const base = Number.isInteger(boxSeed) && boxSeed >= 0 ? boxSeed : 1000;
  return ((base + 101 * (layerOrder + 1)) & 0x7FFFFFFF) || 101;
}

export function planCutawayWindow(
  stateOrDoc,
  clipIndex,
  {
    placement = 'mid_clip_insert',
    fade = DEFAULT_FADE,
    in_frame: inFrameArg = undefined,
    out_frame: outFrameArg = undefined,
    inFrame = undefined,
    outFrame = undefined,
    layer_id: layerIdArg = undefined,
    layerId = undefined,
    speech_windows: speechWindowsArg = undefined,
    speechWindows = undefined,
    context_frames: contextFramesArg = undefined,
    contextFrames = undefined,
  } = {},
) {
  if (!isRecord(stateOrDoc)) {
    return { ok: false, blocked_reason: 'Timeline state is unavailable.' };
  }
  const boxes = stateOrDoc.boxes;
  if (!Array.isArray(boxes) || !(clipIndex >= 0 && clipIndex < boxes.length) || !isRecord(boxes[clipIndex])) {
    return { ok: false, blocked_reason: 'Select a clip first.' };
  }

  const box = boxes[clipIndex];
  const boxId = String(box.id ?? `box${clipIndex + 1}`);
  if (box.imported === true) {
    return { ok: false, blocked_reason: 'Imported video clips cannot host H3 cutaway layers.' };
  }
  if (isRecord(box.freeze)) {
    return { ok: false, blocked_reason: 'Freeze-frame clips cannot host H3 cutaway layers.' };
  }

  const effPlacement = PLACEMENT_MODES.includes(placement) ? placement : 'mid_clip_insert';
  const fadeVal = Math.max(0, Math.min(MAX_FADE, halfUpRound(Number.isFinite(Number(fade)) ? Number(fade) : DEFAULT_FADE)));
  const rawCtx = contextFramesArg ?? contextFrames ?? DEFAULT_CONTEXT_FRAMES;
  const ctxVal = Math.max(0, halfUpRound(Number.isFinite(Number(rawCtx)) ? Number(rawCtx) : DEFAULT_CONTEXT_FRAMES));
  const after = Math.floor((fadeVal + 1) / 2);

  const timingInfo = computeClipTiming(stateOrDoc);
  const clipT = timingInfo[clipIndex];
  const played = clipT.played;
  const followingIdx = clipT.next_adjacent;
  const downstreamContinues = Boolean(followingIdx !== null && !timingInfo[followingIdx].is_fresh);

  const existingLayers = (Array.isArray(box.layers) ? box.layers : []).filter((item) => isRecord(item) && item.id);
  if (existingLayers.length >= MAX_LAYERS) {
    return { ok: false, blocked_reason: `A clip holds at most ${MAX_VIDEOS} videos.` };
  }

  if (effPlacement === 'tail_bridge_lead' && downstreamContinues) {
    return {
      ok: false,
      blocked_reason:
        `Outgoing Cut Lead is disabled because Clip ${followingIdx + 1} continues seamlessly from `
        + `Clip ${clipIndex + 1}; use Mid-Clip Reaction/Insert or Incoming Seam Cover to keep the closing `
        + 'frames on the main video.',
    };
  }

  const chosenLayerId = layerIdArg ?? layerId;
  const previewLayerId = chosenLayerId ? String(chosenLayerId) : nextLayerId(stateOrDoc, clipIndex);
  const allLayerIds = [...existingLayers.map((item) => String(item.id)), previewLayerId];
  const rawCuts = isRecord(box.switch) && Array.isArray(box.switch.cuts) ? box.switch.cuts : [];
  const existingCuts = rawCuts
    .filter((c) => isRecord(c) && typeof c.at === 'number' && typeof c.to === 'string')
    .map((c) => ({ at: Math.trunc(c.at), to: String(c.to) }));

  const { lo, hi, gap } = room(fadeVal, played);
  const returnsToMain = effPlacement !== 'tail_bridge_lead' || downstreamContinues;
  const minPureTail = MIN_TAIL_GUARD + after;
  const fullCarryTail = Math.max(MIN_TAIL_GUARD, ctxVal) + after;
  let tailGuard = 0;
  if (returnsToMain) {
    if (downstreamContinues && (Math.min(hi, played - fullCarryTail) - lo >= gap)) {
      tailGuard = fullCarryTail;
    } else {
      tailGuard = minPureTail;
    }
  }

  let effSpeechWindows = speechWindowsArg ?? speechWindows;
  if (!Array.isArray(effSpeechWindows)) {
    [, , effSpeechWindows] = extractSpeechInfo(stateOrDoc, timingInfo, clipIndex);
  }

  const reqIn = inFrameArg !== undefined ? inFrameArg : inFrame;
  const reqOut = outFrameArg !== undefined ? outFrameArg : outFrame;
  let chosenIn;
  let chosenOut;

  if (returnsToMain) {
    const maxOut = Math.min(hi, played - tailGuard);
    if (maxOut - lo < gap) {
      return {
        ok: false,
        blocked_reason:
          `Clip ${clipIndex + 1} (${played} frames) is too short for a cutaway + return bracket `
          + `with a ${fadeVal}-frame fade while keeping ${tailGuard} tail frames on the main video.`,
        placement: effPlacement,
        fade: fadeVal,
        played_frames: played,
      };
    }
    let defIn;
    let defOut;
    if (effPlacement === 'head_seam_cover') {
      defIn = maxOut - lo >= gap + 4 ? Math.min(lo + 2, maxOut - gap) : lo;
      const targetHold = Math.min(42, Math.max(gap, halfUpRound(played * 0.40)));
      defOut = Math.min(maxOut, Math.max(defIn + gap, defIn + targetHold));
    } else {
      const targetHold = Math.min(48, Math.max(gap, Math.min(maxOut - lo, Math.max(18, halfUpRound(played * 0.38)))));
      let center;
      if (effSpeechWindows.length > 0) {
        const w0 = effSpeechWindows[0];
        const anchor = halfUpRound(w0.start_frame + (w0.end_frame - w0.start_frame) * 0.58);
        const halfHold = Math.floor(targetHold / 2);
        center = Math.max(lo + halfHold, Math.min(maxOut - halfHold, anchor));
      } else {
        center = halfUpRound((lo + maxOut) * 0.52);
      }
      defIn = Math.max(lo, Math.min(maxOut - targetHold, center - Math.floor(targetHold / 2)));
      defOut = Math.min(maxOut, Math.max(defIn + gap, defIn + targetHold));
    }
    chosenIn = reqIn != null ? Math.max(lo, Math.min(maxOut - gap, halfUpRound(Number(reqIn)))) : defIn;
    chosenOut = reqOut != null
      ? Math.max(chosenIn + gap, Math.min(maxOut, halfUpRound(Number(reqOut))))
      : Math.max(chosenIn + gap, Math.min(maxOut, defOut));
  } else {
    if (hi < lo) {
      return {
        ok: false,
        blocked_reason: `Clip ${clipIndex + 1} (${played} frames) is too short for a ${fadeVal}-frame fade.`,
        placement: effPlacement,
        fade: fadeVal,
        played_frames: played,
      };
    }
    const leadLen = Math.max(18, gap, halfUpRound(played * 0.38));
    const defIn = Math.max(lo, Math.min(hi, played - leadLen));
    chosenIn = reqIn != null ? Math.max(lo, Math.min(hi, halfUpRound(Number(reqIn)))) : defIn;
    chosenOut = played;
  }

  const mergedCuts = buildMergedCuts(
    boxId,
    allLayerIds,
    existingCuts,
    previewLayerId,
    chosenIn,
    chosenOut,
    fadeVal,
    played,
    { returnsToMain, tailGuard },
  );
  if (mergedCuts === null) {
    return {
      ok: false,
      blocked_reason:
        `Clip ${clipIndex + 1} does not have enough room alongside its existing video swaps `
        + `for another cutaway with a ${fadeVal}-frame fade.`,
      placement: effPlacement,
      fade: fadeVal,
      played_frames: played,
    };
  }

  const bars = onScreenBars(boxId, mergedCuts, played);
  const cutawayBars = bars.filter((b) => b.id === previewLayerId);
  const effIn = cutawayBars.length ? cutawayBars[0].start : chosenIn;
  const effOut = cutawayBars.length ? cutawayBars[0].end : chosenOut;
  const closingId = bars.length ? bars[bars.length - 1].id : boxId;
  const tailMain = closingId === boxId ? played - bars[bars.length - 1].start : 0;
  const pureTailMain = closingId === boxId
    ? Math.max(0, played - (bars[bars.length - 1].start + (mergedCuts.length ? after : 0)))
    : 0;
  const tailStartCarry = Math.max(0, played - ctxVal);
  const tailZeroVae = (!downstreamContinues) || (
    closingId === boxId && mergedCuts.every((c) => Math.trunc(c.at) + after <= tailStartCarry)
  );

  const nextLabel = `${clipIndex + 1}${LETTERS[existingLayers.length]}`;
  const labelMap = new Map([
    [boxId, `${clipIndex + 1} · main`],
    [previewLayerId, nextLabel],
  ]);
  existingLayers.forEach((item, idxL) => {
    labelMap.set(String(item.id), `${clipIndex + 1}${LETTERS[idxL]}`);
  });

  const labeledBars = bars.map((b) => ({
    id: b.id,
    label: labelMap.get(b.id) ?? b.id,
    role: b.id === boxId ? 'main' : (b.id === previewLayerId ? 'cutaway' : 'layer'),
    start: b.start,
    end: b.end,
  }));

  return {
    ok: true,
    blocked_reason: '',
    placement: effPlacement,
    fade: fadeVal,
    played_frames: played,
    lo,
    hi,
    max_out: returnsToMain ? Math.min(hi, played - tailGuard) : played,
    in_frame: effIn,
    out_frame: effOut,
    duration_frames: Math.max(0, effOut - effIn),
    tail_main_frames: tailMain,
    pure_tail_main_frames: pureTailMain,
    returns_to_main: closingId === boxId,
    closing_video: closingId,
    preserves_downstream_continue: (!downstreamContinues) || (closingId === boxId && pureTailMain >= MIN_TAIL_GUARD),
    tail_carry_zero_vae: tailZeroVae,
    cuts: mergedCuts,
    bars: labeledBars,
  };
}

function planCutawayMemory(doc, timingInfo, clipIndex, sceneStartIndex, targetEntities, placeEntity) {
  const boxes = Array.isArray(doc?.boxes) ? doc.boxes : [];
  const trackIndices = trackOrderIndices(doc, clipIndex);
  const clipStart = timingInfo[clipIndex].start_frame;

  const isValidEarlier = (srcIdx, frame) => {
    if (!(srcIdx >= 0 && srcIdx < boxes.length) || srcIdx === clipIndex) return false;
    const srcPlayed = timingInfo[srcIdx].played;
    if (!(frame >= 0 && frame < srcPlayed)) return false;
    if (!tracksEnabled(doc)) return srcIdx < clipIndex;
    return timingInfo[srcIdx].start_frame + frame < clipStart;
  };

  const cleanMomentFrame = (srcIdx, preferStart = false) => {
    const b = boxes[srcIdx];
    const played = timingInfo[srcIdx].played;
    const trimIn = Number.isInteger(b?.trim_in) && b.trim_in > 0 ? b.trim_in : 0;
    const trimOut = Number.isInteger(b?.trim_out) && b.trim_out > 0 ? b.trim_out : played;
    const effEnd = Math.max(trimIn + 1, Math.min(played, trimOut));
    if (tracksEnabled(doc)) {
      const maxBeforeClip = clipStart - timingInfo[srcIdx].start_frame - 1;
      if (maxBeforeClip < 0) return -1;
      const upper = Math.min(played - 1, maxBeforeClip);
      if (preferStart) return Math.min(upper, Math.max(0, trimIn));
      return Math.min(upper, Math.max(0, Math.min(trimIn, upper), Math.min(effEnd - 5, upper)));
    }
    if (preferStart) return Math.min(played - 1, Math.max(0, trimIn));
    return Math.min(played - 1, Math.max(trimIn, effEnd - 5));
  };

  const earlierTrack = trackIndices.filter((i) =>
    i !== clipIndex && (!tracksEnabled(doc) ? i < clipIndex : timingInfo[i].start_frame < clipStart),
  );
  const hasAnyEarlierBox = earlierTrack.length > 0 || (
    tracksEnabled(doc) && boxes.some((_, i) => i !== clipIndex && timingInfo[i].start_frame < clipStart)
  );
  if (!hasAnyEarlierBox) {
    return ['scene', [], 'Same scene (Clip 1 establishing view)'];
  }

  const curBox = boxes[clipIndex];
  const prevIdx = timingInfo[clipIndex].prev_on_track;
  const [curSpeaks] = extractSpeechInfo(doc, timingInfo, clipIndex);
  const prevSpeaks = prevIdx !== null ? extractSpeechInfo(doc, timingInfo, prevIdx)[0] : false;
  const silentSameSceneReplay = Boolean(
    prevIdx !== null
    && !Boolean(curBox.new_scene && curBox.cut)
    && !(curSpeaks || prevSpeaks),
  );
  const budget = silentSameSceneReplay ? 2 : MAX_MEMORY_WINDOWS;

  const boxPosById = new Map();
  boxes.forEach((b, i) => {
    if (isRecord(b) && typeof b.id === 'string') boxPosById.set(b.id, i);
  });

  const moments = [];
  const anchorLabels = [];

  const pushMoment = (srcIdx, frame, label, shortTag) => {
    if (moments.length >= budget || !isValidEarlier(srcIdx, frame)) return;
    const srcId = String(boxes[srcIdx]?.id ?? '');
    if (!srcId) return;
    if (moments.some((m) => m.box === srcId && m.frame === frame)) return;
    moments.push({ box: srcId, frame: Math.trunc(frame), label });
    if (shortTag && !anchorLabels.includes(shortTag)) anchorLabels.push(shortTag);
  };

  for (const ent of targetEntities) {
    const lookStart = Math.trunc(ent.look_start_index ?? 0);
    const pins = Array.isArray(ent.pins) ? ent.pins : [];
    const validPins = [];
    pins.forEach((p, idxP) => {
      if (!boxPosById.has(p.box)) return;
      const pos = boxPosById.get(p.box);
      const fr = Math.trunc(p.frame);
      if (pos >= lookStart && isValidEarlier(pos, fr)) {
        validPins.push([pos, idxP, fr]);
      }
    });
    if (validPins.length) {
      validPins.sort((a, b) => (a[0] - b[0]) || (a[1] - b[1]) || (a[2] - b[2]));
      const bestPin = validPins[validPins.length - 1];
      pushMoment(bestPin[0], bestPin[2], `showing ${ent.name}`, ent.name);
      continue;
    }
    for (const srcIdx of earlierTrack) {
      if (srcIdx < lookStart) continue;
      if (boxMentionsEntity(boxes[srcIdx], ent)) {
        pushMoment(srcIdx, cleanMomentFrame(srcIdx, false), `showing ${ent.name}`, ent.name);
        break;
      }
    }
  }

  if (placeEntity && moments.length < budget) {
    const lookStart = Math.trunc(placeEntity.look_start_index ?? 0);
    for (let k = earlierTrack.length - 1; k >= 0; k -= 1) {
      const srcIdx = earlierTrack[k];
      if (srcIdx < lookStart) continue;
      if (boxMentionsEntity(boxes[srcIdx], placeEntity)) {
        pushMoment(srcIdx, cleanMomentFrame(srcIdx, false), `showing ${placeEntity.name}`, placeEntity.name);
        break;
      }
    }
  }

  const isNewScene = Boolean(curBox.cut && curBox.new_scene);
  if (!isNewScene) {
    if (sceneStartIndex !== clipIndex) {
      pushMoment(sceneStartIndex, cleanMomentFrame(sceneStartIndex, true), 'scene establishing view', 'Scene root');
    }
    if (prevIdx !== null && prevIdx >= sceneStartIndex) {
      pushMoment(prevIdx, cleanMomentFrame(prevIdx, false), 'latest state of the current scene', `Clip ${prevIdx + 1} tail`);
    }
  }

  if (moments.length) {
    const count = moments.length;
    const plural = count === 1 ? 'anchor' : 'anchors';
    const summaryTags = anchorLabels.slice(0, 2).join(' + ');
    const badge = `Selected (${count} ${plural}${summaryTags ? ` · ${summaryTags})` : ')'}`;
    return ['selected', moments, badge];
  }

  return ['scene', [], 'Same scene'];
}

function formatSubjectPhrase(subject, fallback) {
  if (!subject) return fallback;
  const name = subject.name;
  const pics = subject.pictures || [];
  const picTag = pics.length ? ` (@${pics[0]})` : '';
  const desc = subject.description || '';
  if (desc && desc.toLowerCase() !== name.toLowerCase() && !desc.toLowerCase().includes(name.toLowerCase())) {
    return `${name}${picTag}, ${desc}`;
  }
  if (desc && picTag && !desc.toLowerCase().includes(`@${pics[0]}`)) {
    return `${desc}${picTag}`;
  }
  return `${desc || name}${picTag}`;
}

export function recommendCutaways(
  stateOrDoc,
  clipIndex,
  {
    placement = null,
    fade = DEFAULT_FADE,
    context_frames: contextFramesArg = undefined,
    contextFrames = undefined,
  } = {},
) {
  const effCtx = contextFramesArg ?? contextFrames ?? DEFAULT_CONTEXT_FRAMES;
  const ctx = analyzeCutawayContext(stateOrDoc, clipIndex, { context_frames: effCtx });
  if (!isRecord(stateOrDoc) || !Array.isArray(stateOrDoc.boxes) || !(clipIndex >= 0 && clipIndex < stateOrDoc.boxes.length)) {
    return {
      ok: false,
      blocked_reason: ctx.blocked_reason || 'Select a clip first.',
      context: ctx,
      default_placement: 'mid_clip_insert',
      default_fade: DEFAULT_FADE,
      recipes: [],
    };
  }

  const fadeVal = Math.max(0, Math.min(MAX_FADE, halfUpRound(Number.isFinite(Number(fade)) ? Number(fade) : DEFAULT_FADE)));
  const chosenPlacement = placement && ctx.allowed_placements.includes(placement)
    ? placement
    : (ctx.allowed_placements.includes('mid_clip_insert') ? 'mid_clip_insert' : ctx.allowed_placements[0]);

  const timingInfo = computeClipTiming(stateOrDoc);
  const boxes = stateOrDoc.boxes;
  const box = boxes[clipIndex];
  const disabledSet = disabledSlots(stateOrDoc);
  const boxPosById = new Map();
  boxes.forEach((b, i) => {
    if (isRecord(b) && typeof b.id === 'string') boxPosById.set(b.id, i);
  });
  const bibleEntities = isRecord(stateOrDoc.bible) && Array.isArray(stateOrDoc.bible.entities)
    ? stateOrDoc.bible.entities
    : [];
  const resolvedById = new Map();
  for (const ent of bibleEntities) {
    if (isRecord(ent) && typeof ent.id === 'string') {
      resolvedById.set(ent.id, resolveEntityAtClip(ent, boxPosById, clipIndex, disabledSet));
    }
  }

  const chars = ctx.characters;
  const props = ctx.props;
  const placeInfo = ctx.place;
  const placeFull = placeInfo && resolvedById.has(placeInfo.id) ? resolvedById.get(placeInfo.id) : placeInfo;
  const envSummary = ctx.environment_summary;
  const lightSummary = ctx.lighting_summary;
  const speaks = ctx.speaks;
  const speakerNames = ctx.speaker_names;

  const nonSpeakers = chars.filter((c) => !c.is_speaker);
  const speakersList = chars.filter((c) => c.is_speaker);
  const listener = nonSpeakers.length
    ? nonSpeakers[0]
    : (chars.length >= 2 ? chars[1] : (chars.length && !speaks ? chars[0] : null));
  const primarySubject = speakersList.length
    ? speakersList[0]
    : (chars.find((c) => c.in_clip) || (chars.length ? chars[0] : null));

  const fullEntity = (item) => {
    if (!item) return [];
    if (resolvedById.has(item.id)) return [resolvedById.get(item.id)];
    return [{
      id: item.id,
      name: item.name,
      description: item.description,
      pictures: item.pictures,
      look_start_index: ctx.scene_start_index,
      pins: [],
    }];
  };

  const win = planCutawayWindow(stateOrDoc, clipIndex, {
    placement: chosenPlacement,
    fade: fadeVal,
    speech_windows: ctx.speech_windows,
    context_frames: effCtx,
  });

  // 1. listener_reaction
  const listenerPhrase = formatSubjectPhrase(listener, 'the attentive scene partner across the space');
  const listenerName = listener ? listener.name : 'Scene partner';
  const speakerLabel = speakerNames.length ? speakerNames[0] : (primarySubject ? primarySubject.name : 'the speaker');
  let lrScore;
  let lrSub;
  let lrRat;
  if (chars.length >= 2 && speaks) {
    lrScore = 96;
    lrSub = `Silent reaction of ${listenerName} while ${speakerLabel} speaks`;
    lrRat = `2+ scene characters with active speech; locks main dialogue audio to ${clipIndex + 1} · main while ${listenerName} listens silently.`;
  } else if (chars.length >= 2) {
    lrScore = 88;
    lrSub = `Silent reaction close-up of ${listenerName}`;
    lrRat = `2+ characters share this scene; cuts cleanly to ${listenerName}'s silent reaction in matched lighting.`;
  } else if (speaks) {
    lrScore = 78;
    lrSub = `Silent listener reaction while ${speakerLabel} speaks`;
    lrRat = `Active speech detected on Clip ${clipIndex + 1}; covers pose seams while keeping ${speakerLabel}'s audio continuous.`;
  } else {
    lrScore = 54;
    lrSub = 'Silent reaction medium close-up';
    lrRat = 'Covers mid-clip pacing or pose discontinuities with a calm, silent reaction shot.';
  }
  const lrPrompt =
    `Medium close-up reaction shot of ${listenerPhrase} listening intently with lips gently closed, `
    + `subtle attentive eye movement, and a calm measured breath inside ${envSummary}, `
    + `bathed in ${lightSummary}. Steady shallow-focus framing holds on composed expression and natural room stillness.`;
  const [lrMem, lrMems, lrBadge] = planCutawayMemory(
    stateOrDoc, timingInfo, clipIndex, ctx.scene_start_index, fullEntity(listener), placeFull,
  );

  // 2. prop_or_hands_insert
  const [tactileDesc, propEids, propSlots] = extractTactileFocus(box, props);
  const hasNamedProp = props.length > 0;
  const hasLexicalProp = tactileDesc !== 'foreground hands and tabletop surface textures in quiet tactile stillness';
  let prScore;
  let prTarget;
  let prSub;
  let prRat;
  if (hasNamedProp) {
    prScore = !(chars.length >= 2 && speaks) ? 90 : 86;
    prTarget = props[0].name;
    prSub = `Tight tactile insert on ${prTarget}`;
    prRat = `Named Cast prop ${prTarget} is active in this scene; bridges posture seams with a matched detail insert.`;
  } else if (hasLexicalProp) {
    prScore = 82;
    prTarget = tactileDesc;
    prSub = `Tight detail insert on ${tactileDesc}`;
    prRat = 'Concrete tactile object/hands detail detected in clip prompt; ideal editor cutaway to hide body-pose jumps.';
  } else {
    prScore = 66;
    prTarget = 'Hands & surface detail';
    prSub = 'Tactile hands & foreground detail insert';
    prRat = 'Classic film-editing hands/surface insert matched to active scene palette and key light.';
  }
  const prPrompt =
    `Tight close-up detail insert of ${tactileDesc} inside ${envSummary}, `
    + `illuminated by ${lightSummary}. Locked-off macro composition with shallow depth of field highlights `
    + 'authentic material texture and quiet physical continuity.';
  let propTargetEnts = propEids.filter((eid) => resolvedById.has(eid)).map((eid) => resolvedById.get(eid));
  if (!propTargetEnts.length && primarySubject) propTargetEnts = fullEntity(primarySubject);
  const [prMem, prMems, prBadge] = planCutawayMemory(
    stateOrDoc, timingInfo, clipIndex, ctx.scene_start_index, propTargetEnts, placeFull,
  );

  // 3. environment_cutaway
  const placeTitle = placeInfo ? placeInfo.name : envSummary;
  let envScore = placeInfo ? 76 : 70;
  if (!chars.length && !hasNamedProp) envScore = 89;
  const envPrompt =
    `Locked-off medium architectural and atmospheric cutaway of ${envSummary}, `
    + `bathed in ${lightSummary}. Calm steady framing captures spatial depth, surface reflections, `
    + 'and natural ambient stillness of the active location.';
  const [envMem, envMems, envBadge] = planCutawayMemory(
    stateOrDoc, timingInfo, clipIndex, ctx.scene_start_index, [], placeFull,
  );

  // 4. reverse_angle_coverage
  const revPhrase = formatSubjectPhrase(primarySubject, 'the primary subject in matched wardrobe');
  const revName = primarySubject ? primarySubject.name : 'Active subject';
  let revScore = primarySubject ? 74 : 60;
  if (chars.length === 1 && !speaks && !hasNamedProp) revScore = 85;
  const revAction = speaks
    ? 'holding an attentive composed expression with lips gently closed'
    : 'maintaining natural posture and steady eyeline continuity';
  const revPrompt =
    `Complementary three-quarter reverse-angle medium shot of ${revPhrase} ${revAction} `
    + `inside ${envSummary}, lit by ${lightSummary}. Camera holds a steady complementary angle `
    + 'preserving wardrobe, spatial axis, and directional lighting continuity.';
  const [revMem, revMems, revBadge] = planCutawayMemory(
    stateOrDoc, timingInfo, clipIndex, ctx.scene_start_index, fullEntity(primarySubject), placeFull,
  );

  const rawRecipes = [
    [0, {
      kind: 'listener_reaction',
      title: 'Listener Reaction',
      score: lrScore,
      subtitle: lrSub,
      rationale: lrRat,
      target_name: listenerName,
      target_entity_ids: listener && listener.id.startsWith('e') ? [listener.id] : [],
      reference_slots: listener ? listener.pictures.slice(0, 1) : [],
      prompt: lrPrompt,
      memory: lrMem,
      memories: lrMems,
      memory_badge: lrBadge,
    }],
    [1, {
      kind: 'prop_or_hands_insert',
      title: 'Prop / Detail Insert',
      score: prScore,
      subtitle: prSub,
      rationale: prRat,
      target_name: prTarget,
      target_entity_ids: propEids,
      reference_slots: propSlots,
      prompt: prPrompt,
      memory: prMem,
      memories: prMems,
      memory_badge: prBadge,
    }],
    [2, {
      kind: 'environment_cutaway',
      title: 'Environment Cutaway',
      score: envScore,
      subtitle: `Atmospheric cutaway of ${placeTitle}`,
      rationale: 'Anchors spatial geography and lighting while covering mid-clip pacing or seam transitions.',
      target_name: placeTitle,
      target_entity_ids: placeInfo && placeInfo.id.startsWith('e') ? [placeInfo.id] : [],
      reference_slots: placeInfo ? placeInfo.pictures.slice(0, 1) : [],
      prompt: envPrompt,
      memory: envMem,
      memories: envMems,
      memory_badge: envBadge,
    }],
    [3, {
      kind: 'reverse_angle_coverage',
      title: 'Reverse Angle Coverage',
      score: revScore,
      subtitle: `Complementary 3/4 coverage of ${revName}`,
      rationale: 'Motivated complementary camera angle with matched wardrobe, eyeline, and scene lighting.',
      target_name: revName,
      target_entity_ids: primarySubject && primarySubject.id.startsWith('e') ? [primarySubject.id] : [],
      reference_slots: primarySubject ? primarySubject.pictures.slice(0, 1) : [],
      prompt: revPrompt,
      memory: revMem,
      memories: revMems,
      memory_badge: revBadge,
    }],
  ];

  rawRecipes.sort((a, b) => (b[1].score - a[1].score) || (a[0] - b[0]));
  const recipes = rawRecipes.map(([, item], idx) => ({
    kind: item.kind,
    title: item.title,
    rank: idx + 1,
    score: item.score,
    recommended: idx === 0,
    subtitle: item.subtitle,
    rationale: item.rationale,
    target_name: item.target_name,
    target_entity_ids: item.target_entity_ids,
    reference_slots: item.reference_slots,
    prompt: item.prompt,
    memory: item.memory,
    memories: item.memories,
    memory_badge: item.memory_badge,
    window: structuredClone(win),
  }));

  return {
    ok: Boolean(ctx.ok && win.ok),
    blocked_reason: ctx.blocked_reason || win.blocked_reason || '',
    context: ctx,
    default_placement: chosenPlacement,
    default_fade: fadeVal,
    recipes,
  };
}

export function applyCutawayRecipe(
  stateOrDoc,
  clipIndex,
  {
    recipe_kind: recipeKindArg = undefined,
    recipeKind = undefined,
    placement = 'mid_clip_insert',
    fade = DEFAULT_FADE,
    in_frame: inFrameArg = undefined,
    out_frame: outFrameArg = undefined,
    inFrame = undefined,
    outFrame = undefined,
    prompt = null,
    layer_id: layerIdArg = undefined,
    layerId = undefined,
    seed = null,
    context_frames: contextFramesArg = undefined,
    contextFrames = undefined,
    mutate = false,
  } = {},
) {
  const effCtx = contextFramesArg ?? contextFrames ?? DEFAULT_CONTEXT_FRAMES;
  const recBundle = recommendCutaways(stateOrDoc, clipIndex, { placement, fade, context_frames: effCtx });
  if (!recBundle.context?.ok) {
    throw new Error(recBundle.context?.blocked_reason || 'Cannot add cutaway layer to this clip.');
  }

  const wantedKind = recipeKindArg ?? recipeKind;
  const recipes = recBundle.recipes;
  const chosen = wantedKind
    ? recipes.find((r) => r.kind === wantedKind)
    : (recipes[0] ?? null);
  if (!chosen) {
    throw new Error(`Unknown cutaway recipe '${wantedKind}'.`);
  }

  const target = mutate ? stateOrDoc : structuredClone(stateOrDoc);
  const used = usedIds(target);
  const requestedId = layerIdArg ?? layerId;
  const finalLayerId = typeof requestedId === 'string' && requestedId && !used.has(requestedId)
    ? requestedId
    : nextLayerId(target, clipIndex);

  const win = planCutawayWindow(target, clipIndex, {
    placement,
    fade,
    in_frame: inFrameArg !== undefined ? inFrameArg : inFrame,
    out_frame: outFrameArg !== undefined ? outFrameArg : outFrame,
    layer_id: finalLayerId,
    speech_windows: recBundle.context.speech_windows,
    context_frames: effCtx,
  });
  if (!win.ok) {
    throw new Error(win.blocked_reason || 'Cutaway swaps do not fit this clip.');
  }

  const box = target.boxes[clipIndex];
  const boxId = String(box.id);
  const existingLayers = Array.isArray(box.layers) ? [...box.layers] : [];

  let finalPrompt = typeof prompt === 'string' && prompt.trim() ? prompt.trim() : chosen.prompt;
  finalPrompt = finalPrompt.replace(/<\/?d>/gi, '').trim();

  const finalSeed = Number.isInteger(seed) && seed >= 0
    ? seed
    : deriveCutawaySeed(box.seed, existingLayers.length);

  const newLayer = {
    id: finalLayerId,
    seed: finalSeed,
    prompt: finalPrompt,
    first: '',
    last: '',
    previews: [],
    memory: chosen.memory,
    memories: structuredClone(chosen.memories),
    dialogue: 'cues',
  };

  existingLayers.push(newLayer);
  box.layers = existingLayers;
  delete box.loop_to_start;

  const prevSw = isRecord(box.switch) ? box.switch : {};
  const newSwitch = {
    cuts: win.cuts,
    fade: win.fade,
    sound: boxId,
  };
  if (isRecord(prevSw.align) && Object.keys(prevSw.align).length > 0) {
    newSwitch.align = structuredClone(prevSw.align);
  }
  box.switch = newSwitch;

  if (Array.isArray(target.bridges)) {
    const timingInfo = computeClipTiming(target);
    const nextAdj = timingInfo[clipIndex].next_adjacent;
    const nextId = nextAdj !== null ? String(target.boxes[nextAdj]?.id ?? '') : '';
    const blockedBefore = new Set([boxId, nextId]);
    const keptBridges = target.bridges.filter(
      (br) => !(isRecord(br) && br.mode === 'replace' && blockedBefore.has(br.before)),
    );
    if (keptBridges.length) target.bridges = keptBridges;
    else delete target.bridges;
  }

  let reqs = (Array.isArray(target.requires) ? target.requires : []).filter((r) => typeof r === 'string');
  const hasAnyReplace = Array.isArray(target.bridges)
    && target.bridges.some((br) => isRecord(br) && br.mode === 'replace');
  if (!hasAnyReplace && reqs.includes('replacement-bridges-1')) {
    reqs = reqs.filter((r) => r !== 'replacement-bridges-1');
  }
  if (!reqs.includes(LAYERS_FEATURE)) reqs.push(LAYERS_FEATURE);
  target.requires = [...new Set(reqs)].sort();

  const layerLabel = `${clipIndex + 1}${LETTERS[existingLayers.length - 1]}`;
  return {
    timeline: target,
    layer_id: finalLayerId,
    layer_label: layerLabel,
    recipe_kind: chosen.kind,
    placement: win.placement,
    fade: win.fade,
    in_frame: win.in_frame,
    out_frame: win.out_frame,
    returns_to_main: win.returns_to_main,
    closing_video: win.closing_video,
    sound: boxId,
    memory: newLayer.memory,
    memories: newLayer.memories,
    memory_badge: chosen.memory_badge,
  };
}

// ============================================================================
// Sleek Native <dialog> Cutaway & B-Roll Layer Assistant UI
// ============================================================================

const CSS = `
.h3cca-dialog:not([open]) { display: none; }
.h3cca-dialog[open] {
  position: fixed; inset: 0; margin: auto; padding: 0;
  width: min(720px, calc(100vw - 28px)); max-width: calc(100vw - 28px);
  max-height: min(760px, 88dvh);
  display: flex; flex-direction: column; overflow: hidden;
  background: var(--h3c-surface); color: var(--h3c-text);
  border: 1px solid var(--h3c-border); border-radius: var(--h3c-dialog-radius);
  font: 13px/1.45 system-ui, -apple-system, sans-serif;
  box-shadow: var(--h3c-dialog-shadow);
}
.h3cca-dialog:modal { overscroll-behavior: contain; }
.h3cca-dialog::backdrop {
  background: var(--h3c-backdrop);
  backdrop-filter: var(--h3c-backdrop-blur);
  overscroll-behavior: contain;
}
.h3cca-dialog * { box-sizing: border-box; }
.h3cca-dialog [hidden] { display: none !important; }

.h3cca-head {
  flex: 0 0 auto; display: flex; align-items: flex-start; justify-content: space-between; gap: 12px;
  padding: 14px 18px 12px; border-bottom: 1px solid var(--h3c-border); background: var(--h3c-surface-low);
}
.h3cca-title { margin: 0; font-size: 16px; font-weight: 600; color: var(--h3c-text-strong); }
.h3cca-subtitle { margin: 3px 0 0; font-size: 12px; color: var(--h3c-text-muted); }
.h3cca-close {
  flex: 0 0 auto; min-width: 28px; min-height: 28px; padding: 0 6px;
  border: 1px solid transparent; border-radius: var(--h3c-control-radius);
  background: transparent; color: var(--h3c-text-muted); font-size: 18px; line-height: 1; cursor: pointer;
}
.h3cca-close:hover { background: var(--h3c-surface-hover); color: var(--h3c-text-strong); }
.h3cca-close:focus-visible { outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset, 1px); }

.h3cca-body {
  flex: 1 1 auto; min-height: 0; overflow-y: auto;
  display: flex; flex-direction: column; gap: 14px; padding: 14px 18px 20px;
}
.h3cca-section { flex: 0 0 auto; display: flex; flex-direction: column; gap: 7px; }
.h3cca-section-head {
  display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
}
.h3cca-label {
  font-size: 11px; font-weight: 600; letter-spacing: 0.04em; text-transform: uppercase; color: var(--h3c-text-muted);
}

.h3cca-cards {
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px;
}
@media (max-width: 560px) {
  .h3cca-cards { grid-template-columns: 1fr; }
}
.h3cca-card {
  display: flex; flex-direction: column; align-items: flex-start; gap: 4px;
  padding: 10px 12px; text-align: left;
  border: 1px solid var(--h3c-border); border-radius: 8px;
  background: var(--h3c-surface-recessed); color: var(--h3c-text); cursor: pointer;
  transition: border-color 0.14s, background 0.14s;
}
.h3cca-card:hover { border-color: var(--h3c-border-strong); background: var(--h3c-surface-low); }
.h3cca-card.selected {
  border-color: var(--h3c-state-active-border); background: var(--h3c-accent-surface);
  box-shadow: inset 0 0 0 1px var(--h3b-pressed-line);
}
.h3cca-card:focus-visible { outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset, 1px); }
.h3cca-card-top {
  width: 100%; display: flex; align-items: center; justify-content: space-between; gap: 6px;
}
.h3cca-card-title { font-size: 13px; font-weight: 600; color: var(--h3c-text-strong); }
.h3cca-card-sub { font-size: 12px; color: var(--h3c-text); }
.h3cca-card-rat { font-size: 11px; color: var(--h3c-text-muted); line-height: 1.35; }

.h3cca-pill {
  display: inline-flex; align-items: center; padding: 1px 6px; border-radius: 4px;
  font-size: 11px; font-weight: 600; letter-spacing: 0.02em; white-space: nowrap;
  border: 1px solid var(--h3c-success-border); background: var(--h3c-success-surface); color: var(--h3c-success-text);
}
.h3cca-pill-info {
  border-color: var(--h3b-pressed-line); background: var(--h3c-accent-surface); color: var(--h3c-accent-text);
}
.h3cca-pill-warn {
  border-color: var(--h3c-warning-border); background: var(--h3c-warning-surface); color: var(--h3c-warning-text);
}

.h3cca-modes {
  display: flex; flex-wrap: wrap; gap: 6px;
}
.h3cca-mode-btn {
  flex: 1 1 auto; min-height: 32px; padding: 5px 10px;
  border: 1px solid var(--h3c-border); border-radius: var(--h3c-control-radius);
  background: var(--h3c-surface-recessed); color: var(--h3c-text); font: 500 12px/1.25 system-ui, sans-serif;
  cursor: pointer; text-align: center;
}
.h3cca-mode-btn:hover:not(:disabled) { border-color: var(--h3c-border-strong); background: var(--h3c-surface-low); }
.h3cca-mode-btn.active {
  border-color: var(--h3c-state-active-border); background: var(--h3b-pressed); color: var(--h3c-text-on-accent);
}
.h3cca-mode-btn:disabled { opacity: 0.45; cursor: not-allowed; }
.h3cca-mode-btn:focus-visible { outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset, 1px); }

.h3cca-controls {
  display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px;
  padding: 10px 12px; border: 1px solid var(--h3c-border); border-radius: 8px; background: var(--h3c-surface-recessed);
}
@media (max-width: 560px) {
  .h3cca-controls { grid-template-columns: 1fr; }
}
.h3cca-field { display: flex; flex-direction: column; gap: 4px; }
.h3cca-field-label { font-size: 11px; font-weight: 500; color: var(--h3c-text-muted); }
.h3cca-field-row { display: flex; align-items: center; gap: 6px; }
.h3cca-number {
  width: 76px; min-height: 28px; padding: 3px 7px;
  border: 1px solid var(--h3c-border-strong); border-radius: 5px;
  background: var(--h3c-surface); color: var(--h3c-text-strong); font: 500 12px/1.2 system-ui, sans-serif;
}
.h3cca-number:disabled { opacity: 0.45; }
.h3cca-hint { font-size: 11px; color: var(--h3c-text-muted); }

.h3cca-preview-wrap {
  display: flex; flex-direction: column; gap: 6px;
  padding: 10px 12px; border: 1px solid var(--h3c-border); border-radius: 8px; background: var(--h3c-surface-recessed);
}
.h3cca-preview-bar {
  display: flex; width: 100%; height: 26px; border-radius: var(--h3c-control-radius); overflow: hidden;
  border: 1px solid var(--h3c-border); background: var(--h3c-media-backdrop);
}
.h3cca-seg {
  display: flex; align-items: center; justify-content: center;
  min-width: 0; padding: 0 6px; font-size: 11px; font-weight: 600;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.h3cca-seg-main { background: var(--h3c-accent-surface); color: var(--h3c-accent-text); }
.h3cca-seg-cutaway { background: var(--h3c-badge-b-surface); color: var(--h3c-badge-b-text); border-left: 1px solid var(--h3c-badge-b-border); border-right: 1px solid var(--h3c-badge-b-border); }
.h3cca-seg-layer { background: var(--h3c-purple-surface); color: var(--h3c-purple-text); }
.h3cca-preview-caption {
  display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
  font-size: 11px; color: var(--h3c-text-muted);
}

.h3cca-badges { display: flex; flex-wrap: wrap; gap: 6px; }

.h3cca-textarea {
  width: 100%; min-height: 78px; padding: 8px 10px; resize: vertical;
  border: 1px solid var(--h3c-border-strong); border-radius: var(--h3c-control-radius);
  background: var(--h3c-surface-recessed); color: var(--h3c-text-strong); font: 12.5px/1.45 system-ui, sans-serif;
}
.h3cca-textarea:focus-visible { outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset, 1px); }
.h3cca-link {
  padding: 0; border: 0; background: transparent; color: var(--h3c-focus-color);
  font: 500 11px/1.2 system-ui, sans-serif; cursor: pointer;
}
.h3cca-link:hover { text-decoration: underline; }

.h3cca-error {
  padding: 8px 10px; border: 1px solid var(--h3c-danger-surface-border); border-radius: var(--h3c-control-radius);
  background: var(--h3c-danger-surface); color: var(--h3c-danger-text); font-size: 12px;
}

.h3cca-foot {
  flex: 0 0 auto; display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 12px 18px; border-top: 1px solid var(--h3c-border); background: var(--h3c-surface-low);
}
.h3cca-check {
  display: inline-flex; align-items: center; gap: 7px; font-size: 12px; color: var(--h3c-text); cursor: pointer;
}
.h3cca-check input[type="checkbox"] { margin: 0; accent-color: var(--h3b-accent); }
.h3cca-foot-actions { display: flex; align-items: center; gap: 8px; margin-left: auto; }
.h3cca-btn {
  display: inline-flex; align-items: center; justify-content: center;
  min-height: 32px; padding: 5px 13px; border-radius: var(--h3c-control-radius);
  border: 1px solid var(--h3b-line); background: var(--h3b-bg); color: var(--h3b-text);
  font: 500 13px/1.2 system-ui, sans-serif; cursor: pointer; white-space: nowrap;
}
.h3cca-btn:hover:not(:disabled) { background: var(--h3b-hover); border-color: var(--h3b-hover-line); }
.h3cca-btn:disabled { opacity: 0.45; cursor: default; }
.h3cca-btn:focus-visible { outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset, 1px); }
.h3cca-btn-primary {
  background: var(--h3b-accent); border-color: var(--h3b-accent-line); color: var(--h3c-text-on-accent); font-weight: 600;
}
.h3cca-btn-primary:hover:not(:disabled) { background: var(--h3b-accent-hover); border-color: var(--h3b-accent-hover-line); }
`;

function ensureStyle() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head || document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function domEl(tag, className = '', text = '') {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function framesToSec(frames) {
  return (Number(frames || 0) / FPS).toFixed(1);
}

function lintCutawayPrompt(text) {
  const warnings = [];
  if (/<d>/i.test(text)) {
    warnings.push('Spoken <d> tags will be stripped on commit so the cutaway stays silent while main audio plays.');
  }
  if (NEGATION_CLAUSE_RE.test(text)) {
    warnings.push('CFG=1 tip: prefer positive physical cues (e.g. "lips gently closed") over negations ("not speaking").');
  }
  BANNED_FX_RE.lastIndex = 0;
  if (BANNED_FX_RE.test(text)) {
    warnings.push('Avoid screen-level film FX words in cutaway prompts so visual tone stays matched to the scene.');
  }
  BANNED_FX_RE.lastIndex = 0;
  return warnings;
}

let dialogCounter = 0;

export function openCutawayAssistantDialog({
  state,
  clipIndex,
  contextFrames = DEFAULT_CONTEXT_FRAMES,
  container = null,
  onCommit = null,
} = {}) {
  ensureStyle();
  const initialBundle = recommendCutaways(state, clipIndex, { context_frames: contextFrames });
  const ctx = initialBundle.context ?? { clip_number: clipIndex + 1, played_frames: 0, allowed_placements: ['mid_clip_insert'], placement_notes: {} };

  let activeKind = initialBundle.recipes[0]?.kind ?? 'listener_reaction';
  let activePlacement = initialBundle.default_placement ?? 'mid_clip_insert';
  let activeFade = initialBundle.default_fade ?? DEFAULT_FADE;
  let customInFrame = null;
  let customOutFrame = null;
  let promptTouched = false;
  let draftPrompt = initialBundle.recipes[0]?.prompt ?? '';
  let selectAfterAdd = true;

  const restoreFocus = typeof document !== 'undefined' ? document.activeElement : null;
  const dialog = domEl('dialog', 'h3c-dialog h3cca-dialog');
  dialog.setAttribute('data-h3c-surface', '');
  const titleId = `h3cca-title-${++dialogCounter}`;
  dialog.setAttribute('aria-labelledby', titleId);

  // Header
  const head = domEl('div', 'h3cca-head');
  const headText = domEl('div');
  const titleEl = domEl('h2', 'h3cca-title', `Cutaway & B-Roll Assistant · Clip ${ctx.clip_number ?? (clipIndex + 1)}`);
  titleEl.id = titleId;
  const subParts = [
    `${ctx.played_frames ?? 0}f (${framesToSec(ctx.played_frames ?? 0)}s)`,
    `adds video ${ctx.next_layer_label ?? `${clipIndex + 1}b`}`,
    ctx.downstream_continues
      ? `Clip ${(ctx.following_index ?? clipIndex + 1) + 1} continues after — tail return locked`
      : 'followed by cut or timeline end',
  ];
  const subtitleEl = domEl('p', 'h3cca-subtitle', subParts.join(' · '));
  headText.append(titleEl, subtitleEl);
  const closeBtn = domEl('button', 'h3cca-close', '×');
  closeBtn.type = 'button';
  closeBtn.setAttribute('aria-label', 'Close Cutaway Assistant');
  head.append(headText, closeBtn);

  // Body sections
  const body = domEl('div', 'h3cca-body');

  // 1. Recipe cards
  const cardsSection = domEl('div', 'h3cca-section');
  const cardsHead = domEl('div', 'h3cca-section-head');
  cardsHead.append(domEl('span', 'h3cca-label', 'Recommended Cutaway Recipes'));
  const cardsGrid = domEl('div', 'h3cca-cards');
  cardsSection.append(cardsHead, cardsGrid);

  // 2. Placement mode
  const modeSection = domEl('div', 'h3cca-section');
  const modeHead = domEl('div', 'h3cca-section-head');
  modeHead.append(domEl('span', 'h3cca-label', 'Placement & Seam Protection'));
  const modeBar = domEl('div', 'h3cca-modes');
  modeBar.setAttribute('role', 'group');
  modeBar.setAttribute('aria-label', 'Cutaway placement mode');
  const modeHintEl = domEl('div', 'h3cca-hint');
  modeSection.append(modeHead, modeBar, modeHintEl);

  // 3. Window & Fade controls + Visual [Main -> Cutaway -> Main] bar
  const winSection = domEl('div', 'h3cca-section');
  const winHead = domEl('div', 'h3cca-section-head');
  winHead.append(domEl('span', 'h3cca-label', 'Timing Window & Crossfade'));
  const controlsGrid = domEl('div', 'h3cca-controls');

  const inField = domEl('div', 'h3cca-field');
  inField.append(domEl('span', 'h3cca-field-label', 'Cut in at frame'));
  const inRow = domEl('div', 'h3cca-field-row');
  const inInput = domEl('input', 'h3cca-number');
  inInput.type = 'number';
  inInput.step = '1';
  inInput.setAttribute('aria-label', 'Cutaway in frame');
  const inSecHint = domEl('span', 'h3cca-hint');
  inRow.append(inInput, inSecHint);
  inField.append(inRow);

  const outField = domEl('div', 'h3cca-field');
  outField.append(domEl('span', 'h3cca-field-label', 'Return to main at frame'));
  const outRow = domEl('div', 'h3cca-field-row');
  const outInput = domEl('input', 'h3cca-number');
  outInput.type = 'number';
  outInput.step = '1';
  outInput.setAttribute('aria-label', 'Cutaway out frame');
  const outSecHint = domEl('span', 'h3cca-hint');
  outRow.append(outInput, outSecHint);
  outField.append(outRow);

  const fadeField = domEl('div', 'h3cca-field');
  fadeField.append(domEl('span', 'h3cca-field-label', 'Crossfade (0–12f)'));
  const fadeRow = domEl('div', 'h3cca-field-row');
  const fadeInput = domEl('input', 'h3cca-number');
  fadeInput.type = 'number';
  fadeInput.step = '1';
  fadeInput.min = '0';
  fadeInput.max = String(MAX_FADE);
  fadeInput.setAttribute('aria-label', 'Cutaway crossfade frames');
  const fadeSecHint = domEl('span', 'h3cca-hint');
  fadeRow.append(fadeInput, fadeSecHint);
  fadeField.append(fadeRow);

  controlsGrid.append(inField, outField, fadeField);

  const previewWrap = domEl('div', 'h3cca-preview-wrap');
  const previewBar = domEl('div', 'h3cca-preview-bar');
  previewBar.setAttribute('aria-label', 'Cutaway switch preview bar');
  const previewCaption = domEl('div', 'h3cca-preview-caption');
  previewWrap.append(previewBar, previewCaption);

  const errorBanner = domEl('div', 'h3cca-error');
  errorBanner.hidden = true;
  winSection.append(winHead, controlsGrid, previewWrap, errorBanner);

  // 4. Continuity safety badges (Memory anchor + Audio lock + Silent cues)
  const badgesSection = domEl('div', 'h3cca-section');
  const badgesHead = domEl('div', 'h3cca-section-head');
  badgesHead.append(domEl('span', 'h3cca-label', 'Automatic Continuity Locks'));
  const badgesRow = domEl('div', 'h3cca-badges');
  badgesSection.append(badgesHead, badgesRow);

  // 5. Editable CFG=1 prompt preview
  const promptSection = domEl('div', 'h3cca-section');
  const promptHead = domEl('div', 'h3cca-section-head');
  promptHead.append(domEl('span', 'h3cca-label', 'Cutaway Prompt (CFG=1 Positive Prose)'));
  const resetPromptBtn = domEl('button', 'h3cca-link', 'Reset to recipe prompt');
  resetPromptBtn.type = 'button';
  resetPromptBtn.hidden = true;
  promptHead.append(resetPromptBtn);
  const promptArea = domEl('textarea', 'h3cca-textarea');
  promptArea.rows = 3;
  promptArea.setAttribute('aria-label', 'Cutaway prompt');
  const promptWarnEl = domEl('div', 'h3cca-hint');
  promptSection.append(promptHead, promptArea, promptWarnEl);

  body.append(cardsSection, modeSection, winSection, badgesSection, promptSection);

  // Footer
  const foot = domEl('div', 'h3cca-foot');
  const selectCheckLabel = domEl('label', 'h3cca-check');
  const selectCheckbox = domEl('input');
  selectCheckbox.type = 'checkbox';
  selectCheckbox.checked = true;
  selectCheckbox.setAttribute('aria-label', 'Select new cutaway layer after adding');
  selectCheckLabel.append(selectCheckbox, domEl('span', '', 'Select new cutaway video after adding'));

  const footActions = domEl('div', 'h3cca-foot-actions');
  const cancelBtn = domEl('button', 'h3cca-btn', 'Cancel');
  cancelBtn.type = 'button';
  const applyBtn = domEl('button', 'h3cca-btn h3cca-btn-primary', 'Add Cutaway Layer');
  applyBtn.type = 'button';
  footActions.append(cancelBtn, applyBtn);
  foot.append(selectCheckLabel, footActions);

  dialog.append(head, body, foot);

  const computeCurrent = () => {
    const bundle = recommendCutaways(state, clipIndex, {
      placement: activePlacement,
      fade: activeFade,
      context_frames: contextFrames,
    });
    const recipe = bundle.recipes.find((r) => r.kind === activeKind) ?? bundle.recipes[0] ?? null;
    const win = planCutawayWindow(state, clipIndex, {
      placement: activePlacement,
      fade: activeFade,
      in_frame: customInFrame ?? undefined,
      out_frame: customOutFrame ?? undefined,
      speech_windows: bundle.context?.speech_windows,
      context_frames: contextFrames,
    });
    return { bundle, recipe, win };
  };

  const render = () => {
    const { bundle, recipe, win } = computeCurrent();
    if (!promptTouched && recipe) {
      draftPrompt = recipe.prompt;
    }
    if (promptArea.value !== draftPrompt) {
      promptArea.value = draftPrompt;
    }
    resetPromptBtn.hidden = !promptTouched;

    // Recipe cards
    const cardNodes = bundle.recipes.map((item) => {
      const btn = domEl('button', `h3cca-card${item.kind === activeKind ? ' selected' : ''}`);
      btn.type = 'button';
      btn.dataset.recipeKind = item.kind;
      btn.setAttribute('aria-pressed', String(item.kind === activeKind));
      const top = domEl('div', 'h3cca-card-top');
      top.append(domEl('span', 'h3cca-card-title', item.title));
      if (item.recommended) {
        top.append(domEl('span', 'h3cca-pill', 'Recommended'));
      }
      btn.append(
        top,
        domEl('span', 'h3cca-card-sub', item.subtitle),
        domEl('span', 'h3cca-card-rat', item.rationale),
      );
      btn.addEventListener('click', () => {
        activeKind = item.kind;
        if (!promptTouched) draftPrompt = item.prompt;
        render();
      });
      return btn;
    });
    cardsGrid.replaceChildren(...cardNodes);

    // Placement modes
    const allowed = bundle.context?.allowed_placements ?? ['mid_clip_insert'];
    const notes = bundle.context?.placement_notes ?? {};
    const modeNodes = PLACEMENT_MODES.map((mode) => {
      const enabled = allowed.includes(mode);
      const mBtn = domEl('button', `h3cca-mode-btn${mode === activePlacement ? ' active' : ''}`, PLACEMENT_LABELS[mode]);
      mBtn.type = 'button';
      mBtn.dataset.placementMode = mode;
      mBtn.disabled = !enabled;
      mBtn.setAttribute('aria-pressed', String(mode === activePlacement));
      if (!enabled && notes[mode]) mBtn.title = notes[mode];
      mBtn.addEventListener('click', () => {
        if (!enabled || activePlacement === mode) return;
        activePlacement = mode;
        customInFrame = null;
        customOutFrame = null;
        render();
      });
      return mBtn;
    });
    modeBar.replaceChildren(...modeNodes);
    modeHintEl.textContent = notes.tail_bridge_lead || (
      activePlacement === 'head_seam_cover'
        ? 'Enters right after frame 1 to mask an incoming cut jump, then returns cleanly to the main video.'
        : activePlacement === 'tail_bridge_lead'
          ? 'Switches to the cutaway for the remainder of this clip leading into the next Cut.'
          : 'Brackets the cutaway [Main → Cutaway → Main] leaving ≥17 tail frames on main for seamless continuation.'
    );

    // Inputs & Preview bar
    fadeInput.value = String(activeFade);
    fadeSecHint.textContent = activeFade === 0 ? 'hard cut' : `${framesToSec(activeFade)}s`;

    if (win.ok) {
      errorBanner.hidden = true;
      errorBanner.textContent = '';
      inInput.disabled = false;
      inInput.min = String(win.lo);
      inInput.max = String(win.returns_to_main ? Math.max(win.lo, win.max_out - Math.max(activeFade, 1)) : win.hi);
      inInput.value = String(win.in_frame);
      inSecHint.textContent = `${framesToSec(win.in_frame)}s`;

      if (win.returns_to_main) {
        outInput.disabled = false;
        outInput.min = String(win.in_frame + Math.max(activeFade, 1));
        outInput.max = String(win.max_out);
        outInput.value = String(win.out_frame);
        outSecHint.textContent = `${framesToSec(win.out_frame)}s`;
      } else {
        outInput.disabled = true;
        outInput.value = String(win.played_frames);
        outSecHint.textContent = `end (${framesToSec(win.played_frames)}s)`;
      }

      const total = Math.max(1, win.played_frames);
      const segs = win.bars.map((bar) => {
        const span = Math.max(0, bar.end - bar.start);
        const pct = ((span / total) * 100).toFixed(2);
        const cls = bar.role === 'main'
          ? 'h3cca-seg h3cca-seg-main'
          : bar.role === 'cutaway'
            ? 'h3cca-seg h3cca-seg-cutaway'
            : 'h3cca-seg h3cca-seg-layer';
        const text = bar.role === 'cutaway'
          ? `Cutaway (${bar.label}) · f${bar.start}–f${bar.end}`
          : `Main (${bar.label}) · f${bar.start}–f${bar.end}`;
        const seg = domEl('div', cls, text);
        seg.style.width = `${pct}%`;
        seg.title = `${bar.label}: frames ${bar.start}–${bar.end} (${framesToSec(span)}s)`;
        return seg;
      });
      previewBar.replaceChildren(...segs);

      const flowLabels = win.bars.map((b) => (b.role === 'cutaway' ? 'Cutaway' : (b.role === 'main' ? 'Main' : b.label))).join(' → ');
      const tailNote = win.returns_to_main
        ? `Tail main hold: ${win.tail_main_frames}f (${framesToSec(win.tail_main_frames)}s) · closing video = ${ctx.clip_number} · main`
        : `Closes on cutaway (${ctx.next_layer_label}) into upcoming cut`;
      previewCaption.replaceChildren(
        domEl('span', '', `[${flowLabels}] · Cutaway hold ${win.duration_frames}f (${framesToSec(win.duration_frames)}s)`),
        domEl('span', '', tailNote),
      );
    } else {
      inInput.disabled = true;
      outInput.disabled = true;
      previewBar.replaceChildren();
      previewCaption.replaceChildren();
      errorBanner.hidden = false;
      errorBanner.textContent = bundle.context?.blocked_reason || win.blocked_reason || 'Cutaway window does not fit this clip.';
    }

    // Safety badges
    const memBadge = domEl('span', 'h3cca-pill h3cca-pill-info', `Visual Memory: ${recipe?.memory_badge ?? 'Same scene'}`);
    memBadge.dataset.memoryBadge = recipe?.memory ?? 'scene';
    const soundBadge = domEl('span', 'h3cca-pill', `Audio Locked: ${ctx.clip_number} · main`);
    const cueBadge = domEl('span', 'h3cca-pill h3cca-pill-info', 'Lip-Sync Safe: dialogue = cues (0 spoken lines)');
    const badges = [memBadge, soundBadge, cueBadge];
    if (ctx.downstream_continues && win.ok && win.returns_to_main) {
      badges.push(domEl('span', 'h3cca-pill', `Clip ${(ctx.following_index ?? clipIndex + 1) + 1} Continuation Preserved`));
    }
    badgesRow.replaceChildren(...badges);

    // Prompt lints
    const pWarnings = lintCutawayPrompt(draftPrompt);
    promptWarnEl.textContent = pWarnings.length
      ? pWarnings.join(' ')
      : 'Positive CFG=1 description matched to active scene lighting, room, and cast references.';
    promptWarnEl.className = pWarnings.length ? 'h3cca-hint h3cca-pill-warn' : 'h3cca-hint';

    applyBtn.disabled = !win.ok || !bundle.context?.ok || !String(draftPrompt).trim();
    applyBtn.textContent = `Add Cutaway Layer (${ctx.next_layer_label ?? `${clipIndex + 1}b`})`;
  };

  inInput.addEventListener('change', () => {
    const val = Number(inInput.value);
    if (Number.isFinite(val)) customInFrame = halfUpRound(val);
    render();
  });
  outInput.addEventListener('change', () => {
    const val = Number(outInput.value);
    if (Number.isFinite(val)) customOutFrame = halfUpRound(val);
    render();
  });
  fadeInput.addEventListener('change', () => {
    const val = Number(fadeInput.value);
    if (Number.isFinite(val)) {
      activeFade = Math.max(0, Math.min(MAX_FADE, halfUpRound(val)));
    }
    render();
  });
  promptArea.addEventListener('input', () => {
    promptTouched = true;
    draftPrompt = promptArea.value;
    resetPromptBtn.hidden = false;
    const pWarnings = lintCutawayPrompt(draftPrompt);
    promptWarnEl.textContent = pWarnings.length
      ? pWarnings.join(' ')
      : 'Positive CFG=1 description matched to active scene lighting, room, and cast references.';
    const { bundle, win } = computeCurrent();
    applyBtn.disabled = !win.ok || !bundle.context?.ok || !String(draftPrompt).trim();
  });
  resetPromptBtn.addEventListener('click', () => {
    promptTouched = false;
    const { recipe } = computeCurrent();
    draftPrompt = recipe?.prompt ?? '';
    render();
  });
  selectCheckbox.addEventListener('change', () => {
    selectAfterAdd = Boolean(selectCheckbox.checked);
  });

  render();

  return new Promise((resolve) => {
    let settled = false;
    const focusManager = createModalFocusManager({
      container: dialog,
      initialFocus: () => (applyBtn.disabled ? cancelBtn : applyBtn),
      restoreFocus: false,
    });
    const winTarget = globalThis.window ?? null;
    const docTarget = typeof document !== 'undefined' ? document : null;

    const onWindowCaptureKeyDown = (event) => {
      if (settled || !dialog.open) return;
      const key = String(event?.key ?? '');
      if (key === 'Escape') {
        event.preventDefault?.();
        event.stopImmediatePropagation?.();
        event.stopPropagation?.();
        finish({ action: 'cancel' });
        return;
      }
      const target = event?.target ?? null;
      const inside = Boolean(target && typeof dialog.contains === 'function' && dialog.contains(target));
      const lower = key.toLowerCase();
      const mod = Boolean(event?.ctrlKey || event?.metaKey);
      const isStudioShortcut =
        key === ' '
        || key === 'Spacebar'
        || key === 'Backspace'
        || key === 'Delete'
        || key === 'ArrowUp'
        || key === 'ArrowDown'
        || key === 'ArrowLeft'
        || key === 'ArrowRight'
        || key === ','
        || key === '.'
        || (mod && (lower === 'z' || lower === 'y'))
        || (!mod && !event?.altKey && ['j', 'k', 'l', 's', 'i', 'o', 'm', 'p'].includes(lower));

      if (!inside) {
        event.stopImmediatePropagation?.();
        event.stopPropagation?.();
        if (isStudioShortcut) event.preventDefault?.();
        dialog.focus?.();
        return;
      }

      const tag = String(target?.tagName ?? '').toUpperCase();
      const inputType = String(target?.type ?? '').toLowerCase();
      const isTextControl =
        tag === 'TEXTAREA'
        || (tag === 'INPUT' && !['button', 'checkbox', 'radio', 'range'].includes(inputType));
      if (!isTextControl && isStudioShortcut) {
        const allowNativeSpace = (key === ' ' || key === 'Spacebar')
          && (tag === 'BUTTON' || tag === 'SELECT' || (tag === 'INPUT' && inputType === 'checkbox'));
        if (!allowNativeSpace) event.preventDefault?.();
        event.stopImmediatePropagation?.();
        event.stopPropagation?.();
      }
    };

    function finish(result) {
      if (settled) return;
      settled = true;
      focusManager.deactivate({ restoreFocus: false });
      winTarget?.removeEventListener?.('keydown', onWindowCaptureKeyDown, true);
      if (docTarget && docTarget !== winTarget) {
        docTarget.removeEventListener?.('keydown', onWindowCaptureKeyDown, true);
      }
      if (dialog.open) {
        if (typeof dialog.close === 'function') dialog.close();
        else dialog.open = false;
      }
      dialog.returnValue = '';
      dialog.remove();
      restoreFocus?.focus?.();
      resolve(result);
    }

    winTarget?.addEventListener?.('keydown', onWindowCaptureKeyDown, true);
    if (docTarget && docTarget !== winTarget) {
      docTarget.addEventListener?.('keydown', onWindowCaptureKeyDown, true);
    }

    dialog.addEventListener('keydown', (event) => {
      event.stopPropagation?.();
      if (event.key === 'Escape') {
        event.preventDefault?.();
        finish({ action: 'cancel' });
      }
    });
    dialog.addEventListener('cancel', (event) => {
      event.preventDefault?.();
      finish({ action: 'cancel' });
    });
    dialog.addEventListener('close', () => {
      finish({ action: 'cancel' });
    });

    closeBtn.addEventListener('click', () => finish({ action: 'cancel' }));
    cancelBtn.addEventListener('click', () => finish({ action: 'cancel' }));

    applyBtn.addEventListener('click', () => {
      if (applyBtn.disabled) return;
      const { win } = computeCurrent();
      if (!win.ok) return;
      const payload = {
        recipe_kind: activeKind,
        placement: activePlacement,
        fade: activeFade,
        in_frame: win.in_frame,
        out_frame: win.returns_to_main ? win.out_frame : undefined,
        prompt: draftPrompt,
        select_layer: selectAfterAdd,
      };
      let applied = null;
      if (typeof onCommit === 'function') {
        applied = onCommit(payload);
      }
      finish({ action: 'apply', ...payload, applied });
    });

    if (!('closedBy' in (globalThis.HTMLDialogElement?.prototype ?? {}))) {
      dialog.addEventListener('click', (event) => {
        if (event.target !== dialog) return;
        if (typeof dialog.getBoundingClientRect === 'function') {
          const r = dialog.getBoundingClientRect();
          if (r && r.width > 0 && r.height > 0) {
            const inside = event.clientY >= r.top && event.clientY <= r.top + r.height
              && event.clientX >= r.left && event.clientX <= r.left + r.width;
            if (inside) return;
          }
        }
        finish({ action: 'cancel' });
      });
    }

    const mount = container ?? (typeof document !== 'undefined' ? (document.body ?? document.head?.parentNode ?? null) : null);
    mount?.append?.(dialog);
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.open = true;
    focusManager.activate({ focus: false });
    (applyBtn.disabled ? cancelBtn : applyBtn).focus?.();
  });
}
