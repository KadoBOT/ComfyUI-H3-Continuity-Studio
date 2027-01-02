import * as tracks from './h3c_tracks.mjs?v=9ff01949afc2';
import {FEATURE as SCENE_MAP_FEATURE, normalizeSceneMap} from './h3c_scene_maps.mjs?v=69176f7fd7d2';
import {reconcileSceneAnchors} from './h3c_still_scene.mjs?v=0906bb5de9d7';
// H3 Timeline editor model: the timeline JSON, lengths on the H3 frame grid, edits, and the rules that
// decide how a box runs. Mirrors h3_continuity/timeline.py.
import {parseJSON, stringifyJSON, seedValue} from './h3c_project.mjs?v=13b1a5354f5a';
import {imageDescriptionPrompt, imageDescriptionSource} from './h3c_image_descriptions.mjs?v=5f858b2b6a5a';
import {acceptedGuideFrames} from './h3c_shot_preview.mjs?v=8d5e03757ae6';
import {AUDIO_WINDOWS_FEATURE, THROUGH_BRIDGES_FEATURE, pruneWindows, resolveWindows, splitWindows, audioSourceLocked, sourceOrigin} from './h3c_audio_windows.mjs?v=4a4a6c17f938';
import {LAYER_FIELDS, SWAPS_DONT_FIT, clampSwitch, hasLayers, layerIds, switchFits} from './h3c_layers.mjs?v=8d5e03757ae6';
import {FEATURE as STRUCTURED_PROMPTS_TOKEN, normalizePromptSpec, compilePromptSpec, canCombineMovements} from './h3c_prompt_spec.mjs?v=14ec68931b6a';
import {normalizeVisualBoxes, rebaseVisualBoxesForRange} from './h3c_stage_annotations.mjs?v=84af68d3bbc0';
import {CACHED_REF_COPY, CONTINUITY_PROMPT_COPY} from './h3c_copy.mjs?v=57ebc74834cd';
import {
  DEFAULT_COLOR_GRADE,
  cloneDefaultColorGrade,
  normalizeColorGrade,
  isColorGradeActive,
  normalizeLookLut,
  isLookLutActive,
} from './h3c_color_grade.mjs?v=97d2bdafdae5';
export { DEFAULT_COLOR_GRADE, normalizeColorGrade, isColorGradeActive, normalizeLookLut, isLookLutActive };
export const FPS = 24;
export const AUDIO_TICKS_PER_SECOND = 40;
export const MAX_FRAMES = 362;
export const IMPORTED_MAX_FRAMES = 144000;
export const GRID = 17;
export const GRID_BASE = 5;
export const MAX_PATCH_FADE = 12;
export const MAX_MASK_FEATHER_PX = 128;
export const MAX_MASK_DILATION_PX = 128;
export const MIN_CLIP_SPEED = 0.25;
export const MAX_CLIP_SPEED = 4.0;
export const DEFAULT_CLIP_SPEED = 1.0;
export const CLIP_SPEED_PRESETS = Object.freeze([0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 4]);
export const DEFAULT_GENERATED = 192;
export const MAX_REF_IMAGES = 9;
export const MAX_REF_AUDIOS = 3;
export const BRIDGE_FRAMES = [12, 29, 46];
export const FLF2VA_BRIDGE_PRESETS = [20, 37, 54, 71, 88];
export const EDIT_BRIDGE_PRESETS = [12, 29, 46, 63, 80, 97, 114];
export const BRIDGE_MIN_FRAMES = 10;
export const BRIDGE_MAX_FRAMES = 120;
export const BRIDGE_MODES = ['insert', 'flf2va', 'edit', 'replace'];
export const BRIDGE_SEAM_MODES = ['auto', 'motion_blur', 'rack_focus', 'foreground_pass'];
export const BRIDGE_AUDIO_MODES = ['keep_original', 'regenerate'];
export const PATCH_KINDS = ['ai_chunk', 'take', 'audio_patch', 'keyframe_chunk'];
export const EXIT_MODES = ['keep_ending', 'continue_to_end'];
export const VISUAL_AUDIO_MODES = ['keep_original', 'regenerate'];
export const AUDIO_PATCH_MODES = ['mute', 'duck', 'ai_audio_only'];
export const REF_MODES = ['video_ref', 'no_video_ref'];
export const SEED_MODES = ['fixed', 'randomize'];
export const DEFAULT_MARKER_COLOR = '#4EA1F3';
export const MARKER_COLORS = Object.freeze([
  Object.freeze({ color: '#4EA1F3', name: 'Blue' }),
  Object.freeze({ color: '#4FD1C5', name: 'Cyan' }),
  Object.freeze({ color: '#52C48A', name: 'Green' }),
  Object.freeze({ color: '#F0C674', name: 'Yellow' }),
  Object.freeze({ color: '#E0605A', name: 'Red' }),
  Object.freeze({ color: '#E879A8', name: 'Pink' }),
  Object.freeze({ color: '#A78BFA', name: 'Purple' }),
  Object.freeze({ color: '#E5A97C', name: 'Sand' }),
]);
export const CLIP_COLORS = MARKER_COLORS;
const CLIP_COLOR_RE = /^#[0-9A-Fa-f]{6}$/;
const CLIP_COLOR_NAMES = new Map(MARKER_COLORS.map((preset) => [preset.color.toUpperCase(), preset.name]));

export function normalizeClipColor(raw) {
  if (typeof raw !== 'string') return '';
  const cleaned = raw.trim();
  if (!cleaned || !CLIP_COLOR_RE.test(cleaned)) return '';
  return cleaned.toUpperCase();
}

export function clipColor(box) {
  return normalizeClipColor(box?.color);
}

export function clipColorName(raw) {
  const norm = normalizeClipColor(raw);
  if (!norm) return '';
  return CLIP_COLOR_NAMES.get(norm) ?? norm;
}

export function setClipColor(state, indexOrIndices, color) {
  const indices = Array.isArray(indexOrIndices) ? indexOrIndices : [indexOrIndices];
  const wantsClear = color == null || (typeof color === 'string' && color.trim() === '');
  const norm = wantsClear ? '' : normalizeClipColor(color);
  if (!wantsClear && !norm) return { changed: false, color: '' };
  let changed = false;
  for (const idx of indices) {
    const box = state?.boxes?.[idx];
    if (!box) continue;
    const prev = clipColor(box);
    if (prev === norm && (norm ? box.color === norm : !Object.hasOwn(box, 'color'))) continue;
    if (norm) box.color = norm;
    else delete box.color;
    changed = true;
  }
  return { changed, color: norm };
}
const MENTION = /(?<![\w@])@(image|audio|video_audio|video)(\d+)(?!\w)/gi;
const IMAGE_SLOT = /^@?image(\d+)$/i;
const FILE_WIDGETS = { LoadImage: 'image', LoadImageOutput: 'image', LoadAudio: 'audio' };
const FILE_ANNOTATION = /(?:^|\s)\[(input|output|temp)\]$/;

export function isFresh(state, index, trackIndex = null) {
  return !!state.boxes[index]?.cut || (tracks.enabled(state) ? tracks.previousIndex(state,index,false,trackIndex)===null : index===0);
}

// Index of the adjacent same-track clip that continues box `index`, or null when `index` ends at a cut, gap, or the timeline end.
export function continuingFollower(state, index, trackIndex = null) {
  const after = tracks.followingIndex(state, index, trackIndex);
  return after !== null && !isFresh(state, after, trackIndex) ? after : null;
}

// Index of the first clip in timeline playback order, or null when the timeline has no clips.
// Linear: 0. Tracks: highest-priority clip covering frame 0, or earliest start.
export function firstClipIndex(state, trackIndex = null) {
  const boxes = state?.boxes;
  if (!Array.isArray(boxes) || !boxes.length) return null;
  if (!tracks.enabled(state)) return 0;
  const ti = trackIndex?.trackIndex ?? trackIndex;
  const spans = ti?.placements ?? tracks.placements(state, (item, i) => visibleFrames(state, i));
  const priority = new Map((state.tracks ?? []).map((t, i) => [t.id, i]));
  const coveringZero = [];
  for (let i = 0; i < spans.length; i++) {
    if (spans[i].start <= 0 && spans[i].end > 0) coveringZero.push(i);
  }
  const pickHighest = (indices) => {
    let best = indices[0];
    let bestPrio = priority.get(spans[best].track) ?? -1;
    for (let k = 1; k < indices.length; k++) {
      const idx = indices[k];
      const prio = priority.get(spans[idx].track) ?? -1;
      if (prio > bestPrio || (prio === bestPrio && idx > best)) {
        best = idx;
        bestPrio = prio;
      }
    }
    return best;
  };
  if (coveringZero.length) return pickHighest(coveringZero);
  let minStart = Infinity;
  for (const p of spans) if (p.start < minStart) minStart = p.start;
  const earliest = [];
  for (let i = 0; i < spans.length; i++) {
    if (spans[i].start === minStart) earliest.push(i);
  }
  const positive = earliest.filter((i) => spans[i].end > spans[i].start);
  return pickHighest(positive.length ? positive : earliest);
}

// Index of the last clip in timeline playback order, or null when the timeline has no clips.
// Linear: boxes.length - 1. Tracks: highest-priority clip ending at max(end) with no continuing follower.
export function lastClipIndex(state, trackIndex = null) {
  const boxes = state?.boxes;
  if (!Array.isArray(boxes) || !boxes.length) return null;
  if (!tracks.enabled(state)) return boxes.length - 1;
  const ti = trackIndex?.trackIndex ?? trackIndex ?? tracks.buildIndex(state, (item, i, idx) => visibleFrames(state, i, idx));
  const spans = ti.placements;
  let maxEnd = -Infinity;
  for (const p of spans) if (p.end > maxEnd) maxEnd = p.end;
  const priority = new Map((state.tracks ?? []).map((t, i) => [t.id, i]));
  const atEnd = [];
  for (let i = 0; i < spans.length; i++) {
    if (spans[i].end === maxEnd) atEnd.push(i);
  }
  const terminal = atEnd.filter((i) => continuingFollower(state, i, ti) === null);
  if (!terminal.length) return null;
  let best = terminal[0];
  let bestPrio = priority.get(spans[best].track) ?? -1;
  for (let k = 1; k < terminal.length; k++) {
    const idx = terminal[k];
    const prio = priority.get(spans[idx].track) ?? -1;
    if (prio > bestPrio || (prio === bestPrio && idx > best)) {
      best = idx;
      bestPrio = prio;
    }
  }
  return best;
}

export function isLastClip(state, index, trackIndex = null) {
  const last = lastClipIndex(state, trackIndex);
  return last !== null && index === last;
}

export function loopDisallowedReason(state, index) {
  const box = state?.boxes?.[index];
  if (!box) return 'Clip not found.';
  if (box.imported === true) return 'Loop to start is unavailable on imported video clips.';
  if (box.freeze) return 'Loop to start is unavailable on freeze-frame clips.';
  if (box.layers?.length) return 'Loop to start is unavailable on clips with multiple video layers.';
  return '';
}

export function isLoopClosing(state, index, trackIndex = null) {
  const box = state?.boxes?.[index];
  if (!box || box.loop_to_start !== true) return false;
  if (!isLastClip(state, index, trackIndex)) return false;
  return !loopDisallowedReason(state, index);
}

export function isLoopEnabled(state, trackIndex = null) {
  const last = lastClipIndex(state, trackIndex);
  return last !== null && isLoopClosing(state, last, trackIndex);
}

export function isLoopTrimActive(state, trackIndex = null) {
  const last = lastClipIndex(state, trackIndex);
  if (last === null || !isLoopClosing(state, last, trackIndex)) return false;
  const box = state.boxes[last];
  const rendered = renderedFrames(state, last, trackIndex);
  if (Number.isInteger(box.trim_out) && box.trim_out < rendered) return false;
  if (clipReverse(box)) return false;
  if (clipDisabled(box)) return false;
  const visible = visibleFrames(state, last, trackIndex);
  if (visible < 1) return false;
  return totalFrames(state, trackIndex) > 1;
}

export function clearNonLastLoop(state, trackIndex = null) {
  const boxes = state?.boxes;
  if (!Array.isArray(boxes)) return;
  const last = lastClipIndex(state, trackIndex);
  for (let i = 0; i < boxes.length; i++) {
    const box = boxes[i];
    if (!box) continue;
    if (box.loop_to_start === false || (box.loop_to_start && i !== last)) {
      delete box.loop_to_start;
    }
  }
}

// When the next connected clip continues `index`, or when `index` is the looped last clip,
// `index`'s own Last frame is disabled (preserved on disk, never deleted) and its effective
// last frame resolves from the linked First frame.
export function isLastFrameDisabled(state, index, trackIndex = null) {
  return continuingFollower(state, index, trackIndex) !== null || isLoopClosing(state, index, trackIndex);
}

export function isImported(state, index) {
  return state?.boxes?.[index]?.imported === true;
}

// The Timeline's most generated frames: its own max_frames (a long Timeline), else the default 362.
export function maxFrames(state) {
  return Number.isInteger(state?.max_frames) ? state.max_frames : MAX_FRAMES;
}

export function limits(fresh, context, most = MAX_FRAMES) {
  return fresh ? { min: 22, max: most } : { min: GRID, max: most - context };
}

// For a length the user is choosing: the nearest grid length, within the limits.
export function snapFrames(frames, fresh, context, limit = MAX_FRAMES) {
  const offset = fresh ? 5 : 0;
  const value = Number.isFinite(Number(frames)) && frames !== null ? Number(frames) : DEFAULT_GENERATED;
  const steps = Math.max(1, Math.round((value - offset) / GRID));
  const most = Math.floor((limits(fresh, context, limit).max - offset) / GRID);
  return GRID * Math.min(steps, most) + offset;
}

// The frames a box plays, as timeline.played_frames: an exact box its own, else the nearest grid length. Never clamped:
// a saved length is the author's, so a box over the limit stays as it is and its problem says so.
export function playedFrames(frames, exact, fresh) {
  if (exact) return Math.max(1, Math.round(Number(frames) || 0));
  const offset = fresh ? 5 : 0;
  return GRID * Math.max(1, Math.round((Number(frames) - offset) / GRID)) + offset;
}

export function defaultFrames(fresh, context) {
  return snapFrames(fresh ? DEFAULT_GENERATED : DEFAULT_GENERATED - context, fresh, context);
}

// An exact box plays exactly its frames; H3 generates the smallest grid length that holds them, as in timeline.py.
export function generatedFrames(frames, fresh) {
  const offset = fresh ? 5 : 0;
  return GRID * Math.max(1, Math.ceil((frames - offset) / GRID)) + offset;
}

export function fitExact(frames, fresh, context, limit = MAX_FRAMES) {
  return Math.min(Math.max(1, Math.round(Number(frames) || 0)), limits(fresh, context, limit).max);
}

export function droppedFrames(state, index, trackIndex = null) {
  const box = state.boxes[index];
  if (!box || box.imported === true) return 0;
  const ti = trackIndex?.trackIndex ?? trackIndex;
  return box.exact ? generatedFrames(box.frames, isFresh(state, index, ti)) - box.frames : 0;
}

// The full rendered/base length of box `index` before non-destructive trim_in/trim_out.
export function renderedFrames(state, index, trackIndex = null) {
  const box = state?.boxes?.[index];
  if (!box) return 0;
  if (box.freeze && Number.isInteger(box.freeze.frames) && box.freeze.frames > 0) return box.freeze.frames;
  if (!Number.isFinite(Number(box.frames)) || box.frames === null) return 0;
  const ti = trackIndex?.trackIndex ?? trackIndex;
  return playedFrames(box.frames, box.exact || box.imported === true, isFresh(state, index, ti));
}

export function clipSpeed(box) {
  if (!box || box.freeze) return DEFAULT_CLIP_SPEED;
  const raw = box.speed;
  if (typeof raw !== 'number' || !Number.isFinite(raw) || raw < MIN_CLIP_SPEED || raw > MAX_CLIP_SPEED) {
    return DEFAULT_CLIP_SPEED;
  }
  return raw;
}

export function clipReverse(box) {
  if (!box || box.freeze) return false;
  return box.reverse === true;
}

export function clipAudioPitchPreserve(box) {
  return box?.audio_pitch_preserve !== false;
}

export function clipDisabled(box) {
  return box?.disabled === true;
}

export function normalizeCropX(value) {
  if (value == null || value === '' || typeof value === 'boolean') return 0;
  const num = Number(value);
  if (!Number.isFinite(num)) return 0;
  const clamped = Math.max(-1, Math.min(1, num));
  return Math.abs(clamped) < 1e-6 ? 0 : Math.round(clamped * 10000) / 10000;
}

export function clipCropX(box) {
  return normalizeCropX(box?.crop_x);
}

export function setClipCropX(state, indexOrIndices, cropX) {
  const indices = Array.isArray(indexOrIndices) ? indexOrIndices : [indexOrIndices];
  const next = normalizeCropX(cropX);
  let changed = false;
  for (const idx of indices) {
    const box = state?.boxes?.[idx];
    if (!box) continue;
    const prev = clipCropX(box);
    if (prev === next) continue;
    if (next !== 0) box.crop_x = next;
    else delete box.crop_x;
    changed = true;
  }
  return { changed, crop_x: next };
}

export function setClipDisabled(state, indexOrIndices, disabled) {
  const indices = Array.isArray(indexOrIndices) ? indexOrIndices : [indexOrIndices];
  const want = Boolean(disabled);
  let changed = false;
  for (const idx of indices) {
    const box = state?.boxes?.[idx];
    if (!box) continue;
    const was = box.disabled === true;
    if (want === was) continue;
    if (want) box.disabled = true;
    else delete box.disabled;
    changed = true;
  }
  return { changed, disabled: want };
}

export function isClipRetimed(box) {
  if (!box || box.freeze) return false;
  return clipSpeed(box) !== DEFAULT_CLIP_SPEED || clipReverse(box);
}

export function formatRetimeBadge(box) {
  if (!isClipRetimed(box)) return '';
  const speed = clipSpeed(box);
  const rev = clipReverse(box);
  const speedStr = speed !== 1 ? `${Number(speed.toFixed(2))}×` : '';
  if (rev && speedStr) return `↺ ${speedStr}`;
  if (rev) return '↺ Rev';
  return speedStr;
}

export function retimedFrames(trimmedFrames, speed = DEFAULT_CLIP_SPEED) {
  if (trimmedFrames <= 0) return 0;
  const rate = Number(speed);
  if (!Number.isFinite(rate) || rate === 1) return Math.trunc(trimmedFrames);
  return Math.max(1, Math.floor(trimmedFrames / rate + 0.5));
}

// The frames box `index` visibly plays after non-destructive trim_in/trim_out, speed retiming, or freeze hold, mirroring timeline.visible_frames.
export function visibleFrames(state, index, trackIndex = null) {
  const box = state?.boxes?.[index];
  if (!box) return 0;
  const rendered = renderedFrames(state, index, trackIndex);
  const trimIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const trimOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
  const trimmed = Math.max(0, trimOut - trimIn);
  if (box.freeze) return trimmed;
  return retimedFrames(trimmed, clipSpeed(box));
}

function hasTrimOutOrPatches(state, index) {
  const box = state?.boxes?.[index];
  if (!box) return false;
  const rendered = renderedFrames(state, index);
  const hasTrimOut = Number.isInteger(box.trim_out) && box.trim_out < rendered;
  return hasTrimOut || (Array.isArray(box.patches) && box.patches.length > 0);
}

export function hasRenderableClipEdits(state, index, trackIndex = null) {
  const box = state?.boxes?.[index];
  if (!box) return false;
  if (box.imported === true) return true;
  if (box.freeze) return true;
  if (isClipRetimed(box) || box.audio_pitch_preserve === false) return true;
  if (typeof box.source_take === 'string' && box.source_take.trim()) return true;
  if (typeof box.audio_source_take === 'string' && box.audio_source_take.trim()) return true;
  const rendered = renderedFrames(state, index, trackIndex);
  const hasTrimIn = Number.isInteger(box.trim_in) && box.trim_in > 0;
  const hasTrimOut = Number.isInteger(box.trim_out) && box.trim_out < rendered;
  return hasTrimIn || hasTrimOut;
}

function rebaseKeyframeGuides(patchCopy, keepIn, keepOut, shift = 0, { downgradeIfEmpty = false, fallbackGuideFrame = null, mapFrame = null } = {}) {
  const mapFn = typeof mapFrame === 'function' ? mapFrame : null;
  const mapGuide = (frame) => (mapFn ? mapFn(frame) : frame - shift);
  const downgradeToAiChunk = () => {
    patchCopy.kind = 'ai_chunk';
    patchCopy.keyframe_image = null;
    delete patchCopy.guide_frame;
    delete patchCopy.guide_image;
    if (Array.isArray(patchCopy.keyframe_guides)) patchCopy.keyframe_guides = [];
  };
  if (Array.isArray(patchCopy.keyframe_guides)) {
    const kept = [];
    const seen = new Set();
    for (const entry of patchCopy.keyframe_guides) {
      if (!record(entry) || !Number.isInteger(entry.frame)) continue;
      if (entry.frame >= keepIn && entry.frame < keepOut) {
        const nextFrame = mapGuide(entry.frame);
        if (seen.has(nextFrame)) continue;
        seen.add(nextFrame);
        kept.push({ ...structuredClone(entry), frame: nextFrame });
      }
    }
    kept.sort((a, b) => a.frame - b.frame);
    patchCopy.keyframe_guides = kept;
    if (kept.length) {
      patchCopy.guide_frame = kept[0].frame;
      patchCopy.keyframe_image = kept[0].image ? structuredClone(kept[0].image) : null;
    } else if (downgradeIfEmpty && patchCopy.kind === 'keyframe_chunk') {
      downgradeToAiChunk();
    } else {
      delete patchCopy.guide_frame;
      patchCopy.keyframe_image = null;
    }
  } else if (patchCopy.kind === 'keyframe_chunk') {
    const effectiveGuide = patchCopy.guide_frame ?? fallbackGuideFrame ?? patchCopy.in_frame;
    if (effectiveGuide != null && effectiveGuide >= keepIn && effectiveGuide < keepOut) {
      patchCopy.guide_frame = mapGuide(effectiveGuide);
    } else if (downgradeIfEmpty) {
      downgradeToAiChunk();
    } else {
      delete patchCopy.guide_frame;
      patchCopy.keyframe_image = null;
    }
  } else if (patchCopy.guide_frame != null) {
    if (patchCopy.guide_frame >= keepIn && patchCopy.guide_frame < keepOut) {
      patchCopy.guide_frame = mapGuide(patchCopy.guide_frame);
    } else {
      delete patchCopy.guide_frame;
    }
  }
}

function sameSpatialMaskFile(a, b) {
  if (!record(a) || !record(b)) return false;
  return a.filename === b.filename
    && (a.subfolder ?? '') === (b.subfolder ?? '')
    && (a.type ?? 'output') === (b.type ?? 'output');
}

export function rebaseSpatialMaskKeyframes(patchCopy, keepIn, keepOut, shift = 0, { mapFrame = null, reverse = false } = {}) {
  if (!record(patchCopy?.spatial_mask)) return;
  const mask = patchCopy.spatial_mask;
  if (!Array.isArray(mask.keyframes) || !mask.keyframes.length) return;
  if (!Number.isInteger(keepIn) || !Number.isInteger(keepOut) || keepOut <= keepIn) return;

  const origKfs = mask.keyframes
    .filter((kf) => record(kf) && Number.isInteger(kf.frame))
    .sort((a, b) => a.frame - b.frame);
  const nextMask = structuredClone(mask);
  if (!origKfs.length) {
    delete nextMask.keyframes;
    patchCopy.spatial_mask = nextMask;
    return;
  }

  const mapFn = typeof mapFrame === 'function' ? mapFrame : null;
  const lastKeepFrame = keepOut - 1;
  const isReversed = Boolean(reverse) || (
    mapFn !== null && lastKeepFrame > keepIn && mapFn(keepIn) > mapFn(lastKeepFrame)
  );
  const hasBefore = origKfs.some((kf) => kf.frame < keepIn);
  const hasAfter = origKfs.some((kf) => kf.frame >= keepOut);

  const keptByFrame = new Map();
  for (const kf of origKfs) {
    if (kf.frame >= keepIn && kf.frame < keepOut && !keptByFrame.has(kf.frame)) {
      keptByFrame.set(kf.frame, structuredClone(kf));
    }
  }

  const baseFile = mask.file;
  const canResolve = record(baseFile);
  const resolvedMask = canResolve ? { ...mask, keyframes: origKfs } : null;

  if (hasBefore && canResolve) {
    const resolvedStart = resolveSpatialMaskAtFrame(resolvedMask, keepIn);
    const startKf = resolvedStart?.keyframes?.[0];
    if (startKf) {
      const existing = keptByFrame.get(keepIn);
      if (existing) {
        if (!record(existing.file) && record(resolvedStart.file) && !sameSpatialMaskFile(resolvedStart.file, baseFile)) {
          existing.file = structuredClone(resolvedStart.file);
        }
      } else {
        keptByFrame.set(keepIn, {
          frame: keepIn,
          tx: startKf.tx,
          ty: startKf.ty,
          sx: startKf.sx,
          sy: startKf.sy,
          rot_deg: startKf.rot_deg,
          ...(record(resolvedStart.file) && !sameSpatialMaskFile(resolvedStart.file, baseFile)
            ? { file: structuredClone(resolvedStart.file) }
            : {}),
        });
      }
    }
  }

  if (hasAfter && !keptByFrame.has(lastKeepFrame) && canResolve) {
    const resolvedEnd = resolveSpatialMaskAtFrame(resolvedMask, lastKeepFrame);
    const endKf = resolvedEnd?.keyframes?.[0];
    if (endKf) {
      const hadEarlier = keptByFrame.size > 0;
      keptByFrame.set(lastKeepFrame, {
        frame: lastKeepFrame,
        tx: endKf.tx,
        ty: endKf.ty,
        sx: endKf.sx,
        sy: endKf.sy,
        rot_deg: endKf.rot_deg,
        ...(!hadEarlier && record(resolvedEnd.file) && !sameSpatialMaskFile(resolvedEnd.file, baseFile)
          ? { file: structuredClone(resolvedEnd.file) }
          : {}),
      });
    }
  }

  let rebased;
  if (isReversed && canResolve) {
    const srcKfs = [...keptByFrame.values()].sort((a, b) => a.frame - b.frame);
    const srcFiles = srcKfs.map((kf) => resolveSpatialMaskAtFrame(resolvedMask, kf.frame)?.file ?? null);
    const revEntries = new Map();
    for (let i = 0; i < srcKfs.length; i += 1) {
      const cleanKf = { ...srcKfs[i] };
      delete cleanKf.file;
      revEntries.set(srcKfs[i].frame, { kf: cleanKf, activeFile: srcFiles[i] });
    }
    for (let i = 1; i < srcKfs.length; i += 1) {
      if (!sameSpatialMaskFile(srcFiles[i], srcFiles[i - 1])) {
        const transFrame = srcKfs[i].frame - 1;
        if (transFrame >= keepIn && !revEntries.has(transFrame)) {
          const res = resolveSpatialMaskAtFrame(resolvedMask, transFrame);
          const transResKf = res?.keyframes?.[0];
          if (transResKf) {
            revEntries.set(transFrame, {
              kf: {
                frame: transFrame,
                tx: transResKf.tx,
                ty: transResKf.ty,
                sx: transResKf.sx,
                sy: transResKf.sy,
                rot_deg: transResKf.rot_deg,
              },
              activeFile: srcFiles[i - 1],
            });
          }
        }
      }
    }
    const byMappedRev = new Map();
    for (const srcFrame of [...revEntries.keys()].sort((a, b) => b - a)) {
      const { kf: kfBase, activeFile } = revEntries.get(srcFrame);
      const nextFrame = mapFn ? mapFn(srcFrame) : srcFrame - shift;
      if (!byMappedRev.has(nextFrame)) {
        byMappedRev.set(nextFrame, { kf: { ...kfBase, frame: nextFrame }, activeFile });
      }
    }
    rebased = [];
    let prevFile = baseFile;
    for (const nextFrame of [...byMappedRev.keys()].sort((a, b) => a - b)) {
      const { kf: kfOut, activeFile } = byMappedRev.get(nextFrame);
      if (record(activeFile) && !sameSpatialMaskFile(activeFile, prevFile)) {
        kfOut.file = structuredClone(activeFile);
        prevFile = activeFile;
      }
      rebased.push(kfOut);
    }
  } else {
    const byMapped = new Map();
    const orderedSrc = [...keptByFrame.values()].sort((a, b) => (isReversed ? b.frame - a.frame : a.frame - b.frame));
    for (const kf of orderedSrc) {
      const nextFrame = mapFn ? mapFn(kf.frame) : kf.frame - shift;
      if (!byMapped.has(nextFrame)) {
        byMapped.set(nextFrame, { ...kf, frame: nextFrame });
      }
    }
    rebased = [...byMapped.values()].sort((a, b) => a.frame - b.frame);
  }

  if (rebased.length) nextMask.keyframes = rebased;
  else delete nextMask.keyframes;
  patchCopy.spatial_mask = nextMask;
}

export function rebaseVisualBoxes(patchCopy, keepIn, keepOut, shift = 0, { mapFrame = null, reverse = false } = {}) {
  if (!record(patchCopy)) return;
  if (!Array.isArray(patchCopy.visual_boxes) || !patchCopy.visual_boxes.length) return;
  if (!Number.isInteger(keepIn) || !Number.isInteger(keepOut) || keepOut <= keepIn) return;
  patchCopy.visual_boxes = rebaseVisualBoxesForRange(patchCopy.visual_boxes, keepIn, keepOut, shift, { mapFrame, reverse });
  const hasChange = Array.isArray(patchCopy.visual_boxes)
    && patchCopy.visual_boxes.some((b) => record(b) && b.intent === 'change');
  if (!hasChange && patchCopy.lock_to_boxes) {
    patchCopy.lock_to_boxes = false;
  }
}

export function rebaseAfterLengthChange(
  box,
  tIn,
  newFrames,
  fresh,
  { trimOut = null, speed = DEFAULT_CLIP_SPEED, reverse = false, isFreeze = false } = {},
) {
  const safeTrimIn = Number.isInteger(tIn) && tIn > 0 ? tIn : 0;
  const effSpeed = isFreeze
    ? DEFAULT_CLIP_SPEED
    : (typeof speed === 'number' && Number.isFinite(speed) && speed > 0 ? speed : DEFAULT_CLIP_SPEED);
  const effReverse = isFreeze ? false : Boolean(reverse);
  const retimed = !isFreeze && (Math.abs(effSpeed - DEFAULT_CLIP_SPEED) > 1e-6 || effReverse);

  let effTrimOut;
  if (Number.isInteger(trimOut)) {
    effTrimOut = Math.max(safeTrimIn + 1, trimOut);
  } else if (!retimed) {
    effTrimOut = safeTrimIn + Math.max(1, newFrames);
  } else {
    effTrimOut = safeTrimIn + Math.max(1, Math.floor(newFrames * effSpeed + 0.5));
  }

  const trimmed = Math.max(1, effTrimOut - safeTrimIn);
  const visible = retimed ? retimedFrames(trimmed, effSpeed) : trimmed;
  const maxLocal = Math.max(0, newFrames - (fresh ? 1 : 0));

  const mapBoundary = (srcEdge) => {
    if (!retimed) return srcEdge - safeTrimIn;
    const local = effReverse ? trimmed - (srcEdge - safeTrimIn) : (srcEdge - safeTrimIn);
    return Math.floor(local / effSpeed + 0.5);
  };

  const mapPoint = (srcFrame) => {
    if (!retimed) return srcFrame - safeTrimIn;
    let local = (srcFrame - safeTrimIn) + 0.5;
    if (effReverse) local = trimmed - local;
    const mapped = Math.floor(local / effSpeed);
    return Math.max(0, Math.min(visible - 1, mapped));
  };

  if (Array.isArray(box.patches)) {
    const kept = [];
    for (const raw of box.patches) {
      if (!record(raw) || raw.kind === 'take') continue;
      const rawIn = raw.in_frame;
      const rawOut = raw.out_frame;
      const clipIn = Math.max(safeTrimIn, rawIn);
      const clipOut = Math.min(effTrimOut, rawOut);
      if (clipIn >= clipOut) continue;

      const edgeA = mapBoundary(clipIn);
      const edgeB = mapBoundary(clipOut);
      const rawOutIn = effReverse ? edgeB : edgeA;
      const rawOutOut = effReverse ? edgeA : edgeB;
      const outIn = Math.max(0, Math.min(newFrames, rawOutIn));
      const outOut = Math.max(0, Math.min(newFrames, rawOutOut));
      if (outIn >= outOut) continue;

      let keepSrcIn;
      let keepSrcOut;
      let patchMapFrame = null;
      if (!retimed) {
        keepSrcIn = outIn + safeTrimIn;
        keepSrcOut = outOut + safeTrimIn;
      } else {
        if (rawOutIn === outIn && rawOutOut === outOut) {
          keepSrcIn = clipIn;
          keepSrcOut = clipOut;
        } else if (!effReverse) {
          const srcEnd = safeTrimIn + Math.floor(outOut * effSpeed + 0.5);
          keepSrcIn = clipIn;
          keepSrcOut = Math.max(clipIn + 1, Math.min(clipOut, srcEnd));
        } else {
          const srcStart = effTrimOut - Math.floor(outOut * effSpeed + 0.5);
          keepSrcIn = Math.min(clipOut - 1, Math.max(clipIn, srcStart));
          keepSrcOut = clipOut;
        }
        const lo = outIn;
        const hi = outOut - 1;
        patchMapFrame = (f) => Math.max(lo, Math.min(hi, mapPoint(f)));
      }

      const copy = { ...raw, in_frame: outIn, out_frame: outOut, snapped_start: null, snapped_end: null };
      rebaseKeyframeGuides(copy, keepSrcIn, keepSrcOut, safeTrimIn, {
        fallbackGuideFrame: rawIn,
        mapFrame: patchMapFrame,
      });
      rebaseSpatialMaskKeyframes(copy, keepSrcIn, keepSrcOut, safeTrimIn, { mapFrame: patchMapFrame, reverse: effReverse });
      rebaseVisualBoxes(copy, keepSrcIn, keepSrcOut, safeTrimIn, { mapFrame: patchMapFrame, reverse: effReverse });
      kept.push(copy);
    }
    if (effReverse && kept.length > 1) {
      const orderedPatches = [...kept].sort((a, b) => (a.in_frame - b.in_frame) || (a.out_frame - b.out_frame));
      let hasOverlap = false;
      for (let i = 0; i < orderedPatches.length - 1; i += 1) {
        if (orderedPatches[i].out_frame > orderedPatches[i + 1].in_frame) {
          hasOverlap = true;
          break;
        }
      }
      if (!hasOverlap) {
        kept.length = 0;
        kept.push(...orderedPatches);
      }
    }
    if (kept.length) box.patches = kept;
    else delete box.patches;
  }
  if (Array.isArray(box.previews)) {
    const kept = [];
    for (const item of box.previews) {
      if (record(item) && typeof item.frame === 'number' && Number.isFinite(item.frame)) {
        const srcFrame = item.frame;
        let nextFrame;
        if (!retimed) {
          if (trimOut != null && srcFrame > effTrimOut - (fresh ? 1 : 0)) continue;
          nextFrame = srcFrame - safeTrimIn;
        } else {
          if (srcFrame < safeTrimIn) continue;
          if (fresh) {
            if (srcFrame >= effTrimOut) continue;
            nextFrame = mapPoint(srcFrame);
          } else {
            if (srcFrame > effTrimOut) continue;
            nextFrame = srcFrame === effTrimOut ? (effReverse ? 0 : visible) : mapPoint(srcFrame);
          }
        }
        if (nextFrame < 0 || nextFrame > maxLocal) continue;
        kept.push({ ...item, frame: nextFrame });
      } else {
        kept.push(item);
      }
    }
    if (kept.length) box.previews = kept;
    else delete box.previews;
  }
  if (Array.isArray(box.plate_changes)) {
    const atZero = new Map();
    const laterByKey = new Map();
    if (effReverse) {
      const bySlot = new Map();
      for (const change of [...box.plate_changes].sort((a, b) => a.frame - b.frame)) {
        if (change.frame >= effTrimOut) continue;
        if (!bySlot.has(change.slot)) bySlot.set(change.slot, []);
        bySlot.get(change.slot).push(change);
      }
      for (const [slot, entries] of bySlot.entries()) {
        let initial = null;
        const insideByFrame = new Map();
        for (const entry of entries) {
          if (entry.frame <= safeTrimIn) initial = entry;
          else insideByFrame.set(entry.frame, entry);
        }
        const segments = [];
        if (initial !== null) segments.push([safeTrimIn, initial]);
        for (const srcF of [...insideByFrame.keys()].sort((a, b) => a - b)) {
          segments.push([srcF, insideByFrame.get(srcF)]);
        }
        if (!segments.length) continue;
        atZero.set(slot, { ...segments[segments.length - 1][1], frame: 0 });
        for (let idx = segments.length - 2; idx >= 0; idx -= 1) {
          const srcLast = segments[idx + 1][0] - 1;
          const nextFrame = mapPoint(srcLast);
          if (nextFrame <= 0) atZero.set(slot, { ...segments[idx][1], frame: 0 });
          else if (nextFrame <= maxLocal) laterByKey.set(`${slot}\0${nextFrame}`, { ...segments[idx][1], frame: nextFrame });
        }
      }
    } else {
      for (const change of [...box.plate_changes].sort((a, b) => a.frame - b.frame)) {
        const srcFrame = change.frame;
        const slot = change.slot;
        let nextFrame;
        if (!retimed) {
          if (trimOut != null && srcFrame > effTrimOut - (fresh ? 1 : 0)) continue;
          nextFrame = srcFrame - safeTrimIn;
        } else {
          if (srcFrame < safeTrimIn) {
            atZero.set(slot, { ...change, frame: 0 });
            continue;
          }
          if (srcFrame >= effTrimOut) continue;
          nextFrame = mapPoint(srcFrame);
        }
        if (nextFrame <= 0) atZero.set(slot, { ...change, frame: 0 });
        else if (nextFrame <= maxLocal) laterByKey.set(`${slot}\0${nextFrame}`, { ...change, frame: nextFrame });
      }
    }
    const kept = [...atZero.values(), ...laterByKey.values()].sort((a, b) => a.frame - b.frame);
    if (kept.length) box.plate_changes = kept;
    else delete box.plate_changes;
  }
  if (box.switch && Array.isArray(box.switch.cuts)) {
    const fadeRaw = box.switch.fade;
    const fade = Number.isInteger(fadeRaw) && fadeRaw > 0 ? fadeRaw : 0;
    const beforeFade = Math.floor(fade / 2);
    const afterFade = Math.ceil(fade / 2);
    const minAt = 1 + beforeFade;
    const maxAt = Math.min(newFrames - 1, newFrames - afterFade);
    const baseVideo = typeof box.id === 'string' ? box.id : null;

    const srcCuts = box.switch.cuts
      .filter((cut) => record(cut) && Number.isInteger(cut.at))
      .sort((a, b) => a.at - b.at);
    const candidates = [];
    let srcScreen = baseVideo;
    for (const cut of srcCuts) {
      const srcAt = cut.at;
      const cutTo = cut.to ?? null;
      const prevVideo = srcScreen;
      if (cutTo !== null) srcScreen = cutTo;
      if (srcAt <= safeTrimIn || srcAt >= effTrimOut) continue;
      const nextAt = mapBoundary(srcAt);
      const targetTo = effReverse ? prevVideo : cutTo;
      candidates.push({ nextAt, targetTo, rawCut: cut });
    }

    candidates.sort((a, b) => a.nextAt - b.nextAt);
    const keptCuts = [];
    let outScreen = baseVideo;
    let lastAt = null;
    for (const { nextAt, targetTo, rawCut } of candidates) {
      if (nextAt < minAt || nextAt > maxAt) continue;
      if (lastAt !== null && (nextAt <= lastAt || nextAt - lastAt < fade)) continue;
      if (outScreen !== null && targetTo !== null && targetTo === outScreen) continue;
      const entry = { ...rawCut, at: nextAt };
      if (targetTo !== null) entry.to = targetTo;
      keptCuts.push(entry);
      if (targetTo !== null) outScreen = targetTo;
      lastAt = nextAt;
    }
    box.switch.cuts = keptCuts;
  }
}

// Bake non-destructive trim_in/trim_out/source_take/freeze into `box.frames` before whole-clip regeneration
// or explicit length editing so H3 generates the clip's visible length and plays the newly rendered take.
export function commitClipEditsForRender(state, index, context) {
  const box = state?.boxes?.[index];
  if (!box || !hasRenderableClipEdits(state, index)) return false;
  const beforeMarkers = captureMarkersBefore(state);
  const rendered = renderedFrames(state, index);
  const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
  const isFreeze = Boolean(box.freeze);
  const speed = clipSpeed(box);
  const reverse = clipReverse(box);
  const visible = Math.max(1, visibleFrames(state, index));
  const fresh = isFresh(state, index);
  const most = maxFrames(state);
  const wasImported = box.imported === true;
  const wasTrimmed = tIn > 0 || tOut < rendered || isFreeze || isClipRetimed(box);
  const following = tracks.followingIndex(state, index);
  const hasContinuingFollower = following != null && !isFresh(state, following);

  let nextFrames = fitExact(visible, fresh, context, most);
  if (hasContinuingFollower && nextFrames !== playedFrames(nextFrames, false, fresh)) {
    let snapped = snapFrames(nextFrames, fresh, context, most);
    const { min } = limits(fresh, context, most);
    if (tracks.enabled(state)) {
      const nextBox = state.boxes[following];
      while (nextBox && box.start + snapped > nextBox.start && snapped - GRID >= min) {
        snapped -= GRID;
      }
    }
    nextFrames = snapped;
    delete box.exact;
  } else if (nextFrames !== playedFrames(nextFrames, false, fresh)) {
    box.exact = true;
  } else if (wasTrimmed || wasImported) {
    delete box.exact;
  }

  box.frames = nextFrames;
  delete box.trim_in;
  delete box.trim_out;
  delete box.source_take;
  delete box.audio_source_take;
  delete box.source_box;
  delete box.freeze;
  delete box.speed;
  delete box.reverse;
  delete box.audio_pitch_preserve;
  delete box.imported;
  delete box.import_name;
  if (wasTrimmed || nextFrames !== rendered) {
    rebaseAfterLengthChange(box, tIn, nextFrames, fresh, {
      trimOut: tOut,
      speed,
      reverse,
      isFreeze,
    });
  }
  if (tracks.enabled(state)) {
    if (nextFrames > visible) {
      tracks.resolveOverlaps(state, { trackId: box.track, duration: (_, i) => visibleFrames(state, i) });
    } else if (nextFrames < visible) {
      tracks.reconcileOverlapSwitches(state, { duration: (_, i) => visibleFrames(state, i) });
    }
  }
  autoReconcileMarkers(state, beforeMarkers, box.id ? { bakedTrimIds: new Set([box.id]) } : undefined);
  return true;
}

export function setExact(state, index, exact, context, { deferReconcile = false, trackIndex = null } = {}) {
  const beforeMarkers = captureMarkersBefore(state);
  const ti = trackIndex?.trackIndex ?? trackIndex;
  const hadEdits = hasRenderableClipEdits(state, index, ti);
  const boxId = state?.boxes?.[index]?.id;
  if (hadEdits) withSuppressedMarkerReconcile(state, () => commitClipEditsForRender(state, index, context));
  const box = state.boxes[index];
  if (exact) box.exact = true;
  else delete box.exact;
  if (deferReconcile) {
    const safeContext = context != null && context !== '' && Number.isFinite(Number(context)) ? Number(context) : 0;
    const fresh = isFresh(state, index, ti);
    box.frames = box.frames == null ? defaultFrames(fresh, safeContext) : playedFrames(box.frames, box.exact || box.imported === true, fresh);
    clampSwitch(state, index);
  } else {
    normalize(state, context);
  }
  autoReconcileMarkers(state, beforeMarkers, hadEdits && boxId ? { bakedTrimIds: new Set([boxId]) } : undefined);
}

export function setFrames(state, index, frames, context, { deferReconcile = false, trackIndex = null } = {}) {
  const beforeMarkers = captureMarkersBefore(state);
  const ti = trackIndex?.trackIndex ?? trackIndex;
  const hadEdits = hasRenderableClipEdits(state, index, ti);
  const boxId = state?.boxes?.[index]?.id;
  const isTracks = tracks.enabled(state);
  const prevVisible = isTracks && !deferReconcile ? visibleFrames(state, index, ti) : 0;
  if (hadEdits) withSuppressedMarkerReconcile(state, () => commitClipEditsForRender(state, index, context));
  const box = state.boxes[index], fresh = isFresh(state, index, ti);
  const most = maxFrames(state);
  box.frames = box.exact ? fitExact(frames, fresh, context, most) : snapFrames(frames, fresh, context, most);
  if (hadEdits) rebaseAfterLengthChange(box, 0, box.frames, fresh);
  if (!deferReconcile && isTracks && visibleFrames(state, index, ti) > prevVisible) {
    tracks.resolveOverlaps(state, { trackId: box.track, duration: (_, i, idx) => visibleFrames(state, i, idx), trackIndex: ti });
    clearNonLastLoop(state);
  }
  autoReconcileMarkers(state, beforeMarkers, hadEdits && boxId ? { bakedTrimIds: new Set([boxId]) } : undefined);
}

// The problem when box `index` drops generated frames and the next box continues it, or box `index` continues
// a box that does; the same sentence on both boxes, as timeline.box_length raises it.
export function dropConflictBlocker(state, index, context, trackIndex = null) {
  const ti = trackIndex?.trackIndex ?? trackIndex;
  for (const source of [tracks.previousIndex(state, index, true, ti), index]) {
    const after = source === null ? null : tracks.followingIndex(state, source, ti);
    if (source === null || after === null || isFresh(state, after, ti)) continue;
    const dropped = droppedFrames(state, source, ti);
    if (!dropped || hasTrimOutOrPatches(state, source)) continue;
    const fresh = isFresh(state, source, ti);
    const { min, max } = limits(fresh, context, maxFrames(state));
    const above = generatedFrames(state.boxes[source].frames, fresh);
    const validLengths = [above - GRID, above].filter((length) => min <= length && length <= max);
    const lengths = validLengths.join(' or ');
    const gridRule = fresh ? '17k+5' : '17k';
    const message = `Clip ${source + 1} drops ${dropped} generated frames, so clip ${source + 2} can't continue it: `
      + `make clip ${source + 2} a cut, or give clip ${source + 1} a length on the ${gridRule} frame grid (${lengths} frames), `
      + 'which moves every later clip.';
    const cutAction = { id: 'set_cut', label: 'Switch to cut', params: { index: after, cut: true } };
    const actions = [cutAction];
    if (validLengths.length && !isImported(state, source)) {
      const targetFrames = validLengths.includes(above) ? above : validLengths[validLengths.length - 1];
      actions.push({ id: 'snap_to_grid', label: 'Snap to grid', params: { index: source, frames: targetFrames } });
    }
    return { code: 'drop_conflict', message, action: cutAction, actions };
  }
  return null;
}

export function dropConflict(state, index, context, trackIndex = null) {
  return dropConflictBlocker(state, index, context, trackIndex)?.message ?? '';
}

// The problem when box `index` continues a box that plays fewer frames than it carries, as timeline.carry_conflict words it.
export function carryConflictBlocker(state, index, context, trackIndex = null) {
  const ti = trackIndex?.trackIndex ?? trackIndex;
  const previous = tracks.previousIndex(state, index, true, ti);
  if (tracks.enabled(state) && !state.boxes[index].cut && previous === null) {
    const message = 'Continue requires an adjacent preceding clip on this track; choose Cut or New scene.';
    const action = { id: 'set_cut', label: 'Switch to cut', params: { index, cut: true } };
    return { code: 'carry_conflict', message, action, actions: [action] };
  }
  if (isFresh(state, index, ti) || previous === null) return null;
  const box = state.boxes[previous];
  const hasLeftTrim = Number.isInteger(box.trim_in) && box.trim_in > 0;
  if (!isFresh(state, previous, ti) && !box.freeze && !hasLeftTrim) return null;
  const played = visibleFrames(state, previous);
  if (!(played < context)) return null;
  const message = `Clip ${index + 1} continues clip ${previous + 1}, which plays ${played} frames, fewer than the ${context} it carries: `
    + `make clip ${index + 1} a cut, or give clip ${previous + 1} at least ${context} frames, which moves every later clip.`;
  const cutAction = { id: 'set_cut', label: 'Switch to cut', params: { index, cut: true } };
  const actions = [cutAction];
  if (!isImported(state, previous)) {
    const prevFresh = isFresh(state, previous, ti);
    const { min, max } = limits(prevFresh, context, maxFrames(state));
    const desired = Math.max(context, min);
    const targetFrames = box.exact
      ? Math.min(max, desired)
      : Math.min(max, generatedFrames(desired, prevFresh));
    if (targetFrames >= context) {
      actions.push({ id: 'set_frames', label: `Extend to ${targetFrames}f`, params: { index: previous, frames: targetFrames } });
    }
  }
  return { code: 'carry_conflict', message, action: cutAction, actions };
}

export function carryConflict(state, index, context, trackIndex = null) {
  return carryConflictBlocker(state, index, context, trackIndex)?.message ?? '';
}

export function newSeed() {
  return Math.floor(Math.random() * 2 ** 32);
}

export function newId(state) {
  const used = new Set([
    ...state.boxes.map((box) => box.id),
    ...layerIds(state),
    ...(state.tracks ?? []).map(t => t.id),
    ...(state.overlap_switches ?? []).map(s => s.id),
    ...state.boxes.flatMap((box) => (box.patches ?? []).map((p) => p.id)),
    ...(state.markers ?? []).map((m) => m.id),
  ]);
  let id = '';
  while (!id || used.has(id)) id = Math.random().toString(36).slice(2, 8);
  return id;
}

function slotName(value) {
  const text = String(value ?? '').trim();
  const match = IMAGE_SLOT.exec(text);
  return match ? `image${Number(match[1])}` : text;
}

const record = (value) => !!value && typeof value === 'object' && !Array.isArray(value);

export const STORY_PACING = ['auto', 'fast', 'balanced', 'slow'];
export const STORY_DIALOGUE_MODES = ['auto', 'none', 'minimal', 'dialogue'];
export const STORY_PROMPT_DETAILS = ['standard', 'advanced'];
export const STORY_MAX_SECONDS = 600;
export const STORY_MAX_CLIPS = 100;

function clampInt(value, min, max, fallback = 0) {
  const num = Number(value);
  if (!Number.isFinite(num)) return fallback;
  return Math.min(max, Math.max(min, Math.round(num)));
}

export function defaultStoryMeta() {
  return {
    title: '',
    premise: '',
    rules: '',
    format: '',
    template: '',
    idea_images: [],
    continuity_notes: '',
    total_seconds: 0,
    pacing: 'auto',
    clip_count: 0,
    dialogue_mode: 'auto',
    dialogue_language: '',
    audio_mood: '',
    prompt_detail: 'standard',
  };
}

export function parseStoryMeta(raw) {
  const src = record(raw) ? raw : {};
  const pacing = typeof src.pacing === 'string' && STORY_PACING.includes(src.pacing.trim().toLowerCase())
    ? src.pacing.trim().toLowerCase() : 'auto';
  const dialogueMode = typeof src.dialogue_mode === 'string' && STORY_DIALOGUE_MODES.includes(src.dialogue_mode.trim().toLowerCase())
    ? src.dialogue_mode.trim().toLowerCase() : 'auto';
  const promptDetail = typeof src.prompt_detail === 'string' && STORY_PROMPT_DETAILS.includes(src.prompt_detail.trim().toLowerCase())
    ? src.prompt_detail.trim().toLowerCase() : 'standard';
  return {
    title: typeof src.title === 'string' ? src.title : '',
    premise: typeof src.premise === 'string' ? src.premise : '',
    rules: typeof src.rules === 'string' ? src.rules : '',
    format: typeof src.format === 'string' ? src.format : '',
    template: typeof src.template === 'string' ? src.template : '',
    idea_images: Array.isArray(src.idea_images) ? structuredClone(src.idea_images).filter(record) : [],
    continuity_notes: typeof src.continuity_notes === 'string' ? src.continuity_notes : '',
    total_seconds: clampInt(src.total_seconds, 0, STORY_MAX_SECONDS, 0),
    pacing,
    clip_count: clampInt(src.clip_count, 0, STORY_MAX_CLIPS, 0),
    dialogue_mode: dialogueMode,
    dialogue_language: typeof src.dialogue_language === 'string' ? src.dialogue_language : '',
    audio_mood: typeof src.audio_mood === 'string' ? src.audio_mood : '',
    prompt_detail: promptDetail,
  };
}

export function isStarterBlankTimeline(state, statusOf = null) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  if (boxes.length === 0) return true;
  if (boxes.length !== 1) return false;
  const box = boxes[0];
  if (!box || box.imported === true) return false;
  if (String(box.prompt || '').trim() || String(box.beat || '').trim()) return false;
  if (typeof statusOf === 'function') {
    const st = statusOf(box);
    if (st?.status === 'done' || st?.status === 'outdated' || st?.video) return false;
  }
  return true;
}

export function markDownstreamOutdated(state, changedBoxId, {allLater = false} = {}) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  const index = boxes.findIndex((box) => box.id === changedBoxId);
  if (index < 0) return [];
  const indices = tracks.trackIndices(state, index);
  const pos = indices.indexOf(index);
  if (pos < 0) return [];
  const flagged = [];
  for (let p = pos + 1; p < indices.length; p++) {
    const box = boxes[indices[p]];
    if (!allLater && box.new_scene) break;
    box.story_outdated = true;
    flagged.push(box.id);
  }
  return flagged;
}

// Preview records omit default still_continuity; only an explicit opt-out ('off') is kept.
function cleanPreview(preview, stripTransient = false) {
  const copy = structuredClone(preview);
  if (stripTransient) {
    delete copy.pending;
    delete copy.job;
  }
  if (copy.still_continuity !== 'off') delete copy.still_continuity;
  return copy;
}

// A clip's other videos with only the fields a video has, and its switch plan; {} for a clip with one video.
function parseLayers(box) {
  const items = Array.isArray(box.layers) ? box.layers.filter(record) : [];
  if (!items.length) return {};
  const sw = record(box.switch) ? box.switch : {};
  return {
    layers: items.map((item) => {
      const layer = Object.fromEntries(LAYER_FIELDS.filter((key) => Object.hasOwn(item, key) && key !== 'prompt_spec').map((key) => [
        key, key === 'first' || key === 'last' ? slotName(item[key]) : key === 'id' ? String(item.id)
          : key === 'previews' && Array.isArray(item.previews)
            ? item.previews.filter(record).map((p) => cleanPreview(p, true))
            : structuredClone(item[key])]));
      if (record(item.prompt_spec)) {
        const spec = normalizePromptSpec(item.prompt_spec);
        layer.prompt_spec = spec;
        layer.prompt = compilePromptSpec(spec);
      }
      return layer;
    }),
    switch: {
      cuts: Array.isArray(sw.cuts) ? structuredClone(sw.cuts).filter(record) : [],
      fade: Number.isInteger(sw.fade) ? sw.fade : 6,
      sound: typeof sw.sound === 'string' ? sw.sound : 'screen',
      ...(record(sw.align) ? {align: structuredClone(sw.align)} : {}),
    },
  };
}

function parseFreeze(raw) {
  if (!record(raw) || typeof raw.source_take !== 'string' || !raw.source_take.trim()) return null;
  const sourceFrame = Number.isInteger(raw.source_frame) && raw.source_frame >= 0 ? raw.source_frame : 0;
  const frames = Number.isInteger(raw.frames) && raw.frames >= 1 ? raw.frames : FPS;
  return { source_take: raw.source_take, source_frame: sourceFrame, frames };
}

function normalizePatchRecord(item, { defaultFadeOut = false, strict = false, limit = null } = {}) {
  if (!record(item)) {
    if (strict) throw new Error('Patch must be an object.');
    return null;
  }
  const id = typeof item.id === 'string' && item.id.trim() ? item.id.trim() : '';
  if (!id) {
    if (strict) throw new Error('Patch needs a nonempty id.');
    return null;
  }
  const kind = item.kind ?? 'ai_chunk';
  if (!PATCH_KINDS.includes(kind)) {
    if (strict) throw new Error(`Patch ${id} kind must be one of ${PATCH_KINDS.join(', ')}.`);
    return null;
  }
  const inFrame = Number.isInteger(item.in_frame) ? item.in_frame : NaN;
  const outFrame = Number.isInteger(item.out_frame) ? item.out_frame : NaN;
  if (!Number.isInteger(inFrame) || !Number.isInteger(outFrame) || inFrame < 0 || outFrame <= inFrame) {
    if (strict) throw new Error(`Patch ${id} range [${item.in_frame}, ${item.out_frame}) is invalid.`);
    return null;
  }
  if (limit != null && outFrame > limit) {
    if (strict) throw new Error(`Patch ${id} out_frame (${outFrame}) exceeds clip frames (${limit}).`);
    return null;
  }
  const isVisual = kind === 'ai_chunk' || kind === 'keyframe_chunk';
  const rawAudioMode = item.audio_mode === 'preserve_source' ? 'keep_original' : item.audio_mode;
  let audioMode;
  if (isVisual) {
    audioMode = rawAudioMode == null ? 'keep_original' : rawAudioMode;
    if (!VISUAL_AUDIO_MODES.includes(audioMode)) {
      if (strict) throw new Error(`Patch ${id} audio_mode must be one of ${VISUAL_AUDIO_MODES.join(', ')}.`);
      audioMode = 'keep_original';
    }
  } else if (kind === 'take') {
    audioMode = rawAudioMode == null ? 'regenerate' : rawAudioMode;
    if (!VISUAL_AUDIO_MODES.includes(audioMode)) {
      if (strict) throw new Error(`Patch ${id} audio_mode must be one of ${VISUAL_AUDIO_MODES.join(', ')}.`);
      audioMode = 'regenerate';
    }
  } else {
    audioMode = rawAudioMode == null ? 'mute' : rawAudioMode;
    if (!AUDIO_PATCH_MODES.includes(audioMode)) {
      if (strict) throw new Error(`Patch ${id} audio_mode must be one of ${AUDIO_PATCH_MODES.join(', ')}.`);
      audioMode = 'mute';
    }
  }

  let exitMode = null;
  let refMode = null;
  let snappedStart = null;
  let snappedEnd = null;
  if (isVisual) {
    exitMode = item.exit_mode == null ? 'keep_ending' : item.exit_mode;
    if (!EXIT_MODES.includes(exitMode)) {
      if (strict) throw new Error(`Patch ${id} exit_mode must be one of ${EXIT_MODES.join(', ')}.`);
      exitMode = 'keep_ending';
    }
    refMode = item.ref_mode == null ? 'video_ref' : item.ref_mode;
    if (!REF_MODES.includes(refMode)) {
      if (strict) throw new Error(`Patch ${id} ref_mode must be one of ${REF_MODES.join(', ')}.`);
      refMode = 'video_ref';
    }
    if (item.snapped_start != null) {
      if (strict && (!Number.isInteger(item.snapped_start) || item.snapped_start < 0)) {
        throw new Error(`Patch ${id} snapped_start must be a nonnegative whole number.`);
      }
      if (Number.isInteger(item.snapped_start) && item.snapped_start >= 0) snappedStart = item.snapped_start;
    }
    if (item.snapped_end != null) {
      if (strict && (!Number.isInteger(item.snapped_end) || item.snapped_end < 0)) {
        throw new Error(`Patch ${id} snapped_end must be a nonnegative whole number.`);
      }
      if (Number.isInteger(item.snapped_end) && item.snapped_end >= 0) snappedEnd = item.snapped_end;
    }
    if (snappedStart != null && snappedEnd != null && snappedStart >= snappedEnd) {
      if (strict) throw new Error(`Patch ${id} snapped range [${snappedStart}, ${snappedEnd}) is invalid.`);
      snappedStart = null;
      snappedEnd = null;
    }
    if (limit != null) {
      if (snappedStart != null && snappedStart >= limit) {
        if (strict) throw new Error(`Patch ${id} snapped_start (${snappedStart}) must be less than clip frames (${limit}).`);
        snappedStart = null;
        snappedEnd = null;
      }
      if (snappedEnd != null && snappedEnd > limit) {
        if (strict) throw new Error(`Patch ${id} snapped_end (${snappedEnd}) exceeds clip frames (${limit}).`);
        snappedStart = null;
        snappedEnd = null;
      }
    }
  }

  const clampFade = (value, fallback) => {
    if (value == null) return fallback;
    if (strict && (!Number.isInteger(value) || value < 0 || value > MAX_PATCH_FADE)) {
      throw new Error(`Patch ${id} fade must be a whole number from 0 to ${MAX_PATCH_FADE}.`);
    }
    return Math.max(0, Math.min(MAX_PATCH_FADE, Math.round(Number(value) || 0)));
  };
  const fadeIn = clampFade(item.fade_in, 0);
  const fadeOutFallback = defaultFadeOut && isVisual && exitMode !== 'continue_to_end' ? 4 : 0;
  const fadeOut = clampFade(item.fade_out, fadeOutFallback);

  const sourceTake = typeof item.source_take === 'string' && item.source_take.trim() ? item.source_take : null;
  if (kind === 'take' && !sourceTake) {
    if (strict) throw new Error(`Patch ${id} of kind 'take' needs a nonempty source_take.`);
    return null;
  }

  let keyframeImage = null;
  let guideFrame;
  let keyframeGuides;
  if (kind === 'audio_patch') {
    keyframeImage = null;
    guideFrame = undefined;
    keyframeGuides = undefined;
  } else if (kind === 'keyframe_chunk') {
    if (item.keyframe_guides !== undefined && item.keyframe_guides !== null) {
      if (!Array.isArray(item.keyframe_guides)) {
        if (strict) throw new Error(`Patch ${id} keyframe_guides must be an array.`);
        keyframeGuides = [];
      } else {
        const normalized = [];
        const seenFrames = new Set();
        for (let idx = 0; idx < item.keyframe_guides.length; idx += 1) {
          const entry = item.keyframe_guides[idx];
          if (!record(entry)) {
            if (strict) throw new Error(`Patch ${id} keyframe_guides[${idx}] must be an object.`);
            continue;
          }
          const rawF = entry.frame;
          if (typeof rawF === 'boolean' || rawF == null || String(rawF).trim() === '' || !Number.isFinite(Number(rawF))) {
            if (strict) throw new Error(`Patch ${id} keyframe_guides[${idx}].frame must be a whole number.`);
            continue;
          }
          const numF = Number(rawF);
          if (strict && !Number.isInteger(numF)) {
            throw new Error(`Patch ${id} keyframe_guides[${idx}].frame must be a whole number.`);
          }
          let frame = Math.round(numF);
          if (frame < inFrame || frame >= outFrame) {
            if (strict) {
              throw new Error(`Patch ${id} keyframe_guides[${idx}].frame (${frame}) must be within [${inFrame}, ${outFrame}).`);
            }
            frame = Math.max(inFrame, Math.min(outFrame - 1, frame));
          }
          if (seenFrames.has(frame)) {
            if (strict) throw new Error(`Patch ${id} keyframe_guides contains duplicate frame ${frame}.`);
            continue;
          }
          seenFrames.add(frame);
          let img = null;
          if (entry.image != null) {
            if (record(entry.image)) img = structuredClone(entry.image);
            else if (strict) throw new Error(`Patch ${id} keyframe_guides[${idx}].image must be an object.`);
          }
          let retouchPrompt = '';
          if (entry.retouch_prompt != null) {
            if (typeof entry.retouch_prompt === 'string') retouchPrompt = entry.retouch_prompt;
            else if (strict) throw new Error(`Patch ${id} keyframe_guides[${idx}].retouch_prompt must be text.`);
          }
          normalized.push({ frame, image: img, retouch_prompt: retouchPrompt });
        }
        normalized.sort((a, b) => a.frame - b.frame);
        keyframeGuides = normalized;
      }
      if (keyframeGuides.length > 0) {
        guideFrame = keyframeGuides[0].frame;
        keyframeImage = keyframeGuides[0].image ? structuredClone(keyframeGuides[0].image) : null;
      } else {
        guideFrame = inFrame;
        keyframeImage = null;
      }
    } else {
      const rawKf = record(item.keyframe_image) ? item.keyframe_image
        : record(item.guide_image) ? item.guide_image : null;
      keyframeImage = rawKf ? structuredClone(rawKf) : null;
      const rawGuide = item.guide_frame == null || typeof item.guide_frame === 'boolean' || String(item.guide_frame).trim() === ''
        ? inFrame
        : Math.round(Number(item.guide_frame));
      const validGuide = Number.isFinite(rawGuide) ? rawGuide : inFrame;
      guideFrame = Math.max(inFrame, Math.min(outFrame - 1, validGuide));
      const retouchPrompt = typeof item.retouch_prompt === 'string' ? item.retouch_prompt : '';
      keyframeGuides = [{
        frame: guideFrame,
        image: keyframeImage ? structuredClone(keyframeImage) : null,
        retouch_prompt: retouchPrompt,
      }];
    }
  } else {
    const rawKf = record(item.keyframe_image) ? item.keyframe_image
      : record(item.guide_image) ? item.guide_image : null;
    keyframeImage = rawKf ? structuredClone(rawKf) : null;
    guideFrame = undefined;
    keyframeGuides = undefined;
  }

  let gainDb = null;
  if (kind === 'audio_patch' && audioMode === 'duck') {
    const rawGain = item.gain_db == null || typeof item.gain_db === 'boolean' || String(item.gain_db).trim() === ''
      ? -12
      : Number(item.gain_db);
    gainDb = Number.isFinite(rawGain) ? Math.max(-60, Math.min(12, rawGain)) : -12;
  }

  let spatialMask = null;
  let visualBoxes = null;
  let lockToBoxes = false;
  if (isVisual) {
    if (item.spatial_mask != null) {
      spatialMask = normalizeSpatialMask(item.spatial_mask, { id, strict, inFrame, outFrame });
    }
    if (item.visual_boxes != null) {
      const normalizedBoxes = normalizeVisualBoxes(item.visual_boxes, {
        minFrame: inFrame,
        maxFrame: outFrame,
        strict,
        label: `Patch ${id} visual_boxes`,
      });
      visualBoxes = normalizedBoxes.length ? normalizedBoxes : null;
    }
    if (item.lock_to_boxes != null) {
      if (strict && typeof item.lock_to_boxes !== 'boolean') {
        throw new Error(`Patch ${id} lock_to_boxes must be true or false.`);
      }
      lockToBoxes = Boolean(item.lock_to_boxes);
    }
  }

  const parsedSeed = item.seed != null ? (seedValue(item.seed) ?? null) : null;
  const seedMode = SEED_MODES.includes(item.seed_mode) ? item.seed_mode : null;

  // NEVER persist `active_take`: manifest["patches"] is the sole authoritative active truth.
  return {
    id,
    kind,
    in_frame: inFrame,
    out_frame: outFrame,
    snapped_start: snappedStart,
    snapped_end: snappedEnd,
    exit_mode: exitMode,
    prompt: typeof item.prompt === 'string' ? item.prompt : null,
    ai_history: Array.isArray(item.ai_history) ? structuredClone(item.ai_history).filter(record) : [],
    audio_mode: audioMode,
    ref_mode: refMode,
    fade_in: fadeIn,
    fade_out: fadeOut,
    bypass: !!item.bypass,
    seed: parsedSeed,
    seed_mode: seedMode,
    source_take: sourceTake,
    keyframe_image: keyframeImage,
    ...(guideFrame !== undefined ? { guide_frame: guideFrame } : {}),
    ...(keyframeGuides !== undefined ? { keyframe_guides: keyframeGuides } : {}),
    gain_db: gainDb,
    spatial_mask: spatialMask,
    visual_boxes: visualBoxes,
    lock_to_boxes: lockToBoxes,
  };
}

function normalizeSpatialMaskFile(rawFile, { id = '', strict = false, label = 'spatial_mask.file' } = {}) {
  if (!record(rawFile) || typeof rawFile.filename !== 'string' || !rawFile.filename.trim()) {
    if (strict) throw new Error(`Patch ${id} ${label} must be a PNG file descriptor.`);
    return null;
  }
  const filename = rawFile.filename.trim();
  const fileType = rawFile.type;
  const rawSub = typeof rawFile.subfolder === 'string' ? rawFile.subfolder : '';
  const hasBadPath = rawSub.startsWith('/') || rawSub.startsWith('\\') || rawSub.includes(':')
    || rawSub.includes('\0') || rawSub.split(/[\\/]/).includes('..')
    || filename.includes('/') || filename.includes('\\') || filename.includes('..')
    || !filename.toLowerCase().endsWith('.png')
    || !['output', 'input', 'temp'].includes(fileType);
  if (hasBadPath) {
    if (strict) throw new Error(`Patch ${id} ${label} must be a safe PNG inside a ComfyUI folder.`);
    return null;
  }
  const normalizedSub = fileType === 'output' && rawSub.replace(/^[/\\]+|[/\\]+$/g, '') === 'h3_previews'
    ? 'h3_previews'
    : rawSub;
  return { ...structuredClone(rawFile), filename, subfolder: normalizedSub, type: fileType };
}

export function normalizeSpatialMask(raw, { id = '', strict = false, inFrame = null, outFrame = null } = {}) {
  if (!record(raw)) {
    if (strict) throw new Error(`Patch ${id} spatial_mask must be an object.`);
    return null;
  }
  const file = normalizeSpatialMaskFile(raw.file, { id, strict, label: 'spatial_mask.file' });
  if (!file) return null;

  let featherPx = 0;
  if (raw.feather_px != null) {
    const num = typeof raw.feather_px === 'boolean' ? NaN : Number(raw.feather_px);
    if (!Number.isFinite(num) || num < 0 || num > MAX_MASK_FEATHER_PX) {
      if (strict) throw new Error(`Patch ${id} spatial_mask.feather_px must be between 0 and ${MAX_MASK_FEATHER_PX}.`);
      featherPx = Number.isFinite(num) ? Math.max(0, Math.min(MAX_MASK_FEATHER_PX, num)) : 0;
    } else {
      featherPx = Number.isInteger(num) ? num : num;
    }
  }

  let dilationPx;
  if (raw.dilation_px != null) {
    const num = typeof raw.dilation_px === 'boolean' ? NaN : Number(raw.dilation_px);
    if (!Number.isFinite(num) || num < 0 || num > MAX_MASK_DILATION_PX) {
      if (strict) throw new Error(`Patch ${id} spatial_mask.dilation_px must be between 0 and ${MAX_MASK_DILATION_PX}.`);
      if (Number.isFinite(num)) dilationPx = Math.max(0, Math.min(MAX_MASK_DILATION_PX, num));
    } else {
      dilationPx = Number.isInteger(num) ? num : num;
    }
  }

  let invert = false;
  if (raw.invert != null) {
    if (strict && typeof raw.invert !== 'boolean') {
      throw new Error(`Patch ${id} spatial_mask.invert must be true or false.`);
    }
    invert = Boolean(raw.invert);
  }

  let bbox;
  if (raw.bbox != null) {
    const validArr = Array.isArray(raw.bbox) && raw.bbox.length === 4
      && raw.bbox.every((v) => typeof v === 'number' && Number.isFinite(v));
    if (!validArr) {
      if (strict) throw new Error(`Patch ${id} spatial_mask.bbox must be a 4-element [x, y, w, h] list.`);
    } else {
      const [bx, by, bw, bh] = raw.bbox;
      const inRange = bx >= 0 && bx <= 1 && by >= 0 && by <= 1
        && bw > 0 && bh > 0 && bx + bw <= 1 + 1e-6 && by + bh <= 1 + 1e-6;
      if (!inRange) {
        if (strict) throw new Error(`Patch ${id} spatial_mask.bbox must be normalized within [0, 1].`);
      } else {
        bbox = [bx, by, bw, bh];
      }
    }
  }

  let keyframes;
  if (raw.keyframes != null) {
    if (!Array.isArray(raw.keyframes)) {
      if (strict) throw new Error(`Patch ${id} spatial_mask.keyframes must be a list.`);
    } else {
      const normalizedKfs = [];
      const seenFrames = new Set();
      const hasBounds = Number.isInteger(inFrame) && Number.isInteger(outFrame) && outFrame > inFrame;
      for (let idx = 0; idx < raw.keyframes.length; idx++) {
        const entry = raw.keyframes[idx];
        if (!record(entry)) {
          if (strict) throw new Error(`Patch ${id} spatial_mask.keyframes[${idx}] must be an object.`);
          continue;
        }
        const rawF = entry.frame;
        if (typeof rawF === 'boolean' || rawF == null || String(rawF).trim() === '' || !Number.isFinite(Number(rawF))) {
          if (strict) throw new Error(`Patch ${id} spatial_mask.keyframes[${idx}].frame must be a whole number.`);
          continue;
        }
        const numF = Number(rawF);
        if (strict && !Number.isInteger(numF)) {
          throw new Error(`Patch ${id} spatial_mask.keyframes[${idx}].frame must be a whole number.`);
        }
        let frame = Math.round(numF);
        if (frame < 0) {
          if (strict) throw new Error(`Patch ${id} spatial_mask.keyframes[${idx}].frame (${frame}) must be >= 0.`);
          frame = 0;
        }
        if (hasBounds && (frame < inFrame || frame >= outFrame)) {
          if (strict) {
            throw new Error(
              `Patch ${id} spatial_mask.keyframes[${idx}].frame (${frame}) must be within [${inFrame}, ${outFrame}).`
            );
          }
          frame = Math.max(inFrame, Math.min(outFrame - 1, frame));
        }
        if (seenFrames.has(frame)) {
          if (strict) throw new Error(`Patch ${id} spatial_mask.keyframes contains duplicate frame ${frame}.`);
          continue;
        }
        seenFrames.add(frame);

        const kfNorm = { frame };
        let badTransform = false;
        for (const [field, fallback, positiveOnly] of [
          ['tx', 0, false],
          ['ty', 0, false],
          ['sx', 1, true],
          ['sy', 1, true],
          ['rot_deg', 0, false],
        ]) {
          const rawVal = entry[field];
          if (rawVal == null) {
            kfNorm[field] = fallback;
          } else {
            const num = typeof rawVal === 'boolean' || String(rawVal).trim() === '' ? NaN : Number(rawVal);
            if (!Number.isFinite(num)) {
              if (strict) throw new Error(`Patch ${id} spatial_mask.keyframes[${idx}].${field} must be a finite number.`);
              badTransform = true;
              break;
            }
            if (positiveOnly && num <= 0) {
              if (strict) throw new Error(`Patch ${id} spatial_mask.keyframes[${idx}].${field} must be > 0.`);
              badTransform = true;
              break;
            }
            kfNorm[field] = num;
          }
        }
        if (badTransform) continue;

        if (entry.file != null) {
          const kfFile = normalizeSpatialMaskFile(entry.file, {
            id,
            strict,
            label: `spatial_mask.keyframes[${idx}].file`,
          });
          if (kfFile) kfNorm.file = kfFile;
        }
        normalizedKfs.push(kfNorm);
      }
      normalizedKfs.sort((a, b) => a.frame - b.frame);
      if (normalizedKfs.length) keyframes = normalizedKfs;
    }
  }

  return {
    file,
    feather_px: featherPx,
    invert,
    ...(dilationPx !== undefined ? { dilation_px: dilationPx } : {}),
    ...(bbox ? { bbox } : {}),
    ...(keyframes ? { keyframes } : {}),
  };
}

export function resolveSpatialMaskAtFrame(spatialMask, frame) {
  if (!record(spatialMask) || !record(spatialMask.file)) return null;
  const base = structuredClone(spatialMask);
  const kfs = Array.isArray(base.keyframes) && base.keyframes.length
    ? [...base.keyframes].sort((a, b) => a.frame - b.frame)
    : null;
  if (!kfs) return base;

  const f = Number.isFinite(Number(frame)) ? Number(frame) : kfs[0].frame;
  const activeFileUpTo = (idx) => {
    for (let i = idx; i >= 0; i--) {
      if (record(kfs[i].file)) return structuredClone(kfs[i].file);
    }
    return structuredClone(base.file);
  };

  let resolvedFile;
  let tx = 0, ty = 0, sx = 1, sy = 1, rotDeg = 0;
  if (f <= kfs[0].frame) {
    const kf = kfs[0];
    resolvedFile = activeFileUpTo(0);
    tx = Number(kf.tx ?? 0);
    ty = Number(kf.ty ?? 0);
    sx = Number(kf.sx ?? 1);
    sy = Number(kf.sy ?? 1);
    rotDeg = Number(kf.rot_deg ?? 0);
  } else if (f >= kfs[kfs.length - 1].frame) {
    const lastIdx = kfs.length - 1;
    const kf = kfs[lastIdx];
    resolvedFile = activeFileUpTo(lastIdx);
    tx = Number(kf.tx ?? 0);
    ty = Number(kf.ty ?? 0);
    sx = Number(kf.sx ?? 1);
    sy = Number(kf.sy ?? 1);
    rotDeg = Number(kf.rot_deg ?? 0);
  } else {
    resolvedFile = structuredClone(base.file);
    for (let i = 0; i < kfs.length - 1; i++) {
      const a = kfs[i];
      const b = kfs[i + 1];
      if (f >= a.frame && f <= b.frame) {
        if (f === b.frame) {
          resolvedFile = activeFileUpTo(i + 1);
          tx = Number(b.tx ?? 0);
          ty = Number(b.ty ?? 0);
          sx = Number(b.sx ?? 1);
          sy = Number(b.sy ?? 1);
          rotDeg = Number(b.rot_deg ?? 0);
        } else {
          const span = b.frame - a.frame;
          const t = span > 0 ? (f - a.frame) / span : 0;
          resolvedFile = activeFileUpTo(i);
          tx = Number(a.tx ?? 0) + t * (Number(b.tx ?? 0) - Number(a.tx ?? 0));
          ty = Number(a.ty ?? 0) + t * (Number(b.ty ?? 0) - Number(a.ty ?? 0));
          sx = Number(a.sx ?? 1) + t * (Number(b.sx ?? 1) - Number(a.sx ?? 1));
          sy = Number(a.sy ?? 1) + t * (Number(b.sy ?? 1) - Number(a.sy ?? 1));
          rotDeg = Number(a.rot_deg ?? 0) + t * (Number(b.rot_deg ?? 0) - Number(a.rot_deg ?? 0));
        }
        break;
      }
    }
  }

  return {
    ...base,
    file: resolvedFile,
    keyframes: [{ frame: Math.round(f), tx, ty, sx, sy, rot_deg: rotDeg }],
  };
}

function parsePatches(raw) {
  if (!Array.isArray(raw) || !raw.length) return [];
  const seen = new Set();
  const parsed = [];
  for (const item of raw) {
    const entry = normalizePatchRecord(item, { defaultFadeOut: false, strict: false });
    if (!entry || seen.has(entry.id)) continue;
    seen.add(entry.id);
    parsed.push(entry);
  }
  return parsed;
}

function serializePatches(patches) {
  if (!Array.isArray(patches) || !patches.length) return [];
  return patches.map((item) => normalizePatchRecord(item, { defaultFadeOut: false, strict: false })).filter(Boolean);
}

function parseMarkers(raw) {
  if (!Array.isArray(raw) || !raw.length) return [];
  const seen = new Set();
  const parsed = [];
  for (const item of raw) {
    if (!record(item) || typeof item.id !== 'string' || !item.id.trim() || seen.has(item.id)) continue;
    if (!Number.isFinite(Number(item.frame)) || Number(item.frame) < 0) continue;
    seen.add(item.id);
    const notes = typeof item.notes === 'string' ? item.notes.trim() : '';
    parsed.push({
      id: item.id.trim(),
      frame: Math.max(0, Math.round(Number(item.frame))),
      label: typeof item.label === 'string' ? item.label : '',
      color: typeof item.color === 'string' && item.color.trim() ? item.color.trim() : DEFAULT_MARKER_COLOR,
      ...(notes ? { notes } : {}),
    });
  }
  return parsed;
}

function parseClipEdits(box) {
  const patches = parsePatches(box.patches);
  const freeze = parseFreeze(box.freeze);
  const colorGrade = normalizeColorGrade(box.color_grade);
  const keepGrade = colorGrade && (isColorGradeActive(colorGrade) || colorGrade.enabled === false);
  const rawSpeed = box.speed;
  const validSpeed = typeof rawSpeed === 'number' && Number.isFinite(rawSpeed) && rawSpeed >= MIN_CLIP_SPEED && rawSpeed <= MAX_CLIP_SPEED && rawSpeed !== DEFAULT_CLIP_SPEED;
  const cropX = normalizeCropX(box.crop_x);
  return {
    ...(Number.isInteger(box.trim_in) && box.trim_in > 0 ? { trim_in: box.trim_in } : {}),
    ...(Number.isInteger(box.trim_out) && box.trim_out > 0 ? { trim_out: box.trim_out } : {}),
    ...(typeof box.source_take === 'string' && box.source_take.trim() ? { source_take: box.source_take } : {}),
    ...(typeof box.audio_source_take === 'string' && box.audio_source_take.trim() ? { audio_source_take: box.audio_source_take } : {}),
    ...(typeof box.source_box === 'string' && box.source_box.trim() ? { source_box: box.source_box } : {}),
    ...(freeze ? { freeze } : {}),
    ...(validSpeed ? { speed: rawSpeed } : {}),
    ...(box.reverse === true ? { reverse: true } : {}),
    ...(box.audio_pitch_preserve === false ? { audio_pitch_preserve: false } : {}),
    ...(box.disabled === true ? { disabled: true } : {}),
    ...(cropX !== 0 ? { crop_x: cropX } : {}),
    ...(keepGrade ? { color_grade: colorGrade } : {}),
    ...(patches.length ? { patches } : {}),
    ...(record(box.generative_extend) ? { generative_extend: structuredClone(box.generative_extend) } : {}),
  };
}

function serializeClipEdits(box) {
  const patches = serializePatches(box.patches);
  const freeze = parseFreeze(box.freeze);
  const colorGrade = normalizeColorGrade(box.color_grade);
  const keepGrade = colorGrade && (isColorGradeActive(colorGrade) || colorGrade.enabled === false);
  const rawSpeed = box.speed;
  const validSpeed = typeof rawSpeed === 'number' && Number.isFinite(rawSpeed) && rawSpeed >= MIN_CLIP_SPEED && rawSpeed <= MAX_CLIP_SPEED && rawSpeed !== DEFAULT_CLIP_SPEED;
  const cropX = normalizeCropX(box.crop_x);
  return {
    ...(Number.isInteger(box.trim_in) && box.trim_in > 0 ? { trim_in: box.trim_in } : {}),
    ...(Number.isInteger(box.trim_out) && box.trim_out > 0 ? { trim_out: box.trim_out } : {}),
    ...(typeof box.source_take === 'string' && box.source_take.trim() ? { source_take: box.source_take } : {}),
    ...(typeof box.audio_source_take === 'string' && box.audio_source_take.trim() ? { audio_source_take: box.audio_source_take } : {}),
    ...(typeof box.source_box === 'string' && box.source_box.trim() ? { source_box: box.source_box } : {}),
    ...(freeze ? { freeze } : {}),
    ...(validSpeed ? { speed: rawSpeed } : {}),
    ...(box.reverse === true ? { reverse: true } : {}),
    ...(box.audio_pitch_preserve === false ? { audio_pitch_preserve: false } : {}),
    ...(box.disabled === true ? { disabled: true } : {}),
    ...(cropX !== 0 ? { crop_x: cropX } : {}),
    ...(keepGrade ? { color_grade: colorGrade } : {}),
    ...(patches.length ? { patches } : {}),
    ...(record(box.generative_extend) ? { generative_extend: structuredClone(box.generative_extend) } : {}),
  };
}

function parseBible(raw) {
  const copy = structuredClone(raw);
  const entities = Array.isArray(copy.entities) ? copy.entities.filter(record) : [];
  copy.entities = entities.map((entity) => {
    const item = {
      ...entity,
      id: typeof entity.id === 'string' ? entity.id : '',
      name: typeof entity.name === 'string' ? entity.name : '',
      kind: typeof entity.kind === 'string' ? entity.kind : 'character',
      description: typeof entity.description === 'string' ? entity.description : '',
      pictures: Array.isArray(entity.pictures) ? entity.pictures.filter((p) => typeof p === 'string') : [],
    };
    if (Object.hasOwn(item, 'aliases')) {
      item.aliases = Array.isArray(item.aliases) ? item.aliases.filter((a) => typeof a === 'string') : [];
    }
    if (Object.hasOwn(item, 'looks')) {
      item.looks = Array.isArray(item.looks) ? item.looks.filter(record) : [];
    }
    if (Object.hasOwn(item, 'pins')) {
      item.pins = Array.isArray(item.pins) ? item.pins.filter(record) : [];
    }
    return item;
  });
  return copy;
}

function parseSchedule(raw) {
  const copy = structuredClone(raw);
  copy.entities = Array.isArray(copy.entities) ? copy.entities.filter((id) => typeof id === 'string') : [];
  return copy;
}

function parseDialogue(raw) {
  const copy = structuredClone(raw);
  if (Object.hasOwn(copy, 'cues')) {
    copy.cues = Array.isArray(copy.cues) ? copy.cues.filter(record) : [];
  }
  if (Object.hasOwn(copy, 'observed')) {
    copy.observed = Array.isArray(copy.observed) ? copy.observed.filter(record) : [];
  }
  return copy;
}

export function parseState(text) {
  let data;
  try {
    data = parseJSON(text || '{}');
  } catch {
    data = {};
  }
  if (!data || typeof data !== 'object' || Array.isArray(data)) data = {};
  const boxes = Array.isArray(data.boxes) ? data.boxes.filter((box) => box && typeof box === 'object') : [];
  const markers = parseMarkers(data.markers);
  const videoSlices = Array.isArray(data.video_slices) ? data.video_slices.filter((item) => typeof item === 'string' && item) : [];
  const pictures = Array.isArray(data.pictures) ? structuredClone(data.pictures).filter(record) : [];
  const voiceClips = Array.isArray(data.voice_clips) ? structuredClone(data.voice_clips).filter(record) : [];
  return {
    ...(Array.isArray(data.tracks) ? {tracks:structuredClone(data.tracks).filter(record)} : {}),
    ...(Array.isArray(data.text_lanes) ? {text_lanes:structuredClone(data.text_lanes).filter(record)} : {}),
    ...(Array.isArray(data.overlap_switches) ? {overlap_switches:structuredClone(data.overlap_switches).filter(record)} : {}),
    prompt: typeof data.prompt === 'string' ? data.prompt : '',
    ...(record(data.reference_preparation) ? {reference_preparation:structuredClone(data.reference_preparation)} : {}),
    ...(record(data.still_prompt_preparation) ? {still_prompt_preparation:structuredClone(data.still_prompt_preparation)} : {}),
    ...(record(data.continuity)?{continuity:structuredClone(data.continuity)}:{}),
    ...(Array.isArray(data.still_requests) ? {still_requests:structuredClone(data.still_requests).filter(record)} : {}),
    ...(data.timed_text && typeof data.timed_text === 'object'
      ? { timed_text: structuredClone(data.timed_text) } : {}),
    ...(data.reference_descriptions && typeof data.reference_descriptions === 'object'
      ? { reference_descriptions: structuredClone(data.reference_descriptions) } : {}),
    ...(record(data.reference_replacements) ? {
      reference_replacements: Object.fromEntries(
        Object.entries(structuredClone(data.reference_replacements)).filter(([, item]) => record(item)),
      ),
    } : {}),
    ...(data.context_noise === true ? {context_noise: true} : {}),
    ...(data.continuation_guide === false || data.continuation_guide === 'auto' ? {continuation_guide: data.continuation_guide} : {}),
    ...(Number.isInteger(data.audio_feather) && data.audio_feather > 0 ? {audio_feather: data.audio_feather} : {}),
    ...(data.audio_continuation === 'guide' ? {audio_continuation: 'guide'} : {}),
    ...(typeof data.vae_calibrator_strength === 'number' && Number.isFinite(data.vae_calibrator_strength)
      && data.vae_calibrator_strength > 0 && data.vae_calibrator_strength <= 1
      ? {vae_calibrator_strength: data.vae_calibrator_strength} : {}),
    ...(videoSlices.length ? {video_slices: videoSlices} : {}),
    ...(Array.isArray(data.disabled_refs) ? { disabled_refs: data.disabled_refs.filter((item) => typeof item === 'string') } : {}),
    ...(Array.isArray(data.refmods) ? { refmods: structuredClone(data.refmods).filter(record) } : {}),
    ...(Array.isArray(data.audio_clips) ? { audio_clips: structuredClone(data.audio_clips).filter(record) } : {}),
    ...(pictures.length ? { pictures } : {}),
    ...(voiceClips.length ? { voice_clips: voiceClips } : {}),
    ...(data.qwen && typeof data.qwen === 'object' ? { qwen: structuredClone(data.qwen) } : {}),
    ...(Array.isArray(data.plates) ? { plates: structuredClone(data.plates).filter(record).map(({pending, job, ...p}) => p) } : {}),
    ...(record(data.bible) ? { bible: parseBible(data.bible) } : {}),
    ...(record(data.story) ? { story: parseStoryMeta(data.story) } : {}),
    ...(Array.isArray(data.bridges) ? { bridges: structuredClone(data.bridges).filter(record) } : {}),
    ...(Array.isArray(data.cut_transitions) ? { cut_transitions: structuredClone(data.cut_transitions).filter(record) } : {}),
    ...(record(data.dialogue) ? { dialogue: parseDialogue(data.dialogue) } : {}),
    ...(Array.isArray(data.requires) ? { requires: data.requires.filter((item) => typeof item === 'string') } : {}),
    ...(Number.isInteger(data.max_frames) ? { max_frames: data.max_frames } : {}),
    ...(normalizeLookLut(data.look_lut) ? { look_lut: normalizeLookLut(data.look_lut) } : {}),
    ...(markers.length ? { markers } : {}),
    boxes: boxes.map((box, index) => {
      const promptSpec = record(box.prompt_spec) ? normalizePromptSpec(box.prompt_spec) : null;
      return {
      ...(Object.hasOwn(box,'track') ? {track:box.track,start:box.start} : {}),
      id: String(box.id || `box${index + 1}`),
      frames: Number.isFinite(box.frames) ? Math.round(box.frames)
        : Number.isFinite(box.seconds) ? Math.round(box.seconds * FPS) : null,
      prompt: promptSpec ? compilePromptSpec(promptSpec) : (typeof box.prompt === 'string' ? box.prompt : ''),
      ...(promptSpec ? { prompt_spec: promptSpec } : {}),
      seed: seedValue(box.seed),
      ...(box.seed_mode === 'randomize' ? {seed_mode:'randomize'} : {}),
      cut: !!box.cut,
      first: slotName(box.first),
      last: slotName(box.last),
      ...(box.exact === true ? { exact: true } : {}),
      ...(box.imported === true ? { imported: true } : {}),
      ...(typeof box.import_name === 'string' && box.import_name ? { import_name: box.import_name } : {}),
      ...(box.flf_refmods === true ? { flf_refmods: true } : {}),
      ...(box.loop_to_start === true ? { loop_to_start: true } : {}),
      ...(box.cut && box.new_scene ? { new_scene: true } : {}),
      ...(box.memory ? { memory: box.memory } : {}),
      ...(Array.isArray(box.memories) ? { memories: structuredClone(box.memories).filter(record) } : {}),
      ...(Array.isArray(box.plate_changes) ? { plate_changes: structuredClone(box.plate_changes).filter(record) } : {}),
      ...(Array.isArray(box.plate_edits) ? { plate_edits: structuredClone(box.plate_edits).filter(record).map(({pending, job, ...p}) => p) } : {}),
      ...(Array.isArray(box.previews) && box.previews.length
        ? { previews: box.previews.filter((p) => p && typeof p === 'object')
          .map((p) => cleanPreview(p, true)) } : {}),
      ...(record(box.cast) ? { cast: structuredClone(box.cast) } : {}),
      ...(record(box.schedule) ? { schedule: parseSchedule(box.schedule) } : {}),
      ...(record(box.join) ? { join: structuredClone(box.join) } : {}),
      ...(record(box.source) ? { source: structuredClone(box.source) } : {}),
      ...(typeof box.beat === 'string' && box.beat ? { beat: box.beat } : {}),
      ...(typeof box.ending_summary === 'string' && box.ending_summary ? { ending_summary: box.ending_summary } : {}),
      ...(box.story_outdated === true ? { story_outdated: true } : {}),
      ...(box.prompt_origin === 'manual' || box.prompt_origin === 'ai' ? { prompt_origin: box.prompt_origin } : {}),
      ...(box.dialogue === 'manual' ? { dialogue: 'manual' } : {}),
      ...(record(box.scene_map) ? { scene_map: normalizeSceneMap(box.scene_map) } : {}),
      ...(Array.isArray(box.lora_overrides) && box.lora_overrides.length
        ? { lora_overrides: normalizeLoraOverrides(box.lora_overrides) } : {}),
      ...(clipColor(box) ? { color: clipColor(box) } : {}),
      ...parseClipEdits(box),
      ...parseLayers(box),
    };}),
  };
}

export function serialize(state) {
  const requires = requiredFeatures(state);
  const markers = parseMarkers(state.markers);
  return stringifyJSON({
    version: 1,
    ...(requires.length ? { requires } : {}),
    ...(tracks.enabled(state) ? {tracks:state.tracks.map((t) => {
      if (!t || typeof t !== 'object' || t.locked !== false) return t;
      const copy = { ...t };
      delete copy.locked;
      return copy;
    })} : {}),
    ...(state.text_lanes ? {text_lanes:state.text_lanes} : {}),
    ...(state.overlap_switches ? {overlap_switches:state.overlap_switches} : {}),
    prompt: state.prompt,
    ...(state.reference_preparation ? {reference_preparation:state.reference_preparation} : {}),
    ...(state.still_prompt_preparation ? {still_prompt_preparation:state.still_prompt_preparation} : {}),
    ...(state.continuity?{continuity:state.continuity}:{}),
    ...(state.still_requests ? {still_requests:state.still_requests} : {}),
    ...(state.timed_text ? { timed_text: state.timed_text } : {}),
    ...(state.reference_descriptions ? { reference_descriptions: state.reference_descriptions } : {}),
    ...(Object.keys(state.reference_replacements ?? {}).length ? {reference_replacements:state.reference_replacements} : {}),
    ...(state.context_noise === true ? {context_noise: true} : {}),
    ...(state.continuation_guide === false || state.continuation_guide === 'auto' ? {continuation_guide: state.continuation_guide} : {}),
    ...(state.audio_feather > 0 ? {audio_feather: state.audio_feather} : {}),
    ...(state.audio_continuation === 'guide' ? {audio_continuation: 'guide'} : {}),
    ...(typeof state.vae_calibrator_strength === 'number' && Number.isFinite(state.vae_calibrator_strength)
      && state.vae_calibrator_strength > 0 && state.vae_calibrator_strength <= 1
      ? {vae_calibrator_strength: state.vae_calibrator_strength} : {}),
    ...(state.video_slices?.length ? {video_slices: state.video_slices} : {}),
    ...(state.disabled_refs ? { disabled_refs: state.disabled_refs } : {}),
    ...(state.refmods ? { refmods: state.refmods } : {}),
    ...(state.audio_clips ? { audio_clips: state.audio_clips } : {}),
    ...(state.pictures?.length ? { pictures: state.pictures } : {}),
    ...(state.voice_clips?.length ? { voice_clips: state.voice_clips } : {}),
    ...(state.qwen ? { qwen: state.qwen } : {}),
    ...(state.plates ? { plates: state.plates } : {}),
    ...(state.bible ? { bible: state.bible } : {}),
    ...(record(state.story) ? { story: parseStoryMeta(state.story) } : {}),
    ...(keptBridges(state).length ? { bridges: keptBridges(state) } : {}),
    ...(keptCutTransitions(state).length ? { cut_transitions: keptCutTransitions(state) } : {}),
    ...(state.dialogue ? { dialogue: state.dialogue } : {}),
    ...(Number.isInteger(state.max_frames) ? { max_frames: state.max_frames } : {}),
    ...(normalizeLookLut(state.look_lut) ? { look_lut: normalizeLookLut(state.look_lut) } : {}),
    ...(markers.length ? { markers } : {}),
    boxes: state.boxes.map((box) => {
      const boxSpec = record(box.prompt_spec) ? normalizePromptSpec(box.prompt_spec) : null;
      return {
      ...(tracks.enabled(state) ? {track:box.track,start:box.start} : {}),
      id: box.id, frames: box.frames,
      prompt: boxSpec ? compilePromptSpec(boxSpec) : box.prompt,
      ...(boxSpec ? { prompt_spec: boxSpec } : {}),
      seed: box.seed, cut: !!box.cut,
      ...(box.seed_mode === 'randomize' ? {seed_mode:'randomize'} : {}),
      first: box.first || '', last: box.last || '',
      ...(box.exact ? { exact: true } : {}),
      ...(box.imported === true ? { imported: true } : {}),
      ...(typeof box.import_name === 'string' && box.import_name ? { import_name: box.import_name } : {}),
      ...(box.flf_refmods ? { flf_refmods: true } : {}),
      ...(box.loop_to_start === true ? { loop_to_start: true } : {}),
      ...(box.new_scene ? { new_scene: true } : {}),
      ...(box.memory ? { memory: box.memory } : {}),
      ...(box.memories ? { memories: box.memories } : {}),
      ...(box.plate_changes ? { plate_changes: box.plate_changes } : {}),
      ...(box.plate_edits ? { plate_edits: box.plate_edits } : {}),
      ...(box.previews?.length ? { previews: box.previews.map((p) => cleanPreview(p)) } : {}),
      ...(box.cast ? { cast: box.cast } : {}),
      ...(box.schedule ? { schedule: box.schedule } : {}),
      ...(box.join ? { join: box.join } : {}),
      ...(box.source ? { source: box.source } : {}),
      ...(typeof box.beat === 'string' && box.beat ? { beat: box.beat } : {}),
      ...(typeof box.ending_summary === 'string' && box.ending_summary ? { ending_summary: box.ending_summary } : {}),
      ...(box.story_outdated === true ? { story_outdated: true } : {}),
      ...(box.prompt_origin === 'manual' || box.prompt_origin === 'ai' ? { prompt_origin: box.prompt_origin } : {}),
      ...(box.dialogue === 'manual' ? { dialogue: 'manual' } : {}),
      ...(box.scene_map ? { scene_map: box.scene_map } : {}),
      ...(Array.isArray(box.lora_overrides) && box.lora_overrides.length
        ? { lora_overrides: normalizeLoraOverrides(box.lora_overrides) } : {}),
      ...(clipColor(box) ? { color: clipColor(box) } : {}),
      ...serializeClipEdits(box),
      ...(box.layers?.length ? {
        layers: box.layers.map((layer) => {
          const lSpec = record(layer.prompt_spec) ? normalizePromptSpec(layer.prompt_spec) : null;
          const outLayer = layer.previews?.length
            ? { ...layer, previews: layer.previews.map((p) => cleanPreview(p)) }
            : { ...layer };
          if (lSpec) {
            outLayer.prompt_spec = lSpec;
            outLayer.prompt = compilePromptSpec(lSpec);
          } else {
            delete outLayer.prompt_spec;
          }
          return outLayer;
        }),
        switch: box.switch,
      } : {}),
    };}),
  });
}

export const LAYERS_FEATURE = 'video-layers-1';
export const CLIP_EDITS_FEATURE = 'clip-edits-1';
export const IMPORTED_VIDEOS_FEATURE = 'imported-videos-1';
export const JOIN_BRIDGES_FEATURE = 'join-bridges-1';
export const STRUCTURED_PROMPTS_FEATURE = STRUCTURED_PROMPTS_TOKEN;
export const CUT_TRANSITIONS_FEATURE = 'cut-transitions-1';
export const CUT_TRANSITION_TYPES = ['none', 'cross_dissolve', 'dip_to_black', 'dip_to_white', 'wipe'];
export const WIPE_DIRECTIONS = ['left', 'right', 'up', 'down'];
export const CUT_TRANSITION_MAX_FRAMES = 72;
export const CLIP_LORAS_FEATURE = 'clip-loras-1';
export const AUDIO_MIX_FEATURE = 'audio-mix-1';
export const AUDIO_GAIN_MIN_DB = -60;
export const AUDIO_GAIN_MAX_DB = 24;
export const AUDIO_VOLUME_KEYFRAMES_MAX = 256;
export const AUDIO_VOLUME_KEYFRAME_EPSILON_SEC = 1e-4;
// Reader features this editor writes into "requires" when the file depends on them, as timeline.REQUIRES lists them.
export const OWN_FEATURES = ['dialogue-cues-1', 'replacement-bridges-1', JOIN_BRIDGES_FEATURE, AUDIO_WINDOWS_FEATURE, THROUGH_BRIDGES_FEATURE, LAYERS_FEATURE, tracks.FEATURE,
  SCENE_MAP_FEATURE, CLIP_EDITS_FEATURE, IMPORTED_VIDEOS_FEATURE, STRUCTURED_PROMPTS_FEATURE, CUT_TRANSITIONS_FEATURE, CLIP_LORAS_FEATURE, AUDIO_MIX_FEATURE];

export function normalizeVolumeKeyframes(raw, durationSec = null) {
  if (!Array.isArray(raw) || raw.length === 0) return [];
  const hasDur = durationSec !== null && durationSec !== undefined && Number.isFinite(Number(durationSec)) && Number(durationSec) > 0;
  const dur = hasDur ? Number(durationSec) : null;
  const parsed = [];
  for (let idx = 0; idx < raw.length; idx += 1) {
    const item = raw[idx];
    if (!record(item)) continue;
    if (typeof item.t_sec === 'boolean' || typeof item.gain_db === 'boolean') continue;
    const rawT = Number(item.t_sec);
    const rawDb = Number(item.gain_db);
    if (!Number.isFinite(rawT) || !Number.isFinite(rawDb)) continue;
    const clampedT = dur !== null ? Math.max(0, Math.min(dur, rawT)) : Math.max(0, rawT);
    const roundedT = Number(clampedT.toFixed(4));
    const safeT = Math.max(0, dur !== null ? Math.min(dur, roundedT) : roundedT);
    const clampedDb = Math.max(AUDIO_GAIN_MIN_DB, Math.min(AUDIO_GAIN_MAX_DB, rawDb));
    parsed.push({
      t_sec: safeT,
      gain_db: Number(clampedDb.toFixed(3)),
      idx,
    });
  }
  parsed.sort((a, b) => (a.t_sec - b.t_sec) || (a.idx - b.idx));
  const deduped = [];
  for (const entry of parsed) {
    const prev = deduped[deduped.length - 1];
    if (prev && Math.abs(entry.t_sec - prev.t_sec) <= AUDIO_VOLUME_KEYFRAME_EPSILON_SEC + 1e-12) {
      if (entry.idx > prev.idx) {
        deduped[deduped.length - 1] = entry;
      }
    } else {
      deduped.push(entry);
    }
  }
  const out = deduped.map(({ t_sec, gain_db }) => ({ t_sec, gain_db }));
  return out.length > AUDIO_VOLUME_KEYFRAMES_MAX ? out.slice(0, AUDIO_VOLUME_KEYFRAMES_MAX) : out;
}

export function hasAudioClipMix(clip) {
  if (!record(clip)) return false;
  const gainDb = typeof clip.gain_db === 'number' && Number.isFinite(clip.gain_db) ? clip.gain_db : 0;
  const fadeIn = typeof clip.fade_in_sec === 'number' && Number.isFinite(clip.fade_in_sec) ? clip.fade_in_sec : 0;
  const fadeOut = typeof clip.fade_out_sec === 'number' && Number.isFinite(clip.fade_out_sec) ? clip.fade_out_sec : 0;
  const hasKfs = Array.isArray(clip.volume_keyframes) && clip.volume_keyframes.length > 0;
  return gainDb !== 0 || fadeIn > 0 || fadeOut > 0 || hasKfs || clip.muted === true || clip.solo === true;
}

export function clampAudioFades(fadeInSec, fadeOutSec, durationSec, changed = null) {
  const dur = Number.isFinite(Number(durationSec)) && Number(durationSec) > 0 ? Number(durationSec) : 0;
  let fin = Number.isFinite(Number(fadeInSec)) && Number(fadeInSec) > 0 ? Number(fadeInSec) : 0;
  let fout = Number.isFinite(Number(fadeOutSec)) && Number(fadeOutSec) > 0 ? Number(fadeOutSec) : 0;
  if (dur <= 0) return { fade_in_sec: 0, fade_out_sec: 0 };
  if (changed === 'fade_in_sec') {
    fout = Math.min(fout, dur);
    fin = Math.min(fin, Math.max(0, dur - fout));
  } else if (changed === 'fade_out_sec') {
    fin = Math.min(fin, dur);
    fout = Math.min(fout, Math.max(0, dur - fin));
  } else if (fin + fout > dur && fin + fout > 0) {
    const scale = dur / (fin + fout);
    fin *= scale;
    fout *= scale;
  }
  return {
    fade_in_sec: Number(fin.toFixed(4)),
    fade_out_sec: Number(fout.toFixed(4)),
  };
}

export function setAudioClipMix(clip, patch = {}) {
  if (!record(clip)) return clip;
  const dur = Number.isFinite(Number(clip.duration)) && Number(clip.duration) > 0 ? Number(clip.duration) : 0;
  if (Object.hasOwn(patch, 'gain_db')) {
    const raw = Number(patch.gain_db);
    if (Number.isFinite(raw)) {
      const clamped = Number(Math.max(AUDIO_GAIN_MIN_DB, Math.min(AUDIO_GAIN_MAX_DB, raw)).toFixed(3));
      if (clamped === 0) delete clip.gain_db;
      else clip.gain_db = clamped;
    }
  }
  const hasIn = Object.hasOwn(patch, 'fade_in_sec');
  const hasOut = Object.hasOwn(patch, 'fade_out_sec');
  if (hasIn || hasOut) {
    const nextIn = hasIn ? Number(patch.fade_in_sec) : (Number(clip.fade_in_sec) || 0);
    const nextOut = hasOut ? Number(patch.fade_out_sec) : (Number(clip.fade_out_sec) || 0);
    const changed = hasIn && !hasOut ? 'fade_in_sec' : (!hasIn && hasOut ? 'fade_out_sec' : null);
    const clamped = clampAudioFades(nextIn, nextOut, dur, changed);
    if (clamped.fade_in_sec > 0) clip.fade_in_sec = clamped.fade_in_sec;
    else delete clip.fade_in_sec;
    if (clamped.fade_out_sec > 0) clip.fade_out_sec = clamped.fade_out_sec;
    else delete clip.fade_out_sec;
  }
  if (Object.hasOwn(patch, 'volume_keyframes')) {
    const normalized = normalizeVolumeKeyframes(patch.volume_keyframes, dur > 0 ? dur : null);
    if (normalized.length > 0) clip.volume_keyframes = normalized;
    else delete clip.volume_keyframes;
  }
  if (Object.hasOwn(patch, 'muted')) {
    if (patch.muted === true) clip.muted = true;
    else delete clip.muted;
  }
  if (Object.hasOwn(patch, 'solo')) {
    if (patch.solo === true) clip.solo = true;
    else delete clip.solo;
  }
  return clip;
}

export function normalizeLoraOverrides(raw) {
  if (!Array.isArray(raw)) return [];
  const out = [];
  for (const item of raw) {
    if (!record(item)) continue;
    const name = typeof item.name === 'string' ? item.name.trim() : '';
    if (!name) continue;
    const sm = Number.isFinite(Number(item.strength_model)) && typeof item.strength_model !== 'boolean'
      ? Number(item.strength_model) : 1.0;
    const hasClip = item.strength_clip !== undefined && item.strength_clip !== null && item.strength_clip !== ''
      && typeof item.strength_clip !== 'boolean' && Number.isFinite(Number(item.strength_clip));
    const entry = {
      name,
      strength_model: sm,
      ...(hasClip ? { strength_clip: Number(item.strength_clip) } : {}),
      enabled: item.enabled === false ? false : true,
    };
    out.push(entry);
  }
  return out;
}

export function hasClipLoras(state) {
  return (state?.boxes ?? []).some((box) => Array.isArray(box?.lora_overrides) && box.lora_overrides.length > 0);
}

export function hasStructuredPrompts(state) {
  return (state?.boxes ?? []).some((box) => record(box?.prompt_spec) || (box?.layers ?? []).some((layer) => record(layer?.prompt_spec)));
}

export function hasClipEdits(state) {
  if ((state?.markers?.length ?? 0) > 0) return true;
  if (normalizeLookLut(state?.look_lut)) return true;
  return (state?.boxes ?? []).some((box) =>
    (Number.isInteger(box?.trim_in) && box.trim_in > 0)
    || box?.trim_out != null
    || (typeof box?.source_take === 'string' && box.source_take.trim().length > 0)
    || (typeof box?.audio_source_take === 'string' && box.audio_source_take.trim().length > 0)
    || box?.freeze != null
    || isClipRetimed(box)
    || box?.audio_pitch_preserve === false
    || box?.disabled === true
    || clipCropX(box) !== 0
    || (box?.color_grade != null && (isColorGradeActive(box.color_grade) || box.color_grade?.enabled === false))
    || (Array.isArray(box?.patches) && box.patches.length > 0)
    || record(box?.generative_extend));
}

// What the Timeline needs a reader to understand: this editor's features in use, and any newer one it was given.
export function requiredFeatures(state) {
  const own = [];
  if (tracks.enabled(state)) own.push(tracks.FEATURE);
  if ((state.audio_clips ?? []).some(clip => Object.hasOwn(clip, 'box_windows'))) own.push(AUDIO_WINDOWS_FEATURE);
  if ((state.audio_clips ?? []).some(clip => clip.through_bridges === true)) own.push(THROUGH_BRIDGES_FEATURE);
  if ((state.audio_clips ?? []).some(hasAudioClipMix)) own.push(AUDIO_MIX_FEATURE);
  if (state.dialogue?.cues?.length || state.dialogue?.observed?.length
    || (state.audio_clips ?? []).some((clip) => clip.locked === true)) own.push('dialogue-cues-1');
  if (keptBridges(state).some(isReplacement)) own.push('replacement-bridges-1');
  if (keptBridges(state).some(bridgeNeedsJoinFeature)) own.push(JOIN_BRIDGES_FEATURE);
  if (hasLayers(state)) own.push(LAYERS_FEATURE);
  if (state.boxes.some(box => box.scene_map?.on)) own.push(SCENE_MAP_FEATURE);
  if (hasClipEdits(state)) own.push(CLIP_EDITS_FEATURE);
  if (state.boxes.some(box => box.imported === true)) own.push(IMPORTED_VIDEOS_FEATURE);
  if (hasStructuredPrompts(state)) own.push(STRUCTURED_PROMPTS_FEATURE);
  if (keptCutTransitions(state).length) own.push(CUT_TRANSITIONS_FEATURE);
  if (hasClipLoras(state)) own.push(CLIP_LORAS_FEATURE);
  return [...new Set([...(state.requires ?? []).filter((item) => !OWN_FEATURES.includes(item)), ...own])].sort();
}

// The features a newer Studio wrote that this one can't read: such a Timeline opens read-only, because saving it
// would drop every field this editor doesn't copy.
export function unknownFeatures(state) {
  return [...new Set((state.requires ?? []).filter((item) => !OWN_FEATURES.includes(item)))];
}

export function readOnlyNote(features) {
  return `This Timeline needs a newer H3 Continuity (${features.join(', ')}). `
    + 'It is open read-only so nothing in it is lost; update the node pack to edit or render it.';
}

// Cast entity ids are e1, e2, … (story_bible.ENTITY_ID), which the reference catalog and Cast memory require. A
// Timeline written elsewhere with other ids, such as "stellar", gets the next free ones wherever ids are used: the
// bible, each clip's schedule and each clip's cast. Its reference preparation can't hold assets yet, since the catalog
// never read those ids. Whether anything changed.
const ENTITY_ID = /^e[1-9]\d*$/;
export function renumberEntities(state) {
  const entities = Array.isArray(state.bible?.entities) ? state.bible.entities.filter(record) : [];
  const valid = id => typeof id === 'string' && ENTITY_ID.test(id);
  const taken = new Set(entities.map(entity => entity.id).filter(valid));
  let next = Math.max(Number.isInteger(state.bible?.next) && state.bible.next > 0 ? state.bible.next : 1,
    ...[...taken].map(id => Number(id.slice(1)) + 1));
  const renamed = new Map();
  if (entities.every(entity => valid(entity.id))) return false;
  for (const entity of entities) {
    if (valid(entity.id)) continue;
    while (taken.has(`e${next}`)) next++;
    const id = `e${next++}`;
    taken.add(id);
    if (typeof entity.id === 'string' && !renamed.has(entity.id)) renamed.set(entity.id, id);
    entity.id = id;
  }
  state.bible.next = next;
  const to = id => renamed.get(id) ?? id;
  for (const box of state.boxes) {
    if (record(box.schedule)) {
      if (Array.isArray(box.schedule.entities)) box.schedule.entities = box.schedule.entities.map(to);
      if (typeof box.schedule.place === 'string') box.schedule.place = to(box.schedule.place);
    }
    if (record(box.cast)) for (const [label, id] of Object.entries(box.cast)) box.cast[label] = to(id);
  }
  return true;
}

export function normalize(state, context = 0, { trackIndex = null } = {}) {
  const safeContext = context != null && context !== '' && Number.isFinite(Number(context)) ? Number(context) : 0;
  reconcileSceneAnchors(state);
  const isTracks = tracks.enabled(state);
  const duration = (_, i, ti) => visibleFrames(state, i, ti);
  let ti = isTracks ? (trackIndex?.trackIndex ?? trackIndex ?? tracks.buildIndex(state, duration)) : null;
  const grewTracks = new Set();
  let anyDurationChanged = false;
  state.boxes.forEach((box, index) => {
    const prevVisible = isTracks ? tracks.visibleLength(box) : 0;
    const fresh = isFresh(state, index, ti);
    // Only what the box already plays: normalizing never shortens or lengthens a box (lip sync and beat cuts depend
    // on its length). A box past the limit keeps its length and reports the problem.
    box.frames = box.frames == null ? defaultFrames(fresh, safeContext) : playedFrames(box.frames, box.exact || box.imported === true, fresh);
    clampSwitch(state, index);
    if (isTracks) {
      const nextVisible = visibleFrames(state, index, ti);
      if (nextVisible !== prevVisible) anyDurationChanged = true;
      if (box.track && nextVisible > prevVisible) {
        grewTracks.add(box.track);
      }
    }
  });
  if (isTracks && grewTracks.size > 0) {
    const moved = tracks.resolveOverlaps(state, { trackIds: grewTracks, duration, trackIndex: ti, reconcileSwitches: false });
    if (moved.length) ti = null;
  }
  if (isTracks) {
    if (anyDurationChanged || !ti) ti = tracks.buildIndex(state, duration);
    tracks.reconcileOverlapSwitches(state, { duration, trackIndex: ti });
  }
  clearNonLastLoop(state, ti);
  if (state.bridges) state.bridges = keptBridges(state);
  if (state.cut_transitions) state.cut_transitions = keptCutTransitions(state);
  return state;
}

export function isCutTransitionVisualActive(tr) {
  return Boolean(tr && tr.bypass !== true && (tr.type || 'none') !== 'none' && Number(tr.frames || 0) > 0);
}

export function isCutTransitionAudioActive(tr) {
  return Boolean(tr && tr.bypass !== true && (Number(tr.audio_offset || 0) !== 0 || Number(tr.audio_crossfade || 0) > 0));
}

export function normalizeCutTransition(raw) {
  const type = CUT_TRANSITION_TYPES.includes(raw?.type) ? raw.type : 'none';
  const rawFrames = Number.isFinite(Number(raw?.frames)) ? Math.round(Number(raw.frames)) : 0;
  const frames = type === 'none' ? 0 : Math.max(0, Math.min(CUT_TRANSITION_MAX_FRAMES, rawFrames));
  const rawOffset = Number.isFinite(Number(raw?.audio_offset)) ? Math.round(Number(raw.audio_offset)) : 0;
  const audio_offset = Math.max(-CUT_TRANSITION_MAX_FRAMES, Math.min(CUT_TRANSITION_MAX_FRAMES, rawOffset));
  const rawFade = Number.isFinite(Number(raw?.audio_crossfade)) ? Math.round(Number(raw.audio_crossfade)) : 0;
  const audio_crossfade = Math.max(0, Math.min(CUT_TRANSITION_MAX_FRAMES, rawFade));
  const entry = {
    before: String(raw?.before || ''),
    type,
    frames,
    audio_offset,
    audio_crossfade,
  };
  if (type === 'wipe') {
    entry.direction = WIPE_DIRECTIONS.includes(raw?.direction) ? raw.direction : 'left';
  }
  if (raw?.bypass === true) entry.bypass = true;
  return entry;
}

export function keptCutTransitions(state) {
  const seen = new Set();
  const out = [];
  for (const item of state.cut_transitions ?? []) {
    if (!item || typeof item !== 'object') continue;
    const index = state.boxes.findIndex((box) => box.id === item.before);
    const before = index < 0 ? null : tracks.enabled(state) ? tracks.previousIndex(state, index) : index > 0 ? index - 1 : null;
    if (before === null || !state.boxes[index].cut || seen.has(item.before)) continue;
    seen.add(item.before);
    out.push(normalizeCutTransition(item));
  }
  return out;
}

export function cutTransitionOf(state, index) {
  return keptCutTransitions(state).find((item) => item.before === state.boxes[index]?.id) || null;
}

export function setCutTransition(state, index, patch = {}) {
  const box = state.boxes[index];
  if (!box) return null;
  const existing = cutTransitionOf(state, index);
  const merged = normalizeCutTransition({
    before: box.id,
    type: existing?.type ?? 'none',
    frames: existing?.frames ?? 0,
    direction: existing?.direction ?? 'left',
    audio_offset: existing?.audio_offset ?? 0,
    audio_crossfade: existing?.audio_crossfade ?? 0,
    ...(existing?.bypass === true ? { bypass: true } : {}),
    ...patch,
    before: box.id,
  });
  if (patch.type && patch.type !== 'none' && patch.frames === undefined && (!existing || existing.type === 'none' || !existing.frames)) {
    merged.frames = 12;
  }
  if (merged.type === 'none') {
    merged.frames = 0;
    delete merged.direction;
  }
  state.cut_transitions = [...keptCutTransitions(state).filter((item) => item.before !== box.id), merged]
    .sort((a, b) => state.boxes.findIndex((x) => x.id === a.before) - state.boxes.findIndex((x) => x.id === b.before));
  return merged;
}

export function removeCutTransition(state, index) {
  const id = state.boxes[index]?.id;
  if (!id) return;
  state.cut_transitions = keptCutTransitions(state).filter((item) => item.before !== id);
}

export function cutTransitionProblem(state, index) {
  const box = state.boxes[index];
  if (!box) return '';
  const before = tracks.enabled(state) ? tracks.previousIndex(state, index) : index > 0 ? index - 1 : null;
  if (before === null) return 'A cut transition needs a clip right before this one on the same track.';
  if (!box.cut) return 'Cut transitions only apply on Cut or New scene joins.';
  const tr = cutTransitionOf(state, index);
  const br = bridgeOf(state, index);
  if (tr && isCutTransitionVisualActive(tr) && br && br.bypass !== true) {
    return 'Cannot run an active visual cut transition alongside an active AI bridge. Bypass or remove one.';
  }
  return '';
}

export function cutTransitionBadgeLabel(tr) {
  if (!tr) return '';
  const parts = [];
  if (tr.type && tr.type !== 'none' && Number(tr.frames || 0) > 0) {
    const shortType = {
      cross_dissolve: 'Dissolve',
      dip_to_black: 'Dip Black',
      dip_to_white: 'Dip White',
      wipe: `Wipe ${tr.direction || 'left'}`,
    }[tr.type] || tr.type;
    parts.push(`${shortType} ${tr.frames}f`);
  }
  const off = Number(tr.audio_offset || 0);
  if (off < 0) parts.push(`J ${off}f`);
  else if (off > 0) parts.push(`L +${off}f`);
  const fade = Number(tr.audio_crossfade || 0);
  if (fade > 0) parts.push(`XF ${fade}f`);
  if (!parts.length) return '';
  return tr.bypass === true ? `${parts.join(' · ')} (bypassed)` : parts.join(' · ');
}

// The bridges timeline.py accepts: the first one into each box after box 1 that starts with Cut or New scene.
// Insertion bridges are allowed beside clips with trims, patches, exact lengths, or layers; replacements still refuse stacks.
export function keptBridges(state) {
  const seen = new Set();
  return (state.bridges ?? []).filter((bridge) => {
    const index = state.boxes.findIndex((box) => box.id === bridge.before);
    // On tracks a bridge leads out of the clip right before this one on its own track, not the previous catalog entry.
    const before = index < 0 ? null : tracks.enabled(state) ? tracks.previousIndex(state, index) : index > 0 ? index - 1 : null;
    if (before === null || !state.boxes[index].cut || seen.has(bridge.before)) return false;
    if (isReplacement(bridge) && (state.boxes[index].layers?.length || state.boxes[before].layers?.length)) return false;
    seen.add(bridge.before);
    return true;
  });
}

export function bridgeOf(state, index) {
  return keptBridges(state).find((bridge) => bridge.before === state.boxes[index]?.id);
}

export function bridgeMode(bridge) {
  return bridge?.mode || 'insert';
}

export function isReplacement(bridge) {
  return bridge?.mode === 'replace';
}

export function isEditBridge(bridge) {
  return bridge?.mode === 'edit';
}

export function isFlf2vaBridge(bridge) {
  return bridge?.mode === 'flf2va';
}

export function isZeroTimeBridge(bridge) {
  return isEditBridge(bridge) || isReplacement(bridge);
}

export function isBypassedBridge(bridge) {
  return bridge?.bypass === true;
}

export function bridgeNeedsJoinFeature(bridge) {
  if (!bridge || isReplacement(bridge)) return false;
  return isFlf2vaBridge(bridge) || isEditBridge(bridge)
    || Boolean(bridge.camera)
    || bridge.seam_mode != null
    || bridge.audio_mode != null
    || bridge.bypass === true;
}

function snapLegacyBridgeFrames(frames) {
  return BRIDGE_FRAMES.reduce((best, item) => Math.abs(item - frames) < Math.abs(best - frames) ? item : best);
}

function clampJoinBridgeFrames(frames, fallback = 37) {
  const n = Math.round(Number(frames));
  return Number.isFinite(n) ? Math.min(BRIDGE_MAX_FRAMES, Math.max(BRIDGE_MIN_FRAMES, n)) : fallback;
}

// The uploaded, enabled clips locked to the sequence clock, as dialogue.locked_clips reads them.
export function lockedClips(state) {
  return (state.audio_clips ?? []).filter((clip) => clip.locked === true && clip.file && referenceEnabled(state, clip.slot));
}

// `totalFrames` (clamped 10..120) replaced in-place across the cut, `leftFrames` in [1..total-1] before the cut.
export function setEditCoverage(bridge, totalFrames, leftFrames) {
  const total = clampJoinBridgeFrames(totalFrames, 29);
  const rawLeft = Math.round(Number(leftFrames));
  const left = Number.isFinite(rawLeft) ? Math.min(total - 1, Math.max(1, rawLeft)) : Math.floor(total / 2);
  bridge.left = left;
  bridge.right = total - left;
  return bridge;
}

// A new bridge into box `index`: 'insert' (29f legacy T2VA), 'flf2va' (37f FLF2VA insert), 'edit' (29f 14/15 zero-time
// Ref2VA + 5f latent-carry replace on 17k+12), or legacy 'replace' (14/15). Kept in box order.
export function insertBridge(state, index, mode = lockedClips(state).length ? 'replace' : 'insert', opts = {}) {
  const before = state.boxes[index].id;
  const seed = opts.seed ?? newSeed();
  const boxPrompt = state.boxes[index].prompt;
  let bridge;
  if (mode === 'replace') {
    bridge = { before, mode: 'replace', left: 14, right: 15, seed, prompt: opts.prompt ?? boxPrompt };
  } else if (mode === 'edit') {
    const hasSplit = opts.left != null || opts.right != null;
    const total = hasSplit
      ? clampJoinBridgeFrames((Number(opts.left) || 1) + (Number(opts.right) || 1), 29)
      : clampJoinBridgeFrames(opts.frames ?? 29, 29);
    const left = opts.left != null ? Number(opts.left) : Math.floor(total / 2);
    bridge = {
      before,
      mode: 'edit',
      left: 14,
      right: 15,
      seed,
      prompt: opts.prompt ?? '',
      seam_mode: BRIDGE_SEAM_MODES.includes(opts.seam_mode) ? opts.seam_mode : 'auto',
      audio_mode: BRIDGE_AUDIO_MODES.includes(opts.audio_mode) ? opts.audio_mode : 'keep_original',
    };
    setEditCoverage(bridge, total, left);
    if (opts.camera) bridge.camera = structuredClone(opts.camera);
    if (opts.bypass === true) bridge.bypass = true;
  } else if (mode === 'flf2va') {
    bridge = {
      before,
      mode: 'flf2va',
      frames: clampJoinBridgeFrames(opts.frames ?? 37, 37),
      seed,
      prompt: opts.prompt ?? '',
      seam_mode: BRIDGE_SEAM_MODES.includes(opts.seam_mode) ? opts.seam_mode : 'auto',
    };
    if (opts.camera) bridge.camera = structuredClone(opts.camera);
    if (opts.bypass === true) bridge.bypass = true;
  } else {
    bridge = {
      before,
      frames: opts.frames != null ? snapLegacyBridgeFrames(opts.frames) : 29,
      seed,
      prompt: opts.prompt ?? boxPrompt,
    };
    if (opts.camera) bridge.camera = structuredClone(opts.camera);
    if (opts.bypass === true) bridge.bypass = true;
  }
  const position = (item) => state.boxes.findIndex((box) => box.id === item.before);
  state.bridges = [...keptBridges(state).filter((item) => item.before !== bridge.before), bridge]
    .sort((one, other) => position(one) - position(other));
  return bridge;
}

export function removeBridge(state, index) {
  state.bridges = keptBridges(state).filter((bridge) => bridge.before !== state.boxes[index].id);
}

// Switch the bridge into box `index` to `mode`, preserving compatible length/camera/bypass and stripping fields
// that the target mode does not accept.
export function setBridgeMode(state, index, mode) {
  const bridge = bridgeOf(state, index);
  if (!bridge) return undefined;
  const currentMode = bridgeMode(bridge);
  if (mode === currentMode) return bridge;
  const currentLen = isZeroTimeBridge(bridge)
    ? ((Number(bridge.left) || 0) + (Number(bridge.right) || 0))
    : (Number(bridge.frames) || 29);

  if (mode === 'replace') {
    const frames = snapLegacyBridgeFrames(currentLen || 29);
    for (const key of ['frames', 'camera', 'seam_mode', 'audio_mode', 'bypass']) delete bridge[key];
    Object.assign(bridge, { mode: 'replace', left: Math.floor(frames / 2), right: frames - Math.floor(frames / 2) });
  } else if (mode === 'insert') {
    bridge.frames = snapLegacyBridgeFrames(currentLen || 29);
    for (const key of ['mode', 'left', 'right', 'review', 'selected', 'seam_mode', 'audio_mode']) delete bridge[key];
  } else if (mode === 'flf2va') {
    const frames = clampJoinBridgeFrames(currentLen || 37, 37);
    for (const key of ['left', 'right', 'review', 'selected', 'audio_mode']) delete bridge[key];
    bridge.mode = 'flf2va';
    bridge.frames = frames;
    if (!BRIDGE_SEAM_MODES.includes(bridge.seam_mode)) bridge.seam_mode = 'auto';
  } else if (mode === 'edit') {
    const total = clampJoinBridgeFrames(currentLen || 37, 37);
    const prevLeft = Number.isInteger(bridge.left) && bridge.left >= 1 && bridge.left < total
      ? bridge.left : Math.floor(total / 2);
    for (const key of ['frames', 'review', 'selected']) delete bridge[key];
    bridge.mode = 'edit';
    setEditCoverage(bridge, total, prevLeft);
    if (!BRIDGE_SEAM_MODES.includes(bridge.seam_mode)) bridge.seam_mode = 'auto';
    if (!BRIDGE_AUDIO_MODES.includes(bridge.audio_mode)) bridge.audio_mode = 'keep_original';
  }
  return bridge;
}

// `frames` (snapped to a bridge length) replaced, `left` of them before the cut. A confirmed region stays named in
// `review`; the server compares it with the new region.
export function setCoverage(bridge, frames, left) {
  const length = BRIDGE_FRAMES.reduce((best, item) => Math.abs(item - frames) < Math.abs(best - frames) ? item : best);
  bridge.left = Math.min(length, Math.max(0, Math.round(Number(left) || 0)));
  bridge.right = length - bridge.left;
}

export function confirmRegion(bridge, regionKey) {
  bridge.review = regionKey;
}

export function selectCandidate(bridge, candidate) {
  bridge.selected = candidate;
}

export function useOriginalCut(bridge) {
  delete bridge.selected;
}

// The frames active inserting bridges add to the full video: edit, legacy replace, and bypassed bridges add none.
export function insertedFrames(state) {
  return keptBridges(state)
    .filter((bridge) => !isZeroTimeBridge(bridge) && bridge.bypass !== true)
    .reduce((sum, bridge) => sum + (Number(bridge.frames) || 0), 0);
}

export function setBoxDialogue(state, index, mode) {
  if (mode === 'manual') state.boxes[index].dialogue = 'manual';
  else delete state.boxes[index].dialogue;
}

// Frames of clip `clipIndex` consumed on its left/right edges by active (non-bypassed) adjacent `edit` bridges.
export function adjacentEditMargins(state, clipIndex, excludeBeforeId = null) {
  let leftTaken = 0;
  let rightTaken = 0;
  const selfBridge = bridgeOf(state, clipIndex);
  if (selfBridge && isEditBridge(selfBridge) && selfBridge.bypass !== true && selfBridge.before !== excludeBeforeId) {
    leftTaken = Number(selfBridge.right) || 0;
  }
  const following = tracks.followingIndex(state, clipIndex);
  if (following !== null) {
    const nextBridge = bridgeOf(state, following);
    if (nextBridge && isEditBridge(nextBridge) && nextBridge.bypass !== true && nextBridge.before !== excludeBeforeId) {
      rightTaken = Number(nextBridge.left) || 0;
    }
  }
  return { leftTaken, rightTaken };
}

// Why the bridge into box `index` can't render, mirroring bridges.problem() across insert, flf2va, edit, and replace.
export function bridgeProblem(state, index, candidateMode = null) {
  const existing = bridgeOf(state, index);
  const mode = candidateMode ?? (existing ? bridgeMode(existing) : (lockedClips(state).length > 0 ? 'replace' : 'insert'));
  const before = tracks.enabled(state) ? tracks.previousIndex(state, index) : index > 0 ? index - 1 : null;
  const selfId = state.boxes[index]?.id ?? null;

  if (before !== null && mode !== 'replace') {
    const beforeVis = visibleFrames(state, before);
    const afterVis = visibleFrames(state, index);
    const prevBridge = bridgeOf(state, before);
    const prevActive = prevBridge && prevBridge.bypass !== true && prevBridge.before !== selfId ? prevBridge : null;
    const prevEditRight = prevActive && isEditBridge(prevActive) ? (Number(prevActive.right) || 0) : 0;
    const following = tracks.followingIndex(state, index);
    const nextBridge = following !== null ? bridgeOf(state, following) : null;
    const nextActive = nextBridge && nextBridge.bypass !== true && nextBridge.before !== selfId ? nextBridge : null;
    const nextEditLeft = nextActive && isEditBridge(nextActive) ? (Number(nextActive.left) || 0) : 0;
    const loopClosing = isLoopClosing(state, index);
    const minAfterSurvive = loopClosing ? 2 : 1;

    if (mode === 'insert') {
      if (beforeVis < 5) {
        return `Clip ${before + 1} plays only ${beforeVis} visible ${beforeVis === 1 ? 'frame' : 'frames'}; `
          + `the bridge before clip ${index + 1} needs at least 5 frames before the cut.`;
      }
      if (afterVis < 5) {
        return `Clip ${index + 1} plays only ${afterVis} visible ${afterVis === 1 ? 'frame' : 'frames'}; `
          + `the bridge before clip ${index + 1} needs at least 5 frames after the cut.`;
      }
      if (prevEditRight > 0 && beforeVis - prevEditRight < 5) {
        return `Clip ${before + 1} has only ${Math.max(0, beforeVis - prevEditRight)} unreplaced frames after its preceding edit bridge; `
          + `the insert bridge before clip ${index + 1} needs at least 5 surviving frames.`;
      }
      if (nextEditLeft > 0 && afterVis - nextEditLeft < 5) {
        return `Clip ${index + 1} has only ${Math.max(0, afterVis - nextEditLeft)} unreplaced frames before its following edit bridge; `
          + `the insert bridge before clip ${index + 1} needs at least 5 surviving frames.`;
      }
    } else if (mode === 'flf2va') {
      if (beforeVis < 1) {
        return `Clip ${before + 1} has no visible frames before the cut.`;
      }
      if (afterVis < 1) {
        return `Clip ${index + 1} has no visible frames after the cut.`;
      }
      if (prevEditRight > 0 && beforeVis - prevEditRight < 1) {
        return `Clip ${before + 1} has no unreplaced surviving frame left after its preceding edit bridge.`;
      }
      if (nextEditLeft > 0 && afterVis - nextEditLeft < 1) {
        return `Clip ${index + 1} has no unreplaced surviving frame left before its following edit bridge.`;
      }
      if (existing && isFlf2vaBridge(existing)) {
        const frames = Number(existing.frames);
        if (!Number.isInteger(frames) || frames < BRIDGE_MIN_FRAMES || frames > BRIDGE_MAX_FRAMES) {
          return `First-to-Last bridge length must be between ${BRIDGE_MIN_FRAMES} and ${BRIDGE_MAX_FRAMES} frames.`;
        }
      }
    } else if (mode === 'edit') {
      if (existing && isEditBridge(existing)) {
        const left = Number(existing.left);
        const right = Number(existing.right);
        const total = left + right;
        if (!Number.isInteger(left) || left < 1 || !Number.isInteger(right) || right < 1) {
          return `In-place bridge before clip ${index + 1} needs at least 1 frame on each side of the cut.`;
        }
        if (total < BRIDGE_MIN_FRAMES || total > BRIDGE_MAX_FRAMES) {
          return `In-place bridge length must be between ${BRIDGE_MIN_FRAMES} and ${BRIDGE_MAX_FRAMES} frames.`;
        }
        if (beforeVis - left < 1) {
          return `Clip ${before + 1} plays only ${beforeVis} visible frames; replacing ${left} before the cut leaves no surviving frame.`;
        }
        if (afterVis - right < minAfterSurvive) {
          return loopClosing
            ? `Clip ${index + 1} has Loop to start enabled and needs at least ${right + 2} visible frames (2 surviving frames after the edit).`
            : `Clip ${index + 1} plays only ${afterVis} visible frames; replacing ${right} after the cut leaves no surviving frame.`;
        }
        if (prevEditRight > 0 && beforeVis - prevEditRight - left < 1) {
          return `In-place bridge before clip ${index + 1} overlaps the preceding edit bridge on clip ${before + 1} (needs at least 1 surviving frame between them).`;
        }
        if (prevActive && bridgeMode(prevActive) === 'insert' && beforeVis - left < 5) {
          return `Clip ${before + 1} needs at least 5 surviving frames for its preceding insert bridge.`;
        }
        if (nextEditLeft > 0 && afterVis - right - nextEditLeft < minAfterSurvive) {
          return `In-place bridge before clip ${index + 1} overlaps the following edit bridge on clip ${index + 1} (needs at least ${minAfterSurvive} surviving ${minAfterSurvive === 1 ? 'frame' : 'frames'} between them).`;
        }
        if (nextActive && bridgeMode(nextActive) === 'insert' && afterVis - right < 5) {
          return `Clip ${index + 1} needs at least 5 surviving frames for its following insert bridge.`;
        }
      } else {
        const maxLeft = beforeVis - 1 - prevEditRight;
        const maxRight = afterVis - minAfterSurvive - nextEditLeft;
        if (maxLeft < 1 || maxRight < 1 || maxLeft + maxRight < BRIDGE_MIN_FRAMES) {
          return `Clips ${before + 1} and ${index + 1} need at least ${BRIDGE_MIN_FRAMES} replaceable frames across the cut while keeping surviving boundary frames.`;
        }
      }
    }
  }

  if (existing && (!candidateMode || candidateMode === bridgeMode(existing))) {
    const cam = existing.camera;
    if (mode !== 'replace' && cam && typeof cam === 'object') {
      const primary = String(cam.movement_id ?? '').trim() || String(cam.movement ?? '').trim();
      const secondary = String(cam.secondary_movement_id ?? '').trim() || String(cam.secondary_movement ?? '').trim();
      const secDir = String(cam.secondary_direction ?? '').trim();
      const secVar = String(cam.secondary_variant_id ?? '').trim();
      if (secVar && !String(cam.secondary_movement_id ?? '').trim()) {
        return `The bridge before clip ${index + 1} camera secondary variant requires a secondary movement.`;
      }
      if (secDir && !secondary) {
        return `The bridge before clip ${index + 1} camera secondary direction requires a secondary movement.`;
      }
      if ((secondary || secDir) && !primary) {
        return `The bridge before clip ${index + 1} camera secondary movement requires a primary movement.`;
      }
      if (primary && secondary) {
        const compat = canCombineMovements(
          { movement_id: cam.movement_id ?? '', movement: cam.movement ?? '' },
          { movement_id: cam.secondary_movement_id ?? '', movement: cam.secondary_movement ?? '' },
        );
        if (!compat.ok) {
          return `The bridge before clip ${index + 1} camera secondary movement conflicts with primary: ${compat.reason}.`;
        }
      }
    }
    const hasPrompt = Boolean(String(existing.prompt ?? '').trim());
    const hasCamera = Boolean(String(existing.camera?.movement ?? '').trim() || String(existing.camera?.movement_id ?? '').trim());
    const hasSeamCue = (mode === 'flf2va' || mode === 'edit') && Boolean(existing.seam_mode && existing.seam_mode !== 'auto');
    if (mode === 'flf2va' || mode === 'edit') {
      if (!state.prompt.trim() && !hasPrompt && !hasCamera && !hasSeamCue) {
        return `The bridge before clip ${index + 1} needs a prompt, camera movement, or seam cue.`;
      }
    } else if (!state.prompt.trim() && !hasPrompt && !hasCamera) {
      return `The bridge before clip ${index + 1} has no prompt.`;
    }
  }
  return '';
}

export function totalFrames(state, trackIndex = null) {
  return tracks.durationFrames(state, undefined, trackIndex?.trackIndex ?? trackIndex);
}

export function buildAudioIndex(state, trackIndex = null) {
  const ti = trackIndex ?? tracks.buildIndex(state);
  const spans = audioBoxSpans(state, ti);
  const baseSpans = baseAudioBoxSpans(state, ti);
  let hasBoxWindows = false;
  for (const clip of state.audio_clips ?? []) {
    if (Object.hasOwn(clip, 'box_windows')) { hasBoxWindows = true; break; }
  }
  let hasPlateChanges = false;
  for (const box of state.boxes) {
    if (box.plate_changes?.length) { hasPlateChanges = true; break; }
  }
  return {
    trackIndex: ti,
    spans,
    baseSpans,
    hasBoxWindows,
    clipWindows: new Map(),
    cueFrames: null,
    linearStarts: null,
    refmods: null,
    refmodsMap: null,
    hasPlateChanges,
    platesBySlotId: null,
    entityById: null,
    allowedContext: null,
    allowedFxHits: null,
    sceneStarts: null,
    castAppearances: null,
    platePrefix: null,
    trackOverlaps: null,
    trackOverlapsByBoxId: null,
  };
}

function getLinearStarts(state, renderIndex) {
  if (!renderIndex.linearStarts) {
    renderIndex.linearStarts = state.boxes.map((_, i) => baseStartFrame(state, i, renderIndex.trackIndex));
  }
  return renderIndex.linearStarts;
}

function getCueFrames(state, renderIndex) {
  if (!renderIndex.cueFrames) {
    renderIndex.cueFrames = (state.dialogue?.cues ?? []).map((cue) => cueFrames(state, cue, renderIndex));
  }
  return renderIndex.cueFrames;
}

function getEffectiveRefmods(state, renderIndex) {
  if (!renderIndex.refmods) {
    renderIndex.refmods = effectiveRefmods(state);
    renderIndex.refmodsMap = new Map(renderIndex.refmods.map((ref) => [ref.slot, ref]));
  }
  return renderIndex;
}

function getPlatesMap(state, renderIndex) {
  if (!renderIndex.platesBySlotId) {
    const map = new Map();
    for (const p of state.plates ?? []) {
      const k = `${p.slot}\0${p.id}`;
      if (!map.has(k)) map.set(k, p);
    }
    renderIndex.platesBySlotId = map;
  }
  return renderIndex.platesBySlotId;
}

function getEntityMap(state, renderIndex) {
  if (!renderIndex.entityById) {
    renderIndex.entityById = new Map((Array.isArray(state.bible?.entities) ? state.bible.entities : []).filter(record)
      .map((entity) => [entity.id, entity]));
  }
  return renderIndex.entityById;
}

function getSceneStarts(state, renderIndex) {
  if (!renderIndex.sceneStarts) {
    const starts = new Array(state.boxes.length);
    for (const group of renderIndex.trackIndex.byTrack.values()) {
      if (!group.length) continue;
      let start = group[0];
      for (let p = 0; p < group.length; p++) {
        const i = group[p];
        const box = state.boxes[i];
        if ((box.cut && box.new_scene) || box.plate_changes?.length) start = i;
        starts[i] = start;
      }
    }
    renderIndex.sceneStarts = starts;
  }
  return renderIndex.sceneStarts;
}

function getCastAppearances(state, renderIndex) {
  if (!renderIndex.castAppearances) {
    const characterBoxes = new Map();
    const placeBoxes = new Map();
    const ti = renderIndex.trackIndex;
    if (ti?.enabled) {
      for (const [track, group] of ti.byTrack.entries()) {
        for (const i of group) {
          const schedule = state.boxes[i].schedule;
          if (!schedule) continue;
          if (Array.isArray(schedule.entities)) {
            for (const id of schedule.entities) {
              const key = `${track}\0${id}`;
              let list = characterBoxes.get(key);
              if (!list) {
                list = [i];
                characterBoxes.set(key, list);
              } else if (list[list.length - 1] !== i) {
                list.push(i);
              }
            }
          }
          if (schedule.place != null) {
            const key = `${track}\0${schedule.place}`;
            let list = placeBoxes.get(key);
            if (!list) {
              list = [i];
              placeBoxes.set(key, list);
            } else {
              list.push(i);
            }
          }
        }
      }
    } else {
      for (let i = 0; i < state.boxes.length; i++) {
        const schedule = state.boxes[i].schedule;
        if (!schedule) continue;
        if (Array.isArray(schedule.entities)) {
          for (const id of schedule.entities) {
            let list = characterBoxes.get(id);
            if (!list) {
              list = [i];
              characterBoxes.set(id, list);
            } else if (list[list.length - 1] !== i) {
              list.push(i);
            }
          }
        }
        if (schedule.place != null) {
          let list = placeBoxes.get(schedule.place);
          if (!list) {
            list = [i];
            placeBoxes.set(schedule.place, list);
          } else {
            list.push(i);
          }
        }
      }
    }
    renderIndex.castAppearances = {characterBoxes, placeBoxes};
  }
  return renderIndex.castAppearances;
}

function getPlatePrefix(state, renderIndex) {
  if (!renderIndex.platePrefix) {
    const n = state.boxes.length;
    const platesBefore = new Array(n);
    const errorBefore = new Array(n).fill(null);
    const sortedChanges = new Array(n).fill(null);
    const platesMap = getPlatesMap(state, renderIndex);
    let current = {};
    let firstErrorSlot = null;
    for (let i = 0; i < n; i++) {
      platesBefore[i] = current;
      errorBefore[i] = firstErrorSlot;
      if (firstErrorSlot) continue;
      const changes = state.boxes[i].plate_changes;
      if (!changes?.length) continue;
      const sorted = [...changes].sort((a, b) => a.frame - b.frame);
      sortedChanges[i] = sorted;
      let next = null;
      for (const change of sorted) {
        if (state.reference_replacements?.[change.slot]) continue;
        if (!change.revision) {
          if (next === null) next = {...current};
          delete next[change.slot];
          continue;
        }
        const revision = platesMap.get(`${change.slot}\0${change.revision}`);
        if (!revision?.image) {
          firstErrorSlot = change.slot;
          break;
        }
        if (next === null) next = {...current};
        next[change.slot] = revision;
      }
      if (!firstErrorSlot && next !== null) current = next;
    }
    renderIndex.platePrefix = {platesBefore, errorBefore, sortedChanges};
  }
  return renderIndex.platePrefix;
}

export function resolvedAudio(state, renderIndex = null) {
  const boxes = audioBoxSpans(state, renderIndex);
  return (state.audio_clips ?? []).filter(clip=>referenceEnabled(state,clip.slot))
    .flatMap(clip=>resolveWindows(clip,boxes).map(w=>({...w,slot:clip.slot})));
}

export function baseStartFrame(state, index, trackIndex = null) {
  const box = state?.boxes?.[index];
  if (!box) return 0;
  const ti = trackIndex?.trackIndex ?? trackIndex;
  const start = tracks.startFrame(state, box.id, ti);
  const trimIn = tracks.enabled(state) && Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  return start - trimIn;
}

function buildWindowIndex(windows) {
  const len = windows.length;
  if (!len) return { windows, sorted: windows, prefixMaxEnd: [] };
  let isSorted = true;
  for (let i = 1; i < len; i++) {
    if (windows[i].start < windows[i - 1].start) { isSorted = false; break; }
  }
  const sorted = isSorted ? windows : [...windows].sort((a, b) => a.start - b.start);
  const prefixMaxEnd = new Array(len);
  let maxEnd = -Infinity;
  for (let i = 0; i < len; i++) {
    const w = sorted[i];
    const end = w.start + w.duration;
    if (end > maxEnd) maxEnd = end;
    prefixMaxEnd[i] = maxEnd;
  }
  return { windows, sorted, prefixMaxEnd };
}

function getClipWindows(clip, renderIndex, spans) {
  let entry = renderIndex.clipWindows.get(clip);
  if (!entry) {
    entry = buildWindowIndex(resolveWindows(clip, spans));
    renderIndex.clipWindows.set(clip, entry);
  }
  return entry;
}

function windowIndexMaxEndBefore(entry, end) {
  const { sorted, prefixMaxEnd } = entry;
  const len = sorted.length;
  if (!len || !(sorted[0].start < end)) return -Infinity;
  let lo = 0, hi = len - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (sorted[mid].start < end) lo = mid;
    else hi = mid - 1;
  }
  return prefixMaxEnd[lo];
}

function activeAudioClipsPair(state, index, context = 0, renderIndex = null) {
  const audioClips = state.audio_clips ?? [];
  if (!audioClips.length) return { activeZero: [], activeContext: [] };
  const ti = renderIndex?.trackIndex ?? null;
  const box = state.boxes[index];
  const frames = baseStartFrame(state, index, ti);
  const rendered = box?.freeze && Number.isInteger(box.freeze.frames) ? box.freeze.frames : box.frames;
  const start = frames / FPS, end = start + rendered / FPS;
  const ctx = Number(context) || 0;
  const afterContext = start - ctx / FPS;
  let spans = renderIndex?.baseSpans ?? null;
  const activeZero = [];
  const activeContext = [];
  for (let i = 0; i < audioClips.length; i++) {
    const clip = audioClips[i];
    if (!referenceEnabled(state, clip.slot)) continue;
    if (!Object.hasOwn(clip, 'box_windows')) {
      if (clip.start < end && clip.start + clip.duration > start) {
        activeZero.push(clip);
        activeContext.push(clip);
      }
      continue;
    }
    let maxEnd;
    if (renderIndex) {
      maxEnd = windowIndexMaxEndBefore(getClipWindows(clip, renderIndex, spans), end);
    } else {
      const windows = resolveWindows(clip, spans ??= baseAudioBoxSpans(state));
      maxEnd = -Infinity;
      for (let j = 0; j < windows.length; j++) {
        const w = windows[j];
        if (w.start < end) {
          const wEnd = w.start + w.duration;
          if (wEnd > maxEnd) maxEnd = wEnd;
        }
      }
    }
    if (maxEnd > start) activeZero.push(clip);
    if (maxEnd > afterContext) activeContext.push(clip);
  }
  return { activeZero, activeContext };
}

export function activeAudioClips(state, index, context = 0, renderIndex = null) {
  const audioClips = state.audio_clips ?? [];
  if (!audioClips.length) return [];
  const ti = renderIndex?.trackIndex ?? null;
  const box = state.boxes[index];
  const frames = baseStartFrame(state, index, ti);
  const rendered = box?.freeze && Number.isInteger(box.freeze.frames) ? box.freeze.frames : box.frames;
  const start = frames / FPS, end = start + rendered / FPS;
  const fresh = isFresh(state, index, ti);
  const lockedAfter = start - (!fresh ? context / FPS : 0);
  let spans = renderIndex?.baseSpans ?? null;
  const result = [];
  for (let i = 0; i < audioClips.length; i++) {
    const clip = audioClips[i];
    if (!referenceEnabled(state, clip.slot)) continue;
    // A clip not locked to boxes has one window, its own placement.
    if (!Object.hasOwn(clip, 'box_windows')) {
      if (clip.start < end && clip.start + clip.duration > start) result.push(clip);
      continue;
    }
    const after = clip.box_windows ? lockedAfter : start;
    if (renderIndex) {
      if (windowIndexMaxEndBefore(getClipWindows(clip, renderIndex, spans), end) > after) result.push(clip);
    } else {
      const windows = resolveWindows(clip, spans ??= baseAudioBoxSpans(state));
      if (windows.some(w => w.start < end && w.start + w.duration > after)) result.push(clip);
    }
  }
  return result;
}

export function activeInsertedAudioBridges(state, trackIndex = null) {
  if (!(state.bridges ?? []).length) return [];
  const disabledIds = new Set();
  for (let i = 0; i < state.boxes.length; i++) {
    if (state.boxes[i]?.disabled === true) disabledIds.add(state.boxes[i].id);
  }
  const indexById = trackIndex?.indexById ?? null;
  const bridgeAdjacentDisabled = (bridge) => {
    if (!disabledIds.size) return false;
    const bid = bridge?.before;
    if (disabledIds.has(bid)) return true;
    const afterIdx = indexById ? indexById.get(bid) : state.boxes.findIndex((box) => box.id === bid);
    if (afterIdx == null || afterIdx < 0) return false;
    const prevIdx = tracks.enabled(state)
      ? tracks.previousIndex(state, afterIdx, true, trackIndex)
      : (afterIdx > 0 ? afterIdx - 1 : null);
    return prevIdx != null && disabledIds.has(state.boxes[prevIdx]?.id);
  };
  return keptBridges(state).filter(
    (bridge) => !isReplacement(bridge)
      && !isEditBridge(bridge)
      && bridge.bypass !== true
      && !bridgeAdjacentDisabled(bridge),
  );
}

export function baseFrameToOutputFrame(state, baseFrame, trackIndex = null) {
  const f = Math.max(0, Number(baseFrame) || 0);
  if (!state || !(state.bridges ?? []).length) return f;
  const bridges = activeInsertedAudioBridges(state, trackIndex);
  if (!bridges.length) return f;
  const list = trackIndex?.placements ?? tracks.placements(state, (_, i) => visibleFrames(state, i));
  const at = new Map(list.map((p) => [p.id, p.start]));
  let added = 0;
  for (const bridge of bridges) {
    const bridgeFrames = Number(bridge.frames) || 0;
    if (bridgeFrames <= 0) continue;
    const bridgeBase = at.get(bridge.before);
    if (bridgeBase != null && bridgeBase <= f) added += bridgeFrames;
  }
  return f + added;
}

export function splitUnlockedAudioAcrossBridges(state, clip, { trackIndex = null, totalSec = null } = {}) {
  const rawStart = Number.isFinite(Number(clip?.start)) ? Number(clip.start) : 0;
  const rawDur = Number.isFinite(Number(clip?.duration)) ? Number(clip.duration) : 0;
  const rawSrc = Number.isFinite(Number(clip?.source_start)) ? Number(clip.source_start) : 0;
  if (rawDur <= 1e-6) return [];
  const bridges = state && (state.bridges ?? []).length ? activeInsertedAudioBridges(state, trackIndex) : [];
  const list = bridges.length
    ? (trackIndex?.placements ?? tracks.placements(state, (_, i) => visibleFrames(state, i)))
    : [];
  const at = new Map(list.map((p) => [p.id, p.start]));
  const bridgeEntries = [];
  for (const bridge of bridges) {
    const bridgeFrames = Number(bridge.frames) || 0;
    if (bridgeFrames <= 0) continue;
    const bridgeBase = at.get(bridge.before);
    if (bridgeBase == null) continue;
    bridgeEntries.push({ baseSec: bridgeBase / FPS, durSec: bridgeFrames / FPS });
  }
  bridgeEntries.sort((a, b) => a.baseSec - b.baseSec);

  let baseShift = 0;
  for (const b of bridgeEntries) {
    if (b.baseSec <= rawStart + 1e-9) baseShift += b.durSec;
  }
  if (clip?.through_bridges === true) {
    const start = rawStart + baseShift;
    const duration = totalSec != null ? Math.min(rawDur, Math.max(0, totalSec - start)) : rawDur;
    if (duration <= 1e-6) return [];
    return [{ start, duration, sourceStart: rawSrc, boxId: null, reverse: false }];
  }

  const endBase = rawStart + rawDur;
  let curBase = rawStart;
  let shift = baseShift;
  const segments = [];
  const pushSeg = (b0, b1) => {
    const rawSegDur = b1 - b0;
    if (rawSegDur <= 1e-6) return;
    const start = b0 + shift;
    const duration = totalSec != null ? Math.min(rawSegDur, Math.max(0, totalSec - start)) : rawSegDur;
    if (duration <= 1e-6) return;
    segments.push({
      start,
      duration,
      sourceStart: rawSrc + (b0 - rawStart),
      boxId: null,
      reverse: false,
    });
  };
  for (const b of bridgeEntries) {
    if (b.baseSec <= rawStart + 1e-9) continue;
    if (b.baseSec >= endBase - 1e-9) break;
    if (b.baseSec > curBase + 1e-9) {
      pushSeg(curBase, b.baseSec);
      curBase = b.baseSec;
    }
    shift += b.durSec;
  }
  pushSeg(curBase, endBase);
  return segments;
}

// Un-retimed base-take spans `{id, start, duration[, inserted]}` in seconds for base generation callers,
// matching `timeline.base_audio_box_spans`.
export function baseAudioBoxSpans(state, index = null) {
  if (index?.baseSpans) return index.baseSpans;
  const trackIndex = index?.trackIndex ?? (index?.indexById ? index : null);
  const list = index?.placements ?? trackIndex?.placements ?? tracks.placements(state);
  const isTracks = tracks.enabled(state);
  const bridges = activeInsertedAudioBridges(state, trackIndex);
  const at = new Map(bridges.length ? list.map((p) => [p.id, p.start]) : []);
  return list.map((p, i) => {
    const box = state.boxes[i];
    const trimIn = isTracks && Number.isInteger(box?.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const duration = box?.freeze && Number.isInteger(box.freeze.frames) ? box.freeze.frames : box.frames;
    const inserted = bridges.reduce((frames, bridge) => at.get(bridge.before) <= p.start ? frames + bridge.frames : frames, 0);
    return { id: p.id, start: (p.start - trimIn) / FPS, duration: duration / FPS, ...(inserted ? { inserted: inserted / FPS } : {}) };
  });
}

// Where each box hears the audio lanes, as timeline.audio_box_spans: {id, start, duration} in seconds, and after an
// inserted bridge `inserted`, the seconds of bridge the full video plays before the box.
export function audioBoxSpans(state, index = null) {
  if (index?.spans) return index.spans;
  const trackIndex = index?.trackIndex ?? (index?.indexById ? index : null);
  const list = index?.placements ?? trackIndex?.placements ?? tracks.placements(state);
  const isTracks = tracks.enabled(state);
  const bridges = activeInsertedAudioBridges(state, trackIndex);
  const at = new Map(bridges.length ? list.map((p) => [p.id, p.start]) : []);
  return list.map((p, i) => {
    const box = state.boxes[i];
    const retimed = isClipRetimed(box);
    const trimIn = !retimed && isTracks && Number.isInteger(box?.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const rendered = box?.freeze && Number.isInteger(box.freeze.frames) ? box.freeze.frames : box.frames;
    const vis = Math.max(0, p.end - p.start);
    const duration = retimed ? vis : rendered;
    const inserted = bridges.reduce((frames, bridge) => at.get(bridge.before) <= p.start ? frames + bridge.frames : frames, 0);
    return {
      id: p.id,
      start: (p.start - trimIn) / FPS,
      duration: duration / FPS,
      ...(retimed && rendered !== vis ? { base_duration: rendered / FPS } : {}),
      ...(inserted ? { inserted: inserted / FPS } : {}),
    };
  });
}

export function audioSourceDuration(clip) {
  return Number.isFinite(clip?.source_duration) && clip.source_duration > 0 ? clip.source_duration : null;
}

export function editAudioClip(clip, mode, delta) {
  if(clip.box_windows)throw Error('Unlock audio from clips before changing its placement.');
  if (mode !== 'move' && audioSourceDuration(clip) === null) throw Error('Source duration unavailable; read the audio file before trimming.');
  const result = {...clip};
  const minimum = Math.min(1 / FPS, clip.source_duration);
  let leftTrimDelta = 0;
  if (mode === 'move') result.start = Math.max(0, clip.start + delta);
  else if (mode === 'left') {
    const trim = Math.max(-Math.min(clip.start, clip.source_start), Math.min(delta, clip.duration - minimum));
    result.start += trim; result.source_start += trim; result.duration -= trim;
    leftTrimDelta = trim;
  } else {
    result.duration = Math.max(Math.min(minimum, clip.source_duration - clip.source_start), Math.min(clip.duration + delta, clip.source_duration - clip.source_start));
  }
  if ((Number(result.fade_in_sec) || 0) + (Number(result.fade_out_sec) || 0) > result.duration + 1e-9) {
    const clamped = clampAudioFades(result.fade_in_sec, result.fade_out_sec, result.duration);
    if (clamped.fade_in_sec > 0) result.fade_in_sec = clamped.fade_in_sec;
    else delete result.fade_in_sec;
    if (clamped.fade_out_sec > 0) result.fade_out_sec = clamped.fade_out_sec;
    else delete result.fade_out_sec;
  }
  if (Array.isArray(result.volume_keyframes) && result.volume_keyframes.length > 0 && mode !== 'move') {
    const kept = [];
    for (const kf of result.volume_keyframes) {
      if (!record(kf)) continue;
      const t = Number(kf.t_sec) - leftTrimDelta;
      const db = Number(kf.gain_db);
      if (!Number.isFinite(t) || !Number.isFinite(db)) continue;
      if (t < -1e-6 || t > result.duration + 1e-6) continue;
      const clampedT = Math.max(0, Math.min(result.duration, t));
      const roundedT = Number(clampedT.toFixed(4));
      kept.push({
        t_sec: Math.max(0, Math.min(result.duration, roundedT)),
        gain_db: Number(Math.max(AUDIO_GAIN_MIN_DB, Math.min(AUDIO_GAIN_MAX_DB, db)).toFixed(3)),
      });
    }
    kept.sort((a, b) => a.t_sec - b.t_sec);
    const capped = kept.length > AUDIO_VOLUME_KEYFRAMES_MAX ? kept.slice(0, AUDIO_VOLUME_KEYFRAMES_MAX) : kept;
    if (capped.length > 0) result.volume_keyframes = capped;
    else delete result.volume_keyframes;
  }
  return result;
}

export function applyAudioClipEdit(target, next) {
  if (!record(target) || !record(next)) return target;
  Object.assign(target, next);
  for (const key of ['fade_in_sec', 'fade_out_sec', 'volume_keyframes']) {
    if (!Object.hasOwn(next, key)) delete target[key];
  }
  return target;
}

export function soundtrackSlots(state) {
  return (state.audio_clips ?? []).filter(clip => clip.in_full_video === true && clip.file).map(clip => clip.slot)
    .sort((a, b) => slotNumber(a) - slotNumber(b));
}

export function soundtrackLine(slots) {
  return slots.length ? `Soundtrack: ${slots.map(slot => `@${slot}`).join(', ')}. H3’s own audio is left out.` : '';
}

export function globalFrame(state, index, frame, trackIndex = null) {
  const box = state.boxes[index];
  const ti = trackIndex?.trackIndex ?? trackIndex;
  const fresh = isFresh(state, index, ti);
  if (!box || !Number.isInteger(frame) || frame < 0 || frame > box.frames - (fresh ? 1 : 0)) return null;
  return tracks.startFrame(state,box.id,ti) + frame - (fresh ? 0 : 1);
}

export function effectivePlates(state, index, frame = 0, renderIndex = null) {
  if (renderIndex) {
    if (!renderIndex.hasPlateChanges) return {};
    const {platesBefore, errorBefore, sortedChanges} = getPlatePrefix(state, renderIndex);
    if (errorBefore[index]) {
      throw new Error(`The accepted plate for @${errorBefore[index]} is missing. Choose a plate again.`);
    }
    const result = {...platesBefore[index]};
    const changes = sortedChanges[index];
    if (changes) {
      const platesMap = getPlatesMap(state, renderIndex);
      for (const change of changes) {
        if (state.reference_replacements?.[change.slot]) continue;
        if (change.frame > frame) continue;
        if (!change.revision) { delete result[change.slot]; continue; }
        const revision = platesMap.get(`${change.slot}\0${change.revision}`);
        if (!revision?.image) throw new Error(`The accepted plate for @${change.slot} is missing. Choose a plate again.`);
        result[change.slot] = revision;
      }
    }
    return result;
  }
  const result = {};
  for (let i = 0; i <= index; i++) {
    const changes = state.boxes[i].plate_changes;
    if (!changes?.length) continue;
    for (const change of [...changes].sort((a, b) => a.frame - b.frame)) {
      if(state.reference_replacements?.[change.slot])continue;
      if (i === index && change.frame > frame) continue;
      if (!change.revision) { delete result[change.slot]; continue; }
      const revision = state.plates?.find((p) => p.id === change.revision && p.slot === change.slot);
      if (!revision?.image) throw new Error(`The accepted plate for @${change.slot} is missing. Choose a plate again.`);
      result[change.slot] = revision;
    }
  }
  return result;
}

export function addBox(state, context, frames) {
  const index = state.boxes.length;
  if (tracks.enabled(state)) {
    const videoTrack = (state.tracks ?? []).find((t) => t.type === 'video');
    const trackId = videoTrack?.id ?? tracks.addTrack(state, 'video');
    let end = 0;
    let lastOnTrack = null;
    for (let i = 0; i < state.boxes.length; i++) {
      const item = state.boxes[i];
      if (item.track !== trackId) continue;
      const itemEnd = (item.start ?? 0) + visibleFrames(state, i);
      if (itemEnd >= end) {
        end = itemEnd;
        lastOnTrack = item;
      }
    }
    const continues = !!lastOnTrack && !lastOnTrack.layers?.length;
    const fresh = !continues;
    state.boxes.push({
      id: newId(state),
      track: trackId,
      start: end,
      frames: frames == null ? defaultFrames(fresh, context) : snapFrames(frames, fresh, context),
      prompt: '', seed: newSeed(), cut: fresh, first: '', last: '', memory: state.bible ? 'cast' : 'scene',
    });
    clearNonLastLoop(state);
    return index;
  }
  const fresh = index === 0;
  state.boxes.push({
    id: newId(state),
    frames: frames == null ? defaultFrames(fresh, context) : snapFrames(frames, fresh, context),
    prompt: '', seed: newSeed(), cut: false, first: '', last: '', memory: 'scene',
  });
  clearNonLastLoop(state);
  return index;
}

export function addImportedBox(state, { id = null, frames, importName = '', start = null, track = null, seed = null } = {}) {
  const index = state.boxes.length;
  const count = Math.max(1, Math.round(Number(frames) || 1));
  const boxId = typeof id === 'string' && id.trim() ? id.trim() : newId(state);
  const name = typeof importName === 'string' ? importName.trim() : '';
  const boxSeed = seed != null ? (seedValue(seed) ?? newSeed()) : newSeed();
  const box = {
    id: boxId,
    frames: count,
    exact: true,
    prompt: '',
    seed: boxSeed,
    cut: true,
    first: '',
    last: '',
    memory: 'scene',
    imported: true,
    ...(name ? { import_name: name } : {}),
  };
  if (tracks.enabled(state)) {
    const videoTracks = (state.tracks ?? []).filter((t) => t.type === 'video');
    const trackId = (typeof track === 'string' && videoTracks.some((t) => t.id === track))
      ? track
      : (videoTracks[0]?.id ?? 'v1');
    const boxStart = Number.isInteger(start) && start >= 0
      ? start
      : state.boxes.reduce((end, item, i) => (
        item.track === trackId ? Math.max(end, (item.start ?? 0) + visibleFrames(state, i)) : end
      ), 0);
    box.track = trackId;
    box.start = boxStart;
  }
  state.boxes.push(box);
  clearNonLastLoop(state);
  return index;
}

export function removeBox(state, index, context) {
  const targetBox = state?.boxes?.[index];
  if (tracks.isBoxOnLockedTrack(state, targetBox)) {
    throw new Error(tracks.trackLockedMessage(state, targetBox.track));
  }
  const beforeMarkers = captureMarkersBefore(state);
  const isTracks = tracks.enabled(state);
  let next = null;
  if (isTracks) {
    const ti = tracks.buildIndex(state);
    const group = tracks.trackIndices(state, index, ti);
    const pos = group.indexOf(index);
    const nextIdx = pos >= 0 && pos + 1 < group.length ? group[pos + 1] : null;
    next = nextIdx != null ? state.boxes[nextIdx] : null;
  }
  const [removed] = state.boxes.splice(index, 1);
  pruneWindows(state);
  if (!isTracks) next = state.boxes[index] ?? null;
  for (const entity of Array.isArray(state.bible?.entities) ? state.bible.entities : []) {
    if (Array.isArray(entity?.pins)) entity.pins = entity.pins.filter((pin) => pin?.box !== removed.id);
    if (!Array.isArray(entity?.looks)) continue;
    const taken = !next || entity.looks.some((look) => look?.from === next.id);
    entity.looks = entity.looks.flatMap((look) => look?.from !== removed.id ? [look]
      : taken ? [] : [{ ...look, from: next.id }]);
  }
  normalize(state, context);
  autoReconcileMarkers(state, beforeMarkers);
  return Math.min(index, state.boxes.length - 1);
}

// What a deleted clip leaves behind elsewhere in the Timeline: timed windows, Cast pins and looks that name it.
export function forgetBoxes(state, ids) {
  const gone = new Set(ids);
  pruneWindows(state);
  for (const entity of Array.isArray(state.bible?.entities) ? state.bible.entities : []) {
    if (Array.isArray(entity?.pins)) entity.pins = entity.pins.filter((pin) => !gone.has(pin?.box));
    if (Array.isArray(entity?.looks)) entity.looks = entity.looks.filter((look) => !gone.has(look?.from));
  }
}

export function moveBox(state, index, delta, context) {
  const target = index + delta;
  if (target < 0 || target >= state.boxes.length) return index;
  const beforeMarkers = captureMarkersBefore(state);
  const [box] = state.boxes.splice(index, 1);
  state.boxes.splice(target, 0, box);
  normalize(state, context);
  autoReconcileMarkers(state, beforeMarkers);
  return target;
}

export function duplicateBox(state, index, context) {
  const beforeMarkers = captureMarkersBefore(state);
  state.boxes.splice(index + 1, 0, { ...structuredClone(state.boxes[index]), id: newId(state), seed: newSeed(), cut: false });
  const copy = state.boxes[index + 1];
  delete copy.new_scene;
  delete copy.loop_to_start;
  // The copy follows a clip with several videos, so it starts with a Cut; its videos get ids of their own.
  if (copy.layers?.length) {
    copy.cut = true;
    const ids = new Map();
    for (const layer of copy.layers) {
      const id = newId(state);
      ids.set(layer.id, id);
      Object.assign(layer, {id, seed: newSeed()});
    }
    const sw = copy.switch;
    sw.cuts = sw.cuts.map((cut) => ({...cut, to: ids.get(cut.to) ?? copy.id}));
    if (ids.has(sw.sound)) sw.sound = ids.get(sw.sound);
    if (sw.align) {
      sw.align = Object.fromEntries(Object.entries(sw.align).map(([video, shift]) => [ids.get(video) ?? copy.id, shift]));
    }
  }
  if (copy.patches?.length) {
    for (const patch of copy.patches) {
      patch.id = newPatchId(state);
      delete patch.active_take;
    }
  }
  normalize(state, context);
  autoReconcileMarkers(state, beforeMarkers);
  return index + 1;
}

export function setCut(state, index, cut, context) {
  const beforeMarkers = captureMarkersBefore(state);
  state.boxes[index].cut = cut;
  if (!cut) {
    delete state.boxes[index].new_scene;
    if (state.boxes[index].join && state.boxes[index].join.kind !== 'continue') delete state.boxes[index].join;
  }
  normalize(state, context);
  autoReconcileMarkers(state, beforeMarkers);
}

export const JOINS = ['continue', 'transition', 'cut', 'new_scene'];

// The box's join kind: its join's kind when the flags allow it, else the kind its flags give.
export function joinKind(box) {
  const flags = box.cut ? (box.new_scene ? 'new_scene' : 'cut') : 'continue';
  const kind = box.join?.kind;
  return kind === flags || (kind === 'transition' && flags === 'continue') ? kind : flags;
}

// Sets the flags for `kind`; the join is kept only for a transition or a note, as story_bible.saved_join.
export function setJoin(state, index, kind, note, context) {
  setCut(state, index, kind === 'cut' || kind === 'new_scene', context);
  const box = state.boxes[index];
  if (kind === 'new_scene') box.new_scene = true;
  else delete box.new_scene;
  const text = String(note ?? '').trim();
  if (kind === 'transition' || text) box.join = { kind, note: text };
  else delete box.join;
}

// Pure clip-control projection shared by TimelineEditor (Studio Inspector) and TimelineFace (node face).
export function clipControlState(state, index, { readOnly = false, context = null, trackIndex = null } = {}) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  const hasClips = boxes.length > 0;
  const clipValues = hasClips ? boxes.map((_, i) => `Clip ${i + 1}`) : ['No clips'];
  const locked = Array.isArray(readOnly) ? readOnly.length > 0 : Boolean(readOnly);
  const validIndex = Number.isInteger(index) && index >= 0 && index < boxes.length;
  const box = validIndex ? boxes[index] : null;
  if (!box) {
    return {
      hasBox: false,
      hasClips,
      locked,
      isImported: false,
      isFreeze: false,
      isRetimed: false,
      isFresh: false,
      renderedFrames: 0,
      visibleFrames: 0,
      clip: { value: 'No clips', values: clipValues, disabled: !hasClips },
      frames: { value: 1, min: 1, max: maxFrames(state), readOnly: false, disabled: true },
      exact: { value: false, disabled: true },
      join: { value: 'continue', disabled: true },
      seed: { value: '', disabled: true },
      newSeed: { disabled: true },
      seedMode: { value: 'fixed', label: 'Fixed', disabled: true },
      memory: { value: 'off', allowCast: Boolean(state?.bible), disabled: true },
      refmods: { value: false, disabled: true },
    };
  }
  const isImportedBox = isImported(state, index);
  const isFreezeBox = Boolean(box.freeze);
  const isRetimedBox = isClipRetimed(box);
  const isFreshBox = isFresh(state, index, trackIndex);
  const rendered = renderedFrames(state, index);
  const visible = visibleFrames(state, index);
  const framesValue = !isImportedBox && !isFreezeBox && isRetimedBox ? rendered : visible;
  const ctx = context != null && Number.isFinite(Number(context)) ? Number(context) : 0;
  const frameLimits = isImportedBox
    ? { min: 1, max: IMPORTED_MAX_FRAMES }
    : limits(isFreshBox, ctx, maxFrames(state));
  const lengthDisabled = locked || isImportedBox || isFreezeBox || isRetimedBox;
  const seedModeValue = box.seed_mode === 'randomize' ? 'randomize' : 'fixed';
  return {
    hasBox: true,
    hasClips,
    locked,
    isImported: isImportedBox,
    isFreeze: isFreezeBox,
    isRetimed: isRetimedBox,
    isFresh: isFreshBox,
    renderedFrames: rendered,
    visibleFrames: visible,
    clip: { value: `Clip ${index + 1}`, values: clipValues, disabled: !hasClips },
    frames: {
      value: framesValue,
      min: frameLimits.min,
      max: frameLimits.max,
      readOnly: isImportedBox,
      disabled: lengthDisabled,
    },
    exact: { value: Boolean(box.exact), disabled: lengthDisabled },
    join: { value: joinKind(box), disabled: locked || index === 0 },
    seed: { value: String(box.seed ?? ''), disabled: locked },
    newSeed: { disabled: locked },
    seedMode: {
      value: seedModeValue,
      label: seedModeValue === 'randomize' ? 'Randomize' : 'Fixed',
      disabled: locked,
    },
    memory: {
      value: box.memory ?? 'off',
      allowCast: Boolean(state?.bible || box.memory === 'cast'),
      disabled: locked,
    },
    refmods: { value: Boolean(box.flf_refmods), disabled: locked },
  };
}

// The file `slot` plays now, as reference_replacements.file_for resolves it: a replacement's own file or its source
// slot's, else the slot's own picture or clip. null when nothing plays there or the replacements form a cycle.
export function recordingFile(state, slot) {
  const replacements = state.reference_replacements ?? {}, seen = new Set();
  let name = slot;
  while (replacements[name]) {
    if (seen.has(name)) return null;
    seen.add(name);
    if (replacements[name].file) return replacements[name].file;
    name = replacements[name].source;
  }
  return [...state.pictures ?? [], ...state.voice_clips ?? [], ...state.audio_clips ?? []]
    .find((entry) => entry.slot === name)?.file ?? null;
}

// Cue and clip times are decimal seconds; an edge within this of a frame edge is on it, as dialogue.EPSILON.
const CUE_EPSILON = 1e-6;

// [first frame, end frame, portrayal] of each part of `cue` its bound recording plays, rounded outward as
// dialogue.placed rounds them; [] when the cue is unbound or outside its clip's window.
function cueFrames(state, cue, renderIndex = null, spans = null) {
  const slot = cue.recording?.slot, file = recordingFile(state, slot), wanted = cue.recording?.file;
  const clip = (state.audio_clips ?? []).find((item) => item.slot === slot);
  if (!clip || (state.disabled_refs ?? []).includes(slot) || !file || !wanted
      || ['type', 'subfolder', 'filename'].some((key) => (file[key] ?? '') !== (wanted[key] ?? ''))) return [];
  const parts = [];
  let cursor = cue.start;
  for (const span of [...cue.spans ?? []].sort((one, other) => one.start - other.start)) {
    if (span.start > cursor) parts.push([cursor, span.start, cue.portrayal]);
    parts.push([span.start, span.end, span.portrayal]);
    cursor = span.end;
  }
  if (cursor < cue.end) parts.push([cursor, cue.end, cue.portrayal]);
  let windows;
  // One window, unless the boxes each hear their own: the clip is locked to them, or plays through bridges.
  if (!Object.hasOwn(clip, 'box_windows') && clip.through_bridges !== true) {
    windows = [{box: null, offset: 0, start: clip.start, source_start: clip.source_start, duration: clip.duration}];
  } else if (renderIndex) {
    windows = getClipWindows(clip, renderIndex, renderIndex.baseSpans).windows;
  } else {
    windows = resolveWindows(clip, spans ?? baseAudioBoxSpans(state));
  }
  return windows.flatMap(window => {
  const start = Math.max(cue.start, window.source_start), end = Math.min(cue.end, window.source_start + window.duration);
  const frame = seconds => (window.start + seconds-window.source_start)*FPS;
  return parts.map(([first, last, portrayal]) => [Math.max(first, start), Math.min(last, end), portrayal])
    .filter(([first, last]) => last - first > CUE_EPSILON)
    .map(([first, last, portrayal]) => [Math.floor(frame(first) + CUE_EPSILON), Math.ceil(frame(last) - CUE_EPSILON), portrayal]);
  });
}

// Whether box `index` asks H3 for speech someone may say on screen, as dialogue.speaks: typed <d>, or a bound cue
// over its frames that isn't all voiceover.
export function speaks(state, index, renderIndex = null) {
  const box = state.boxes[index];
  if ([state.prompt, box.prompt].some((text) => String(text ?? '').includes('<d>'))) return true;
  if (box.dialogue === 'manual') return false;
  const cues = state.dialogue?.cues ?? [];
  if (!cues.length) return false;
  const start = renderIndex ? getLinearStarts(state, renderIndex)[index] : baseStartFrame(state, index);
  const rendered = box?.freeze && Number.isInteger(box.freeze.frames) ? box.freeze.frames : box.frames;
  const end = start + rendered;
  const allCueFrames = renderIndex ? getCueFrames(state, renderIndex) : null;
  let lazySpans = null;
  for (let i = 0; i < cues.length; i++) {
    let ranges;
    if (allCueFrames) ranges = allCueFrames[i];
    else {
      const cue = cues[i];
      const clip = (state.audio_clips ?? []).find((item) => item.slot === cue.recording?.slot);
      if (clip && Object.hasOwn(clip, 'box_windows') && !lazySpans) lazySpans = baseAudioBoxSpans(state);
      ranges = cueFrames(state, cue, null, lazySpans);
    }
    if (ranges.some(([first, last, portrayal]) => portrayal !== 'voiceover' && first < end && last > start)) return true;
  }
  return false;
}

// What may sound wrong in clip `index` with several videos: a bound line across a swap while the sound follows the
// screen switches voices mid-line.
export function swapWarnings(state, index, renderIndex = null) {
  const box = state.boxes[index], sw = box?.switch;
  if (!sw || (sw.sound ?? 'screen') !== 'screen') return [];
  const cues = state.dialogue?.cues ?? [];
  if (!cues.length) return [];
  const start = renderIndex ? getLinearStarts(state, renderIndex)[index] : baseStartFrame(state, index);
  let lines;
  if (renderIndex) lines = getCueFrames(state, renderIndex).flat();
  else {
    const needsSpans = (state.audio_clips ?? []).some((clip) => Object.hasOwn(clip, 'box_windows'));
    const spans = needsSpans ? baseAudioBoxSpans(state) : null;
    lines = cues.flatMap((cue) => cueFrames(state, cue, null, spans));
  }
  return sw.cuts.filter((cut) => lines.some(([first, last]) => first < start + cut.at && last > start + cut.at))
    .map((cut) => `A line crosses the swap at frame ${cut.at} while the sound follows the screen, so the voice `
      + 'switches mid-line. Choose one video’s sound for this clip.');
}

export function memorySources(state, index, renderIndex = null, precomputedMentions = null) {
  const box = state.boxes[index];
  if (!box || !box.memory || box.memory === 'off') return [];
  const ti = renderIndex?.trackIndex ?? (tracks.enabled(state) ? tracks.buildIndex(state, (item, i) => visibleFrames(state, i)) : null);
  const foundMentions = box.memory === 'cast' ? (precomputedMentions ?? mentions(assemblePrompt(state, index, renderIndex))) : precomputedMentions;
  const sources = box.memory === 'scene' ? sceneSources(state, index, renderIndex)
    : box.memory === 'scene_tail' ? sceneTailSources(state, index, renderIndex)
    : box.memory === 'cast' ? castSources(state, index, renderIndex, foundMentions, ti) : box.memories ?? [];
  const beforeIndex = tracks.previousIndex(state, index, false, ti);
  if (beforeIndex === null || !box.cut || box.new_scene) return sources;
  const previous = state.boxes[beforeIndex];
  if (box.memory === 'cast') {
    if (speaks(state, index, renderIndex) || speaks(state, beforeIndex, renderIndex)) return sources;
    const budget = castWindowBudget(state, index, renderIndex, foundMentions);
    if (budget <= 0 || !castAllowsPredecessorContinuity(state, index, renderIndex, ti)) return sources;
    return [{box: previous.id, frame: 0, label: 'the previous shot before this cut', whole: true},
      ...sources.filter((item) => item.box !== previous.id)].slice(0, budget);
  }
  if (box.memory === 'scene_tail' || speaks(state, index, renderIndex) || speaks(state, beforeIndex, renderIndex)) {
    const before = {box: previous.id, frame: Math.max(0, previous.frames - 5), label: 'the moment before this cut'};
    return sources.some((item) => item.box === before.box && item.frame === before.frame) ? sources : [...sources, before];
  }
  return [{box: previous.id, frame: 0, label: 'the previous shot before this cut', whole: true},
    ...sources.filter(item => box.memory === 'selected' || item.box !== previous.id)];
}

function sceneSources(state, index, renderIndex = null) {
  const box = state.boxes[index];
  const ti = renderIndex?.trackIndex ?? null;
  const indices = tracks.trackIndices(state, index, ti);
  const pos = ti ? ti.posInTrack[index] : indices.indexOf(index);
  let start;
  if (renderIndex) {
    start = getSceneStarts(state, renderIndex)[index];
  } else {
    start = indices[0];
    for (let p = 0; p <= pos; p++) {
      const i = indices[p];
      if ((state.boxes[i].cut && state.boxes[i].new_scene) || state.boxes[i].plate_changes?.length) start = i;
    }
  }
  if (start === index) return [];
  const previous = state.boxes[indices[pos - 1]];
  return [{box: state.boxes[start].id, frame: 0, label: 'scene establishing view'}, box.cut
    ? {box: previous.id, frame: Math.max(0, previous.frames - 5), label: 'the moment before this cut'}
    : {box: previous.id, frame: Math.max(0, Math.floor((previous.frames - 5) / 2)), label: 'earlier view of the current scene'}];
}

function sceneTailSources(state, index, renderIndex = null) {
  const box = state.boxes[index];
  const ti = renderIndex?.trackIndex ?? null;
  const indices = tracks.trackIndices(state, index, ti);
  const pos = ti ? ti.posInTrack[index] : indices.indexOf(index);
  let start;
  if (renderIndex) {
    start = getSceneStarts(state, renderIndex)[index];
  } else {
    start = indices[0];
    for (let p = 0; p <= pos; p++) {
      const i = indices[p];
      if ((state.boxes[i].cut && state.boxes[i].new_scene) || state.boxes[i].plate_changes?.length) start = i;
    }
  }
  if (start === index) return [];
  const previous = state.boxes[indices[pos - 1]];
  const label = box.cut ? 'the moment before this cut' : 'latest state of the current scene';
  return [{box: previous.id, frame: Math.max(0, previous.frames - 5), label}];
}

export function sceneHasPriorContinuation(state, index, trackIndex = null) {
  const indices = tracks.trackIndices(state, index, trackIndex);
  const pos = trackIndex ? trackIndex.posInTrack[index] : indices.indexOf(index);
  if (pos <= 1) return false;
  let startPos = 0;
  for (let p = 0; p <= pos; p++) {
    const item = state.boxes[indices[p]];
    if ((item.cut && item.new_scene) || item.plate_changes?.length) startPos = p;
  }
  for (let p = startPos + 1; p < pos; p++) {
    if (!state.boxes[indices[p]].cut) return true;
  }
  return false;
}

// The entity's look at box `index`: 0 for its description, or k for looks[k-1], as story_bible.look_at.
export function lookAt(entity, boxes, index, positionMap = null, trackIndex = null) {
  const ti = trackIndex?.trackIndex ?? trackIndex;
  const position = positionMap ?? ti?.indexById ?? new Map(boxes.map((box, i) => [box.id, i]));
  if (ti?.enabled) {
    const target = ti.placements[index];
    if (!target) return 0;
    let chosen = 0, bestStart = -Infinity;
    (entity.looks ?? []).forEach((look, k) => {
      const at = position.get(look?.from);
      if (at === undefined) return;
      const p = ti.placements[at];
      if (!p || p.track !== target.track) return;
      if (p.start <= target.start && p.start > bestStart) [chosen, bestStart] = [k + 1, p.start];
    });
    return chosen;
  }
  let chosen = 0, start = -1;
  (entity.looks ?? []).forEach((look, k) => {
    const at = position.get(look?.from);
    if (at !== undefined && start < at && at <= index) [chosen, start] = [k + 1, at];
  });
  return chosen;
}

// Remaining Cast memory window budget, as h3_continuity/cast_memory.window_budget.
function castWindowBudget(state, index, renderIndex = null, precomputedMentions = null) {
  const found = precomputedMentions ?? mentions(assemblePrompt(state, index, renderIndex));
  const externalVideos = new Set(
    found
      .filter((ref) => ref.kind === 'video' || ref.kind === 'video_audio')
      .map((ref) => (ref.kind === 'video_audio' ? ref.name.replace('video_audio', 'video') : ref.name)),
  ).size;
  return Math.max(0, 3 - externalVideos - refmodVideos(state, index, renderIndex, found));
}

// Whether Cast box `index` allows predecessor cut continuity, as h3_continuity/cast_memory.allows_predecessor_continuity.
function castAllowsPredecessorContinuity(state, index, renderIndex = null, trackIndex = null) {
  const box = state.boxes[index];
  if (!box || box.new_scene) return false;
  const ti = trackIndex ?? renderIndex?.trackIndex ?? (tracks.enabled(state) ? tracks.buildIndex(state, (item, i) => visibleFrames(state, i)) : null);
  const beforeIndex = tracks.previousIndex(state, index, false, ti);
  if (beforeIndex === null) return false;
  const schedule = box.schedule;
  if (!state.bible || !record(schedule)) return true;
  const previous = state.boxes[beforeIndex].schedule;
  if (schedule.place == null) return !record(previous) || previous.place == null;
  const byId = renderIndex ? getEntityMap(state, renderIndex)
    : new Map((Array.isArray(state.bible.entities) ? state.bible.entities : []).filter(record)
      .map((entity) => [entity.id, entity]));
  const place = byId.get(schedule.place);
  return !!place && record(previous) && previous.place === place.id;
}

// Cast memory's windows, as h3_continuity/cast_memory.windows.
function castSources(state, index, renderIndex = null, precomputedMentions = null, trackIndex = null) {
  const box = state.boxes[index];
  const ti = trackIndex ?? renderIndex?.trackIndex ?? (tracks.enabled(state) ? tracks.buildIndex(state, (item, i) => visibleFrames(state, i)) : null);
  const foundMentions = precomputedMentions ?? mentions(assemblePrompt(state, index, renderIndex));
  const budget = castWindowBudget(state, index, renderIndex, foundMentions);
  if (budget <= 0) return [];
  const beforeIndex = tracks.previousIndex(state, index, false, ti);
  const allowPrev = castAllowsPredecessorContinuity(state, index, renderIndex, ti);
  const beforeWindow = allowPrev && box.cut
    ? {box: state.boxes[beforeIndex].id, frame: Math.max(0, state.boxes[beforeIndex].frames - 5), label: 'the moment before this cut'}
    : null;
  const schedule = box.schedule;
  if (!state.bible || !record(schedule)) {
    if (box.new_scene) return [];
    const trimmed = sceneSources(state, index, renderIndex).slice(0, budget);
    if (beforeWindow && !trimmed.some((item) => item.box === beforeWindow.box && item.frame === beforeWindow.frame)) {
      return [...trimmed.slice(0, budget - 1), beforeWindow];
    }
    return trimmed;
  }
  const position = ti ? ti.indexById : new Map(state.boxes.map((item, i) => [item.id, i]));
  const byId = renderIndex ? getEntityMap(state, renderIndex)
    : new Map((Array.isArray(state.bible.entities) ? state.bible.entities : []).filter(record)
      .map((entity) => [entity.id, entity]));
  const mentionedImages = new Set(foundMentions.filter((ref) => ref.kind === 'image').map((ref) => ref.name));
  const scheduled = (Array.isArray(schedule.entities) ? schedule.entities : []).map((id) => byId.get(id));
  const found = [];
  for (const kind of ['character', 'prop']) {
    for (const entity of scheduled) {
      if (entity?.kind === kind && !shownAt(state, index, entity, position, mentionedImages, ti))
        found.push(castMoment(state, index, entity, position, characterBox, renderIndex, ti));
    }
  }
  if (!box.new_scene) {
    const place = schedule.place == null ? undefined : byId.get(schedule.place);
    const atPlace = !!place && allowPrev;
    if (place && !(atPlace && !box.cut)) found.push(castMoment(state, index, place, position, placeBox, renderIndex, ti));
    if (beforeWindow) found.push(beforeWindow);
  }
  const result = [];
  for (const window of found) {
    if (window && !result.some((item) => item.box === window.box && item.frame === window.frame)) result.push(window);
  }
  const trimmed = result.slice(0, budget);
  if (beforeWindow && !trimmed.some((item) => item.box === beforeWindow.box && item.frame === beforeWindow.frame)) {
    return [...trimmed.slice(0, budget - 1), beforeWindow];
  }
  return trimmed;
}

// The box's RefMods videos, as timeline.box_slots counts them.
function refmodVideos(state, index, renderIndex = null, precomputedMentions = null) {
  let plates = {};
  try { plates = effectivePlates(state, index, 0, renderIndex); } catch { plates = {}; }
  const mods = renderIndex ? getEffectiveRefmods(state, renderIndex).refmodsMap
    : new Map(effectiveRefmods(state).map((ref) => [ref.slot, ref]));
  return (precomputedMentions ?? mentions(assemblePrompt(state, index, renderIndex)))
    .filter((ref) => ref.kind === 'image' && mods.get(ref.name)?.kind === 'video' && !plates[ref.name]).length;
}

function shownAt(state, index, entity, positionMap = null, mentionedImages = null, trackIndex = null) {
  const look = lookAt(entity, state.boxes, index, positionMap, trackIndex);
  const own = (look ? entity.looks[look - 1].pictures : entity.pictures) ?? [];
  const mentioned = mentionedImages ?? new Set(mentions(assemblePrompt(state, index)).filter((ref) => ref.kind === 'image').map((ref) => ref.name));
  return own.some((slot) => mentioned.has(slot));
}

function castMoment(state, index, entity, position, earlierBox, renderIndex = null, trackIndex = null) {
  const ti = trackIndex ?? renderIndex?.trackIndex ?? (tracks.enabled(state) ? tracks.buildIndex(state, (item, i) => visibleFrames(state, i)) : null);
  const look = lookAt(entity, state.boxes, index, position, ti);
  const start = look ? position.get(entity.looks[look - 1].from) : null;
  let moment = null;
  if (ti?.enabled) {
    const target = ti.placements[index];
    const lookStart = start != null ? ti.placements[start]?.start : null;
    let bestStart = -Infinity;
    for (const pin of Array.isArray(entity.pins) ? entity.pins : []) {
      const at = position.get(pin?.box);
      if (at === undefined || at === index) continue;
      const p = ti.placements[at];
      if (!p || p.track !== target.track) continue;
      if (p.start >= target.start || (lookStart != null && p.start < lookStart)) continue;
      if (!Number.isInteger(pin.frame) || pin.frame < 0 || pin.frame >= state.boxes[at].frames) continue;
      if (!moment || p.start >= bestStart) {
        moment = {at, frame: pin.frame};
        bestStart = p.start;
      }
    }
  } else {
    const minAt = start ?? 0;
    for (const pin of Array.isArray(entity.pins) ? entity.pins : []) {
      const at = position.get(pin?.box);
      if (at !== undefined && minAt <= at && at < index && Number.isInteger(pin.frame) && pin.frame >= 0
          && pin.frame < state.boxes[at].frames && (!moment || at >= moment.at)) moment = {at, frame: pin.frame};
    }
  }
  moment ??= earlierBox(state, index, entity, start, renderIndex, ti);
  if (!moment) return null;
  const label = Object.entries(state.boxes[index].cast ?? {}).find(([, value]) => value === entity.id)?.[0] ?? entity.name;
  return {box: state.boxes[moment.at].id, frame: moment.frame, label: `showing ${label}`};
}

function characterBox(state, index, entity, start, renderIndex = null, trackIndex = null) {
  const ti = trackIndex ?? renderIndex?.trackIndex ?? (tracks.enabled(state) ? tracks.buildIndex(state, (item, i) => visibleFrames(state, i)) : null);
  if (ti?.enabled) {
    const target = ti.placements[index];
    const targetStart = target.start;
    const lookStart = start != null ? ti.placements[start]?.start : null;
    if (renderIndex) {
      const list = getCastAppearances(state, renderIndex).characterBoxes.get(`${target.track}\0${entity.id}`);
      if (!list?.length) return null;
      let lo = 0, hi = list.length;
      if (lookStart != null) {
        while (lo < hi) {
          const mid = (lo + hi) >>> 1;
          if (ti.placements[list[mid]].start < lookStart) lo = mid + 1;
          else hi = mid;
        }
      }
      if (lo < list.length && ti.placements[list[lo]].start < targetStart) {
        const at = list[lo];
        return {at, frame: Math.max(0, state.boxes[at].frames - 5)};
      }
      return null;
    }
    for (const at of tracks.trackIndices(state, index, ti)) {
      if (at === index) continue;
      const p = ti.placements[at];
      if (p.start >= targetStart || (lookStart != null && p.start < lookStart)) continue;
      const box = state.boxes[at];
      if (Array.isArray(box.schedule?.entities) && box.schedule.entities.includes(entity.id)) {
        return {at, frame: Math.max(0, box.frames - 5)};
      }
    }
    return null;
  }
  const minAt = start ?? 0;
  if (renderIndex) {
    const list = getCastAppearances(state, renderIndex).characterBoxes.get(entity.id);
    if (!list?.length) return null;
    let lo = 0, hi = list.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (list[mid] < minAt) lo = mid + 1;
      else hi = mid;
    }
    if (lo < list.length && list[lo] < index) {
      const at = list[lo];
      return {at, frame: Math.max(0, state.boxes[at].frames - 5)};
    }
    return null;
  }
  for (let at = minAt; at < index; at++) {
    const box = state.boxes[at];
    if (Array.isArray(box.schedule?.entities) && box.schedule.entities.includes(entity.id)) {
      return {at, frame: Math.max(0, box.frames - 5)};
    }
  }
  return null;
}

function placeBox(state, index, entity, start, renderIndex = null, trackIndex = null) {
  const ti = trackIndex ?? renderIndex?.trackIndex ?? (tracks.enabled(state) ? tracks.buildIndex(state, (item, i) => visibleFrames(state, i)) : null);
  if (ti?.enabled) {
    const target = ti.placements[index];
    const targetStart = target.start;
    const lookStart = start != null ? ti.placements[start]?.start : null;
    if (renderIndex) {
      const list = getCastAppearances(state, renderIndex).placeBoxes.get(`${target.track}\0${entity.id}`);
      if (!list?.length) return null;
      let lo = 0, hi = list.length;
      while (lo < hi) {
        const mid = (lo + hi) >>> 1;
        if (ti.placements[list[mid]].start < targetStart) lo = mid + 1;
        else hi = mid;
      }
      if (lo > 0 && (lookStart == null || ti.placements[list[lo - 1]].start >= lookStart)) {
        const at = list[lo - 1];
        return {at, frame: Math.max(0, state.boxes[at].frames - 5)};
      }
      return null;
    }
    const indices = tracks.trackIndices(state, index, ti);
    for (let k = indices.length - 1; k >= 0; k--) {
      const at = indices[k];
      if (at === index) continue;
      const p = ti.placements[at];
      if (p.start >= targetStart || (lookStart != null && p.start < lookStart)) continue;
      const box = state.boxes[at];
      if (box.schedule?.place === entity.id) {
        return {at, frame: Math.max(0, box.frames - 5)};
      }
    }
    return null;
  }
  const minAt = start ?? 0;
  if (renderIndex) {
    const list = getCastAppearances(state, renderIndex).placeBoxes.get(entity.id);
    if (!list?.length) return null;
    let lo = 0, hi = list.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (list[mid] < index) lo = mid + 1;
      else hi = mid;
    }
    if (lo > 0 && list[lo - 1] >= minAt) {
      const at = list[lo - 1];
      return {at, frame: Math.max(0, state.boxes[at].frames - 5)};
    }
    return null;
  }
  for (let at = index - 1; at >= minAt; at--) {
    if (state.boxes[at].schedule?.place === entity.id) return {at, frame: Math.max(0, state.boxes[at].frames - 5)};
  }
  return null;
}

// Plain parts {text} and mentions {text, name, kind}; the texts of the parts join back to `text`.
export function mentionParts(text) {
  const source = String(text ?? '');
  const parts = [];
  let at = 0;
  for (const match of source.matchAll(MENTION)) {
    if (match.index > at) parts.push({ text: source.slice(at, match.index) });
    const kind = match[1].toLowerCase();
    parts.push({ text: match[0], name: `${kind}${Number(match[2])}`, kind });
    at = match.index + match[0].length;
  }
  if (at < source.length) parts.push({ text: source.slice(at) });
  return parts;
}

export function mentions(text) {
  const found = [];
  for (const match of String(text ?? '').matchAll(MENTION)) {
    const kind = match[1].toLowerCase(), name = `${kind}${Number(match[2])}`;
    if (!found.some((item) => item.name === name)) found.push({ kind, name });
  }
  return found;
}

export function assemblePrompt(state, index, renderIndex = null, precomputedActive = null, context = 0) {
  const box = state.boxes[index];
  const carryMs = record(box?.prompt_spec) && context && !isFresh(state, index, renderIndex?.trackIndex ?? null)
    ? Math.round(context * 1000 / FPS)
    : 0;
  const rawBoxPrompt = record(box?.prompt_spec) ? compilePromptSpec(box.prompt_spec, { carryMs }) : box?.prompt;
  const rawShared = (state.prompt ?? '').trim();
  const rawPrompt = (rawBoxPrompt ?? '').trim();
  const sharedHasAt = rawShared.includes('@');
  const promptHasAt = rawPrompt.includes('@');
  let view = state;
  const audioClips = state.audio_clips ?? [];
  if (audioClips.length && (sharedHasAt || promptHasAt)) {
    const active = precomputedActive ?? activeAudioClips(state, index, 0, renderIndex);
    const activeSet = active.length ? new Set(active) : null;
    const inactive = [];
    for (let i = 0; i < audioClips.length; i++) {
      const clip = audioClips[i];
      if (!activeSet || !activeSet.has(clip)) inactive.push(clip.slot);
    }
    if (inactive.length) view = {disabled_refs: [...state.disabled_refs ?? [], ...inactive]};
  }
  const shared = sharedHasAt ? withoutDisabledRefs(rawShared, view) : rawShared;
  const prompt = promptHasAt ? withoutDisabledRefs(rawPrompt, view) : rawPrompt;
  if (shared && /^(integrated_multimodal_description:|detailed_description:|subject_definitions:|summary:|retention_analysis:|For the target video,|How the reference pictures align)/.test(prompt)
      && prompt.includes('\noverall_soundscape:') && prompt.includes('\nnon_diegetic_music:')
      && prompt.includes('[Shot 1] ')) {
    return prompt.replace('[Shot 1] ', () => `[Shot 1] ${shared} `);
  }
  return shared && prompt ? `${shared}\n\n${prompt}` : shared || prompt;
}

export function referenceEnabled(state, name) {
  const disabled = state.disabled_refs ?? [];
  return !disabled.includes(name) && !(name?.startsWith('video_audio') && disabled.includes(name.replace('video_audio', 'video')));
}

export function referenceType(name) {
  return /^(image|video_audio|video|audio)[1-9]\d*$/.exec(name)?.[1] ?? '';
}

export function referenceMediaType(state,name) {
  return state.refmods?.some(ref=>ref.slot===name&&ref.kind==='video') ? 'refmod_video' : referenceType(name);
}

export function effectiveRefmods(state,{includeDisabled=false}={}) {
  if (!state.refmods?.length && !state.reference_replacements) return [];
  const mods=new Map((state.refmods??[]).filter(ref=>includeDisabled||(ref.strength??1)>0).map(ref=>[ref.slot,ref]));
  const replacements=state.reference_replacements??{};
  const resolve=(slot,path=[])=> {
    if(path.includes(slot))return null;
    const replacement=replacements[slot];
    if(!replacement)return mods.get(slot);
    if(!replacement.source)return null;
    const source=resolve(replacement.source,[...path,slot]);
    return source?{...source,slot}:null;
  };
  return [...new Set([...mods.keys(),...Object.keys(replacements)])].map(slot=>resolve(slot)).filter(Boolean);
}

const referenceGroup = {image:'images',video:'videos',audio:'audios',video_audio:'video_audios'};

function soundtrackPairingProblems(replacements) {
  const effective={...replacements};
  for(const [slot,value] of Object.entries(replacements)) {
    if(referenceType(slot)==='video')effective[slot.replace('video','video_audio')]??=value.source
      ? {source:value.source.replace('video','video_audio')} : value;
  }
  const origin=(slot,path=[])=> {
    if(path.includes(slot))return null;
    const value=effective[slot];
    return value?.source?origin(value.source,[...path,slot]):value??{source:slot};
  };
  return Object.keys(replacements).filter(slot=>referenceType(slot)==='video_audio').flatMap(slot=> {
    const audio=origin(slot),video=origin(slot.replace('video_audio','video'));
    if(!audio||!video||audio.file)return [];
    const paired=video.source?{source:video.source.replace('video','video_audio')}:video;
    return JSON.stringify(audio)===JSON.stringify(paired)?[]:[[slot,`Replacement soundtrack @${slot} must stay paired with its video.`]];
  });
}

export function referencePools(state, pools, viewUrl) {
  const original = new Map(Object.values(pools).flat().map(ref => [ref.name,ref]));
  const replacements = state.reference_replacements ?? {};
  const pairing=new Map(soundtrackPairingProblems(replacements));
  const names = new Set([...original.keys(),...Object.keys(replacements)]);
  const hasSoundtrack = (slot,path=[]) => {
    if(path.includes(slot))return false;
    const replacement=replacements[slot];
    if(replacement?.file)return true; // Uploaded video audio is validated when its components are decoded.
    if(replacement?.source)return hasSoundtrack(replacement.source,[...path,slot]);
    return original.has(slot.replace('video','video_audio'));
  };
  for (const [name,value] of Object.entries(replacements)) {
    if (referenceType(name) !== 'video') continue;
    const paired = name.replace('video','video_audio');
    if (original.has(paired) || hasSoundtrack(name)) names.add(paired);
  }
  const resolve = (name, path = []) => {
    if(pairing.has(name))return {name,problem:pairing.get(name)};
    if (path.includes(name)) return {name,problem:`Reference replacement cycle: ${[...path,name].join(' → ')}.`};
    let replacement = replacements[name];
    if (!replacement && referenceType(name) === 'video_audio') {
      const video = replacements[name.replace('video_audio','video')];
      if (video) replacement = video.source ? {source:video.source.replace('video','video_audio')} : video;
    }
    if (!replacement) return original.get(name) ?? {name,problem:`@${name} is not connected.`};
    if (replacement.source) {
      if (referenceType(name) !== referenceType(replacement.source)||referenceMediaType(state,name)!==referenceMediaType(state,replacement.source)) return {name,problem:'Replacement must have the same reference type.'};
      const source = resolve(replacement.source,[...path,name]);
      return {...source,name,originalTitle:original.get(name)?.title,replaced:true,replacementSource:replacement.source};
    }
    if(referenceMediaType(state,name)==='refmod_video')return {name,problem:CACHED_REF_COPY.videoRefReplaceProblem};
    if (!replacement.file?.filename) return {name,problem:`@${name} has an invalid replacement file.`};
    const file = replacement.file;
    return {name,title:file.filename,file:file.filename,mediaFile:file,
      preview:referenceType(name) === 'image' ? viewUrl?.(file) : null,replaced:true};
  };
  const result = {images:[],videos:[],audios:[],video_audios:[]};
  for (const name of names) {
    const group = referenceGroup[referenceType(name)];
    if (group) result[group].push(resolve(name));
  }
  for (const group of Object.values(result)) group.sort((a,b)=>Number(a.name.replace(/\D/g,''))-Number(b.name.replace(/\D/g,'')));
  return result;
}

export function applyImageDescription(state, slot, description) {
  if (referenceType(slot) !== 'image') return;
  if (description) {
    state.reference_descriptions ??= {};
    state.reference_descriptions[slot] = structuredClone(description);
  }
  const text = description?.text ?? '';
  const positions = new Map(state.boxes.map((box,index)=>[box.id,index]));
  const ti = tracks.enabled(state) ? tracks.buildIndex(state) : null;
  const effectivePicturesAt = (entity, boxIndex) => {
    let pictures = entity.pictures ?? [];
    if (boxIndex == null || boxIndex < 0) return pictures;
    if (!ti?.enabled) {
      let bestAt = -1;
      for (const look of entity.looks ?? []) {
        const at = positions.get(look.from);
        if (look.pictures?.length && at !== undefined && bestAt < at && at <= boxIndex) {
          bestAt = at;
          pictures = look.pictures;
        }
      }
      return pictures;
    }
    const target = ti.placements[boxIndex];
    if (!target) return pictures;
    let bestStart = -Infinity;
    for (const look of entity.looks ?? []) {
      const at = positions.get(look.from);
      if (!look.pictures?.length || at === undefined) continue;
      const p = ti.placements[at];
      if (!p || p.track !== target.track) continue;
      if (p.start <= target.start && p.start > bestStart) {
        bestStart = p.start;
        pictures = look.pictures;
      }
    }
    return pictures;
  };
  for (const entity of state.bible?.entities ?? []) {
    const basePictures = entity.pictures ?? [];
    const wording = refs => text || refs.map(name => `"@${name}"`).join(' and ');
    if (basePictures.includes(slot) && entity.description !== slot) {
      entity.description = wording(basePictures);
    }
    if (!ti?.enabled) {
      let pictures = basePictures;
      for (const look of [...entity.looks ?? []].sort((a,b)=>(positions.get(a.from)??-1)-(positions.get(b.from)??-1))) {
        if (look.pictures?.length) pictures = look.pictures;
        if (pictures.includes(slot)) look.description = wording(pictures);
      }
    } else {
      for (const look of entity.looks ?? []) {
        const at = positions.get(look.from);
        const pictures = at !== undefined
          ? effectivePicturesAt(entity, at)
          : (look.pictures?.length ? look.pictures : basePictures);
        if (pictures.includes(slot)) look.description = wording(pictures);
      }
    }
  }
  const updateSpecDesc = (video) => {
    if (!record(video.prompt_spec)) {
      video.prompt = imageDescriptionPrompt(video.prompt, slot, text);
      return;
    }
    const cleanText = String(text ?? '').trim().replace(/[.\s]+$/, '');
    let touched = false;
    for (const def of video.prompt_spec.subject_definitions ?? []) {
      const srcSlots = (def.sources ?? []).map((s) => s.slot).filter(Boolean);
      if (srcSlots.includes(slot)) {
        if (srcSlots.length === 1 && cleanText) {
          def.description = cleanText;
          touched = true;
        }
      }
    }
    if (touched) video.prompt = compilePromptSpec(video.prompt_spec);
  };
  state.prompt = imageDescriptionPrompt(state.prompt, slot, text);
  for (const box of [...state.boxes, ...state.bridges ?? []]) {
    updateSpecDesc(box);
    for (const layer of box.layers ?? []) updateSpecDesc(layer);
    const boxIndex = positions.get(box.id);
    const entities = (state.bible?.entities ?? []).filter(entity =>
      effectivePicturesAt(entity, boxIndex).includes(slot)
    ).map(entity=>entity.id);
    imageDescriptionSource(box.source, slot, text, entities);
  }
}

function invalidateReferenceDescriptions(state, slot) {
  const affected = new Set([slot]);
  let changed;
  do {
    changed = false;
    for (const name of [...affected]) {
      if(referenceType(name)==='video'&&!affected.has(name.replace('video','video_audio'))) {
        affected.add(name.replace('video','video_audio'));changed=true;
      }
    }
    for (const [target,value] of Object.entries(state.reference_replacements ?? {})) {
      if (affected.has(value.source) && !affected.has(target)) { affected.add(target); changed = true; }
    }
  } while (changed);
  for (const name of affected) {
    if (referenceType(name) === 'image') applyImageDescription(state, name, null);
    if (state.reference_descriptions) delete state.reference_descriptions[name];
    if (referenceType(name) === 'video' && state.reference_descriptions) delete state.reference_descriptions[name.replace('video','video_audio')];
  }
}

function boxBoundRefmodProblem(state, replacements) {
  const bound = (state.audio_clips ?? []).filter(clip => clip.box_windows);
  if (!bound.length) return;
  const active = new Set(effectiveRefmods({...state, reference_replacements: replacements}).map(ref => ref.slot));
  if (bound.some(clip => active.has(clip.slot))) {
    throw new Error(CACHED_REF_COPY.lockedAudioAliasProblem);
  }
}

function rebindLockedAudioWindows(state) {
  for (const clip of state.audio_clips ?? []) {
    if (clip.box_windows) clip.box_windows.source = sourceOrigin(state, clip);
  }
}

export function setReferenceReplacement(state, slot, replacement, pools) {
  if (!referenceType(slot)) throw new Error('Choose a valid reference.');
  if (!!replacement.source === !!replacement.file) throw new Error('Choose a reference or a file.');
  if (replacement.source && referenceType(slot) !== referenceType(replacement.source)) throw new Error('Replacement must have the same reference type.');
  const replacements = {...state.reference_replacements,[slot]:structuredClone(replacement)};
  if(referenceType(slot)==='video'&&replacements[slot.replace('video','video_audio')]?.source)
    delete replacements[slot.replace('video','video_audio')];
  const problem=soundtrackPairingProblems(replacements)[0]?.[1];
  if(problem)throw new Error(problem);
  const next = referencePools({...state,reference_replacements:replacements},pools);
  const resolved = next[referenceGroup[referenceType(slot)]].find(ref=>ref.name===slot);
  if (resolved.problem) throw new Error(resolved.problem);
  boxBoundRefmodProblem(state, replacements);
  state.reference_replacements = replacements;
  rebindLockedAudioWindows(state);
  invalidateReferenceDescriptions(state,slot);
}

export function restoreReferenceReplacement(state, slot) {
  const replacements={...state.reference_replacements};
  delete replacements[slot];
  if(referenceType(slot)==='video'&&replacements[slot.replace('video','video_audio')]?.source)
    delete replacements[slot.replace('video','video_audio')];
  const problem=soundtrackPairingProblems(replacements)[0]?.[1];
  if(problem)throw new Error(problem);
  boxBoundRefmodProblem(state, replacements);
  invalidateReferenceDescriptions(state,slot);
  if (state.reference_replacements) state.reference_replacements=replacements;
  if (!Object.keys(state.reference_replacements ?? {}).length) delete state.reference_replacements;
  rebindLockedAudioWindows(state);
}

export function switchReference(state, from, to, pools) {
  if(audioSourceLocked(state,from)||audioSourceLocked(state,to))throw Error('Unlock audio from clips before switching its source.');
  if(from===to || !referenceType(from) || referenceType(from)!==referenceType(to))
    throw new Error('Replacement must have the same reference type.');
  const available=referencePools(state,pools);
  const selected=available[referenceGroup[referenceType(to)]].find(ref=>ref.name===to);
  if(!selected || selected.problem)throw new Error(selected?.problem ?? `@${to} is not connected.`);
  const swaps={[from]:to};
  if(referenceType(from)==='video') {
    const oldAudio=from.replace('video','video_audio'),newAudio=to.replace('video','video_audio');
    const used=[state.prompt,...state.boxes.map(box=>box.prompt)].some(prompt=>mentions(prompt).some(ref=>ref.name===oldAudio));
    if(used&&!available.video_audios.some(ref=>ref.name===newAudio&&!ref.problem))
      throw new Error(`@${to} needs a soundtrack to replace the used @${oldAudio}.`);
    swaps[oldAudio]=newAudio;
  }
  if (referenceType(from) === 'image') applyImageDescription(state, from, null);
  const text=value=>value.replace(MENTION,(tag,kind,number)=> {
    const replacement=swaps[`${kind.toLowerCase()}${Number(number)}`];
    return replacement ? `@${replacement}` : tag;
  });
  // Only authored content is rewritten. Library definitions and generated media retain their original slots.
  const rewrite=(value,key='')=> {
    if(key==='voice_clip'&&swaps[value])return (state.voice_clips??[]).some(clip=>clip.slot===swaps[value]) ? swaps[value] : undefined;
    if(typeof value==='string')return ['first','last','pictures','references','sources','source','audio_slot','slot'].includes(key)
      ? swaps[value] ?? text(value) : text(value);
    if(Array.isArray(value)) {
      const values=value.map(item=>rewrite(item,key));
      return values.every(item=>typeof item==='string'&&referenceType(item)) ? [...new Set(values)] : values;
    }
    if(record(value))return Object.fromEntries(Object.entries(value).map(([key,item])=>
      [key,['id','from','box','cast','schedule','frame','file','image','filename','subfolder','type'].includes(key)?item:rewrite(item,key)]).filter(([,item])=>item!==undefined));
    return value;
  };
  state.prompt=text(state.prompt);
  state.boxes=state.boxes.map(box=> {
    const next=rewrite(box);
    for(const key of ['plate_changes','plate_edits'])if(box[key])next[key]=box[key].filter(item=>!swaps[item.slot]);
    if(record(next.prompt_spec))next.prompt=compilePromptSpec(next.prompt_spec);
    for(const layer of next.layers ?? [])if(record(layer.prompt_spec))layer.prompt=compilePromptSpec(layer.prompt_spec);
    return next;
  });
  if(state.bible)state.bible=rewrite(state.bible);
  if(state.bridges)state.bridges=rewrite(state.bridges);
  if(state.timed_text?.audio_slot)state.timed_text.audio_slot=swaps[state.timed_text.audio_slot]??state.timed_text.audio_slot;
  const disabled=new Set(state.disabled_refs ?? []);
  for(const [old,name] of Object.entries(swaps)){disabled.add(old);disabled.delete(name);}
  if(referenceType(to)==='video_audio')disabled.delete(to.replace('video_audio','video'));
  state.disabled_refs=[...disabled];
  for(const ref of state.refmods ?? [])if(Object.values(swaps).includes(ref.slot)&&(ref.strength??1)<=0)ref.strength=1;
}

export function withoutDisabledRefs(text, state) {
  if (!text || !text.includes('@') || !state?.disabled_refs?.length) return text;
  return text.replace(/(?<![\w@])@(image|audio|video_audio|video)(\d+)(?!\w)/gi, (tag, kind, number) =>
    referenceEnabled(state, `${kind.toLowerCase()}${Number(number)}`) ? tag
      : ['audio', 'video_audio'].includes(kind.toLowerCase()) ? 'the described sound' : 'the described subject');
}

export function slotNumber(name) {
  let value = 0;
  for (let i = 0; i < name.length; i++) {
    const code = name.charCodeAt(i);
    if (code >= 48 && code <= 57) value = value * 10 + (code - 48);
  }
  return value;
}

const EMPTY_MAP = new Map();
const KIND_LABELS = {image: 'Picture', video: 'Video', audio: 'Audio'};
const compareSlot = (a, b) => slotNumber(a) - slotNumber(b);

export function referenceTags(images, audios = [], refmods = [], plates = {}, videos = [], videoAudios = []) {
  const assigned = refmods.length ? new Map() : EMPTY_MAP;
  if (refmods.length) {
    for (let i = 0; i < refmods.length; i++) {
      const ref = refmods[i];
      if ((ref.strength ?? 1) > 0 && !plates[ref.slot]) assigned.set(ref.slot, ref);
    }
  }
  const sortedImages = images.length > 1 ? [...images].sort(compareSlot) : images;
  const sortedAudios = audios.length > 1 ? [...audios].sort(compareSlot) : audios;
  const rawImages = [];
  const assignedImages = [];
  for (let i = 0; i < sortedImages.length; i++) {
    const name = sortedImages[i];
    if (assigned.has(name)) assignedImages.push(name);
    else rawImages.push(name);
  }
  const rawAudios = [];
  const assignedAudios = [];
  for (let i = 0; i < sortedAudios.length; i++) {
    const name = sortedAudios[i];
    if (assigned.has(name)) assignedAudios.push(name);
    else rawAudios.push(name);
  }
  const rawVideos = videos.length > 1 ? [...videos].sort(compareSlot) : videos;
  const soundtracks = videoAudios.length > 1 ? [...videoAudios].sort(compareSlot) : videoAudios;
  const tags = [];
  for (let i = 0; i < rawImages.length; i++) tags.push({name: rawImages[i], tag: `<Picture ${i + 1}>`});
  for (let i = 0; i < rawVideos.length; i++) tags.push({name: rawVideos[i], tag: `<Video ${i + 1}>`});
  let audioCount = 0;
  for (let i = 0; i < soundtracks.length; i++) tags.push({name: soundtracks[i], tag: `<Audio ${++audioCount}>`});
  for (let i = 0; i < rawAudios.length; i++) tags.push({name: rawAudios[i], tag: `<Audio ${++audioCount}>`});
  const counters = {image: rawImages.length, audio: audioCount, video: rawVideos.length};
  for (let i = 0; i < assignedImages.length; i++) {
    const name = assignedImages[i];
    const kind = assigned.get(name).kind;
    tags.push({name, tag: `<${KIND_LABELS[kind]} ${++counters[kind]}>`});
  }
  for (let i = 0; i < assignedAudios.length; i++) {
    const name = assignedAudios[i];
    const kind = assigned.get(name).kind;
    tags.push({name, tag: `<${KIND_LABELS[kind]} ${++counters[kind]}>`});
  }
  return tags;
}

const SCREEN_FX_PATTERNS = [
  ['vignette', /\bvignett(?:e|ed|ing)\b/gi],
  ['grain', /\b(?:film\s+)?grain(?:y|iness)?\b/gi],
  ['crackle', /\bcrackl(?:e|ed|ing)\b/gi],
  ['35mm', /\b35\s*mm\b/gi],
  ['16mm', /\b16\s*mm\b/gi],
  ['anamorphic', /\banamorphic\b/gi],
  ['vintage', /\bvintage\b/gi],
  ['analog', /\banalog(?:ue)?\b/gi],
  ['scratches', /\b(?:film\s+)?scratch(?:es|ed|ing)?\b/gi],
  ['light leak', /\blight\s+leaks?\b/gi],
  ['lens flare', /\blens\s+flares?\b/gi],
  ['letterbox', /\bletterbox(?:ed|ing)?\b/gi],
  ['VHS', /\bvhs\b/gi],
  ['CRT', /\bcrt\b/gi],
  ['flicker', /\bflicker(?:s|ed|ing)?\b/gi],
  ['overlay', /\boverlays?\b/gi],
];
const FX_NEGATION = /\b(?:without|avoid(?:ing)?|free\s+of|never(?:\s+(?:add|use|introduce|reproduce|import|carry\s+over)\w*)?|do\s+not\s+(?:add|use|introduce|reproduce|import|carry\s+over)|no)\b/gi;
const FX_CLAUSE_BREAK = /[.!?;]|\n\s*\n|\n(?=[ \t]*(?:\[Shot\s+\d+\]|[A-Za-z][A-Za-z0-9_]*:))/gi;
const FX_NONVISUAL_NO = /^(?:unsolicited\s+|added\s+)?(?:music|dialogue|speech|sound|cuts?|pause|reset)\b/i;
const FX_FINITE_VERB = /\b(?:is|are|was|were|has|have|had|shows?|adds?|uses?|features?|applies|keeps?|stays?|becomes?)\b/i;
const FX_CONTRAST = /\b(?:but|except|however|while|whereas|instead)\b/i;
const DIEGETIC_CRACKLE = /\b(?:fire|hearth|campfire|bonfire|fireplace|embers?|flames?|sparks?|electric(?:al)?|machinery|welding)\b/i;
const DIALOGUE_TAG = /<d>[\s\S]*?(?:<\/d>|(?![\s\S]))/g;
const VISUAL_CUTOFF = /^[ \t]*(?:overall_soundscape|non_diegetic_music)\s*:/im;
const SCENE_SECTION = /^[ \t]*(?:detailed_description|integrated_multimodal_description)\s*:\s*([\s\S]*?)(?=^[ \t]*(?:overall_soundscape|non_diegetic_music|subject_definitions|summary|retention_analysis)\s*:|(?![\s\S]))/im;
const SHOT_MARKER = /^[ \t]*\[Shot [1-9]\d*\](?=\s|$)/gm;
const FRAMING_OPEN_TIERS = [
  [0, /\b(?:extreme\s+wide|(?<!medium\s)wide\s+(?:shot|view|frame|framing|angle|establishing|environment\s+plate)|establishing\s+shot|long\s+shot|full\s+wide)\b/gi],
  [1, /\b(?:medium\s+(?:shot|wide|close-?up)|full\s+shot|two-?shot|waist-?up|chest-?up)\b/gi],
  [2, /(?<!medium\s)\b(?:extreme\s+close-?up|tight\s+close-?up|close-?up|macro\s+shot|tight\s+(?:[\w-]+\s+){0,2}fram(?:e|ing)|tight\s+on)\b/gi],
];
const FRAMING_EXIT_WIDE = /\b(?:pulls?\s+out|pulling\s+out|zooms?\s+out)\b/gi;
const FRAMING_DESTINATION = /\b(?:into|toward|to|ending\s+(?:in|on)|reaching)\s+(?:(?:a|an|the)\s+)?(?:[\w-]+\s+){0,2}$/i;
const OPENING_CUE = /^[ \t]*(?:Initial\s+state|Shot\s+size|Composition):[ \t]*([^\n]+)/gim;
const SPEED_SLOW = /\b(?:slow(?:ly)?|gentle|gently|unhurried|creeping|drifting|gradual(?:ly)?|languid|lingering|at\s+slow\s+speed|camera\s+speed:\s*slow|static\s+shot|camera\s+holds\s+steady)\b/i;
const SPEED_FAST = /\b(?:fast|rapid(?:ly)?|quick(?:ly)?|swift(?:ly)?|brisk(?:ly)?|frantic(?:ally)?|sudden\s+burst|sprint(?:s|ing)?|whip-?pan|darts?|rushes?|at\s+fast\s+speed|camera\s+speed:\s*fast|large\s+amplitude|sweeping\s+(?:arc|pan|move|camera)|arcs?\s+back\s+around|dynamic\s+orbit)\b/i;
const LIGHT_DARK = /\b(?:low-?key(?:\s+light\w*)?|underexposed|moonlit|candlelit|near-?darkness|dim(?:ly|mer)?\s+(?:lit|light\w*|room|interior|hall\w*|corridor|street|alley|scene|exposure|glow|ambien\w*)|dark(?:er|ened)?\s+(?:lit|light\w*|room|interior|scene|exposure|shadow\w*|ambien\w*|alley|night\w*|sky)|shadowy\s+(?:light\w*|room|interior|scene|hall\w*|alley|corner)|lighting:\s*(?:dim|dark|low-?key|shadowy)|in\s+(?:dim|low|dark)\s+light\w*)\b/i;
const LIGHT_BRIGHT = /\b(?:high-?key(?:\s+light\w*)?|sun-?drenched|overexposed|harsh\s+midday|vivid\s+daylight|flooded\s+with\s+light|blazing\s+(?:sun\w*|daylight|light\w*)|bright(?:er|ly)?\s+(?:lit|light\w*|sun\w*|daylight|midday|exposure|key\s+light|room|interior|scene|overhead|window\s+light)|brilliant\s+(?:sun\w*|daylight|light\w*)|lighting:\s*(?:bright|high-?key|sunny|daylight)|in\s+bright\s+(?:light\w*|sun\w*|daylight))\b/i;
const LIGHT_WARM = /\b(?:warm\s+(?:light\w*|glow|tungsten|amber|golden|sunlight|key)|golden\s+hour|amber\s+light\w*|tungsten\s+light\w*)\b/i;
const LIGHT_COOL = /\b(?:cool\s+(?:light\w*|blue|cyan|daylight|moonlight|overcast|fluorescent|key)|cold\s+(?:blue|fluorescent|light\w*)|icy\s+blue\s+light\w*|sterile\s+fluorescent)\b/i;

function fxNegated(text, start) {
  const breaks = [...text.slice(0, start).matchAll(FX_CLAUSE_BREAK)];
  const boundary = breaks.length ? breaks.at(-1).index + breaks.at(-1)[0].length : 0;
  const prefix = text.slice(boundary, start).replace(/\s+/g, ' ');
  const matches = [...prefix.matchAll(FX_NEGATION)];
  if (!matches.length) return false;
  const neg = matches.at(-1);
  const between = prefix.slice(neg.index + neg[0].length).trim();
  if (FX_CONTRAST.test(between)) return false;
  if (!between.includes(',')) return (between.match(/[\w-]+/g) ?? []).length <= 6;
  if (FX_FINITE_VERB.test(between)) return false;
  const items = between.split(/,|\band\b|\bor\b/i).map((part) => part.trim()).filter(Boolean);
  if (!items.length) return false;
  if (neg[0].trim().toLowerCase() === 'no' && FX_NONVISUAL_NO.test(items[0])) return false;
  return items.every((item) => (item.match(/[\w-]+/g) ?? []).length <= 6);
}

const PROMPT_LINT_CACHE_MAX = 512;
const fxHitsCache = new Map();
const continuationFeaturesCache = new Map();
const ANY_SCREEN_FX = new RegExp(SCREEN_FX_PATTERNS.map(([, pattern]) => pattern.source).join('|'), 'i');

function setBoundedCache(cache, key, value) {
  if (!cache.has(key) && cache.size >= PROMPT_LINT_CACHE_MAX) {
    cache.delete(cache.keys().next().value);
  }
  cache.set(key, value);
  return value;
}

function fxHits(text) {
  if (typeof text !== 'string' || !text) return EMPTY_MAP;
  const cached = fxHitsCache.get(text);
  if (cached !== undefined) return cached;
  let found;
  if (!ANY_SCREEN_FX.test(text)) {
    found = EMPTY_MAP;
  } else {
    found = new Map();
    for (const [token, pattern] of SCREEN_FX_PATTERNS) {
      for (const match of text.matchAll(pattern)) {
        if (fxNegated(text, match.index)) continue;
        if (token === 'crackle') {
          const window = text.slice(Math.max(0, match.index - 28), Math.min(text.length, match.index + match[0].length + 28));
          if (DIEGETIC_CRACKLE.test(window)) continue;
        }
        if (!found.has(token)) found.set(token, match[0]);
        break;
      }
    }
    if (!found.size) found = EMPTY_MAP;
  }
  return setBoundedCache(fxHitsCache, text, found);
}

function lintScreenFxWithAllowed(texts, allowed) {
  if (typeof texts === 'string') {
    if (!texts.trim()) return [];
    const hits = fxHits(texts);
    if (!hits.size) return [];
    const warnings = [];
    for (const [token, matched] of hits) {
      if (allowed.has(token)) continue;
      warnings.push({
        code: 'unsolicited_screen_fx',
        token,
        match: matched,
        message: CONTINUITY_PROMPT_COPY.unsolicitedScreenFxMessage(matched, token),
      });
    }
    return warnings;
  }
  const warnings = [], seen = new Set();
  for (const text of texts ?? []) {
    if (typeof text !== 'string' || !text.trim()) continue;
    const hits = fxHits(text);
    if (!hits.size) continue;
    for (const [token, matched] of hits) {
      if (allowed.has(token) || seen.has(token)) continue;
      seen.add(token);
      warnings.push({
        code: 'unsolicited_screen_fx',
        token,
        match: matched,
        message: CONTINUITY_PROMPT_COPY.unsolicitedScreenFxMessage(matched, token),
      });
    }
  }
  return warnings;
}

export function lintScreenFx(texts, allowedContext = '') {
  const allowed = fxHits(allowedContext || '');
  return lintScreenFxWithAllowed(texts, allowed);
}

function visualParts(prompt) {
  const text = (prompt || '').replace(DIALOGUE_TAG, ' ');
  const scene = SCENE_SECTION.exec(text);
  let visual;
  if (scene) visual = scene[1];
  else {
    const cutoff = VISUAL_CUTOFF.exec(text);
    visual = cutoff ? text.slice(0, cutoff.index) : text;
  }
  const markers = [...visual.matchAll(SHOT_MARKER)];
  if (!markers.length) return [visual, visual, visual];
  const preamble = visual.slice(0, markers[0].index).trim();
  const shots = markers.map((marker, i) => visual.slice(marker.index, i + 1 < markers.length ? markers[i + 1].index : visual.length).trim());
  return [`${preamble}\n${shots[0]}`.trim(), shots.at(-1), visual];
}

function framingTier(text, {first = true, checkCue = true} = {}) {
  if (first && checkCue) {
    for (const cue of text.matchAll(OPENING_CUE)) {
      const found = framingTier(cue[1], {first: true, checkCue: false});
      if (found.tier != null) return found;
    }
  }
  const tiers = first ? FRAMING_OPEN_TIERS : [...FRAMING_OPEN_TIERS, [0, FRAMING_EXIT_WIDE]];
  const hits = [];
  for (const [tier, pattern] of tiers) {
    for (const match of text.matchAll(pattern)) {
      if (first) {
        const prefix = text.slice(Math.max(0, match.index - 40), match.index);
        if (FRAMING_DESTINATION.test(prefix)) continue;
      }
      hits.push([match.index, tier, match[0]]);
    }
  }
  if (!hits.length) return {tier: null, word: ''};
  hits.sort((a, b) => a[0] - b[0]);
  const chosen = first ? hits[0] : hits.at(-1);
  return {tier: chosen[1], word: chosen[2]};
}

const speedPolarity = (text) => {
  const slow = SPEED_SLOW.test(text), fast = SPEED_FAST.test(text);
  return slow && !fast ? 'slow' : fast && !slow ? 'fast' : '';
};

const polarity = (text, leftRe, rightRe, leftName, rightName) => {
  const left = leftRe.test(text), right = rightRe.test(text);
  return left && !right ? leftName : right && !left ? rightName : '';
};

function getContinuationFeatures(prompt) {
  let entry = continuationFeaturesCache.get(prompt);
  if (!entry) {
    const [first, last, visual] = visualParts(prompt);
    entry = setBoundedCache(continuationFeaturesCache, prompt, {
      first,
      last,
      visual,
      entryFrame: undefined,
      exitFrame: undefined,
      entrySpeed: undefined,
      exitSpeed: undefined,
      brightness: undefined,
      temperature: undefined,
    });
  }
  return entry;
}

export function lintContinuationPair(prevPrompt, nextPrompt, {sameScene = true, continuous = true} = {}) {
  if (!prevPrompt || !nextPrompt || (!continuous && !sameScene)) return [];
  const prev = getContinuationFeatures(prevPrompt);
  const next = getContinuationFeatures(nextPrompt);
  const warnings = [];
  if (continuous) {
    const prevFrame = prev.exitFrame ??= framingTier(prev.last, {first: false});
    const nextFrame = next.entryFrame ??= framingTier(next.first, {first: true});
    if (prevFrame.tier != null && nextFrame.tier != null && Math.abs(prevFrame.tier - nextFrame.tier) >= 2) {
      warnings.push({
        code: 'continuation_framing_jump',
        previous: prevFrame.word,
        next: nextFrame.word,
        message: `Continuation framing jump without a cut ('${prevFrame.word}' -> '${nextFrame.word}'); match the previous exit framing or mark this clip as a cut.`,
      });
    }
    const prevSpeed = prev.exitSpeed ??= speedPolarity(prev.last);
    const nextSpeed = next.entrySpeed ??= speedPolarity(next.first);
    if (prevSpeed && nextSpeed && prevSpeed !== nextSpeed) {
      warnings.push({
        code: 'continuation_speed_flip',
        previous: prevSpeed,
        next: nextSpeed,
        message: `Continuation motion speed flip (${prevSpeed} -> ${nextSpeed}) without a cut; carry steady motion cadence across the join.`,
      });
    }
  }
  if (sameScene) {
    const prevBright = prev.brightness ??= polarity(prev.visual, LIGHT_DARK, LIGHT_BRIGHT, 'dark', 'bright');
    const nextBright = next.brightness ??= polarity(next.visual, LIGHT_DARK, LIGHT_BRIGHT, 'dark', 'bright');
    if (prevBright && nextBright && prevBright !== nextBright) {
      warnings.push({
        code: 'lighting_drift',
        axis: 'brightness',
        previous: prevBright,
        next: nextBright,
        message: `Same-scene lighting exposure flips from ${prevBright} to ${nextBright}; lock exposure and light sources across adjacent clips of the same scene.`,
      });
    }
    const prevTemp = prev.temperature ??= polarity(prev.visual, LIGHT_WARM, LIGHT_COOL, 'warm', 'cool');
    const nextTemp = next.temperature ??= polarity(next.visual, LIGHT_WARM, LIGHT_COOL, 'warm', 'cool');
    if (prevTemp && nextTemp && prevTemp !== nextTemp) {
      warnings.push({
        code: 'lighting_drift',
        axis: 'temperature',
        previous: prevTemp,
        next: nextTemp,
        message: `Same-scene lighting color temperature flips from ${prevTemp} to ${nextTemp}; keep color temperature consistent within the same scene.`,
      });
    }
  }
  return warnings;
}

export function describeBox(state, index, connected, context, renderIndex = null) {
  const box = state.boxes[index];
  const ti = renderIndex?.trackIndex ?? null;
  const fresh = isFresh(state, index, ti);
  const nextContinuous = continuingFollower(state, index, ti);
  const loopClosing = isLoopClosing(state, index, ti);
  const loopRequested = box.loop_to_start === true && isLastClip(state, index, ti);
  const first = fresh && referenceEnabled(state, box.first) ? box.first : '';
  const last = nextContinuous === null && !loopClosing && referenceEnabled(state, box.last) ? box.last : '';
  const keyframes = [first, last].filter(Boolean);
  const hasBoxWindows = renderIndex ? renderIndex.hasBoxWindows
    : (state.audio_clips ?? []).some((clip) => Object.hasOwn(clip, 'box_windows'));
  const audioContext = Number(context) || 0;
  let activeZero, activeForAudios;
  if (!fresh && audioContext !== 0 && hasBoxWindows) {
    ({ activeZero, activeContext: activeForAudios } = activeAudioClipsPair(state, index, audioContext, renderIndex));
  } else {
    activeZero = activeAudioClips(state, index, 0, renderIndex);
    activeForAudios = activeZero;
  }
  const text = assemblePrompt(state, index, renderIndex, activeZero);
  const found = mentions(text);
  const images = [];
  const audios = [];
  const videoAudios = [];
  const videos = [];
  for (let i = 0; i < found.length; i++) {
    const item = found[i];
    if (item.kind === 'image') images.push(item.name);
    else if (item.kind === 'audio') audios.push(item.name);
    else if (item.kind === 'video_audio') videoAudios.push(item.name);
    else if (item.kind === 'video') videos.push(item.name);
  }
  if (activeForAudios.length) {
    if (audios.length + activeForAudios.length > 8) {
      const seen = new Set(audios);
      for (let i = 0; i < activeForAudios.length; i++) {
        const slot = activeForAudios[i].slot;
        if (!seen.has(slot)) { seen.add(slot); audios.push(slot); }
      }
    } else {
      for (let i = 0; i < activeForAudios.length; i++) {
        const slot = activeForAudios[i].slot;
        if (!audios.includes(slot)) audios.push(slot);
      }
    }
  }
  if (videoAudios.length) {
    for (let i = 0; i < videoAudios.length; i++) {
      const vName = videoAudios[i].replace('video_audio', 'video');
      if (!videos.includes(vName)) videos.push(vName);
    }
  }
  const refmodsList = renderIndex ? getEffectiveRefmods(state, renderIndex).refmods : effectiveRefmods(state);
  const mods = renderIndex ? renderIndex.refmodsMap : (refmodsList.length ? new Map(refmodsList.map(ref => [ref.slot, ref])) : EMPTY_MAP);
  const problems = [];
  for (const memory of memorySources(state, index, renderIndex, found)) {
    const source = ti ? (ti.indexById.get(memory.box) ?? -1) : state.boxes.findIndex(item => item.id === memory.box);
    if (source < 0 || (tracks.enabled(state) ? tracks.startFrame(state,memory.box,ti)+memory.frame>=tracks.startFrame(state,box.id,ti) : source>=index)) problems.push('Visual memory needs an earlier source clip; choose it again.');
    else if (!Number.isInteger(memory.frame) || memory.frame < 0 || memory.frame >= state.boxes[source].frames)
      problems.push(`Visual memory is past the end of clip ${source + 1}, which plays ${state.boxes[source].frames} `
        + 'frames; choose an earlier moment.');
  }
  const imported = isImported(state, index);
  if (!text && !imported) problems.push('The prompt is empty.');
  const conflictMessage = (name) => {
    const detail = typeof connected.conflicts?.get === 'function' ? connected.conflicts.get(name) : '';
    if (detail) return detail;
    if (referenceType(name) === 'audio') {
      return mods.has(name)
        ? CACHED_REF_COPY.audioInputConflict(name)
        : `@${name} has both a connected audio input and an uploaded audio clip.`;
    }
    return slotNumber(name) > 16
      ? CACHED_REF_COPY.studioPictureConflict(name)
      : CACHED_REF_COPY.imageInputConflict(name);
  };
  for (const item of found) {
    if (connected.problems?.has(item.name)) problems.push(connected.problems.get(item.name));
    const pool = connected[{image: 'images', audio: 'audios', video: 'videos', video_audio: 'video_audios'}[item.kind]];
    if (!pool?.has(item.name) && !mods.has(item.name)) problems.push(`@${item.name} is not connected.`);
    if (connected.conflicts?.has(item.name)) {
      const msg = conflictMessage(item.name);
      if (!problems.includes(msg)) problems.push(msg);
    }
  }
  for (const name of audios) {
    if (connected.conflicts?.has(name)) {
      const msg = conflictMessage(name);
      if (!problems.includes(msg)) problems.push(msg);
    }
  }
  for (const name of videos) {
    if (!connected.videos?.has(name) && !problems.includes(`@${name} is not connected.`)) problems.push(`@${name} is not connected.`);
  }
  for (const [what, name] of [['First frame', first], ['Last frame', last]]) {
    if (name && !connected.images.has(name)) problems.push(`${what} ${name} is not connected.`);
    if (mods.has(name)) problems.push(CACHED_REF_COPY.endpointNeedsImage(what));
  }
  let mode;
  let tags = [];
  let guides = [];
  const acceptedFrames = box.flf_refmods ? acceptedGuideFrames(state, index, context, ti) : [];
  const acceptedFirst = fresh && acceptedFrames.includes(0);
  const acceptedLast = loopClosing
    ? true
    : nextContinuous !== null
      ? (box.flf_refmods && acceptedGuideFrames(state, nextContinuous, context, ti).includes(0))
      : acceptedFrames.includes(box.frames - (fresh ? 1 : 0));
  const blockers = [];
  if (loopRequested) {
    const disallowed = loopDisallowedReason(state, index);
    if (disallowed) problems.push(disallowed);
    else if (firstClipIndex(state, ti) === index) {
      const played = playedFrames(box.frames, box.exact || box.imported === true, fresh);
      if (played < 2) problems.push('Loop to start on a single clip requires at least 2 frames.');
      const hasFirstGuide = acceptedGuideFrames(state, index, context, ti).includes(0);
      if (!first && !hasFirstGuide) {
        const message = 'Loop to start on a single clip requires a First frame (choose a First frame in Settings or accept a First guide in Shots).';
        const action = { id: 'choose_first_frame', label: 'Choose First frame', params: { index } };
        problems.push(message);
        blockers.push({ code: 'loop_missing_first_frame', message, action, actions: [action] });
      }
    }
  }
  // Raw audio rides along as the same audio reference REF2VA builds; raw video has no FLF2VA form.
  if (box.flf_refmods && (!fresh || first || acceptedFirst) && !videos.length) {
    mode = 'FLF2VA';
    const lastPresent = !!(last || acceptedLast) && (!fresh || box.frames > 1 || (last && images.includes(last)));
    const firstPresent = Number(!!(first || acceptedFirst));
    const endpointCount = firstPresent + Number(lastPresent);
    if (first) tags.push({name:first,tag:'<Picture 1>'});
    if (last && lastPresent && last !== first) tags.push({name:last,tag:`<Picture ${firstPresent + 1}>`});
    const ordinary = images.filter(name => !mods.has(name) && !keyframes.includes(name)).sort((a,b) => slotNumber(a)-slotNumber(b));
    const counters = {image:endpointCount*2,video:0,audio:0};
    for (const name of ordinary) tags.push({name,tag:'<Picture ' + (++counters.image) + '>'});
    const rawAudios = audios.filter(name => !mods.has(name)).sort((a,b) => slotNumber(a)-slotNumber(b));
    for (const name of rawAudios) tags.push({name,tag:'<Audio ' + (++counters.audio) + '>'});
    if (rawAudios.length > MAX_REF_AUDIOS) problems.push(`${rawAudios.length} audios; H3 takes at most ${MAX_REF_AUDIOS}.`);
    const labels = {image:'Picture',video:'Video',audio:'Audio'};
    const selected = [...new Set([...images,...audios])].filter(name => mods.has(name))
      .sort((a,b) => Number(a.startsWith('audio'))-Number(b.startsWith('audio')) || slotNumber(a)-slotNumber(b));
    for(const name of selected) {
      const kind=mods.get(name).kind;
      tags.push({name,tag:'<' + labels[kind] + ' ' + (++counters[kind]) + '>'});
    }
  } else if (!audios.length && !videos.length && images.every((name) => !mods.has(name) && keyframes.includes(name))) {
    mode = keyframes.length || loopClosing ? 'FLF2VA' : 'T2VA';
    keyframes.forEach((name, i) => {
      if (!tags.some((item) => item.name === name)) tags.push({ name, tag: `<Picture ${i + 1}>` });
    });
    if (loopClosing) {
      const firstNum = (firstClipIndex(state, ti) ?? 0) + 1;
      guides = [{ name: `Clip ${firstNum} frame 0`, frame: 'last' }];
    }
  } else {
    mode = 'REF2VA';
    tags = referenceTags(images, audios, refmodsList, effectivePlates(state, index, 0, renderIndex), videos, videoAudios);
    guides = [['first', first], ['last', last]].filter(([, name]) => name).map(([frame, name]) => ({ name, frame }));
    if (loopClosing) {
      const firstNum = (firstClipIndex(state, ti) ?? 0) + 1;
      guides.push({ name: `Clip ${firstNum} frame 0`, frame: 'last' });
    }
    const rawImages = images.filter(name => !mods.has(name)).length;
    const rawAudios = audios.filter(name => !mods.has(name)).length;
    if (rawImages > MAX_REF_IMAGES) problems.push(`${rawImages} images; H3 takes at most ${MAX_REF_IMAGES}.`);
    if (rawAudios > MAX_REF_AUDIOS) problems.push(`${rawAudios} audios; H3 takes at most ${MAX_REF_AUDIOS}.`);
    if (videos.length > 3) problems.push(`${videos.length} videos; H3 takes at most 3.`);
  }
  if (imported) {
    if (box.frames < 1) problems.push('Must be at least 1 frame.');
    else if (box.frames > IMPORTED_MAX_FRAMES) problems.push(`Longer than the ${IMPORTED_MAX_FRAMES} frames allowed.`);
  } else {
    const { max } = limits(fresh, context, maxFrames(state));
    if (box.frames > max) problems.push(`Longer than the ${max} frames allowed.`);
  }
  const conflictBlocker = dropConflictBlocker(state, index, context, ti);
  if (conflictBlocker) {
    problems.push(conflictBlocker.message);
    blockers.push(conflictBlocker);
  }
  const carryBlocker = carryConflictBlocker(state, index, context, ti);
  if (carryBlocker) {
    problems.push(carryBlocker.message);
    blockers.push(carryBlocker);
  }
  if (tracks.enabled(state)) {
    let boxOverlaps;
    if (renderIndex) {
      if (!renderIndex.trackOverlapsByBoxId) {
        const overlaps = (renderIndex.trackOverlaps ??= tracks.findOverlaps(state, (_, i) => visibleFrames(state, i, ti)));
        const byId = new Map();
        for (let i = 0; i < overlaps.length; i++) {
          const o = overlaps[i];
          let leftList = byId.get(o.leftId);
          if (!leftList) { leftList = []; byId.set(o.leftId, leftList); }
          leftList.push(o);
          if (o.rightId !== o.leftId) {
            let rightList = byId.get(o.rightId);
            if (!rightList) { rightList = []; byId.set(o.rightId, rightList); }
            rightList.push(o);
          }
        }
        renderIndex.trackOverlapsByBoxId = byId;
      }
      boxOverlaps = renderIndex.trackOverlapsByBoxId.get(box.id);
    } else {
      boxOverlaps = tracks.findOverlaps(state, (_, i) => visibleFrames(state, i, ti));
    }
    if (boxOverlaps) {
      for (const o of boxOverlaps) {
        if (o.leftId !== box.id && o.rightId !== box.id) continue;
        const otherNum = (o.leftId === box.id ? o.rightIndex : o.leftIndex) + 1;
        const unit = o.overlap === 1 ? 'frame' : 'frames';
        const msg = `Overlaps Clip ${otherNum} on ${o.trackName} by ${o.overlap} ${unit}. Use Fix overlaps to separate them.`;
        if (!problems.includes(msg)) {
          problems.push(msg);
          const action = { id: 'fix_overlaps', label: 'Fix overlaps', params: { trackId: o.trackId, leftIndex: o.leftIndex, rightIndex: o.rightIndex } };
          blockers.push({ code: 'track_overlap', message: msg, action, actions: [action] });
        }
      }
    }
  }
  if (!switchFits(state, index)) problems.push(SWAPS_DONT_FIT);
  const prevAdj = tracks.previousIndex(state, index, true, ti ?? ((_, i) => visibleFrames(state, i)));
  if (prevAdj !== null && state.boxes[prevAdj].layers?.length && !fresh) {
    const prevBox = state.boxes[prevAdj];
    const prevPlayed = playedFrames(prevBox.frames, prevBox.exact, isFresh(state, prevAdj, ti));
    const prevClosing = (prevBox.switch?.cuts ?? []).reduce((cur, c) => (prevPlayed - 1 >= c.at ? c.to : cur), prevBox.id);
    if (prevClosing !== prevBox.id) {
      const msg = `Clip ${index + 1} continues from clip ${prevAdj + 1}. With several videos in clip ${prevAdj + 1}, `
        + `clip ${index + 1} must start with a Cut.`;
      problems.push(msg);
      const action = { id: 'set_cut', label: 'Switch to cut', params: { index, cut: true } };
      blockers.push({ code: 'layer_continue_conflict', message: msg, action, actions: [action] });
    }
  }
  const allowedContext = renderIndex
    ? (renderIndex.allowedContext ??= [state.prompt ?? '', state.bible?.style ?? ''].filter(Boolean).join('\n'))
    : [state.prompt ?? '', state.bible?.style ?? ''].filter(Boolean).join('\n');
  const allowedFxHits = renderIndex
    ? (renderIndex.allowedFxHits ??= fxHits(allowedContext))
    : fxHits(allowedContext);
  const warnings = [...swapWarnings(state, index, renderIndex), ...lintScreenFxWithAllowed(box.prompt ?? '', allowedFxHits).map((item) => item.message)];
  const prevIndex = (ti || !tracks.enabled(state)) ? prevAdj : tracks.previousIndex(state, index, true, null);
  if (prevIndex != null) {
    const prevBox = state.boxes[prevIndex];
    const continuous = !fresh;
    const sameScene = !(box.cut && box.new_scene);
    for (const item of lintContinuationPair(prevBox?.prompt ?? '', box.prompt ?? '', {sameScene, continuous})) {
      if (!warnings.includes(item.message)) warnings.push(item.message);
    }
  }
  return { mode, tags, guides, problems, blockers, warnings, fresh };
}

// Whether a clip runs as FLF2VA once `flf_refmods` is on. Its First/Last frames and accepted endpoint guides become the
// start and end frames, raw images become cached image RefMods and raw audio stays an audio reference; raw video has no
// FLF2VA form.
export function flfConversion(state, index, connected, context, renderIndex = null) {
  const boxes = state.boxes.slice();
  boxes[index] = {...boxes[index], flf_refmods: true};
  const trial = {...state, boxes};
  if (describeBox(trial, index, connected, context, renderIndex).mode === 'FLF2VA') return {ok: true, reason: ''};
  const ti = renderIndex?.trackIndex ?? null;
  const found = mentions(assemblePrompt(state, index, renderIndex));
  const list = names => [...new Set(names)].map(name => `@${name}`).join(', ');
  const reasons = [];
  const videos = found.filter(item => item.kind === 'video' || item.kind === 'video_audio').map(item => item.name);
  if (videos.length) reasons.push(CACHED_REF_COPY.rawVideoBlocked(list(videos)));
  const box = state.boxes[index];
  if (isFresh(state, index, ti) && !(box.first && referenceEnabled(state, box.first)) && !acceptedGuideFrames(state, index, context, ti).includes(0))
    reasons.push('A fresh clip needs a First frame: choose one under First & last frame or accept a First guide.');
  return {ok: false, reason: reasons.join(' ') || CACHED_REF_COPY.stillReferenceGuidedFallback};
}

export function seconds(frames) {
  return (frames / FPS).toFixed(1);
}

export function lengthLabel(state, index, context) {
  const box = state.boxes[index];
  const rendered = renderedFrames(state, index);
  const visible = visibleFrames(state, index);
  const fresh = isFresh(state, index);
  if (box.freeze) {
    const time = `${(visible / FPS).toFixed(2)} s`;
    const suffix = visible < rendered ? ` · freeze (trimmed from ${(rendered / FPS).toFixed(2)} s)` : ' · freeze';
    return `${time} · ${visible} frame${visible === 1 ? '' : 's'}${suffix}`;
  }
  if (isClipRetimed(box)) {
    const time = `${(visible / FPS).toFixed(2)} s`;
    const badge = formatRetimeBadge(box);
    const pitchNote = clipSpeed(box) !== 1 && !clipAudioPitchPreserve(box) ? ' · varispeed' : '';
    return `${time} · ${visible} frame${visible === 1 ? '' : 's'} · ${badge}${pitchNote} (source ${(rendered / FPS).toFixed(2)} s)`;
  }
  if (visible < rendered) {
    const time = `${(visible / FPS).toFixed(2)} s`;
    const following = tracks.followingIndex(state, index);
    const hasContinuingFollower = following != null && !isFresh(state, following);
    const trimDropped = (hasContinuingFollower || box.imported === true) ? 0 : generatedFrames(visible, fresh) - visible;
    const generates = trimDropped ? ` · H3 generates ${visible + trimDropped}` : '';
    const trimmedNote = ` (trimmed from ${(rendered / FPS).toFixed(2)} s)`;
    if (fresh) return `${time} · ${visible} frame${visible === 1 ? '' : 's'}${generates}${trimmedNote}`;
    return `${time} · ${visible} new + ${context} carried = ${visible + context} frames${generates}${trimmedNote}`;
  }
  const { frames } = box;
  const time = `${(frames / FPS).toFixed(2)} s`;
  const dropped = droppedFrames(state, index);
  const generates = dropped ? ` · H3 generates ${frames + dropped}` : '';
  if (fresh) return `${time} · ${frames} frame${frames === 1 ? '' : 's'}${generates}`;
  return `${time} · ${frames} new + ${context} carried = ${frames + context} frames${generates}`;
}

// The mention card: `tags` are the selected box's, and `boxNumber` is null when no box is selected.
export function describeMention(name, refs, tags, boxNumber) {
  const audio = name.startsWith('audio') || name.startsWith('video_audio');
  const pool = name.startsWith('video_audio') ? refs.video_audios : name.startsWith('video') ? refs.videos : audio ? refs.audios : refs.images;
  const ref = pool?.find((item) => item.name === name);
  if (!ref) {
    return { problem: true, title: `@${name} isn't connected, or its node is muted or bypassed.`, detail: null, preview: null };
  }
  const tag = boxNumber ? tags.find((item) => item.name === name)?.tag : null;
  const where = tag ? `${tag} in clip ${boxNumber}` : '';
  return {
    problem: false,
    title: ref.title || `@${name}`,
    detail: (audio ? [ref.file, where] : [where]).filter(Boolean).join(' · ') || null,
    preview: audio ? null : ref.preview ?? null,
  };
}

// The file a Load Image or Load Audio node reads, as the parts ComfyUI's /view takes; null for other nodes.
export function referenceFile(node) {
  const type = node?.type;
  if (!Object.hasOwn(FILE_WIDGETS, type)) return null;
  const value = node.widgets?.find((widget) => widget.name === FILE_WIDGETS[type])?.value;
  const text = typeof value === 'string' ? value.trim() : '';
  const annotation = FILE_ANNOTATION.exec(text);
  const path = (annotation ? text.slice(0, annotation.index) : text).trimEnd();
  if (!path) return null;
  const cut = Math.max(path.lastIndexOf('/'), path.lastIndexOf('\\'));
  return {
    path,
    filename: path.slice(cut + 1),
    subfolder: cut < 0 ? '' : path.slice(0, cut),
    type: annotation?.[1] ?? (type === 'LoadImageOutput' ? 'output' : 'input'),
  };
}

// Follow only wiring nodes; an image processor's input is not its output preview.
export function referenceSource(node, graph, seen = new Set()) {
  if (!node || seen.has(node.id) || node.mode === 2) return null;
  seen.add(node.id);
  if (node.type === 'GetNode') {
    const name = node.widgets?.[0]?.value;
    const setters = (graph?._nodes ?? []).filter(item => item.type === 'SetNode' && item.widgets?.[0]?.value === name);
    return name && setters.length === 1 ? referenceSource(setters[0], graph, seen) : null;
  }
  if (['SetNode', 'Reroute'].includes(node.type) || node.mode === 4) {
    const inputs = (node.inputs ?? []).filter(input => input.link != null && ['IMAGE', 'AUDIO', '*'].includes(input.type));
    if (inputs.length !== 1) return null;
    const link = graph?.links?.get?.(inputs[0].link) ?? graph?.links?.[inputs[0].link];
    return referenceSource(graph?.getNodeById?.(link?.origin_id), graph, seen);
  }
  return node;
}

// --- Non-destructive clip editing (`clip-edits-1`) ---

export function isCpuAudioPatch(patch) {
  if (!record(patch) || patch.kind !== 'audio_patch') return false;
  const mode = patch.audio_mode ?? 'mute';
  return mode === 'mute' || mode === 'duck';
}

export function isAiPatch(patch) {
  if (!record(patch)) return false;
  return patch.kind === 'ai_chunk'
    || patch.kind === 'keyframe_chunk'
    || patch.audio_mode === 'ai_audio_only';
}

export function audioTickRange(contextFrames, inFrame, outFrame, totalAudioTicks = null) {
  const ctx = Math.max(0, Math.round(Number(contextFrames) || 0));
  const start = Math.max(0, Math.round(Number(inFrame) || 0));
  const end = Math.max(start + 1, Math.round(Number(outFrame) || start + 1));
  const inL = ctx + start;
  const outL = ctx + end;
  // Exact 40/24 = 5/3 integer floor/ceil matching h3_continuity/patches.py:compute_audio_tick_window.
  let inTick = Math.max(0, Math.floor((inL * 5) / 3));
  let outTick = Math.max(inTick + 1, Math.floor((outL * 5 + 2) / 3));
  if (Number.isInteger(totalAudioTicks) && totalAudioTicks > 0) {
    inTick = Math.min(inTick, totalAudioTicks - 1);
    outTick = Math.max(inTick + 1, Math.min(outTick, totalAudioTicks));
  }
  return { inTick, outTick };
}

export function formatGainDb(gainDb) {
  const raw = gainDb == null || typeof gainDb === 'boolean' ? -12 : Number(gainDb);
  const clamped = Number.isFinite(raw) ? Math.max(-60, Math.min(12, raw)) : -12;
  const rounded = Math.round(clamped * 100) / 100;
  const clean = Object.is(rounded, -0) ? 0 : rounded;
  return `${clean > 0 ? '+' : ''}${clean} dB`;
}

function usedIds(state, extra = null) {
  const used = new Set([
    ...(state?.boxes ?? []).map((box) => box.id),
    ...layerIds(state ?? { boxes: [] }),
    ...(state?.tracks ?? []).map((t) => t.id),
    ...(state?.overlap_switches ?? []).map((s) => s.id),
    ...(state?.boxes ?? []).flatMap((box) => (box.patches ?? []).map((p) => p.id)),
    ...(state?.markers ?? []).map((m) => m.id),
  ]);
  if (extra) for (const id of extra) used.add(id);
  return used;
}

function newPatchId(state, extra = null) {
  const used = usedIds(state, extra);
  let id = '';
  while (!id || used.has(id)) id = `p_${Math.random().toString(36).slice(2, 8)}`;
  return id;
}

function newMarkerId(state) {
  const used = usedIds(state);
  let id = '';
  while (!id || used.has(id)) id = `m_${Math.random().toString(36).slice(2, 8)}`;
  return id;
}

function lookupPatchCreated(patchCreatedById, patchId) {
  if (!patchCreatedById) return null;
  const val = patchCreatedById instanceof Map ? patchCreatedById.get(patchId) : patchCreatedById[patchId];
  return typeof val === 'string' && val.trim() ? val : null;
}

export function patchChannels(patch) {
  if (!patch) return { video: false, audio: false };
  const kind = patch.kind ?? 'ai_chunk';
  const rawAudioMode = patch.audio_mode === 'preserve_source' ? 'keep_original' : patch.audio_mode;
  const audioMode = rawAudioMode ?? (kind === 'take' ? 'regenerate' : kind === 'audio_patch' ? 'mute' : 'keep_original');
  return {
    video: kind !== 'audio_patch',
    audio: kind === 'audio_patch' || audioMode === 'regenerate',
  };
}

function isSpatiallyMaskedVideoPatch(patch) {
  const kind = patch?.kind ?? 'ai_chunk';
  return (kind === 'ai_chunk' || kind === 'keyframe_chunk') && patch?.spatial_mask != null;
}

function conflictingPatchChannels(a, b) {
  const ca = patchChannels(a);
  const cb = patchChannels(b);
  const conflicts = [];
  const bothMasked = isSpatiallyMaskedVideoPatch(a) && isSpatiallyMaskedVideoPatch(b);
  if (ca.video && cb.video && !bothMasked) conflicts.push('video');
  if (ca.audio && cb.audio) conflicts.push('audio');
  return conflicts;
}

function patchesOverlap(a, b) {
  return a.in_frame < b.out_frame && b.in_frame < a.out_frame && conflictingPatchChannels(a, b).length > 0;
}

function overlappingActivePatches(box, candidate, excludeId = null) {
  return (box?.patches ?? []).filter((p) =>
    !p.bypass && p.id !== excludeId && patchesOverlap(candidate, p));
}

function setTrimFields(box, trimIn, trimOut, rendered) {
  if (trimIn > 0) box.trim_in = trimIn;
  else delete box.trim_in;
  if (trimOut < rendered) box.trim_out = trimOut;
  else delete box.trim_out;
}

function splitPatchesAt(state, patches, cutFrame, patchCreatedById = null, allocated = new Set()) {
  const left = [];
  const right = [];
  for (const raw of patches ?? []) {
    const patch = structuredClone(raw);
    delete patch.active_take;
    if (patch.out_frame <= cutFrame) {
      left.push(patch);
    } else if (patch.in_frame >= cutFrame) {
      right.push(patch);
    } else {
      const effectiveGuide = patch.kind === 'keyframe_chunk' ? (patch.guide_frame ?? patch.in_frame) : patch.guide_frame;

      const leftCopy = structuredClone(patch);
      leftCopy.out_frame = cutFrame;
      leftCopy.fade_out = 0;
      rebaseKeyframeGuides(leftCopy, leftCopy.in_frame, cutFrame, 0, { downgradeIfEmpty: true, fallbackGuideFrame: effectiveGuide });
      rebaseSpatialMaskKeyframes(leftCopy, leftCopy.in_frame, cutFrame, 0);
      rebaseVisualBoxes(leftCopy, leftCopy.in_frame, cutFrame, 0);
      delete leftCopy.active_take;
      left.push(leftCopy);

      const rightCopy = structuredClone(patch);
      const nextId = newPatchId(state, allocated);
      allocated.add(nextId);
      rightCopy.id = nextId;
      rightCopy.in_frame = cutFrame;
      rightCopy.fade_in = 0;
      rightCopy.source_take = patch.source_take ?? lookupPatchCreated(patchCreatedById, patch.id) ?? null;
      rebaseKeyframeGuides(rightCopy, cutFrame, rightCopy.out_frame, 0, { downgradeIfEmpty: true, fallbackGuideFrame: effectiveGuide });
      rebaseSpatialMaskKeyframes(rightCopy, cutFrame, rightCopy.out_frame, 0);
      rebaseVisualBoxes(rightCopy, cutFrame, rightCopy.out_frame, 0);
      delete rightCopy.active_take;
      right.push(rightCopy);
    }
  }
  return { left, right };
}

function cloneClipMeta(box) {
  const loraOverrides = Array.isArray(box.lora_overrides) ? normalizeLoraOverrides(box.lora_overrides) : [];
  return {
    prompt: typeof box.prompt === 'string' ? box.prompt : '',
    ...(record(box.prompt_spec) ? { prompt_spec: structuredClone(box.prompt_spec) } : {}),
    seed: box.seed,
    ...(box.seed_mode === 'randomize' ? { seed_mode: 'randomize' } : {}),
    first: '',
    last: box.last || '',
    ...(box.exact ? { exact: true } : {}),
    ...(box.flf_refmods ? { flf_refmods: true } : {}),
    ...(box.memory ? { memory: box.memory } : {}),
    ...(Array.isArray(box.memories) ? { memories: structuredClone(box.memories).filter(record) } : {}),
    ...(record(box.cast) ? { cast: structuredClone(box.cast) } : {}),
    ...(record(box.schedule) ? { schedule: structuredClone(box.schedule) } : {}),
    ...(typeof box.beat === 'string' && box.beat ? { beat: box.beat } : {}),
    ...(typeof box.ending_summary === 'string' && box.ending_summary ? { ending_summary: box.ending_summary } : {}),
    ...(box.prompt_origin === 'manual' || box.prompt_origin === 'ai' ? { prompt_origin: box.prompt_origin } : {}),
    ...(box.dialogue === 'manual' ? { dialogue: 'manual' } : {}),
    ...(box.imported === true ? { imported: true } : {}),
    ...(typeof box.import_name === 'string' && box.import_name ? { import_name: box.import_name } : {}),
    ...(!box.freeze && box.speed !== undefined && box.speed !== DEFAULT_CLIP_SPEED ? { speed: box.speed } : {}),
    ...(!box.freeze && box.reverse === true ? { reverse: true } : {}),
    ...(!box.freeze && box.audio_pitch_preserve === false ? { audio_pitch_preserve: false } : {}),
    ...(normalizeColorGrade(box.color_grade) ? { color_grade: normalizeColorGrade(box.color_grade) } : {}),
    ...(loraOverrides.length ? { lora_overrides: loraOverrides } : {}),
    ...(clipColor(box) ? { color: clipColor(box) } : {}),
  };
}

export function timelineOffsetToSourceFrame(state, index, visOffset, { inclusive = false, trackIndex = null } = {}) {
  const box = state?.boxes?.[index];
  if (!box) return 0;
  const rendered = renderedFrames(state, index, trackIndex);
  const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
  const upper = inclusive && tOut > tIn ? (tOut - 1) : tOut;
  const raw = Math.round(Number(visOffset) || 0);
  if (box.freeze) return Math.max(tIn, Math.min(upper, tIn + raw));
  const spd = clipSpeed(box);
  const rev = clipReverse(box);
  const scaled = spd === DEFAULT_CLIP_SPEED ? raw : Math.floor(raw * spd + 0.5);
  const src = rev ? (upper - scaled) : (tIn + scaled);
  return Math.max(tIn, Math.min(upper, src));
}

export function sourceFrameToTimelineOffset(state, index, sourceFrame, { inclusive = false } = {}) {
  const box = state?.boxes?.[index];
  if (!box) return 0;
  const rendered = renderedFrames(state, index);
  const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
  const vis = visibleFrames(state, index);
  if (vis <= 0 || tOut <= tIn) return 0;
  const upperSrc = inclusive ? Math.max(tIn, tOut - 1) : tOut;
  const upperVis = inclusive ? Math.max(0, vis - 1) : vis;
  const rawSrc = Number(sourceFrame);
  const clampedSrc = Math.max(tIn, Math.min(upperSrc, Number.isFinite(rawSrc) ? Math.round(rawSrc) : tIn));
  if (box.freeze) return Math.max(0, Math.min(upperVis, clampedSrc - tIn));
  const spd = clipSpeed(box);
  const rev = clipReverse(box);
  const dist = rev ? (upperSrc - clampedSrc) : (clampedSrc - tIn);
  const scaled = spd === DEFAULT_CLIP_SPEED ? dist : Math.floor(dist / spd + 0.5);
  return Math.max(0, Math.min(upperVis, scaled));
}

// Shared clip-frame projection between timeline visible offsets, raw source frames, and stacked output frames.
// Stacked media bakes trims, retiming, and optional pre-cut head handles so output lookups stay linear in [headHandle, headHandle + visible - 1].
export function projectClipFrame(
  state,
  index,
  { mediaFrame = null, visibleOffset = null, stacked = false, headHandle = 0, inclusive = true } = {},
) {
  const box = state?.boxes?.[index];
  if (!box) return { sourceFrame: 0, visibleFrame: 0, outputFrame: 0 };
  const visible = Math.max(1, visibleFrames(state, index));
  const rendered = Math.max(1, renderedFrames(state, index));
  const head = stacked && Number.isFinite(headHandle) && headHandle > 0 ? Math.trunc(headHandle) : 0;
  if (Number.isFinite(mediaFrame)) {
    const mf = Math.max(0, Math.round(mediaFrame));
    if (stacked) {
      const visibleFrame = Math.max(0, Math.min(visible - 1, mf - head));
      const sourceFrame = timelineOffsetToSourceFrame(state, index, visibleFrame, { inclusive });
      return { sourceFrame, visibleFrame, outputFrame: head + visibleFrame };
    }
    const sourceFrame = Math.max(0, Math.min(rendered - 1, mf));
    const visibleFrame = sourceFrameToTimelineOffset(state, index, sourceFrame, { inclusive });
    return { sourceFrame, visibleFrame, outputFrame: sourceFrame };
  }
  const rawVis = Number.isFinite(visibleOffset) ? Math.round(visibleOffset) : 0;
  const visibleFrame = Math.max(0, Math.min(visible - 1, rawVis));
  const sourceFrame = timelineOffsetToSourceFrame(state, index, visibleFrame, { inclusive });
  return { sourceFrame, visibleFrame, outputFrame: stacked ? (head + visibleFrame) : sourceFrame };
}

export function sourceSpanToTimelineRange(state, index, inFrame, outFrame) {
  const box = state?.boxes?.[index];
  if (!box) return null;
  const vis = visibleFrames(state, index);
  if (vis <= 0) return null;
  const rendered = renderedFrames(state, index);
  const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
  if (tOut <= tIn) return null;
  const rawIn = Number(inFrame);
  const rawOut = Number(outFrame);
  if (!Number.isFinite(rawIn) || !Number.isFinite(rawOut)) return null;
  const sIn = Math.max(tIn, Math.round(rawIn));
  const sOut = Math.min(tOut, Math.round(rawOut));
  if (sOut <= sIn) return null;
  const a = sourceFrameToTimelineOffset(state, index, sIn);
  const b = sourceFrameToTimelineOffset(state, index, sOut);
  let startOffset = Math.min(a, b);
  let endOffset = Math.max(a, b);
  if (endOffset <= startOffset) {
    if (startOffset < vis) endOffset = startOffset + 1;
    else startOffset = Math.max(0, endOffset - 1);
  }
  return { startOffset, endOffset };
}

function shiftTrackClips(state, trackId, fromStart, delta, excludeIds = new Set()) {
  if (!tracks.enabled(state) || !delta) return;
  for (const box of state.boxes) {
    if (box.track === trackId && !excludeIds.has(box.id) && box.start >= fromStart) {
      box.start = Math.max(0, box.start + delta);
    }
  }
}

// Non-destructive constant speed & reverse (`clip-edits-1`). Ignored/disallowed on freeze clips.
export function setClipRetime(state, index, { speed, reverse, audio_pitch_preserve, reset = false, rippleMarkers } = {}) {
  const box = state?.boxes?.[index];
  if (!box || box.freeze) return null;
  if (tracks.isBoxOnLockedTrack(state, box)) {
    throw new Error(tracks.trackLockedMessage(state, box.track));
  }
  const beforeMarkers = captureMarkersBefore(state, rippleMarkers);
  if (reset) {
    delete box.speed;
    delete box.reverse;
    delete box.audio_pitch_preserve;
  } else {
    if (speed !== undefined) {
      const n = Number(speed);
      if (Number.isFinite(n)) {
        const clamped = Math.round(Math.min(MAX_CLIP_SPEED, Math.max(MIN_CLIP_SPEED, n)) * 100) / 100;
        if (clamped === DEFAULT_CLIP_SPEED) delete box.speed;
        else box.speed = clamped;
      }
    }
    if (reverse !== undefined) {
      if (reverse === true) box.reverse = true;
      else delete box.reverse;
    }
    if (audio_pitch_preserve !== undefined) {
      if (audio_pitch_preserve === false && clipSpeed(box) !== DEFAULT_CLIP_SPEED) {
        box.audio_pitch_preserve = false;
      } else {
        delete box.audio_pitch_preserve;
      }
    }
    if (clipSpeed(box) === DEFAULT_CLIP_SPEED) {
      delete box.audio_pitch_preserve;
    }
  }
  if (tracks.enabled(state)) {
    tracks.resolveOverlaps(state, { trackId: box.track, duration: (_, i) => visibleFrames(state, i) });
    tracks.reconcileOverlapSwitches(state, { duration: (_, i) => visibleFrames(state, i) });
  }
  clearNonLastLoop(state);
  autoReconcileMarkers(state, beforeMarkers, typeof rippleMarkers === 'boolean' ? { ripple: rippleMarkers } : undefined);
  return {
    speed: clipSpeed(box),
    reverse: clipReverse(box),
    audio_pitch_preserve: clipAudioPitchPreserve(box),
    visible_frames: visibleFrames(state, index),
  };
}

// Non-destructive left/right trim. In `tracks` mode, left-trim advances `box.start` by Δtrim_in (B3).
// Never mutates `box.frames` or any following clip's `cut` flag (B2).
export function trimClip(state, index, { trim_in, trim_out, rippleMarkers } = {}) {
  const box = state?.boxes?.[index];
  if (!box) throw new Error(`Clip ${index + 1} not found.`);
  if (tracks.isBoxOnLockedTrack(state, box)) {
    throw new Error(tracks.trackLockedMessage(state, box.track));
  }
  const rendered = renderedFrames(state, index);
  if (rendered < 1) throw new Error(`Clip ${index + 1} has no frames to trim.`);
  const beforeMarkers = captureMarkersBefore(state, rippleMarkers);
  const prevIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const prevOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;

  let nextIn = trim_in === undefined ? prevIn : trim_in === null ? 0 : Math.round(Number(trim_in));
  let nextOut = trim_out === undefined ? prevOut : trim_out === null ? rendered : Math.round(Number(trim_out));
  if (!Number.isFinite(nextIn)) nextIn = prevIn;
  if (!Number.isFinite(nextOut)) nextOut = prevOut;

  if (trim_in !== undefined && trim_out === undefined) {
    nextIn = Math.max(0, Math.min(prevOut - 1, nextIn));
  } else if (trim_out !== undefined && trim_in === undefined) {
    nextOut = Math.max(prevIn + 1, Math.min(rendered, nextOut));
  } else {
    nextIn = Math.max(0, Math.min(rendered - 1, nextIn));
    nextOut = Math.max(nextIn + 1, Math.min(rendered, nextOut));
  }

  if (tracks.enabled(state)) {
    const spans = tracks.placements(state, (item, i) => visibleFrames(state, i));
    const spd = box.freeze ? DEFAULT_CLIP_SPEED : clipSpeed(box);
    const rev = box.freeze ? false : clipReverse(box);
    const visFor = (trimmed) => (box.freeze ? trimmed : retimedFrames(trimmed, spd));
    const curStart = box.start;
    const prevVis = visibleFrames(state, index);
    const curEnd = curStart + prevVis;
    let minStart = 0;
    let maxEnd = Infinity;
    for (const p of spans) {
      if (p.id === box.id || p.track !== box.track) continue;
      if (p.end <= curStart && p.end > minStart) minStart = p.end;
      if (p.start >= curEnd && p.start < maxEnd) maxEnd = p.start;
    }
    if (spd === DEFAULT_CLIP_SPEED && !rev) {
      const origin = curStart - prevIn;
      const minIn = Math.max(0, minStart - origin);
      const maxOut = Number.isFinite(maxEnd) ? Math.min(rendered, maxEnd - origin) : rendered;
      nextIn = Math.max(minIn, Math.min(maxOut - 1, nextIn));
      nextOut = Math.max(nextIn + 1, Math.min(maxOut, nextOut));
      box.start = origin + nextIn;
    } else {
      const leftEdgeMoved = rev
        ? (trim_out !== undefined && trim_in === undefined)
        : (trim_in !== undefined && trim_out === undefined);
      const rightEdgeMoved = rev
        ? (trim_in !== undefined && trim_out === undefined)
        : (trim_out !== undefined && trim_in === undefined);
      if (leftEdgeMoved) {
        const maxVis = Math.max(1, curEnd - minStart);
        while (visFor(nextOut - nextIn) > maxVis && nextOut - nextIn > 1) {
          if (rev) nextOut -= 1;
          else nextIn += 1;
        }
        box.start = Math.max(minStart, curEnd - visFor(nextOut - nextIn));
      } else if (rightEdgeMoved) {
        const maxVis = Number.isFinite(maxEnd) ? Math.max(1, maxEnd - curStart) : Infinity;
        while (visFor(nextOut - nextIn) > maxVis && nextOut - nextIn > 1) {
          if (rev) nextIn += 1;
          else nextOut -= 1;
        }
        box.start = curStart;
      } else {
        const maxVis = Number.isFinite(maxEnd) ? Math.max(1, maxEnd - minStart) : Infinity;
        while (visFor(nextOut - nextIn) > maxVis && nextOut - nextIn > 1) {
          nextOut -= 1;
        }
        const nextVis = visFor(nextOut - nextIn);
        box.start = Math.max(
          minStart,
          Number.isFinite(maxEnd) ? Math.min(curStart, maxEnd - nextVis) : curStart,
        );
      }
    }
  }

  setTrimFields(box, nextIn, nextOut, rendered);
  if (tracks.enabled(state)) {
    tracks.reconcileOverlapSwitches(state, { duration: (_, i) => visibleFrames(state, i) });
  }
  autoReconcileMarkers(state, beforeMarkers, typeof rippleMarkers === 'boolean' ? { ripple: rippleMarkers } : undefined);
  return {
    trim_in: nextIn,
    trim_out: nextOut,
    visible: visibleFrames(state, index),
    ...(tracks.enabled(state) ? { start: box.start } : {}),
  };
}

// Maximum visible frames reachable on clip `index` via right-edge non-destructive trim
// (keeping trim_in fixed on forward clips, or trim_out fixed on reversed clips).
export function maxVisibleFramesByTrim(state, index) {
  const box = state?.boxes?.[index];
  if (!box) return 1;
  const rendered = renderedFrames(state, index);
  if (rendered < 1) return 1;
  const curIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const curOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
  if (box.freeze) return Math.max(1, rendered - curIn);
  const spd = clipSpeed(box);
  const rev = clipReverse(box);
  const maxSource = rev ? Math.max(1, curOut) : Math.max(1, rendered - curIn);
  return retimedFrames(maxSource, spd);
}

// Map a target visible frame count on a retimed or trimmed clip to non-destructive trimClip bounds.
// Scales visible frames by clipSpeed(box), adjusts trim_out on forward clips, and adjusts trim_in
// backward from trim_out on reversed clips (matching right-edge drag math).
export function setVisibleFramesByTrim(state, index, targetVisibleFrames, { rippleMarkers } = {}) {
  const box = state?.boxes?.[index];
  if (!box) throw new Error(`Clip ${index + 1} not found.`);
  const rendered = renderedFrames(state, index);
  if (rendered < 1) throw new Error(`Clip ${index + 1} has no frames to trim.`);
  const curIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const curOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
  const spd = box.freeze ? DEFAULT_CLIP_SPEED : clipSpeed(box);
  const rev = box.freeze ? false : clipReverse(box);
  const targetVis = Math.max(1, Math.round(Number(targetVisibleFrames) || 1));
  const targetSource = spd === DEFAULT_CLIP_SPEED ? targetVis : Math.max(1, Math.round(targetVis * spd));
  if (rev) {
    const nextIn = Math.max(0, Math.min(curOut - 1, curOut - targetSource));
    return trimClip(state, index, {
      trim_in: nextIn <= 0 ? null : nextIn,
      ...(typeof rippleMarkers === 'boolean' ? { rippleMarkers } : {}),
    });
  }
  const nextOut = Math.max(curIn + 1, Math.min(rendered, curIn + targetSource));
  return trimClip(state, index, {
    trim_out: nextOut >= rendered ? null : nextOut,
    ...(typeof rippleMarkers === 'boolean' ? { rippleMarkers } : {}),
  });
}

// Slip a trimmed clip's [trim_in, trim_out) window within [0, rendered), keeping visible duration & box.start constant.
export function slipClip(state, index, deltaFrames) {
  const box = state?.boxes?.[index];
  if (!box) throw new Error(`Clip ${index + 1} not found.`);
  if (tracks.isBoxOnLockedTrack(state, box)) {
    throw new Error(tracks.trackLockedMessage(state, box.track));
  }
  const rendered = renderedFrames(state, index);
  const prevIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const prevOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
  const requested = Math.round(Number(deltaFrames) || 0);
  const actual = Math.max(-prevIn, Math.min(rendered - prevOut, requested));
  const nextIn = prevIn + actual;
  const nextOut = prevOut + actual;
  setTrimFields(box, nextIn, nextOut, rendered);
  return { trim_in: nextIn, trim_out: nextOut, delta: actual };
}

// Compute source trim bounds, effective speed/reverse (frozen clips use 1x forward),
// tracks-mode neighbor headroom, and visual-edge slider bounds for left/right trim handles.
export function visualEdgeTrimBounds(state, index) {
  const box = state?.boxes?.[index];
  if (!box) {
    return {
      rendered: 0,
      trimIn: 0,
      trimOut: 0,
      visible: 0,
      speed: DEFAULT_CLIP_SPEED,
      reverse: false,
      minIn: 0,
      maxOut: 0,
      trackMaxPlayed: Infinity,
      left: { field: 'trim_in', min: 0, max: 0, value: 0 },
      right: { field: 'trim_out', min: 0, max: 0, value: 0 },
    };
  }
  const rendered = renderedFrames(state, index);
  const speed = box.freeze ? DEFAULT_CLIP_SPEED : clipSpeed(box);
  const reverse = box.freeze ? false : clipReverse(box);
  if (rendered < 1) {
    return {
      rendered: 0,
      trimIn: 0,
      trimOut: 0,
      visible: 0,
      speed,
      reverse,
      minIn: 0,
      maxOut: 0,
      trackMaxPlayed: Infinity,
      left: { field: reverse ? 'trim_out' : 'trim_in', min: 0, max: 0, value: 0 },
      right: { field: reverse ? 'trim_in' : 'trim_out', min: 0, max: 0, value: 0 },
    };
  }
  const trimIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const trimOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
  const visible = visibleFrames(state, index);

  let minIn = 0;
  let maxOut = rendered;
  let trackMaxPlayed = Infinity;
  if (tracks.enabled(state)) {
    const spans = tracks.placements(state, (_, i) => visibleFrames(state, i));
    const curStart = box.start;
    const curEnd = curStart + visible;
    let minStart = 0;
    let maxEnd = Infinity;
    for (const p of spans) {
      if (p.id === box.id || p.track !== box.track) continue;
      if (p.end <= curStart && p.end > minStart) minStart = p.end;
      if (p.start >= curEnd && p.start < maxEnd) maxEnd = p.start;
    }
    const leftHeadroomSrc = Math.floor(Math.max(0, curStart - minStart) * speed);
    const rightHeadroomSrc = Number.isFinite(maxEnd) ? Math.floor(Math.max(0, maxEnd - curEnd) * speed) : Infinity;
    if (reverse) {
      maxOut = Math.min(rendered, trimOut + leftHeadroomSrc);
      minIn = Number.isFinite(rightHeadroomSrc) ? Math.max(0, trimIn - rightHeadroomSrc) : 0;
    } else {
      minIn = Math.max(0, trimIn - leftHeadroomSrc);
      maxOut = Number.isFinite(rightHeadroomSrc) ? Math.min(rendered, trimOut + rightHeadroomSrc) : rendered;
    }
    if (Number.isFinite(maxEnd)) trackMaxPlayed = Math.max(visible, maxEnd - curStart);
  }

  const leftMin = reverse ? (rendered - maxOut) : minIn;
  const leftMax = Math.max(leftMin, reverse ? (rendered - (trimIn + 1)) : (trimOut - 1));
  const leftVal = reverse ? (rendered - trimOut) : trimIn;

  const rightMin = reverse ? (rendered - (trimOut - 1)) : (trimIn + 1);
  const rightMax = Math.max(rightMin, reverse ? (rendered - minIn) : maxOut);
  const rightVal = reverse ? (rendered - trimIn) : trimOut;

  return {
    rendered,
    trimIn,
    trimOut,
    visible,
    speed,
    reverse,
    minIn,
    maxOut,
    trackMaxPlayed,
    left: {
      field: reverse ? 'trim_out' : 'trim_in',
      min: leftMin,
      max: leftMax,
      value: leftVal,
    },
    right: {
      field: reverse ? 'trim_in' : 'trim_out',
      min: rightMin,
      max: rightMax,
      value: rightVal,
    },
  };
}

// Convert a visual-edge slider value ('left' or 'right') into clamped source-frame trimClip args.
export function visualEdgeValueToTrimArgs(state, index, edge, targetVisualValue) {
  const isLeft = edge === 'left';
  const bounds = visualEdgeTrimBounds(state, index);
  const edgeBounds = isLeft ? bounds.left : bounds.right;
  const field = edgeBounds.field;
  const prevValue = field === 'trim_in' ? bounds.trimIn : bounds.trimOut;
  const raw = Number(targetVisualValue);
  if (!Number.isFinite(raw) || bounds.rendered < 1) {
    return {
      field,
      value: prevValue,
      prevValue,
      changed: false,
      trimArgs: field === 'trim_in' ? { trim_in: prevValue } : { trim_out: prevValue },
      bounds,
    };
  }
  const clampedVisual = Math.max(edgeBounds.min, Math.min(edgeBounds.max, Math.round(raw)));
  const sourceValue = bounds.reverse ? (bounds.rendered - clampedVisual) : clampedVisual;
  const trimArgs = field === 'trim_in' ? { trim_in: sourceValue } : { trim_out: sourceValue };
  return {
    field,
    value: sourceValue,
    prevValue,
    changed: sourceValue !== prevValue,
    trimArgs,
    bounds,
  };
}

// Commit a visual-edge slider value ('left' or 'right') through trimClip.
export function trimClipVisualEdgeValue(state, index, edge, targetVisualValue, { rippleMarkers } = {}) {
  const mapped = visualEdgeValueToTrimArgs(state, index, edge, targetVisualValue);
  const res = trimClip(state, index, {
    ...mapped.trimArgs,
    ...(typeof rippleMarkers === 'boolean' ? { rippleMarkers } : {}),
  });
  return {
    ...res,
    field: mapped.field,
    changed: res.trim_in !== mapped.bounds.trimIn || res.trim_out !== mapped.bounds.trimOut,
    trimArgs: mapped.field === 'trim_in' ? { trim_in: res.trim_in } : { trim_out: res.trim_out },
  };
}

// Convert a timeline-space drag delta (visible frames) on a visual edge ('left' or 'right')
// into clamped source-frame trimClip args, overflow (for generative extend), and preview visible frames.
export function visualEdgeDeltaToTrimArgs(state, index, edge, deltaTimelineFrames) {
  const isLeft = edge === 'left';
  const box = state?.boxes?.[index];
  const bounds = visualEdgeTrimBounds(state, index);
  const { rendered, trimIn, trimOut, speed, reverse, minIn, maxOut } = bounds;
  const rawTimelineDelta = Number(deltaTimelineFrames) || 0;
  const scaled = speed === DEFAULT_CLIP_SPEED ? Math.round(rawTimelineDelta) : Math.round(rawTimelineDelta * speed);
  const sourceDelta = scaled === 0 ? 0 : scaled;

  let field;
  let rawTarget;
  let rawOverflow;
  let clampedTarget;
  let nextIn = trimIn;
  let nextOut = trimOut;

  if (isLeft) {
    if (reverse) {
      field = 'trim_out';
      rawTarget = trimOut - sourceDelta;
      rawOverflow = rawTarget - rendered;
      clampedTarget = Math.max(trimIn + 1, Math.min(maxOut, rawTarget));
      nextOut = clampedTarget;
    } else {
      field = 'trim_in';
      rawTarget = trimIn + sourceDelta;
      rawOverflow = -rawTarget;
      clampedTarget = Math.max(minIn, Math.min(trimOut - 1, rawTarget));
      nextIn = clampedTarget;
    }
  } else if (reverse) {
    field = 'trim_in';
    rawTarget = trimIn - sourceDelta;
    rawOverflow = -rawTarget;
    clampedTarget = Math.max(minIn, Math.min(trimOut - 1, rawTarget));
    nextIn = clampedTarget;
  } else {
    field = 'trim_out';
    rawTarget = trimOut + sourceDelta;
    rawOverflow = rawTarget - rendered;
    clampedTarget = Math.max(trimIn + 1, Math.min(maxOut, rawTarget));
    nextOut = clampedTarget;
  }

  const prevValue = field === 'trim_in' ? trimIn : trimOut;
  const trimArgs = field === 'trim_in' ? { trim_in: clampedTarget } : { trim_out: clampedTarget };
  const span = Math.max(0, nextOut - nextIn);
  const visible = box?.freeze ? span : retimedFrames(span, speed);
  return {
    field,
    sourceDelta,
    rawTarget,
    rawOverflow,
    value: clampedTarget,
    prevValue,
    changed: clampedTarget !== prevValue,
    trimArgs,
    visible,
    bounds,
  };
}

// Apply a timeline-space visual-edge trim delta ('left' or 'right') through trimClip.
export function trimClipByTimelineDelta(state, index, edge, deltaTimelineFrames, { rippleMarkers } = {}) {
  const mapped = visualEdgeDeltaToTrimArgs(state, index, edge, deltaTimelineFrames);
  const res = trimClip(state, index, {
    ...mapped.trimArgs,
    ...(typeof rippleMarkers === 'boolean' ? { rippleMarkers } : {}),
  });
  return {
    ...res,
    field: mapped.field,
    sourceDelta: mapped.sourceDelta,
    trimArgs: mapped.field === 'trim_in' ? { trim_in: res.trim_in } : { trim_out: res.trim_out },
  };
}

// Convert a timeline-space slip drag delta (visible frames) to a source-frame slip delta.
// Scales by effective clip speed and negates on reversed clips; frozen clips use 1x forward.
export function timelineDeltaToSlipSourceDelta(state, index, deltaTimelineFrames) {
  const box = state?.boxes?.[index];
  if (!box) return 0;
  const speed = box.freeze ? DEFAULT_CLIP_SPEED : clipSpeed(box);
  const reverse = box.freeze ? false : clipReverse(box);
  const raw = Number(deltaTimelineFrames) || 0;
  const scaled = speed === DEFAULT_CLIP_SPEED ? Math.round(raw) : Math.round(raw * speed);
  const signed = reverse ? -scaled : scaled;
  return signed === 0 ? 0 : signed;
}

// Slip a clip by a timeline-space delta (visible frames), delegating to slipClip in source coordinates.
export function slipClipByTimelineDelta(state, index, deltaTimelineFrames) {
  const sourceDelta = timelineDeltaToSlipSourceDelta(state, index, deltaTimelineFrames);
  return slipClip(state, index, sourceDelta);
}

function _hasInsertedBridgeBefore(state, index) {
  const br = bridgeOf(state, index);
  return Boolean(br && !br.bypass && !isZeroTimeBridge(br));
}

// Find immediately adjacent left and right clips on the same video track (excluding inserted bridge spacers).
export function findAdjacentNeighbors(state, index) {
  const boxes = state?.boxes;
  const mid = boxes?.[index];
  if (!mid) return { leftIndex: null, rightIndex: null };
  if (tracks.enabled(state)) {
    const midStart = mid.start;
    const midEnd = midStart + visibleFrames(state, index);
    const blockedBeforeMid = _hasInsertedBridgeBefore(state, index);
    let leftIndex = null;
    let rightIndex = null;
    for (let i = 0; i < boxes.length; i += 1) {
      if (i === index) continue;
      const b = boxes[i];
      if (!b || b.track !== mid.track) continue;
      const bStart = b.start;
      const bEnd = bStart + visibleFrames(state, i);
      if (leftIndex === null && !blockedBeforeMid && bEnd === midStart) leftIndex = i;
      if (rightIndex === null && bStart === midEnd && !_hasInsertedBridgeBefore(state, i)) rightIndex = i;
    }
    return { leftIndex, rightIndex };
  }
  const leftIndex = index > 0 && !_hasInsertedBridgeBefore(state, index) ? index - 1 : null;
  const rightIndex = index + 1 < boxes.length && !_hasInsertedBridgeBefore(state, index + 1) ? index + 1 : null;
  return { leftIndex, rightIndex };
}

function _findSourceLenForVisible(targetVis, minSrc, maxSrc, spd) {
  if (targetVis < 1) return null;
  if (spd === DEFAULT_CLIP_SPEED) {
    return targetVis >= minSrc && targetVis <= maxSrc ? targetVis : null;
  }
  const center = Math.max(minSrc, Math.min(maxSrc, Math.round(targetVis * spd)));
  const radius = Math.max(2, Math.ceil(spd) + 1);
  for (let offset = 0; offset <= radius; offset += 1) {
    const candA = center + offset;
    if (candA >= minSrc && candA <= maxSrc && retimedFrames(candA, spd) === targetVis) return candA;
    if (offset > 0) {
      const candB = center - offset;
      if (candB >= minSrc && candB <= maxSrc && retimedFrames(candB, spd) === targetVis) return candB;
    }
  }
  return null;
}

function _computeReciprocalEdgeEdit(state, leftIndex, rightIndex, deltaFrames) {
  const left = state.boxes[leftIndex];
  const right = state.boxes[rightIndex];
  const leftRendered = renderedFrames(state, leftIndex);
  const rightRendered = renderedFrames(state, rightIndex);
  if (leftRendered < 1 || rightRendered < 1) {
    throw new Error('Reciprocal trim requires clips with at least 1 rendered frame.');
  }
  const leftIn = Number.isInteger(left.trim_in) && left.trim_in > 0 ? left.trim_in : 0;
  const leftOut = Number.isInteger(left.trim_out) ? Math.min(leftRendered, left.trim_out) : leftRendered;
  const rightIn = Number.isInteger(right.trim_in) && right.trim_in > 0 ? right.trim_in : 0;
  const rightOut = Number.isInteger(right.trim_out) ? Math.min(rightRendered, right.trim_out) : rightRendered;

  const leftSpd = clipSpeed(left);
  const leftRev = clipReverse(left);
  const rightSpd = clipSpeed(right);
  const rightRev = clipReverse(right);

  const prevLeftVis = visibleFrames(state, leftIndex);
  const prevRightVis = visibleFrames(state, rightIndex);
  const leftMaxSrc = leftRev ? Math.max(1, leftOut) : Math.max(1, leftRendered - leftIn);
  const rightMaxSrc = rightRev ? Math.max(1, rightRendered - rightIn) : Math.max(1, rightOut);

  const leftMinVis = retimedFrames(1, leftSpd);
  const leftMaxVis = retimedFrames(leftMaxSrc, leftSpd);
  const rightMinVis = retimedFrames(1, rightSpd);
  const rightMaxVis = retimedFrames(rightMaxSrc, rightSpd);

  const minDelta = Math.max(leftMinVis - prevLeftVis, prevRightVis - rightMaxVis);
  const maxDelta = Math.min(leftMaxVis - prevLeftVis, prevRightVis - rightMinVis);
  const requested = Math.round(Number(deltaFrames) || 0);
  const clamped = Math.max(minDelta, Math.min(maxDelta, requested));

  let actual = 0;
  let nextLeftSrc = leftOut - leftIn;
  let nextRightSrc = rightOut - rightIn;

  if (clamped !== 0) {
    const step = clamped > 0 ? -1 : 1;
    for (let d = clamped; d !== 0; d += step) {
      const lSrc = _findSourceLenForVisible(prevLeftVis + d, 1, leftMaxSrc, leftSpd);
      if (lSrc === null) continue;
      const rSrc = _findSourceLenForVisible(prevRightVis - d, 1, rightMaxSrc, rightSpd);
      if (rSrc === null) continue;
      actual = d;
      nextLeftSrc = lSrc;
      nextRightSrc = rSrc;
      break;
    }
  }

  const nextLeftIn = leftRev ? leftOut - nextLeftSrc : leftIn;
  const nextLeftOut = leftRev ? leftOut : leftIn + nextLeftSrc;
  const nextRightIn = rightRev ? rightIn : rightOut - nextRightSrc;
  const nextRightOut = rightRev ? rightIn + nextRightSrc : rightOut;

  return {
    actual,
    leftRendered,
    rightRendered,
    nextLeftIn,
    nextLeftOut,
    nextRightIn,
    nextRightOut,
  };
}

// Slide the shared cut seam between adjacent clips in lockstep (left edge, right edge, and right.start in tracks mode).
// Supports retimed clips (speed != 1 and/or reverse) by mapping timeline deltas through each clip's speed and direction.
export function slideSeam(state, leftIndex, rightIndex, deltaFrames) {
  const left = state?.boxes?.[leftIndex];
  const right = state?.boxes?.[rightIndex];
  if (!left || !right || leftIndex === rightIndex) throw new Error('Slide seam requires two distinct clips.');
  if (tracks.isBoxOnLockedTrack(state, left)) {
    throw new Error(tracks.trackLockedMessage(state, left.track));
  }
  if (tracks.isBoxOnLockedTrack(state, right)) {
    throw new Error(tracks.trackLockedMessage(state, right.track));
  }
  if (left.freeze || right.freeze) {
    throw new Error('Slide seam is not supported on frozen clips.');
  }
  if (tracks.enabled(state)) {
    if (left.track !== right.track || left.start + visibleFrames(state, leftIndex) !== right.start) {
      throw new Error('Slide seam requires two adjacent clips on the same video track.');
    }
  } else if (rightIndex !== leftIndex + 1) {
    throw new Error('Slide seam requires adjacent clips.');
  }
  if (_hasInsertedBridgeBefore(state, rightIndex)) {
    throw new Error('Slide seam is not supported across an active inserted bridge.');
  }

  const edit = _computeReciprocalEdgeEdit(state, leftIndex, rightIndex, deltaFrames);

  const beforeMarkers = captureMarkersBefore(state);
  setTrimFields(left, edit.nextLeftIn, edit.nextLeftOut, edit.leftRendered);
  setTrimFields(right, edit.nextRightIn, edit.nextRightOut, edit.rightRendered);
  if (tracks.enabled(state)) {
    right.start += edit.actual;
    tracks.reconcileOverlapSwitches(state, { duration: (_, i) => visibleFrames(state, i) });
  }
  autoReconcileMarkers(state, beforeMarkers);

  return {
    delta: edit.actual,
    left: { trim_in: edit.nextLeftIn, trim_out: edit.nextLeftOut },
    right: { trim_in: edit.nextRightIn, trim_out: edit.nextRightOut },
  };
}

// 3-clip Slide: shift clip `index` earlier or later while reciprocally trimming left neighbor Out and right neighbor In,
// keeping the middle clip's [trim_in, trim_out) and total sequence duration constant.
export function slideClip(state, index, deltaFrames) {
  const mid = state?.boxes?.[index];
  if (!mid) throw new Error(`Clip ${index + 1} not found.`);
  const { leftIndex, rightIndex } = findAdjacentNeighbors(state, index);
  if (leftIndex === null || rightIndex === null) {
    throw new Error('Slide clip requires adjacent left and right clips on the same video track.');
  }
  const left = state.boxes[leftIndex];
  const right = state.boxes[rightIndex];
  if (tracks.isBoxOnLockedTrack(state, left)) {
    throw new Error(tracks.trackLockedMessage(state, left.track));
  }
  if (tracks.isBoxOnLockedTrack(state, mid)) {
    throw new Error(tracks.trackLockedMessage(state, mid.track));
  }
  if (tracks.isBoxOnLockedTrack(state, right)) {
    throw new Error(tracks.trackLockedMessage(state, right.track));
  }
  if (left.freeze || mid.freeze || right.freeze) {
    throw new Error('Slide clip is not supported on frozen clips.');
  }
  if (renderedFrames(state, index) < 1) {
    throw new Error('Slide clip requires clips with at least 1 rendered frame.');
  }

  const edit = _computeReciprocalEdgeEdit(state, leftIndex, rightIndex, deltaFrames);

  const beforeMarkers = captureMarkersBefore(state);
  setTrimFields(left, edit.nextLeftIn, edit.nextLeftOut, edit.leftRendered);
  setTrimFields(right, edit.nextRightIn, edit.nextRightOut, edit.rightRendered);
  if (tracks.enabled(state)) {
    mid.start += edit.actual;
    right.start += edit.actual;
    tracks.reconcileOverlapSwitches(state, { duration: (_, i) => visibleFrames(state, i) });
  }
  autoReconcileMarkers(state, beforeMarkers);

  const midRendered = renderedFrames(state, index);
  const midIn = Number.isInteger(mid.trim_in) && mid.trim_in > 0 ? mid.trim_in : 0;
  const midOut = Number.isInteger(mid.trim_out) ? Math.min(midRendered, mid.trim_out) : midRendered;

  return {
    delta: edit.actual,
    leftIndex,
    rightIndex,
    left: { trim_in: edit.nextLeftIn, trim_out: edit.nextLeftOut },
    mid: { start: tracks.enabled(state) ? mid.start : undefined, trim_in: midIn, trim_out: midOut },
    right: { trim_in: edit.nextRightIn, trim_out: edit.nextRightOut },
  };
}

// Razor split at clip-local frame `clipLocalFrame`.
// On rendered clips: right half pins `source_take = activeTakeCreated`, straddling patches split with right half
// pinning `source_take = patchCreatedById[patch.id]`, and `active_take` is NEVER written on any patch.
export function splitClipAt(state, index, clipLocalFrame, activeTakeCreated = null, patchCreatedById = null) {
  const box = state?.boxes?.[index];
  if (!box) throw new Error(`Clip ${index + 1} not found.`);
  if (tracks.isBoxOnLockedTrack(state, box)) {
    throw new Error(tracks.trackLockedMessage(state, box.track));
  }
  const rendered = renderedFrames(state, index);
  const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
  const f = Math.round(Number(clipLocalFrame));
  if (!Number.isInteger(f) || f <= tIn || f >= tOut) {
    throw new Error(`Split frame ${clipLocalFrame} must lie strictly inside visible range (${tIn}, ${tOut}).`);
  }
  const beforeMarkers = captureMarkersBefore(state);

  const pinnedTake = (typeof activeTakeCreated === 'string' && activeTakeCreated.trim())
    ? activeTakeCreated
    : (typeof box.source_take === 'string' && box.source_take.trim() ? box.source_take : null);
  const pinnedAudioTake = typeof box.audio_source_take === 'string' && box.audio_source_take.trim()
    ? box.audio_source_take
    : null;

  const wasLoopedLast = isLoopClosing(state, index);
  const rootSourceBox = box.source_box ?? box.id;
  const freshExact = (framesCount) => Boolean(box.exact || framesCount !== playedFrames(framesCount, false, true));

  if (box.freeze) {
    const rightId = newId(state);
    const rightBox = {
      ...(tracks.enabled(state) ? { track: box.track, start: box.start + (f - tIn) } : {}),
      id: rightId,
      frames: rendered,
      ...cloneClipMeta(box),
      cut: true,
      exact: true,
      freeze: structuredClone(box.freeze),
      source_box: rootSourceBox,
    };
    setTrimFields(box, tIn, f, rendered);
    setTrimFields(rightBox, f, tOut, rendered);
    splitWindows(state, box.id, box.id, rightId, f / FPS, { preserveOffset: true });
    state.boxes.splice(index + 1, 0, rightBox);
    if (tracks.enabled(state)) {
      tracks.retargetSplitOverlapSwitches(state, box.id, box.id, rightId, { duration: (_, i) => visibleFrames(state, i) });
      tracks.reconcileOverlapSwitches(state, { duration: (_, i) => visibleFrames(state, i) });
    }
    clearNonLastLoop(state);
    autoReconcileMarkers(state, beforeMarkers, {
      splitRanges: new Map([[box.id, [{ id: box.id, mediaIn: tIn, mediaOut: f }, { id: rightId, mediaIn: f, mediaOut: tOut }]]]),
    });
    return { leftIndex: index, rightIndex: index + 1, leftId: box.id, rightId };
  }

  if (pinnedTake) {
    const rev = clipReverse(box);
    const spd = clipSpeed(box);
    const splitPatches = splitPatchesAt(state, box.patches, f, patchCreatedById);
    const leftPatches = rev ? splitPatches.right : splitPatches.left;
    const rightPatches = rev ? splitPatches.left : splitPatches.right;
    const leftSrcStart = rev ? f : tIn;
    const leftSrcEnd = rev ? tOut : f;
    const rightSrcStart = rev ? tIn : f;
    const rightSrcEnd = rev ? f : tOut;
    const leftVis = retimedFrames(leftSrcEnd - leftSrcStart, spd);
    const rightId = newId(state);
    const rightBox = {
      ...(tracks.enabled(state) ? { track: box.track, start: box.start + leftVis } : {}),
      id: rightId,
      frames: rendered,
      ...cloneClipMeta(box),
      cut: true,
      ...(freshExact(rendered) ? { exact: true } : {}),
      ...(wasLoopedLast ? { loop_to_start: true } : {}),
      source_take: pinnedTake,
      ...(pinnedAudioTake ? { audio_source_take: pinnedAudioTake } : {}),
      source_box: rootSourceBox,
      ...(rightPatches.length ? { patches: rightPatches } : {}),
    };
    if (wasLoopedLast) delete box.loop_to_start;
    setTrimFields(box, leftSrcStart, leftSrcEnd, rendered);
    setTrimFields(rightBox, rightSrcStart, rightSrcEnd, rendered);
    if (leftPatches.length) box.patches = leftPatches;
    else delete box.patches;
    const splitWindowSec = (!rev && spd === DEFAULT_CLIP_SPEED ? f : leftVis) / FPS;
    splitWindows(state, box.id, box.id, rightId, splitWindowSec, { preserveOffset: true });
    state.boxes.splice(index + 1, 0, rightBox);
    if (tracks.enabled(state)) {
      tracks.retargetSplitOverlapSwitches(state, box.id, box.id, rightId, { duration: (_, i) => visibleFrames(state, i) });
      tracks.resolveOverlaps(state, { trackId: box.track, duration: (_, i) => visibleFrames(state, i) });
      tracks.reconcileOverlapSwitches(state, { duration: (_, i) => visibleFrames(state, i) });
    }
    clearNonLastLoop(state);
    autoReconcileMarkers(state, beforeMarkers, {
      splitRanges: new Map([[box.id, rev
        ? [{ id: box.id, mediaIn: f, mediaOut: tOut }, { id: rightId, mediaIn: tIn, mediaOut: f }]
        : [{ id: box.id, mediaIn: tIn, mediaOut: f }, { id: rightId, mediaIn: f, mediaOut: tOut }]]]),
    });
    return { leftIndex: index, rightIndex: index + 1, leftId: box.id, rightId };
  }

  // Unrendered clip split: splits visible span `[tIn, tOut)` at `f` into two unrendered boxes and rebases patches.
  const rev = clipReverse(box);
  const spd = clipSpeed(box);
  const leftFresh = isFresh(state, index);
  const leftFrames = rev ? (tOut - f) : (f - tIn);
  const rightFrames = rev ? (f - tIn) : (tOut - f);
  const leftVis = retimedFrames(leftFrames, spd);
  const leftPatches = [];
  const rightPatches = [];
  const allocated = new Set();
  for (const raw of box.patches ?? []) {
    const lIn = Math.max(tIn, raw.in_frame);
    const lOut = Math.min(f, raw.out_frame);
    const rIn = Math.max(f, raw.in_frame);
    const rOut = Math.min(tOut, raw.out_frame);
    const hasLeft = lIn < lOut;
    const hasRight = rIn < rOut;
    const effectiveGuide = raw.kind === 'keyframe_chunk' ? (raw.guide_frame ?? raw.in_frame) : raw.guide_frame;
    if (hasLeft) {
      const leftCopy = structuredClone(raw);
      delete leftCopy.active_take;
      leftCopy.in_frame = lIn - tIn;
      leftCopy.out_frame = lOut - tIn;
      leftCopy.snapped_start = null;
      leftCopy.snapped_end = null;
      if (hasRight) leftCopy.fade_out = 0;
      rebaseKeyframeGuides(leftCopy, lIn, lOut, tIn, { downgradeIfEmpty: true, fallbackGuideFrame: effectiveGuide });
      rebaseSpatialMaskKeyframes(leftCopy, lIn, lOut, tIn);
      rebaseVisualBoxes(leftCopy, lIn, lOut, tIn);
      (rev ? rightPatches : leftPatches).push(leftCopy);
    }
    if (hasRight) {
      const rightCopy = structuredClone(raw);
      delete rightCopy.active_take;
      if (hasLeft) {
        const nextId = newPatchId(state, allocated);
        allocated.add(nextId);
        rightCopy.id = nextId;
        rightCopy.fade_in = 0;
      }
      rightCopy.in_frame = rIn - f;
      rightCopy.out_frame = rOut - f;
      rightCopy.snapped_start = null;
      rightCopy.snapped_end = null;
      rebaseKeyframeGuides(rightCopy, rIn, rOut, f, { downgradeIfEmpty: true, fallbackGuideFrame: effectiveGuide });
      rebaseSpatialMaskKeyframes(rightCopy, rIn, rOut, f);
      rebaseVisualBoxes(rightCopy, rIn, rOut, f);
      (rev ? leftPatches : rightPatches).push(rightCopy);
    }
  }
  const rightId = newId(state);
  const rightBox = {
    ...(tracks.enabled(state) ? { track: box.track, start: box.start + leftVis } : {}),
    id: rightId,
    frames: rightFrames,
    ...cloneClipMeta(box),
    seed: newSeed(),
    cut: true,
    ...(freshExact(rightFrames) ? { exact: true } : {}),
    ...(wasLoopedLast ? { loop_to_start: true } : {}),
    ...(rightPatches.length ? { patches: rightPatches } : {}),
  };
  if (wasLoopedLast) delete box.loop_to_start;
  box.frames = leftFrames;
  if (leftFrames !== playedFrames(leftFrames, false, leftFresh)) box.exact = true;
  if (leftPatches.length) box.patches = leftPatches;
  else delete box.patches;
  delete box.trim_in;
  delete box.trim_out;
  if (tIn > 0) splitWindows(state, box.id, null, box.id, tIn / FPS);
  splitWindows(state, box.id, box.id, rightId, leftVis / FPS);
  state.boxes.splice(index + 1, 0, rightBox);
  if (tracks.enabled(state)) {
    tracks.retargetSplitOverlapSwitches(state, box.id, box.id, rightId, { duration: (_, i) => visibleFrames(state, i) });
    tracks.resolveOverlaps(state, { trackId: box.track, duration: (_, i) => visibleFrames(state, i) });
    tracks.reconcileOverlapSwitches(state, { duration: (_, i) => visibleFrames(state, i) });
  }
  clearNonLastLoop(state);
  autoReconcileMarkers(state, beforeMarkers, {
    splitRanges: new Map([[box.id, rev
      ? [{ id: box.id, mediaIn: f, mediaOut: tOut }, { id: rightId, mediaIn: tIn, mediaOut: f }]
      : [{ id: box.id, mediaIn: tIn, mediaOut: f }, { id: rightId, mediaIn: f, mediaOut: tOut }]]]),
  });
  return { leftIndex: index, rightIndex: index + 1, leftId: box.id, rightId };
}

// Branch / Continue from Frame: snaps `clipLocalFrame` down to an exact zero-VAE-reencode carry end
// (17k + 5 in saved-run space), trims clip `index` to that frame, and inserts a continuing clip (`cut: false`)
// right after it. Optionally archives the cut tail as an independent cut clip (`archiveTail: true`).
export function branchFromFrame(state, index, clipLocalFrame, contextFrames = 39, options = {}) {
  const { archiveTail = false, activeTakeCreated = null, exact = false, patchCreatedById = null, frames = null, rippleMarkers } = options ?? {};
  const box = state?.boxes?.[index];
  if (!box) throw new Error(`Clip ${index + 1} not found.`);
  const rendered = renderedFrames(state, index);
  const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
  const retimed = isClipRetimed(box);
  const rev = clipReverse(box);
  const spd = clipSpeed(box);
  const rawFrame = Math.round(Number(clipLocalFrame));
  if (!Number.isInteger(rawFrame) || (rev ? (rawFrame < tIn || rawFrame >= tOut) : (rawFrame <= tIn || rawFrame > tOut))) {
    throw new Error(
      rev
        ? `Branch frame ${clipLocalFrame} must lie inside [${tIn}, ${tOut}).`
        : `Branch frame ${clipLocalFrame} must lie inside (${tIn}, ${tOut}].`,
    );
  }
  const beforeMarkers = captureMarkersBefore(state, rippleMarkers);

  const ctx = Number.isInteger(contextFrames) && contextFrames >= 0 ? contextFrames : 0;
  const savedCtx = isFresh(state, index) ? 0 : ctx;
  let branchFrame = rawFrame;
  if (!exact && !retimed) {
    const fL = savedCtx + rawFrame;
    if (fL >= GRID_BASE) {
      const snappedL = Math.floor((fL - GRID_BASE) / GRID) * GRID + GRID_BASE;
      const candidate = snappedL - savedCtx;
      if (candidate > tIn && candidate <= tOut) branchFrame = candidate;
    }
  }

  const oldVisibleEnd = tracks.enabled(state) ? box.start + visibleFrames(state, index) : 0;
  const pinnedTake = (typeof activeTakeCreated === 'string' && activeTakeCreated.trim())
    ? activeTakeCreated
    : (typeof box.source_take === 'string' && box.source_take.trim() ? box.source_take : null);
  const pinnedAudioTake = typeof box.audio_source_take === 'string' && box.audio_source_take.trim()
    ? box.audio_source_take
    : null;

  const hasTail = rev ? (branchFrame > tIn) : (branchFrame < tOut);
  let tailPatches = [];
  if (archiveTail && hasTail && box.patches?.length) {
    const existingIds = new Set(box.patches.map((p) => p.id));
    const split = splitPatchesAt(state, box.patches, branchFrame, patchCreatedById);
    const chosen = rev ? split.left : split.right;
    const allocated = new Set(chosen.map((p) => p.id));
    tailPatches = chosen.map((patch) => {
      if (!existingIds.has(patch.id)) return patch;
      const copy = structuredClone(patch);
      const nextId = newPatchId(state, allocated);
      allocated.add(nextId);
      copy.id = nextId;
      copy.source_take = patch.source_take ?? lookupPatchCreated(patchCreatedById, patch.id) ?? null;
      delete copy.active_take;
      return copy;
    });
  }

  if (rev) {
    setTrimFields(box, branchFrame, tOut, rendered);
  } else {
    setTrimFields(box, tIn, branchFrame, rendered);
  }

  const branchFrames = frames != null
    ? snapFrames(frames, false, ctx, maxFrames(state))
    : defaultFrames(false, ctx);
  const branchId = newId(state);
  const keptVis = visibleFrames(state, index);
  const branchStart = tracks.enabled(state) ? box.start + keptVis : undefined;
  const branchBox = {
    ...(tracks.enabled(state) ? { track: box.track, start: branchStart } : {}),
    id: branchId,
    frames: branchFrames,
    prompt: '',
    seed: newSeed(),
    cut: false,
    first: '',
    last: '',
    memory: box.memory ?? (state.bible ? 'cast' : 'scene'),
  };

  let tailBox = null;
  let tailVis = 0;
  if (archiveTail && hasTail) {
    const tailId = newId({ ...state, boxes: [...state.boxes, branchBox] });
    const tailExact = Boolean(box.exact || rendered !== playedFrames(rendered, false, true));
    tailBox = {
      ...(tracks.enabled(state) ? { track: box.track, start: branchStart + branchFrames } : {}),
      id: tailId,
      frames: rendered,
      ...cloneClipMeta(box),
      cut: true,
      ...(tailExact ? { exact: true } : {}),
      ...(pinnedTake ? { source_take: pinnedTake } : {}),
      ...(pinnedAudioTake ? { audio_source_take: pinnedAudioTake } : {}),
      source_box: box.source_box ?? box.id,
      ...(tailPatches.length ? { patches: tailPatches } : {}),
    };
    if (rev) {
      setTrimFields(tailBox, tIn, branchFrame, rendered);
      tailVis = retimedFrames(branchFrame - tIn, spd);
    } else {
      setTrimFields(tailBox, branchFrame, tOut, rendered);
      tailVis = retimedFrames(tOut - branchFrame, spd);
    }
  }

  if (tracks.enabled(state)) {
    const insertedEnd = branchStart + branchFrames + tailVis;
    const later = state.boxes.filter((b) => b.track === box.track && b.id !== box.id && b.start >= oldVisibleEnd);
    const minLater = later.length ? Math.min(...later.map((b) => b.start)) : Infinity;
    if (insertedEnd > minLater) {
      shiftTrackClips(state, box.track, oldVisibleEnd, insertedEnd - minLater, new Set([box.id]));
    }
  }

  if (tailBox) {
    const splitWindowSec = (!rev && spd === DEFAULT_CLIP_SPEED ? branchFrame : keptVis) / FPS;
    splitWindows(state, box.id, box.id, tailBox.id, splitWindowSec, { preserveOffset: true });
    state.boxes.splice(index + 1, 0, branchBox, tailBox);
  } else state.boxes.splice(index + 1, 0, branchBox);
  if (tracks.enabled(state)) {
    tracks.reconcileOverlapSwitches(state, { duration: (_, i) => visibleFrames(state, i) });
  }
  clearNonLastLoop(state);
  autoReconcileMarkers(state, beforeMarkers, {
    ...(typeof rippleMarkers === 'boolean' ? { ripple: rippleMarkers } : {}),
    ...(tailBox ? {
      splitRanges: new Map([[box.id, rev
        ? [
          { id: box.id, mediaIn: branchFrame, mediaOut: tOut },
          { id: tailBox.id, mediaIn: tIn, mediaOut: branchFrame },
        ]
        : [
          { id: box.id, mediaIn: tIn, mediaOut: branchFrame },
          { id: tailBox.id, mediaIn: branchFrame, mediaOut: tOut },
        ]]]),
    } : {}),
  });

  return {
    branchIndex: index + 1,
    branchId,
    branchFrame,
    ...(tailBox ? { archivedTailIndex: index + 2, archivedTailId: tailBox.id } : {}),
  };
}

// Insert a lightweight CPU freeze-frame hold clip at `clipLocalFrame` (splitting mid-clip if needed).
export function insertFreezeFrame(state, index, clipLocalFrame, activeTakeCreated, frames = FPS, options = {}) {
  const box = state?.boxes?.[index];
  if (!box) throw new Error(`Clip ${index + 1} not found.`);
  const pinnedTake = (typeof activeTakeCreated === 'string' && activeTakeCreated.trim())
    ? activeTakeCreated
    : (typeof box.source_take === 'string' && box.source_take.trim()
      ? box.source_take
      : (typeof box.freeze?.source_take === 'string' && box.freeze.source_take.trim() ? box.freeze.source_take : null));
  if (!pinnedTake) throw new Error('Freeze frame requires a rendered take (source_take).');

  const rendered = renderedFrames(state, index);
  const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
  const f = Math.round(Number(clipLocalFrame));
  if (!Number.isInteger(f) || f < tIn || f > tOut) {
    throw new Error(`Freeze frame ${clipLocalFrame} must lie inside [${tIn}, ${tOut}].`);
  }
  const beforeMarkers = captureMarkersBefore(state, options?.rippleMarkers);
  const rippleOpt = typeof options?.rippleMarkers === 'boolean' ? { ripple: options.rippleMarkers } : {};
  const holdFrames = Math.max(1, Math.round(Number(frames ?? FPS) || FPS));
  const sourceFrame = box.freeze && Number.isInteger(box.freeze.source_frame)
    ? box.freeze.source_frame
    : Math.min(tOut - 1, Math.max(tIn, f));
  const rootSourceBox = box.source_box ?? box.id;

  const makeFreezeBox = (start) => ({
    ...(tracks.enabled(state) ? { track: box.track, start } : {}),
    id: newId(state),
    frames: holdFrames,
    exact: true,
    prompt: box.prompt || '',
    seed: newSeed(),
    cut: true,
    first: '',
    last: '',
    memory: 'off',
    freeze: { source_take: pinnedTake, source_frame: sourceFrame, frames: holdFrames },
    source_box: rootSourceBox,
  });

  const rev = !box.freeze && clipReverse(box);
  const context = options?.context != null && options.context !== '' && Number.isFinite(Number(options.context))
    ? Number(options.context)
    : 39;
  const stripIncomingSeams = (boxId) => {
    if (Array.isArray(state.bridges)) {
      state.bridges = state.bridges.filter((bridge) => bridge?.before !== boxId);
    }
    if (Array.isArray(state.cut_transitions)) {
      state.cut_transitions = state.cut_transitions.filter((tr) => tr?.before !== boxId);
    }
  };
  // Preserve pre-freeze played length when converting a continuing clip to a cut after a freeze hold.
  // Intentionally leaves any downstream continuing follower (`B -> C(cut:false)`) untouched rather than
  // cascading cuts or resizing `B`; existing `drop_conflict` / `carry_conflict` blockers surface the quick-fix choice.
  const preservePlayedLengthAsCut = (target, wasFresh) => {
    if (!target || target.freeze || target.imported === true || target.frames == null) return;
    const played = playedFrames(target.frames, target.exact, wasFresh);
    target.frames = played;
    if (played !== playedFrames(played, false, true)) target.exact = true;
  };
  if (f > tIn && f < tOut) {
    const split = withSuppressedMarkerReconcile(state, () => splitClipAt(state, index, f, pinnedTake, options?.patchCreatedById ?? null));
    const freezeStart = tracks.enabled(state) ? box.start + visibleFrames(state, index) : undefined;
    const freezeBox = makeFreezeBox(freezeStart);
    if (tracks.enabled(state)) {
      shiftTrackClips(state, box.track, freezeStart, holdFrames, new Set([box.id]));
    }
    state.boxes.splice(index + 1, 0, freezeBox);
    normalize(state, context);
    autoReconcileMarkers(state, beforeMarkers, {
      ...rippleOpt,
      splitRanges: new Map([[box.id, rev
        ? [
          { id: box.id, mediaIn: f, mediaOut: tOut },
          { id: split.rightId, mediaIn: tIn, mediaOut: f },
        ]
        : [
          { id: box.id, mediaIn: tIn, mediaOut: f },
          { id: split.rightId, mediaIn: f, mediaOut: tOut },
        ]]]),
    });
    return {
      freezeIndex: index + 1,
      freezeId: freezeBox.id,
      split: true,
      leftIndex: index,
      rightIndex: index + 2,
      rightId: split.rightId,
    };
  }

  const atTimelineStart = rev ? (f === tOut) : (f === tIn);
  if (atTimelineStart) {
    const wasCut = !!box.cut;
    const wasFresh = isFresh(state, index);
    const wasSceneStart = index === 0 && !box.new_scene && box.join?.kind !== 'new_scene';
    const freezeStart = tracks.enabled(state) ? box.start : undefined;
    const freezeBox = makeFreezeBox(freezeStart);
    if (tracks.enabled(state)) {
      shiftTrackClips(state, box.track, freezeStart, holdFrames);
    }
    state.boxes.splice(index, 0, freezeBox);
    if (wasSceneStart) {
      for (const anchor of state.continuity?.anchors ?? []) {
        if (anchor?.scene === box.id) anchor.scene = freezeBox.id;
      }
    }
    if (wasCut) {
      for (const bridge of state.bridges ?? []) {
        if (bridge?.before === box.id) bridge.before = freezeBox.id;
      }
      for (const tr of state.cut_transitions ?? []) {
        if (tr?.before === box.id) tr.before = freezeBox.id;
      }
    } else {
      stripIncomingSeams(box.id);
      preservePlayedLengthAsCut(box, wasFresh);
    }
    box.cut = true;
    normalize(state, context);
    autoReconcileMarkers(state, beforeMarkers, rippleOpt);
    return { freezeIndex: index, freezeId: freezeBox.id, split: false };
  }

  const followerIndex = tracks.followingIndex(state, index, (_, i) => visibleFrames(state, i));
  const follower = followerIndex !== null ? state.boxes[followerIndex] : null;
  const followerWasFresh = followerIndex !== null ? isFresh(state, followerIndex) : false;
  const freezeStart = tracks.enabled(state) ? box.start + visibleFrames(state, index) : undefined;
  const freezeBox = makeFreezeBox(freezeStart);
  if (tracks.enabled(state)) {
    shiftTrackClips(state, box.track, freezeStart, holdFrames, new Set([box.id]));
  }
  state.boxes.splice(index + 1, 0, freezeBox);
  if (follower && !follower.cut) {
    stripIncomingSeams(follower.id);
    preservePlayedLengthAsCut(follower, followerWasFresh);
    follower.cut = true;
  }
  normalize(state, context);
  autoReconcileMarkers(state, beforeMarkers, rippleOpt);
  return { freezeIndex: index + 1, freezeId: freezeBox.id, split: false };
}

// Add a patch to box `boxIndex`. Checks non-overlapping active invariant (or bypasses overlapping if requested).
// Returns the created patch's id string.
export function addPatch(state, boxIndex, patch, options = {}) {
  const box = state?.boxes?.[boxIndex];
  if (!box) throw new Error(`Clip ${boxIndex + 1} not found.`);
  if (!record(patch)) throw new Error('Patch must be an object.');
  const rendered = renderedFrames(state, boxIndex);
  const bypassOverlapping = Boolean(options?.bypassOverlapping ?? patch.bypassOverlapping);
  const id = typeof patch.id === 'string' && patch.id.trim() ? patch.id.trim() : newPatchId(state);
  if ((box.patches ?? []).some((p) => p.id === id)) {
    throw new Error(`Duplicate patch id '${id}'.`);
  }
  const kind = patch.kind ?? 'ai_chunk';
  const isAiSeeded = kind === 'ai_chunk' || kind === 'keyframe_chunk' || patch.audio_mode === 'ai_audio_only';
  const candidate = normalizePatchRecord({
    ...patch,
    id,
    kind,
    seed: patch.seed !== undefined ? patch.seed : (isAiSeeded ? newSeed() : null),
    seed_mode: patch.seed_mode !== undefined ? patch.seed_mode : (isAiSeeded ? 'randomize' : null),
  }, { defaultFadeOut: true, strict: true, limit: rendered });

  if (!candidate.bypass) {
    const conflicts = overlappingActivePatches(box, candidate);
    if (conflicts.length) {
      if (bypassOverlapping) {
        for (const conflict of conflicts) conflict.bypass = true;
      } else {
        const channels = conflictingPatchChannels(candidate, conflicts[0]);
        const err = new Error(
          `Active patch '${id}' [${candidate.in_frame}, ${candidate.out_frame}) overlaps active patch `
          + `'${conflicts[0].id}' [${conflicts[0].in_frame}, ${conflicts[0].out_frame}) on the ${channels.join(' and ')} channel.`,
        );
        err.conflicts = conflicts.map((c) => c.id);
        err.channels = channels;
        throw err;
      }
    }
  }
  box.patches ??= [];
  box.patches.push(candidate);
  return candidate.id;
}

// Update fields on patch `patchId` of box `boxIndex`, validating bounds, non-overlap, and stripping `active_take`.
export function updatePatch(state, boxIndex, patchId, updates, options = {}) {
  const box = state?.boxes?.[boxIndex];
  if (!box) throw new Error(`Clip ${boxIndex + 1} not found.`);
  const patchIdx = (box.patches ?? []).findIndex((p) => p.id === patchId);
  if (patchIdx < 0) throw new Error(`Patch '${patchId}' not found on clip ${boxIndex + 1}.`);
  if (!record(updates)) throw new Error('Patch updates must be an object.');

  const current = box.patches[patchIdx];
  const rendered = renderedFrames(state, boxIndex);
  const bypassOverlapping = Boolean(options?.bypassOverlapping ?? updates.bypassOverlapping);
  const { id: _ignoreId, active_take: _stripActive, bypassOverlapping: _stripOpt, ...rest } = updates;
  const merged = { ...current, ...rest, id: current.id };
  if (Object.hasOwn(rest, 'guide_image') && !Object.hasOwn(rest, 'keyframe_image')) {
    merged.keyframe_image = rest.guide_image;
    delete merged.guide_image;
  }
  // Keep legacy single-anchor updates (guide_frame / keyframe_image) synchronized with keyframe_guides.
  if (merged.kind === 'keyframe_chunk' && !Object.hasOwn(rest, 'keyframe_guides')) {
    const hasLegacyGuideUpdate = Object.hasOwn(rest, 'guide_frame')
      || Object.hasOwn(rest, 'keyframe_image')
      || Object.hasOwn(rest, 'guide_image');
    const hasSpanUpdate = Object.hasOwn(rest, 'in_frame') || Object.hasOwn(rest, 'out_frame');
    if (Array.isArray(merged.keyframe_guides)) {
      let nextGuides = structuredClone(merged.keyframe_guides);
      if (hasLegacyGuideUpdate) {
        const lo = Number.isFinite(Number(merged.in_frame)) ? Math.round(Number(merged.in_frame)) : 0;
        const hi = Number.isFinite(Number(merged.out_frame)) ? Math.max(lo, Math.round(Number(merged.out_frame)) - 1) : lo;
        const clampedGuide = Object.hasOwn(rest, 'guide_frame')
          ? Math.max(lo, Math.min(hi, Math.round(Number(rest.guide_frame) || lo)))
          : (nextGuides[0]?.frame ?? lo);
        if (!nextGuides.length) {
          nextGuides.push({
            frame: clampedGuide,
            image: merged.keyframe_image ? structuredClone(merged.keyframe_image) : null,
            retouch_prompt: '',
          });
        } else {
          if (Object.hasOwn(rest, 'guide_frame')) nextGuides[0].frame = clampedGuide;
          if (Object.hasOwn(rest, 'keyframe_image') || Object.hasOwn(rest, 'guide_image')) {
            nextGuides[0].image = merged.keyframe_image ? structuredClone(merged.keyframe_image) : null;
          }
        }
      }
      if (hasSpanUpdate) {
        const nextIn = Number.isFinite(Number(merged.in_frame)) ? Math.round(Number(merged.in_frame)) : 0;
        const nextOut = Number.isFinite(Number(merged.out_frame)) ? Math.round(Number(merged.out_frame)) : nextIn + 1;
        nextGuides = nextGuides.filter((g) => record(g) && Number.isInteger(g.frame) && g.frame >= nextIn && g.frame < nextOut);
      }
      merged.keyframe_guides = nextGuides;
    }
  }
  // When trimming/moving a patch span without explicitly replacing spatial_mask, rebase keyframes to [in_frame, out_frame).
  if ((Object.hasOwn(rest, 'in_frame') || Object.hasOwn(rest, 'out_frame'))
      && !Object.hasOwn(rest, 'spatial_mask')
      && record(merged.spatial_mask)
      && Array.isArray(merged.spatial_mask.keyframes)
      && merged.spatial_mask.keyframes.length) {
    const rawIn = merged.in_frame;
    const rawOut = merged.out_frame;
    const nextIn = typeof rawIn === 'boolean' || rawIn == null ? NaN : Number(rawIn);
    const nextOut = typeof rawOut === 'boolean' || rawOut == null ? NaN : Number(rawOut);
    if (Number.isInteger(nextIn) && Number.isInteger(nextOut) && nextIn >= 0 && nextOut > nextIn) {
      rebaseSpatialMaskKeyframes(merged, nextIn, nextOut, 0);
    }
  }
  // When trimming/moving a patch span without explicitly replacing visual_boxes, rebase keyframes to [in_frame, out_frame).
  if ((Object.hasOwn(rest, 'in_frame') || Object.hasOwn(rest, 'out_frame'))
      && !Object.hasOwn(rest, 'visual_boxes')
      && Array.isArray(merged.visual_boxes)
      && merged.visual_boxes.length) {
    const rawIn = merged.in_frame;
    const rawOut = merged.out_frame;
    const nextIn = typeof rawIn === 'boolean' || rawIn == null ? NaN : Number(rawIn);
    const nextOut = typeof rawOut === 'boolean' || rawOut == null ? NaN : Number(rawOut);
    if (Number.isInteger(nextIn) && Number.isInteger(nextOut) && nextIn >= 0 && nextOut > nextIn) {
      rebaseVisualBoxes(merged, nextIn, nextOut, 0);
    }
  }
  // If switching kind without specifying audio_mode, preserve valid modes for the target kind (e.g. ai_chunk <-> keyframe_chunk).
  if (rest.kind && rest.kind !== current.kind && !Object.hasOwn(rest, 'audio_mode')) {
    const validForNext = rest.kind === 'audio_patch'
      ? AUDIO_PATCH_MODES.includes(merged.audio_mode)
      : rest.kind === 'take'
        ? false
        : VISUAL_AUDIO_MODES.includes(merged.audio_mode);
    if (!validForNext) delete merged.audio_mode;
  }
  const nextIsAi = merged.kind === 'ai_chunk' || merged.kind === 'keyframe_chunk' || merged.audio_mode === 'ai_audio_only';
  if (nextIsAi) {
    if (merged.seed == null) merged.seed = newSeed();
    if (merged.seed_mode == null) merged.seed_mode = 'randomize';
  }
  const candidate = normalizePatchRecord(merged, { defaultFadeOut: false, strict: true, limit: rendered });

  if (!candidate.bypass) {
    const conflicts = overlappingActivePatches(box, candidate, patchId);
    if (conflicts.length) {
      if (bypassOverlapping) {
        for (const conflict of conflicts) conflict.bypass = true;
      } else {
        const channels = conflictingPatchChannels(candidate, conflicts[0]);
        const err = new Error(
          `Active patch '${patchId}' [${candidate.in_frame}, ${candidate.out_frame}) overlaps active patch `
          + `'${conflicts[0].id}' [${conflicts[0].in_frame}, ${conflicts[0].out_frame}) on the ${channels.join(' and ')} channel.`,
        );
        err.conflicts = conflicts.map((c) => c.id);
        err.channels = channels;
        throw err;
      }
    }
  }
  box.patches[patchIdx] = candidate;
  return candidate;
}

// Toggle `patch.bypass`. Un-bypassing automatically sets `bypass: true` on any overlapping active patches
// that conflict on a modified channel (video or audio); overlapping `spatial_mask` video patches are not
// auto-bypassed unless they conflict on audio.
export function togglePatchBypass(state, boxIndex, patchId, forceBypass) {
  const box = state?.boxes?.[boxIndex];
  if (!box) throw new Error(`Clip ${boxIndex + 1} not found.`);
  const patch = (box.patches ?? []).find((p) => p.id === patchId);
  if (!patch) throw new Error(`Patch '${patchId}' not found on clip ${boxIndex + 1}.`);
  const nextBypass = typeof forceBypass === 'boolean' ? forceBypass : !patch.bypass;
  const autoBypassed = [];
  if (!nextBypass) {
    for (const other of box.patches) {
      if (other.id !== patchId && !other.bypass && patchesOverlap(patch, other)) {
        other.bypass = true;
        autoBypassed.push(other.id);
      }
    }
  }
  patch.bypass = nextBypass;
  return { id: patchId, bypass: nextBypass, autoBypassed };
}

// Remove patch `patchId` from box `boxIndex`, cleaning up empty `box.patches`.
export function removePatch(state, boxIndex, patchId) {
  const box = state?.boxes?.[boxIndex];
  if (!box?.patches?.length) return false;
  const idx = box.patches.findIndex((p) => p.id === patchId);
  if (idx < 0) return false;
  box.patches.splice(idx, 1);
  if (!box.patches.length) delete box.patches;
  return true;
}

// Evaluate whether a patch can be promoted into a standalone clip.
export function patchPromotionEligibility(patch, { patchCreated = null, patchCreatedById = null } = {}) {
  if (!patch || typeof patch !== 'object') {
    return { eligible: false, code: 'missing', reason: 'Select a patch before promoting it to a standalone clip.', take: null };
  }
  if (patch.kind === 'audio_patch') {
    return {
      eligible: false,
      code: 'audio_patch',
      reason: 'Audio-only patches cannot be promoted to a standalone video clip.',
      take: null,
    };
  }
  if (patch.spatial_mask != null) {
    return {
      eligible: false,
      code: 'spatial_mask',
      reason: 'Patches with a spatial mask cannot be promoted directly. Flatten the clip first or clear the spatial mask.',
      take: null,
    };
  }
  const take = (typeof patch.source_take === 'string' && patch.source_take.trim() ? patch.source_take : null)
    || (typeof patchCreated === 'string' && patchCreated.trim() ? patchCreated : null)
    || lookupPatchCreated(patchCreatedById, patch.id);
  if (!take) {
    return {
      eligible: false,
      code: 'unrendered',
      reason: 'Render the patch first before promoting it to a standalone clip.',
      take: null,
    };
  }
  return { eligible: true, code: null, reason: '', take };
}

// Promote a rendered/take patch to a standalone clip, splitting host clip cleanly around [in_frame, out_frame).
export function promotePatchToClip(state, boxIndex, patchId, baseCreated = null, patchCreated = null, patchCreatedById = null) {
  const box = state?.boxes?.[boxIndex];
  if (!box) throw new Error(`Clip ${boxIndex + 1} not found.`);
  const patch = (box.patches ?? []).find((p) => p.id === patchId);
  if (!patch) throw new Error(`Patch '${patchId}' not found on clip ${boxIndex + 1}.`);
  const eligibility = patchPromotionEligibility(patch, { patchCreated, patchCreatedById });
  if (!eligibility.eligible) throw new Error(eligibility.reason);

  const rendered = renderedFrames(state, boxIndex);
  const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
  const sIn = Math.max(tIn, patch.in_frame);
  const sOut = Math.min(tOut, patch.out_frame);
  if (sIn >= sOut) throw new Error(`Patch '${patchId}' lies outside the visible span of clip ${boxIndex + 1}.`);

  const middleTake = eligibility.take;
  const baseTake = (typeof baseCreated === 'string' && baseCreated.trim())
    ? baseCreated
    : (typeof box.source_take === 'string' && box.source_take.trim() ? box.source_take : null);
  const existingAudioTake = typeof box.audio_source_take === 'string' && box.audio_source_take.trim()
    ? box.audio_source_take
    : null;
  const originalAudioTake = existingAudioTake || baseTake;
  const isVisualPatch = patch.kind === 'ai_chunk' || patch.kind === 'keyframe_chunk';
  const rawAudioMode = patch.audio_mode === 'preserve_source' ? 'keep_original' : patch.audio_mode;
  const effectiveAudioMode = rawAudioMode ?? (isVisualPatch ? 'keep_original' : (patch.kind === 'take' ? 'regenerate' : 'mute'));
  const keepOriginalAudio = effectiveAudioMode === 'keep_original' && Boolean(originalAudioTake);

  const others = (box.patches ?? []).filter((p) => p.id !== patchId);
  const hasBefore = sIn > tIn;
  const hasAfter = sOut < tOut;
  const origStart = tracks.enabled(state) ? box.start : undefined;

  if (!hasBefore && !hasAfter) {
    box.source_take = middleTake;
    if (keepOriginalAudio) box.audio_source_take = originalAudioTake;
    else delete box.audio_source_take;
    if (patch.prompt) box.prompt = patch.prompt;
    delete box.prompt_spec;
    if (others.length) box.patches = others;
    else delete box.patches;
    return { promotedIndex: boxIndex, promotedId: box.id, indices: [boxIndex] };
  }

  const wasLoopedLast = isLoopClosing(state, boxIndex);
  const rootSourceBox = box.source_box ?? box.id;
  const freshExact = Boolean(box.exact || rendered !== playedFrames(rendered, false, true));
  const rev = clipReverse(box);
  const spd = clipSpeed(box);
  const hasFirst = rev ? hasAfter : hasBefore;
  const hasLast = rev ? hasBefore : hasAfter;
  const firstSrcIn = rev ? sOut : tIn;
  const firstSrcOut = rev ? tOut : sIn;
  const lastSrcIn = rev ? tIn : sOut;
  const lastSrcOut = rev ? sIn : tOut;
  const firstVis = hasFirst ? retimedFrames(firstSrcOut - firstSrcIn, spd) : 0;
  const midVis = retimedFrames(sOut - sIn, spd);
  const isUntimedForward = !rev && spd === DEFAULT_CLIP_SPEED;

  const makeMiddle = (cutFlag, middlePatches = [], startOffset = firstVis) => {
    const midFresh = cutFlag || isFresh(state, boxIndex);
    const midExact = Boolean(box.exact || rendered !== playedFrames(rendered, false, midFresh));
    const mid = {
      ...(tracks.enabled(state) ? { track: box.track, start: origStart + startOffset } : {}),
      id: newId(state),
      frames: rendered,
      ...cloneClipMeta(box),
      prompt: patch.prompt || box.prompt,
      seed: patch.seed ?? box.seed,
      cut: cutFlag,
      ...(midExact ? { exact: true } : {}),
      source_take: middleTake,
      ...(keepOriginalAudio ? { audio_source_take: originalAudioTake } : {}),
      source_box: rootSourceBox,
      ...(middlePatches.length ? { patches: middlePatches } : {}),
    };
    delete mid.prompt_spec;
    setTrimFields(mid, sIn, sOut, rendered);
    return mid;
  };

  if (hasFirst && hasLast) {
    if (!baseTake) throw new Error('Base clip take id is required to split the trailing half on promotion.');
    const allocated = new Set();
    const splitIn = splitPatchesAt(state, others, sIn, patchCreatedById, allocated);
    const splitOut = splitPatchesAt(state, splitIn.right, sOut, patchCreatedById, allocated);
    const firstPatches = rev ? splitOut.right : splitIn.left;
    const lastPatches = rev ? splitIn.left : splitOut.right;
    const middleBox = makeMiddle(true, splitOut.left, firstVis);
    const afterId = newId({ ...state, boxes: [...state.boxes, middleBox] });
    const afterBox = {
      ...(tracks.enabled(state) ? { track: box.track, start: origStart + firstVis + midVis } : {}),
      id: afterId,
      frames: rendered,
      ...cloneClipMeta(box),
      cut: true,
      ...(freshExact ? { exact: true } : {}),
      ...(wasLoopedLast ? { loop_to_start: true } : {}),
      source_take: baseTake,
      ...(existingAudioTake ? { audio_source_take: existingAudioTake } : {}),
      source_box: rootSourceBox,
      ...(lastPatches.length ? { patches: lastPatches } : {}),
    };
    if (wasLoopedLast) delete box.loop_to_start;
    setTrimFields(box, firstSrcIn, firstSrcOut, rendered);
    setTrimFields(afterBox, lastSrcIn, lastSrcOut, rendered);
    if (firstPatches.length) box.patches = firstPatches;
    else delete box.patches;
    const split1Sec = (isUntimedForward ? sIn : firstVis) / FPS;
    const split2Sec = (isUntimedForward ? sOut : (firstVis + midVis)) / FPS;
    splitWindows(state, box.id, box.id, middleBox.id, split1Sec, { preserveOffset: true });
    splitWindows(state, middleBox.id, middleBox.id, afterBox.id, split2Sec, { preserveOffset: true });
    state.boxes.splice(boxIndex + 1, 0, middleBox, afterBox);
    if (tracks.enabled(state)) {
      tracks.retargetSplitOverlapSwitches(state, box.id, [box.id, middleBox.id, afterBox.id], { duration: (_, i) => visibleFrames(state, i) });
      tracks.resolveOverlaps(state, { trackId: box.track, duration: (_, i) => visibleFrames(state, i) });
      tracks.reconcileOverlapSwitches(state, { duration: (_, i) => visibleFrames(state, i) });
    }
    clearNonLastLoop(state);
    return { promotedIndex: boxIndex + 1, promotedId: middleBox.id, indices: [boxIndex, boxIndex + 1, boxIndex + 2] };
  }

  if (hasFirst) {
    const splitBoundary = rev ? sOut : sIn;
    const split = splitPatchesAt(state, others, splitBoundary, patchCreatedById);
    const firstPatches = rev ? split.right : split.left;
    const middlePatches = rev ? split.left : split.right;
    const middleBox = makeMiddle(true, middlePatches, firstVis);
    if (wasLoopedLast) {
      delete box.loop_to_start;
      middleBox.loop_to_start = true;
    }
    setTrimFields(box, firstSrcIn, firstSrcOut, rendered);
    if (firstPatches.length) box.patches = firstPatches;
    else delete box.patches;
    const splitSec = (isUntimedForward ? sIn : firstVis) / FPS;
    splitWindows(state, box.id, box.id, middleBox.id, splitSec, { preserveOffset: true });
    state.boxes.splice(boxIndex + 1, 0, middleBox);
    if (tracks.enabled(state)) {
      tracks.retargetSplitOverlapSwitches(state, box.id, [box.id, middleBox.id], { duration: (_, i) => visibleFrames(state, i) });
      tracks.resolveOverlaps(state, { trackId: box.track, duration: (_, i) => visibleFrames(state, i) });
      tracks.reconcileOverlapSwitches(state, { duration: (_, i) => visibleFrames(state, i) });
    }
    clearNonLastLoop(state);
    return { promotedIndex: boxIndex + 1, promotedId: middleBox.id, indices: [boxIndex, boxIndex + 1] };
  }

  // Only trailing piece exists: insert Middle at boxIndex and keep original box as trailing at boxIndex + 1.
  const splitBoundary = rev ? sIn : sOut;
  const split = splitPatchesAt(state, others, splitBoundary, patchCreatedById);
  const middlePatches = rev ? split.right : split.left;
  const lastPatches = rev ? split.left : split.right;
  const middleBox = makeMiddle(!!box.cut, middlePatches, 0);
  if (box.cut && box.new_scene) middleBox.new_scene = true;
  box.frames = rendered;
  box.cut = true;
  if (freshExact) box.exact = true;
  delete box.new_scene;
  setTrimFields(box, lastSrcIn, lastSrcOut, rendered);
  if (tracks.enabled(state)) box.start = origStart + midVis;
  if (lastPatches.length) box.patches = lastPatches;
  else delete box.patches;
  const splitSec = (isUntimedForward ? sOut : midVis) / FPS;
  splitWindows(state, box.id, middleBox.id, box.id, splitSec, { preserveOffset: true });
  for (const bridge of state.bridges ?? []) {
    if (bridge?.before === box.id) bridge.before = middleBox.id;
  }
  for (const tr of state.cut_transitions ?? []) {
    if (tr?.before === box.id) tr.before = middleBox.id;
  }
  state.boxes.splice(boxIndex, 0, middleBox);
  if (tracks.enabled(state)) {
    tracks.retargetSplitOverlapSwitches(state, box.id, [middleBox.id, box.id], { duration: (_, i) => visibleFrames(state, i) });
    tracks.resolveOverlaps(state, { trackId: box.track, duration: (_, i) => visibleFrames(state, i) });
    tracks.reconcileOverlapSwitches(state, { duration: (_, i) => visibleFrames(state, i) });
  }
  clearNonLastLoop(state);
  return { promotedIndex: boxIndex, promotedId: middleBox.id, indices: [boxIndex, boxIndex + 1] };
}

// Timeline markers (`state.markers[]`), kept sorted by frame.
export function addMarker(state, frame, label = '', color = DEFAULT_MARKER_COLOR, notes = '') {
  const cleanNotes = typeof notes === 'string' ? notes.trim() : '';
  const marker = {
    id: newMarkerId(state),
    frame: Math.max(0, Math.round(Number(frame) || 0)),
    label: String(label ?? ''),
    color: typeof color === 'string' && color.trim() ? color.trim() : DEFAULT_MARKER_COLOR,
    ...(cleanNotes ? { notes: cleanNotes } : {}),
  };
  state.markers ??= [];
  state.markers.push(marker);
  state.markers.sort((a, b) => a.frame - b.frame);
  return marker;
}

export function updateMarker(state, id, patch = {}) {
  const marker = (state?.markers ?? []).find((m) => m.id === id);
  if (!marker) return null;
  if (patch.frame !== undefined && Number.isFinite(Number(patch.frame))) {
    marker.frame = Math.max(0, Math.round(Number(patch.frame)));
  }
  if (patch.label !== undefined) marker.label = String(patch.label ?? '');
  if (typeof patch.color === 'string' && patch.color.trim()) marker.color = patch.color.trim();
  if (patch.notes !== undefined) {
    const cleanNotes = typeof patch.notes === 'string' ? patch.notes.trim() : '';
    if (cleanNotes) marker.notes = cleanNotes;
    else delete marker.notes;
  }
  state.markers.sort((a, b) => a.frame - b.frame);
  return marker;
}

export function removeMarker(state, id) {
  if (!state?.markers?.length) return false;
  const idx = state.markers.findIndex((m) => m.id === id);
  if (idx < 0) return false;
  state.markers.splice(idx, 1);
  if (!state.markers.length) delete state.markers;
  return true;
}

// Non-serialized per-state ripple-markers preference (defaults to true) and suppression set for composite edits.
const _markerRipplePrefs = new WeakMap();
const _markerReconcileSuppressed = new WeakSet();

export function setMarkerRipple(state, enabled = true) {
  if (state && typeof state === 'object') _markerRipplePrefs.set(state, Boolean(enabled));
}

export function getMarkerRipple(state) {
  if (!state || typeof state !== 'object') return true;
  return _markerRipplePrefs.has(state) ? _markerRipplePrefs.get(state) : true;
}

export function withSuppressedMarkerReconcile(state, fn) {
  if (!state || typeof state !== 'object') return fn();
  const already = _markerReconcileSuppressed.has(state);
  if (!already) _markerReconcileSuppressed.add(state);
  try {
    return fn();
  } finally {
    if (!already) _markerReconcileSuppressed.delete(state);
  }
}

export function isMarkerReconcileSuppressed(state) {
  return Boolean(state && typeof state === 'object' && _markerReconcileSuppressed.has(state));
}

export function snapshotClipPlacements(state) {
  const duration = (_, i, ti) => visibleFrames(state, i, ti);
  const trackIndex = tracks.buildIndex(state, duration);
  const raw = trackIndex.placements;
  const byId = new Map();
  const placements = raw.map((p, index) => {
    const box = state.boxes[index];
    const rendered = renderedFrames(state, index, trackIndex);
    const trimIn = Number.isInteger(box?.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const trimOut = Number.isInteger(box?.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
    const item = {
      id: p.id,
      track: p.track,
      start: p.start,
      end: p.end,
      visible: Math.max(0, p.end - p.start),
      trim_in: trimIn,
      trim_out: trimOut,
      rendered,
      speed: clipSpeed(box),
      reverse: clipReverse(box),
      index,
    };
    byId.set(item.id, item);
    return item;
  });
  const isTracks = trackIndex.enabled;
  const visibleSpans = isTracks ? tracks.visibleSpans(state, trackIndex) : null;
  const trackPriority = isTracks
    ? new Map((state.tracks ?? []).map((t, i) => [t.id, i]))
    : null;
  const total = totalFrames(state, trackIndex);
  return { placements, byId, isTracks, visibleSpans, trackPriority, total };
}

function captureMarkersBefore(state, rippleOverride = undefined) {
  if (!state?.markers?.length || _markerReconcileSuppressed.has(state)) return null;
  const ripple = typeof rippleOverride === 'boolean' ? rippleOverride : getMarkerRipple(state);
  if (!ripple) return null;
  return snapshotClipPlacements(state);
}

function autoReconcileMarkers(state, before, options = undefined) {
  if (!state?.markers?.length || _markerReconcileSuppressed.has(state)) return;
  if (!before) {
    clampMarkers(state);
    return;
  }
  reconcileMarkers(state, before, options);
}

export function clampMarkers(state) {
  if (!Array.isArray(state?.markers) || !state.markers.length) return [];
  const maxFrame = Math.max(0, totalFrames(state) - 1);
  for (const marker of state.markers) {
    const raw = Number.isFinite(Number(marker.frame)) ? Math.round(Number(marker.frame)) : 0;
    marker.frame = Math.max(0, Math.min(maxFrame, raw));
  }
  state.markers.sort((a, b) => a.frame - b.frame);
  return state.markers;
}

// Reconcile `state.markers` across a structural or duration clip edit by comparing pre-edit and post-edit
// clip placement snapshots. Preserves serialized `{ id, frame, label, color, notes? }` shape.
export function reconcileMarkers(state, beforeSnapshot, options = {}) {
  if (!Array.isArray(state?.markers) || !state.markers.length) return [];
  const ripple = typeof options?.ripple === 'boolean' ? options.ripple : getMarkerRipple(state);
  if (!ripple || !beforeSnapshot) {
    return clampMarkers(state);
  }

  const after = snapshotClipPlacements(state);
  const maxFrame = Math.max(0, after.total - 1);
  const splitRanges = options?.splitRanges instanceof Map ? options.splitRanges : null;
  const bakedTrimIds = options?.bakedTrimIds instanceof Set ? options.bakedTrimIds : null;

  const findSpanAt = (spans, frame) => {
    let lo = 0;
    let hi = spans.length - 1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      const s = spans[mid];
      if (frame < s.start) hi = mid - 1;
      else if (frame >= s.end) lo = mid + 1;
      else return s;
    }
    return null;
  };

  const ownerAt = (frame) => {
    if (beforeSnapshot.isTracks && Array.isArray(beforeSnapshot.visibleSpans)) {
      const span = findSpanAt(beforeSnapshot.visibleSpans, frame);
      return span?.id ? (beforeSnapshot.byId.get(span.id) ?? null) : null;
    }
    return findSpanAt(beforeSnapshot.placements, frame);
  };

  const placementOffsetToMedia = (p, offset) => {
    const spd = Number.isFinite(p?.speed) && p.speed > 0 ? p.speed : 1;
    const srcOff = spd === 1 ? offset : Math.floor(offset * spd + 0.5);
    return p?.reverse ? (p.trim_out - 1 - srcOff) : (p.trim_in + srcOff);
  };
  const mediaToPlacementOffset = (p, media, mediaIn = p.trim_in, mediaOut = p.trim_out) => {
    const spd = Number.isFinite(p?.speed) && p.speed > 0 ? p.speed : 1;
    const srcDist = p?.reverse ? (mediaOut - 1 - media) : (media - mediaIn);
    return spd === 1 ? srcDist : Math.floor(srcDist / spd + 0.5);
  };
  const pickSplitSeg = (segs, media) => (
    segs.find((s) => media >= s.mediaIn && media < s.mediaOut)
    ?? segs.reduce((best, s) => {
      const dist = media < s.mediaIn ? s.mediaIn - media : media - (s.mediaOut - 1);
      const bestDist = media < best.mediaIn ? best.mediaIn - media : media - (best.mediaOut - 1);
      return dist < bestDist ? s : best;
    }, segs[0])
  );

  const nextMarkers = [];
  for (const marker of state.markers) {
    const f = Number.isFinite(Number(marker.frame)) ? Math.max(0, Math.round(Number(marker.frame))) : 0;
    const oldP = ownerAt(f);
    if (!oldP) {
      marker.frame = Math.max(0, Math.min(maxFrame, Math.round(f)));
      nextMarkers.push(marker);
      continue;
    }

    const localOffset = f - oldP.start;
    const localMedia = placementOffsetToMedia(oldP, localOffset);

    const splitSegs = splitRanges?.get(oldP.id);
    if (splitSegs?.length) {
      const seg = pickSplitSeg(splitSegs, localMedia);
      const childP = seg ? after.byId.get(seg.id) : null;
      if (childP) {
        const targetOffset = mediaToPlacementOffset(childP, localMedia, seg.mediaIn, seg.mediaOut);
        const clampedOffset = childP.visible > 0
          ? Math.max(0, Math.min(childP.visible - 1, targetOffset))
          : 0;
        marker.frame = Math.max(0, Math.min(maxFrame, Math.round(childP.start + clampedOffset)));
        nextMarkers.push(marker);
      }
      continue;
    }

    let anchorOld = oldP;
    let newP = after.byId.get(oldP.id);
    if (!newP && beforeSnapshot.isTracks) {
      // Topmost cutaway clip was deleted: fall back to the highest-priority surviving clip
      // covering `f` (e.g. underlying v1 beneath a deleted v2 cutaway).
      const priority = beforeSnapshot.trackPriority;
      let best = null;
      let bestPri = -Infinity;
      for (const cand of beforeSnapshot.placements) {
        if (cand.id === oldP.id) continue;
        if (f < cand.start || f >= cand.end) continue;
        if (!after.byId.has(cand.id) && !splitRanges?.has(cand.id)) continue;
        const pri = priority?.get(cand.track) ?? -1;
        if (pri >= bestPri) {
          bestPri = pri;
          best = cand;
        }
      }
      if (best) {
        anchorOld = best;
        const fallbackSplit = splitRanges?.get(best.id);
        if (fallbackSplit?.length) {
          const fallbackMedia = placementOffsetToMedia(best, f - best.start);
          const seg = pickSplitSeg(fallbackSplit, fallbackMedia);
          const childP = seg ? after.byId.get(seg.id) : null;
          if (childP) {
            const targetOffset = mediaToPlacementOffset(childP, fallbackMedia, seg.mediaIn, seg.mediaOut);
            const clampedOffset = childP.visible > 0
              ? Math.max(0, Math.min(childP.visible - 1, targetOffset))
              : 0;
            marker.frame = Math.max(0, Math.min(maxFrame, Math.round(childP.start + clampedOffset)));
            nextMarkers.push(marker);
          }
          continue;
        }
        newP = after.byId.get(best.id);
      }
    }
    if (!newP) {
      // No surviving clip covered `f`: drop orphaned marker.
      continue;
    }

    const anchorOffset = f - anchorOld.start;
    const anchorMedia = placementOffsetToMedia(anchorOld, anchorOffset);
    const targetOffset = bakedTrimIds?.has(anchorOld.id)
      ? anchorOffset
      : mediaToPlacementOffset(newP, anchorMedia);
    const clampedOffset = newP.visible > 0
      ? Math.max(0, Math.min(newP.visible - 1, targetOffset))
      : 0;
    marker.frame = Math.max(0, Math.min(maxFrame, Math.round(newP.start + clampedOffset)));
    nextMarkers.push(marker);
  }

  nextMarkers.sort((a, b) => a.frame - b.frame);
  if (nextMarkers.length) state.markers = nextMarkers;
  else delete state.markers;
  return nextMarkers;
}

// Classify a global [inGlobalFrame, outGlobalFrame) range as within one clip, spanning one adjacent seam (i, i+1),
// or spanning multiple/non-adjacent clips.
export function classifyRangeSelection(state, inGlobalFrame, outGlobalFrame, { trackId = null } = {}) {
  if (!state?.boxes?.length || !Number.isFinite(inGlobalFrame) || !Number.isFinite(outGlobalFrame)) {
    return { kind: 'multi', indices: [], ids: [], inFrame: 0, outFrame: 0 };
  }
  const a = Math.round(Math.min(inGlobalFrame, outGlobalFrame));
  const b = Math.round(Math.max(inGlobalFrame, outGlobalFrame));
  if (b <= a) return { kind: 'multi', indices: [], ids: [], inFrame: a, outFrame: b };

  const duration = (box, i) => visibleFrames(state, i);
  const allSpans = tracks.placements(state, duration).map((p, index) => ({ ...p, index }));
  let candidates = allSpans.filter((p) => p.start < b && a < p.end);
  if (tracks.enabled(state) && trackId) {
    candidates = candidates.filter((p) => p.track === trackId);
  } else if (tracks.enabled(state) && new Set(candidates.map((p) => p.track)).size > 1) {
    const visible = tracks.visibleSpans(state, duration).filter((s) => s.id && s.start < b && a < s.end);
    const byId = new Map(allSpans.map((p) => [p.id, p]));
    const ordered = [];
    const seen = new Set();
    for (const s of visible) {
      if (seen.has(s.id)) continue;
      seen.add(s.id);
      const span = byId.get(s.id);
      if (span) ordered.push(span);
    }
    candidates = ordered;
  } else {
    candidates.sort((x, y) => x.start - y.start || x.index - y.index);
  }

  if (candidates.length === 1) {
    const hit = candidates[0];
    const box = state.boxes[hit.index];
    const rendered = renderedFrames(state, hit.index);
    const tIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    const tOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
    const mappedA = timelineOffsetToSourceFrame(state, hit.index, a - hit.start);
    const mappedB = timelineOffsetToSourceFrame(state, hit.index, b - hit.start);
    const rawLo = Math.min(mappedA, mappedB);
    const rawHi = Math.max(mappedA, mappedB);
    const localIn = Math.max(tIn, Math.min(tOut - 1, rawLo));
    const localOut = Math.max(localIn + 1, Math.min(tOut, rawHi));
    return { kind: 'clip', boxIndex: hit.index, boxId: hit.id, inFrame: a, outFrame: b, localIn, localOut };
  }

  if (candidates.length === 2 && candidates[0].track === candidates[1].track && candidates[0].end === candidates[1].start) {
    return {
      kind: 'seam',
      beforeIndex: candidates[0].index,
      afterIndex: candidates[1].index,
      beforeId: candidates[0].id,
      afterId: candidates[1].id,
      seamFrame: candidates[1].start,
      inFrame: a,
      outFrame: b,
    };
  }

  return {
    kind: 'multi',
    indices: candidates.map((c) => c.index),
    ids: candidates.map((c) => c.id),
    inFrame: a,
    outFrame: b,
  };
}

// Exact JS mirror of `h3_continuity/patches.py:compute_window` for 17-frame zero-VAE-reencode patch snapping.
export function computeSnappedPatchWindow(
  rendered,
  contextFrames,
  inFrame,
  outFrame,
  exitMode = 'keep_ending',
  carryBudget = 39,
  maxFramesLimit = MAX_FRAMES,
) {
  for (const [name, value] of [
    ['renderedFrames', rendered],
    ['contextFrames', contextFrames],
    ['inFrame', inFrame],
    ['outFrame', outFrame],
    ['carryBudget', carryBudget],
    ['maxFrames', maxFramesLimit],
  ]) {
    if (!Number.isInteger(value)) throw new Error(`${name} must be an integer`);
  }
  if (rendered <= 0) throw new Error('renderedFrames must be positive');
  if (contextFrames < 0) throw new Error('contextFrames must be nonnegative');
  if (!(0 <= inFrame && inFrame < outFrame && outFrame <= rendered)) {
    throw new Error(`patch range [${inFrame}, ${outFrame}) is outside [0, ${rendered})`);
  }
  if (!EXIT_MODES.includes(exitMode)) throw new Error(`exitMode must be one of ${EXIT_MODES.join(', ')}`);
  if (maxFramesLimit < GRID_BASE) throw new Error(`maxFrames must be at least ${GRID_BASE}`);
  if (carryBudget < GRID_BASE) throw new Error(`carryBudget must be at least ${GRID_BASE}`);

  const totalL = contextFrames + rendered;
  if (totalL < GRID_BASE) throw new Error(`total frames (${totalL}) must be at least ${GRID_BASE}`);
  const inL = contextFrames + inFrame;
  const outL = contextFrames + outFrame;
  const carry = Math.max(GRID_BASE, Math.floor((carryBudget - GRID_BASE) / GRID) * GRID + GRID_BASE);

  let prefixStartL, editStartL, cLen, hasPrefix;
  if (inL < GRID_BASE) {
    prefixStartL = 0;
    editStartL = 0;
    cLen = 0;
    hasPrefix = false;
  } else {
    editStartL = Math.floor((inL - GRID_BASE) / GRID) * GRID + GRID_BASE;
    cLen = Math.min(carry, editStartL);
    prefixStartL = editStartL - cLen;
    hasPrefix = true;
  }

  let editEndL, suffixEndL, eLen, hasSuffix;
  if (exitMode === 'continue_to_end' || (totalL - outL) < GRID_BASE) {
    editEndL = totalL;
    suffixEndL = totalL;
    eLen = 0;
    hasSuffix = false;
  } else {
    const minEdit = hasPrefix ? (GRID - GRID_BASE) : GRID;
    editEndL = Math.max(editStartL + minEdit, Math.floor((outL + GRID - 1) / GRID) * GRID);
    if (totalL - editEndL < GRID_BASE) {
      editEndL = totalL;
      suffixEndL = totalL;
      eLen = 0;
      hasSuffix = false;
    } else {
      eLen = Math.min(carry, Math.floor((totalL - editEndL - GRID_BASE) / GRID) * GRID + GRID_BASE);
      suffixEndL = editEndL + eLen;
      hasSuffix = true;
    }
  }

  const isFullClip = totalL <= maxFramesLimit;
  if (!isFullClip) {
    while ((suffixEndL - prefixStartL) > maxFramesLimit) {
      let shrunk = false;
      if (hasSuffix && eLen >= GRID_BASE + GRID && (!hasPrefix || eLen >= cLen)) {
        eLen -= GRID;
        suffixEndL = editEndL + eLen;
        shrunk = true;
      } else if (hasPrefix && cLen >= GRID_BASE + GRID) {
        cLen -= GRID;
        prefixStartL = editStartL - cLen;
        shrunk = true;
      }
      if (!shrunk) break;
    }
    if ((suffixEndL - prefixStartL) > maxFramesLimit) {
      throw new Error(`Patch window (${suffixEndL - prefixStartL} frames) exceeds max_frames (${maxFramesLimit})`);
    }
  }

  const outputStartL = isFullClip ? 0 : prefixStartL;
  const outputEndL = isFullClip ? totalL : suffixEndL;

  let refStartL = Math.floor(editStartL / GRID) * GRID;
  const needed = Math.max(GRID_BASE, editEndL - refStartL);
  let refFrames = GRID * Math.max(0, Math.ceil((needed - GRID_BASE) / GRID)) + GRID_BASE;
  if (refStartL + refFrames > totalL) {
    if (refFrames <= totalL) {
      refStartL = totalL - refFrames;
    } else {
      refStartL = 0;
      refFrames = Math.max(GRID_BASE, Math.floor((totalL - GRID_BASE) / GRID) * GRID + GRID_BASE);
    }
  }

  const snappedStart = Math.max(0, editStartL - contextFrames);
  const snappedEnd = Math.min(rendered, editEndL - contextFrames);

  return {
    prefix_start_l: prefixStartL,
    edit_start_l: editStartL,
    edit_end_l: editEndL,
    suffix_end_l: suffixEndL,
    total_l: totalL,
    context_frames: contextFrames,
    output_start_l: outputStartL,
    output_end_l: outputEndL,
    ref_start_l: refStartL,
    ref_frames: refFrames,
    snapped_start: snappedStart,
    snapped_end: snappedEnd,
    has_prefix_pin: hasPrefix,
    has_suffix_pin: hasSuffix,
    is_full_clip: isFullClip,
  };
}

// --- Per-clip primary color grading & sequence look_lut (`clip-edits-1`) ---

export function clipColorGrade(boxOrState, index) {
  const box = (Number.isInteger(index) && Array.isArray(boxOrState?.boxes))
    ? boxOrState.boxes[index]
    : boxOrState;
  return normalizeColorGrade(box?.color_grade) ?? cloneDefaultColorGrade();
}

export function setClipColorGrade(state, index, patch, { reset = false } = {}) {
  const box = state?.boxes?.[index];
  if (!box) return null;
  if (reset || patch === null) {
    delete box.color_grade;
    return null;
  }
  const current = clipColorGrade(box);
  const merged = normalizeColorGrade({ ...current, ...(patch && typeof patch === 'object' ? patch : {}) });
  if (!merged || (!isColorGradeActive(merged) && merged.enabled !== false)) {
    delete box.color_grade;
    return null;
  }
  box.color_grade = merged;
  return merged;
}

export function resetClipColorGrade(state, index) {
  return setClipColorGrade(state, index, null, { reset: true });
}

export function setSequenceLookLut(state, lookLut) {
  if (!state) return null;
  const normalized = normalizeLookLut(lookLut);
  if (!normalized) {
    delete state.look_lut;
    return null;
  }
  state.look_lut = normalized;
  return normalized;
}

