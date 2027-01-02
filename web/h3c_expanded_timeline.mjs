// Pure model, routing helpers, and high-performance Full-Screen Expanded Timeline + Floating Composer.
// Zero DOM dependencies in exported pure helpers; projects strictly existing Timeline schema fields.
import * as model from './h3c_timeline_model.mjs?v=8d5e03757ae6';
import * as tracks from './h3c_tracks.mjs?v=9ff01949afc2';
import {
  applyVideoPitchPreserve,
  clampPlaybackRate,
  createReverseVideoStepper,
  sourceSecondsToTimelineFrame,
} from './h3c_partial_video.mjs?v=518cf47e3c98';
import { continueAfterStack, onScreenBars, setFade, setSwap, videosOf } from './h3c_layers.mjs?v=8d5e03757ae6';
import { CUT_TRANSITION_TYPE_OPTIONS, WIPE_DIRECTION_OPTIONS, bridgeBadges, bridgeLine, formatBridgeCamera } from './h3c_bridges.mjs?v=80a562c00e50';
import { outputWindows, resolveWindows, timelineAudioParts } from './h3c_audio_windows.mjs?v=4a4a6c17f938';
import { removeAudioClip, setAudioClipSourceStart } from './h3c_audio_lanes.mjs?v=25fee288053a';
import { isSubtitleFile } from './h3c_timed_text.mjs?v=63f656db8fab';
import {
  addAudioClipKeyframeAtPlayhead,
  applyAudioLaneMixClasses,
  attachAudioMixOverlay,
  commitAudioMixEdit,
  createAudioLaneControls,
  highlightAudioKeyframeNode,
  nudgeAudioClipFade,
  nudgeAudioClipGain,
  resolveAudioKeyframeLocalSec,
  syncAudioMixInspectorInput,
  toggleAudioClipMute,
  toggleAudioClipSolo,
  toggleAudioTrackLock,
} from './h3c_audio_mix_overlay.mjs?v=0d01e80ddddb';
import { compilePromptSpec, createEmptyPromptSpec, normalizePromptSpec, rawToPromptSpec } from './h3c_prompt_spec.mjs?v=14ec68931b6a';
import { readPromptFields } from './h3c_prompt_fields.mjs?v=943fd306aba3';
import { shotTiming } from './h3c_prompt_shots.mjs?v=59b262db412f';
import { CAMERA_CUE_KEYS as PICKER_CAMERA_KEYS, computeCameraCuePatch, summarizeShotCamera } from './h3c_camera_picker.mjs?v=2622c4117624';
import CAMERA_CATALOG from './h3c_camera_catalog.mjs?v=4490ff3449e4';
import { picturesAt, scheduleFor, scheduleWithout } from './h3c_cast.mjs?v=b427c7147e47';
import { ensureFocusStyle, ensureSrOnlyStyle, replaceChanged, setAccessibleLabel, setText, showImages } from './h3c_dom.mjs?v=59dbfd6fe908';
import { ensureThemeStyle } from './h3c_theme.mjs?v=51de5e61ad5a';
import { attachAccessibleSlider, formatFrameTime, preserveHandleFocus } from './h3c_accessible_handle.mjs?v=623d7a13445c';
import { createModalFocusManager } from './h3c_focus_trap.mjs?v=b350e23a78be';
import { icon } from './h3c_icons.mjs?v=9c4c93a4ede6';
import { bindLabeledControl, bindMenuPopover, bindSelectableGroup } from './h3c_a11y.mjs?v=07682f0adb7b';
import { createContinuityBadge, decorateJoinPillContinuity, evaluateTimelineContinuity, openClipContinuityPanel } from './h3c_continuity_badges.mjs?v=d8a758463356';
import { adoptEndpointGuides } from './h3c_shot_preview.mjs?v=8d5e03757ae6';
import { loadAudio, loaded } from './h3c_waveform.mjs?v=162256e10b5b';
import { hasVideoDragFiles, isVideoFile } from './h3c_video_import.mjs?v=b6c337ab4125';
import { hasMediaPoolDrag, parseMediaPoolDrag, insertMediaPoolAsset } from './h3c_media_pool.mjs?v=f6858ce6d6db';
import {
  GRID_STEP as EXTEND_GRID_STEP,
  canGenerativeExtend,
} from './h3c_generative_extend.mjs?v=e098faf23532';
import {
  formatExtendButtonTooltip,
  formatPendingExtendBadge,
  populateExtendDialog,
} from './h3c_extend_dialog.mjs?v=e4b35d674039';
import { markCommittedNumberInput } from './h3c_history.mjs?v=357d9cc23bca';
import { BRIDGE_COPY, CLIP_RETIME_COPY, FLATTEN_COPY, FLF_REFMODS_COPY, OPTIONAL_SOCKET_COPY, PROMPT_MODE_LABELS, RANGE_EDIT_COPY, describeBridgeBadge, describeBridgeMode } from './h3c_copy.mjs?v=57ebc74834cd';
import { formatTriggerWordsNotice, unwiredReferenceGroups } from './h3c_timeline_sockets.mjs?v=ee9372d4ee7a';
import { MentionLayer } from './h3c_mentions.mjs?v=954706624a2b';
import { PromptPresetsBar } from './h3c_prompt_presets_bar.mjs?v=bc6814e3be85';
import {
  MEMORY_MODES,
  MEMORY_MODE_MAP,
  applyMemoryConnection,
  buildMemoryConnectPopover,
  buildMemoryDiagramRow,
  fitSvgPillLabel,
  measureSvgPillWidth,
} from './h3c_visual_memory_diagrams.mjs?v=1eb0436cefff';
import { renderContinuityPresenceBar } from './h3c_continuity_presence.mjs?v=b642a751b831';
import { openRoughCutAdvisorModal } from './h3c_rough_cut_advisor.mjs?v=106e07ec7488';
import {
  resolveSnap,
  resolveSnapFrame,
  isSnapBypass,
  createPixelTrackAdapter,
  bindPointerDrag,
} from './h3c_timeline_interactions.mjs?v=6be30b690d43';
import { placeClip } from './h3c_track_editor.mjs?v=7e8d28b07138';
import { formatLabelWithShortcut, normalizeShortcutMode, resolvePrefsInput } from './h3c_shortcuts.mjs?v=3b3385518055';
import {
  applyClipRetimeEdit,
  commitCustomSpeedInput,
  syncCommittedSpeedInput,
} from './h3c_retime_controls.mjs?v=1e0fc1b8e7a4';

function scheduleScrubRaf(cb) {
  if (typeof globalThis.requestAnimationFrame === 'function') {
    return { kind: 'raf', id: globalThis.requestAnimationFrame(cb) };
  }
  const timer = setTimeout(cb, 16);
  timer.unref?.();
  return { kind: 'timeout', id: timer };
}

function cancelScrubRaf(handle) {
  if (!handle) return;
  if (handle.kind === 'raf' && typeof globalThis.cancelAnimationFrame === 'function') {
    globalThis.cancelAnimationFrame(handle.id);
  } else {
    clearTimeout(handle.id);
  }
}

const isRecord = (v) => Boolean(v) && typeof v === 'object' && !Array.isArray(v);
const CAMERA_CUE_KEYS = new Set([...PICKER_CAMERA_KEYS, 'camera_subject', 'focus']);
const CUT_TAIL_LABELS = new Set([
  'the moment before this cut',
  'the previous shot before this cut',
  'latest state of the current scene',
]);
const DIALOGUE_TAG_RE = /<d>[\s\S]*?<\/d>/;

const SVG_NS = 'http://www.w3.org/2000/svg';
const RAIL_WIDTH = 68;
const SEAM_WIDTH = 16;
const TRACK_PAD_X = 10;
const END_CAP_WIDTH = 42;
const DEFAULT_MIN_CARD_W = 160;
const DEFAULT_BRIDGE_W = 96;
const COMPOSER_WIDTH = 580;
const AUDIO_EXT_RE = /\.(wav|mp3|flac|ogg|m4a|aac|opus|aiff)$/i;
const isAudioFile = (file) => Boolean(file) && (
  (typeof file.type === 'string' && file.type.startsWith('audio/'))
  || AUDIO_EXT_RE.test(String(file.name ?? ''))
);

// 1. Valid H3 frame-grid lengths (17k+5 fresh, 17k continue) from model.limits stepping by model.GRID.
export function gridFrameSteps(fresh, context = 0, limit = model.MAX_FRAMES) {
  const { min, max } = model.limits(Boolean(fresh), Number(context) || 0, limit);
  const steps = [];
  for (let frames = min; frames <= max; frames += model.GRID) steps.push(frames);
  return steps;
}

// 2. Time-ordered horizontal spans for clips and active inserted bridges (linear and multi-track).
export function computeExpandedSpans(state, trackIndex = null) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  const trackMode = tracks.enabled(state);
  if (!boxes.length) {
    return { items: [], boxSpans: {}, bridgeSpans: {}, totalFrames: 0, baseFrames: 0, insertedFrames: 0, trackMode };
  }
  const visFn = (_, i) => model.visibleFrames(state, i);
  const ti = trackIndex?.trackIndex ?? (trackIndex?.placements ? trackIndex : tracks.buildIndex(state, visFn));
  const kept = model.keptBridges(state);
  const bridgeByBefore = new Map(kept.map((b) => [b.before, b]));
  const trackOrder = new Map((state.tracks ?? []).map((t, i) => [t.id, i]));

  const inserting = model.activeInsertedAudioBridges(state, ti)
    .filter((b) => (Number(b.frames) || 0) > 0)
    .map((b) => {
      const boxIndex = ti.indexById.get(b.before) ?? boxes.findIndex((box) => box.id === b.before);
      const at = boxIndex >= 0 ? (ti.placements[boxIndex]?.start ?? 0) : 0;
      return { bridge: b, boxIndex, at, frames: Number(b.frames) || 0 };
    })
    .filter((entry) => entry.boxIndex >= 0)
    .sort((a, b) => (a.at - b.at) || (a.boxIndex - b.boxIndex));

  const shiftForClip = (baseStart, frames, clipIndex) => {
    let sum = 0;
    for (const item of inserting) {
      if (item.at < baseStart || (item.at === baseStart && (frames > 0 || clipIndex >= item.boxIndex))) {
        sum += item.frames;
      }
    }
    return sum;
  };

  const items = [];
  const boxSpans = {};
  const bridgeSpans = {};
  let insertedTotal = 0;
  let baseFrames = 0;

  for (const { bridge, boxIndex, at, frames } of inserting) {
    const startFrame = at + insertedTotal;
    insertedTotal += frames;
    const targetBox = boxes[boxIndex];
    const entry = {
      kind: 'bridge',
      id: `bridge:${bridge.before}`,
      beforeBoxId: bridge.before,
      boxIndex,
      bridge,
      mode: model.bridgeMode(bridge),
      cameraLabel: formatBridgeCamera(bridge.camera),
      track: targetBox?.track ?? null,
      startFrame,
      endFrame: startFrame + frames,
      baseFrame: at,
      frames,
      duration: frames / model.FPS,
      leftPct: 0,
      widthPct: 0,
    };
    items.push(entry);
    bridgeSpans[bridge.before] = entry;
  }

  for (let i = 0; i < boxes.length; i += 1) {
    const box = boxes[i];
    const placement = ti.placements[i] ?? { start: 0, end: 0, track: box.track ?? 'legacy' };
    const frames = visFn(box, i);
    const baseStart = placement.start;
    const baseEnd = baseStart + frames;
    if (baseEnd > baseFrames) baseFrames = baseEnd;
    const startFrame = baseStart + shiftForClip(baseStart, frames, i);
    const endFrame = startFrame + frames;
    const prevIdx = tracks.previousIndex(state, i, false, ti);
    const entry = {
      kind: 'clip',
      id: box.id,
      index: i,
      box,
      track: box.track ?? null,
      startFrame,
      endFrame,
      baseStartFrame: baseStart,
      baseEndFrame: baseEnd,
      frames,
      duration: frames / model.FPS,
      joinKind: prevIdx !== null ? model.joinKind(box) : null,
      bridge: bridgeByBefore.get(box.id) ?? null,
      leftPct: 0,
      widthPct: 0,
    };
    items.push(entry);
    boxSpans[box.id] = entry;
  }

  items.sort((a, b) => {
    if (a.startFrame !== b.startFrame) return a.startFrame - b.startFrame;
    const aKind = a.kind === 'bridge' ? 0 : 1;
    const bKind = b.kind === 'bridge' ? 0 : 1;
    if (aKind !== bKind) return aKind - bKind;
    const aTrack = trackOrder.get(a.track) ?? 0;
    const bTrack = trackOrder.get(b.track) ?? 0;
    if (aTrack !== bTrack) return aTrack - bTrack;
    return (a.index ?? a.boxIndex) - (b.index ?? b.boxIndex);
  });

  const totalFrames = Math.max(baseFrames + insertedTotal, ...items.map((it) => it.endFrame), 0);
  if (totalFrames > 0) {
    for (const item of items) {
      item.leftPct = (item.startFrame / totalFrames) * 100;
      item.widthPct = (item.frames / totalFrames) * 100;
    }
  }
  return { items, boxSpans, bridgeSpans, totalFrames, baseFrames, insertedFrames: insertedTotal, trackMode };
}

// 2b. Smart default zoom when user has no saved expanded zoom: fit most/all boxes comfortably without crushing cards.
export function computeDefaultExpandedZoom(
  spans,
  viewportWidth = 1280,
  { minCardW = DEFAULT_MIN_CARD_W, bridgeW = DEFAULT_BRIDGE_W, maxZoom = 16, endCapW = END_CAP_WIDTH } = {},
) {
  const items = Array.isArray(spans?.items) ? spans.items : [];
  if (!items.length) return 1;
  const vpW = Number.isFinite(Number(viewportWidth)) && Number(viewportWidth) > 0 ? Number(viewportWidth) : 1280;
  const availW = Math.max(480, vpW - RAIL_WIDTH - TRACK_PAD_X * 2 - endCapW);
  const nBridges = items.filter((it) => it.kind === 'bridge').length;
  const nClips = items.length - nBridges;
  const seamsW = Math.max(0, items.length - 1) * SEAM_WIDTH;
  const neededW = nClips * minCardW + nBridges * bridgeW + seamsW;
  if (neededW <= availW) return 1;
  const raw = neededW / availW;
  const rounded = Math.round(raw * 20) / 20;
  return Math.min(maxZoom, Math.max(1, rounded));
}

// 3a. Visual memory side routing: all visual memory links unify in one Memory lane directly above Video.
export function memoryBusSide(memKind) {
  return 'above';
}

function resolveCastEntityName(state, box, rawLabel) {
  let name = rawLabel.replace(/^showing\s+/i, '').trim();
  if (name && box?.cast?.[name]) {
    const entity = (state.bible?.entities ?? []).find((e) => e?.id === box.cast[name]);
    if (entity?.name) name = entity.name;
  }
  return name || 'Cast';
}

function classifyMemorySource(state, box, fromIndex, src, toIndex) {
  const toNum = toIndex + 1;
  const rawLabel = String(src?.label ?? '').trim();
  const frame = Math.max(0, Number.isFinite(Number(src?.frame)) ? Math.round(Number(src.frame)) : 0);
  const mode = box.memory || 'off';
  const base = { fromId: box.id, fromIndex, toId: state.boxes[toIndex].id, toIndex, frame, tier: 0 };

  if (mode === 'scene_tail') {
    return { ...base, memKind: 'scene_tail', side: 'above', label: `End of prev · Clip ${toNum}`, badge: 'End of prev', note: rawLabel };
  }
  if (src?.whole === true || CUT_TAIL_LABELS.has(rawLabel)) {
    return {
      ...base,
      memKind: 'scene_tail',
      side: 'above',
      label: `Cut prev shot · Clip ${toNum}`,
      badge: 'Cut prev',
      note: 'Automatic previous shot carried across same-scene cut',
    };
  }
  if (mode === 'selected') {
    const secStr = `${model.seconds(frame)} s`;
    return { ...base, memKind: 'selected', side: 'above', label: `Pinned moment · Clip ${toNum} (${secStr})`, badge: `Pinned · ${secStr}`, note: rawLabel };
  }
  if (mode === 'cast' && /^showing\s+/i.test(rawLabel)) {
    const entityName = resolveCastEntityName(state, box, rawLabel);
    return { ...base, memKind: 'cast', side: 'above', label: `Cast memory · Clip ${toNum} (${entityName})`, badge: `Cast · ${entityName}`, note: entityName };
  }
  return { ...base, memKind: 'scene', side: 'above', label: `Scene memory · Clip ${toNum}`, badge: 'Scene', note: rawLabel };
}

// 3b. Unified backward visual memory buses above Video with inner (scene/scene_tail) to outer (cast/selected) tiers.
export function computeMemoryBuses(state, index = null, renderIndex = null) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  if (!boxes.length) return [];
  const indices = index == null
    ? boxes.map((_, i) => i)
    : (Number.isInteger(index) && index >= 0 && index < boxes.length ? [index] : []);
  if (!indices.length) return [];

  const isTracks = tracks.enabled(state);
  const ti = isTracks
    ? (renderIndex?.trackIndex ?? tracks.buildIndex(state, (_, i) => model.visibleFrames(state, i)))
    : renderIndex?.trackIndex ?? null;
  const indexById = ti?.indexById ?? new Map(boxes.map((b, i) => [b.id, i]));
  const posOf = new Array(boxes.length);
  if (isTracks) {
    boxes
      .map((_, i) => i)
      .sort((a, b) => ((ti.placements[a]?.start ?? 0) - (ti.placements[b]?.start ?? 0)) || (a - b))
      .forEach((boxIdx, pos) => { posOf[boxIdx] = pos; });
  } else {
    for (let i = 0; i < boxes.length; i += 1) posOf[i] = i;
  }

  const buses = [];
  for (const fromIndex of indices) {
    const box = boxes[fromIndex];
    if (!box || !box.memory || box.memory === 'off') continue;
    const sources = model.memorySources(state, fromIndex, renderIndex);
    const seen = new Set();
    for (const src of sources) {
      const toIndex = indexById.get(src?.box);
      if (toIndex == null || toIndex < 0 || posOf[toIndex] >= posOf[fromIndex]) continue;
      const bus = classifyMemorySource(state, box, fromIndex, src, toIndex);
      const dedupeKey = bus.memKind === 'selected'
        ? `${fromIndex}:${toIndex}:selected:${bus.frame}`
        : bus.memKind === 'cast'
          ? `${fromIndex}:${toIndex}:cast:${bus.note}`
          : `${fromIndex}:${toIndex}:${bus.memKind}`;
      if (seen.has(dedupeKey)) continue;
      seen.add(dedupeKey);
      buses.push(bus);
    }
  }

  const kindOrder = (k) => (k === 'scene_tail' ? 0 : k === 'scene' ? 1 : 2);
  buses.sort((a, b) => {
    const ko = kindOrder(a.memKind) - kindOrder(b.memKind);
    if (ko !== 0) return ko;
    const spanDiff = (posOf[a.fromIndex] - posOf[a.toIndex]) - (posOf[b.fromIndex] - posOf[b.toIndex]);
    if (spanDiff !== 0) return spanDiff;
    if (posOf[a.toIndex] !== posOf[b.toIndex]) return posOf[a.toIndex] - posOf[b.toIndex];
    if (posOf[a.fromIndex] !== posOf[b.fromIndex]) return posOf[a.fromIndex] - posOf[b.fromIndex];
    return a.frame - b.frame;
  });

  const tiers = [];
  for (const bus of buses) {
    bus.side = 'above';
    const lo = posOf[bus.toIndex];
    const hi = posOf[bus.fromIndex];
    let chosen = tiers.findIndex((placed) => !placed.some(([pLo, pHi]) => lo < pHi && pLo < hi));
    if (chosen < 0) {
      chosen = tiers.length;
      tiers.push([]);
    }
    tiers[chosen].push([lo, hi]);
    bus.tier = chosen;
  }
  return buses;
}

function slotMetadataMap(state, connected) {
  const map = new Map();
  const put = (name, entry) => {
    if (!name) return;
    const prev = map.get(name);
    map.set(name, prev ? { ...prev, ...entry, preview: entry.preview ?? prev.preview, title: entry.title || prev.title } : entry);
  };
  for (const pic of state?.pictures ?? []) {
    if (pic?.slot) put(pic.slot, { name: pic.slot, title: pic.file?.filename || pic.slot, preview: null, mediaFile: pic.file ?? null });
  }
  for (const clip of [...(state?.voice_clips ?? []), ...(state?.audio_clips ?? [])]) {
    if (clip?.slot) put(clip.slot, { name: clip.slot, title: clip.title || clip.file?.filename || clip.slot, preview: null, mediaFile: clip.file ?? null });
  }
  for (const rm of state?.refmods ?? []) {
    if (rm?.slot) put(rm.slot, { name: rm.slot, title: rm.name || rm.slot, preview: null, refmod: true });
  }
  for (const group of ['images', 'videos', 'audios', 'video_audios']) {
    for (const ref of connected?.[group] ?? []) {
      if (ref?.name) put(ref.name, { name: ref.name, title: ref.title || ref.name, preview: ref.preview ?? null, mediaFile: ref.mediaFile ?? null, problem: ref.problem ?? '' });
    }
  }
  return map;
}

function entityOwnedSlots(entity) {
  return [...new Set([
    ...(Array.isArray(entity?.pictures) ? entity.pictures : []),
    ...(Array.isArray(entity?.looks) ? entity.looks.flatMap((l) => (Array.isArray(l?.pictures) ? l.pictures : [])) : []),
  ])].filter(Boolean);
}

function entityPicturesAt(entity, boxes, index, trackIndex = null) {
  const safe = Array.isArray(entity?.pictures) ? entity : { ...entity, pictures: [] };
  return index >= 0 && boxes.length ? picturesAt(safe, boxes, index, trackIndex) : [...safe.pictures];
}

function rawPromptMentions(state, video) {
  const parts = [state?.prompt || ''];
  if (isRecord(video?.prompt_spec)) {
    const spec = normalizePromptSpec(video.prompt_spec);
    parts.push(compilePromptSpec(spec));
    for (const def of spec.subject_definitions) {
      for (const src of def.sources ?? []) {
        if (src?.slot) parts.push(`@${String(src.slot).replace(/^@/, '')}`);
      }
    }
  } else if (typeof video?.prompt === 'string') {
    parts.push(video.prompt);
  }
  return model.mentions(parts.join('\n'));
}

function buildEntityRefItem(state, entity, index, meta, ti = null) {
  const boxes = state?.boxes ?? [];
  const trackIndex = ti ?? (tracks.enabled(state) ? tracks.buildIndex(state) : null);
  const activePics = entityPicturesAt(entity, boxes, index, trackIndex);
  const allSlots = [...new Set([...activePics, ...entityOwnedSlots(entity)])];
  const slot = activePics[0] ?? allSlots[0] ?? null;
  let preview = null;
  for (const s of allSlots) {
    const info = meta.get(s);
    if (info?.preview) { preview = info.preview; break; }
  }
  const disabled = activePics.length
    ? activePics.every((s) => !model.referenceEnabled(state, s))
    : (slot ? !model.referenceEnabled(state, slot) : false);
  return {
    key: `entity:${entity.id}`,
    slot,
    slots: allSlots,
    entityId: entity.id,
    kind: entity.kind || 'character',
    name: entity.name || entity.id,
    preview,
    disabled,
  };
}

function unownedSlotItem(state, slot, kind, meta) {
  const info = meta.get(slot);
  return {
    key: slot,
    slot,
    slots: [slot],
    entityId: null,
    kind,
    name: info?.title || `@${slot}`,
    preview: kind === 'audio' ? null : (info?.preview ?? null),
    disabled: !model.referenceEnabled(state, slot),
  };
}

// 4a. Resolves all plugged-in Cast entities (deduplicating their portraits), unowned pictures, videos, and audio refs for one clip.
export function clipReferenceSlots(state, index, connected = null, layerId = null) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  const box = boxes[index];
  if (!box) return [];
  const layer = layerId ? (box.layers ?? []).find((l) => l.id === layerId) ?? null : null;
  const video = layer ?? box;
  const meta = slotMetadataMap(state, connected);
  const entities = Array.isArray(state?.bible?.entities) ? state.bible.entities.filter(isRecord) : [];
  const entityById = new Map(entities.map((e) => [e.id, e]));
  const ownerBySlot = new Map();
  for (const entity of entities) {
    for (const s of entityOwnedSlots(entity)) if (!ownerBySlot.has(s)) ownerBySlot.set(s, entity);
  }

  const foundMentions = rawPromptMentions(state, video);
  const imageSlots = [];
  const videoSlots = [];
  const audioSlots = [];
  const pushUnique = (arr, s) => { if (s && !arr.includes(s)) arr.push(s); };

  if (video.first) pushUnique(imageSlots, video.first);
  if (video.last && (layer || !model.isLastFrameDisabled(state, index))) pushUnique(imageSlots, video.last);
  for (const m of foundMentions) {
    if (m.kind === 'image') pushUnique(imageSlots, m.name);
    else if (m.kind === 'video') pushUnique(videoSlots, m.name);
    else if (m.kind === 'audio' || m.kind === 'video_audio') pushUnique(audioSlots, m.name);
  }

  const items = [];
  const addedEntityIds = new Set();
  const claimedImageSlots = new Set();
  const ti = tracks.enabled(state) ? tracks.buildIndex(state) : null;
  const addEntity = (entity) => {
    if (!entity || addedEntityIds.has(entity.id)) return;
    addedEntityIds.add(entity.id);
    const item = buildEntityRefItem(state, entity, index, meta, ti);
    for (const s of item.slots) claimedImageSlots.add(s);
    items.push(item);
  };

  if (!layer) {
    const sched = scheduleFor(box, state.bible);
    for (const id of sched.entities ?? []) addEntity(entityById.get(id));
    if (sched.place) addEntity(entityById.get(sched.place));
    for (const id of Object.values(box.cast ?? {})) addEntity(entityById.get(id));
  }
  for (const slot of imageSlots) {
    const owner = ownerBySlot.get(slot);
    if (owner) addEntity(owner);
  }

  for (const [kind, list] of [['image', imageSlots], ['video', videoSlots], ['audio', audioSlots]]) {
    for (const slot of list) {
      if (kind === 'image' && claimedImageSlots.has(slot)) continue;
      items.push(unownedSlotItem(state, slot, kind, meta));
    }
  }
  return items;
}

// 4b. Fast project-wide pluggable list for Floating Composer (without scanning every clip's prompt!).
export function availablePlugItems(state, index, connected = null) {
  const meta = slotMetadataMap(state, connected);
  const entities = Array.isArray(state?.bible?.entities) ? state.bible.entities.filter(isRecord) : [];
  const items = [];
  const byKey = new Set();
  const ownedImageSlots = new Set();
  const push = (item) => {
    if (!item || byKey.has(item.key)) return;
    byKey.add(item.key);
    items.push(item);
  };
  const ti = tracks.enabled(state) ? tracks.buildIndex(state) : null;
  for (const entity of entities) {
    const item = buildEntityRefItem(state, entity, index, meta, ti);
    for (const s of item.slots) ownedImageSlots.add(s);
    push(item);
  }
  const addSlot = (slot, kind) => {
    if (!slot || (kind === 'image' && ownedImageSlots.has(slot))) return;
    push(unownedSlotItem(state, slot, kind, meta));
  };
  for (const ref of connected?.images ?? []) addSlot(ref?.name, 'image');
  for (const pic of state?.pictures ?? []) addSlot(pic?.slot, 'image');
  for (const ref of connected?.videos ?? []) addSlot(ref?.name, 'video');
  for (const ref of connected?.audios ?? []) addSlot(ref?.name, 'audio');
  for (const ref of connected?.video_audios ?? []) addSlot(ref?.name, 'audio');
  for (const vc of state?.voice_clips ?? []) addSlot(vc?.slot, 'audio');
  for (const rm of state?.refmods ?? []) {
    const t = rm?.kind === 'video' ? 'video' : rm?.kind === 'audio' ? 'audio' : model.referenceType(rm?.slot);
    if (t === 'image' || t === 'video' || t === 'audio') addSlot(rm.slot, t);
  }
  return items;
}

function legacySectionFlags(rawText) {
  const source = typeof rawText === 'string' ? rawText : '';
  const sections = { subjects: false, summary: false, shots: false, camera: false, dialogue: false, sound: false };
  if (!source.trim()) return sections;
  const parsed = readPromptFields(source);
  for (const sec of parsed.sections) {
    const nonEmpty = sec.entries.filter((e) => e.range.before.trim());
    if (!nonEmpty.length) continue;
    if (sec.key === 'subject_definitions' || sec.key === 'retention_analysis') sections.subjects = true;
    else if (sec.key === 'summary') sections.summary = true;
    else if (sec.key === 'overall_soundscape' || sec.key === 'non_diegetic_music') sections.sound = true;
    else if (sec.key === 'integrated_multimodal_description' || sec.key === 'detailed_description') {
      for (const entry of nonEmpty) {
        if (entry.kind === 'dialogue') sections.dialogue = true;
        else if (entry.kind === 'cue') {
          if (!entry.value?.text?.trim()) continue;
          if (CAMERA_CUE_KEYS.has(entry.value.key)) sections.camera = true;
          else if (entry.value.key === 'scene_sound') sections.sound = true;
          else sections.shots = true;
        } else if (entry.value?.text?.trim()) {
          sections.shots = true;
        }
      }
    }
  }
  if (DIALOGUE_TAG_RE.test(source)) sections.dialogue = true;
  return sections;
}

// 5a. Counts written sections across structured prompt_spec or legacy raw prompt.
export function countPromptSections(video, spec = null) {
  const rawSpec = spec ?? (isRecord(video?.prompt_spec) ? video.prompt_spec : null);
  if (isRecord(rawSpec)) {
    const norm = normalizePromptSpec(rawSpec);
    const sections = {
      subjects: norm.subject_definitions.length > 0 || norm.retention_analysis.length > 0,
      summary: Boolean(norm.summary || norm.task_types.length),
      shots: Boolean(norm.style || norm.shots.some((s) =>
        s.subject_state.summary || s.action_chain.primary_action || s.action_chain.additional_actions.length
        || s.action_chain.initial_state || s.style)),
      camera: norm.shots.some((s) =>
        Object.values(s.composition).some(Boolean) || Object.values(s.camera_chain).some(Boolean)),
      dialogue: norm.shots.some((s) => s.dialogue.some((d) => Boolean(d.text))),
      sound: Boolean(norm.overall_soundscape || norm.non_diegetic_music || norm.shots.some((s) => s.scene_sound)),
    };
    return { count: Object.values(sections).filter(Boolean).length, total: 6, sections, structured: true };
  }
  const sections = legacySectionFlags(video?.prompt);
  return { count: Object.values(sections).filter(Boolean).length, total: 6, sections, structured: false };
}

function summarizeLegacyPrompt(state, boxIndex, rawText, layerId = null) {
  const source = typeof rawText === 'string' ? rawText : '';
  const trimmed = source.trim();
  if (!trimmed) {
    return { summary: '', shots: [], soundText: '', cameraLabel: '', dialogueText: '' };
  }
  const parsed = readPromptFields(source);
  const timedShots = boxIndex >= 0 ? shotTiming(state, boxIndex, 0, layerId).shots : [];
  const timingByNum = new Map(timedShots.map((t) => [t.number, t]));
  let summary = '';
  let soundscape = '';
  const byShot = new Map();
  const ensureShot = (num) => {
    if (!byShot.has(num)) {
      const t = timingByNum.get(num);
      byShot.set(num, {
        number: num,
        startMs: t && Number.isFinite(t.seconds) && t.seconds >= 0 ? Math.round(t.seconds * 1000) : 0,
        transition: t?.cut === true ? 'cut' : t?.cut === false ? 'continue' : '',
        action: '', shotSize: '', composition: '', movement: '', dialogue: [], sceneSound: '',
      });
    }
    return byShot.get(num);
  };

  for (const sec of parsed.sections) {
    if (sec.key === 'summary') {
      summary = sec.entries.map((e) => e.value?.text ?? '').filter(Boolean).join(' ').trim();
    } else if (sec.key === 'overall_soundscape' || sec.key === 'non_diegetic_music') {
      const txt = sec.entries.map((e) => e.value?.text ?? '').filter(Boolean).join(' ').trim();
      if (txt && !soundscape) soundscape = txt;
    } else if (sec.key === 'integrated_multimodal_description' || sec.key === 'detailed_description') {
      for (const entry of sec.entries) {
        const sh = ensureShot(entry.shot ?? 1);
        if (entry.kind === 'narrative' || entry.kind === 'existing') {
          const text = String(entry.value?.text ?? '').trim();
          if (text && !sh.action) sh.action = text;
        } else if (entry.kind === 'dialogue') {
          const text = String(entry.value?.text ?? '').trim();
          if (text) sh.dialogue.push(text);
        } else if (entry.kind === 'cue') {
          const k = entry.value?.key;
          const v = String(entry.value?.text ?? '').trim();
          if (!v) continue;
          if (k === 'action' && !sh.action) sh.action = v;
          else if (k === 'shot_size') sh.shotSize = v;
          else if (k === 'composition') sh.composition = v;
          else if (k === 'camera_movement') sh.movement = v;
          else if (k === 'scene_sound') sh.sceneSound = v;
        }
      }
    }
  }

  const shots = [...byShot.values()]
    .sort((a, b) => a.number - b.number)
    .map((sh) => {
      const cam = summarizeShotCamera({ shot_size: sh.shotSize, composition: sh.composition, camera_movement: sh.movement });
      return {
        number: sh.number,
        startMs: sh.startMs,
        transition: sh.transition,
        action: sh.action,
        shotSize: sh.shotSize,
        movement: cam.movement,
        cameraLabel: cam.movement || cam.framing || '',
        dialogue: sh.dialogue.join(' '),
        dialogueCount: sh.dialogue.length,
        sceneSound: sh.sceneSound,
      };
    });
  const dialogueText = shots.map((s) => s.dialogue).filter(Boolean).join(' ');
  const soundText = soundscape || shots.find((s) => s.sceneSound)?.sceneSound || '';
  return { summary, shots, soundText, cameraLabel: shots[0]?.cameraLabel || '', dialogueText };
}

// 5b. Projects strictly existing clip/layer fields for the Prompt Lane card & Floating Composer.
export function promptCellSummary(state, box, layerId = null) {
  if (!box) return null;
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  const boxIndex = boxes.findIndex((b) => b?.id === box.id);
  const layer = layerId ? (box.layers ?? []).find((l) => l.id === layerId) ?? null : null;
  const video = layer ?? box;
  const isLayer = Boolean(layer);
  const videos = boxIndex >= 0 ? videosOf(state, boxIndex) : [];
  const layerLabel = isLayer
    ? (videos.find((v) => v.id === layer.id)?.label ?? layer.id)
    : (boxIndex >= 0 ? `${boxIndex + 1} · main` : 'main');

  const frames = boxIndex >= 0 ? model.visibleFrames(state, boxIndex) : Math.max(0, Number(box.frames) || 0);
  const hasSpec = isRecord(video.prompt_spec);
  const spec = hasSpec ? normalizePromptSpec(video.prompt_spec) : null;
  const sections = countPromptSections(video, spec);

  let summary = '';
  let shots = [];
  let soundText = '';
  let cameraLabel = '';
  let dialogueText = '';

  if (spec) {
    summary = spec.summary;
    shots = spec.shots.map((sh, i) => {
      const cam = summarizeShotCamera({
        shot_size: sh.composition.shot_size,
        composition: sh.composition.framing,
        camera_movement: sh.camera_chain.movement,
        camera_secondary_movement: sh.camera_chain.secondary_movement,
      });
      const dlgs = sh.dialogue.map((d) => d.text).filter(Boolean);
      return {
        number: sh.number ?? (i + 1),
        startMs: i === 0 ? 0 : (sh.start_ms ?? 0),
        transition: sh.transition || '',
        action: sh.action_chain.primary_action || sh.subject_state.summary || '',
        shotSize: sh.composition.shot_size,
        movement: cam.movement,
        cameraLabel: cam.movement || cam.framing || '',
        dialogue: dlgs.join(' '),
        dialogueCount: dlgs.length,
        sceneSound: sh.scene_sound || '',
      };
    });
    soundText = spec.overall_soundscape || shots.find((s) => s.sceneSound)?.sceneSound || spec.non_diegetic_music || '';
    cameraLabel = shots[0]?.cameraLabel || '';
    dialogueText = shots.map((s) => s.dialogue).filter(Boolean).join(' ');
  } else {
    ({ summary, shots, soundText, cameraLabel, dialogueText } = summarizeLegacyPrompt(state, boxIndex, video.prompt, layer ? layer.id : null));
  }

  const beat = isLayer ? '' : String(box.beat ?? '');
  const rawPrompt = String(video.prompt ?? '');
  const isLegacyRaw = !hasSpec && Boolean(rawPrompt.trim());
  const isBlank = sections.count === 0 && !rawPrompt.trim() && !beat.trim();
  const hasLayers = Boolean(box.layers?.length);
  const switchSummary = hasLayers && isRecord(box.switch)
    ? {
      cuts: box.switch.cuts ?? [],
      fade: box.switch.fade ?? 6,
      sound: box.switch.sound ?? 'screen',
      bars: onScreenBars(box, frames),
    }
    : null;

  return {
    boxId: box.id,
    videoId: video.id,
    isLayer,
    layerLabel,
    structured: hasSpec,
    isLegacyRaw,
    isBlank,
    isMultiShot: shots.length > 1,
    sections,
    beat,
    summary,
    shots,
    primaryText: shots[0]?.action || summary || '',
    cameraLabel,
    dialogueText,
    hasDialogue: Boolean(dialogueText) || sections.sections.dialogue,
    soundText,
    rawPrompt,
    frames,
    duration: frames / model.FPS,
    seed: video.seed ?? null,
    first: video.first || '',
    last: video.last || '',
    memory: video.memory || 'off',
    memoryCount: Array.isArray(video.memories) ? video.memories.length : 0,
    dialogueMode: video.dialogue === 'manual' ? 'manual' : 'cues',
    hasLayers,
    layerCount: 1 + (box.layers?.length ?? 0),
    switchSummary,
  };
}

// 6. Per-audio-clip heard time ranges for clip `index`, handling inserted bridges and box_windows.
export function heardAudioSlices(state, index, renderIndex = null) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  const box = boxes[index];
  if (!box || !state?.audio_clips?.length) return [];

  const ri = renderIndex ?? model.buildAudioIndex(state);
  const expanded = computeExpandedSpans(state, ri.trackIndex);
  const clipSpan = expanded.boxSpans[box.id];
  if (!clipSpan || clipSpan.frames <= 0) return [];

  const outStart = clipSpan.startFrame / model.FPS;
  const outEnd = clipSpan.endFrame / model.FPS;
  const clipDur = outEnd - outStart;
  const baseClipStart = clipSpan.baseStartFrame / model.FPS;
  const parts = tracks.enabled(state) ? null : timelineAudioParts(state);
  const keptInserting = parts ? [] : Object.values(expanded.bridgeSpans);
  const shiftAudioStart = (sec) => {
    const frame = sec * model.FPS;
    let added = 0;
    for (const b of keptInserting) if (b.baseFrame <= frame) added += b.frames;
    return sec + added / model.FPS;
  };
  const trimInSec = (!model.isClipRetimed(box) && Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0) / model.FPS;
  const pausedShiftFrames = (clipStartSec) => {
    const startFrame = clipStartSec * model.FPS;
    let paused = 0;
    for (const b of keptInserting) {
      if (b.baseFrame > startFrame && b.baseFrame <= clipSpan.baseStartFrame) paused += b.frames;
    }
    return paused / model.FPS;
  };
  const slices = [];

  for (const clip of state.audio_clips) {
    if (!clip || !model.referenceEnabled(state, clip.slot)) continue;
    const resolved = resolveWindows(clip, ri.spans);
    const locked = Object.hasOwn(clip, 'box_windows');
    const windows = parts ? outputWindows(clip, resolved, parts) : resolved;
    const title = clip.title || clip.file?.filename || clip.slot;

    for (const w of windows) {
      if ((locked || w.box != null) && w.box !== box.id) continue;
      let winStart;
      if (parts) {
        winStart = w.start;
      } else if (locked || w.box != null) {
        const effOffset = (locked && box.reverse === true) ? (clipDur - w.offset - w.duration) : w.offset;
        winStart = outStart + effOffset - trimInSec;
      } else {
        winStart = shiftAudioStart(w.start);
      }
      const left = Math.max(outStart, winStart);
      const right = Math.min(outEnd, winStart + w.duration);
      if (right - left <= 1e-6) continue;
      const delta = left - winStart;
      const pausedSec = (!parts && !locked && w.box == null && clip.through_bridges !== true)
        ? pausedShiftFrames(w.start)
        : 0;
      const baseOffset = left - outStart;
      slices.push({
        slot: clip.slot,
        title,
        start: left,
        end: right,
        duration: right - left,
        sourceStart: Math.max(0, w.source_start + delta - pausedSec),
        sourceEnd: Math.max(0, w.source_start + delta - pausedSec + (right - left)),
        baseStart: baseClipStart + baseOffset,
        baseEnd: baseClipStart + baseOffset + (right - left),
        locked,
        inFullVideo: Boolean(clip.in_full_video),
        shifted: Math.abs(left - (baseClipStart + baseOffset)) > 1e-3,
      });
    }
  }
  return slices;
}

// 7. Width tier for adaptive card presentation: 'normal' (>=196), 'tight' (168..195), 'compact' (<168).
export function cardWidthTier(px) {
  const width = Number(px);
  if (!Number.isFinite(width) || width < 168) return 'compact';
  return width < 196 ? 'tight' : 'normal';
}

// 8. Pure layout & collision-free sub-row packer for the dedicated nested Bridges lane (insert, flf2va, edit, bypassed).
export function layoutNestedBridges(
  state,
  spans,
  layout,
  { minCardW = 120, minEditW = 128, bypassedW = 136, gapX = 8 } = {},
) {
  const bridges = Array.isArray(state?.bridges) ? state.bridges : [];
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  if (!bridges.length || !layout?.geom) return { items: [], rowCount: 0 };

  const totalW = Math.max(layout.contentW || 0, layout.totalW || 0, 320);
  const seamW = Number(layout.seamW) || 0;
  const placed = [];

  for (const br of bridges) {
    if (!br?.before) continue;
    const boxIndex = boxes.findIndex((b) => b.id === br.before);
    if (boxIndex < 0) continue;
    const brSpan = spans?.bridgeSpans?.[br.before] ?? null;
    const targetG = layout.geom[br.before] ?? null;
    const isBypassed = Boolean(br.bypass);
    const mode = br.mode || 'flf2va';
    const isEdit = !isBypassed && mode === 'edit';

    let x = 0;
    let w = minCardW;
    let seamX = 0;
    let leftFrames = 0;
    let rightFrames = 0;
    let spanStartX = null;
    let spanEndX = null;

    if (!isBypassed && brSpan && layout.geom[brSpan.id]) {
      const g = layout.geom[brSpan.id];
      spanStartX = g.x;
      spanEndX = g.x + g.w;
      seamX = g.x + g.w / 2;
      if (g.w >= minCardW) {
        x = g.x;
        w = g.w;
      } else {
        w = minCardW;
        x = Math.max(0, Math.min(Math.max(0, totalW - w), seamX - w / 2));
      }
    } else if (isEdit) {
      const cutX = targetG ? targetG.x - seamW / 2 : 0;
      seamX = Math.max(0, cutX);
      leftFrames = Number.isInteger(br.left) && br.left > 0 ? br.left : 14;
      rightFrames = Number.isInteger(br.right) && br.right > 0 ? br.right : 15;
      const prevIdx = tracks.enabled(state) ? tracks.previousIndex(state, boxIndex, false) : (boxIndex > 0 ? boxIndex - 1 : null);
      const prevBox = prevIdx != null ? boxes[prevIdx] : null;
      const prevG = prevBox ? layout.geom[prevBox.id] : null;
      const prevVis = prevIdx != null ? Math.max(1, model.visibleFrames(state, prevIdx)) : 1;
      const targetVis = Math.max(1, model.visibleFrames(state, boxIndex));
      const leftPx = prevG ? Math.min(prevG.w, (leftFrames / prevVis) * prevG.w) : minEditW / 2;
      const rightPx = targetG ? Math.min(targetG.w, (rightFrames / targetVis) * targetG.w) : minEditW / 2;
      const rawLeft = Math.max(0, cutX - leftPx);
      const rawRight = Math.min(totalW, cutX + rightPx);
      const rawW = Math.max(0, rawRight - rawLeft);
      if (rawW >= minEditW) {
        x = rawLeft;
        w = rawW;
      } else {
        w = minEditW;
        x = Math.max(0, Math.min(Math.max(0, totalW - w), seamX - w / 2));
      }
    } else {
      const cutX = targetG ? targetG.x - seamW / 2 : 0;
      seamX = Math.max(0, cutX);
      w = bypassedW;
      x = Math.max(0, Math.min(Math.max(0, totalW - w), seamX - w / 2));
    }

    placed.push({
      before: br.before,
      boxIndex,
      bridge: br,
      brSpan,
      mode,
      isEdit,
      isBypassed,
      leftFrames,
      rightFrames,
      x: Math.round(x * 10) / 10,
      w: Math.round(w * 10) / 10,
      seamX: Math.round(seamX * 10) / 10,
      spanStartX,
      spanEndX,
      row: 0,
    });
  }

  placed.sort((a, b) => (a.x - b.x) || (a.boxIndex - b.boxIndex));
  const rowEnds = [];
  for (const item of placed) {
    let row = 0;
    while (row < rowEnds.length && item.x < rowEnds[row]) row += 1;
    item.row = row;
    rowEnds[row] = item.x + item.w + gapX;
  }

  return { items: placed, rowCount: rowEnds.length };
}

const JOIN_META = {
  continue: { label: 'Extend', desc: 'Carries straight on from the clip before, as one unbroken shot.' },
  cut: { label: 'Cut', desc: 'The same moment and place, seen from a new camera position.' },
  new_scene: { label: 'New scene', desc: 'A different time or place. Nothing carries over.' },
  transition: { label: 'Transition', desc: 'Carries on like Extend, and asks the story writer to stage a move into a new shot.' },
};

const MEMORY_STYLE = {
  scene: { color: '#56cc8a', pillBg: '#12291e', pillStroke: 'rgba(86,204,138,0.68)', text: '#a9f0c4', dashed: false },
  scene_tail: { color: '#56cc8a', pillBg: '#12291e', pillStroke: 'rgba(86,204,138,0.68)', text: '#a9f0c4', dashed: true },
  cast: { color: '#b48ef0', pillBg: '#221733', pillStroke: 'rgba(180,142,240,0.68)', text: '#dfc8ff', dashed: false },
  selected: { color: '#8ee068', pillBg: '#182b14', pillStroke: 'rgba(142,224,104,0.7)', text: '#cbf7b8', dashed: false },
};

const FADE_LABELS = { 0: 'hard cut', 6: 'quick fade', 12: 'soft fade' };

const MEMORY_MODE_OPTIONS = [
  { key: 'off', short: 'Off', phrase: 'nothing', label: 'Off — independent clip' },
  { key: 'scene', short: 'Scene', phrase: 'the scene', label: 'Scene — remember current scene' },
  { key: 'scene_tail', short: 'End of prev', phrase: 'the end of the clip before', label: 'End of prev — closing frames of previous shot' },
  { key: 'selected', short: 'Pinned', phrase: 'moments I choose', label: 'Pinned — specific chosen moments' },
  { key: 'cast', short: 'Cast', phrase: 'the Cast', label: 'Cast — remember characters and places' },
];

const MEMORY_HELP = {
  off: 'This clip is made without looking back at earlier clips.',
  scene_tail: 'Looks only at the end of the clip before it in this scene. Use it when people have moved or changed pose since the scene began.',
  selected: 'Looks at up to three moments you pick from earlier clips, each with a few words about what to keep.',
  cast: 'Looks at the clips that show this clip’s characters, places and props, so each keeps its look.',
};

const SECTION_GROUPS = [
  ['clip', 'The clip'],
  ['shots', 'Its shots'],
  ['sound', 'Its sound'],
];

const COMPOSER_SECTIONS = [
  { key: 'subjects', label: 'Subjects', flag: 'subjects', group: 'clip' },
  { key: 'summary', label: 'Summary', flag: 'summary', group: 'clip' },
  { key: 'shots', label: 'Shots', flag: 'shots', group: 'shots' },
  { key: 'camera', label: 'Camera', flag: 'camera', group: 'shots' },
  { key: 'dialogue', label: 'Dialogue', flag: 'dialogue', group: 'shots' },
  { key: 'sound', label: 'Sound', flag: 'sound', group: 'sound' },
];

const REF_ICONS = {
  character: 'face',
  place: 'image',
  prop: 'image',
  image: 'image',
  video: 'video',
  audio: 'sound',
};

function refRoleLabel(video, ref) {
  if (ref.kind === 'place') return 'Where it happens';
  if (ref.kind === 'character' || ref.kind === 'prop') return 'In this clip';
  if (ref.kind === 'audio') return 'Sound';
  if (ref.slot && video?.first === ref.slot) return 'First frame';
  if (ref.slot && video?.last === ref.slot) return 'Last frame';
  return 'Reference';
}

const FRAMING_PRESETS = (CAMERA_CATALOG.quickFramingIds ?? [])
  .map((id) => CAMERA_CATALOG.framing.find((f) => f.id === id))
  .filter(Boolean);
const MOVEMENT_PRESETS = (CAMERA_CATALOG.quickMovementIds ?? [])
  .map((id) => CAMERA_CATALOG.movements.find((m) => m.id === id))
  .filter(Boolean);

function dialogueShotIndex(spec) {
  const shots = spec?.shots ?? [];
  const idx = shots.findIndex((s) => Array.isArray(s?.dialogue) && s.dialogue.some((d) => String(d?.text ?? '').trim()));
  return idx >= 0 ? idx : 0;
}

function memoryChipLabel(video) {
  const mode = video?.memory || 'off';
  if (mode === 'selected') {
    const n = Array.isArray(video?.memories) ? video.memories.length : 0;
    return n ? `${n} ${n === 1 ? 'pin' : 'pins'}` : 'Pinned';
  }
  return MEMORY_MODE_OPTIONS.find((m) => m.key === mode)?.short ?? 'Off';
}

function readLaneFieldText(box, video, summary, field, shotIdx = 0) {
  if (field === 'beat') return String(box?.beat ?? '');
  if (summary?.isLegacyRaw) return String(video?.prompt ?? '');
  if (isRecord(video?.prompt_spec)) {
    const spec = normalizePromptSpec(video.prompt_spec);
    if (field === 'summary') return spec.summary || '';
    if (field === 'dialogue') {
      const sh = spec.shots[dialogueShotIndex(spec)];
      return String(sh?.dialogue?.[0]?.text ?? '');
    }
    const sh = spec.shots[shotIdx] ?? spec.shots[0];
    return sh?.action_chain?.primary_action || sh?.subject_state?.summary || '';
  }
  return String(video?.prompt ?? '');
}

export function collectTextLanes(state) {
  const audioBySlot = new Map((state?.audio_clips ?? []).filter(isRecord).map((c) => [c.slot, c]));
  const offsetOf = (holder) => {
    if (!isRecord(holder)) return 0;
    const clock = holder.sync_audio && holder.audio_slot
      ? (audioBySlot.get(holder.audio_slot) ?? holder)
      : holder;
    const baseStart = Number(clock?.start);
    const srcStart = Number(clock?.source_start);
    return (Number.isFinite(baseStart) ? baseStart : 0) - (Number.isFinite(srcStart) ? srcStart : 0);
  };
  const collectCueList = (list, trackName, shift, track) => {
    const cues = [];
    for (const cue of list) {
      const rawStart = Number(cue?.start);
      const rawEnd = Number(cue?.end);
      const text = String(cue?.text ?? '').trim();
      if (!text || !Number.isFinite(rawStart) || !Number.isFinite(rawEnd) || rawEnd <= rawStart) continue;
      const start = rawStart + shift;
      const end = rawEnd + shift;
      if (end <= 0) continue;
      cues.push({ start: Math.max(0, start), end, text, trackName, track });
    }
    return cues;
  };

  const lanes = [];
  if (Array.isArray(state?.text_lanes) && state.text_lanes.length) {
    const textTracks = Array.isArray(state?.tracks)
      ? state.tracks.filter((t) => isRecord(t) && t.type === 'text')
      : [];
    const trackOrder = new Map(textTracks.map((t, i) => [t.id, i]));
    const trackById = new Map(textTracks.map((t) => [t.id, t]));
    const indexed = state.text_lanes
      .map((lane, idx) => ({ lane, idx }))
      .filter(({ lane }) => isRecord(lane));
    indexed.sort((a, b) => {
      const oa = a.lane.track && trackOrder.has(a.lane.track) ? trackOrder.get(a.lane.track) : (1e6 + a.idx);
      const ob = b.lane.track && trackOrder.has(b.lane.track) ? trackOrder.get(b.lane.track) : (1e6 + b.idx);
      return oa - ob || a.idx - b.idx;
    });
    for (const { lane, idx } of indexed) {
      const att = isRecord(lane.attachment) ? lane.attachment : lane;
      const list = Array.isArray(lane.cues) ? lane.cues : (Array.isArray(att?.cues) ? att.cues : []);
      const trackId = lane.track ?? null;
      const trackMeta = trackId ? trackById.get(trackId) : null;
      const name = String(trackMeta?.name || lane.name || lane.title || (indexed.length > 1 ? `Text ${lanes.length + 1}` : 'Text')).trim();
      const shift = offsetOf(att);
      const cues = collectCueList(list, name, shift, trackId);
      if (cues.length) {
        lanes.push({ key: trackId ? `track:${trackId}` : `lane:${lane.id ?? idx}`, trackId, name, cues });
      }
    }
  }

  // Only include legacy state.timed_text when no populated text_lanes exist (avoid duplicate rendering after Track Mode migration).
  if (!lanes.length) {
    if (Array.isArray(state?.timed_text?.cues)) {
      const shift = offsetOf(state.timed_text);
      const cues = collectCueList(state.timed_text.cues, 'Text', shift, null);
      if (cues.length) lanes.push({ key: 'legacy:timed_text', trackId: null, name: 'Text', cues });
    } else if (Array.isArray(state?.timed_text)) {
      const cues = collectCueList(state.timed_text, 'Text', 0, null);
      if (cues.length) lanes.push({ key: 'legacy:timed_text', trackId: null, name: 'Text', cues });
    }
  }
  return lanes;
}

function collectTextCues(state) {
  return collectTextLanes(state).flatMap((lane) => lane.cues);
}

const STYLE_ID = 'h3cet-style';
const COMPACT_BAR_WIDTH = 1320;
const COMPACT_BAR_TAKES_WIDTH = 1400;
const COMPACT_OVERFLOW_HYSTERESIS = 16;
const CSS = `
.h3cet-root { position: relative; display: flex; flex-direction: column; flex: 1 1 auto; min-height: 0; min-width: 0; overflow: hidden; background: #10131a; color: #e2e6ef; font-size: 12px; contain: layout style; }
.h3cet-root[hidden], .h3cet-root [hidden] { display: none !important; }
.h3cet-bar { display: flex; align-items: center; gap: 6px; padding: 5px 8px; min-height: 36px; background: #171b24; border-bottom: 1px solid #282e3c; flex-shrink: 0; overflow-x: auto; }
.h3cet-bar > .h3cti-bar { flex: 0 1 auto; min-width: auto; }
.h3cet-bar > .h3cti-bar .h3cti-search-wrap { min-width: 96px; flex: 1 1 128px; }
.h3cet-bar > .h3cti-bar .h3cti-search-icon { left: 6px; }
.h3cet-bar > .h3cti-bar .h3cti-search,
.h3cx-studio .h3cet-bar > .h3cti-bar .h3cti-search { padding: 3px 4px 3px 22px; font-size: 11.5px; }
.h3cet-bar > .h3cti-bar .h3cti-count,
.h3cet-bar > .h3cti-bar .h3cti-toggle { flex-shrink: 0; }
.h3cet-group { display: inline-flex; align-items: center; gap: 4px; flex-shrink: 0; }
.h3cet-lbl { font-size: 11px; color: var(--h3c-text-muted, #9ca5b5); white-space: nowrap; }
.h3cet-seg { display: inline-flex; align-items: center; background: #0f1219; border: 1px solid #2e3444; border-radius: 6px; padding: 2px; gap: 2px; }
.h3cet-root .h3cet-seg-btn { display: inline-flex; align-items: center; justify-content: center; min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); box-sizing: border-box; border: none; background: transparent; color: #a7b1c4; font-family: inherit; font-weight: 500; font-size: 11px; line-height: 1.2; padding: 3px 6px; border-radius: 4px; cursor: pointer; white-space: nowrap; }
.h3cet-root .h3cet-seg-btn:hover:not(.is-active) { color: #e8edf7; background: rgba(255,255,255,0.05); }
.h3cet-root .h3cet-seg-btn.is-active { background: #293954; color: #e6f0ff; box-shadow: inset 0 0 0 1px #5278b8; }
.h3cet-ctx { margin-left: auto; display: inline-flex; align-items: center; gap: 4px; flex-shrink: 0; }
.h3cet-clip-tag { font-size: 11px; font-weight: 600; color: #cfe0ff; background: #222e44; border: 1px solid #3c547c; border-radius: 999px; padding: 2px 6px; white-space: nowrap; }
.h3cet-root .h3cet-btn { display: inline-flex; align-items: center; justify-content: center; gap: 4px; min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); box-sizing: border-box; border: 1px solid #343b4c; background: #1e232e; color: #dce2ee; font-family: inherit; font-weight: 500; font-size: 11px; line-height: 1.2; padding: 3px 8px; border-radius: 5px; cursor: pointer; white-space: nowrap; }
.h3cet-root .h3cet-ctx .h3cet-btn { padding: 3px 6px; }
.h3cet-root .h3cet-btn svg { width: 13px; height: 13px; flex-shrink: 0; }
.h3cet-root .h3cet-btn:hover:not(:disabled) { border-color: #54617d; background: #272e3c; color: #fff; }
.h3cet-root .h3cet-btn:disabled { opacity: 0.42; cursor: default; }
.h3cet-root .h3cet-btn.is-danger { background: #331e20; border-color: #7c4240; color: #ffb3ad; }
.h3cet-root .h3cet-btn.is-danger:hover:not(:disabled) { background: #472527; border-color: #a95a54; }
.h3cet-root .h3cet-btn.is-primary { background: #2b456d; border-color: #5e89cc; color: #f2f7ff; }
.h3cet-root .h3cet-btn.is-open, .h3cet-root .h3cet-btn.is-active { border-color: var(--h3c-state-active-border, #5e89cc); background: #25344f; color: #eef5ff; }
.h3cet-root .h3cet-btn.is-active:hover:not(:disabled) { border-color: #7eaaf0; background: #2d4060; color: #ffffff; }
.h3cet-root .h3cet-btn.is-icon { padding: 3px 5px; }
.h3cet-stepper { display: inline-flex; align-items: center; background: #1b202a; border: 1px solid #343b4c; border-radius: 5px; overflow: hidden; }
.h3cet-root .h3cet-stepper button { display: inline-flex; align-items: center; justify-content: center; min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); box-sizing: border-box; border: none; background: transparent; color: #d0d7e5; padding: 3px 5px; cursor: pointer; font-size: 11px; line-height: 1.2; }
.h3cet-root .h3cet-stepper button:hover:not(:disabled) { background: rgba(255,255,255,0.08); }
.h3cet-root .h3cet-stepper button:disabled { opacity: 0.35; cursor: default; }
.h3cet-stepper-lbl { padding: 0 5px; font-size: 11px; font-variant-numeric: tabular-nums; color: #dce3f0; white-space: nowrap; }
.h3cet-legend { min-height: 24px; padding: 3px 10px; background: #12151d; border-bottom: 1px solid #222734; display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 3px 10px; font-size: 10.5px; color: var(--h3c-text-muted, #9ca5b5); flex-shrink: 0; }
.h3cet-legend-cluster { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 4px 10px; min-width: 0; }
.h3cet-legend-grp { font-size: 10px; font-weight: 600; color: var(--h3c-text-subtle, #8e98ab); margin-right: -3px; }
.h3cet-legend-item { display: inline-flex; align-items: center; gap: 4px; color: #bcc4d3; font-size: 10.5px; }
.h3cet-legend-svg { width: 17px; height: 10px; flex-shrink: 0; display: block; }
.h3cet-take-banner { display: flex; align-items: center; gap: 8px; padding: 4px 10px; background: #202938; border-bottom: 1px solid #3f5578; font-size: 11.5px; color: #dce8ff; flex-shrink: 0; }
.h3cet-take-banner-msg { margin-right: auto; }
@keyframes h3cet-live-pulse { 0%, 100% { opacity: 1; transform: scale(1); } 50% { opacity: 0.42; transform: scale(0.84); } }
.h3cet-live-banner { display: flex; align-items: center; gap: 10px; padding: 5px 10px; background: #182231; border-bottom: 1px solid #3f5f8c; font-size: 11.5px; color: #e2eeff; flex-shrink: 0; cursor: pointer; }
.h3cet-live-banner:hover { background: #1c283a; }
.h3cet-live-banner-media { width: 72px; height: 40px; border-radius: 5px; overflow: hidden; background: #0b0e14; border: 1px solid #3b4c68; flex-shrink: 0; display: flex; align-items: center; justify-content: center; font-size: 9.5px; color: #8ea4c8; }
.h3cet-live-banner-media img, .h3cet-live-banner-media video { width: 100%; height: 100%; object-fit: contain; display: block; background: #000; }
.h3cet-live-banner-msg { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3cet-live-overlay { position: absolute; inset: 0; z-index: 7; background: rgba(9,12,18,0.88); display: flex; flex-direction: column; align-items: center; justify-content: center; overflow: hidden; cursor: pointer; }
.h3cet-live-overlay img, .h3cet-live-overlay video { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; background: #000; display: block; }
.h3cet-live-badge { position: absolute; top: 4px; left: 4px; z-index: 2; display: inline-flex; align-items: center; gap: 4px; padding: 1px 6px; border-radius: 999px; background: rgba(18,28,44,0.88); border: 1px solid rgba(110,165,255,0.65); color: #dceaff; font-size: 9.5px; font-weight: 600; pointer-events: none; }
.h3cet-live-badge::before, .h3cet-live-dot { content: ""; width: 6px; height: 6px; border-radius: 50%; background: #ff5e5e; flex-shrink: 0; animation: h3cet-live-pulse 1.25s ease-in-out infinite; }
.h3cet-live-bar { position: absolute; left: 4px; right: 4px; bottom: 4px; z-index: 2; display: flex; align-items: center; justify-content: space-between; gap: 4px; }
.h3cet-live-status { font-size: 9.5px; color: #dbe8ff; background: rgba(10,14,22,0.84); border-radius: 4px; padding: 1px 5px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
.h3cet-live-hover { position: absolute; z-index: 48; width: min(400px, calc(100% - 24px)); background: rgba(18,23,34,0.97); border: 1px solid #496696; border-radius: 12px; box-shadow: 0 18px 44px rgba(0,0,0,0.78); padding: 9px; display: flex; flex-direction: column; gap: 7px; color: #e2eeff; backdrop-filter: blur(8px); }
.h3cet-live-hover-head { display: flex; align-items: center; gap: 7px; min-width: 0; }
.h3cet-live-hover-lbl { flex: 1 1 auto; min-width: 0; font-size: 11.5px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3cet-live-hover-media { width: 100%; aspect-ratio: 16 / 9; max-height: 225px; border-radius: 8px; overflow: hidden; background: #07090e; border: 1px solid #2e3b54; display: flex; align-items: center; justify-content: center; font-size: 11.5px; color: #8da4ca; cursor: pointer; position: relative; }
.h3cet-live-hover-media img, .h3cet-live-hover-media video { width: 100%; height: 100%; object-fit: contain; display: block; background: #000; }
.h3cet-live-hover-foot { display: flex; align-items: center; justify-content: space-between; gap: 6px; font-size: 10.5px; color: #95a9c9; }
.h3cet-live-hover-actions { display: inline-flex; align-items: center; gap: 6px; flex-shrink: 0; }
.h3cet-comp-live { display: flex; flex-direction: column; gap: 6px; padding: 8px; border-radius: 8px; background: #141c28; border: 1px solid #3c5a86; }
.h3cet-comp-live-media { width: 100%; max-height: 220px; min-height: 96px; border-radius: 6px; overflow: hidden; background: #080a0f; display: flex; align-items: center; justify-content: center; color: #8da2c4; font-size: 11.5px; }
.h3cet-comp-live-media img, .h3cet-comp-live-media video { width: 100%; max-height: 220px; object-fit: contain; display: block; background: #000; }
.h3cet-comp-video { width: 100%; max-height: 220px; border-radius: 8px; background: #000; display: block; border: 1px solid #343d52; }
.h3cet-bridge-card:hover .h3cet-hover-play, .h3cet-bridge-card:focus-within .h3cet-hover-play, .h3cet-bridge-card.is-playing .h3cet-hover-play { opacity: 1; }
.h3cet-bridge-thumb video { width: 100%; height: 100%; object-fit: cover; display: block; }
.h3cet-sublayer-play { position: relative; z-index: 3; margin-left: auto; width: var(--h3c-target-min, 24px); height: var(--h3c-target-min, 24px); min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); box-sizing: border-box; border-radius: 50%; padding: 0; flex-shrink: 0; display: inline-flex; align-items: center; justify-content: center; background: rgba(18,22,30,0.9); border: 1px solid rgba(255,255,255,0.24); color: #f7db94; cursor: pointer; }
.h3cet-sublayer-play:hover { background: #3b6bb8; border-color: #6ea5ff; color: #fff; }
.h3cet-sublayer-play svg { width: 10px; height: 10px; }
.h3cet-video-grid.is-multitrack { flex-direction: column; align-items: stretch; gap: 6px; }
.h3cet-vtrack-row { display: flex; flex-direction: column; gap: 3px; position: relative; min-height: 122px; border: 1px solid #252b38; border-radius: 6px; background: rgba(14,17,24,0.55); padding: 4px 0 6px; }
.h3cet-vtrack-row.is-drop-over { outline: 1.5px dashed #6fa3ef; background: rgba(111,163,239,0.08); }
.h3cet-vtrack-row.is-locked { border-color: rgba(240,198,116,0.3); }
.h3cet-vtrack-row.is-locked .h3cet-vtrack-head > span { opacity: 0.55; }
.h3cet-vtrack-row.is-locked .h3cet-vtrack-body::after,
.h3cet-audio-lane.is-locked::after { content: ""; position: absolute; inset: 0; pointer-events: none; z-index: 6; background: repeating-linear-gradient(-45deg, rgba(240,198,116,0.07) 0, rgba(240,198,116,0.07) 6px, transparent 6px, transparent 14px); }
.h3cet-vtrack-row.is-locked .h3cet-clip-card { cursor: not-allowed; }
.h3cet-vtrack-head { display: flex; align-items: center; gap: 6px; padding: 0 6px; font-size: 10px; font-weight: 600; color: #9bc0f7; position: sticky; left: 74px; width: fit-content; z-index: 7; }
.h3cet-btn.h3cet-track-lock { display: inline-flex; align-items: center; justify-content: center; padding: 2px 5px; min-width: 24px; min-height: 22px; color: #8f9bb0; }
.h3cet-btn.h3cet-track-lock svg { width: 13px; height: 13px; display: block; }
.h3cet-btn.h3cet-track-lock.is-active { color: #f0c674; background: rgba(240,198,116,0.16); border-color: rgba(240,198,116,0.45); }
.h3cet-audio-lane-head.is-locked .h3cet-audio-rail-slot { opacity: 0.55; }
.h3cet-vtrack-body { position: relative; min-height: 121px; }
.h3cet-vtrack-body > .h3cet-clip-col, .h3cet-vtrack-body > .h3cet-bridge-col { position: absolute; top: 0; }
.h3cet-vtrack-empty { display: flex; align-items: center; gap: 8px; padding: 24px 12px; font-size: 11px; color: var(--h3c-text-subtle, #8e98ab); position: sticky; left: 74px; width: fit-content; }
.h3cet-prompt-grid.is-multitrack { flex-direction: column; gap: 6px; }
.h3cet-ptrack-row { position: relative; height: 84px; }
.h3cet-ptrack-row > .h3cet-prompt-cell { position: absolute; top: 0; }
.h3cet-audio-player { width: 100%; height: 30px; margin: 2px 0; }
.h3cet-body { display: flex; flex: 1 1 auto; min-height: 0; min-width: 0; overflow: hidden; }
.h3cet-viewport { position: relative; flex: 1 1 auto; min-height: 0; min-width: 0; overflow: auto; background: #0e1117; display: flex; flex-direction: column; contain: layout style; scrollbar-color: #363e52 transparent; }
.h3cet-index-host { flex: 0 0 min(340px, 40vw); min-width: 240px; max-width: 380px; min-height: 0; display: flex; flex-direction: column; border-left: 1px solid #282e3b; background: #14171e; padding: 6px; box-sizing: border-box; overflow: hidden; }
.h3cet-index-host[hidden] { display: none !important; }
.h3cet-index-host > .h3cti-drawer { flex: 1 1 auto; min-height: 0; max-height: none; }
.h3cet-bulk-host { flex: 0 0 min(340px, 40vw); min-width: 260px; max-width: 380px; min-height: 0; display: flex; flex-direction: column; border-left: 1px solid #282e3b; background: #14171e; padding: 10px; box-sizing: border-box; overflow: hidden; }
.h3cet-bulk-host[hidden] { display: none !important; }
.h3cet-canvas { position: relative; min-width: 100%; min-height: 100%; flex: 1 0 auto; display: flex; flex-direction: column; background: #12161e; }
.h3cet-playhead { position: absolute; top: 0; bottom: 0; width: 1.5px; background: #ff6b6b; opacity: 0.92; z-index: 14; pointer-events: none; will-change: left; }
.h3cet-playhead-cap { position: absolute; top: 0; transform: translateX(-50%); width: 10px; height: 10px; background: #ff6b6b; clip-path: polygon(0 0, 100% 0, 100% 55%, 50% 100%, 0 55%); z-index: 15; pointer-events: none; }
.h3cet-rail { width: 68px; min-width: 68px; background: #161922; border-right: 1px solid #262b38; display: flex; flex-direction: column; justify-content: center; align-items: flex-start; padding: 3px 5px; position: sticky; left: 0; z-index: 12; flex-shrink: 0; box-sizing: border-box; }
.h3cet-rail-name { font-size: 10.5px; font-weight: 600; color: var(--h3c-text-muted, #9ca5b5); line-height: 1.2; }
.h3cet-rail-sub { font-size: 9.5px; color: var(--h3c-text-muted, #9ca5b5); margin-top: 2px; font-variant-numeric: tabular-nums; }
.h3cet-ruler-row { display: flex; height: 26px; min-height: 26px; background: #151922; border-bottom: 1px solid #262b38; position: relative; z-index: 8; cursor: pointer; flex-shrink: 0; }
.h3cet-ruler-track { flex: 1; position: relative; overflow: hidden; }
.h3cet-tick { position: absolute; top: 0; bottom: 0; pointer-events: none; }
.h3cet-tick::after { content: ""; position: absolute; left: 0; bottom: 0; width: 1px; height: 5px; background: #384050; }
.h3cet-tick.major::after { height: 9px; background: #5a667e; }
.h3cet-tick-lbl { position: absolute; top: 4px; left: 4px; font-size: 9.5px; line-height: 1; color: var(--h3c-text-subtle, #8e98ab); font-variant-numeric: tabular-nums; white-space: nowrap; }
.h3cet-ruler-bridge { position: absolute; top: 0; bottom: 0; background: rgba(127,148,240,0.18); border-left: 1px solid rgba(127,148,240,0.48); border-right: 1px solid rgba(127,148,240,0.48); pointer-events: none; }
.h3cet-ruler-range { position: absolute; top: 0; bottom: 0; background: rgba(111,163,239,0.22); border-left: 1.5px solid #6fa3ef; border-right: 1.5px solid #6fa3ef; pointer-events: none; z-index: 4; }
.h3cet-ruler-edge { position: absolute; top: 0; bottom: 0; width: 10px; transform: translateX(-50%); pointer-events: auto; cursor: ew-resize; z-index: 9; background: transparent; }
.h3cet-ruler-edge::before { content: ""; position: absolute; top: 0; bottom: 0; left: 50%; width: var(--h3c-target-min, 24px); transform: translateX(-50%); }
.h3cet-ruler-edge::after { content: ""; position: absolute; top: 0; bottom: 0; left: 50%; width: 2px; transform: translateX(-50%); background: #6fa3ef; }
.h3cet-ruler-edge.is-out::after { background: #f0c674; }
.h3cet-ruler-edge:hover::after { width: 3px; box-shadow: 0 0 6px rgba(111,163,239,0.8); }
.h3cet-range-handle { position: absolute; top: 0; bottom: 0; width: 10px; transform: translateX(-50%); pointer-events: auto; cursor: ew-resize; z-index: 9; background: transparent; }
.h3cet-range-handle::before { content: ""; position: absolute; top: 0; bottom: 0; left: 50%; width: var(--h3c-target-min, 24px); transform: translateX(-50%); }
.h3cet-range-handle::after { content: ""; position: absolute; top: 3px; bottom: 3px; left: 50%; width: 3px; transform: translateX(-50%); border-radius: 2px; background: #9dbef1; opacity: 0.9; }
.h3cet-range-handle.out::after { background: #f0c674; }
.h3cet-range-handle:hover::after { opacity: 1; box-shadow: 0 0 6px rgba(157,190,241,0.85); }
.h3cet-range-bracket { position: absolute; top: 1px; bottom: 1px; border-top: 2px solid #7fb2ff; border-bottom: 2px solid #7fb2ff; border-left: 2px solid #7fb2ff; border-right: 2px solid #7fb2ff; background: rgba(111,163,239,0.12); pointer-events: none; z-index: 5; box-sizing: border-box; }
.h3cet-range-bracket.seam { border-color: #f0c674; background: rgba(240,198,116,0.18); }
.h3cet-snapped-tick { position: absolute; top: 0; bottom: 0; width: 2px; transform: translateX(-50%); background: #7cd4a7; pointer-events: none; z-index: 6; }
.h3cet-snapped-tick::before { content: ""; position: absolute; top: 0; left: 50%; transform: translateX(-50%); width: 6px; height: 4px; border-radius: 1px; background: #7cd4a7; }
.h3cet-snap-guide { position: absolute; top: 0; bottom: 0; width: 1.5px; background: #9fd0ff; box-shadow: 0 0 6px rgba(159,208,255,0.85); pointer-events: none; z-index: 40; }
.h3cet-drag-readout { position: absolute; top: 4px; transform: translateX(-50%); z-index: 45; padding: 2px 8px; border-radius: 999px; background: rgba(14,18,26,0.94); border: 1px solid rgba(157,190,241,0.62); color: #e7f0ff; font: 600 10.5px/16px system-ui, sans-serif; font-variant-numeric: tabular-nums; white-space: nowrap; pointer-events: none; box-shadow: 0 4px 12px rgba(0,0,0,0.5); }
.h3cet-drop-slot-indicator { position: absolute; top: 6px; bottom: 6px; width: 3px; transform: translateX(-50%); border-radius: 2px; background: #7fb2ff; box-shadow: 0 0 8px rgba(127,178,255,0.9); pointer-events: none; z-index: 35; }
.h3cet-clip-card.is-dragging { opacity: 0.84; outline: 2px solid #9dbef1; box-shadow: 0 8px 22px rgba(0,0,0,0.48); z-index: 20; cursor: grabbing; }
.h3cet-vtrack-row.is-drag-target .h3cet-vtrack-body { background: rgba(111,163,239,0.1); outline: 1.5px dashed #7fb2ff; outline-offset: -2px; }
.h3cet-marker { position: absolute; top: 1px; width: var(--h3c-target-min, 24px); height: var(--h3c-target-min, 24px); min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); transform: translateX(-50%); padding: 0; border: 0; background: transparent; cursor: pointer; z-index: 10; display: inline-flex; align-items: center; justify-content: center; }
.h3cet-marker::before { content: ""; width: 9px; height: 12px; border: 1px solid rgba(255,255,255,0.55); border-radius: 2px 2px 5px 5px; background: var(--h3cet-marker-color, #f0b86c); display: block; transition: transform 120ms ease; }
.h3cet-marker:hover::before, .h3cet-marker:focus-visible::before { transform: scale(1.15); }
.h3cet-root .h3cet-mem-row { box-sizing: content-box; display: flex; position: relative; flex-shrink: 0; background: #11141c; overflow: visible; z-index: 5; }
.h3cet-mem-row.is-above { border-bottom: 1px solid rgba(110,165,255,0.18); }
.h3cet-mem-row.is-below { overflow: visible; z-index: 5; border-bottom: 1px solid rgba(180,142,240,0.16); }
.h3cet-mem-track { flex: 1; position: relative; overflow: visible; }
.h3cet-mem-svg { display: block; width: 100%; height: 100%; pointer-events: none; overflow: visible; }
.h3cet-bus-pill { pointer-events: auto; cursor: pointer; }
.h3cet-bus-pill-hit { fill: transparent; stroke: none; pointer-events: all; }
.h3cet-bus-pill:hover rect:not(.h3cet-bus-pill-hit) { filter: brightness(1.18); }
.h3cet-bus-pill:focus-visible { outline: none; }
.h3cet-bus-pill:focus-visible rect:not(.h3cet-bus-pill-hit) { stroke: #ffd166; stroke-width: 2; filter: drop-shadow(0 0 4px rgba(255,209,102,0.85)); }
.h3cet-video-row { display: flex; background: #14171f; border-bottom: 1px solid #262b38; position: relative; flex-shrink: 0; }
.h3cet-bridges-row { display: flex; background: #121521; border-bottom: 1px solid #283049; position: relative; flex-shrink: 0; z-index: 6; }
.h3cet-rail.is-nested { padding-left: 9px; background: #141825; border-left: 2px solid #596ec4; }
.h3cet-rail.is-nested .h3cet-rail-name { color: #b7c5f4; font-size: 10px; }
.h3cet-bridges-track { flex: 1; position: relative; padding: 6px 10px 7px; min-width: 0; }
.h3cet-bridges-grid { position: relative; width: 100%; min-height: 102px; }
.h3cet-bridge-spacer-box { height: 119px; border-radius: 8px; border: 1.5px dashed rgba(127,148,240,0.46); background: repeating-linear-gradient(-45deg, rgba(127,148,240,0.11) 0 6px, rgba(127,148,240,0.03) 6px 12px); display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 4px; padding: 4px; box-sizing: border-box; cursor: pointer; position: relative; color: #b5c4f8; transition: border-color 120ms ease, background-color 120ms ease; }
.h3cet-bridge-spacer-box:hover, .h3cet-bridge-spacer-box.is-selected { border-color: #8aa2ff; background: repeating-linear-gradient(-45deg, rgba(127,148,240,0.2) 0 6px, rgba(127,148,240,0.07) 6px 12px); }
.h3cet-bridge-spacer-pill { max-width: 100%; padding: 2px 7px; border-radius: 999px; background: rgba(18,22,36,0.92); border: 1px solid rgba(127,148,240,0.52); font-size: 10px; font-weight: 600; color: #d5e0ff; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3cet-bridge-spacer-arrow { font-size: 10px; opacity: 0.72; line-height: 1; }
.h3cet-bridge-seam-tick { position: absolute; top: -7px; width: 2px; height: 9px; transform: translateX(-50%); background: linear-gradient(180deg, rgba(140,162,255,0.92), rgba(140,162,255,0.25)); pointer-events: none; z-index: 1; }
.h3cet-bridge-brackets { font-size: 9px; font-variant-numeric: tabular-nums; color: #a7baf5; background: rgba(127,148,240,0.16); border: 1px solid rgba(127,148,240,0.38); border-radius: 4px; padding: 0 4px; line-height: 14px; white-space: nowrap; flex-shrink: 0; }
.h3cet-video-track { flex: 1; position: relative; padding: 8px 10px 9px; min-width: 0; }
.h3cet-video-track.is-drop-over { outline: 2px dashed #6fa3ef; outline-offset: -3px; background: rgba(111,163,239,0.08); }
.h3cet-video-grid { display: flex; align-items: flex-start; position: relative; width: 100%; }
.h3cet-seam-col { width: 16px; min-width: 16px; height: 121px; flex-shrink: 0; align-self: flex-start; position: relative; display: flex; justify-content: center; overflow: visible; z-index: 6; }
.h3cet-seam-line { width: 2px; height: 100%; border-radius: 1px; opacity: 0.85; }
.h3cet-seam-line.kind-continue { background: #e0a83a; }
.h3cet-seam-line.kind-cut { background: repeating-linear-gradient(to bottom, #c3cad4 0 5px, transparent 5px 10px); }
.h3cet-seam-line.kind-new_scene { background: #6fa3ef; width: 2.5px; }
.h3cet-seam-line.kind-transition { background: repeating-linear-gradient(to bottom, #e0a83a 0 2px, transparent 2px 6px); }
.h3cet-seam-line.kind-bridge-out { background: linear-gradient(180deg, rgba(127,148,240,0.8), rgba(127,148,240,0.22)); }
.h3cet-root .h3cet-join-pill { position: absolute; top: 56px; left: 50%; transform: translate(-50%, -50%); z-index: 10; min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); height: var(--h3c-target-min, 24px); box-sizing: border-box; max-width: 104px; padding: 0 7px; border-radius: 999px; font-family: inherit; font-weight: 600; font-size: 10px; line-height: 1; background: rgba(20,24,33,0.95); border: 1px solid #3c4355; color: #d8deea; cursor: pointer; display: inline-flex; align-items: center; justify-content: center; gap: 4px; box-shadow: 0 3px 10px rgba(0,0,0,0.52); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.h3cet-root .h3cet-join-pill > span:last-child { overflow: hidden; text-overflow: ellipsis; min-width: 0; }
.h3cet-root .h3cet-join-pill:hover { background: #262d3d; transform: translate(-50%, -50%) scale(1.04); }
.h3cet-root .h3cet-join-pill.is-open { box-shadow: 0 0 0 2px #6fa3ef; }
.h3cet-root .h3cet-join-pill.kind-continue { border-color: rgba(224,168,58,0.82); color: #f0c265; }
.h3cet-root .h3cet-join-pill.kind-cut { border-color: rgba(195,202,212,0.65); border-style: dashed; color: #d3d8e0; }
.h3cet-root .h3cet-join-pill.kind-new_scene { border-color: rgba(111,163,239,0.82); color: #9bc0f7; }
.h3cet-root .h3cet-join-pill.kind-transition { border-color: rgba(224,168,58,0.72); border-style: dotted; color: #f0c265; }
.h3cet-root .h3cet-join-pill.has-bridge { box-shadow: 0 3px 10px rgba(0,0,0,0.52), inset 0 -2px 0 rgba(127,148,240,0.75); }
.h3cet-root .h3cet-join-pill.has-cut-transition { box-shadow: 0 3px 10px rgba(0,0,0,0.52), inset 0 -2px 0 rgba(110,165,255,0.85); }
.h3cet-root .h3cet-cut-badge { position: absolute; top: 86px; left: 50%; transform: translate(-50%, -50%); z-index: 10; min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); height: var(--h3c-target-min, 24px); box-sizing: border-box; max-width: 144px; padding: 0 7px; border-radius: 999px; font-family: inherit; font-weight: 600; font-size: 9.5px; line-height: 1; background: rgba(24,44,74,0.95); border: 1px solid #6ea5ff; color: #e2eeff; cursor: pointer; display: inline-flex; align-items: center; justify-content: center; box-shadow: 0 3px 10px rgba(0,0,0,0.52); white-space: nowrap; overflow: hidden; }
.h3cet-root .h3cet-cut-badge > span { overflow: hidden; text-overflow: ellipsis; min-width: 0; }
.h3cet-root .h3cet-cut-badge:hover, .h3cet-root .h3cet-cut-badge:focus-visible { border-color: #93c4ff; background: rgba(34,62,102,0.98); transform: translate(-50%, -50%) scale(1.04); z-index: 11; }
.h3cet-root .h3cet-cut-badge.bypassed { opacity: 0.58; border-style: dashed; border-color: #8290a6; background: rgba(26,30,40,0.92); color: #b7c2d4; }
.h3cet-root .h3cet-cut-badge.problem { border-color: #e0605a; background: rgba(74,24,26,0.95); color: #ffc6c2; }
.h3cet-join-br-dot { width: 4px; height: 4px; border-radius: 50%; background: #8da2ff; flex-shrink: 0; }
.h3cet-join-br-dot.is-off { background: #6b7488; }
.h3cet-join-dot { width: 5px; height: 5px; border-radius: 50%; flex-shrink: 0; }
.kind-continue .h3cet-join-dot, .kind-transition .h3cet-join-dot { background: #e0a83a; }
.kind-cut .h3cet-join-dot { background: #c3cad4; }
.kind-new_scene .h3cet-join-dot { background: #6fa3ef; }
.h3cet-clip-col, .h3cet-bridge-col { display: flex; flex-direction: column; position: relative; flex-shrink: 0; min-width: 0; }
.h3cet-clip-card { background: #1b2029; border: 1.5px solid #303747; border-radius: 8px; overflow: visible; display: flex; flex-direction: column; cursor: pointer; position: relative; }
.h3cet-clip-select, .h3cet-sublayer-select, .h3cet-bridge-select { position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; padding: 0; border: 0; border-radius: inherit; background: transparent; cursor: inherit; z-index: 1; }
.h3cet-clip-select:focus-visible, .h3cet-sublayer-select:focus-visible, .h3cet-bridge-select:focus-visible { outline: 2px solid #8fbcff; outline-offset: -2px; }
.h3cet-clip-card > .h3cet-clip-head { border-radius: 6.5px 6.5px 0 0; }
.h3cet-clip-card > .h3cet-clip-thumb { border-radius: 0 0 6.5px 6.5px; }
.h3cet-clip-card.is-mem-drag-source { border-color: #9be282; box-shadow: 0 0 0 2px rgba(155,226,130,0.45); }
.h3cet-clip-card.is-mem-drop-target { border-color: #b48ef0; box-shadow: 0 0 0 2px rgba(180,142,240,0.72), 0 0 18px rgba(180,142,240,0.28); }
.h3cet-mem-port { position: absolute; left: 50%; top: -7px; transform: translate(-50%, -5px) scale(0.86); width: var(--h3c-target-min, 24px); height: var(--h3c-target-min, 24px); min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); padding: 0; border: 0; border-radius: 50%; background: transparent; cursor: crosshair; z-index: 9; opacity: 0; display: inline-flex; align-items: center; justify-content: center; transition: opacity 120ms ease, transform 120ms ease; }
.h3cet-mem-port::before { content: ""; width: 13px; height: 13px; box-sizing: border-box; border-radius: 50%; border: 2px solid #8ee068; background: #131c17; box-shadow: 0 0 0 2px rgba(16,19,26,0.92), 0 0 8px rgba(142,224,104,0.42); transition: border-color 120ms ease, background-color 120ms ease, transform 120ms ease; }
.h3cet-clip-card:hover .h3cet-mem-port, .h3cet-clip-card:focus-within .h3cet-mem-port, .h3cet-clip-card.is-selected .h3cet-mem-port, .h3cet-root.is-mem-dragging .h3cet-mem-port { opacity: 1; transform: translate(-50%, -5px) scale(1); }
.h3cet-mem-port:hover::before, .h3cet-mem-port:focus-visible::before { background: #8ee068; border-color: #e2ffd4; transform: scale(1.18); }
.h3cet-mem-drag-svg { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; z-index: 46; overflow: visible; }
.h3cet-mem-drag-pill { position: absolute; z-index: 47; pointer-events: none; transform: translate(-50%, -50%); padding: 3px 9px; border-radius: 999px; background: rgba(18,24,34,0.96); border: 1px solid #9be282; color: #e2ffd4; font-size: 10.5px; font-weight: 600; white-space: nowrap; box-shadow: 0 6px 18px rgba(0,0,0,0.65); }
.h3cet-clip-card:hover { border-color: #55627c; }
.h3cet-clip-card.is-selected { border-color: #6ea5ff; box-shadow: 0 0 0 1px #6ea5ff; }
.h3cet-clip-card.is-dimmed { opacity: 0.28; filter: saturate(0.45); }
.h3cet-clip-card.is-disabled { background: var(--h3c-surface-low, #181c23); border-style: dashed; border-color: var(--h3c-border-control, #6b768c); }
.h3cet-clip-card.is-disabled .h3cet-clip-head { background: var(--h3c-surface, #1d2027); color: var(--h3c-text-muted, #9ca5b5); }
.h3cet-clip-card.is-disabled .h3cet-clip-thumb img { filter: grayscale(0.85) brightness(0.46); }
.h3cet-thumb-badge.is-disabled { color: var(--h3c-text-strong, #f0f3f8); background: var(--h3c-surface-elevated, #222630); border: 1px dashed var(--h3c-border-control, #6b768c); border-radius: 999px; font-weight: 600; line-height: 1.25; }
.h3cet-root button.h3cet-thumb-badge.is-disabled { pointer-events: auto; cursor: pointer; display: inline-flex; align-items: center; justify-content: center; box-sizing: border-box; min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); padding: 0 7px; font-family: inherit; font-size: 9.5px; transition: background-color 120ms ease, border-color 120ms ease; }
.h3cet-root button.h3cet-thumb-badge.is-disabled:hover:not(:disabled) { background: #2c3445; border-style: solid; border-color: #7eaaf0; color: #ffffff; }
.h3cet-root button.h3cet-thumb-badge.is-disabled:focus-visible { outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color, #8cb8ff); outline-offset: var(--h3c-focus-offset, 1px); }
.h3cet-root button.h3cet-thumb-badge.is-disabled:disabled { opacity: 0.45; cursor: default; }
.h3cet-prompt-cell.is-dimmed { opacity: 0.35; }
.h3cet-clip-card.is-multi-selected:not(.is-selected) { border-color: #6ea5ff; border-style: dashed; }
.h3cet-clip-card.is-mem-scene { border-color: #56cc8a; }
.h3cet-clip-card.is-mem-scene_tail { border-color: #56cc8a; border-style: dashed; }
.h3cet-clip-card.is-mem-cast { border-color: #b48ef0; }
.h3cet-clip-card.is-mem-selected { border-color: #8ee068; }
.h3cet-clip-card.is-trimmed-left { border-left-style: dotted; }
.h3cet-clip-card.is-trimmed-right { border-right-style: dotted; }
.h3cet-clip-head { height: 25px; padding: 0 6px; background: #212632; border-bottom: 1px solid #2b3140; display: flex; align-items: center; gap: 4px; font-size: 11px; overflow: hidden; }
.h3cet-clip-card[data-clip-color] > .h3cet-clip-head { box-shadow: inset 0 3px 0 0 var(--h3c-clip-color); }
.h3cet-color-menu-block { display: flex; flex-direction: column; gap: 5px; padding: 4px 8px 6px; }
.h3cet-color-menu-label { font-size: 10px; font-weight: 600; letter-spacing: 0.04em; text-transform: uppercase; color: #9aa4b4; }
.h3cet-color-menu-row { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.h3cet-color-swatch { width: 24px; height: 24px; padding: 0; border: 2px solid transparent; border-radius: 999px; background: transparent; cursor: pointer; display: inline-flex; align-items: center; justify-content: center; }
.h3cet-color-swatch::before { content: ""; width: 14px; height: 14px; border-radius: 999px; background: var(--swatch-color, #4EA1F3); border: 1px solid rgba(0,0,0,0.45); forced-color-adjust: none; }
.h3cet-color-swatch[aria-pressed="true"] { border-color: #ffffff; background: rgba(255,255,255,0.12); }
.h3cet-color-swatch:focus-visible { outline: 2px solid #7aa2f7; outline-offset: 1px; }
.h3cet-color-swatch:disabled { opacity: 0.45; cursor: default; }
.h3cet-color-clear { min-height: var(--h3c-target-min, 24px); padding: 2px 7px; border-radius: 5px; border: 1px solid #3c4454; background: transparent; color: #b8c2d2; font-size: 11px; cursor: pointer; }
.h3cet-color-clear:hover:not(:disabled) { background: rgba(255,255,255,0.08); color: #eef2f9; }
.h3cet-color-clear:disabled { opacity: 0.42; cursor: default; }
.h3cet-clip-card.is-selected .h3cet-clip-head { background: #25334a; }
.h3cet-clip-card.is-mem-scene .h3cet-clip-head, .h3cet-clip-card.is-mem-scene_tail .h3cet-clip-head { background: rgba(86,204,138,0.14); }
.h3cet-clip-card.is-mem-cast .h3cet-clip-head { background: rgba(180,142,240,0.16); }
.h3cet-clip-card.is-mem-selected .h3cet-clip-head { background: rgba(142,224,104,0.14); }
.h3cet-dot { width: 6px; height: 6px; border-radius: 50%; flex-shrink: 0; background: #6b7488; }
.h3cet-dot.done { background: #52c48c; }
.h3cet-dot.next { background: #e8bc54; }
.h3cet-dot.outdated { background: #e09a43; }
.h3cet-dot.missing { background: #e0605a; }
.h3cet-clip-num { font-weight: 700; color: #e8ecf5; white-space: nowrap; flex-shrink: 0; }
.h3cet-clip-dur { font-size: 10.5px; color: #9aa3b4; font-variant-numeric: tabular-nums; white-space: nowrap; flex-shrink: 0; }
.h3cet-track-tag { font-size: 9.5px; padding: 0 4px; border-radius: 3px; background: rgba(111,163,239,0.16); color: #9bc0f7; flex-shrink: 0; }
.h3cet-mem-badge { margin-left: auto; font-size: 9.5px; font-weight: 600; border-radius: 999px; padding: 0 6px; line-height: 16px; white-space: nowrap; flex: 0 1 auto; min-width: 0; max-width: 56%; overflow: hidden; text-overflow: ellipsis; }
.h3cet-mem-badge.mem-scene, .h3cet-mem-badge.mem-scene_tail { color: #a9f0c4; background: rgba(86,204,138,0.16); border: 1px solid rgba(86,204,138,0.55); }
.h3cet-mem-badge.mem-cast { color: #dfc8ff; background: rgba(180,142,240,0.18); border: 1px solid rgba(180,142,240,0.6); }
.h3cet-mem-badge.mem-selected { color: #cbf7b8; background: rgba(142,224,104,0.16); border: 1px solid rgba(142,224,104,0.6); }
.h3cet-takes-pill { margin-left: auto; font-size: 9.5px; color: #b5bece; background: rgba(255,255,255,0.08); border-radius: 999px; padding: 0 5px; line-height: 15px; font-variant-numeric: tabular-nums; flex-shrink: 0; }
.h3cet-clip-thumb { position: relative; height: 94px; background: #0c0f16; overflow: hidden; display: flex; align-items: center; justify-content: center; }
.h3cet-clip-thumb img, .h3cet-clip-thumb video { width: 100%; height: 100%; object-fit: cover; display: block; }
.h3cet-thumb-empty { font-size: 10.5px; color: var(--h3c-text-subtle, #8e98ab); text-align: center; padding: 6px; user-select: none; }
.h3cet-hover-play { position: absolute; inset: 0; background: linear-gradient(180deg, transparent 52%, rgba(10,12,18,0.78) 100%); opacity: 0; display: flex; align-items: flex-end; justify-content: flex-start; gap: var(--h3c-target-gap, 4px); padding: 5px 6px; pointer-events: none; transition: opacity 120ms; z-index: 4; }
.h3cet-clip-card:hover .h3cet-hover-play, .h3cet-clip-card:focus-within .h3cet-hover-play, .h3cet-clip-card.is-playing .h3cet-hover-play { opacity: 1; }
.h3cet-hover-play-btn { pointer-events: auto; width: var(--h3c-target-min, 24px); height: var(--h3c-target-min, 24px); min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); box-sizing: border-box; border-radius: 50%; padding: 0; display: inline-flex; align-items: center; justify-content: center; background: rgba(18,22,30,0.9); border: 1px solid rgba(255,255,255,0.28); color: #fff; cursor: pointer; }
.h3cet-hover-play-btn:hover { background: #3b6bb8; border-color: #6ea5ff; }
.h3cet-hover-play-btn:focus-visible { outline: 2px solid #8fbcff; outline-offset: 1px; }
.h3cet-hover-play-btn svg { width: 11px; height: 11px; }
.h3cet-edge-handle { position: absolute; top: 25px; bottom: 0; width: min(var(--h3c-target-min, 24px), 35%); padding: 0; border: 0; cursor: ew-resize; z-index: 5; background: transparent; appearance: none; }
.h3cet-edge-handle.left { left: 0; }
.h3cet-edge-handle.right { right: 0; }
.h3cet-edge-handle::after { content: ""; position: absolute; top: 50%; left: 50%; width: 2px; height: 18px; transform: translate(-50%,-50%); border-radius: 2px; background: #9dbef1; opacity: 0; pointer-events: none; }
.h3cet-edge-handle.left::after { left: 4px; right: auto; transform: translateY(-50%); }
.h3cet-edge-handle.right::after { right: 4px; left: auto; transform: translateY(-50%); }
.h3cet-clip-card:hover .h3cet-edge-handle::after, .h3cet-edge-handle:hover::after, .h3cet-edge-handle:focus-visible::after { opacity: 0.85; }
.h3cet-edge-handle.left:hover { background: linear-gradient(90deg, rgba(110,165,255,0.22) 0, rgba(110,165,255,0.22) 8px, transparent 8px); }
.h3cet-edge-handle.right:hover { background: linear-gradient(270deg, rgba(110,165,255,0.22) 0, rgba(110,165,255,0.22) 8px, transparent 8px); }
.h3cet-root .h3cet-trim-toggle.is-active { background: var(--h3c-warning-surface); border-color: var(--h3c-warning-border); color: var(--h3c-warning-text); box-shadow: inset 0 0 0 1px var(--h3c-warning-border); }
.h3cet-root.is-trim-mode .h3cet-clip-card[data-trim-hover="roll"],
.h3cet-root.is-trim-mode .h3cet-clip-card[data-trim-hover="roll"] .h3cet-edge-handle,
.h3cet-root.is-trim-mode .h3cet-seam-col[data-roll-seam] { cursor: col-resize; }
.h3cet-root.is-trim-mode .h3cet-clip-card[data-trim-hover="slip"] { cursor: ew-resize; box-shadow: inset 0 2px 0 0 var(--h3c-status-warn); }
.h3cet-root.is-trim-mode .h3cet-clip-card[data-trim-hover="slide"] { cursor: move; box-shadow: inset 0 -2px 0 0 var(--h3c-status-ok); }
.h3cet-root.is-trim-mode .h3cet-clip-card[data-trim-hover="roll"] { border-color: var(--h3c-status-warn); }
.h3cet-clip-card.is-trim-slipping { outline: 2px solid var(--h3c-status-warn); z-index: 20; cursor: ew-resize; }
.h3cet-clip-card.is-trim-rolling { outline: 2px solid var(--h3c-status-warn); z-index: 20; cursor: col-resize; }
.h3cet-clip-card.is-trim-sliding { outline: 2px solid var(--h3c-status-ok); z-index: 20; cursor: move; }
.h3cet-slip-handles { position: absolute; left: 4px; right: 4px; bottom: 4px; height: 6px; border-radius: 3px; background: var(--h3c-surface-overlay); border: 1px solid var(--h3c-warning-border); overflow: hidden; pointer-events: none; z-index: 15; }
.h3cet-slip-window { position: absolute; top: 0; bottom: 0; background: var(--h3c-status-warn); border-radius: 2px; }
.h3cet-onscreen-track { position: absolute; top: 0; left: 0; right: 0; height: 5px; background: rgba(0,0,0,0.72); z-index: 3; pointer-events: none; }
.h3cet-onscreen-span { position: absolute; top: 0; bottom: 0; background: #f1c25b; }
.h3cet-thumb-tags { position: absolute; bottom: 5px; right: calc(min(var(--h3c-target-min, 24px), 35%) + var(--h3c-target-gap, 4px)); max-width: calc(100% - 56px); display: flex; align-items: center; gap: var(--h3c-target-gap, 4px); pointer-events: none; z-index: 6; }
.h3cet-thumb-badge { font-size: 9.5px; padding: 1px 5px; border-radius: 3px; background: rgba(12,14,20,0.86); color: #cdd5e3; border: 1px solid rgba(255,255,255,0.14); }
.h3cet-thumb-badge.is-next { color: #f5d27b; border-color: rgba(232,188,84,0.45); }
.h3cet-thumb-badge.is-warn { color: #ffb3ad; border-color: rgba(224,96,90,0.5); }
.h3cet-thumb-badge.is-retime { color: #e5d8ff; background: rgba(54,36,78,0.9); border-color: rgba(155,116,232,0.65); border-radius: 999px; font-weight: 600; line-height: 1.25; }
.h3cet-root button.h3cet-thumb-badge.is-retime { pointer-events: auto; cursor: pointer; display: inline-flex; align-items: center; justify-content: center; box-sizing: border-box; min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); padding: 0 7px; font-family: inherit; transition: background-color 120ms ease, border-color 120ms ease; }
.h3cet-root button.h3cet-thumb-badge.is-retime:hover { background: rgba(84,54,126,0.95); border-color: #c2a2ff; color: #f4eeff; }
.h3cet-root button.h3cet-thumb-badge.is-retime:focus-visible { outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color, #8cb8ff); outline-offset: var(--h3c-focus-offset, 1px); }
.h3cet-thumb-badge.is-extend { color: #c7f9de; background: rgba(24,72,50,0.92); border-color: rgba(82,196,138,0.68); border-radius: 999px; font-weight: 600; line-height: 1.25; }
.h3cet-root button.h3cet-thumb-badge.is-extend { pointer-events: auto; cursor: pointer; display: inline-flex; align-items: center; justify-content: center; box-sizing: border-box; min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); padding: 0 7px; font-family: inherit; transition: background-color 120ms ease, border-color 120ms ease; }
.h3cet-root button.h3cet-thumb-badge.is-extend:hover { background: rgba(34,104,72,0.96); border-color: #7ee3ae; color: #ebfff4; }
.h3cet-root button.h3cet-thumb-badge.is-extend:focus-visible { outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color, #8cb8ff); outline-offset: var(--h3c-focus-offset, 1px); }
.h3cet-extend-preview { position: absolute; top: 0; bottom: 0; z-index: 12; pointer-events: none; display: flex; align-items: center; justify-content: center; padding: 0 6px; box-sizing: border-box; border: 1.5px dashed rgba(82,196,138,0.88); border-radius: 6px; background: repeating-linear-gradient(-45deg, rgba(46,132,92,0.24) 0 6px, rgba(46,132,92,0.12) 6px 12px); color: #c7f9de; font: 600 10.5px/1.2 system-ui, sans-serif; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.h3cet-extend-preview.is-left { right: 100%; margin-right: 2px; }
.h3cet-extend-preview.is-right { left: 100%; margin-left: 2px; }
.h3cet-relink-btn { position: absolute; top: 6px; right: 6px; z-index: 6; }
.h3cet-stack-wrap { position: relative; margin-top: 5px; padding-left: 8px; display: flex; flex-direction: column; gap: 5px; }
.h3cet-stack-bracket { position: absolute; left: 0; top: -118px; bottom: 5px; width: 6px; border-left: 2px solid #f1c25b; border-top: 2px solid #f1c25b; border-bottom: 2px solid #f1c25b; border-radius: 4px 0 0 4px; opacity: 0.84; pointer-events: none; }
.h3cet-root .h3cet-switch-pill { align-self: center; display: inline-flex; align-items: center; justify-content: center; min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); height: var(--h3c-target-min, 24px); box-sizing: border-box; padding: 0 8px; border-radius: 999px; background: rgba(241,194,91,0.14); border: 1px solid rgba(241,194,91,0.5); color: #f7db94; font-family: inherit; font-weight: 500; font-size: 10px; line-height: 1; cursor: pointer; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3cet-root .h3cet-switch-pill:hover { background: rgba(241,194,91,0.24); border-color: #f1c25b; }
.h3cet-sublayer { display: flex; align-items: center; gap: 6px; height: 46px; padding: 7px 6px 3px 4px; background: #1b1e26; border: 1.5px solid #484231; border-radius: 6px; cursor: pointer; position: relative; overflow: hidden; }
.h3cet-sublayer:hover { border-color: #f1c25b; background: #23262e; }
.h3cet-sublayer.is-active-layer { border-color: #f1c25b; background: #29251a; box-shadow: 0 0 0 1px rgba(241,194,91,0.55); }
.h3cet-sublayer-thumb { width: 54px; height: 32px; border-radius: 4px; overflow: hidden; background: #0c0e13; flex-shrink: 0; display: flex; align-items: center; justify-content: center; font-size: 9px; color: var(--h3c-text-subtle, #8e98ab); }
.h3cet-sublayer-thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
.h3cet-sublayer-info { min-width: 0; flex: 1; }
.h3cet-sublayer-title { font-size: 10.5px; font-weight: 600; color: #f7db94; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.h3cet-sublayer-meta { font-size: 9.5px; color: #8c95a6; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.h3cet-bridge-card { position: absolute; height: 102px; background: #191d2b; border: 1.5px solid #445180; border-radius: 8px; overflow: hidden; cursor: pointer; display: flex; flex-direction: column; box-sizing: border-box; z-index: 2; }
.h3cet-bridge-card.is-edit { border-color: #6b63b5; background: #1b192b; }
.h3cet-bridge-card.is-bypassed { border-style: dashed; border-color: #4a5372; opacity: 0.64; }
.h3cet-bridge-card.is-bypassed:hover, .h3cet-bridge-card.is-bypassed.is-selected { opacity: 0.92; }
.h3cet-bridge-card:hover, .h3cet-bridge-card.is-selected { border-color: #7f94f0; box-shadow: 0 0 0 1px #7f94f0; z-index: 4; }
.h3cet-bridge-head { height: 24px; padding: 0 5px; background: #20253a; border-bottom: 1px solid #30395c; display: flex; align-items: center; justify-content: space-between; gap: 4px; font-size: 10px; font-weight: 600; color: #cdd8ff; overflow: hidden; flex-shrink: 0; }
.h3cet-bridge-head > span:first-child { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3cet-bridge-thumb { flex: 1 1 auto; min-height: 0; position: relative; background: #100f1a; overflow: hidden; display: flex; align-items: center; justify-content: center; }
.h3cet-bridge-thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
.h3cet-bridge-tag { position: absolute; bottom: 4px; left: 4px; right: 4px; display: flex; align-items: center; justify-content: space-between; gap: 4px; font-size: 9.5px; color: #d6e0ff; background: rgba(14,17,28,0.84); border: 1px solid rgba(127,148,240,0.38); border-radius: 4px; padding: 1px 5px; overflow: hidden; }
.h3cet-bridge-tag > span:first-child { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
.h3cet-bridge-tag > span:last-child { flex-shrink: 0; white-space: nowrap; }
.h3cet-end-cap { width: 34px; min-width: 34px; height: 119px; margin-left: 8px; flex-shrink: 0; border-radius: 8px; border: 1.5px dashed #364056; background: rgba(110,165,255,0.03); color: #8c9bb5; display: inline-flex; align-items: center; justify-content: center; cursor: pointer; padding: 0; }
.h3cet-end-cap:hover:not(:disabled) { border-color: #6ea5ff; background: rgba(110,165,255,0.12); color: #e6f0ff; }
.h3cet-end-cap:disabled { opacity: 0.35; cursor: default; }
.h3cet-end-cap svg { width: 16px; height: 16px; }
.h3cet-edits-row { display: flex; background: #131722; border-bottom: 1px solid #262b38; flex-shrink: 0; }
.h3cet-edits-track { flex: 1; display: flex; align-items: center; flex-wrap: wrap; gap: 6px; padding: 5px 10px; min-width: 0; }
.h3cet-root .h3cet-patch-chip { display: inline-flex; align-items: center; gap: 5px; height: 24px; padding: 0 7px; border-radius: 5px; border: 1px solid #3c5477; background: rgba(78,161,243,0.12); color: #d7e8ff; font-size: 11px; cursor: pointer; }
.h3cet-patch-chip.kind-audio_patch { border-color: #6a4e8c; background: rgba(176,124,232,0.14); color: #ebd9ff; }
.h3cet-patch-chip.kind-keyframe_chunk { border-color: #3a7c5d; background: rgba(92,201,143,0.14); color: #ccf2dd; }
.h3cet-patch-chip.kind-take { border-color: #8c6e38; background: rgba(224,169,79,0.14); color: #f6e3bf; }
.h3cet-patch-chip.is-bypassed { opacity: 0.48; border-style: dashed; }
.h3cet-patch-chip:hover { filter: brightness(1.12); }
.h3cet-prompt-slot { display: flex; flex: 0 0 auto; background: #12161e; border-bottom: 1px solid #262b38; }
.h3cet-prompt-row { display: flex; flex: 1 1 auto; min-width: 0; }
.h3cet-prompt-rail { justify-content: flex-start; padding-top: 7px; gap: 4px; }
.h3cet-root .h3cet-prompt-mode { width: 58px; min-height: var(--h3c-target-min, 24px); appearance: none; -webkit-appearance: none; background: #0f1219 url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='8' height='5' viewBox='0 0 8 5'%3E%3Cpath fill='%239aa3b4' d='M0 0l4 5 4-5z'/%3E%3C/svg%3E") no-repeat right 4px center; border: 1px solid var(--h3c-border-control, #6b768c); border-radius: 4px; color: #c4cde0; font-family: inherit; font-weight: 500; font-size: 9.5px; line-height: 1.25; padding: 2px 13px 2px 4px; cursor: pointer; box-sizing: border-box; }
.h3cet-prompt-track { flex: 1; position: relative; padding: 7px 10px 8px; display: flex; min-width: 0; }
.h3cet-prompt-grid { display: flex; align-items: stretch; position: relative; width: 100%; }
.h3cet-prompt-seam { width: 16px; min-width: 16px; flex-shrink: 0; display: flex; justify-content: center; }
.h3cet-prompt-seam-line { width: 1px; height: 100%; background: rgba(68,78,98,0.28); }
.h3cet-prompt-cell { display: flex; flex-direction: column; flex-shrink: 0; min-width: 0; height: 84px; background: #161a23; border: 1px solid #2a3040; border-radius: 8px; overflow: hidden; cursor: pointer; text-align: left; }
.h3cet-prompt-cell:hover { border-color: #4f5d7a; background: #1b202c; }
.h3cet-prompt-cell.is-selected { border-color: #6ea5ff; background: #1c2230; }
.h3cet-prompt-cell.is-composer-open { border-color: #8cb8ff; box-shadow: 0 0 0 1px #6ea5ff; background: #20283a; }
.h3cet-prompt-cell.is-layer-b { border-color: #f1c25b; background: #211f19; }
.h3cet-prompt-cell.is-bridge { background: #171b29; border-color: #3e4b76; }
.h3cet-prompt-cell.is-bridge.is-selected { border-color: #7f94f0; }
.h3cet-p-head { display: flex; align-items: center; gap: 4px; padding: 4px 6px 2px; min-height: 22px; overflow: hidden; flex-shrink: 0; }
.h3cet-p-pill { display: inline-flex; align-items: center; gap: 3px; height: 16px; padding: 0 5px; border-radius: 4px; font-family: inherit; font-weight: 500; font-size: 9.5px; line-height: 1; background: #212735; border: 1px solid #343d50; color: #c7d0e0; white-space: nowrap; min-width: 0; overflow: hidden; text-overflow: ellipsis; flex-shrink: 1; }
.h3cet-p-pill.cam { background: #1c2536; border-color: #304466; color: #a7c5f4; }
.h3cet-p-pill.dlg { background: #2a1f36; border-color: #533c6e; color: #dfbbf7; flex-shrink: 0; }
.h3cet-p-pill.layer-b { background: rgba(241,194,91,0.16); border-color: rgba(241,194,91,0.52); color: #f7db94; flex-shrink: 0; }
.h3cet-p-edit-hint { margin-left: auto; color: var(--h3c-text-subtle, #8e98ab); display: inline-flex; align-items: center; flex-shrink: 0; }
.h3cet-p-edit-hint svg { width: 11px; height: 11px; }
.h3cet-prompt-cell:hover .h3cet-p-edit-hint, .h3cet-prompt-cell.is-selected .h3cet-p-edit-hint { color: #9ec0f8; }
.h3cet-p-preview { flex: 0 0 auto; padding: 2px 7px 0; font-size: 11px; line-height: 1.38; max-height: 33px; color: #ced6e6; overflow: hidden; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; word-break: break-word; }
.h3cet-p-preview.is-placeholder { color: var(--h3c-text-subtle, #8e98ab); font-style: italic; }
.h3cet-p-foot { margin-top: auto; display: flex; align-items: center; justify-content: space-between; gap: 4px; padding: 3px 7px 5px; font-size: 9.5px; color: var(--h3c-text-subtle, #8e98ab); flex-shrink: 0; overflow: hidden; }
.h3cet-p-foot-meta { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
.h3cet-calm-mem { font-size: 9px; font-weight: 600; border-radius: 999px; padding: 0 5px; line-height: 14px; border: 1px solid #353d4f; color: #9ea7b8; white-space: nowrap; flex-shrink: 0; }
.h3cet-calm-mem.mem-scene, .h3cet-calm-mem.mem-scene_tail { border-color: rgba(86,204,138,0.55); color: #a8efc3; background: rgba(86,204,138,0.14); }
.h3cet-calm-mem.mem-cast { border-color: rgba(180,142,240,0.6); color: #dfc8ff; background: rgba(180,142,240,0.16); }
.h3cet-calm-mem.mem-selected { border-color: rgba(142,224,104,0.6); color: #c8f7b5; background: rgba(142,224,104,0.14); }
.h3cet-audio-row { display: flex; min-height: 60px; background: #11161c; border-bottom: 1px solid #262b38; position: relative; flex-shrink: 0; }
.h3cet-audio-rail.has-lanes { justify-content: flex-start; padding: 6px 3px; gap: 5px; }
.h3cet-audio-lane-head { position: relative; width: 100%; height: 48px; display: flex; flex-direction: column; justify-content: space-between; gap: 0; box-sizing: border-box; }
.h3cet-audio-lane-head-top { display: flex; align-items: center; justify-content: space-between; gap: 2px; min-width: 0; }
.h3cet-audio-lane-head.is-muted .h3cet-audio-rail-slot, .h3cet-audio-lane-head.is-dimmed .h3cet-audio-rail-slot { color: #8f9ead; }
.h3cet-audio-rail-slot { flex: 1 1 auto; min-width: 0; font-size: 9.5px; font-weight: 600; color: var(--h3c-text-muted, #9ca5b5); line-height: 24px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.h3cet-audio-track { flex: 1; padding: 6px 10px; position: relative; display: flex; flex-direction: column; gap: 5px; min-width: 0; }
.h3cet-audio-empty { font-size: 11px; color: var(--h3c-text-subtle, #8e98ab); padding: 8px 4px; }
.h3cet-audio-lane { position: relative; height: 48px; width: 100%; }
.h3cet-audio-clip { position: absolute; top: 0; bottom: 0; background: rgba(79,167,196,0.14); border: 1px solid rgba(79,167,196,0.45); border-radius: 5px; overflow: hidden; cursor: grab; contain: layout style; touch-action: none; }
.h3cet-audio-clip.missing { border-color: #d9a04a; background: #3b2a17; }
.h3cet-audio-missing-bar { position: absolute; left: 8px; bottom: 2px; z-index: 5; display: inline-flex; align-items: center; gap: 4px; max-width: calc(100% - 16px); pointer-events: auto; }
.h3cet-audio-missing-bar .h3cet-thumb-badge { white-space: nowrap; }
.h3cet-audio-missing-bar .h3cet-audio-relink-btn { min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); padding: 1px 7px; font-size: 10px; line-height: 14px; white-space: nowrap; }
.h3cet-audio-clip.is-disabled,
.h3cet-audio-lane.is-muted .h3cet-audio-clip,
.h3cet-audio-lane.is-dimmed .h3cet-audio-clip { background: #1f272b; border-color: #5c7078; border-style: dashed; }
.h3cet-audio-clip.is-disabled .h3cet-audio-wave,
.h3cet-audio-clip.is-disabled .h3ct-audio-mix-overlay,
.h3cet-audio-lane.is-muted .h3cet-audio-clip .h3cet-audio-wave,
.h3cet-audio-lane.is-muted .h3cet-audio-clip .h3ct-audio-mix-overlay,
.h3cet-audio-lane.is-dimmed .h3cet-audio-clip .h3cet-audio-wave,
.h3cet-audio-lane.is-dimmed .h3cet-audio-clip .h3ct-audio-mix-overlay { opacity: 0.32; filter: grayscale(0.85); }
.h3cet-audio-clip.is-disabled .h3cet-audio-meta,
.h3cet-audio-lane.is-muted .h3cet-audio-meta,
.h3cet-audio-lane.is-dimmed .h3cet-audio-meta { color: #d7e2e6; background: #141c20; border-color: #5c7078; }
.h3cet-audio-select { position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; padding: 0; border: 0; border-radius: inherit; background: transparent; cursor: inherit; z-index: 2; }
.h3cet-audio-select:focus-visible { outline: 2px solid #8fbcff; outline-offset: -2px; }
.h3cet-audio-clip svg, .h3cet-audio-meta { pointer-events: none; }
.h3cet-audio-clip:hover { border-color: #7cd0ec; }
.h3cet-audio-clip.is-dragging { border-color: #9fe6ff; box-shadow: 0 0 0 1.5px rgba(124,208,236,0.65); cursor: grabbing; z-index: 6; }
.h3cet-audio-handle { position: absolute; top: 0; bottom: 0; width: min(var(--h3c-target-min, 24px), 35%); cursor: ew-resize; z-index: 4; background: transparent; }
.h3cet-root .h3ct-audio-lane-controls { display: inline-flex; align-items: center; gap: var(--h3c-target-gap, 4px); }
.h3cet-root .h3ct-audio-lane-btn { width: var(--h3c-target-min, 24px); height: var(--h3c-target-min, 24px); min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); padding: 0; border-radius: 3px; border: 1px solid #486064; background: rgba(18, 24, 28, 0.88); color: #cfe0e2; font: 700 10px/1 system-ui, sans-serif; cursor: pointer; display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; }
.h3cet-root .h3ct-audio-lane-btn:hover:not(:disabled) { border-color: #7ec8bc; color: #fff; }
.h3cet-root .h3ct-audio-lane-btn:focus-visible { outline: 2px solid #ffd166; outline-offset: 1px; }
.h3cet-root .h3ct-audio-lane-btn.h3ct-audio-mute.is-active { background: #b83b3b; border-color: #f08a8a; color: #fff; }
.h3cet-root .h3ct-audio-lane-btn.h3ct-audio-solo.is-active { background: #c28e1c; border-color: #ffd166; color: #111; }
.h3cet-root .h3ct-audio-lane-btn.h3ct-audio-kf-add { background: rgba(245, 158, 11, 0.18); border-color: #f59e0b; color: #ffd166; font-size: 9.5px; letter-spacing: -0.04em; }
.h3cet-root .h3ct-audio-lane-btn.h3ct-audio-kf-add:hover:not(:disabled) { background: rgba(245, 158, 11, 0.32); border-color: #ffd166; color: #fff3c4; }
.h3cet-root .h3ct-audio-lane-btn:disabled { opacity: 0.42; cursor: default; }
.h3cet-root .h3ct-audio-mix-overlay { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; z-index: 2; }
.h3cet-root .h3ct-audio-fade-mask { fill: rgba(11, 16, 20, 0.58); }
.h3cet-root .h3ct-audio-gain-curve { fill: none; stroke: #ffd166; stroke-width: 1.8; vector-effect: non-scaling-stroke; opacity: 0.92; }
.h3cet-root .h3ct-audio-gain-bar { position: absolute; left: min(var(--h3c-target-min, 24px), 35%); right: min(var(--h3c-target-min, 24px), 35%); height: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); transform: translateY(-50%); cursor: ns-resize; z-index: 3; touch-action: none; background: transparent; }
.h3cet-root .h3ct-audio-gain-bar::after { content: ''; position: absolute; left: 0; right: 0; top: 50%; height: 2px; transform: translateY(-50%); background: rgba(255, 209, 102, 0.82); border-radius: 1px; pointer-events: none; transition: background-color .12s ease, height .12s ease; }
.h3cet-root .h3ct-audio-gain-bar:hover::after, .h3cet-root .h3ct-audio-gain-bar:active::after { height: 3px; background: #ffe08a; }
.h3cet-root .h3ct-audio-gain-bar[data-has-keyframes="1"] { display: none; pointer-events: none; }
.h3cet-root .h3ct-audio-kf-layer { position: absolute; inset: 0; pointer-events: none; z-index: 4; }
.h3cet-root .h3ct-audio-kf-node { position: absolute; width: var(--h3c-target-min, 24px); height: var(--h3c-target-min, 24px); min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); transform: translate(-50%, -50%); cursor: move; pointer-events: auto; touch-action: none; background: transparent; z-index: 6; }
.h3cet-root .h3ct-audio-kf-node::after { content: ''; position: absolute; left: 50%; top: 50%; width: 9px; height: 9px; border-radius: 50%; transform: translate(-50%, -50%); background: #ffd166; border: 2px solid #101218; box-shadow: 0 0 0 1px rgba(255, 209, 102, 0.5); pointer-events: none; transition: transform .12s ease, background-color .12s ease; }
.h3cet-root .h3ct-audio-kf-node:hover::after, .h3cet-root .h3ct-audio-kf-node:active::after { background: #fff3c4; transform: translate(-50%, -50%) scale(1.22); }
.h3cet-root .h3ct-audio-kf-node.is-highlight::after { background: #fff3c4; box-shadow: 0 0 0 3px rgba(255, 209, 102, 0.55); transform: translate(-50%, -50%) scale(1.28); }
.h3cet-root .h3ct-audio-fade-handle { position: absolute; top: 0; width: var(--h3c-target-min, 24px); height: var(--h3c-target-min, 24px); min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); cursor: ew-resize; z-index: 5; touch-action: none; background: transparent; }
.h3cet-root .h3ct-audio-fade-handle::after { content: ''; position: absolute; top: 2px; width: 8px; height: 8px; border-radius: 2px; background: #ffd166; border: 1px solid #101218; pointer-events: none; transition: transform .12s ease, background-color .12s ease; }
.h3cet-root .h3ct-audio-fade-handle.fade-in::after { left: 2px; }
.h3cet-root .h3ct-audio-fade-handle.fade-out::after { right: 2px; }
.h3cet-root .h3ct-audio-fade-handle[data-fade-active="1"]::after { left: 50%; right: auto; transform: translateX(-50%); }
.h3cet-root .h3ct-audio-fade-handle:hover::after, .h3cet-root .h3ct-audio-fade-handle:active::after { background: #fff0b3; transform: scale(1.15); }
.h3cet-root .h3ct-audio-fade-handle[data-fade-active="1"]:hover::after, .h3cet-root .h3ct-audio-fade-handle[data-fade-active="1"]:active::after { background: #fff0b3; transform: translateX(-50%) scale(1.15); }
.h3cet-audio-handle.left { left: 0; }
.h3cet-audio-handle.right { right: 0; }
.h3cet-audio-handle::after { content: ""; position: absolute; top: 50%; left: 50%; width: 2px; height: 14px; transform: translate(-50%,-50%); border-radius: 2px; background: #9fe6ff; opacity: 0; pointer-events: none; }
.h3cet-audio-handle.left::after { left: 3px; right: auto; transform: translateY(-50%); }
.h3cet-audio-handle.right::after { right: 3px; left: auto; transform: translateY(-50%); }
.h3cet-audio-clip:hover .h3cet-audio-handle::after, .h3cet-audio-handle:hover::after, .h3cet-audio-handle:focus-visible::after { opacity: 0.85; }
.h3cet-audio-handle.left:hover { background: linear-gradient(90deg, rgba(124,208,236,0.26) 0, rgba(124,208,236,0.26) 8px, transparent 8px); }
.h3cet-audio-handle.right:hover { background: linear-gradient(270deg, rgba(124,208,236,0.26) 0, rgba(124,208,236,0.26) 8px, transparent 8px); }
.h3cet-audio-handle:focus-visible { background: rgba(124,208,236,0.26); }
.h3cet-audio-wave { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
.h3cet-audio-meta { position: absolute; top: 3px; left: 6px; z-index: 3; display: inline-flex; align-items: center; gap: 5px; font-size: 10px; font-weight: 600; color: #c4e9f6; background: rgba(12,26,33,0.84); border: 1px solid rgba(79,167,196,0.38); border-radius: 4px; padding: 1px 6px; pointer-events: none; max-width: calc(100% - 12px); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3cet-audio-slice { position: absolute; top: 0; bottom: 0; background: rgba(79,167,196,0.28); border-left: 2px solid #7cd0ec; border-right: 2px solid #7cd0ec; z-index: 2; pointer-events: none; }
.h3cet-audio-slice-lbl { position: absolute; bottom: 2px; left: 4px; font-size: 9.5px; font-weight: 600; color: #e4f8ff; background: rgba(12,26,33,0.9); border-radius: 3px; padding: 0 4px; white-space: nowrap; }
.h3cet-text-row { display: flex; min-height: 38px; background: #141421; border-bottom: 1px solid #262b38; position: relative; flex-shrink: 0; }
.h3cet-text-rail.is-multi { justify-content: flex-start; padding: 4px 5px; gap: 4px; }
.h3cet-root .h3cet-text-rail-item { display: flex; align-items: center; width: 100%; height: 30px; padding: 0 2px; border: 0; border-radius: 4px; background: transparent; color: #c7b6dc; font-family: inherit; font-size: 10px; font-weight: 600; text-align: left; cursor: pointer; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3cet-root .h3cet-text-rail-item:hover { background: rgba(176,148,206,0.14); color: #f0e7fc; }
.h3cet-text-track { flex: 1; display: flex; flex-direction: column; gap: 4px; padding: 4px 10px; position: relative; min-width: 0; }
.h3cet-text-lane { position: relative; height: 30px; width: 100%; border-radius: 4px; background: rgba(255,255,255,0.015); }
.h3cet-text-cue { position: absolute; top: 2px; bottom: 2px; background: rgba(132,114,151,0.28); border: 1px solid rgba(176,148,206,0.52); border-radius: 4px; padding: 2px 6px; font-size: 10.5px; line-height: 20px; color: #f0e7fc; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; cursor: pointer; }
.h3cet-text-cue:hover { border-color: #d6baf8; }
/* Addable Empty Timeline Lanes + Sticky Add-Lane Footer (matching regular Timeline) */
.h3cet-empty-lanes { position: relative; z-index: 15; flex: 1 1 auto; display: flex; flex-direction: column; min-height: 96px; padding-bottom: 12px; box-sizing: border-box; background: #0f131a; --h3cet-grid-step: 96px; }
.h3cet-empty-lane { display: flex; height: 32px; min-height: 32px; flex-shrink: 0; border-bottom: 1px solid #1e2330; position: relative; transition: background-color 120ms ease; }
.h3cet-empty-lane:hover { background: rgba(111,163,239,0.045); }
.h3cet-empty-lane.is-drop-over { background: rgba(111,163,239,0.12); outline: 1.5px dashed #6fa3ef; outline-offset: -2px; }
.h3cet-empty-rail { flex-direction: row; align-items: center; justify-content: flex-start; gap: 4px; background: #141820; color: var(--h3c-text-subtle, #8e98ab); font-size: 10px; font-weight: 600; transition: color 120ms ease, background-color 120ms ease; }
.h3cet-empty-rail svg { width: 13px; height: 13px; flex-shrink: 0; opacity: 0.72; }
.h3cet-empty-lane:hover .h3cet-empty-rail { color: #b7c2d6; background: #191e29; }
.h3cet-empty-lane-body { flex: 1 1 auto; min-width: 0; display: flex; align-items: center; padding: 0 10px 0 16px; background-image: repeating-linear-gradient(to right, rgba(68,78,98,0.18) 0 1px, transparent 1px var(--h3cet-grid-step, 96px)); background-position: 10px 0; }
.h3cet-empty-lane-sticky { display: inline-flex; align-items: center; gap: 10px; max-width: 100%; min-width: 0; position: sticky; left: 84px; }
.h3cet-root .h3cet-empty-lane-btn { display: inline-flex; align-items: center; gap: 6px; flex-shrink: 0; height: 26px; padding: 0 10px; border-radius: 6px; border: 1px dashed rgba(82,94,118,0.45); background: rgba(255,255,255,0.015); color: var(--h3c-text-muted, #9ca5b5); font-family: inherit; font-weight: 500; font-size: 11px; line-height: 1; cursor: pointer; white-space: nowrap; transition: border-color 120ms ease, background-color 120ms ease, color 120ms ease; }
.h3cet-root .h3cet-empty-lane-btn svg { width: 12px; height: 12px; flex-shrink: 0; }
.h3cet-root .h3cet-empty-lane-btn:hover:not(:disabled), .h3cet-empty-lane:hover .h3cet-empty-lane-btn:not(:disabled) { border-color: rgba(110,165,255,0.58); background: rgba(110,165,255,0.08); color: #dce7fa; }
.h3cet-root .h3cet-empty-lane-btn:disabled { opacity: 0.4; cursor: default; }
.h3cet-empty-lane-hint { min-width: 0; overflow: hidden; text-overflow: ellipsis; font-size: 10.5px; color: var(--h3c-text-subtle, #8e98ab); white-space: nowrap; pointer-events: none; transition: color 120ms ease; }
.h3cet-empty-lane:hover .h3cet-empty-lane-hint { color: #b7c2d6; }
.h3cet-empty-fill { flex: 1 1 auto; display: flex; min-height: 12px; }
.h3cet-empty-rail-fill { justify-content: flex-start; padding: 0; background-color: #13171f; background-image: repeating-linear-gradient(to bottom, transparent 0 39px, rgba(35,41,56,0.72) 39px 40px); }
.h3cet-empty-fill-body { flex: 1 1 auto; min-width: 0; background-color: #0f131a; background-image: repeating-linear-gradient(to bottom, transparent 0 39px, rgba(32,37,50,0.72) 39px 40px), repeating-linear-gradient(to right, rgba(68,78,98,0.14) 0 1px, transparent 1px var(--h3cet-grid-step, 96px)); background-position: 0 0, 10px 0; }
.h3cet-footer { flex: 0 0 auto; display: flex; align-items: center; gap: 10px; min-height: 34px; padding: 4px 10px; background: #1d2027; border-top: 1px solid #343a46; font-size: 11.5px; color: var(--h3c-text-muted, #9ca5b5); overflow: hidden; }
.h3cet-footer-add { display: inline-flex; align-items: center; gap: 5px; flex-shrink: 0; color: #c3cad4; font-weight: 500; }
.h3cet-root .h3cet-footer-btn { display: inline-flex; align-items: center; justify-content: center; gap: 4px; min-width: 26px; height: 24px; padding: 0 7px; border-radius: 5px; border: 1px solid #343b4c; background: #252a33; color: #cfd6e4; font-family: inherit; font-weight: 500; font-size: 11px; line-height: 1; cursor: pointer; }
.h3cet-root .h3cet-footer-btn svg { width: 13px; height: 13px; flex-shrink: 0; }
.h3cet-root .h3cet-footer-btn:hover:not(:disabled) { background: #2f3644; border-color: #54617d; color: #fff; }
.h3cet-root .h3cet-footer-btn:disabled { opacity: 0.42; cursor: default; }
.h3cet-footer-status { font-size: 11px; color: var(--h3c-text-muted, #9ca5b5); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; font-variant-numeric: tabular-nums; }
.h3cet-footer-status.is-warn { color: #edbd83; }
.h3cet-footer-hints { margin-left: auto; font-size: 10.5px; color: var(--h3c-text-muted, #9ca5b5); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; flex-shrink: 1; }

/* Unified Floating Composer (580px, shared theme tokens, borderless prompt, hover-raised chips, inline More) */
.h3cet-composer { position: absolute; z-index: 45; width: min(580px, calc(100% - 24px)); max-height: min(640px, calc(100% - 48px)); background: var(--h3c-composer-surface); border: 1px solid var(--h3c-composer-border); border-radius: 14px; box-shadow: var(--h3c-shadow-popover); display: flex; flex-direction: column; overflow: hidden; color: var(--h3c-text); }
.h3cet-composer:focus-within { border-color: var(--h3c-border-control); }
.h3cet-comp-head { display: flex; align-items: center; gap: 6px; padding: 9px 12px 7px; background: transparent; border-bottom: 1px solid var(--h3c-border); cursor: grab; user-select: none; flex-shrink: 0; }
.h3cet-comp-head:active { cursor: grabbing; }
.h3cet-comp-grip { display: inline-flex; flex-direction: column; gap: 2px; padding: 2px 3px 2px 0; opacity: 0.42; pointer-events: none; flex-shrink: 0; }
.h3cet-comp-grip::before, .h3cet-comp-grip::after { content: ""; display: block; width: 10px; height: 2px; border-radius: 1px; background: currentColor; }
.h3cet-comp-nav { display: inline-flex; align-items: center; gap: 2px; }
.h3cet-comp-title { font-size: 12px; font-weight: 600; color: var(--h3c-text); padding: 0 4px; white-space: nowrap; }
.h3cet-comp-color-dot { width: 8px; height: 8px; border-radius: 999px; background: var(--h3c-clip-color); flex-shrink: 0; margin-left: 2px; border: 1px solid rgba(255,255,255,0.35); forced-color-adjust: none; }
.h3cet-root .h3cet-comp-tool { display: inline-flex; align-items: center; justify-content: center; gap: 4px; min-width: 26px; height: 26px; padding: 0 6px; border: 0; border-radius: 7px; background: transparent; color: var(--h3b-muted); font-family: inherit; font-weight: 500; font-size: 11.5px; line-height: 1; cursor: pointer; white-space: nowrap; }
.h3cet-root .h3cet-comp-tool:hover:not(:disabled) { background: var(--h3b-bg); color: var(--h3c-text-on-accent); }
.h3cet-root .h3cet-comp-tool:disabled { opacity: 0.36; cursor: default; }
.h3cet-root .h3cet-comp-tool svg { width: 14px; height: 14px; flex-shrink: 0; }
.h3cet-comp-takes { display: inline-flex; align-items: center; gap: 1px; margin-left: 4px; padding: 0 4px; border-left: 1px solid var(--h3c-border); border-right: 1px solid var(--h3c-border); }
.h3cet-root .h3cet-comp-takes .h3cet-comp-tool { padding: 0 5px; font-variant-numeric: tabular-nums; color: var(--h3c-text); }
.h3cet-comp-head-right { margin-left: auto; display: inline-flex; align-items: center; gap: 6px; }
.h3cet-root .h3cet-link { display: inline-flex; align-items: center; min-height: var(--h3c-target-min, 24px); box-sizing: border-box; padding: 2px 4px; background: none; border: 0; color: var(--h3c-accent-muted); font-family: inherit; font-weight: 500; font-size: 12px; line-height: 1.2; text-decoration: underline; text-underline-offset: 2px; cursor: pointer; white-space: nowrap; }
.h3cet-root .h3cet-link:hover:not(:disabled) { color: var(--h3c-accent-text); }
.h3cet-root .h3cet-link:disabled { opacity: 0.45; cursor: default; }
.h3cet-root .h3cet-link[aria-pressed="true"] { color: var(--h3c-text-strong); }
.h3cet-comp-body { flex: 1 1 auto; min-height: 0; overflow-y: auto; padding: 10px 12px 11px; display: flex; flex-direction: column; gap: 9px; scrollbar-color: var(--h3c-composer-border) transparent; scrollbar-width: thin; }
.h3cet-comp-refs { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.h3cet-root .h3cet-p-ref { display: inline-flex; align-items: center; justify-content: center; gap: 6px; min-width: 40px; height: 40px; padding: 0; border-radius: 8px; border: 1px solid transparent; background: var(--h3b-bg); color: var(--h3b-muted); font-family: inherit; font-weight: 500; font-size: 12px; line-height: 1; overflow: hidden; cursor: pointer; flex-shrink: 0; transition: border-color 120ms ease, color 120ms ease; }
.h3cet-root .h3cet-p-ref:hover:not(:disabled) { border-color: var(--h3b-hover-line); color: var(--h3c-text); }
.h3cet-root .h3cet-p-ref.is-disabled { opacity: 0.38; border-style: dashed; border-color: var(--h3c-border-control); }
.h3cet-root .h3cet-p-ref img { width: 40px; height: 40px; object-fit: cover; display: block; }
.h3cet-root .h3cet-p-ref svg { width: 16px; height: 16px; flex-shrink: 0; }
.h3cet-root .h3cet-p-ref.is-named { max-width: 170px; padding: 0 10px; }
.h3cet-root .h3cet-p-ref.is-named span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3cet-root .h3cet-p-ref.is-sound { background: var(--h3c-accent-surface); color: var(--h3c-accent-muted); }
.h3cet-root .h3cet-p-ref-add { width: 40px; height: 40px; padding: 0; border-radius: 8px; border: 1px dashed var(--h3b-hover-line); background: transparent; color: var(--h3c-text-subtle); cursor: pointer; display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; transition: border-color 120ms ease, background-color 120ms ease, color 120ms ease; }
.h3cet-root .h3cet-p-ref-add:hover:not(:disabled) { border-color: var(--h3c-status-ok); color: var(--h3c-success-text); background: var(--h3c-success-surface); }
.h3cet-root .h3cet-p-ref-add:disabled { opacity: 0.4; cursor: default; }
.h3cet-root .h3cet-p-ref-add svg { width: 16px; height: 16px; }
.h3cet-comp-reveal { display: inline-flex; align-items: center; gap: 4px; flex-wrap: wrap; min-width: 0; }
.h3cet-pop-reveal { margin-top: 8px; padding-top: 8px; border-top: 1px solid var(--h3c-border); display: flex; flex-direction: column; gap: 6px; }
.h3cet-pop-reveal-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 5px; }
.h3cet-root .h3cet-reveal-btn { display: inline-flex; align-items: center; justify-content: center; min-width: 0; min-height: var(--h3c-target-min, 24px); padding: 3px 8px; border-radius: var(--h3c-control-radius); border: 1px dashed var(--h3b-line); background: var(--h3c-surface-elevated); color: var(--h3b-muted); font-family: inherit; font-size: 11px; font-weight: 500; line-height: 1.25; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; cursor: pointer; transition: border-color 120ms ease, background-color 120ms ease, color 120ms ease; }
.h3cet-root .h3cet-reveal-btn:hover:not(:disabled) { border-style: solid; border-color: var(--h3c-state-active-border); background: var(--h3c-accent-surface); color: var(--h3c-accent-text); }
.h3cet-decide { display: flex; flex-direction: column; gap: 7px; padding: 10px 12px; background: var(--h3b-bg); border: 1px solid var(--h3b-hover-line); border-radius: 8px; }
.h3cet-decide strong { font-size: 12.5px; color: var(--h3c-text-strong); }
.h3cet-decide > span { color: var(--h3b-muted); font-size: 12px; line-height: 1.4; }
.h3cet-decide > span.is-bad { color: var(--h3c-danger-text); }
.h3cet-comp-shotbar { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; }
.h3cet-root .h3cet-shot-tag { display: inline-flex; align-items: center; min-height: var(--h3c-target-min, 24px); box-sizing: border-box; font-family: inherit; font-size: 11px; line-height: 1.2; font-weight: 500; color: var(--h3b-muted); background: var(--h3c-surface-elevated); border: 1px solid var(--h3b-line); border-radius: var(--h3c-control-radius); padding: 3px 8px; cursor: pointer; }
.h3cet-root .h3cet-shot-tag:hover:not(.is-active) { border-color: var(--h3b-hover-line); color: var(--h3c-text); }
.h3cet-root .h3cet-shot-tag.is-active { background: var(--h3b-pressed); border-color: var(--h3b-accent-hover-line); color: var(--h3c-text-strong); font-weight: 600; }
.h3cet-words { display: flex; flex-direction: column; gap: 6px; }
.h3cet-composer .h3cm-wrap { width: 100%; }
.h3cet-comp-aids { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.h3cet-comp-aids .h3pf-presets-bar { margin: 0; gap: 6px; }
.h3cet-comp-aids .h3pf-presets-trigger { flex: 0 1 220px; padding: 4px 9px; font-size: 11.5px; }
.h3cet-comp-aids .h3pf-presets-save-btn { padding: 4px 9px; font-size: 11.5px; }
.h3cet-trigger-notice { display: flex; align-items: center; gap: 7px; padding: 5px 9px; border-radius: 7px; border: 1px solid var(--h3b-line); border-left: 2px solid var(--h3c-status-ok); background: var(--h3c-surface-elevated); font-size: 11px; line-height: 1.4; color: var(--h3b-muted); min-width: 0; }
.h3cet-trigger-notice[hidden] { display: none !important; }
.h3cet-trigger-badge { display: inline-flex; align-items: center; padding: 1px 6px; border-radius: 999px; background: var(--h3c-success-surface); color: var(--h3c-success-text); font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 10px; font-weight: 600; flex-shrink: 0; }
.h3cet-trigger-text { min-width: 0; overflow-wrap: anywhere; }
.h3cet-trigger-text strong { color: var(--h3c-text-strong); font-weight: 600; }
.h3cet-trigger-text code { padding: 0 4px; border-radius: 4px; background: var(--h3c-success-surface); color: var(--h3c-success-text); font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 10.5px; }
.h3cet-root .h3cet-pop-item.is-primary-action { color: var(--h3c-accent-muted); font-weight: 600; }
.h3cet-root .h3cet-pop-item.is-primary-action:hover:not(:disabled) { background: var(--h3c-accent-surface); color: var(--h3c-accent-text); }
.h3cet-root .h3cet-words .h3cet-prompt-ta { display: block; width: 100%; min-height: 64px; max-height: 200px; padding: 2px 0; background: transparent; border: 0; border-radius: 0; resize: none; font-family: inherit; font-weight: 400; font-size: 14px; line-height: 1.5; color: var(--h3c-text); caret-color: var(--h3c-focus-color); field-sizing: content; box-sizing: border-box; user-select: text; }
.h3cet-root .h3cet-words .h3cet-prompt-ta:focus { border: 0; }
.h3cet-root .h3cet-words .h3cet-prompt-ta::placeholder { color: var(--h3c-placeholder); }
.h3cet-root .h3cet-words .h3cet-prompt-ta:disabled { opacity: 0.55; cursor: default; }
.h3cet-root .h3cet-sec-ta { width: 100%; min-height: 68px; max-height: 200px; resize: vertical; field-sizing: content; background: var(--h3c-bg); border: 1px solid var(--h3b-line); border-radius: var(--h3c-control-radius); padding: 7px 9px; font-family: inherit; font-weight: 400; font-size: 13px; line-height: 1.45; color: var(--h3c-text); caret-color: var(--h3c-focus-color); box-sizing: border-box; user-select: text; }
.h3cet-root .h3cet-sec-ta:hover:not(:disabled) { border-color: var(--h3b-hover-line); }
.h3cet-root .h3cet-sec-ta:focus { border-color: var(--h3b-accent-hover-line); }
.h3cet-root .h3cet-sec-ta:disabled { opacity: 0.55; cursor: default; }
.h3cet-p-raw-bar { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 6px 9px; border-radius: 7px; background: var(--h3c-warning-surface); border: 1px solid var(--h3c-warning-border); font-size: 11.5px; color: var(--h3c-warning-text); }
/* Grouped Sections Header: Section [Summary v] · N of 6 written + inline Advanced switch */
.h3cet-sec-panel { display: flex; flex-direction: column; gap: 9px; }
.h3cet-sec-bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.h3cet-root .h3cet-sec-pick { display: inline-flex; align-items: center; gap: 7px; min-height: 30px; padding: 0 10px; border-radius: 7px; background: var(--h3b-bg); border: 1px solid var(--h3b-line); color: var(--h3c-text); font-family: inherit; font-weight: 600; font-size: 12px; line-height: 1; cursor: pointer; }
.h3cet-root .h3cet-sec-pick:hover { background: var(--h3b-hover); border-color: var(--h3b-hover-line); }
.h3cet-root .h3cet-sec-pick.is-open { border-color: var(--h3b-accent-hover-line); }
.h3cet-sec-word { color: var(--h3b-muted); font-weight: 400; }
.h3cet-root .h3cet-sec-pick svg { width: 13px; height: 13px; color: var(--h3b-muted); }
.h3cet-sec-count { font-size: 12px; color: var(--h3c-text-subtle); white-space: nowrap; font-variant-numeric: tabular-nums; }
.h3cet-root .h3cet-sec-adv { margin-left: auto; display: inline-flex; align-items: center; gap: 6px; padding: 3px 6px; border: 0; border-radius: var(--h3c-control-radius); background: transparent; color: var(--h3b-muted); font-family: inherit; font-size: 12px; line-height: 1; cursor: pointer; }
.h3cet-root .h3cet-sec-adv:hover { background: var(--h3b-bg); color: var(--h3c-text); }
.h3cet-sec-adv-track { width: 28px; height: 16px; border-radius: 999px; background: var(--h3b-hover); border: 1px solid var(--h3c-composer-border); position: relative; transition: background-color 120ms ease, border-color 120ms ease; flex-shrink: 0; }
.h3cet-sec-adv-track::after { content: ""; position: absolute; top: 1.5px; left: 2px; width: 11px; height: 11px; border-radius: 50%; background: var(--h3b-muted); transition: transform 120ms ease, background-color 120ms ease; }
.h3cet-sec-adv[aria-checked="true"] .h3cet-sec-adv-track { background: var(--h3b-pressed); border-color: var(--h3b-accent-hover-line); }
.h3cet-sec-adv[aria-checked="true"] .h3cet-sec-adv-track::after { transform: translateX(11px); background: var(--h3c-accent-text); }
.h3cet-menu-head { padding: 2px 8px 1px; font-size: 10px; font-weight: 600; color: var(--h3c-text-subtle); letter-spacing: 0.02em; }
.h3cet-menu-head:not(:first-child) { margin-top: 2px; padding-top: 3px; border-top: 1px solid var(--h3c-border); }
.h3cet-root .h3cet-menu-row { display: flex; align-items: center; gap: 7px; width: 100%; padding: 3px 8px; border: 0; border-radius: var(--h3c-control-radius); background: transparent; color: var(--h3c-text); font-family: inherit; font-size: 11.5px; line-height: 1.2; font-weight: 600; text-align: left; cursor: pointer; }
.h3cet-root .h3cet-ctx-more-menu .h3cet-menu-row { min-height: var(--h3c-target-min, 24px); box-sizing: border-box; }
.h3cet-root .h3cet-menu-row:hover:not(:disabled) { background: var(--h3b-hover); color: var(--h3c-text-on-accent); }
.h3cet-root .h3cet-menu-row:disabled { opacity: 0.45; cursor: default; }
.h3cet-root .h3cet-menu-row.is-empty { color: var(--h3c-text-subtle); font-weight: 400; }
.h3cet-root .h3cet-menu-row.is-active { background: var(--h3b-pressed); color: var(--h3c-accent-text); }
.h3cet-root .h3cet-menu-row.is-danger { color: var(--h3c-danger-text); }
.h3cet-root .h3cet-menu-row.is-danger:hover:not(:disabled) { background: var(--h3c-danger-surface); color: var(--h3c-danger-toast-text); }
.h3cet-ctx-more-sep { height: 1px; background: var(--h3c-border); margin: 3px 4px; }
.h3cet-menu-check { width: 13px; text-align: center; font-size: 11px; color: var(--h3c-accent-muted); flex-shrink: 0; }
.h3cet-sec-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--h3c-status-ok); display: inline-block; flex-shrink: 0; }
.h3cet-menu-note { margin-left: auto; font-size: 10.5px; font-weight: 400; color: var(--h3c-text-subtle); }
/* Bottom inline borderless chip row + hairline-divided action bar */
.h3cet-comp-controls { display: flex; flex-direction: column; gap: 8px; padding-top: 2px; }
.h3cet-chips-row { display: flex; align-items: center; gap: var(--h3c-target-gap, 4px) 6px; flex-wrap: wrap; padding-top: 0; }
.h3cet-root .h3cet-chip { display: inline-flex; align-items: center; gap: 3px; min-height: max(28px, var(--h3c-target-min, 24px)); box-sizing: border-box; padding: 0 5px; background: transparent; border: 1px solid transparent; border-radius: 8px; color: var(--h3c-text); font-family: inherit; font-weight: 500; font-size: 11px; line-height: 1; white-space: nowrap; cursor: pointer; flex-shrink: 0; transition: background-color 120ms ease; }
.h3cet-root .h3cet-chip-cam { flex: 0 1 auto; min-width: 72px; max-width: 200px; overflow: hidden; }
.h3cet-root .h3cet-chip-mem { flex: 0 1 auto; min-width: 72px; max-width: 240px; overflow: hidden; }
.h3cet-root .h3cet-chip:hover:not(:disabled), .h3cet-root .h3cet-chip:focus-within { background: var(--h3b-bg); }
.h3cet-root .h3cet-chip:disabled { opacity: 0.45; cursor: default; }
.h3cet-root .h3cet-chip.is-open { background: var(--h3b-bg); border-color: var(--h3b-hover-line); }
.h3cet-chip-k { color: var(--h3c-text-subtle); font-weight: 400; flex-shrink: 0; }
.h3cet-chip-v { color: var(--h3c-text); font-weight: 600; max-width: 168px; overflow: hidden; text-overflow: ellipsis; }
.h3cet-root .h3cet-chip svg { width: 10px; height: 10px; color: var(--h3c-text-subtle); flex-shrink: 0; transition: transform 140ms ease; }
.h3cet-root .h3cet-chip select, .h3cet-root .h3cet-chip input { height: 26px; min-height: 26px; box-sizing: border-box; padding: 0; background: transparent; border: 0; color: var(--h3c-text); font-family: inherit; font-size: 11px; font-weight: 600; line-height: 1; cursor: pointer; }
.h3cet-root .h3cet-chip select { field-sizing: content; max-width: 155px; }
.h3cet-root .h3cet-chip select:disabled, .h3cet-root .h3cet-chip input:disabled { opacity: 0.5; cursor: default; }
.h3cet-root .h3cet-chip select option { background: var(--h3b-bg); color: var(--h3c-text); font-weight: 400; }
.h3cet-root .h3cet-chip-length { padding-left: 4px; }
.h3cet-root .h3cet-chip-length input { width: auto; min-width: 24px; max-width: 44px; field-sizing: content; text-align: right; cursor: text; appearance: textfield; -moz-appearance: textfield; font-variant-numeric: tabular-nums; }
.h3cet-root .h3cet-chip-length input::-webkit-inner-spin-button, .h3cet-root .h3cet-chip-length input::-webkit-outer-spin-button { appearance: none; margin: 0; }
.h3cet-root .h3cet-chip-speed { min-width: var(--h3c-target-min, 24px); min-height: max(28px, var(--h3c-target-min, 24px)); padding: 0 6px; box-sizing: border-box; font-variant-numeric: tabular-nums; }
.h3cet-root .h3cet-chip-speed.is-retimed { border-radius: 999px; min-height: max(28px, var(--h3c-target-min, 24px)); padding: 0 7px; background: var(--h3c-retime-surface); border-color: var(--h3c-retime-border); color: var(--h3c-retime-text); font-weight: 600; }
.h3cet-root .h3cet-chip-speed.is-retimed:hover:not(:disabled), .h3cet-root .h3cet-chip-speed.is-retimed.is-open { background: var(--h3c-retime-surface-hover); border-color: var(--h3c-retime-border-hover); color: var(--h3c-retime-text-strong); }
.h3cet-root .h3cet-chip-speed.is-retimed svg { color: var(--h3c-retime-text); }
.h3cet-root .h3cet-chip-extend { min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); padding: 0 6px; box-sizing: border-box; border-color: var(--h3c-success-border); color: var(--h3c-success-text); font-weight: 600; font-variant-numeric: tabular-nums; }
.h3cet-root .h3cet-chip-extend:hover:not(:disabled), .h3cet-root .h3cet-chip-extend.is-open { background: var(--h3c-success-surface); border-color: var(--h3c-status-ok); color: var(--h3c-text-strong); }
.h3cet-extend-menu { width: min(360px, calc(100vw - 24px)); display: flex; flex-direction: column; gap: 10px; }
.h3cet-extend-seg { display: grid; grid-template-columns: 1fr 1fr; gap: 4px; }
.h3cet-extend-seg-btn { min-height: var(--h3c-target-min, 28px); padding: 4px 10px; border-radius: 6px; border: 1px solid var(--h3c-border-control); background: var(--h3c-surface-elevated); color: var(--h3c-text); font: 600 12px/1.2 system-ui, sans-serif; cursor: pointer; }
.h3cet-extend-seg-btn.is-active { background: var(--h3c-success-surface); border-color: var(--h3c-status-ok); color: var(--h3c-success-text); }
.h3cet-extend-seg-btn:disabled { opacity: 0.45; cursor: default; }
.h3cet-extend-note { font-size: 11.5px; line-height: 1.4; color: var(--h3c-text-muted); padding: 6px 8px; border-radius: 6px; background: var(--h3c-surface-low); border: 1px solid var(--h3c-border-subtle); }
.h3cet-extend-presets { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.h3cet-extend-preset { min-height: var(--h3c-target-min, 26px); padding: 3px 8px; border-radius: 6px; border: 1px solid var(--h3c-border-control); background: var(--h3c-surface-elevated); color: var(--h3c-text); font: 500 11.5px/1.2 system-ui, sans-serif; font-variant-numeric: tabular-nums; cursor: pointer; }
.h3cet-extend-preset.is-active { background: var(--h3c-success-surface); border-color: var(--h3c-status-ok); color: var(--h3c-success-text); }
.h3cet-extend-preset:disabled { opacity: 0.45; cursor: default; }
.h3cet-extend-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 12px; color: var(--h3c-text); }
.h3cet-extend-row input[type="number"], .h3cet-extend-row select { min-height: 28px; padding: 3px 7px; border-radius: 6px; border: 1px solid var(--h3c-border-control); background: var(--h3c-surface-low); color: var(--h3c-text); font: 500 12px/1.2 system-ui, sans-serif; }
.h3cet-extend-prompt { width: 100%; min-height: 50px; padding: 6px 8px; border-radius: 6px; border: 1px solid var(--h3c-border-control); background: var(--h3c-surface-low); color: var(--h3c-text); font: 12px/1.35 system-ui, sans-serif; resize: vertical; box-sizing: border-box; }
.h3cet-extend-summary { font-size: 11.5px; color: var(--h3c-success-text); font-variant-numeric: tabular-nums; }
.h3cet-extend-error { font-size: 11.5px; color: var(--h3c-danger-text); padding: 5px 8px; border-radius: 6px; border: 1px solid var(--h3c-danger-surface-border); background: var(--h3c-danger-surface); }
.h3cet-extend-foot { display: flex; align-items: center; justify-content: flex-end; gap: 6px; padding-top: 4px; border-top: 1px solid var(--h3c-border-subtle); }
.h3cet-chip-mem.mem-scene .h3cet-chip-k, .h3cet-chip-mem.mem-scene_tail .h3cet-chip-k { color: var(--h3c-memory-scene); }
.h3cet-chip-mem.mem-cast .h3cet-chip-k { color: var(--h3c-memory-cast); }
.h3cet-chip-mem.mem-selected .h3cet-chip-k { color: var(--h3c-memory-pin); }
.h3cet-comp-actions { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding-top: 8px; border-top: 1px solid var(--h3c-border); }
.h3cet-more { flex-shrink: 0; }
.h3cet-root .h3cet-more[aria-expanded="true"] { background: var(--h3b-bg); color: var(--h3c-text-on-accent); }
.h3cet-root .h3cet-more[aria-expanded="true"] svg { transform: rotate(180deg); color: var(--h3c-text); }
.h3cet-grow { flex: 1 1 2px; min-width: 2px; }
.h3cet-root .h3cet-p-go { margin-left: auto; flex-shrink: 0; display: inline-flex; align-items: center; justify-content: center; gap: 5px; min-height: 30px; padding: 0 11px; border-radius: 17px; border: 1px solid var(--h3c-text-strong); background: var(--h3c-text-strong); color: var(--h3c-bg); font-family: inherit; font-weight: 600; font-size: 11.5px; line-height: 1; cursor: pointer; white-space: nowrap; transition: background-color 120ms ease, border-color 120ms ease; }
.h3cet-root .h3cet-p-go:hover:not(:disabled) { background: var(--h3c-text-on-accent); border-color: var(--h3c-text-on-accent); }
.h3cet-root .h3cet-p-go:disabled { opacity: 0.45; cursor: default; }
/* Inline Pinned Moments & Progressive More Drawer (below hairline divider) */
.h3cet-moments { display: flex; flex-direction: column; gap: 8px; padding: 10px 11px; background: var(--h3c-bg); border: 1px solid var(--h3b-line); border-radius: 9px; }
.h3cet-more-box { display: flex; flex-direction: column; gap: 12px; padding-top: 12px; border-top: 1px solid var(--h3b-line); }
.h3cet-more-box .h3cet-color-menu-block { padding: 0; gap: 6px; }
.h3cet-more-box .h3cet-color-menu-label { font-size: 11px; font-weight: 600; letter-spacing: 0.01em; text-transform: none; color: var(--h3c-text-muted); }
.h3cet-more-box .h3cet-color-menu-row { gap: 6px; }
.h3cet-pair { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.h3cet-pair.is-single { grid-template-columns: 1fr; }
.h3cet-field { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.h3cet-field-lbl { font-size: 11.5px; font-weight: 500; color: var(--h3b-muted); }
.h3cet-help { margin: 0; font-size: 11.5px; line-height: 1.4; color: var(--h3c-text-subtle); }
.h3cet-help.is-bad { color: var(--h3c-danger-text); }
.h3cet-plugs { display: flex; flex-direction: column; gap: 4px; margin: 0; padding: 0; list-style: none; }
.h3cet-plugs li { display: flex; align-items: center; gap: 8px; min-height: 30px; padding: 3px 6px 3px 9px; background: var(--h3c-bg); border: 1px solid var(--h3b-line); border-radius: var(--h3c-control-radius); }
.h3cet-plug-name { flex: 1 1 0; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12px; color: var(--h3c-text); }
.h3cet-plug-role { color: var(--h3c-text-subtle); font-size: 11px; white-space: nowrap; flex-shrink: 0; }
.h3cet-fix { border: 1px solid var(--h3b-line); border-radius: 8px; background: var(--h3c-bg); }
.h3cet-fix > summary { padding: 8px 10px; cursor: pointer; color: var(--h3c-text); font-size: 12px; font-weight: 500; list-style-position: inside; }
.h3cet-fix[open] > summary { border-bottom: 1px solid var(--h3b-line); }
.h3cet-fix-body { display: flex; flex-direction: column; gap: 6px; padding: 8px; }
.h3cet-root .h3cet-fix-btn { display: flex; flex-direction: column; gap: 2px; padding: 8px 10px; background: var(--h3c-composer-surface); border: 1px solid var(--h3b-line); border-radius: var(--h3c-control-radius); text-align: left; cursor: pointer; font-family: inherit; font-size: 12px; color: var(--h3c-text); }
.h3cet-root .h3cet-fix-btn:hover:not(:disabled) { border-color: var(--h3b-hover-line); background: var(--h3c-surface-elevated); }
.h3cet-root .h3cet-fix-btn:disabled { opacity: 0.48; cursor: default; }
.h3cet-root .h3cet-fix-btn strong { font-size: 12px; font-weight: 600; color: var(--h3c-text-strong); }
.h3cet-root .h3cet-fix-btn span { font-size: 11.5px; color: var(--h3b-muted); line-height: 1.35; }
.h3cet-settings-card { background: var(--h3c-bg); border: 1px solid var(--h3b-line); border-radius: 8px; padding: 8px 9px; display: flex; flex-direction: column; gap: 6px; }
.h3cet-settings-title { font-size: 11.5px; font-weight: 600; color: var(--h3c-text); }
.h3cet-pop-field { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.h3cet-pop-lbl { font-size: 10.5px; font-weight: 500; color: var(--h3c-text-muted); }
.h3cet-root .h3cet-pop-input, .h3cet-root .h3cet-pop-select { width: 100%; background: var(--h3c-bg); border: 1px solid var(--h3b-line); border-radius: var(--h3c-control-radius); padding: 5px 8px; font-family: inherit; font-weight: 400; font-size: 12px; line-height: 1.25; min-height: 28px; color: var(--h3c-text); box-sizing: border-box; user-select: text; }
.h3cet-root .h3cet-pop-input:hover:not(:disabled), .h3cet-root .h3cet-pop-select:hover:not(:disabled) { border-color: var(--h3b-hover-line); }
.h3cet-root .h3cet-pop-input:focus, .h3cet-root .h3cet-pop-select:focus { border-color: var(--h3b-accent-hover-line); }
.h3cet-pop-row { display: flex; align-items: center; gap: 6px; }
.h3cet-pop-check { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--h3c-text); cursor: pointer; }
.h3cet-pin-row { display: flex; align-items: center; gap: 6px; padding: 4px 7px; border-radius: var(--h3c-control-radius); background: var(--h3c-success-surface); border: 1px solid var(--h3c-success-border); font-size: 11.5px; color: var(--h3c-success-text); }
.h3cet-popover { position: absolute; z-index: 55; min-width: 230px; max-width: 310px; max-height: calc(100% - 16px); overflow-y: auto; box-sizing: border-box; background: var(--h3c-popover-surface); border: 1px solid var(--h3c-popover-border); border-radius: 10px; padding: 8px; box-shadow: var(--h3c-shadow-popover); display: flex; flex-direction: column; gap: 6px; }
.h3cet-popover.h3cet-sec-menu { min-width: 216px; padding: 4px; gap: 1px; }
.h3cet-popover.h3cet-ctx-more-menu { min-width: 184px; }
.h3cet-popover.h3cet-mem-menu { min-width: 310px; max-width: min(360px, calc(100% - 16px)); }
.h3cet-popover.h3cet-speed-menu { min-width: min(320px, calc(100% - 16px)); max-width: min(448px, calc(100% - 16px)); padding: 10px 11px; gap: 8px; }
.h3cet-speed-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; flex-wrap: wrap; }
.h3cet-speed-presets { display: flex; align-items: center; gap: var(--h3c-target-gap, 4px); flex-wrap: wrap; }
.h3cet-root .h3cet-speed-preset { display: inline-flex; align-items: center; justify-content: center; box-sizing: border-box; min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); padding: 0 6px; border-radius: 5px; border: 1px solid var(--h3c-border-control); background: var(--h3c-surface-elevated); color: var(--h3c-text); font-family: inherit; font-size: 10.5px; font-weight: 500; line-height: 1; cursor: pointer; font-variant-numeric: tabular-nums; transition: background-color 120ms ease, border-color 120ms ease; }
.h3cet-root .h3cet-speed-preset:hover:not(:disabled) { background: var(--h3b-hover); border-color: var(--h3c-text-subtle); color: var(--h3c-text-strong); }
.h3cet-root .h3cet-speed-preset.is-active { background: var(--h3c-retime-surface-hover); border-color: var(--h3c-retime-border); color: var(--h3c-retime-text-strong); font-weight: 600; }
.h3cet-root .h3cet-speed-preset:disabled { opacity: 0.45; cursor: default; }
.h3cet-speed-input-wrap { display: inline-flex; align-items: center; gap: 2px; min-height: var(--h3c-target-min, 24px); box-sizing: border-box; background: var(--h3c-surface-recessed); border: 1px solid var(--h3c-border-control); border-radius: 5px; padding: 0 6px; flex-shrink: 0; }
.h3cet-speed-input-wrap:focus-within { border-color: var(--h3c-retime-border); outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset); }
.h3cet-root .h3cet-speed-input { width: 36px; min-height: var(--h3c-target-min, 24px); padding: 0; border: 0; background: transparent; color: var(--h3c-text-strong); font-family: inherit; font-size: 11px; font-weight: 600; text-align: right; font-variant-numeric: tabular-nums; appearance: textfield; -moz-appearance: textfield; }
.h3cet-root .h3cet-speed-input:focus, .h3cet-root .h3cet-speed-input:focus-visible { outline: none; }
.h3cet-root .h3cet-speed-input::-webkit-inner-spin-button, .h3cet-root .h3cet-speed-input::-webkit-outer-spin-button { appearance: none; margin: 0; }
.h3cet-speed-suffix { font-size: 11px; color: var(--h3c-text-muted); user-select: none; }
.h3cet-speed-checks { display: flex; align-items: center; gap: 16px; flex-wrap: wrap; }
.h3cet-speed-checks .h3cet-pop-check { font-size: 11.5px; min-height: var(--h3c-target-min, 24px); }
.h3cet-speed-checks .h3cet-pop-check.is-disabled { opacity: 0.5; cursor: default; }
.h3cet-speed-foot { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; padding-top: 7px; border-top: 1px solid var(--h3c-border); font-size: 10.5px; }
.h3cet-speed-readout { color: var(--h3c-text-muted); font-variant-numeric: tabular-nums; }
.h3cet-root .h3cet-speed-reset { display: inline-flex; align-items: center; justify-content: center; box-sizing: border-box; min-width: var(--h3c-target-min, 24px); min-height: var(--h3c-target-min, 24px); background: transparent; border: 0; padding: 0 6px; border-radius: 4px; color: var(--h3c-text-muted); font-family: inherit; font-size: 10.5px; font-weight: 500; cursor: pointer; }
.h3cet-root .h3cet-speed-reset:hover:not(:disabled) { color: var(--h3c-text-strong); text-decoration: underline; text-underline-offset: 2px; }
.h3cet-root .h3cet-speed-reset:disabled { opacity: 0.4; cursor: default; }
.h3cet-mem-menu .h3cet-pop-list { max-height: 360px; }
.h3cet-pop-title { font-size: 11.5px; font-weight: 600; color: var(--h3c-text-strong); padding: 0 2px; }
.h3cet-pop-opts { display: grid; grid-template-columns: 1fr 1fr; gap: 4px; }
.h3cet-root .h3cet-pop-opt { display: inline-flex; align-items: center; gap: 5px; padding: 5px 7px; border-radius: var(--h3c-control-radius); border: 1px solid var(--h3b-line); background: var(--h3c-bg); color: var(--h3c-text); font-family: inherit; font-weight: 500; font-size: 11px; line-height: 1.2; cursor: pointer; text-align: left; }
.h3cet-root .h3cet-pop-opt:hover:not(:disabled) { border-color: var(--h3b-hover-line); background: var(--h3c-surface-elevated); }
.h3cet-root .h3cet-pop-opt.is-active { border-color: var(--h3b-accent-hover-line); background: var(--h3b-pressed); color: var(--h3c-accent-text); }
.h3cet-root .h3cet-pop-opt:disabled { opacity: 0.45; cursor: default; }
.h3cet-pop-actions { display: flex; flex-wrap: wrap; gap: 5px; padding-top: 6px; border-top: 1px solid var(--h3c-border); }
.h3cet-pop-cut-section { display: flex; flex-direction: column; gap: 6px; padding-top: 6px; border-top: 1px solid var(--h3c-border); }
.h3cet-pop-cut-head { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.h3cet-pop-cut-pill { font-size: 10px; font-weight: 600; padding: 1px 6px; border-radius: 999px; border: 1px solid var(--h3b-accent-line); background: var(--h3c-accent-surface); color: var(--h3c-accent-text); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 150px; }
.h3cet-pop-cut-pill.bypassed { border-style: dashed; border-color: var(--h3c-border-control); background: var(--h3c-surface-elevated); color: var(--h3b-muted); }
.h3cet-pop-cut-pill.problem { border-color: var(--h3c-danger-surface-border); background: var(--h3c-danger-surface); color: var(--h3c-danger-text); }
.h3cet-pop-cut-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
.h3cet-pop-cut-problem { font-size: 11px; line-height: 1.3; color: var(--h3c-danger-text); background: var(--h3c-danger-surface); border: 1px solid var(--h3c-danger-surface-border); border-radius: var(--h3c-control-radius); padding: 5px 7px; }
.h3cet-pop-list { display: flex; flex-direction: column; gap: 3px; max-height: 220px; overflow-y: auto; }
.h3cet-root .h3cet-pop-item { display: flex; align-items: center; justify-content: space-between; gap: 6px; padding: 6px 8px; border-radius: var(--h3c-control-radius); border: 1px solid transparent; background: transparent; color: var(--h3c-text); font-family: inherit; font-weight: 500; font-size: 11.5px; line-height: 1.2; cursor: pointer; text-align: left; }
.h3cet-root .h3cet-pop-item:hover:not(:disabled) { background: var(--h3b-hover); color: var(--h3c-text-on-accent); }
.h3cet-root .h3cet-pop-item.is-active { background: var(--h3b-pressed); border-color: var(--h3b-pressed-line); color: var(--h3c-accent-text); }
.h3cet-root .h3cet-pop-item:disabled { opacity: 0.45; cursor: default; }
.h3cet-pop-chips { display: flex; flex-wrap: wrap; gap: 4px; }
.h3cet-pop-sub { font-size: 10px; font-weight: 600; color: var(--h3c-text-subtle); margin-top: 2px; }
.h3cet-empty-track { font-size: 11.5px; color: #7e889b; padding: 24px 12px; }
.h3cet-root :is(button, select, input, textarea):focus-visible { outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset); }
@media (max-width: 960px) { .h3cet-bar { flex-wrap: wrap; row-gap: 4px; overflow-x: visible; } .h3cet-ctx { flex-wrap: wrap; margin-left: 0; } }
@media (max-width: 720px) { .h3cet-pair { grid-template-columns: 1fr; } .h3cet-footer-hints { display: none; } .h3cet-chips-row { flex-wrap: wrap; } }
@media (prefers-reduced-motion: reduce) { .h3cet-root *, .h3cet-root *::before, .h3cet-root *::after { transition: none !important; animation: none !important; } }
`;

function ensureStyle() {
  ensureFocusStyle();
  ensureThemeStyle();
  if (typeof document === 'undefined' || document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function svgEl(tag, attrs = {}) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v != null) node.setAttribute(k, String(v));
  }
  return node;
}

// Rounded orthogonal path either curving UP (above cards) or DOWN (below cards).
function orthoMemoryPath(xFrom, yFrom, railY, xTo, yTo, r = 9) {
  const dirX = xTo < xFrom ? -1 : 1;
  const dirY = railY < yFrom ? -1 : 1; // -1 = up (above cards), +1 = down (below cards)
  const dx = Math.abs(xTo - xFrom);
  const dy1 = Math.abs(railY - yFrom);
  const dy2 = Math.abs(yTo - railY);
  const rad = Math.min(r, dx / 2 - 1, dy1 - 2, dy2 - 2);
  if (rad <= 1) {
    return `M ${xFrom.toFixed(1)} ${yFrom.toFixed(1)} L ${xFrom.toFixed(1)} ${railY.toFixed(1)} L ${xTo.toFixed(1)} ${railY.toFixed(1)} L ${xTo.toFixed(1)} ${yTo.toFixed(1)}`;
  }
  const approachY = railY - dirY * rad;
  const ex1 = xFrom + dirX * rad;
  const ex2 = xTo - dirX * rad;
  return [
    `M ${xFrom.toFixed(1)} ${yFrom.toFixed(1)}`,
    `L ${xFrom.toFixed(1)} ${approachY.toFixed(1)}`,
    `Q ${xFrom.toFixed(1)} ${railY.toFixed(1)} ${ex1.toFixed(1)} ${railY.toFixed(1)}`,
    `L ${ex2.toFixed(1)} ${railY.toFixed(1)}`,
    `Q ${xTo.toFixed(1)} ${railY.toFixed(1)} ${xTo.toFixed(1)} ${approachY.toFixed(1)}`,
    `L ${xTo.toFixed(1)} ${yTo.toFixed(1)}`,
  ].join(' ');
}

function makeLegendItem(label, viewBox, shapes) {
  const item = el('span', 'h3cet-legend-item');
  const svg = svgEl('svg', { class: 'h3cet-legend-svg', viewBox, 'aria-hidden': 'true' });
  for (const [tag, attrs] of shapes) svg.append(svgEl(tag, attrs));
  item.append(svg, el('span', null, label));
  return item;
}

function buildLegendBar() {
  const bar = el('div', 'h3cet-legend');
  bar.setAttribute('aria-label', 'Visual memory and join legend');
  const mem = el('div', 'h3cet-legend-cluster');
  mem.append(
    el('span', 'h3cet-legend-grp', 'Memory'),
    makeLegendItem('Scene', '0 0 18 10', [
      ['path', { d: 'M16 5H3M6 2.5L3 5l3 2.5', fill: 'none', stroke: '#56cc8a', 'stroke-width': 1.6, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }],
    ]),
    makeLegendItem('End of prev', '0 0 18 10', [
      ['path', { d: 'M16 5H4', fill: 'none', stroke: '#56cc8a', 'stroke-width': 1.6, 'stroke-dasharray': '2.5 2.5', 'stroke-linecap': 'round' }],
      ['path', { d: 'M6 2.5L3 5l3 2.5', fill: 'none', stroke: '#56cc8a', 'stroke-width': 1.5, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }],
    ]),
    makeLegendItem('Cast', '0 0 18 10', [
      ['path', { d: 'M16 5H3M6 2.5L3 5l3 2.5', fill: 'none', stroke: '#b48ef0', 'stroke-width': 1.6, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }],
    ]),
    makeLegendItem('Pinned moment', '0 0 18 10', [
      ['path', { d: 'M15 5H3M6 2.5L3 5l3 2.5', fill: 'none', stroke: '#8ee068', 'stroke-width': 1.6, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }],
      ['circle', { cx: 15, cy: 5, r: 2.2, fill: '#8ee068' }],
    ]),
  );
  const seam = el('div', 'h3cet-legend-cluster');
  seam.append(
    el('span', 'h3cet-legend-grp', 'Join'),
    makeLegendItem('Extend', '0 0 16 10', [
      ['line', { x1: 1, y1: 5, x2: 15, y2: 5, stroke: '#e0a83a', 'stroke-width': 2, 'stroke-linecap': 'round' }],
    ]),
    makeLegendItem('Cut', '0 0 16 10', [
      ['line', { x1: 1, y1: 5, x2: 15, y2: 5, stroke: '#c3cad4', 'stroke-width': 1.8, 'stroke-dasharray': '4 3' }],
    ]),
    makeLegendItem('New scene', '0 0 16 10', [
      ['line', { x1: 1, y1: 5, x2: 15, y2: 5, stroke: '#6fa3ef', 'stroke-width': 2, 'stroke-linecap': 'round' }],
    ]),
  );
  bar.append(mem, seam);
  return bar;
}

// Single-path high-res SVG waveform (1 DOM node instead of 140 <rect> elements!).
function buildAudioWaveSvg(peaks, sourceStart, duration, sourceDuration) {
  const svg = svgEl('svg', { class: 'h3cet-audio-wave', viewBox: '0 0 420 36', preserveAspectRatio: 'none', 'aria-hidden': 'true' });
  const bars = 140;
  const list = Array.isArray(peaks) || ArrayBuffer.isView(peaks) ? peaks : [];
  let maxPeak = 0.001;
  for (let i = 0; i < list.length; i += 1) {
    if (list[i] > maxPeak) maxPeak = list[i];
  }
  const srcDur = Number.isFinite(sourceDuration) && sourceDuration > 0 ? sourceDuration : Math.max(duration, 0.01);
  const segs = [];
  for (let i = 0; i < bars; i += 1) {
    let norm;
    if (list.length) {
      const t = sourceStart + ((i + 0.5) / bars) * duration;
      const idx = Math.max(0, Math.min(list.length - 1, Math.floor((t / srcDur) * list.length)));
      norm = (list[idx] ?? 0) / maxPeak;
    } else {
      norm = 0.25 + 0.16 * Math.abs(Math.sin(i * 0.45));
    }
    const h = Math.max(2, Math.round(28 * Math.min(1, Math.max(0.08, norm))));
    const x = ((i / bars) * 420 + 1.5).toFixed(1);
    const y0 = ((36 - h) / 2).toFixed(1);
    const y1 = ((36 + h) / 2).toFixed(1);
    segs.push(`M${x} ${y0}V${y1}`);
  }
  svg.append(svgEl('path', {
    d: segs.join(''),
    stroke: '#4fa7c4',
    'stroke-width': '1.2',
    'stroke-linecap': 'round',
    opacity: '0.68',
    fill: 'none',
  }));
  return svg;
}

function formatSwitchSummary(box) {
  const cuts = box?.switch?.cuts ?? [];
  const fade = box?.switch?.fade ?? 6;
  const fadeLabel = FADE_LABELS[fade] ?? `${fade}f fade`;
  if (!cuts.length) return `Switch · ${fadeLabel}`;
  if (cuts.length === 1) return `Switches at ${model.seconds(cuts[0].at)} s · ${fadeLabel}`;
  return `${cuts.length} switches · ${fadeLabel}`;
}

function renderOnScreenBars(box, videoId, totalFrames) {
  const rendered = Math.max(1, Number(totalFrames) || 1);
  const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
  const visible = Math.max(1, tOut - tIn);
  const bars = onScreenBars(box, rendered).filter((bar) => bar.id === videoId);
  const track = el('div', 'h3cet-onscreen-track');
  track.setAttribute('aria-hidden', 'true');
  for (const bar of bars) {
    const sIn = Math.max(tIn, bar.start);
    const sOut = Math.min(tOut, bar.end);
    if (sOut <= sIn) continue;
    const span = el('span', 'h3cet-onscreen-span');
    span.style.left = `${((sIn - tIn) / visible) * 100}%`;
    span.style.width = `${((sOut - sIn) / visible) * 100}%`;
    track.append(span);
  }
  return track;
}

export class ExpandedTimeline {
  constructor(editor) {
    ensureStyle();
    this.editor = editor;
    this.active = false;
    this.zoom = editor?.zoom ?? 1;
    this._activePopover = null;
    this._openJoinBoxId = null;
    this._connMode = 'selection';
    this._trimMode = false;
    this._calmDeselected = false;
    this._lastSelectedId = null;
    this._selectedBridgeBefore = null;
    this._previewTake = null;
    this._playheadFrame = editor?.playheadFrame ?? null;
    this._spans = null;
    this._layout = null;
    this._lastBuses = [];
    this._audioLoading = new Set();
    this._endScrub = null;
    this._endDrag = null;
    this._endComposerDrag = null;
    this._suppressNextDocClick = false;
    this._suppressNextEdgeClick = false;
    this._suppressClickTimer = null;
    this._promptField = 'action';
    this._activeShotIdx = 0;

    // Floating Composer state (Unified Floating Composer — opened on Prompt click!)
    this._composerTarget = null; // null | { kind: 'clip', boxId, layerId } | { kind: 'bridge', before }
    this._composerSections = false; // false = One box | true = Sections grouped dropdown
    this._composerSection = 'summary';
    this._composerAdvancedPins = new Map();
    this._dialogueMinRows = new Map();
    this._composerMore = false;
    this._composerFixOpen = false;
    this._composerEl = null;
    this._composerDraggedPos = null;
    this._composerMentionLayers = [];
    this._lastFocusedComposerTa = null;
    this._composerPresetsBar = null;
    this._composerTriggerNotice = null;

    // Inline card video playback state
    this.playbackRate = 1;
    this._playingBoxId = null;
    this._playingKey = null;
    this._playingLayerId = null;
    this._inlineVideoEl = null;
    this._bridgeScrub = null;

    // Live denoising preview state (set by Studio.refresh while rendering a clip or bridge)
    this._livePreview = null;
    this._liveCardOverlay = null;
    this._liveCardKey = null;
    this._liveHoverEl = null;
    this._liveHoverAnchor = null;
    this._liveHoverHideTimer = null;
    this._memConnectPop = null;
    this._endMemDrag = null;
    this._inRender = false;
    this._lastProjectBoxIds = null;

    // Keyed DOM stability caches & zero-churn pools (0 childList adds/removes on click selection & zoom!)
    this._videoStructKey = '';
    this._bridgeStructKey = '';
    this._promptStructKey = '';
    this._audioStructKey = '';
    this._editsStructKey = '';
    this._audioLayoutState = null;
    this._videoNodes = new Map();
    this._bridgeNodes = new Map();
    this._bridgesRowHeight = 0;
    this._promptNodes = new Map();
    this._seamJoinPills = new Map();
    this._vtrackBodies = [];
    this._ptrackRows = [];
    this._summaryCache = new WeakMap();
    this._tickPool = [];
    this._lastVpWidth = 0;
    this._lastVpHeight = 0;
    this._lastSpanCount = 0;
    this._lastCompactBar = false;
    this._compactOverflowWidth = 0;
    this._compactOverflowKey = '';
    this._ctxMoreMenuItems = null;
    this.onAutoZoomCheck = null;

    this.root = el('div', 'h3cet-root');
    this.root.hidden = true;
    this.root.setAttribute('aria-label', 'Expanded timeline');

    // Control bar: Visual memory mode + selected-clip actions
    this.controlBar = el('div', 'h3cet-bar');
    const connGroup = el('div', 'h3cet-group');
    connGroup.append(el('span', 'h3cet-lbl', 'Visual memory'));
    this.connSwitch = el('div', 'h3cet-seg');
    this.connSwitch.setAttribute('role', 'group');
    this.connSwitch.setAttribute('aria-label', 'Visual memory connections visibility');
    this._connButtons = {};
    for (const [mode, label] of [['selection', 'On selection'], ['all', 'All'], ['off', 'Off']]) {
      const btn = el('button', 'h3cet-seg-btn', label);
      btn.type = 'button';
      btn.dataset.conn = mode;
      btn.addEventListener('click', (event) => {
        event.stopPropagation();
        this.setConnMode(mode);
      });
      this._connButtons[mode] = btn;
      this.connSwitch.append(btn);
    }
    connGroup.append(this.connSwitch);

    const trimGroup = el('div', 'h3cet-group');
    this.trimModeBtn = el('button', 'h3cet-btn h3cet-trim-toggle', 'Trim');
    this.trimModeBtn.type = 'button';
    this.trimModeBtn.dataset.action = 'toggle-trim-mode';
    this.trimModeBtn.setAttribute('aria-pressed', 'false');
    this.trimModeBtn.addEventListener('click', (event) => {
      event.stopPropagation();
      this.toggleTrimMode();
    });
    trimGroup.append(this.trimModeBtn);
    this._syncTrimModeButton();

    this.ctxBar = el('div', 'h3cet-ctx');
    this._buildPersistentCtxBar();
    if (this.editor?.timelineIndex?.expandedBar) {
      this.controlBar.append(connGroup, trimGroup, this.editor.timelineIndex.expandedBar, this.ctxBar);
    } else {
      this.controlBar.append(connGroup, trimGroup, this.ctxBar);
    }

    this.legendBar = buildLegendBar();

    this.takeBanner = el('div', 'h3cet-take-banner');
    this.takeBanner.hidden = true;

    this.liveBanner = el('div', 'h3cet-live-banner');
    this.liveBanner.setAttribute('role', 'status');
    this.liveBanner.hidden = true;
    this.liveBanner.title = 'Click to pin floating live PiP · hover to enlarge';
    this._liveBannerMedia = el('div', 'h3cet-live-banner-media');
    this._liveBannerMsg = el('span', 'h3cet-live-banner-msg');
    this._liveBannerPip = el('button', 'h3cet-btn', 'Pin PiP');
    this._liveBannerPip.type = 'button';
    this._liveBannerPip.dataset.action = 'toggle-live-pip';
    this._liveBannerPip.title = 'Pin floating live preview across Studio screens';
    this._liveBannerPip.addEventListener('click', (event) => {
      event.stopPropagation();
      this._hideLiveHover(true);
      this._triggerLivePip('toggle');
    });
    this._liveBannerStop = el('button', 'h3cet-btn is-danger', 'Stop');
    this._liveBannerStop.type = 'button';
    this._liveBannerStop.dataset.action = 'stop-render';
    this._liveBannerStop.title = 'Stop the active render';
    this._liveBannerStop.addEventListener('click', (event) => {
      event.stopPropagation();
      this._triggerStopRender();
    });
    this.liveBanner.addEventListener('click', (event) => {
      if (event.target?.closest?.('[data-action="stop-render"], [data-action="toggle-live-pip"]')) return;
      event.stopPropagation();
      this._hideLiveHover(true);
      this._triggerLivePip('pin');
    });
    this.liveBanner.addEventListener('pointerenter', () => this._showLiveHoverPopover(this.liveBanner));
    this.liveBanner.addEventListener('mouseenter', () => this._showLiveHoverPopover(this.liveBanner));
    this.liveBanner.addEventListener('pointerleave', () => this._scheduleHideLiveHover());
    this.liveBanner.addEventListener('mouseleave', () => this._scheduleHideLiveHover());
    this.liveBanner.append(this._liveBannerMedia, this._liveBannerMsg, this._liveBannerPip, this._liveBannerStop);

    // Shared scrollable viewport (timeline surface sits compactly at top; clean empty workspace below!)
    this.viewportEl = el('div', 'h3cet-viewport');
    this.viewportEl.tabIndex = -1;
    this.viewportEl.setAttribute('tabindex', '-1');
    this.canvasEl = el('div', 'h3cet-canvas');
    this.playheadEl = el('div', 'h3cet-playhead');
    this.playheadEl.hidden = true;

    // 1. Time Ruler row (layered so ticks pool cleanly with 0 DOM adds/removes during zoom!)
    this.rulerRow = el('div', 'h3cet-ruler-row');
    const rulerRail = el('div', 'h3cet-rail');
    rulerRail.append(el('span', 'h3cet-rail-name', '24 fps'));
    this.rulerTrack = el('div', 'h3cet-ruler-track');
    this.rulerTrack.title = 'Click or drag to move the playhead';
    this.rulerTrack.addEventListener('pointerdown', (event) => this._scrubStart(event));
    this.rulerBgLayer = el('div');
    this.rulerMarkerLayer = el('div');
    this.rulerTickLayer = el('div');
    this.playheadCap = el('div', 'h3cet-playhead-cap');
    this.playheadCap.hidden = true;
    this.rulerTrack.append(this.rulerBgLayer, this.rulerTickLayer, this.rulerMarkerLayer, this.playheadCap);
    this.rulerRow.append(rulerRail, this.rulerTrack);

    // 2. Unified Collapsible Visual Memory Band directly above Video (Scene, End of prev, Cast, Pinned — 0px when idle!)
    this.topMemRow = el('div', 'h3cet-mem-row is-above');
    this.topMemRow.hidden = true;
    const topMemRail = el('div', 'h3cet-rail');
    topMemRail.append(el('span', 'h3cet-rail-name', 'Memory'));
    this.topMemTrack = el('div', 'h3cet-mem-track');
    this.topMemSvg = svgEl('svg', { class: 'h3cet-mem-svg' });
    this._topMemPool = this._initMemoryBandSvg(this.topMemSvg, 'above');
    this.topMemTrack.append(this.topMemSvg);
    this.topMemRow.append(topMemRail, this.topMemTrack);

    // 3. Video Lane (with Join pills on seams, hover edge-trim handles, and end-cap + Clip)
    this.videoRow = el('div', 'h3cet-video-row');
    const videoRail = el('div', 'h3cet-rail');
    this.videoRailSub = el('span', 'h3cet-rail-sub');
    videoRail.append(el('span', 'h3cet-rail-name', 'Video'), this.videoRailSub);
    this.videoTrack = el('div', 'h3cet-video-track');
    this.videoGrid = el('div', 'h3cet-video-grid');
    this.videoTrack.append(this.videoGrid);
    this._bindVideoDrop(this.videoTrack);
    this.videoRow.append(videoRail, this.videoTrack);

    // 3b. Dedicated Nested Bridges Sub-Lane directly beneath Video (auto-hidden when 0 bridges!)
    this.bridgesRow = el('div', 'h3cet-bridges-row');
    this.bridgesRow.hidden = true;
    const bridgesRail = el('div', 'h3cet-rail is-nested');
    this.bridgesRailSub = el('span', 'h3cet-rail-sub');
    bridgesRail.append(el('span', 'h3cet-rail-name', '↳ Bridges'), this.bridgesRailSub);
    this.bridgesTrack = el('div', 'h3cet-bridges-track');
    this.bridgesGrid = el('div', 'h3cet-bridges-grid');
    this.bridgesTrack.append(this.bridgesGrid);
    this.bridgesRow.append(bridgesRail, this.bridgesTrack);

    // 4. Collapsible Bottom Visual Memory Band (Cast / Pinned moment — 0px when no active bottom links!)
    this.botMemRow = el('div', 'h3cet-mem-row is-below');
    this.botMemRow.hidden = true;
    const botMemRail = el('div', 'h3cet-rail');
    botMemRail.append(el('span', 'h3cet-rail-name', 'Memory'));
    this.botMemTrack = el('div', 'h3cet-mem-track');
    this.botMemSvg = svgEl('svg', { class: 'h3cet-mem-svg' });
    this._botMemPool = this._initMemoryBandSvg(this.botMemSvg, 'below');
    this.botMemTrack.append(this.botMemSvg);
    this.botMemRow.append(botMemRail, this.botMemTrack);

    // 5. Opt-in Clip Edits strip (clip-edits-1 patches — 0px when selected clip has none!)
    this.editsRow = el('div', 'h3cet-edits-row');
    this.editsRow.hidden = true;
    const editsRail = el('div', 'h3cet-rail');
    editsRail.append(el('span', 'h3cet-rail-name', 'Edits'));
    this.editsTrack = el('div', 'h3cet-edits-track');
    this.editsRow.append(editsRail, this.editsTrack);

    // 6. Compact Prompt Lane (fixed compact height — clicking opens Floating Composer!)
    this.promptLaneSlot = el('div', 'h3cet-prompt-slot');
    this.promptRow = el('div', 'h3cet-prompt-row');
    const promptRail = el('div', 'h3cet-rail h3cet-prompt-rail');
    this.promptFieldSelect = el('select', 'h3cet-prompt-mode');
    this.promptFieldSelect.setAttribute('aria-label', 'Prompt lane field');
    this.promptFieldSelect.title = 'Prompt lane field preview';
    for (const [val, lbl] of [['action', 'Action'], ['beat', 'Beat'], ['summary', 'Summary'], ['dialogue', 'Dialogue']]) {
      const opt = el('option', null, lbl);
      opt.value = val;
      this.promptFieldSelect.append(opt);
    }
    this.promptFieldSelect.addEventListener('change', () => {
      this._promptField = this.promptFieldSelect.value;
      if (this.active) this._updatePromptCardTexts();
    });
    promptRail.append(el('span', 'h3cet-rail-name', 'Prompt'), this.promptFieldSelect);
    this.promptTrack = el('div', 'h3cet-prompt-track');
    this.promptGrid = el('div', 'h3cet-prompt-grid');
    this.promptTrack.append(this.promptGrid);
    this.promptRow.append(promptRail, this.promptTrack);
    this.promptLaneSlot.append(this.promptRow);

    // 7. Audio Lane
    this.audioRow = el('div', 'h3cet-audio-row');
    const audioRail = this.audioRail = el('div', 'h3cet-rail h3cet-audio-rail');
    this.audioRailTitle = el('span', 'h3cet-rail-name', 'Audio');
    this.audioRailSub = el('span', 'h3cet-rail-sub');
    audioRail.append(this.audioRailTitle, this.audioRailSub);
    this.audioTrack = el('div', 'h3cet-audio-track');
    this.audioRow.append(audioRail, this.audioTrack);

    // 8. Opt-in Timed Text / Captions Lane (0px when empty!)
    this.textRow = el('div', 'h3cet-text-row');
    this.textRow.hidden = true;
    const textRail = this.textRail = el('div', 'h3cet-rail h3cet-text-rail');
    textRail.append(el('span', 'h3cet-rail-name', 'Text'));
    this.textTrack = el('div', 'h3cet-text-track');
    this.textRow.append(textRail, this.textTrack);
    this._textLanes = [];

    // 9. Persistent Addable Empty Timeline Lanes (fills remaining vertical viewport — 0 childList mutations on click & zoom!)
    this.emptyLanesEl = this._buildEmptyLanes();

    this.canvasEl.append(
      this.playheadEl,
      this.rulerRow,
      this.topMemRow,
      this.videoRow,
      this.bridgesRow,
      this.botMemRow,
      this.editsRow,
      this.promptLaneSlot,
      this.audioRow,
      this.textRow,
      this.emptyLanesEl,
    );
    this.viewportEl.append(this.canvasEl);
    this.bodyRow = el('div', 'h3cet-body');
    this.indexDrawerHost = el('div', 'h3cet-index-host');
    this.indexDrawerHost.hidden = true;
    this.bulkDrawerHost = el('div', 'h3cet-bulk-host');
    this.bulkDrawerHost.hidden = true;
    this._bulkDrawerOpen = false;
    this.bodyRow.append(this.viewportEl, this.indexDrawerHost, this.bulkDrawerHost);

    // 10. Slim sticky bottom Add-lane footer bar (matching regular timeline's .h3ct-track-footer)
    this.footerBar = this._buildFooterBar();

    this.root.append(this.controlBar, this.legendBar, this.takeBanner, this.liveBanner, this.bodyRow, this.footerBar);

    // Clicking empty track space below lanes closes floating composer / popovers calmly.
    this.viewportEl.addEventListener('click', (event) => {
      const t = event.target;
      if (t === this.viewportEl
        || t?.classList?.contains?.('h3cet-empty-fill')
        || t?.classList?.contains?.('h3cet-empty-fill-body')
        || t?.classList?.contains?.('h3cet-empty-rail-fill')) {
        this.closePopover();
        this.closeComposer();
      }
    });

    this._onDocClick = (event) => {
      if (this._suppressNextDocClick) {
        this._suppressNextDocClick = false;
        return;
      }
      // Never dismiss Floating Composer when user interacts with modal overlays (Visual Camera Picker, dialogs, lightbox).
      const modalSelector = '.h3cam, dialog[open], .h3cr-lightbox, .h3cet-live-hover, .h3cmd-popover';
      if (
        this.editor?.promptForm?.cameraPicker?.isOpen?.()
        || this.editor?.bridges?.cameraPicker?.isOpen?.()
        || document.querySelector?.('.h3cam, dialog[open]')
        || document.body?.querySelector?.('.h3cam, dialog[open]')
        || event.target?.closest?.(modalSelector)
        || (typeof event.composedPath === 'function' && event.composedPath().some((n) => n?.matches?.(modalSelector)))
      ) return;
      if (this._memConnectPop?.element && !this._memConnectPop.element.contains(event.target)) {
        this._closeMemConnectPopover();
        return;
      }
      if (this._activePopover?.el && !this._activePopover.el.contains(event.target)) {
        this._closeSubPopover({ restoreFocus: false });
        return;
      }
      if (this._composerEl && !this._composerEl.contains(event.target)
        && !event.target?.closest?.('.h3cet-prompt-cell, .h3cet-bridge-card, .h3cet-bridge-spacer-box, [data-action="open-composer"]')) {
        this.closeComposer();
      }
    };
    document.addEventListener?.('click', this._onDocClick);

    this._onTakesListed = () => {
      if (!this.active) return;
      this._renderControlBar(this.editor.state, this._activeClipIndex(), this._activeBox());
      if (this._composerTarget?.kind === 'clip' && this._composerEl) {
        const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
        const focused = Boolean(
          activeEl && this._composerEl.contains(activeEl)
          && ['INPUT', 'TEXTAREA', 'SELECT'].includes(activeEl.tagName),
        );
        if (focused) this._syncComposerChrome();
        else this._renderComposer();
      }
    };
    this.editor?.takes?.root?.addEventListener?.('h3c-takes-listed', this._onTakesListed);

    this._onWinResize = () => {
      if (this.active) this.onViewportResize();
    };
    globalThis.window?.addEventListener?.('resize', this._onWinResize);

    if (typeof ResizeObserver === 'function') {
      this._ro = new ResizeObserver(() => {
        if (!this.active) return;
        const w = this.viewportEl.clientWidth || 0;
        const h = this.root.clientHeight || this.viewportEl.clientHeight || 0;
        const wChanged = w > 0 && Math.abs(w - this._lastVpWidth) >= 2;
        const hChanged = h > 0 && Math.abs(h - this._lastVpHeight) >= 2;
        if (wChanged || hChanged) {
          if (w > 0) this._lastVpWidth = w;
          if (h > 0) this._lastVpHeight = h;
          this.onViewportResize();
        }
      });
      this._ro.observe(this.viewportEl);
      this._ro.observe(this.root);
    } else {
      this._ro = null;
    }
  }

  _buildEmptyLanes() {
    const wrap = el('div', 'h3cet-empty-lanes');
    wrap.setAttribute('aria-label', 'Add timeline lanes');
    this._emptyLaneButtons = [];

    const specs = [
      { type: 'video', rail: 'V+', label: '+ Video lane', hint: 'or drop video files' },
      { type: 'audio', rail: 'A+', label: '+ Audio lane', hint: 'or drop audio file' },
      { type: 'text', rail: 'T+', label: '+ Text lane', hint: 'or drop SRT, WebVTT, or JSON' },
    ];
    for (const spec of specs) {
      const row = el('div', 'h3cet-empty-lane');
      row.dataset.addLane = spec.type;
      const rail = el('div', 'h3cet-rail h3cet-empty-rail');
      rail.append(icon(spec.type), el('span', null, spec.rail));
      const body = el('div', 'h3cet-empty-lane-body');
      const btn = el('button', 'h3cet-empty-lane-btn');
      btn.type = 'button';
      btn.dataset.addLaneBtn = spec.type;
      btn.setAttribute('aria-label', `Add ${spec.type} lane`);
      btn.append(icon(spec.type), el('span', null, spec.label));
      btn.addEventListener('click', (event) => {
        event.stopPropagation();
        this._addLane(spec.type);
      });
      const hint = el('span', 'h3cet-empty-lane-hint', spec.hint);
      const sticky = el('span', 'h3cet-empty-lane-sticky');
      sticky.append(btn, hint);
      body.append(sticky);
      row.append(rail, body);

      // Clicking anywhere on the empty row body also triggers adding that lane.
      row.addEventListener('click', (event) => {
        if (event.target?.closest?.('button')) return;
        event.stopPropagation();
        this._addLane(spec.type);
      });

      // Drag-and-drop files cleanly onto empty Video / Audio / Text lane rows!
      row.addEventListener('dragover', (event) => {
        if (this.editor?.readOnly?.length || Boolean(this.editor?.promptForm?.hasDrafts?.())) return;
        const dt = event.dataTransfer;
        if (!dt) return;
        if (spec.type === 'video') {
          if (this.editor?.importingVideos || typeof this.editor?.host?.importVideo !== 'function') return;
          if (!hasVideoDragFiles(dt)) return;
        } else if (!Array.from(dt.types ?? []).includes('Files')) {
          return;
        }
        event.preventDefault();
        dt.dropEffect = 'copy';
        row.classList.add('is-drop-over');
      });
      row.addEventListener('dragleave', (event) => {
        if (event.target === row || !row.contains(event.relatedTarget)) row.classList.remove('is-drop-over');
      });
      row.addEventListener('drop', (event) => {
        row.classList.remove('is-drop-over');
        if (this.editor?.readOnly?.length || this.editor?.promptDraftsReady?.() === false) return;
        const files = Array.from(event.dataTransfer?.files ?? []);
        if (!files.length) return;
        if (spec.type === 'video') {
          if (event._h3cVideoDropHandled || this.editor?.importingVideos || typeof this.editor?.host?.importVideo !== 'function') return;
          const vids = files.filter(isVideoFile);
          if (!vids.length) return;
          event._h3cVideoDropHandled = true;
          event.preventDefault();
          event.stopPropagation();
          const trackId = this._ensureTrackForDrop('video');
          if (trackId) this.editor.importVideoFiles?.(vids, { trackId });
          else this.editor.importVideoFiles?.(vids);
        } else if (spec.type === 'audio') {
          const aud = files.find(isAudioFile);
          if (!aud) return;
          event.preventDefault();
          event.stopPropagation();
          const trackId = this._ensureTrackForDrop('audio');
          if (trackId && this.editor.audioLanes) this.editor.audioLanes.pendingTrack = trackId;
          Promise.resolve(this.editor.audioLanes?.addFile?.(aud)).finally(() => {
            if (this.active) this._syncFooterAndEmptyLanes(this.editor.state, this._spans);
          });
        } else if (spec.type === 'text') {
          const txt = files.find(isSubtitleFile);
          if (!txt) return;
          event.preventDefault();
          event.stopPropagation();
          const trackId = this._ensureTrackForDrop('text');
          if (trackId && this.editor.audioLanes) this.editor.audioLanes.selectedTextTrack = trackId;
          Promise.resolve(this.editor.audioLanes?.importText?.(txt)).finally(() => {
            if (this.active) this._syncFooterAndEmptyLanes(this.editor.state, this._spans);
          });
        }
      });

      this._emptyLaneButtons.push(btn);
      wrap.append(row);
    }

    // Continuing empty track grid slots filling any remaining viewport height (zero black void!)
    const fill = el('div', 'h3cet-empty-fill');
    const railFill = el('div', 'h3cet-rail h3cet-empty-rail-fill');
    const bodyFill = el('div', 'h3cet-empty-fill-body');
    fill.append(railFill, bodyFill);
    wrap.append(fill);
    return wrap;
  }

  _buildFooterBar() {
    const bar = el('div', 'h3cet-footer');
    bar.setAttribute('aria-label', 'Add lane and timeline status');
    const addGrp = el('div', 'h3cet-footer-add');
    addGrp.append(el('span', null, 'Add lane'));
    this._footerLaneButtons = [];
    for (const [type, label] of [['video', 'Video'], ['audio', 'Audio'], ['text', 'Text']]) {
      const btn = el('button', 'h3cet-footer-btn');
      btn.type = 'button';
      btn.dataset.laneType = type;
      btn.title = `Add ${type} lane`;
      btn.setAttribute('aria-label', `Add ${type} lane`);
      btn.append(icon(type), el('span', null, label));
      btn.addEventListener('click', (event) => {
        event.stopPropagation();
        this._addLane(type);
      });
      this._footerLaneButtons.push(btn);
      addGrp.append(btn);
    }
    this._footerStatus = el('span', 'h3cet-footer-status');
    this._footerStatus.setAttribute('role', 'status');
    this._footerHints = el('span', 'h3cet-footer-hints', 'Click prompt to edit · Drag edges to trim · Space play · Esc close');
    bar.append(addGrp, this._footerStatus, this._footerHints);
    return bar;
  }

  _addLane(type) {
    const editor = this.editor;
    if (!editor || editor.readOnly?.length || editor.promptDraftsReady?.() === false) return;
    if (!['video', 'audio', 'text'].includes(type)) return;
    this._closeSubPopover();
    editor.trackEditor?.addLane?.(type);
    this._syncFooterAndEmptyLanes(editor.state, this._spans);
  }

  // Ensures a target track exists when dropping media onto an empty lane in independent-tracks mode (without popping file dialogs).
  _ensureTrackForDrop(type) {
    const editor = this.editor;
    const state = editor?.state;
    if (!state || !tracks.enabled(state)) return null;
    if (type === 'audio') {
      const emptyAudio = (state.tracks ?? []).find(
        (t) => t.type === 'audio' && !(state.audio_clips ?? []).some((c) => c.track === t.id),
      );
      if (emptyAudio) return emptyAudio.id;
    } else if (type === 'text') {
      const emptyText = (state.tracks ?? []).find(
        (t) => t.type === 'text' && !(state.text_lanes ?? []).some((l) => l.track === t.id && l.attachment),
      );
      if (emptyText) return emptyText.id;
    }
    let createdId = null;
    const ok = editor.trackEditor?.mutate?.((nextState) => {
      createdId = tracks.addTrack(nextState, type);
      if (type === 'video' && editor.trackEditor) editor.trackEditor.selectedTrack = createdId;
    });
    return ok ? createdId : null;
  }

  _syncFooterAndEmptyLanes(state, spans) {
    const editor = this.editor;
    const readOnly = (editor?.readOnly?.length ?? 0) > 0;
    for (const btn of [...(this._emptyLaneButtons ?? []), ...(this._footerLaneButtons ?? [])]) {
      btn.disabled = readOnly;
    }
    if (!this._footerStatus) return;
    const trackMsg = String(editor?.trackEditor?.message?.textContent ?? '').trim()
      || String(editor?.audioLanes?.message?.textContent ?? '').trim()
      || String(editor?.audioLanes?.textMessage?.textContent ?? '').trim();
    if (trackMsg) {
      setText(this._footerStatus, trackMsg);
      this._footerStatus.classList.add('is-warn');
      return;
    }
    this._footerStatus.classList.remove('is-warn');
    const boxes = state?.boxes ?? [];
    const bridges = spans ? spans.items.filter((it) => it.kind === 'bridge').length : 0;
    const totalSec = spans ? model.seconds(spans.totalFrames) : '0.0';
    const parts = [`${boxes.length} ${boxes.length === 1 ? 'clip' : 'clips'}`];
    if (bridges) parts.push(`${bridges} ${bridges === 1 ? 'bridge' : 'bridges'}`);
    if (tracks.enabled(state)) {
      const vTracks = (state.tracks ?? []).filter((t) => t.type === 'video').length;
      if (vTracks > 1) parts.push(`${vTracks} video lanes`);
    }
    parts.push(`${totalSec} s`);
    setText(this._footerStatus, parts.join(' · '));
  }

  _bindVideoDrop(trackEl) {
    trackEl.addEventListener('dragover', (event) => {
      if (this.editor?.readOnly?.length || this.editor?.importingVideos || typeof this.editor?.host?.importVideo !== 'function') return;
      if (!hasVideoDragFiles(event.dataTransfer)) return;
      event.preventDefault();
      if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
      trackEl.classList.add('is-drop-over');
    });
    trackEl.addEventListener('dragleave', (event) => {
      if (event.target === trackEl || !trackEl.contains(event.relatedTarget)) trackEl.classList.remove('is-drop-over');
    });
    trackEl.addEventListener('drop', (event) => {
      trackEl.classList.remove('is-drop-over');
      if (event._h3cVideoDropHandled) return;
      if (this.editor?.readOnly?.length || this.editor?.importingVideos || typeof this.editor?.host?.importVideo !== 'function') return;
      const files = Array.from(event.dataTransfer?.files ?? []).filter(isVideoFile);
      if (!files.length) return;
      event._h3cVideoDropHandled = true;
      event.preventDefault();
      event.stopPropagation();
      this.editor.importVideoFiles?.(files);
    });
  }

  computeDefaultZoom() {
    const state = this.editor?.state;
    if (!state) return 1;
    const spans = computeExpandedSpans(state);
    const vpW = this.viewportEl.clientWidth
      || this.viewportEl.getBoundingClientRect?.().width
      || (typeof globalThis.innerWidth === 'number' ? globalThis.innerWidth - 20 : 1280);
    const endCapW = (this.editor?.readOnly?.length ?? 0) > 0 ? 0 : END_CAP_WIDTH;
    return computeDefaultExpandedZoom(spans, vpW, { endCapW });
  }

  onViewportResize() {
    if (!this.active) return;
    const w = this.viewportEl.clientWidth || 0;
    if (w > 0) this._lastVpWidth = w;
    const h = this.root.clientHeight || this.viewportEl.clientHeight || 0;
    if (h > 0) this._lastVpHeight = h;
    if (this.editor?.state) {
      const activeBox = this._activeBox();
      const selIdx = this._activeClipIndex();
      const hasSel = Boolean(activeBox && selIdx != null);
      if (
        this._isCompactControlBar() !== this._lastCompactBar
        || (!this._lastCompactBar && hasSel && this.controlBar?.clientWidth > 0 && this.controlBar.scrollWidth > this.controlBar.clientWidth)
      ) {
        this._renderControlBar(this.editor.state, selIdx, activeBox);
      }
    }
    if (this._spans) {
      this.render({ zoomOnly: true });
    } else {
      if (this._composerEl) this._positionComposer();
      this._activePopover?.reposition?.();
    }
  }

  _suppressClickAfterDrag({ edge = false } = {}) {
    this._suppressNextDocClick = true;
    if (edge) this._suppressNextEdgeClick = true;
    if (this._suppressClickTimer != null) clearTimeout(this._suppressClickTimer);
    this._suppressClickTimer = setTimeout(() => {
      this._suppressClickTimer = null;
      this._suppressNextDocClick = false;
      this._suppressNextEdgeClick = false;
    }, 0);
  }

  setConnMode(mode) {
    if (!['selection', 'all', 'off'].includes(mode)) return;
    this._connMode = mode;
    if (this.active) this._updateVisualMemoryAndSelection();
  }

  setActive(on, { render = true } = {}) {
    const next = Boolean(on);
    const changed = this.active !== next;
    if (changed || !next) {
      this.editor?.closeMarkerPopover?.({ restoreFocus: false });
    }
    if (!next) {
      this._endScrub?.();
      this._endDrag?.();
      this._endComposerDrag?.();
      this._endMemDrag?.();
      if (this._suppressClickTimer != null) {
        clearTimeout(this._suppressClickTimer);
        this._suppressClickTimer = null;
      }
      this._suppressNextDocClick = false;
      this._suppressNextEdgeClick = false;
      this._stopInlineVideo();
      this._restorePreviewTakeThumb();
      this._previewTake = null;
      this._composerAdvancedPins.clear();
      this._dialogueMinRows.clear();
      this._hideLiveHover(true);
      this._detachLiveCardOverlay();
      this._closeMemConnectPopover();
      this._closeSubPopover();
      this.closeComposer();
    }
    this.active = next;
    this.root.hidden = !next;
    if (this.editor?.timelineIndex) {
      this.editor.timelineIndex.mountDrawer(next ? this.indexDrawerHost : this.editor.timelineIndex.compactDrawerHost);
    }
    if (this.editor?.bulkInspector) {
      if (next) {
        this._bulkDrawerOpen = false;
        this.editor.bulkInspector.onClose = () => this.setBulkDrawerOpen(false, { restoreFocus: true });
        this.editor.bulkInspector.mountDrawer(this.bulkDrawerHost, { open: false });
      } else {
        this._bulkDrawerOpen = false;
        this.editor.bulkInspector.onClose = null;
        this.editor.bulkInspector.mountDrawer(this.editor.bulkInspector.compactHost ?? this.editor.panelEl);
      }
    }
    if (next) {
      this.zoom = this.editor?.zoom ?? this.zoom ?? 1;
      if (this.editor?.playheadFrame != null) this._playheadFrame = this.editor.playheadFrame;
      this.viewportEl.style?.setProperty?.('--h3ct-zoom', String(this.zoom));
      this._lastVpWidth = this.viewportEl.clientWidth || 0;
      this._lastVpHeight = this.root.clientHeight || this.viewportEl.clientHeight || 0;
      if (changed && render) {
        this.render();
      } else {
        this._syncLivePreviewDom();
        this.editor?.timelineIndex?.render?.();
        this.applyFilterDimming();
      }
    } else if (changed) {
      this.editor?.timelineIndex?.render?.();
    }
  }

  applyFilterDimming() {
    const matchSet = this.editor?.timelineIndex?.getMatchSet?.() ?? null;
    for (const [id, rec] of this._videoNodes.entries()) {
      if (!rec?.card || rec.kind === 'bridge' || rec.kind === 'bridge-spacer') continue;
      const boxId = rec.card.dataset?.clipId ?? id;
      const dimmed = Boolean(matchSet && boxId && !matchSet.has(boxId));
      rec.card.classList.toggle('is-dimmed', dimmed);
      rec.card.dataset.filterMatch = !matchSet ? '' : (dimmed ? '0' : '1');
    }
    for (const [id, rec] of this._promptNodes.entries()) {
      if (rec?.kind === 'bridge') continue;
      const cell = rec?.cell ?? rec;
      if (!cell?.classList) continue;
      const boxId = rec?.boxId ?? id;
      const dimmed = Boolean(matchSet && boxId && !matchSet.has(boxId));
      cell.classList.toggle('is-dimmed', dimmed);
      cell.dataset.filterMatch = !matchSet ? '' : (dimmed ? '0' : '1');
    }
  }

  scrollToClip(boxId) {
    if (!boxId || !this.viewportEl) return;
    const g = this._layout?.geom?.[boxId];
    if (g && Number.isFinite(g.x)) {
      const vpW = this.viewportEl.clientWidth || 0;
      const target = Math.max(0, Math.round(g.x + (g.w || 0) * 0.5 - vpW * 0.5));
      this.viewportEl.scrollLeft = target;
    }
    const rec = this._videoNodes.get(boxId);
    rec?.card?.scrollIntoView?.({ inline: 'center', block: 'nearest' });
  }

  scrollToFrame(frame) {
    if (!this.viewportEl || !this._spans || !this._layout) return;
    const x = this._baseFrameToTrackX(Math.max(0, Math.round(Number(frame) || 0)));
    const vpW = this.viewportEl.clientWidth || 0;
    this.viewportEl.scrollLeft = Math.max(0, Math.round(x - vpW * 0.5));
  }

  setZoom(zoom, { render = true } = {}) {
    const next = Number.isFinite(zoom) && zoom > 0 ? zoom : 1;
    this.zoom = next;
    this.viewportEl.style?.setProperty?.('--h3ct-zoom', String(next));
    this.viewportEl.dataset.zoom = String(next);
    if (render && this.active && !this._inRender) {
      this.render({ zoomOnly: true });
    }
  }

  isCalmDeselected() {
    return Boolean(this._calmDeselected);
  }

  selectedBridgeBefore() {
    return this._selectedBridgeBefore ?? null;
  }

  selectedAudioSlot() {
    const popKey = this._activePopover?.key;
    if (typeof popKey === 'string' && popKey.startsWith('audio:')) {
      return popKey.slice('audio:'.length) || null;
    }
    const active = typeof document !== 'undefined' ? document.activeElement : null;
    if (active && this.root?.contains?.(active)) {
      const slot = active.dataset?.audioSlot || active.closest?.('[data-audio-slot]')?.dataset?.audioSlot;
      if (slot) return slot;
    }
    return null;
  }

  stopInlinePlayback() {
    this._stopInlineVideo();
    const compVid = this._composerPreviewVideo();
    if (compVid && compVid.paused === false) {
      try { compVid.pause?.(); } catch { /* ignore */ }
      this.editor?.onPlayheadChange?.(this._playheadFrame);
    }
  }

  syncQueuingState() {
    if (!this.active) return;
    const editor = this.editor;
    const readOnly = (editor?.readOnly?.length ?? 0) > 0;
    const queuing = Boolean(editor?.queuing);
    const hasVideo = editor?.host?.hasVideo?.() !== false;
    if (this._composerEl) {
      const goBtn = this._composerEl.querySelector?.('[data-go-clip]');
      if (goBtn) goBtn.disabled = readOnly || queuing || !hasVideo;
      const fixAgain = this._composerEl.querySelector?.('[data-fix="again"]');
      if (fixAgain) {
        const box = this._composerTarget?.boxId
          ? editor?.state?.boxes?.find((b) => b.id === this._composerTarget.boxId)
          : null;
        const summary = box ? this._summaryOf(editor.state, box, this._composerTarget.layerId ?? null) : null;
        fixAgain.disabled = readOnly || queuing || !hasVideo || Boolean(summary?.isBlank);
      }
      const brGen = this._composerEl.querySelector?.('[data-go-bridge]');
      if (brGen && this._composerTarget?.kind === 'bridge') {
        const idx = editor?.state?.boxes?.findIndex((b) => b.id === this._composerTarget.before) ?? -1;
        const block = idx >= 0 ? this._bridgeGenerateBlocked(idx) : 'Bridge unavailable';
        brGen.disabled = Boolean(block);
        if (block) brGen.title = block;
      }
    }
    const flattening = Boolean(editor?.flattening);
    const bakeBtn = this.editsTrack?.querySelector?.('[data-action="bake-edits"]');
    if (bakeBtn) {
      const idx = this._activeClipIndex();
      const elig = idx != null ? editor?.flattenEligibilityOf?.(idx) : null;
      bakeBtn.disabled = readOnly || queuing || flattening || Boolean(elig?.blocked);
      if (flattening) {
        bakeBtn.setAttribute('aria-busy', 'true');
        bakeBtn.textContent = FLATTEN_COPY.busyButtonLabel;
      } else {
        bakeBtn.removeAttribute('aria-busy');
        if (elig) bakeBtn.textContent = FLATTEN_COPY.buttonLabelFor(elig.mode);
      }
    }
  }

  _triggerStopRender() {
    const ev = new CustomEvent('h3c-stop-render', { bubbles: true, cancelable: true });
    this.root.dispatchEvent(ev);
    if (!ev.defaultPrevented) {
      this.editor?.host?.stop?.();
    }
  }

  _triggerLivePip(action = 'pin') {
    this.root.dispatchEvent(new CustomEvent('h3c-live-pip', {
      bubbles: true,
      detail: { action },
    }));
  }

  _ensureLiveHoverEl() {
    if (this._liveHoverEl) return this._liveHoverEl;
    const card = el('div', 'h3cet-live-hover');
    card.hidden = true;
    card.setAttribute('role', 'region');
    card.setAttribute('aria-label', 'Live denoising preview');
    card.addEventListener('pointerenter', () => {
      if (this._liveHoverHideTimer != null) {
        clearTimeout(this._liveHoverHideTimer);
        this._liveHoverHideTimer = null;
      }
    });
    card.addEventListener('mouseenter', () => {
      if (this._liveHoverHideTimer != null) {
        clearTimeout(this._liveHoverHideTimer);
        this._liveHoverHideTimer = null;
      }
    });
    card.addEventListener('pointerleave', () => this._scheduleHideLiveHover());
    card.addEventListener('mouseleave', () => this._scheduleHideLiveHover());
    card.addEventListener('click', (e) => e.stopPropagation());

    const head = el('div', 'h3cet-live-hover-head');
    const dot = el('span', 'h3cet-live-dot');
    const lbl = el('span', 'h3cet-live-hover-lbl');
    head.append(dot, lbl);

    const media = el('div', 'h3cet-live-hover-media');
    media.title = 'Click to pin floating Studio PiP';
    media.addEventListener('click', (e) => {
      e.stopPropagation();
      this._hideLiveHover(true);
      this._triggerLivePip('pin');
    });

    const foot = el('div', 'h3cet-live-hover-foot');
    const hint = el('span', null, 'Click preview to pin PiP');
    const actions = el('div', 'h3cet-live-hover-actions');
    const pinBtn = el('button', 'h3cet-btn is-primary', 'Pin PiP');
    pinBtn.type = 'button';
    pinBtn.dataset.action = 'pin-live-pip';
    pinBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      this._hideLiveHover(true);
      this._triggerLivePip('pin');
    });
    const stopBtn = el('button', 'h3cet-btn is-danger', 'Stop');
    stopBtn.type = 'button';
    stopBtn.dataset.action = 'stop-render';
    stopBtn.title = 'Stop the active render';
    stopBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      this._triggerStopRender();
    });
    actions.append(pinBtn, stopBtn);
    foot.append(hint, actions);

    card.append(head, media, foot);
    this.root.append(card);
    this._liveHoverEl = card;
    this._liveHoverRefs = { lbl, media, pinBtn, stopBtn };
    return card;
  }

  _positionLiveHoverPopover() {
    if (!this._liveHoverEl || this._liveHoverEl.hidden || !this._liveHoverAnchor) return;
    const rRoot = this.root.getBoundingClientRect?.() ?? { left: 0, top: 0, width: 1200, height: 700 };
    const rAnchor = this._liveHoverAnchor.getBoundingClientRect?.() ?? { left: 80, top: 80, right: 240, bottom: 160, width: 160, height: 80 };
    const rootW = rRoot.width || this.root.clientWidth || 1200;
    const rootH = rRoot.height || this.root.clientHeight || 700;
    const popW = Math.min(400, Math.max(240, rootW - 24));
    const popH = 290;
    const centerX = (rAnchor.left - rRoot.left) + (rAnchor.width || 120) / 2;
    const left = Math.max(12, Math.min(rootW - popW - 12, Math.round(centerX - popW / 2)));
    const belowY = (rAnchor.bottom - rRoot.top) + 8;
    const aboveY = (rAnchor.top - rRoot.top) - popH - 8;
    const top = belowY + popH <= rootH - 12
      ? Math.max(12, Math.round(belowY))
      : Math.max(12, Math.round(aboveY >= 12 ? aboveY : Math.max(12, rootH - popH - 12)));
    this._liveHoverEl.style.left = `${left}px`;
    this._liveHoverEl.style.top = `${top}px`;
  }

  _showLiveHoverPopover(anchorEl) {
    const live = this._livePreview;
    if (!live || live.pipPinned || !this.active) return;
    if (this._liveHoverHideTimer != null) {
      clearTimeout(this._liveHoverHideTimer);
      this._liveHoverHideTimer = null;
    }
    this._liveHoverAnchor = anchorEl;
    const card = this._ensureLiveHoverEl();
    card.hidden = false;
    this._syncLiveHoverContent(live);
    this._positionLiveHoverPopover();
  }

  _syncLiveHoverContent(live) {
    if (!this._liveHoverRefs || !live) return;
    const { lbl, media, stopBtn } = this._liveHoverRefs;
    setText(lbl, live.label);
    lbl.title = live.label;
    stopBtn.hidden = !live.canStop;
    this._renderLiveMediaInto(media, live, 'Waiting for first denoising step…');
  }

  _scheduleHideLiveHover() {
    if (this._liveHoverHideTimer != null) clearTimeout(this._liveHoverHideTimer);
    this._liveHoverHideTimer = setTimeout(() => {
      this._liveHoverHideTimer = null;
      this._hideLiveHover(true);
    }, 140);
  }

  _hideLiveHover(immediate = false) {
    if (this._liveHoverHideTimer != null) {
      clearTimeout(this._liveHoverHideTimer);
      this._liveHoverHideTimer = null;
    }
    if (immediate && this._liveHoverEl) {
      this._liveHoverEl.hidden = true;
      this._liveHoverAnchor = null;
    }
  }

  _renderLiveMediaInto(container, live, fallbackText = 'Denoising…') {
    if (!container) return;
    const url = live?.url || null;
    const isVideo = Boolean(url && typeof live?.mime === 'string' && live.mime.startsWith('video/'));
    if (!url) {
      if (container.dataset.liveMediaMode !== 'empty') {
        container.dataset.liveMediaMode = 'empty';
        container.replaceChildren(el('span', null, fallbackText));
      }
      return;
    }
    if (isVideo) {
      let vid = container.dataset.liveMediaMode === 'video' ? container.firstChild : null;
      if (!vid || vid.tagName !== 'VIDEO') {
        vid = el('video');
        vid.autoplay = true;
        vid.loop = true;
        vid.muted = true;
        vid.playsInline = true;
        container.dataset.liveMediaMode = 'video';
        container.replaceChildren(vid);
      }
      if (vid.getAttribute('src') !== url) {
        vid.setAttribute('src', url);
        vid.play?.()?.catch?.(() => {});
      }
      return;
    }
    let img = container.dataset.liveMediaMode === 'img' ? container.firstChild : null;
    if (!img || img.tagName !== 'IMG') {
      img = el('img');
      img.alt = live?.label || 'Live denoising preview';
      img.draggable = false;
      container.dataset.liveMediaMode = 'img';
      container.replaceChildren(img);
    }
    if (img.getAttribute('src') !== url) img.setAttribute('src', url);
  }

  _detachLiveCardOverlay() {
    this._liveCardOverlay?.el?.remove?.();
    this._liveCardOverlay = null;
    this._liveCardKey = null;
  }

  // Called by Studio while rendering a bridge or clip so denoising frames + Stop show live in Expanded Timeline.
  setLivePreview(live) {
    if (!live || typeof live !== 'object' || !live.kind) {
      if (!this._livePreview) return;
      this._livePreview = null;
      this._syncLivePreviewDom();
      return;
    }
    this._livePreview = {
      kind: live.kind === 'bridge' ? 'bridge' : 'clip',
      id: live.id ?? null,
      layerId: live.layerId ?? null,
      url: live.url || null,
      mime: live.mime ?? null,
      label: String(live.label || (live.kind === 'bridge' ? 'Rendering bridge…' : 'Rendering clip…')),
      step: live.step ?? 0,
      total: live.total ?? 0,
      canStop: live.canStop !== false,
      pipPinned: Boolean(live.pipPinned),
    };
    this._syncLivePreviewDom();
  }

  _syncLivePreviewDom() {
    const live = this._livePreview;
    if (!live) {
      this.liveBanner.hidden = true;
      this._hideLiveHover(true);
      this._detachLiveCardOverlay();
      if (this._composerEl?.querySelector?.('[data-comp-live]')) {
        this._composerEl.querySelector('[data-comp-live]').hidden = true;
      }
      return;
    }
    this.liveBanner.hidden = false;
    this.liveBanner.dataset.liveKind = live.kind;
    if (live.id) this.liveBanner.dataset.liveId = live.id;
    else delete this.liveBanner.dataset.liveId;
    setText(this._liveBannerMsg, live.label);
    this._liveBannerMsg.title = live.label;
    this._liveBannerStop.hidden = !live.canStop;
    if (this._liveBannerPip) {
      setText(this._liveBannerPip, live.pipPinned ? 'PiP pinned' : 'Pin PiP');
      this._liveBannerPip.classList.toggle('is-primary', Boolean(live.pipPinned));
      this._liveBannerPip.setAttribute('aria-pressed', String(Boolean(live.pipPinned)));
    }
    this._renderLiveMediaInto(this._liveBannerMedia, live, 'Live…');

    if (live.pipPinned) {
      this._hideLiveHover(true);
    } else if (this._liveHoverEl && !this._liveHoverEl.hidden) {
      this._syncLiveHoverContent(live);
      this._positionLiveHoverPopover();
    }

    const targetKey = live.kind === 'bridge' ? `bridge:${live.id}` : live.id;
    const entry = live.kind === 'bridge'
      ? (live.id ? this._bridgeNodes.get(live.id) : null)
      : (live.id ? this._videoNodes.get(live.id) : null);
    if (entry?.thumb) {
      if (this._liveCardKey !== targetKey || !this._liveCardOverlay?.el?.isConnected) {
        this._detachLiveCardOverlay();
        const ov = el('div', 'h3cet-live-overlay');
        ov.dataset.liveOverlay = targetKey;
        ov.title = 'Click to pin floating live PiP · hover to enlarge';
        ov.addEventListener('click', (e) => {
          e.stopPropagation();
          if (e.target?.closest?.('[data-action="stop-render"]')) return;
          this._hideLiveHover(true);
          this._triggerLivePip('pin');
        });
        ov.addEventListener('pointerenter', () => this._showLiveHoverPopover(ov));
        ov.addEventListener('mouseenter', () => this._showLiveHoverPopover(ov));
        ov.addEventListener('pointerleave', () => this._scheduleHideLiveHover());
        ov.addEventListener('mouseleave', () => this._scheduleHideLiveHover());
        const media = el('div');
        media.style.position = 'absolute';
        media.style.inset = '0';
        media.style.display = 'flex';
        media.style.alignItems = 'center';
        media.style.justifyContent = 'center';
        media.style.fontSize = '10px';
        media.style.color = '#9bb4da';
        const badge = el('span', 'h3cet-live-badge', 'Live');
        const bar = el('div', 'h3cet-live-bar');
        const statusEl = el('span', 'h3cet-live-status');
        const stopBtn = el('button', 'h3cet-btn is-danger', 'Stop');
        stopBtn.type = 'button';
        stopBtn.dataset.action = 'stop-render';
        stopBtn.title = 'Stop rendering';
        stopBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          this._triggerStopRender();
        });
        bar.append(statusEl, stopBtn);
        ov.append(media, badge, bar);
        entry.thumb.append(ov);
        this._liveCardOverlay = { el: ov, media, statusEl, stopBtn };
        this._liveCardKey = targetKey;
      }
      this._renderLiveMediaInto(this._liveCardOverlay.media, live, 'Denoising…');
      setText(this._liveCardOverlay.statusEl, live.label);
      this._liveCardOverlay.stopBtn.hidden = !live.canStop;
    } else {
      this._detachLiveCardOverlay();
    }

    // Update live preview box inside open Floating Composer if targeting the same clip/bridge.
    const compMatches = Boolean(
      this._composerEl
      && ((live.kind === 'bridge' && this._composerTarget?.kind === 'bridge' && this._composerTarget.before === live.id)
        || (live.kind === 'clip' && this._composerTarget?.kind === 'clip' && this._composerTarget.boxId === live.id
          && (!live.layerId || live.layerId === live.id
            ? !this._composerTarget.layerId
            : this._composerTarget.layerId === live.layerId))),
    );
    const compLive = this._composerEl?.querySelector?.('[data-comp-live]');
    if (compLive) {
      compLive.hidden = !compMatches;
      if (compMatches) {
        const cMedia = compLive.querySelector('[data-comp-live-media]');
        const cMsg = compLive.querySelector('[data-comp-live-msg]');
        const cStop = compLive.querySelector('[data-action="stop-render"]');
        this._renderLiveMediaInto(cMedia, live, 'Waiting for first denoising step…');
        if (cMsg) setText(cMsg, live.label);
        if (cStop) cStop.hidden = !live.canStop;
      }
    }
  }

  _activeClipIndex() {
    const boxes = this.editor?.state?.boxes ?? [];
    if (this._calmDeselected || !boxes.length) return null;
    const idx = this.editor.selected;
    return Number.isInteger(idx) && idx >= 0 && idx < boxes.length ? idx : null;
  }

  _activeBox() {
    const idx = this._activeClipIndex();
    return idx != null ? this.editor?.state?.boxes?.[idx] ?? null : null;
  }

  _clipTakes(box) {
    const list = this.editor?.takes?.list;
    if (!box || list?.box !== box.id || !list.found?.ok) return [];
    const part = list.found.box;
    if (!part) return [];
    const out = [];
    if (part.in_use) out.push({ ...part.in_use, isActive: true });
    for (const take of part.takes ?? []) out.push({ ...take, isActive: false });
    return out;
  }

  _summaryOf(state, box, layerId = null) {
    const layer = layerId ? (box.layers ?? []).find((l) => l.id === layerId) ?? null : null;
    const video = layer ?? box;
    const key = [
      layerId || '',
      box.frames, box.trim_in ?? 0, box.trim_out ?? '', box.speed ?? 1, box.reverse === true, box.audio_pitch_preserve !== false, box.beat ?? '', box.memory ?? '',
      box.memories?.length ?? 0, box.layers?.length ?? 0,
      video.prompt ?? '', video.seed ?? '', video.first ?? '', video.last ?? '',
    ].join('\u0001');
    const cached = this._summaryCache.get(video);
    if (cached && cached.key === key && cached.specRef === video.prompt_spec) {
      return cached.summary;
    }
    const summary = promptCellSummary(state, box, layerId);
    this._summaryCache.set(video, { key, specRef: video.prompt_spec, summary });
    return summary;
  }

  _computeLayout(spans) {
    const measuredW = this._lastVpWidth > 0
      ? this._lastVpWidth
      : (this.viewportEl.clientWidth
        || this.viewportEl.getBoundingClientRect?.().width
        || (typeof globalThis.innerWidth === 'number' ? globalThis.innerWidth - 20 : 1280));
    if (this._lastVpWidth <= 0 && this.viewportEl.clientWidth > 0) this._lastVpWidth = this.viewportEl.clientWidth;
    const vpW = measuredW;
    const hasEndCap = (this.editor?.readOnly?.length ?? 0) === 0;
    const endCapW = hasEndCap ? END_CAP_WIDTH : 0;
    const availW = Math.max(480, vpW - RAIL_WIDTH - TRACK_PAD_X * 2 - endCapW);
    const mult = this.zoom > 0 ? this.zoom : 1;
    const targetW = Math.round(availW * mult);
    const items = spans.items;
    const nItems = items.length;
    if (spans.trackMode) {
      const totalF = Math.max(1, spans.totalFrames || 1);
      const contentW = Math.max(220, targetW);
      const widths = {};
      const geom = {};
      let maxRight = contentW;
      for (const it of items) {
        const x = Math.round((it.startFrame / totalF) * contentW);
        const rawW = Math.round((Math.max(1, it.frames) / totalF) * contentW);
        const w = Math.max(40, rawW);
        widths[it.id] = w;
        geom[it.id] = { x, w, cx: x + w / 2 };
        if (x + w > maxRight) maxRight = x + w;
      }
      return {
        widths,
        geom,
        totalW: Math.max(availW + endCapW, maxRight + endCapW),
        contentW,
        seamW: 0,
        railW: RAIL_WIDTH,
        trackMode: true,
      };
    }

    const totalSeamsW = Math.max(0, nItems - 1) * SEAM_WIDTH;
    const bridges = items.filter((it) => it.kind === 'bridge');
    const clips = items.filter((it) => it.kind === 'clip');
    const bridgeW = bridges.length ? Math.min(116, Math.max(76, Math.round(targetW * 0.085))) : 0;
    const clipSpace = Math.max(220, targetW - totalSeamsW - bridges.length * bridgeW);
    const totalClipFrames = clips.reduce((acc, it) => acc + Math.max(1, it.frames), 0) || 1;
    // Smooth, monotonic soft floor + full normalization across ALL zoom levels (zero discontinuity, zero dead zone!).
    const avgClipW = clipSpace / Math.max(1, clips.length);
    const softFloor = Math.min(88, Math.floor(avgClipW * 0.65));
    const rawWidths = clips.map((it) => Math.max(softFloor, (Math.max(1, it.frames) / totalClipFrames) * clipSpace));
    const rawSum = rawWidths.reduce((a, b) => a + b, 0) || 1;
    const scale = clipSpace / rawSum;

    const widths = {};
    let usedW = 0;
    clips.forEach((it, idx) => {
      const w = idx === clips.length - 1
        ? Math.max(40, clipSpace - usedW)
        : Math.max(40, Math.floor(rawWidths[idx] * scale));
      widths[it.id] = w;
      usedW += w;
    });
    for (const br of bridges) widths[br.id] = bridgeW;

    let cursorX = 0;
    const geom = {};
    items.forEach((it, idx) => {
      const w = widths[it.id];
      geom[it.id] = { x: cursorX, w, cx: cursorX + w / 2 };
      cursorX += w;
      if (idx < nItems - 1) cursorX += SEAM_WIDTH;
    });

    return {
      widths,
      geom,
      totalW: Math.max(availW + endCapW, cursorX + endCapW),
      contentW: cursorX,
      seamW: SEAM_WIDTH,
      railW: RAIL_WIDTH,
      trackMode: false,
    };
  }

  // Pixel-locked cursor zoom anchor accounting for sticky rail & padding (zero post-write scrollWidth reflow!).
  getAnchorPoint(clientX) {
    const vp = this.viewportEl;
    const layout = this._layout;
    if (!vp || !layout || layout.contentW <= 0) return null;
    const rect = vp.getBoundingClientRect?.() ?? { left: 0, width: this._lastVpWidth || 1200 };
    const vpOffset = clientX == null ? rect.width / 2 : (clientX - rect.left);
    const railAndPad = RAIL_WIDTH + TRACK_PAD_X;
    const contentOffset = vpOffset - railAndPad;
    const contentX = vp.scrollLeft + contentOffset;
    const fraction = Math.max(0, Math.min(1, contentX / Math.max(1, layout.contentW)));
    return { fraction, contentOffset };
  }

  applyAnchorPoint(anchor) {
    const vp = this.viewportEl;
    const layout = this._layout;
    if (!vp || !layout || !anchor) return;
    const targetScroll = anchor.fraction * layout.contentW - anchor.contentOffset;
    vp.scrollLeft = Math.max(0, Math.round(targetScroll));
  }

  _secToTrackX(sec, { end = false } = {}) {
    const spans = this._spans;
    const layout = this._layout;
    if (!layout || !spans?.items?.length) return TRACK_PAD_X;
    const totalSec = spans.totalFrames / model.FPS;
    const clamped = Math.max(0, Math.min(totalSec, sec));
    if (layout.trackMode && totalSec > 0) {
      return TRACK_PAD_X + (clamped / totalSec) * layout.contentW;
    }
    for (const it of spans.items) {
      const startSec = it.startFrame / model.FPS;
      const endSec = it.endFrame / model.FPS;
      const inside = end
        ? (clamped > startSec || (clamped === 0 && startSec === 0)) && clamped <= endSec
        : clamped >= startSec && clamped < endSec;
      if (inside) {
        const frac = it.duration > 0 ? (clamped - startSec) / it.duration : 0;
        const g = layout.geom[it.id];
        return TRACK_PAD_X + g.x + frac * g.w;
      }
    }
    const last = spans.items[spans.items.length - 1];
    const g = layout.geom[last.id];
    return TRACK_PAD_X + g.x + g.w;
  }

  _baseFrameToTrackX(frame) {
    const spans = this._spans;
    const layout = this._layout;
    if (!layout || !spans?.items?.length) return TRACK_PAD_X;
    const f = Math.max(0, Number(frame) || 0);
    if (layout.trackMode && spans.totalFrames > 0) {
      let added = 0;
      for (const b of Object.values(spans.bridgeSpans ?? {})) {
        if (b.baseFrame <= f) added += b.frames;
      }
      const clamped = Math.max(0, Math.min(spans.totalFrames, f + added));
      return TRACK_PAD_X + (clamped / spans.totalFrames) * layout.contentW;
    }
    for (const it of spans.items) {
      if (it.kind !== 'clip') continue;
      if (f >= it.baseStartFrame && f <= it.baseEndFrame) {
        const frac = it.frames > 0 ? (f - it.baseStartFrame) / it.frames : 0;
        const g = layout.geom[it.id];
        return TRACK_PAD_X + g.x + frac * g.w;
      }
    }
    return this._secToTrackX(f / model.FPS);
  }

  _trackXToSeekInfo(trackX) {
    const spans = this._spans;
    const layout = this._layout;
    if (!layout || !spans?.items?.length) return { frame: 0, sec: 0, bridgeBefore: null, bridgeFrac: 0 };
    const x = trackX - TRACK_PAD_X;
    if (layout.trackMode && spans.totalFrames > 0) {
      const fracAll = Math.max(0, Math.min(1, x / Math.max(1, layout.contentW)));
      const expandedFrame = fracAll * spans.totalFrames;
      const brs = Object.values(spans.bridgeSpans ?? {}).sort((a, b) => a.startFrame - b.startFrame);
      let insertedBefore = 0;
      for (const b of brs) {
        if (expandedFrame >= b.startFrame && expandedFrame < b.endFrame) {
          const bFrac = b.frames > 0 ? (expandedFrame - b.startFrame) / b.frames : 0;
          return { frame: b.baseFrame, sec: expandedFrame / model.FPS, bridgeBefore: b.beforeBoxId, bridgeFrac: bFrac };
        }
        if (b.endFrame <= expandedFrame) insertedBefore += b.frames;
      }
      const baseFrame = Math.max(0, Math.min(spans.baseFrames, Math.round(expandedFrame - insertedBefore)));
      return { frame: baseFrame, sec: expandedFrame / model.FPS, bridgeBefore: null, bridgeFrac: 0 };
    }
    for (const it of spans.items) {
      const g = layout.geom[it.id];
      if (x <= g.x + g.w + layout.seamW / 2) {
        const frac = Math.max(0, Math.min(1, (x - g.x) / Math.max(1, g.w)));
        if (it.kind === 'bridge') {
          return {
            frame: it.baseFrame,
            sec: (it.startFrame + frac * it.frames) / model.FPS,
            bridgeBefore: it.beforeBoxId,
            bridgeFrac: frac,
          };
        }
        return {
          frame: Math.round(it.baseStartFrame + frac * it.frames),
          sec: (it.startFrame + frac * it.frames) / model.FPS,
          bridgeBefore: null,
          bridgeFrac: 0,
        };
      }
    }
    return { frame: spans.baseFrames, sec: spans.totalFrames / model.FPS, bridgeBefore: null, bridgeFrac: 0 };
  }

  _trackXToBaseFrame(trackX) {
    return this._trackXToSeekInfo(trackX).frame;
  }

  _resolveThumbUrl(file, connectedSlot = null, connected = null) {
    if (file && typeof this.editor?.host?.viewUrl === 'function') {
      return this.editor.host.viewUrl(file);
    }
    if (connectedSlot && connected?.images?.length) {
      const ref = connected.images.find((r) => r?.name === connectedSlot);
      if (ref?.preview) return ref.preview;
    }
    return null;
  }

  // Ultra-fast render supporting `{ zoomOnly, selectionOnly, fromTypingCommit, fromStatusPoll }`:
  // - selectionOnly: 0 DOM adds/removes, skips buildAudioIndex / host.connected() / spans / JSON.stringify!
  // - zoomOnly: 0 DOM adds/removes, updates widths, pooled ruler ticks, audio/text positions, and pooled memory SVGs in place!
  // - fromTypingCommit / fromStatusPoll: never tears down a focused Floating Composer textarea/input!
  render({ zoomOnly = false, selectionOnly = false, fromTypingCommit = false, fromStatusPoll = false } = {}) {
    if (!this.active) return;
    const editor = this.editor;
    const state = editor?.state;
    if (!state) return;

    this.viewportEl.dataset.zoom = String(this.zoom);

    if (zoomOnly && this._spans && this._videoNodes.size === this._spans.items.length) {
      const layout = this._computeLayout(this._spans);
      this._layout = layout;
      this._applyLayoutWidths(this._spans, layout);
      this._renderRuler(this._spans, layout);
      this._repositionAudioAndText(state, this._spans, layout);
      this._drawMemoryBands(this._lastBuses, this._activeClipIndex());
      this.placePlayhead(this._playheadFrame);
      if (this._composerEl) this._positionComposer();
      this._activePopover?.reposition?.();
      return;
    }

    const curBoxIds = new Set((state.boxes ?? []).map((b) => b.id));
    if (this._lastProjectBoxIds && curBoxIds.size && ![...curBoxIds].some((id) => this._lastProjectBoxIds.has(id))) {
      this._restorePreviewTakeThumb();
      this._previewTake = null;
      this._composerAdvancedPins.clear();
      this._calmDeselected = false;
      this._selectedBridgeBefore = null;
    }
    this._lastProjectBoxIds = curBoxIds;

    const curBox = editor.box?.() ?? null;
    if (curBox?.id && curBox.id !== this._lastSelectedId) {
      this._calmDeselected = false;
      this._selectedBridgeBefore = null;
      this._activeShotIdx = 0;
      this._lastSelectedId = curBox.id;
    } else if (!curBox) {
      this._lastSelectedId = null;
    }

    if (this._previewTake && (this._previewTake.boxId !== curBox?.id || !curBoxIds.has(this._previewTake.boxId))) {
      this._restorePreviewTakeThumb();
      this._previewTake = null;
    }

    if (
      selectionOnly
      && this._spans
      && this._layout
      && this._videoNodes.size === this._spans.items.length
      && this._spans.items.reduce((n, it) => n + (it.kind === 'clip' ? 1 : 0), 0) === state.boxes.length
    ) {
      this._updateVisualMemoryAndSelection();
      this.editor?.timelineIndex?.render?.({ skipRecompute: true });
      return;
    }

    const selIdx = this._activeClipIndex();
    const activeBox = selIdx != null ? state.boxes[selIdx] : null;
    const renderIndex = model.buildAudioIndex(state);
    const connected = typeof editor.host?.connected === 'function'
      ? editor.host.connected()
      : { images: [], audios: [], videos: [], video_audios: [] };
    const spans = computeExpandedSpans(state, renderIndex.trackIndex);
    const countChanged = spans.items.length !== this._lastSpanCount;
    this._lastSpanCount = spans.items.length;
    this._inRender = true;
    try {
      if (countChanged && this.onAutoZoomCheck) {
        this.onAutoZoomCheck();
      }
      const layout = this._computeLayout(spans);
      this._spans = spans;
      this._layout = layout;
      this._renderIndex = renderIndex;
      this._connected = connected;
      this.canvasEl.style.width = `${layout.totalW + RAIL_WIDTH + TRACK_PAD_X * 2}px`;

      const buses = this._connMode === 'off' || (this._connMode === 'selection' && selIdx == null)
        ? []
        : computeMemoryBuses(state, this._connMode === 'all' ? null : selIdx, renderIndex);
      this._lastBuses = buses;

      const rememberedMap = this._buildRememberedMap(buses, selIdx);

      this._renderControlBar(state, selIdx, activeBox);
      this._renderRuler(spans, layout);
      this._renderVideoAndSeams(state, spans, layout, selIdx, rememberedMap, connected, renderIndex);
      this._renderBridgesLane(state, spans, layout, selIdx);
      this._renderEditsStrip(state, selIdx, activeBox);
      this._renderPromptLane(state, spans, layout, selIdx, connected);
      this._renderAudioLane(state, spans, layout, selIdx, renderIndex, connected);
      this._renderTextLane(state, spans, layout);
      this._drawMemoryBands(buses, selIdx);
      this._syncFooterAndEmptyLanes(state, spans);
      this.placePlayhead(this._playheadFrame);
      this._syncLivePreviewDom();
      this.editor?.timelineIndex?.render?.({ renderIndex });
      this.applyFilterDimming();

      if (this._composerTarget) {
        const valid = this._composerTarget.kind === 'bridge'
          ? (state.bridges ?? []).some((b) => b.before === this._composerTarget.before)
          : state.boxes.some((b) => b.id === this._composerTarget.boxId);
        if (!valid) {
          this.closeComposer();
        } else {
          const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
          const composerInteracting = Boolean(
            this._composerEl
            && (this._activePopover?.el?.isConnected || (activeEl && this._composerEl.contains(activeEl))),
          );
          if (fromTypingCommit || (fromStatusPoll && composerInteracting)) {
            this._syncComposerChrome();
            this.syncLiveFromEditor();
          } else {
            this._renderComposer();
          }
          this._activePopover?.sync?.();
        }
      }
    } finally {
      this._inRender = false;
    }
  }

  _buildRememberedMap(buses, selIdx) {
    const map = new Map();
    for (const bus of buses) {
      const prev = map.get(bus.toId);
      const prio = bus.fromIndex === selIdx ? 2 : 1;
      const prevPrio = prev ? (prev.fromIndex === selIdx ? 2 : 1) : 0;
      if (!prev || prio > prevPrio) map.set(bus.toId, bus);
    }
    return map;
  }

  // Fast in-place selection/memory update (zero card/img/prompt/SVG/audio-slice DOM destruction!).
  _updateVisualMemoryAndSelection() {
    if (!this.active || !this._spans || !this._layout) return;
    const state = this.editor.state;
    const selIdx = this._activeClipIndex();
    const activeBox = selIdx != null ? state.boxes[selIdx] : null;
    const renderIndex = this._renderIndex ?? model.buildAudioIndex(state);
    const buses = this._connMode === 'off' || (this._connMode === 'selection' && selIdx == null)
      ? []
      : computeMemoryBuses(state, this._connMode === 'all' ? null : selIdx, renderIndex);
    this._lastBuses = buses;
    const rememberedMap = this._buildRememberedMap(buses, selIdx);
    this._renderControlBar(state, selIdx, activeBox);
    this._syncVideoSelectionClasses(state, selIdx, rememberedMap);
    const curPicked = selIdx != null && !this._selectedBridgeBefore ? (this.editor.picked ?? null) : null;
    if (curPicked !== this._lastPickedLayerId) {
      this._lastPickedLayerId = curPicked;
      this._updatePromptCardTexts();
    }
    this._syncPromptSelectionClasses(selIdx);
    this._renderEditsStrip(state, selIdx, activeBox);
    this._updateAudioSlices(state, selIdx, renderIndex);
    this._drawMemoryBands(buses, selIdx);
    this._syncFooterAndEmptyLanes(state, this._spans);
  }

  _applyLayoutWidths(spans, layout) {
    this.canvasEl.style.width = `${layout.totalW + RAIL_WIDTH + TRACK_PAD_X * 2}px`;
    if (layout.trackMode) {
      const bodyW = `${layout.contentW}px`;
      for (const body of this._vtrackBodies ?? []) body.style.width = bodyW;
      for (const row of this._ptrackRows ?? []) row.style.width = bodyW;
    }
    for (const it of spans.items) {
      const g = layout.geom[it.id];
      const w = `${layout.widths[it.id]}px`;
      const vEntry = this._videoNodes.get(it.id);
      if (vEntry?.col) {
        vEntry.col.style.width = w;
        if (layout.trackMode && g) vEntry.col.style.left = `${g.x}px`;
      }
      const pEntry = this._promptNodes.get(it.id);
      if (pEntry?.cell) {
        pEntry.cell.style.width = w;
        if (layout.trackMode && g) pEntry.cell.style.left = `${g.x}px`;
        pEntry.cell.dataset.widthTier = cardWidthTier(layout.widths[it.id]);
      }
    }
    this._positionBridgesLane(this.editor?.state, spans, layout);
  }

  _isMultiSelected() {
    const selIds = this.editor?.selectedIds;
    if (!selIds || selIds.size <= 1) return false;
    const boxes = this.editor?.state?.boxes ?? [];
    let count = 0;
    for (const b of boxes) {
      if (selIds.has(b.id)) {
        count += 1;
        if (count > 1) return true;
      }
    }
    return false;
  }

  isBulkDrawerOpen() {
    return Boolean(this._bulkDrawerOpen && this.bulkDrawerHost && !this.bulkDrawerHost.hidden);
  }

  setBulkDrawerOpen(open, { restoreFocus = true } = {}) {
    const bulk = this.editor?.bulkInspector;
    const want = Boolean(open) && this.active && this._isMultiSelected();
    const wasOpen = this._bulkDrawerOpen || Boolean(this.bulkDrawerHost && !this.bulkDrawerHost.hidden);
    const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
    const focusWasInside = !want && Boolean(activeEl && this.bulkDrawerHost?.contains?.(activeEl));
    this._bulkDrawerOpen = want;
    if (want) {
      if (this.editor?.timelineIndex?.open) {
        this.editor.timelineIndex.setOpen(false);
      }
      this._closeSubPopover({ restoreFocus: false });
      this.closeComposer({ restoreFocus: false });
      if (bulk) {
        bulk.onClose = () => this.setBulkDrawerOpen(false, { restoreFocus: true });
        bulk.mountDrawer(this.bulkDrawerHost, { open: true });
        bulk.render();
      } else if (this.bulkDrawerHost) {
        this.bulkDrawerHost.hidden = false;
      }
    } else {
      if (this.bulkDrawerHost) this.bulkDrawerHost.hidden = true;
      if (bulk && bulk._hostEl === this.bulkDrawerHost) {
        bulk.root.hidden = true;
      }
      if (focusWasInside && restoreFocus) {
        const target = [this._ctxEditBtn, this._ctxAddClipBtn, this.viewportEl].find(
          (node) => node && !node.hidden && !node.disabled,
        );
        target?.focus?.();
      }
    }
    if (this._ctxEditBtn && this._isMultiSelected()) {
      const drawerId = bulk?.root?.id || this.bulkDrawerHost?.id || '';
      this._ctxEditBtn.classList.toggle('is-active', want);
      this._ctxEditBtn.setAttribute('aria-expanded', String(want));
      if (drawerId) this._ctxEditBtn.setAttribute('aria-controls', drawerId);
    }
    return wasOpen && !want;
  }

  closeBulkDrawer({ restoreFocus = true } = {}) {
    return this.setBulkDrawerOpen(false, { restoreFocus });
  }

  toggleBulkDrawer() {
    this.setBulkDrawerOpen(!this._bulkDrawerOpen, { restoreFocus: true });
  }

  _buildPersistentCtxBar() {
    const editor = this.editor;
    const guardEdit = () => Boolean(editor.readOnly?.length || editor.promptDraftsReady?.() === false);

    this._ctxClipTag = el('span', 'h3cet-clip-tag');
    this._ctxEditBtn = el('button', 'h3cet-btn is-primary');
    this._ctxEditBtn.type = 'button';
    this._ctxEditBtn.dataset.action = 'open-composer';
    this._ctxEditLbl = el('span', null, 'Edit');
    this._ctxEditBtn.append(icon('write'), this._ctxEditLbl);
    this._ctxEditBtn.title = 'Open floating prompt & clip settings composer';
    this._ctxEditBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (this._isMultiSelected()) {
        this.toggleBulkDrawer();
        return;
      }
      const idx = this._activeClipIndex();
      const box = idx != null ? editor.state?.boxes?.[idx] : null;
      if (!box) return;
      const anchor = this._promptNodes.get(box.id)?.cell ?? this._ctxEditBtn;
      this.openClipComposer(idx, editor.picked ?? null, anchor);
    });

    this._ctxMoveGroup = el('div', 'h3cet-stepper');
    this._ctxMoveGroup.setAttribute('role', 'group');
    this._ctxMoveGroup.setAttribute('aria-label', 'Reorder clip');
    this._ctxMoveLeft = el('button', null, '‹');
    this._ctxMoveLeft.type = 'button';
    this._ctxMoveLeft.dataset.action = 'move-left';
    this._ctxMoveLeft.title = 'Move clip earlier';
    this._ctxMoveLeft.addEventListener('click', (e) => { e.stopPropagation(); if (!guardEdit()) editor.move?.(-1); });
    this._ctxMoveRight = el('button', null, '›');
    this._ctxMoveRight.type = 'button';
    this._ctxMoveRight.dataset.action = 'move-right';
    this._ctxMoveRight.title = 'Move clip later';
    this._ctxMoveRight.addEventListener('click', (e) => { e.stopPropagation(); if (!guardEdit()) editor.move?.(1); });
    this._ctxMoveGroup.append(this._ctxMoveLeft, this._ctxMoveRight);

    this._ctxTakeGroup = el('div', 'h3cet-stepper');
    this._ctxTakeGroup.setAttribute('role', 'group');
    this._ctxTakeGroup.setAttribute('aria-label', 'Clip takes');
    this._ctxTakePrev = el('button', null, '‹');
    this._ctxTakePrev.type = 'button';
    this._ctxTakePrev.setAttribute('aria-label', 'Previous take');
    this._ctxTakePrev.addEventListener('click', (e) => {
      e.stopPropagation();
      const box = this._activeBox();
      const takes = box ? this._clipTakes(box) : [];
      const cur = this._previewTake?.boxId === box?.id ? this._previewTake.index : 0;
      if (box && takes.length > 1) this._stepTake(box, takes, cur - 1);
    });
    this._ctxTakeLbl = el('span', 'h3cet-stepper-lbl');
    this._ctxTakeNext = el('button', null, '›');
    this._ctxTakeNext.type = 'button';
    this._ctxTakeNext.setAttribute('aria-label', 'Next take');
    this._ctxTakeNext.addEventListener('click', (e) => {
      e.stopPropagation();
      const box = this._activeBox();
      const takes = box ? this._clipTakes(box) : [];
      const cur = this._previewTake?.boxId === box?.id ? this._previewTake.index : 0;
      if (box && takes.length > 1) this._stepTake(box, takes, cur + 1);
    });
    this._ctxTakeGroup.append(this._ctxTakePrev, this._ctxTakeLbl, this._ctxTakeNext);

    this._ctxDisableBtn = el('button', 'h3cet-btn', 'Disable');
    this._ctxDisableBtn.type = 'button';
    this._ctxDisableBtn.dataset.action = 'toggle-disable';
    this._ctxDisableBtn.setAttribute('aria-pressed', 'false');
    this._ctxDisableBtn.title = formatLabelWithShortcut('Disable clip non-destructively', 'toggleDisable', this._shortcutPrefs());
    this._ctxDisableBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (guardEdit()) return;
      editor.toggleSelectedClipsDisabled?.();
    });

    this._ctxAddVidBtn = el('button', 'h3cet-btn', '+ Video');
    this._ctxAddVidBtn.type = 'button';
    this._ctxAddVidBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (guardEdit() || this._isMultiSelected()) return;
      editor.addVideo();
      if (this._composerTarget?.kind === 'clip' && editor.box?.()) {
        this.openClipComposer(editor.selected, editor.picked ?? null, this._promptNodes.get(editor.box().id)?.cell ?? this._ctxEditBtn, { preserveMore: true });
      }
    });

    this._ctxDupBtn = el('button', 'h3cet-btn', 'Duplicate');
    this._ctxDupBtn.type = 'button';
    this._ctxDupBtn.dataset.action = 'duplicate';
    this._ctxDupBtn.title = 'Duplicate selected clip(s)';
    this._ctxDupBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      this._triggerDuplicate(guardEdit);
    });

    this._ctxCopyAttrsBtn = el('button', 'h3cet-btn', 'Copy Attrs');
    this._ctxCopyAttrsBtn.type = 'button';
    this._ctxCopyAttrsBtn.dataset.action = 'copy-attributes';
    this._ctxCopyAttrsBtn.title = 'Copy clip attributes (Ctrl/Cmd+Shift+C)';
    this._ctxCopyAttrsBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      editor.copyAttributes?.();
    });

    this._ctxPasteAttrsBtn = el('button', 'h3cet-btn', 'Paste Attrs');
    this._ctxPasteAttrsBtn.type = 'button';
    this._ctxPasteAttrsBtn.dataset.action = 'paste-attributes';
    this._ctxPasteAttrsBtn.title = 'Paste copied attributes onto selected clips (Ctrl/Cmd+Shift+V)';
    this._ctxPasteAttrsBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (guardEdit()) return;
      editor.pasteAttributes?.({ opener: this._ctxPasteAttrsBtn });
    });

    this._ctxRenderSelBtn = el('button', 'h3cet-btn', 'Render Selected');
    this._ctxRenderSelBtn.type = 'button';
    this._ctxRenderSelBtn.dataset.action = 'render-selected';
    this._ctxRenderSelBtn.title = 'Open batch render dialog with only selected clips pre-checked';
    this._ctxRenderSelBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (guardEdit()) return;
      editor.queueSelected?.();
    });

    this._ctxDelBtn = el('button', 'h3cet-btn is-danger', 'Delete');
    this._ctxDelBtn.type = 'button';
    this._ctxDelBtn.dataset.action = 'delete';
    this._ctxDelBtn.title = 'Delete selected clip(s)';
    this._ctxDelBtn.addEventListener('click', (e) => { e.stopPropagation(); if (!guardEdit()) editor.remove(); });

    this._ctxMoreBtn = el('button', 'h3cet-btn h3cet-ctx-more');
    this._ctxMoreBtn.type = 'button';
    this._ctxMoreBtn.dataset.action = 'ctx-more';
    this._ctxMoreBtn.setAttribute('aria-haspopup', 'menu');
    this._ctxMoreBtn.setAttribute('aria-expanded', 'false');
    this._ctxMoreBtn.title = 'More clip actions';
    this._ctxMoreBtn.append(el('span', null, 'More'), icon('chevron'));
    this._ctxMoreBtn.hidden = true;
    this._ctxMoreBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      this._openCtxMoreMenu();
    });
    this._ctxMoreBtn.addEventListener('keydown', (e) => {
      if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
      e.preventDefault?.();
      e.stopPropagation?.();
      if (this._activePopover?.key === 'ctx-more') return;
      this._openCtxMoreMenu({ focus: e.key === 'ArrowUp' ? 'last' : 'first' });
    });

    this._ctxDeselBtn = el('button', 'h3cet-btn', 'Deselect');
    this._ctxDeselBtn.type = 'button';
    this._ctxDeselBtn.title = 'Clear active selection to inspect the timeline calmly';
    this._ctxDeselBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      this._closeSubPopover();
      this.closeComposer();
      this.closeBulkDrawer({ restoreFocus: false });
      this._calmDeselected = true;
      this._selectedBridgeBefore = null;
      this._updateVisualMemoryAndSelection();
    });

    this._ctxAddClipBtn = el('button', 'h3cet-btn', '+ Clip');
    this._ctxAddClipBtn.type = 'button';
    this._ctxAddClipBtn.title = 'Append a new clip to the timeline';
    this._ctxAddClipBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (guardEdit()) return;
      this._calmDeselected = false;
      editor.addBox();
    });

    this.ctxBar.append(
      this._ctxClipTag,
      this._ctxEditBtn,
      this._ctxMoveGroup,
      this._ctxTakeGroup,
      this._ctxDisableBtn,
      this._ctxAddVidBtn,
      this._ctxDupBtn,
      this._ctxCopyAttrsBtn,
      this._ctxPasteAttrsBtn,
      this._ctxRenderSelBtn,
      this._ctxDelBtn,
      this._ctxMoreBtn,
      this._ctxDeselBtn,
      this._ctxAddClipBtn,
    );
  }

  _shortcutMode() {
    if (this._shortcutPrefsState?.mode != null) return normalizeShortcutMode(this._shortcutPrefsState.mode);
    const mode = typeof this.editor?.shortcutMode === 'function'
      ? this.editor.shortcutMode()
      : (typeof this.editor?.host?.shortcutMode === 'function'
        ? this.editor.host.shortcutMode()
        : (this.editor?.host?.shortcutMode ?? 'single'));
    return normalizeShortcutMode(mode);
  }

  _shortcutPrefs() {
    if (this._shortcutPrefsState) return this._shortcutPrefsState;
    const editorPrefs = typeof this.editor?.shortcutPrefs === 'function'
      ? this.editor.shortcutPrefs()
      : (typeof this.editor?.host?.getShortcutPrefs === 'function'
        ? this.editor.host.getShortcutPrefs()
        : this.editor?.host?.shortcutPrefs);
    return resolvePrefsInput(editorPrefs ?? this._shortcutMode());
  }

  setShortcutPrefs(prefs) {
    this._shortcutPrefsState = resolvePrefsInput(prefs);
    this.syncShortcutMode();
    return this._shortcutPrefsState;
  }

  _disabledBadgeTooltip(prefs = this._shortcutPrefs()) {
    return formatLabelWithShortcut('Clip is disabled. Click to re-enable', 'toggleDisable', prefs);
  }

  _syncDisableButtonTitle(allDisabled = this._ctxDisableBtn?.getAttribute('aria-pressed') === 'true', multiCount = this._lastDisableMultiCount ?? 0) {
    if (!this._ctxDisableBtn) return;
    const base = allDisabled
      ? (multiCount ? `Re-enable ${multiCount} selected clips in playback and delivery` : 'Re-enable clip in playback and delivery')
      : (multiCount ? `Disable ${multiCount} selected clips non-destructively` : 'Disable clip non-destructively');
    this._ctxDisableBtn.title = formatLabelWithShortcut(base, 'toggleDisable', this._shortcutPrefs());
  }

  isTrimMode() {
    return Boolean(this._trimMode);
  }

  setTrimMode(enabled) {
    const readOnly = (this.editor?.readOnly?.length ?? 0) > 0;
    const next = readOnly ? false : Boolean(enabled);
    if (this._trimMode === next) {
      this._syncTrimModeButton();
      return this._trimMode;
    }
    this._trimMode = next;
    this.root?.classList?.toggle?.('is-trim-mode', this._trimMode);
    if (this.root?.dataset) this.root.dataset.trimMode = this._trimMode ? '1' : '0';
    if (!this._trimMode) {
      for (const entry of this._videoNodes.values()) {
        if (entry?.card?.dataset?.trimHover) delete entry.card.dataset.trimHover;
      }
    }
    this._syncTrimModeButton();
    return this._trimMode;
  }

  toggleTrimMode() {
    return this.setTrimMode(!this._trimMode);
  }

  _syncTrimModeButton() {
    if (!this.trimModeBtn) return;
    const readOnly = (this.editor?.readOnly?.length ?? 0) > 0;
    const active = !readOnly && Boolean(this._trimMode);
    this.trimModeBtn.disabled = readOnly;
    this.trimModeBtn.classList.toggle('is-active', active);
    this.trimModeBtn.setAttribute('aria-pressed', String(active));
    const base = active
      ? 'Trim Mode active: drag seam to Roll, upper clip to Slip, lower clip (or Shift+drag) to Slide'
      : 'Toggle Trim Mode (Slip, Roll, Slide) · Alt+drag clip body to Slip anytime';
    this.trimModeBtn.title = formatLabelWithShortcut(base, 'toggleTrimMode', this._shortcutPrefs());
  }

  syncShortcutMode() {
    const prefs = this._shortcutPrefs();
    this._syncDisableButtonTitle();
    this._syncTrimModeButton();
    this._syncCtxMoreMenu();
    const badgeTip = this._disabledBadgeTooltip(prefs);
    const badges = this.root?.querySelectorAll?.('button.h3cet-thumb-badge.is-disabled') ?? [];
    for (const badge of badges) {
      badge.title = badgeTip;
    }
  }

  _triggerDuplicate(guardEdit) {
    const editor = this.editor;
    if (guardEdit()) return;
    editor.duplicate();
    if (this._composerTarget?.kind === 'clip' && editor.box?.()) {
      this.openClipComposer(editor.selected, null, this._promptNodes.get(editor.box().id)?.cell ?? this._ctxEditBtn, { preserveMore: true });
    }
  }

  _hasVisibleTakes(activeBox = this._activeBox(), hasSel = Boolean(activeBox && this._activeClipIndex() != null)) {
    if (!hasSel || !activeBox) return false;
    const layer = this.editor?.pickedLayer?.() ?? null;
    return !layer && this._clipTakes(activeBox).length > 1;
  }

  _isCompactControlBar(hasTakes = this._hasVisibleTakes()) {
    const w = this.controlBar?.clientWidth || this.root?.clientWidth || this._lastVpWidth || 0;
    if (w > 0 && this._compactOverflowWidth > 0 && w > this._compactOverflowWidth) {
      this._compactOverflowWidth = 0;
      this._compactOverflowKey = '';
    }
    const baseThreshold = hasTakes ? COMPACT_BAR_TAKES_WIDTH : COMPACT_BAR_WIDTH;
    const threshold = Math.max(baseThreshold, this._compactOverflowWidth || 0);
    return w > 0 && w <= threshold;
  }

  _secondaryBarSpecs() {
    const editor = this.editor;
    const guardEdit = () => Boolean(editor.readOnly?.length || editor.promptDraftsReady?.() === false);
    return [
      {
        btn: this._ctxCopyAttrsBtn,
        danger: false,
        run: () => {
          this._closeSubPopover({ restoreFocus: true });
          editor.copyAttributes?.();
        },
      },
      {
        btn: this._ctxPasteAttrsBtn,
        danger: false,
        run: () => {
          this._closeSubPopover({ restoreFocus: true });
          if (guardEdit()) return;
          editor.pasteAttributes?.({ opener: this._ctxMoreBtn });
        },
      },
      {
        btn: this._ctxRenderSelBtn,
        danger: false,
        run: () => {
          this._closeSubPopover({ restoreFocus: true });
          if (guardEdit()) return;
          editor.queueSelected?.();
        },
      },
      {
        btn: this._ctxDisableBtn,
        danger: false,
        sepBefore: true,
        run: () => {
          this._closeSubPopover({ restoreFocus: true });
          if (guardEdit()) return;
          editor.toggleSelectedClipsDisabled?.();
        },
      },
      {
        btn: this._ctxDupBtn,
        danger: false,
        run: () => {
          this._closeSubPopover({ restoreFocus: true });
          this._triggerDuplicate(guardEdit);
        },
      },
      {
        btn: this._ctxDelBtn,
        danger: true,
        run: () => {
          this._closeSubPopover({ restoreFocus: true });
          if (!guardEdit()) editor.remove();
        },
      },
    ];
  }

  _buildColorSwatchBlock(targetIndices, { onApplied = null, locked = false, lockTitle = '' } = {}) {
    const editor = this.editor;
    const state = editor.state;
    const isLocked = () => Boolean(locked || editor.readOnly?.length || editor.promptDraftsReady?.() === false);
    const validIndices = (Array.isArray(targetIndices) ? targetIndices : [targetIndices])
      .filter((i) => Number.isInteger(i) && i >= 0 && i < (state?.boxes?.length ?? 0));
    const block = el('div', 'h3cet-color-menu-block');
    block.dataset.colorMenuBlock = '1';
    block.append(el('div', 'h3cet-color-menu-label', 'Color label'));
    const row = el('div', 'h3cet-color-menu-row');
    row.setAttribute('role', 'group');
    row.setAttribute('aria-label', 'Clip color label');
    const swatches = [];
    for (const preset of model.MARKER_COLORS) {
      const swatch = el('button', 'h3cet-color-swatch');
      swatch.type = 'button';
      swatch.dataset.clipColor = preset.color;
      swatch.title = preset.name;
      swatch.setAttribute('aria-label', preset.name);
      swatch.setAttribute('aria-pressed', 'false');
      if (typeof swatch.style?.setProperty === 'function') swatch.style.setProperty('--swatch-color', preset.color);
      else swatch.style['--swatch-color'] = preset.color;
      swatch.addEventListener('click', (e) => {
        e.stopPropagation();
        if (isLocked() || !validIndices.length) return;
        const composerSeqBefore = this._composerRenderSeq ?? 0;
        const applied = editor.setClipsColor?.(validIndices, preset.color);
        sync(validIndices);
        onApplied?.({
          changed: applied !== false,
          color: preset.color,
          action: 'swatch',
          composerRendered: (this._composerRenderSeq ?? 0) !== composerSeqBefore,
        });
      });
      swatches.push(swatch);
      row.append(swatch);
    }
    const clearBtn = el('button', 'h3cet-color-clear', 'Clear');
    clearBtn.type = 'button';
    clearBtn.dataset.action = 'clear-clip-color';
    clearBtn.setAttribute('aria-label', 'Clear clip color');
    clearBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (isLocked() || !validIndices.length) return;
      const composerSeqBefore = this._composerRenderSeq ?? 0;
      const applied = editor.setClipsColor?.(validIndices, '');
      sync(validIndices);
      onApplied?.({
        changed: applied !== false,
        color: '',
        action: 'clear',
        composerRendered: (this._composerRenderSeq ?? 0) !== composerSeqBefore,
      });
    });
    row.append(clearBtn);
    block.append(row);

    const sync = (indices = validIndices) => {
      const disabledNow = isLocked();
      const colors = [...new Set(indices.map((i) => model.clipColor(editor.state?.boxes?.[i])))];
      const activeColor = colors.length === 1 ? colors[0] : '';
      const anyColor = indices.some((i) => Boolean(model.clipColor(editor.state?.boxes?.[i])));
      for (const swatch of swatches) {
        const active = Boolean(activeColor) && swatch.dataset.clipColor?.toUpperCase() === activeColor;
        swatch.setAttribute('aria-pressed', String(active));
        swatch.disabled = disabledNow || !indices.length;
        if (disabledNow && lockTitle) swatch.title = lockTitle;
      }
      clearBtn.disabled = disabledNow || !anyColor;
      if (disabledNow && lockTitle) clearBtn.title = lockTitle;
    };
    sync(validIndices);
    return { block, swatches, clearBtn, sync };
  }

  _selectedTargetIndices() {
    const state = this.editor.state;
    const boxes = state?.boxes ?? [];
    if (!boxes.length) return [];
    const selIds = this.editor.selectedIds;
    if (selIds?.size > 1) {
      return boxes.map((_, i) => i).filter((i) => selIds.has(boxes[i].id));
    }
    const selIdx = this.editor.selected ?? -1;
    return selIdx >= 0 && selIdx < boxes.length ? [selIdx] : [];
  }

  _syncCtxMoreMenu() {
    if (!this._ctxMoreMenuItems || this._activePopover?.key !== 'ctx-more') return;
    for (const { item, btn } of this._ctxMoreMenuItems) {
      setText(item, btn.textContent ?? '');
      item.disabled = Boolean(btn.disabled);
      item.title = btn.title ?? '';
      if (btn.dataset?.action) item.dataset.action = btn.dataset.action;
    }
    this._ctxMoreColorSync?.(this._selectedTargetIndices());
  }

  _openCtxMoreMenu({ focus = 'first' } = {}) {
    const specs = this._secondaryBarSpecs();
    const menuItems = [];
    const pairs = [];
    this._openAnchoredPopover('ctx-more', this._ctxMoreBtn, (pop) => {
      for (const spec of specs) {
        if (spec.sepBefore) {
          const sep = el('div', 'h3cet-ctx-more-sep');
          sep.setAttribute('role', 'separator');
          pop.append(sep);
        }
        const row = el('button', `h3cet-menu-row${spec.danger ? ' is-danger' : ''}`);
        row.type = 'button';
        row.setAttribute('role', 'menuitem');
        setText(row, spec.btn.textContent ?? '');
        row.disabled = Boolean(spec.btn.disabled);
        row.title = spec.btn.title ?? '';
        if (spec.btn.dataset?.action) row.dataset.action = spec.btn.dataset.action;
        row.addEventListener('click', (e) => {
          e.stopPropagation();
          if (row.disabled) return;
          spec.run();
        });
        menuItems.push(row);
        pairs.push({ item: row, btn: spec.btn });
        pop.append(row);
      }
      const colorSep = el('div', 'h3cet-ctx-more-sep');
      colorSep.setAttribute('role', 'separator');
      pop.append(colorSep);
      const colorControls = this._buildColorSwatchBlock(this._selectedTargetIndices(), {
        onApplied: () => this._closeSubPopover({ restoreFocus: true }),
      });
      this._ctxMoreColorSync = colorControls.sync;
      pop.append(colorControls.block);
      this._ctxMoreMenuItems = pairs;
    }, {
      className: 'h3cet-sec-menu h3cet-ctx-more-menu',
      align: 'right',
      role: 'menu',
      ariaLabel: 'More clip actions',
      onMount: (pop) => {
        const enabled = menuItems.filter((item) => !item.disabled && !item.hidden);
        const initialFocus = focus === 'last'
          ? (enabled[enabled.length - 1] ?? null)
          : (enabled[0] ?? null);
        const handle = bindMenuPopover({
          menu: pop,
          trigger: this._ctxMoreBtn,
          items: menuItems,
          itemRole: 'menuitem',
          label: 'More clip actions',
          initialFocus,
          onClose: ({ restoreFocus } = {}) => this._closeSubPopover({ restoreFocus }),
        });
        return {
          destroy: (opts) => {
            this._ctxMoreMenuItems = null;
            this._ctxMoreColorSync = null;
            handle.destroy(opts);
          },
        };
      },
    });
  }

  _openClipContextMenu(idx, card, event) {
    const editor = this.editor;
    const state = editor?.state;
    const box = state?.boxes?.[idx];
    if (!box) return;
    if (!editor.selectedIds?.has(box.id)) {
      editor.selectClip(idx, {});
    }
    const targetIndices = (editor.selectedIds?.size > 1 && editor.selectedIds.has(box.id))
      ? state.boxes.map((_, i) => i).filter((i) => editor.selectedIds.has(state.boxes[i].id))
      : [idx];
    const readOnly = (editor.readOnly?.length ?? 0) > 0;
    const status = editor.statusOf?.(box) ?? null;
    const stName = status?.status ?? 'pending';
    const isRendered = editor.isClipRendered ? editor.isClipRendered(idx) : (stName === 'done' || stName === 'outdated');
    const menuItems = [];
    this._openAnchoredPopover(`clip-ctx:${box.id}`, card, (pop) => {
      pop.dataset.clipCtxMenu = '1';
      pop.dataset.clipIndex = String(idx);
      const colorControls = this._buildColorSwatchBlock(targetIndices, {
        onApplied: () => this._closeSubPopover({ restoreFocus: true }),
      });
      pop.append(colorControls.block);

      if (!readOnly && isRendered) {
        const ctxFrames = editor.host?.context?.() ?? 39;
        const headElig = canGenerativeExtend(state, idx, 'head', { contextFrames: ctxFrames });
        const tailElig = canGenerativeExtend(state, idx, 'tail', { contextFrames: ctxFrames });
        const addItem = (label, action, { disabled = false, title = '', danger = false, sepBefore = false, run }) => {
          if (sepBefore) {
            const sep = el('div', 'h3cet-ctx-more-sep');
            sep.setAttribute('role', 'separator');
            pop.append(sep);
          }
          const row = el('button', `h3cet-menu-row${danger ? ' is-danger' : ''}`, label);
          row.type = 'button';
          row.setAttribute('role', 'menuitem');
          row.dataset.action = action;
          row.disabled = disabled;
          if (title) row.title = title;
          row.addEventListener('click', (e) => {
            e.stopPropagation();
            if (row.disabled) return;
            run();
          });
          menuItems.push(row);
          pop.append(row);
        };

        const trackLocked = tracks.isBoxOnLockedTrack(state, box);
        const trackLockedMessage = trackLocked ? tracks.trackLockedMessage(state, box.track) : '';
        addItem('Extend Head…', 'extend-head', {
          sepBefore: true,
          disabled: readOnly || trackLocked || !headElig.allowed,
          title: formatExtendButtonTooltip('head', headElig, { readOnly, trackLocked, trackLockedMessage }),
          run: () => {
            this._closeSubPopover();
            this._openExtendPopover(idx, 'head', card);
          },
        });
        addItem('Extend Tail…', 'extend-tail', {
          disabled: readOnly || trackLocked || !tailElig.allowed,
          title: formatExtendButtonTooltip('tail', tailElig, { readOnly, trackLocked, trackLockedMessage }),
          run: () => {
            this._closeSubPopover();
            this._openExtendPopover(idx, 'tail', card);
          },
        });
        addItem('Edit clip', 'edit-clip', {
          sepBefore: true,
          run: () => {
            this._closeSubPopover();
            this.openClipComposer(idx, null, this._promptNodes.get(box.id)?.cell ?? card);
          },
        });
        addItem('Duplicate clip', 'duplicate-clip', {
          run: () => {
            this._closeSubPopover({ restoreFocus: true });
            editor.select(idx);
            editor.duplicate();
          },
        });
        addItem('Delete clip', 'delete-clip', {
          danger: true,
          run: () => {
            this._closeSubPopover({ restoreFocus: true });
            editor.select(idx);
            editor.remove();
          },
        });
      }
    }, {
      className: 'h3cet-sec-menu h3cet-clip-ctx-menu',
      align: 'left',
      role: 'menu',
      ariaLabel: `Clip ${idx + 1} actions`,
      onMount: (pop) => (menuItems.length
        ? bindMenuPopover({
            menu: pop,
            trigger: card,
            items: menuItems,
            itemRole: 'menuitem',
            label: `Clip ${idx + 1} actions`,
            onClose: ({ restoreFocus } = {}) => this._closeSubPopover({ restoreFocus }),
          })
        : null),
    });
  }

  _renderControlBar(state, selIdx, activeBox) {
    for (const [mode, btn] of Object.entries(this._connButtons)) {
      const on = this._connMode === mode;
      btn.classList.toggle('is-active', on);
      btn.setAttribute('aria-pressed', String(on));
    }

    const editor = this.editor;
    const readOnly = (editor.readOnly?.length ?? 0) > 0;
    if (readOnly && this._trimMode) {
      this.setTrimMode(false);
    } else {
      this._syncTrimModeButton();
    }
    const hasSel = Boolean(activeBox && selIdx != null);
    const layer = hasSel ? (editor.pickedLayer?.() ?? null) : null;
    const takes = (hasSel && !layer) ? this._clipTakes(activeBox) : [];
    const hasTakes = takes.length > 1;
    let selIndices = [];
    let multiCount = 0;
    let tagText = '';
    if (hasSel) {
      const selIds = editor.selectedIds ?? new Set();
      selIndices = state.boxes.map((b, i) => (selIds.has(b.id) ? i : -1)).filter((i) => i >= 0);
      multiCount = selIndices.length > 1 ? selIndices.length : 0;
      tagText = multiCount
        ? `${multiCount} clips`
        : layer
          ? `Clip ${selIdx + 1} · ${videosOf(state, selIdx).find((v) => v.id === layer.id)?.label ?? layer.id}`
          : `Clip ${selIdx + 1}`;
    }
    const overflowKey = hasSel ? `${tagText}|${multiCount}|${hasTakes ? takes.length : 0}` : '';
    if (!hasSel || (this._compactOverflowKey && this._compactOverflowKey !== overflowKey)) {
      this._compactOverflowWidth = 0;
      this._compactOverflowKey = '';
    }
    let compact = this._isCompactControlBar(hasTakes);
    this._lastCompactBar = compact;
    this.controlBar.classList.toggle('is-compact', compact);
    let bannerVisible = false;

    const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
    const secondaryInlineBtns = [
      this._ctxDisableBtn,
      this._ctxDupBtn,
      this._ctxCopyAttrsBtn,
      this._ctxPasteAttrsBtn,
      this._ctxRenderSelBtn,
      this._ctxDelBtn,
    ];
    const focusOnSecondaryInline = Boolean(activeEl && secondaryInlineBtns.includes(activeEl));
    const focusOnMoreBtn = Boolean(activeEl && activeEl === this._ctxMoreBtn);
    const focusInMorePopover = Boolean(
      activeEl && this._activePopover?.key === 'ctx-more' && this._activePopover.el?.contains?.(activeEl),
    );

    for (const node of [this._ctxClipTag, this._ctxEditBtn, this._ctxMoveGroup, this._ctxAddVidBtn, this._ctxDeselBtn]) {
      node.hidden = !hasSel;
    }
    for (const node of secondaryInlineBtns) {
      node.hidden = !hasSel || compact;
    }
    this._ctxMoreBtn.hidden = !hasSel || !compact;
    this._ctxTakeGroup.hidden = true;

    if (multiCount > 1) {
      if (this._composerEl) this.closeComposer({ restoreFocus: false });
      const drawerId = editor.bulkInspector?.root?.id || this.bulkDrawerHost?.id || '';
      setText(this._ctxEditLbl, 'Bulk Edit');
      this._ctxEditBtn.title = 'Toggle Bulk Inspector drawer for selected clips';
      this._ctxEditBtn.dataset.action = 'toggle-bulk-drawer';
      this._ctxEditBtn.classList.toggle('is-active', this._bulkDrawerOpen);
      this._ctxEditBtn.setAttribute('aria-expanded', String(this._bulkDrawerOpen));
      if (drawerId) this._ctxEditBtn.setAttribute('aria-controls', drawerId);
      if (this._bulkDrawerOpen && editor.bulkInspector) {
        editor.bulkInspector.mountDrawer(this.bulkDrawerHost, { open: true });
        editor.bulkInspector.render();
      }
    } else {
      if (this._bulkDrawerOpen || (this.bulkDrawerHost && !this.bulkDrawerHost.hidden)) {
        this.setBulkDrawerOpen(false, { restoreFocus: true });
      }
      setText(this._ctxEditLbl, 'Edit');
      this._ctxEditBtn.title = 'Open floating prompt & clip settings composer';
      this._ctxEditBtn.dataset.action = 'open-composer';
      this._ctxEditBtn.classList.remove('is-active');
      this._ctxEditBtn.removeAttribute('aria-expanded');
      this._ctxEditBtn.removeAttribute('aria-controls');
    }

    if (hasSel) {
      setText(this._ctxClipTag, tagText);
      const moveIndices = multiCount ? selIndices : [selIdx];
      const bounds = tracks.moveBounds(state, moveIndices, this._renderIndex?.trackIndex ?? null);
      this._ctxMoveLeft.disabled = readOnly || !bounds.canMoveEarlier;
      this._ctxMoveRight.disabled = readOnly || !bounds.canMoveLater;
      setText(this._ctxDupBtn, multiCount ? `Duplicate (${multiCount})` : 'Duplicate');
      setText(this._ctxDelBtn, multiCount ? `Delete (${multiCount})` : 'Delete');
      const draftsBlocked = Boolean(editor.promptForm?.hasDrafts?.());
      const targetIndices = multiCount ? selIndices : [selIdx];
      const allDisabled = targetIndices.length > 0 && targetIndices.every((i) => model.clipDisabled(state.boxes[i]));
      const someDisabled = targetIndices.some((i) => model.clipDisabled(state.boxes[i]));
      this._lastDisableMultiCount = multiCount;
      setText(
        this._ctxDisableBtn,
        allDisabled
          ? (multiCount ? `Enable (${multiCount})` : 'Enable')
          : (multiCount ? `Disable (${multiCount})` : 'Disable'),
      );
      this._ctxDisableBtn.setAttribute('aria-pressed', allDisabled ? 'true' : (someDisabled ? 'mixed' : 'false'));
      this._ctxDisableBtn.classList.toggle('is-active', allDisabled);
      this._ctxDisableBtn.disabled = readOnly || draftsBlocked;
      this._syncDisableButtonTitle(allDisabled, multiCount);
      this._ctxCopyAttrsBtn.disabled = false;
      this._ctxPasteAttrsBtn.disabled = readOnly || draftsBlocked || !editor.attributeClipboard;
      this._ctxRenderSelBtn.disabled = readOnly || draftsBlocked || Boolean(editor.batchBusy) || Boolean(editor.queuing)
        || Boolean(editor.host?.feeding?.()) || editor.host?.hasVideo?.() === false;

      if (hasTakes) {
        const viewIdx = this._previewTake?.boxId === activeBox.id
          ? Math.max(0, Math.min(takes.length - 1, this._previewTake.index))
          : 0;
        this._ctxTakeGroup.hidden = false;
        this._ctxTakePrev.disabled = viewIdx <= 0;
        this._ctxTakeNext.disabled = viewIdx >= takes.length - 1;
        setText(this._ctxTakeLbl, `Take ${viewIdx + 1} of ${takes.length}`);
        const composerShowsDecide = Boolean(
          this._composerEl && this._composerTarget?.kind === 'clip'
          && this._composerTarget.boxId === activeBox.id && !this._composerTarget.layerId,
        );
        if (viewIdx > 0 && takes[viewIdx] && !composerShowsDecide) {
          bannerVisible = true;
          this._renderTakeBanner(activeBox, takes[viewIdx], viewIdx, takes.length, readOnly);
        }
      }

      const multiAddVidBlocked = multiCount ? 'Select a single clip to add an alternate video layer' : '';
      const addVidBlocked = multiAddVidBlocked || editor.addVideoBlocked?.(selIdx) || '';
      this._ctxAddVidBtn.title = addVidBlocked || 'Add an alternate video layer to this clip';
      this._ctxAddVidBtn.disabled = readOnly || Boolean(addVidBlocked);
      this._ctxDupBtn.disabled = readOnly;
      this._ctxDelBtn.disabled = readOnly || state.boxes.length <= 1;
    }

    this._ctxAddClipBtn.disabled = readOnly;
    const badgeDisabled = readOnly || Boolean(editor.promptForm?.hasDrafts?.());
    for (const badge of this.root?.querySelectorAll?.('button.h3cet-thumb-badge.is-disabled') ?? []) {
      badge.disabled = badgeDisabled;
    }

    if (!compact && hasSel && this.controlBar?.clientWidth > 0 && this.controlBar.scrollWidth > this.controlBar.clientWidth) {
      this._compactOverflowWidth = this.controlBar.scrollWidth + COMPACT_OVERFLOW_HYSTERESIS;
      this._compactOverflowKey = overflowKey;
      compact = true;
      this._lastCompactBar = true;
      this.controlBar.classList.toggle('is-compact', true);
      for (const node of secondaryInlineBtns) node.hidden = true;
      this._ctxMoreBtn.hidden = false;
    }

    if (this._activePopover?.key === 'ctx-more') {
      if (!hasSel || !compact) {
        this._closeSubPopover({ restoreFocus: false });
      } else {
        this._syncCtxMoreMenu();
      }
    }

    if ((focusInMorePopover && (!hasSel || !compact)) || (focusOnMoreBtn && this._ctxMoreBtn.hidden)) {
      const nextFocus = [this._ctxCopyAttrsBtn, this._ctxDisableBtn, this._ctxEditBtn, this._ctxAddClipBtn]
        .find((btn) => btn && !btn.hidden && !btn.disabled);
      nextFocus?.focus?.();
    } else if (focusOnMoreBtn && !this._ctxMoreBtn.hidden && typeof document !== 'undefined' && document.activeElement !== this._ctxMoreBtn) {
      this._ctxMoreBtn.focus?.();
    } else if (focusOnSecondaryInline && activeEl.hidden) {
      const nextFocus = [this._ctxMoreBtn, this._ctxEditBtn, this._ctxAddClipBtn]
        .find((btn) => btn && !btn.hidden && !btn.disabled);
      nextFocus?.focus?.();
    }
    this.takeBanner.hidden = !bannerVisible;
    if (!bannerVisible && this.takeBanner.childNodes.length) this.takeBanner.replaceChildren();
  }

  _restorePreviewTakeThumb() {
    if (!this._previewTake?.origSrc || !this._previewTake?.boxId) return;
    const entry = this._videoNodes.get(this._previewTake.boxId);
    const img = entry?.thumb?.querySelector?.('img');
    if (img && img.getAttribute('src') !== this._previewTake.origSrc) {
      img.setAttribute('src', this._previewTake.origSrc);
    }
  }

  _stepTake(box, takes, nextIdx) {
    const idx = Math.max(0, Math.min(takes.length - 1, nextIdx));
    if (this.editor?.takes) {
      this.editor.takes.shownBox = box.id;
      if (this.editor.takes.boxSection) {
        this.editor.takes.boxSection.confirm = null;
        if (this.editor.takes.boxSection.note?.box === box.id) this.editor.takes.boxSection.note = null;
      }
    }
    if (idx === 0) {
      this._restorePreviewTakeThumb();
      this._previewTake = null;
    } else {
      const entry = this._videoNodes.get(box.id);
      const img = entry?.thumb?.querySelector?.('img');
      const origSrc = this._previewTake?.boxId === box.id
        ? this._previewTake.origSrc
        : (img?.getAttribute('src') || img?.dataset?.src || null);
      this._previewTake = { boxId: box.id, index: idx, origSrc };
      const take = takes[idx];
      const takeThumbUrl = this._resolveThumbUrl(take?.thumb);
      if (img && takeThumbUrl) img.setAttribute('src', takeThumbUrl);
    }
    if (this._playingBoxId === box.id && this._inlineVideoEl) {
      const spanItem = this._spans?.boxSpans?.[box.id] ?? null;
      const entry = this._videoNodes.get(box.id);
      const activeLayerId = this._playingLayerId ?? null;
      const st = this.editor?.statusOf?.(box);
      const activeTakeFile = idx === 0
        ? (st?.stack?.file ?? st?.video?.file)
        : takes[idx]?.video;
      this._stopInlineVideo();
      if (activeTakeFile && spanItem && entry && typeof this.editor?.host?.viewUrl === 'function') {
        this._playClip(spanItem, entry.card, entry.thumb, activeLayerId);
      }
    }
    this._renderControlBar(this.editor.state, this._activeClipIndex(), this._activeBox());
    if (this._composerTarget?.kind === 'clip' && this._composerTarget.boxId === box.id && this._composerEl) {
      this._renderComposer();
    }
  }

  _takeSectionConfirm(take) {
    const sec = this.editor?.takes?.boxSection;
    if (!sec?.confirm) return null;
    if (sec.confirm.take && take?.folder && sec.confirm.take !== take.folder) return null;
    return sec.confirm;
  }

  _syncTakesShownBox(box) {
    const editor = this.editor;
    if (!editor?.takes || !box) return;
    const idx = editor.state?.boxes?.findIndex((b) => b.id === box.id) ?? -1;
    if (idx >= 0 && editor.selected !== idx) editor.select(idx);
    if (editor.takes.shownBox !== box.id) {
      editor.takes.shownBox = box.id;
      if (editor.takes.boxSection) editor.takes.boxSection.confirm = editor.takes.boxSection.note = null;
    }
  }

  async _triggerUseTake(box, take) {
    const editor = this.editor;
    const sec = editor?.takes?.boxSection;
    if (!sec || editor.readOnly?.length) return;
    this._syncTakesShownBox(box);
    await editor.takes.askUse(sec, take);
    if (sec.confirm) {
      this._renderControlBar(editor.state, this._activeClipIndex(), this._activeBox());
      if (this._composerEl && this._composerTarget?.boxId === box.id) this._renderComposer();
      return;
    }
    this._restorePreviewTakeThumb();
    this._previewTake = null;
    this.render();
  }

  async _triggerDeleteTake(box, take) {
    const editor = this.editor;
    const sec = editor?.takes?.boxSection;
    if (!sec || editor.readOnly?.length || editor.host?.projectAttached === true) return;
    this._syncTakesShownBox(box);
    await editor.takes.remove(sec, { scope: 'take', take: take.folder });
    this._renderControlBar(editor.state, this._activeClipIndex(), this._activeBox());
    if (this._composerEl && this._composerTarget?.boxId === box.id) this._renderComposer();
  }

  async _confirmTakeAction(box, confirm) {
    const editor = this.editor;
    const sec = editor?.takes?.boxSection;
    if (!confirm || editor.readOnly?.length) return;
    if (this._playingBoxId === box.id) this._stopInlineVideo();
    await confirm.go();
    if (sec) sec.confirm = null;
    this._restorePreviewTakeThumb();
    this._previewTake = null;
    this.render();
  }

  _cancelTakeConfirm(box) {
    const sec = this.editor?.takes?.boxSection;
    if (sec) sec.confirm = null;
    this._renderControlBar(this.editor.state, this._activeClipIndex(), this._activeBox());
    if (this._composerEl && this._composerTarget?.boxId === box.id) this._renderComposer();
  }

  _renderTakeBanner(box, take, viewIdx, total, readOnly) {
    const editor = this.editor;
    const sec = editor?.takes?.boxSection;
    const confirm = this._takeSectionConfirm(take);
    const note = sec?.note?.box === box.id ? sec.note : null;

    if (confirm) {
      const msg = el('span', 'h3cet-take-banner-msg', confirm.text);
      const isDel = /delete/i.test(confirm.label || '');
      const goBtn = el('button', `h3cet-btn ${isDel ? 'is-danger' : 'is-primary'}`, confirm.label || 'Confirm');
      goBtn.type = 'button';
      goBtn.dataset.action = 'confirm-take';
      goBtn.disabled = readOnly;
      goBtn.addEventListener('click', (e) => { e.stopPropagation(); this._confirmTakeAction(box, confirm); });
      const cancelBtn = el('button', 'h3cet-btn', 'Cancel');
      cancelBtn.type = 'button';
      cancelBtn.dataset.action = 'cancel-take-confirm';
      cancelBtn.addEventListener('click', (e) => { e.stopPropagation(); this._cancelTakeConfirm(box); });
      this.takeBanner.replaceChildren(msg, goBtn, cancelBtn);
      return;
    }

    const msgText = note?.text
      ? note.text
      : `Previewing Take ${viewIdx + 1} of ${total}${take.seed != null ? ` (seed ${take.seed})` : ''} — not active`;
    const msg = el('span', 'h3cet-take-banner-msg', msgText);
    const useBtn = el('button', 'h3cet-btn is-primary', 'Use this take');
    useBtn.type = 'button';
    useBtn.disabled = readOnly || take.usable === false;
    useBtn.title = take.usable === false ? (take.why || 'This take cannot be used') : 'Make this take active on the clip';
    useBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      this._triggerUseTake(box, take);
    });
    const delBtn = el('button', 'h3cet-btn is-danger', 'Delete take');
    delBtn.type = 'button';
    delBtn.disabled = readOnly || editor.host?.projectAttached === true;
    delBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      this._triggerDeleteTake(box, take);
    });
    const backBtn = el('button', 'h3cet-btn', 'Back to active');
    backBtn.type = 'button';
    backBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      this._stepTake(box, this._clipTakes(box), 0);
    });
    this.takeBanner.replaceChildren(msg, useBtn, delBtn, backBtn);
  }

  _renderRuler(spans, layout) {
    // 1. Bridges + active [In, Out] range (in dedicated bg layer)
    const bgNodes = [];
    for (const br of spans.items) {
      if (br.kind !== 'bridge') continue;
      const g = layout.geom[br.id];
      const band = el('div', 'h3cet-ruler-bridge');
      band.dataset.rk = `br:${br.id}`;
      band.style.left = `${TRACK_PAD_X + g.x}px`;
      band.style.width = `${g.w}px`;
      bgNodes.push(band);
    }
    const editor = this.editor;
    const readOnly = (editor?.readOnly?.length ?? 0) > 0;
    const getTotalFrames = () => Math.max(0, this._spans?.baseFrames ?? model.totalFrames(editor?.state));
    const bindRangeSlider = (node, bound) => attachAccessibleSlider(node, {
      handleKey: bound === 'in' ? 'expanded-range-in' : 'expanded-range-out',
      label: bound === 'in' ? 'Range In' : 'Range Out',
      hintKind: 'range',
      isDisabled: () => (editor?.readOnly?.length ?? 0) > 0 || this._hasPromptDrafts(editor),
      getMin: () => (bound === 'out' && Number.isFinite(editor?.rangeIn)
        ? Math.min(getTotalFrames(), editor.rangeIn + 1)
        : 0),
      getMax: () => (bound === 'in' && Number.isFinite(editor?.rangeOut)
        ? Math.max(0, editor.rangeOut - 1)
        : getTotalFrames()),
      getValue: () => (bound === 'in'
        ? (Number.isFinite(editor?.rangeIn) ? editor.rangeIn : 0)
        : (Number.isFinite(editor?.rangeOut) ? editor.rangeOut : getTotalFrames())),
      step: 1,
      coarseStep: 10,
      formatValue: (v) => `${bound === 'in' ? 'In' : 'Out'} ${formatFrameTime(v, model.FPS)}`,
      onChange: (next) => {
        if (bound === 'in') editor?.setRangeIn?.(next);
        else editor?.setRangeOut?.(next);
        if (this.active && editor?.expandedTimeline !== this) this.render();
      },
    });
    const range = editor?.activeRange?.();
    if (range) {
      const leftX = this._baseFrameToTrackX(range.inFrame);
      const rightX = this._baseFrameToTrackX(range.outFrame);
      if (rightX > leftX) {
        const band = el('div', 'h3cet-ruler-range');
        band.dataset.rk = 'range';
        band.dataset.rangeIn = String(range.inFrame);
        band.dataset.rangeOut = String(range.outFrame);
        band.style.left = `${leftX}px`;
        band.style.width = `${rightX - leftX}px`;
        band.title = `Range f${range.inFrame}–f${range.outFrame}`;
        bgNodes.push(band);

        const cls = editor?.classifyActiveRange?.(range);
        if (cls) {
          const bracket = el('div', `h3cet-range-bracket${cls.kind === 'seam' ? ' seam' : ''}`);
          bracket.dataset.rk = 'range-bracket';
          bracket.dataset.rangeIn = String(range.inFrame);
          bracket.dataset.rangeOut = String(range.outFrame);
          bracket.setAttribute('aria-label', `Range ${range.inFrame}-${range.outFrame}`);
          bracket.style.left = `${leftX}px`;
          bracket.style.width = `${rightX - leftX}px`;
          if (cls.kind === 'seam') {
            bracket.title = RANGE_EDIT_COPY.crossCutBracketTooltip(cls.beforeIndex + 1, cls.afterIndex + 1);
          } else if (cls.kind === 'clip') {
            bracket.title = `Clip ${cls.boxIndex + 1} chunk [f${cls.localIn}–f${cls.localOut}]`;
          }
          bgNodes.push(bracket);

          if (cls.kind === 'clip') {
            const win = editor?.snappedWindowForRange?.(cls);
            const box = editor?.state?.boxes?.[cls.boxIndex];
            if (win && box) {
              const clipStart = tracks.startFrame(editor.state, box.id);
              const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
              const rendered = model.renderedFrames(editor.state, cls.boxIndex);
              const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
              const snapGlobalStart = clipStart + Math.max(0, Math.min(tOut - tIn, win.snapped_start - tIn));
              const snapGlobalEnd = clipStart + Math.max(0, Math.min(tOut - tIn, win.snapped_end - tIn));
              const label = `Snapped H3 17f window: f${win.snapped_start}–f${win.snapped_end} (${win.snapped_end - win.snapped_start}f)`;
              for (const [edge, globalPos, localPos] of [
                ['start', snapGlobalStart, win.snapped_start],
                ['end', snapGlobalEnd, win.snapped_end],
              ]) {
                const tick = el('div', `h3cet-snapped-tick ${edge}`);
                tick.dataset.rk = `snapped-tick-${edge}`;
                tick.dataset.frame = String(localPos);
                tick.setAttribute('aria-label', `Snapped ${edge} ${localPos}`);
                tick.style.left = `${this._baseFrameToTrackX(globalPos)}px`;
                tick.title = label;
                bgNodes.push(tick);
              }
            }
          }
        }

        for (const [bound, frameVal, xPos] of [
          ['in', range.inFrame, leftX],
          ['out', range.outFrame, rightX],
        ]) {
          const handle = el('div', `h3cet-range-handle ${bound}`);
          handle.dataset.rk = `range-handle-${bound}`;
          handle.dataset.rangeHandle = bound;
          handle.dataset.frame = String(frameVal);
          handle.title = `Drag or use Arrow keys to adjust Range ${bound === 'in' ? 'In' : 'Out'} (f${frameVal}; Alt drags freely)`;
          handle.style.left = `${xPos}px`;
          if (!readOnly) {
            handle.addEventListener('pointerdown', (e) => this._rangeHandleDragStart(e, bound, band));
          }
          bindRangeSlider(handle, bound);
          bgNodes.push(handle);
        }
      }
    } else if (Number.isFinite(editor?.rangeIn)) {
      const edge = el('div', 'h3cet-ruler-edge is-in');
      edge.dataset.rk = 'range-edge-in';
      edge.dataset.rangeEdge = 'in';
      edge.dataset.frame = String(editor.rangeIn);
      edge.style.left = `${this._baseFrameToTrackX(editor.rangeIn)}px`;
      edge.title = `In f${editor.rangeIn} — drag or use Arrow keys to adjust`;
      if (!readOnly) {
        edge.addEventListener('pointerdown', (e) => this._rangeHandleDragStart(e, 'in', edge));
      }
      bindRangeSlider(edge, 'in');
      bgNodes.push(edge);
    } else if (Number.isFinite(editor?.rangeOut)) {
      const edge = el('div', 'h3cet-ruler-edge is-out');
      edge.dataset.rk = 'range-edge-out';
      edge.dataset.rangeEdge = 'out';
      edge.dataset.frame = String(editor.rangeOut);
      edge.style.left = `${this._baseFrameToTrackX(editor.rangeOut)}px`;
      edge.title = `Out f${editor.rangeOut} — drag or use Arrow keys to adjust`;
      if (!readOnly) {
        edge.addEventListener('pointerdown', (e) => this._rangeHandleDragStart(e, 'out', edge));
      }
      bindRangeSlider(edge, 'out');
      bgNodes.push(edge);
    }
    preserveHandleFocus(this.rulerBgLayer, () => {
      replaceChanged(this.rulerBgLayer, bgNodes, (node) => node.dataset?.rk ?? node.className);
    });

    // 2. Timeline markers (M) — live lookup by marker.id so edited frames/labels never go stale!
    const markerNodes = [];
    const maxMarkerFrame = Math.max(0, Math.round(spans.baseFrames || model.totalFrames(this.editor?.state)) - 1);
    for (const marker of this.editor?.state?.markers ?? []) {
      const clampedFrame = Math.max(0, Math.min(maxMarkerFrame, Math.round(Number(marker.frame) || 0)));
      const pin = el('button', 'h3cet-marker');
      pin.type = 'button';
      pin.dataset.rk = `mk:${marker.id}`;
      pin.dataset.markerId = marker.id;
      pin.dataset.frame = String(clampedFrame);
      pin.setAttribute('aria-label', `Marker ${marker.label || marker.id} at frame ${clampedFrame}`);
      const notesSuffix = marker.notes ? `\n${marker.notes}` : '';
      pin.title = `${marker.label || 'Marker'} · f${clampedFrame} (${model.seconds(clampedFrame)} s) — click to seek, double-click to edit, Alt+click to delete${notesSuffix}`;
      pin.style.left = `${this._baseFrameToTrackX(clampedFrame)}px`;
      pin.style.setProperty?.('--h3cet-marker-color', marker.color || model.DEFAULT_MARKER_COLOR);
      const markerId = marker.id;
      pin.addEventListener('pointerdown', (e) => e.stopPropagation());
      pin.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        const live = (this.editor?.state?.markers ?? []).find((m) => m.id === markerId);
        if (!live) return;
        if (e.altKey) {
          this.editor?.removeMarkerById?.(live.id);
          return;
        }
        const limit = Math.max(0, model.totalFrames(this.editor?.state) - 1);
        const targetFrame = Math.max(0, Math.min(limit, Math.round(Number(live.frame) || 0)));
        this.editor?.setPlayhead?.(targetFrame);
        this.root.dispatchEvent(new CustomEvent('h3c-seek', { bubbles: true, detail: { frame: targetFrame } }));
      });
      pin.addEventListener('dblclick', (e) => {
        e.preventDefault();
        e.stopPropagation();
        const live = (this.editor?.state?.markers ?? []).find((m) => m.id === markerId);
        if (live) this.editor?.openMarkerPopover?.(live.id, { anchorEl: pin });
      });
      markerNodes.push(pin);
    }
    replaceChanged(this.rulerMarkerLayer, markerNodes, (node) => node.dataset?.rk ?? '');

    // 3. Pooled Ruler Ticks — 0 childList adds/removes on zoom after initial high-water mark!
    const totalSec = Math.floor(spans.totalFrames / model.FPS);
    const pxPerSec = spans.totalFrames > 0 ? layout.contentW / (spans.totalFrames / model.FPS) : 40;
    const step = pxPerSec >= 75 ? 1 : pxPerSec >= 34 ? 2 : pxPerSec >= 18 ? 4 : 8;
    let used = 0;
    for (let s = 0; s <= totalSec; s += 1) {
      const major = s % step === 0;
      if (!major && pxPerSec < 16) continue;
      let rec = this._tickPool[used];
      if (!rec) {
        const tick = el('div', 'h3cet-tick');
        const lbl = el('span', 'h3cet-tick-lbl', ' ');
        tick.append(lbl);
        this.rulerTickLayer.append(tick);
        rec = { tick, lbl };
        this._tickPool.push(rec);
      }
      rec.tick.hidden = false;
      rec.tick.classList.toggle('major', major);
      rec.tick.style.left = `${this._secToTrackX(s)}px`;
      rec.lbl.hidden = !major;
      if (major) setText(rec.lbl, `${s}s`);
      used += 1;
    }
    for (let i = used; i < this._tickPool.length; i += 1) {
      this._tickPool[i].tick.hidden = true;
    }
    if (this.emptyLanesEl?.style?.setProperty) {
      const gridStep = Math.max(56, Math.min(220, Math.round(pxPerSec * step)));
      this.emptyLanesEl.style.setProperty('--h3cet-grid-step', `${gridStep}px`);
    }
    this.playheadCap.hidden = this._playheadFrame == null;
  }

  _renderVideoAndSeams(state, spans, layout, selIdx, rememberedMap, connected, renderIndex) {
    const editor = this.editor;
    const readOnly = (editor.readOnly?.length ?? 0) > 0;
    const bridgeCount = spans.items.filter((it) => it.kind === 'bridge').length;
    setText(this.videoRailSub, bridgeCount ? `${state.boxes.length} + ${bridgeCount}b` : `${state.boxes.length}`);

    // Structural signature intentionally EXCLUDES selIdx, layout.widths, and rememberedMap so clicking/zooming NEVER destroys DOM!
    const continuityReports = evaluateTimelineContinuity(state, editor.status, {
      stale: Boolean(editor.stale),
      trackIndex: renderIndex.trackIndex,
      isClipRendered: editor.isClipRendered ? (i) => editor.isClipRendered(i) : null,
    });
    const vTracks = spans.trackMode ? (state.tracks ?? []).filter((t) => t.type === 'video') : [];
    const structKey = JSON.stringify([
      spans.trackMode,
      readOnly,
      vTracks.map((t) => [t.id, t.name, t.locked === true]),
      continuityReports.map((r) => r.signature),
      spans.items.map((it) => {
        if (it.kind === 'bridge') {
          const targetBox = state.boxes[it.boxIndex];
          const cutTr = model.cutTransitionOf(state, it.boxIndex);
          return [
            'b', it.beforeBoxId, it.boxIndex, it.frames, it.mode, it.cameraLabel,
            it.track ?? '',
            targetBox ? model.joinKind(targetBox) : 'cut',
            model.cutTransitionBadgeLabel(cutTr),
            cutTr?.bypass === true,
            Boolean(cutTr && model.cutTransitionProblem(state, it.boxIndex)),
          ];
        }
        const st = editor.statusOf?.(it.box) ?? null;
        const cutTr = model.cutTransitionOf(state, it.index);
        return [
          'c', it.id, it.index, it.frames, it.joinKind, it.bridge?.bypass ?? null, Boolean(it.bridge),
          model.cutTransitionBadgeLabel(cutTr),
          cutTr?.bypass === true,
          Boolean(cutTr && model.cutTransitionProblem(state, it.index)),
          it.track ?? '',
          st?.status ?? '', Boolean(st?.thumb), Boolean(st?.video?.file),
          this._resolveThumbUrl(st?.thumb, it.box.first, connected) ?? '',
          model.isImported(state, it.index),
          model.isLoopClosing(state, it.index, renderIndex.trackIndex),
          it.box.patches?.length ?? 0,
          it.box.trim_in ?? 0, it.box.trim_out ?? null,
          it.box.speed ?? 1, it.box.reverse === true, it.box.audio_pitch_preserve !== false,
          it.box.disabled === true,
          model.clipColor(it.box),
          editor.played ? editor.played(it.index) : it.frames,
          (it.box.layers ?? []).map((l) => {
            const lst = editor.videoStatusOf?.(it.box, l.id) ?? null;
            return [
              l.id, l.seed ?? '',
              Boolean(lst?.video?.file),
              this._resolveThumbUrl(lst?.thumb ?? lst?.first_thumb, l.first, connected) ?? '',
            ];
          }),
          it.box.switch ?? null,
        ];
      }),
    ]);

    if (structKey === this._videoStructKey) {
      this._applyLayoutWidths(spans, layout);
      this._syncVideoSelectionClasses(state, selIdx, rememberedMap);
      this._syncLivePreviewDom();
      return;
    }
    this._videoStructKey = structKey;
    this._stopInlineVideo();
    this._videoNodes.clear();
    this._seamJoinPills.clear();
    this._vtrackBodies = [];

    const triggerCardSpace = (event, selectFn) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        selectFn(event);
        return;
      }
      if (event.key === ' ' || event.code === 'Space') {
        event.preventDefault();
        event.stopPropagation();
        selectFn(event);
        if (!this.toggleSelectedPlayback()) {
          this.root.dispatchEvent(new CustomEvent('h3c-transport-play', { bubbles: true, detail: {} }));
        }
      }
    };

    const buildBridgeCol = (it, w) => {
      const br = it.bridge;
      const col = el('div', 'h3cet-bridge-col h3cet-bridge-spacer');
      col.style.width = `${w}px`;
      col.dataset.bridgeSpacer = br.before;
      const box = el('button', 'h3cet-bridge-spacer-box');
      box.type = 'button';
      box.dataset.bridgeSpacerFor = br.before;
      box.title = `Inserted bridge before Clip ${it.boxIndex + 1} (+${model.seconds(it.frames)} s) — click to inspect in Bridges lane`;
      const pill = el('span', 'h3cet-bridge-spacer-pill', `+${model.seconds(it.frames)}s bridge`);
      const arrow = el('span', 'h3cet-bridge-spacer-arrow', '↓');
      arrow.setAttribute('aria-hidden', 'true');
      box.append(pill, arrow);
      setAccessibleLabel(box, { description: `Bridge spacer before Clip ${it.boxIndex + 1} (${model.seconds(it.frames)} s)` });
      const selectSpacer = (event) => {
        event.stopPropagation();
        this._closeSubPopover();
        this._calmDeselected = false;
        if (editor.selected !== it.boxIndex) editor.select(it.boxIndex);
        this._selectedBridgeBefore = br.before;
        this._updateVisualMemoryAndSelection();
      };
      const openFromSpacer = (event) => {
        selectSpacer(event);
        const anchor = this._bridgeNodes.get(br.before)?.card ?? box;
        this.openBridgeComposer(br.before, it.boxIndex, anchor);
      };
      box.addEventListener('click', openFromSpacer);
      box.addEventListener('keydown', (event) => triggerCardSpace(event, event.key === 'Enter' ? openFromSpacer : selectSpacer));
      col.append(box);
      this._videoNodes.set(it.id, { kind: 'bridge-spacer', col, card: box, before: br.before, boxIndex: it.boxIndex, bridge: br });
      return col;
    };

    const buildClipCol = (it, w) => {
      const box = it.box;
      const idx = it.index;
      const status = editor.statusOf?.(box) ?? null;
      const stName = status?.status ?? 'pending';
      const hasLayers = Boolean(box.layers?.length);
      const isRendered = editor.isClipRendered ? editor.isClipRendered(idx) : (stName === 'done' || stName === 'outdated');
      const renderedTotal = model.renderedFrames(state, idx);
      const isTrimmedLeft = Number.isInteger(box.trim_in) && box.trim_in > 0;
      const isTrimmedRight = Number.isInteger(box.trim_out) && box.trim_out < renderedTotal;

      const col = el('div', 'h3cet-clip-col');
      col.style.width = `${w}px`;

      const card = el('div', 'h3cet-clip-card');
      const isDisabled = model.clipDisabled(box);
      card.dataset.clipId = box.id;
      card.dataset.clipIndex = String(idx);
      card.dataset.disabled = isDisabled ? '1' : '0';
      const clipColor = model.clipColor(box);
      if (clipColor) {
        card.dataset.clipColor = clipColor;
        if (typeof card.style?.setProperty === 'function') card.style.setProperty('--h3c-clip-color', clipColor);
        else card.style['--h3c-clip-color'] = clipColor;
      }
      const matchSet = editor.timelineIndex?.getMatchSet?.() ?? null;
      const isDimmed = Boolean(matchSet && !matchSet.has(box.id));
      card.dataset.filterMatch = !matchSet ? '' : (isDimmed ? '0' : '1');
      card.classList.toggle('is-dimmed', isDimmed);
      card.classList.toggle('is-disabled', isDisabled);
      const selectBtn = el('button', 'h3cet-clip-select');
      selectBtn.type = 'button';
      const selectGroup = bindSelectableGroup({
        container: card,
        selectButton: selectBtn,
        label: isDisabled ? `Clip ${idx + 1} (disabled)` : `Clip ${idx + 1}`,
        buttonLabel: isDisabled ? `Select Clip ${idx + 1} (disabled)` : `Select Clip ${idx + 1}`,
        selected: false,
      });
      card.classList.toggle('is-trimmed-left', isTrimmedLeft);
      card.classList.toggle('is-trimmed-right', isTrimmedRight);

      const head = el('div', 'h3cet-clip-head');
      const numEl = el('span', 'h3cet-clip-num', hasLayers ? `${idx + 1} · main` : `${idx + 1}`);
      const durEl = el('span', 'h3cet-clip-dur', `${model.seconds(it.frames)} s`);
      const memBadge = el('span', 'h3cet-mem-badge');
      memBadge.hidden = true;
      head.append(el('span', `h3cet-dot ${stName}`), numEl, durEl);
      if (spans.trackMode && box.track) head.append(el('span', 'h3cet-track-tag', box.track));
      head.append(memBadge);
      const contPill = createContinuityBadge(continuityReports[idx], {
        variant: 'expanded',
        compact: w < 136,
        onNavigate: () => openClipContinuityPanel(editor, idx, { expandedTimeline: this }),
      });
      if (contPill) head.append(contPill);

      const thumb = el('div', 'h3cet-clip-thumb');
      const played = editor.played ? editor.played(idx) : it.frames;
      if (hasLayers) thumb.append(renderOnScreenBars(box, box.id, played));
      const thumbUrl = this._resolveThumbUrl(status?.thumb, box.first, connected);
      if (thumbUrl) {
        const img = el('img');
        img.dataset.src = thumbUrl;
        img.alt = `Clip ${idx + 1}`;
        img.draggable = false;
        thumb.append(img);
      } else {
        thumb.append(el('span', 'h3cet-thumb-empty', `Clip ${idx + 1}`));
      }

      const hasClipVideo = this._hasClipPlayableFile(status);
      const hoverPlay = el('div', 'h3cet-hover-play');
      const playBtn = el('button', 'h3cet-hover-play-btn');
      playBtn.type = 'button';
      playBtn.setAttribute('aria-label', `Play Clip ${idx + 1}`);
      playBtn.title = hasClipVideo ? `Play Clip ${idx + 1} inline` : `Select & seek Clip ${idx + 1}`;
      playBtn.append(icon('play'));
      playBtn.addEventListener('click', (event) => {
        event.stopPropagation();
        this._playClip(it, card, thumb);
      });
      hoverPlay.append(playBtn);

      if (hasClipVideo) {
        const bigBtn = el('button', 'h3cet-hover-play-btn');
        bigBtn.type = 'button';
        bigBtn.setAttribute('aria-label', `Watch Clip ${idx + 1} in Viewer`);
        bigBtn.title = 'Watch big in Viewer';
        bigBtn.append(icon('viewer'));
        bigBtn.addEventListener('click', (event) => {
          event.stopPropagation();
          this._stopInlineVideo();
          editor.select(idx);
          this._minimizeTo({ view: 'take' });
        });
        hoverPlay.append(bigBtn);
      }
      thumb.append(hoverPlay);

      if (stName === 'missing' && !readOnly && typeof editor.host?.importVideo === 'function') {
        const relink = el('button', 'h3cet-btn is-danger h3cet-relink-btn', 'Relink');
        relink.type = 'button';
        relink.addEventListener('click', (event) => {
          event.stopPropagation();
          editor.select(idx);
          editor.chooseImportVideos?.({ relinkIndex: idx });
        });
        thumb.append(relink);
      }

      const tags = el('div', 'h3cet-thumb-tags');
      if (isDisabled) {
        if (!readOnly) {
          const db = el('button', 'h3cet-thumb-badge is-disabled', 'Disabled');
          db.type = 'button';
          db.dataset.disabledBadge = box.id;
          db.disabled = Boolean(editor.promptForm?.hasDrafts?.());
          db.setAttribute('aria-label', `Re-enable Clip ${idx + 1}`);
          db.title = this._disabledBadgeTooltip();
          db.addEventListener('click', (event) => {
            event.stopPropagation();
            if (editor.readOnly?.length || editor.promptDraftsReady?.() === false) return;
            editor.setClipsDisabled?.([idx], false);
          });
          tags.append(db);
        } else {
          const db = el('span', 'h3cet-thumb-badge is-disabled', 'Disabled');
          db.dataset.disabledBadge = box.id;
          db.title = 'Clip is disabled (skipped in playback and delivery; read-only timeline)';
          tags.append(db);
        }
      }
      if (stName === 'next') tags.append(el('span', 'h3cet-thumb-badge is-next', 'Next up'));
      else if (stName === 'outdated') tags.append(el('span', 'h3cet-thumb-badge is-next', 'Outdated'));
      else if (stName === 'missing') tags.append(el('span', 'h3cet-thumb-badge is-warn', 'Missing'));
      else if (stName === 'pending' && !status?.thumb) tags.append(el('span', 'h3cet-thumb-badge', 'Pending'));
      if (model.isImported(state, idx)) tags.append(el('span', 'h3cet-thumb-badge', 'Imported'));
      if (model.isLoopClosing(state, idx, renderIndex.trackIndex)) tags.append(el('span', 'h3cet-thumb-badge', 'Loop'));
      const retimeBadge = model.formatRetimeBadge(box);
      if (retimeBadge) {
        const canEditRetime = !readOnly && !box.freeze;
        const pitchSuffix = model.clipSpeed(box) !== 1 && !model.clipAudioPitchPreserve(box) ? ' (varispeed)' : '';
        if (canEditRetime) {
          const rb = el('button', 'h3cet-thumb-badge is-retime', retimeBadge);
          rb.type = 'button';
          rb.dataset.retimeBadge = box.id;
          rb.setAttribute('aria-label', `Edit speed and reverse for Clip ${idx + 1} (${retimeBadge})`);
          rb.title = `Clip retime: ${retimeBadge}${pitchSuffix}. Click to edit or reset speed & reverse.`;
          rb.addEventListener('click', (event) => {
            event.stopPropagation();
            this.openClipComposer(idx, null, this._promptNodes.get(box.id)?.cell);
            const speedBtn = this._composerEl?.querySelector?.(`[data-speed-clip="${box.id}"]`);
            if (speedBtn && this._activePopover?.key !== `speed:${box.id}`) {
              this._openSpeedPopover(idx, speedBtn);
            }
          });
          tags.append(rb);
        } else {
          const rb = el('span', 'h3cet-thumb-badge is-retime', retimeBadge);
          rb.dataset.retimeBadge = box.id;
          rb.title = readOnly
            ? `Clip retime: ${retimeBadge}${pitchSuffix} (read-only timeline)`
            : `Clip retime: ${retimeBadge}${pitchSuffix}`;
          tags.append(rb);
        }
      }
      if (box.patches?.length) {
        tags.append(el('span', 'h3cet-thumb-badge', `${box.patches.length} ${box.patches.length === 1 ? 'edit' : 'edits'}`));
      }
      const extendBadge = formatPendingExtendBadge(box, stName);
      if (extendBadge) {
        const trackLocked = tracks.isBoxOnLockedTrack(state, box);
        const trackLockedMessage = trackLocked ? tracks.trackLockedMessage(state, box.track) : '';
        if (!readOnly && !trackLocked) {
          const gb = el('button', 'h3cet-thumb-badge is-extend', extendBadge.label);
          gb.type = 'button';
          gb.dataset.extendBadge = box.id;
          gb.setAttribute('aria-label', extendBadge.ariaLabel(idx + 1));
          gb.title = extendBadge.title({ readOnly: false, trackLocked: false });
          gb.addEventListener('click', (event) => {
            event.stopPropagation();
            this._openExtendPopover(idx, extendBadge.direction, gb);
          });
          tags.append(gb);
        } else {
          const gb = el('span', 'h3cet-thumb-badge is-extend', extendBadge.label);
          gb.dataset.extendBadge = box.id;
          gb.title = extendBadge.title({ readOnly, trackLocked, trackLockedMessage });
          tags.append(gb);
        }
      }
      if (tags.childNodes.length) thumb.append(tags);

      card.append(selectBtn, head, thumb);
      card.addEventListener('contextmenu', (event) => {
        event.preventDefault();
        event.stopPropagation();
        this._openClipContextMenu(idx, card, event);
      });

      // Excalidraw-style drag-to-connect visual memory connector port (hover/focus/selection revealed)
      if (!readOnly && state.boxes.length > 1) {
        const port = el('button', 'h3cet-mem-port');
        port.type = 'button';
        port.dataset.memPort = box.id;
        port.dataset.clipIndex = String(idx);
        port.title = 'Drag to another clip to link visual memory';
        port.setAttribute('aria-label', `Drag to link visual memory with Clip ${idx + 1}`);
        port.addEventListener('click', (event) => event.stopPropagation());
        port.addEventListener('pointerdown', (event) => this._startMemoryWireDrag(event, idx, card));
        card.append(port);
      }

      // Direct hover edge-drag handles (non-destructive trim on rendered clips; H3 grid resize on unrendered clips!)
      if (!readOnly) {
        const boxId = box.id;
        if (isRendered && !box.freeze) {
          const leftH = el('button', 'h3cet-edge-handle left');
          leftH.type = 'button';
          leftH.dataset.trimEdge = 'left';
          leftH.title = 'Drag or use Arrow keys to trim In (non-destructive)';
          leftH.addEventListener('pointerdown', (e) => {
            if (this._trimMode) {
              const { leftIndex } = model.findAdjacentNeighbors(this.editor.state, idx);
              if (leftIndex !== null && this._isClipTrimmable(leftIndex)) {
                this._rollDragStart(e, leftIndex, idx);
                return;
              }
            }
            this._edgeDragStart(e, idx, 'trim-left', durEl);
          });
          attachAccessibleSlider(leftH, {
            handleKey: `expanded-trim-in-${boxId}`,
            label: () => {
              const curIdx = this.editor.state.boxes.findIndex((b) => b.id === boxId);
              return `Clip ${(curIdx >= 0 ? curIdx : idx) + 1} trim In`;
            },
            hintKind: 'trim',
            isDisabled: () => (this.editor?.readOnly?.length ?? 0) > 0 || tracks.isBoxOnLockedTrack(this.editor?.state, this.editor?.state?.boxes?.find((b) => b.id === boxId)),
            getMin: () => this._edgeBounds(boxId).left.min,
            getMax: () => this._edgeBounds(boxId).left.max,
            getValue: () => this._edgeBounds(boxId).left.value,
            step: 1,
            coarseStep: 10,
            formatValue: (v) => `In ${formatFrameTime(v, model.FPS)}`,
            onChange: (next) => this._nudgeEdge(boxId, 'trim-left', next),
          });
          const rightH = el('button', 'h3cet-edge-handle right');
          rightH.type = 'button';
          rightH.dataset.trimEdge = 'right';
          rightH.title = 'Drag or use Arrow keys to trim Out (non-destructive)';
          rightH.addEventListener('pointerdown', (e) => {
            if (this._trimMode) {
              const { rightIndex } = model.findAdjacentNeighbors(this.editor.state, idx);
              if (rightIndex !== null && this._isClipTrimmable(rightIndex)) {
                this._rollDragStart(e, idx, rightIndex);
                return;
              }
            }
            this._edgeDragStart(e, idx, 'trim-right', durEl);
          });
          attachAccessibleSlider(rightH, {
            handleKey: `expanded-trim-out-${boxId}`,
            label: () => {
              const curIdx = this.editor.state.boxes.findIndex((b) => b.id === boxId);
              return `Clip ${(curIdx >= 0 ? curIdx : idx) + 1} trim Out`;
            },
            hintKind: 'trim',
            isDisabled: () => (this.editor?.readOnly?.length ?? 0) > 0 || tracks.isBoxOnLockedTrack(this.editor?.state, this.editor?.state?.boxes?.find((b) => b.id === boxId)),
            getMin: () => this._edgeBounds(boxId).right.min,
            getMax: () => this._edgeBounds(boxId).right.max,
            getValue: () => this._edgeBounds(boxId).right.value,
            step: 1,
            coarseStep: 10,
            formatValue: (v) => `Out ${formatFrameTime(v, model.FPS)}`,
            onChange: (next) => this._nudgeEdge(boxId, 'trim-right', next),
          });
          card.append(leftH, rightH);
        } else if (!model.isImported(state, idx) && !box.freeze) {
          const resizeH = el('button', 'h3cet-edge-handle right');
          resizeH.type = 'button';
          resizeH.dataset.resizeEdge = 'right';
          resizeH.title = 'Drag or use Arrow keys to change duration on H3 frame grid';
          resizeH.addEventListener('pointerdown', (e) => this._edgeDragStart(e, idx, 'resize', durEl));
          attachAccessibleSlider(resizeH, {
            handleKey: `expanded-resize-${boxId}`,
            label: () => {
              const curIdx = this.editor.state.boxes.findIndex((b) => b.id === boxId);
              return `Clip ${(curIdx >= 0 ? curIdx : idx) + 1} duration`;
            },
            hintKind: 'resize',
            isDisabled: () => (this.editor?.readOnly?.length ?? 0) > 0 || tracks.isBoxOnLockedTrack(this.editor?.state, this.editor?.state?.boxes?.find((b) => b.id === boxId)),
            getMin: () => this._edgeBounds(boxId).resizeMin,
            getMax: () => this._edgeBounds(boxId).resizeMax,
            getValue: () => this._edgeBounds(boxId).origVis,
            getStep: () => {
              const curBox = this.editor.state.boxes.find((b) => b.id === boxId);
              return curBox?.exact ? 1 : model.GRID;
            },
            getCoarseStep: () => {
              const curBox = this.editor.state.boxes.find((b) => b.id === boxId);
              return curBox?.exact ? model.FPS : model.GRID * 2;
            },
            formatValue: (v) => formatFrameTime(v, model.FPS),
            onChange: (next) => this._nudgeEdge(boxId, 'resize', next),
          });
          card.append(resizeH);
        }
      }

      if (!readOnly) {
        if (isRendered && !box.freeze) {
          card.addEventListener('pointermove', (event) => {
            if (!this._trimMode || tracks.isBoxOnLockedTrack(this.editor?.state, this.editor?.state?.boxes?.[idx])) {
              if (card.dataset.trimHover) delete card.dataset.trimHover;
              return;
            }
            const zone = this._resolveTrimHitZone(event, idx, card);
            if (zone?.mode) card.dataset.trimHover = zone.mode;
            else if (card.dataset.trimHover) delete card.dataset.trimHover;
          });
          card.addEventListener('pointerleave', () => {
            if (card.dataset.trimHover) delete card.dataset.trimHover;
          });
        }
        card.addEventListener('pointerdown', (event) => {
          if (event.button !== 0) return;
          if (event.target?.closest?.('.h3cet-edge-handle, .h3cet-mem-port')) return;
          const hitBtn = event.target?.closest?.('button');
          if (hitBtn && !hitBtn.classList?.contains('h3cet-clip-select')) return;
          if (this._trimMode) {
            const zone = this._resolveTrimHitZone(event, idx, card);
            if (zone?.mode === 'roll') {
              this._rollDragStart(event, zone.leftIndex, zone.rightIndex);
              return;
            }
            if (zone?.mode === 'slide') {
              this._slideDragStart(event, zone.index, zone.leftIndex, zone.rightIndex);
              return;
            }
            if (zone?.mode === 'slip') {
              this._slipDragStart(event, zone.index, card);
              return;
            }
          } else if (event.altKey && this._isClipTrimmable(idx)) {
            this._slipDragStart(event, idx, card);
            return;
          }
          this._clipDragStart(event, idx, col, card);
        });
      }

      const onSelectMain = (event) => {
        event.stopPropagation();
        if (this._suppressNextEdgeClick || this._suppressNextClipClick || event.target?.closest?.('.h3cet-edge-handle')) return;
        this._closeSubPopover();
        this._calmDeselected = false;
        this._selectedBridgeBefore = null;
        const multiGesture = Boolean(event.shiftKey || event.ctrlKey || event.metaKey);
        if (editor.selected === idx && editor.picked && !this._isMultiSelected()) {
          editor.pick(box.id);
        } else if (editor.selected === idx && !multiGesture && !this._isMultiSelected()) {
          this._updateVisualMemoryAndSelection();
        } else {
          editor.selectClip(idx, event);
        }
        // Keep open Floating Composer synchronized with the clicked clip so users never accidentally edit the wrong clip!
        if (this._composerTarget) {
          if (multiGesture) this.closeComposer();
          else this.openClipComposer(idx, null, this._promptNodes.get(box.id)?.cell ?? card);
        }
      };
      selectBtn.addEventListener('click', onSelectMain);
      selectBtn.addEventListener('keydown', (event) => triggerCardSpace(event, onSelectMain));
      card.addEventListener('click', (event) => {
        if (event.target?.closest?.('button, .h3cet-edge-handle, .h3cet-mem-port')) return;
        onSelectMain(event);
      });
      col.append(card);

      const sublayers = [];
      if (hasLayers) {
        const videos = videosOf(state, idx);
        const stack = el('div', 'h3cet-stack-wrap');
        const bracket = el('div', 'h3cet-stack-bracket');
        bracket.setAttribute('aria-hidden', 'true');
        const switchBtn = el('button', 'h3cet-switch-pill', formatSwitchSummary(box));
        switchBtn.type = 'button';
        switchBtn.dataset.switchClip = box.id;
        switchBtn.title = 'Edit multi-video switch timing and fade';
        switchBtn.addEventListener('click', (event) => {
          event.stopPropagation();
          this._closeSubPopover();
          this._calmDeselected = false;
          this._selectedBridgeBefore = null;
          if (editor.selected !== idx) editor.select(idx);
          this.openClipComposer(idx, null, switchBtn, { openMore: true });
        });
        stack.append(bracket, switchBtn);

        for (const video of videos.slice(1)) {
          const lay = (box.layers ?? []).find((l) => l.id === video.id) ?? video;
          const layStatus = editor.videoStatusOf?.(box, video.id) ?? null;
          const sub = el('div', 'h3cet-sublayer');
          sub.dataset.layerClip = box.id;
          sub.dataset.layerId = video.id;
          const subSelectBtn = el('button', 'h3cet-sublayer-select');
          subSelectBtn.type = 'button';
          const subSelectGroup = bindSelectableGroup({
            container: sub,
            selectButton: subSelectBtn,
            label: `${video.label}`,
            buttonLabel: `Select ${video.label}`,
            selected: false,
          });
          sub.append(subSelectBtn, renderOnScreenBars(box, video.id, played));

          const lThumb = el('div', 'h3cet-sublayer-thumb');
          const lUrl = this._resolveThumbUrl(layStatus?.thumb ?? layStatus?.first_thumb, lay.first, connected);
          if (lUrl) {
            const img = el('img');
            img.dataset.src = lUrl;
            img.alt = '';
            img.draggable = false;
            lThumb.append(img);
          } else {
            lThumb.textContent = video.label;
          }
          const info = el('div', 'h3cet-sublayer-info');
          info.append(
            el('div', 'h3cet-sublayer-title', video.label),
            el('div', 'h3cet-sublayer-meta', lay.seed != null ? `Seed ${lay.seed}` : 'Alt video'),
          );
          sub.append(lThumb, info);
          let layPlayBtn = null;
          if (layStatus?.video?.file) {
            layPlayBtn = el('button', 'h3cet-sublayer-play');
            layPlayBtn.type = 'button';
            layPlayBtn.dataset.action = 'play-layer-inline';
            layPlayBtn.dataset.layerId = video.id;
            layPlayBtn.setAttribute('aria-label', `Play ${video.label} inline`);
            layPlayBtn.title = `Play ${video.label} inline`;
            layPlayBtn.append(icon('play'));
            layPlayBtn.addEventListener('click', (event) => {
              event.stopPropagation();
              if (editor.selected !== idx) editor.select(idx);
              if (editor.picked !== video.id) editor.pick(video.id);
              this._playClip(it, card, thumb, video.id);
            });
            sub.append(layPlayBtn);
          }
          const pickLayer = (event) => {
            event.stopPropagation();
            this._closeSubPopover();
            this._calmDeselected = false;
            this._selectedBridgeBefore = null;
            if (editor.selected !== idx) editor.select(idx);
            editor.pick(video.id);
            if (this._composerTarget) {
              this.openClipComposer(idx, video.id, this._promptNodes.get(box.id)?.cell ?? sub);
            }
          };
          subSelectBtn.addEventListener('click', pickLayer);
          subSelectBtn.addEventListener('keydown', (event) => triggerCardSpace(event, pickLayer));
          sub.addEventListener('click', (event) => {
            if (event.target?.closest?.('button')) return;
            pickLayer(event);
          });
          stack.append(sub);
          sublayers.push({ id: video.id, el: sub, selectBtn: subSelectBtn, selectGroup: subSelectGroup, playBtn: layPlayBtn });
        }
        col.append(stack);
      }

      this._videoNodes.set(it.id, { kind: 'clip', idx, col, card, durEl, selectBtn, selectGroup, memBadge, thumb, playBtn, sublayers });
      return col;
    };

    const gridNodes = [];
    this.videoGrid.classList.toggle('is-multitrack', Boolean(spans.trackMode));

    if (spans.trackMode && vTracks.length) {
      for (const track of vTracks) {
        const trackLocked = track.locked === true;
        const tRow = el('div', 'h3cet-vtrack-row');
        tRow.dataset.videoTrack = track.id;
        tRow.classList.toggle('is-locked', trackLocked);
        const tHead = el('div', 'h3cet-vtrack-head');
        tHead.append(el('span', null, track.name || track.id));
        const lockBtn = el('button', 'h3cet-btn h3cet-track-lock');
        lockBtn.type = 'button';
        lockBtn.disabled = readOnly;
        lockBtn.dataset.trackLock = track.id;
        lockBtn.classList.toggle('is-active', trackLocked);
        lockBtn.setAttribute('aria-pressed', String(trackLocked));
        lockBtn.setAttribute('aria-label', trackLocked ? `Unlock ${track.name || track.id}` : `Lock ${track.name || track.id}`);
        lockBtn.title = trackLocked ? `Unlock ${track.name || track.id}` : `Lock ${track.name || track.id}`;
        lockBtn.append(icon(trackLocked ? 'lock' : 'unlock'));
        lockBtn.addEventListener('pointerdown', (e) => e.stopPropagation());
        lockBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          if (readOnly) return;
          if (editor.trackEditor?.toggleTrackLock) {
            editor.trackEditor.toggleTrackLock(track.id);
          } else {
            editor.host?.undoStep?.();
            tracks.setTrackLocked(editor.state, track.id, !trackLocked);
            editor.commit?.();
            editor.host?.undoStep?.();
          }
          this.render();
        });
        tHead.append(lockBtn);
        if (!readOnly) {
          const addHere = el('button', 'h3cet-btn', '+ Clip');
          addHere.type = 'button';
          addHere.dataset.addToTrack = track.id;
          addHere.disabled = trackLocked;
          addHere.addEventListener('click', (e) => {
            e.stopPropagation();
            if (tracks.isTrackLocked(editor.state, track.id)) {
              editor.host?.showToast?.(tracks.trackLockedMessage(editor.state, track.id));
              return;
            }
            if (editor.trackEditor) editor.trackEditor.selectedTrack = track.id;
            this._calmDeselected = false;
            editor.addBox();
          });
          tHead.append(addHere);
        }
        const tBody = el('div', 'h3cet-vtrack-body');
        tBody.style.width = `${layout.contentW}px`;
        this._vtrackBodies.push(tBody);

        const trackItems = spans.items.filter((it) => (it.track ?? vTracks[0].id) === track.id);
        let maxHeight = 121;
        if (!trackItems.length) {
          const empty = el('div', 'h3cet-vtrack-empty', `${track.name || track.id} is empty — click + Clip or drop video files here.`);
          tBody.append(empty);
        } else {
          for (const it of trackItems) {
            const g = layout.geom[it.id];
            const col = it.kind === 'bridge' ? buildBridgeCol(it, g.w) : buildClipCol(it, g.w);
            col.style.left = `${g.x}px`;
            if (it.kind === 'clip' && it.box.layers?.length) {
              maxHeight = Math.max(maxHeight, 145 + it.box.layers.length * 52);
            }
            if (it.kind === 'clip' && it.joinKind != null) {
              const targetBox = it.box;
              const meta = JOIN_META[it.joinKind] ?? JOIN_META.cut;
              const br = it.bridge ?? null;
              const brModeLbl = br ? (br.bypass ? BRIDGE_COPY.bypassedBelow : BRIDGE_COPY.bridgeBelow(model.bridgeMode(br))) : '';
              const cutTr = model.cutTransitionOf(state, it.index);
              const cutTrLabel = model.cutTransitionBadgeLabel(cutTr);
              const cutTrProb = cutTr ? model.cutTransitionProblem(state, it.index) : '';
              const pill = el('button', `h3cet-join-pill kind-${it.joinKind}${br ? ' has-bridge' : ''}${cutTrLabel ? ' has-cut-transition' : ''}`);
              pill.type = 'button';
              pill.dataset.joinFor = targetBox.id;
              pill.dataset.joinIndex = String(it.index);
              pill.style.left = `${Math.max(8, g.x)}px`;
              pill.title = `Join into Clip ${it.index + 1}: ${meta.label}${brModeLbl ? ` · ${brModeLbl}` : ''}${cutTrLabel ? ` · ${cutTrLabel}` : ''} — click to change join or manage transition`;
              pill.append(el('span', 'h3cet-join-dot'), el('span', null, meta.label));
              if (br) pill.append(el('span', `h3cet-join-br-dot${br.bypass ? ' is-off' : ''}`));
              decorateJoinPillContinuity(pill, continuityReports[it.index]);
              pill.addEventListener('click', (event) => {
                event.stopPropagation();
                this._toggleJoinPopover(it.index, pill);
              });
              tBody.append(pill);
              this._seamJoinPills.set(targetBox.id, pill);
              if (cutTr && cutTrLabel) {
                const cutBadge = el('button', 'h3cet-cut-badge');
                cutBadge.append(el('span', null, cutTrLabel));
                cutBadge.type = 'button';
                cutBadge.classList.toggle('bypassed', cutTr.bypass === true);
                cutBadge.classList.toggle('problem', Boolean(cutTrProb));
                cutBadge.dataset.cutTransitionFor = targetBox.id;
                cutBadge.dataset.cutTransitionIndex = String(it.index);
                cutBadge.dataset.bypass = cutTr.bypass === true ? '1' : '0';
                cutBadge.style.left = `${Math.max(8, g.x)}px`;
                cutBadge.setAttribute('aria-label', `Cut transition before clip ${it.index + 1}: ${cutTrLabel}`);
                cutBadge.title = cutTrProb
                  ? `Cut transition before clip ${it.index + 1}: ${cutTrLabel}\n${cutTrProb}`
                  : `Cut transition before clip ${it.index + 1}: ${cutTrLabel} (CPU, 0s) — click to edit`;
                cutBadge.addEventListener('click', (event) => {
                  event.stopPropagation();
                  this._toggleJoinPopover(it.index, pill);
                });
                tBody.append(cutBadge);
              }
            }
            tBody.append(col);
          }
        }
        tBody.style.minHeight = `${maxHeight}px`;

        // Track-scoped video drop target
        tRow.addEventListener('dragover', (event) => {
          if (readOnly || editor.importingVideos) return;
          if (tracks.isTrackLocked(editor.state, track.id)) return;
          const isPoolDrag = hasMediaPoolDrag(event.dataTransfer);
          if (!isPoolDrag && (typeof editor.host?.importVideo !== 'function' || !hasVideoDragFiles(event.dataTransfer))) return;
          event.preventDefault();
          event.stopPropagation();
          if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
          tRow.classList.add('is-drop-over');
        });
        tRow.addEventListener('dragleave', (event) => {
          if (event.target === tRow || !tRow.contains(event.relatedTarget)) tRow.classList.remove('is-drop-over');
        });
        tRow.addEventListener('drop', (event) => {
          tRow.classList.remove('is-drop-over');
          if (event._h3cVideoDropHandled || readOnly || editor.importingVideos) return;
          const poolAsset = parseMediaPoolDrag(event.dataTransfer);
          if (poolAsset) {
            event._h3cVideoDropHandled = true;
            event.preventDefault();
            event.stopPropagation();
            if (poolAsset.kind !== 'video') {
              editor.host?.showToast?.('Drop video clips onto video tracks. Audio goes on audio lanes, and stills go in Pictures.');
              return;
            }
            if (tracks.isTrackLocked(editor.state, track.id)) {
              editor.host?.showToast?.(tracks.trackLockedMessage(editor.state, track.id));
              return;
            }
            const res = insertMediaPoolAsset(poolAsset, {
              editor,
              state: editor.state,
              host: editor.host,
              trackId: track.id,
              playheadFrame: editor.playheadFrame,
            });
            if (!res.ok && res.error) {
              editor.host?.showToast?.(res.error);
            } else if (res.mismatch) {
              editor.host?.showToast?.(`${res.mismatch.name} (${res.mismatch.clipW}×${res.mismatch.clipH}) differs from timeline ${res.mismatch.tlW}×${res.mismatch.tlH}.`);
            }
            return;
          }
          if (typeof editor.host?.importVideo !== 'function') return;
          const files = Array.from(event.dataTransfer?.files ?? []).filter(isVideoFile);
          if (!files.length) return;
          event._h3cVideoDropHandled = true;
          event.preventDefault();
          event.stopPropagation();
          if (tracks.isTrackLocked(editor.state, track.id)) {
            editor.host?.showToast?.(tracks.trackLockedMessage(editor.state, track.id));
            return;
          }
          editor.importVideoFiles?.(files, { trackId: track.id });
        });

        tRow.append(tHead, tBody);
        gridNodes.push(tRow);
      }
    } else {
      if (!spans.items.length) {
        gridNodes.push(el('div', 'h3cet-empty-track', 'Start with + Clip or drop video files here to build your timeline.'));
      }

      spans.items.forEach((it, itemIdx) => {
        const w = layout.widths[it.id];

        if (itemIdx > 0) {
          const prevIt = spans.items[itemIdx - 1];
          let seamKind = 'cut';
          let joinTargetIdx = null;
          if (it.kind === 'bridge') {
            const targetBox = state.boxes[it.boxIndex];
            seamKind = targetBox ? model.joinKind(targetBox) : 'cut';
            joinTargetIdx = it.boxIndex;
          } else if (prevIt.kind === 'bridge') {
            seamKind = 'bridge-out';
          } else if (it.joinKind != null) {
            seamKind = it.joinKind;
            joinTargetIdx = it.index;
          } else {
            seamKind = 'bridge-out';
          }

          const seamCol = el('div', 'h3cet-seam-col');
          seamCol.append(el('div', `h3cet-seam-line kind-${seamKind}`));
          if (!readOnly && prevIt.kind === 'clip' && it.kind === 'clip'
            && this._isClipTrimmable(prevIt.index) && this._isClipTrimmable(it.index)) {
            seamCol.dataset.rollSeam = `${prevIt.index}:${it.index}`;
            seamCol.addEventListener('pointerdown', (event) => {
              if (!this._trimMode || event.button !== 0) return;
              if (event.target?.closest?.('button')) return;
              this._rollDragStart(event, prevIt.index, it.index);
            });
          }

          if (joinTargetIdx != null && state.boxes[joinTargetIdx]) {
            const targetBox = state.boxes[joinTargetIdx];
            const meta = JOIN_META[seamKind] ?? JOIN_META.cut;
            const br = it.kind === 'bridge' ? it.bridge : (it.kind === 'clip' ? it.bridge : null);
            const brModeLbl = br ? (br.bypass ? BRIDGE_COPY.bypassedBelow : BRIDGE_COPY.bridgeBelow(model.bridgeMode(br))) : '';
            const cutTr = model.cutTransitionOf(state, joinTargetIdx);
            const cutTrLabel = model.cutTransitionBadgeLabel(cutTr);
            const cutTrProb = cutTr ? model.cutTransitionProblem(state, joinTargetIdx) : '';
            const pill = el('button', `h3cet-join-pill kind-${seamKind}${br ? ' has-bridge' : ''}${cutTrLabel ? ' has-cut-transition' : ''}`);
            pill.type = 'button';
            pill.dataset.joinFor = targetBox.id;
            pill.dataset.joinIndex = String(joinTargetIdx);
            pill.title = `Join into Clip ${joinTargetIdx + 1}: ${meta.label}${brModeLbl ? ` · ${brModeLbl}` : ''}${cutTrLabel ? ` · ${cutTrLabel}` : ''} — click to change join or manage transition`;
            pill.append(el('span', 'h3cet-join-dot'), el('span', null, meta.label));
            if (br) pill.append(el('span', `h3cet-join-br-dot${br.bypass ? ' is-off' : ''}`));
            decorateJoinPillContinuity(pill, continuityReports[joinTargetIdx]);
            pill.addEventListener('click', (event) => {
              event.stopPropagation();
              this._toggleJoinPopover(joinTargetIdx, pill);
            });
            seamCol.append(pill);
            this._seamJoinPills.set(targetBox.id, pill);
            if (cutTr && cutTrLabel) {
              const cutBadge = el('button', 'h3cet-cut-badge');
              cutBadge.append(el('span', null, cutTrLabel));
              cutBadge.type = 'button';
              cutBadge.classList.toggle('bypassed', cutTr.bypass === true);
              cutBadge.classList.toggle('problem', Boolean(cutTrProb));
              cutBadge.dataset.cutTransitionFor = targetBox.id;
              cutBadge.dataset.cutTransitionIndex = String(joinTargetIdx);
              cutBadge.dataset.bypass = cutTr.bypass === true ? '1' : '0';
              cutBadge.setAttribute('aria-label', `Cut transition before clip ${joinTargetIdx + 1}: ${cutTrLabel}`);
              cutBadge.title = cutTrProb
                ? `Cut transition before clip ${joinTargetIdx + 1}: ${cutTrLabel}\n${cutTrProb}`
                : `Cut transition before clip ${joinTargetIdx + 1}: ${cutTrLabel} (CPU, 0s) — click to edit`;
              cutBadge.addEventListener('click', (event) => {
                event.stopPropagation();
                this._toggleJoinPopover(joinTargetIdx, pill);
              });
              seamCol.append(cutBadge);
            }
          }
          gridNodes.push(seamCol);
        }

        gridNodes.push(it.kind === 'bridge' ? buildBridgeCol(it, w) : buildClipCol(it, w));
      });

      // Quick-add end-cap at tail of Video rail (Higgsfield style!)
      if (!readOnly) {
        const endCap = el('button', 'h3cet-end-cap');
        endCap.type = 'button';
        endCap.dataset.action = 'end-cap-add';
        endCap.setAttribute('aria-label', 'Add next clip');
        endCap.title = 'Add next clip (Extend, Cut, New scene, or Import video)';
        endCap.append(icon('plus'));
        endCap.addEventListener('click', (event) => {
          event.stopPropagation();
          this._openEndCapPopover(endCap);
        });
        gridNodes.push(endCap);
      }
    }

    preserveHandleFocus(this.videoGrid, () => {
      this.videoGrid.replaceChildren(...gridNodes);
    });
    showImages(this.videoGrid);
    this._syncVideoSelectionClasses(state, selIdx, rememberedMap);
    this._syncLivePreviewDom();
  }

  _syncVideoSelectionClasses(state, selIdx, rememberedMap) {
    const editor = this.editor;
    const pickedLayerId = selIdx != null && !this._selectedBridgeBefore ? editor.picked : null;
    const multiIds = editor.selectedIds ?? new Set();

    for (const [id, entry] of this._videoNodes) {
      if (entry.kind === 'bridge' || entry.kind === 'bridge-spacer') {
        entry.card.classList.toggle('is-selected', this._selectedBridgeBefore === entry.before);
        continue;
      }
      const isSel = selIdx === entry.idx && !this._selectedBridgeBefore;
      const isMulti = !this._calmDeselected && multiIds.size > 1 && multiIds.has(id);
      const memWire = rememberedMap.get(id) ?? null;

      entry.card.classList.toggle('is-selected', isSel && !pickedLayerId);
      entry.card.classList.toggle('is-multi-selected', isMulti);
      entry.selectGroup?.sync((isSel && !pickedLayerId) || isMulti);
      entry.card.classList.toggle('is-remembered', Boolean(memWire));
      entry.card.classList.toggle('is-mem-scene', memWire?.memKind === 'scene');
      entry.card.classList.toggle('is-mem-scene_tail', memWire?.memKind === 'scene_tail');
      entry.card.classList.toggle('is-mem-cast', memWire?.memKind === 'cast');
      entry.card.classList.toggle('is-mem-selected', memWire?.memKind === 'selected');

      if (memWire) {
        entry.memBadge.hidden = false;
        entry.memBadge.className = `h3cet-mem-badge mem-${memWire.memKind}`;
        entry.memBadge.title = memWire.note ? `${memWire.label} — ${memWire.note}` : (memWire.label || memWire.badge);
        setText(entry.memBadge, memWire.badge);
      } else {
        entry.memBadge.hidden = true;
        entry.memBadge.title = '';
      }

      for (const sub of entry.sublayers) {
        const activeLayer = isSel && pickedLayerId === sub.id;
        sub.el.classList.toggle('is-active-layer', activeLayer);
        sub.selectGroup?.sync(activeLayer);
      }
    }

    for (const [, bEntry] of this._bridgeNodes) {
      const bridgeSel = this._selectedBridgeBefore === bEntry.before;
      bEntry.card.classList.toggle('is-selected', bridgeSel);
      bEntry.selectGroup?.sync(bridgeSel);
    }

    for (const [boxId, pill] of this._seamJoinPills) {
      pill.classList.toggle('is-open', this._openJoinBoxId === boxId);
    }
  }

  _positionBridgesLane(state, spans, layout) {
    if (!state || !layout || !this._bridgeNodes.size) return;
    const BRIDGE_CARD_H = 102;
    const BRIDGE_ROW_GAP = 6;
    const packed = layoutNestedBridges(state, spans, layout);
    const byBefore = new Map(packed.items.map((p) => [p.before, p]));
    const rowCount = Math.max(1, packed.rowCount);
    const gridH = rowCount * BRIDGE_CARD_H + Math.max(0, rowCount - 1) * BRIDGE_ROW_GAP;
    this.bridgesGrid.style.height = `${gridH}px`;
    this._bridgesRowHeight = gridH + 14;
    for (const [before, entry] of this._bridgeNodes) {
      const p = byBefore.get(before);
      if (!p) continue;
      const top = p.row * (BRIDGE_CARD_H + BRIDGE_ROW_GAP);
      entry.card.style.left = `${p.x}px`;
      entry.card.style.width = `${p.w}px`;
      entry.card.style.top = `${top}px`;
      entry.card.dataset.bridgeRow = String(p.row);
      if (entry.tickEl) {
        entry.tickEl.style.left = `${p.seamX}px`;
        entry.tickEl.style.height = `${Math.max(8, top + 7)}px`;
      }
    }
  }

  _renderBridgesLane(state, spans, layout, selIdx) {
    const editor = this.editor;
    const bridges = Array.isArray(state?.bridges) ? state.bridges : [];
    const packed = bridges.length ? layoutNestedBridges(state, spans, layout) : { items: [], rowCount: 0 };
    if (!packed.items.length) {
      this.bridgesRow.hidden = true;
      this._bridgeStructKey = '';
      this._bridgeNodes.clear();
      this._bridgesRowHeight = 0;
      if (this.bridgesGrid.childNodes.length) this.bridgesGrid.replaceChildren();
      return;
    }

    this.bridgesRow.hidden = false;
    const activeCount = packed.items.filter((p) => !p.isBypassed).length;
    const offCount = packed.items.length - activeCount;
    setText(this.bridgesRailSub, offCount ? `${activeCount} · ${offCount} off` : `${packed.items.length}`);

    const readOnly = (editor.readOnly?.length ?? 0) > 0;
    const structKey = JSON.stringify([
      readOnly,
      packed.items.map((p) => {
        const br = p.bridge;
        const brSt = editor.bridgeStatusOf?.(p.before) ?? null;
        return [
          p.before, p.boxIndex, p.mode, p.isBypassed,
          br.frames ?? 0, p.leftFrames, p.rightFrames,
          formatBridgeCamera(br.camera) ?? '',
          String(br.prompt ?? '').slice(0, 60),
          brSt?.status ?? '', Boolean(brSt?.video?.file), Boolean(brSt?.edge_stale),
          this._resolveThumbUrl(brSt?.thumb ?? brSt?.first_thumb) ?? '',
          model.bridgeProblem(state, p.boxIndex) ?? '',
        ];
      }),
    ]);

    if (structKey === this._bridgeStructKey && this._bridgeNodes.size === packed.items.length) {
      this._positionBridgesLane(state, spans, layout);
      for (const [, bEntry] of this._bridgeNodes) {
        bEntry.card.classList.toggle('is-selected', this._selectedBridgeBefore === bEntry.before);
      }
      return;
    }

    this._bridgeStructKey = structKey;
    if (this._playingKey?.startsWith('bridge:')) this._stopInlineVideo();
    this._bridgeNodes.clear();

    const triggerBridgeKey = (event, selectFn) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        selectFn(event);
      } else if (event.key === ' ' || event.code === 'Space') {
        event.preventDefault();
        event.stopPropagation();
        selectFn(event);
        if (!this.toggleSelectedPlayback()) {
          this.root.dispatchEvent(new CustomEvent('h3c-transport-play', { bubbles: true, detail: {} }));
        }
      }
    };

    const nodes = [];
    for (const p of packed.items) {
      const br = p.bridge;
      const brStatus = editor.bridgeStatusOf?.(p.before) ?? null;
      const brProblem = model.bridgeProblem(state, p.boxIndex) ?? '';
      const brStName = p.isBypassed ? 'pending' : (brStatus?.edge_stale ? 'outdated' : (brStatus?.status ?? 'pending'));
      const modeBadge = p.isBypassed ? 'Off' : describeBridgeBadge(p.mode);
      const camLbl = formatBridgeCamera(br.camera) || (String(br.prompt ?? '').trim().slice(0, 36) || 'Bridge');

      const tick = el('div', 'h3cet-bridge-seam-tick');
      tick.dataset.bridgeTick = p.before;
      nodes.push(tick);

      const card = el('div', `h3cet-bridge-card${p.isEdit ? ' is-edit' : ''}${p.isBypassed ? ' is-bypassed' : ''}`);
      card.dataset.bridgeBefore = p.before;
      card.dataset.bridgeMode = p.mode;
      card.dataset.bridgeRow = String(p.row);
      const bridgeSelectBtn = el('button', 'h3cet-bridge-select');
      bridgeSelectBtn.type = 'button';
      const bridgeTitle = BRIDGE_COPY.bridgeBeforeClip(p.mode, p.boxIndex + 1, p.isBypassed);
      const bridgeSelectGroup = bindSelectableGroup({
        container: card,
        selectButton: bridgeSelectBtn,
        label: `Bridge before Clip ${p.boxIndex + 1}`,
        buttonLabel: `Select ${bridgeTitle}`,
        selected: false,
      });
      card.title = bridgeTitle;

      const head = el('div', 'h3cet-bridge-head');
      const headLeft = el('span', 'h3cet-group');
      headLeft.style.gap = '4px';
      headLeft.style.minWidth = '0';
      headLeft.append(
        el('span', `h3cet-dot ${brStName}`),
        el('span', null, `→ C${p.boxIndex + 1}`),
      );
      const headRight = p.isEdit
        ? el('span', 'h3cet-bridge-brackets', `←${p.leftFrames}f | ${p.rightFrames}f→`)
        : el('span', null, p.isBypassed ? 'Off' : `${model.seconds(br.frames ?? 36)} s`);
      head.append(headLeft, headRight);

      const thumb = el('div', 'h3cet-bridge-thumb');
      const thumbUrl = this._resolveThumbUrl(brStatus?.thumb ?? brStatus?.first_thumb);
      if (thumbUrl) {
        const img = el('img');
        img.dataset.src = thumbUrl;
        img.alt = `Bridge before Clip ${p.boxIndex + 1}`;
        img.draggable = false;
        thumb.append(img);
      } else {
        thumb.append(el('span', 'h3cet-thumb-empty', camLbl));
      }

      const bridgeDescriptor = p.brSpan ?? {
        id: `bridge:${p.before}`,
        kind: 'bridge',
        beforeBoxId: p.before,
        boxIndex: p.boxIndex,
        bridge: br,
        duration: (br.frames ?? 29) / model.FPS,
        baseFrame: spans?.boxSpans?.[p.before]?.baseStartFrame ?? 0,
      };

      let playBtn = null;
      if (brStatus?.video?.file) {
        const hoverPlay = el('div', 'h3cet-hover-play');
        playBtn = el('button', 'h3cet-hover-play-btn');
        playBtn.type = 'button';
        playBtn.dataset.action = 'play-bridge-inline';
        playBtn.setAttribute('aria-label', `Play Bridge before Clip ${p.boxIndex + 1}`);
        playBtn.title = `Play Bridge before Clip ${p.boxIndex + 1} inline`;
        playBtn.append(icon('play'));
        playBtn.addEventListener('click', (event) => {
          event.stopPropagation();
          this._playBridge(bridgeDescriptor, card, thumb);
        });
        const bigBtn = el('button', 'h3cet-hover-play-btn');
        bigBtn.type = 'button';
        bigBtn.dataset.action = 'watch-bridge-viewer';
        bigBtn.setAttribute('aria-label', `Watch Bridge before Clip ${p.boxIndex + 1} in Viewer`);
        bigBtn.title = 'Watch bridge in Viewer';
        bigBtn.append(icon('viewer'));
        bigBtn.addEventListener('click', (event) => {
          event.stopPropagation();
          this._stopInlineVideo();
          editor.select(p.boxIndex);
          this._minimizeTo({ view: 'bridge', before: p.before });
        });
        hoverPlay.append(playBtn, bigBtn);
        thumb.append(hoverPlay);
      }

      const tags = el('div', 'h3cet-thumb-tags');
      tags.style.bottom = '22px';
      if (p.isBypassed) tags.append(el('span', 'h3cet-thumb-badge', 'Bypassed'));
      else if (brProblem) tags.append(el('span', 'h3cet-thumb-badge is-warn', 'Issue'));
      else if (brStatus?.edge_stale) tags.append(el('span', 'h3cet-thumb-badge is-next', 'Stale'));
      else if (brStName === 'outdated') tags.append(el('span', 'h3cet-thumb-badge is-next', 'Outdated'));
      else if (brStName === 'next') tags.append(el('span', 'h3cet-thumb-badge is-next', 'Next up'));
      else if (brStName === 'pending' && !thumbUrl) tags.append(el('span', 'h3cet-thumb-badge', 'Pending'));
      if (tags.childNodes.length) thumb.append(tags);

      const tag = el('div', 'h3cet-bridge-tag');
      const modeSpan = el('span', null, modeBadge);
      modeSpan.title = describeBridgeMode(p.mode);
      tag.append(el('span', null, camLbl), modeSpan);
      thumb.append(tag);
      card.append(bridgeSelectBtn, head, thumb);

      const selectBridgeOnly = (event) => {
        event.stopPropagation();
        this._closeSubPopover();
        this._calmDeselected = false;
        if (editor.selected !== p.boxIndex) editor.select(p.boxIndex);
        this._selectedBridgeBefore = p.before;
        this._updateVisualMemoryAndSelection();
      };
      const openBridge = (event) => {
        selectBridgeOnly(event);
        this.openBridgeComposer(p.before, p.boxIndex, card);
      };
      bridgeSelectBtn.addEventListener('click', openBridge);
      bridgeSelectBtn.addEventListener('keydown', (event) => triggerBridgeKey(event, event.key === 'Enter' ? openBridge : selectBridgeOnly));
      card.addEventListener('click', (event) => {
        if (event.target?.closest?.('button')) return;
        openBridge(event);
      });

      nodes.push(card);
      this._bridgeNodes.set(p.before, {
        kind: 'bridge',
        before: p.before,
        boxIndex: p.boxIndex,
        bridge: br,
        descriptor: bridgeDescriptor,
        card,
        selectBtn: bridgeSelectBtn,
        selectGroup: bridgeSelectGroup,
        thumb,
        playBtn,
        tickEl: tick,
      });
    }

    this.bridgesGrid.replaceChildren(...nodes);
    showImages(this.bridgesGrid);
    this._positionBridgesLane(state, spans, layout);
    for (const [, bEntry] of this._bridgeNodes) {
      const bridgeSel = this._selectedBridgeBefore === bEntry.before;
      bEntry.card.classList.toggle('is-selected', bridgeSel);
      bEntry.selectGroup?.sync(bridgeSel);
    }
  }

  _edgeBounds(boxId) {
    const editor = this.editor;
    const state = editor.state;
    const idx = state.boxes.findIndex((b) => b.id === boxId);
    if (idx < 0) {
      const empty = model.visualEdgeTrimBounds(state, -1);
      return {
        ...empty,
        idx: -1,
        renderedTotal: 0,
        origIn: 0,
        origOut: 1,
        origVis: 1,
        spd: 1,
        rev: false,
        resizeMin: 1,
        resizeMax: model.MAX_FRAMES,
        fresh: true,
        ctx: 39,
        maxF: model.MAX_FRAMES,
      };
    }
    const box = state.boxes[idx];
    const tb = model.visualEdgeTrimBounds(state, idx);
    const fresh = model.isFresh(state, idx);
    const ctx = editor.host?.context?.() ?? 39;
    const maxF = model.maxFrames(state);
    const lim = model.limits(fresh, ctx, maxF);
    const resizeMin = box.exact ? 1 : lim.min;
    const resizeMax = Number.isFinite(tb.trackMaxPlayed) ? Math.min(lim.max, tb.trackMaxPlayed) : lim.max;
    return {
      ...tb,
      idx,
      box,
      renderedTotal: tb.rendered,
      origIn: tb.trimIn,
      origOut: tb.trimOut,
      origVis: tb.visible,
      spd: tb.speed,
      rev: tb.reverse,
      resizeMin,
      resizeMax,
      fresh,
      ctx,
      maxF,
    };
  }

  _nudgeEdge(boxId, mode, targetVal) {
    const editor = this.editor;
    if (editor?.readOnly?.length || editor?.promptDraftsReady?.() === false) return;
    const state = editor.state;
    const b = this._edgeBounds(boxId);
    if (b.idx < 0 || !b.box) return;
    if (tracks.isBoxOnLockedTrack(state, b.box)) {
      editor.host?.showToast?.(tracks.trackLockedMessage(state, b.box.track));
      return;
    }
    if (mode === 'trim-left' || mode === 'trim-right') {
      const edge = mode === 'trim-left' ? 'left' : 'right';
      const mapped = model.visualEdgeValueToTrimArgs(state, b.idx, edge, targetVal);
      if (!mapped.changed) return;
      editor.host?.undoStep?.();
      model.trimClip(state, b.idx, mapped.trimArgs);
      editor.commit();
      editor.host?.undoStep?.();
    } else if (mode === 'resize') {
      let nextVal;
      if (b.box.exact) {
        const fitted = model.fitExact(targetVal, b.fresh, b.ctx, b.maxF);
        nextVal = Number.isFinite(b.trackMaxPlayed) ? Math.min(b.trackMaxPlayed, fitted) : fitted;
      } else {
        let snapped = model.snapFrames(targetVal, b.fresh, b.ctx, b.maxF);
        if (Number.isFinite(b.trackMaxPlayed) && snapped > b.trackMaxPlayed) {
          const offset = b.fresh ? model.GRID_BASE : 0;
          const maxSteps = Math.floor((b.trackMaxPlayed - offset) / model.GRID);
          snapped = maxSteps >= 1 ? model.GRID * maxSteps + offset : b.origVis;
        }
        nextVal = snapped;
      }
      if (nextVal === b.origVis) return;
      editor.host?.undoStep?.();
      model.setFrames(state, b.idx, nextVal, b.ctx);
      editor.commit();
      editor.host?.undoStep?.();
    }
  }

  _createDragOverlays() {
    const guide = el('div', 'h3cet-snap-guide');
    guide.hidden = true;
    const readout = el('div', 'h3cet-drag-readout');
    readout.hidden = true;
    readout.setAttribute('role', 'status');
    this.canvasEl?.append?.(guide, readout);
    return {
      guide,
      readout,
      showReadout(text, trackX) {
        readout.hidden = false;
        readout.textContent = text;
        readout.style.left = `${Math.round(RAIL_WIDTH + trackX)}px`;
      },
      destroy() {
        guide.remove();
        readout.remove();
      },
    };
  }

  _edgeDragStart(event, idx, mode, durEl) {
    if (event.button !== 0 || this.editor?.readOnly?.length || this.editor?.promptDraftsReady?.() === false) return;
    event.preventDefault();
    event.stopPropagation();
    this._endDrag?.();
    const editor = this.editor;
    const state = editor.state;
    const box = state.boxes[idx];
    if (!box) return;
    if (tracks.isBoxOnLockedTrack(state, box)) {
      editor.host?.showToast?.(tracks.trackLockedMessage(state, box.track));
      return;
    }
    const renderedTotal = model.renderedFrames(state, idx);
    if ((mode === 'trim-left' || mode === 'trim-right') && renderedTotal < 1) return;
    const bounds = this._edgeBounds(box.id);
    const g = this._layout?.geom?.[box.id];
    const origVis = bounds.origVis;
    const origW = g?.w || 160;
    const pxPerFrame = Math.max(0.5, origW / Math.max(1, origVis));
    const origIn = bounds.origIn;
    const origOut = bounds.origOut;
    const spd = bounds.spd;
    const rev = bounds.rev;
    const fresh = bounds.fresh;
    const ctx = bounds.ctx;
    const maxF = bounds.maxF;
    const clipStart = tracks.startFrame(state, box.id, (_, i) => model.visibleFrames(state, i));
    const clipEnd = clipStart + origVis;
    const minIn = bounds.minIn;
    const maxOut = bounds.maxOut;
    const trackMaxPlayed = bounds.trackMaxPlayed;

    const nodeEntry = this._videoNodes.get(box.id);
    const col = nodeEntry?.col ?? null;
    const card = nodeEntry?.card ?? null;
    const origColW = col?.style.width ?? '';
    const origColLeft = col?.style.left ?? '';
    const origCardMarginLeft = card?.style.marginLeft ?? '';
    const origLeftPx = g?.x ?? 0;
    const isMultitrack = Boolean(this._spans?.trackMode);
    const adapter = createPixelTrackAdapter({
      frameToX: (f) => this._baseFrameToTrackX(f),
      xToFrame: (x) => this._trackXToBaseFrame(x),
      pxPerFrame,
      trackPadX: TRACK_PAD_X,
      guideOffsetX: RAIL_WIDTH,
    });
    const overlays = this._createDragOverlays();
    let nextVal = origVis;
    let pendingTrim = null;
    let pendingTrimChanged = false;
    let extendPreviewFrames = 0;
    let extendHandleFrames = 0;
    let extendDirection = null;
    let extendPreviewEl = null;
    const clearExtendPreview = () => {
      extendPreviewFrames = 0;
      extendHandleFrames = 0;
      extendDirection = null;
      if (extendPreviewEl) {
        extendPreviewEl.remove();
        extendPreviewEl = null;
      }
    };
    const showExtendPreview = (side, dir, genFrames, handleFrames) => {
      extendDirection = dir;
      extendPreviewFrames = genFrames;
      extendHandleFrames = handleFrames;
      if (!extendPreviewEl && col) {
        extendPreviewEl = el('div', `h3cet-extend-preview ${side === 'left' ? 'is-left' : 'is-right'}`);
        extendPreviewEl.dataset.extendPreview = dir;
        col.append(extendPreviewEl);
      }
      if (extendPreviewEl) {
        const previewW = Math.max(44, Math.round(genFrames * pxPerFrame));
        extendPreviewEl.style.width = `${previewW}px`;
        setText(extendPreviewEl, `+${genFrames}f ${dir === 'head' ? 'Head' : 'Tail'}`);
      }
    };
    const origDurText = `${model.seconds(origVis)} s`;
    const restoreDom = () => {
      clearExtendPreview();
      if (col) {
        col.style.width = origColW;
        col.style.left = origColLeft;
      }
      if (card) card.style.marginLeft = origCardMarginLeft;
      setText(durEl, origDurText);
    };

    const abort = bindPointerDrag({
      target: event.currentTarget ?? card,
      listenerTarget: globalThis.window,
      event,
      onMove: (evt, { dx }) => {
        const df = adapter.deltaPxToFrames(dx);
        const tolerance = adapter.toleranceFrames(8);
        const bypass = isSnapBypass(evt);
        if (mode === 'trim-left') {
          const snapped = resolveSnap(state, {
            id: box.id,
            track: box.track,
            start: clipStart + df,
            end: clipEnd,
            tolerance,
            bypass,
            playhead: editor.playheadFrame,
            audioLanes: editor.audioLanes,
            edge: 'start',
          });
          const snappedDelta = snapped.start - clipStart;
          const mapped = model.visualEdgeDeltaToTrimArgs(state, idx, 'left', snappedDelta);
          pendingTrim = mapped.trimArgs;
          pendingTrimChanged = mapped.changed;
          if (mapped.rawOverflow > 0) {
            const dir = rev ? 'tail' : 'head';
            const elig = canGenerativeExtend(state, idx, dir, { contextFrames: ctx });
            const boundVis = mapped.visible;
            const deltaVis = origVis - boundVis;
            const newW = Math.max(44, origW - deltaVis * pxPerFrame);
            if (isMultitrack) {
              adapter.applyCardGeometry(col, { leftPx: origLeftPx + deltaVis * pxPerFrame, widthPx: newW });
            } else {
              adapter.applyCardGeometry(col, { widthPx: newW });
              if (card) card.style.marginLeft = `${Math.round(deltaVis * pxPerFrame)}px`;
            }
            const edgeFrame = clipStart + deltaVis;
            if (elig.canGenerate && elig.maxGenerativeFrames >= EXTEND_GRID_STEP) {
              const snappedGen = Math.min(
                elig.maxGenerativeFrames,
                EXTEND_GRID_STEP * Math.max(1, Math.round(mapped.rawOverflow / EXTEND_GRID_STEP)),
              );
              const totalVisAfter = boundVis + model.retimedFrames(snappedGen, spd);
              setText(durEl, `${model.seconds(totalVisAfter)} s`);
              showExtendPreview('left', dir, snappedGen, elig.handleFrames);
              adapter.placeGuide(overlays.guide, null);
              overlays.showReadout(
                `Generative Extend ${dir === 'head' ? 'Head' : 'Tail'} +${snappedGen}f (+${model.seconds(snappedGen)}s) · release to configure`,
                adapter.frameToX(edgeFrame),
              );
            } else {
              clearExtendPreview();
              setText(durEl, `${model.seconds(boundVis)} s`);
              adapter.placeGuide(overlays.guide, null);
              overlays.showReadout(elig.reason || 'At rendered boundary', adapter.frameToX(edgeFrame));
            }
            return;
          }
          clearExtendPreview();
          const newVis = mapped.visible;
          const labelKey = mapped.field;
          const deltaVis = origVis - newVis;
          const newW = Math.max(44, origW - deltaVis * pxPerFrame);
          if (isMultitrack) {
            adapter.applyCardGeometry(col, { leftPx: origLeftPx + deltaVis * pxPerFrame, widthPx: newW });
          } else {
            adapter.applyCardGeometry(col, { widthPx: newW });
            if (card) card.style.marginLeft = `${Math.round(deltaVis * pxPerFrame)}px`;
          }
          setText(durEl, `${model.seconds(newVis)} s`);
          const edgeFrame = clipStart + deltaVis;
          adapter.placeGuide(overlays.guide, snapped.guide !== null ? edgeFrame : null);
          const snapTag = snapped.guideKind ? ` · ${snapped.guideKind}` : '';
          overlays.showReadout(`${newVis}f · ${labelKey} ${mapped.value} · ${model.seconds(newVis)}s${snapTag}`, adapter.frameToX(edgeFrame));
        } else if (mode === 'trim-right') {
          const snapped = resolveSnap(state, {
            id: box.id,
            track: box.track,
            start: clipStart,
            end: clipEnd + df,
            tolerance,
            bypass,
            playhead: editor.playheadFrame,
            audioLanes: editor.audioLanes,
            edge: 'end',
          });
          const snappedDelta = snapped.end - clipEnd;
          const mapped = model.visualEdgeDeltaToTrimArgs(state, idx, 'right', snappedDelta);
          pendingTrim = mapped.trimArgs;
          pendingTrimChanged = mapped.changed;
          if (mapped.rawOverflow > 0) {
            const dir = rev ? 'head' : 'tail';
            const elig = canGenerativeExtend(state, idx, dir, { contextFrames: ctx });
            const boundVis = mapped.visible;
            const deltaVis = boundVis - origVis;
            const newW = Math.max(44, origW + deltaVis * pxPerFrame);
            adapter.applyCardGeometry(col, { widthPx: newW });
            const edgeFrame = clipStart + boundVis;
            if (elig.canGenerate && elig.maxGenerativeFrames >= EXTEND_GRID_STEP) {
              const snappedGen = Math.min(
                elig.maxGenerativeFrames,
                EXTEND_GRID_STEP * Math.max(1, Math.round(mapped.rawOverflow / EXTEND_GRID_STEP)),
              );
              const totalVisAfter = boundVis + model.retimedFrames(snappedGen, spd);
              setText(durEl, `${model.seconds(totalVisAfter)} s`);
              showExtendPreview('right', dir, snappedGen, elig.handleFrames);
              adapter.placeGuide(overlays.guide, null);
              overlays.showReadout(
                `Generative Extend ${dir === 'head' ? 'Head' : 'Tail'} +${snappedGen}f (+${model.seconds(snappedGen)}s) · release to configure`,
                adapter.frameToX(edgeFrame),
              );
            } else {
              clearExtendPreview();
              setText(durEl, `${model.seconds(boundVis)} s`);
              adapter.placeGuide(overlays.guide, null);
              overlays.showReadout(elig.reason || 'At rendered boundary', adapter.frameToX(edgeFrame));
            }
            return;
          }
          clearExtendPreview();
          const newVis = mapped.visible;
          const labelKey = mapped.field;
          const deltaVis = newVis - origVis;
          const newW = Math.max(44, origW + deltaVis * pxPerFrame);
          adapter.applyCardGeometry(col, { widthPx: newW });
          setText(durEl, `${model.seconds(newVis)} s`);
          const edgeFrame = clipStart + newVis;
          adapter.placeGuide(overlays.guide, snapped.guide !== null ? edgeFrame : null);
          const snapTag = snapped.guideKind ? ` · ${snapped.guideKind}` : '';
          overlays.showReadout(`${newVis}f · ${labelKey} ${mapped.value} · ${model.seconds(newVis)}s${snapTag}`, adapter.frameToX(edgeFrame));
        } else {
          const snapped = resolveSnap(state, {
            id: box.id,
            track: box.track,
            start: clipStart,
            end: clipEnd + df,
            tolerance,
            bypass,
            playhead: editor.playheadFrame,
            audioLanes: editor.audioLanes,
            edge: 'end',
            grid: {
              exact: Boolean(box.exact),
              fresh,
              context: ctx,
              maxFrames: maxF,
              maxDuration: trackMaxPlayed,
              fallbackFrames: origVis,
              showGridGuide: true,
            },
          });
          nextVal = snapped.end - snapped.start;
          const newW = Math.max(44, origW + (nextVal - origVis) * pxPerFrame);
          adapter.applyCardGeometry(col, { widthPx: newW });
          setText(durEl, `${model.seconds(nextVal)} s`);
          adapter.placeGuide(overlays.guide, snapped.guide);
          const kindLabel = snapped.guideKind && snapped.guideKind !== 'grid'
            ? snapped.guideKind
            : (box.exact ? 'exact' : '17f grid');
          overlays.showReadout(`${nextVal}f · ${kindLabel} · ${model.seconds(nextVal)}s`, adapter.frameToX(snapped.end));
        }
      },
      onEnd: () => {
        this._endDrag = null;
        overlays.destroy();
        this._suppressClickAfterDrag({ edge: true });
        if (extendPreviewFrames > 0 && extendDirection) {
          const dir = extendDirection;
          const initialDeltaFrames = extendPreviewFrames + extendHandleFrames;
          restoreDom();
          if (editor.selected !== idx) editor.select(idx);
          this._openExtendPopover(idx, dir, card ?? col ?? event.currentTarget, { initialDeltaFrames });
          return;
        }
        clearExtendPreview();
        if ((mode === 'trim-left' || mode === 'trim-right') && pendingTrim && pendingTrimChanged) {
          editor.host?.undoStep?.();
          model.trimClip(state, idx, pendingTrim);
          editor.commit();
          editor.host?.undoStep?.();
        } else if (mode === 'resize' && nextVal !== origVis) {
          editor.host?.undoStep?.();
          model.setFrames(state, idx, nextVal, ctx);
          editor.commit();
          editor.host?.undoStep?.();
        } else {
          restoreDom();
        }
      },
      onCancel: () => {
        this._endDrag = null;
        overlays.destroy();
        restoreDom();
      },
    });
    this._endDrag = abort;
  }

  _isClipTrimmable(idx) {
    const state = this.editor?.state;
    const box = state?.boxes?.[idx];
    if (!box || box.freeze) return false;
    const status = this.editor?.statusOf?.(box) ?? null;
    const stName = status?.status ?? 'pending';
    const isRendered = this.editor?.isClipRendered
      ? this.editor.isClipRendered(idx)
      : (stName === 'done' || stName === 'outdated');
    return Boolean(isRendered && model.renderedFrames(state, idx) >= 1);
  }

  _resolveTrimHitZone(event, idx, card) {
    if (!this._isClipTrimmable(idx)) return null;
    const state = this.editor?.state;
    const rect = card?.getBoundingClientRect?.() ?? null;
    const neighbors = model.findAdjacentNeighbors(state, idx);
    const edgePx = 12;

    if (rect && rect.width > 0 && Number.isFinite(event?.clientX)) {
      const relX = event.clientX - rect.left;
      if (relX <= edgePx && neighbors.leftIndex !== null && this._isClipTrimmable(neighbors.leftIndex)) {
        return { mode: 'roll', leftIndex: neighbors.leftIndex, rightIndex: idx };
      }
      if (rect.width - relX <= edgePx && neighbors.rightIndex !== null && this._isClipTrimmable(neighbors.rightIndex)) {
        return { mode: 'roll', leftIndex: idx, rightIndex: neighbors.rightIndex };
      }
    }

    const relY = (rect && rect.height > 0 && Number.isFinite(event?.clientY))
      ? (event.clientY - rect.top) / rect.height
      : 0.25;
    const wantsSlide = Boolean(event?.shiftKey) || relY >= 0.5;
    if (wantsSlide
      && neighbors.leftIndex !== null && neighbors.rightIndex !== null
      && this._isClipTrimmable(neighbors.leftIndex) && this._isClipTrimmable(neighbors.rightIndex)) {
      return { mode: 'slide', index: idx, leftIndex: neighbors.leftIndex, rightIndex: neighbors.rightIndex };
    }
    return { mode: 'slip', index: idx };
  }

  _timelinePxPerFrame(fallbackW, fallbackVis) {
    const contentW = this._layout?.contentW || 0;
    const totalFrames = this._spans?.totalFrames || 0;
    if (contentW > 0 && totalFrames > 0) {
      return Math.max(0.5, contentW / totalFrames);
    }
    return Math.max(0.5, (fallbackW || 160) / Math.max(1, fallbackVis));
  }

  _slipDragStart(event, idx, card) {
    if (event.button !== 0 || this.editor?.readOnly?.length || this.editor?.promptDraftsReady?.() === false) return;
    const editor = this.editor;
    const state = editor.state;
    const box = state.boxes[idx];
    if (!box || !this._isClipTrimmable(idx)) return;
    if (tracks.isBoxOnLockedTrack(state, box)) {
      editor.host?.showToast?.(tracks.trackLockedMessage(state, box.track));
      return;
    }

    const { rendered, trimIn: origIn, trimOut: origOut, visible: origVis } = model.visualEdgeTrimBounds(state, idx);
    const g = this._layout?.geom?.[box.id];
    const pxPerFrame = this._timelinePxPerFrame(g?.w, origVis);
    const clipStart = tracks.startFrame(state, box.id, (_, i) => model.visibleFrames(state, i));
    const adapter = createPixelTrackAdapter({
      frameToX: (f) => this._baseFrameToTrackX(f),
      xToFrame: (x) => this._trackXToBaseFrame(x),
      pxPerFrame,
      trackPadX: TRACK_PAD_X,
      guideOffsetX: RAIL_WIDTH,
    });

    let overlays = null;
    let handleBar = null;
    let handleWin = null;
    let pendingTimelineDelta = 0;
    let pendingDelta = 0;

    const updateHandleIndicator = (nextIn, nextOut) => {
      if (!handleWin || rendered < 1) return;
      const leftPct = (nextIn / rendered) * 100;
      const widthPct = Math.max(4, ((nextOut - nextIn) / rendered) * 100);
      handleWin.style.left = `${leftPct.toFixed(2)}%`;
      handleWin.style.width = `${Math.min(100 - leftPct, widthPct).toFixed(2)}%`;
    };
    const cleanupUi = () => {
      card?.classList?.remove?.('is-trim-slipping');
      handleBar?.remove?.();
      handleBar = null;
      handleWin = null;
      overlays?.destroy?.();
      overlays = null;
    };

    let abort = null;
    abort = bindPointerDrag({
      target: card,
      listenerTarget: globalThis.window,
      event,
      dragThresholdPx: 4,
      onStart: () => {
        this._endDrag?.();
        this._endDrag = () => abort?.();
        card?.classList?.add?.('is-trim-slipping');
        overlays = this._createDragOverlays();
        handleBar = el('div', 'h3cet-slip-handles');
        handleWin = el('div', 'h3cet-slip-window');
        handleBar.append(handleWin);
        card?.append?.(handleBar);
        updateHandleIndicator(origIn, origOut);
        overlays.showReadout(
          `Slip 0f · [${origIn}, ${origOut}) · headroom -${origIn}f / +${rendered - origOut}f`,
          adapter.frameToX(clipStart + Math.round(origVis / 2)),
        );
      },
      onMove: (_evt, { dx }) => {
        const df = adapter.deltaPxToFrames(dx);
        const srcDelta = model.timelineDeltaToSlipSourceDelta(state, idx, df);
        const actual = Math.max(-origIn, Math.min(rendered - origOut, srcDelta));
        pendingTimelineDelta = df;
        pendingDelta = actual;
        const nextIn = origIn + actual;
        const nextOut = origOut + actual;
        updateHandleIndicator(nextIn, nextOut);
        const sign = actual > 0 ? '+' : '';
        overlays.showReadout(
          `Slip ${sign}${actual}f · [${nextIn}, ${nextOut}) · headroom -${nextIn}f / +${rendered - nextOut}f`,
          adapter.frameToX(clipStart + Math.round(origVis / 2)),
        );
      },
      onEnd: (_evt, { dragged }) => {
        this._endDrag = null;
        cleanupUi();
        if (!dragged) return;
        this._suppressClickAfterDrag({ edge: true });
        if (pendingDelta !== 0) {
          editor.host?.undoStep?.();
          model.slipClipByTimelineDelta(state, idx, pendingTimelineDelta);
          editor.commit();
          editor.host?.undoStep?.();
        }
      },
      onCancel: () => {
        this._endDrag = null;
        cleanupUi();
      },
    });
  }

  _rollDragStart(event, leftIndex, rightIndex) {
    if (event.button !== 0 || this.editor?.readOnly?.length || this.editor?.promptDraftsReady?.() === false) return;
    const editor = this.editor;
    const state = editor.state;
    const left = state.boxes[leftIndex];
    const right = state.boxes[rightIndex];
    if (!left || !right || !this._isClipTrimmable(leftIndex) || !this._isClipTrimmable(rightIndex)) return;
    if (tracks.isBoxOnLockedTrack(state, left)) {
      editor.host?.showToast?.(tracks.trackLockedMessage(state, left.track));
      return;
    }
    if (tracks.isBoxOnLockedTrack(state, right)) {
      editor.host?.showToast?.(tracks.trackLockedMessage(state, right.track));
      return;
    }

    const leftVis = model.visibleFrames(state, leftIndex);
    const rightVis = model.visibleFrames(state, rightIndex);
    const leftStart = tracks.startFrame(state, left.id, (_, i) => model.visibleFrames(state, i));
    const initSeamFrame = leftStart + leftVis;
    const leftG = this._layout?.geom?.[left.id];
    const rightG = this._layout?.geom?.[right.id];
    const origLeftW = leftG?.w || 160;
    const origRightW = rightG?.w || 160;
    const origRightX = rightG?.x ?? 0;
    const pxPerFrame = this._timelinePxPerFrame(origLeftW, leftVis);
    const isMultitrack = Boolean(this._spans?.trackMode && tracks.enabled(state));

    const leftEntry = this._videoNodes.get(left.id);
    const rightEntry = this._videoNodes.get(right.id);
    const origLeftColW = leftEntry?.col?.style.width ?? '';
    const origRightColW = rightEntry?.col?.style.width ?? '';
    const origRightColLeft = rightEntry?.col?.style.left ?? '';
    const origLeftDur = `${model.seconds(leftVis)} s`;
    const origRightDur = `${model.seconds(rightVis)} s`;

    const adapter = createPixelTrackAdapter({
      frameToX: (f) => this._baseFrameToTrackX(f),
      xToFrame: (x) => this._trackXToBaseFrame(x),
      pxPerFrame,
      trackPadX: TRACK_PAD_X,
      guideOffsetX: RAIL_WIDTH,
    });

    let overlays = null;
    let playheadCleared = !Number.isFinite(editor.playheadFrame)
      || Math.round(editor.playheadFrame) !== Math.round(initSeamFrame);
    let pendingDelta = 0;

    const restoreDom = () => {
      leftEntry?.card?.classList?.remove?.('is-trim-rolling');
      rightEntry?.card?.classList?.remove?.('is-trim-rolling');
      if (leftEntry?.col) leftEntry.col.style.width = origLeftColW;
      if (rightEntry?.col) {
        rightEntry.col.style.width = origRightColW;
        rightEntry.col.style.left = origRightColLeft;
      }
      if (leftEntry?.durEl) setText(leftEntry.durEl, origLeftDur);
      if (rightEntry?.durEl) setText(rightEntry.durEl, origRightDur);
    };

    let abort = null;
    abort = bindPointerDrag({
      target: event.currentTarget ?? leftEntry?.card ?? rightEntry?.card,
      listenerTarget: globalThis.window,
      event,
      dragThresholdPx: 4,
      onStart: () => {
        this._endDrag?.();
        this._endDrag = () => abort?.();
        leftEntry?.card?.classList?.add?.('is-trim-rolling');
        rightEntry?.card?.classList?.add?.('is-trim-rolling');
        overlays = this._createDragOverlays();
      },
      onMove: (evt, { dx }) => {
        let delta = adapter.deltaPxToFrames(dx);
        const tolerance = adapter.toleranceFrames(8);
        if (!playheadCleared && Math.abs(delta) > tolerance) playheadCleared = true;
        const snapped = resolveSnapFrame(state, initSeamFrame + delta, {
          excludeIds: [left.id, right.id],
          tolerance,
          bypass: isSnapBypass(evt),
          playhead: editor.playheadFrame,
          audioLanes: editor.audioLanes,
          includePlayhead: playheadCleared,
        });
        const snappedDelta = snapped.guide !== null ? snapped.frame - initSeamFrame : null;
        if (snappedDelta !== null) delta = snappedDelta;
        const trial = structuredClone(state);
        const res = model.slideSeam(trial, leftIndex, rightIndex, delta);
        pendingDelta = res.delta;
        const snapHeld = snapped.guide !== null && pendingDelta === snappedDelta;
        const nextLeftVis = leftVis + pendingDelta;
        const nextRightVis = rightVis - pendingDelta;
        const deltaPx = pendingDelta * pxPerFrame;
        if (leftEntry?.col) adapter.applyCardGeometry(leftEntry.col, { widthPx: Math.max(44, origLeftW + deltaPx) });
        if (rightEntry?.col) {
          if (isMultitrack) {
            adapter.applyCardGeometry(rightEntry.col, {
              leftPx: origRightX + deltaPx,
              widthPx: Math.max(44, origRightW - deltaPx),
            });
          } else {
            adapter.applyCardGeometry(rightEntry.col, { widthPx: Math.max(44, origRightW - deltaPx) });
          }
        }
        if (leftEntry?.durEl) setText(leftEntry.durEl, `${model.seconds(nextLeftVis)} s`);
        if (rightEntry?.durEl) setText(rightEntry.durEl, `${model.seconds(nextRightVis)} s`);
        const seamFrame = initSeamFrame + pendingDelta;
        adapter.placeGuide(overlays.guide, snapHeld ? seamFrame : null);
        const sign = pendingDelta > 0 ? '+' : '';
        const snapTag = (snapHeld && snapped.guideKind) ? ` · ${snapped.guideKind}` : '';
        overlays.showReadout(
          `Roll ${sign}${pendingDelta}f · L[${res.left.trim_in}, ${res.left.trim_out}) R[${res.right.trim_in}, ${res.right.trim_out})${snapTag}`,
          adapter.frameToX(seamFrame),
        );
      },
      onEnd: (_evt, { dragged }) => {
        this._endDrag = null;
        overlays?.destroy?.();
        overlays = null;
        if (!dragged) {
          restoreDom();
          return;
        }
        this._suppressClickAfterDrag({ edge: true });
        if (pendingDelta !== 0) {
          leftEntry?.card?.classList?.remove?.('is-trim-rolling');
          rightEntry?.card?.classList?.remove?.('is-trim-rolling');
          editor.host?.undoStep?.();
          model.slideSeam(state, leftIndex, rightIndex, pendingDelta);
          editor.commit();
          editor.host?.undoStep?.();
        } else {
          restoreDom();
        }
      },
      onCancel: () => {
        this._endDrag = null;
        overlays?.destroy?.();
        overlays = null;
        restoreDom();
      },
    });
  }

  _slideDragStart(event, idx, leftIndex, rightIndex) {
    if (event.button !== 0 || this.editor?.readOnly?.length || this.editor?.promptDraftsReady?.() === false) return;
    const editor = this.editor;
    const state = editor.state;
    const left = state.boxes[leftIndex];
    const mid = state.boxes[idx];
    const right = state.boxes[rightIndex];
    if (!left || !mid || !right
      || !this._isClipTrimmable(leftIndex) || !this._isClipTrimmable(idx) || !this._isClipTrimmable(rightIndex)) {
      return;
    }
    for (const participant of [left, mid, right]) {
      if (tracks.isBoxOnLockedTrack(state, participant)) {
        editor.host?.showToast?.(tracks.trackLockedMessage(state, participant.track));
        return;
      }
    }

    const leftVis = model.visibleFrames(state, leftIndex);
    const midVis = model.visibleFrames(state, idx);
    const rightVis = model.visibleFrames(state, rightIndex);
    const midStart = tracks.startFrame(state, mid.id, (_, i) => model.visibleFrames(state, i));
    const midEnd = midStart + midVis;
    const leftG = this._layout?.geom?.[left.id];
    const midG = this._layout?.geom?.[mid.id];
    const rightG = this._layout?.geom?.[right.id];
    const origLeftW = leftG?.w || 160;
    const origMidX = midG?.x ?? 0;
    const origRightW = rightG?.w || 160;
    const origRightX = rightG?.x ?? 0;
    const pxPerFrame = this._timelinePxPerFrame(midG?.w, midVis);
    const isMultitrack = Boolean(this._spans?.trackMode && tracks.enabled(state));

    const leftEntry = this._videoNodes.get(left.id);
    const midEntry = this._videoNodes.get(mid.id);
    const rightEntry = this._videoNodes.get(right.id);
    const origLeftColW = leftEntry?.col?.style.width ?? '';
    const origMidColLeft = midEntry?.col?.style.left ?? '';
    const origRightColW = rightEntry?.col?.style.width ?? '';
    const origRightColLeft = rightEntry?.col?.style.left ?? '';
    const origLeftDur = `${model.seconds(leftVis)} s`;
    const origRightDur = `${model.seconds(rightVis)} s`;

    const adapter = createPixelTrackAdapter({
      frameToX: (f) => this._baseFrameToTrackX(f),
      xToFrame: (x) => this._trackXToBaseFrame(x),
      pxPerFrame,
      trackPadX: TRACK_PAD_X,
      guideOffsetX: RAIL_WIDTH,
    });

    let overlays = null;
    let pendingDelta = 0;

    const restoreDom = () => {
      midEntry?.card?.classList?.remove?.('is-trim-sliding');
      if (leftEntry?.col) leftEntry.col.style.width = origLeftColW;
      if (midEntry?.col) midEntry.col.style.left = origMidColLeft;
      if (rightEntry?.col) {
        rightEntry.col.style.width = origRightColW;
        rightEntry.col.style.left = origRightColLeft;
      }
      if (leftEntry?.durEl) setText(leftEntry.durEl, origLeftDur);
      if (rightEntry?.durEl) setText(rightEntry.durEl, origRightDur);
    };

    let abort = null;
    abort = bindPointerDrag({
      target: midEntry?.card ?? event.currentTarget,
      listenerTarget: globalThis.window,
      event,
      dragThresholdPx: 4,
      onStart: () => {
        this._endDrag?.();
        this._endDrag = () => abort?.();
        midEntry?.card?.classList?.add?.('is-trim-sliding');
        overlays = this._createDragOverlays();
      },
      onMove: (evt, { dx }) => {
        let delta = adapter.deltaPxToFrames(dx);
        const tolerance = adapter.toleranceFrames(8);
        const snapped = resolveSnap(state, {
          id: mid.id,
          track: mid.track,
          start: midStart + delta,
          end: midEnd + delta,
          excludeIds: [left.id, mid.id, right.id],
          tolerance,
          bypass: isSnapBypass(evt),
          playhead: editor.playheadFrame,
          audioLanes: editor.audioLanes,
          edge: 'move',
        });
        const snappedDelta = snapped.guide !== null ? snapped.start - midStart : null;
        if (snappedDelta !== null) delta = snappedDelta;
        const trial = structuredClone(state);
        const res = model.slideClip(trial, idx, delta);
        pendingDelta = res.delta;
        const snapHeld = snapped.guide !== null && pendingDelta === snappedDelta;
        const nextLeftVis = leftVis + pendingDelta;
        const nextRightVis = rightVis - pendingDelta;
        const deltaPx = pendingDelta * pxPerFrame;
        if (leftEntry?.col) adapter.applyCardGeometry(leftEntry.col, { widthPx: Math.max(44, origLeftW + deltaPx) });
        if (midEntry?.col && isMultitrack) adapter.applyCardGeometry(midEntry.col, { leftPx: origMidX + deltaPx });
        if (rightEntry?.col) {
          if (isMultitrack) {
            adapter.applyCardGeometry(rightEntry.col, {
              leftPx: origRightX + deltaPx,
              widthPx: Math.max(44, origRightW - deltaPx),
            });
          } else {
            adapter.applyCardGeometry(rightEntry.col, { widthPx: Math.max(44, origRightW - deltaPx) });
          }
        }
        if (leftEntry?.durEl) setText(leftEntry.durEl, `${model.seconds(nextLeftVis)} s`);
        if (rightEntry?.durEl) setText(rightEntry.durEl, `${model.seconds(nextRightVis)} s`);
        const nextStart = midStart + pendingDelta;
        adapter.placeGuide(overlays.guide, snapHeld ? snapped.guide : null);
        const sign = pendingDelta > 0 ? '+' : '';
        const snapTag = (snapHeld && snapped.guideKind) ? ` · ${snapped.guideKind}` : '';
        overlays.showReadout(
          `Slide ${sign}${pendingDelta}f · L[${res.left.trim_in}, ${res.left.trim_out}) R[${res.right.trim_in}, ${res.right.trim_out})${snapTag}`,
          adapter.frameToX(nextStart + Math.round(midVis / 2)),
        );
      },
      onEnd: (_evt, { dragged }) => {
        this._endDrag = null;
        overlays?.destroy?.();
        overlays = null;
        if (!dragged) {
          restoreDom();
          return;
        }
        this._suppressClickAfterDrag({ edge: true });
        if (pendingDelta !== 0) {
          midEntry?.card?.classList?.remove?.('is-trim-sliding');
          editor.host?.undoStep?.();
          model.slideClip(state, idx, pendingDelta);
          editor.commit();
          editor.host?.undoStep?.();
        } else {
          restoreDom();
        }
      },
      onCancel: () => {
        this._endDrag = null;
        overlays?.destroy?.();
        overlays = null;
        restoreDom();
      },
    });
  }

  _clipDragStart(event, idx, col, card) {
    if (event.button !== 0 || this.editor?.readOnly?.length || this.editor?.promptDraftsReady?.() === false) return;
    const editor = this.editor;
    const state = editor.state;
    const box = state.boxes[idx];
    if (!box) return;
    if (tracks.isBoxOnLockedTrack(state, box)) {
      editor.host?.showToast?.(tracks.trackLockedMessage(state, box.track));
      return;
    }
    const isMultitrack = Boolean(this._spans?.trackMode && tracks.enabled(state));
    const origVis = model.visibleFrames(state, idx);
    const origStart = tracks.startFrame(state, box.id);
    const origTrack = box.track;
    const g = this._layout?.geom?.[box.id];
    const pxPerFrame = Math.max(0.5, (g?.w || 160) / Math.max(1, origVis));
    const origColLeft = col.style.left ?? '';
    const origCardTransform = card.style.transform ?? '';
    const adapter = createPixelTrackAdapter({
      frameToX: (f) => this._baseFrameToTrackX(f),
      xToFrame: (x) => this._trackXToBaseFrame(x),
      pxPerFrame,
      trackPadX: TRACK_PAD_X,
      guideOffsetX: RAIL_WIDTH,
    });

    let overlays = null;
    let slotIndicator = null;
    let targetIdx = idx;
    let targetStart = origStart;
    let targetTrack = origTrack;
    let highlightedRow = null;

    const clearTrackHighlight = () => {
      if (highlightedRow) {
        highlightedRow.classList.remove('is-drag-target');
        highlightedRow = null;
      }
    };
    const cleanupUi = () => {
      card.classList.remove('is-dragging');
      card.style.transform = origCardTransform;
      col.style.left = origColLeft;
      clearTrackHighlight();
      slotIndicator?.remove?.();
      slotIndicator = null;
      overlays?.destroy?.();
      overlays = null;
    };

    const resolveTargetTrackRow = (evt) => {
      const fromPoint = document.elementFromPoint?.(evt.clientX, evt.clientY)?.closest?.('.h3cet-vtrack-row');
      if (fromPoint?.dataset?.videoTrack) return fromPoint;
      const rows = this.videoGrid?.querySelectorAll?.('.h3cet-vtrack-row') ?? [];
      for (const row of rows) {
        const r = row.getBoundingClientRect?.();
        if (r && r.height > 0 && evt.clientY >= r.top && evt.clientY <= r.bottom) return row;
      }
      return null;
    };

    let abort = null;
    abort = bindPointerDrag({
      target: card,
      listenerTarget: globalThis.window,
      event,
      dragThresholdPx: 4,
      onStart: () => {
        this._endDrag?.();
        this._endDrag = () => abort?.();
        card.classList.add('is-dragging');
        overlays = this._createDragOverlays();
        if (!isMultitrack) {
          slotIndicator = el('div', 'h3cet-drop-slot-indicator');
          slotIndicator.hidden = true;
          this.videoTrack?.append?.(slotIndicator);
        }
      },
      onMove: (evt, { dx }) => {
        if (isMultitrack) {
          const df = adapter.deltaPxToFrames(dx);
          const snapped = resolveSnap(state, {
            id: box.id,
            track: box.track,
            start: origStart + df,
            end: origStart + origVis + df,
            tolerance: adapter.toleranceFrames(8),
            bypass: isSnapBypass(evt),
            playhead: editor.playheadFrame,
            audioLanes: editor.audioLanes,
            edge: 'move',
          });
          targetStart = snapped.start;
          const rowEl = resolveTargetTrackRow(evt);
          const candidateTrack = rowEl?.dataset?.videoTrack;
          const validTrack = candidateTrack && state.tracks?.some((t) => t.id === candidateTrack && t.type === 'video');
          targetTrack = validTrack ? candidateTrack : origTrack;
          clearTrackHighlight();
          if (validTrack && rowEl) {
            rowEl.classList.add('is-drag-target');
            highlightedRow = rowEl;
          }
          const trackX = adapter.frameToX(targetStart);
          col.style.left = `${Math.max(0, Math.round(trackX - TRACK_PAD_X))}px`;
          adapter.placeGuide(overlays.guide, snapped.guide);
          const trackObj = state.tracks?.find((t) => t.id === targetTrack);
          const snapTag = snapped.guideKind ? ` · ${snapped.guideKind}` : '';
          overlays.showReadout(
            `Clip ${idx + 1} → ${trackObj?.name || targetTrack} · f${targetStart} (${model.seconds(targetStart)}s)${snapTag}`,
            trackX,
          );
          return;
        }

        // Single-track drag-to-reorder
        card.style.transform = `translateX(${Math.round(dx)}px)`;
        const clipItems = (this._spans?.items ?? []).filter((it) => it.kind === 'clip');
        const curGeom = this._layout?.geom?.[box.id];
        const draggedCenterX = (curGeom?.x ?? 0) + (curGeom?.w ?? 160) / 2 + dx;
        let nextSlot = clipItems.length - 1;
        let indicatorX = TRACK_PAD_X;
        for (let i = 0; i < clipItems.length; i += 1) {
          const item = clipItems[i];
          const ig = this._layout?.geom?.[item.id];
          if (!ig) continue;
          const mid = ig.x + ig.w / 2;
          if (draggedCenterX < mid) {
            nextSlot = i;
            indicatorX = TRACK_PAD_X + ig.x;
            break;
          }
          indicatorX = TRACK_PAD_X + ig.x + ig.w;
        }
        targetIdx = Math.max(0, Math.min(state.boxes.length - 1, nextSlot));
        if (slotIndicator) {
          slotIndicator.hidden = false;
          slotIndicator.style.left = `${Math.round(indicatorX)}px`;
        }
        overlays.showReadout(
          targetIdx === idx ? `Clip ${idx + 1}` : `Move Clip ${idx + 1} → #${targetIdx + 1}`,
          indicatorX,
        );
      },
      onEnd: (_evt, { dragged }) => {
        if (!dragged) return;
        this._endDrag = null;
        cleanupUi();
        this._suppressNextClipClick = true;
        setTimeout(() => { this._suppressNextClipClick = false; }, 0);
        if (isMultitrack) {
          if (targetStart !== origStart || targetTrack !== origTrack) {
            editor.trackEditor?.mutate?.((s) => {
              placeClip(s, box.id, targetTrack, targetStart);
              return box.id;
            });
          }
          return;
        }
        const delta = targetIdx - idx;
        if (delta !== 0) {
          const ctx = editor.host?.context?.() ?? 39;
          const trial = model.parseState(model.serialize(state));
          model.moveBox(trial, idx, delta, ctx);
          const stacked = trial.boxes.findIndex((_b, i) => continueAfterStack(trial, i));
          editor.host?.undoStep?.();
          const movedTo = model.moveBox(state, idx, delta, ctx);
          if (stacked >= 0) state.boxes[stacked + 1].cut = true;
          editor.selected = movedTo;
          editor.selectionAnchor = movedTo;
          editor.selectedIds = new Set([box.id]);
          editor.commit();
          editor.host?.undoStep?.();
          if (stacked >= 0) editor.host?.showUndoToast?.(`Switched clip ${stacked + 2} to Cut after reorder`);
        }
      },
      onCancel: () => {
        this._endDrag = null;
        cleanupUi();
      },
    });
  }

  _rangeHandleDragStart(event, bound, bandEl) {
    if (event.button !== 0 || this.editor?.readOnly?.length || this.editor?.promptDraftsReady?.() === false) return;
    event.preventDefault();
    event.stopPropagation();
    this._endDrag?.();
    const editor = this.editor;
    const state = editor.state;
    const spans = this._spans;
    const layout = this._layout;
    if (!spans || !layout) return;
    const origIn = editor.rangeIn;
    const origOut = editor.rangeOut;
    const initFrame = bound === 'in' ? (Number.isFinite(origIn) ? origIn : 0) : (Number.isFinite(origOut) ? origOut : spans.baseFrames);
    const maxFrame = Math.max(0, spans.baseFrames ?? model.totalFrames(state));
    const pxPerFrame = Math.max(0.2, layout.contentW / Math.max(1, spans.totalFrames || 1));
    const adapter = createPixelTrackAdapter({
      frameToX: (f) => this._baseFrameToTrackX(f),
      xToFrame: (x) => this._trackXToBaseFrame(x),
      pxPerFrame,
      trackPadX: TRACK_PAD_X,
      guideOffsetX: RAIL_WIDTH,
    });
    const overlays = this._createDragOverlays();
    const handleEl = event.currentTarget;
    const origHandleLeft = handleEl?.style.left ?? '';
    const origBandLeft = bandEl?.style.left ?? '';
    const origBandWidth = bandEl?.style.width ?? '';
    let nextFrame = initFrame;

    const restoreDom = () => {
      if (handleEl) handleEl.style.left = origHandleLeft;
      if (bandEl) {
        bandEl.style.left = origBandLeft;
        bandEl.style.width = origBandWidth;
      }
    };

    const abort = bindPointerDrag({
      target: handleEl,
      listenerTarget: globalThis.window,
      event,
      onMove: (evt, { dx }) => {
        const df = adapter.deltaPxToFrames(dx);
        const minF = bound === 'out' && Number.isFinite(origIn) ? origIn + 1 : 0;
        const maxF = bound === 'in' && Number.isFinite(origOut) ? origOut - 1 : maxFrame;
        const snapped = resolveSnapFrame(state, initFrame + df, {
          tolerance: adapter.toleranceFrames(8),
          bypass: isSnapBypass(evt),
          playhead: editor.playheadFrame,
          audioLanes: editor.audioLanes,
          minFrame: Math.min(minF, maxF),
          maxFrame: Math.max(minF, maxF),
        });
        nextFrame = snapped.frame;
        const xPos = adapter.frameToX(nextFrame);
        if (handleEl) handleEl.style.left = `${xPos}px`;
        if (bandEl && bandEl !== handleEl && Number.isFinite(origIn) && Number.isFinite(origOut)) {
          const inX = bound === 'in' ? xPos : adapter.frameToX(origIn);
          const outX = bound === 'out' ? xPos : adapter.frameToX(origOut);
          bandEl.style.left = `${Math.min(inX, outX)}px`;
          bandEl.style.width = `${Math.max(1, Math.abs(outX - inX))}px`;
        }
        adapter.placeGuide(overlays.guide, snapped.guide);
        const snapTag = snapped.guideKind ? ` · ${snapped.guideKind}` : '';
        overlays.showReadout(`${bound === 'in' ? 'In' : 'Out'} f${nextFrame} (${model.seconds(nextFrame)}s)${snapTag}`, xPos);
      },
      onEnd: () => {
        this._endDrag = null;
        overlays.destroy();
        if (nextFrame !== initFrame) {
          if (bound === 'in') editor.setRangeIn?.(nextFrame);
          else editor.setRangeOut?.(nextFrame);
        } else {
          restoreDom();
        }
      },
      onCancel: () => {
        this._endDrag = null;
        overlays.destroy();
        restoreDom();
      },
    });
    this._endDrag = abort;
  }

  _audioDragStart(event, clip, mode, bar) {
    if (event.button !== 0 || this.editor?.readOnly?.length || this.editor?.promptDraftsReady?.() === false) return;
    if (tracks.isAudioClipOnLockedTrack(this.editor.state, clip)) {
      this.editor.host?.showToast?.(tracks.trackLockedMessage(this.editor.state, clip.track));
      return;
    }
    if (clip.box_windows || (mode !== 'move' && model.audioSourceDuration(clip) === null)) return;
    const editor = this.editor;
    const state = editor.state;
    const spans = this._spans;
    const layout = this._layout;
    if (!spans || !layout) return;
    const before = { ...clip };
    const totalSec = Math.max(1 / model.FPS, (spans.totalFrames || 1) / model.FPS);
    const pxPerFrame = Math.max(0.2, layout.contentW / Math.max(1, spans.totalFrames || 1));
    const adapter = createPixelTrackAdapter({
      frameToX: (f) => this._baseFrameToTrackX(f),
      xToFrame: (x) => this._trackXToBaseFrame(x),
      pxPerFrame,
      trackPadX: TRACK_PAD_X,
      guideOffsetX: RAIL_WIDTH,
    });
    const origLeft = bar.style.left ?? '';
    const origWidth = bar.style.width ?? '';
    const threshold = mode === 'move' || mode === 'source' ? 4 : 0;
    let overlays = null;
    let preview = null;
    let nextSourceStart = before.source_start ?? 0;

    const cleanupUi = () => {
      bar.classList.remove('is-dragging');
      overlays?.destroy?.();
      overlays = null;
    };
    const restoreDom = () => {
      bar.style.left = origLeft;
      bar.style.width = origWidth;
    };

    let abort = null;
    abort = bindPointerDrag({
      target: event.currentTarget ?? bar,
      listenerTarget: globalThis.window,
      event,
      dragThresholdPx: threshold,
      onStart: () => {
        this._endDrag?.();
        this._endDrag = () => abort?.();
        bar.classList.add('is-dragging');
        overlays = this._createDragOverlays();
      },
      onMove: (evt, { dx }) => {
        const df = adapter.deltaPxToFrames(dx);
        const bypass = isSnapBypass(evt);
        if (mode === 'source') {
          const deltaSec = df / model.FPS;
          const srcDur = model.audioSourceDuration(before) ?? (before.source_start + before.duration);
          nextSourceStart = Math.max(0, Math.min((before.source_start ?? 0) + deltaSec, srcDur - before.duration));
          const deltaActualFrames = Math.round((nextSourceStart - (before.source_start ?? 0)) * model.FPS);
          const sign = deltaActualFrames > 0 ? '+' : '';
          overlays.showReadout(
            `@${clip.slot} slip ${sign}${deltaActualFrames}f · src ${nextSourceStart.toFixed(2)}s`,
            this._secToTrackX(before.start),
          );
          return;
        }
        const startF = Math.round((before.start ?? 0) * model.FPS);
        const endF = Math.round(((before.start ?? 0) + (before.duration ?? 0)) * model.FPS);
        const edge = mode === 'left' ? 'start' : mode === 'right' ? 'end' : 'move';
        const snapped = resolveSnap(state, {
          start: mode === 'right' ? startF : startF + df,
          end: mode === 'left' ? endF : endF + df,
          tolerance: adapter.toleranceFrames(8),
          bypass,
          playhead: editor.playheadFrame,
          audioLanes: editor.audioLanes,
          edge,
        });
        const appliedDf = mode === 'right' ? snapped.end - endF : snapped.start - startF;
        preview = model.editAudioClip(before, mode, appliedDf / model.FPS);
        const x0 = this._secToTrackX(preview.start) - TRACK_PAD_X;
        const x1 = this._secToTrackX(Math.min(totalSec, preview.start + preview.duration), { end: true }) - TRACK_PAD_X;
        bar.style.left = `${Math.max(0, x0)}px`;
        bar.style.width = `${Math.max(36, x1 - x0)}px`;
        const guideFrame = snapped.guide !== null
          ? Math.round((mode === 'right' ? preview.start + preview.duration : preview.start) * model.FPS)
          : null;
        adapter.placeGuide(overlays.guide, guideFrame);
        const snapTag = snapped.guideKind ? ` · ${snapped.guideKind}` : '';
        overlays.showReadout(
          `@${clip.slot} · ${preview.start.toFixed(2)}s · ${preview.duration.toFixed(2)}s${snapTag}`,
          this._secToTrackX(mode === 'right' ? preview.start + preview.duration : preview.start),
        );
      },
      onEnd: (_evt, { dragged }) => {
        if (!dragged) return;
        this._endDrag = null;
        cleanupUi();
        bar._suppressNextAudioClick = true;
        setTimeout(() => { bar._suppressNextAudioClick = false; }, 0);
        const liveClip = (editor.state?.audio_clips ?? []).find((c) => c.slot === clip.slot) ?? clip;
        if (mode === 'source') {
          if (Math.abs(nextSourceStart - (before.source_start ?? 0)) > 1e-6) {
            editor.host?.undoStep?.();
            setAudioClipSourceStart(liveClip, nextSourceStart);
            editor.commit();
            editor.host?.undoStep?.();
          }
          return;
        }
        const changed = preview && (
          Math.abs(preview.start - before.start) > 1e-6
          || Math.abs(preview.duration - before.duration) > 1e-6
          || Math.abs(preview.source_start - before.source_start) > 1e-6
        );
        if (changed) {
          editor.host?.undoStep?.();
          model.applyAudioClipEdit(liveClip, preview);
          editor.commit();
          editor.host?.undoStep?.();
        } else {
          restoreDom();
        }
      },
      onCancel: () => {
        this._endDrag = null;
        cleanupUi();
        restoreDom();
      },
    });
  }

  _openEndCapPopover(anchorEl) {
    const editor = this.editor;
    const state = editor.state;
    const readOnly = (editor.readOnly?.length ?? 0) > 0;
    const hasBoxes = state.boxes.length > 0;
    this._openAnchoredPopover('end-cap', anchorEl, (pop) => {
      pop.append(el('div', 'h3cet-pop-title', hasBoxes ? 'Add what happens next' : 'Add first clip'));
      const list = el('div', 'h3cet-pop-list');
      const addWithJoin = (kind) => {
        if (readOnly || editor.promptDraftsReady?.() === false) return;
        this._closeSubPopover();
        this._calmDeselected = false;
        editor.addBox();
        const liveState = editor.state;
        const newIdx = Number.isInteger(editor.selected) && editor.selected >= 0 && editor.selected < liveState.boxes.length
          ? editor.selected
          : liveState.boxes.length - 1;
        const added = liveState.boxes[newIdx];
        if (newIdx > 0 && kind && added && model.joinKind(added) !== kind) {
          editor.host?.undoStep?.();
          model.setJoin(liveState, newIdx, kind, '', editor.host.context());
          editor.commit();
          editor.host?.undoStep?.();
        }
      };
      if (hasBoxes) {
        const lastIdx = model.lastClipIndex(state);
        if (!readOnly && lastIdx !== null) {
          const lastBox = state.boxes[lastIdx];
          const lastTrackLocked = tracks.isBoxOnLockedTrack(state, lastBox);
          const lastStatus = editor.statusOf?.(lastBox) ?? null;
          const lastStName = lastStatus?.status ?? 'pending';
          const lastRendered = editor.isClipRendered ? editor.isClipRendered(lastIdx) : (lastStName === 'done' || lastStName === 'outdated');
          const lastElig = (lastRendered && !lastTrackLocked)
            ? canGenerativeExtend(state, lastIdx, 'tail', { contextFrames: editor.host?.context?.() ?? 39 })
            : null;
          if (lastElig?.allowed) {
            const extBtn = el('button', 'h3cet-pop-item');
            extBtn.type = 'button';
            extBtn.dataset.action = 'extend-last-clip';
            extBtn.append(
              el('span', null, 'Extend last clip…'),
              el('span', 'h3cet-lbl', `Clip ${lastIdx + 1} tail`),
            );
            extBtn.addEventListener('click', () => {
              this._closeSubPopover();
              if (editor.selected !== lastIdx) editor.select(lastIdx);
              this._openExtendPopover(lastIdx, 'tail', anchorEl);
            });
            list.append(extBtn);
          }
        }
        for (const kind of ['continue', 'cut', 'new_scene']) {
          const meta = JOIN_META[kind];
          const btn = el('button', 'h3cet-pop-item');
          btn.type = 'button';
          btn.dataset.addJoin = kind;
          btn.append(el('span', null, `+ ${meta.label}`), el('span', 'h3cet-lbl', meta.desc.split(' ').slice(0, 3).join(' ')));
          btn.addEventListener('click', () => addWithJoin(kind));
          list.append(btn);
        }
      } else {
        const btn = el('button', 'h3cet-pop-item', '+ New clip');
        btn.type = 'button';
        btn.dataset.addJoin = 'first';
        btn.addEventListener('click', () => addWithJoin(null));
        list.append(btn);
      }
      if (typeof editor.host?.importVideo === 'function') {
        const imp = el('button', 'h3cet-pop-item', 'Import video file…');
        imp.type = 'button';
        imp.dataset.action = 'import-video';
        imp.addEventListener('click', () => {
          this._closeSubPopover();
          editor.chooseImportVideos?.();
        });
        list.append(imp);
      }
      pop.append(list);
    });
  }

  _renderEditsStrip(state, selIdx, activeBox) {
    const patches = activeBox?.patches ?? [];
    if (!activeBox || selIdx == null || !patches.length) {
      this.editsRow.hidden = true;
      this._editsStructKey = '';
      return;
    }
    this.editsRow.hidden = false;
    const editor = this.editor;
    const readOnly = (editor.readOnly?.length ?? 0) > 0;
    const elig = editor.flattenEligibilityOf?.(selIdx);
    const key = JSON.stringify([
      activeBox.id, selIdx, readOnly, Boolean(editor.queuing), Boolean(editor.flattening),
      elig?.mode ?? null, elig?.blocked ?? null,
      patches.map((p) => [p.id, p.kind, p.in_frame, p.out_frame, Boolean(p.bypass)]),
    ]);
    if (key === this._editsStructKey) return;
    this._editsStructKey = key;
    const nodes = [el('span', 'h3cet-lbl', `Clip ${selIdx + 1}:`)];
    for (const patch of patches) {
      const chip = el('div', `h3cet-patch-chip kind-${patch.kind}${patch.bypass ? ' is-bypassed' : ''}`);
      chip.dataset.patchId = patch.id;
      const lbl = patch.kind === 'audio_patch' ? 'Audio'
        : patch.kind === 'keyframe_chunk' ? 'Fix frame'
        : patch.kind === 'take' ? 'Take layer'
        : 'AI chunk';
      const secA = (patch.in_frame / model.FPS).toFixed(1);
      const secB = (patch.out_frame / model.FPS).toFixed(1);
      const openBtn = el('button', 'h3cet-btn', `${lbl} ${secA}–${secB}s`);
      openBtn.type = 'button';
      openBtn.title = 'Inspect this layered edit in Patch Inspector';
      openBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        editor.inspect?.({ kind: 'patch', boxId: activeBox.id, patchId: patch.id });
        this._minimizeTo({ page: 'patch' });
      });
      const eyeBtn = el('button', 'h3cet-btn is-icon');
      eyeBtn.type = 'button';
      eyeBtn.disabled = readOnly;
      eyeBtn.title = patch.bypass ? 'Re-enable edit' : 'Bypass edit (A/B)';
      eyeBtn.setAttribute('aria-label', `Bypass patch ${patch.id}`);
      eyeBtn.setAttribute('aria-pressed', String(Boolean(patch.bypass)));
      eyeBtn.append(icon(patch.bypass ? 'eyeOff' : 'eye'));
      eyeBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        editor.togglePatchBypass?.(activeBox.id, patch.id);
      });
      chip.append(openBtn, eyeBtn);
      nodes.push(chip);
    }
    if (elig) {
      const flattening = Boolean(editor.flattening);
      const bakeBtn = el('button', 'h3cet-btn is-primary', FLATTEN_COPY.buttonLabelFor(elig.mode, { flattening }));
      bakeBtn.type = 'button';
      bakeBtn.dataset.action = 'bake-edits';
      bakeBtn.disabled = readOnly || Boolean(editor.queuing) || flattening || Boolean(elig.blocked);
      if (flattening) bakeBtn.setAttribute('aria-busy', 'true');
      bakeBtn.title = elig.blocked
        ? (elig.reason || FLATTEN_COPY.defaultTooltip)
        : elig.mode === 'instant'
          ? FLATTEN_COPY.instantTooltip(selIdx + 1, elig.reason)
          : FLATTEN_COPY.gpuTooltip(selIdx + 1, elig.reason);
      bakeBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        editor.flattenClip?.(selIdx);
      });
      nodes.push(bakeBtn);
    }
    this.editsTrack.replaceChildren(...nodes);
  }

  // Calm, fixed-height Prompt Lane (NO expanded controls in advance; clicking any card opens the Floating Composer!).
  _renderPromptLane(state, spans, layout, selIdx, connected) {
    this.promptLaneSlot.hidden = !spans.items.length;
    if (!spans.items.length) {
      this._promptStructKey = '';
      this._promptNodes.clear();
      this.promptGrid.replaceChildren();
      return;
    }
    if (this.promptFieldSelect.value !== this._promptField) {
      this.promptFieldSelect.value = this._promptField;
    }

    const vTracks = spans.trackMode ? (state.tracks ?? []).filter((t) => t.type === 'video') : [];
    const structKey = JSON.stringify([
      spans.trackMode,
      vTracks.map((t) => t.id),
      spans.items.map((it) => [it.kind, it.id, it.frames, it.track ?? '']),
    ]);

    if (structKey === this._promptStructKey && this._promptNodes.size === spans.items.length) {
      this._applyLayoutWidths(spans, layout);
      this._updatePromptCardTexts();
      this._syncPromptSelectionClasses(selIdx);
      return;
    }
    this._promptStructKey = structKey;
    this._promptNodes.clear();
    this._ptrackRows = [];
    this.promptGrid.classList.toggle('is-multitrack', Boolean(spans.trackMode));

    const buildPromptCell = (it, w) => {
      if (it.kind === 'bridge') {
        const br = it.bridge;
        const cell = el('button', 'h3cet-prompt-cell is-bridge');
        cell.type = 'button';
        cell.style.width = `${w}px`;
        cell.dataset.promptBridge = br.before;

        const head = el('div', 'h3cet-p-head');
        const camPill = el('span', 'h3cet-p-pill', it.cameraLabel || 'Bridge');
        const hint = el('span', 'h3cet-p-edit-hint');
        hint.append(icon('write'));
        head.append(camPill, hint);

        const preview = el('div', 'h3cet-p-preview');
        const foot = el('div', 'h3cet-p-foot');
        const meta = el('span', 'h3cet-p-foot-meta', `${model.seconds(it.frames)} s · ${describeBridgeBadge(it.mode)}`);
        meta.title = describeBridgeMode(it.mode);
        foot.append(meta);
        cell.append(head, preview, foot);
        setAccessibleLabel(cell, { description: `Edit Bridge before Clip ${it.boxIndex + 1} prompt` });
        cell.addEventListener('click', (event) => {
          event.stopPropagation();
          this._closeSubPopover();
          this._calmDeselected = false;
          if (this.editor.selected !== it.boxIndex) this.editor.select(it.boxIndex);
          this._selectedBridgeBefore = br.before;
          this._updateVisualMemoryAndSelection();
          this.openBridgeComposer(br.before, it.boxIndex, cell);
        });
        this._promptNodes.set(it.id, { kind: 'bridge', cell, camPill, preview, meta, before: br.before, boxIndex: it.boxIndex });
        return cell;
      }

      const box = it.box;
      const idx = it.index;
      const cell = el('button', 'h3cet-prompt-cell');
      cell.type = 'button';
      cell.style.width = `${w}px`;
      cell.dataset.promptClip = box.id;
      cell.dataset.widthTier = cardWidthTier(w);

      const head = el('div', 'h3cet-p-head');
      const pillsWrap = el('span', 'h3cet-group');
      pillsWrap.style.gap = '3px';
      pillsWrap.style.minWidth = '0';
      pillsWrap.style.overflow = 'hidden';
      // Pre-allocated pill slots (0 childList adds/removes on selection or text updates!)
      const layerPill = el('span', 'h3cet-p-pill layer-b');
      layerPill.hidden = true;
      const infoPill = el('span', 'h3cet-p-pill');
      infoPill.hidden = true;
      const dlgPill = el('span', 'h3cet-p-pill dlg', '<d>');
      dlgPill.hidden = true;
      pillsWrap.append(layerPill, infoPill, dlgPill);
      const editHint = el('span', 'h3cet-p-edit-hint');
      editHint.append(icon('write'));
      head.append(pillsWrap, editHint);

      const preview = el('div', 'h3cet-p-preview');
      const foot = el('div', 'h3cet-p-foot');
      const footMeta = el('span', 'h3cet-p-foot-meta');
      const footMem = el('span', 'h3cet-calm-mem');
      footMem.hidden = true;
      foot.append(footMeta, footMem);
      cell.append(head, preview, foot);
      setAccessibleLabel(cell, { description: `Edit Clip ${idx + 1} prompt and settings` });

      cell.addEventListener('click', (event) => {
        event.stopPropagation();
        this._closeSubPopover();
        this._calmDeselected = false;
        this._selectedBridgeBefore = null;
        const multiGesture = Boolean(event.shiftKey || event.ctrlKey || event.metaKey);
        if (multiGesture) {
          this.editor.selectClip(idx, event);
          this.closeComposer();
          return;
        }
        if (this.editor.selected !== idx || this._isMultiSelected()) this.editor.selectClip(idx, event);
        else this._updateVisualMemoryAndSelection();
        this.openClipComposer(idx, this.editor.picked ?? null, cell);
      });

      this._promptNodes.set(it.id, { kind: 'clip', idx, boxId: box.id, cell, layerPill, infoPill, dlgPill, preview, footMeta, footMem });
      return cell;
    };

    const nodes = [];
    if (spans.trackMode && vTracks.length) {
      for (const track of vTracks) {
        const trackItems = spans.items.filter((it) => (it.track ?? vTracks[0].id) === track.id);
        if (!trackItems.length) continue;
        const pRow = el('div', 'h3cet-ptrack-row');
        pRow.dataset.promptTrack = track.id;
        pRow.style.width = `${layout.contentW}px`;
        this._ptrackRows.push(pRow);
        for (const it of trackItems) {
          const g = layout.geom[it.id];
          const cell = buildPromptCell(it, g.w);
          cell.style.left = `${g.x}px`;
          pRow.append(cell);
        }
        nodes.push(pRow);
      }
    } else {
      spans.items.forEach((it, itemIdx) => {
        const w = layout.widths[it.id];
        if (itemIdx > 0) {
          const seam = el('div', 'h3cet-prompt-seam');
          seam.append(el('div', 'h3cet-prompt-seam-line'));
          nodes.push(seam);
        }
        nodes.push(buildPromptCell(it, w));
      });
    }

    this.promptGrid.replaceChildren(...nodes);
    this._updatePromptCardTexts();
    this._syncPromptSelectionClasses(selIdx);
  }

  _updatePromptCardTexts() {
    const state = this.editor?.state;
    if (!state || !this._spans) return;
    const selIdx = this._activeClipIndex();
    for (const it of this._spans.items) {
      const entry = this._promptNodes.get(it.id);
      if (!entry) continue;
      if (it.kind === 'bridge') {
        const br = it.bridge;
        const txt = String(br.prompt ?? '').trim();
        setText(entry.camPill, it.cameraLabel || 'Bridge');
        setText(entry.preview, txt || 'Click to write bridge prompt…');
        entry.preview.classList.toggle('is-placeholder', !txt);
        setAccessibleLabel(entry.cell, { description: `Edit Bridge before Clip ${it.boxIndex + 1} prompt` });
        continue;
      }
      const box = it.box;
      const idx = it.index;
      const isSel = selIdx === idx && !this._selectedBridgeBefore;
      const layerId = isSel ? this.editor.picked : null;
      const video = layerId ? (box.layers ?? []).find((l) => l.id === layerId) ?? box : box;
      const summary = this._summaryOf(state, box, layerId);

      // Update pre-allocated pill slots in place (0 childList mutations!)
      if (layerId) {
        entry.layerPill.hidden = false;
        setText(entry.layerPill, summary.layerLabel.split('·')[0].trim());
      } else {
        entry.layerPill.hidden = true;
      }
      if (summary.isMultiShot) {
        entry.infoPill.hidden = false;
        entry.infoPill.className = 'h3cet-p-pill';
        setText(entry.infoPill, `${summary.shots.length} shots`);
        entry.dlgPill.hidden = !summary.hasDialogue;
      } else if (summary.cameraLabel) {
        entry.infoPill.hidden = false;
        entry.infoPill.className = 'h3cet-p-pill cam';
        setText(entry.infoPill, summary.cameraLabel);
        entry.dlgPill.hidden = true;
      } else {
        entry.infoPill.hidden = true;
        entry.dlgPill.hidden = true;
      }

      const txt = readLaneFieldText(box, video, summary, this._promptField, 0).trim();
      const fallback = box.beat?.trim() || `Click to write Clip ${idx + 1} prompt…`;
      setText(entry.preview, txt || fallback);
      entry.preview.classList.toggle('is-placeholder', !txt);

      const secLabel = summary.sections.count > 0 ? `${summary.sections.count}/${summary.sections.total} sections` : 'Empty';
      setText(entry.footMeta, summary.soundText ? `${secLabel} · Sound` : secLabel);
      if (idx > 0 && !layerId && box.memory && box.memory !== 'off') {
        entry.footMem.hidden = false;
        entry.footMem.className = `h3cet-calm-mem mem-${box.memory}`;
        setText(entry.footMem, memoryChipLabel(box));
      } else {
        entry.footMem.hidden = true;
      }
      entry.cell.classList.toggle('is-layer-b', Boolean(layerId));
      if (layerId) entry.cell.dataset.promptLayer = layerId;
      else delete entry.cell.dataset.promptLayer;
      setAccessibleLabel(entry.cell, { description: `Edit Clip ${idx + 1} prompt and settings` });
    }
  }

  _syncPromptSelectionClasses(selIdx) {
    for (const [, entry] of this._promptNodes) {
      if (entry.kind === 'bridge') {
        const isSel = this._selectedBridgeBefore === entry.before;
        const isOpen = this._composerTarget?.kind === 'bridge' && this._composerTarget.before === entry.before;
        entry.cell.classList.toggle('is-selected', isSel);
        entry.cell.classList.toggle('is-composer-open', isOpen);
      } else {
        const isSel = selIdx === entry.idx && !this._selectedBridgeBefore;
        const isOpen = this._composerTarget?.kind === 'clip' && this._composerTarget.boxId === entry.boxId;
        entry.cell.classList.toggle('is-selected', isSel);
        entry.cell.classList.toggle('is-composer-open', isOpen);
      }
    }
  }

  // Initialize static <defs> markers & reusable SVG layers ONCE (0 childList adds/removes on click/zoom!).
  _initMemoryBandSvg(svg, side) {
    const defs = svgEl('defs');
    const pfx = side === 'above' ? 'h3cet-top' : 'h3cet-bot';
    const addArrow = (id, color) => {
      const m = svgEl('marker', {
        id, viewBox: '0 0 10 10', refX: '7.5', refY: '5', markerWidth: '7', markerHeight: '7', orient: 'auto',
      });
      m.append(svgEl('path', {
        d: 'M2 2 L7.8 5 L2 8', fill: 'none', stroke: color, 'stroke-width': '1.8', 'stroke-linecap': 'round', 'stroke-linejoin': 'round',
      }));
      defs.append(m);
    };
    addArrow(`${pfx}-scene`, '#56cc8a');
    addArrow(`${pfx}-scene_tail`, '#56cc8a');
    addArrow(`${pfx}-cast`, '#b48ef0');
    addArrow(`${pfx}-selected`, '#8ee068');
    const pathsLayer = svgEl('g', { 'aria-hidden': 'true' });
    const pillsLayer = svgEl('g');
    svg.append(defs, pathsLayer, pillsLayer);
    return { pfx, pathsLayer, pillsLayer, paths: [], pills: [] };
  }

  _hideMemoryPool(pool, fromPathIdx = 0, fromPillIdx = 0) {
    for (let i = fromPathIdx; i < pool.paths.length; i += 1) {
      const item = pool.paths[i];
      item.path.style.display = 'none';
      item.dot.style.display = 'none';
      item.path.removeAttribute('data-bus');
      item.path.removeAttribute('data-mem-kind');
      item.path.removeAttribute('data-from');
      item.path.removeAttribute('data-to');
    }
    for (let i = fromPillIdx; i < pool.pills.length; i += 1) {
      const item = pool.pills[i];
      item.bus = null;
      item.g.style.display = 'none';
      item.g.setAttribute('tabindex', '-1');
      item.g.removeAttribute('data-bus-pill');
      item.g.removeAttribute('data-side');
    }
  }

  // Draws ALL visual memory links (Scene, End of prev, Cast, Pinned) in ONE unified Memory band above Video.
  // Keeps botMemRow permanently hidden (0px) so nothing ever crosses the nested Bridges lane below Video!
  _drawMemoryBands(buses, selIdx) {
    const list = Array.isArray(buses) ? buses : [];
    this._renderMemoryBand(this.topMemRow, this.topMemSvg, this._topMemPool, list, 'above', selIdx);
    this.botMemRow.hidden = true;
    this._hideMemoryPool(this._botMemPool, 0, 0);
  }

  _renderMemoryBand(rowEl, svg, pool, buses, side, selIdx) {
    if (!buses.length || !this._layout) {
      rowEl.hidden = true;
      this._hideMemoryPool(pool, 0, 0);
      return;
    }
    const maxTier = buses.reduce((m, b) => Math.max(m, b.tier), 0);
    const bandH = (maxTier + 1) * 24 + 14;
    const trackW = this._layout.totalW + TRACK_PAD_X * 2;
    rowEl.hidden = false;
    rowEl.style.height = `${bandH}px`;
    rowEl.style.minHeight = `${bandH}px`;
    svg.setAttribute('width', String(trackW));
    svg.setAttribute('height', String(bandH));
    svg.setAttribute('viewBox', `0 0 ${trackW} ${bandH}`);

    const byOrigin = new Map();
    for (const bus of buses) {
      if (!byOrigin.has(bus.fromId)) byOrigin.set(bus.fromId, []);
      byOrigin.get(bus.fromId).push(bus);
    }
    for (const list of byOrigin.values()) list.sort((a, b) => (a.tier - b.tier) || (a.frame - b.frame));
    const dstTotals = new Map();
    const dstSeen = new Map();
    for (const bus of buses) dstTotals.set(bus.toId, (dstTotals.get(bus.toId) ?? 0) + 1);

    const ordered = [...buses].sort((a, b) => {
      const aSel = a.fromIndex === selIdx ? 1 : 0;
      const bSel = b.fromIndex === selIdx ? 1 : 0;
      if (aSel !== bSel) return aSel - bSel;
      return a.tier - b.tier;
    });

    let pathCount = 0;
    let pillCount = 0;

    // Stems reach 8px across videoTrack top padding straight onto each clip card's top edge with zero gap.
    const cardTopY = bandH + 8;

    for (const bus of ordered) {
      const fG = this._layout.geom[bus.fromId];
      const tG = this._layout.geom[bus.toId];
      if (!fG || !tG) continue;

      const siblings = byOrigin.get(bus.fromId);
      const sibIdx = siblings.indexOf(bus);
      const sibCount = siblings.length;
      const originFrac = sibCount === 1 ? 0.5 : (0.38 + (sibIdx / (sibCount - 1)) * 0.24);
      const xFrom = TRACK_PAD_X + fG.x + fG.w * originFrac;

      const dk = dstSeen.get(bus.toId) ?? 0;
      dstSeen.set(bus.toId, dk + 1);
      const dTot = dstTotals.get(bus.toId) ?? 1;
      const targetFrac = dTot === 1 ? 0.52 : (0.36 + (dk / (dTot - 1)) * 0.32);
      const xTo = TRACK_PAD_X + tG.x + tG.w * targetFrac;

      const yFrom = cardTopY;
      const yTo = cardTopY - 3;
      const railY = Math.max(12, bandH - 18 - bus.tier * 24);

      const style = MEMORY_STYLE[bus.memKind] ?? MEMORY_STYLE.scene;
      const isPrimary = this._connMode !== 'all' || bus.fromIndex === selIdx;

      let pEntry = pool.paths[pathCount];
      if (!pEntry) {
        const path = svgEl('path', { fill: 'none' });
        const dot = svgEl('circle');
        pool.pathsLayer.append(path, dot);
        pEntry = { path, dot };
        pool.paths.push(pEntry);
      }
      const { path, dot } = pEntry;
      path.style.display = '';
      path.setAttribute('d', orthoMemoryPath(xFrom, yFrom, railY, xTo, yTo, 9));
      path.setAttribute('stroke', style.color);
      path.setAttribute('stroke-width', isPrimary ? '2.1' : '1.5');
      if (style.dashed) path.setAttribute('stroke-dasharray', '3.5 4');
      else path.removeAttribute('stroke-dasharray');
      path.setAttribute('opacity', isPrimary ? '0.96' : '0.36');
      path.setAttribute('marker-end', `url(#${pool.pfx}-${bus.memKind})`);
      path.setAttribute('data-bus', 'memory');
      path.setAttribute('data-side', side);
      path.setAttribute('data-mem-kind', bus.memKind);
      path.setAttribute('data-from', bus.fromId);
      path.setAttribute('data-to', bus.toId);
      path.setAttribute('data-tier', String(bus.tier));

      dot.style.display = '';
      dot.setAttribute('cx', xFrom.toFixed(1));
      dot.setAttribute('cy', (cardTopY - 1).toFixed(1));
      dot.setAttribute('r', isPrimary ? '3.6' : '2.4');
      dot.setAttribute('fill', style.color);
      dot.setAttribute('opacity', isPrimary ? '0.96' : '0.36');
      pathCount += 1;

      if (isPrimary) {
        const fullLabel = `← ${bus.label}`;
        const labelText = fitSvgPillLabel(fullLabel, 34);
        const midX = (xFrom + xTo) / 2;
        const extraPin = bus.memKind === 'selected' ? 12 : 0;
        const pillW = Math.min(284, measureSvgPillWidth(labelText, {
          minWidth: 108, maxWidth: 270, fontSize: 10.2, padX: 12,
        }) + extraPin);
        const pillH = 19;
        const hitH = 24;
        const px = Math.max(6, Math.min(midX - pillW / 2, trackW - pillW - 6));
        const py = railY - pillH / 2;
        const hitY = railY - hitH / 2;

        let gEntry = pool.pills[pillCount];
        if (!gEntry) {
          const g = svgEl('g', { class: 'h3cet-bus-pill', role: 'button', tabindex: '0' });
          const title = svgEl('title');
          const hit = svgEl('rect', { class: 'h3cet-bus-pill-hit', fill: 'transparent', stroke: 'none' });
          const rect = svgEl('rect', { rx: '9.5', 'stroke-width': '1' });
          const pin = svgEl('circle', { r: '2.5' });
          const txt = svgEl('text', { 'text-anchor': 'middle', 'font-size': '10.2', 'font-weight': '600' });
          g.append(title, hit, rect, pin, txt);
          pool.pillsLayer.append(g);
          gEntry = { g, title, hit, rect, pin, txt, bus: null };
          const activatePill = () => {
            const activeBus = gEntry.bus;
            if (!activeBus) return;
            this._calmDeselected = false;
            this._selectedBridgeBefore = null;
            if (this.editor.selected !== activeBus.fromIndex) this.editor.select(activeBus.fromIndex);
            const anchor = this._promptNodes.get(activeBus.fromId)?.cell ?? this._videoNodes.get(activeBus.fromId)?.card ?? null;
            this.openClipComposer(activeBus.fromIndex, null, anchor);
            const memBtn = this._composerEl?.querySelector?.(`[data-mem-clip="${activeBus.fromId}"]`);
            if (memBtn) this._openMemoryModePopover(activeBus.fromIndex, null, memBtn);
          };
          g.addEventListener('click', (event) => {
            event.stopPropagation();
            activatePill();
          });
          g.addEventListener('keydown', (event) => {
            if (event.key !== 'Enter' && event.key !== ' ' && event.key !== 'Spacebar') return;
            event.preventDefault();
            event.stopPropagation();
            activatePill();
          });
          pool.pills.push(gEntry);
        }
        gEntry.bus = bus;
        gEntry.g.style.display = '';
        gEntry.g.setAttribute('tabindex', '0');
        gEntry.g.setAttribute('data-bus-pill', bus.memKind);
        gEntry.g.setAttribute('data-side', side);
        gEntry.g.setAttribute('data-from', bus.fromId);
        gEntry.g.setAttribute('data-to', bus.toId);
        const pillTitle = bus.note && !bus.label.includes(bus.note) ? `${bus.label} — ${bus.note}` : bus.label;
        gEntry.g.setAttribute('aria-label', pillTitle);
        setText(gEntry.title, pillTitle);
        gEntry.hit.setAttribute('x', px.toFixed(1));
        gEntry.hit.setAttribute('y', hitY.toFixed(1));
        gEntry.hit.setAttribute('width', String(pillW));
        gEntry.hit.setAttribute('height', String(hitH));
        gEntry.rect.setAttribute('x', px.toFixed(1));
        gEntry.rect.setAttribute('y', py.toFixed(1));
        gEntry.rect.setAttribute('width', String(pillW));
        gEntry.rect.setAttribute('height', String(pillH));
        gEntry.rect.setAttribute('fill', style.pillBg);
        gEntry.rect.setAttribute('stroke', style.pillStroke);
        if (bus.memKind === 'selected') {
          gEntry.pin.style.display = '';
          gEntry.pin.setAttribute('cx', (px + 9).toFixed(1));
          gEntry.pin.setAttribute('cy', railY.toFixed(1));
          gEntry.pin.setAttribute('fill', style.color);
        } else {
          gEntry.pin.style.display = 'none';
        }
        gEntry.txt.setAttribute('x', (px + pillW / 2 + (bus.memKind === 'selected' ? 4 : 0)).toFixed(1));
        gEntry.txt.setAttribute('y', (railY + 3.6).toFixed(1));
        gEntry.txt.setAttribute('fill', style.text);
        setText(gEntry.txt, labelText);
        pillCount += 1;
      }
    }

    this._hideMemoryPool(pool, pathCount, pillCount);
  }

  _baseFrameToOutputFrame(baseFrame) {
    const f = Math.max(0, Number(baseFrame) || 0);
    if (this._bridgeScrub?.before) {
      const brSpan = this._spans?.bridgeSpans?.[this._bridgeScrub.before];
      if (brSpan && f === brSpan.baseFrame) {
        const frac = Math.max(0, Math.min(1, Number(this._bridgeScrub.frac) || 0));
        return brSpan.startFrame + frac * brSpan.frames;
      }
    }
    if (this.editor?.state) {
      return model.baseFrameToOutputFrame(this.editor.state, f);
    }
    let added = 0;
    for (const b of Object.values(this._spans?.bridgeSpans ?? {})) {
      if (b && b.baseFrame <= f) added += b.frames;
    }
    return f + added;
  }

  addAudioKeyframeAtPlayhead(slot, { playheadFrame } = {}) {
    const editorRef = this.editor;
    if (!editorRef) return false;
    const finiteOrNull = (v) => (v != null && v !== '' && Number.isFinite(Number(v)) ? Number(v) : null);
    const baseFrame = finiteOrNull(playheadFrame)
      ?? finiteOrNull(this._playheadFrame)
      ?? finiteOrNull(editorRef.playheadFrame)
      ?? 0;
    const outputFrame = this._baseFrameToOutputFrame(baseFrame);
    const span = this._audioLaneSpans?.get?.(slot) ?? null;
    const clipStartSec = span?.clipStartSec;
    const maxDuration = span?.maxDuration;
    const segments = span?.segments;
    const clipSourceStartSec = span?.clipSourceStartSec;
    const added = addAudioClipKeyframeAtPlayhead(editorRef, slot, {
      playheadFrame: outputFrame,
      clipStartSec,
      maxDuration,
      segments,
      clipSourceStartSec,
      highlightContainer: this.audioTrack,
      onCommit: () => commitAudioMixEdit(editorRef),
    });
    if (added && this.audioTrack?.querySelectorAll) {
      const live = (editorRef.state?.audio_clips ?? []).find((c) => c.slot === slot);
      highlightAudioKeyframeNode(this.audioTrack, live, slot, {
        playheadFrame: outputFrame,
        clipStartSec,
        maxDuration,
        segments,
        clipSourceStartSec,
      });
    }
    return added;
  }

  _renderAudioLane(state, spans, layout, selIdx, renderIndex, connected) {
    const clips = Array.isArray(state.audio_clips) ? state.audio_clips : [];
    setText(this.audioRailSub, clips.length ? `${clips.length} ${clips.length === 1 ? 'clip' : 'clips'}` : 'Empty');
    if (!clips.length) {
      this._audioStructKey = '';
      this._audioLaneSpans = new Map();
      this._audioLaneKfBtns = new Map();
      this._audioLayoutState = null;
      this.audioRail?.classList?.remove('has-lanes');
      this.audioRail?.replaceChildren(this.audioRailTitle, this.audioRailSub);
      this.audioTrack.replaceChildren(el('div', 'h3cet-audio-empty', 'No soundtrack clips — add audio in Timeline settings.'));
      return;
    }

    const totalSec = Math.max(1 / model.FPS, spans.totalFrames / model.FPS);
    const parts = tracks.enabled(state) ? null : timelineAudioParts(state);
    const keptInserting = parts ? [] : Object.values(spans.bridgeSpans);
    const shiftAudioStart = (sec) => {
      const frame = sec * model.FPS;
      let added = 0;
      for (const b of keptInserting) if (b.baseFrame <= frame) added += b.frames;
      return sec + added / model.FPS;
    };

    const clipModels = clips.map((clip) => {
      const ref = connected?.audios?.find((r) => r?.name === clip.slot);
      const title = clip.title || ref?.title || clip.file?.filename || clip.slot;
      const isBoxLocked = Object.hasOwn(clip, 'box_windows');
      const isMissing = Boolean(this.editor?.audioLanes?.isClipMissing?.(clip));
      const isRelinking = this.editor?.audioLanes?.relinkingSlot === clip.slot;
      const url = ref?.replaced ? null : this.editor?.audioLanes?.sourceUrl?.(clip) ?? null;
      let peaks = clip.peaks;
      let decodedDuration = null;
      if (url && !isMissing) {
        const analysis = loaded(url);
        if (analysis) {
          if (analysis.peaks?.length) peaks = analysis.peaks;
          if (Number.isFinite(analysis.duration) && analysis.duration > 0) decodedDuration = analysis.duration;
        } else if (!this._audioLoading.has(url)) {
          this._audioLoading.add(url);
          loadAudio(url).then(
            () => { this._audioLoading.delete(url); if (this.active) this.render(); },
            () => {
              this._audioLoading.delete(url);
              const audioLanes = this.editor?.audioLanes;
              if (clip.file && audioLanes?.failedAudioUrls && !audioLanes.failedAudioUrls.has(url)) {
                audioLanes.failedAudioUrls.add(url);
                audioLanes._scheduleMissingAudioRender?.();
                if (this.active) this.render();
              }
            },
          );
        }
      }
      const resolved = resolveWindows(clip, renderIndex.spans);
      const windows = parts ? outputWindows(clip, resolved, parts) : resolved;
      const segments = [];
      for (const w of windows) {
        if (parts) {
          segments.push({ start: w.start, duration: w.duration, sourceStart: w.source_start, boxId: w.box ?? null, reverse: Boolean(w.reverse) });
        } else if (isBoxLocked) {
          const boxSpan = spans.boxSpans[w.box];
          const b = state.boxes.find((item) => item.id === w.box);
          const isRev = model.clipReverse(b);
          const trimInSec = (!model.isClipRetimed(b) && Number.isInteger(b?.trim_in) && b.trim_in > 0 ? b.trim_in : 0) / model.FPS;
          const clipStart = boxSpan ? boxSpan.startFrame / model.FPS : shiftAudioStart(w.start);
          const clipEnd = boxSpan ? boxSpan.endFrame / model.FPS : clipStart + w.duration;
          const clipDur = clipEnd - clipStart;
          const effOffset = isRev ? (clipDur - w.offset - w.duration) : w.offset;
          const rawStart = boxSpan ? clipStart + effOffset - trimInSec : shiftAudioStart(w.start);
          const left = Math.max(clipStart, rawStart);
          const right = Math.min(clipEnd, rawStart + w.duration);
          if (right - left <= 1e-6) continue;
          const srcStart = isRev
            ? w.source_start + ((rawStart + w.duration) - right)
            : w.source_start + (left - rawStart);
          segments.push({ start: left, duration: right - left, sourceStart: srcStart, boxId: w.box, reverse: isRev });
        } else {
          const splitSegs = model.splitUnlockedAudioAcrossBridges(
            state,
            { ...clip, start: w.start, duration: w.duration, source_start: w.source_start },
            { trackIndex: renderIndex?.trackIndex ?? null, totalSec },
          );
          for (const seg of splitSegs) segments.push(seg);
        }
      }
      const srcDur = Number.isFinite(Number(clip.source_duration)) && Number(clip.source_duration) > 0
        ? Number(clip.source_duration)
        : (decodedDuration ?? totalSec);
      return {
        clip, title, isBoxLocked, isMissing, isRelinking, peaks, srcDur, segments,
        disabled: !model.referenceEnabled(state, clip.slot),
      };
    });

    const readOnlyAudio = (this.editor?.readOnly?.length ?? 0) > 0 || Boolean(this.editor?.promptForm?.hasDrafts?.());
    const structKey = JSON.stringify([readOnlyAudio, clipModels.map((m) => [
      m.clip.slot, m.title, m.isBoxLocked, m.isMissing, m.isRelinking, m.disabled, Boolean(m.clip.in_full_video),
      Number.isFinite(Number(m.clip.gain_db)) ? Number(m.clip.gain_db) : 0,
      Number.isFinite(Number(m.clip.fade_in_sec)) ? Number(m.clip.fade_in_sec) : 0,
      Number.isFinite(Number(m.clip.fade_out_sec)) ? Number(m.clip.fade_out_sec) : 0,
      Array.isArray(m.clip.volume_keyframes) ? m.clip.volume_keyframes : null,
      m.clip.muted === true,
      m.clip.solo === true,
      tracks.isAudioClipOnLockedTrack(state, m.clip),
      m.peaks?.length ?? 0, m.srcDur, m.segments,
    ])]);

    if (structKey !== this._audioStructKey) {
      this._audioStructKey = structKey;
      this._audioLaneSpans = new Map();
      this._audioLaneKfBtns = new Map();
      const lanes = [];
      const railHeads = [];
      const laneRecords = [];
      const anySolo = clipModels.some((m) => m.clip.solo === true);
      const editorRef = this.editor;
      for (const m of clipModels) {
        const segSpanStart = m.segments.length > 0 ? Math.min(...m.segments.map((s) => Number(s.start) || 0)) : 0;
        const segSpanEnd = m.segments.length > 0
          ? Math.max(...m.segments.map((s) => (Number(s.start) || 0) + (Number(s.duration) || 0)))
          : 0;
        const totalSpanDuration = Math.max(0, segSpanEnd - segSpanStart);
        const clipSourceStart = Number.isFinite(Number(m.clip.source_start)) ? Number(m.clip.source_start) : 0;
        const clipDuration = Number.isFinite(Number(m.clip.duration)) && Number(m.clip.duration) > 0
          ? Number(m.clip.duration)
          : totalSpanDuration;
        const spanInfo = {
          clipStartSec: m.segments.length > 0 ? segSpanStart : undefined,
          maxDuration: clipDuration > 0 ? clipDuration : undefined,
          segments: m.segments,
          clipSourceStartSec: clipSourceStart,
        };
        this._audioLaneSpans.set(m.clip.slot, spanInfo);
        const trackLocked = tracks.isAudioClipOnLockedTrack(state, m.clip);
        const kfCount = Array.isArray(m.clip.volume_keyframes) ? m.clip.volume_keyframes.length : 0;
        const playheadInClip = this._isAudioPlayheadInClip(m.clip, spanInfo);
        const laneHead = el('div', 'h3cet-audio-lane-head');
        laneHead.dataset.audioSlot = m.clip.slot;
        applyAudioLaneMixClasses(laneHead, { muted: m.clip.muted === true, solo: m.clip.solo === true, anySolo, locked: trackLocked });
        const headTop = el('div', 'h3cet-audio-lane-head-top');
        const slotEl = el('span', 'h3cet-audio-rail-slot', `@${m.clip.slot}`);
        slotEl.title = `@${m.clip.slot}`;
        headTop.append(slotEl);
        const { controls: laneControls, kfBtn, lockBtn } = createAudioLaneControls({
          slot: m.clip.slot,
          muted: m.clip.muted === true,
          solo: m.clip.solo === true,
          locked: trackLocked,
          disabled: readOnlyAudio,
          keyframeDisabled: !playheadInClip,
          keyframeDisabledTitle: 'Move the playhead inside this audio clip to add a volume keyframe',
          keyframeCount: kfCount,
          handleKeyPrefix: 'expanded-audio',
          onToggleMute: (slot) => toggleAudioClipMute(editorRef, slot),
          onToggleSolo: (slot) => toggleAudioClipSolo(editorRef, slot),
          onToggleLock: (slot) => {
            const ok = toggleAudioTrackLock(editorRef, slot);
            if (ok) {
              const live = (editorRef?.state?.audio_clips ?? []).find((c) => c.slot === slot);
              const t = live?.track ? tracks.findTrack(editorRef.state, live.track) : null;
              if (t) editorRef.host?.showToast?.(t.locked ? `Locked ${t.name}` : `Unlocked ${t.name}`);
            }
          },
          onAddKeyframe: (slot) => this.addAudioKeyframeAtPlayhead(slot),
        });
        this._audioLaneKfBtns.set(m.clip.slot, {
          btn: kfBtn,
          disabled: readOnlyAudio,
          locked: trackLocked,
          atMaxKfs: kfCount >= model.AUDIO_VOLUME_KEYFRAMES_MAX,
          playheadInClip,
        });
        if (lockBtn) headTop.append(lockBtn);
        headTop.append(kfBtn);
        laneHead.append(headTop, laneControls);
        railHeads.push(laneHead);

        const lane = el('div', 'h3cet-audio-lane');
        lane.dataset.audioSlot = m.clip.slot;
        applyAudioLaneMixClasses(lane, { muted: m.clip.muted === true, solo: m.clip.solo === true, anySolo, locked: trackLocked });
        const barEntries = [];
        for (let segIdx = 0; segIdx < m.segments.length; segIdx += 1) {
          const seg = m.segments[segIdx];
          const bar = el('div', 'h3cet-audio-clip');
          bar.dataset.audioSlot = m.clip.slot;
          const audioHandleKey = seg.boxId
            ? `expanded-audio-clip-${m.clip.slot}-${seg.boxId}`
            : (m.segments.length > 1
              ? `expanded-audio-clip-${m.clip.slot}-${segIdx}`
              : `expanded-audio-clip-${m.clip.slot}`);
          if (seg.boxId) bar.dataset.audioBox = seg.boxId;
          const audioSelectBtn = el('button', 'h3cet-audio-select');
          audioSelectBtn.type = 'button';
          audioSelectBtn.dataset.audioSlot = m.clip.slot;
          audioSelectBtn.dataset.handleKey = audioHandleKey;
          if (seg.boxId) audioSelectBtn.dataset.audioBox = seg.boxId;
          bindSelectableGroup({
            container: bar,
            selectButton: audioSelectBtn,
            label: `Audio clip @${m.clip.slot} ${m.title}`,
            buttonLabel: `Select audio clip @${m.clip.slot} ${m.title}`,
            selected: false,
          });
          bar.classList.toggle('is-disabled', m.disabled);
          bar.classList.toggle('missing', m.isMissing);
          bar.append(audioSelectBtn, buildAudioWaveSvg(m.peaks, seg.sourceStart, seg.duration, m.srcDur));
          const segKfOffset = Math.max(0, (Number(seg.sourceStart) || 0) - clipSourceStart);
          const prevSeg = segIdx > 0 ? m.segments[segIdx - 1] : null;
          const prevSegEnd = prevSeg ? (Number(prevSeg.start) || 0) + (Number(prevSeg.duration) || 0) : -Infinity;
          const prevSegSrcEnd = prevSeg ? (Number(prevSeg.sourceStart) || 0) + (Number(prevSeg.duration) || 0) : -Infinity;
          const touchesPrevSegment = segIdx > 0
            && !prevSeg?.reverse
            && !seg.reverse
            && prevSegEnd >= (Number(seg.start) || 0) - 1e-6
            && Math.abs(prevSegSrcEnd - (Number(seg.sourceStart) || 0)) < 1e-6;
          const mixOverlay = attachAudioMixOverlay({
            clipEl: bar,
            recording: m.clip,
            clipDuration: seg.duration,
            segmentOffsetSec: Math.max(0, (Number(seg.start) || 0) - segSpanStart),
            totalDurationSec: totalSpanDuration > 0 ? totalSpanDuration : seg.duration,
            keyframeOffsetSec: segKfOffset,
            keyframeDurationSec: clipDuration > 0 ? clipDuration : seg.duration,
            reverse: seg.reverse === true,
            segmentIndex: segIdx,
            touchesPrevSegment,
            handleKeyPrefix: m.segments.length > 1 ? `expanded-audio-${segIdx}` : 'expanded-audio',
            isDisabled: () => (editorRef?.readOnly?.length ?? 0) > 0 || this._hasPromptDrafts(editorRef) || tracks.isAudioClipOnLockedTrack(editorRef?.state, m.clip),
            getClip: (slot) => (editorRef?.state?.audio_clips ?? []).find((c) => c.slot === slot),
            getFallbackWidth: (dur) => Math.max(36, this._secToTrackX(seg.start + dur, { end: true }) - this._secToTrackX(seg.start)),
            listenerTarget: globalThis.window,
            onSelect: (slot) => {
              if (editorRef?.audioLanes) {
                editorRef.audioLanes.selected = slot;
                editorRef.audioLanes.renderSettings?.();
              }
            },
            onSyncInput: (slot, key, value) => syncAudioMixInspectorInput(editorRef, slot, key, value),
            onCommit: () => commitAudioMixEdit(editorRef),
            onNudgeGain: (slot, deltaDb) => nudgeAudioClipGain(editorRef, slot, deltaDb),
            onNudgeFade: (slot, field, deltaSec, maxDuration) => nudgeAudioClipFade(editorRef, slot, field, deltaSec, { maxDuration }),
            onDragStart: (abort) => {
              this._endDrag?.();
              this._endDrag = () => abort?.();
              bar.classList.add('is-dragging');
            },
            onDragEnd: () => {
              bar.classList.remove('is-dragging');
              this._endDrag = null;
            },
          });
          bar.append(mixOverlay.svg);
          const flags = [];
          const kfCount = mixOverlay.volumeKeyframes?.length ?? 0;
          if (kfCount > 0) flags.push(`${kfCount} kf`);
          else if (mixOverlay.gainDb !== 0) flags.push(`${mixOverlay.gainDb > 0 ? '+' : ''}${mixOverlay.gainDb.toFixed(1)} dB`);
          if (m.clip.in_full_video === true) flags.push('In full video');
          if (m.isBoxLocked) flags.push('Clip-locked');
          const metaText = `@${m.clip.slot} · ${m.title} · ${seg.duration.toFixed(1)} s${flags.length ? ` · ${flags.join(' · ')}` : ''}`;
          bar.title = `${metaText}\nAlt/Option-click curve to add volume keyframe`;
          bar.append(el('span', 'h3cet-audio-meta', metaText));
          if (m.isMissing && segIdx === 0) {
            const missingBar = el('div', 'h3cet-audio-missing-bar');
            missingBar.append(el('span', 'h3cet-thumb-badge is-warn', 'Missing audio'));
            if (!readOnlyAudio && !trackLocked && typeof editorRef?.host?.uploadAudio === 'function' && typeof editorRef?.audioLanes?.chooseRelinkAudio === 'function') {
              const relinkBtn = el('button', 'h3cet-btn is-danger h3cet-audio-relink-btn', m.isRelinking ? 'Relinking…' : 'Relink audio');
              relinkBtn.type = 'button';
              relinkBtn.dataset.audioSlot = m.clip.slot;
              relinkBtn.dataset.audioRelink = m.clip.slot;
              relinkBtn.dataset.handleKey = `expanded-audio-relink-${m.clip.slot}`;
              relinkBtn.disabled = Boolean(editorRef.audioLanes.busy) || m.isRelinking;
              relinkBtn.title = `Upload a replacement audio file for @${m.clip.slot}`;
              relinkBtn.setAttribute('aria-label', `Relink audio for @${m.clip.slot}`);
              relinkBtn.addEventListener('pointerdown', (event) => event.stopPropagation());
              relinkBtn.addEventListener('click', (event) => {
                event.stopPropagation();
                editorRef.audioLanes.selectAudio?.(m.clip.slot, seg.boxId ?? null);
                editorRef.audioLanes.chooseRelinkAudio(m.clip.slot);
              });
              missingBar.append(relinkBtn);
            }
            bar.append(missingBar);
          }
          bar.append(mixOverlay.gainBar, mixOverlay.fadeInHandle, mixOverlay.fadeOutHandle, mixOverlay.keyframeLayer);

          if (!readOnlyAudio && !m.isBoxLocked) {
            if (model.audioSourceDuration(m.clip) !== null) {
              const slot = m.clip.slot;
              for (const edge of ['left', 'right']) {
                const handle = el('div', `h3cet-audio-handle ${edge}`);
                handle.dataset.audioEdge = edge;
                handle.title = `Drag or use Arrow keys to trim @${slot} ${edge} edge`;
                handle.addEventListener('pointerdown', (event) => {
                  event.stopPropagation();
                  this._audioDragStart(event, m.clip, edge, bar);
                });
                attachAccessibleSlider(handle, {
                  handleKey: m.segments.length > 1
                    ? `expanded-audio-trim-${edge}-${slot}-${segIdx}`
                    : `expanded-audio-trim-${edge}-${slot}`,
                  label: `Audio @${slot} trim ${edge}`,
                  hintKind: 'audio',
                  isDisabled: () => (editorRef?.readOnly?.length ?? 0) > 0 || this._hasPromptDrafts(editorRef) || tracks.isAudioClipOnLockedTrack(editorRef?.state, m.clip),
                  getMin: () => {
                    const live = (editorRef?.state?.audio_clips ?? []).find((c) => c.slot === slot);
                    if (!live) return 0;
                    if (edge === 'left') {
                      const maxBack = Math.min(live.start, live.source_start);
                      return Math.max(0, Math.round((live.start - maxBack) * model.FPS));
                    }
                    return Math.round((live.start + Math.min(1 / model.FPS, live.source_duration)) * model.FPS);
                  },
                  getMax: () => {
                    const live = (editorRef?.state?.audio_clips ?? []).find((c) => c.slot === slot);
                    if (!live) return 0;
                    if (edge === 'left') {
                      const minDur = Math.min(1 / model.FPS, live.source_duration);
                      return Math.max(0, Math.round((live.start + live.duration - minDur) * model.FPS));
                    }
                    return Math.round((live.start + Math.max(0, live.source_duration - live.source_start)) * model.FPS);
                  },
                  getValue: () => {
                    const live = (editorRef?.state?.audio_clips ?? []).find((c) => c.slot === slot);
                    if (!live) return 0;
                    return Math.round((edge === 'left' ? live.start : live.start + live.duration) * model.FPS);
                  },
                  step: 1,
                  coarseStep: 10,
                  formatValue: (v) => `${edge === 'left' ? 'Start' : 'End'} ${formatFrameTime(v, model.FPS)}`,
                  onStep: (deltaFrames) => this._nudgeAudioTrim(slot, edge, deltaFrames),
                });
                bar.append(handle);
              }
            }
            bar.addEventListener('pointerdown', (event) => {
              if (event.altKey || event.button !== 0 || event.target?.closest?.('.h3cet-audio-handle, .h3ct-audio-gain-bar, .h3ct-audio-fade-handle, .h3ct-audio-kf-node, .h3cet-audio-relink-btn')) return;
              this._audioDragStart(event, m.clip, event.shiftKey ? 'source' : 'move', bar);
            });
          }

          const onSelectAudio = (event) => {
            event.stopPropagation();
            if (bar._suppressNextAudioClick || event.target?.closest?.('.h3cet-audio-handle, .h3ct-audio-gain-bar, .h3ct-audio-fade-handle, .h3ct-audio-kf-node, .h3cet-audio-relink-btn')) return;
            this._openAudioPopover(m.clip, m.title, seg, bar);
          };
          const onAudioKeyDown = (event) => {
            if (event.defaultPrevented) return;
            if (event.target && event.target !== audioSelectBtn && event.target.getAttribute?.('role') === 'slider') {
              if (event.key === 'Delete' || event.key === 'Backspace') {
                event.preventDefault();
                event.stopPropagation();
              }
              return;
            }
            if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onSelectAudio(event); return; }
            if ((event.key === 'Delete' || event.key === 'Backspace') && !event.ctrlKey && !event.metaKey && !event.altKey && !event.repeat) {
              event.preventDefault();
              event.stopPropagation();
              if (readOnlyAudio || editorRef?.promptDraftsReady?.() === false) return;
              const prevBtns = this.audioTrack.querySelectorAll?.('.h3cet-audio-select') ?? [];
              const prevIndex = Math.max(0, [...prevBtns].indexOf(audioSelectBtn));
              this._closeSubPopover();
              if (!removeAudioClip(editorRef, m.clip.slot)) return;
              if (this.active) this.render();
              const remaining = [...(this.audioTrack.querySelectorAll?.('.h3cet-audio-select') ?? [])];
              const nextFocus = remaining[Math.min(prevIndex, remaining.length - 1)] ?? null;
              if (nextFocus) {
                nextFocus.focus?.({ preventScroll: true });
              } else {
                if (this.audioTrack.tabIndex < 0 && this.audioTrack.getAttribute?.('tabindex') == null) this.audioTrack.tabIndex = -1;
                this.audioTrack.focus?.({ preventScroll: true });
              }
              return;
            }
            if (!m.isBoxLocked && !readOnlyAudio && editorRef?.promptDraftsReady?.() !== false && ['ArrowLeft', 'ArrowRight'].includes(event.key)) {
              event.preventDefault();
              event.stopPropagation();
              const liveClip = (editorRef.state?.audio_clips ?? []).find((c) => c.slot === m.clip.slot) ?? m.clip;
              editorRef.host?.undoStep?.();
              Object.assign(liveClip, model.editAudioClip(liveClip, 'move', (event.key === 'ArrowLeft' ? -1 : 1) / model.FPS));
              editorRef.commit();
              editorRef.host?.undoStep?.();
            }
          };
          audioSelectBtn.addEventListener('click', onSelectAudio);
          audioSelectBtn.addEventListener('keydown', onAudioKeyDown);
          bar.addEventListener('click', (event) => {
            if (event.target?.closest?.('button, .h3cet-audio-handle, .h3ct-audio-gain-bar, .h3ct-audio-fade-handle, .h3ct-audio-kf-node')) return;
            onSelectAudio(event);
          });
          bar.addEventListener('keydown', (event) => {
            if (event.target?.getAttribute?.('role') === 'slider') {
              if (event.key === 'Delete' || event.key === 'Backspace') {
                event.preventDefault();
                event.stopPropagation();
              }
            }
          });
          lane.append(bar);
          barEntries.push({ bar, seg });
        }
        const sliceHost = el('div');
        lane.append(sliceHost);
        lanes.push(lane);
        laneRecords.push({ slot: m.clip.slot, lane, barEntries, sliceHost, slicePool: [] });
      }
      this._audioLayoutState = { totalSec, laneRecords };
      preserveHandleFocus(this.audioRow, () => {
        this.audioRail?.classList?.add('has-lanes');
        this.audioRail?.replaceChildren(...railHeads);
        this.audioTrack.replaceChildren(...lanes);
      });
    } else if (this._audioLayoutState) {
      this._audioLayoutState.totalSec = totalSec;
    }

    this._positionAudioBars();
    this._syncAudioLaneKfButtons();
    this._updateAudioSlices(state, selIdx, renderIndex);
  }

  _isAudioPlayheadInClip(clip, span = null) {
    if (!clip) return false;
    const finiteOrNull = (v) => (v != null && v !== '' && Number.isFinite(Number(v)) ? Number(v) : null);
    const baseFrame = finiteOrNull(this._playheadFrame)
      ?? finiteOrNull(this.editor?.playheadFrame)
      ?? 0;
    const outputFrame = this._baseFrameToOutputFrame(baseFrame);
    const spanInfo = span ?? this._audioLaneSpans?.get?.(clip.slot) ?? null;
    return resolveAudioKeyframeLocalSec(clip, {
      playheadFrame: outputFrame,
      clipStartSec: spanInfo?.clipStartSec,
      maxDuration: spanInfo?.maxDuration,
      segments: spanInfo?.segments,
      clipSourceStartSec: spanInfo?.clipSourceStartSec,
    }).inRange;
  }

  _syncAudioLaneKfButtons() {
    if (!this._audioLaneKfBtns?.size) return;
    const clipsBySlot = new Map((this.editor?.state?.audio_clips ?? []).map((c) => [c.slot, c]));
    for (const [slot, entry] of this._audioLaneKfBtns) {
      const clip = clipsBySlot.get(slot);
      if (!clip || !entry?.btn) continue;
      const playheadInClip = this._isAudioPlayheadInClip(clip);
      if (entry.playheadInClip === playheadInClip) continue;
      entry.playheadInClip = playheadInClip;
      entry.btn.disabled = Boolean(entry.disabled || entry.locked || entry.atMaxKfs || !playheadInClip);
      entry.btn.title = entry.locked
        ? `Unlock @${slot} track to add volume keyframes`
        : entry.atMaxKfs
          ? `Maximum ${model.AUDIO_VOLUME_KEYFRAMES_MAX} volume keyframes reached on @${slot}`
          : !playheadInClip
            ? 'Move the playhead inside this audio clip to add a volume keyframe'
            : `Add volume keyframe at playhead on @${slot} (or Alt/Option-click curve)`;
    }
  }

  _nudgeAudioTrim(slot, edge, deltaFrames) {
    const editor = this.editor;
    if (!editor || (editor.readOnly?.length ?? 0) > 0 || editor.promptDraftsReady?.() === false || !deltaFrames) return;
    const live = (editor.state?.audio_clips ?? []).find((c) => c.slot === slot);
    if (!live || live.box_windows || model.audioSourceDuration(live) === null) return;
    if (tracks.isAudioClipOnLockedTrack(editor.state, live)) {
      editor.host?.showToast?.(tracks.trackLockedMessage(editor.state, live.track));
      return;
    }
    const next = model.editAudioClip(live, edge, deltaFrames / model.FPS);
    if (next.start === live.start && next.duration === live.duration && next.source_start === live.source_start) return;
    editor.host?.undoStep?.();
    model.applyAudioClipEdit(live, next);
    editor.commit();
    editor.host?.undoStep?.();
  }

  _positionAudioBars() {
    if (!this._audioLayoutState) return;
    const { totalSec, laneRecords } = this._audioLayoutState;
    for (const rec of laneRecords) {
      for (const { bar, seg } of rec.barEntries) {
        const x0 = this._secToTrackX(seg.start) - TRACK_PAD_X;
        const x1 = this._secToTrackX(Math.min(totalSec, seg.start + seg.duration), { end: true }) - TRACK_PAD_X;
        bar.style.left = `${Math.max(0, x0)}px`;
        bar.style.width = `${Math.max(36, x1 - x0)}px`;
      }
    }
  }

  _updateAudioSlices(state, selIdx, renderIndex) {
    if (!this._audioLayoutState) return;
    const slices = selIdx != null ? heardAudioSlices(state, selIdx, renderIndex) : [];
    this._lastAudioSlices = slices;
    for (const rec of this._audioLayoutState.laneRecords) {
      const mine = slices.filter((s) => s.slot === rec.slot);
      let used = 0;
      for (const slice of mine) {
        const sx0 = this._secToTrackX(slice.start) - TRACK_PAD_X;
        const sx1 = this._secToTrackX(slice.end, { end: true }) - TRACK_PAD_X;
        if (sx1 <= sx0) continue;
        let item = rec.slicePool[used];
        if (!item) {
          const sliceEl = el('div', 'h3cet-audio-slice');
          const lbl = el('span', 'h3cet-audio-slice-lbl');
          sliceEl.append(lbl);
          rec.sliceHost.append(sliceEl);
          item = { el: sliceEl, lbl };
          rec.slicePool.push(item);
        }
        item.el.hidden = false;
        item.el.dataset.audioSlice = slice.slot;
        item.el.style.left = `${sx0}px`;
        item.el.style.width = `${sx1 - sx0}px`;
        const shiftText = slice.shifted ? ` (+${(slice.start - slice.baseStart).toFixed(1)}s)` : '';
        setText(item.lbl, `${slice.sourceStart.toFixed(1)}–${slice.sourceEnd.toFixed(1)} s${shiftText}`);
        used += 1;
      }
      for (let i = used; i < rec.slicePool.length; i += 1) {
        rec.slicePool[i].el.hidden = true;
        delete rec.slicePool[i].el.dataset.audioSlice;
      }
    }
  }

  _renderTextLane(state, spans, layout) {
    const lanes = collectTextLanes(state);
    this._textCues = lanes.flatMap((l) => l.cues);
    if (!lanes.length) {
      this.textRow.hidden = true;
      this._textLanes = [];
      if (this.textTrack.childNodes.length) this.textTrack.replaceChildren();
      return;
    }
    this.textRow.hidden = false;
    const inspectLane = (trackId) => {
      if (trackId && this.editor?.audioLanes) this.editor.audioLanes.selectedTextTrack = trackId;
      this.editor?.inspect?.(trackId ? { kind: 'text', track: trackId } : { kind: 'text' });
      this._minimizeTo({ page: 'text' });
    };
    const multi = lanes.length > 1;
    this.textRail.classList.toggle('is-multi', multi);
    if (multi) {
      const railNodes = lanes.map((lane) => {
        const item = el('button', 'h3cet-text-rail-item', lane.name);
        item.type = 'button';
        item.dataset.textRailKey = lane.key;
        if (lane.trackId) item.dataset.textTrack = lane.trackId;
        item.title = `${lane.name} (${lane.cues.length} cues) — click to edit`;
        item.addEventListener('click', (e) => {
          e.stopPropagation();
          inspectLane(lane.trackId);
        });
        return item;
      });
      replaceChanged(this.textRail, railNodes, (n) => n.dataset?.textRailKey ?? '');
    } else {
      const solo = lanes[0];
      const nameNode = el('span', 'h3cet-rail-name', solo.name || 'Text');
      nameNode.dataset.textRailKey = `solo:${solo.key}`;
      const subNode = el('span', 'h3cet-rail-sub', `${solo.cues.length}`);
      subNode.dataset.textRailKey = `solo-sub:${solo.key}`;
      replaceChanged(this.textRail, [nameNode, subNode], (n) => n.dataset?.textRailKey ?? '');
    }

    this._textLanes = lanes;
    const laneEls = lanes.map((lane) => {
      const laneEl = el('div', 'h3cet-text-lane');
      laneEl.dataset.textLaneKey = lane.key;
      if (lane.trackId) laneEl.dataset.textTrack = lane.trackId;
      for (let idx = 0; idx < lane.cues.length; idx += 1) {
        const cue = lane.cues[idx];
        const x0 = this._secToTrackX(cue.start) - TRACK_PAD_X;
        const x1 = this._secToTrackX(cue.end, { end: true }) - TRACK_PAD_X;
        const pill = el('div', 'h3cet-text-cue', cue.text);
        pill.dataset.cueIdx = `${lane.key}:${idx}`;
        pill.style.left = `${Math.max(0, x0)}px`;
        pill.style.width = `${Math.max(24, x1 - x0)}px`;
        pill.title = `${cue.text} (${cue.start.toFixed(1)}–${cue.end.toFixed(1)} s)`;
        pill.addEventListener('click', (e) => {
          e.stopPropagation();
          inspectLane(cue.track ?? lane.trackId);
        });
        laneEl.append(pill);
      }
      return laneEl;
    });
    replaceChanged(this.textTrack, laneEls, (n) => n.dataset?.textLaneKey ?? '');
  }

  _repositionAudioAndText(state, spans, layout) {
    this._positionAudioBars();
    if (this._audioLayoutState && this._lastAudioSlices?.length) {
      for (const rec of this._audioLayoutState.laneRecords) {
        const mine = this._lastAudioSlices.filter((s) => s.slot === rec.slot);
        let idx = 0;
        for (const slice of mine) {
          const sx0 = this._secToTrackX(slice.start) - TRACK_PAD_X;
          const sx1 = this._secToTrackX(slice.end, { end: true }) - TRACK_PAD_X;
          if (sx1 <= sx0) continue;
          const item = rec.slicePool[idx];
          if (!item) break;
          item.el.style.left = `${sx0}px`;
          item.el.style.width = `${Math.max(0, sx1 - sx0)}px`;
          idx += 1;
        }
      }
    }
    if (!this.textRow.hidden && this._textLanes?.length) {
      [...this.textTrack.childNodes].forEach((laneNode, li) => {
        const lane = this._textLanes[li];
        if (!lane) return;
        [...laneNode.childNodes].forEach((pill, ci) => {
          const cue = lane.cues[ci];
          if (!cue) return;
          const x0 = this._secToTrackX(cue.start) - TRACK_PAD_X;
          const x1 = this._secToTrackX(cue.end, { end: true }) - TRACK_PAD_X;
          pill.style.left = `${Math.max(0, x0)}px`;
          pill.style.width = `${Math.max(24, x1 - x0)}px`;
        });
      });
    }
  }

  _openAudioPopover(clip, title, seg, anchorEl) {
    const editor = this.editor;
    const state = editor.state;
    const readOnly = (editor.readOnly?.length ?? 0) > 0;
    const enabled = model.referenceEnabled(state, clip.slot);

    this._openAnchoredPopover(`audio:${clip.slot}`, anchorEl, (pop) => {
      pop.append(el('div', 'h3cet-pop-title', `@${clip.slot} · ${title}`));
      pop.append(el('div', 'h3cet-lbl', `${seg.start.toFixed(1)}–${(seg.start + seg.duration).toFixed(1)} s · source ${seg.sourceStart.toFixed(1)} s`));
      const audioUrl = editor?.audioLanes?.sourceUrl?.(clip) ?? null;
      if (audioUrl) {
        const player = el('audio', 'h3cet-audio-player');
        player.controls = true;
        player.preload = 'metadata';
        player.src = audioUrl;
        player.dataset.audioPreview = clip.slot;
        const startAt = Number.isFinite(seg.sourceStart) && seg.sourceStart > 0 ? seg.sourceStart : 0;
        if (startAt > 0) {
          player.addEventListener('loadedmetadata', () => {
            try { player.currentTime = startAt; } catch { /* ignore */ }
          }, { once: true });
        }
        pop.append(player);
      }
      const list = el('div', 'h3cet-pop-list');

      const toggleBtn = el('button', 'h3cet-pop-item', enabled ? 'Mute for renders' : 'Enable for renders');
      toggleBtn.type = 'button';
      toggleBtn.disabled = readOnly;
      toggleBtn.addEventListener('click', () => {
        editor.setReferencesEnabled?.([clip.slot], !enabled);
        this._closeSubPopover();
      });
      list.append(toggleBtn);

      const fullBtn = el('button', `h3cet-pop-item${clip.in_full_video ? ' is-active' : ''}`, clip.in_full_video ? 'In full video ✓' : 'Include in full video');
      fullBtn.type = 'button';
      fullBtn.disabled = readOnly;
      fullBtn.addEventListener('click', () => {
        editor.host?.undoStep?.();
        clip.in_full_video = !clip.in_full_video;
        editor.commit();
        editor.host?.undoStep?.();
        this._closeSubPopover();
      });
      list.append(fullBtn);

      const fullSettings = el('button', 'h3cet-pop-item', 'Open full Audio settings →');
      fullSettings.type = 'button';
      fullSettings.dataset.action = 'open-audio-settings';
      fullSettings.addEventListener('click', () => {
        this._closeSubPopover();
        if (typeof editor.audioLanes?.selectAudio === 'function') {
          editor.audioLanes.selectAudio(clip.slot, seg.boxId ?? editor.box?.()?.id ?? null);
        } else {
          editor.inspect?.({ kind: 'audio', slot: clip.slot });
        }
        this._minimizeTo({ page: 'audio' });
      });
      list.append(fullSettings);
      pop.append(list);
    }, { preferUp: true });
  }

  // ==================== UNIFIED FLOATING COMPOSER ====================

  openClipComposer(idx, layerId = null, anchorEl = null, { openMore = false, openSections = false, preserveMore = false } = {}) {
    const editor = this.editor;
    const box = editor?.state?.boxes?.[idx];
    if (!box) return;
    this.closeBulkDrawer({ restoreFocus: false });
    if (editor.selected !== idx || this._isMultiSelected()) editor.select(idx);
    if (layerId && editor.picked !== layerId) editor.pick?.(layerId);
    else if (!layerId && editor.picked) editor.pick?.(box.id);
    const same = this._composerTarget?.kind === 'clip'
      && this._composerTarget.boxId === box.id
      && (this._composerTarget.layerId ?? null) === (layerId ?? null);
    if (same && this._composerEl) {
      let changed = false;
      if (openMore && !this._composerMore) { this._composerMore = true; changed = true; }
      if (openSections && !this._composerSections) { this._composerSections = true; changed = true; }
      if (changed) this._renderComposer();
      else this._composerEl.querySelector('.h3cet-prompt-ta, .h3cet-sec-ta')?.focus?.();
      return;
    }
    this._composerTarget = { kind: 'clip', boxId: box.id, layerId: layerId ?? null };
    this._composerAnchor = anchorEl ?? this._promptNodes.get(box.id)?.cell ?? null;
    this._composerDraggedPos = null;
    if (openMore) this._composerMore = true;
    else if (!preserveMore) this._composerMore = false;
    if (openSections) this._composerSections = true;
    if (!layerId && typeof editor.host?.takes === 'function' && editor.status?.ok && editor.takes?.asked?.box !== box.id) {
      editor.takes.ask(box.id, editor.status);
    }
    this._renderComposer({ focusPrimary: !this._composerSections && !openMore });
    this._renderControlBar(editor.state, this._activeClipIndex(), this._activeBox());
    this._syncPromptSelectionClasses(this._activeClipIndex());
  }

  openBridgeComposer(beforeBoxId, boxIndex, anchorEl = null) {
    this.closeBulkDrawer({ restoreFocus: false });
    if (this._isMultiSelected()) {
      const targetIdx = (typeof boxIndex === 'number' && this.editor?.state?.boxes?.[boxIndex])
        ? boxIndex
        : this.editor?.selected;
      if (typeof targetIdx === 'number' && this.editor?.state?.boxes?.[targetIdx]) {
        this.editor.select(targetIdx);
      } else {
        this.editor?.clearSelection?.();
      }
    }
    this._selectedBridgeBefore = beforeBoxId;
    this._composerTarget = { kind: 'bridge', before: beforeBoxId, boxIndex };
    this._composerAnchor = anchorEl ?? this._promptNodes.get(`bridge:${beforeBoxId}`)?.cell ?? null;
    this._composerDraggedPos = null;
    this._renderComposer({ focusPrimary: true });
    this._syncPromptSelectionClasses(this._activeClipIndex());
  }

  closeComposer({ restoreFocus: shouldRestore = true } = {}) {
    this._endComposerDrag?.();
    if (!this._composerEl && !this._composerTarget) return false;
    this._closeSubPopover();
    this._composerPresetsBar?.close?.();
    this._destroyComposerMentionLayers();
    this._lastFocusedComposerTa = null;
    this._composerTriggerNotice = null;
    const wasCompPlaying = this._pauseComposerPreviewVideo();
    this._composerEl?.remove?.();
    this._composerEl = null;
    this._composerFocus?.deactivate?.({ restoreFocus: shouldRestore });
    this._composerTarget = null;
    this._composerAnchor = null;
    this._composerDraggedPos = null;
    if (wasCompPlaying) this.editor?.onPlayheadChange?.(this._playheadFrame);
    if (this.active && this.editor?.state) {
      this._renderControlBar(this.editor.state, this._activeClipIndex(), this._activeBox());
    }
    this._syncPromptSelectionClasses(this._activeClipIndex());
    return true;
  }

  _destroyComposerMentionLayers() {
    if (Array.isArray(this._composerMentionLayers)) {
      for (const layer of this._composerMentionLayers) {
        try { layer.destroy(); } catch {}
      }
      this._composerMentionLayers.length = 0;
    }
    this.editor?.card?.hide?.();
  }

  _refreshComposerMentionLayers() {
    if (!Array.isArray(this._composerMentionLayers)) return;
    for (const layer of this._composerMentionLayers) {
      if (layer?.area?.isConnected !== false) {
        try { layer.render(); } catch {}
      }
    }
  }

  _composerMentionHooks() {
    const base = this.editor.mentionHooks();
    return {
      live: () => {
        const live = base.live();
        const disabled = this.editor?.state?.disabled_refs;
        if (Array.isArray(disabled) && disabled.length) {
          for (const slot of disabled) live.delete(slot);
        }
        return live;
      },
      onHover: (part, rect) => {
        if (base.live().has(part.name) && (this.editor?.state?.disabled_refs ?? []).includes(part.name)) {
          this.editor?.card?.show?.({
            problem: true,
            title: `@${part.name} is muted for renders`,
            detail: 'Enable it from the reference strip to include it at render time.',
            preview: null,
          }, rect);
          return;
        }
        base.onHover(part, rect);
      },
      onLeave: () => base.onLeave(),
    };
  }

  _wrapComposerMention(ta) {
    if (!ta) return ta;
    ta.addEventListener('focus', () => { this._lastFocusedComposerTa = ta; });
    if (typeof this.editor?.mentionHooks !== 'function') return ta;
    const layer = new MentionLayer(ta, this._composerMentionHooks());
    layer.render();
    (this._composerMentionLayers ??= []).push(layer);
    return layer.root;
  }

  _ensureComposerPresetsBar() {
    if (!this._composerPresetsBar) {
      this._composerPresetsBar = new PromptPresetsBar(this.editor, {
        floatingPopover: true,
        onApplied: () => this._afterComposerPresetApplied(),
      });
      const syncTarget = () => {
        if (this._composerTarget?.kind === 'clip') {
          const idx = this.editor?.state?.boxes?.findIndex((b) => b.id === this._composerTarget.boxId) ?? -1;
          if (idx >= 0) this._syncEditorTarget(idx, this._composerTarget.layerId ?? null);
        }
      };
      this._composerPresetsBar.root.addEventListener('pointerdown', syncTarget, true);
      this._composerPresetsBar.root.addEventListener('focusin', syncTarget, true);
    }
    return this._composerPresetsBar;
  }

  _afterComposerPresetApplied() {
    if (!this._composerEl || this._composerTarget?.kind !== 'clip') return;
    this._updatePromptCardTexts();
    this.syncLiveFromEditor();
    this._syncComposerChrome();
    this._refreshComposerMentionLayers();
  }

  _buildTriggerWordsNotice() {
    const root = el('div', 'h3cet-trigger-notice');
    root.dataset.triggerNotice = '1';
    root.setAttribute('role', 'status');
    const badge = el('span', 'h3cet-trigger-badge', 'LoRA');
    const text = el('span', 'h3cet-trigger-text');
    const lead = el('span');
    const source = el('strong');
    const tokensPrefix = el('span');
    const tokens = el('code');
    const tokensSuffix = el('span');
    const tail = el('span');
    text.append(lead, source, tokensPrefix, tokens, tokensSuffix, tail);
    root.append(badge, text);
    const slot = { root, lead, source, tokensPrefix, tokens, tokensSuffix, tail, sig: '' };
    this._composerTriggerNotice = slot;
    this._syncTriggerWordsNotice();
    return root;
  }

  _syncTriggerWordsNotice() {
    const slot = this._composerTriggerNotice;
    if (!slot) return;
    const formatted = formatTriggerWordsNotice(this.editor?.host?.triggerWordsInfo?.());
    if (!formatted.visible) {
      slot.root.hidden = true;
      slot.root.dataset.state = 'hidden';
      slot.sig = 'hidden';
      return;
    }
    slot.root.hidden = false;
    slot.root.dataset.state = 'wired';
    if (slot.sig !== formatted.signature) {
      slot.sig = formatted.signature;
      setText(slot.lead, formatted.lead);
      setText(slot.source, formatted.sourceTitle);
      slot.source.hidden = !formatted.sourceTitle;
      setText(slot.tokensPrefix, formatted.tokensPrefix);
      setText(slot.tokens, formatted.tokens);
      slot.tokens.hidden = !formatted.tokens;
      setText(slot.tokensSuffix, formatted.tokensSuffix);
      setText(slot.tail, formatted.tail);
    }
  }

  _findComposerInsertTarget() {
    if (!this._composerEl) return null;
    const isUsable = (elNode) => Boolean(
      elNode
      && elNode.isConnected !== false
      && !elNode.disabled
      && !elNode.readOnly
      && this._composerEl.contains(elNode),
    );
    if (isUsable(this._lastFocusedComposerTa)) return this._lastFocusedComposerTa;
    return [...(this._composerEl.querySelectorAll?.('.h3cet-prompt-ta, .h3cet-sec-ta') ?? [])].find(isUsable) ?? null;
  }

  _insertMentionAtCursor(token) {
    if (!this._composerEl || !token) return false;
    const area = this._findComposerInsertTarget();
    if (!area) return false;
    const value = String(area.value ?? '');
    const start = typeof area.selectionStart === 'number' ? area.selectionStart : value.length;
    const end = typeof area.selectionEnd === 'number' ? area.selectionEnd : start;
    const before = value.slice(0, start);
    const after = value.slice(end);
    const lead = before && !/\s$/.test(before) ? ' ' : '';
    const tail = /^\s/.test(after) ? '' : ' ';
    const inserted = `${lead}${token}${tail}`;
    this._lastFocusedComposerTa = area;
    area.focus?.();
    area.setSelectionRange?.(start, end);
    const execOk = typeof document !== 'undefined' && typeof document.execCommand === 'function'
      ? Boolean(document.execCommand('insertText', false, inserted))
      : false;
    if (!execOk) {
      if (typeof area.setRangeText === 'function') {
        area.setRangeText(inserted, start, end, 'end');
      } else {
        area.value = `${before}${inserted}${after}`;
        const nextPos = start + inserted.length;
        area.setSelectionRange?.(nextPos, nextPos);
      }
      area.dispatchEvent(new Event('input', { bubbles: true }));
    }
    this._refreshComposerMentionLayers();
    return true;
  }

  _syncEditorTarget(idx, layerId = null) {
    const editor = this.editor;
    const box = editor?.state?.boxes?.[idx];
    if (!editor || !box) return;
    if (editor.selected !== idx) editor.select(idx);
    if (layerId && editor.picked !== layerId) editor.pick(layerId);
    else if (!layerId && editor.picked) editor.pick(box.id);
  }

  _isAdvancedFor(video) {
    if (!video) return false;
    const pinned = this._composerAdvancedPins.get(video.id);
    if (pinned !== undefined) return Boolean(pinned);
    if (isRecord(video.prompt_spec)) return Boolean(video.prompt_spec.advanced);
    return false;
  }

  _renderComposer({ focusPrimary = false } = {}) {
    if (!this._composerTarget) return;
    this._composerRenderSeq = (this._composerRenderSeq ?? 0) + 1;
    const editor = this.editor;
    const state = editor.state;
    const readOnly = (editor.readOnly?.length ?? 0) > 0;
    const connected = this._connected ?? (typeof editor.host?.connected === 'function'
      ? editor.host.connected()
      : { images: [], audios: [], videos: [], video_audios: [] });

    const creating = !this._composerEl;
    const openerBefore = creating && typeof document !== 'undefined' ? document.activeElement : null;
    if (!this._composerEl) {
      this._composerEl = el('div', 'h3cet-composer');
      this._composerEl.tabIndex = -1;
      this._composerEl.setAttribute('role', 'dialog');
      this._composerEl.setAttribute('aria-modal', 'true');
      this._composerEl.addEventListener('click', (e) => {
        e.stopPropagation();
        const pop = this._activePopover;
        if (pop?.el && !pop.el.contains(e.target) && !(pop.anchor && (pop.anchor === e.target || pop.anchor.contains?.(e.target)))) {
          this._closeSubPopover();
        }
      });
      this.root.append(this._composerEl);
    }

    const panel = this._composerEl;
    const prevBody = panel.querySelector?.('.h3cet-comp-body');
    const sameClip = panel.dataset.composerClip === this._composerTarget.boxId;
    const savedScrollTop = sameClip && prevBody ? (prevBody.scrollTop || 0) : 0;

    const composerFallback = () => {
      if (this._composerAnchor?.isConnected) return this._composerAnchor;
      const targetKey = this._composerTarget?.kind === 'bridge'
        ? `bridge:${this._composerTarget.before}`
        : this._composerTarget?.boxId;
      const liveCell = targetKey ? this._promptNodes.get(targetKey)?.cell : null;
      if (liveCell?.isConnected) return liveCell;
      return this.root;
    };

    if (this._composerTarget.kind === 'bridge') {
      this._destroyComposerMentionLayers();
      this._composerPresetsBar?.close?.();
      this._composerTriggerNotice = null;
      this._buildBridgeComposer(panel, state, readOnly);
      this._positionComposer();
      if (!this._composerFocus) {
        this._composerFocus = createModalFocusManager({
          container: () => this._composerEl,
          fallbackFocus: composerFallback,
        });
      }
      if (!this._composerFocus.isActive()) {
        this._composerFocus.activate({
          container: panel,
          previousFocus: openerBefore,
          initialFocus: focusPrimary ? () => panel.querySelector?.('textarea') ?? null : null,
          fallbackFocus: composerFallback,
        });
      } else if (focusPrimary) {
        panel.querySelector?.('textarea')?.focus?.();
      }
      return;
    }

    const idx = state.boxes.findIndex((b) => b.id === this._composerTarget.boxId);
    if (idx < 0) { this.closeComposer(); return; }
    this._destroyComposerMentionLayers();
    this._lastFocusedComposerTa = null;
    const box = state.boxes[idx];
    const layerId = this._composerTarget.layerId && (box.layers ?? []).some((l) => l.id === this._composerTarget.layerId)
      ? this._composerTarget.layerId
      : null;
    const layer = layerId ? (box.layers ?? []).find((l) => l.id === layerId) : null;
    const video = layer ?? box;
    const trackLocked = tracks.isBoxOnLockedTrack(state, box);
    const trackLockMsg = trackLocked ? tracks.trackLockedMessage(state, box.track) : '';
    const composerLocked = readOnly || trackLocked;
    const summary = this._summaryOf(state, box, layerId);
    if (this._activeShotIdx >= Math.max(1, summary.shots.length)) this._activeShotIdx = 0;

    delete panel.dataset.composerBridge;
    panel.dataset.composerClip = box.id;
    panel.dataset.composerMode = this._composerSections ? 'sections' : 'one-box';
    panel.dataset.composerMore = this._composerMore ? '1' : '0';
    panel.setAttribute('aria-label', `Clip ${idx + 1} composer`);

    const takes = !layer ? this._clipTakes(box) : [];
    const viewTakeIdx = takes.length > 1 && this._previewTake?.boxId === box.id
      ? Math.max(0, Math.min(takes.length - 1, this._previewTake.index))
      : 0;

    // 1. Sleek Draggable Header: grip + < Clip N > + optional < Take N of M > + Sections/One box + Open in Classic + ×
    const head = el('div', 'h3cet-comp-head');
    this._bindComposerDrag(head);
    const grip = el('span', 'h3cet-comp-grip');
    grip.setAttribute('aria-hidden', 'true');

    const nav = el('div', 'h3cet-comp-nav');
    const prevBtn = el('button', 'h3cet-comp-tool');
    prevBtn.type = 'button';
    prevBtn.dataset.action = 'prev-clip';
    prevBtn.setAttribute('aria-label', 'Previous clip');
    prevBtn.title = 'Previous clip';
    prevBtn.disabled = idx <= 0;
    prevBtn.append(icon('left'));
    prevBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (idx > 0) {
        editor.select(idx - 1);
        this.openClipComposer(idx - 1, null, this._promptNodes.get(state.boxes[idx - 1].id)?.cell);
      }
    });
    const titleText = layer ? `Clip ${idx + 1} · ${summary.layerLabel}` : `Clip ${idx + 1}`;
    const titleEl = el('span', 'h3cet-comp-title', titleText);
    const clipColor = model.clipColor(box);
    let colorDot = null;
    if (clipColor) {
      colorDot = el('span', 'h3cet-comp-color-dot');
      colorDot.setAttribute('aria-hidden', 'true');
      colorDot.dataset.clipColor = clipColor;
      colorDot.dataset.clipColorName = model.clipColorName(clipColor);
      if (typeof colorDot.style?.setProperty === 'function') colorDot.style.setProperty('--h3c-clip-color', clipColor);
      else colorDot.style['--h3c-clip-color'] = clipColor;
    }
    const nextBtn = el('button', 'h3cet-comp-tool');
    nextBtn.type = 'button';
    nextBtn.dataset.action = 'next-clip';
    nextBtn.setAttribute('aria-label', 'Next clip');
    nextBtn.title = 'Next clip';
    nextBtn.disabled = idx >= state.boxes.length - 1;
    nextBtn.append(icon('right'));
    nextBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (idx < state.boxes.length - 1) {
        editor.select(idx + 1);
        this.openClipComposer(idx + 1, null, this._promptNodes.get(state.boxes[idx + 1].id)?.cell);
      }
    });
    if (colorDot) nav.append(prevBtn, colorDot, titleEl, nextBtn);
    else nav.append(prevBtn, titleEl, nextBtn);
    head.append(grip, nav);

    if (takes.length > 1) {
      const takeGrp = el('div', 'h3cet-comp-takes');
      takeGrp.setAttribute('role', 'group');
      takeGrp.setAttribute('aria-label', 'Takes of this clip');
      const tPrev = el('button', 'h3cet-comp-tool');
      tPrev.type = 'button';
      tPrev.dataset.action = 'take-prev';
      tPrev.setAttribute('aria-label', 'Previous take');
      tPrev.disabled = viewTakeIdx <= 0;
      tPrev.append(icon('left'));
      tPrev.addEventListener('click', (e) => {
        e.stopPropagation();
        this._stepTake(box, takes, viewTakeIdx - 1);
      });
      const tLbl = el('button', 'h3cet-comp-tool', `Take ${viewTakeIdx + 1} of ${takes.length}`);
      tLbl.type = 'button';
      tLbl.dataset.action = 'take-menu';
      tLbl.setAttribute('aria-haspopup', 'menu');
      tLbl.title = 'Choose a saved take of this clip';
      tLbl.addEventListener('click', (e) => {
        e.stopPropagation();
        this._openTakeMenuPopover(box, takes, viewTakeIdx, tLbl);
      });
      const tNext = el('button', 'h3cet-comp-tool');
      tNext.type = 'button';
      tNext.dataset.action = 'take-next';
      tNext.setAttribute('aria-label', 'Next take');
      tNext.disabled = viewTakeIdx >= takes.length - 1;
      tNext.append(icon('right'));
      tNext.addEventListener('click', (e) => {
        e.stopPropagation();
        this._stepTake(box, takes, viewTakeIdx + 1);
      });
      takeGrp.append(tPrev, tLbl, tNext);
      head.append(takeGrp);
    }

    const headRight = el('div', 'h3cet-comp-head-right');
    const secToggle = el('button', 'h3cet-link', this._composerSections ? PROMPT_MODE_LABELS.singleField : 'Sections');
    secToggle.type = 'button';
    secToggle.dataset.action = 'toggle-sections';
    secToggle.setAttribute('aria-pressed', String(this._composerSections));
    secToggle.title = this._composerSections
      ? PROMPT_MODE_LABELS.singleFieldTooltip
      : 'Write subjects, shots and sound in separate fields';
    secToggle.addEventListener('click', (e) => {
      e.stopPropagation();
      this._closeSubPopover();
      this._composerPresetsBar?.close?.();
      this.editor?.card?.hide?.();
      this._composerSections = !this._composerSections;
      this._renderComposer({ focusPrimary: !this._composerSections });
    });

    const classicBtn = el('button', 'h3cet-comp-tool');
    classicBtn.type = 'button';
    classicBtn.dataset.action = 'all-settings';
    classicBtn.title = 'Open in Classic';
    classicBtn.setAttribute('aria-label', 'Open in Classic');
    classicBtn.append(icon('minimize'));
    classicBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      const targetTab = this._composerMore ? 'box' : 'prompt';
      this._syncEditorTarget(idx, layerId);
      this.closeComposer();
      this._minimizeTo({ tab: targetTab, page: 'box' });
    });

    const closeBtn = el('button', 'h3cet-comp-tool');
    closeBtn.type = 'button';
    closeBtn.dataset.action = 'close-composer';
    closeBtn.setAttribute('aria-label', 'Close composer');
    closeBtn.title = 'Close (Esc)';
    closeBtn.append(icon('close'));
    closeBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      this.closeComposer();
    });
    headRight.append(secToggle, classicBtn, closeBtn);
    head.append(headRight);

    // 2. Unified Composer Body
    const body = el('div', 'h3cet-comp-body');
    body.addEventListener('scroll', () => {
      this.editor?.card?.hide?.();
      this._composerPresetsBar?.reposition?.();
    });
    const renderIndex = this._renderIndex ?? model.buildAudioIndex(state);
    const clipRefs = clipReferenceSlots(state, idx, connected, layerId);

    // 2.0 Live denoising preview panel inside Clip Composer when this clip is actively rendering
    const compLive = el('div', 'h3cet-comp-live');
    compLive.dataset.compLive = box.id;
    compLive.hidden = true;
    const compLiveMedia = el('div', 'h3cet-comp-live-media');
    compLiveMedia.dataset.compLiveMedia = '1';
    const compLiveRow = el('div', 'h3cet-pop-row');
    const compLiveMsg = el('span', 'h3cet-help');
    compLiveMsg.dataset.compLiveMsg = '1';
    compLiveMsg.style.marginRight = 'auto';
    const compLiveStop = el('button', 'h3cet-btn is-danger', 'Stop');
    compLiveStop.type = 'button';
    compLiveStop.dataset.action = 'stop-render';
    compLiveStop.addEventListener('click', (e) => { e.stopPropagation(); this._triggerStopRender(); });
    compLiveRow.append(compLiveMsg, compLiveStop);
    compLive.append(compLiveMedia, compLiveRow);
    body.append(compLive);

    // 2a. Top strip: 40x40 rounded square reference thumbnails + heard sound chips + 40x40 dashed '+' plug button
    const refsRow = el('div', 'h3cet-comp-refs');
    refsRow.setAttribute('role', 'group');
    refsRow.setAttribute('aria-label', 'Plugged into this clip');
    for (const ref of clipRefs) {
      const roleWord = refRoleLabel(video, ref);
      const rBtn = el('button', `h3cet-p-ref${ref.preview ? '' : ' is-named'}${ref.kind === 'audio' ? ' is-sound' : ''}${ref.disabled ? ' is-disabled' : ''}`);
      rBtn.type = 'button';
      rBtn.dataset.refThumbKey = ref.key;
      rBtn.title = `${ref.name} · ${roleWord}${ref.slot ? ` (@${ref.slot})` : ''}${ref.disabled ? ' — muted' : ''} · Click for options`;
      rBtn.setAttribute('aria-label', `${ref.name} · ${roleWord}`);
      if (ref.preview) {
        const img = el('img');
        img.dataset.src = ref.preview;
        img.alt = ref.name;
        img.draggable = false;
        rBtn.append(img);
      } else {
        rBtn.append(icon(REF_ICONS[ref.kind] ?? 'image'), el('span', null, ref.name));
      }
      rBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        this._openRefThumbPopover(idx, layerId, ref, rBtn);
      });
      refsRow.append(rBtn);
    }
    if (!layer) {
      const heardSlices = heardAudioSlices(state, idx, renderIndex);
      const seenSlots = new Set(clipRefs.map((r) => r.slot).filter(Boolean));
      for (const slice of heardSlices) {
        if (seenSlots.has(slice.slot)) continue;
        seenSlots.add(slice.slot);
        const clipObj = (state.audio_clips ?? []).find((c) => c.slot === slice.slot);
        const rangeText = `${slice.sourceStart.toFixed(1)}–${slice.sourceEnd.toFixed(1)} s`;
        const sBtn = el('button', 'h3cet-p-ref is-named is-sound');
        sBtn.type = 'button';
        sBtn.dataset.refSoundSlot = slice.slot;
        sBtn.title = `${slice.title}: this clip hears ${rangeText} of it`;
        sBtn.setAttribute('aria-label', `${slice.title}: ${rangeText}`);
        sBtn.append(icon('sound'), el('span', null, rangeText));
        sBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          if (clipObj) this._openAudioPopover(clipObj, slice.title, slice, sBtn);
        });
        refsRow.append(sBtn);
      }
    }
    const addRefBtn = el('button', 'h3cet-p-ref-add');
    addRefBtn.type = 'button';
    addRefBtn.dataset.plugClip = box.id;
    addRefBtn.setAttribute('aria-label', 'Plug reference');
    addRefBtn.title = trackLocked ? trackLockMsg : 'Plug a character, place, picture, video, or sound into this clip';
    addRefBtn.disabled = composerLocked;
    addRefBtn.append(icon('plus'));
    addRefBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (editor.guardTrackLock?.(box) === false) return;
      this._openPlugPopover(idx, layerId, connected, addRefBtn);
    });
    refsRow.append(addRefBtn);
    const canRevealSocket = typeof editor.host?.revealOptionalSocket === 'function';
    const unwiredGroups = canRevealSocket ? unwiredReferenceGroups(connected) : [];
    if (canRevealSocket && unwiredGroups.length) {
      const revealWrap = el('div', 'h3cet-comp-reveal');
      revealWrap.setAttribute('role', 'group');
      revealWrap.setAttribute('aria-label', 'Reveal reference sockets');
      for (const group of unwiredGroups) {
        const copy = OPTIONAL_SOCKET_COPY[group];
        if (!copy) continue;
        const revBtn = el('button', 'h3cet-reveal-btn', copy.revealLabel);
        revBtn.type = 'button';
        revBtn.dataset.revealSocket = group;
        revBtn.title = copy.revealTooltip;
        revBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          editor.host.revealOptionalSocket(group);
        });
        revealWrap.append(revBtn);
      }
      refsRow.append(revealWrap);
    }
    body.append(refsRow);

    // 2b. Inline Take decision strip (.h3cv-decide style) when previewing or confirming a saved take
    if (!layer && takes.length > 1 && viewTakeIdx > 0 && takes[viewTakeIdx]) {
      const take = takes[viewTakeIdx];
      const sec = editor.takes?.boxSection;
      const confirm = this._takeSectionConfirm(take);
      const note = sec?.note?.box === box.id ? sec.note : null;
      const decide = el('div', 'h3cet-decide');
      decide.setAttribute('role', 'status');
      decide.dataset.decideTake = String(viewTakeIdx + 1);
      const row = el('div', 'h3cet-pop-row');
      row.style.flexWrap = 'wrap';
      if (confirm) {
        decide.append(el('strong', null, confirm.text));
        const isDel = /delete/i.test(confirm.label || '');
        const goBtn = el('button', `h3cet-btn ${isDel ? 'is-danger' : 'is-primary'}`, confirm.label || 'Confirm');
        goBtn.type = 'button';
        goBtn.dataset.action = 'confirm-take';
        goBtn.disabled = composerLocked;
        if (trackLocked) goBtn.title = trackLockMsg;
        goBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          if (editor.guardTrackLock?.(box) === false) return;
          this._confirmTakeAction(box, confirm);
        });
        const cancelBtn = el('button', 'h3cet-btn', 'Cancel');
        cancelBtn.type = 'button';
        cancelBtn.dataset.action = 'cancel-take-confirm';
        cancelBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          this._cancelTakeConfirm(box);
        });
        row.append(goBtn, cancelBtn);
      } else {
        decide.append(
          el('strong', null, `Watching take ${viewTakeIdx + 1}${take.seed != null ? ` · seed ${take.seed}` : ''}`),
          el('span', note?.problem ? 'is-bad' : null, note?.text
            ? note.text
            : take.usable === false
              ? `This take can’t be used: ${take.why || 'the film has changed since it was made'}.`
              : 'The clip uses another take. You can put this one in its place.'),
        );
        const useBtn = el('button', 'h3cet-btn is-primary', `Use take ${viewTakeIdx + 1}`);
        useBtn.type = 'button';
        useBtn.dataset.action = 'use-take';
        useBtn.disabled = composerLocked || take.usable === false;
        if (trackLocked) useBtn.title = trackLockMsg;
        useBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          if (editor.guardTrackLock?.(box) === false) return;
          this._triggerUseTake(box, take);
        });
        const backBtn = el('button', 'h3cet-btn', 'Back to active');
        backBtn.type = 'button';
        backBtn.dataset.action = 'back-take';
        backBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          this._stepTake(box, takes, 0);
        });
        const delBtn = el('button', 'h3cet-btn is-danger', `Delete take ${viewTakeIdx + 1}`);
        delBtn.type = 'button';
        delBtn.dataset.action = 'delete-take';
        delBtn.disabled = composerLocked || editor.host?.projectAttached === true;
        if (trackLocked) delBtn.title = trackLockMsg;
        delBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          if (editor.guardTrackLock?.(box) === false) return;
          this._triggerDeleteTake(box, take);
        });
        row.append(useBtn, backBtn, delBtn);
      }
      decide.append(row);
      body.append(decide);
    }

    const presenceEl = el('div', 'h3cp-mount');
    presenceEl.dataset.presenceBar = box.id;
    renderContinuityPresenceBar(presenceEl, editor, { boxIndex: idx, layerId, onMutated: () => this._renderComposer() });
    body.append(presenceEl);

    // 2b+. Compact Prompt Aids strip: PromptPresetsBar + wired LoRA trigger-words notice
    const aidsWrap = el('div', 'h3cet-comp-aids');
    const presetsBar = this._ensureComposerPresetsBar();
    presetsBar.sync();
    aidsWrap.append(presetsBar.root, this._buildTriggerWordsNotice());
    body.append(aidsWrap);

    // 2c. Prompt body: One box (borderless auto-growing 14px) OR Sections (Grouped dropdown + Advanced switch)
    if (this._composerSections) {
      this._buildSectionsBody(body, state, box, idx, layerId, video, summary, composerLocked);
    } else {
      this._buildOneBoxBody(body, state, box, idx, layerId, video, summary, composerLocked);
    }

    // 2d. Bottom inline borderless chip row + warm off-white Generate clip N / Try again pill
    body.append(this._buildChipsRow(state, box, idx, layer, layerId, video, summary, readOnly));

    // 2e. Inline Pinned Moments section right below the chip row when Remembers = 'moments I choose'
    if (idx > 0 && (video.memory || 'off') === 'selected') {
      body.append(this._buildPinnedMoments(state, box, idx, composerLocked, video));
    }

    // 2f. Inline progressive More drawer below hairline divider (NO separate Settings tab!)
    if (this._composerMore) {
      body.append(this._buildMoreDrawer(state, box, idx, layer, layerId, video, summary, clipRefs, connected, renderIndex, composerLocked));
    }

    const wasCompPlaying = this._pauseComposerPreviewVideo();
    panel.replaceChildren(head, body);
    if (wasCompPlaying) this.editor?.onPlayheadChange?.(this._playheadFrame);
    if (savedScrollTop > 0) body.scrollTop = savedScrollTop;
    showImages(panel);
    this._syncLivePreviewDom();
    this._positionComposer();
    if (!this._composerFocus) {
      this._composerFocus = createModalFocusManager({
        container: () => this._composerEl,
        fallbackFocus: composerFallback,
      });
    }
    if (!this._composerFocus.isActive()) {
      this._composerFocus.activate({
        container: panel,
        previousFocus: openerBefore,
        initialFocus: focusPrimary ? () => panel.querySelector?.('.h3cet-prompt-ta') ?? null : null,
        fallbackFocus: composerFallback,
      });
    } else if (focusPrimary) {
      panel.querySelector?.('.h3cet-prompt-ta')?.focus?.();
    }
  }

  _openTakeMenuPopover(box, takes, viewIdx, anchorEl) {
    this._openAnchoredPopover(`takes:${box.id}`, anchorEl, (pop) => {
      pop.append(el('div', 'h3cet-pop-title', 'Takes of this clip'));
      const list = el('div', 'h3cet-pop-list');
      takes.forEach((take, ti) => {
        const label = `Take ${ti + 1}${take.isActive ? ' · in use' : ''}${take.seed != null ? ` (${take.seed})` : ''}`;
        const btn = el('button', `h3cet-pop-item${ti === viewIdx ? ' is-active' : ''}`);
        btn.type = 'button';
        btn.dataset.takeOption = String(ti);
        btn.append(el('span', null, label), el('span', 'h3cet-lbl', ti === viewIdx ? '✓' : ''));
        btn.addEventListener('click', () => {
          this._closeSubPopover();
          this._stepTake(box, takes, ti);
        });
        list.append(btn);
      });
      pop.append(list);
    }, { align: 'left' });
  }

  // Updates Floating Composer chrome in place without tearing down focused inputs during typing!
  _syncComposerChrome() {
    if (!this._composerEl || !this._composerTarget || this._composerTarget.kind !== 'clip') return;
    const editor = this.editor;
    const state = editor?.state;
    if (!state) return;
    const idx = state.boxes.findIndex((b) => b.id === this._composerTarget.boxId);
    if (idx < 0) return;
    const box = state.boxes[idx];
    const layerId = this._composerTarget.layerId && (box.layers ?? []).some((l) => l.id === this._composerTarget.layerId)
      ? this._composerTarget.layerId
      : null;
    const layer = layerId ? (box.layers ?? []).find((l) => l.id === layerId) : null;
    const video = layer ?? box;
    const summary = this._summaryOf(state, box, layerId);
    const activeEl = typeof document !== 'undefined' ? document.activeElement : null;

    const secCount = this._composerEl.querySelector?.(`[data-sec-count="${box.id}"]`);
    if (secCount) setText(secCount, `· ${summary.sections.count} of ${summary.sections.total} written`);

    const readOnly = (editor.readOnly?.length ?? 0) > 0;
    const trackLocked = tracks.isBoxOnLockedTrack(state, box);
    const trackLockMsg = trackLocked ? tracks.trackLockedMessage(state, box.track) : '';

    const activeShotCam = summary.shots[this._activeShotIdx]?.cameraLabel || summary.cameraLabel || 'Any';
    const camBtn = this._composerEl.querySelector?.(`[data-cam-clip="${box.id}"]`);
    const camVal = camBtn?.querySelector?.('.h3cet-chip-v');
    if (camVal) setText(camVal, activeShotCam);
    if (camBtn) {
      camBtn.disabled = readOnly || trackLocked;
      camBtn.title = trackLocked
        ? trackLockMsg
        : `Camera: ${activeShotCam === 'Any' ? 'Choose framing & movement' : activeShotCam}`;
    }

    const durIn = this._composerEl.querySelector?.(`[data-dur-input="${box.id}"]`);
    if (durIn) {
      const renderedTotal = model.renderedFrames(state, idx);
      const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
      const tOut = Number.isInteger(box.trim_out) ? Math.min(renderedTotal, box.trim_out) : renderedTotal;
      const isTrimmed = tIn > 0 || tOut < renderedTotal;
      const isRetimed = model.isClipRetimed(box);
      const maxF = (isTrimmed || isRetimed) ? model.maxVisibleFramesByTrim(state, idx) : model.maxFrames(state);
      durIn.max = model.seconds(maxF);
      durIn.disabled = readOnly || trackLocked || box.imported === true;
      if (trackLocked) durIn.title = trackLockMsg;
      else if (durIn.title) durIn.title = '';
      if (durIn !== activeEl) {
        const nextSec = model.seconds(model.visibleFrames(state, idx));
        if (durIn.value !== nextSec) durIn.value = nextSec;
      }
    }

    const speedBtn = this._composerEl.querySelector?.(`[data-speed-clip="${box.id}"]`);
    if (speedBtn) {
      const isRetimed = model.isClipRetimed(box);
      const badge = isRetimed ? model.formatRetimeBadge(box) : '1×';
      speedBtn.classList.toggle('is-retimed', isRetimed);
      speedBtn.classList.toggle('is-open', this._activePopover?.key === `speed:${box.id}`);
      speedBtn.disabled = readOnly || trackLocked || Boolean(box.freeze);
      speedBtn.setAttribute('aria-label', `Speed & reverse: ${badge}`);
      speedBtn.setAttribute('aria-expanded', String(this._activePopover?.key === `speed:${box.id}`));
      speedBtn.title = readOnly
        ? 'Timeline is read-only — speed and reverse are disabled.'
        : trackLocked
          ? trackLockMsg
          : box.freeze
            ? 'Speed and reverse are unavailable on freeze clips.'
            : isRetimed
              ? `Clip retime: ${badge}${model.clipSpeed(box) !== 1 && !model.clipAudioPitchPreserve(box) ? ' (varispeed)' : ''}. Click to edit or reset speed & reverse.`
              : 'Clip speed & reverse (1×). Non-destructive CPU retiming.';
      const speedLbl = speedBtn.querySelector?.('.h3cet-speed-chip-lbl');
      if (speedLbl) setText(speedLbl, badge);
    }

    const memBtn = this._composerEl.querySelector?.(`[data-mem-clip="${box.id}"]`);
    if (memBtn) {
      const mode = video.memory || 'off';
      const phrase = MEMORY_MODE_MAP[mode]?.phrase
        ?? MEMORY_MODE_OPTIONS.find((m) => m.key === mode)?.phrase
        ?? 'nothing';
      memBtn.dataset.memMode = mode;
      memBtn.className = `h3cet-chip h3cet-chip-mem mem-${mode}`;
      memBtn.disabled = readOnly || trackLocked;
      memBtn.title = trackLocked
        ? trackLockMsg
        : 'What earlier clips this clip remembers — click for visual modes';
      const memVal = memBtn.querySelector?.('.h3cet-chip-v');
      if (memVal) setText(memVal, phrase);
    }

    const goBtn = this._composerEl.querySelector?.(`[data-go-clip="${box.id}"]`);
    if (goBtn) {
      const st = editor.videoStatusOf?.(box, video.id) ?? editor.statusOf?.(box);
      const count = editor.takeCount?.() ?? 1;
      setText(goBtn, this._generateButtonText(idx, layer, summary, st, count));
      goBtn.disabled = (editor.readOnly?.length ?? 0) > 0 || Boolean(editor.queuing) || editor.host?.hasVideo?.() === false;
    }

    const presenceEl = this._composerEl.querySelector?.(`[data-presence-bar="${box.id}"]`);
    if (presenceEl) {
      renderContinuityPresenceBar(presenceEl, editor, { boxIndex: idx, layerId, onMutated: () => this._renderComposer() });
    }
    this._syncTriggerWordsNotice();
    this._composerPresetsBar?.sync?.();
    this._refreshComposerMentionLayers();
  }

  _generateButtonText(idx, layer, summary, st, count = 1) {
    const what = layer ? `video ${summary.layerLabel.split('·')[0].trim()}` : `clip ${idx + 1}`;
    const base = st?.status === 'done' ? 'Try again'
      : st?.status === 'outdated' ? `Update ${what}`
        : `Generate ${what}`;
    return count > 1 ? `${base}, ${count} takes` : base;
  }

  _buildOneBoxBody(body, state, box, idx, layerId, video, summary, readOnly) {
    const editor = this.editor;
    if (summary.isLegacyRaw) {
      const rawBar = el('div', 'h3cet-p-raw-bar');
      rawBar.append(el('span', null, 'Raw text prompt'));
      const convBtn = el('button', 'h3cet-btn', 'Convert to Sections');
      convBtn.type = 'button';
      convBtn.dataset.action = 'convert-structured';
      convBtn.disabled = readOnly;
      convBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        if (readOnly || editor.promptDraftsReady?.() === false) return;
        this._syncEditorTarget(idx, layerId);
        editor.convertPromptToStructured?.({ useAi: false });
      });
      rawBar.append(convBtn);
      body.append(rawBar);
    }

    // Compact shot pills ONLY when a clip has multiple shots
    if (summary.structured && summary.shots.length > 1) {
      const shotBar = el('div', 'h3cet-comp-shotbar');
      summary.shots.forEach((sh, si) => {
        const prefix = si > 0 && sh.transition === 'cut' ? 'Cut · ' : '';
        const btn = el('button', `h3cet-shot-tag${this._activeShotIdx === si ? ' is-active' : ''}`,
          `${prefix}Shot ${sh.number} · ${(sh.startMs / 1000).toFixed(1)}s`);
        btn.type = 'button';
        btn.dataset.shotTag = String(si);
        btn.addEventListener('click', (e) => {
          e.stopPropagation();
          this._activeShotIdx = si;
          editor.selectedShot = sh.number;
          this._renderComposer({ focusPrimary: true });
        });
        shotBar.append(btn);
      });
      body.append(shotBar);
    }

    const words = el('div', 'h3cet-words');
    const ta = el('textarea', 'h3cet-prompt-ta');
    ta.dataset.laneTa = box.id;
    if (layerId) ta.dataset.laneLayer = layerId;
    ta.setAttribute('aria-label', `Clip ${idx + 1} prompt`);
    ta.spellcheck = true;
    ta.placeholder = box.beat?.trim() || 'Describe what happens in this clip: who, where, what they do, how the camera moves.';
    ta.value = readLaneFieldText(box, video, summary, 'action', this._activeShotIdx);
    ta.disabled = readOnly;
    ta.addEventListener('input', () => {
      this._writeClipField(idx, layerId, 'action', ta.value, { shotIdx: this._activeShotIdx, structural: false });
    });
    words.append(this._wrapComposerMention(ta));
    body.append(words);
  }

  _buildSectionsBody(body, state, box, idx, layerId, video, summary, readOnly) {
    const editor = this.editor;
    const panel = el('div', 'h3cet-sec-panel');

    if (!COMPOSER_SECTIONS.some((s) => s.key === this._composerSection)) {
      this._composerSection = 'summary';
    }
    const activeSec = COMPOSER_SECTIONS.find((s) => s.key === this._composerSection) ?? COMPOSER_SECTIONS[1];
    const isAdvanced = this._isAdvancedFor(video);

    // Grouped Sections header line: Section [Summary v] · N of 6 written + Advanced switch
    const bar = el('div', 'h3cet-sec-bar');
    const pick = el('button', 'h3cet-sec-pick');
    pick.type = 'button';
    pick.dataset.action = 'section-picker';
    pick.setAttribute('aria-haspopup', 'menu');
    pick.setAttribute('aria-expanded', 'false');
    pick.title = 'Choose the part of the prompt to write';
    pick.append(el('span', 'h3cet-sec-word', 'Section'), el('span', null, activeSec.label), icon('chevron'));
    pick.addEventListener('click', (e) => {
      e.stopPropagation();
      this._openSectionMenu(box, summary, pick);
    });
    const countEl = el('span', 'h3cet-sec-count', `· ${summary.sections.count} of ${summary.sections.total} written`);
    countEl.dataset.secCount = box.id;

    const advBtn = el('button', 'h3cet-sec-adv');
    advBtn.type = 'button';
    advBtn.dataset.action = 'toggle-advanced';
    advBtn.setAttribute('role', 'switch');
    advBtn.setAttribute('aria-checked', String(isAdvanced));
    advBtn.title = 'Show detailed shot, camera, lighting, acting, and retention fields';
    advBtn.append(el('span', null, 'Advanced'), el('span', 'h3cet-sec-adv-track'));
    advBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      const next = !this._isAdvancedFor(video);
      this._composerAdvancedPins.set(video.id, next);
      if (!readOnly && isRecord(video.prompt_spec) && editor.promptDraftsReady?.() !== false) {
        this._syncEditorTarget(idx, layerId);
        const draft = normalizePromptSpec(video.prompt_spec);
        draft.advanced = next;
        editor.applyPromptSpec(draft, { structural: true });
      } else {
        this._renderComposer();
      }
    });
    bar.append(pick, countEl, advBtn);
    panel.append(bar);

    const mutateSpec = (fn, { structural = false, rerender = false } = {}) => {
      if (readOnly || editor.promptDraftsReady?.() === false || editor.guardTrackLock?.(box) === false) return;
      this._syncEditorTarget(idx, layerId);
      const draft = isRecord(video.prompt_spec)
        ? normalizePromptSpec(video.prompt_spec)
        : (String(video.prompt ?? '').trim()
          ? normalizePromptSpec(rawToPromptSpec(String(video.prompt), { carryMs: editor.promptCarryMs?.() ?? 0 }).prompt_spec)
          : createEmptyPromptSpec());
      if (!draft.shots.length) draft.shots.push(createEmptyPromptSpec().shots[0]);
      if (this._isAdvancedFor(video)) draft.advanced = true;
      fn(draft);
      this._suppressLiveSync = true;
      try {
        editor.applyPromptSpec(draft, { structural });
      } finally {
        this._suppressLiveSync = false;
      }
      this._updatePromptCardTexts();
      this._syncComposerChrome();
      if (rerender) this._renderComposer();
    };

    const spec = isRecord(video.prompt_spec)
      ? normalizePromptSpec(video.prompt_spec)
      : (String(video.prompt ?? '').trim()
        ? normalizePromptSpec(rawToPromptSpec(String(video.prompt), { carryMs: editor.promptCarryMs?.() ?? 0 }).prompt_spec)
        : createEmptyPromptSpec());
    if (!spec.shots.length) spec.shots.push(createEmptyPromptSpec().shots[0]);
    const sec = activeSec.key;

    if (sec === 'summary') {
      const f = el('div', 'h3cet-field');
      f.append(el('span', 'h3cet-field-lbl', 'Clip summary'));
      const ta = el('textarea', 'h3cet-sec-ta');
      ta.dataset.secSummary = box.id;
      ta.value = spec.summary || '';
      ta.placeholder = 'One-sentence overview of this clip…';
      ta.disabled = readOnly;
      ta.addEventListener('input', () => mutateSpec((d) => { d.summary = ta.value; }));
      f.append(this._wrapComposerMention(ta));
      panel.append(f);

      if (!layerId) {
        const bf = el('div', 'h3cet-field');
        bf.append(el('span', 'h3cet-field-lbl', 'Story beat (synced with Story outline)'));
        const bIn = el('input', 'h3cet-pop-input');
        bIn.type = 'text';
        bIn.dataset.secBeat = box.id;
        bIn.value = String(box.beat ?? '');
        bIn.placeholder = 'Story beat for this clip…';
        bIn.disabled = readOnly;
        bIn.addEventListener('input', () => this._writeClipField(idx, null, 'beat', bIn.value, { structural: false }));
        bf.append(bIn);
        panel.append(bf);
      }

      if (isAdvanced) {
        const stF = el('div', 'h3cet-field');
        stF.append(el('span', 'h3cet-field-lbl', 'Clip style override (optional)'));
        const stIn = el('input', 'h3cet-pop-input');
        stIn.type = 'text';
        stIn.dataset.secStyle = box.id;
        stIn.value = spec.style || '';
        stIn.placeholder = 'Leave blank to inherit shared project style…';
        stIn.disabled = readOnly;
        stIn.addEventListener('input', () => mutateSpec((d) => { d.style = stIn.value; }));
        stF.append(stIn);
        panel.append(stF);
      }
    } else if (sec === 'subjects') {
      const defs = spec.subject_definitions ?? [];
      if (!defs.length) {
        panel.append(el('p', 'h3cet-help', 'No explicit <Subject N> definitions yet.'));
      }
      defs.forEach((def, di) => {
        const card = el('div', 'h3cet-settings-card');
        const row = el('div', 'h3cet-pop-row');
        row.append(el('strong', 'h3cet-settings-title', def.target || `<Subject ${di + 1}>`));
        const del = el('button', 'h3cet-btn is-danger', 'Remove');
        del.type = 'button';
        del.style.marginLeft = 'auto';
        del.disabled = readOnly;
        del.addEventListener('click', () => mutateSpec((d) => { d.subject_definitions.splice(di, 1); }, { structural: true, rerender: true }));
        row.append(del);
        const inp = el('input', 'h3cet-pop-input');
        inp.type = 'text';
        inp.value = def.description || '';
        inp.placeholder = 'Visual description of this subject…';
        inp.disabled = readOnly;
        inp.addEventListener('input', () => mutateSpec((d) => { if (d.subject_definitions[di]) d.subject_definitions[di].description = inp.value; }));
        card.append(row, inp);
        panel.append(card);
      });
      const addSub = el('button', 'h3cet-btn', '+ Add subject');
      addSub.type = 'button';
      addSub.style.alignSelf = 'flex-start';
      addSub.disabled = readOnly;
      addSub.addEventListener('click', () => mutateSpec((d) => {
        d.subject_definitions.push({ target: `<Subject ${d.subject_definitions.length + 1}>`, description: '', sources: [] });
      }, { structural: true, rerender: true }));
      panel.append(addSub);

      if (isAdvanced) {
        const rets = spec.retention_analysis ?? [];
        const retField = el('div', 'h3cet-field');
        retField.append(el('span', 'h3cet-field-lbl', `Retention notes (${rets.length})`));
        rets.forEach((ret, ri) => {
          const row = el('div', 'h3cet-pop-row');
          const rIn = el('input', 'h3cet-pop-input');
          rIn.type = 'text';
          rIn.value = ret.detail || ret.target || '';
          rIn.placeholder = 'What to keep consistent across shots…';
          rIn.disabled = readOnly;
          rIn.addEventListener('input', () => mutateSpec((d) => { if (d.retention_analysis[ri]) d.retention_analysis[ri].detail = rIn.value; }));
          const rm = el('button', 'h3cet-btn is-icon is-danger');
          rm.type = 'button';
          rm.disabled = readOnly;
          rm.append(icon('close'));
          rm.addEventListener('click', () => mutateSpec((d) => { d.retention_analysis.splice(ri, 1); }, { structural: true, rerender: true }));
          row.append(rIn, rm);
          retField.append(row);
        });
        const addRet = el('button', 'h3cet-btn', '+ Add retention note');
        addRet.type = 'button';
        addRet.style.alignSelf = 'flex-start';
        addRet.disabled = readOnly;
        addRet.addEventListener('click', () => mutateSpec((d) => {
          d.retention_analysis.push({ target: '<Subject 1>', shots: [1], scope: 'visual', relationship: 'keep', detail: '' });
        }, { structural: true, rerender: true }));
        retField.append(addRet);
        panel.append(retField);
      }
    } else if (sec === 'shots') {
      spec.shots.forEach((sh, si) => {
        const card = el('div', 'h3cet-settings-card');
        const headRow = el('div', 'h3cet-pop-row');
        headRow.append(el('span', 'h3cet-settings-title', `Shot ${sh.number ?? (si + 1)} · ${((sh.start_ms ?? 0) / 1000).toFixed(1)}s`));
        const camOpen = el('button', 'h3cet-btn', 'Visual Camera Picker');
        camOpen.type = 'button';
        camOpen.style.marginLeft = 'auto';
        camOpen.disabled = readOnly;
        camOpen.addEventListener('click', () => this._openVisualCameraPicker(idx, layerId, sh.number ?? (si + 1), 'framing'));
        headRow.append(camOpen);
        if (spec.shots.length > 1) {
          const rm = el('button', 'h3cet-btn is-danger', '×');
          rm.type = 'button';
          rm.disabled = readOnly;
          rm.addEventListener('click', () => mutateSpec((d) => {
            d.shots.splice(si, 1);
            d.shots.forEach((s, k) => { s.number = k + 1; });
          }, { structural: true, rerender: true }));
          headRow.append(rm);
        }
        const act = el('textarea', 'h3cet-sec-ta');
        act.style.minHeight = '54px';
        act.dataset.laneShot = String(si);
        act.value = sh.action_chain?.primary_action || sh.subject_state?.summary || '';
        act.placeholder = 'Primary action for this shot…';
        act.disabled = readOnly;
        act.addEventListener('input', () => mutateSpec((d) => {
          const target = d.shots[si];
          if (!target) return;
          const wasFallback = !target.action_chain.primary_action && Boolean(target.subject_state?.summary);
          target.action_chain.primary_action = act.value;
          if (wasFallback || !act.value.trim()) {
            if (wasFallback && target.subject_state) target.subject_state.summary = '';
          }
        }));
        card.append(headRow, this._wrapComposerMention(act));

        if (isAdvanced) {
          const advGrid = el('div', 'h3cet-pair');
          const addAdvInput = (label, value, placeholder, onWrite) => {
            const f = el('div', 'h3cet-pop-field');
            f.append(el('span', 'h3cet-pop-lbl', label));
            const inp = el('input', 'h3cet-pop-input');
            inp.type = 'text';
            inp.value = value || '';
            inp.placeholder = placeholder;
            inp.disabled = readOnly;
            inp.addEventListener('input', () => mutateSpec((d) => { if (d.shots[si]) onWrite(d.shots[si], inp.value); }));
            f.append(inp);
            advGrid.append(f);
          };
          addAdvInput('Initial state', sh.action_chain?.initial_state, 'Starting pose or setup…', (s, v) => { s.action_chain.initial_state = v; });
          addAdvInput('Lighting', sh.lighting?.atmosphere || sh.lighting?.key_light, 'Key light, mood…', (s, v) => { s.lighting.atmosphere = v; });
          addAdvInput('Expression / Acting', sh.subject_state?.expression, 'Gaze, expression…', (s, v) => { s.subject_state.expression = v; });
          addAdvInput('Shot style', sh.style, 'Optional shot style…', (s, v) => { s.style = v; });
          card.append(advGrid);
        }
        panel.append(card);
      });
      const addShot = el('button', 'h3cet-btn', '+ Add shot');
      addShot.type = 'button';
      addShot.style.alignSelf = 'flex-start';
      addShot.disabled = readOnly;
      addShot.addEventListener('click', () => mutateSpec((d) => {
        const next = createEmptyPromptSpec().shots[0];
        next.number = d.shots.length + 1;
        next.start_ms = Math.round((model.visibleFrames(state, idx) / model.FPS) * 500);
        next.transition = 'cut';
        d.shots.push(next);
      }, { structural: true, rerender: true }));
      panel.append(addShot);
    } else if (sec === 'camera') {
      const sh = spec.shots[this._activeShotIdx] ?? spec.shots[0];
      const topRow = el('div', 'h3cet-pop-row');
      topRow.append(el('span', 'h3cet-field-lbl', `Shot ${sh.number ?? 1} camera`));
      const pickerBtn = el('button', 'h3cet-btn is-primary', 'Open Visual Camera Picker…');
      pickerBtn.type = 'button';
      pickerBtn.style.marginLeft = 'auto';
      pickerBtn.disabled = readOnly;
      pickerBtn.addEventListener('click', () => this._openVisualCameraPicker(idx, layerId, sh.number ?? 1, 'framing'));
      topRow.append(pickerBtn);
      panel.append(topRow);
      this._appendCameraQuickGrids(panel, idx, layerId, readOnly);

      if (isAdvanced) {
        const advGrid = el('div', 'h3cet-pair');
        const addCamField = (label, value, placeholder, onWrite) => {
          const f = el('div', 'h3cet-pop-field');
          f.append(el('span', 'h3cet-pop-lbl', label));
          const inp = el('input', 'h3cet-pop-input');
          inp.type = 'text';
          inp.value = value || '';
          inp.placeholder = placeholder;
          inp.disabled = readOnly;
          inp.addEventListener('input', () => mutateSpec((d) => {
            const target = d.shots[this._activeShotIdx] ?? d.shots[0];
            if (target) onWrite(target, inp.value);
          }));
          f.append(inp);
          advGrid.append(f);
        };
        addCamField('Camera position', sh.camera_chain?.position, 'Eye level, low angle…', (s, v) => { s.camera_chain.position = v; });
        addCamField('Direction', sh.camera_chain?.direction, 'Left to right, forward…', (s, v) => { s.camera_chain.direction = v; });
        addCamField('Speed', sh.camera_chain?.speed, 'Slow, steady, brisk…', (s, v) => { s.camera_chain.speed = v; });
        addCamField('Depth of field', sh.camera_chain?.depth_of_field, 'Shallow, deep…', (s, v) => { s.camera_chain.depth_of_field = v; });
        panel.append(advGrid);
      }
    } else if (sec === 'dialogue') {
      const dIdx = spec.shots.length > 1
        ? (this._activeShotIdx >= 0 && this._activeShotIdx < spec.shots.length ? this._activeShotIdx : dialogueShotIndex(spec))
        : 0;
      const sh = spec.shots[dIdx] ?? spec.shots[0];
      if (spec.shots.length > 1) {
        const shotBar = el('div', 'h3cet-comp-shotbar');
        spec.shots.forEach((s, si) => {
          const cnt = Array.isArray(s?.dialogue) ? s.dialogue.filter((d) => String(d?.text ?? '').trim()).length : 0;
          const b = el('button', `h3cet-shot-tag${si === dIdx ? ' is-active' : ''}`, `Shot ${s.number ?? (si + 1)}${cnt ? ` (${cnt})` : ''}`);
          b.type = 'button';
          b.dataset.dialogueShot = String(si);
          b.addEventListener('click', (e) => {
            e.stopPropagation();
            this._activeShotIdx = si;
            this._renderComposer();
          });
          shotBar.append(b);
        });
        panel.append(shotBar);
      }

      const dlgKey = `${box.id}:${layerId || ''}:${dIdx}`;
      const savedLines = Array.isArray(sh?.dialogue) ? sh.dialogue : [];
      const rowTarget = Math.max(1, savedLines.length, this._dialogueMinRows.get(dlgKey) || 0);
      const displayLines = Array.from({ length: rowTarget }, (_, k) => savedLines[k]
        ?? { speakers: [`S${k + 1}`], identity: '<Subject 1>', language: 'English', text: '' });
      const rowControls = [];
      const commitDialogueRows = (opts = {}) => mutateSpec((d) => {
        const target = d.shots[dIdx] ?? d.shots[0];
        if (!target) return;
        target.dialogue = rowControls
          .map((r, ri) => ({
            ...(r.base ?? {}),
            speakers: Array.isArray(r.base?.speakers) && r.base.speakers.length ? r.base.speakers : [`S${ri + 1}`],
            identity: r.idIn ? r.idIn.value : String(r.base?.identity ?? '<Subject 1>'),
            language: r.langIn ? r.langIn.value : String(r.base?.language ?? 'English'),
            text: r.ta.value,
          }))
          .filter((item) => String(item.text ?? '').trim());
      }, opts);

      displayLines.forEach((line, li) => {
        const card = el('div', displayLines.length > 1 ? 'h3cet-settings-card' : 'h3cet-field');
        const lblRow = el('div', 'h3cet-pop-row');
        lblRow.append(el('span', 'h3cet-field-lbl', displayLines.length > 1
          ? `Shot ${sh.number ?? (dIdx + 1)} · Line ${li + 1} <d>`
          : `Shot ${sh.number ?? (dIdx + 1)} spoken dialogue <d>`));
        const ctrl = { base: line, ta: null, idIn: null, langIn: null };
        rowControls.push(ctrl);

        if (displayLines.length > 1) {
          const rm = el('button', 'h3cet-btn is-danger', '×');
          rm.type = 'button';
          rm.dataset.removeDialogueLine = String(li);
          rm.style.marginLeft = 'auto';
          rm.disabled = readOnly;
          rm.addEventListener('click', () => {
            const idxAt = rowControls.indexOf(ctrl);
            if (idxAt >= 0) rowControls.splice(idxAt, 1);
            this._dialogueMinRows.set(dlgKey, Math.max(1, rowControls.length));
            commitDialogueRows({ structural: true, rerender: true });
          });
          lblRow.append(rm);
        }
        card.append(lblRow);

        const ta = el('textarea', 'h3cet-sec-ta');
        if (li === 0) ta.dataset.secDialogue = box.id;
        ta.dataset.secDialogueIdx = String(li);
        ta.dataset.secDialogueShot = String(dIdx);
        ta.value = String(line?.text ?? '');
        ta.placeholder = 'Spoken line…';
        ta.disabled = readOnly;
        ta.addEventListener('input', () => commitDialogueRows());
        ctrl.ta = ta;
        card.append(this._wrapComposerMention(ta));

        if (isAdvanced) {
          const advGrid = el('div', 'h3cet-pair');
          const idF = el('div', 'h3cet-pop-field');
          idF.append(el('span', 'h3cet-pop-lbl', 'Speaker identity'));
          const idIn = el('input', 'h3cet-pop-input');
          idIn.type = 'text';
          idIn.value = String(line?.identity ?? '<Subject 1>');
          idIn.disabled = readOnly;
          idIn.addEventListener('input', () => commitDialogueRows());
          ctrl.idIn = idIn;
          idF.append(idIn);
          const langF = el('div', 'h3cet-pop-field');
          langF.append(el('span', 'h3cet-pop-lbl', 'Language'));
          const langIn = el('input', 'h3cet-pop-input');
          langIn.type = 'text';
          langIn.value = String(line?.language ?? 'English');
          langIn.disabled = readOnly;
          langIn.addEventListener('input', () => commitDialogueRows());
          ctrl.langIn = langIn;
          langF.append(langIn);
          advGrid.append(idF, langF);
          card.append(advGrid);
        }
        panel.append(card);
      });

      const addDlg = el('button', 'h3cet-btn', '+ Add dialogue line');
      addDlg.type = 'button';
      addDlg.dataset.action = 'add-dialogue-line';
      addDlg.style.alignSelf = 'flex-start';
      addDlg.disabled = readOnly;
      addDlg.addEventListener('click', () => {
        this._dialogueMinRows.set(dlgKey, displayLines.length + 1);
        this._renderComposer();
      });
      panel.append(addDlg);
    } else if (sec === 'sound') {
      const s1 = el('div', 'h3cet-field');
      s1.append(el('span', 'h3cet-field-lbl', 'Overall soundscape'));
      const sndIn = el('input', 'h3cet-pop-input');
      sndIn.type = 'text';
      sndIn.dataset.secSoundscape = box.id;
      sndIn.value = spec.overall_soundscape || '';
      sndIn.placeholder = 'Ambient room tone, rain, footsteps…';
      sndIn.disabled = readOnly;
      sndIn.addEventListener('input', () => mutateSpec((d) => { d.overall_soundscape = sndIn.value; }));
      s1.append(sndIn);

      const s2 = el('div', 'h3cet-field');
      s2.append(el('span', 'h3cet-field-lbl', 'Non-diegetic music'));
      const musIn = el('input', 'h3cet-pop-input');
      musIn.type = 'text';
      musIn.dataset.secMusic = box.id;
      musIn.value = spec.non_diegetic_music || '';
      musIn.placeholder = 'Optional score or leave silent…';
      musIn.disabled = readOnly;
      musIn.addEventListener('input', () => mutateSpec((d) => { d.non_diegetic_music = musIn.value; }));
      s2.append(musIn);

      const s3 = el('div', 'h3cet-field');
      s3.append(el('span', 'h3cet-field-lbl', `Shot ${this._activeShotIdx + 1} scene sound`));
      const scIn = el('input', 'h3cet-pop-input');
      scIn.type = 'text';
      scIn.dataset.secSceneSound = box.id;
      scIn.value = spec.shots[this._activeShotIdx]?.scene_sound || '';
      scIn.placeholder = 'Action-tied SFX in this shot…';
      scIn.disabled = readOnly;
      scIn.addEventListener('input', () => mutateSpec((d) => {
        const sh = d.shots[this._activeShotIdx] ?? d.shots[0];
        if (sh) sh.scene_sound = scIn.value;
      }));
      s3.append(scIn);
      panel.append(s1, s2, s3);
    }

    body.append(panel);
  }

  _openSectionMenu(box, summary, anchorEl) {
    const menuItems = [];
    this._openAnchoredPopover(`sec:${box.id}`, anchorEl, (pop) => {
      pop.setAttribute('aria-label', 'Prompt sections');
      for (const [groupKey, groupTitle] of SECTION_GROUPS) {
        const groupItems = COMPOSER_SECTIONS.filter((s) => s.group === groupKey);
        if (!groupItems.length) continue;
        pop.append(el('div', 'h3cet-menu-head', groupTitle));
        for (const sec of groupItems) {
          const written = Boolean(summary.sections.sections[sec.flag]);
          const active = this._composerSection === sec.key;
          const row = el('button', `h3cet-menu-row${written ? ' is-written' : ' is-empty'}${active ? ' is-active' : ''}`);
          row.type = 'button';
          row.dataset.secOption = sec.key;
          row.setAttribute('role', 'menuitemradio');
          row.setAttribute('aria-checked', String(active));
          row.append(el('span', 'h3cet-menu-check', active ? '✓' : ''), el('span', null, sec.label));
          if (written) row.append(el('span', 'h3cet-sec-dot'));
          row.append(el('span', 'h3cet-menu-note', written ? 'written' : 'empty'));
          row.addEventListener('click', () => {
            this._composerSection = sec.key;
            this._closeSubPopover();
            this._renderComposer();
            this._composerEl?.querySelector?.('[data-action="section-picker"]')?.focus?.();
          });
          menuItems.push(row);
          pop.append(row);
        }
      }
    }, {
      className: 'h3cet-sec-menu',
      align: 'left',
      role: 'menu',
      ariaLabel: 'Prompt section',
      onMount: (pop) => bindMenuPopover({
        menu: pop,
        trigger: anchorEl,
        items: menuItems,
        itemRole: 'menuitemradio',
        label: 'Prompt section',
        onClose: ({ restoreFocus } = {}) => this._closeSubPopover({ restoreFocus }),
      }),
    });
  }

  _buildChipsRow(state, box, idx, layer, layerId, video, summary, readOnly) {
    const editor = this.editor;
    const wrap = el('div', 'h3cet-comp-controls');
    const row = el('div', 'h3cet-chips-row');

    // 1. Inline length: [3.5] s
    const isImported = model.isImported(state, idx);
    const renderedTotal = model.renderedFrames(state, idx);
    const visFrames = model.visibleFrames(state, idx);
    const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const tOut = Number.isInteger(box.trim_out) ? Math.min(renderedTotal, box.trim_out) : renderedTotal;
    const isTrimmed = tIn > 0 || tOut < renderedTotal;
    const isRetimed = model.isClipRetimed(box);
    const useNonDestructive = isTrimmed || isRetimed;
    const maxF = useNonDestructive ? model.maxVisibleFramesByTrim(state, idx) : model.maxFrames(state);
    const durChip = el('label', 'h3cet-chip h3cet-chip-length');
    durChip.title = isImported
      ? 'An imported clip keeps the length of its file.'
      : isRetimed && isTrimmed
        ? `Retimed & trimmed visible length (up to ${model.seconds(maxF)} s non-destructively; edit Rendered frames in More to re-render).`
        : isRetimed
          ? `Retimed visible length (up to ${model.seconds(maxF)} s non-destructively; edit Rendered frames in More to re-render).`
          : isTrimmed
            ? `Trimmed visible length (up to ${model.seconds(maxF)} s non-destructively; edit Rendered frames in More to re-render).`
            : `Up to ${model.seconds(maxF)} s. Snaps to the H3 frame grid unless Exact is on.`;
    const trackLocked = tracks.isBoxOnLockedTrack(state, box);
    const trackLockMsg = trackLocked ? tracks.trackLockedMessage(state, box.track) : '';
    const durIn = el('input');
    durIn.type = 'number';
    durIn.step = '0.5';
    durIn.min = '0.5';
    durIn.max = model.seconds(maxF);
    durIn.inputMode = 'decimal';
    durIn.dataset.durInput = box.id;
    durIn.setAttribute('aria-label', 'Length (seconds)');
    durIn.value = model.seconds(visFrames);
    durIn.disabled = readOnly || trackLocked || isImported;
    if (trackLocked) {
      durIn.title = trackLockMsg;
      durChip.title = trackLockMsg;
    }
    markCommittedNumberInput(durIn);
    durIn.addEventListener('change', () => {
      if (readOnly || isImported || editor.promptDraftsReady?.() === false) return;
      if (editor.guardTrackLock?.(box) === false) {
        durIn.value = model.seconds(model.visibleFrames(state, idx));
        markCommittedNumberInput(durIn);
        return;
      }
      const secs = Number(durIn.value);
      if (!Number.isFinite(secs) || secs <= 0) {
        durIn.value = model.seconds(model.visibleFrames(state, idx));
        markCommittedNumberInput(durIn);
        return;
      }
      const targetFrames = Math.max(1, Math.round(secs * model.FPS));
      const curRendered = model.renderedFrames(state, idx);
      const curIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
      const curOut = Number.isInteger(box.trim_out) ? Math.min(curRendered, box.trim_out) : curRendered;
      const curTrimmed = curIn > 0 || curOut < curRendered;
      const curRetimed = model.isClipRetimed(box);
      editor.host?.undoStep?.();
      if (curTrimmed || curRetimed) {
        model.setVisibleFramesByTrim(state, idx, targetFrames);
      } else {
        model.setFrames(state, idx, targetFrames, editor.host.context());
      }
      editor.commit();
      editor.host?.undoStep?.();
      durIn.value = model.seconds(model.visibleFrames(state, idx));
      markCommittedNumberInput(durIn);
    });
    durChip.append(durIn, el('span', 'h3cet-chip-k', 's'));
    row.append(durChip);

    // 1b. Speed & reverse chip: [1× v] or active purple [2× v] / [↺ 0.5× v]
    const speedBadge = isRetimed ? model.formatRetimeBadge(box) : '1×';
    const speedPopOpen = this._activePopover?.key === `speed:${box.id}`;
    const speedBtn = el('button', `h3cet-chip h3cet-chip-speed${isRetimed ? ' is-retimed' : ''}${speedPopOpen ? ' is-open' : ''}`);
    speedBtn.type = 'button';
    speedBtn.dataset.speedClip = box.id;
    speedBtn.setAttribute('aria-haspopup', 'dialog');
    speedBtn.setAttribute('aria-expanded', String(speedPopOpen));
    speedBtn.setAttribute('aria-label', `Speed & reverse: ${speedBadge}`);
    speedBtn.disabled = readOnly || trackLocked || Boolean(box.freeze);
    speedBtn.title = readOnly
      ? 'Timeline is read-only — speed and reverse are disabled.'
      : trackLocked
        ? trackLockMsg
        : box.freeze
          ? 'Speed and reverse are unavailable on freeze clips.'
          : isRetimed
            ? `Clip retime: ${speedBadge}${model.clipSpeed(box) !== 1 && !model.clipAudioPitchPreserve(box) ? ' (varispeed)' : ''}. Click to edit or reset speed & reverse.`
            : 'Clip speed & reverse (1×). Non-destructive CPU retiming.';
    const speedLbl = el('span', 'h3cet-speed-chip-lbl', speedBadge);
    speedBtn.append(speedLbl, icon('chevron'));
    speedBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      this._openSpeedPopover(idx, speedBtn);
    });
    row.append(speedBtn);

    // 1c. Generative Extend +Head / +Tail actions for rendered main clips
    const boxStatus = editor.statusOf?.(box) ?? null;
    const boxStName = boxStatus?.status ?? 'pending';
    const isRenderedClip = editor.isClipRendered ? editor.isClipRendered(idx) : (boxStName === 'done' || boxStName === 'outdated');
    if (isRenderedClip && !layer) {
      const ctxFrames = editor.host?.context?.() ?? 39;
      const trackLocked = tracks.isBoxOnLockedTrack(state, box);
      const trackLockedMessage = trackLocked ? tracks.trackLockedMessage(state, box.track) : '';
      const headElig = canGenerativeExtend(state, idx, 'head', { contextFrames: ctxFrames });
      const tailElig = canGenerativeExtend(state, idx, 'tail', { contextFrames: ctxFrames });

      const headPopOpen = this._activePopover?.key === `extend:${box.id}`;
      const headBtn = el('button', `h3cet-chip h3cet-chip-extend${headPopOpen && this._extendPopoverDir === 'head' ? ' is-open' : ''}`, '+Head');
      headBtn.type = 'button';
      headBtn.dataset.extendHead = box.id;
      headBtn.setAttribute('aria-haspopup', 'dialog');
      headBtn.setAttribute('aria-expanded', String(headPopOpen && this._extendPopoverDir === 'head'));
      headBtn.setAttribute('aria-label', `Extend head of Clip ${idx + 1}`);
      headBtn.disabled = readOnly || trackLocked || !headElig.allowed;
      headBtn.title = formatExtendButtonTooltip('head', headElig, { readOnly, trackLocked, trackLockedMessage });
      headBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        this._openExtendPopover(idx, 'head', headBtn);
      });

      const tailBtn = el('button', `h3cet-chip h3cet-chip-extend${headPopOpen && this._extendPopoverDir === 'tail' ? ' is-open' : ''}`, '+Tail');
      tailBtn.type = 'button';
      tailBtn.dataset.extendTail = box.id;
      tailBtn.setAttribute('aria-haspopup', 'dialog');
      tailBtn.setAttribute('aria-expanded', String(headPopOpen && this._extendPopoverDir === 'tail'));
      tailBtn.setAttribute('aria-label', `Extend tail of Clip ${idx + 1}`);
      tailBtn.disabled = readOnly || trackLocked || !tailElig.allowed;
      tailBtn.title = formatExtendButtonTooltip('tail', tailElig, { readOnly, trackLocked, trackLockedMessage });
      tailBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        this._openExtendPopover(idx, 'tail', tailBtn);
      });

      row.append(headBtn, tailBtn);
    }

    // 2. Camera [side tracking v] — reflects active shot on multi-shot clips
    const activeShotCam = summary.shots[this._activeShotIdx]?.cameraLabel || summary.cameraLabel || '';
    const camBtn = el('button', 'h3cet-chip h3cet-chip-cam');
    camBtn.type = 'button';
    camBtn.dataset.camClip = box.id;
    camBtn.title = trackLocked ? trackLockMsg : `Camera: ${activeShotCam || 'Choose framing & movement'}`;
    camBtn.disabled = readOnly || trackLocked;
    camBtn.append(
      el('span', 'h3cet-chip-k', 'Camera'),
      el('span', 'h3cet-chip-v', activeShotCam || 'Any'),
      icon('chevron'),
    );
    camBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      this._openCameraPopover(idx, layerId, camBtn);
    });
    row.append(camBtn);

    // 3. Remembers [the scene v] — visual mode diagram menu (5 modes; works on main clip and alternate layers)
    if (idx > 0) {
      const memMode = video.memory || 'off';
      const phrase = MEMORY_MODE_MAP[memMode]?.phrase
        ?? MEMORY_MODE_OPTIONS.find((m) => m.key === memMode)?.phrase
        ?? 'nothing';
      const memBtn = el('button', `h3cet-chip h3cet-chip-mem mem-${memMode}`);
      memBtn.type = 'button';
      memBtn.dataset.memClip = box.id;
      memBtn.dataset.memMode = memMode;
      memBtn.setAttribute('aria-haspopup', 'menu');
      memBtn.title = trackLocked ? trackLockMsg : 'What earlier clips this clip remembers — click for visual modes';
      memBtn.disabled = readOnly || trackLocked;
      memBtn.append(
        el('span', 'h3cet-chip-k', 'Remembers'),
        el('span', 'h3cet-chip-v', phrase),
        icon('chevron'),
      );
      setAccessibleLabel(memBtn, { description: 'What earlier clips this clip remembers' });
      memBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        this._openMemoryModePopover(idx, layerId, memBtn);
      });
      row.append(memBtn);
    }

    // 4. [1 take v] (1..6)
    const takeChip = el('label', 'h3cet-chip');
    takeChip.title = 'Make several takes at once, each with its own seed';
    const batchSel = el('select');
    batchSel.dataset.batchClip = box.id;
    batchSel.setAttribute('aria-label', 'How many takes to make');
    batchSel.disabled = readOnly;
    const curTakes = editor.takeCount?.() ?? 1;
    for (let n = 1; n <= 6; n += 1) {
      const o = el('option', null, n === 1 ? '1 take' : `${n} takes`);
      o.value = String(n);
      if (n === curTakes) o.selected = true;
      batchSel.append(o);
    }
    batchSel.value = String(curTakes);
    batchSel.addEventListener('change', () => {
      if (editor.countInput) editor.countInput.value = batchSel.value;
      editor.renderPanelInfo?.();
      this._syncComposerChrome();
    });
    takeChip.append(batchSel);
    row.append(takeChip);

    // 5. Dedicated action bar below hairline divider: More (left) + Generate / Try again (right)
    const actions = el('div', 'h3cet-comp-actions');
    const moreBtn = el('button', 'h3cet-chip h3cet-more');
    moreBtn.type = 'button';
    moreBtn.dataset.action = 'toggle-more';
    moreBtn.setAttribute('aria-expanded', String(this._composerMore));
    moreBtn.title = 'Seed, how it starts, first & last picture, plugged references, and remedies';
    moreBtn.append(el('span', null, 'More'), icon('chevron'));
    moreBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      this._closeSubPopover();
      this._composerMore = !this._composerMore;
      this._renderComposer();
    });
    actions.append(moreBtn);

    // 6. Right-aligned warm off-white Generate clip N / Try again pill (border-radius: 17px)
    const st = editor.videoStatusOf?.(box, video.id) ?? editor.statusOf?.(box);
    const goLabel = this._generateButtonText(idx, layer, summary, st, curTakes);
    const goBtn = el('button', 'h3cet-p-go', goLabel);
    goBtn.type = 'button';
    goBtn.dataset.goClip = box.id;
    goBtn.title = st?.status === 'done'
      ? 'Make another take with a new seed. The take in use is kept.'
      : `Generate Clip ${idx + 1}`;
    goBtn.disabled = readOnly || Boolean(editor.queuing) || editor.host?.hasVideo?.() === false;
    goBtn.addEventListener('click', async (event) => {
      event.stopPropagation();
      if (readOnly || editor.queuing || editor.promptDraftsReady?.() === false || goBtn.disabled) return;
      goBtn.disabled = true;
      this._syncEditorTarget(idx, layerId);
      const rebuild = !!(event.ctrlKey || event.metaKey);
      const liveSt = editor.videoStatusOf?.(box, video.id) ?? editor.statusOf?.(box);
      const seedMode = video.seed_mode ?? box.seed_mode ?? 'fixed';
      const rollForRetry = liveSt?.status === 'done' && !rebuild && seedMode !== 'randomize';
      if (rollForRetry && editor.guardTrackLock?.(box) === false) {
        goBtn.disabled = false;
        return;
      }
      const prevSeed = video.seed;
      if (rollForRetry) {
        editor.host?.undoStep?.();
        video.seed = model.newSeed();
        editor.commit();
        editor.host?.undoStep?.();
      }
      try {
        const outcome = await editor.queueBox?.(editor.takeCount?.() ?? 1, { rebuild });
        if (rollForRetry && outcome && outcome.queued === 0) {
          video.seed = prevSeed;
          editor.commit();
        }
        if (outcome && editor.countInput) {
          if (outcome.queued === outcome.requested) editor.countInput.value = '1';
          else if (outcome.queued > 0 && outcome.retryable) editor.countInput.value = String(outcome.remaining);
          this.syncLiveFromEditor();
        }
      } finally {
        this._syncComposerChrome();
        this.syncQueuingState();
      }
    });
    actions.append(goBtn);
    wrap.append(row, actions);
    return wrap;
  }

  _buildPinnedMoments(state, box, idx, readOnly, video = box) {
    const editor = this.editor;
    const wrap = el('div', 'h3cet-moments');
    wrap.dataset.pinnedMoments = box.id;
    const pins = Array.isArray(video.memories) ? video.memories : [];
    wrap.append(el('span', 'h3cet-field-lbl', `Pinned moments (${pins.length} of 3)`));

    if (!pins.length) {
      wrap.append(el('p', 'h3cet-help', 'Pick an earlier clip and time, say what to keep, and press Remember.'));
    } else {
      const list = el('ul', 'h3cet-plugs');
      pins.forEach((pin, pi) => {
        const srcIdx = state.boxes.findIndex((b) => b.id === pin.box);
        const li = el('li');
        li.append(el('span', 'h3cet-plug-role', `Clip ${srcIdx + 1} · ${model.seconds(pin.frame)} s`));
        const lbl = el('input', 'h3cet-pop-input');
        lbl.type = 'text';
        lbl.value = pin.label ?? '';
        lbl.disabled = readOnly;
        lbl.setAttribute('aria-label', `Pinned moment ${pi + 1} label`);
        lbl.addEventListener('change', () => {
          if (readOnly || editor.promptDraftsReady?.() === false || editor.guardTrackLock?.(box) === false) return;
          editor.host?.undoStep?.();
          pin.label = lbl.value.trim();
          editor.commit();
          editor.host?.undoStep?.();
        });
        const rm = el('button', 'h3cet-btn', 'Remove');
        rm.type = 'button';
        rm.disabled = readOnly;
        rm.addEventListener('click', () => {
          if (readOnly || editor.promptDraftsReady?.() === false || editor.guardTrackLock?.(box) === false) return;
          editor.host?.undoStep?.();
          video.memories.splice(pi, 1);
          editor.commit();
          editor.host?.undoStep?.();
        });
        li.append(lbl, rm);
        list.append(li);
      });
      wrap.append(list);
    }

    if (pins.length < 3 && idx > 0) {
      const addRow = el('div', 'h3cet-pop-row');
      const srcSel = el('select', 'h3cet-pop-select');
      srcSel.style.width = '84px';
      srcSel.style.flexShrink = '0';
      srcSel.setAttribute('aria-label', 'Earlier clip');
      srcSel.disabled = readOnly;
      for (let k = 0; k < idx; k += 1) {
        const o = el('option', null, `Clip ${k + 1}`);
        o.value = state.boxes[k].id;
        srcSel.append(o);
      }
      srcSel.value = state.boxes[0].id;
      const secIn = el('input', 'h3cet-pop-input');
      secIn.type = 'number';
      secIn.step = '0.1';
      secIn.min = '0';
      secIn.style.width = '64px';
      secIn.style.flexShrink = '0';
      secIn.title = 'Time inside source clip (seconds)';
      secIn.setAttribute('aria-label', 'Pinned moment seconds');
      secIn.dataset.pinSec = box.id;
      secIn.disabled = readOnly;
      const syncDefaultSec = () => {
        const sp = this._spans?.boxSpans?.[srcSel.value];
        const ph = this._playheadFrame;
        if (sp && ph != null && ph >= sp.baseStartFrame && ph <= sp.baseEndFrame) {
          secIn.value = ((ph - sp.baseStartFrame) / model.FPS).toFixed(1);
        } else {
          secIn.value = '0.0';
        }
        markCommittedNumberInput(secIn);
      };
      syncDefaultSec();
      secIn.addEventListener('change', () => markCommittedNumberInput(secIn));
      srcSel.addEventListener('change', syncDefaultSec);

      const lblIn = el('input', 'h3cet-pop-input');
      lblIn.type = 'text';
      lblIn.dataset.pinLabel = box.id;
      lblIn.placeholder = 'What to keep from it…';
      lblIn.disabled = readOnly;

      const addBtn = el('button', 'h3cet-btn', 'Remember');
      addBtn.type = 'button';
      addBtn.dataset.action = 'add-moment';
      addBtn.disabled = readOnly;
      const commitPin = () => {
        if (readOnly || !lblIn.value.trim() || editor.promptDraftsReady?.() === false || editor.guardTrackLock?.(box) === false) return;
        const srcBox = state.boxes.find((b) => b.id === srcSel.value);
        const maxF = Math.max(0, (srcBox?.frames ?? 1) - 1);
        const rawSec = Number(secIn.value);
        const pinFrame = Number.isFinite(rawSec) && rawSec >= 0 ? Math.min(maxF, Math.round(rawSec * model.FPS)) : 0;
        editor.host?.undoStep?.();
        video.memories ??= [];
        video.memories.push({ box: srcSel.value, frame: pinFrame, label: lblIn.value.trim() });
        editor.commit();
        editor.host?.undoStep?.();
      };
      addBtn.addEventListener('click', commitPin);
      lblIn.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); commitPin(); } });
      addRow.append(srcSel, secIn, lblIn, addBtn);
      wrap.append(addRow);
    }
    return wrap;
  }

  // Inline progressive More drawer (below hairline divider — full inspector parity + all Round 2 guards!)
  _buildMoreDrawer(state, box, idx, layer, layerId, video, summary, clipRefs, connected, renderIndex, readOnly) {
    const editor = this.editor;
    const more = el('div', 'h3cet-more-box');
    more.dataset.moreDrawer = box.id;

    // 0. Color label swatches (single-clip parity with Compact Clip Inspector)
    const colorField = el('div', 'h3cet-field');
    colorField.dataset.moreColor = box.id;
    const trackLocked = tracks.isBoxOnLockedTrack(state, box);
    const trackLockMsg = trackLocked ? tracks.trackLockedMessage(state, box.track) : '';
    const colorControls = this._buildColorSwatchBlock([idx], {
      locked: Boolean(readOnly),
      lockTitle: trackLockMsg,
      onApplied: ({ changed = true, color = '', action = '', composerRendered = false } = {}) => {
        if (changed && !composerRendered) this._renderComposer();
        const scope = this._composerEl?.querySelector?.(`[data-more-color="${box.id}"]`);
        if (!scope) return;
        const swatches = [...(scope.querySelectorAll?.('.h3cet-color-swatch') ?? [])];
        const target = action === 'swatch' && color
          ? swatches.find((btn) => btn.dataset?.clipColor === color && !btn.disabled)
          : swatches.find((btn) => !btn.disabled);
        target?.focus?.();
      },
    });
    colorField.append(colorControls.block);
    more.append(colorField);

    // 1. 2-column Seed & How it starts
    const topPair = el('div', 'h3cet-pair');

    // Left: Seed (input + roll + mode)
    const seedField = el('div', 'h3cet-field');
    seedField.append(el('span', 'h3cet-field-lbl', 'Seed'));
    const seedRow = el('div', 'h3cet-pop-row');
    const seedIn = el('input', 'h3cet-pop-input');
    seedIn.type = 'text';
    seedIn.inputMode = 'numeric';
    seedIn.dataset.moreSeed = box.id;
    seedIn.setAttribute('aria-label', 'Seed');
    seedIn.value = video.seed == null ? '' : String(video.seed);
    seedIn.placeholder = 'Chosen for you';
    seedIn.disabled = readOnly;
    seedIn.addEventListener('change', () => {
      if (readOnly || editor.promptDraftsReady?.() === false || editor.guardTrackLock?.(box) === false) return;
      const raw = seedIn.value.trim();
      const parsed = model.parseState(`{"boxes":[{"seed":${JSON.stringify(raw)}}]}`).boxes[0].seed;
      if (raw && parsed === undefined) {
        seedIn.value = video.seed == null ? '' : String(video.seed);
        return;
      }
      editor.host?.undoStep?.();
      video.seed = parsed;
      editor.commit();
      editor.host?.undoStep?.();
    });
    const rollBtn = el('button', 'h3cet-btn is-icon');
    rollBtn.type = 'button';
    rollBtn.dataset.moreRollSeed = box.id;
    rollBtn.title = 'Roll a new random seed';
    rollBtn.setAttribute('aria-label', 'Roll random seed');
    rollBtn.disabled = readOnly;
    rollBtn.append(icon('shuffle'));
    rollBtn.addEventListener('click', () => {
      if (readOnly || editor.promptDraftsReady?.() === false || editor.guardTrackLock?.(box) === false) return;
      editor.host?.undoStep?.();
      video.seed = model.newSeed();
      seedIn.value = String(video.seed);
      editor.commit();
      editor.host?.undoStep?.();
    });
    seedRow.append(seedIn, rollBtn);
    const seedModeSel = el('select', 'h3cet-pop-select');
    seedModeSel.setAttribute('aria-label', 'Seed mode');
    seedModeSel.disabled = readOnly || Boolean(layer);
    for (const [v, l] of [['fixed', 'Fixed seed'], ['randomize', 'Randomize each render']]) {
      const o = el('option', null, l);
      o.value = v;
      seedModeSel.append(o);
    }
    seedModeSel.value = box.seed_mode ?? 'fixed';
    seedModeSel.addEventListener('change', () => {
      if (readOnly || editor.guardTrackLock?.(box) === false) return;
      editor.host?.undoStep?.();
      if (seedModeSel.value === 'randomize') box.seed_mode = 'randomize';
      else delete box.seed_mode;
      editor.commit();
      editor.host?.undoStep?.();
    });
    seedField.append(seedRow, seedModeSel);
    topPair.append(seedField);

    // Right: How it starts (Join + join help + Join note + Bridge Edit/Add/Remove)
    let lastSel = null;
    const syncLastDisabled = () => {
      if (!lastSel) return;
      const disabledNow = !layer && model.isLastFrameDisabled(state, idx);
      lastSel.disabled = readOnly || disabledNow;
      lastSel.title = disabledNow ? 'Disabled while the next clip continues or Loop to start is active' : 'Closing frame guide';
    };

    const joinField = el('div', 'h3cet-field');
    joinField.append(el('span', 'h3cet-field-lbl', 'How it starts'));
    const prevIdx = tracks.enabled(state) ? tracks.previousIndex(state, idx, false) : (idx > 0 ? idx - 1 : null);
    if (layer) {
      joinField.append(el('p', 'h3cet-help', 'Shares timing with the main video of this clip.'));
    } else if (prevIdx === null) {
      joinField.append(el('p', 'h3cet-help', 'The film starts with this clip.'));
    } else {
      const curJoin = model.joinKind(box);
      const joinSel = el('select', 'h3cet-pop-select');
      joinSel.dataset.moreJoin = box.id;
      joinSel.setAttribute('aria-label', 'How it starts');
      joinSel.disabled = readOnly;
      for (const kind of model.JOINS) {
        const o = el('option', null, JOIN_META[kind].label);
        o.value = kind;
        if (kind === curJoin) o.selected = true;
        joinSel.append(o);
      }
      joinSel.value = curJoin;
      const joinHelp = el('p', 'h3cet-help', JOIN_META[curJoin]?.desc ?? '');
      joinSel.addEventListener('change', () => {
        if (readOnly || editor.guardTrackLock?.(box) === false) return;
        editor.host?.undoStep?.();
        model.setJoin(state, idx, joinSel.value, box.join?.note ?? '', editor.host.context());
        syncLastDisabled();
        editor.commit();
        editor.host?.undoStep?.();
      });
      const noteIn = el('input', 'h3cet-pop-input');
      noteIn.type = 'text';
      noteIn.dataset.moreJoinNote = box.id;
      noteIn.setAttribute('aria-label', 'Join note');
      noteIn.value = box.join?.note ?? '';
      noteIn.placeholder = 'Optional join note…';
      noteIn.disabled = readOnly;
      noteIn.addEventListener('change', () => {
        if (readOnly || editor.guardTrackLock?.(box) === false) return;
        editor.host?.undoStep?.();
        model.setJoin(state, idx, model.joinKind(box), noteIn.value, editor.host.context());
        editor.commit();
        editor.host?.undoStep?.();
      });
      joinField.append(joinSel, joinHelp, noteIn);

      if (box.cut) {
        const br = model.bridgeOf(state, idx);
        const brRow = el('div', 'h3cet-pop-row');
        if (br) {
          const editBr = el('button', 'h3cet-btn', 'Edit bridge');
          editBr.type = 'button';
          editBr.addEventListener('click', () => this.openBridgeComposer(box.id, idx, this._composerAnchor));
          const rmBr = el('button', 'h3cet-btn is-danger', 'Remove bridge');
          rmBr.type = 'button';
          rmBr.disabled = readOnly;
          rmBr.addEventListener('click', () => {
            if (readOnly || editor.guardTrackLock?.(box) === false) return;
            editor.host?.undoStep?.();
            model.removeBridge(state, idx);
            editor.commit();
            editor.host?.undoStep?.();
          });
          brRow.append(editBr, rmBr);
        } else {
          const { mode: bestMode, reason } = this._bridgeModeFor(idx);
          const addBr = el('button', 'h3cet-btn', '+ Add bridge');
          addBr.type = 'button';
          addBr.disabled = readOnly || !bestMode;
          addBr.title = reason || 'Insert a bridge across this cut';
          addBr.addEventListener('click', () => {
            if (readOnly || !bestMode || editor.guardTrackLock?.(box) === false) return;
            editor.host?.undoStep?.();
            model.insertBridge(state, idx, bestMode);
            editor.commit();
            editor.host?.undoStep?.();
          });
          brRow.append(addBr);
        }
        joinField.append(brRow);
      }
    }
    topPair.append(joinField);
    more.append(topPair);

    // 2. Exact length & Frames / Reset trim
    const isImported = model.isImported(state, idx);
    const renderedTotal = model.renderedFrames(state, idx);
    const visFrames = model.visibleFrames(state, idx);
    const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const tOut = Number.isInteger(box.trim_out) ? Math.min(renderedTotal, box.trim_out) : renderedTotal;
    const isTrimmed = tIn > 0 || tOut < renderedTotal;
    const isRetimed = model.isClipRetimed(box);

    const timingRow = el('div', 'h3cet-pop-row');
    timingRow.style.flexWrap = 'wrap';
    timingRow.append(el('span', 'h3cet-field-lbl', (isTrimmed || isRetimed)
      ? `Rendered frames (${model.seconds(box.frames)} s)`
      : `Frames (${model.seconds(box.frames)} s)`));
    const frIn = el('input', 'h3cet-pop-input');
    frIn.type = 'number';
    frIn.style.width = '78px';
    frIn.dataset.setFrames = box.id;
    frIn.setAttribute('aria-label', (isTrimmed || isRetimed) ? 'Rendered frames' : 'Frames');
    frIn.placeholder = 'Frames (24 fps)';
    frIn.value = String(box.frames);
    markCommittedNumberInput(frIn);
    frIn.disabled = readOnly || isImported;
    frIn.addEventListener('change', () => {
      if (readOnly || isImported || editor.promptDraftsReady?.() === false || editor.guardTrackLock?.(box) === false) return;
      const val = Math.round(Number(frIn.value));
      if (!Number.isFinite(val) || val < 1) {
        frIn.value = String(box.frames);
        markCommittedNumberInput(frIn);
        return;
      }
      editor.host?.undoStep?.();
      model.setFrames(state, idx, val, editor.host.context());
      editor.commit();
      editor.host?.undoStep?.();
      frIn.value = String(box.frames);
      markCommittedNumberInput(frIn);
    });
    const exactLbl = el('label', 'h3cet-pop-check');
    const exactIn = el('input');
    exactIn.type = 'checkbox';
    exactIn.dataset.moreExact = box.id;
    exactIn.checked = Boolean(box.exact);
    exactIn.disabled = readOnly || isImported;
    exactIn.addEventListener('change', () => {
      if (readOnly || isImported || editor.promptDraftsReady?.() === false || editor.guardTrackLock?.(box) === false) return;
      editor.host?.undoStep?.();
      model.setExact(state, idx, exactIn.checked, editor.host.context());
      editor.commit();
      editor.host?.undoStep?.();
    });
    exactLbl.append(exactIn, el('span', null, 'Exact'));
    timingRow.append(frIn, exactLbl);
    if (isTrimmed) {
      const trimNote = el('span', 'h3cet-help', `Trimmed: ${model.seconds(visFrames)} s (f${tIn}–f${tOut})`);
      trimNote.style.marginLeft = 'auto';
      const resetTrim = el('button', 'h3cet-btn', 'Reset trim');
      resetTrim.type = 'button';
      resetTrim.dataset.resetTrim = box.id;
      resetTrim.disabled = readOnly;
      resetTrim.addEventListener('click', () => {
        if (readOnly || editor.promptDraftsReady?.() === false || editor.guardTrackLock?.(box) === false) return;
        editor.host?.undoStep?.();
        model.trimClip(state, idx, { trim_in: null, trim_out: null });
        editor.commit();
        editor.host?.undoStep?.();
      });
      timingRow.append(trimNote, resetTrim);
    }
    more.append(timingRow);

    // 3. Starts on picture / Ends on picture + "Generate one in Classic" + guarded Keep RefMods on FLF
    if (!layer) {
      const imgSlots = [
        ...new Set([
          ...(connected?.images ?? []).filter((r) => r && !r.refmod).map((r) => r.name).filter(Boolean),
          ...(state.pictures ?? []).map((p) => p?.slot).filter(Boolean),
        ]),
      ];
      const framesPair = el('div', 'h3cet-pair');
      const makeFrameField = (which, disabledExtra, noteText) => {
        const f = el('div', 'h3cet-field');
        f.append(el('span', 'h3cet-field-lbl', which === 'first' ? 'Starts on picture' : 'Ends on picture'));
        const sel = el('select', 'h3cet-pop-select');
        sel.dataset[which === 'first' ? 'moreFirst' : 'moreLast'] = box.id;
        sel.setAttribute('aria-label', which === 'first' ? 'Starts on picture' : 'Ends on picture');
        sel.disabled = readOnly || disabledExtra;
        const none = el('option', null, 'None');
        none.value = '';
        sel.append(none);
        for (const s of imgSlots) {
          const o = el('option', null, `@${s}`);
          o.value = s;
          sel.append(o);
        }
        const curSlot = video[which] || '';
        if (curSlot && !imgSlots.includes(curSlot)) {
          const o = el('option', null, `@${curSlot} (disconnected)`);
          o.value = curSlot;
          sel.append(o);
        }
        sel.value = curSlot;
        sel.addEventListener('change', () => {
          if (readOnly || sel.disabled || editor.promptDraftsReady?.() === false || editor.guardTrackLock?.(box) === false) return;
          editor.host?.undoStep?.();
          video[which] = sel.value;
          editor.commit();
          editor.host?.undoStep?.();
        });
        f.append(sel);
        if (noteText) {
          f.append(el('p', 'h3cet-help', noteText));
        } else if (!sel.disabled) {
          const genStill = el('button', 'h3cet-link', 'Generate one in Classic');
          genStill.type = 'button';
          genStill.dataset.action = `gen-still-${which}`;
          genStill.style.alignSelf = 'flex-start';
          genStill.title = 'Opens Classic on this clip’s picture generator';
          genStill.addEventListener('click', (e) => {
            e.stopPropagation();
            this.closeComposer();
            this._minimizeTo({ tab: 'still', page: 'box', stillBoxId: box.id, stillKind: which });
          });
          f.append(genStill);
        }
        if (which === 'last') lastSel = sel;
        return f;
      };

      const firstHidden = !model.isFresh(state, idx, renderIndex.trackIndex);
      const lastDis = model.isLastFrameDisabled(state, idx);
      if (firstHidden) framesPair.classList.add('is-single');
      else framesPair.append(makeFrameField('first', false, ''));
      framesPair.append(
        makeFrameField('last', lastDis, lastDis ? 'The next clip carries on from this one, so its ending is not fixed.' : ''),
      );
      more.append(framesPair);

      // Guarded Keep RefMods on FLF
      const ctx = editor.host?.context?.() ?? 39;
      const toConnectedSets = (conn) => (typeof editor.connectedSets === 'function'
        ? editor.connectedSets(conn)
        : {
            images: new Set((conn?.images ?? []).filter((r) => !r?.problem).map((r) => r.name)),
            audios: new Set((conn?.audios ?? []).filter((r) => !r?.problem).map((r) => r.name)),
            videos: new Set((conn?.videos ?? []).filter((r) => !r?.problem).map((r) => r.name)),
            video_audios: new Set((conn?.video_audios ?? []).filter((r) => !r?.problem).map((r) => r.name)),
          });
      const connectedSets = toConnectedSets(connected);
      const info = model.describeBox(state, idx, connectedSets, ctx, renderIndex);
      const conversion = model.flfConversion(state, idx, connectedSets, ctx, renderIndex);
      const on = Boolean(box.flf_refmods);
      const blocked = !conversion.ok;
      const ref2va = info.mode === 'REF2VA';
      const flfWrap = el('div', 'h3cet-field');
      const flfLbl = el('label', 'h3cet-pop-check');
      const flfIn = el('input');
      flfIn.type = 'checkbox';
      flfIn.dataset.moreFlfRefmods = box.id;
      flfIn.checked = on;
      flfIn.disabled = readOnly || (!on && blocked);
      flfLbl.title = blocked
        ? conversion.reason
        : on
          ? FLF_REFMODS_COPY.turnOffTooltip
          : FLF_REFMODS_COPY.turnOnFromRefTooltip;
      flfIn.addEventListener('change', () => {
        if (readOnly || editor.promptDraftsReady?.() === false || editor.guardTrackLock?.(box) === false) return;
        const next = Boolean(flfIn.checked);
        const liveConn = typeof editor.host?.connected === 'function' ? editor.host.connected() : connected;
        const liveSets = toConnectedSets(liveConn);
        const liveConversion = model.flfConversion(state, idx, liveSets, ctx, model.buildAudioIndex(state));
        if (next && !liveConversion.ok) {
          flfIn.checked = Boolean(box.flf_refmods);
          return;
        }
        if (typeof editor.setFlfRefmods === 'function') {
          if (editor.selected !== idx) editor.select(idx);
          editor.setFlfRefmods(next);
        } else {
          editor.host?.undoStep?.();
          if (next) {
            box.flf_refmods = true;
            adoptEndpointGuides(state, idx, ctx);
          } else {
            delete box.flf_refmods;
          }
          editor.commit();
          editor.host?.undoStep?.();
        }
      });
      const flfState = on
        ? (info.mode === 'FLF2VA' ? FLF_REFMODS_COPY.activeState : ref2va ? FLF_REFMODS_COPY.stillReferenceGuidedState : FLF_REFMODS_COPY.waitingForFirstState)
        : blocked
          ? (ref2va ? FLF_REFMODS_COPY.unavailableState : FLF_REFMODS_COPY.needsFirstState)
          : '';
      const flfText = flfState ? `${FLF_REFMODS_COPY.label} (${flfState})` : FLF_REFMODS_COPY.label;
      flfLbl.append(flfIn, el('span', null, flfText));
      flfWrap.append(flfLbl);
      if (blocked && (on || ref2va || conversion.reason)) {
        const note = el('p', `h3cet-help${on || ref2va ? ' is-bad' : ''}`, conversion.reason);
        note.dataset.flfReason = box.id;
        flfWrap.append(note);
      }
      more.append(flfWrap);
    }

    // 4. What it remembers + "Use the end of the clip before instead" link when sceneHasPriorContinuation
    if (idx > 0) {
      const memMode = video.memory || 'off';
      const memField = el('div', 'h3cet-field');
      memField.append(el('span', 'h3cet-field-lbl', 'What it remembers'));
      const distinctClipCount = new Set(
        model.memorySources(state, idx, renderIndex).map((s) => s?.box).filter(Boolean),
      ).size;
      const memText = memMode === 'scene'
        ? (layer
          ? 'Remembers the clips before it in this scene, so people and places stay the same.'
          : distinctClipCount
            ? `Looks back at ${distinctClipCount} earlier ${distinctClipCount === 1 ? 'clip' : 'clips'} in this scene, so people and places stay the same.`
            : 'Remembers the clips before it in this scene. There are none yet.')
        : (MEMORY_HELP[memMode] ?? MEMORY_HELP.off);
      memField.append(el('p', 'h3cet-help', memText));
      if (!readOnly && memMode === 'scene' && model.sceneHasPriorContinuation(state, idx, renderIndex.trackIndex)) {
        const tailLink = el('button', 'h3cet-link', 'Use the end of the clip before instead');
        tailLink.type = 'button';
        tailLink.dataset.action = 'memory-tail';
        tailLink.style.alignSelf = 'flex-start';
        tailLink.addEventListener('click', () => {
          if (readOnly || editor.promptDraftsReady?.() === false || editor.guardTrackLock?.(box) === false) return;
          editor.host?.undoStep?.();
          video.memory = 'scene_tail';
          editor.commit();
          editor.host?.undoStep?.();
        });
        memField.append(tailLink);
      }
      more.append(memField);
    }

    // 5. Plugged in list with role labels (In this clip / Where it happens / Reference / Sound + Mute/Unplug)
    const plugField = el('div', 'h3cet-field');
    plugField.append(el('span', 'h3cet-field-lbl', 'Plugged in'));
    if (!clipRefs.length) {
      plugField.append(el('p', 'h3cet-help', 'Nothing is plugged into this clip. A character or a picture keeps a face, an outfit or a place the same.'));
    } else {
      const ul = el('ul', 'h3cet-plugs');
      ul.dataset.pluggedList = box.id;
      for (const ref of clipRefs) {
        const li = el('li');
        li.append(
          el('span', 'h3cet-plug-name', `${ref.name}${ref.slot && ref.entityId == null ? '' : (ref.slot ? ` (@${ref.slot})` : '')}`),
          el('span', 'h3cet-plug-role', refRoleLabel(video, ref)),
        );
        if (ref.slots.length) {
          const mBtn = el('button', 'h3cet-btn', ref.disabled ? 'Unmute' : 'Mute');
          mBtn.type = 'button';
          mBtn.disabled = readOnly;
          mBtn.addEventListener('click', () => {
            if (readOnly || editor.guardTrackLock?.(box) === false) return;
            editor.setReferencesEnabled?.(ref.slots, ref.disabled);
          });
          li.append(mBtn);
        }
        const uBtn = el('button', 'h3cet-btn', 'Unplug');
        uBtn.type = 'button';
        uBtn.disabled = readOnly;
        uBtn.addEventListener('click', () => {
          if (readOnly || editor.promptDraftsReady?.() === false || editor.guardTrackLock?.(box) === false) return;
          this._unplugRefFromClip(idx, layerId, ref);
        });
        li.append(uBtn);
        ul.append(li);
      }
      plugField.append(ul);
    }
    more.append(plugField);

    // 6. Videos in this clip + switch timing/fade (when layered)
    if (box.layers?.length) {
      const layerField = el('div', 'h3cet-field');
      layerField.append(el('span', 'h3cet-field-lbl', 'Videos in this clip'));
      const layerRow = el('div', 'h3cet-pop-row');
      layerRow.style.flexWrap = 'wrap';
      for (const v of videosOf(state, idx)) {
        const isPicked = (layerId ?? box.id) === v.id;
        const btn = el('button', `h3cet-btn${isPicked ? ' is-primary' : ''}`, v.label);
        btn.type = 'button';
        btn.addEventListener('click', () => {
          editor.pick(v.id);
          this._composerTarget = { kind: 'clip', boxId: box.id, layerId: v.main ? null : v.id };
          this._renderComposer();
        });
        layerRow.append(btn);
      }
      layerField.append(layerRow);

      if (box.switch?.cuts?.length) {
        const swPair = el('div', 'h3cet-pair');
        const swTime = el('div', 'h3cet-pop-field');
        swTime.append(el('span', 'h3cet-pop-lbl', 'Switch at (frame)'));
        const swIn = el('input', 'h3cet-pop-input');
        swIn.type = 'number';
        swIn.dataset.moreSwitchAt = box.id;
        swIn.value = String(box.switch.cuts[0].at);
        markCommittedNumberInput(swIn);
        swIn.disabled = readOnly;
        swIn.addEventListener('change', () => {
          if (readOnly || editor.guardTrackLock?.(box) === false) return;
          editor.host?.undoStep?.();
          setSwap(state, idx, 0, Math.round(Number(swIn.value) || 0));
          editor.commit();
          editor.host?.undoStep?.();
          swIn.value = String(box.switch.cuts[0].at);
          markCommittedNumberInput(swIn);
        });
        swTime.append(swIn);

        const swFade = el('div', 'h3cet-pop-field');
        swFade.append(el('span', 'h3cet-pop-lbl', 'Switch fade'));
        const fSel = el('select', 'h3cet-pop-select');
        fSel.dataset.moreSwitchFade = box.id;
        fSel.disabled = readOnly;
        for (const [val, lbl] of [[0, 'Hard cut (0f)'], [6, 'Quick fade (6f)'], [12, 'Soft fade (12f)']]) {
          const o = el('option', null, lbl);
          o.value = String(val);
          fSel.append(o);
        }
        fSel.value = String(box.switch.fade ?? 6);
        fSel.addEventListener('change', () => {
          if (readOnly || editor.guardTrackLock?.(box) === false) return;
          editor.host?.undoStep?.();
          setFade(state, idx, Number(fSel.value));
          editor.commit();
          editor.host?.undoStep?.();
        });
        swFade.append(fSel);
        swPair.append(swTime, swFade);
        layerField.append(swPair);
      }
      more.append(layerField);
    }

    // 7. Collapsible "Something's not right" <details> with 2 plain-English 1-click remedies
    if (!layer) {
      const fix = el('details', 'h3cet-fix');
      fix.open = this._composerFixOpen;
      fix.addEventListener('toggle', () => { this._composerFixOpen = fix.open; });
      fix.append(el('summary', null, 'Something’s not right'));
      const fixBody = el('div', 'h3cet-fix-body');

      const fixMem = el('button', 'h3cet-fix-btn');
      fixMem.type = 'button';
      fixMem.dataset.fix = 'memory';
      const memAlreadyOn = (box.memory || 'off') !== 'off';
      fixMem.disabled = readOnly || idx === 0 || memAlreadyOn;
      fixMem.append(
        el('strong', null, 'A person, their clothes or the room changed'),
        el('span', null, 'Makes this clip remember the clips before it in the same scene. Generate it again after.'),
      );
      fixMem.addEventListener('click', () => {
        if (readOnly || idx === 0 || editor.promptDraftsReady?.() === false || editor.guardTrackLock?.(box) === false) return;
        editor.host?.undoStep?.();
        box.memory = 'scene';
        editor.commit();
        editor.host?.undoStep?.();
      });

      const fixAgain = el('button', 'h3cet-fix-btn');
      fixAgain.type = 'button';
      fixAgain.dataset.fix = 'again';
      fixAgain.disabled = readOnly || Boolean(editor.queuing) || editor.host?.hasVideo?.() === false || summary.isBlank;
      fixAgain.append(
        el('strong', null, 'It doesn’t do what I wrote'),
        el('span', null, 'Makes another take with a new seed. The take you have is kept.'),
      );
      fixAgain.addEventListener('click', async () => {
        if (readOnly || editor.promptDraftsReady?.() === false || fixAgain.disabled || editor.guardTrackLock?.(box) === false) return;
        this._syncEditorTarget(idx, layerId);
        const prevSeed = video.seed;
        editor.host?.undoStep?.();
        video.seed = model.newSeed();
        editor.commit();
        editor.host?.undoStep?.();
        const outcome = await editor.queueBox?.(1, { rebuild: false });
        if (outcome && outcome.queued === 0) {
          video.seed = prevSeed;
          editor.commit();
        }
      });

      fixBody.append(fixMem, fixAgain);
      fix.append(fixBody);
      more.append(fix);
    }

    return more;
  }

  _bridgeGenerateBlocked(idx) {
    const editor = this.editor;
    const state = editor?.state;
    const box = state?.boxes?.[idx];
    if (!box) return 'Clip not found.';
    const br = model.bridgeOf(state, idx);
    if (!br) return 'No bridge on this cut.';
    if ((editor.readOnly?.length ?? 0) > 0) return 'Timeline is read-only.';
    if (editor.host?.hasVideo?.() === false) return 'No video generator connected.';
    if (editor.queuing) return 'Already queueing a render.';
    if (editor.host?.batchActive?.()) return 'A batch is already running.';
    if (br.bypass === true) return 'Bridge is bypassed; un-bypass to generate.';
    if (editor.stale || !editor.status?.ok) return editor.status?.error || 'Wait for Timeline status.';
    const prob = model.bridgeProblem(state, idx);
    if (prob) return prob;
    const beforeIdx = tracks.enabled(state) ? tracks.previousIndex(state, idx) : idx > 0 ? idx - 1 : null;
    if (beforeIdx === null) return 'A bridge needs a clip before this cut.';
    const waiting = [beforeIdx, idx]
      .filter((i) => !['done', 'outdated'].includes(editor.statusOf?.(state.boxes[i])?.status))
      .map((i) => i + 1);
    if (waiting.length) return `Render clip ${waiting.join(' and ')} first.`;
    return '';
  }

  _buildBridgeComposer(panel, state, readOnly) {
    const editor = this.editor;
    const before = this._composerTarget.before;
    const br = (state.bridges ?? []).find((b) => b.before === before);
    const idx = state.boxes.findIndex((b) => b.id === before);
    if (!br || idx < 0) { this.closeComposer(); return; }
    const brStatus = editor.bridgeStatusOf?.(before) ?? null;
    const prob = model.bridgeProblem(state, idx) ?? '';
    const line = bridgeLine(brStatus, prob, br);
    const badges = bridgeBadges(state, idx, brStatus, br);
    const region = editor.joinPreviewRegion?.(idx) ?? null;

    delete panel.dataset.composerClip;
    panel.dataset.composerBridge = before;
    panel.setAttribute('aria-label', `Bridge before Clip ${idx + 1} composer`);

    const head = el('div', 'h3cet-comp-head');
    this._bindComposerDrag(head);
    const grip = el('span', 'h3cet-comp-grip');
    grip.setAttribute('aria-hidden', 'true');
    const modeLabel = describeBridgeMode(model.bridgeMode(br));
    const spanLabel = model.isZeroTimeBridge(br)
      ? `${br.left ?? 14}f+${br.right ?? 15}f`
      : `${model.seconds(br.frames ?? 37)} s`;
    head.append(grip, el('span', 'h3cet-comp-title', `Bridge before Clip ${idx + 1} · ${modeLabel} (${spanLabel})`));
    const right = el('div', 'h3cet-comp-head-right');
    const classicBtn = el('button', 'h3cet-comp-tool');
    classicBtn.type = 'button';
    classicBtn.title = 'Open in Classic';
    classicBtn.setAttribute('aria-label', 'Open in Classic');
    classicBtn.append(icon('minimize'));
    classicBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      this.closeComposer();
      this._minimizeTo({ tab: 'box', page: 'box' });
      editor.openBridgeFor?.(idx);
    });
    const closeBtn = el('button', 'h3cet-comp-tool');
    closeBtn.type = 'button';
    closeBtn.setAttribute('aria-label', 'Close composer');
    closeBtn.append(icon('close'));
    closeBtn.addEventListener('click', (e) => { e.stopPropagation(); this.closeComposer(); });
    right.append(classicBtn, closeBtn);
    head.append(right);

    const body = el('div', 'h3cet-comp-body');

    // Live denoising preview panel inside Bridge Composer while rendering this bridge!
    const compLive = el('div', 'h3cet-comp-live');
    compLive.dataset.compLive = before;
    compLive.hidden = true;
    const compLiveMedia = el('div', 'h3cet-comp-live-media');
    compLiveMedia.dataset.compLiveMedia = '1';
    const compLiveRow = el('div', 'h3cet-pop-row');
    const compLiveMsg = el('span', 'h3cet-help');
    compLiveMsg.dataset.compLiveMsg = '1';
    compLiveMsg.style.marginRight = 'auto';
    const compLiveStop = el('button', 'h3cet-btn is-danger', 'Stop');
    compLiveStop.type = 'button';
    compLiveStop.dataset.action = 'stop-render';
    compLiveStop.addEventListener('click', (e) => { e.stopPropagation(); this._triggerStopRender(); });
    compLiveRow.append(compLiveMsg, compLiveStop);
    compLive.append(compLiveMedia, compLiveRow);
    body.append(compLive);

    // Status & badges readout
    if (line?.text || badges?.length) {
      const statusRow = el('div', 'h3cet-pop-row');
      statusRow.style.flexWrap = 'wrap';
      for (const b of badges ?? []) {
        const pill = el('span', `h3cet-p-pill${b.tone === 'warn' || b.tone === 'problem' ? ' dlg' : ''}`, b.label);
        statusRow.append(pill);
      }
      if (line?.text) {
        const statusEl = el('span', `h3cet-help${line.problem ? ' is-bad' : ''}`, line.text);
        statusEl.dataset.bridgeStatus = before;
        statusRow.append(statusEl);
      }
      body.append(statusRow);
    }

    // Inline rendered bridge video preview (works for inserting, zero-time edit, AND bypassed bridges!)
    const videoUrl = brStatus?.video?.file && typeof editor.host?.viewUrl === 'function'
      ? editor.host.viewUrl(brStatus.video.file)
      : null;
    if (videoUrl) {
      const vid = el('video', 'h3cet-comp-video');
      vid.controls = true;
      vid.playsInline = true;
      vid.preload = 'metadata';
      this._applyVideoPlaybackRate(vid);
      vid.src = videoUrl;
      vid.dataset.bridgePreviewVideo = before;
      const syncCompTransport = () => this.editor?.onPlayheadChange?.(this._playheadFrame);
      vid.addEventListener('play', () => {
        this._stopInlineVideo();
        syncCompTransport();
      });
      vid.addEventListener('pause', syncCompTransport);
      vid.addEventListener('ended', syncCompTransport);
      body.append(vid);
    }

    const words = el('div', 'h3cet-words');
    const ta = el('textarea', 'h3cet-prompt-ta');
    ta.dataset.bridgePrompt = before;
    ta.setAttribute('aria-label', `Bridge before Clip ${idx + 1} prompt`);
    ta.placeholder = 'Describe the camera transition across this cut…';
    ta.value = br.prompt ?? '';
    ta.disabled = readOnly;
    ta.addEventListener('input', () => {
      if (readOnly) return;
      br.prompt = ta.value;
      editor.typed();
      this._syncSidebarFromPromptLane({ bridgeBefore: before });
      this._updatePromptCardTexts();
    });
    words.append(ta);
    body.append(words);

    const chips = el('div', 'h3cet-chips-row');
    if (videoUrl) {
      const watchBtn = el('button', 'h3cet-chip');
      watchBtn.type = 'button';
      watchBtn.dataset.action = 'watch-bridge-viewer';
      watchBtn.title = 'Watch rendered bridge in Viewer';
      watchBtn.append(icon('viewer'), el('span', null, 'Viewer'));
      watchBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        this._stopInlineVideo();
        editor.select(idx);
        this.closeComposer();
        this._minimizeTo({ view: 'bridge', before });
      });
      chips.append(watchBtn);
    }
    if (region) {
      const playJoinBtn = el('button', 'h3cet-chip');
      playJoinBtn.type = 'button';
      playJoinBtn.dataset.action = 'play-bridge-join';
      playJoinBtn.title = 'Play across this join with context in Viewer';
      playJoinBtn.append(icon('play'), el('span', null, 'Play join'));
      playJoinBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        const liveRegion = editor.joinPreviewRegion?.(idx);
        if (!liveRegion) return;
        this.closeComposer();
        this.root.dispatchEvent(new CustomEvent('h3c-play-region', { bubbles: true, detail: liveRegion }));
      });
      chips.append(playJoinBtn);
    }
    const bypassBtn = el('button', `h3cet-chip${br.bypass ? ' is-open' : ''}`, br.bypass ? 'Bypassed (off)' : 'Bypass');
    bypassBtn.type = 'button';
    bypassBtn.dataset.action = 'toggle-bridge-bypass';
    bypassBtn.disabled = readOnly;
    bypassBtn.addEventListener('click', () => {
      if (readOnly || editor.promptDraftsReady?.() === false) return;
      editor.host?.undoStep?.();
      if (br.bypass === true) delete br.bypass;
      else br.bypass = true;
      editor.commit();
      editor.host?.undoStep?.();
    });
    const rmBtn = el('button', 'h3cet-chip', 'Remove bridge');
    rmBtn.type = 'button';
    rmBtn.dataset.action = 'remove-bridge';
    rmBtn.disabled = readOnly;
    rmBtn.addEventListener('click', () => {
      if (readOnly || editor.promptDraftsReady?.() === false) return;
      editor.host?.undoStep?.();
      model.removeBridge(state, idx);
      this.closeComposer();
      editor.commit();
      editor.host?.undoStep?.();
    });
    const genBlocked = this._bridgeGenerateBlocked(idx);
    const genBtn = el('button', 'h3cet-p-go', brStatus?.status === 'done' ? 'Re-generate bridge' : 'Generate bridge');
    genBtn.type = 'button';
    genBtn.dataset.goBridge = before;
    genBtn.disabled = Boolean(genBlocked);
    genBtn.title = genBlocked || `Render bridge before Clip ${idx + 1}`;
    genBtn.addEventListener('click', () => {
      if (genBtn.disabled || this._bridgeGenerateBlocked(idx) || editor.promptDraftsReady?.() === false) return;
      if (editor.selected !== idx) editor.select(idx);
      this._selectedBridgeBefore = before;
      this._updateVisualMemoryAndSelection();
      editor.queueBridge?.();
    });
    chips.append(bypassBtn, rmBtn, el('span', 'h3cet-grow'), genBtn);
    body.append(chips);

    const wasCompPlaying = this._pauseComposerPreviewVideo();
    panel.replaceChildren(head, body);
    if (wasCompPlaying) this.editor?.onPlayheadChange?.(this._playheadFrame);
    this._syncLivePreviewDom();
  }

  _bindComposerDrag(handleEl) {
    handleEl.addEventListener('pointerdown', (event) => {
      if (event.button !== 0 || event.target?.closest?.('button, select, input')) return;
      if (!this._composerEl) return;
      event.preventDefault();
      this._endComposerDrag?.();
      const rRoot = this.root.getBoundingClientRect?.() ?? { left: 0, top: 0, width: 1200, height: 700 };
      const rComp = this._composerEl.getBoundingClientRect?.() ?? { left: 100, top: 100, width: COMPOSER_WIDTH, height: 320 };
      const rootW = rRoot.width || this.root.clientWidth || this._lastVpWidth || 1200;
      const rootH = rRoot.height || this.root.clientHeight || this._lastVpHeight || 700;
      const offX = event.clientX - rComp.left;
      const offY = event.clientY - rComp.top;
      let moved = false;
      const move = (e) => {
        if (!this._composerEl) { stop(); return; }
        moved = true;
        const left = Math.max(8, Math.min(Math.max(8, rootW - rComp.width - 8), e.clientX - rRoot.left - offX));
        const top = Math.max(8, Math.min(Math.max(8, rootH - rComp.height - 8), e.clientY - rRoot.top - offY));
        this._composerDraggedPos = { left, top };
        this._composerEl.style.left = `${Math.round(left)}px`;
        this._composerEl.style.top = `${Math.round(top)}px`;
        this._activePopover?.reposition?.();
      };
      const stop = () => {
        this._endComposerDrag = null;
        globalThis.window?.removeEventListener?.('pointermove', move);
        globalThis.window?.removeEventListener?.('pointerup', stop);
        globalThis.window?.removeEventListener?.('pointercancel', stop);
        if (moved) this._suppressClickAfterDrag();
      };
      this._endComposerDrag = stop;
      globalThis.window?.addEventListener?.('pointermove', move);
      globalThis.window?.addEventListener?.('pointerup', stop);
      globalThis.window?.addEventListener?.('pointercancel', stop);
    });
  }

  _positionComposer() {
    const panel = this._composerEl;
    if (!panel) return;
    const rRoot = this.root.getBoundingClientRect?.() ?? { left: 0, top: 0, width: 0, height: 0 };
    const rootW = rRoot.width || this.root.clientWidth || this._lastVpWidth || 1200;
    const rootH = rRoot.height || this.root.clientHeight || this._lastVpHeight || 700;
    const rPanel = panel.getBoundingClientRect?.();
    const compW = (rPanel && rPanel.width > 0) ? rPanel.width : Math.min(COMPOSER_WIDTH, rootW - 24);
    const compH = (rPanel && rPanel.height > 0) ? rPanel.height : 300;
    if (this._composerDraggedPos) {
      const clampedLeft = Math.max(8, Math.min(Math.max(8, rootW - compW - 8), this._composerDraggedPos.left));
      const clampedTop = Math.max(8, Math.min(Math.max(8, rootH - compH - 8), this._composerDraggedPos.top));
      this._composerDraggedPos = { left: clampedLeft, top: clampedTop };
      panel.style.left = `${Math.round(clampedLeft)}px`;
      panel.style.top = `${Math.round(clampedTop)}px`;
      return;
    }

    let anchorRect = this._composerAnchor?.isConnected ? this._composerAnchor.getBoundingClientRect?.() : null;
    if (!anchorRect || anchorRect.width === 0) {
      const targetKey = this._composerTarget?.kind === 'bridge'
        ? `bridge:${this._composerTarget.before}`
        : this._composerTarget?.boxId;
      const fallbackEl = targetKey ? this._promptNodes.get(targetKey)?.cell : null;
      anchorRect = fallbackEl?.getBoundingClientRect?.() ?? null;
    }

    const bottomLimit = rootH > compH + 54 ? rootH - 38 : rootH - 10;
    let left = (rootW - compW) / 2;
    let top = Math.max(40, bottomLimit - compH);
    if (anchorRect && anchorRect.width > 0) {
      left = (anchorRect.left - rRoot.left) + anchorRect.width / 2 - compW / 2;
      const belowTop = anchorRect.bottom - rRoot.top + 8;
      if (belowTop + compH <= bottomLimit) {
        top = belowTop;
      } else {
        // Stay anchored cleanly above the sticky footer (below the Video lane!) rather than covering Video clip cards.
        top = Math.max(40, Math.min(belowTop, bottomLimit - compH));
      }
    }
    left = Math.max(12, Math.min(Math.max(12, rootW - compW - 12), left));
    top = Math.max(40, Math.min(Math.max(40, rootH - compH - 10), top));
    panel.style.left = `${Math.round(left)}px`;
    panel.style.top = `${Math.round(top)}px`;
  }

  _hasPromptDrafts(editor = this.editor) {
    if (!editor) return false;
    if (editor.promptForm?.hasDrafts?.()) return true;
    if (typeof editor.promptDraftsReady === 'function' && Object.hasOwn(editor, 'promptDraftsReady')) {
      return editor.promptDraftsReady() === false;
    }
    return false;
  }

  _openVisualCameraPicker(idx, layerId, shotNum, mode = 'framing') {
    const editor = this.editor;
    if (!editor || editor.readOnly?.length) return;
    if (editor.selected !== idx) editor.select(idx);
    if (layerId && editor.picked !== layerId) editor.pick(layerId);
    else if (!layerId && editor.picked) editor.pick(editor.state.boxes[idx]?.id);
    this._closeSubPopover();
    const form = editor.ensurePromptForm?.() ?? editor.promptForm;
    form?.openCameraPicker?.('shots', shotNum, mode);
  }

  _appendCameraQuickGrids(container, idx, layerId, readOnly) {
    const editor = this.editor;
    const state = editor.state;
    const box = state.boxes[idx];
    const video = layerId ? (box.layers ?? []).find((l) => l.id === layerId) ?? box : box;
    const shotIdx = this._activeShotIdx;

    const applyCamera = ({ framingId = null, movementId = null }) => {
      if (readOnly || editor.promptDraftsReady?.() === false) return;
      this._syncEditorTarget(idx, layerId);
      let draft;
      if (isRecord(video.prompt_spec)) {
        draft = normalizePromptSpec(video.prompt_spec);
      } else if (String(video.prompt ?? '').trim()) {
        const converted = rawToPromptSpec(String(video.prompt), {
          carryMs: editor.promptCarryMs?.() ?? 0,
          tags: editor.pickedInfo?.().tags ?? [],
        });
        draft = normalizePromptSpec(converted.prompt_spec);
      } else {
        draft = createEmptyPromptSpec();
      }
      if (!draft.shots.length) draft.shots.push(createEmptyPromptSpec().shots[0]);
      const sh = draft.shots[shotIdx] ?? draft.shots[0];
      const patch = computeCameraCuePatch({
        framingId,
        movementId,
        existingCameraPosition: sh.camera_chain.position ?? '',
      });
      if (framingId) sh.composition.framing_id = framingId;
      if (movementId) sh.camera_chain.movement_id = movementId;
      if (patch.shot_size !== undefined) sh.composition.shot_size = patch.shot_size;
      if (patch.composition !== undefined) sh.composition.framing = patch.composition;
      if (patch.camera_position !== undefined) sh.camera_chain.position = patch.camera_position;
      if (patch.depth_of_field !== undefined) sh.camera_chain.depth_of_field = patch.depth_of_field;
      if (patch.camera_movement !== undefined) sh.camera_chain.movement = patch.camera_movement;
      if (patch.camera_direction !== undefined) sh.camera_chain.direction = patch.camera_direction;
      if (patch.camera_speed !== undefined) sh.camera_chain.speed = patch.camera_speed;
      if (patch.camera_amplitude !== undefined) sh.camera_chain.amplitude = patch.camera_amplitude;
      if (movementId === 'move-static') {
        sh.camera_chain.direction = '';
        sh.camera_chain.secondary_movement_id = '';
        sh.camera_chain.secondary_variant_id = '';
        sh.camera_chain.secondary_movement = '';
        sh.camera_chain.secondary_direction = '';
        sh.camera_chain.speed = '';
        sh.camera_chain.amplitude = '';
      }
      this._closeSubPopover();
      editor.applyPromptSpec(draft, { structural: true });
    };

    container.append(el('div', 'h3cet-pop-sub', 'Framing'));
    const fChips = el('div', 'h3cet-pop-chips');
    for (const preset of FRAMING_PRESETS.slice(0, 6)) {
      const btn = el('button', 'h3cet-btn', preset.shortCode || preset.label);
      btn.type = 'button';
      btn.dataset.camFraming = preset.id;
      btn.title = preset.label;
      btn.disabled = readOnly;
      btn.addEventListener('click', () => applyCamera({ framingId: preset.id }));
      fChips.append(btn);
    }
    container.append(fChips);

    container.append(el('div', 'h3cet-pop-sub', 'Movement'));
    const mChips = el('div', 'h3cet-pop-chips');
    for (const move of MOVEMENT_PRESETS.slice(0, 8)) {
      const btn = el('button', 'h3cet-btn', move.label);
      btn.type = 'button';
      btn.dataset.camMove = move.id;
      btn.disabled = readOnly;
      btn.addEventListener('click', () => applyCamera({ movementId: move.id }));
      mChips.append(btn);
    }
    container.append(mChips);
  }

  _toggleJoinPopover(idx, anchorEl) {
    const box = this.editor?.state?.boxes?.[idx];
    if (!box) return;
    if (this._openJoinBoxId === box.id && this._activePopover) {
      this._closeSubPopover();
      return;
    }
    this._closeSubPopover();

    const editor = this.editor;
    const state = editor.state;
    const readOnly = (editor.readOnly?.length ?? 0) > 0;
    const curKind = model.joinKind(box);
    const bridge = model.bridgeOf(state, idx);
    const region = editor.joinPreviewRegion?.(idx) ?? null;

    const pop = el('div', 'h3cet-popover');
    pop.tabIndex = -1;
    pop.dataset.popover = 'join';
    pop.dataset.joinBox = box.id;
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-modal', 'true');
    pop.setAttribute('aria-label', `Join into Clip ${idx + 1}`);
    pop.addEventListener('click', (event) => event.stopPropagation());

    pop.append(el('div', 'h3cet-pop-title', `Join into Clip ${idx + 1}`));
    const opts = el('div', 'h3cet-pop-opts');
    for (const kind of model.JOINS) {
      const meta = JOIN_META[kind];
      const opt = el('button', `h3cet-pop-opt kind-${kind}${curKind === kind ? ' is-active' : ''}`);
      opt.type = 'button';
      opt.dataset.joinKind = kind;
      opt.title = meta.desc;
      opt.disabled = readOnly;
      opt.setAttribute('aria-pressed', String(curKind === kind));
      opt.append(el('span', 'h3cet-join-dot'), el('span', null, meta.label));
      opt.addEventListener('click', () => {
        if (editor.readOnly?.length || editor.promptDraftsReady?.() === false) return;
        editor.host?.undoStep?.();
        model.setJoin(state, idx, kind, box.join?.note ?? '', editor.host.context());
        this._closeSubPopover();
        editor.commit();
        editor.host?.undoStep?.();
      });
      opts.append(opt);
    }
    pop.append(opts);

    const actions = el('div', 'h3cet-pop-actions');
    const playJoin = el('button', 'h3cet-btn');
    playJoin.type = 'button';
    playJoin.dataset.action = 'play-join';
    playJoin.disabled = !region;
    playJoin.append(icon('play'), el('span', null, 'Play this join'));
    playJoin.title = region ? 'Play across the join into this clip' : 'Render adjacent clips first to preview this join';
    playJoin.addEventListener('click', () => {
      const liveRegion = editor.joinPreviewRegion?.(idx);
      if (!liveRegion) return;
      this._closeSubPopover();
      this.root.dispatchEvent(new CustomEvent('h3c-play-region', { bubbles: true, detail: liveRegion }));
    });
    actions.append(playJoin);

    const prevIdx = tracks.enabled(state) ? tracks.previousIndex(state, idx, false) : (idx > 0 ? idx - 1 : null);
    if (prevIdx !== null && box.cut) {
      if (bridge) {
        const brStatus = editor.bridgeStatusOf?.(box.id) ?? null;
        if (brStatus?.video?.file) {
          const playBr = el('button', 'h3cet-btn is-primary');
          playBr.type = 'button';
          playBr.dataset.action = 'play-bridge';
          playBr.append(icon('play'), el('span', null, 'Play bridge'));
          playBr.title = 'Watch rendered bridge video in Viewer';
          playBr.addEventListener('click', () => {
            this._closeSubPopover();
            this._stopInlineVideo();
            editor.select(idx);
            this._minimizeTo({ view: 'bridge', before: box.id });
          });
          actions.append(playBr);
        }
        const editBr = el('button', 'h3cet-btn', 'Edit bridge');
        editBr.type = 'button';
        editBr.dataset.action = 'edit-bridge';
        editBr.addEventListener('click', () => {
          this._closeSubPopover();
          this._selectedBridgeBefore = box.id;
          this.openBridgeComposer(box.id, idx, anchorEl);
        });
        const remBr = el('button', 'h3cet-btn is-danger', 'Remove bridge');
        remBr.type = 'button';
        remBr.dataset.action = 'remove-bridge';
        remBr.disabled = readOnly;
        remBr.addEventListener('click', () => {
          if (editor.readOnly?.length || editor.promptDraftsReady?.() === false) return;
          editor.host?.undoStep?.();
          model.removeBridge(state, idx);
          this._selectedBridgeBefore = null;
          this._closeSubPopover();
          editor.commit();
          editor.host?.undoStep?.();
        });
        actions.append(editBr, remBr);
      } else {
        const { mode: bestMode, reason: blockedReason } = this._bridgeModeFor(idx);
        const addBr = el('button', 'h3cet-btn is-primary', '+ Add bridge');
        addBr.type = 'button';
        addBr.dataset.action = 'add-bridge';
        addBr.disabled = readOnly || !bestMode;
        addBr.title = blockedReason || 'Insert a bridge across this cut';
        addBr.addEventListener('click', () => {
          if (editor.readOnly?.length || editor.promptDraftsReady?.() === false || !bestMode) return;
          editor.host?.undoStep?.();
          model.insertBridge(state, idx, bestMode);
          this._selectedBridgeBefore = box.id;
          this._closeSubPopover();
          editor.commit();
          editor.host?.undoStep?.();
        });
        actions.append(addBr);
      }
    }
    pop.append(actions);

    if (prevIdx !== null && box.cut) {
      const cutSection = el('div', 'h3cet-pop-cut-section');
      cutSection.dataset.section = 'cut-transition';

      const cutHead = el('div', 'h3cet-pop-cut-head');
      cutHead.append(el('div', 'h3cet-pop-sub', 'Cut transition (CPU, 0s)'));
      const cutPill = el('span', 'h3cet-pop-cut-pill');
      cutPill.hidden = true;
      cutHead.append(cutPill);
      cutSection.append(cutHead);

      const typeField = el('div', 'h3cet-pop-field');
      typeField.append(el('span', 'h3cet-pop-lbl', 'Type'));
      const typeSelect = el('select', 'h3cet-pop-select');
      typeSelect.dataset.cutField = 'type';
      typeSelect.setAttribute('aria-label', 'Cut transition type');
      for (const opt of CUT_TRANSITION_TYPE_OPTIONS) {
        const o = el('option', null, opt.label);
        o.value = opt.value;
        typeSelect.append(o);
      }
      typeField.append(typeSelect);
      cutSection.append(typeField);

      const dirField = el('div', 'h3cet-pop-field');
      dirField.append(el('span', 'h3cet-pop-lbl', 'Wipe direction'));
      const dirSelect = el('select', 'h3cet-pop-select');
      dirSelect.dataset.cutField = 'direction';
      dirSelect.setAttribute('aria-label', 'Wipe direction');
      for (const opt of WIPE_DIRECTION_OPTIONS) {
        const o = el('option', null, opt.label);
        o.value = opt.value;
        dirSelect.append(o);
      }
      dirField.append(dirSelect);
      cutSection.append(dirField);

      const numGrid = el('div', 'h3cet-pop-cut-grid');
      const framesField = el('div', 'h3cet-pop-field');
      framesField.append(el('span', 'h3cet-pop-lbl', 'Frames'));
      const framesIn = el('input', 'h3cet-pop-input');
      framesIn.type = 'number';
      framesIn.min = '0';
      framesIn.max = String(model.CUT_TRANSITION_MAX_FRAMES);
      framesIn.step = '1';
      framesIn.dataset.cutField = 'frames';
      framesIn.setAttribute('aria-label', 'Transition frames');
      framesField.append(framesIn);

      const audioOffField = el('div', 'h3cet-pop-field');
      audioOffField.append(el('span', 'h3cet-pop-lbl', 'Audio J/L (f)'));
      const audioOffIn = el('input', 'h3cet-pop-input');
      audioOffIn.type = 'number';
      audioOffIn.min = String(-model.CUT_TRANSITION_MAX_FRAMES);
      audioOffIn.max = String(model.CUT_TRANSITION_MAX_FRAMES);
      audioOffIn.step = '1';
      audioOffIn.dataset.cutField = 'audio_offset';
      audioOffIn.setAttribute('aria-label', 'Audio J/L offset frames');
      audioOffIn.title = 'Negative = J-cut (incoming audio starts early), Positive = L-cut (outgoing audio trails past cut)';
      audioOffField.append(audioOffIn);

      numGrid.append(framesField, audioOffField);
      cutSection.append(numGrid);

      const problemEl = el('div', 'h3cet-pop-cut-problem');
      problemEl.dataset.cutProblem = '1';
      problemEl.hidden = true;
      cutSection.append(problemEl);

      const cutActions = el('div', 'h3cet-pop-row');
      const bypassBtn = el('button', 'h3cet-btn', 'Bypass');
      bypassBtn.type = 'button';
      bypassBtn.dataset.action = 'bypass-cut-transition';
      const clearBtn = el('button', 'h3cet-btn is-danger', 'Clear');
      clearBtn.type = 'button';
      clearBtn.dataset.action = 'clear-cut-transition';
      const bypassBridgeBtn = el('button', 'h3cet-btn', 'Bypass AI bridge');
      bypassBridgeBtn.type = 'button';
      bypassBridgeBtn.dataset.action = 'bypass-ai-bridge';
      bypassBridgeBtn.hidden = true;
      const classicBtn = el('button', 'h3cet-btn', 'Classic Settings');
      classicBtn.type = 'button';
      classicBtn.dataset.action = 'open-cut-transition-classic';
      classicBtn.title = 'Open Cut transition controls in Classic Settings';
      cutActions.append(bypassBtn, clearBtn, bypassBridgeBtn, classicBtn);
      cutSection.append(cutActions);

      const syncCutSection = () => {
        const curRo = (editor.readOnly?.length ?? 0) > 0;
        const curTr = model.cutTransitionOf(state, idx);
        const curBr = model.bridgeOf(state, idx);
        const curType = curTr?.type ?? 'none';
        const curFrames = curTr?.frames ?? 0;
        const curDir = curTr?.direction ?? 'left';
        const curOffset = curTr?.audio_offset ?? 0;
        const curBypassed = curTr?.bypass === true;
        const curLabel = model.cutTransitionBadgeLabel(curTr);
        const curProblem = model.cutTransitionProblem(state, idx);
        const hasConflict = Boolean(curTr && model.isCutTransitionVisualActive(curTr) && curBr && curBr.bypass !== true);

        setText(cutPill, curLabel);
        cutPill.hidden = !curLabel;
        cutPill.classList.toggle('bypassed', curBypassed);
        cutPill.classList.toggle('problem', Boolean(curProblem));

        typeSelect.value = curType;
        typeSelect.disabled = curRo;
        dirSelect.value = curDir;
        dirSelect.disabled = curRo;
        dirField.hidden = curType !== 'wipe';
        framesIn.value = String(curFrames);
        framesIn.disabled = curRo || curType === 'none';
        markCommittedNumberInput(framesIn, String(curFrames));
        audioOffIn.value = String(curOffset);
        audioOffIn.disabled = curRo;
        markCommittedNumberInput(audioOffIn, String(curOffset));

        setText(problemEl, curProblem);
        problemEl.hidden = !curProblem;
        bypassBridgeBtn.hidden = !hasConflict || curRo;
        bypassBridgeBtn.disabled = curRo || !hasConflict;

        bypassBtn.hidden = !curTr;
        bypassBtn.disabled = curRo || !curTr;
        bypassBtn.setAttribute('aria-pressed', String(curBypassed));
        setText(bypassBtn, curBypassed ? 'Bypassed' : 'Bypass');

        clearBtn.hidden = !curTr;
        clearBtn.disabled = curRo || !curTr;
      };

      const mutateCut = (fn) => {
        if (editor.readOnly?.length || editor.promptDraftsReady?.() === false) return;
        editor.host?.undoStep?.();
        fn();
        editor.commit();
        editor.host?.undoStep?.();
        syncCutSection();
      };

      typeSelect.addEventListener('change', () => {
        const nextType = typeSelect.value;
        mutateCut(() => {
          const existing = model.cutTransitionOf(state, idx);
          const nextFrames = nextType === 'none' ? 0 : (existing?.frames > 0 ? existing.frames : 12);
          model.setCutTransition(state, idx, { type: nextType, frames: nextFrames });
        });
      });

      dirSelect.addEventListener('change', () => {
        mutateCut(() => {
          model.setCutTransition(state, idx, { direction: dirSelect.value });
        });
      });

      framesIn.addEventListener('change', () => {
        const val = Math.max(0, Math.min(model.CUT_TRANSITION_MAX_FRAMES, Math.round(Number(framesIn.value) || 0)));
        mutateCut(() => {
          model.setCutTransition(state, idx, { frames: val });
        });
      });

      audioOffIn.addEventListener('change', () => {
        const val = Math.max(-model.CUT_TRANSITION_MAX_FRAMES, Math.min(model.CUT_TRANSITION_MAX_FRAMES, Math.round(Number(audioOffIn.value) || 0)));
        mutateCut(() => {
          model.setCutTransition(state, idx, { audio_offset: val });
        });
      });

      bypassBtn.addEventListener('click', () => {
        mutateCut(() => {
          const existing = model.cutTransitionOf(state, idx);
          if (!existing) return;
          model.setCutTransition(state, idx, { bypass: existing.bypass !== true });
        });
      });

      clearBtn.addEventListener('click', () => {
        mutateCut(() => {
          model.removeCutTransition(state, idx);
        });
      });

      bypassBridgeBtn.addEventListener('click', () => {
        mutateCut(() => {
          const curBr = model.bridgeOf(state, idx);
          if (curBr) curBr.bypass = true;
        });
      });

      classicBtn.addEventListener('click', () => {
        this._closeSubPopover();
        this._minimizeTo({ tab: 'box', page: 'box' });
        editor.openCutTransitionFor?.(idx);
      });

      syncCutSection();
      pop.append(cutSection);
    }

    this.root.append(pop);
    this._positionPopover(pop, anchorEl);
    this._openJoinBoxId = box.id;
    anchorEl.classList.add('is-open');
    const focusTrap = createModalFocusManager({
      container: pop,
      fallbackFocus: () => {
        const liveAnchor = anchorEl?.isConnected ? anchorEl : this._seamJoinPills.get(box.id);
        return liveAnchor?.isConnected ? liveAnchor : this.root;
      },
    });
    focusTrap.activate();
    this._activePopover = {
      el: pop,
      reposition: () => {
        if (!pop.isConnected) return;
        const liveAnchor = anchorEl?.isConnected ? anchorEl : this._seamJoinPills.get(box.id);
        if (!liveAnchor?.isConnected) { this._closeSubPopover(); return; }
        this._positionPopover(pop, liveAnchor);
      },
      close: () => {
        pop.remove();
        this._openJoinBoxId = null;
        anchorEl.classList.remove('is-open');
        focusTrap.deactivate({ restoreFocus: true });
      },
    };
  }

  _bridgeModeFor(idx) {
    const editor = this.editor;
    const state = editor.state;
    if (editor.stale) return { mode: null, reason: 'Wait for Timeline status.' };
    if (!editor.status?.ok) return { mode: null, reason: editor.status?.error || 'Wait for Timeline status.' };
    if (editor.status.unavailable) return { mode: null, reason: editor.status.unavailable };
    const beforeIdx = tracks.enabled(state) ? tracks.previousIndex(state, idx) : idx > 0 ? idx - 1 : null;
    if (beforeIdx === null) return { mode: null, reason: 'A bridge needs a clip before this cut.' };
    const waiting = [beforeIdx, idx]
      .filter((i) => !['done', 'outdated'].includes(editor.statusOf?.(state.boxes[i])?.status))
      .map((i) => i + 1);
    if (waiting.length) return { mode: null, reason: `Render clip ${waiting.join(' and ')} first.` };
    const locked = model.lockedClips(state).length > 0;
    let firstReason = '';
    for (const mode of ['flf2va', 'insert', 'edit']) {
      if ((mode === 'insert' || mode === 'flf2va') && locked) {
        firstReason ||= 'Locked audio active; use 0s edit bridge.';
        continue;
      }
      const prob = model.bridgeProblem(state, idx, mode);
      if (!prob) return { mode, reason: '' };
      firstReason ||= prob;
    }
    return { mode: null, reason: firstReason || 'Bridge unavailable for this cut.' };
  }

  _positionPopover(pop, anchorEl, { preferUp = false, align = 'center' } = {}) {
    const rRoot = this.root.getBoundingClientRect?.() ?? { left: 0, top: 0, width: 0, height: 0 };
    const rAnchor = anchorEl.getBoundingClientRect?.() ?? { left: 100, right: 160, top: 100, bottom: 120, width: 60 };
    const rPop = pop.getBoundingClientRect?.();
    const popW = (rPop && rPop.width > 0) ? rPop.width : 270;
    const popH = (rPop && rPop.height > 0) ? rPop.height : 200;
    const rootW = rRoot.width || this.root.clientWidth || this._lastVpWidth || 1200;
    const rootH = rRoot.height || this.root.clientHeight || this._lastVpHeight || 700;
    const effH = typeof window !== 'undefined' && window.innerHeight > 0
      ? Math.min(rootH, Math.max(140, window.innerHeight - rRoot.top))
      : rootH;
    const anchorRight = Number.isFinite(rAnchor.right) ? rAnchor.right : (rAnchor.left + (rAnchor.width ?? 0));
    const rawLeft = align === 'left'
      ? (rAnchor.left - rRoot.left)
      : align === 'right'
        ? (anchorRight - rRoot.left - popW)
        : (rAnchor.left - rRoot.left + rAnchor.width / 2 - popW / 2);
    const left = Math.max(8, Math.min(Math.max(8, rootW - popW - 8), rawLeft));
    const maxTop = Math.max(8, effH - popH - (effH > popH + 56 ? 38 : 8));
    const belowTop = rAnchor.bottom - rRoot.top + 6;
    const aboveTop = rAnchor.top - rRoot.top - popH - 6;
    let desiredTop;
    if (preferUp) {
      desiredTop = aboveTop >= 8 ? aboveTop : (belowTop <= maxTop ? belowTop : maxTop);
    } else {
      desiredTop = belowTop <= maxTop ? belowTop : (aboveTop >= 8 ? aboveTop : maxTop);
    }
    const top = Math.max(8, Math.min(maxTop, desiredTop));
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
  }

  _openAnchoredPopover(key, anchorEl, build, {
    preferUp = false,
    align = 'center',
    className = '',
    label = '',
    role = 'dialog',
    ariaLabel = null,
    initialFocus = null,
    resolveAnchor = null,
    onMount = null,
    onClose = null,
    sync = null,
  } = {}) {
    if (this._activePopover?.key === key) {
      this._closeSubPopover({ restoreFocus: true });
      return;
    }
    this._closeSubPopover();
    const pop = el('div', `h3cet-popover ${className}`.trim());
    pop.tabIndex = -1;
    pop.dataset.popover = key;
    pop.setAttribute('role', role);
    if (role === 'dialog') pop.setAttribute('aria-modal', 'true');
    const explicitLabel = ariaLabel || label;
    if (explicitLabel) pop.setAttribute('aria-label', explicitLabel);
    pop.addEventListener('click', (event) => event.stopPropagation());
    if (role === 'dialog') {
      pop.addEventListener('keydown', (event) => {
        if (event.key === 'Escape' && !event.defaultPrevented && !event.isComposing) {
          event.preventDefault();
          event.stopPropagation();
          this._closeSubPopover({ restoreFocus: true });
        }
      });
    }
    build(pop);
    if (pop.getAttribute('aria-label') == null && pop.getAttribute('aria-labelledby') == null) {
      const derivedLabel = explicitLabel
        || pop.querySelector?.('.h3cet-pop-title')?.textContent?.trim()
        || anchorEl?.getAttribute?.('aria-label')?.trim()
        || anchorEl?.textContent?.trim()
        || 'Options';
      pop.setAttribute('aria-label', derivedLabel);
    }
    this.root.append(pop);
    this._positionPopover(pop, anchorEl, { preferUp, align });
    anchorEl.classList.add('is-open');
    if (anchorEl.getAttribute?.('aria-expanded') != null || anchorEl.getAttribute?.('aria-haspopup') != null) {
      anchorEl.setAttribute('aria-expanded', 'true');
    }
    const isAttached = (node) => Boolean(node && ('isConnected' in node ? node.isConnected : node.parentNode));
    const resolveCurrentAnchor = () => {
      const resolved = typeof resolveAnchor === 'function' ? resolveAnchor() : null;
      if (isAttached(resolved)) return resolved;
      const cur = this._activePopover?.anchor;
      if (isAttached(cur)) return cur;
      if (isAttached(anchorEl)) return anchorEl;
      return null;
    };
    const mountHandle = typeof onMount === 'function' ? onMount(pop) : null;
    const focusTrap = mountHandle ? null : createModalFocusManager({
      container: pop,
      initialFocus,
      fallbackFocus: () => {
        const live = resolveCurrentAnchor();
        if (live) return live;
        if (isAttached(this._composerEl)) return this._composerEl;
        return this.root;
      },
    });
    focusTrap?.activate({ previousFocus: typeof resolveAnchor === 'function' ? null : anchorEl });
    this._activePopover = {
      key,
      el: pop,
      anchor: anchorEl,
      sync: typeof sync === 'function' ? sync : null,
      reposition: () => {
        if (!isAttached(pop)) return;
        const liveAnchor = resolveCurrentAnchor() ?? (isAttached(this._composerEl) ? this._composerEl : null);
        if (!liveAnchor) { this._closeSubPopover(); return; }
        this._positionPopover(pop, liveAnchor, { preferUp, align });
      },
      close: (opts = {}) => {
        if (typeof mountHandle?.destroy === 'function') mountHandle.destroy(opts);
        else if (typeof mountHandle === 'function') mountHandle(opts);
        pop.remove();
        const liveAnchor = resolveCurrentAnchor();
        for (const btn of new Set([anchorEl, liveAnchor].filter(Boolean))) {
          btn.classList.remove('is-open');
          if (btn.getAttribute?.('aria-expanded') != null || btn.getAttribute?.('aria-haspopup') != null) {
            btn.setAttribute('aria-expanded', 'false');
          }
        }
        onClose?.(opts);
        focusTrap?.deactivate({ restoreFocus: opts.restoreFocus !== false });
      },
    };
  }

  _syncSidebarFromPromptLane({ beat = false, bridgeBefore = null } = {}) {
    const editor = this.editor;
    if (!editor) return;
    const box = editor.box?.();
    if (beat && editor.beatInput && document.activeElement !== editor.beatInput) {
      editor.beatInput.value = box?.beat ?? '';
    }
    if (bridgeBefore && editor.bridges?.promptEl && document.activeElement !== editor.bridges.promptEl && box?.id === bridgeBefore) {
      const br = model.bridgeOf(editor.state, editor.selected);
      if (br) editor.bridges.promptEl.value = br.prompt ?? '';
    }
  }

  // Live 2-way sync from TimelineEditor.typed() — updates preview cards & non-focused composer fields without losing focus.
  syncLiveFromEditor() {
    if (!this.active || !this.editor?.state || this._suppressLiveSync) return;
    this._updatePromptCardTexts();
    if (!this._composerEl || !this._composerTarget) return;
    const state = this.editor.state;
    const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
    const activeDlgShot = activeEl?.dataset?.secDialogueIdx != null ? activeEl.dataset.secDialogueShot : null;

    for (const ta of this._composerEl.querySelectorAll('textarea')) {
      if (ta === activeEl) continue;
      if (activeDlgShot != null && ta.dataset?.secDialogueIdx != null && ta.dataset.secDialogueShot === activeDlgShot) continue;
      if (ta.dataset?.bridgePrompt) {
        const br = (state.bridges ?? []).find((b) => b.before === ta.dataset.bridgePrompt);
        if (br && ta.value !== (br.prompt ?? '')) ta.value = br.prompt ?? '';
      } else if (ta.dataset?.laneTa) {
        const box = state.boxes.find((b) => b.id === ta.dataset.laneTa);
        if (!box) continue;
        const layerId = ta.dataset.laneLayer || null;
        const video = layerId ? (box.layers ?? []).find((l) => l.id === layerId) ?? box : box;
        const summary = this._summaryOf(state, box, layerId);
        const nextVal = readLaneFieldText(box, video, summary, 'action', this._activeShotIdx);
        if (ta.value !== nextVal) ta.value = nextVal;
      } else if (ta.dataset?.laneShot != null && this._composerTarget.boxId) {
        const box = state.boxes.find((b) => b.id === this._composerTarget.boxId);
        if (!box) continue;
        const layerId = this._composerTarget.layerId || null;
        const video = layerId ? (box.layers ?? []).find((l) => l.id === layerId) ?? box : box;
        const si = Number(ta.dataset.laneShot) || 0;
        const nextVal = readLaneFieldText(box, video, this._summaryOf(state, box, layerId), 'action', si);
        if (ta.value !== nextVal) ta.value = nextVal;
      } else if (ta.dataset?.secSummary) {
        const box = state.boxes.find((b) => b.id === ta.dataset.secSummary);
        if (!box) continue;
        const layerId = this._composerTarget.layerId || null;
        const video = layerId ? (box.layers ?? []).find((l) => l.id === layerId) ?? box : box;
        const nextVal = readLaneFieldText(box, video, this._summaryOf(state, box, layerId), 'summary', 0);
        if (ta.value !== nextVal) ta.value = nextVal;
      } else if (ta.dataset?.secDialogueIdx != null && this._composerTarget.boxId) {
        const box = state.boxes.find((b) => b.id === this._composerTarget.boxId);
        if (!box) continue;
        const layerId = this._composerTarget.layerId || null;
        const video = layerId ? (box.layers ?? []).find((l) => l.id === layerId) ?? box : box;
        const spec = isRecord(video?.prompt_spec) ? normalizePromptSpec(video.prompt_spec) : null;
        const dShot = Number(ta.dataset.secDialogueShot) || 0;
        const li = Number(ta.dataset.secDialogueIdx) || 0;
        const nextVal = spec
          ? String(spec.shots[dShot]?.dialogue?.[li]?.text ?? '')
          : readLaneFieldText(box, video, this._summaryOf(state, box, layerId), 'dialogue', 0);
        if (ta.value !== nextVal) ta.value = nextVal;
      } else if (ta.dataset?.secDialogue) {
        const box = state.boxes.find((b) => b.id === ta.dataset.secDialogue);
        if (!box) continue;
        const layerId = this._composerTarget.layerId || null;
        const video = layerId ? (box.layers ?? []).find((l) => l.id === layerId) ?? box : box;
        const nextVal = readLaneFieldText(box, video, this._summaryOf(state, box, layerId), 'dialogue', 0);
        if (ta.value !== nextVal) ta.value = nextVal;
      }
    }

    const syncInput = (sel, readFn) => {
      const inp = this._composerEl.querySelector?.(sel);
      if (!inp || inp === activeEl) return;
      const val = readFn(inp);
      if (val != null && inp.value !== val) inp.value = val;
    };

    syncInput('[data-sec-beat]', (inp) => {
      const box = state.boxes.find((b) => b.id === inp.dataset.secBeat);
      return box ? String(box.beat ?? '') : null;
    });
    const curTargetBox = this._composerTarget.boxId
      ? state.boxes.find((b) => b.id === this._composerTarget.boxId)
      : null;
    if (curTargetBox) {
      const layerId = this._composerTarget.layerId || null;
      const video = layerId ? (curTargetBox.layers ?? []).find((l) => l.id === layerId) ?? curTargetBox : curTargetBox;
      const spec = isRecord(video?.prompt_spec) ? normalizePromptSpec(video.prompt_spec) : null;
      if (spec) {
        syncInput('[data-sec-style]', () => String(spec.style ?? ''));
        syncInput('[data-sec-soundscape]', () => String(spec.overall_soundscape ?? ''));
        syncInput('[data-sec-music]', () => String(spec.non_diegetic_music ?? ''));
        syncInput('[data-sec-scene-sound]', () => String(spec.shots[this._activeShotIdx]?.scene_sound ?? ''));
      }
    }

    const batchSel = this._composerEl.querySelector?.('[data-batch-clip]');
    if (batchSel && batchSel !== activeEl) {
      const count = String(this.editor.takeCount?.() ?? 1);
      if (batchSel.value !== count) batchSel.value = count;
    }
    this._refreshComposerMentionLayers();
  }

  _writeClipField(idx, layerId, field, value, { shotIdx = 0, structural = false } = {}) {
    const editor = this.editor;
    const state = editor?.state;
    const box = state?.boxes?.[idx];
    if (!box || editor.readOnly?.length || editor.promptDraftsReady?.() === false) return;
    if (editor.guardTrackLock?.(box) === false) return;
    if (editor.selected !== idx) editor.select(idx);
    if (layerId && editor.picked !== layerId) editor.pick(layerId);
    else if (!layerId && editor.picked) editor.pick(box.id);

    const video = editor.video?.() ?? box;
    if (field === 'beat' && !layerId) {
      box.beat = value;
      model.markDownstreamOutdated(state, box.id);
      if (structural) {
        editor.host?.undoStep?.();
        editor.commit(false);
        editor.host?.undoStep?.();
      } else {
        editor.typed();
      }
      this._syncSidebarFromPromptLane({ beat: true });
      this._updatePromptCardTexts();
      return;
    }

    const hasSpec = isRecord(video.prompt_spec);
    const isLegacyRaw = !hasSpec && Boolean(String(video.prompt ?? '').trim());
    if (isLegacyRaw) {
      editor.applyPrompt(video.prompt, value, { structural });
      this._syncSidebarFromPromptLane();
      this._updatePromptCardTexts();
      return;
    }

    const draft = hasSpec ? normalizePromptSpec(video.prompt_spec) : createEmptyPromptSpec();
    if (!draft.shots.length) draft.shots.push(createEmptyPromptSpec().shots[0]);
    if (field === 'summary') {
      draft.summary = value;
    } else if (field === 'soundscape') {
      draft.overall_soundscape = value;
    } else if (field === 'dialogue') {
      const dIdx = dialogueShotIndex(draft);
      const sh = draft.shots[dIdx] ?? draft.shots[0];
      if (value.trim()) {
        if (!Array.isArray(sh.dialogue) || !sh.dialogue.length) {
          sh.dialogue = [{ speakers: ['S1'], identity: '<Subject 1>', language: 'English', text: value }];
        } else {
          sh.dialogue[0].text = value;
        }
      } else if (Array.isArray(sh.dialogue) && sh.dialogue.length > 1) {
        sh.dialogue[0].text = '';
      } else {
        sh.dialogue = [];
      }
    } else {
      const sh = draft.shots[shotIdx] ?? draft.shots[0];
      const wasFallback = !sh.action_chain.primary_action && Boolean(sh.subject_state?.summary);
      sh.action_chain.primary_action = value;
      if (wasFallback && sh.subject_state) sh.subject_state.summary = '';
    }
    editor.applyPromptSpec(draft, { structural });
    this._syncSidebarFromPromptLane();
    this._updatePromptCardTexts();
    this._syncComposerChrome();
  }

  _openRefThumbPopover(idx, layerId, ref, anchorEl) {
    const editor = this.editor;
    const state = editor.state;
    const box = state.boxes[idx];
    const readOnly = (editor.readOnly?.length ?? 0) > 0;
    const trackLocked = Boolean(box && tracks.isBoxOnLockedTrack(state, box));
    const draftsBlocked = Object.prototype.hasOwnProperty.call(editor, 'promptDraftsReady')
      ? editor.promptDraftsReady?.() === false
      : (typeof editor.promptForm?.hasDrafts === 'function'
        ? Boolean(editor.promptForm.hasDrafts())
        : editor.promptDraftsReady?.() === false);
    const insertSlot = ref.slot || ref.slots?.[0] || '';
    this._openAnchoredPopover(`ref:${box.id}:${ref.key}`, anchorEl, (pop) => {
      pop.append(el('div', 'h3cet-pop-title', `${ref.name}${ref.slot ? ` (@${ref.slot})` : ''}`));
      const list = el('div', 'h3cet-pop-list');
      if (insertSlot) {
        const hasInsertTarget = Boolean(this._findComposerInsertTarget());
        const insertBtn = el('button', 'h3cet-pop-item is-primary-action', `Insert @${insertSlot} at cursor`);
        insertBtn.type = 'button';
        insertBtn.dataset.action = 'ref-insert';
        insertBtn.dataset.refSlot = insertSlot;
        insertBtn.disabled = readOnly || trackLocked || draftsBlocked || !hasInsertTarget;
        if (!hasInsertTarget && !readOnly && !trackLocked && !draftsBlocked) {
          insertBtn.title = 'Switch to the main prompt or a text section (Summary, Shots, Dialogue) to insert @mentions.';
        }
        insertBtn.addEventListener('click', () => {
          if (readOnly || trackLocked || editor.promptDraftsReady?.() === false) return;
          if (!this._findComposerInsertTarget()) {
            this._closeSubPopover({ restoreFocus: true });
            return;
          }
          this._closeSubPopover({ restoreFocus: false });
          if (!this._insertMentionAtCursor(`@${insertSlot}`)) {
            anchorEl?.focus?.();
          }
        });
        list.append(insertBtn);
      }
      if (ref.slots.length) {
        const muteBtn = el('button', 'h3cet-pop-item', ref.disabled ? 'Enable for renders' : 'Mute for renders');
        muteBtn.type = 'button';
        muteBtn.dataset.action = 'ref-mute';
        muteBtn.disabled = readOnly;
        muteBtn.addEventListener('click', () => {
          if (readOnly) return;
          editor.setReferencesEnabled?.(ref.slots, ref.disabled);
          this._refreshComposerMentionLayers();
          this._closeSubPopover();
        });
        list.append(muteBtn);
      }
      const unplugBtn = el('button', 'h3cet-pop-item', 'Unplug from this clip');
      unplugBtn.type = 'button';
      unplugBtn.dataset.action = 'ref-unplug';
      unplugBtn.disabled = readOnly;
      unplugBtn.addEventListener('click', () => {
        if (readOnly || editor.promptDraftsReady?.() === false) return;
        this._unplugRefFromClip(idx, layerId, ref);
        this._refreshComposerMentionLayers();
        this._closeSubPopover();
      });
      list.append(unplugBtn);
      pop.append(list);
    });
  }

  _unplugRefFromClip(idx, layerId, ref) {
    const editor = this.editor;
    const state = editor.state;
    const box = state.boxes[idx];
    if (!box) return;
    const video = layerId ? (box.layers ?? []).find((l) => l.id === layerId) ?? box : box;
    editor.host?.undoStep?.();
    if (ref.entityId && !layerId) {
      if (box.schedule) box.schedule = scheduleWithout(box.schedule, ref.entityId);
      if (box.cast) {
        for (const [k, v] of Object.entries(box.cast)) {
          if (v === ref.entityId) delete box.cast[k];
        }
      }
    }
    const stripSlots = new Set(ref.slots);
    if (video.first && stripSlots.has(video.first)) video.first = '';
    if (video.last && stripSlots.has(video.last)) video.last = '';
    if (isRecord(video.prompt_spec)) {
      const draft = normalizePromptSpec(video.prompt_spec);
      for (const def of draft.subject_definitions) {
        def.sources = (def.sources ?? []).filter((s) => !stripSlots.has(String(s?.slot ?? '').replace(/^@/, '')));
      }
      draft.subject_definitions = draft.subject_definitions.filter((def) => def.sources.length || def.description);
      video.prompt_spec = draft;
      video.prompt = compilePromptSpec(draft);
    } else if (typeof video.prompt === 'string') {
      let next = video.prompt;
      for (const s of stripSlots) {
        next = next.replace(new RegExp(`@${s}\\b`, 'g'), '').replace(/\s{2,}/g, ' ').trim();
      }
      video.prompt = next;
    }
    editor.commit();
    editor.host?.undoStep?.();
  }

  _openPlugPopover(idx, layerId, connected, anchorEl) {
    const editor = this.editor;
    const state = editor.state;
    const box = state.boxes[idx];
    const readOnly = (editor.readOnly?.length ?? 0) > 0;
    const activeKeys = new Set(clipReferenceSlots(state, idx, connected, layerId).map((r) => r.key));
    const items = availablePlugItems(state, idx, connected);

    this._openAnchoredPopover(`plug:${box.id}`, anchorEl, (pop) => {
      pop.append(el('div', 'h3cet-pop-title', `Plug into Clip ${idx + 1}`));
      const list = el('div', 'h3cet-pop-list');
      if (!items.length) {
        list.append(el('div', 'h3cet-lbl', 'Connect images, videos, audio, or Cast entities first.'));
      }
      for (const item of items) {
        const plugged = activeKeys.has(item.key);
        const btn = el('button', `h3cet-pop-item${plugged ? ' is-active' : ''}`);
        btn.type = 'button';
        btn.dataset.plugKey = item.key;
        btn.disabled = readOnly;
        btn.append(
          el('span', null, `${item.name}${item.slot ? ` @${item.slot}` : ''}`),
          el('span', 'h3cet-lbl', plugged ? '✓' : '+'),
        );
        btn.addEventListener('click', () => {
          if (readOnly || editor.promptDraftsReady?.() === false) return;
          if (plugged) this._unplugRefFromClip(idx, layerId, item);
          else this._plugRefIntoClip(idx, layerId, item);
          this._refreshComposerMentionLayers();
          this._closeSubPopover();
        });
        list.append(btn);
      }
      pop.append(list);
      const canRevealSocket = typeof editor.host?.revealOptionalSocket === 'function';
      const unwiredGroups = canRevealSocket ? unwiredReferenceGroups(connected) : [];
      if (canRevealSocket && unwiredGroups.length) {
        const revealSection = el('div', 'h3cet-pop-reveal');
        revealSection.setAttribute('role', 'group');
        revealSection.setAttribute('aria-label', 'Reveal reference sockets');
        if (items.length) {
          revealSection.append(el('div', 'h3cet-lbl', 'Reveal unwired sockets'));
        }
        const revealGrid = el('div', 'h3cet-pop-reveal-grid');
        for (const group of unwiredGroups) {
          const copy = OPTIONAL_SOCKET_COPY[group];
          if (!copy) continue;
          const revBtn = el('button', 'h3cet-reveal-btn', copy.revealLabel);
          revBtn.type = 'button';
          revBtn.dataset.revealSocket = group;
          revBtn.title = copy.revealTooltip;
          revBtn.addEventListener('click', () => {
            this._closeSubPopover();
            editor.host.revealOptionalSocket(group);
          });
          revealGrid.append(revBtn);
        }
        revealSection.append(revealGrid);
        pop.append(revealSection);
      }
    }, { align: 'left' });
  }

  _plugRefIntoClip(idx, layerId, item) {
    const editor = this.editor;
    const state = editor.state;
    const box = state.boxes[idx];
    if (!box) return;
    if (item.entityId && !layerId) {
      if (typeof editor.cast?.addToClip === 'function' && state.bible) {
        editor.cast.addToClip(box.id, item.entityId);
        return;
      }
      editor.host?.undoStep?.();
      const cur = scheduleFor(box, state.bible);
      const ent = (state.bible?.entities ?? []).find((e) => e?.id === item.entityId);
      if (ent?.kind === 'place') box.schedule = { ...cur, place: item.entityId };
      else box.schedule = { ...cur, entities: [...new Set([...(cur.entities ?? []), item.entityId])] };
      editor.commit();
      editor.host?.undoStep?.();
      return;
    }
    if (!item.slot) return;
    this._syncEditorTarget(idx, layerId);
    const video = layerId ? (box.layers ?? []).find((l) => l.id === layerId) ?? box : box;
    if (isRecord(video.prompt_spec)) {
      const draft = normalizePromptSpec(video.prompt_spec);
      const maxNum = Math.max(0, ...draft.subject_definitions.map((d) => {
        const m = String(d?.target ?? '').match(/^<Subject (\d+)>$/);
        return m ? Number(m[1]) : 0;
      }));
      draft.subject_definitions.push({
        target: `<Subject ${maxNum + 1}>`,
        description: item.name,
        sources: [{ slot: item.slot, role: item.kind }],
      });
      editor.applyPromptSpec(draft, { structural: true });
    } else {
      const src = String(video.prompt ?? '');
      const mention = `@${item.slot}`;
      const next = src.includes(mention) ? src : (src.trim() ? `${src.trim()} ${mention}` : mention);
      editor.applyPrompt(src, next, { structural: true });
    }
  }

  _openSpeedPopover(idx, anchorEl) {
    const editor = this.editor;
    const state = editor?.state;
    const box = state?.boxes?.[idx];
    if (!box) return;
    const readOnly = (editor.readOnly?.length ?? 0) > 0;
    if (readOnly || box.freeze) return;
    if (editor.guardTrackLock?.(box) === false) return;
    const boxId = box.id;
    const key = `speed:${boxId}`;
    const resolveLiveAnchor = () => this._composerEl?.querySelector?.(`[data-speed-clip="${boxId}"]`) ?? anchorEl;
    const resolveClip = () => {
      const curState = editor?.state;
      const curIdx = curState?.boxes?.findIndex?.((b) => b.id === boxId) ?? -1;
      return { curState, curIdx, curBox: curIdx >= 0 ? curState.boxes[curIdx] : null };
    };

    const presetBtns = [];
    let syncPopover = () => {};
    this._openAnchoredPopover(key, anchorEl, (pop) => {
      pop.dataset.popover = 'speed-reverse';
      pop.append(el('div', 'h3cet-pop-title', 'Speed & reverse'));

      const topRow = el('div', 'h3cet-speed-top');
      const presetRow = el('div', 'h3cet-speed-presets');
      presetRow.setAttribute('role', 'group');
      presetRow.setAttribute('aria-label', 'Speed presets');

      ensureSrOnlyStyle();
      const speedWrap = el('label', 'h3cet-speed-input-wrap');
      speedWrap.title = 'Constant clip speed (0.25× to 4×)';
      const speedIn = el('input', 'h3cet-speed-input');
      speedIn.type = 'number';
      speedIn.min = String(model.MIN_CLIP_SPEED);
      speedIn.max = String(model.MAX_CLIP_SPEED);
      speedIn.step = '0.05';
      speedIn.inputMode = 'decimal';
      speedIn.dataset.speedInput = boxId;
      const speedSrLabel = el('span', 'h3c-sr-only', 'Speed multiplier');
      const speedSuffix = el('span', 'h3cet-speed-suffix', '×');
      speedSuffix.setAttribute('aria-hidden', 'true');
      speedWrap.append(speedSrLabel, speedIn, speedSuffix);
      bindLabeledControl({
        label: speedWrap,
        control: speedIn,
        description: speedWrap.title,
      });

      const checksRow = el('div', 'h3cet-speed-checks');
      const revLabel = el('label', 'h3cet-pop-check');
      revLabel.title = CLIP_RETIME_COPY.reverseTooltip;
      const revIn = el('input');
      revIn.type = 'checkbox';
      revIn.dataset.speedReverse = boxId;
      revIn.setAttribute('aria-label', 'Reverse clip playback');
      revLabel.append(revIn, el('span', null, 'Reverse'));

      const pitchLabel = el('label', 'h3cet-pop-check');
      pitchLabel.title = CLIP_RETIME_COPY.preservePitchTooltip;
      const pitchIn = el('input');
      pitchIn.type = 'checkbox';
      pitchIn.dataset.speedPitch = boxId;
      pitchLabel.append(pitchIn, el('span', null, 'Preserve pitch'));
      bindLabeledControl({
        label: pitchLabel,
        control: pitchIn,
        description: pitchLabel.title,
      });
      checksRow.append(revLabel, pitchLabel);

      const foot = el('div', 'h3cet-speed-foot');
      const readoutEl = el('span', 'h3cet-speed-readout');
      readoutEl.dataset.speedReadout = boxId;
      const resetBtn = el('button', 'h3cet-speed-reset', 'Reset retime');
      resetBtn.type = 'button';
      resetBtn.dataset.speedReset = boxId;
      foot.append(readoutEl, resetBtn);

      syncPopover = () => {
        const { curState, curIdx, curBox } = resolveClip();
        if (!curBox) {
          this._closeSubPopover({ restoreFocus: false });
          return;
        }
        const curReadOnly = (editor.readOnly?.length ?? 0) > 0;
        const disabled = curReadOnly || Boolean(curBox.freeze);
        const curSpeed = model.clipSpeed(curBox);
        const curRev = model.clipReverse(curBox);
        const curPitch = model.clipAudioPitchPreserve(curBox);
        const curRetimed = model.isClipRetimed(curBox);

        for (const { btn, rate } of presetBtns) {
          const active = Math.abs(curSpeed - rate) < 1e-6;
          btn.classList.toggle('is-active', active);
          btn.setAttribute('aria-pressed', String(active));
          btn.disabled = disabled;
        }
        syncCommittedSpeedInput(speedIn, curBox, { fixed: true, preserveUncommitted: true });
        speedIn.disabled = disabled;
        revIn.checked = curRev;
        revIn.disabled = disabled;
        revLabel.classList.toggle('is-disabled', disabled);

        const pitchDisabled = disabled || curSpeed === model.DEFAULT_CLIP_SPEED;
        pitchIn.checked = curPitch;
        pitchIn.disabled = pitchDisabled;
        pitchLabel.classList.toggle('is-disabled', pitchDisabled);

        const rendered = model.renderedFrames(curState, curIdx);
        const tIn = Number.isInteger(curBox.trim_in) && curBox.trim_in > 0 ? curBox.trim_in : 0;
        const tOut = Number.isInteger(curBox.trim_out) ? Math.min(rendered, curBox.trim_out) : rendered;
        const srcFrames = Math.max(0, tOut - tIn);
        const visFrames = model.visibleFrames(curState, curIdx);
        setText(readoutEl, `Source ${model.seconds(srcFrames)} s → On screen ${model.seconds(visFrames)} s`);

        resetBtn.disabled = disabled || !curRetimed;

        const liveAnchor = resolveLiveAnchor();
        if (this._activePopover?.key === key && liveAnchor?.isConnected) {
          this._activePopover.anchor = liveAnchor;
          liveAnchor.classList.add('is-open');
          liveAnchor.setAttribute('aria-expanded', 'true');
          this._activePopover.reposition?.();
        }
      };

      const applyRetime = (patch) => {
        const { curState, curIdx } = resolveClip();
        return applyClipRetimeEdit({
          editor,
          state: curState,
          index: curIdx,
          patch,
          onApplied: () => syncPopover(),
        });
      };

      for (const rate of model.CLIP_SPEED_PRESETS) {
        const btn = el('button', 'h3cet-speed-preset', `${rate}×`);
        btn.type = 'button';
        btn.dataset.speedPreset = String(rate);
        btn.setAttribute('aria-pressed', 'false');
        btn.addEventListener('click', () => applyRetime({ speed: rate }));
        btn.addEventListener('keydown', (event) => {
          if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
          event.preventDefault();
          event.stopPropagation();
          const i = presetBtns.findIndex((p) => p.btn === btn);
          if (i < 0) return;
          const nextIdx = event.key === 'ArrowRight'
            ? (i + 1) % presetBtns.length
            : (i - 1 + presetBtns.length) % presetBtns.length;
          presetBtns[nextIdx]?.btn?.focus?.();
        });
        presetBtns.push({ btn, rate });
        presetRow.append(btn);
      }

      const commitCustomSpeed = () => commitCustomSpeedInput({
        input: speedIn,
        resolveClip,
        applyRetime,
        fixed: true,
      });
      speedIn.addEventListener('change', commitCustomSpeed);
      speedIn.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
          event.preventDefault();
          event.stopPropagation();
          commitCustomSpeed();
        }
      });

      revIn.addEventListener('change', () => applyRetime({ reverse: revIn.checked }));
      pitchIn.addEventListener('change', () => applyRetime({ audio_pitch_preserve: pitchIn.checked }));
      resetBtn.addEventListener('click', () => applyRetime({ reset: true }));

      topRow.append(presetRow, speedWrap);
      pop.append(topRow, checksRow, foot);
      syncPopover();
    }, {
      className: 'h3cet-speed-menu',
      preferUp: true,
      align: 'left',
      role: 'dialog',
      ariaLabel: 'Speed & reverse',
      resolveAnchor: resolveLiveAnchor,
      initialFocus: () => presetBtns.find(({ btn }) => btn.classList.contains('is-active') && !btn.disabled)?.btn
        ?? presetBtns.find(({ btn }) => !btn.disabled)?.btn
        ?? null,
      sync: () => syncPopover(),
    });
  }

  _openExtendPopover(idx, initialDirection = 'tail', anchorEl, { initialDeltaFrames = null } = {}) {
    const editor = this.editor;
    const state = editor?.state;
    const box = state?.boxes?.[idx];
    if (!box) return;
    const readOnly = (editor.readOnly?.length ?? 0) > 0;
    if (readOnly) return;
    if (tracks.isBoxOnLockedTrack(state, box)) {
      if (typeof editor.notifyTrackLocked === 'function') editor.notifyTrackLocked(box.track);
      else editor.host?.showToast?.(tracks.trackLockedMessage(state, box.track));
      return;
    }
    const boxId = box.id;
    const key = `extend:${boxId}`;

    let populated = null;

    this._openAnchoredPopover(key, anchorEl, (pop) => {
      pop.dataset.popover = 'generative-extend';
      pop.append(el('div', 'h3cet-pop-title', `Generative Extend · Clip ${idx + 1}`));
      populated = populateExtendDialog({
        editor,
        idx,
        initialDirection,
        initialDeltaFrames,
        bodyTarget: pop,
        onClose: ({ restoreFocus = true } = {}) => this._closeSubPopover({ restoreFocus }),
        onDirectionChange: (dir) => { this._extendPopoverDir = dir; },
        compact: true,
      });
    }, {
      className: 'h3cet-extend-menu',
      preferUp: true,
      align: 'left',
      role: 'dialog',
      ariaLabel: `Generative Extend Clip ${idx + 1}`,
      initialFocus: () => populated?.getPrimaryFocusTarget?.() ?? null,
      onClose: () => {
        this._extendPopoverDir = null;
      },
      sync: () => populated?.syncUi?.(),
    });
  }

  _openCameraPopover(idx, layerId, anchorEl) {
    const editor = this.editor;
    const box = editor.state.boxes[idx];
    if (!box) return;
    if (editor.guardTrackLock?.(box) === false) return;
    const readOnly = (editor.readOnly?.length ?? 0) > 0;
    this._openAnchoredPopover(`cam:${box.id}`, anchorEl, (pop) => {
      const titleRow = el('div', 'h3cet-pop-row');
      titleRow.append(el('div', 'h3cet-pop-title', `Camera · Clip ${idx + 1}`));
      const fullBtn = el('button', 'h3cet-btn is-primary', 'Visual Picker…');
      fullBtn.type = 'button';
      fullBtn.style.marginLeft = 'auto';
      fullBtn.disabled = readOnly;
      fullBtn.addEventListener('click', () => this._openVisualCameraPicker(idx, layerId, this._activeShotIdx + 1, 'framing'));
      titleRow.append(fullBtn);
      pop.append(titleRow);
      this._appendCameraQuickGrids(pop, idx, layerId, readOnly);
    }, { preferUp: true, align: 'left' });
  }

  _openMemoryModePopover(idx, layerId, anchorEl) {
    const editor = this.editor;
    const state = editor?.state;
    const box = state?.boxes?.[idx];
    if (!box) return;
    if (editor.guardTrackLock?.(box) === false) return;
    const layer = layerId ? (box.layers ?? []).find((l) => l.id === layerId) : null;
    const video = layer ?? box;
    const readOnly = (editor.readOnly?.length ?? 0) > 0;
    const curMode = video.memory || 'off';
    this._closeMemConnectPopover();
    this._openAnchoredPopover(`mem:${box.id}:${layerId || 'main'}`, anchorEl, (pop) => {
      pop.dataset.popover = 'memory-mode';
      pop.append(el('div', 'h3cet-pop-title', `Visual memory · Clip ${idx + 1}`));
      const list = el('div', 'h3cet-pop-list');
      list.style.gap = '4px';
      for (const m of MEMORY_MODES) {
        const row = buildMemoryDiagramRow(m.id, {
          active: m.id === curMode,
          disabled: readOnly,
          title: m.title,
          subtitle: m.summary,
          compact: true,
          onClick: () => {
            if (readOnly || editor.promptDraftsReady?.() === false) return;
            editor.host?.undoStep?.();
            video.memory = m.id;
            this._closeSubPopover();
            editor.commit();
            editor.host?.undoStep?.();
            this._syncComposerChrome();
          },
        });
        row.dataset.memOption = m.id;
        list.append(row);
      }
      pop.append(list);
    }, { className: 'h3cet-mem-menu', preferUp: true, align: 'left' });
  }

  _closeMemConnectPopover() {
    const cur = this._memConnectPop;
    if (!cur) return false;
    this._memConnectPop = null;
    try { cur.close?.(); } catch { /* ignore */ }
    return true;
  }

  _startMemoryWireDrag(event, fromIdx, sourceCard) {
    const editor = this.editor;
    const state = editor?.state;
    if (event.button !== 0 || !state?.boxes || state.boxes.length < 2) return;
    if (editor.readOnly?.length || editor.promptDraftsReady?.() === false) return;
    event.preventDefault();
    event.stopPropagation();
    this._endMemDrag?.();
    this._closeMemConnectPopover();
    this._closeSubPopover();

    const rRoot = this.root.getBoundingClientRect?.() ?? { left: 0, top: 0, width: 1200, height: 700 };
    const rSrc = sourceCard.getBoundingClientRect?.() ?? { left: 100, top: 100, width: 160, height: 120 };
    const startX = (rSrc.left - rRoot.left) + (rSrc.width || 160) / 2;
    const startY = (rSrc.top - rRoot.top);

    const svg = svgEl('svg', { class: 'h3cet-mem-drag-svg', 'aria-hidden': 'true' });
    const defs = svgEl('defs');
    const marker = svgEl('marker', {
      id: 'h3cet-mem-drag-arrow', viewBox: '0 0 10 10', refX: '7.5', refY: '5', markerWidth: '8', markerHeight: '8', orient: 'auto',
    });
    marker.append(svgEl('path', {
      d: 'M2 2 L7.8 5 L2 8', fill: 'none', stroke: '#9be282', 'stroke-width': '2', 'stroke-linecap': 'round', 'stroke-linejoin': 'round',
    }));
    defs.append(marker);
    const wire = svgEl('path', {
      fill: 'none', stroke: '#9be282', 'stroke-width': '2.4', 'stroke-dasharray': '6 4', 'marker-end': 'url(#h3cet-mem-drag-arrow)',
    });
    const dot = svgEl('circle', { r: '4', fill: '#9be282' });
    svg.append(defs, wire, dot);

    const pill = el('div', 'h3cet-mem-drag-pill', 'Drop on any other clip to link memory');
    this.root.classList.add('is-mem-dragging');
    sourceCard.classList.add('is-mem-drag-source');
    this.root.append(svg, pill);

    let hoveredIdx = null;
    let hoveredCard = null;

    const findTargetCard = (evt) => {
      const direct = evt.target?.closest?.('.h3cet-clip-card');
      if (direct && direct.dataset?.clipIndex != null) return direct;
      if (typeof document.elementFromPoint === 'function' && Number.isFinite(evt.clientX) && Number.isFinite(evt.clientY)) {
        const hit = document.elementFromPoint(evt.clientX, evt.clientY)?.closest?.('.h3cet-clip-card');
        if (hit && hit.dataset?.clipIndex != null) return hit;
      }
      if (Number.isFinite(evt.clientX) && Number.isFinite(evt.clientY)) {
        for (const [, entry] of this._videoNodes) {
          if (entry.kind !== 'clip' || !entry.card) continue;
          const cr = entry.card.getBoundingClientRect?.();
          if (cr && cr.width > 0 && cr.height > 0
            && evt.clientX >= cr.left && evt.clientX <= cr.right
            && evt.clientY >= cr.top && evt.clientY <= cr.bottom) {
            return entry.card;
          }
        }
      }
      return null;
    };

    const setHovered = (card) => {
      const nextIdx = card?.dataset?.clipIndex != null ? Number(card.dataset.clipIndex) : null;
      const valid = Number.isInteger(nextIdx) && nextIdx >= 0 && nextIdx < state.boxes.length && nextIdx !== fromIdx;
      const nextCard = valid ? card : null;
      if (hoveredCard && hoveredCard !== nextCard) hoveredCard.classList.remove('is-mem-drop-target');
      hoveredCard = nextCard;
      hoveredIdx = valid ? nextIdx : null;
      if (hoveredCard) hoveredCard.classList.add('is-mem-drop-target');
    };

    const updateWire = (evt) => {
      setHovered(findTargetCard(evt));
      const rootRect = this.root.getBoundingClientRect?.() ?? rRoot;
      let endX = Number.isFinite(evt.clientX) ? (evt.clientX - rootRect.left) : startX + 80;
      let endY = Number.isFinite(evt.clientY) ? (evt.clientY - rootRect.top) : startY + 24;
      if (hoveredCard) {
        const tr = hoveredCard.getBoundingClientRect?.();
        if (tr) {
          endX = (tr.left - rootRect.left) + (tr.width || 160) / 2;
          endY = (tr.top - rootRect.top);
        }
      }
      // Arrow always points from later clip back toward earlier clip, arching cleanly UPWARD over the clip tops
      const reverseArrow = hoveredIdx != null && hoveredIdx > fromIdx;
      const ax0 = reverseArrow ? endX : startX;
      const ay0 = reverseArrow ? endY : startY;
      const ax1 = reverseArrow ? startX : endX;
      const ay1 = reverseArrow ? startY : endY;
      const bend = Math.max(34, Math.min(84, Math.abs(ax1 - ax0) * 0.25 + 30));
      const ctrlY = Math.max(12, Math.min(ay0, ay1) - bend);
      const d = `M ${ax0.toFixed(1)} ${ay0.toFixed(1)} C ${ax0.toFixed(1)} ${ctrlY.toFixed(1)}, ${ax1.toFixed(1)} ${ctrlY.toFixed(1)}, ${ax1.toFixed(1)} ${ay1.toFixed(1)}`;
      wire.setAttribute('d', d);
      dot.setAttribute('cx', ax0.toFixed(1));
      dot.setAttribute('cy', ay0.toFixed(1));
      const rootW = rootRect.width || this.root.clientWidth || 1200;
      const pillX = Math.max(96, Math.min(rootW - 96, (ax0 + ax1) / 2));
      const pillY = Math.max(20, Math.min(ay0, ay1) - bend * 0.62);
      pill.style.left = `${pillX.toFixed(1)}px`;
      pill.style.top = `${pillY.toFixed(1)}px`;
      if (hoveredIdx != null) {
        const earlier = Math.min(fromIdx, hoveredIdx);
        const later = Math.max(fromIdx, hoveredIdx);
        setText(pill, `Clip ${later + 1} ← remembers ← Clip ${earlier + 1}`);
      } else {
        setText(pill, 'Drop on any other clip to link memory');
      }
    };

    const cleanup = () => {
      this._endMemDrag = null;
      this.root.classList.remove('is-mem-dragging');
      sourceCard.classList.remove('is-mem-drag-source');
      hoveredCard?.classList?.remove('is-mem-drop-target');
      svg.remove();
      pill.remove();
      globalThis.window?.removeEventListener?.('pointermove', onMove);
      globalThis.window?.removeEventListener?.('pointerup', onUp);
      globalThis.window?.removeEventListener?.('pointercancel', onCancel);
      globalThis.window?.removeEventListener?.('keydown', onKey);
    };
    const onMove = (evt) => updateWire(evt);
    const onCancel = () => cleanup();
    const onKey = (evt) => {
      if (evt.key === 'Escape') {
        evt.preventDefault();
        evt.stopPropagation();
        cleanup();
      }
    };
    const onUp = (evt) => {
      updateWire(evt);
      const dropIdx = hoveredIdx;
      const dropCard = hoveredCard;
      cleanup();
      this._suppressClickAfterDrag();
      if (dropIdx == null || dropIdx === fromIdx || !dropCard) return;
      const earlierIdx = Math.min(fromIdx, dropIdx);
      const laterIdx = Math.max(fromIdx, dropIdx);
      const connected = this._connected ?? (typeof editor.host?.connected === 'function' ? editor.host.connected() : null);
      this._memConnectPop = buildMemoryConnectPopover({
        state: editor.state,
        earlierIdx,
        laterIdx,
        anchorRect: dropCard.getBoundingClientRect?.() ?? null,
        container: this.root,
        getThumbUrl: (box) => this._resolveThumbUrl(editor.statusOf?.(box)?.thumb, box?.first, connected),
        onApply: (payload) => {
          this._memConnectPop = null;
          if (editor.readOnly?.length || editor.promptDraftsReady?.() === false) return;
          editor.host?.undoStep?.();
          applyMemoryConnection(editor.state, payload);
          this._calmDeselected = false;
          this._selectedBridgeBefore = null;
          if (editor.selected !== payload.laterIdx) editor.select(payload.laterIdx);
          editor.commit();
          editor.host?.undoStep?.();
        },
        onCancel: () => {
          this._memConnectPop = null;
        },
      });
    };

    this._endMemDrag = cleanup;
    updateWire(event);
    globalThis.window?.addEventListener?.('pointermove', onMove);
    globalThis.window?.addEventListener?.('pointerup', onUp);
    globalThis.window?.addEventListener?.('pointercancel', onCancel);
    globalThis.window?.addEventListener?.('keydown', onKey);
  }

  // ==================== INLINE PLAYBACK & TRANSPORT ====================

  _effectivePlaybackRate() {
    const num = Number(this.playbackRate);
    if (this.playbackRate == null || this.playbackRate === '' || !Number.isFinite(num)) return 1;
    return Math.min(4, Math.max(0.25, num));
  }

  _applyVideoPlaybackRate(vid, rate = this._effectivePlaybackRate()) {
    if (!vid) return;
    const clipSpeed = Number.isFinite(vid._h3cClipSpeed) && vid._h3cClipSpeed > 0 ? vid._h3cClipSpeed : 1;
    const effective = clampPlaybackRate(rate * clipSpeed);
    try {
      vid.defaultPlaybackRate = effective;
      vid.playbackRate = effective;
    } catch { /* ignore */ }
  }

  _composerPreviewVideo(before = null) {
    if (!this._composerEl?.querySelector) return null;
    const sel = before ? `[data-bridge-preview-video="${before}"]` : '[data-bridge-preview-video]';
    return this._composerEl.querySelector(sel) ?? null;
  }

  _pauseComposerPreviewVideo() {
    const compVid = this._composerPreviewVideo();
    if (!compVid) return false;
    const wasPlaying = compVid.paused === false && !compVid.ended;
    try { compVid.pause?.(); } catch { /* ignore */ }
    return wasPlaying;
  }

  _hasClipPlayableFile(status) {
    return Boolean(status?.stack?.file || status?.video?.file);
  }

  setPlaybackRate(rate) {
    const next = (rate == null || rate === '' || !Number.isFinite(Number(rate)))
      ? 1
      : Math.min(4, Math.max(0.25, Number(rate)));
    this.playbackRate = next;
    this._inlineShuttleRate = null;
    this._applyVideoPlaybackRate(this._inlineVideoEl, next);
    if (this._inlineReverseStepper?.isRunning?.()) this._inlineReverseStepper.reanchor();
    this._applyVideoPlaybackRate(this._composerPreviewVideo(), next);
    return next;
  }

  shuttleForwardInline(rate = 1) {
    const vid = this.startInlinePlayback();
    if (!vid) return null;
    const targetRate = (rate == null || rate === '' || !Number.isFinite(Number(rate)))
      ? 1
      : Math.min(4, Math.max(0.25, Number(rate)));
    this._applyVideoPlaybackRate(vid, targetRate);
    if (this._inlineVideoEl === vid && this._inlineReverseStepper) {
      this._inlineShuttleRate = targetRate;
      if (this._inlineReverseStepper.isRunning()) {
        this._inlineReverseStepper.reanchor();
      } else {
        this._inlineReverseStepper.start();
      }
    } else {
      this._inlineShuttleRate = null;
      vid.play?.()?.catch?.(() => {});
    }
    return vid;
  }

  isInlinePlaying() {
    if ((this._playingBoxId || this._playingKey) && this._inlineVideoEl) return true;
    const compVid = this._composerPreviewVideo();
    return Boolean(compVid && compVid.paused === false && !compVid.ended);
  }

  hasAnyPlayableClip() {
    const editor = this.editor;
    const boxes = editor?.state?.boxes ?? [];
    if (boxes.some((b) => this._hasClipPlayableFile(editor?.statusOf?.(b))
      || (b.layers ?? []).some((l) => Boolean(editor?.videoStatusOf?.(b, l.id)?.video?.file)))) {
      return true;
    }
    return (editor?.state?.bridges ?? []).some((br) => Boolean(editor?.bridgeStatusOf?.(br.before)?.video?.file));
  }

  _setPlayIcon(btn, playing) {
    if (!btn) return;
    btn.replaceChildren(icon(playing ? 'pause' : 'play'));
    btn.dataset.playing = playing ? '1' : '0';
  }

  _stopInlineVideo() {
    const wasPlaying = Boolean(this._playingBoxId || this._playingKey || this._inlineVideoEl);
    this._inlineShuttleRate = null;
    if (this._inlineReverseStepper) {
      this._inlineReverseStepper.stop();
      this._inlineReverseStepper = null;
    }
    if (this._inlineVideoEl) {
      try { this._inlineVideoEl.pause?.(); } catch { /* ignore */ }
      this._inlineVideoEl.remove?.();
      this._inlineVideoEl = null;
    }
    const key = this._playingKey || this._playingBoxId;
    if (key) {
      const entry = key.startsWith('bridge:')
        ? (this._bridgeNodes.get(this._playingBoxId) ?? this._videoNodes.get(key))
        : this._videoNodes.get(key);
      entry?.card?.classList?.remove('is-playing');
      this._setPlayIcon(entry?.playBtn, false);
      if (this._playingLayerId && entry?.sublayers) {
        const sub = entry.sublayers.find((s) => s.id === this._playingLayerId);
        sub?.el?.classList?.remove('is-playing');
        this._setPlayIcon(sub?.playBtn, false);
      }
    }
    this._playingBoxId = null;
    this._playingKey = null;
    this._playingLayerId = null;
    if (wasPlaying) this.editor?.onPlayheadChange?.(this._playheadFrame);
  }

  toggleSelectedPlayback() {
    if (this.isInlinePlaying()) {
      this.stopInlinePlayback();
      return true;
    }
    if (!this._spans) return false;
    if (this._selectedBridgeBefore) {
      const before = this._selectedBridgeBefore;
      const brEntry = this._bridgeNodes.get(before) ?? null;
      const brSpan = this._spans.bridgeSpans?.[before] ?? brEntry?.descriptor ?? null;
      const brSt = this.editor?.bridgeStatusOf?.(before) ?? null;
      if (brSpan && brEntry && brSt?.video?.file) {
        this._playBridge(brSpan, brEntry.card, brEntry.thumb);
        return true;
      }
      const compVid = this._composerPreviewVideo(before);
      if (compVid) {
        if (compVid.paused !== false) {
          this._applyVideoPlaybackRate(compVid);
          compVid.play?.()?.catch?.(() => {});
        } else compVid.pause?.();
        return true;
      }
      if (brSt?.video?.file) {
        const idx = this.editor.state.boxes.findIndex((b) => b.id === before);
        if (idx >= 0) this.editor.select(idx);
        this._minimizeTo({ view: 'bridge', before });
        return true;
      }
      return false;
    }
    const idx = this._activeClipIndex();
    if (idx == null) return false;
    const box = this.editor?.state?.boxes?.[idx];
    const spanItem = box ? this._spans.boxSpans[box.id] : null;
    const entry = box ? this._videoNodes.get(box.id) : null;
    if (!box || !spanItem || !entry) return false;
    const pickedLayerId = this.editor?.picked ?? null;
    if (pickedLayerId && this.editor?.videoStatusOf?.(box, pickedLayerId)?.video?.file) {
      this._playClip(spanItem, entry.card, entry.thumb, pickedLayerId);
      return true;
    }
    const st = this.editor.statusOf?.(box);
    if (!this._hasClipPlayableFile(st)) return false;
    this._playClip(spanItem, entry.card, entry.thumb);
    return true;
  }

  togglePlaybackAtPlayhead() {
    if (this.isInlinePlaying()) {
      this.stopInlinePlayback();
      return true;
    }
    if (!this._spans?.items?.length) return false;
    if (this._bridgeScrub?.before) {
      const brEntry = this._bridgeNodes.get(this._bridgeScrub.before) ?? null;
      const brSpan = this._spans.bridgeSpans?.[this._bridgeScrub.before] ?? brEntry?.descriptor ?? null;
      const brSt = brSpan ? this.editor?.bridgeStatusOf?.(brSpan.beforeBoxId) : null;
      if (brSpan && brEntry && brSt?.video?.file) {
        this._playBridge(brSpan, brEntry.card, brEntry.thumb);
        return true;
      }
    }
    const ph = Number.isFinite(this._playheadFrame) ? this._playheadFrame : 0;
    const hit = this._spans.items.find((it) => it.kind === 'clip' && ph >= it.baseStartFrame && ph < it.baseEndFrame)
      ?? this._spans.items.find((it) => it.kind === 'clip' && this._hasClipPlayableFile(this.editor?.statusOf?.(it.box)))
      ?? this._spans.items.find((it) => it.kind === 'bridge' && Boolean(this.editor?.bridgeStatusOf?.(it.beforeBoxId)?.video?.file));
    if (!hit) return false;
    if (hit.kind === 'bridge') {
      const brEntry = this._bridgeNodes.get(hit.beforeBoxId);
      const brSt = this.editor?.bridgeStatusOf?.(hit.beforeBoxId);
      if (!brEntry || !brSt?.video?.file) return false;
      this._playBridge(hit, brEntry.card, brEntry.thumb);
      return true;
    }
    const entry = this._videoNodes.get(hit.id);
    if (!entry) return false;
    const st = this.editor?.statusOf?.(hit.box);
    if (!this._hasClipPlayableFile(st)) return false;
    this._playClip(hit, entry.card, entry.thumb);
    return true;
  }

  startInlinePlayback() {
    if ((this._playingBoxId || this._playingKey) && this._inlineVideoEl) return this._inlineVideoEl;
    const openCompVid = this._composerPreviewVideo();
    if (openCompVid && openCompVid.paused === false && !openCompVid.ended) return openCompVid;
    if (!this._spans) return null;
    if (this._selectedBridgeBefore) {
      const before = this._selectedBridgeBefore;
      const brEntry = this._bridgeNodes.get(before) ?? null;
      const brSpan = this._spans.bridgeSpans?.[before] ?? brEntry?.descriptor ?? null;
      const brSt = this.editor?.bridgeStatusOf?.(before) ?? null;
      if (brSpan && brEntry && brSt?.video?.file) {
        this._playBridge(brSpan, brEntry.card, brEntry.thumb);
        return this._inlineVideoEl;
      }
      const compVid = this._composerPreviewVideo(before);
      if (compVid) {
        if (compVid.paused !== false) {
          this._applyVideoPlaybackRate(compVid);
          compVid.play?.()?.catch?.(() => {});
        }
        return compVid;
      }
    }
    const idx = this._activeClipIndex();
    if (idx != null) {
      const box = this.editor?.state?.boxes?.[idx];
      const spanItem = box ? this._spans.boxSpans[box.id] : null;
      const entry = box ? this._videoNodes.get(box.id) : null;
      if (box && spanItem && entry) {
        const pickedLayerId = this.editor?.picked ?? null;
        if (pickedLayerId && this.editor?.videoStatusOf?.(box, pickedLayerId)?.video?.file) {
          this._playClip(spanItem, entry.card, entry.thumb, pickedLayerId);
          return this._inlineVideoEl;
        }
        if (this._hasClipPlayableFile(this.editor?.statusOf?.(box))) {
          this._playClip(spanItem, entry.card, entry.thumb);
          return this._inlineVideoEl;
        }
      }
    }
    if (this.togglePlaybackAtPlayhead()) {
      return this._inlineVideoEl;
    }
    return null;
  }

  _playBridge(spanItem, cardEl = null, thumbEl = null) {
    const editor = this.editor;
    if (!editor || !spanItem) return;
    const before = spanItem.beforeBoxId;
    this._calmDeselected = false;
    if (editor.selected !== spanItem.boxIndex) editor.select(spanItem.boxIndex);
    this._selectedBridgeBefore = before;
    this._updateVisualMemoryAndSelection();

    const brStatus = editor.bridgeStatusOf?.(before);
    const videoFile = brStatus?.video?.file ?? null;
    const entry = this._bridgeNodes.get(before) ?? this._videoNodes.get(spanItem.id);
    const card = cardEl ?? entry?.card;
    const thumb = thumbEl ?? entry?.thumb;
    const playKey = spanItem.id || `bridge:${before}`;

    if (this._playingKey === playKey) {
      this._stopInlineVideo();
      return;
    }
    this._stopInlineVideo();
    if (this._pauseComposerPreviewVideo()) editor.onPlayheadChange?.(this._playheadFrame);

    if (videoFile && thumb && typeof editor.host?.viewUrl === 'function') {
      const vid = el('video');
      vid.src = editor.host.viewUrl(videoFile);
      vid.autoplay = true;
      vid.loop = true;
      vid.playsInline = true;
      vid.preload = 'auto';
      this._applyVideoPlaybackRate(vid);
      vid.style.position = 'absolute';
      vid.style.inset = '0';
      vid.style.zIndex = '2';
      vid.addEventListener('timeupdate', () => {
        if (this._inlineVideoEl !== vid) return;
        const dur = Number.isFinite(vid.duration) && vid.duration > 0 ? vid.duration : spanItem.duration;
        const frac = dur > 0 ? Math.max(0, Math.min(1, (Number(vid.currentTime) || 0) / dur)) : 0;
        if (this._spans?.bridgeSpans?.[before]) {
          this._bridgeScrub = { before, frac };
        }
        this.placePlayhead(spanItem.baseFrame);
      });
      thumb.append(vid);
      vid.play?.()?.catch?.(() => {});
      this._inlineVideoEl = vid;
      this._playingBoxId = before;
      this._playingKey = playKey;
      this._playingLayerId = null;
      card?.classList?.add('is-playing');
      this._setPlayIcon(entry?.playBtn, true);
      editor.onPlayheadChange?.(this._playheadFrame);
    }
  }

  _playClip(spanItem, cardEl = null, thumbEl = null, layerId = null) {
    const editor = this.editor;
    if (!editor || !spanItem) return;
    this._calmDeselected = false;
    this._selectedBridgeBefore = null;
    this._bridgeScrub = null;
    if (editor.selected !== spanItem.index) editor.select(spanItem.index);
    editor.setPlayhead?.(spanItem.baseStartFrame);
    this.root.dispatchEvent(new CustomEvent('h3c-seek', { bubbles: true, detail: { frame: spanItem.baseStartFrame } }));

    const box = spanItem.box;
    const status = layerId ? editor.videoStatusOf?.(box, layerId) : editor.statusOf?.(box);
    const previewTakes = !layerId && this._previewTake?.boxId === box.id ? this._clipTakes(box) : [];
    const previewFile = !layerId && this._previewTake?.boxId === box.id
      ? previewTakes[this._previewTake.index]?.video ?? null
      : null;
    const stackedFile = (!layerId && !previewFile) ? (status?.stack?.file ?? null) : null;
    const isStacked = Boolean(stackedFile);
    const videoFile = previewFile ?? stackedFile ?? status?.video?.file;
    const entry = this._videoNodes.get(box.id);
    const card = cardEl ?? entry?.card;
    const thumb = thumbEl ?? entry?.thumb;

    if (this._playingKey === box.id && (this._playingLayerId ?? null) === (layerId ?? null)) {
      this._stopInlineVideo();
      return;
    }
    this._stopInlineVideo();
    if (this._pauseComposerPreviewVideo()) editor.onPlayheadChange?.(this._playheadFrame);

    if (videoFile && thumb && typeof editor.host?.viewUrl === 'function') {
      const renderedTotal = model.renderedFrames(editor.state, spanItem.index);
      const trimIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
      const trimOut = Number.isInteger(box.trim_out) && box.trim_out < renderedTotal ? box.trim_out : renderedTotal;
      const clipSpd = isStacked ? 1 : model.clipSpeed(box);
      const isReversed = isStacked ? false : model.clipReverse(box);
      const pitchPreserve = (isStacked || box.freeze) ? true : model.clipAudioPitchPreserve(box);
      const visibleCount = Math.max(1, model.visibleFrames(editor.state, spanItem.index));
      const stackHeadHandle = isStacked ? Math.max(0, Math.trunc(Number(status?.stack?.head_handle_frames) || 0)) : 0;
      const stackTailHandle = isStacked ? Math.max(0, Math.trunc(Number(status?.stack?.tail_handle_frames) || 0)) : 0;
      const trimInSec = isStacked ? stackHeadHandle / model.FPS : trimIn / model.FPS;
      const trimOutSec = isStacked ? (stackHeadHandle + visibleCount) / model.FPS : trimOut / model.FPS;
      const isTrimmed = isStacked
        ? (stackHeadHandle > 0 || stackTailHandle > 0)
        : (trimIn > 0 || trimOut < renderedTotal);

      const vid = el('video');
      vid.src = editor.host.viewUrl(videoFile);
      vid.autoplay = !isReversed;
      vid.loop = !isTrimmed && !isReversed;
      vid.playsInline = true;
      vid.preload = 'auto';
      vid._h3cClipSpeed = clipSpd;
      if (isStacked) vid.dataset.stacked = '1';
      this._applyVideoPlaybackRate(vid);
      applyVideoPitchPreserve(vid, pitchPreserve);
      vid.style.position = 'absolute';
      vid.style.inset = '0';
      vid.style.zIndex = '2';

      const syncInlinePlayhead = (curSec) => {
        const mapped = sourceSecondsToTimelineFrame(curSec, {
          startFrame: spanItem.baseStartFrame,
          visibleCount,
          trimIn,
          trimOut,
          speed: clipSpd,
          reverse: isReversed,
          stacked: isStacked,
          headHandle: stackHeadHandle,
          fps: model.FPS,
        });
        const nextFrame = Math.min(spanItem.baseEndFrame, Math.round(mapped));
        if (nextFrame !== this._playheadFrame) editor.setPlayhead?.(nextFrame);
      };

      if (isReversed) {
        const startReverse = () => {
          if (this._inlineVideoEl !== vid) return;
          this._inlineReverseStepper?.start?.(trimOutSec);
        };
        this._inlineReverseStepper = createReverseVideoStepper(vid, {
          startSec: trimInSec,
          endSec: trimOutSec,
          getRate: () => {
            const transport = Number.isFinite(this._inlineShuttleRate) && this._inlineShuttleRate > 0
              ? this._inlineShuttleRate
              : this._effectivePlaybackRate();
            return clampPlaybackRate(transport * clipSpd);
          },
          fps: model.FPS,
          loop: true,
          isActive: () => this._inlineVideoEl === vid && vid.isConnected !== false,
          onFrame: (curSec) => syncInlinePlayhead(curSec),
        });
        thumb.append(vid);
        this._inlineVideoEl = vid;
        if ((vid.readyState ?? 0) >= 1 || vid.readyState === undefined) startReverse();
        else vid.addEventListener('loadedmetadata', startReverse, { once: true });
      } else {
        if (trimInSec > 0) {
          const seekStart = () => { try { vid.currentTime = trimInSec; } catch { /* ignore */ } };
          if ((vid.readyState ?? 0) >= 1) seekStart();
          else vid.addEventListener('loadedmetadata', seekStart, { once: true });
        }
        vid.addEventListener('timeupdate', () => {
          if (this._inlineVideoEl !== vid) return;
          const cur = Number(vid.currentTime) || 0;
          if (isTrimmed && cur >= trimOutSec - 0.01) {
            try { vid.currentTime = trimInSec; } catch { /* ignore */ }
            vid.play?.()?.catch?.(() => {});
            editor.setPlayhead?.(spanItem.baseStartFrame);
            return;
          }
          syncInlinePlayhead(cur);
        });
        if (isTrimmed) {
          vid.addEventListener('ended', () => {
            if (this._inlineVideoEl !== vid) return;
            try { vid.currentTime = trimInSec; } catch { /* ignore */ }
            vid.play?.()?.catch?.(() => {});
          });
        }
        thumb.append(vid);
        vid.play?.()?.catch?.(() => {});
        this._inlineVideoEl = vid;
      }
      this._playingBoxId = box.id;
      this._playingKey = box.id;
      this._playingLayerId = layerId ?? null;
      card?.classList?.add('is-playing');
      if (layerId) {
        const sub = entry?.sublayers?.find((s) => s.id === layerId);
        sub?.el?.classList?.add('is-playing');
        this._setPlayIcon(sub?.playBtn, true);
      } else {
        this._setPlayIcon(entry?.playBtn, true);
      }
      editor.onPlayheadChange?.(this._playheadFrame);
    }

    this.root.dispatchEvent(new CustomEvent('h3c-play-region', {
      bubbles: true,
      detail: {
        start: Number((spanItem.startFrame / model.FPS).toFixed(3)),
        end: Number((spanItem.endFrame / model.FPS).toFixed(3)),
        inline: true,
      },
    }));
  }

  _minimizeTo(detail = {}) {
    this.root.dispatchEvent(new CustomEvent('h3c-minimize-expanded', { bubbles: true, detail }));
  }

  _scrubStart(event) {
    if (event.button !== 0 || !this._layout) return;
    event.preventDefault();
    this._endScrub?.({ commit: false });
    const cachedRect = this.rulerTrack.getBoundingClientRect?.() ?? { left: 0 };
    let rafHandle = null;
    let pendingInfo = null;
    let lastInfo = null;
    let ended = false;
    const detailFor = (info, scrubbing) => (info.bridgeBefore
      ? { frame: info.frame, sec: info.sec, bridgeBefore: info.bridgeBefore, bridgeFrac: info.bridgeFrac, scrubbing }
      : { frame: info.frame, scrubbing });
    const dispatchSeek = (info, scrubbing) => {
      this.root.dispatchEvent(new CustomEvent('h3c-seek', {
        bubbles: true,
        detail: detailFor(info, scrubbing),
      }));
    };
    const updatePlayheadFromEvent = (evt) => {
      const info = this._trackXToSeekInfo(evt.clientX - cachedRect.left);
      this._bridgeScrub = info.bridgeBefore ? { before: info.bridgeBefore, frac: info.bridgeFrac } : null;
      this.editor?.setPlayhead?.(info.frame);
      this.placePlayhead(info.frame);
      lastInfo = info;
      return info;
    };
    const initialInfo = updatePlayheadFromEvent(event);
    dispatchSeek(initialInfo, true);
    const move = (evt) => {
      if (ended) return;
      pendingInfo = updatePlayheadFromEvent(evt);
      if (!rafHandle) {
        rafHandle = scheduleScrubRaf(() => {
          rafHandle = null;
          if (ended || !pendingInfo) return;
          const info = pendingInfo;
          pendingInfo = null;
          dispatchSeek(info, true);
        });
      }
    };
    const finish = (evt, { commit = true } = {}) => {
      if (ended) return;
      ended = true;
      if (rafHandle) {
        cancelScrubRaf(rafHandle);
        rafHandle = null;
      }
      pendingInfo = null;
      this._endScrub = null;
      globalThis.window?.removeEventListener?.('pointermove', move);
      globalThis.window?.removeEventListener?.('pointerup', end);
      globalThis.window?.removeEventListener?.('pointercancel', end);
      if (commit) {
        const finalInfo = Number.isFinite(evt?.clientX) ? updatePlayheadFromEvent(evt) : lastInfo;
        if (finalInfo) dispatchSeek(finalInfo, false);
      }
    };
    const end = (evt) => finish(evt, { commit: true });
    this._endScrub = (opts) => finish(null, opts ?? { commit: false });
    globalThis.window?.addEventListener?.('pointermove', move);
    globalThis.window?.addEventListener?.('pointerup', end);
    globalThis.window?.addEventListener?.('pointercancel', end);
  }

  placePlayhead(frame) {
    const prev = this._playheadFrame;
    this._playheadFrame = frame;
    if (this._bridgeScrub && prev != null && frame !== prev) {
      const brSpan = this._spans?.bridgeSpans?.[this._bridgeScrub.before];
      if (!brSpan || frame !== brSpan.baseFrame) this._bridgeScrub = null;
    }
    if (!this.active) return;
    this.viewportEl.dataset.playhead = frame == null ? '' : String(frame);
    const show = frame != null && Number.isFinite(Number(frame)) && Boolean(this._layout);
    this.playheadEl.hidden = !show;
    if (this.playheadCap) this.playheadCap.hidden = !show;
    if (!show) return;
    let trackX = this._baseFrameToTrackX(Number(frame));
    if (this._bridgeScrub?.before && this._spans?.bridgeSpans?.[this._bridgeScrub.before]) {
      const brSpan = this._spans.bridgeSpans[this._bridgeScrub.before];
      const g = this._layout?.geom?.[brSpan.id];
      if (g) trackX = TRACK_PAD_X + g.x + this._bridgeScrub.frac * g.w;
    }
    this.playheadEl.style.left = `${RAIL_WIDTH + trackX}px`;
    if (this.playheadCap) this.playheadCap.style.left = `${trackX}px`;
    this._syncAudioLaneKfButtons();
    this.editor?.audioLanes?.syncPlayheadState?.();
  }

  _closeSubPopover(opts = {}) {
    const current = this._activePopover;
    if (!current) return false;
    this._activePopover = null;
    if (typeof current.close === 'function') current.close(opts);
    else if (typeof current.remove === 'function') current.remove();
    else if (current.el) current.el.hidden = true;
    return true;
  }

  openRoughCutAdvisor({ opener = null } = {}) {
    const editor = this.editor;
    if (!editor || !(editor.state?.boxes?.length > 0)) return null;
    this._stopInlineVideo();
    this._closeSubPopover();
    if (typeof editor.openRoughCutAdvisor === 'function') {
      return editor.openRoughCutAdvisor({ dispatcher: this.root, opener });
    }
    this._closeRoughCutModal?.();
    const promise = openRoughCutAdvisorModal({
      editor,
      dispatcher: this.root,
      opener,
      onOpen: (closeFn) => { this._closeRoughCutModal = closeFn; },
    });
    promise.finally?.(() => {
      this._closeRoughCutModal = null;
    });
    return promise;
  }

  // Escape hierarchy: connect popover -> sub-popover -> presets popover -> floating composer -> return false (Studio handles docked drawers & Escape).
  closePopover() {
    if (this._closeMemConnectPopover()) return true;
    if (this._closeSubPopover({ restoreFocus: true })) return true;
    if (this._composerPresetsBar?._open) {
      this._composerPresetsBar.close({ restoreFocus: true });
      return true;
    }
    if (this.closeComposer()) return true;
    return false;
  }

  destroy() {
    this._closeRoughCutModal?.();
    this.editor?._closeRoughCutModal?.();
    this._closeRoughCutModal = null;
    this._endScrub?.();
    this._endDrag?.();
    this._endComposerDrag?.();
    this._endMemDrag?.();
    if (this._suppressClickTimer != null) {
      clearTimeout(this._suppressClickTimer);
      this._suppressClickTimer = null;
    }
    this._suppressNextDocClick = false;
    this._suppressNextEdgeClick = false;
    this._stopInlineVideo();
    this._hideLiveHover(true);
    this._liveHoverEl?.remove?.();
    this._liveHoverEl = null;
    this._liveHoverRefs = null;
    this._detachLiveCardOverlay();
    this._livePreview = null;
    this._previewTake = null;
    this._composerAdvancedPins.clear();
    this._dialogueMinRows.clear();
    this._audioLoading.clear();
    this._ro?.disconnect?.();
    this._ro = null;
    document.removeEventListener?.('click', this._onDocClick);
    globalThis.window?.removeEventListener?.('resize', this._onWinResize);
    this.editor?.takes?.root?.removeEventListener?.('h3c-takes-listed', this._onTakesListed);
    this._closeMemConnectPopover();
    this._closeSubPopover();
    this.closeComposer();
    this._composerPresetsBar?.destroy?.();
    this._composerPresetsBar = null;
    this.closeBulkDrawer({ restoreFocus: false });
    if (this.editor?.bulkInspector) {
      this.editor.bulkInspector.onClose = null;
      this.editor.bulkInspector.mountDrawer(this.editor.bulkInspector.compactHost ?? this.editor.panelEl);
    }
    this.active = false;
    this.root.hidden = true;
  }
}
