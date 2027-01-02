// Workspace & built-in prompt presets / visual style moodboards for H3 Continuity Studio.
// Stores and applies partial canonical `prompt_spec` shot fields (style, composition,
// camera_chain, lighting), optional workspace-stored style reference images, and optional
// per-clip LoRA overrides without overwriting subject_state, action_chain, or dialogue.

import {readPromptFields, writePromptField} from './h3c_prompt_fields.mjs?v=943fd306aba3';
import {compilePromptSpec, createEmptyPromptSpec, normalizePromptSpec} from './h3c_prompt_spec.mjs?v=14ec68931b6a';
import {buildHttpError, readJsonResponseSafe} from './h3c_copy.mjs?v=57ebc74834cd';
import {buildLoraChoiceSet, normalizeLoraName} from './h3c_lora_controls.mjs?v=a14c7870aa13';

export const PROMPT_PRESETS_URL = '/h3c/prompt-presets';
export const PROMPT_PRESETS_APPLY_URL = '/h3c/prompt-presets/apply';
export const MAX_STYLE_IMAGES = 16;
export const MAX_CLIP_LORAS = 16;

export const PRESET_CATEGORIES = Object.freeze([
  {value: 'look', label: 'Look'},
  {value: 'style', label: 'Style'},
  {value: 'lighting', label: 'Lighting'},
  {value: 'camera', label: 'Camera'},
]);

const COMPOSITION_KEYS = ['framing_id', 'shot_size', 'framing'];
const CAMERA_KEYS = [
  'movement_id', 'variant_id', 'position', 'movement', 'direction', 'speed',
  'amplitude', 'subject_followed', 'secondary_movement_id', 'secondary_variant_id',
  'secondary_movement', 'secondary_direction', 'focus', 'depth_of_field',
];
const CAMERA_MOTION_RESET_KEYS = [
  'movement_id', 'variant_id', 'movement', 'direction', 'speed', 'amplitude',
  'secondary_movement_id', 'secondary_variant_id', 'secondary_movement', 'secondary_direction',
];
const LIGHTING_KEYS = [
  'lighting', 'light_direction', 'colour_contrast', 'reflections', 'atmosphere', 'materials',
];
const IMAGE_MENTION_RE = /(?<![\w@])@(image[1-9]\d*)(?!\w)/gi;

export const BUILTIN_PROMPT_PRESETS = Object.freeze([
  Object.freeze({
    id: 'builtin:warm-golden-hour',
    title: 'Warm Golden Hour',
    category: 'look',
    description: 'Warm golden hour cinema look with amber key light and slow push-in.',
    builtin: true,
    fields: Object.freeze({
      style: 'Live-action cinema, warm amber color grade, rich natural texture',
      lighting: Object.freeze({
        lighting: 'Warm golden hour key, soft bounced fill, rim highlight',
        light_direction: 'Low warm directional backlight',
        atmosphere: 'Soft golden haze',
      }),
      camera_chain: Object.freeze({
        movement_id: 'move-push-pull',
        movement: 'Push in',
        speed: 'slow',
        depth_of_field: 'Shallow depth of field',
      }),
    }),
    style_images: Object.freeze([]),
    clip_loras: Object.freeze([]),
  }),
  Object.freeze({
    id: 'builtin:crisp-studio-product',
    title: 'Crisp Studio Product',
    category: 'look',
    description: 'Clean commercial digital look with soft even studio lighting and gentle orbit.',
    builtin: true,
    fields: Object.freeze({
      style: 'Modern digital',
      composition: Object.freeze({
        shot_size: 'Medium close-up',
        framing: 'Centered hero composition with clean studio backdrop',
      }),
      lighting: Object.freeze({
        lighting: 'Soft even key',
        colour_contrast: 'Clean neutral contrast with crisp specular highlights',
        reflections: 'Controlled softbox reflections',
      }),
      camera_chain: Object.freeze({
        movement_id: 'move-orbit-360',
        movement: 'Orbit',
        speed: 'slow',
        depth_of_field: 'Crisp focus on subject with softly separated background',
      }),
    }),
    style_images: Object.freeze([]),
    clip_loras: Object.freeze([]),
  }),
  Object.freeze({
    id: 'builtin:handheld-documentary',
    title: 'Handheld Documentary',
    category: 'look',
    description: 'Natural live-action realism with daylight lighting and organic handheld motion.',
    builtin: true,
    fields: Object.freeze({
      style: 'Live-action',
      lighting: Object.freeze({
        lighting: 'Natural daylight',
        colour_contrast: 'True-to-life documentary tones',
      }),
      camera_chain: Object.freeze({
        movement_id: 'move-handheld',
        movement: 'Handheld',
        amplitude: 'small',
        focus: 'Natural reactive focus',
      }),
    }),
    style_images: Object.freeze([]),
    clip_loras: Object.freeze([]),
  }),
  Object.freeze({
    id: 'builtin:moody-neon-noir',
    title: 'Moody Neon Noir',
    category: 'lighting',
    description: 'High-contrast nocturnal look with side key lighting and wet surface reflections.',
    builtin: true,
    fields: Object.freeze({
      style: 'Neo-noir live-action cinematography, deep shadows, crisp nocturnal detail',
      lighting: Object.freeze({
        lighting: 'Side light',
        colour_contrast: 'High contrast cool shadows and warm neon accents',
        reflections: 'Glossy wet reflections',
        atmosphere: 'Light nocturnal mist',
      }),
    }),
    style_images: Object.freeze([]),
    clip_loras: Object.freeze([]),
  }),
  Object.freeze({
    id: 'builtin:locked-dialogue-frame',
    title: 'Locked Dialogue Frame',
    category: 'camera',
    description: 'Eye-level over-the-shoulder framing with a locked-off camera and shallow focus.',
    builtin: true,
    fields: Object.freeze({
      composition: Object.freeze({
        shot_size: 'Medium close-up',
        framing: 'Over-the-shoulder framing with balanced eyeline',
      }),
      camera_chain: Object.freeze({
        movement_id: 'move-static',
        movement: 'Static',
        depth_of_field: 'Shallow depth of field isolating the speaker',
      }),
    }),
    style_images: Object.freeze([]),
    clip_loras: Object.freeze([]),
  }),
]);

export function promptPresetMediaUrl(presetId, filename) {
  if (!presetId || !filename) return '';
  return `/h3c/prompt-presets/${encodeURIComponent(String(presetId))}/media/${encodeURIComponent(String(filename))}`;
}

function cleanStr(value) {
  return typeof value === 'string' ? value.trim() : '';
}

function cleanSubdict(raw, keys) {
  if (!raw || typeof raw !== 'object') return null;
  const out = {};
  for (const key of keys) {
    const val = cleanStr(raw[key]);
    if (val) out[key] = val;
  }
  return Object.keys(out).length ? out : null;
}

export function normalizePresetFields(fields) {
  if (!fields || typeof fields !== 'object') return {};
  const out = {};
  const style = cleanStr(fields.style);
  if (style) out.style = style;
  const composition = cleanSubdict(fields.composition, COMPOSITION_KEYS);
  if (composition) out.composition = composition;
  const camera_chain = cleanSubdict(fields.camera_chain, CAMERA_KEYS);
  if (camera_chain) out.camera_chain = camera_chain;
  const lighting = cleanSubdict(fields.lighting, LIGHTING_KEYS);
  if (lighting) out.lighting = lighting;
  return out;
}

export function normalizePresetClipLoras(raw) {
  if (!Array.isArray(raw)) return [];
  const out = [];
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue;
    const name = cleanStr(item.name);
    if (!name || name === 'None') continue;
    const sm = typeof item.strength_model !== 'boolean' && Number.isFinite(Number(item.strength_model))
      ? Number(item.strength_model) : 1.0;
    const hasClip = item.strength_clip !== undefined && item.strength_clip !== null && item.strength_clip !== ''
      && typeof item.strength_clip !== 'boolean' && Number.isFinite(Number(item.strength_clip));
    out.push({
      name,
      strength_model: sm,
      ...(hasClip ? {strength_clip: Number(item.strength_clip)} : {}),
      enabled: item.enabled === false ? false : true,
    });
    if (out.length >= MAX_CLIP_LORAS) break;
  }
  return out;
}

export function normalizePresetStyleImages(raw) {
  if (!Array.isArray(raw)) return [];
  const out = [];
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue;
    const filename = cleanStr(item.filename);
    const file = item.file && typeof item.file === 'object' ? item.file : null;
    if (!filename && !cleanStr(file?.filename)) continue;
    const entry = {};
    if (filename) entry.filename = filename;
    if (cleanStr(item.original_filename)) entry.original_filename = cleanStr(item.original_filename);
    if (cleanStr(item.title)) entry.title = cleanStr(item.title);
    if (cleanStr(item.slot_hint || item.slot)) entry.slot_hint = cleanStr(item.slot_hint || item.slot);
    if (cleanStr(item.media_url)) entry.media_url = cleanStr(item.media_url);
    if (file) {
      entry.file = {
        filename: cleanStr(file.filename),
        subfolder: cleanStr(file.subfolder),
        type: cleanStr(file.type) || 'input',
      };
    }
    out.push(entry);
    if (out.length >= MAX_STYLE_IMAGES) break;
  }
  return out;
}

export function extractClipLorasFromClip(box) {
  return normalizePresetClipLoras(box?.lora_overrides);
}

export function extractStyleImagesFromClip(video, pictures = []) {
  const list = Array.isArray(pictures) ? pictures.filter(p => p && typeof p === 'object' && p.slot && p.file?.filename) : [];
  if (!list.length) return {matched: [], available: []};
  const mentioned = new Set();
  const texts = [String(video?.prompt ?? '')];
  if (video?.prompt_spec && typeof video.prompt_spec === 'object') {
    try {
      texts.push(compilePromptSpec(normalizePromptSpec(video.prompt_spec)));
    } catch {
      // ignore malformed spec
    }
  }
  for (const text of texts) {
    IMAGE_MENTION_RE.lastIndex = 0;
    let m;
    while ((m = IMAGE_MENTION_RE.exec(text)) !== null) {
      mentioned.add(m[1].toLowerCase());
    }
  }
  for (const slotKey of [video?.first, video?.last]) {
    if (typeof slotKey === 'string' && slotKey.trim()) mentioned.add(slotKey.trim().toLowerCase());
  }
  const available = list.slice(0, MAX_STYLE_IMAGES).map(pic => ({
    slot: pic.slot,
    slot_hint: pic.slot,
    title: cleanStr(pic.title) || cleanStr(pic.file.filename) || pic.slot,
    file: {
      filename: cleanStr(pic.file.filename),
      subfolder: cleanStr(pic.file.subfolder),
      type: cleanStr(pic.file.type) || 'input',
    },
  }));
  const matched = available.filter(pic => mentioned.has(pic.slot.toLowerCase()));
  return {matched, available};
}

export function findMissingPresetLoras(clipLoras, installedLoras) {
  if (!Array.isArray(clipLoras) || !clipLoras.length || !Array.isArray(installedLoras)) return [];
  const installedSet = buildLoraChoiceSet(installedLoras);
  const missing = [];
  const seen = new Set();
  for (const item of clipLoras) {
    const name = cleanStr(item?.name);
    if (!name) continue;
    const norm = normalizeLoraName(name);
    if (!installedSet.has(norm) && !seen.has(norm)) {
      seen.add(norm);
      missing.push(name);
    }
  }
  return missing;
}

export function applyPresetLorasToBox(box, clipLoras, {installedLoras = null} = {}) {
  if (!box || typeof box !== 'object') return {changed: false, missingLoras: []};
  const normalized = normalizePresetClipLoras(clipLoras);
  if (!normalized.length) return {changed: false, missingLoras: []};
  const prevSig = JSON.stringify(normalizePresetClipLoras(box.lora_overrides));
  const nextSig = JSON.stringify(normalized);
  box.lora_overrides = normalized.map(item => ({...item}));
  const missingLoras = installedLoras ? findMissingPresetLoras(normalized, installedLoras) : [];
  return {changed: prevSig !== nextSig, missingLoras};
}

function remapImageMentions(text, lowerMap) {
  if (typeof text !== 'string' || !text || !lowerMap.size) return text;
  return text.replace(IMAGE_MENTION_RE, (full, slot) => {
    const mapped = lowerMap.get(String(slot).toLowerCase());
    return mapped ? `@${mapped}` : full;
  });
}

export function remapPresetFieldsSlots(fields, slotRemap) {
  if (!fields || typeof fields !== 'object') return {};
  if (!slotRemap || typeof slotRemap !== 'object') return structuredClone(fields);
  const lowerMap = new Map(
    Object.entries(slotRemap)
      .filter(([k, v]) => cleanStr(k) && cleanStr(v))
      .map(([k, v]) => [cleanStr(k).toLowerCase(), cleanStr(v)]),
  );
  if (!lowerMap.size) return structuredClone(fields);
  const out = structuredClone(fields);
  if (typeof out.style === 'string') out.style = remapImageMentions(out.style, lowerMap);
  for (const group of ['composition', 'camera_chain', 'lighting']) {
    if (out[group] && typeof out[group] === 'object') {
      for (const [key, val] of Object.entries(out[group])) {
        if (typeof val === 'string') out[group][key] = remapImageMentions(val, lowerMap);
      }
    }
  }
  return out;
}

export function presetFieldBadges(fields, preset = null) {
  const f = fields && typeof fields === 'object' ? fields : {};
  const parts = [];
  if (cleanStr(f.style)) parts.push('Style');
  if (f.lighting && Object.values(f.lighting).some(v => cleanStr(v))) parts.push('Lighting');
  if (f.camera_chain && Object.values(f.camera_chain).some(v => cleanStr(v))) parts.push('Camera');
  if (f.composition && Object.values(f.composition).some(v => cleanStr(v))) parts.push('Framing');
  const imgCount = Array.isArray(preset?.style_images) ? preset.style_images.length : 0;
  const loraCount = Array.isArray(preset?.clip_loras) ? preset.clip_loras.length : 0;
  if (imgCount > 0) parts.push(`${imgCount} ${imgCount === 1 ? 'ref' : 'refs'}`);
  if (loraCount > 0) parts.push(`${loraCount} ${loraCount === 1 ? 'LoRA' : 'LoRAs'}`);
  return parts.join(' + ') || 'Look';
}

export function filterPresets(presets, {q = '', scope = 'all', category = ''} = {}) {
  const needle = cleanStr(q).toLowerCase();
  const cleanScope = cleanStr(scope).toLowerCase() || 'all';
  const cleanCat = cleanStr(category).toLowerCase();
  return (presets ?? []).filter(preset => {
    if (!preset || typeof preset !== 'object') return false;
    const isBuiltin = Boolean(preset.builtin);
    if (cleanScope === 'workspace' && isBuiltin) return false;
    if (cleanScope === 'builtin' && !isBuiltin) return false;
    if (cleanCat && String(preset.category || 'look').toLowerCase() !== cleanCat) return false;
    if (!needle) return true;
    const f = preset.fields ?? {};
    const parts = [
      preset.title ?? '',
      preset.category ?? '',
      preset.description ?? '',
      presetFieldBadges(f, preset),
      f.style ?? '',
      ...Object.values(f.composition ?? {}),
      ...Object.values(f.camera_chain ?? {}),
      ...Object.values(f.lighting ?? {}),
      ...(Array.isArray(preset.style_images) ? preset.style_images.flatMap(i => [i?.title ?? '', i?.original_filename ?? '']) : []),
      ...(Array.isArray(preset.clip_loras) ? preset.clip_loras.map(l => l?.name ?? '') : []),
    ];
    return parts.join(' ').toLowerCase().includes(needle);
  });
}

export function extractPresetFieldsFromClip(video, {shotIndex = 0, tags = [], include = null} = {}) {
  const allow = include ? new Set(include) : null;
  const want = group => !allow || allow.has(group);
  const raw = {};
  if (video?.prompt_spec && typeof video.prompt_spec === 'object') {
    const spec = normalizePromptSpec(video.prompt_spec);
    const shot = spec.shots[shotIndex] ?? spec.shots[0];
    if (shot) {
      if (want('style')) {
        const styleVal = cleanStr(shot.style) || cleanStr(spec.style);
        if (styleVal) raw.style = styleVal;
      }
      if (want('composition')) raw.composition = shot.composition;
      if (want('camera_chain')) raw.camera_chain = shot.camera_chain;
      if (want('lighting')) raw.lighting = shot.lighting;
    }
    return normalizePresetFields(raw);
  }
  const source = String(video?.prompt ?? '');
  if (!source.trim()) return {};
  const parsed = readPromptFields(source, {tags});
  const shotNum = shotIndex + 1;
  const cues = parsed.sections
    .filter(s => s.key === 'detailed_description' || s.key === 'integrated_multimodal_description')
    .flatMap(s => s.entries)
    .filter(e => e.kind === 'cue' && (e.shot === shotNum || (shotNum === 1 && !e.shot)));
  const getCue = key => cleanStr(cues.find(e => e.value?.key === key)?.value?.text);
  if (want('style')) {
    const s = getCue('style');
    if (s) raw.style = s;
  }
  if (want('composition')) {
    raw.composition = {
      shot_size: getCue('shot_size'),
      framing: getCue('composition'),
    };
  }
  if (want('camera_chain')) {
    raw.camera_chain = {
      position: getCue('camera_position'),
      movement: getCue('camera_movement'),
      direction: getCue('camera_direction'),
      speed: getCue('camera_speed').toLowerCase(),
      amplitude: getCue('camera_amplitude').toLowerCase(),
      subject_followed: getCue('camera_subject'),
      focus: getCue('focus'),
      depth_of_field: getCue('depth_of_field'),
    };
  }
  if (want('lighting')) {
    raw.lighting = {
      lighting: getCue('lighting'),
      light_direction: getCue('light_direction'),
      colour_contrast: getCue('colour_contrast'),
      reflections: getCue('reflections'),
      atmosphere: getCue('atmosphere'),
      materials: getCue('materials'),
    };
  }
  return normalizePresetFields(raw);
}

// Merge ONLY the look keys defined in `preset.fields` into `spec.shots[shotIndex]`.
// Never overwrites subject_state, action_chain, or dialogue.
export function applyPresetToSpec(spec, preset, {shotIndex = 0} = {}) {
  const base = spec && typeof spec === 'object' ? normalizePromptSpec(spec) : createEmptyPromptSpec();
  const fields = preset?.fields && typeof preset.fields === 'object' ? preset.fields : {};
  const idx = Math.max(0, Math.min(shotIndex, base.shots.length - 1));
  const shot = base.shots[idx];
  if (!shot) return base;

  if (typeof fields.style === 'string' && fields.style.trim()) {
    const nextStyle = fields.style.trim();
    shot.style = nextStyle;
    base.style = base.shots.length <= 1 ? nextStyle : '';
  }
  if (fields.composition && typeof fields.composition === 'object') {
    const overridesFraming = Boolean(cleanStr(fields.composition.shot_size) || cleanStr(fields.composition.framing));
    if (overridesFraming && !cleanStr(fields.composition.framing_id)) {
      shot.composition.framing_id = '';
    }
    for (const key of COMPOSITION_KEYS) {
      const val = cleanStr(fields.composition[key]);
      if (val) shot.composition[key] = val;
    }
  }
  if (fields.camera_chain && typeof fields.camera_chain === 'object') {
    const overridesPrimaryMotion = Boolean(
      cleanStr(fields.camera_chain.movement) || cleanStr(fields.camera_chain.movement_id),
    );
    if (overridesPrimaryMotion) {
      for (const key of CAMERA_MOTION_RESET_KEYS) {
        shot.camera_chain[key] = '';
      }
    }
    for (const key of CAMERA_KEYS) {
      const val = cleanStr(fields.camera_chain[key]);
      if (val) shot.camera_chain[key] = val;
    }
  }
  if (fields.lighting && typeof fields.lighting === 'object') {
    for (const key of LIGHTING_KEYS) {
      const val = cleanStr(fields.lighting[key]);
      if (val) shot.lighting[key] = val;
    }
  }
  return normalizePromptSpec(base);
}

const LEGACY_CUE_MAP = [
  ['style', f => cleanStr(f.style)],
  ['shot_size', f => cleanStr(f.composition?.shot_size)],
  ['composition', f => cleanStr(f.composition?.framing)],
  ['camera_position', f => cleanStr(f.camera_chain?.position)],
  ['camera_movement', f => cleanStr(f.camera_chain?.movement)],
  ['camera_direction', f => cleanStr(f.camera_chain?.direction)],
  ['camera_speed', f => {
    const s = cleanStr(f.camera_chain?.speed);
    return s ? s[0].toUpperCase() + s.slice(1).toLowerCase() : '';
  }],
  ['camera_amplitude', f => {
    const a = cleanStr(f.camera_chain?.amplitude);
    return a ? a[0].toUpperCase() + a.slice(1).toLowerCase() : '';
  }],
  ['camera_subject', f => cleanStr(f.camera_chain?.subject_followed)],
  ['focus', f => cleanStr(f.camera_chain?.focus)],
  ['depth_of_field', f => cleanStr(f.camera_chain?.depth_of_field)],
  ['lighting', f => cleanStr(f.lighting?.lighting)],
  ['light_direction', f => cleanStr(f.lighting?.light_direction)],
  ['colour_contrast', f => cleanStr(f.lighting?.colour_contrast)],
  ['reflections', f => cleanStr(f.lighting?.reflections)],
  ['atmosphere', f => cleanStr(f.lighting?.atmosphere)],
  ['materials', f => cleanStr(f.lighting?.materials)],
];

// Non-destructively update only the cues defined in `preset.fields` on a legacy raw text prompt.
// Leaves narrative prose, action cues, and dialogue lines untouched.
export function applyPresetToLegacyPrompt(rawPrompt, preset, {shot = 1, tags = []} = {}) {
  const fields = preset?.fields && typeof preset.fields === 'object' ? preset.fields : {};
  let next = String(rawPrompt ?? '');
  for (const [cueKey, getter] of LEGACY_CUE_MAP) {
    const text = getter(fields);
    if (!text) continue;
    const parsed = readPromptFields(next, {tags});
    const visual = parsed.sections.some(s => s.key === 'detailed_description')
      || (parsed.sections.some(s => ['subject_definitions', 'summary', 'retention_analysis'].includes(s.key))
        && !parsed.sections.some(s => s.key === 'integrated_multimodal_description'))
      ? 'detailed_description' : 'integrated_multimodal_description';
    const shotEntries = parsed.sections.filter(s => s.key === visual).flatMap(s => s.entries);
    const existing = shotEntries.find(e => e.kind === 'cue' && e.shot === shot && e.value?.key === cueKey) ?? null;
    next = writePromptField(next, {
      expectedSource: next,
      section: visual,
      kind: 'cue',
      shot,
      entry: existing,
      value: {key: cueKey, text, index: null},
    }, {tags});
  }
  return next;
}

export async function fetchPromptPresets(fetchImpl, {q = '', category = '', scope = 'all'} = {}) {
  if (typeof fetchImpl !== 'function') {
    return {
      ok: true,
      presets: filterPresets(BUILTIN_PROMPT_PRESETS.map(p => structuredClone(p)), {q, category, scope}),
      offline: true,
    };
  }
  const params = new URLSearchParams();
  if (q) params.set('q', q);
  if (category) params.set('category', category);
  if (scope && scope !== 'all') params.set('scope', scope);
  const url = params.toString() ? `${PROMPT_PRESETS_URL}?${params}` : PROMPT_PRESETS_URL;
  const response = await fetchImpl(url, {method: 'GET'});
  const {data, rawText} = await readJsonResponseSafe(response);
  if (!response.ok || data?.ok === false) {
    throw buildHttpError(response, {data, rawText, fallback: 'Could not load prompt presets.'});
  }
  return data;
}

export async function savePromptPreset(fetchImpl, payload) {
  if (typeof fetchImpl !== 'function') {
    throw new Error('Saving workspace presets is unavailable while ComfyUI is offline. Start ComfyUI and try again.');
  }
  const hasId = typeof payload?.id === 'string' && payload.id.trim().length > 0;
  const url = hasId ? `${PROMPT_PRESETS_URL}/${encodeURIComponent(payload.id.trim())}` : PROMPT_PRESETS_URL;
  const body = {
    title: payload.title,
    category: payload.category || 'look',
    description: payload.description || '',
  };
  if (payload?.fields !== undefined) {
    body.fields = payload.fields;
  } else if (!hasId) {
    body.fields = {};
  }
  if (Array.isArray(payload?.style_images)) body.style_images = payload.style_images;
  if (Array.isArray(payload?.clip_loras)) body.clip_loras = payload.clip_loras;
  const response = await fetchImpl(url, {
    method: hasId ? 'PUT' : 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body),
  });
  const {data, rawText} = await readJsonResponseSafe(response);
  if (!response.ok || data?.ok === false) {
    throw buildHttpError(response, {data, rawText, fallback: 'Could not save prompt preset.'});
  }
  return data;
}

export async function applyPromptPresetMedia(fetchImpl, {presetId, timeline, boxIds = null} = {}) {
  if (typeof fetchImpl !== 'function') {
    throw new Error('Importing moodboard style images is unavailable while ComfyUI is offline. Start ComfyUI and try again.');
  }
  const body = {
    preset_id: String(presetId ?? '').trim(),
    timeline: timeline ?? {},
  };
  if (Array.isArray(boxIds)) body.box_ids = boxIds;
  const response = await fetchImpl(PROMPT_PRESETS_APPLY_URL, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body),
  });
  const {data, rawText} = await readJsonResponseSafe(response);
  if (!response.ok || data?.ok === false) {
    throw buildHttpError(response, {data, rawText, fallback: 'Could not import moodboard style images.'});
  }
  return data;
}

export async function deletePromptPreset(fetchImpl, presetId) {
  if (typeof fetchImpl !== 'function') {
    throw new Error('Deleting workspace presets is unavailable while ComfyUI is offline. Start ComfyUI and try again.');
  }
  const response = await fetchImpl(`${PROMPT_PRESETS_URL}/${encodeURIComponent(String(presetId))}`, {
    method: 'DELETE',
  });
  const {data, rawText} = await readJsonResponseSafe(response);
  if (!response.ok || data?.ok === false) {
    throw buildHttpError(response, {data, rawText, fallback: 'Could not delete prompt preset.'});
  }
  return data;
}
