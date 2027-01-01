// 1:1 pure ES module mirror of h3_continuity/checkpoint_diff.py plus the Studio Checkpoint & Snapshot
// Visual Diff + Selective Cherry-Pick Restore <dialog> inspector.
import {ensureThemeStyle} from './h3c_theme.mjs?v=4c27dec7b1ef';
import {createModalFocusManager} from './h3c_focus_trap.mjs?v=b350e23a78be';
import {parseJSON, stringifyJSON} from './h3c_project.mjs?v=e208a8947e2d';
import {compilePromptSpec, validatePromptSpec} from './h3c_prompt_spec.mjs?v=14ec68931b6a';
import {OWN_FEATURES, defaultStoryMeta, normalize, parseState, serialize, unknownFeatures} from './h3c_timeline_model.mjs?v=129a16e7a544';

export const STYLE_ID = 'h3c-checkpoint-diff-style';
export const FPS = 24;
export const GRID = 17;
export const GRID_BASE = 5;
export const MIN_FRESH_FRAMES = 22;
export const DEFAULT_CONTEXT_FRAMES = 39;
export const SNIPPET_MAX_LEN = 140;

const STORY_DIFF_FIELDS = [
  ['title', 'Title'],
  ['premise', 'Premise'],
  ['rules', 'Rules & style guide'],
  ['continuity_notes', 'Continuity notes'],
  ['format', 'Format'],
  ['audio_mood', 'Audio mood'],
];

const PROMPT_SPEC_TOP_ORDER = [
  'mode',
  'advanced',
  'task_types',
  'summary',
  'subject_definitions',
  'retention_analysis',
  'alignment',
  'style',
  'overall_soundscape',
  'non_diegetic_music',
];

const PROMPT_SPEC_SHOT_ORDER = [
  'transition',
  'style',
  'composition',
  'subject_state',
  'action_chain',
  'camera_chain',
  'environment_feedback',
  'lighting',
  'continuity',
  'dialogue',
  'scene_sound',
];

const PROMPT_ONLY_KEYS = [
  'prompt',
  'prompt_spec',
  'beat',
  'ending_summary',
  'prompt_origin',
];

const SETTINGS_ONLY_KEYS = [
  'cut',
  'new_scene',
  'join',
  'memory',
  'memories',
  'first',
  'last',
  'flf_refmods',
  'seed',
  'seed_mode',
  'dialogue',
];

const DIALOGUE_TAG_RE = /<d>([\s\S]*?)<\/d>/gi;
const ENTITY_ID_RE = /^e([1-9]\d*)$/;
const PICTURE_SLOT_RE = /^image[1-9]\d*$/;
const VOICE_SLOT_RE = /^audio(?:[4-9]|[1-9]\d+)$/;
const MENTION_RE = /(?<![\w@])@(image|audio|video_audio|video)(\d+)(?!\w)/gi;
const LAYER_ALLOWED_KEYS = new Set([
  'id',
  'seed',
  'prompt',
  'prompt_spec',
  'first',
  'last',
  'previews',
  'memory',
  'memories',
  'dialogue',
]);
const MAX_LAYERS = 3;
const MAX_LAYER_FADE = 12;
const BACKGROUND_BLOCK_KEYS = new Set([
  ' ',
  'Spacebar',
  'Backspace',
  'Delete',
  'ArrowUp',
  'ArrowDown',
  'ArrowLeft',
  'ArrowRight',
  ',',
  '.',
]);

const isRecord = (v) => Boolean(v && typeof v === 'object' && !Array.isArray(v));

function roundHalfUp(value) {
  const sign = value < 0 ? -1 : 1;
  return sign * Math.floor(Math.abs(value) + 0.5 + 1e-12);
}

function round2(value) {
  const sign = value < 0 ? -1 : 1;
  const scaled = Math.floor(Math.abs(value) * 100 + 0.5 + 1e-12);
  const res = sign * (scaled / 100);
  return Object.is(res, -0) ? 0 : res;
}

function canonValue(val) {
  if (val === undefined) return null;
  if (val === null || typeof val !== 'object') return val;
  if (Array.isArray(val)) return val.map(canonValue);
  const out = {};
  for (const key of Object.keys(val).sort()) {
    if (val[key] !== undefined) out[key] = canonValue(val[key]);
  }
  return out;
}

function canon(value) {
  return JSON.stringify(canonValue(value));
}

function canonEq(left, right) {
  return canon(left) === canon(right);
}

function snippet(text, maxLen = SNIPPET_MAX_LEN) {
  if (typeof text !== 'string') return '';
  const collapsed = text.replace(/\s+/g, ' ').trim();
  if (collapsed.length <= maxLen) return collapsed;
  return `${collapsed.slice(0, Math.max(1, maxLen - 1)).trimEnd()}\u2026`;
}

function diffPromptSnippets(beforeText, afterText, maxLen = SNIPPET_MAX_LEN) {
  const bRaw = typeof beforeText === 'string' ? beforeText.trim() : '';
  const aRaw = typeof afterText === 'string' ? afterText.trim() : '';
  if (!bRaw && !aRaw) return {before_snippet: '', after_snippet: ''};
  if (bRaw === aRaw) return {before_snippet: snippet(bRaw, maxLen), after_snippet: snippet(aRaw, maxLen)};

  const bLines = bRaw.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  const aLines = aRaw.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  let prefix = 0;
  while (prefix < bLines.length && prefix < aLines.length && bLines[prefix] === aLines[prefix]) {
    prefix += 1;
  }
  let suffix = 0;
  while (
    suffix < bLines.length - prefix
    && suffix < aLines.length - prefix
    && bLines[bLines.length - 1 - suffix] === aLines[aLines.length - 1 - suffix]
  ) {
    suffix += 1;
  }

  let bChunk = bLines.slice(prefix, bLines.length - suffix).join(' \u00b7 ');
  let aChunk = aLines.slice(prefix, aLines.length - suffix).join(' \u00b7 ');
  if (prefix > 0 && (bChunk || aChunk)) {
    // Include one line of section header context if the changed line sits under a structured header.
    const prevLine = bLines[prefix - 1] || '';
    const ctx = /^\[[^\]]+\]$|^[a-z0-9_ ]+:\s*$/i.test(prevLine) ? `${prevLine} ` : '\u2026 ';
    bChunk = bChunk ? `${ctx}${bChunk}` : `${ctx}(removed)`;
    aChunk = aChunk ? `${ctx}${aChunk}` : `${ctx}(removed)`;
  }

  // If the differing lines still share a long identical prefix, zoom into the first differing phrase.
  if (bChunk && aChunk && bChunk.slice(0, maxLen - 1) === aChunk.slice(0, maxLen - 1)) {
    let charIdx = 0;
    const minLen = Math.min(bChunk.length, aChunk.length);
    while (charIdx < minLen && bChunk[charIdx] === aChunk[charIdx]) charIdx += 1;
    const windowStart = Math.max(0, charIdx - 24);
    const bSlice = bChunk.slice(windowStart);
    const aSlice = aChunk.slice(windowStart);
    bChunk = windowStart > 0 ? `\u2026${bSlice}` : bSlice;
    aChunk = windowStart > 0 ? `\u2026${aSlice}` : aSlice;
  }

  return {
    before_snippet: snippet(bChunk || bRaw, maxLen),
    after_snippet: snippet(aChunk || aRaw, maxLen),
  };
}

// IEEE 802.3 CRC-32 matching Python zlib.crc32(str.encode('utf-8')) for missing-seed fallback parity.
let CRC_TABLE = null;
function crc32Utf8(str) {
  if (!CRC_TABLE) {
    CRC_TABLE = new Uint32Array(256);
    for (let i = 0; i < 256; i++) {
      let c = i;
      for (let k = 0; k < 8; k++) c = (c & 1) ? (0xEDB88320 ^ (c >>> 1)) : (c >>> 1);
      CRC_TABLE[i] = c >>> 0;
    }
  }
  const bytes = new TextEncoder().encode(String(str ?? ''));
  let crc = 0xFFFFFFFF;
  for (let i = 0; i < bytes.length; i++) {
    crc = CRC_TABLE[(crc ^ bytes[i]) & 0xFF] ^ (crc >>> 8);
  }
  return (crc ^ 0xFFFFFFFF) >>> 0;
}

export function extractTimelinePayload(raw) {
  if (raw == null) return {timeline: {}, active_takes: null, label: 'Snapshot'};
  const data = typeof raw === 'string' ? parseJSON(raw) : raw;
  if (!isRecord(data)) throw new Error('Snapshot payload must be a JSON object.');

  if (isRecord(data.checkpoint) && isRecord(data.checkpoint.timeline)) {
    const cp = data.checkpoint;
    return {
      timeline: structuredClone(cp.timeline),
      active_takes: isRecord(cp.active_takes) ? structuredClone(cp.active_takes) : null,
      label: String(cp.name || 'Checkpoint').trim() || 'Checkpoint',
    };
  }

  if (isRecord(data.project) && isRecord(data.project.timeline)) {
    const proj = data.project;
    return {
      timeline: structuredClone(proj.timeline),
      active_takes: null,
      label: String(proj.title || 'Project').trim() || 'Project',
    };
  }

  if ('timeline' in data && (isRecord(data.timeline) || typeof data.timeline === 'string')) {
    const rawTl = typeof data.timeline === 'string' ? parseJSON(data.timeline || '{}') : data.timeline;
    if (!isRecord(rawTl)) throw new Error('Snapshot timeline must be a JSON object.');
    const tl = structuredClone(rawTl);
    if (isRecord(data.bible) && Object.keys(data.bible).length > 0 && !isRecord(tl.bible)) {
      tl.bible = structuredClone(data.bible);
    }
    const meta = isRecord(data.metadata) ? data.metadata : {};
    const label = String(meta.title || data.name || data.title || 'Snapshot').trim() || 'Snapshot';
    const takes = isRecord(data.active_takes) ? structuredClone(data.active_takes) : null;
    return {timeline: tl, active_takes: takes, label};
  }

  const tl = structuredClone(data);
  const story = isRecord(tl.story) ? tl.story : {};
  const label = String(story.title || 'Snapshot').trim() || 'Snapshot';
  return {timeline: tl, active_takes: null, label};
}

function coerceTimelineDict(raw) {
  if (raw == null) return {};
  if (typeof raw === 'string') {
    const parsed = parseJSON(raw || '{}');
    if (!isRecord(parsed)) throw new Error('Timeline must be a JSON object.');
    return structuredClone(parsed);
  }
  if (!isRecord(raw)) throw new Error('Timeline must be a JSON object.');
  if (!('boxes' in raw) && ('timeline' in raw || 'checkpoint' in raw || 'project' in raw)) {
    return extractTimelinePayload(raw).timeline;
  }
  return structuredClone(raw);
}

function playedFramesValue(rawFrames, exact, fresh) {
  if (exact) return Math.max(1, rawFrames);
  const offset = fresh ? GRID_BASE : 0;
  const steps = Math.max(1, roundHalfUp((rawFrames - offset) / GRID));
  return GRID * steps + offset;
}

function snapFreshFrames(rawFrames, maxFramesLimit = 362) {
  const val = rawFrames > 0 ? rawFrames : 192;
  const steps = Math.max(1, roundHalfUp((val - GRID_BASE) / GRID));
  const most = Math.max(1, Math.floor((maxFramesLimit - GRID_BASE) / GRID));
  return Math.max(MIN_FRESH_FRAMES, GRID * Math.min(steps, most) + GRID_BASE);
}

function computeBoxMetrics(tl) {
  const rawBoxes = Array.isArray(tl.boxes) ? tl.boxes : [];
  const boxes = rawBoxes.map((b) => (isRecord(b) ? b : {}));
  const tracksEnabled = Array.isArray(tl.tracks);
  const metrics = new Array(boxes.length).fill(null);

  const rawLen = (box) => {
    if (typeof box.frames === 'number' && Number.isFinite(box.frames)) return roundHalfUp(box.frames);
    if (typeof box.seconds === 'number' && Number.isFinite(box.seconds)) return roundHalfUp(box.seconds * FPS);
    return 0;
  };

  const buildOne = (idx, fresh, startPos) => {
    const box = boxes[idx];
    const freeze = box.freeze;
    let rendered;
    if (isRecord(freeze) && Number.isInteger(freeze.frames) && freeze.frames > 0) {
      rendered = freeze.frames;
    } else {
      const rf = rawLen(box);
      if (rf <= 0) rendered = 0;
      else rendered = playedFramesValue(rf, box.exact === true || box.imported === true, fresh);
    }
    const trimIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const rawOut = Number.isInteger(box.trim_out) && box.trim_out > 0 ? box.trim_out : null;
    const effOut = rawOut !== null ? Math.min(rendered, rawOut) : rendered;
    const normOut = rawOut !== null && rawOut < rendered ? rawOut : null;
    const visible = Math.max(0, effOut - trimIn);
    return {
      fresh,
      rendered,
      visible,
      trim_in: trimIn,
      norm_trim_out: normOut,
      start: startPos,
      end: startPos + visible,
      prev_index: null,
    };
  };

  if (!tracksEnabled) {
    let cursor = 0;
    for (let idx = 0; idx < boxes.length; idx++) {
      const fresh = Boolean(boxes[idx].cut) || idx === 0;
      const m = buildOne(idx, fresh, cursor);
      m.prev_index = idx > 0 ? idx - 1 : null;
      metrics[idx] = m;
      cursor = m.end;
    }
  } else {
    const byTrack = new Map();
    for (let idx = 0; idx < boxes.length; idx++) {
      const tid = String(boxes[idx].track || 'legacy');
      if (!byTrack.has(tid)) byTrack.set(tid, []);
      byTrack.get(tid).push(idx);
    }
    for (const indices of byTrack.values()) {
      const ordered = [...indices].sort((a, b) => {
        const sa = Number.isInteger(boxes[a].start) ? boxes[a].start : 0;
        const sb = Number.isInteger(boxes[b].start) ? boxes[b].start : 0;
        return sa - sb || a - b;
      });
      const placed = [];
      for (const i of ordered) {
        const st = Number.isInteger(boxes[i].start) ? boxes[i].start : 0;
        const hit = placed.find(([, pEnd]) => pEnd === st);
        const prevIdx = hit ? hit[0] : null;
        const fresh = Boolean(boxes[i].cut) || prevIdx === null;
        const m = buildOne(i, fresh, st);
        m.prev_index = prevIdx;
        metrics[i] = m;
        placed.push([i, m.end]);
      }
    }
  }

  return metrics.filter(Boolean);
}

function keptBridgesForMetrics(tl, boxes, metrics) {
  if (!Array.isArray(tl.bridges)) return [];
  const idxById = new Map();
  for (let i = 0; i < boxes.length; i++) {
    const bid = String(boxes[i].id || '');
    if (bid && !idxById.has(bid)) idxById.set(bid, i);
  }
  const seen = new Set();
  const kept = [];
  for (const br of tl.bridges) {
    if (!isRecord(br) || typeof br.before !== 'string' || !br.before || seen.has(br.before)) continue;
    const idx = idxById.get(br.before);
    if (idx === undefined) continue;
    const prevIdx = metrics[idx].prev_index;
    if (prevIdx === null || !boxes[idx].cut) continue;
    const mode = br.mode || 'insert';
    if (mode === 'replace') {
      const curLayers = boxes[idx].layers;
      const prevLayers = boxes[prevIdx].layers;
      if ((Array.isArray(curLayers) && curLayers.length > 0) || (Array.isArray(prevLayers) && prevLayers.length > 0)) {
        continue;
      }
    }
    seen.add(br.before);
    kept.push(br);
  }
  return kept;
}

function sequenceTotalFrames(tl, boxes, metrics) {
  if (!metrics.length) return 0;
  const base = Array.isArray(tl.tracks)
    ? metrics.reduce((mx, m) => Math.max(mx, m.end), 0)
    : metrics.reduce((acc, m) => acc + m.visible, 0);
  let inserted = 0;
  for (const br of keptBridgesForMetrics(tl, boxes, metrics)) {
    const mode = br.mode || 'insert';
    if (mode !== 'edit' && mode !== 'replace' && br.bypass !== true) {
      if (typeof br.frames === 'number' && Number.isFinite(br.frames)) {
        inserted += Math.trunc(br.frames);
      }
    }
  }
  return base + inserted;
}

function effectiveJoin(box, fresh) {
  if (Boolean(box.cut) && Boolean(box.new_scene)) return 'new_scene';
  if (Boolean(box.cut) || fresh) return 'cut';
  return 'continue';
}

function effectivePrompt(box) {
  if (isRecord(box.prompt_spec)) {
    try {
      const validated = validatePromptSpec(box.prompt_spec);
      return compilePromptSpec(validated);
    } catch {
      // fall through to box.prompt
    }
  }
  return String(box.prompt || '');
}

function changedPromptSpecFields(snapSpec, curSpec) {
  if (snapSpec === null && curSpec === null) return [];
  const changed = [];
  if ((snapSpec === null) !== (curSpec === null)) changed.push('structured_mode');
  const sObj = isRecord(snapSpec) ? snapSpec : {};
  const cObj = isRecord(curSpec) ? curSpec : {};
  for (const key of PROMPT_SPEC_TOP_ORDER) {
    if (!canonEq(sObj[key] ?? null, cObj[key] ?? null)) changed.push(key);
  }
  const sShots = Array.isArray(sObj.shots) ? sObj.shots.filter(isRecord) : [];
  const cShots = Array.isArray(cObj.shots) ? cObj.shots.filter(isRecord) : [];
  if (sShots.length !== cShots.length) changed.push('shots.count');
  const maxShots = Math.max(sShots.length, cShots.length);
  for (const skey of PROMPT_SPEC_SHOT_ORDER) {
    let differs = false;
    for (let idx = 0; idx < maxShots; idx++) {
      const sv = idx < sShots.length ? (sShots[idx][skey] ?? null) : null;
      const cv = idx < cShots.length ? (cShots[idx][skey] ?? null) : null;
      if (!canonEq(sv, cv)) {
        differs = true;
        break;
      }
    }
    if (differs) changed.push(`shots.${skey}`);
  }
  return changed;
}

function extractDialogueTags(promptText) {
  const found = [];
  const text = String(promptText || '');
  DIALOGUE_TAG_RE.lastIndex = 0;
  let m;
  while ((m = DIALOGUE_TAG_RE.exec(text)) !== null) {
    found.push(m[1].replace(/\s+/g, ' ').trim());
  }
  return found;
}

function boxCuesFor(tl, boxId, startF, endF) {
  if (!isRecord(tl.dialogue) || !Array.isArray(tl.dialogue.cues)) return [];
  const startS = startF / FPS;
  const endS = endF / FPS;
  const matched = [];
  for (const cue of tl.dialogue.cues) {
    if (!isRecord(cue)) continue;
    if (cue.box === boxId) {
      matched.push(cue);
      continue;
    }
    if (typeof cue.start === 'number' && typeof cue.end === 'number' && cue.start < endS && cue.end > startS) {
      matched.push(cue);
    }
  }
  return matched;
}

function stripPatchTransient(patchesList) {
  if (!Array.isArray(patchesList)) return [];
  return patchesList.filter(isRecord).map((item) => {
    const cp = structuredClone(item);
    delete cp.active_take;
    return cp;
  });
}

function stripPreviewTransient(previewsList) {
  if (!Array.isArray(previewsList)) return [];
  return previewsList.filter(isRecord).map((item) => {
    const cp = structuredClone(item);
    delete cp.pending;
    delete cp.job;
    if (cp.still_continuity !== 'off') delete cp.still_continuity;
    return cp;
  });
}

function otherBoxChanges(snapBox, curBox) {
  const changes = [];
  if ((snapBox.seed || 0) !== (curBox.seed || 0)) changes.push('seed');
  if ((snapBox.seed_mode || 'fixed') !== (curBox.seed_mode || 'fixed')) changes.push('seed_mode');
  if (String(snapBox.first || '').trim() !== String(curBox.first || '').trim()) changes.push('first');
  if (String(snapBox.last || '').trim() !== String(curBox.last || '').trim()) changes.push('last');
  if (Boolean(snapBox.exact) !== Boolean(curBox.exact)) changes.push('exact');
  if (Boolean(snapBox.imported) !== Boolean(curBox.imported)) changes.push('imported');
  if (String(snapBox.import_name || '') !== String(curBox.import_name || '')) changes.push('import_name');
  if (Boolean(snapBox.flf_refmods) !== Boolean(curBox.flf_refmods)) changes.push('flf_refmods');
  if (Boolean(snapBox.loop_to_start) !== Boolean(curBox.loop_to_start)) changes.push('loop_to_start');
  if (String(snapBox.beat || '') !== String(curBox.beat || '')) changes.push('beat');
  if (String(snapBox.ending_summary || '') !== String(curBox.ending_summary || '')) changes.push('ending_summary');
  if (!canonEq(snapBox.cast || {}, curBox.cast || {})) changes.push('cast');
  if (!canonEq(snapBox.schedule || null, curBox.schedule || null)) changes.push('schedule');
  if (!canonEq(snapBox.plate_changes || [], curBox.plate_changes || [])) changes.push('plate_changes');
  if (!canonEq(stripPreviewTransient(snapBox.previews), stripPreviewTransient(curBox.previews))) changes.push('previews');
  if (!canonEq(snapBox.scene_map || null, curBox.scene_map || null)) changes.push('scene_map');
  const sJoin = isRecord(snapBox.join) ? snapBox.join : null;
  const cJoin = isRecord(curBox.join) ? curBox.join : null;
  if (!canonEq(sJoin, cJoin)) changes.push('join_note');
  return changes;
}

function anchoredLisIndices(ranks) {
  const n = ranks.length;
  if (n === 0) return new Set();
  const dp = new Array(n).fill(1);
  const nxt = new Array(n).fill(-1);
  for (let i = n - 1; i >= 0; i--) {
    for (let j = i + 1; j < n; j++) {
      if (ranks[j] > ranks[i]) {
        const cand = 1 + dp[j];
        if (cand > dp[i] || (cand === dp[i] && nxt[i] !== -1 && ranks[j] < ranks[nxt[i]])) {
          dp[i] = cand;
          nxt[i] = j;
        }
      }
    }
  }
  let bestStart = 0;
  for (let i = 1; i < n; i++) {
    if (dp[i] > dp[bestStart] || (dp[i] === dp[bestStart] && ranks[i] < ranks[bestStart])) {
      bestStart = i;
    }
  }
  const anchored = new Set();
  let cur = bestStart;
  while (cur !== -1) {
    anchored.add(cur);
    cur = nxt[cur];
  }
  return anchored;
}

function matchBoxes(curBoxes, snapBoxes) {
  const curById = new Map();
  for (let idx = 0; idx < curBoxes.length; idx++) {
    const bid = String(curBoxes[idx].id || '').trim();
    if (bid && !curById.has(bid)) curById.set(bid, idx);
  }
  const snapById = new Map();
  for (let idx = 0; idx < snapBoxes.length; idx++) {
    const bid = String(snapBoxes[idx].id || '').trim();
    if (bid && !snapById.has(bid)) snapById.set(bid, idx);
  }

  const overlap = [...curById.keys()].filter((bid) => snapById.has(bid));
  const curToSnap = new Map();
  const snapToCur = new Map();
  if (overlap.length > 0 || curBoxes.length === 0 || snapBoxes.length === 0) {
    for (const bid of overlap) {
      const ci = curById.get(bid);
      const si = snapById.get(bid);
      curToSnap.set(ci, si);
      snapToCur.set(si, ci);
    }
    return {matchMode: 'id', curToSnap, snapToCur};
  }

  const common = Math.min(curBoxes.length, snapBoxes.length);
  for (let i = 0; i < common; i++) {
    curToSnap.set(i, i);
    snapToCur.set(i, i);
  }
  return {matchMode: 'index', curToSnap, snapToCur};
}

function matchCastEntities(curEnts, snapEnts) {
  const curById = new Map();
  for (let i = 0; i < curEnts.length; i++) {
    const eid = String(curEnts[i].id || '').trim();
    if (eid && !curById.has(eid)) curById.set(eid, i);
  }
  const snapById = new Map();
  for (let i = 0; i < snapEnts.length; i++) {
    const eid = String(snapEnts[i].id || '').trim();
    if (eid && !snapById.has(eid)) snapById.set(eid, i);
  }

  const overlapIds = [...curById.keys()].filter((eid) => snapById.has(eid));
  const curToSnap = new Map();
  const snapToCur = new Map();
  if (overlapIds.length > 0 || curEnts.length === 0 || snapEnts.length === 0) {
    for (const eid of overlapIds) {
      const ci = curById.get(eid);
      const si = snapById.get(eid);
      curToSnap.set(ci, si);
      snapToCur.set(si, ci);
    }
    return {matchMode: 'id', curToSnap, snapToCur};
  }

  const snapByTag = new Map();
  for (let si = 0; si < snapEnts.length; si++) {
    const tag = `${String(snapEnts[si].kind || 'character').toLowerCase()}:${String(snapEnts[si].name || '').trim().toLowerCase()}`;
    if (!snapByTag.has(tag)) snapByTag.set(tag, si);
  }
  for (let ci = 0; ci < curEnts.length; ci++) {
    const tag = `${String(curEnts[ci].kind || 'character').toLowerCase()}:${String(curEnts[ci].name || '').trim().toLowerCase()}`;
    if (snapByTag.has(tag) && !snapToCur.has(snapByTag.get(tag))) {
      const si = snapByTag.get(tag);
      curToSnap.set(ci, si);
      snapToCur.set(si, ci);
    }
  }
  return {matchMode: 'tag', curToSnap, snapToCur};
}

function diffCast(curTl, snapTl) {
  const curBible = isRecord(curTl.bible) ? curTl.bible : {};
  const snapBible = isRecord(snapTl.bible) ? snapTl.bible : {};
  const curEnts = Array.isArray(curBible.entities) ? curBible.entities.filter(isRecord) : [];
  const snapEnts = Array.isArray(snapBible.entities) ? snapBible.entities.filter(isRecord) : [];

  const {curToSnap, snapToCur} = matchCastEntities(curEnts, snapEnts);

  const entitiesOut = [];
  let changedCount = 0;
  for (let ci = 0; ci < curEnts.length; ci++) {
    const cEnt = curEnts[ci];
    const eid = String(cEnt.id || `e${ci + 1}`);
    const name = String(cEnt.name || eid);
    const kind = String(cEnt.kind || 'character');
    if (!curToSnap.has(ci)) {
      changedCount += 1;
      entitiesOut.push({
        entity_id: eid,
        snapshot_entity_id: null,
        name,
        kind,
        status: 'added',
        changed_fields: [],
        before_summary: '',
        after_summary: snippet(String(cEnt.description || '')),
      });
      continue;
    }
    const si = curToSnap.get(ci);
    const sEnt = snapEnts[si];
    const sEid = String(sEnt.id || eid);
    const changedFields = [];
    for (const field of ['name', 'kind', 'description', 'pictures', 'looks', 'pins', 'voice', 'voice_clip', 'aliases']) {
      if (!canonEq(sEnt[field] ?? null, cEnt[field] ?? null)) changedFields.push(field);
    }
    const status = changedFields.length ? 'modified' : 'unchanged';
    if (status === 'modified') changedCount += 1;
    entitiesOut.push({
      entity_id: eid,
      snapshot_entity_id: sEid,
      name,
      kind,
      status,
      changed_fields: changedFields,
      before_summary: snippet(String(sEnt.description || '')),
      after_summary: snippet(String(cEnt.description || '')),
    });
  }

  for (let si = 0; si < snapEnts.length; si++) {
    if (snapToCur.has(si)) continue;
    const sEnt = snapEnts[si];
    const sEid = String(sEnt.id || `e${si + 1}`);
    changedCount += 1;
    entitiesOut.push({
      entity_id: sEid,
      snapshot_entity_id: sEid,
      name: String(sEnt.name || sEid),
      kind: String(sEnt.kind || 'character'),
      status: 'removed',
      changed_fields: [],
      before_summary: snippet(String(sEnt.description || '')),
      after_summary: '',
    });
  }

  const curStyle = isRecord(curBible.style) ? String(curBible.style.look || '') : '';
  const snapStyle = isRecord(snapBible.style) ? String(snapBible.style.look || '') : '';
  const styleChanged = curStyle !== snapStyle;
  if (styleChanged) changedCount += 1;

  return {
    entities: entitiesOut,
    style_changed: styleChanged,
    before_style: snippet(snapStyle),
    after_style: snippet(curStyle),
    total_changes: changedCount,
  };
}

function diffStory(curTl, snapTl) {
  const curStory = isRecord(curTl.story) ? curTl.story : {};
  const snapStory = isRecord(snapTl.story) ? snapTl.story : {};
  const fieldsOut = [];
  let changedCount = 0;

  const curShared = String(curTl.prompt || '');
  const snapShared = String(snapTl.prompt || '');
  const sharedChanged = curShared !== snapShared;
  if (sharedChanged) changedCount += 1;
  fieldsOut.push({
    field: 'shared_prompt',
    label: 'Shared prompt',
    changed: sharedChanged,
    before: snippet(snapShared),
    after: snippet(curShared),
  });

  for (const [key, label] of STORY_DIFF_FIELDS) {
    const cVal = String(curStory[key] || '');
    const sVal = String(snapStory[key] || '');
    const differs = cVal !== sVal;
    if (differs) changedCount += 1;
    fieldsOut.push({
      field: key,
      label,
      changed: differs,
      before: snippet(sVal),
      after: snippet(cVal),
    });
  }

  return {fields: fieldsOut, total_changes: changedCount};
}

function diffBridges(curBridges, snapBridges) {
  const curByBefore = new Map();
  for (const b of curBridges) if (isRecord(b) && typeof b.before === 'string') curByBefore.set(b.before, b);
  const snapByBefore = new Map();
  for (const b of snapBridges) if (isRecord(b) && typeof b.before === 'string') snapByBefore.set(b.before, b);

  const orderedKeys = [...new Set([...curByBefore.keys(), ...snapByBefore.keys()])];
  const items = [];
  let changedCount = 0;
  for (const key of orderedKeys) {
    const cb = curByBefore.get(key);
    const sb = snapByBefore.get(key);
    if (cb && !sb) {
      changedCount += 1;
      items.push({before: key, status: 'added', changed_fields: []});
    } else if (sb && !cb) {
      changedCount += 1;
      items.push({before: key, status: 'removed', changed_fields: []});
    } else if (cb && sb) {
      const fields = ['mode', 'frames', 'left', 'right', 'prompt', 'camera', 'seam_mode', 'audio_mode', 'bypass', 'seed']
        .filter((f) => !canonEq(sb[f] ?? null, cb[f] ?? null));
      const status = fields.length ? 'modified' : 'unchanged';
      if (status === 'modified') changedCount += 1;
      items.push({before: key, status, changed_fields: fields});
    }
  }
  return {items, total_changes: changedCount};
}

function diffAudioTracks(curTl, snapTl) {
  const curList = Array.isArray(curTl.audio_clips) ? curTl.audio_clips.filter((a) => isRecord(a) && typeof a.slot === 'string') : [];
  const snapList = Array.isArray(snapTl.audio_clips) ? snapTl.audio_clips.filter((a) => isRecord(a) && typeof a.slot === 'string') : [];
  const curBySlot = new Map(curList.map((a) => [a.slot, a]));
  const snapBySlot = new Map(snapList.map((a) => [a.slot, a]));
  const slots = [...new Set([...curBySlot.keys(), ...snapBySlot.keys()])];
  const items = [];
  let changedCount = 0;
  for (const slot of slots) {
    const ca = curBySlot.get(slot);
    const sa = snapBySlot.get(slot);
    if (ca && !sa) {
      changedCount += 1;
      items.push({slot, status: 'added', changed_fields: []});
    } else if (sa && !ca) {
      changedCount += 1;
      items.push({slot, status: 'removed', changed_fields: []});
    } else if (ca && sa) {
      const fields = ['file', 'start', 'source_start', 'duration', 'layer', 'in_full_video', 'locked', 'box_windows', 'description']
        .filter((f) => !canonEq(sa[f] ?? null, ca[f] ?? null));
      const status = fields.length ? 'modified' : 'unchanged';
      if (status === 'modified') changedCount += 1;
      items.push({slot, status, changed_fields: fields});
    }
  }
  return {items, total_changes: changedCount};
}

export function diffTimelines(
  currentTimeline,
  snapshotTimeline,
  {currentActiveTakes = null, snapshotActiveTakes = null} = {},
) {
  const curTl = coerceTimelineDict(currentTimeline);
  const snapTl = coerceTimelineDict(snapshotTimeline);

  const curBoxes = (Array.isArray(curTl.boxes) ? curTl.boxes : []).map((b) => (isRecord(b) ? b : {}));
  const snapBoxes = (Array.isArray(snapTl.boxes) ? snapTl.boxes : []).map((b) => (isRecord(b) ? b : {}));

  const curMetrics = computeBoxMetrics(curTl);
  const snapMetrics = computeBoxMetrics(snapTl);

  const curTotalFrames = sequenceTotalFrames(curTl, curBoxes, curMetrics);
  const snapTotalFrames = sequenceTotalFrames(snapTl, snapBoxes, snapMetrics);
  const framesDeltaTotal = curTotalFrames - snapTotalFrames;

  const {matchMode, curToSnap, snapToCur} = matchBoxes(curBoxes, snapBoxes);

  const matchedCurIndices = [];
  for (let ci = 0; ci < curBoxes.length; ci++) {
    if (curToSnap.has(ci)) matchedCurIndices.push(ci);
  }
  const matchedSnapRanks = matchedCurIndices.map((ci) => curToSnap.get(ci));
  const anchoredPositions = anchoredLisIndices(matchedSnapRanks);
  const reorderedCurSet = new Set();
  for (let pos = 0; pos < matchedCurIndices.length; pos++) {
    if (!anchoredPositions.has(pos)) reorderedCurSet.add(matchedCurIndices[pos]);
  }

  const curTakes = isRecord(currentActiveTakes) ? currentActiveTakes : null;
  const snapTakes = isRecord(snapshotActiveTakes) ? snapshotActiveTakes : null;

  const buildAddedClip = (ci) => {
    const cBox = curBoxes[ci];
    const cm = curMetrics[ci];
    const cid = String(cBox.id || `box${ci + 1}`);
    const cPrompt = effectivePrompt(cBox);
    const cJoin = effectiveJoin(cBox, cm.fresh);
    return {
      status: 'added',
      box_id: cid,
      snapshot_box_id: null,
      current_index: ci,
      snapshot_index: null,
      reordered: false,
      current_frames: cm.visible,
      snapshot_frames: null,
      frames_delta: cm.visible,
      trim_delta: {
        changed: false,
        before: {trim_in: 0, trim_out: null},
        after: {trim_in: cm.trim_in, trim_out: cm.norm_trim_out},
      },
      current_join: cJoin,
      snapshot_join: null,
      join_change: null,
      memory_change: null,
      prompt_changed: false,
      prompt_diff: {
        before_snippet: '',
        after_snippet: snippet(cPrompt),
        changed_spec_fields: [],
      },
      dialogue_changed: false,
      layers_changed: false,
      patches_changed: false,
      active_take_changed: false,
      other_changes: [],
    };
  };

  const buildRemovedClip = (si) => {
    const sBox = snapBoxes[si];
    const sm = snapMetrics[si];
    const sid = String(sBox.id || `box${si + 1}`);
    const sPrompt = effectivePrompt(sBox);
    const sJoin = effectiveJoin(sBox, sm.fresh);
    return {
      status: 'removed',
      box_id: sid,
      snapshot_box_id: sid,
      current_index: null,
      snapshot_index: si,
      reordered: false,
      current_frames: null,
      snapshot_frames: sm.visible,
      frames_delta: -sm.visible,
      trim_delta: {
        changed: false,
        before: {trim_in: sm.trim_in, trim_out: sm.norm_trim_out},
        after: {trim_in: 0, trim_out: null},
      },
      current_join: null,
      snapshot_join: sJoin,
      join_change: null,
      memory_change: null,
      prompt_changed: false,
      prompt_diff: {
        before_snippet: snippet(sPrompt),
        after_snippet: '',
        changed_spec_fields: [],
      },
      dialogue_changed: false,
      layers_changed: false,
      patches_changed: false,
      active_take_changed: false,
      other_changes: [],
    };
  };

  const buildMatchedClip = (ci, si) => {
    const cBox = curBoxes[ci];
    const sBox = snapBoxes[si];
    const cm = curMetrics[ci];
    const sm = snapMetrics[si];
    const cid = String(cBox.id || `box${ci + 1}`);
    const sid = String(sBox.id || `box${si + 1}`);

    const fDelta = cm.visible - sm.visible;
    const trimChanged = cm.trim_in !== sm.trim_in || cm.norm_trim_out !== sm.norm_trim_out;
    const trimDelta = {
      changed: trimChanged,
      before: {trim_in: sm.trim_in, trim_out: sm.norm_trim_out},
      after: {trim_in: cm.trim_in, trim_out: cm.norm_trim_out},
    };

    const cJoin = effectiveJoin(cBox, cm.fresh);
    const sJoin = effectiveJoin(sBox, sm.fresh);
    const joinChange = cJoin !== sJoin ? {before: sJoin, after: cJoin} : null;

    const cMemMode = String(cBox.memory || 'off');
    const sMemMode = String(sBox.memory || 'off');
    const cMems = Array.isArray(cBox.memories) ? cBox.memories : [];
    const sMems = Array.isArray(sBox.memories) ? sBox.memories : [];
    const pinsChanged = !canonEq(sMems, cMems);
    const memoryChange = (cMemMode !== sMemMode || pinsChanged)
      ? {before: sMemMode, after: cMemMode, pins_changed: pinsChanged}
      : null;

    const cPrompt = effectivePrompt(cBox);
    const sPrompt = effectivePrompt(sBox);
    const cSpec = isRecord(cBox.prompt_spec) ? cBox.prompt_spec : null;
    const sSpec = isRecord(sBox.prompt_spec) ? sBox.prompt_spec : null;
    const specFields = changedPromptSpecFields(sSpec, cSpec);
    const promptChanged = cPrompt.trim() !== sPrompt.trim() || specFields.length > 0;

    const cDlgMode = String(cBox.dialogue || 'cues');
    const sDlgMode = String(sBox.dialogue || 'cues');
    const dlgTagsChanged = !canonEq(extractDialogueTags(sPrompt), extractDialogueTags(cPrompt));
    const cuesChanged = !canonEq(
      boxCuesFor(snapTl, sid, sm.start, sm.end),
      boxCuesFor(curTl, cid, cm.start, cm.end),
    );
    const dialogueChanged = cDlgMode !== sDlgMode
      || dlgTagsChanged
      || specFields.includes('shots.dialogue')
      || cuesChanged;

    const cLayers = Array.isArray(cBox.layers) ? cBox.layers.filter(isRecord) : [];
    const sLayers = Array.isArray(sBox.layers) ? sBox.layers.filter(isRecord) : [];
    const cSwitch = isRecord(cBox.switch) && cLayers.length > 0 ? cBox.switch : null;
    const sSwitch = isRecord(sBox.switch) && sLayers.length > 0 ? sBox.switch : null;
    const layersChanged = !canonEq(sLayers, cLayers) || !canonEq(sSwitch, cSwitch);

    const patchesChanged = !canonEq(stripPatchTransient(sBox.patches), stripPatchTransient(cBox.patches));

    const takesMapDiff = curTakes !== null && snapTakes !== null
      && (curTakes[cid] || null) !== (snapTakes[sid] || null);
    const sourceTakeDiff = (cBox.source_take || null) !== (sBox.source_take || null);
    const freezeDiff = !canonEq(sBox.freeze || null, cBox.freeze || null);
    const activeTakeChanged = Boolean(takesMapDiff || sourceTakeDiff || freezeDiff);

    const otherChanges = otherBoxChanges(sBox, cBox);
    const isReordered = reorderedCurSet.has(ci);
    const isModified = Boolean(
      fDelta !== 0
      || trimChanged
      || joinChange !== null
      || memoryChange !== null
      || promptChanged
      || dialogueChanged
      || layersChanged
      || patchesChanged
      || activeTakeChanged
      || otherChanges.length > 0,
    );
    const status = isModified ? 'modified' : (isReordered ? 'reordered' : 'unchanged');

    return {
      status,
      box_id: cid,
      snapshot_box_id: sid,
      current_index: ci,
      snapshot_index: si,
      reordered: isReordered,
      current_frames: cm.visible,
      snapshot_frames: sm.visible,
      frames_delta: fDelta,
      trim_delta: trimDelta,
      current_join: cJoin,
      snapshot_join: sJoin,
      join_change: joinChange,
      memory_change: memoryChange,
      prompt_changed: promptChanged,
      prompt_diff: {
        before_snippet: snippet(sPrompt),
        after_snippet: snippet(cPrompt),
        changed_spec_fields: specFields,
      },
      dialogue_changed: dialogueChanged,
      layers_changed: layersChanged,
      patches_changed: patchesChanged,
      active_take_changed: activeTakeChanged,
      other_changes: otherChanges,
    };
  };

  const removedByAnchor = new Map();
  let lastMatchedSnap = -1;
  for (let si = 0; si < snapBoxes.length; si++) {
    if (snapToCur.has(si)) {
      lastMatchedSnap = si;
    } else {
      if (!removedByAnchor.has(lastMatchedSnap)) removedByAnchor.set(lastMatchedSnap, []);
      removedByAnchor.get(lastMatchedSnap).push(si);
    }
  }

  const clipsOut = [];
  for (const remSi of removedByAnchor.get(-1) ?? []) clipsOut.push(buildRemovedClip(remSi));
  for (let ci = 0; ci < curBoxes.length; ci++) {
    if (curToSnap.has(ci)) {
      const si = curToSnap.get(ci);
      clipsOut.push(buildMatchedClip(ci, si));
      for (const remSi of removedByAnchor.get(si) ?? []) clipsOut.push(buildRemovedClip(remSi));
    } else {
      clipsOut.push(buildAddedClip(ci));
    }
  }

  let addedClips = 0;
  let removedClips = 0;
  let modifiedClips = 0;
  let reorderedClips = 0;
  let unchangedClips = 0;
  for (const c of clipsOut) {
    if (c.status === 'added') addedClips++;
    else if (c.status === 'removed') removedClips++;
    else if (c.status === 'modified') modifiedClips++;
    else if (c.status === 'reordered') reorderedClips++;
    else unchangedClips++;
  }

  const castDiff = diffCast(curTl, snapTl);
  const storyDiff = diffStory(curTl, snapTl);
  const bridgesDiff = diffBridges(
    keptBridgesForMetrics(curTl, curBoxes, curMetrics),
    keptBridgesForMetrics(snapTl, snapBoxes, snapMetrics),
  );
  const audioDiff = diffAudioTracks(curTl, snapTl);

  let activeTakeChanges = 0;
  if (curTakes !== null && snapTakes !== null) {
    const keys = new Set([...Object.keys(curTakes), ...Object.keys(snapTakes)]);
    for (const k of keys) {
      if ((curTakes[k] || null) !== (snapTakes[k] || null)) activeTakeChanges++;
    }
  } else {
    for (const c of clipsOut) if (c.active_take_changed) activeTakeChanges++;
  }

  const hasChanges = Boolean(
    addedClips
    || removedClips
    || modifiedClips
    || reorderedClips
    || castDiff.total_changes
    || storyDiff.total_changes
    || bridgesDiff.total_changes
    || audioDiff.total_changes
    || activeTakeChanges,
  );

  return {
    match_mode: matchMode,
    summary: {
      current_clip_count: curBoxes.length,
      snapshot_clip_count: snapBoxes.length,
      clip_count_delta: curBoxes.length - snapBoxes.length,
      current_total_frames: curTotalFrames,
      snapshot_total_frames: snapTotalFrames,
      total_frames_delta: framesDeltaTotal,
      total_seconds_delta: round2(framesDeltaTotal / FPS),
      added_clips: addedClips,
      removed_clips: removedClips,
      modified_clips: modifiedClips,
      reordered_clips: reorderedClips,
      unchanged_clips: unchangedClips,
      cast_changes: castDiff.total_changes,
      story_changes: storyDiff.total_changes,
      bridge_changes: bridgesDiff.total_changes,
      audio_track_changes: audioDiff.total_changes,
      active_take_changes: activeTakeChanges,
      has_changes: hasChanges,
    },
    clips: clipsOut,
    cast: castDiff,
    story: storyDiff,
    bridges: bridgesDiff,
    audio_tracks: audioDiff,
  };
}

function collectAllUsedIds(tl) {
  const used = new Set();
  for (const b of tl.boxes ?? []) {
    if (!isRecord(b)) continue;
    if (typeof b.id === 'string' && b.id) used.add(b.id);
    for (const lyr of b.layers ?? []) if (isRecord(lyr) && typeof lyr.id === 'string' && lyr.id) used.add(lyr.id);
    for (const p of b.patches ?? []) if (isRecord(p) && typeof p.id === 'string' && p.id) used.add(p.id);
  }
  for (const tr of tl.tracks ?? []) if (isRecord(tr) && typeof tr.id === 'string' && tr.id) used.add(tr.id);
  for (const sw of tl.overlap_switches ?? []) if (isRecord(sw) && typeof sw.id === 'string' && sw.id) used.add(sw.id);
  for (const mk of tl.markers ?? []) if (isRecord(mk) && typeof mk.id === 'string' && mk.id) used.add(mk.id);
  return used;
}

function mintDeterministicId(prefix, base, used) {
  let candidate = base && !used.has(base) ? base : '';
  let counter = 2;
  while (!candidate || used.has(candidate)) {
    candidate = base ? `${prefix}${base}_${counter}` : `${prefix}${counter}`;
    counter += 1;
  }
  used.add(candidate);
  return candidate;
}

function normalizeSelection(selection) {
  const sel = isRecord(selection) ? selection : {};
  const clipModes = new Map();
  const rawModes = isRecord(sel.clip_modes) ? sel.clip_modes : {};
  if (Array.isArray(sel.clips)) {
    for (const item of sel.clips) {
      if (typeof item === 'string' && item.trim()) {
        const bid = item.trim();
        const mode = String(rawModes[bid] || 'full');
        clipModes.set(bid, ['full', 'prompt_only', 'settings_only'].includes(mode) ? mode : 'full');
      } else if (isRecord(item) && typeof item.box_id === 'string' && item.box_id.trim()) {
        const bid = item.box_id.trim();
        const mode = String(item.mode || rawModes[bid] || 'full');
        clipModes.set(bid, ['full', 'prompt_only', 'settings_only'].includes(mode) ? mode : 'full');
      }
    }
  } else if (isRecord(sel.clips)) {
    for (const [bid, val] of Object.entries(sel.clips)) {
      if (!val) continue;
      const mode = typeof val === 'string' && ['full', 'prompt_only', 'settings_only'].includes(val) ? val : 'full';
      clipModes.set(String(bid), mode);
    }
  }

  const castAll = sel.cast === true;
  const castIds = new Set(Array.isArray(sel.cast) ? sel.cast.filter((x) => typeof x === 'string' && x.trim()).map((x) => x.trim()) : []);
  const castStyle = Boolean(sel.cast_style) || castAll;

  const storyAll = sel.story === true;
  const storyFields = new Set(Array.isArray(sel.story) ? sel.story.filter((x) => typeof x === 'string' && x.trim()).map((x) => x.trim()) : []);

  const bridgesAll = sel.bridges === true;
  const bridgeBefores = new Set(Array.isArray(sel.bridges) ? sel.bridges.filter((x) => typeof x === 'string' && x.trim()).map((x) => x.trim()) : []);

  return {
    clipModes,
    castAll,
    castIds,
    castStyle,
    storyAll,
    storyFields,
    bridgesAll,
    bridgeBefores,
  };
}

function canContinueFrom(prevBox, prevMetric, nextBox, contextFrames, maxFramesLimit) {
  if (nextBox.imported === true || isRecord(nextBox.freeze)) return false;
  if (Array.isArray(prevBox.layers) && prevBox.layers.length > 0) return false;
  if (prevBox.exact === true && prevBox.imported !== true) {
    const offset = prevMetric.fresh ? GRID_BASE : 0;
    const rawF = prevMetric.rendered;
    const gen = GRID * Math.max(1, Math.ceil((rawF - offset) / GRID)) + offset;
    const dropped = gen - rawF;
    const hasTrimOut = prevMetric.norm_trim_out !== null;
    const hasPatches = Array.isArray(prevBox.patches) && prevBox.patches.length > 0;
    if (dropped > 0 && !(hasTrimOut || hasPatches)) return false;
  }
  const hasLeftTrim = prevMetric.trim_in > 0;
  if ((prevMetric.fresh || isRecord(prevBox.freeze) || hasLeftTrim) && prevMetric.visible < contextFrames) {
    return false;
  }
  const nextF = Math.trunc(Number(nextBox.frames) || 0);
  if (nextBox.imported !== true && nextF > (maxFramesLimit - contextFrames)) return false;
  return true;
}

function forceBoxCut(box, maxFramesLimit) {
  box.cut = true;
  if (box.exact !== true && box.imported !== true && !isRecord(box.freeze)) {
    const rawF = Math.trunc(Number(box.frames) || 192);
    box.frames = snapFreshFrames(rawF, maxFramesLimit);
  }
  if (isRecord(box.join) && (box.join.kind === 'continue' || box.join.kind === 'transition')) {
    const note = String(box.join.note || '').trim();
    if (note) box.join = {kind: 'cut', note};
    else delete box.join;
  }
}

function copyReferencedStudioAssets(result, snapTl) {
  const snapPics = new Map();
  for (const p of snapTl.pictures ?? []) if (isRecord(p) && typeof p.slot === 'string') snapPics.set(p.slot, p);
  const snapVoices = new Map();
  for (const v of snapTl.voice_clips ?? []) if (isRecord(v) && typeof v.slot === 'string') snapVoices.set(v.slot, v);
  const snapPlates = new Map();
  for (const p of snapTl.plates ?? []) if (isRecord(p) && typeof p.id === 'string') snapPlates.set(p.id, p);

  const curPicsList = Array.isArray(result.pictures) ? result.pictures.filter(isRecord) : [];
  const curPicSlots = new Set(curPicsList.map((p) => String(p.slot)));
  const refmodSlots = new Set((result.refmods ?? []).filter(isRecord).map((r) => String(r.slot)));
  const audioClipSlots = new Set((result.audio_clips ?? []).filter(isRecord).map((a) => String(a.slot)));

  const curVoicesList = Array.isArray(result.voice_clips) ? result.voice_clips.filter(isRecord) : [];
  const curVoiceSlots = new Set(curVoicesList.map((v) => String(v.slot)));

  const curPlatesList = Array.isArray(result.plates) ? result.plates.filter(isRecord) : [];
  const curPlateIds = new Set(curPlatesList.map((p) => String(p.id)));

  const neededImages = new Set();
  const neededAudios = new Set();
  const neededPlates = new Set();

  const scanText = (txt) => {
    if (typeof txt !== 'string') return;
    MENTION_RE.lastIndex = 0;
    let m;
    while ((m = MENTION_RE.exec(txt)) !== null) {
      const kind = m[1].toLowerCase();
      const slot = `${kind}${Number(m[2])}`;
      if (kind === 'image') neededImages.add(slot);
      else if (kind === 'audio') neededAudios.add(slot);
    }
  };

  scanText(result.prompt);
  for (const box of result.boxes ?? []) {
    if (!isRecord(box)) continue;
    scanText(effectivePrompt(box));
    for (const key of ['first', 'last']) {
      const val = String(box[key] || '').trim();
      if (val) neededImages.add(val);
    }
    for (const ch of box.plate_changes ?? []) {
      if (isRecord(ch) && typeof ch.revision === 'string' && ch.revision) neededPlates.add(ch.revision);
    }
    for (const lyr of box.layers ?? []) {
      if (isRecord(lyr)) {
        scanText(effectivePrompt(lyr));
        for (const key of ['first', 'last']) {
          const val = String(lyr[key] || '').trim();
          if (val) neededImages.add(val);
        }
      }
    }
  }

  if (isRecord(result.bible) && Array.isArray(result.bible.entities)) {
    for (const ent of result.bible.entities) {
      if (!isRecord(ent)) continue;
      for (const pic of ent.pictures ?? []) if (typeof pic === 'string') neededImages.add(pic);
      for (const lk of ent.looks ?? []) {
        if (isRecord(lk)) for (const pic of lk.pictures ?? []) if (typeof pic === 'string') neededImages.add(pic);
      }
      if (typeof ent.voice_clip === 'string' && ent.voice_clip) neededAudios.add(ent.voice_clip);
    }
  }

  let addedPic = false;
  for (const slot of [...neededImages].sort()) {
    if (snapPics.has(slot) && !curPicSlots.has(slot) && !refmodSlots.has(slot)) {
      curPicsList.push(structuredClone(snapPics.get(slot)));
      curPicSlots.add(slot);
      addedPic = true;
    }
  }
  if (addedPic || 'pictures' in result) {
    if (curPicsList.length) result.pictures = curPicsList;
    else delete result.pictures;
  }

  let addedVoice = false;
  for (const slot of [...neededAudios].sort()) {
    if (snapVoices.has(slot) && !curVoiceSlots.has(slot) && !audioClipSlots.has(slot) && !refmodSlots.has(slot)) {
      curVoicesList.push(structuredClone(snapVoices.get(slot)));
      curVoiceSlots.add(slot);
      addedVoice = true;
    }
  }
  if (addedVoice || 'voice_clips' in result) {
    if (curVoicesList.length) result.voice_clips = curVoicesList;
    else delete result.voice_clips;
  }

  let addedPlate = false;
  for (const pid of [...neededPlates].sort()) {
    if (snapPlates.has(pid) && !curPlateIds.has(pid)) {
      curPlatesList.push(structuredClone(snapPlates.get(pid)));
      curPlateIds.add(pid);
      addedPlate = true;
    }
  }
  if (addedPlate || 'plates' in result) {
    if (curPlatesList.length) result.plates = curPlatesList;
  }
}

function recomputeRequires(tl, boxes, metrics) {
  const own = new Set();
  if (Array.isArray(tl.tracks)) own.add('timeline-tracks-1');
  const audioClips = Array.isArray(tl.audio_clips) ? tl.audio_clips.filter(isRecord) : [];
  if (audioClips.some((a) => Object.hasOwn(a, 'box_windows'))) own.add('box-audio-windows-1');
  if (audioClips.some((a) => a.through_bridges === true)) own.add('audio-through-bridges-1');
  const dlg = isRecord(tl.dialogue) ? tl.dialogue : {};
  if (
    (Array.isArray(dlg.cues) && dlg.cues.length > 0)
    || (Array.isArray(dlg.observed) && dlg.observed.length > 0)
    || audioClips.some((a) => a.locked === true)
  ) {
    own.add('dialogue-cues-1');
  }
  const keptBr = keptBridgesForMetrics(tl, boxes, metrics);
  if (keptBr.some((b) => (b.mode || 'insert') === 'replace')) own.add('replacement-bridges-1');
  if (keptBr.some((b) => (b.mode || 'insert') !== 'replace' && (
    ['flf2va', 'edit'].includes(b.mode || 'insert')
    || Boolean(b.camera)
    || b.seam_mode != null
    || b.audio_mode != null
    || b.bypass === true
  ))) {
    own.add('join-bridges-1');
  }
  if (boxes.some((b) => Array.isArray(b.layers) && b.layers.length > 0)) own.add('video-layers-1');
  if (boxes.some((b) => isRecord(b.scene_map) && b.scene_map.on)) own.add('scene-maps-1');
  const hasMarkers = Array.isArray(tl.markers) && tl.markers.length > 0;
  const hasClipEdits = hasMarkers || boxes.some((b) =>
    (Number.isInteger(b.trim_in) && b.trim_in > 0)
    || b.trim_out != null
    || (typeof b.source_take === 'string' && b.source_take.trim().length > 0)
    || b.freeze != null
    || (Array.isArray(b.patches) && b.patches.length > 0));
  if (hasClipEdits) own.add('clip-edits-1');
  if (boxes.some((b) => b.imported === true)) own.add('imported-videos-1');
  if (boxes.some((b) => isRecord(b.prompt_spec) || (b.layers ?? []).some((l) => isRecord(l) && isRecord(l.prompt_spec)))) {
    own.add('structured-prompts-1');
  }
  const existingUnknown = (tl.requires ?? []).filter((r) => typeof r === 'string' && !OWN_FEATURES.includes(r));
  return [...new Set([...existingUnknown, ...own])].sort();
}

function remapSwitchVideoIds(sw, idMap) {
  if (!isRecord(sw) || !idMap || idMap.size === 0) return;
  if (Array.isArray(sw.cuts)) {
    for (const cut of sw.cuts) {
      if (isRecord(cut) && typeof cut.to === 'string' && idMap.has(cut.to)) {
        cut.to = idMap.get(cut.to);
      }
    }
  }
  if (typeof sw.sound === 'string' && idMap.has(sw.sound)) {
    sw.sound = idMap.get(sw.sound);
  }
  if (isRecord(sw.align)) {
    const nextAlign = {};
    for (const [k, v] of Object.entries(sw.align)) {
      nextAlign[idMap.get(k) ?? k] = v;
    }
    sw.align = nextAlign;
  }
}

function sanitizeMemoriesList(rawMemories, {ownerIdx, ownerStart, tracksEnabled, boxIndexById, metrics}) {
  if (!Array.isArray(rawMemories)) return [];
  const validMems = [];
  for (let mem of rawMemories) {
    if (!isRecord(mem) || typeof mem.box !== 'string' || !Number.isInteger(mem.frame) || mem.frame < 0) continue;
    if ('label' in mem && mem.label != null && typeof mem.label !== 'string') continue;
    const srcI = boxIndexById.get(mem.box);
    if (srcI === undefined) continue;
    if (tracksEnabled) {
      if (metrics[srcI].start + mem.frame >= ownerStart) continue;
    } else if (srcI >= ownerIdx) {
      continue;
    }
    const srcPlayed = metrics[srcI].rendered;
    if (mem.frame >= srcPlayed) {
      if (srcPlayed <= 0) continue;
      mem = {...mem, frame: Math.max(0, srcPlayed - 1)};
    }
    validMems.push(mem);
  }
  return validMems.slice(0, 3);
}

function sanitizeBoxLayersAndSwitch(box, {baseF, idx, startF, tracksEnabled, boxIndexById, metrics}) {
  const rawLayers = box.layers;
  if (!Array.isArray(rawLayers) || rawLayers.length === 0 || baseF < 2) {
    delete box.layers;
    delete box.switch;
    return;
  }

  for (const lyr of rawLayers) {
    if ('memory' in lyr && !['off', 'scene', 'scene_tail', 'selected'].includes(lyr.memory)) {
      lyr.memory = 'scene';
    }
    if ('dialogue' in lyr && !['cues', 'manual'].includes(lyr.dialogue)) {
      lyr.dialogue = 'cues';
    }
    if ('memories' in lyr) {
      lyr.memories = sanitizeMemoriesList(lyr.memories, {
        ownerIdx: idx,
        ownerStart: startF,
        tracksEnabled,
        boxIndexById,
        metrics,
      });
    }
  }

  const videos = [box.id, ...rawLayers.map((lyr) => lyr.id)];
  let validSet = new Set(videos);
  const sw = isRecord(box.switch) ? box.switch : {};
  const fade = Number.isInteger(sw.fade) ? Math.min(MAX_LAYER_FADE, Math.max(0, sw.fade)) : 6;

  let rawCuts = [];
  for (const c of Array.isArray(sw.cuts) ? sw.cuts : []) {
    if (!isRecord(c) || typeof c.to !== 'string' || !validSet.has(c.to)) continue;
    if (typeof c.at !== 'number' || !Number.isFinite(c.at)) continue;
    rawCuts.push({at: roundHalfUp(c.at), to: c.to});
  }
  if (rawCuts.length === 0) {
    const step = Math.max(1, Math.floor(baseF / videos.length));
    rawCuts = videos.slice(1).map((vid, k) => ({
      at: Math.min(baseF - 1, Math.max(1, step * (k + 1))),
      to: vid,
    }));
  }

  const tryClampCuts = (cutsIn, candFade) => {
    const deduped = [];
    let screen = videos[0];
    for (const item of cutsIn) {
      if (item.to === screen) continue;
      deduped.push({at: item.at, to: item.to});
      screen = item.to;
    }
    if (deduped.length === 0) return null;
    const before = Math.floor(candFade / 2);
    const after = Math.floor((candFade + 1) / 2);
    const lo = 1 + before;
    const hi = Math.min(baseF - after, baseF - 1);
    const gap = Math.max(candFade, 1);
    if (lo > hi) return null;
    for (let i = 0; i < deduped.length; i++) {
      const minAt = i > 0 ? deduped[i - 1].at + gap : lo;
      if (deduped[i].at < minAt) deduped[i].at = minAt;
    }
    for (let i = deduped.length - 1; i >= 0; i--) {
      const maxAt = i < deduped.length - 1 ? deduped[i + 1].at - gap : hi;
      if (deduped[i].at > maxAt) deduped[i].at = maxAt;
    }
    const ok = deduped.every((c, i) => c.at >= lo && c.at <= hi && (i === 0 || c.at - deduped[i - 1].at >= gap));
    return ok ? deduped : null;
  };

  let finalCuts = null;
  let finalFade = fade;
  for (let candFade = fade; candFade >= 0; candFade--) {
    const attempt = tryClampCuts(rawCuts, candFade);
    if (attempt !== null) {
      finalCuts = attempt;
      finalFade = candFade;
      break;
    }
  }
  if (finalCuts === null) {
    const trimmed = [...rawCuts];
    while (trimmed.length > 1 && finalCuts === null) {
      trimmed.pop();
      const attempt = tryClampCuts(trimmed, 0);
      if (attempt !== null) {
        finalCuts = attempt;
        finalFade = 0;
        break;
      }
    }
  }

  if (!finalCuts) {
    delete box.layers;
    delete box.switch;
    return;
  }

  const shown = new Set([videos[0], ...finalCuts.map((c) => c.to)]);
  const keptLayers = rawLayers.filter((lyr) => shown.has(lyr.id));
  if (keptLayers.length === 0) {
    delete box.layers;
    delete box.switch;
    return;
  }
  box.layers = keptLayers;
  validSet = new Set([box.id, ...keptLayers.map((lyr) => lyr.id)]);

  let sound = sw.sound ?? 'screen';
  if (typeof sound !== 'string' || (sound !== 'screen' && !validSet.has(sound))) {
    sound = 'screen';
  }
  const cleanSw = {cuts: finalCuts, fade: finalFade, sound};

  if (isRecord(sw.align)) {
    const cleanAlign = {};
    for (const [vid, shift] of Object.entries(sw.align)) {
      if (!validSet.has(vid) || !isRecord(shift)) continue;
      if (
        ['x', 'y', 'scale'].every((k) => typeof shift[k] === 'number' && Number.isFinite(shift[k]))
        && shift.scale > 0
      ) {
        cleanAlign[vid] = {x: shift.x, y: shift.y, scale: shift.scale};
      }
    }
    if (Object.keys(cleanAlign).length > 0) cleanSw.align = cleanAlign;
  }
  box.switch = cleanSw;
}

function sanitizeTimelineInvariants(result, {contextFrames = DEFAULT_CONTEXT_FRAMES} = {}) {
  result.version = 1;
  if (typeof result.prompt !== 'string') result.prompt = '';

  const maxFramesLimit = Number.isInteger(result.max_frames) ? result.max_frames : 362;
  const tracksEnabled = Array.isArray(result.tracks);
  const videoTracks = (result.tracks ?? [])
    .filter((tr) => isRecord(tr) && tr.type === 'video' && typeof tr.id === 'string')
    .map((tr) => tr.id);
  const primaryVideoTrack = videoTracks[0] ?? null;
  const validVideoTracks = new Set(videoTracks);

  const boxes = (result.boxes ?? []).filter(isRecord);
  result.boxes = boxes;

  const seenIds = new Set();
  for (const groupKey of ['tracks', 'overlap_switches', 'markers']) {
    for (const item of result[groupKey] ?? []) {
      if (isRecord(item) && typeof item.id === 'string' && item.id) seenIds.add(item.id);
    }
  }

  const boxVideoIdMaps = [];
  for (let idx = 0; idx < boxes.length; idx++) {
    const box = boxes[idx];
    const videoIdMap = new Map();
    const rawBid = String(box.id || `box${idx + 1}`).trim() || `box${idx + 1}`;
    let bid;
    if (seenIds.has(rawBid)) {
      bid = mintDeterministicId('', rawBid, seenIds);
      videoIdMap.set(rawBid, bid);
    } else {
      bid = rawBid;
      seenIds.add(bid);
    }
    box.id = bid;
    boxVideoIdMaps.push(videoIdMap);

    if (box.seed == null || typeof box.seed === 'boolean' || !Number.isInteger(box.seed)) {
      box.seed = crc32Utf8(bid);
    }
    if (isRecord(box.prompt_spec)) {
      const validatedSpec = validatePromptSpec(box.prompt_spec);
      box.prompt_spec = validatedSpec;
      box.prompt = compilePromptSpec(validatedSpec);
    } else if (typeof box.prompt !== 'string') {
      box.prompt = '';
    }

    if (tracksEnabled && primaryVideoTrack !== null) {
      if (!validVideoTracks.has(box.track)) box.track = primaryVideoTrack;
      if (!Number.isInteger(box.start) || box.start < 0) box.start = 0;
    } else {
      delete box.track;
      delete box.start;
    }
  }

  for (let idx = 0; idx < boxes.length; idx++) {
    const box = boxes[idx];
    const bid = box.id;
    const videoIdMap = boxVideoIdMaps[idx];
    if (Array.isArray(box.layers)) {
      const cleanLayers = [];
      for (const rawLyr of box.layers.slice(0, MAX_LAYERS)) {
        if (!isRecord(rawLyr)) continue;
        const lyr = {};
        for (const [k, v] of Object.entries(rawLyr)) {
          if (LAYER_ALLOWED_KEYS.has(k)) lyr[k] = structuredClone(v);
        }
        const rawLid = String(lyr.id || `${bid}_v2`).trim() || `${bid}_v2`;
        let lid;
        if (seenIds.has(rawLid)) {
          lid = mintDeterministicId('', rawLid, seenIds);
          videoIdMap.set(rawLid, lid);
        } else {
          lid = rawLid;
          seenIds.add(lid);
        }
        lyr.id = lid;
        if (lyr.seed == null || typeof lyr.seed === 'boolean' || !Number.isInteger(lyr.seed)) {
          lyr.seed = crc32Utf8(lid);
        }
        if (isRecord(lyr.prompt_spec)) {
          const lspec = validatePromptSpec(lyr.prompt_spec);
          lyr.prompt_spec = lspec;
          lyr.prompt = compilePromptSpec(lspec);
        } else if ('prompt' in lyr && typeof lyr.prompt !== 'string') {
          lyr.prompt = '';
        }
        cleanLayers.push(lyr);
      }
      if (cleanLayers.length) {
        box.layers = cleanLayers;
        if (isRecord(box.switch) && videoIdMap.size > 0) {
          remapSwitchVideoIds(box.switch, videoIdMap);
        }
      } else {
        delete box.layers;
        delete box.switch;
      }
    } else {
      delete box.layers;
      delete box.switch;
    }

    if (Array.isArray(box.patches)) {
      const cleanPatches = [];
      for (const p of box.patches) {
        if (!isRecord(p)) continue;
        delete p.active_take;
        let pid = String(p.id || `p_${bid}`).trim() || `p_${bid}`;
        if (seenIds.has(pid)) pid = mintDeterministicId('', pid, seenIds);
        else seenIds.add(pid);
        p.id = pid;
        cleanPatches.push(p);
      }
      if (cleanPatches.length) box.patches = cleanPatches;
      else delete box.patches;
    }
  }

  const resolveTrackOverlapsInPlace = () => {
    if (!tracksEnabled) return;
    const mList = computeBoxMetrics(result);
    for (const tid of videoTracks) {
      const tIndices = [];
      for (let i = 0; i < boxes.length; i++) if (boxes[i].track === tid) tIndices.push(i);
      tIndices.sort((a, b) => ((boxes[a].start || 0) - (boxes[b].start || 0)) || (a - b));
      let cursor = 0;
      for (const i of tIndices) {
        let st = Number.isInteger(boxes[i].start) ? boxes[i].start : 0;
        if (st < cursor) {
          boxes[i].start = cursor;
          st = cursor;
        }
        cursor = st + mList[i].visible;
      }
    }
  };

  resolveTrackOverlapsInPlace();

  let metrics = computeBoxMetrics(result);
  for (let idx = 0; idx < boxes.length; idx++) {
    const box = boxes[idx];
    const m = metrics[idx];
    const prevIdx = m.prev_index;
    if (!box.cut) {
      if (prevIdx === null) {
        if (tracksEnabled) {
          forceBoxCut(box, maxFramesLimit);
        } else if (box.exact !== true && box.imported !== true && !isRecord(box.freeze)) {
          box.frames = playedFramesValue(Math.max(MIN_FRESH_FRAMES, Math.trunc(Number(box.frames) || 192)), false, true);
        }
      } else if (!canContinueFrom(boxes[prevIdx], metrics[prevIdx], box, contextFrames, maxFramesLimit)) {
        forceBoxCut(box, maxFramesLimit);
      } else if (box.exact !== true && box.imported !== true && !isRecord(box.freeze)) {
        box.frames = playedFramesValue(Math.max(GRID, Math.trunc(Number(box.frames) || 153)), false, false);
      }
    } else if (box.exact !== true && box.imported !== true && !isRecord(box.freeze)) {
      box.frames = playedFramesValue(Math.max(MIN_FRESH_FRAMES, Math.trunc(Number(box.frames) || 192)), false, true);
    }
    if (!box.cut && box.new_scene) delete box.new_scene;
  }

  resolveTrackOverlapsInPlace();
  metrics = computeBoxMetrics(result);

  const boxIndexById = new Map(boxes.map((b, i) => [b.id, i]));
  const platesById = new Map(
    (result.plates ?? [])
      .filter((p) => isRecord(p) && typeof p.id === 'string' && p.image)
      .map((p) => [p.id, p]),
  );
  let lastIdx = boxes.length - 1;
  if (tracksEnabled && boxes.length > 0) {
    const maxEnd = metrics.reduce((mx, m) => Math.max(mx, m.end), 0);
    const atEnd = [];
    for (let i = 0; i < metrics.length; i++) if (metrics[i].end === maxEnd) atEnd.push(i);
    if (atEnd.length) lastIdx = atEnd[atEnd.length - 1];
  }

  for (let idx = 0; idx < boxes.length; idx++) {
    const box = boxes[idx];
    const m = metrics[idx];
    const baseF = Math.max(1, m.rendered);
    if (Number.isInteger(box.trim_in) && (box.trim_in <= 0 || box.trim_in >= baseF)) {
      delete box.trim_in;
    }
    const tIn = box.trim_in ?? 0;
    if (Number.isInteger(box.trim_out) && (box.trim_out <= tIn || box.trim_out >= baseF)) {
      delete box.trim_out;
    }

    if (Array.isArray(box.patches)) {
      const keptP = box.patches.filter(
        (p) => Number.isInteger(p.in_frame) && Number.isInteger(p.out_frame)
          && p.in_frame >= 0 && p.in_frame < p.out_frame && p.out_frame <= baseF,
      );
      if (keptP.length) box.patches = keptP;
      else delete box.patches;
    }

    if (Array.isArray(box.memories)) {
      box.memories = sanitizeMemoriesList(box.memories, {
        ownerIdx: idx,
        ownerStart: m.start,
        tracksEnabled,
        boxIndexById,
        metrics,
      });
    }

    sanitizeBoxLayersAndSwitch(box, {
      baseF,
      idx,
      startF: m.start,
      tracksEnabled,
      boxIndexById,
      metrics,
    });

    if (Array.isArray(box.plate_changes)) {
      const maxLocal = Math.max(0, baseF - (m.fresh ? 1 : 0));
      const validPc = [];
      const seenPc = new Set();
      for (const ch of box.plate_changes) {
        if (!isRecord(ch) || !Number.isInteger(ch.frame) || ch.frame < 0 || ch.frame > maxLocal) continue;
        const slot = String(ch.slot || '').trim();
        const rev = String(ch.revision || '');
        const key = `${slot}\0${ch.frame}`;
        if (!slot || seenPc.has(key)) continue;
        if (rev && (!platesById.has(rev) || platesById.get(rev).slot !== slot)) continue;
        seenPc.add(key);
        validPc.push(ch);
      }
      if (validPc.length) box.plate_changes = validPc;
      else delete box.plate_changes;
    }

    if (box.loop_to_start === true) {
      const hasLayers = Array.isArray(box.layers) && box.layers.length > 0;
      if (idx !== lastIdx || box.imported === true || isRecord(box.freeze) || hasLayers) {
        delete box.loop_to_start;
      }
    } else if ('loop_to_start' in box) {
      delete box.loop_to_start;
    }
  }

  const heldVoiceSlots = new Set(
    (result.voice_clips ?? [])
      .filter((v) => isRecord(v) && typeof v.slot === 'string')
      .map((v) => v.slot),
  );
  const validEntityIds = new Set();
  if (isRecord(result.bible)) {
    const bible = result.bible;
    const rawEnts = Array.isArray(bible.entities) ? bible.entities : [];
    const cleanEnts = [];
    const usedVoiceSlots = new Set();
    let maxEntNum = 0;
    for (const ent of rawEnts) {
      if (!isRecord(ent)) continue;
      const eid = String(ent.id || '').trim();
      const mId = ENTITY_ID_RE.exec(eid);
      if (!mId || validEntityIds.has(eid)) continue;
      const num = Number(mId[1]);
      maxEntNum = Math.max(maxEntNum, num);
      const kind = ['character', 'place', 'prop'].includes(ent.kind) ? ent.kind : 'character';
      const name = String(ent.name || '').trim() || `Entity ${num}`;
      const pics = Array.isArray(ent.pictures)
        ? ent.pictures.filter((p) => typeof p === 'string' && PICTURE_SLOT_RE.test(p))
        : [];
      const desc = String(ent.description || '');

      const seenFrom = new Set();
      const cleanLooks = [];
      for (const lk of Array.isArray(ent.looks) ? ent.looks : []) {
        if (!isRecord(lk) || typeof lk.from !== 'string' || !lk.from) continue;
        if (seenFrom.has(lk.from) || !boxIndexById.has(lk.from)) continue;
        seenFrom.add(lk.from);
        const lkCopy = {from: lk.from, description: String(lk.description || '')};
        if (Array.isArray(lk.pictures)) {
          lkCopy.pictures = lk.pictures.filter((p) => typeof p === 'string' && PICTURE_SLOT_RE.test(p));
        }
        cleanLooks.push(lkCopy);
      }

      const cleanPins = [];
      for (const pin of Array.isArray(ent.pins) ? ent.pins : []) {
        if (!isRecord(pin) || typeof pin.box !== 'string' || !boxIndexById.has(pin.box)) continue;
        if (!Number.isInteger(pin.frame) || pin.frame < 0) continue;
        const srcPlayed = metrics[boxIndexById.get(pin.box)].rendered;
        if (srcPlayed > 0 && pin.frame < srcPlayed) {
          cleanPins.push({box: pin.box, frame: pin.frame});
        }
      }

      const entOut = structuredClone(ent);
      entOut.id = eid;
      entOut.kind = kind;
      entOut.name = name;
      entOut.pictures = pics;
      entOut.description = desc;
      entOut.looks = cleanLooks;
      if (cleanPins.length || 'pins' in entOut) entOut.pins = cleanPins;
      if ('voice' in entOut && typeof entOut.voice !== 'string') delete entOut.voice;
      if (entOut.voice_clip !== undefined) {
        const vc = entOut.voice_clip;
        if (kind !== 'character' || !VOICE_SLOT_RE.test(String(vc)) || usedVoiceSlots.has(vc) || !heldVoiceSlots.has(vc)) {
          delete entOut.voice_clip;
        } else {
          usedVoiceSlots.add(vc);
        }
      }

      validEntityIds.add(eid);
      cleanEnts.push(entOut);
    }
    bible.entities = cleanEnts;
    const prevNext = Number.isInteger(bible.next) && bible.next >= 1 ? bible.next : 1;
    bible.next = Math.max(prevNext, maxEntNum + 1);
    if ('style' in bible && !(isRecord(bible.style) && typeof bible.style.look === 'string')) {
      delete bible.style;
    }
  }

  for (const box of boxes) {
    if (isRecord(box.schedule)) {
      const ents = (box.schedule.entities ?? []).filter(
        (eid) => typeof eid === 'string' && ENTITY_ID_RE.test(eid) && (!validEntityIds.size || validEntityIds.has(eid)),
      );
      let place = box.schedule.place;
      if (!(typeof place === 'string' && ENTITY_ID_RE.test(place) && (!validEntityIds.size || validEntityIds.has(place)))) {
        place = null;
      }
      box.schedule = {entities: ents, place};
    } else if ('schedule' in box && box.schedule !== null) {
      delete box.schedule;
    }

    if (isRecord(box.cast)) {
      const nextCast = {};
      for (const [k, v] of Object.entries(box.cast)) {
        if (typeof k === 'string' && typeof v === 'string' && (!validEntityIds.size || validEntityIds.has(v))) {
          nextCast[k] = v;
        }
      }
      box.cast = nextCast;
    } else if ('cast' in box && box.cast !== null) {
      delete box.cast;
    }
  }

  metrics = computeBoxMetrics(result);
  if ('bridges' in result) {
    const keptBr = keptBridgesForMetrics(result, boxes, metrics);
    if (keptBr.length) result.bridges = keptBr;
    else delete result.bridges;
  }

  if (Array.isArray(result.audio_clips)) {
    const knownBoxIds = new Set(boxIndexById.keys());
    for (const clip of result.audio_clips) {
      if (isRecord(clip) && isRecord(clip.box_windows) && isRecord(clip.box_windows.by_box)) {
        clip.box_windows.by_box = Object.fromEntries(
          Object.entries(clip.box_windows.by_box).filter(([bid, win]) => knownBoxIds.has(bid) && isRecord(win)),
        );
      }
    }
  }

  if (result.render_box != null) {
    if (!Number.isInteger(result.render_box) || result.render_box < 1 || result.render_box > boxes.length) {
      delete result.render_box;
    }
  }
  if (result.render_bridge != null) {
    const validBefores = new Set((result.bridges ?? []).filter(isRecord).map((b) => b.before));
    if (!validBefores.has(result.render_bridge)) delete result.render_bridge;
  }
  if (result.render_layer != null) {
    const validLids = new Set(
      boxes.flatMap((b) => (b.layers ?? []).filter((l) => isRecord(l) && typeof l.id === 'string').map((l) => l.id)),
    );
    if (!validLids.has(result.render_layer)) delete result.render_layer;
  }

  const req = recomputeRequires(result, boxes, metrics);
  if (req.length) result.requires = req;
  else delete result.requires;
}

function validateTimelineModelGate(result, contextFrames = DEFAULT_CONTEXT_FRAMES) {
  if (!isRecord(result) || result.version !== 1 || !Array.isArray(result.boxes)) {
    throw new Error('H3 Timeline: invalid restored timeline structure.');
  }
  const unknown = unknownFeatures(result);
  if (unknown.length) {
    throw new Error(`H3 Timeline: unsupported required features (${unknown.join(', ')}).`);
  }
  const parsed = parseState(stringifyJSON(result));
  normalize(structuredClone(parsed), contextFrames);
  const roundTripped = parseJSON(serialize(parsed));
  if (!isRecord(roundTripped) || !Array.isArray(roundTripped.boxes)) {
    throw new Error('H3 Timeline: restored timeline failed model serialization.');
  }
}

export function applySelectiveRestore(
  currentTimeline,
  snapshotTimeline,
  selection,
  {contextFrames = DEFAULT_CONTEXT_FRAMES} = {},
) {
  const curTl = coerceTimelineDict(currentTimeline);
  const snapTl = coerceTimelineDict(snapshotTimeline);
  const sel = normalizeSelection(selection);

  const result = structuredClone(curTl);
  const curBoxes = (Array.isArray(result.boxes) ? result.boxes : []).map((b) => (isRecord(b) ? b : {}));
  const snapBoxes = (Array.isArray(snapTl.boxes) ? snapTl.boxes : []).map((b) => (isRecord(b) ? b : {}));
  result.boxes = curBoxes;

  const {curToSnap, snapToCur} = matchBoxes(curBoxes, snapBoxes);

  const clipLookup = new Map();
  for (const [ci, si] of curToSnap.entries()) {
    const cid = String(curBoxes[ci].id || `box${ci + 1}`);
    const sid = String(snapBoxes[si].id || `box${si + 1}`);
    clipLookup.set(cid, [ci, si]);
    if (!clipLookup.has(sid)) clipLookup.set(sid, [ci, si]);
  }
  for (let si = 0; si < snapBoxes.length; si++) {
    if (!snapToCur.has(si)) {
      const sid = String(snapBoxes[si].id || `box${si + 1}`);
      if (!clipLookup.has(sid)) clipLookup.set(sid, [null, si]);
    }
  }

  // 1. Apply restorations on matched clips in-place
  for (const [reqId, mode] of sel.clipModes.entries()) {
    const pair = clipLookup.get(reqId);
    if (!pair || pair[0] === null || pair[1] === null) continue;
    const [ci, si] = pair;
    const cBox = curBoxes[ci];
    const sBox = structuredClone(snapBoxes[si]);
    const keepId = cBox.id || sBox.id || `box${ci + 1}`;
    const keepTrack = cBox.track;
    const keepStart = cBox.start;

    if (mode === 'prompt_only') {
      for (const key of PROMPT_ONLY_KEYS) {
        if (key in sBox) cBox[key] = structuredClone(sBox[key]);
        else delete cBox[key];
      }
      if (!isRecord(cBox.prompt_spec) && typeof cBox.prompt !== 'string') cBox.prompt = '';
    } else if (mode === 'settings_only') {
      for (const key of SETTINGS_ONLY_KEYS) {
        if (key in sBox) cBox[key] = structuredClone(sBox[key]);
        else delete cBox[key];
      }
    } else {
      const origSId = String(sBox.id || '').trim();
      sBox.id = keepId;
      if (origSId && origSId !== keepId && isRecord(sBox.switch)) {
        remapSwitchVideoIds(sBox.switch, new Map([[origSId, keepId]]));
      }
      if ('tracks' in result && keepTrack !== undefined) {
        sBox.track = keepTrack;
        if (Number.isInteger(keepStart)) sBox.start = keepStart;
      }
      curBoxes[ci] = sBox;
    }
  }

  // 2. Re-insert selected `removed` clips at their original snapshot neighbor position
  const removedSet = new Set();
  for (const reqId of sel.clipModes.keys()) {
    const pair = clipLookup.get(reqId);
    if (pair && pair[0] === null && pair[1] !== null) removedSet.add(pair[1]);
  }
  const removedToInsert = [...removedSet].sort((a, b) => a - b);

  const maxFramesLimit = Number.isInteger(result.max_frames) ? result.max_frames : 362;
  const tracksEnabled = Array.isArray(result.tracks);
  const snapToObj = new Map();
  for (const [ci, si] of curToSnap.entries()) snapToObj.set(si, curBoxes[ci]);

  const usedIds = collectAllUsedIds(result);
  for (const si of removedToInsert) {
    const newBox = structuredClone(snapBoxes[si]);
    const origId = String(newBox.id || `box${si + 1}`).trim() || `box${si + 1}`;
    if (usedIds.has(origId)) {
      const mintedId = mintDeterministicId('', origId, usedIds);
      newBox.id = mintedId;
      if (isRecord(newBox.switch)) {
        remapSwitchVideoIds(newBox.switch, new Map([[origId, mintedId]]));
      }
    } else {
      usedIds.add(origId);
      newBox.id = origId;
    }

    let insertAt = null;
    let prevPresentSi = null;
    for (let prevSi = si - 1; prevSi >= 0; prevSi--) {
      if (snapToObj.has(prevSi)) {
        insertAt = curBoxes.indexOf(snapToObj.get(prevSi)) + 1;
        prevPresentSi = prevSi;
        break;
      }
    }
    if (insertAt === null) {
      for (let nextSi = si + 1; nextSi < snapBoxes.length; nextSi++) {
        if (snapToObj.has(nextSi)) {
          insertAt = curBoxes.indexOf(snapToObj.get(nextSi));
          break;
        }
      }
    }
    if (insertAt === null) insertAt = curBoxes.length;

    if (!newBox.cut && (insertAt === 0 || prevPresentSi !== si - 1)) {
      forceBoxCut(newBox, maxFramesLimit);
    }

    if (tracksEnabled) {
      if (insertAt > 0 && typeof curBoxes[insertAt - 1].track === 'string') {
        const prevB = curBoxes[insertAt - 1];
        newBox.track = prevB.track;
        const tmpMetrics = computeBoxMetrics(result);
        newBox.start = tmpMetrics[insertAt - 1].end;
      } else if (insertAt < curBoxes.length && typeof curBoxes[insertAt].track === 'string') {
        newBox.track = curBoxes[insertAt].track;
        newBox.start = Number.isInteger(curBoxes[insertAt].start) ? curBoxes[insertAt].start : 0;
      }
    }

    curBoxes.splice(insertAt, 0, newBox);
    snapToObj.set(si, newBox);

    const afterIdx = insertAt + 1;
    if (afterIdx < curBoxes.length) {
      const afterBox = curBoxes[afterIdx];
      if (!afterBox.cut) {
        const originallyContinuedSi = snapToObj.get(si + 1) === afterBox;
        if (!originallyContinuedSi) forceBoxCut(afterBox, maxFramesLimit);
      }
    }
  }

  // 3. Apply selected Story brief / shared_prompt restorations
  if (sel.storyAll || sel.storyFields.size > 0) {
    const wantAll = sel.storyAll;
    const fields = sel.storyFields;
    if ((wantAll || fields.has('shared_prompt')) && 'prompt' in snapTl) {
      result.prompt = String(snapTl.prompt || '');
    }
    const snapStory = isRecord(snapTl.story) ? snapTl.story : null;
    if (snapStory !== null) {
      if (wantAll && fields.size === 0) {
        result.story = structuredClone(snapStory);
      } else {
        const curStory = isRecord(result.story) ? structuredClone(result.story) : defaultStoryMeta();
        const targetKeys = wantAll ? Object.keys(snapStory) : [...fields].filter((k) => k !== 'shared_prompt');
        for (const k of targetKeys) {
          if (k in snapStory) curStory[k] = structuredClone(snapStory[k]);
        }
        result.story = curStory;
      }
    } else if (wantAll && 'story' in result) {
      delete result.story;
    }
  }

  // 4. Apply selected Cast (`bible.entities` & `bible.style`) restorations
  if (sel.castAll || sel.castIds.size > 0 || sel.castStyle) {
    const snapBible = isRecord(snapTl.bible) ? snapTl.bible : null;
    if (snapBible !== null) {
      const curBible = isRecord(result.bible) ? structuredClone(result.bible) : {entities: [], next: 1};
      const curEnts = Array.isArray(curBible.entities) ? curBible.entities.filter(isRecord) : [];
      const snapEnts = Array.isArray(snapBible.entities) ? snapBible.entities.filter(isRecord) : [];
      const {matchMode: castMode, snapToCur: castSnapToCur} = matchCastEntities(curEnts, snapEnts);

      if (sel.castAll && sel.castIds.size === 0 && castMode === 'id') {
        result.bible = structuredClone(snapBible);
      } else {
        const usedEids = new Set(curEnts.map((e) => String(e.id || '')).filter(Boolean));
        for (let si = 0; si < snapEnts.length; si++) {
          const sEnt = snapEnts[si];
          const sEid = String(sEnt.id || '').trim();
          const matchedCi = castSnapToCur.has(si) ? castSnapToCur.get(si) : null;
          const cEid = matchedCi !== null ? String(curEnts[matchedCi].id || '').trim() : '';
          if (!(sel.castAll || sel.castIds.has(sEid) || (cEid && sel.castIds.has(cEid)))) continue;
          const cloneEnt = structuredClone(sEnt);
          if (matchedCi !== null) {
            let keepEid = ENTITY_ID_RE.test(cEid) ? cEid : sEid;
            if (!ENTITY_ID_RE.test(keepEid)) {
              let nNum = 1;
              while (usedEids.has(`e${nNum}`)) nNum += 1;
              keepEid = `e${nNum}`;
            }
            usedEids.add(keepEid);
            cloneEnt.id = keepEid;
            curEnts[matchedCi] = cloneEnt;
          } else {
            let targetEid = sEid;
            if (!ENTITY_ID_RE.test(targetEid) || usedEids.has(targetEid)) {
              let nNum = 1;
              while (usedEids.has(`e${nNum}`)) nNum += 1;
              targetEid = `e${nNum}`;
            }
            usedEids.add(targetEid);
            cloneEnt.id = targetEid;
            curEnts.push(cloneEnt);
          }
        }
        curBible.entities = curEnts;
        if (sel.castStyle) {
          if (isRecord(snapBible.style)) curBible.style = structuredClone(snapBible.style);
          else delete curBible.style;
        }
        result.bible = curBible;
      }
    }
  }

  // 5. Apply selected Bridge restorations
  if (sel.bridgesAll || sel.bridgeBefores.size > 0) {
    const snapBridges = Array.isArray(snapTl.bridges)
      ? snapTl.bridges.filter((b) => isRecord(b) && typeof b.before === 'string')
      : [];
    if (sel.bridgesAll && sel.bridgeBefores.size === 0) {
      result.bridges = structuredClone(snapBridges);
    } else {
      const curBridges = Array.isArray(result.bridges)
        ? result.bridges.filter((b) => isRecord(b) && typeof b.before === 'string')
        : [];
      const byBefore = new Map(curBridges.map((b) => [b.before, b]));
      const snapByBefore = new Map(snapBridges.map((b) => [b.before, b]));
      for (const targetBefore of sel.bridgeBefores) {
        if (snapByBefore.has(targetBefore)) {
          byBefore.set(targetBefore, structuredClone(snapByBefore.get(targetBefore)));
        }
      }
      const boxOrder = new Map(curBoxes.map((b, idx) => [b.id, idx]));
      result.bridges = [...byBefore.values()].sort(
        (a, b) => (boxOrder.get(a.before) ?? 1e9) - (boxOrder.get(b.before) ?? 1e9),
      );
    }
  }

  // 6. Copy referenced assets, sanitize invariants, and validate through h3c_timeline_model.mjs
  copyReferencedStudioAssets(result, snapTl);
  sanitizeTimelineInvariants(result, {contextFrames});
  validateTimelineModelGate(result, contextFrames);
  return result;
}

// ---------------------------------------------------------------------------
// Checkpoint & Snapshot Visual Diff + Selective Cherry-Pick Restore <dialog>
// ---------------------------------------------------------------------------

const MODAL_CSS = `
.h3ccd-dialog {
  width: min(920px, calc(100vw - 28px));
  max-width: min(920px, calc(100vw - 28px));
  max-height: calc(100vh - 28px);
  padding: 0;
  border: 1px solid var(--h3c-border-strong);
  border-radius: var(--h3c-dialog-radius);
  background: var(--h3c-surface);
  color: var(--h3c-text);
  font: 13px/1.45 system-ui, -apple-system, sans-serif;
  box-shadow: var(--h3c-dialog-shadow);
  overflow: hidden;
}
.h3ccd-dialog[open] {
  display: flex;
  flex-direction: column;
}
.h3ccd-dialog::backdrop {
  background: var(--h3c-backdrop);
  backdrop-filter: var(--h3c-backdrop-blur);
}
.h3ccd-dialog * {
  box-sizing: border-box;
}
.h3ccd-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 18px 12px;
  border-bottom: 1px solid var(--h3c-border);
  background: var(--h3c-surface-low);
}
.h3ccd-title-wrap {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.h3ccd-title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.h3ccd-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--h3c-text-strong);
}
.h3ccd-kind-badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 7px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.02em;
  border: 1px solid transparent;
}
.h3ccd-kind-badge--manual {
  background: var(--h3c-surface-elevated);
  color: var(--h3c-text);
  border-color: var(--h3c-border);
}
.h3ccd-kind-badge--auto {
  background: var(--h3c-success-surface);
  color: var(--h3c-success-text);
  border-color: var(--h3c-success-border);
}
.h3ccd-kind-badge--safety {
  background: var(--h3c-warning-surface);
  color: var(--h3c-warning-text);
  border-color: var(--h3c-warning-border);
}
.h3ccd-subtitle {
  margin: 0;
  font-size: 12px;
  color: var(--h3c-text-muted);
}
.h3ccd-summary-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 10px 18px;
  border-bottom: 1px solid var(--h3c-border);
  background: var(--h3c-bg);
}
.h3ccd-stat {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 9px;
  border-radius: 5px;
  border: 1px solid var(--h3c-border);
  background: var(--h3c-surface-elevated);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--h3c-text);
}
.h3ccd-stat.is-added { border-color: var(--h3c-success-border); background: var(--h3c-success-surface); color: var(--h3c-success-text); }
.h3ccd-stat.is-removed { border-color: var(--h3c-danger-surface-border); background: var(--h3c-danger-surface); color: var(--h3c-danger-text); }
.h3ccd-stat.is-modified { border-color: var(--h3c-warning-border); background: var(--h3c-warning-surface); color: var(--h3c-warning-text); }
.h3ccd-stat.is-reordered { border-color: var(--h3c-purple-border); background: var(--h3c-purple-surface); color: var(--h3c-purple-text); }
.h3ccd-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding: 9px 18px;
  border-bottom: 1px solid var(--h3c-border);
  background: var(--h3c-surface-low);
}
.h3ccd-filters {
  display: inline-flex;
  flex-wrap: wrap;
  gap: var(--h3c-target-gap, 4px);
}
.h3ccd-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 28px;
  padding: 3px 10px;
  border: 1px solid var(--h3b-line);
  border-radius: var(--h3c-control-radius);
  background: var(--h3b-bg);
  color: var(--h3b-text);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}
.h3ccd-pill:hover:not(:disabled) {
  background: var(--h3b-hover);
  border-color: var(--h3b-hover-line);
}
.h3ccd-pill[aria-pressed="true"] {
  background: var(--h3b-pressed);
  border-color: var(--h3c-state-active-border);
  color: var(--h3c-accent-text);
}
.h3ccd-pill:focus-visible, .h3ccd-btn:focus-visible, .h3ccd-scope-select:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset);
}
.h3ccd-bulk-tools {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.h3ccd-toggle {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: var(--h3c-text-muted);
  cursor: pointer;
}
.h3ccd-body {
  flex: 1 1 auto;
  overflow-y: auto;
  padding: 14px 18px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 180px;
}
.h3ccd-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.h3ccd-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  font-weight: 600;
  color: var(--h3c-text-muted);
}
.h3ccd-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border: 1px solid var(--h3c-border);
  border-radius: 7px;
  background: var(--h3c-surface-card);
}
.h3ccd-card.is-removed { border-left: 3px solid var(--h3c-status-danger); }
.h3ccd-card.is-modified { border-left: 3px solid var(--h3c-status-warn); }
.h3ccd-card.is-added { border-left: 3px solid var(--h3c-status-ok); }
.h3ccd-card.is-reordered { border-left: 3px solid var(--h3c-purple-border); }
.h3ccd-card-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.h3ccd-check-label {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-weight: 600;
  color: var(--h3c-text-strong);
  cursor: pointer;
}
.h3ccd-badge {
  display: inline-flex;
  align-items: center;
  padding: 1px 7px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 600;
  border: 1px solid var(--h3c-border-strong);
  background: var(--h3c-surface-elevated);
  color: var(--h3c-text);
}
.h3ccd-badge.is-added { border-color: var(--h3c-success-border); background: var(--h3c-success-surface); color: var(--h3c-success-text); }
.h3ccd-badge.is-removed { border-color: var(--h3c-danger-surface-border); background: var(--h3c-danger-surface); color: var(--h3c-danger-text); }
.h3ccd-badge.is-modified { border-color: var(--h3c-warning-border); background: var(--h3c-warning-surface); color: var(--h3c-warning-text); }
.h3ccd-badge.is-reordered { border-color: var(--h3c-purple-border); background: var(--h3c-purple-surface); color: var(--h3c-purple-text); }
.h3ccd-scope-select {
  margin-left: auto;
  min-height: 28px;
  padding: 2px 8px;
  border: 1px solid var(--h3c-border-control);
  border-radius: 5px;
  background: var(--h3c-surface-recessed);
  color: var(--h3c-text);
  font-size: 12px;
  color-scheme: dark;
}
.h3ccd-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}
.h3ccd-chip {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--h3c-surface-elevated);
  color: var(--h3c-text-muted);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}
.h3ccd-diff-pair {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: 8px;
  font-size: 12px;
}
.h3ccd-diff-box {
  padding: 7px 9px;
  border-radius: 5px;
  border: 1px solid var(--h3c-border);
  background: var(--h3c-surface-recessed);
  color: var(--h3c-text);
  overflow-wrap: anywhere;
}
.h3ccd-diff-box.is-snapshot {
  border-color: var(--h3b-pressed-line);
  background: var(--h3c-accent-surface);
}
.h3ccd-diff-caption {
  display: block;
  font-size: 11px;
  font-weight: 600;
  color: var(--h3c-text-muted);
  margin-bottom: 2px;
  text-transform: uppercase;
  letter-spacing: 0.03em;
}
.h3ccd-empty {
  margin: 12px 0;
  padding: 18px;
  text-align: center;
  border: 1px dashed var(--h3c-border-strong);
  border-radius: 7px;
  color: var(--h3c-text-muted);
}
.h3ccd-error {
  margin: 0;
  padding: 8px 12px;
  border-radius: var(--h3c-control-radius);
  border: 1px solid var(--h3c-danger-surface-border);
  background: var(--h3c-danger-surface);
  color: var(--h3c-danger-text);
  font-size: 12px;
}
.h3ccd-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding: 12px 18px;
  border-top: 1px solid var(--h3c-border);
  background: var(--h3c-surface-low);
}
.h3ccd-selection-note {
  font-size: 12px;
  color: var(--h3c-text-muted);
  font-variant-numeric: tabular-nums;
}
.h3ccd-actions {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.h3ccd-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 30px;
  padding: 4px 12px;
  border: 1px solid var(--h3b-line);
  border-radius: var(--h3c-control-radius);
  background: var(--h3b-bg);
  color: var(--h3b-text);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}
.h3ccd-btn:hover:not(:disabled) {
  background: var(--h3b-hover);
  border-color: var(--h3b-hover-line);
}
.h3ccd-btn:disabled {
  opacity: 0.45;
  cursor: default;
}
.h3ccd-btn-primary {
  background: var(--h3b-accent);
  border-color: var(--h3b-accent-line);
  color: var(--h3c-text-on-accent);
}
.h3ccd-btn-primary:hover:not(:disabled) {
  background: var(--h3b-accent-hover);
  border-color: var(--h3b-accent-hover-line);
}
`;

function ensureModalStyle() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head) return;
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = MODAL_CSS;
  document.head.append(style);
}

function domEl(tag, className = '', text = null) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== null && text !== undefined) node.textContent = String(text);
  return node;
}

function domBtn(text, title, onClick, className = 'h3ccd-btn') {
  const btn = domEl('button', className, text);
  btn.type = 'button';
  if (title) btn.title = title;
  btn.addEventListener('click', (ev) => {
    ev.preventDefault?.();
    onClick(ev);
  });
  return btn;
}

function formatSigned(num, suffix = '') {
  if (!num) return `0${suffix}`;
  return `${num > 0 ? '+' : ''}${num}${suffix}`;
}

function extractCurrentTimelineFromHost(host) {
  if (host?.editor?.state && isRecord(host.editor.state)) {
    try {
      return parseJSON(serialize(host.editor.state));
    } catch {
      return structuredClone(host.editor.state);
    }
  }
  if (typeof host?.widget?.value === 'string' && host.widget.value.trim()) {
    try {
      return parseJSON(host.widget.value);
    } catch {
      return {};
    }
  }
  return {};
}

function extractCurrentActiveTakesFromHost(host) {
  const st = host?.editor?.status;
  if (!isRecord(st)) return null;
  const takes = {};
  let foundAny = false;
  if (Array.isArray(st.boxes)) {
    for (const entry of st.boxes) {
      if (isRecord(entry) && typeof entry.box === 'string' && typeof entry.created === 'string' && entry.created) {
        takes[entry.box] = entry.created;
        foundAny = true;
      }
    }
  }
  return foundAny ? takes : null;
}

export function pickAndCompareSnapshotFile({onLoaded, onError} = {}) {
  const picker = document.createElement('input');
  picker.type = 'file';
  picker.accept = '.h3c,.json,application/json';
  picker.onchange = async () => {
    const file = picker.files?.[0];
    if (!file) return;
    try {
      const rawText = await file.text();
      const extracted = extractTimelinePayload(rawText);
      const fileLabel = file.name ? `${extracted.label} (${file.name})` : extracted.label;
      onLoaded?.({
        label: fileLabel,
        timeline: extracted.timeline,
        activeTakes: extracted.active_takes,
      });
    } catch (err) {
      onError?.(err);
    }
  };
  picker.click();
  return picker;
}

export class CheckpointDiffInspector {
  constructor({
    studio = null,
    host,
    snapshotLabel = 'Checkpoint',
    snapshotTimeline = {},
    snapshotActiveTakes = null,
    snapshotKind = null,
    checkpointId = null,
    mount = null,
  } = {}) {
    ensureModalStyle();
    this.studio = studio;
    this.host = host;
    this.snapshotLabel = String(snapshotLabel || 'Checkpoint');
    this.snapshotTimeline = coerceTimelineDict(snapshotTimeline);
    this.snapshotActiveTakes = isRecord(snapshotActiveTakes) ? structuredClone(snapshotActiveTakes) : null;
    this.checkpointId = typeof checkpointId === 'string' && checkpointId.trim() ? checkpointId.trim() : null;
    const rawKind = typeof snapshotKind === 'string' ? snapshotKind.trim().toLowerCase() : '';
    this.snapshotKind = (rawKind === 'auto' || rawKind === 'pre_destructive' || rawKind === 'manual')
      ? rawKind
      : (this.checkpointId ? 'manual' : null);
    this.mount = mount
      || studio?.root
      || host?.editor?.root?.closest?.('.h3cx-studio')
      || (typeof document !== 'undefined' ? document.body : null);

    this.currentTimeline = extractCurrentTimelineFromHost(host);
    this.currentActiveTakes = extractCurrentActiveTakesFromHost(host);
    this.diff = diffTimelines(this.currentTimeline, this.snapshotTimeline, {
      currentActiveTakes: this.currentActiveTakes,
      snapshotActiveTakes: this.snapshotActiveTakes,
    });

    this.filter = 'all'; // 'all' | 'clips' | 'prompts_joins' | 'cast_story'
    this.showUnchanged = false;
    this.selectedClips = new Map(); // box_id -> 'full' | 'prompt_only' | 'settings_only'
    this.selectedCast = new Set(); // entity_id
    this.selectCastStyle = false;
    this.selectedStory = new Set(); // field name
    this.selectedBridges = new Set(); // before box_id
    this.busy = false;
    this.isOpen = false;
    this._windowListenerAttached = false;

    this._onWindowKeydown = (event) => {
      if (!this.isOpen) return;
      if (event.key === 'Tab') return;
      event.stopImmediatePropagation?.();
      event.stopPropagation?.();
      if (event.key === 'Escape') {
        event.preventDefault?.();
        if (!this.busy) this.close();
        return;
      }
      const insideDialog = Boolean(event.target && this.dialog?.contains?.(event.target));
      if (!insideDialog && BACKGROUND_BLOCK_KEYS.has(event.key)) {
        event.preventDefault?.();
      }
    };

    this._buildDom();
  }

  _buildDom() {
    const dialog = this.dialog = domEl('dialog', 'h3c-dialog h3ccd-dialog');
    dialog.setAttribute('data-h3c-surface', '');
    dialog.setAttribute('aria-modal', 'true');
    dialog.setAttribute('aria-label', `Compare with ${this.snapshotLabel}`);
    this._focusManager = createModalFocusManager({
      container: () => this.dialog,
      initialFocus: () => this.headerCloseBtn,
      fallbackFocus: () => this.studio?.root,
      restoreFocus: true,
    });
    dialog.addEventListener('cancel', (event) => {
      event.preventDefault?.();
      event.stopPropagation?.();
      if (!this.busy) this.close();
    });
    dialog.addEventListener('close', () => {
      this._detachWindowKeys();
      this.isOpen = false;
      this._focusManager?.deactivate?.();
      dialog.remove();
    });

    const header = domEl('div', 'h3ccd-header');
    const titleWrap = domEl('div', 'h3ccd-title-wrap');
    const titleRow = domEl('div', 'h3ccd-title-row');
    this.titleEl = domEl('h2', 'h3ccd-title', `Compare against “${this.snapshotLabel}”`);
    titleRow.append(this.titleEl);
    this.kindBadgeEl = null;
    if (this.snapshotKind) {
      const kindMeta = this.snapshotKind === 'auto'
        ? {label: 'Auto', cls: 'h3ccd-kind-badge--auto', title: 'Automatic timed backup'}
        : (this.snapshotKind === 'pre_destructive'
          ? {label: 'Safety', cls: 'h3ccd-kind-badge--safety', title: 'Pre-destructive safety snapshot'}
          : {label: 'Manual', cls: 'h3ccd-kind-badge--manual', title: 'Manual checkpoint'});
      const badge = domEl('span', `h3ccd-kind-badge ${kindMeta.cls}`, kindMeta.label);
      badge.dataset.checkpointKind = this.snapshotKind;
      badge.title = kindMeta.title;
      this.kindBadgeEl = badge;
      titleRow.append(badge);
    }
    const subText = this.checkpointId
      ? 'Select individual clips, prompts, joins, Cast entities, or Story fields to cherry-pick into your live cut.'
      : 'Comparing against imported snapshot file — cherry-pick individual changes or restore the full snapshot.';
    this.subtitleEl = domEl('p', 'h3ccd-subtitle', subText);
    titleWrap.append(titleRow, this.subtitleEl);
    this.headerCloseBtn = domBtn('Close', 'Close inspector (Escape)', () => this.close());
    header.append(titleWrap, this.headerCloseBtn);

    this.summaryBar = domEl('div', 'h3ccd-summary-bar');
    this._renderSummaryBar();

    const toolbar = domEl('div', 'h3ccd-toolbar');
    this.filtersEl = domEl('div', 'h3ccd-filters');
    this.filterButtons = new Map();
    const filterDefs = [
      ['all', 'All changes'],
      ['clips', 'Clips'],
      ['prompts_joins', 'Prompts & Joins'],
      ['cast_story', 'Cast & Story'],
    ];
    for (const [id, label] of filterDefs) {
      const pill = domBtn(label, `Filter: ${label}`, () => {
        this.filter = id;
        this._renderToolbarState();
        this._renderBody();
      }, 'h3ccd-pill');
      pill.dataset.filter = id;
      this.filterButtons.set(id, pill);
      this.filtersEl.append(pill);
    }

    const bulkTools = domEl('div', 'h3ccd-bulk-tools');
    const unchangedLabel = domEl('label', 'h3ccd-toggle');
    this.unchangedCheck = domEl('input');
    this.unchangedCheck.type = 'checkbox';
    this.unchangedCheck.checked = this.showUnchanged;
    this.unchangedCheck.addEventListener('change', () => {
      this.showUnchanged = Boolean(this.unchangedCheck.checked);
      this._renderBody();
    });
    unchangedLabel.append(this.unchangedCheck, 'Show unchanged');

    this.selectVisibleBtn = domBtn('Select visible', 'Select all cherry-pickable items in this view', () => {
      this._selectAllVisible();
    });
    this.clearSelectionBtn = domBtn('Clear', 'Clear all selected items', () => {
      this.selectedClips.clear();
      this.selectedCast.clear();
      this.selectCastStyle = false;
      this.selectedStory.clear();
      this.selectedBridges.clear();
      this._renderBody();
      this._renderFooterState();
    });
    bulkTools.append(unchangedLabel, this.selectVisibleBtn, this.clearSelectionBtn);
    toolbar.append(this.filtersEl, bulkTools);

    this.errorBanner = domEl('p', 'h3ccd-error');
    this.errorBanner.hidden = true;
    this.errorBanner.setAttribute('role', 'alert');

    this.bodyEl = domEl('div', 'h3ccd-body');

    const footer = domEl('div', 'h3ccd-footer');
    this.selectionNote = domEl('span', 'h3ccd-selection-note');
    const actions = domEl('div', 'h3ccd-actions');
    this.fullRestoreBtn = domBtn(
      'Full Restore (Save Safety Checkpoint)',
      'Auto-save a “Before restore” safety checkpoint and restore this entire snapshot',
      () => this.applyFullRestore(),
    );
    this.applySelectedBtn = domBtn(
      'Apply Selected (Undoable)',
      'Cherry-pick the checked items into your current cut as a single undoable edit (Ctrl+Z)',
      () => this.applySelected(),
      'h3ccd-btn h3ccd-btn-primary',
    );
    actions.append(this.fullRestoreBtn, this.applySelectedBtn);
    footer.append(this.selectionNote, actions);

    dialog.append(header, this.summaryBar, toolbar, this.errorBanner, this.bodyEl, footer);
    this._renderToolbarState();
    this._renderBody();
    this._renderFooterState();
  }

  _attachWindowKeys() {
    if (this._windowListenerAttached) return;
    globalThis.window?.addEventListener?.('keydown', this._onWindowKeydown, true);
    this._windowListenerAttached = true;
  }

  _detachWindowKeys() {
    if (!this._windowListenerAttached) return;
    globalThis.window?.removeEventListener?.('keydown', this._onWindowKeydown, true);
    this._windowListenerAttached = false;
  }

  open() {
    if (this.isOpen) return this;
    const previousFocus = typeof document !== 'undefined' ? document.activeElement : null;
    if (this.mount && !this.dialog.parentNode) this.mount.append(this.dialog);
    this.isOpen = true;
    this._attachWindowKeys();
    if (typeof this.dialog.showModal === 'function') this.dialog.showModal();
    else this.dialog.open = true;
    this._focusManager?.activate({previousFocus, initialFocus: this.headerCloseBtn});
    return this;
  }

  close() {
    this._detachWindowKeys();
    if (!this.isOpen && !this.dialog.open) return;
    this.isOpen = false;
    if (typeof this.dialog.close === 'function' && this.dialog.open) {
      this.dialog.close();
    } else {
      this.dialog.open = false;
      this.dialog.remove();
    }
    this._focusManager?.deactivate({restoreFocus: true});
  }

  selectionCount() {
    return this.selectedClips.size
      + this.selectedCast.size
      + (this.selectCastStyle ? 1 : 0)
      + this.selectedStory.size
      + this.selectedBridges.size;
  }

  buildSelectionPayload() {
    const clips = [...this.selectedClips.entries()].map(([box_id, mode]) => ({box_id, mode}));
    return {
      ...(clips.length ? {clips} : {}),
      ...(this.selectedCast.size ? {cast: [...this.selectedCast]} : {}),
      ...(this.selectCastStyle ? {cast_style: true} : {}),
      ...(this.selectedStory.size ? {story: [...this.selectedStory]} : {}),
      ...(this.selectedBridges.size ? {bridges: [...this.selectedBridges]} : {}),
    };
  }

  _renderSummaryBar() {
    const s = this.diff.summary;
    const clipFramesDelta = (this.diff.clips ?? []).reduce((acc, c) => acc + (Number(c.frames_delta) || 0), 0);
    const clipSecondsDelta = round2(clipFramesDelta / FPS);
    const tracksMode = Boolean(
      (Array.isArray(this.currentTimeline?.tracks) && this.currentTimeline.tracks.length > 0)
      || (Array.isArray(this.snapshotTimeline?.tracks) && this.snapshotTimeline.tracks.length > 0),
    );
    this.summaryBar.replaceChildren();
    const items = [
      [`Clips: ${s.current_clip_count} vs ${s.snapshot_clip_count} (${formatSigned(s.clip_count_delta)})`, ''],
    ];
    if (tracksMode || clipFramesDelta !== s.total_frames_delta) {
      items.push([`Sequence span: ${formatSigned(s.total_frames_delta, 'f')} (${formatSigned(s.total_seconds_delta, 's')})`, '']);
      items.push([`Clip delta: ${formatSigned(clipFramesDelta, 'f')} (${formatSigned(clipSecondsDelta, 's')})`, '']);
    } else {
      items.push([`Duration: ${formatSigned(s.total_frames_delta, 'f')} (${formatSigned(s.total_seconds_delta, 's')})`, '']);
    }
    if (s.modified_clips) items.push([`${s.modified_clips} modified`, 'is-modified']);
    if (s.removed_clips) items.push([`${s.removed_clips} removed from snapshot`, 'is-removed']);
    if (s.added_clips) items.push([`${s.added_clips} added in current`, 'is-added']);
    if (s.reordered_clips) items.push([`${s.reordered_clips} reordered`, 'is-reordered']);
    if (s.cast_changes) items.push([`${s.cast_changes} Cast`, 'is-modified']);
    if (s.story_changes) items.push([`${s.story_changes} Story`, 'is-modified']);
    if (s.bridge_changes) items.push([`${s.bridge_changes} Bridge`, 'is-modified']);
    if (s.audio_track_changes) items.push([`${s.audio_track_changes} Audio`, 'is-modified']);
    if (s.active_take_changes) items.push([`${s.active_take_changes} Active take`, 'is-modified']);
    if (!s.has_changes) items.push(['Identical to current cut', '']);

    for (const [text, cls] of items) {
      this.summaryBar.append(domEl('span', `h3ccd-stat ${cls}`.trim(), text));
    }
  }

  _renderToolbarState() {
    for (const [id, btn] of this.filterButtons.entries()) {
      btn.setAttribute('aria-pressed', String(this.filter === id));
    }
  }

  _renderFooterState() {
    const count = this.selectionCount();
    this.selectionNote.textContent = count === 0
      ? 'Select changed or removed items above to cherry-pick.'
      : `${count} ${count === 1 ? 'item' : 'items'} selected for cherry-pick`;
    this.applySelectedBtn.disabled = this.busy || count === 0;
    this.fullRestoreBtn.disabled = this.busy;
    this.clearSelectionBtn.disabled = this.busy || count === 0;
  }

  _visibleClipPredicate(clip) {
    if (!this.showUnchanged && clip.status === 'unchanged') return false;
    if (this.filter === 'cast_story') return false;
    if (this.filter === 'prompts_joins') {
      if (clip.status === 'unchanged') return this.showUnchanged;
      return Boolean(
        clip.prompt_changed
        || clip.join_change !== null
        || clip.memory_change !== null
        || clip.dialogue_changed,
      );
    }
    return true;
  }

  _selectAllVisible() {
    if (this.filter !== 'cast_story') {
      for (const clip of this.diff.clips) {
        if (!this._visibleClipPredicate(clip)) continue;
        if (clip.status === 'removed') {
          this.selectedClips.set(clip.box_id, 'full');
        } else if (clip.status === 'modified') {
          const defaultMode = this.filter === 'prompts_joins' && clip.prompt_changed && !clip.join_change
            ? 'prompt_only'
            : 'full';
          if (!this.selectedClips.has(clip.box_id)) this.selectedClips.set(clip.box_id, defaultMode);
        }
      }
    }
    if (this.filter === 'all' || this.filter === 'prompts_joins') {
      for (const br of this.diff.bridges.items) {
        if (br.status === 'modified' || br.status === 'removed') this.selectedBridges.add(br.before);
      }
    }
    if (this.filter === 'all' || this.filter === 'cast_story') {
      for (const ent of this.diff.cast.entities) {
        if (ent.status === 'modified' || ent.status === 'removed') {
          this.selectedCast.add(ent.snapshot_entity_id || ent.entity_id);
        }
      }
      if (this.diff.cast.style_changed) this.selectCastStyle = true;
      for (const f of this.diff.story.fields) {
        if (f.changed) this.selectedStory.add(f.field);
      }
    }
    this._renderBody();
    this._renderFooterState();
  }

  _renderClipCard(clip) {
    const card = domEl('div', `h3ccd-card is-${clip.status}`);
    card.dataset.boxId = clip.box_id;
    card.dataset.status = clip.status;

    const head = domEl('div', 'h3ccd-card-head');
    const canPick = clip.status === 'modified' || clip.status === 'removed';
    const posText = clip.status === 'removed'
      ? `Snapshot clip #${clip.snapshot_index + 1} (${clip.box_id})`
      : clip.snapshot_index !== null && clip.snapshot_index !== clip.current_index
        ? `Clip #${clip.current_index + 1} (was #${clip.snapshot_index + 1} · ${clip.box_id})`
        : `Clip #${(clip.current_index ?? 0) + 1} (${clip.box_id})`;

    if (canPick) {
      const label = domEl('label', 'h3ccd-check-label');
      const cb = domEl('input');
      cb.type = 'checkbox';
      cb.className = 'h3ccd-clip-check';
      cb.dataset.boxId = clip.box_id;
      cb.checked = this.selectedClips.has(clip.box_id);
      cb.addEventListener('change', () => {
        if (cb.checked) this.selectedClips.set(clip.box_id, this.selectedClips.get(clip.box_id) || 'full');
        else this.selectedClips.delete(clip.box_id);
        this._renderFooterState();
      });
      label.append(cb, posText);
      head.append(label);
    } else {
      head.append(domEl('span', 'h3ccd-check-label', posText));
    }

    const statusTitles = {
      added: 'Added in current cut',
      removed: 'Removed since snapshot',
      modified: 'Modified',
      reordered: 'Reordered',
      unchanged: 'Unchanged',
    };
    head.append(domEl('span', `h3ccd-badge is-${clip.status}`, statusTitles[clip.status] || clip.status));

    if (clip.status === 'modified') {
      const scopeSelect = domEl('select', 'h3ccd-scope-select');
      scopeSelect.setAttribute('aria-label', `Restore scope for ${posText}`);
      for (const [val, txt] of [
        ['full', 'Restore: Full clip'],
        ['prompt_only', 'Restore: Prompt only'],
        ['settings_only', 'Restore: Join & settings'],
      ]) {
        const opt = domEl('option', '', txt);
        opt.value = val;
        if ((this.selectedClips.get(clip.box_id) || 'full') === val) opt.selected = true;
        scopeSelect.append(opt);
      }
      scopeSelect.addEventListener('change', () => {
        this.selectedClips.set(clip.box_id, scopeSelect.value);
        const cb = card.querySelector?.('.h3ccd-clip-check');
        if (cb) cb.checked = true;
        this._renderFooterState();
      });
      head.append(scopeSelect);
    }
    card.append(head);

    const chips = domEl('div', 'h3ccd-chips');
    if (clip.status === 'removed') {
      chips.append(domEl('span', 'h3ccd-chip', `Snapshot length: ${clip.snapshot_frames}f · ${clip.snapshot_join}`));
    } else if (clip.status === 'added') {
      chips.append(domEl('span', 'h3ccd-chip', `Current length: ${clip.current_frames}f · ${clip.current_join}`));
    } else {
      if (clip.frames_delta !== 0) {
        chips.append(domEl('span', 'h3ccd-chip', `Frames: ${clip.snapshot_frames}f → ${clip.current_frames}f (${formatSigned(clip.frames_delta, 'f')})`));
      }
      if (clip.trim_delta.changed) {
        const b = clip.trim_delta.before;
        const a = clip.trim_delta.after;
        chips.append(domEl('span', 'h3ccd-chip', `Trim: [${b.trim_in}, ${b.trim_out ?? 'end'}) → [${a.trim_in}, ${a.trim_out ?? 'end'})`));
      }
      if (clip.join_change) {
        chips.append(domEl('span', 'h3ccd-chip', `Join: ${clip.join_change.before} → ${clip.join_change.after}`));
      }
      if (clip.memory_change) {
        const pinsNote = clip.memory_change.pins_changed ? ' (pins updated)' : '';
        chips.append(domEl('span', 'h3ccd-chip', `Memory: ${clip.memory_change.before} → ${clip.memory_change.after}${pinsNote}`));
      }
      if (clip.prompt_diff.changed_spec_fields.length) {
        chips.append(domEl('span', 'h3ccd-chip', `Spec: ${clip.prompt_diff.changed_spec_fields.join(', ')}`));
      }
      if (clip.dialogue_changed) chips.append(domEl('span', 'h3ccd-chip', 'Dialogue changed'));
      if (clip.layers_changed) chips.append(domEl('span', 'h3ccd-chip', 'Video layers changed'));
      if (clip.patches_changed) chips.append(domEl('span', 'h3ccd-chip', 'Patches changed'));
      if (clip.active_take_changed) chips.append(domEl('span', 'h3ccd-chip', 'Active take changed'));
      if (clip.reordered && clip.status === 'modified') chips.append(domEl('span', 'h3ccd-chip', 'Reordered'));
      for (const extra of clip.other_changes) {
        chips.append(domEl('span', 'h3ccd-chip', `${extra} changed`));
      }
    }
    if (chips.childNodes.length > 0) card.append(chips);

    if (clip.prompt_changed || clip.status === 'removed' || clip.status === 'added') {
      const snapBoxObj = Number.isInteger(clip.snapshot_index) ? this.snapshotTimeline?.boxes?.[clip.snapshot_index] : null;
      const curBoxObj = Number.isInteger(clip.current_index) ? this.currentTimeline?.boxes?.[clip.current_index] : null;
      const displaySnippets = (clip.prompt_changed && snapBoxObj && curBoxObj)
        ? diffPromptSnippets(effectivePrompt(snapBoxObj), effectivePrompt(curBoxObj))
        : clip.prompt_diff;
      const pair = domEl('div', 'h3ccd-diff-pair');
      if (clip.status !== 'added') {
        const snapBox = domEl('div', 'h3ccd-diff-box is-snapshot');
        snapBox.append(
          domEl('span', 'h3ccd-diff-caption', 'Snapshot prompt'),
          domEl('span', '', displaySnippets.before_snippet || '(empty prompt)'),
        );
        pair.append(snapBox);
      }
      if (clip.status !== 'removed') {
        const curBox = domEl('div', 'h3ccd-diff-box');
        curBox.append(
          domEl('span', 'h3ccd-diff-caption', 'Current prompt'),
          domEl('span', '', displaySnippets.after_snippet || '(empty prompt)'),
        );
        pair.append(curBox);
      }
      card.append(pair);
    }

    return card;
  }

  _renderCastAndStorySections(container) {
    const showCastStory = this.filter === 'all' || this.filter === 'cast_story';
    if (!showCastStory) return;

    const castEntities = this.diff.cast.entities.filter((e) => this.showUnchanged || e.status !== 'unchanged');
    if (castEntities.length > 0 || this.diff.cast.style_changed) {
      const sec = domEl('div', 'h3ccd-section');
      const head = domEl('div', 'h3ccd-section-head');
      head.append(domEl('span', '', `Cast & Bible (${this.diff.cast.total_changes} change${this.diff.cast.total_changes === 1 ? '' : 's'})`));
      sec.append(head);

      if (this.diff.cast.style_changed) {
        const styleCard = domEl('div', 'h3ccd-card is-modified');
        const row = domEl('div', 'h3ccd-card-head');
        const lbl = domEl('label', 'h3ccd-check-label');
        const cb = domEl('input');
        cb.type = 'checkbox';
        cb.className = 'h3ccd-cast-style-check';
        cb.checked = this.selectCastStyle;
        cb.addEventListener('change', () => {
          this.selectCastStyle = Boolean(cb.checked);
          this._renderFooterState();
        });
        lbl.append(cb, 'Cast Visual Style');
        row.append(lbl, domEl('span', 'h3ccd-badge is-modified', 'Modified'));
        styleCard.append(row);
        const pair = domEl('div', 'h3ccd-diff-pair');
        const sb = domEl('div', 'h3ccd-diff-box is-snapshot');
        sb.append(domEl('span', 'h3ccd-diff-caption', 'Snapshot style'), domEl('span', '', this.diff.cast.before_style || '(empty)'));
        const cbBox = domEl('div', 'h3ccd-diff-box');
        cbBox.append(domEl('span', 'h3ccd-diff-caption', 'Current style'), domEl('span', '', this.diff.cast.after_style || '(empty)'));
        pair.append(sb, cbBox);
        styleCard.append(pair);
        sec.append(styleCard);
      }

      for (const ent of castEntities) {
        const card = domEl('div', `h3ccd-card is-${ent.status}`);
        const row = domEl('div', 'h3ccd-card-head');
        const pickKey = ent.snapshot_entity_id || ent.entity_id;
        const canPick = ent.status === 'modified' || ent.status === 'removed';
        const title = `${ent.name} (${ent.kind} · ${ent.entity_id})`;
        if (canPick) {
          const lbl = domEl('label', 'h3ccd-check-label');
          const cb = domEl('input');
          cb.type = 'checkbox';
          cb.className = 'h3ccd-cast-check';
          cb.dataset.entityId = pickKey;
          cb.checked = this.selectedCast.has(pickKey);
          cb.addEventListener('change', () => {
            if (cb.checked) this.selectedCast.add(pickKey);
            else this.selectedCast.delete(pickKey);
            this._renderFooterState();
          });
          lbl.append(cb, title);
          row.append(lbl);
        } else {
          row.append(domEl('span', 'h3ccd-check-label', title));
        }
        row.append(domEl('span', `h3ccd-badge is-${ent.status}`, ent.status));
        card.append(row);
        if (ent.changed_fields.length) {
          const chips = domEl('div', 'h3ccd-chips');
          chips.append(domEl('span', 'h3ccd-chip', `Changed: ${ent.changed_fields.join(', ')}`));
          card.append(chips);
        }
        if (ent.before_summary || ent.after_summary) {
          const pair = domEl('div', 'h3ccd-diff-pair');
          if (ent.status !== 'added') {
            const sb = domEl('div', 'h3ccd-diff-box is-snapshot');
            sb.append(domEl('span', 'h3ccd-diff-caption', 'Snapshot'), domEl('span', '', ent.before_summary || '(empty)'));
            pair.append(sb);
          }
          if (ent.status !== 'removed') {
            const cbBox = domEl('div', 'h3ccd-diff-box');
            cbBox.append(domEl('span', 'h3ccd-diff-caption', 'Current'), domEl('span', '', ent.after_summary || '(empty)'));
            pair.append(cbBox);
          }
          card.append(pair);
        }
        sec.append(card);
      }
      container.append(sec);
    }

    const storyFields = this.diff.story.fields.filter((f) => this.showUnchanged || f.changed);
    if (storyFields.length > 0) {
      const sec = domEl('div', 'h3ccd-section');
      const head = domEl('div', 'h3ccd-section-head');
      head.append(domEl('span', '', `Story Brief & Shared Prompt (${this.diff.story.total_changes} change${this.diff.story.total_changes === 1 ? '' : 's'})`));
      sec.append(head);

      for (const f of storyFields) {
        const card = domEl('div', `h3ccd-card ${f.changed ? 'is-modified' : ''}`.trim());
        const row = domEl('div', 'h3ccd-card-head');
        if (f.changed) {
          const lbl = domEl('label', 'h3ccd-check-label');
          const cb = domEl('input');
          cb.type = 'checkbox';
          cb.className = 'h3ccd-story-check';
          cb.dataset.field = f.field;
          cb.checked = this.selectedStory.has(f.field);
          cb.addEventListener('change', () => {
            if (cb.checked) this.selectedStory.add(f.field);
            else this.selectedStory.delete(f.field);
            this._renderFooterState();
          });
          lbl.append(cb, f.label);
          row.append(lbl, domEl('span', 'h3ccd-badge is-modified', 'Modified'));
        } else {
          row.append(domEl('span', 'h3ccd-check-label', f.label), domEl('span', 'h3ccd-badge', 'Unchanged'));
        }
        card.append(row);
        const pair = domEl('div', 'h3ccd-diff-pair');
        const sb = domEl('div', 'h3ccd-diff-box is-snapshot');
        sb.append(domEl('span', 'h3ccd-diff-caption', 'Snapshot'), domEl('span', '', f.before || '(empty)'));
        const cbBox = domEl('div', 'h3ccd-diff-box');
        cbBox.append(domEl('span', 'h3ccd-diff-caption', 'Current'), domEl('span', '', f.after || '(empty)'));
        pair.append(sb, cbBox);
        card.append(pair);
        sec.append(card);
      }
      container.append(sec);
    }
  }

  _renderBridgesSection(container) {
    if (this.filter !== 'all' && this.filter !== 'prompts_joins') return;
    const bridges = this.diff.bridges.items.filter((b) => this.showUnchanged || b.status !== 'unchanged');
    if (!bridges.length) return;
    const sec = domEl('div', 'h3ccd-section');
    sec.append(domEl('div', 'h3ccd-section-head', `Join Bridges (${this.diff.bridges.total_changes} change${this.diff.bridges.total_changes === 1 ? '' : 's'})`));
    for (const br of bridges) {
      const card = domEl('div', `h3ccd-card is-${br.status}`);
      const row = domEl('div', 'h3ccd-card-head');
      const canPick = br.status === 'modified' || br.status === 'removed';
      const labelText = `Bridge before ${br.before}`;
      if (canPick) {
        const lbl = domEl('label', 'h3ccd-check-label');
        const cb = domEl('input');
        cb.type = 'checkbox';
        cb.className = 'h3ccd-bridge-check';
        cb.dataset.before = br.before;
        cb.checked = this.selectedBridges.has(br.before);
        cb.addEventListener('change', () => {
          if (cb.checked) this.selectedBridges.add(br.before);
          else this.selectedBridges.delete(br.before);
          this._renderFooterState();
        });
        lbl.append(cb, labelText);
        row.append(lbl);
      } else {
        row.append(domEl('span', 'h3ccd-check-label', labelText));
      }
      row.append(domEl('span', `h3ccd-badge is-${br.status}`, br.status));
      card.append(row);
      if (br.changed_fields.length) {
        const chips = domEl('div', 'h3ccd-chips');
        chips.append(domEl('span', 'h3ccd-chip', `Changed: ${br.changed_fields.join(', ')}`));
        card.append(chips);
      }
      sec.append(card);
    }
    container.append(sec);
  }

  _renderBody() {
    this.bodyEl.replaceChildren();
    const visibleClips = this.diff.clips.filter((c) => this._visibleClipPredicate(c));
    if (visibleClips.length > 0) {
      const clipSec = domEl('div', 'h3ccd-section');
      clipSec.append(domEl('div', 'h3ccd-section-head', `Timeline Clips (${visibleClips.length})`));
      for (const clip of visibleClips) clipSec.append(this._renderClipCard(clip));
      this.bodyEl.append(clipSec);
    }

    this._renderBridgesSection(this.bodyEl);
    this._renderCastAndStorySections(this.bodyEl);

    if (this.bodyEl.childNodes.length === 0) {
      const emptyMsg = this.diff.summary.has_changes
        ? 'No differences match the active filter.'
        : 'No differences — this snapshot matches your current timeline.';
      this.bodyEl.append(domEl('div', 'h3ccd-empty', emptyMsg));
    }
  }

  _showError(msg) {
    if (!msg) {
      this.errorBanner.hidden = true;
      this.errorBanner.textContent = '';
      return;
    }
    this.errorBanner.textContent = String(msg);
    this.errorBanner.hidden = false;
  }

  _commitTimelineToHost(restoredTimeline) {
    const host = this.host;
    if (!host) throw new Error('No active Timeline host.');
    const nextJson = stringifyJSON(restoredTimeline);
    host.editor?.flushTyping?.();
    host.history?.endGroup?.();
    if (typeof host.replaceTimeline === 'function') {
      host.replaceTimeline(nextJson);
    } else if (typeof host.writeTimeline === 'function') {
      const written = host.writeTimeline(nextJson, false, false);
      if (written === false) throw new Error('Timeline is open read-only and cannot be modified.');
      host.editor?.load?.();
      host.saved?.changed?.();
      host.schedule?.(0);
      host.node?.setDirtyCanvas?.(true, true);
    } else if (host.editor) {
      host.editor.state = parseState(nextJson);
      host.editor.load?.();
    }
    host.history?.endGroup?.();
  }

  _notifyStudioUpdated(noteText, {refreshCheckpoints = false} = {}) {
    const st = this.studio;
    if (!st) return Promise.resolve();
    if (st.projectActionNote && noteText) {
      st.projectActionNote.textContent = noteText;
    }
    const cpPromise = refreshCheckpoints && typeof st.refreshCheckpoints === 'function'
      ? Promise.resolve(st.refreshCheckpoints()).catch(() => {})
      : Promise.resolve();
    return cpPromise.then(() => {
      try { st.refreshNativeStory?.({checkpoints: false}); } catch {}
      try { st.refresh?.(); } catch {}
    });
  }

  applySelected() {
    if (this.busy || this.selectionCount() === 0) return false;
    this._showError('');
    let pickedCount = 0;
    try {
      const contextFrames = this.host?.editor?.context?.() ?? DEFAULT_CONTEXT_FRAMES;
      const selection = this.buildSelectionPayload();
      const liveCurrent = extractCurrentTimelineFromHost(this.host);
      const restored = applySelectiveRestore(liveCurrent, this.snapshotTimeline, selection, {contextFrames});
      pickedCount = this.selectionCount();
      this._commitTimelineToHost(restored);
    } catch (err) {
      this._showError(err?.message || String(err));
      return false;
    }
    this._notifyStudioUpdated(
      `Cherry-picked ${pickedCount} ${pickedCount === 1 ? 'change' : 'changes'} from “${this.snapshotLabel}” (Ctrl+Z to undo).`,
    );
    this.close();
    return true;
  }

  async applyFullRestore() {
    if (this.busy) return false;
    this.busy = true;
    this._showError('');
    this._renderFooterState();
    let noteText = '';
    try {
      const host = this.host;
      if (this.checkpointId && host?.projectStore?.restoreCheckpoint) {
        const res = await host.projectStore.restoreCheckpoint(this.checkpointId);
        if (res?.project) host.applyLoadedProject?.(res.project);
        noteText = `Restored “${this.snapshotLabel}” (safety checkpoint saved).`;
      } else {
        // Local .h3c / .json snapshot full restore: save safety checkpoint first if projectStore is bound.
        if (host?.projectStore?.projectId && host?.projectStore?.saveCheckpoint) {
          await host.saved?.flush?.();
          const payload = typeof host.projectPayload === 'function'
            ? host.projectPayload()
            : {timeline: extractCurrentTimelineFromHost(host), sequence: host.sequenceName?.() || 'timeline'};
          await host.projectStore.saveCheckpoint('Before restore', {...payload, kind: 'pre_destructive'});
        }
        const contextFrames = host?.editor?.context?.() ?? DEFAULT_CONTEXT_FRAMES;
        const validated = structuredClone(this.snapshotTimeline);
        sanitizeTimelineInvariants(validated, {contextFrames});
        validateTimelineModelGate(validated, contextFrames);
        this._commitTimelineToHost(validated);
        noteText = `Restored snapshot “${this.snapshotLabel}” (safety checkpoint saved).`;
      }
    } catch (err) {
      this.busy = false;
      this._renderFooterState();
      this._showError(err?.message || String(err));
      return false;
    }
    await this._notifyStudioUpdated(noteText, {refreshCheckpoints: true});
    this.busy = false;
    this.close();
    return true;
  }
}

export function openCheckpointDiffModal(options = {}) {
  const inspector = new CheckpointDiffInspector(options);
  return inspector.open();
}
