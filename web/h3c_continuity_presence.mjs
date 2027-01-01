// Live On-Set Cast & Continuity Presence Pillbar + Same-Scene Teleport Linter.
// Pure continuity diff/lint engine + undo-safe quick-fix mutators + compact UI pillbar.
import { ensureThemeStyle } from './h3c_theme.mjs?v=51de5e61ad5a';
import * as model from './h3c_timeline_model.mjs?v=faec79b5e855';
import * as tracks from './h3c_tracks.mjs?v=aef24d2a5f64';
import { picturesAt, scheduleFor } from './h3c_cast.mjs?v=6ef99eed972c';
import { readPromptFields } from './h3c_prompt_fields.mjs?v=943fd306aba3';
import {
  FEATURE as STRUCTURED_PROMPTS_FEATURE,
  cleanLine,
  compilePromptSpec,
  createEmptyPromptSpec,
  normalizePromptSpec,
} from './h3c_prompt_spec.mjs?v=14ec68931b6a';
import { CONTINUITY_PROMPT_COPY } from './h3c_copy.mjs?v=9c6375399648';

const STYLE_ID = 'h3c-presence-style';
const CSS = `
.h3cp-mount { margin: 0 0 8px; min-width: 0; }
.h3cp-mount[hidden] { display: none !important; }
.h3cp-bar {
  display: flex; flex-direction: column; gap: 6px; padding: 7px 9px;
  border: 1px solid var(--h3c-border); border-radius: 7px; background: var(--h3c-surface-low);
  font: 11.5px/1.35 system-ui, -apple-system, sans-serif; color: var(--h3c-text);
}
.h3cp-bar.has-warn { border-color: var(--h3c-warning-border); background: var(--h3c-warning-surface); }
.h3cp-row { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; min-width: 0; }
.h3cp-tag {
  font-size: 11px; font-weight: 600; letter-spacing: 0.02em; color: var(--h3c-text-muted);
  margin-right: 2px; white-space: nowrap;
}
.h3cp-pill {
  display: inline-flex; align-items: center; gap: 4px; max-width: 220px;
  padding: 2px 7px; border-radius: 999px; font-size: 11px; font-weight: 500;
  line-height: 1.25; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  border: 1px solid var(--h3c-border-strong); background: var(--h3c-surface-elevated); color: var(--h3c-text);
}
.h3cp-pill.is-place { border-color: var(--h3b-pressed-line); background: var(--h3c-accent-surface); color: var(--h3c-accent-text); }
.h3cp-pill.is-carried { border-color: var(--h3c-success-border); background: var(--h3c-success-surface); color: var(--h3c-success-text); }
.h3cp-pill.is-entering { border-color: var(--h3b-accent-line); background: var(--h3c-accent-surface); color: var(--h3c-accent-text); }
.h3cp-pill.is-popin { border-color: var(--h3c-warning-border); background: var(--h3c-warning-surface); color: var(--h3c-warning-text); font-weight: 600; }
.h3cp-pill.is-dropped { border-style: dashed; border-color: var(--h3c-border-strong); background: var(--h3c-surface-recessed); color: var(--h3c-text-muted); }
.h3cp-pill.is-warn { border-style: solid; border-color: var(--h3c-warning-border); background: var(--h3c-warning-surface); color: var(--h3c-warning-text); }
.h3cp-warns { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.h3cp-warn-line { font-size: 11px; line-height: 1.32; color: var(--h3c-warning-text); overflow-wrap: anywhere; }
.h3cp-fixes { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; }
.h3cp-fix {
  display: inline-flex; align-items: center; gap: 4px; padding: 3px 8px; min-height: var(--h3c-target-min, 24px);
  border-radius: var(--h3c-control-radius); border: 1px solid var(--h3b-pressed-line); background: var(--h3c-accent-surface);
  color: var(--h3c-accent-text); font: 500 11px/1.2 system-ui, sans-serif; cursor: pointer;
  transition: background-color 120ms ease, border-color 120ms ease, color 120ms ease;
}
.h3cp-fix:hover:not(:disabled) { background: var(--h3c-accent-surface-hover); border-color: var(--h3b-accent-line); color: var(--h3c-text-on-accent); }
.h3cp-fix:focus-visible { outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset, 1px); }
.h3cp-fix:disabled { opacity: 0.52; cursor: default; }
`;

const isRecord = (v) => Boolean(v) && typeof v === 'object' && !Array.isArray(v);
const ENTITY_ID_RE = /^e[1-9]\d*$/;
const SUBJECT_TAG_RE = /<Subject ([1-9]\d*)>/g;
const SUBJECT_LINE_RE = /^(<Subject [1-9]\d*>)\s+is\s+(.+?)\s*$/gm;
const SECTION_HEADER_RE = /^[ \t]*(summary|[a-z]+_[a-z_]*|[a-z]+(?=:[ \t]*\r?$)):/gm;

const NAME_TOKEN_STOPWORDS = new Set([
  'the', 'and', 'for', 'with', 'from', 'into', 'onto', 'over', 'under', 'near',
  'old', 'new', 'young', 'tall', 'short', 'big', 'small', 'dark', 'bright', 'red', 'blue', 'black', 'white',
  'man', 'woman', 'boy', 'girl', 'person', 'people', 'stranger', 'figure', 'guard', 'crowd',
  'detective', 'officer', 'agent', 'doctor', 'captain', 'professor', 'chef', 'driver', 'king', 'queen',
  'room', 'hall', 'hallway', 'street', 'road', 'house', 'home', 'office', 'kitchen', 'alley', 'city', 'park', 'bar', 'cafe', 'shop',
  'car', 'door', 'table', 'chair', 'window', 'phone', 'bag', 'box', 'book',
]);

// Explicit physical entrance, environmental opening, and camera-reveal cues.
const ENTRANCE_VERB_RE = /\b(?:enters?|entering|walks?\s+in(?:to)?|walking\s+in(?:to)?|steps?\s+in(?:to)?(?:\s+(?:frame|view|shot|scene|room|light|the\s+\w+))?|stepping\s+in(?:to)?|comes?\s+in(?:to)?|coming\s+in(?:to)?|arrives?|arriving|emerges?|emerging|bursts?\s+in(?:to)?|rushes?\s+in(?:to)?|slips?\s+in(?:to)?|strides?\s+in(?:to)?|runs?\s+in(?:to)?|jogs?\s+in(?:to)?|creeps?\s+in(?:to)?|sneaks?\s+in(?:to)?|climbs?\s+in(?:to)?|leans?\s+in(?:to\s+(?:frame|view|shot))|peeks?\s+in(?:to)?|pushes?\s+open\s+the\s+door|opens?\s+the\s+door\s+and|through\s+the\s+door(?:way)?|from\s+off[- ]?screen|from\s+out\s+of\s+(?:frame|view)|into\s+(?:frame|view)|appears?\s+(?:at|in)\s+the\s+(?:door(?:way)?|entrance|threshold|hallway|corridor|archway)|joins?\s+(?:them|him|her|<Subject\s+\d+>|[A-Z]\w*))\b/i;

const DOOR_OPEN_CUE_RE = /\b(?:door(?:way)?|gate|curtains?|elevator(?:\s+doors?)?|hatch|portal|partition)\s+(?:opens?|swings?\s+open|slides?\s+open|creaks?\s+open|parts?|pushes?\s+open)\b/i;

const CAMERA_REVEAL_CUE_RE = /\b(?:(?:camera\s+)?(?:pans?|panning|turns?|turning|tilts?|tilting|tracks?|tracking|trucks?|trucking|pulls?\s+(?:back|out)|pulling\s+(?:back|out)|doll(?:y|ies|ying)\s+(?:back|out)|zooms?\s+out|zooming\s+out|cranes?|craning|arcs?|arcing|orbits?|orbiting|whip[- ]?pans?|whip[- ]?panning|swings?|glides?|shifts?|racks?\s+focus)\b[^.!?;]{0,60}\b(?:to\s+reveal|revealing|and\s+reveals?|into\s+view)|lateral\s+reveal(?:\s+(?:left|right))?|camera\s+reveals?|revealing\s+(?:<Subject\s+\d+>|[A-Z]\w*|a\s+\w+|an\s+\w+|the\s+\w+))\b/i;

// Explicit exit or camera-isolation / angle-change cues for dropped entities across continue joins.
const EXIT_CUE_RE = /\b(?:exits?|exiting|walks?\s+(?:out|away|off)|walking\s+(?:out|away|off)|steps?\s+(?:out|away|off|back\s+out)|leaves?(?:\s+the\s+\w+|\s+frame|\s+view|\s+shot)?|leaving|departs?|departing|runs?\s+(?:out|away|off)|rushes?\s+(?:out|away|off)|slips?\s+(?:out|away|off)|turns?\s+and\s+(?:leaves?|walks?\s+(?:out|away)|exits?)|disappears?|vanishes?|out\s+of\s+(?:frame|view|sight)|off[- ]?screen|closes?\s+the\s+door\s+behind)\b/i;

const ANGLE_SHIFT_CUE_RE = /\b(?:pans?\s+away|panning\s+away|turns?\s+away|tilts?\s+away|tracks?\s+away|trucks?\s+away|pulls?\s+away|pushes?\s+in\s+(?:tight(?:ly)?\s+|closely\s+)?on|doll(?:y|ies)\s+in\s+(?:tight(?:ly)?\s+|closely\s+)?on|zooms?\s+in\s+on|tight\s+close[- ]?up|extreme\s+close[- ]?up|single\s+on|isolating|focuses?\s+(?:solely|tightly|exclusively)\s+on|framing\s+only|leaving\s+[^.!?;]{1,40}\s+(?:out\s+of\s+(?:frame|view)|off[- ]?screen|behind))\b/i;

function ensureStyle() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head || document.getElementById?.(STYLE_ID)) return;
  const node = document.createElement('style');
  node.id = STYLE_ID;
  node.textContent = CSS;
  document.head.append(node);
}

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function escapeRegex(str) {
  return String(str).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function buildPhraseRegex(phrase) {
  const trimmed = cleanLine(phrase);
  if (!trimmed) return null;
  const pattern = escapeRegex(trimmed).replace(/\s+/g, '\\s+');
  const lead = /^\w/.test(trimmed) ? '\\b' : '';
  const tail = /\w$/.test(trimmed) ? '\\b' : '';
  return new RegExp(`${lead}${pattern}${tail}`, 'i');
}

function entityOwnedSlots(entity) {
  return [...new Set([
    ...(Array.isArray(entity?.pictures) ? entity.pictures : []),
    ...(Array.isArray(entity?.looks)
      ? entity.looks.flatMap((l) => (Array.isArray(l?.pictures) ? l.pictures : []))
      : []),
  ])].filter(Boolean);
}

function entityActiveSlots(entity, boxes, index) {
  const safe = Array.isArray(entity?.pictures) ? entity : { ...entity, pictures: [] };
  if (index >= 0 && Array.isArray(boxes) && boxes.length) {
    return picturesAt(safe, boxes, index);
  }
  return [...safe.pictures];
}

function entityWordingAt(entity, boxes, index) {
  const safeLooks = Array.isArray(entity?.looks) ? entity.looks : [];
  if (!safeLooks.length || !Array.isArray(boxes) || index < 0) {
    return cleanLine(entity?.description || '');
  }
  const lookIdx = model.lookAt({ ...entity, looks: safeLooks }, boxes, index);
  if (lookIdx > 0 && safeLooks[lookIdx - 1]?.description) {
    return cleanLine(safeLooks[lookIdx - 1].description);
  }
  return cleanLine(entity?.description || '');
}

function collectEntityAliases(entities) {
  const tokenCounts = new Map();
  for (const entity of entities) {
    const name = cleanLine(entity?.name || '');
    const tokens = name.split(/[\s/-]+/).map((t) => t.replace(/^[^a-zA-Z0-9]+|[^a-zA-Z0-9]+$/g, '').toLowerCase()).filter(Boolean);
    for (const tok of new Set(tokens)) {
      tokenCounts.set(tok, (tokenCounts.get(tok) ?? 0) + 1);
    }
  }
  const byId = new Map();
  for (const entity of entities) {
    const name = cleanLine(entity?.name || '');
    const rawAliases = Array.isArray(entity?.aliases)
      ? entity.aliases
      : (typeof entity?.aliases === 'string' ? entity.aliases.split(',') : []);
    const explicit = rawAliases.map(cleanLine).filter(Boolean);
    const derived = [];
    if ((entity?.kind || 'character') === 'character' && name.includes(' ')) {
      const tokens = name.split(/\s+/).map((t) => t.replace(/^[^a-zA-Z0-9]+|[^a-zA-Z0-9]+$/g, '')).filter(Boolean);
      for (const tok of tokens) {
        const lower = tok.toLowerCase();
        if (tok.length >= 3 && !NAME_TOKEN_STOPWORDS.has(lower) && tokenCounts.get(lower) === 1) {
          derived.push(tok);
        }
      }
    }
    const phrases = [...new Set([name, ...explicit, ...derived].filter(Boolean))];
    byId.set(entity.id, {
      phrases,
      regexes: phrases.map(buildPhraseRegex).filter(Boolean),
    });
  }
  return byId;
}

function openingSubjectName(description, slots = []) {
  const plain = String(description ?? '')
    .replace(/;\s*(?:[\w-]+\s+)?reference:\s*@\w+/gi, '')
    .replace(/,?\s+(?:in|from)\s+@\w+|@\w+/gi, '')
    .split(/[,;.]/, 1)[0]
    .replace(/^(?:is\s+)?(?:a|an|the)\s+/i, '')
    .trim();
  if (plain) return plain[0].toUpperCase() + plain.slice(1);
  return slots[0] ? `@${slots[0]}` : 'Subject';
}

function normalizeSubjectSlug(description) {
  return openingSubjectName(description)
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '');
}

function extractClipPromptData(video) {
  if (isRecord(video?.prompt_spec)) {
    const spec = normalizePromptSpec(video.prompt_spec);
    const definitions = spec.subject_definitions.map((def) => {
      const slots = (def.sources ?? [])
        .map((s) => String(s?.slot ?? '').trim().replace(/^@/, '').toLowerCase())
        .filter((s) => /^image\d+$/.test(s));
      const roles = (def.sources ?? []).map((s) => cleanLine(s?.role || '').toLowerCase()).filter(Boolean);
      for (const m of model.mentions(def.description || '')) {
        if (m.kind === 'image' && !slots.includes(m.name)) slots.push(m.name);
      }
      return {
        target: cleanLine(def.target),
        description: cleanLine(def.description),
        slots,
        roles,
      };
    });

    const shotTexts = spec.shots.map((shot) => {
      const parts = [
        shot.subject_state?.summary,
        shot.subject_state?.gaze,
        shot.subject_state?.expression,
        shot.subject_state?.posture,
        shot.subject_state?.hands,
        shot.action_chain?.initial_state,
        shot.action_chain?.trigger,
        shot.action_chain?.primary_action,
        ...(shot.action_chain?.additional_actions ?? []),
        shot.action_chain?.displacement,
        shot.action_chain?.contact_or_reaction,
        shot.action_chain?.final_state,
        shot.composition?.shot_size,
        shot.composition?.framing,
        shot.camera_chain?.position,
        shot.camera_chain?.movement,
        shot.camera_chain?.direction,
        shot.camera_chain?.secondary_movement,
        shot.camera_chain?.secondary_direction,
        shot.camera_chain?.subject_followed,
        shot.camera_chain?.focus,
        shot.continuity?.continuity,
        shot.continuity?.recovery,
        ...(shot.dialogue ?? []).flatMap((d) => [d?.identity, d?.text]),
      ];
      return parts.map(cleanLine).filter(Boolean).join('. ');
    });

    const cameraTexts = spec.shots.map((shot) => [
      shot.composition?.shot_size,
      shot.composition?.framing,
      shot.camera_chain?.position,
      shot.camera_chain?.movement,
      shot.camera_chain?.direction,
      shot.camera_chain?.secondary_movement,
      shot.camera_chain?.subject_followed,
      shot.camera_chain?.focus,
    ].map(cleanLine).filter(Boolean).join('. '));

    const retentionTargets = spec.retention_analysis.map((r) => ({
      target: cleanLine(r.target),
      shots: Array.isArray(r.shots) ? r.shots.filter((n) => Number.isInteger(n) && n >= 1) : [],
      detail: cleanLine(r.detail),
    }));

    const bodyText = [spec.summary, ...shotTexts, ...retentionTargets.map((r) => `${r.target} ${r.detail}`)]
      .filter(Boolean)
      .join('\n');
    const compiled = compilePromptSpec(spec);
    return {
      structured: true,
      spec,
      definitions,
      retentionTargets,
      shotTexts: shotTexts.length ? shotTexts : [''],
      cameraTexts: cameraTexts.length ? cameraTexts : [''],
      summaryText: cleanLine(spec.summary),
      bodyText,
      fullText: compiled,
    };
  }

  const raw = String(video?.prompt ?? '');
  const definitions = [];
  if (raw.trim()) {
    const parsed = readPromptFields(raw);
    for (const sec of parsed.sections) {
      if (sec.key !== 'subject_definitions') continue;
      for (const entry of sec.entries) {
        if (entry.kind !== 'definition' || !entry.value?.target) continue;
        const slots = (entry.value.sources ?? [])
          .map((s) => String(s?.slot ?? '').trim().replace(/^@/, '').toLowerCase())
          .filter((s) => /^image\d+$/.test(s));
        const roles = (entry.value.sources ?? []).map((s) => cleanLine(s?.role || '').toLowerCase()).filter(Boolean);
        for (const m of model.mentions(entry.value.description || '')) {
          if (m.kind === 'image' && !slots.includes(m.name)) slots.push(m.name);
        }
        definitions.push({
          target: cleanLine(entry.value.target),
          description: cleanLine(entry.value.description || ''),
          slots,
          roles,
        });
      }
    }
    if (!definitions.length) {
      const secMatch = /^\s*subject_definitions:\s*([\s\S]*?)(?=^\s*[a-z][a-z_]*:\s*|$)/m.exec(raw);
      if (secMatch) {
        SUBJECT_LINE_RE.lastIndex = 0;
        let m;
        while ((m = SUBJECT_LINE_RE.exec(secMatch[1])) !== null) {
          const slots = model.mentions(m[2]).filter((it) => it.kind === 'image').map((it) => it.name);
          definitions.push({ target: m[1], description: cleanLine(m[2]), slots, roles: [] });
        }
      }
    }
  }

  const shotMatches = [...raw.matchAll(/\[Shot\s+(\d+)\]/gi)];
  const shotTexts = [];
  if (shotMatches.length) {
    for (let i = 0; i < shotMatches.length; i += 1) {
      const start = shotMatches[i].index;
      const end = i + 1 < shotMatches.length ? shotMatches[i + 1].index : raw.length;
      shotTexts.push(cleanLine(raw.slice(start, end)));
    }
  } else {
    shotTexts.push(cleanLine(raw));
  }

  return {
    structured: false,
    spec: null,
    definitions,
    retentionTargets: [],
    shotTexts,
    cameraTexts: shotTexts,
    summaryText: '',
    bodyText: raw,
    fullText: raw,
  };
}

export function resolvePreviousClipIndex(state, boxIndex) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  if (!Number.isInteger(boxIndex) || boxIndex < 0 || boxIndex >= boxes.length) return null;
  if (tracks.enabled(state)) {
    return tracks.previousIndex(state, boxIndex, false);
  }
  return boxIndex > 0 ? boxIndex - 1 : null;
}

function readNormalizedSchedule(box, bible) {
  const base = scheduleFor(box, bible);
  const extraCast = Array.isArray(box?.schedule?.cast) ? box.schedule.cast.filter((id) => typeof id === 'string' && id.trim()) : [];
  const entities = [...new Set([...(Array.isArray(base.entities) ? base.entities : []), ...extraCast])];
  return {
    entities,
    place: typeof base.place === 'string' && base.place.trim() ? base.place.trim() : null,
  };
}

export function extractClipPresence(state, boxIndex, { layerId = null } = {}) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  const box = boxes[boxIndex];
  if (!box) return null;
  const layer = layerId ? (box.layers ?? []).find((l) => l.id === layerId) ?? null : null;
  const video = layer ?? box;
  const join = resolvePreviousClipIndex(state, boxIndex) === null ? 'new_scene' : model.joinKind(box);
  const memory = video.memory || 'off';
  const disabledSet = new Set(Array.isArray(state?.disabled_refs) ? state.disabled_refs : []);

  const bibleEntities = Array.isArray(state?.bible?.entities) ? state.bible.entities.filter(isRecord) : [];
  const entityById = new Map(bibleEntities.map((e) => [e.id, e]));
  const aliasMap = collectEntityAliases(bibleEntities);
  const ownerBySlot = new Map();
  for (const entity of bibleEntities) {
    for (const slot of entityOwnedSlots(entity)) {
      if (!ownerBySlot.has(slot)) ownerBySlot.set(slot, entity);
    }
  }

  const promptData = extractClipPromptData(video);
  const sched = readNormalizedSchedule(box, state?.bible);
  const castMap = isRecord(box.cast) ? box.cast : {};

  let place = null;
  const setPlace = (entity, source, fallbackName = null, slot = null) => {
    if (place) return;
    if (entity) {
      const slots = entityActiveSlots(entity, boxes, boxIndex);
      place = {
        key: `entity:${entity.id}`,
        entityId: entity.id,
        name: cleanLine(entity.name) || entity.id,
        slot: slots[0] ?? slot ?? null,
        source,
      };
    } else if (fallbackName) {
      place = {
        key: slot ? `slot:${slot}` : `place:${fallbackName.toLowerCase()}`,
        entityId: null,
        name: fallbackName,
        slot,
        source,
      };
    }
  };

  if (sched.place) {
    const pEnt = entityById.get(sched.place);
    setPlace(pEnt ?? null, 'schedule', pEnt ? null : sched.place);
  }

  const itemsByKey = new Map();
  const upsertItem = (key, seed) => {
    if (!key) return null;
    let cur = itemsByKey.get(key);
    if (!cur) {
      cur = {
        key,
        entityId: seed.entityId ?? null,
        kind: seed.kind || 'character',
        name: seed.name || key,
        aliases: [...(seed.aliases ?? [])],
        subjectLabels: [],
        slots: [],
        sources: [],
        firstShot: null,
      };
      itemsByKey.set(key, cur);
    }
    if (seed.subjectLabel && !cur.subjectLabels.includes(seed.subjectLabel)) {
      cur.subjectLabels.push(seed.subjectLabel);
    }
    for (const s of seed.slots ?? []) {
      if (s && !cur.slots.includes(s)) cur.slots.push(s);
    }
    if (seed.source && !cur.sources.includes(seed.source)) {
      cur.sources.push(seed.source);
    }
    for (const a of seed.aliases ?? []) {
      if (a && !cur.aliases.includes(a)) cur.aliases.push(a);
    }
    return cur;
  };

  const addBibleEntity = (entity, source, { subjectLabel = null, extraSlots = [] } = {}) => {
    if (!entity) return null;
    if (entity.kind === 'place') {
      setPlace(entity, source);
      return null;
    }
    const activeSlots = entityActiveSlots(entity, boxes, boxIndex).filter((s) => !disabledSet.has(s));
    const aliasInfo = aliasMap.get(entity.id);
    return upsertItem(`entity:${entity.id}`, {
      entityId: entity.id,
      kind: entity.kind || 'character',
      name: cleanLine(entity.name) || entity.id,
      aliases: aliasInfo?.phrases ?? [cleanLine(entity.name)].filter(Boolean),
      subjectLabel,
      slots: [...activeSlots, ...extraSlots],
      source,
    });
  };

  // 1. Scheduled entities
  for (const id of sched.entities) {
    const ent = entityById.get(id);
    if (ent) addBibleEntity(ent, 'schedule');
    else if (id && id !== sched.place) {
      upsertItem(`entity:${id}`, { entityId: id, kind: 'character', name: id, aliases: [id], source: 'schedule' });
    }
  }

  // 2. Explicit box.cast subject-to-entity bindings
  const boundSubjectLabels = new Set();
  for (const [label, id] of Object.entries(castMap)) {
    const ent = entityById.get(id);
    if (ent) {
      boundSubjectLabels.add(label);
      addBibleEntity(ent, 'cast', { subjectLabel: label });
    }
  }

  // 3. Subject definitions (<Subject N> / @imageN)
  const claimedSlots = new Set();
  for (const item of itemsByKey.values()) {
    for (const s of item.slots) claimedSlots.add(s);
  }
  if (place?.slot) claimedSlots.add(place.slot);

  for (const def of promptData.definitions) {
    const activeDefSlots = def.slots.filter((s) => !disabledSet.has(s));
    const isEnvRole = def.roles.length > 0 && def.roles.every((r) => r === 'environment' || r === 'style');
    if (def.target && castMap[def.target] && entityById.has(castMap[def.target])) {
      const ent = entityById.get(castMap[def.target]);
      addBibleEntity(ent, 'subject', { subjectLabel: def.target, extraSlots: activeDefSlots });
      for (const s of activeDefSlots) claimedSlots.add(s);
      continue;
    }

    let matchedEntity = null;
    for (const s of activeDefSlots) {
      const owner = ownerBySlot.get(s);
      if (owner) { matchedEntity = owner; break; }
    }
    if (!matchedEntity && def.description) {
      for (const ent of bibleEntities) {
        const info = aliasMap.get(ent.id);
        if (info?.regexes.some((re) => re.test(def.description))) {
          matchedEntity = ent;
          break;
        }
      }
    }

    if (matchedEntity) {
      if (def.target?.startsWith('<Subject ')) boundSubjectLabels.add(def.target);
      addBibleEntity(matchedEntity, 'subject', {
        subjectLabel: def.target?.startsWith('<Subject ') ? def.target : null,
        extraSlots: activeDefSlots,
      });
      for (const s of activeDefSlots) claimedSlots.add(s);
      continue;
    }

    if (isEnvRole) {
      if (def.roles.includes('environment')) {
        setPlace(null, 'subject', openingSubjectName(def.description, activeDefSlots), activeDefSlots[0] ?? null);
      }
      for (const s of activeDefSlots) claimedSlots.add(s);
      continue;
    }

    const kind = def.roles.includes('object') ? 'prop' : 'character';
    if (activeDefSlots.length) {
      const primarySlot = activeDefSlots[0];
      const dispName = openingSubjectName(def.description, activeDefSlots);
      upsertItem(`slot:${primarySlot}`, {
        kind,
        name: dispName === `@${primarySlot}` ? `@${primarySlot}` : dispName,
        aliases: dispName.startsWith('@') ? [] : [dispName],
        subjectLabel: def.target?.startsWith('<Subject ') ? def.target : null,
        slots: activeDefSlots,
        source: 'subject',
      });
      for (const s of activeDefSlots) claimedSlots.add(s);
    } else if (def.target?.startsWith('<Subject ') && def.description) {
      const dispName = openingSubjectName(def.description);
      const slug = normalizeSubjectSlug(def.description) || def.target.toLowerCase();
      upsertItem(`subject:${slug}`, {
        kind,
        name: dispName,
        aliases: [dispName],
        subjectLabel: def.target,
        slots: [],
        source: 'subject',
      });
    }
  }

  // 4. Direct @image reference mentions in prompt / endpoint frames
  const endpointOwnedSlots = [video.first, !model.isLastFrameDisabled(state, boxIndex) ? video.last : null]
    .map((s) => String(s ?? '').trim().replace(/^@/, '').toLowerCase())
    .filter((s) => /^image\d+$/.test(s) && !disabledSet.has(s));
  for (const s of endpointOwnedSlots) {
    const owner = ownerBySlot.get(s);
    if (owner) {
      addBibleEntity(owner, 'slot', { extraSlots: [s] });
      claimedSlots.add(s);
    }
  }

  const promptImageSlots = model.mentions(promptData.fullText)
    .filter((m) => m.kind === 'image' && !disabledSet.has(m.name))
    .map((m) => m.name);
  for (const slot of promptImageSlots) {
    if (claimedSlots.has(slot)) continue;
    const owner = ownerBySlot.get(slot);
    if (owner) {
      addBibleEntity(owner, 'slot', { extraSlots: [slot] });
      claimedSlots.add(slot);
    } else {
      const picEntry = (state?.pictures ?? []).find((p) => p?.slot === slot);
      const label = cleanLine(picEntry?.title || '') || `@${slot}`;
      upsertItem(`slot:${slot}`, {
        kind: 'character',
        name: label,
        aliases: label.startsWith('@') ? [] : [label],
        slots: [slot],
        source: 'slot',
      });
      claimedSlots.add(slot);
    }
  }

  // 5. Cast entity names & aliases mentioned directly in prompt text / shots
  if (promptData.bodyText.trim()) {
    for (const ent of bibleEntities) {
      const info = aliasMap.get(ent.id);
      if (info?.regexes.some((re) => re.test(promptData.bodyText))) {
        addBibleEntity(ent, 'prompt');
      }
    }
  }

  // Compute earliest shot index (1-based) where each item is referenced
  const entities = [...itemsByKey.values()];
  for (const item of entities) {
    const matchers = [
      ...item.subjectLabels.map(buildPhraseRegex),
      ...item.aliases.map(buildPhraseRegex),
      ...item.slots.map((s) => buildPhraseRegex(`@${s}`)),
    ].filter(Boolean);

    let earliest = null;
    for (const ret of promptData.retentionTargets) {
      if (item.subjectLabels.includes(ret.target) || item.slots.some((s) => `@${s}` === ret.target)) {
        if (ret.shots.length) {
          const minRetShot = Math.min(...ret.shots);
          if (earliest === null || minRetShot < earliest) earliest = minRetShot;
        }
      }
    }
    promptData.shotTexts.forEach((txt, idx) => {
      if (!txt) return;
      if (matchers.some((re) => re.test(txt))) {
        const shotNum = idx + 1;
        if (earliest === null || shotNum < earliest) earliest = shotNum;
      }
    });
    item.firstShot = earliest ?? 1;
  }

  return {
    boxId: box.id,
    boxIndex,
    join,
    joinNote: cleanLine(box.join?.note || ''),
    memory,
    scheduledPlaceId: sched.place,
    place,
    entities,
    promptData,
  };
}

function buildItemMatchers(item) {
  if (!item) return [];
  return [
    ...(item.subjectLabels ?? []).map(buildPhraseRegex),
    ...(item.aliases ?? []).map(buildPhraseRegex),
    buildPhraseRegex(item.name),
    ...(item.slots ?? []).map((s) => buildPhraseRegex(`@${s}`)),
  ].filter(Boolean);
}

export function hasEntranceCue(currPresence, item, otherItems = []) {
  if (!currPresence || !item) return false;
  const { promptData, joinNote } = currPresence;
  const itemMatchers = buildItemMatchers(item);
  const otherMatchers = otherItems.filter((o) => o && o.key !== item.key).flatMap((o) => buildItemMatchers(o));

  const shotIdx = Math.max(0, Math.min(promptData.shotTexts.length - 1, (item.firstShot ?? 1) - 1));
  const targetTexts = [
    promptData.shotTexts[0] || '',
    shotIdx > 0 ? (promptData.shotTexts[shotIdx] || '') : '',
    promptData.cameraTexts[0] || '',
    shotIdx > 0 ? (promptData.cameraTexts[shotIdx] || '') : '',
    promptData.summaryText || '',
    joinNote || '',
  ].filter(Boolean);

  const combined = targetTexts.join('. ');
  if (!combined.trim()) return false;

  if (CAMERA_REVEAL_CUE_RE.test(combined) || DOOR_OPEN_CUE_RE.test(combined)) {
    return true;
  }

  const rawClauses = combined
    .split(/[.!?;]+|\n+|\b(?:while|whereas|meanwhile)\b|,\s*(?:but|while|whereas)\s+/i)
    .map((c) => c.trim())
    .filter(Boolean);

  const clauses = [];
  for (const seg of rawClauses) {
    const andMatch = /,\s+and\s+/i.exec(seg);
    if (andMatch) {
      const left = seg.slice(0, andMatch.index).trim();
      const right = seg.slice(andMatch.index + andMatch[0].length).trim();
      if (ENTRANCE_VERB_RE.test(left) && !ENTRANCE_VERB_RE.test(right)) {
        clauses.push(left);
        continue;
      }
      if (!ENTRANCE_VERB_RE.test(left) && ENTRANCE_VERB_RE.test(right)) {
        const leftHasVerb = /\b(?:sits?|stands?|waits?|watches?|looks?|talks?|speaks?|holds?|reads?|works?|cooks?|stares?|rests?|leans?)\b/i.test(left);
        if (leftHasVerb) {
          clauses.push(right);
          continue;
        }
      }
    }
    clauses.push(seg);
  }

  for (const clause of clauses) {
    if (!ENTRANCE_VERB_RE.test(clause)) continue;
    const namesTarget = itemMatchers.some((re) => re.test(clause));
    if (namesTarget) return true;
    const namesOther = otherMatchers.length > 0 && otherMatchers.some((re) => re.test(clause));
    if (!namesOther) return true;
  }
  return false;
}

export function hasExitOrAngleCue(prevPresence, currPresence, droppedItem) {
  if (!prevPresence || !currPresence || !droppedItem) return false;
  if (currPresence.join === 'transition' && currPresence.joinNote) return true;

  const prevLastShot = prevPresence.promptData.shotTexts.at(-1) || '';
  const currFirstShot = currPresence.promptData.shotTexts[0] || '';
  const currFirstCam = currPresence.promptData.cameraTexts[0] || '';
  const joinNote = currPresence.joinNote || '';

  const angleCorpus = [currFirstShot, currFirstCam, joinNote].filter(Boolean).join('. ');
  if (ANGLE_SHIFT_CUE_RE.test(angleCorpus) || CAMERA_REVEAL_CUE_RE.test(angleCorpus)) {
    return true;
  }

  const itemMatchers = buildItemMatchers(droppedItem);
  const exitCorpus = [prevLastShot, currFirstShot, joinNote].filter(Boolean).join('. ');
  const clauses = exitCorpus.split(/[.!?;]+|\n+/).map((c) => c.trim()).filter(Boolean);
  for (const clause of clauses) {
    if (!EXIT_CUE_RE.test(clause)) continue;
    if (!itemMatchers.length || itemMatchers.some((re) => re.test(clause)) || prevPresence.entities.length <= 1) {
      return true;
    }
  }
  return false;
}

export function preferredContinuityMemoryMode(state, boxIndex) {
  const box = state?.boxes?.[boxIndex];
  const bibleEntities = Array.isArray(state?.bible?.entities) ? state.bible.entities.filter(isRecord) : [];
  if (!box || !bibleEntities.length) return 'scene';
  const sched = readNormalizedSchedule(box, state.bible);
  const prevIdx = resolvePreviousClipIndex(state, boxIndex);
  const prevSched = prevIdx !== null && state.boxes[prevIdx]
    ? readNormalizedSchedule(state.boxes[prevIdx], state.bible)
    : { entities: [], place: null };
  const hasCast = sched.entities.length > 0
    || Boolean(sched.place)
    || Object.keys(box.cast ?? {}).length > 0
    || prevSched.entities.length > 0
    || Boolean(prevSched.place);
  return hasCast ? 'cast' : 'scene';
}

export function analyzeClipContinuityPresence(state, boxIndex, { layerId = null } = {}) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  const box = boxes[boxIndex];
  const prevIndex = resolvePreviousClipIndex(state, boxIndex);
  const inactive = (join = 'new_scene', memory = 'off') => ({
    active: false,
    boxIndex,
    prevIndex,
    join,
    memory,
    place: { prev: null, current: null, status: 'none' },
    carried: [],
    entering: [],
    unannounced: [],
    dropped: [],
    unexplainedDrops: [],
    cutMemoryOff: false,
    warnings: [],
    fixes: [],
    hasContent: false,
  });

  if (!box || layerId != null || prevIndex === null) {
    return inactive(box ? model.joinKind(box) : 'new_scene', box?.memory || 'off');
  }
  const join = model.joinKind(box);
  if (join === 'new_scene') {
    return inactive(join, box.memory || 'off');
  }

  const prev = extractClipPresence(state, prevIndex);
  const curr = extractClipPresence(state, boxIndex);
  if (!prev || !curr) return inactive(join, box.memory || 'off');

  const prevByKey = new Map(prev.entities.map((e) => [e.key, e]));
  const currByKey = new Map(curr.entities.map((e) => [e.key, e]));

  const carried = [];
  const entering = [];
  for (const item of curr.entities) {
    if (prevByKey.has(item.key)) {
      carried.push(item);
    } else {
      entering.push(item);
    }
  }

  const enteringClassified = entering.map((item) => ({
    ...item,
    announced: hasEntranceCue(curr, item, [...carried, ...entering]),
  }));
  const unannounced = enteringClassified.filter((item) => !item.announced);

  const isContinueLike = join === 'continue' || join === 'transition';
  const dropped = [];
  for (const prevItem of prev.entities) {
    if (!currByKey.has(prevItem.key)) {
      const explained = !isContinueLike || prevItem.kind !== 'character' || hasExitOrAngleCue(prev, curr, prevItem);
      dropped.push({ ...prevItem, explained });
    }
  }
  const unexplainedDrops = dropped.filter((item) => !item.explained);

  let placeStatus = 'none';
  if (prev.place && curr.place) {
    placeStatus = prev.place.key === curr.place.key ? 'carried' : 'changed';
  } else if (prev.place && !curr.place) {
    placeStatus = 'dropped';
  } else if (!prev.place && curr.place) {
    placeStatus = 'added';
  }
  const place = { prev: prev.place, current: curr.place, status: placeStatus };

  const cutMemoryOff = join === 'cut' && curr.memory === 'off';
  const joinWord = join === 'cut' ? 'same-scene Cut' : (join === 'transition' ? 'Transition' : 'Continue');
  const prevClipNum = prevIndex + 1;
  const currClipNum = boxIndex + 1;

  const warnings = [];
  if (unannounced.length) {
    const names = unannounced.map((item) => item.name).join(', ');
    warnings.push({
      code: 'unannounced_pop_in',
      severity: 'warning',
      entities: unannounced.map((item) => item.key),
      message: `Unannounced pop-in: ${names} ${unannounced.length === 1 ? 'appears' : 'appear'} on ${joinWord} without an entrance or reveal cue.`,
    });
  }
  if (placeStatus === 'changed') {
    warnings.push({
      code: 'place_mismatch',
      severity: 'warning',
      message: `Place changed from ${prev.place.name} (Clip ${prevClipNum}) to ${curr.place.name} without New scene.`,
    });
  } else if (placeStatus === 'dropped' && prev.scheduledPlaceId) {
    warnings.push({
      code: 'place_dropped',
      severity: 'warning',
      message: `Place "${prev.place.name}" from Clip ${prevClipNum} is missing on Clip ${currClipNum}'s ${joinWord}.`,
    });
  }
  if (cutMemoryOff) {
    warnings.push({
      code: 'cut_memory_off',
      severity: 'warning',
      message: `Same-scene Cut has Visual Memory off — Clip ${currClipNum} may forget Clip ${prevClipNum}'s room and cast.`,
    });
  }
  if (unexplainedDrops.length) {
    const names = unexplainedDrops.map((item) => item.name).join(', ');
    warnings.push({
      code: 'unexplained_drop',
      severity: 'warning',
      entities: unexplainedDrops.map((item) => item.key),
      message: `${names} on-set in Clip ${prevClipNum} ${unexplainedDrops.length === 1 ? 'drops' : 'drop'} out on ${joinWord} without an exit or angle-change cue.`,
    });
  }

  const fixes = [];
  const canCarryFromPrev = dropped.length > 0 || placeStatus === 'dropped' || placeStatus === 'changed';
  if (canCarryFromPrev) {
    fixes.push({
      id: 'carry_place_cast',
      label: `Carry Place & Cast from Clip ${prevClipNum}`,
      title: `Copy Clip ${prevClipNum}'s place and on-set cast into Clip ${currClipNum}`,
    });
  }
  if (unannounced.length) {
    fixes.push({
      id: 'add_entrance_cue',
      label: 'Add entrance cue to Shot 1',
      title: CONTINUITY_PROMPT_COPY.entranceCueTitle(unannounced.map((u) => u.name).join(', ')),
    });
  }
  if (cutMemoryOff) {
    const targetMemory = preferredContinuityMemoryMode(state, boxIndex);
    fixes.push({
      id: 'enable_memory',
      targetMemory,
      label: targetMemory === 'cast' ? 'Enable Cast Memory' : 'Enable Scene Memory',
      title: `Turn on ${targetMemory === 'cast' ? 'Cast' : 'Scene'} Visual Memory so this same-scene Cut remembers Clip ${prevClipNum}`,
    });
  }
  if (placeStatus === 'changed' || unannounced.length > 0 || unexplainedDrops.length > 0) {
    fixes.push({
      id: 'switch_new_scene',
      label: 'Switch join to New scene',
      title: `Mark Clip ${currClipNum} as an explicit New scene break`,
    });
  }

  const hasContent = Boolean(
    carried.length
    || enteringClassified.length
    || dropped.length
    || place.prev
    || place.current
    || warnings.length
    || fixes.length,
  );

  return {
    active: true,
    boxIndex,
    prevIndex,
    join,
    memory: curr.memory,
    place,
    carried,
    entering: enteringClassified,
    unannounced,
    dropped,
    unexplainedDrops,
    cutMemoryOff,
    warnings,
    fixes,
    hasContent,
  };
}

function ensureStructuredRequires(state) {
  if (!isRecord(state)) return;
  const reqs = Array.isArray(state.requires) ? state.requires : [];
  if (!reqs.includes(STRUCTURED_PROMPTS_FEATURE)) {
    state.requires = [...reqs, STRUCTURED_PROMPTS_FEATURE];
  }
}

function nextSubjectNumber(state, box, spec = null) {
  const parts = [
    String(state?.prompt ?? ''),
    String(box?.prompt ?? ''),
    ...Object.keys(box?.cast ?? {}),
    ...(spec?.subject_definitions ?? []).map((d) => String(d?.target ?? '')),
  ].join(' ');
  let max = 0;
  for (const m of parts.matchAll(SUBJECT_TAG_RE)) {
    const n = Number(m[1]);
    if (n > max) max = n;
  }
  return max + 1;
}

function rawSubjectDefinitionLine(label, description, slots, role = 'appearance') {
  const cleanDesc = cleanLine(description).replace(/^is\s+/i, '').trim();
  const hasInlineImg = model.mentions(cleanDesc).some((m) => m.kind === 'image');
  if (hasInlineImg || !slots.length) return `${label} is ${cleanDesc}`;
  const refs = slots.map((s) => `; ${role} reference: @${s}`).join('');
  return `${label} is ${cleanDesc}${refs}`;
}

function insertRawSubjectDefinitions(rawPrompt, linesToAdd) {
  if (!linesToAdd.length) return rawPrompt;
  let text = String(rawPrompt ?? '');
  const headers = [];
  SECTION_HEADER_RE.lastIndex = 0;
  let m;
  while ((m = SECTION_HEADER_RE.exec(text)) !== null) {
    headers.push({ key: m[1], index: m.index, end: m.index + m[0].length });
  }
  const keys = headers.map((h) => h.key);
  const subIdx = keys.indexOf('subject_definitions');
  const block = linesToAdd.join('\n');
  if (subIdx >= 0) {
    const nextStart = subIdx + 1 < headers.length ? headers[subIdx + 1].index : text.length;
    const at = text.slice(0, nextStart).trimEnd().length;
    return `${text.slice(0, at)}\n${block}${text.slice(at)}`;
  }
  if (keys.includes('integrated_multimodal_description')) {
    const h = headers[keys.indexOf('integrated_multimodal_description')];
    text = `${text.slice(0, h.index)}detailed_description:${text.slice(h.end)}`;
  } else if (!headers.length && text.trim()) {
    text = `detailed_description:\n${text}`;
  }
  return `subject_definitions:\n${block}${text.trim() ? `\n\n${text}` : ''}`;
}

// Quick-fix (a): Carry Place & Cast from Clip N-1.
export function carryPlaceAndCastFromPrevious(state, boxIndex) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  const box = boxes[boxIndex];
  const prevIndex = resolvePreviousClipIndex(state, boxIndex);
  if (!box || prevIndex === null) return { changed: false };
  const prevBox = boxes[prevIndex];
  const prevPresence = extractClipPresence(state, prevIndex);
  const currPresence = extractClipPresence(state, boxIndex);
  if (!prevPresence || !currPresence) return { changed: false };

  const bibleEntities = Array.isArray(state?.bible?.entities) ? state.bible.entities.filter(isRecord) : [];
  const entityById = new Map(bibleEntities.map((e) => [e.id, e]));
  const disabledSet = new Set(Array.isArray(state?.disabled_refs) ? state.disabled_refs : []);
  let changed = false;

  // 1. Carry schedule (place + valid bible entity IDs)
  if (state?.bible) {
    const prevSched = readNormalizedSchedule(prevBox, state.bible);
    const currSched = readNormalizedSchedule(box, state.bible);
    const validEntityId = (id) => typeof id === 'string' && ENTITY_ID_RE.test(id) && entityById.has(id);

    const prevPlaceId = [prevSched.place, prevPresence.place?.entityId].find((id) => validEntityId(id) && entityById.get(id)?.kind === 'place') ?? null;
    const nextPlace = prevPlaceId ?? (validEntityId(currSched.place) ? currSched.place : null);

    const mergedEntityIds = [...new Set([
      ...currSched.entities,
      ...prevSched.entities,
      ...prevPresence.entities.map((e) => e.entityId).filter(Boolean),
    ])].filter((id) => validEntityId(id) && entityById.get(id)?.kind !== 'place');

    const nextSchedule = { entities: mergedEntityIds, place: nextPlace };
    if (JSON.stringify(box.schedule ?? null) !== JSON.stringify(nextSchedule)) {
      box.schedule = nextSchedule;
      changed = true;
    }
  }

  // 2. Carry missing Cast subject definitions & box.cast bindings (or unlinked <Subject> definitions)
  const existingKeys = new Set(currPresence.entities.map((e) => e.key));
  if (currPresence.place?.key) existingKeys.add(currPresence.place.key);
  const existingBoundEntities = new Set(Object.values(box.cast ?? {}));
  const usedImageSlots = new Set(
    model.mentions(`${state?.prompt ?? ''}\n${currPresence.promptData.fullText}`)
      .filter((m) => m.kind === 'image' && !disabledSet.has(m.name))
      .map((m) => m.name),
  );
  if (box.first && !disabledSet.has(box.first)) usedImageSlots.add(box.first);
  if (box.last && !model.isLastFrameDisabled(state, boxIndex) && !disabledSet.has(box.last)) usedImageSlots.add(box.last);

  const isLegacyRaw = !isRecord(box.prompt_spec) && Boolean(String(box.prompt ?? '').trim());
  const spec = !isLegacyRaw
    ? (isRecord(box.prompt_spec) ? normalizePromptSpec(box.prompt_spec) : createEmptyPromptSpec())
    : null;
  if (spec && !spec.shots.length) spec.shots.push(createEmptyPromptSpec().shots[0]);

  const rawLinesToAdd = [];
  const nextCast = isRecord(box.cast) ? { ...box.cast } : {};
  let specMutated = false;

  const takeAllowedSlots = (candidateSlots) => {
    const picked = [];
    for (const slot of candidateSlots) {
      if (!slot || disabledSet.has(slot)) continue;
      if (usedImageSlots.has(slot)) {
        picked.push(slot);
      } else if (usedImageSlots.size < model.MAX_REF_IMAGES) {
        usedImageSlots.add(slot);
        picked.push(slot);
      }
    }
    return picked;
  };

  // Carry bible entities that had definitions/pictures or cast links on Clip N-1
  const prevCastEntityIds = new Set(Object.values(prevBox.cast ?? {}));
  const candidateEntities = [];
  for (const item of prevPresence.entities) {
    if (item.entityId && entityById.has(item.entityId)) candidateEntities.push(entityById.get(item.entityId));
  }
  if (prevPresence.place?.entityId && prevCastEntityIds.has(prevPresence.place.entityId)) {
    const pEnt = entityById.get(prevPresence.place.entityId);
    if (pEnt) candidateEntities.push(pEnt);
  }

  for (const entity of candidateEntities) {
    if (existingBoundEntities.has(entity.id)) continue;
    const activeSlots = entityActiveSlots(entity, boxes, boxIndex).filter((s) => !disabledSet.has(s));
    const wording = entityWordingAt(entity, boxes, boxIndex);
    const shouldBindDefinition = Boolean(wording || activeSlots.length || prevCastEntityIds.has(entity.id));
    if (!shouldBindDefinition) continue;

    // Check if an existing unlinked definition in Clip N already owns this entity's slot
    const matchingDef = currPresence.promptData.definitions.find(
      (d) => d.target?.startsWith('<Subject ') && !nextCast[d.target] && d.slots.some((s) => activeSlots.includes(s)),
    );
    if (matchingDef) {
      nextCast[matchingDef.target] = entity.id;
      existingBoundEntities.add(entity.id);
      changed = true;
      continue;
    }

    const slots = takeAllowedSlots(activeSlots);
    const descText = cleanLine(wording || entity.name);
    if (!descText) continue;
    const role = entity.kind === 'place' ? 'environment' : 'appearance';
    const label = `<Subject ${nextSubjectNumber(state, { ...box, cast: nextCast }, spec)}>`;

    if (spec) {
      const hasInlineImg = model.mentions(descText).some((m) => m.kind === 'image');
      spec.subject_definitions.push({
        target: label,
        description: descText,
        sources: hasInlineImg ? [] : slots.map((slot) => ({ slot, role })),
      });
      if (spec.mode === 'base') spec.mode = 'auto';
      if (slots.length && !spec.retention_analysis.some((r) => r.target === label)) {
        spec.retention_analysis.push({
          target: label,
          shots: spec.shots.map((s, idx) => s.number ?? (idx + 1)),
          scope: '',
          relationship: 'fully_preserved',
          detail: descText,
        });
      }
      specMutated = true;
    } else {
      rawLinesToAdd.push(rawSubjectDefinitionLine(label, descText, slots, role));
    }
    nextCast[label] = entity.id;
    existingBoundEntities.add(entity.id);
    existingKeys.add(`entity:${entity.id}`);
    changed = true;
  }

  // Carry unlinked subject_definitions from Clip N-1 (when no Cast Bible link owns them)
  for (const prevDef of prevPresence.promptData.definitions) {
    if (!prevDef.target?.startsWith('<Subject ') || !prevDef.description) continue;
    if (prevBox.cast?.[prevDef.target]) continue;
    const prevSlots = prevDef.slots.filter((s) => !disabledSet.has(s));
    const key = prevSlots[0] ? `slot:${prevSlots[0]}` : `subject:${normalizeSubjectSlug(prevDef.description)}`;
    if (existingKeys.has(key)) continue;

    const slots = takeAllowedSlots(prevSlots);
    const role = prevDef.roles[0] || 'appearance';
    const label = `<Subject ${nextSubjectNumber(state, { ...box, cast: nextCast }, spec)}>`;
    if (spec) {
      const hasInlineImg = model.mentions(prevDef.description).some((m) => m.kind === 'image');
      spec.subject_definitions.push({
        target: label,
        description: prevDef.description,
        sources: hasInlineImg ? [] : slots.map((slot) => ({ slot, role })),
      });
      if (spec.mode === 'base') spec.mode = 'auto';
      specMutated = true;
    } else {
      rawLinesToAdd.push(rawSubjectDefinitionLine(label, prevDef.description, slots, role));
    }
    existingKeys.add(key);
    changed = true;
  }

  if (specMutated && spec) {
    const norm = normalizePromptSpec(spec);
    box.prompt_spec = norm;
    box.prompt = compilePromptSpec(norm);
    ensureStructuredRequires(state);
  } else if (rawLinesToAdd.length) {
    box.prompt = insertRawSubjectDefinitions(box.prompt, rawLinesToAdd);
  }

  if (Object.keys(nextCast).length > 0 && JSON.stringify(box.cast ?? null) !== JSON.stringify(nextCast)) {
    box.cast = nextCast;
    changed = true;
  }

  return { changed };
}

function formatActorList(labels) {
  if (labels.length <= 1) return labels[0] || '';
  if (labels.length === 2) return `${labels[0]} and ${labels[1]}`;
  return `${labels.slice(0, -1).join(', ')}, and ${labels.at(-1)}`;
}

function ensureSentenceStop(text) {
  const trimmed = cleanLine(text);
  if (!trimmed) return '';
  return /[.!?]$/.test(trimmed) ? trimmed : `${trimmed}.`;
}

// Quick-fix (b): Add Entrance Cue to Shot 1 (CFG=1 clean, zero camera-leak / screen-FX tokens).
export function addEntranceCueToShot1(state, boxIndex) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  const box = boxes[boxIndex];
  if (!box) return { changed: false, cue: '' };
  const analysis = analyzeClipContinuityPresence(state, boxIndex);
  if (!analysis.active || !analysis.unannounced.length) return { changed: false, cue: '' };

  const currPresence = extractClipPresence(state, boxIndex);
  const definedSubjects = new Set([
    ...currPresence.promptData.definitions
      .map((d) => d.target)
      .filter((t) => t?.startsWith('<Subject ')),
    ...[...String(state?.prompt ?? '').matchAll(SUBJECT_TAG_RE)].map((m) => m[0]),
  ]);

  const actorTokens = analysis.unannounced.map((item) => {
    const bound = (item.subjectLabels ?? []).find((lbl) => definedSubjects.has(lbl));
    return bound || item.name;
  }).filter(Boolean);
  if (!actorTokens.length) return { changed: false, cue: '' };

  const verb = actorTokens.length === 1 ? 'steps into view' : 'step into view';
  const cueSentence = `${formatActorList(actorTokens)} ${verb}.`;

  const isLegacyRaw = !isRecord(box.prompt_spec) && Boolean(String(box.prompt ?? '').trim());
  if (!isLegacyRaw) {
    const draft = isRecord(box.prompt_spec) ? normalizePromptSpec(box.prompt_spec) : createEmptyPromptSpec();
    if (!draft.shots.length) draft.shots.push(createEmptyPromptSpec().shots[0]);
    const shot1 = draft.shots[0];
    const existing = cleanLine(shot1.action_chain.primary_action);
    shot1.action_chain.primary_action = existing
      ? `${cueSentence} ${ensureSentenceStop(existing)}`
      : cueSentence;

    for (const token of actorTokens) {
      if (!token.startsWith('<Subject ')) continue;
      for (const ret of draft.retention_analysis) {
        if (ret.target === token && Array.isArray(ret.shots) && ret.shots.length && !ret.shots.includes(1)) {
          ret.shots = [1, ...ret.shots].sort((a, b) => a - b);
        }
      }
    }

    const norm = normalizePromptSpec(draft);
    box.prompt_spec = norm;
    box.prompt = compilePromptSpec(norm);
    ensureStructuredRequires(state);
    return { changed: true, cue: cueSentence };
  }

  const raw = String(box.prompt ?? '');
  const shot1Header = /(\[Shot\s+1\](?:\s*\([^)]*\))?(?:\s*\[Cut\])?\s*)/i.exec(raw);
  if (shot1Header) {
    const insertAt = shot1Header.index + shot1Header[0].length;
    box.prompt = `${raw.slice(0, insertAt)}${cueSentence} ${raw.slice(insertAt).trimStart()}`;
  } else {
    const visHeader = /^[ \t]*(?:integrated_multimodal_description|detailed_description):[ \t]*\r?\n?/m.exec(raw);
    if (visHeader) {
      const insertAt = visHeader.index + visHeader[0].length;
      box.prompt = `${raw.slice(0, insertAt)}${cueSentence} ${raw.slice(insertAt).trimStart()}`;
    } else {
      box.prompt = `${cueSentence} ${raw.trimStart()}`.trim();
    }
  }
  return { changed: true, cue: cueSentence };
}

// Quick-fix (c): Enable Scene/Cast Memory on same-scene Cut.
export function enableContinuityMemory(state, boxIndex, { mode = null } = {}) {
  const box = state?.boxes?.[boxIndex];
  if (!box) return { changed: false, mode: null };
  const targetMode = mode || preferredContinuityMemoryMode(state, boxIndex);
  const prevMode = box.memory || 'off';
  if (prevMode === targetMode) return { changed: false, mode: targetMode };
  box.memory = targetMode;
  if (targetMode === 'cast' && state?.bible && !box.schedule) {
    box.schedule = scheduleFor(box, state.bible);
  }
  return { changed: true, mode: targetMode };
}

// Quick-fix (d): Switch Join to New Scene.
export function switchJoinToNewScene(state, boxIndex, { context = 39 } = {}) {
  const box = state?.boxes?.[boxIndex];
  if (!box || boxIndex < 0) return { changed: false };
  if (model.joinKind(box) === 'new_scene') return { changed: false };
  model.setJoin(state, boxIndex, 'new_scene', box.join?.note ?? '', context);
  return { changed: true };
}

export function applyContinuityQuickFix(editor, fixId, { boxIndex = editor?.selected ?? 0, onMutated = null } = {}) {
  const state = editor?.state;
  const box = state?.boxes?.[boxIndex];
  if (!editor || !state || !box) return false;
  if ((editor.readOnly?.length ?? 0) > 0) return false;
  if (typeof editor.promptDraftsReady === 'function' && editor.promptDraftsReady() === false) return false;

  const context = editor.host?.context?.() ?? 39;
  editor.flushTyping?.();
  editor.host?.undoStep?.();

  let result = { changed: false };
  if (fixId === 'carry_place_cast') {
    result = carryPlaceAndCastFromPrevious(state, boxIndex);
  } else if (fixId === 'add_entrance_cue') {
    result = addEntranceCueToShot1(state, boxIndex);
  } else if (fixId === 'enable_memory') {
    result = enableContinuityMemory(state, boxIndex);
  } else if (fixId === 'switch_new_scene') {
    result = switchJoinToNewScene(state, boxIndex, { context });
  }

  if (!result.changed) return false;
  model.markDownstreamOutdated?.(state, box.id);
  if (editor.promptEl && editor.selected === boxIndex && !editor.pickedLayer?.()) {
    editor.promptEl.value = isRecord(box.prompt_spec)
      ? compilePromptSpec(box.prompt_spec, { carryMs: editor.promptCarryMs?.() ?? 0 })
      : String(box.prompt ?? '');
  }
  editor.commit?.();
  editor.host?.undoStep?.();
  onMutated?.(result);
  return true;
}

function presenceSignature(analysis, readOnly) {
  if (!analysis?.active || !analysis.hasContent) return 'inactive';
  return JSON.stringify([
    analysis.boxIndex,
    analysis.prevIndex,
    analysis.join,
    analysis.memory,
    readOnly,
    analysis.place.status,
    analysis.place.prev?.key ?? null,
    analysis.place.current?.key ?? null,
    analysis.carried.map((c) => [c.key, c.name]),
    analysis.entering.map((e) => [e.key, e.name, e.announced]),
    analysis.dropped.map((d) => [d.key, d.name, d.explained]),
    analysis.warnings.map((w) => [w.code, w.message]),
    analysis.fixes.map((f) => [f.id, f.label]),
  ]);
}

export function renderContinuityPresenceBar(
  container,
  editor,
  { boxIndex = editor?.selected ?? 0, layerId = null, onMutated = null } = {},
) {
  if (!container) return null;
  ensureStyle();
  const state = editor?.state;
  const readOnly = (editor?.readOnly?.length ?? 0) > 0;
  const analysis = analyzeClipContinuityPresence(state, boxIndex, { layerId });

  if (!analysis.active || !analysis.hasContent) {
    container.hidden = true;
    if (container.dataset.presenceSig !== 'inactive') {
      container.dataset.presenceSig = 'inactive';
      container.replaceChildren();
    }
    return analysis;
  }

  const sig = presenceSignature(analysis, readOnly);
  container.hidden = false;
  if (container.dataset.presenceSig === sig) return analysis;
  container.dataset.presenceSig = sig;

  const prevNum = analysis.prevIndex + 1;
  const currNum = analysis.boxIndex + 1;
  const joinLabel = analysis.join === 'cut' ? 'Same-scene Cut' : (analysis.join === 'transition' ? 'Transition' : 'Continue');

  const bar = el('div', `h3cp-bar${analysis.warnings.length ? ' has-warn' : ''}`);
  bar.setAttribute('role', 'region');
  bar.setAttribute('aria-label', `Clip ${currNum} scene continuity presence`);
  bar.dataset.joinKind = analysis.join;

  const row = el('div', 'h3cp-row');
  row.append(el('span', 'h3cp-tag', `On-set · ${joinLabel}`));

  const { place } = analysis;
  if (place.status === 'carried' && place.current) {
    const p = el('span', 'h3cp-pill is-place', `📍 ${place.current.name}`);
    p.dataset.presence = 'place-carried';
    p.title = `Same place as Clip ${prevNum}: ${place.current.name}`;
    row.append(p);
  } else if (place.status === 'changed' && place.prev && place.current) {
    const p = el('span', 'h3cp-pill is-place is-warn', `⚠ 📍 ${place.prev.name} → ${place.current.name}`);
    p.dataset.presence = 'place-changed';
    p.title = `Place changed from ${place.prev.name} (Clip ${prevNum}) to ${place.current.name} without New scene`;
    row.append(p);
  } else if (place.status === 'dropped' && place.prev) {
    const p = el('span', 'h3cp-pill is-dropped', `📍 −${place.prev.name}`);
    p.dataset.presence = 'place-dropped';
    p.title = `Place "${place.prev.name}" was on Clip ${prevNum} and is missing on Clip ${currNum}`;
    row.append(p);
  } else if (place.status === 'added' && place.current) {
    const p = el('span', 'h3cp-pill is-place', `📍 +${place.current.name}`);
    p.dataset.presence = 'place-added';
    p.title = `Place set on Clip ${currNum}: ${place.current.name}`;
    row.append(p);
  }

  for (const item of analysis.carried) {
    const pill = el('span', 'h3cp-pill is-carried', `● ${item.name}`);
    pill.dataset.presence = 'carried';
    pill.dataset.entityKey = item.key;
    pill.title = `${item.name}: carried on-set from Clip ${prevNum}`;
    row.append(pill);
  }

  for (const item of analysis.entering) {
    const pill = item.announced
      ? el('span', 'h3cp-pill is-entering', `+ ${item.name}`)
      : el('span', 'h3cp-pill is-popin', `⚠ + ${item.name}`);
    pill.dataset.presence = item.announced ? 'entering' : 'unannounced';
    pill.dataset.entityKey = item.key;
    pill.title = item.announced
      ? `${item.name}: entering in Clip ${currNum} (entrance/reveal cue found)`
      : `Unannounced pop-in: ${item.name} was not in Clip ${prevNum} and has no entrance or reveal cue`;
    row.append(pill);
  }

  for (const item of analysis.dropped) {
    const pill = el('span', `h3cp-pill is-dropped${item.explained ? '' : ' is-warn'}`, `${item.explained ? '−' : '⚠ −'} ${item.name}`);
    pill.dataset.presence = item.explained ? 'dropped' : 'dropped-warn';
    pill.dataset.entityKey = item.key;
    pill.title = item.explained
      ? `${item.name}: on-set in Clip ${prevNum}, not in Clip ${currNum}`
      : `${item.name}: on-set in Clip ${prevNum}, dropped on ${joinLabel} without an exit or camera-angle cue`;
    row.append(pill);
  }

  bar.append(row);

  if (analysis.warnings.length) {
    const warnsEl = el('div', 'h3cp-warns');
    for (const w of analysis.warnings) {
      const line = el('div', 'h3cp-warn-line', `⚠ ${w.message}`);
      line.dataset.warningCode = w.code;
      warnsEl.append(line);
    }
    bar.append(warnsEl);
  }

  if (analysis.fixes.length) {
    const fixesEl = el('div', 'h3cp-fixes');
    for (const fix of analysis.fixes) {
      const btn = el('button', 'h3cp-fix', fix.label);
      btn.type = 'button';
      btn.dataset.fix = fix.id;
      btn.title = fix.title || fix.label;
      btn.disabled = readOnly;
      btn.addEventListener('click', (event) => {
        event.preventDefault?.();
        event.stopPropagation?.();
        applyContinuityQuickFix(editor, fix.id, { boxIndex, onMutated });
      });
      fixesEl.append(btn);
    }
    bar.append(fixesEl);
  }

  container.replaceChildren(bar);
  return analysis;
}
