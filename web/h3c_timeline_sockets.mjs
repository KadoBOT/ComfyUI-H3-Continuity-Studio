// Progressive disclosure for optional canvas sockets on H3C_Timeline nodes.
// Unconnected optional sockets are collapsed by default so new creators see core
// model and continuity sockets first; connected sockets always stay visible.

const SINGLE_OPTIONAL_SOCKETS = new Set([
  'still_recipe',
  'still_image',
  'story',
  'text_generator',
  'trigger_words',
]);

const AUTOGROW_OPTIONAL_GROUPS = [
  { group: 'images', prefix: 'images.', slotPattern: /^images\.image\d+$/ },
  { group: 'audios', prefix: 'audios.', slotPattern: /^audios\.audio\d+$/ },
  { group: 'videos', prefix: 'videos.', slotPattern: /^videos\.video\d+$/ },
  { group: 'video_audios', prefix: 'video_audios.', slotPattern: /^video_audios\.video_audio\d+$/ },
];

const OPTIONAL_ORDER = [
  'images',
  'audios',
  'videos',
  'video_audios',
  'still_recipe',
  'still_image',
  'story',
  'text_generator',
  'trigger_words',
];

export function optionalSocketGroup(input) {
  const name = typeof input === 'string' ? input : input?.name;
  if (!name) return null;
  if (SINGLE_OPTIONAL_SOCKETS.has(name)) return name;
  for (const entry of AUTOGROW_OPTIONAL_GROUPS) {
    if (name === entry.group || entry.slotPattern.test(name)) return entry.group;
  }
  return null;
}

export function isOptionalCanvasSocket(input) {
  if (!input || input.widget != null) return false;
  return optionalSocketGroup(input) !== null;
}

function optionalSortKey(slot) {
  const group = optionalSocketGroup(slot);
  const groupIndex = OPTIONAL_ORDER.indexOf(group);
  const numMatch = /(\d+)$/.exec(slot?.name ?? '');
  return [groupIndex === -1 ? 999 : groupIndex, numMatch ? Number(numMatch[1]) : 0, slot?.name ?? ''];
}

function compareSlots(a, b) {
  const ka = optionalSortKey(a);
  const kb = optionalSortKey(b);
  if (ka[0] !== kb[0]) return ka[0] - kb[0];
  if (ka[1] !== kb[1]) return ka[1] - kb[1];
  return ka[2].localeCompare(kb[2]);
}

function cloneSlotDescriptor(slot) {
  const copy = {
    name: slot.name,
    type: slot.type,
  };
  if (slot.shape !== undefined) copy.shape = slot.shape;
  if (slot.localized_name !== undefined) copy.localized_name = slot.localized_name;
  if (slot.label !== undefined) copy.label = slot.label;
  if (slot.dir !== undefined) copy.dir = slot.dir;
  if (slot.group !== undefined) copy.group = slot.group;
  return copy;
}

function restoreSlot(node, slot) {
  const extra = {};
  if (slot.shape !== undefined) extra.shape = slot.shape;
  if (slot.localized_name !== undefined) extra.localized_name = slot.localized_name;
  if (slot.label !== undefined) extra.label = slot.label;
  if (slot.dir !== undefined) extra.dir = slot.dir;
  if (slot.group !== undefined) extra.group = slot.group;
  if (typeof node.addInput === 'function') {
    node.addInput(slot.name, slot.type, extra);
  } else {
    node.inputs.push({ ...slot, link: null });
  }
}

export function hasCollapsedOptionalSockets(node) {
  return Array.isArray(node?._h3cCollapsedOptionalInputs) && node._h3cCollapsedOptionalInputs.length > 0;
}

export function optionalSocketsExpanded(node) {
  return Boolean(node?.properties?.h3c_show_optional_sockets);
}

export function revealOptionalSocket(node, socketName) {
  const group = optionalSocketGroup(socketName);
  if (!node || !Array.isArray(node.inputs) || !group) {
    return { revealed: 0, alreadyVisible: false, group: null };
  }
  node._h3cCollapsedOptionalInputs ??= [];
  node._h3cRevealedOptionalSockets ??= new Set();
  node._h3cRevealedOptionalSockets.add(group);

  const existing = new Set(node.inputs.map((input) => input.name));
  const alreadyPresent = node.inputs.some((input) => optionalSocketGroup(input) === group);
  const matching = [];
  const remaining = [];
  for (const slot of node._h3cCollapsedOptionalInputs) {
    if (optionalSocketGroup(slot) === group) matching.push(slot);
    else remaining.push(slot);
  }
  matching.sort(compareSlots);
  node._h3cCollapsedOptionalInputs = remaining;

  let revealed = 0;
  for (const slot of matching) {
    if (existing.has(slot.name)) continue;
    restoreSlot(node, slot);
    existing.add(slot.name);
    revealed += 1;
  }
  return {
    revealed,
    alreadyVisible: alreadyPresent || revealed > 0,
    group,
  };
}

export function syncOptionalSockets(node, { expanded = optionalSocketsExpanded(node) } = {}) {
  if (!node || !Array.isArray(node.inputs)) return { collapsed: 0, restored: 0 };
  node._h3cCollapsedOptionalInputs ??= [];

  if (expanded) {
    if (!node._h3cCollapsedOptionalInputs.length) return { collapsed: 0, restored: 0 };
    const existing = new Set(node.inputs.map((input) => input.name));
    const toRestore = [...node._h3cCollapsedOptionalInputs]
      .filter((slot) => !existing.has(slot.name))
      .sort(compareSlots);
    node._h3cCollapsedOptionalInputs = [];
    let restored = 0;
    for (const slot of toRestore) {
      restoreSlot(node, slot);
      restored += 1;
    }
    return { collapsed: 0, restored };
  }

  // Keep any Autogrow group visible when at least one slot in that group is connected,
  // and keep any socket group explicitly revealed via revealOptionalSocket().
  const keptGroups = new Set(node._h3cRevealedOptionalSockets ?? []);
  for (const input of node.inputs) {
    if (input.link != null) {
      const group = optionalSocketGroup(input);
      if (group) keptGroups.add(group);
    }
  }

  const removable = [];
  for (let index = 0; index < node.inputs.length; index += 1) {
    const input = node.inputs[index];
    if (!isOptionalCanvasSocket(input)) continue;
    if (input.link != null) continue;
    const group = optionalSocketGroup(input);
    if (group && keptGroups.has(group)) continue;
    removable.push({ index, descriptor: cloneSlotDescriptor(input) });
  }

  if (!removable.length) return { collapsed: 0, restored: 0 };

  const stashedByName = new Map(node._h3cCollapsedOptionalInputs.map((slot) => [slot.name, slot]));
  for (const { descriptor } of removable) {
    stashedByName.set(descriptor.name, descriptor);
  }
  node._h3cCollapsedOptionalInputs = [...stashedByName.values()].sort(compareSlots);

  for (let i = removable.length - 1; i >= 0; i -= 1) {
    const { index } = removable[i];
    if (typeof node.removeInput === 'function') {
      node.removeInput(index);
    } else {
      node.inputs.splice(index, 1);
    }
  }

  return { collapsed: removable.length, restored: 0 };
}

export function setOptionalSocketsExpanded(node, expanded) {
  if (!node) return { collapsed: 0, restored: 0 };
  node.properties ??= {};
  const next = Boolean(expanded);
  node.properties.h3c_show_optional_sockets = next;
  if (!next && node._h3cRevealedOptionalSockets instanceof Set) {
    node._h3cRevealedOptionalSockets.clear();
  }
  return syncOptionalSockets(node, { expanded: next });
}

const NODE_MODE_MUTED = 2;
const NODE_MODE_BYPASSED = 4;
const STRING_PRIMITIVE_TYPES = new Set([
  'PrimitiveString',
  'PrimitiveStringMultiline',
  'String',
  'Text',
  'Text Multiline',
]);
const TRIGGER_WIDGET_NAMES = new Set([
  'trigger_words',
  'filtered_trigger_words',
  'value',
  'string',
  'text',
]);

function linkById(graph, id) {
  const links = graph?.links;
  return links?.get?.(id) ?? links?.[id] ?? null;
}

function resolveDeliveringOrigin(graph, link, depth = 0) {
  if (!graph || !link || depth > 16) return null;
  const origin = graph.getNodeById?.(link.origin_id);
  if (!origin) return null;
  if (origin.mode === NODE_MODE_MUTED) return null;
  if (origin.mode !== NODE_MODE_BYPASSED) return { node: origin, slot: link.origin_slot };
  const outType = origin.outputs?.[link.origin_slot]?.type;
  const passInput = origin.inputs?.find((slot) => slot.link != null && (outType == null || slot.type === outType));
  const next = passInput ? linkById(graph, passInput.link) : null;
  return next ? resolveDeliveringOrigin(graph, next, depth + 1) : null;
}

function isWidgetLinked(node, widgetName) {
  return Boolean(node?.inputs?.some((slot) => (slot.name === widgetName || slot.widget?.name === widgetName) && slot.link != null));
}

function readStaticTriggerString(origin, originSlot) {
  if (!origin || !Array.isArray(origin.widgets) || !origin.widgets.length) return '';
  const outName = String(origin.outputs?.[originSlot]?.name ?? '').trim();
  if (outName) {
    const exact = origin.widgets.find((w) => w?.name === outName && typeof w.value === 'string' && !isWidgetLinked(origin, w.name));
    if (exact) return exact.value.trim();
  }
  const nodeType = String(origin.comfyClass || origin.type || '');
  const isPrimitive = STRING_PRIMITIVE_TYPES.has(nodeType);
  if (isPrimitive) {
    const prim = origin.widgets.find((w) => TRIGGER_WIDGET_NAMES.has(w?.name) && typeof w.value === 'string' && !isWidgetLinked(origin, w.name))
      ?? origin.widgets.find((w) => typeof w?.value === 'string' && !isWidgetLinked(origin, w.name));
    if (prim) return prim.value.trim();
  }
  const explicit = origin.widgets.find(
    (w) => (w?.name === 'trigger_words' || w?.name === 'filtered_trigger_words')
      && typeof w.value === 'string'
      && !isWidgetLinked(origin, w.name)
  );
  return explicit ? explicit.value.trim() : '';
}

function readLastRenderedTriggerWords(status, boxId = null) {
  if (!status || typeof status !== 'object') return '';
  if (typeof status.settings?.trigger_words === 'string' && status.settings.trigger_words.trim()) {
    return status.settings.trigger_words.trim();
  }
  const boxes = Array.isArray(status.boxes) ? status.boxes : [];
  if (boxId != null) {
    const current = boxes.find((b) => b?.id === boxId);
    const val = current?.trigger_words ?? current?.settings?.trigger_words;
    if (typeof val === 'string' && val.trim()) return val.trim();
  }
  for (const box of boxes) {
    const val = box?.trigger_words ?? box?.settings?.trigger_words;
    if (typeof val === 'string' && val.trim()) return val.trim();
  }
  return '';
}

export function resolveTriggerWords(node, { status = null, boxId = null } = {}) {
  const input = node?.inputs?.find((slot) => slot?.name === 'trigger_words');
  if (input?.link == null) {
    return { wired: false, sourceTitle: '', tokens: '', tokensSource: null };
  }
  const link = linkById(node.graph, input.link);
  const resolved = resolveDeliveringOrigin(node.graph, link);
  if (!resolved) {
    return { wired: false, sourceTitle: '', tokens: '', tokensSource: null };
  }
  const { node: origin, slot: originSlot } = resolved;
  const sourceTitle = String(origin.title || origin.comfyClass || origin.type || '').trim();
  const staticTokens = readStaticTriggerString(origin, originSlot);
  if (staticTokens) {
    return { wired: true, sourceTitle, tokens: staticTokens, tokensSource: 'static' };
  }
  const lastRendered = readLastRenderedTriggerWords(status, boxId);
  if (lastRendered) {
    return { wired: true, sourceTitle, tokens: lastRendered, tokensSource: 'last_rendered' };
  }
  return { wired: true, sourceTitle, tokens: '', tokensSource: 'runtime' };
}

export function formatTriggerWordsNotice(info) {
  if (!info || !info.wired) {
    return { visible: false, signature: 'hidden' };
  }
  const sourceTitle = String(info.sourceTitle ?? '').trim();
  const tokens = String(info.tokens ?? '').trim();
  const tokensSource = info.tokensSource ?? (tokens ? 'static' : 'runtime');
  const lead = sourceTitle ? 'Wired from ' : 'Wired on node';
  const tokensPrefix = tokens ? (tokensSource === 'last_rendered' ? ' (last rendered: ' : ': ') : '';
  const tokensSuffix = tokens && tokensSource === 'last_rendered' ? ')' : '';
  const tail = ' — injected at render time without changing saved Timeline JSON.';
  const signature = `shown|${sourceTitle}|${tokensSource}|${tokens}`;
  return {
    visible: true,
    lead,
    sourceTitle,
    tokensPrefix,
    tokens,
    tokensSuffix,
    tail,
    signature,
  };
}

function hasNonEmptyString(value) {
  return typeof value === 'string' && value.trim().length > 0;
}

function hasNonEmptyArray(value) {
  return Array.isArray(value) && value.length > 0;
}

function hasNonEmptyObject(value) {
  return Boolean(value && typeof value === 'object' && !Array.isArray(value) && Object.keys(value).length > 0);
}

export const REFERENCE_SOCKET_GROUPS = Object.freeze([
  'images',
  'audios',
  'videos',
  'video_audios',
]);

export function isCanvasWiredRef(ref) {
  return Boolean(ref && !ref.refmod && !ref.studio && !ref.audioClip && !ref.voiceClip && !ref.problem);
}

export function unwiredReferenceGroups(connected) {
  const src = connected && typeof connected === 'object' ? connected : {};
  return REFERENCE_SOCKET_GROUPS.filter((group) => !(Array.isArray(src[group]) && src[group].some(isCanvasWiredRef)));
}

export function hasConnectedReferences(host) {
  const connected = host?.connected?.();
  if (!connected || typeof connected !== 'object') return false;
  return REFERENCE_SOCKET_GROUPS.some((key) => hasNonEmptyArray(connected[key]));
}

export function hasReferencesData(host, state) {
  if (hasConnectedReferences(host)) return true;
  if (!state || typeof state !== 'object') return false;
  return Boolean(
    hasNonEmptyArray(state.pictures)
    || hasNonEmptyArray(state.refmods)
    || hasNonEmptyArray(state.reference_preparation?.assets)
    || hasNonEmptyObject(state.reference_descriptions)
    || hasNonEmptyObject(state.reference_replacements),
  );
}

export function hasTextAiCapability(host) {
  if (!host || typeof host !== 'object') return false;
  return Boolean(host.story?.() || host.hasTextGenerator?.() || host.hasTextAi?.());
}

export function hasStoryData(state) {
  if (!state || typeof state !== 'object') return false;
  const story = state.story;
  if (story && typeof story === 'object') {
    const pacing = typeof story.pacing === 'string' ? story.pacing.trim().toLowerCase() : '';
    const dialogueMode = typeof story.dialogue_mode === 'string' ? story.dialogue_mode.trim().toLowerCase() : '';
    const promptDetail = typeof story.prompt_detail === 'string' ? story.prompt_detail.trim().toLowerCase() : '';
    if (
      hasNonEmptyString(story.title)
      || hasNonEmptyString(story.premise)
      || hasNonEmptyString(story.rules)
      || hasNonEmptyString(story.format)
      || hasNonEmptyString(story.template)
      || hasNonEmptyString(story.continuity_notes)
      || hasNonEmptyString(story.dialogue_language)
      || hasNonEmptyString(story.audio_mood)
      || Number(story.total_seconds) > 0
      || Number(story.clip_count) > 0
      || (pacing && pacing !== 'auto')
      || (dialogueMode && dialogueMode !== 'auto')
      || (promptDetail && promptDetail !== 'standard')
      || hasNonEmptyArray(story.idea_images)
      || hasNonEmptyArray(story.checkpoints)
      || hasNonEmptyArray(story.outline)
      || hasNonEmptyArray(story.beats)
    ) {
      return true;
    }
  }
  return Array.isArray(state.boxes) && state.boxes.some((box) => hasNonEmptyString(box?.beat));
}

export function hasCastData(state) {
  if (!state || typeof state !== 'object') return false;
  const bible = state.bible;
  if (bible && typeof bible === 'object') {
    if (
      hasNonEmptyArray(bible.entities)
      || hasNonEmptyString(bible.style?.look)
      || hasNonEmptyString(bible.style)
      || hasNonEmptyString(bible.visual_style)
      || hasNonEmptyString(bible.setting)
      || hasNonEmptyString(bible.world)
      || hasNonEmptyString(bible.notes)
    ) {
      return true;
    }
  }
  if (hasNonEmptyArray(state.reference_preparation?.assets)) return true;
  return Array.isArray(state.boxes) && state.boxes.some((box) => (
    hasNonEmptyObject(box?.cast)
    || hasNonEmptyArray(box?.cast)
    || hasNonEmptyArray(box?.plate_changes)
  ));
}

export function hasStillImageCapability(host) {
  if (!host || typeof host !== 'object') return false;
  if (typeof host.hasStillImageInput !== 'function') return false;
  return Boolean(host.hasStillImageInput());
}

export function hasStillData(state) {
  if (!state || typeof state !== 'object') return false;
  if (hasNonEmptyArray(state.still_prompt_preparation?.prompts)) return true;
  if (hasNonEmptyString(state.still_prompt_preparation?.instructions)) return true;
  if (hasNonEmptyArray(state.still_requests)) return true;
  return Array.isArray(state.boxes) && state.boxes.some((box) => Boolean(
    hasNonEmptyArray(box?.previews)
    || hasNonEmptyString(box?.first)
    || hasNonEmptyString(box?.last)
    || (Array.isArray(box?.layers) && box.layers.some((layer) => Boolean(
      hasNonEmptyArray(layer?.previews)
      || hasNonEmptyString(layer?.first)
      || hasNonEmptyString(layer?.last),
    ))),
  ));
}

export function hasActiveStillJob(host) {
  if (!host || typeof host !== 'object') return false;
  const stillBatch = typeof host.stillBatch === 'function' ? host.stillBatch() : host.stillBatch;
  const stillPromptJob = typeof host.stillPromptJob === 'function' ? host.stillPromptJob() : host.stillPromptJob;
  return Boolean(stillBatch || stillPromptJob);
}

export function computeStudioCapabilities(host, state = host?.editor?.state ?? null) {
  const connectedReferences = hasConnectedReferences(host);
  const referencesData = hasReferencesData(host, state);
  const textAi = hasTextAiCapability(host);
  const storyData = hasStoryData(state);
  const castData = hasCastData(state);
  const stillImage = hasStillImageCapability(host);
  const stillData = hasStillData(state);
  const activeStillJob = hasActiveStillJob(host);
  const hasRefmods = hasNonEmptyArray(state?.refmods);
  const hasPictures = hasNonEmptyArray(state?.pictures);
  const showStills = stillImage || activeStillJob || stillData;

  return {
    connectedReferences,
    referencesData,
    textAi,
    storyData,
    castData,
    stillImage,
    stillData,
    activeStillJob,
    showReferencesSidebarDefault: connectedReferences || hasRefmods || hasPictures,
    showStoryTab: textAi || storyData,
    showCastTab: castData || stillImage,
    showReferencesTab: referencesData || stillImage,
    showStoryQuickButton: textAi || storyData,
    showStillsControls: showStills,
    showStillShotsTab: showStills,
  };
}

