// Deterministic Join Disconnection Classifier & 1-Click Non-Destructive Repair Assistant for CheckPanel.
// Plain DOM without ComfyUI imports; prepares exact undo-safe timeline state and focuses the target editor/inspector
// without ever auto-queuing GPU renders.
import {ensureThemeStyle} from './h3c_theme.mjs?v=51de5e61ad5a';
import * as model from './h3c_timeline_model.mjs?v=a8d94bf08c82';
import * as tracks from './h3c_tracks.mjs?v=b260649e5924';
import {
  compilePromptSpec,
  createEmptyPromptSpec,
  normalizePromptSpec,
} from './h3c_prompt_spec.mjs?v=14ec68931b6a';
import {setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import {commitWithUndoToast} from './h3c_history.mjs?v=07305d3671d3';
import {CONTINUITY_PROMPT_COPY} from './h3c_copy.mjs?v=9c6375399648';

const STYLE_ID = 'h3jr-style';
const CSS = `
.h3jr-root { display: flex; flex-direction: column; gap: 8px; margin-top: 4px; padding: 8px 10px; min-width: 0;
  background: var(--h3c-surface-low); border: 1px solid var(--h3c-border-strong); border-radius: var(--h3c-control-radius); color: var(--h3c-text); font-size: 12px; }
.h3jr-root[hidden], .h3jr-root [hidden] { display: none !important; }
.h3jr-head { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; min-width: 0; }
.h3jr-title { font-weight: 600; color: var(--h3c-text-strong); margin-right: auto; }
.h3jr-sev { font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: .04em;
  padding: 1px 6px; border-radius: 999px; border: 1px solid var(--h3c-border-strong); background: var(--h3c-surface-elevated); color: var(--h3c-text); }
.h3jr-sev.critical { border-color: var(--h3c-danger-surface-border); background: var(--h3c-danger-surface); color: var(--h3c-danger-text); }
.h3jr-sev.warning { border-color: var(--h3c-warning-border); background: var(--h3c-warning-surface); color: var(--h3c-warning-text); }
.h3jr-sev.advisory { border-color: var(--h3b-pressed-line); background: var(--h3c-accent-surface); color: var(--h3c-accent-text); }
.h3jr-summary { color: var(--h3c-text); line-height: 1.4; overflow-wrap: anywhere; }
.h3jr-findings { display: flex; flex-wrap: wrap; gap: 4px; margin: 0; padding: 0; list-style: none; }
.h3jr-chip { display: inline-flex; align-items: center; gap: 4px; padding: 2px 7px; border-radius: 999px;
  font-size: 11px; line-height: 1.3; border: 1px solid var(--h3c-border-strong); background: var(--h3c-surface-elevated); color: var(--h3c-text);
  max-width: 100%; overflow-wrap: anywhere; }
.h3jr-chip.critical { border-color: var(--h3c-danger-surface-border); background: var(--h3c-danger-surface); color: var(--h3c-danger-text); }
.h3jr-chip.warning { border-color: var(--h3c-warning-border); background: var(--h3c-warning-surface); color: var(--h3c-warning-text); }
.h3jr-recipes { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.h3jr-card { display: flex; flex-direction: column; gap: 5px; padding: 7px 8px; border-radius: 5px;
  background: var(--h3c-surface-card); border: 1px solid var(--h3c-border); min-width: 0; }
.h3jr-card.recommended { border-color: var(--h3c-state-active-border); background: var(--h3c-accent-surface); }
.h3jr-card-head { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; min-width: 0; }
.h3jr-card-title { font-weight: 600; color: var(--h3c-text-strong); margin-right: auto; }
.h3jr-rec-pill { font-size: 11px; font-weight: 600; padding: 1px 6px; border-radius: 999px;
  background: var(--h3b-pressed); border: 1px solid var(--h3b-accent-line); color: var(--h3c-accent-text); }
.h3jr-badge { font-size: 11px; padding: 1px 6px; border-radius: 4px; background: var(--h3c-surface-elevated);
  border: 1px solid var(--h3c-border-strong); color: var(--h3c-text-muted); font-variant-numeric: tabular-nums; }
.h3jr-rationale { color: var(--h3c-text-muted); font-size: 11.5px; line-height: 1.4; overflow-wrap: anywhere; }
.h3jr-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3jr-actions .h3ct-button { font-size: 11.5px; padding: 2px 8px; }
.h3jr-status { padding: 5px 7px; border-radius: 4px; background: var(--h3c-accent-surface);
  border: 1px solid var(--h3b-pressed-line); color: var(--h3c-accent-text); font-size: 11.5px; line-height: 1.4; overflow-wrap: anywhere; }
.h3jr-status.problem { background: var(--h3c-danger-surface); border-color: var(--h3c-danger-surface-border); color: var(--h3c-danger-text); }
`;

export const LIGHTNESS_STEP_WARN = 4.5;
export const LIGHTNESS_STEP_CRITICAL = 8.0;
export const CONTRAST_DROP_WARN = 0.80;
export const CONTRAST_DROP_CRITICAL = 0.70;
export const VIGNETTE_WARN = 0.15;
export const VIGNETTE_STEP_WARN = 0.08;
export const SPEED_RATIO_LOW = 0.5;
export const SPEED_RATIO_HIGH = 2.0;
export const OPENING_PATCH_FRAMES = 17;

export const ENTRANCE_CUE_RE = /\b(enters?|entering|walks?\s+in(?:to)?|steps?\s+in(?:to)?|arrives?|arriving|appears?\s+(?:at|in|from|behind|through|around)|emerges?\s+from|comes?\s+(?:in|through|around)|opens?\s+(?:the\s+)?door|pans?\s+(?:left|right|across|over)?\s*to\s+reveal|tilts?\s+(?:up|down)?\s*to\s+reveal|turns?\s+to\s+reveal|tracks?\s+to\s+reveal|cuts?\s+to\s+reveal|revealing|approaches?\s+from)\b/i;
export const EXIT_CUE_RE = /\b(exits?|exiting|leaves?\s+(?:the\s+)?(?:frame|room|shot|scene)|walks?\s+(?:out|away|off)|steps?\s+out(?:\s+of\s+frame)?|departs?|turns?\s+away\s+from)\b/i;

const MOTION_PROBLEM_RE = /\b(pose|posture|position|motion|move(?:ment)?|speed|jump(?:s|ed)?|teleport|angle|camera|direction|turn(?:s|ed)?|hand|arm|head|stand(?:s|ing)|sit(?:s|ting))\b/i;
const EXPOSURE_PROBLEM_RE = /\b(exposure|bright(?:er|ness)?|dark(?:er|ness)?|luma|light(?:ing)?|colou?r|temperature|warm(?:er)?|cool(?:er)?|contrast|flash|fade|wash(?:ed)?|framing|scale|focus)\b/i;
const POP_PROBLEM_RE = /\b(pop(?:s|ped)?|nowhere|sudden(?:ly)?|appear(?:s|ed)?|extra\s+person|stranger|unscheduled|background\s+figure|layout)\b/i;

const SEVERITY_RANK = {none: 0, advisory: 1, warning: 2, critical: 3};

const record = (v) => Boolean(v) && typeof v === 'object' && !Array.isArray(v);

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function button(label, title, onClick, className = '') {
  const node = el('button', `h3ct-button ${className}`.trim(), label);
  node.type = 'button';
  if (title) node.title = title;
  node.addEventListener('click', (event) => {
    event.preventDefault();
    onClick(event);
  });
  return node;
}

function injectStyle() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head || document.getElementById(STYLE_ID)) return;
  const style = el('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function cleanSentence(text) {
  const trimmed = String(text ?? '').trim().replace(/\s+/g, ' ');
  if (!trimmed) return '';
  return /[.!?]$/.test(trimmed) ? trimmed : `${trimmed}.`;
}

function stripEndPunct(text) {
  return String(text ?? '').trim().replace(/[.!?;:,]+$/, '').trim();
}

function resolvePrevBoxIndex(timeline, boxIndex) {
  if (!Array.isArray(timeline?.boxes) || !Number.isInteger(boxIndex)) return null;
  if (boxIndex < 0 || boxIndex >= timeline.boxes.length) return null;
  if (tracks.enabled(timeline)) return tracks.previousIndex(timeline, boxIndex);
  return boxIndex > 0 ? boxIndex - 1 : null;
}

function entityMapOf(timeline) {
  const map = new Map();
  for (const entity of timeline?.bible?.entities ?? []) {
    if (record(entity) && typeof entity.id === 'string' && entity.id.trim()) {
      map.set(entity.id.trim(), entity);
    }
  }
  return map;
}

function entityName(entityMap, id) {
  if (!id) return '';
  const entity = entityMap.get(id);
  return String(entity?.name || id).trim();
}

function escapeRegExp(value) {
  return String(value).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function boxPromptText(box) {
  if (!record(box)) return '';
  if (record(box.prompt_spec)) {
    try {
      return compilePromptSpec(box.prompt_spec);
    } catch {
      // Fall back to raw string below.
    }
  }
  return typeof box.prompt === 'string' ? box.prompt : '';
}

function shot1TextOf(box) {
  if (!record(box)) return '';
  if (record(box.prompt_spec)) {
    const norm = normalizePromptSpec(box.prompt_spec);
    const s1 = norm.shots?.[0];
    if (s1) {
      return [
        s1.subject_state?.summary,
        s1.subject_state?.posture,
        s1.action_chain?.initial_state,
        s1.action_chain?.trigger,
        s1.action_chain?.primary_action,
        ...(s1.action_chain?.additional_actions ?? []),
        s1.camera_chain?.movement,
        s1.camera_chain?.direction,
        s1.continuity?.continuity,
        s1.continuity?.recovery,
      ].filter(Boolean).join(' ');
    }
  }
  const raw = typeof box.prompt === 'string' ? box.prompt : '';
  const shot2 = raw.search(/\[Shot\s+[2-9]\d*\]/i);
  return shot2 >= 0 ? raw.slice(0, shot2) : raw;
}

function collectBoxEntityIds(timeline, box, entityMap) {
  const ids = new Set();
  if (!record(box)) return ids;
  if (Array.isArray(box.schedule?.entities)) {
    for (const id of box.schedule.entities) {
      if (typeof id === 'string' && id.trim()) {
        const clean = id.trim();
        const ent = entityMap.get(clean);
        if (!ent || ent.kind !== 'place') ids.add(clean);
      }
    }
  }
  if (record(box.cast)) {
    for (const id of Object.values(box.cast)) {
      if (typeof id === 'string' && id.trim()) {
        const clean = id.trim();
        const ent = entityMap.get(clean);
        if (!ent || ent.kind !== 'place') ids.add(clean);
      }
    }
  }
  const prompt = boxPromptText(box);
  if (prompt && entityMap.size) {
    for (const [id, ent] of entityMap) {
      if (ent.kind === 'place') continue;
      const terms = [ent.name, ...(Array.isArray(ent.aliases) ? ent.aliases : [])]
        .map((t) => String(t ?? '').trim())
        .filter((t) => t.length >= 2);
      for (const term of terms) {
        const pat = new RegExp(`(?<![\\w@])${escapeRegExp(term)}(?!\\w)`, 'i');
        if (pat.test(prompt)) {
          ids.add(id);
          break;
        }
      }
      for (const picSlot of Array.isArray(ent.pictures) ? ent.pictures : []) {
        const slot = String(picSlot ?? '').replace(/^@/, '').trim();
        if (slot && new RegExp(`(?<![\\w@])@${escapeRegExp(slot)}(?!\\w)`, 'i').test(prompt)) {
          ids.add(id);
          break;
        }
      }
    }
  }
  return ids;
}

function resolvePlaceId(box, entityMap) {
  const explicit = typeof box?.schedule?.place === 'string' ? box.schedule.place.trim() : '';
  if (explicit) return explicit;
  if (Array.isArray(box?.schedule?.entities)) {
    for (const id of box.schedule.entities) {
      if (typeof id === 'string' && entityMap.get(id.trim())?.kind === 'place') return id.trim();
    }
  }
  return null;
}

function inspectActiveBridge(timeline, boxIndex) {
  const bridge = model.bridgeOf(timeline, boxIndex);
  if (!bridge) return null;
  const mode = model.bridgeMode(bridge);
  const isZero = model.isZeroTimeBridge(bridge);
  return {
    exists: true,
    mode,
    bypassed: bridge.bypass === true,
    frames: isZero ? ((Number(bridge.left) || 0) + (Number(bridge.right) || 0)) : (Number(bridge.frames) || null),
    left: isZero ? (Number(bridge.left) || null) : null,
    right: isZero ? (Number(bridge.right) || null) : null,
    seamMode: bridge.seam_mode ?? (mode === 'edit' || mode === 'flf2va' ? 'auto' : null),
    audioMode: bridge.audio_mode ?? (mode === 'edit' ? 'keep_original' : null),
    hasPrompt: Boolean(String(bridge.prompt ?? '').trim()),
  };
}

function inspectActiveOpeningPatch(timeline, boxIndex) {
  const box = timeline?.boxes?.[boxIndex];
  if (!record(box) || !Array.isArray(box.patches)) return null;
  const trimIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const hit = box.patches.find((p) => record(p)
    && !p.bypass
    && (p.kind === 'ai_chunk' || p.kind === 'keyframe_chunk')
    && Number.isInteger(p.in_frame)
    && Number.isInteger(p.out_frame)
    && p.in_frame <= trimIn
    && p.out_frame > trimIn);
  if (!hit) return null;
  return {
    exists: true,
    id: hit.id,
    kind: hit.kind ?? 'ai_chunk',
    inFrame: hit.in_frame,
    outFrame: hit.out_frame,
    hasPrompt: Boolean(String(hit.prompt ?? '').trim()),
    hasKeyframe: Boolean(record(hit.keyframe_image)),
  };
}

function chooseEditBridgeWindow(timeline, prevBoxIndex, boxIndex) {
  const beforeVis = model.visibleFrames(timeline, prevBoxIndex);
  const afterVis = model.visibleFrames(timeline, boxIndex);
  const adjBefore = model.adjacentEditMargins(timeline, prevBoxIndex, timeline.boxes[boxIndex]?.id ?? null);
  const adjAfter = model.adjacentEditMargins(timeline, boxIndex, timeline.boxes[boxIndex]?.id ?? null);
  const availBefore = beforeVis - adjBefore.leftTaken;
  const availAfter = afterVis - adjAfter.rightTaken;
  const minAfterSurvive = model.isLoopClosing(timeline, boxIndex) ? 2 : 1;

  // Prefer 29f (14+15, 17*1+12) with >=5f surviving per side for zero-VAE 5f latent carry.
  if (availBefore - 14 >= 5 && availAfter - 15 >= Math.max(5, minAfterSurvive)) {
    return {available: true, totalFrames: 29, leftFrames: 14, rightFrames: 15, disabledReason: ''};
  }
  // Next prefer 12f (6+6, 17*0+12) with >=5f surviving per side.
  if (availBefore - 6 >= 5 && availAfter - 6 >= Math.max(5, minAfterSurvive)) {
    return {available: true, totalFrames: 12, leftFrames: 6, rightFrames: 6, disabledReason: ''};
  }
  const maxLeft = availBefore - 1;
  const maxRight = availAfter - minAfterSurvive;
  if (maxLeft < 1 || maxRight < 1 || maxLeft + maxRight < model.BRIDGE_MIN_FRAMES) {
    return {
      available: false,
      totalFrames: 29,
      leftFrames: 14,
      rightFrames: 15,
      disabledReason: `Adjacent clips do not have enough visible frames for a ${model.BRIDGE_MIN_FRAMES}f in-place bridge.`,
    };
  }
  const total = Math.min(29, maxLeft + maxRight);
  const left = Math.min(maxLeft, Math.max(1, Math.min(Math.floor(total / 2), total - 1), total - maxRight));
  return {available: true, totalFrames: total, leftFrames: left, rightFrames: total - left, disabledReason: ''};
}

function chooseOpeningPatchWindow(timeline, boxIndex) {
  const box = timeline?.boxes?.[boxIndex];
  if (!record(box)) {
    return {available: false, inFrame: 0, outFrame: OPENING_PATCH_FRAMES, disabledReason: 'Clip not found.'};
  }
  if (box.imported === true) {
    return {
      available: false,
      inFrame: 0,
      outFrame: OPENING_PATCH_FRAMES,
      disabledReason: 'Opening AI chunk patches are unavailable on imported video clips.',
    };
  }
  if (box.freeze) {
    return {
      available: false,
      inFrame: 0,
      outFrame: OPENING_PATCH_FRAMES,
      disabledReason: 'Opening AI chunk patches are unavailable on freeze-frame clips.',
    };
  }
  const rendered = model.renderedFrames(timeline, boxIndex);
  const trimIn = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
  const trimOut = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
  const visible = Math.max(0, trimOut - trimIn);
  if (rendered <= 0 || visible < 2) {
    return {
      available: false,
      inFrame: trimIn,
      outFrame: trimIn + OPENING_PATCH_FRAMES,
      disabledReason: 'Clip needs at least 2 visible rendered frames to patch its opening.',
    };
  }
  const outFrame = Math.min(rendered, trimOut, trimIn + OPENING_PATCH_FRAMES);
  return {available: outFrame > trimIn, inFrame: trimIn, outFrame, disabledReason: ''};
}

// Positive, CFG=1-clean prompt builders (never emit negative screen-FX words like "no vignette" or "without grain").
function buildBridgeRepairPrompt({prevIndex, boxIndex, prevBox, seamMode, findings, scheduleDiff, entityMap}) {
  const prevNum = prevIndex + 1;
  const currNum = boxIndex + 1;
  const codes = new Set(findings.map((f) => f.code));
  const ending = stripEndPunct(prevBox?.ending_summary || '');
  const place = scheduleDiff.prevPlaceName || scheduleDiff.currPlaceName;
  const carriedNames = scheduleDiff.carriedEntityIds.map((id) => entityName(entityMap, id)).filter(Boolean);
  const unannouncedNames = scheduleDiff.unannouncedEntityIds.map((id) => entityName(entityMap, id)).filter(Boolean);

  const clauses = [];
  if (ending) {
    clauses.push(`Transition smoothly from Clip ${prevNum}'s outgoing state (${ending}) into Clip ${currNum}`);
  } else if (place) {
    clauses.push(`Transition smoothly across the cut inside ${place} from Clip ${prevNum} into Clip ${currNum}`);
  } else {
    clauses.push(`Bridge smoothly from Clip ${prevNum}'s outgoing frame into Clip ${currNum}'s opening framing`);
  }

  if (unannouncedNames.length) {
    clauses.push(`motivating a natural camera reveal of ${unannouncedNames.join(' and ')} entering the space`);
  } else if (seamMode === 'motion_blur' || codes.has('motion_speed_jump')) {
    clauses.push('carrying continuous camera momentum and fluid subject motion across the midpoint');
  } else if (seamMode === 'rack_focus' || codes.has('exposure_step') || codes.has('contrast_flash')) {
    clauses.push('holding consistent illumination, balanced exposure, and steady color temperature throughout');
  } else if (carriedNames.length) {
    clauses.push(`preserving ${carriedNames.join(' and ')} in consistent positions and lighting`);
  } else {
    clauses.push('preserving consistent lighting, color balance, and spatial layout');
  }

  return `${clauses.join(', ')}.`;
}

function buildOpeningPatchRepairPrompt({prevIndex, prevBox, inFrame, outFrame, findings, scheduleDiff, entityMap}) {
  const prevNum = prevIndex + 1;
  const spanLen = Math.max(1, outFrame - inFrame);
  const codes = new Set(findings.map((f) => f.code));
  const ending = stripEndPunct(prevBox?.ending_summary || '');
  const place = scheduleDiff.prevPlaceName || scheduleDiff.currPlaceName;
  const carriedNames = scheduleDiff.carriedEntityIds.map((id) => entityName(entityMap, id)).filter(Boolean);
  const unannouncedNames = scheduleDiff.unannouncedEntityIds.map((id) => entityName(entityMap, id)).filter(Boolean);

  const parts = [];
  if (codes.has('seam_freeze') && unannouncedNames.length) {
    parts.push(`In @chunk, replace the stalled opening ${spanLen} frames with fluid continuation motion from Clip ${prevNum} while staging a natural physical entrance for ${unannouncedNames.join(' and ')} from the edge of frame`);
  } else if (codes.has('seam_freeze')) {
    parts.push(`In @chunk, replace the stalled opening ${spanLen} frames with immediate, fluid continuation motion from Clip ${prevNum}'s outgoing state`);
  } else if (unannouncedNames.length) {
    parts.push(`In @chunk, stage a natural physical entrance for ${unannouncedNames.join(' and ')} from the edge of frame while matching Clip ${prevNum}'s outgoing room layout`);
  } else {
    parts.push(`In @chunk, anchor the opening ${spanLen} frames directly to Clip ${prevNum}'s outgoing framing and subject placement`);
  }

  if (ending) {
    parts.push(`Continuing cleanly from: ${ending}`);
  } else if (carriedNames.length || place) {
    const who = carriedNames.length ? carriedNames.join(' and ') : 'the subject';
    const where = place ? ` in ${place}` : '';
    parts.push(`Keep ${who}${where} with matched wardrobe, consistent posture, and even scene illumination`);
  } else {
    parts.push('Keep matched exposure, steady color temperature, and smooth settle into the rest of @chunk');
  }

  return parts.map(cleanSentence).join(' ');
}

function buildShot1ContinuityAnchor({prevIndex, prevBox, findings, scheduleDiff, entityMap}) {
  const prevNum = prevIndex + 1;
  const ending = stripEndPunct(prevBox?.ending_summary || '');
  const place = scheduleDiff.prevPlaceName || scheduleDiff.currPlaceName;
  const carriedNames = scheduleDiff.carriedEntityIds.map((id) => entityName(entityMap, id)).filter(Boolean);
  const droppedNames = scheduleDiff.droppedEntityIds.map((id) => entityName(entityMap, id)).filter(Boolean);
  const unannouncedNames = scheduleDiff.unannouncedEntityIds.map((id) => entityName(entityMap, id)).filter(Boolean);
  const codes = new Set(findings.map((f) => f.code));

  const details = [];
  if (ending) details.push(`continuing directly from Clip ${prevNum} (${ending})`);
  else if (place) details.push(`continuing in ${place} with matched spatial layout from Clip ${prevNum}`);
  else details.push(`maintaining visual and spatial continuity from Clip ${prevNum}`);

  const keepNames = [...new Set([...carriedNames, ...droppedNames])];
  if (keepNames.length) {
    details.push(`keeping ${keepNames.join(' and ')} in consistent wardrobe and relative positions`);
  }
  if (unannouncedNames.length) {
    details.push(`${unannouncedNames.join(' and ')} enters naturally into the frame`);
  }
  if (codes.has('exposure_step') || codes.has('contrast_flash') || codes.has('scene_drift') || codes.has('mixed_protection')) {
    details.push('holding consistent scene illumination and color temperature');
  }

  const line = details.join(', ');
  return cleanSentence(line.charAt(0).toUpperCase() + line.slice(1));
}

function selectSmartSeamMode(findings, metrics) {
  const codes = new Set(findings.map((f) => f.code));
  const joinProblemTexts = findings
    .filter((f) => f.code === 'vision_join_problem' || f.code === 'vision_entity_problem')
    .map((f) => f.detail)
    .join(' ');

  if (codes.has('unannounced_character_pop_in') || POP_PROBLEM_RE.test(joinProblemTexts)) {
    return 'foreground_pass';
  }
  if (
    codes.has('motion_speed_jump')
    || (codes.has('seam_freeze') && !codes.has('exposure_step') && !codes.has('contrast_flash'))
    || (MOTION_PROBLEM_RE.test(joinProblemTexts) && !EXPOSURE_PROBLEM_RE.test(joinProblemTexts))
  ) {
    return 'motion_blur';
  }
  if (
    codes.has('exposure_step')
    || codes.has('contrast_flash')
    || codes.has('vignette_shift')
    || codes.has('mixed_protection')
    || codes.has('scene_drift')
    || EXPOSURE_PROBLEM_RE.test(joinProblemTexts)
    || (metrics.adjacentLumaStep !== null && Math.abs(metrics.adjacentLumaStep) >= LIGHTNESS_STEP_WARN)
  ) {
    return 'rack_focus';
  }
  return 'auto';
}

function selectRecommendedMemoryMode(timeline, boxIndex, prevBox, box, entityMap) {
  const hasBibleCast = entityMap.size > 0 && (
    (Array.isArray(box?.schedule?.entities) && box.schedule.entities.length > 0)
    || (Array.isArray(prevBox?.schedule?.entities) && prevBox.schedule.entities.length > 0)
  );
  const priorCont = model.sceneHasPriorContinuation(timeline, boxIndex);
  if (box?.cut) {
    if (hasBibleCast) return 'cast';
    return priorCont ? 'scene_tail' : 'scene';
  }
  if (priorCont) return 'scene_tail';
  return hasBibleCast ? 'cast' : 'scene';
}

/**
 * Deterministic Join Disconnection Classifier.
 * Inspects `seam_warnings`, `statusBox.check` (`continuity.adjacent_luma_step`, `contrast_drop_ratio`,
 * `vignette`, `seam_freeze`, `speed_ratio`, `drift`, `holds`, `problems`), `join` mode, `memory` mode,
 * `schedule` place/cast continuity, and active bridges/patches, then ranks the 4 non-destructive 1-Click Repair Recipes.
 */
export function diagnoseClipJoin(timeline, statusBox, prevStatusBox, boxIndex) {
  const boxes = Array.isArray(timeline?.boxes) ? timeline.boxes : [];
  const box = Number.isInteger(boxIndex) && boxIndex >= 0 && boxIndex < boxes.length ? boxes[boxIndex] : null;
  const prevBoxIndex = box ? resolvePrevBoxIndex(timeline, boxIndex) : null;
  const prevBox = prevBoxIndex !== null ? boxes[prevBoxIndex] : null;
  const join = box ? model.joinKind(box) : null;
  const memoryMode = box?.memory || 'off';

  const emptyMetrics = {
    adjacentLumaStep: null,
    contrastDropRatio: null,
    vignette: null,
    vignetteStep: null,
    seamFrozen: false,
    joinHoldFrames: 0,
    speedRatio: null,
    speedFlagged: false,
    driftWords: '',
    overlapMad: null,
  };
  const emptyScheduleDiff = {
    prevPlaceId: null,
    currPlaceId: null,
    prevPlaceName: '',
    currPlaceName: '',
    placeChanged: false,
    placeDropped: false,
    carriedEntityIds: [],
    droppedEntityIds: [],
    enteringEntityIds: [],
    unannouncedEntityIds: [],
  };

  if (!box || prevBoxIndex === null || !prevBox) {
    return {
      applicable: false,
      hasDisconnection: false,
      severity: 'none',
      boxIndex: Number.isInteger(boxIndex) ? boxIndex : -1,
      boxId: box?.id ?? null,
      prevBoxIndex: null,
      prevBoxId: null,
      joinKind: join,
      memoryMode,
      recommendedSeamMode: 'auto',
      recommendedMemoryMode: memoryMode,
      summary: 'First clip on track — no incoming join to diagnose.',
      findings: [],
      metrics: emptyMetrics,
      scheduleDiff: emptyScheduleDiff,
      activeBridge: null,
      activeOpeningPatch: null,
      recipes: [],
    };
  }

  if (join === 'new_scene') {
    return {
      applicable: false,
      hasDisconnection: false,
      severity: 'none',
      boxIndex,
      boxId: box.id,
      prevBoxIndex,
      prevBoxId: prevBox.id,
      joinKind: join,
      memoryMode,
      recommendedSeamMode: 'auto',
      recommendedMemoryMode: memoryMode,
      summary: 'Explicit new scene — incoming cut is an intentional scene break.',
      findings: [],
      metrics: emptyMetrics,
      scheduleDiff: emptyScheduleDiff,
      activeBridge: inspectActiveBridge(timeline, boxIndex),
      activeOpeningPatch: inspectActiveOpeningPatch(timeline, boxIndex),
      recipes: [],
    };
  }

  const entityMap = entityMapOf(timeline);
  const findings = [];
  const metrics = {...emptyMetrics};
  const prevNum = prevBoxIndex + 1;
  const currNum = boxIndex + 1;

  const addFinding = (finding) => {
    if (!findings.some((item) => item.code === finding.code && item.detail === finding.detail)) {
      findings.push(finding);
    }
  };

  // 1. Inspect `seam_warnings` on `statusBox` (continuation-only warnings auto-clear once `isFresh` / Cut is set)
  const isFreshCut = model.isFresh(timeline, boxIndex);
  const seamWarnings = Array.isArray(statusBox?.seam_warnings) ? statusBox.seam_warnings.filter(record) : [];
  for (const warn of seamWarnings) {
    const kind = String(warn.kind || 'seam_warning');
    const isContOnly = kind === 'stale_continuation'
      || kind === 'tail_changed'
      || kind === 'mixed_protection'
      || kind === 'missing_guide_frames';
    if (isFreshCut && isContOnly) continue;
    const msg = String(warn.message || '').trim();
    if (kind === 'stale_continuation') {
      if (Number.isFinite(Number(warn.overlap_mad))) metrics.overlapMad = Number(warn.overlap_mad);
      addFinding({
        code: 'stale_continuation',
        category: 'seam',
        severity: 'critical',
        title: `Stale continuation from Clip ${prevNum}`,
        detail: msg || `Clip ${prevNum} changed after Clip ${currNum} carried its overlap frames.`,
        metric: metrics.overlapMad !== null ? {overlapMad: metrics.overlapMad} : undefined,
      });
    } else if (kind === 'tail_changed') {
      addFinding({
        code: 'tail_changed',
        category: 'seam',
        severity: 'warning',
        title: `Clip ${prevNum} tail edited`,
        detail: msg || `Clip ${prevNum}'s closing frames changed via trim or patch since Clip ${currNum} continued it.`,
      });
    } else if (kind === 'mixed_protection') {
      addFinding({
        code: 'mixed_protection',
        category: 'exposure',
        severity: 'warning',
        title: 'Mixed continuity protection',
        detail: msg || `Clip ${currNum} rendered without continuity protection while earlier clips in the chain used it.`,
      });
    } else if (kind === 'missing_guide_frames') {
      addFinding({
        code: 'missing_guide_frames',
        category: 'seam',
        severity: 'advisory',
        title: 'Missing 24 fps guide_frames',
        detail: msg || `Clip ${prevNum} was post-processed without raw 24 fps guide_frames.`,
      });
    } else if (msg) {
      addFinding({
        code: `seam_${kind}`,
        category: 'seam',
        severity: 'warning',
        title: kind.replaceAll('_', ' '),
        detail: msg,
      });
    }
  }

  // 2. Inspect `statusBox.check` (when current / non-stale)
  const check = record(statusBox?.check) && !statusBox.check.stale ? statusBox.check : null;
  if (check) {
    const problems = Array.isArray(check.problems) ? check.problems.filter(record) : [];
    for (const prob of problems) {
      const about = String(prob.about || '').trim();
      const what = String(prob.what || '').trim();
      const shot = Number.isInteger(prob.shot) ? prob.shot : 0;
      if (!what) continue;
      if (about === 'join') {
        addFinding({
          code: 'vision_join_problem',
          category: 'seam',
          severity: 'critical',
          title: 'Broken visual join',
          detail: what,
          metric: {shot},
        });
      } else if (about === 'place') {
        addFinding({
          code: 'vision_place_problem',
          category: 'place',
          severity: 'warning',
          title: 'Place mismatch',
          detail: what,
          metric: {shot},
        });
      } else if (about === 'fx') {
        addFinding({
          code: 'vision_fx_problem',
          category: 'fx',
          severity: 'advisory',
          title: 'Screen FX artifact',
          detail: what,
          metric: {shot},
        });
      } else if (about) {
        const who = entityName(entityMap, about);
        addFinding({
          code: 'vision_entity_problem',
          category: 'cast',
          severity: shot <= 1 ? 'warning' : 'advisory',
          title: `${who} continuity mismatch`,
          detail: what,
          metric: {entityId: about, shot},
        });
      }
    }

    const holds = Array.isArray(check.holds) ? check.holds.filter(record) : [];
    const joinHold = holds.find((h) => h.join === true && Number(h.frames) > 0);
    if (joinHold) {
      metrics.joinHoldFrames = Math.round(Number(joinHold.frames));
      metrics.seamFrozen = true;
    }

    const cont = record(check.continuity) ? check.continuity : null;
    if (cont) {
      if (Number.isFinite(Number(cont.adjacent_luma_step)) && cont.adjacent_luma_step !== null) {
        metrics.adjacentLumaStep = Number(cont.adjacent_luma_step);
        const absStep = Math.abs(metrics.adjacentLumaStep);
        if (absStep >= LIGHTNESS_STEP_WARN) {
          const dir = metrics.adjacentLumaStep > 0 ? 'brighter' : 'darker';
          addFinding({
            code: 'exposure_step',
            category: 'exposure',
            severity: absStep >= LIGHTNESS_STEP_CRITICAL ? 'critical' : 'warning',
            title: `Exposure step (${absStep.toFixed(1)} L* ${dir})`,
            detail: `Exposure jumped ${absStep.toFixed(1)} L* ${dir} across the join from Clip ${prevNum}.`,
            metric: {adjacentLumaStep: metrics.adjacentLumaStep},
          });
        }
      }

      if (Number.isFinite(Number(cont.contrast_drop_ratio)) && cont.contrast_drop_ratio !== null) {
        metrics.contrastDropRatio = Number(cont.contrast_drop_ratio);
        if (metrics.contrastDropRatio < CONTRAST_DROP_WARN) {
          const pct = Math.round((1 - metrics.contrastDropRatio) * 100);
          addFinding({
            code: 'contrast_flash',
            category: 'exposure',
            severity: metrics.contrastDropRatio < CONTRAST_DROP_CRITICAL ? 'critical' : 'warning',
            title: `Seam contrast drop (-${pct}%)`,
            detail: `Opening frame contrast dropped ${pct}% against adjacent frames across the join.`,
            metric: {contrastDropRatio: metrics.contrastDropRatio},
          });
        }
      }

      if (Number.isFinite(Number(cont.vignette)) && cont.vignette !== null) {
        metrics.vignette = Number(cont.vignette);
      }
      if (Number.isFinite(Number(cont.vignette_step)) && cont.vignette_step !== null) {
        metrics.vignetteStep = Number(cont.vignette_step);
      }
      if (
        (metrics.vignetteStep !== null && Math.abs(metrics.vignetteStep) >= VIGNETTE_STEP_WARN)
        || (metrics.vignette !== null && metrics.vignette >= VIGNETTE_WARN)
      ) {
        const pct = metrics.vignetteStep !== null && Math.abs(metrics.vignetteStep) >= VIGNETTE_STEP_WARN
          ? `${metrics.vignetteStep > 0 ? '+' : '-'}${Math.round(Math.abs(metrics.vignetteStep) * 100)}% shift`
          : `${Math.round((metrics.vignette ?? 0) * 100)}% corner darkening`;
        addFinding({
          code: 'vignette_shift',
          category: 'exposure',
          severity: metrics.vignetteStep !== null && Math.abs(metrics.vignetteStep) >= VIGNETTE_STEP_WARN ? 'warning' : 'advisory',
          title: `Vignette (${pct})`,
          detail: `Corner darkening (${pct}) appeared across the join from Clip ${prevNum}.`,
          metric: {vignette: metrics.vignette, vignetteStep: metrics.vignetteStep},
        });
      }

      const rawFreeze = cont.seam_freeze;
      const freezeFlagged = rawFreeze === true || (record(rawFreeze) && rawFreeze.frozen === true);
      if (freezeFlagged || metrics.seamFrozen) {
        metrics.seamFrozen = true;
        const holdLabel = metrics.joinHoldFrames > 0 ? `${metrics.joinHoldFrames}f freeze` : '1-step freeze';
        addFinding({
          code: 'seam_freeze',
          category: 'motion',
          severity: metrics.joinHoldFrames >= 4 ? 'critical' : 'warning',
          title: `Seam freeze (${holdLabel})`,
          detail: `Motion stalls at the incoming join from Clip ${prevNum} (${holdLabel}).`,
          metric: {joinHoldFrames: metrics.joinHoldFrames},
        });
      }

      const rawSpeed = cont.speed_ratio;
      if (record(rawSpeed)) {
        if (Number.isFinite(Number(rawSpeed.ratio))) metrics.speedRatio = Number(rawSpeed.ratio);
        metrics.speedFlagged = rawSpeed.flagged === true;
      } else if (Number.isFinite(Number(rawSpeed)) && rawSpeed !== null) {
        metrics.speedRatio = Number(rawSpeed);
        metrics.speedFlagged = metrics.speedRatio <= SPEED_RATIO_LOW || metrics.speedRatio >= SPEED_RATIO_HIGH;
      }
      if (metrics.speedFlagged && metrics.speedRatio !== null) {
        addFinding({
          code: 'motion_speed_jump',
          category: 'motion',
          severity: 'warning',
          title: `Motion speed jump (${metrics.speedRatio.toFixed(2)}x)`,
          detail: `Entry velocity changed ${metrics.speedRatio.toFixed(2)}x relative to Clip ${prevNum}'s exit motion.`,
          metric: {speedRatio: metrics.speedRatio},
        });
      }

      const rawWarnings = Array.isArray(cont.warnings) ? cont.warnings : [];
      for (const rawW of rawWarnings) {
        const w = String(rawW ?? '').trim();
        if (!w) continue;
        if (/exposure jumped/i.test(w) && !findings.some((f) => f.code === 'exposure_step')) {
          addFinding({
            code: 'exposure_step',
            category: 'exposure',
            severity: 'warning',
            title: 'Exposure step at join',
            detail: cleanSentence(w),
          });
        } else if (/freeze at join/i.test(w) && !findings.some((f) => f.code === 'seam_freeze')) {
          metrics.seamFrozen = true;
          addFinding({
            code: 'seam_freeze',
            category: 'motion',
            severity: 'warning',
            title: 'Seam freeze',
            detail: cleanSentence(w),
          });
        } else if (/motion speed changed/i.test(w) && !findings.some((f) => f.code === 'motion_speed_jump')) {
          metrics.speedFlagged = true;
          addFinding({
            code: 'motion_speed_jump',
            category: 'motion',
            severity: 'warning',
            title: 'Motion speed jump',
            detail: cleanSentence(w),
          });
        } else if (/contrast flash/i.test(w) && !findings.some((f) => f.code === 'contrast_flash')) {
          addFinding({
            code: 'contrast_flash',
            category: 'exposure',
            severity: 'warning',
            title: 'Seam contrast flash',
            detail: cleanSentence(w),
          });
        } else if (/vignette/i.test(w) && !findings.some((f) => f.code === 'vignette_shift')) {
          addFinding({
            code: 'vignette_shift',
            category: 'exposure',
            severity: 'advisory',
            title: 'Vignette warning',
            detail: cleanSentence(w),
          });
        } else if (!/exposure jumped|freeze at join|motion speed changed|contrast flash|vignette/i.test(w)) {
          addFinding({
            code: 'continuity_warning',
            category: 'exposure',
            severity: 'advisory',
            title: 'Continuity warning',
            detail: cleanSentence(w),
          });
        }
      }
    }

    const driftWords = String(check.drift?.words ?? '').trim();
    if (driftWords || check.drift?.flagged === true) {
      metrics.driftWords = driftWords || 'drifted from scene anchor';
      addFinding({
        code: 'scene_drift',
        category: 'exposure',
        severity: 'warning',
        title: `Scene drift (${metrics.driftWords})`,
        detail: `Clip ${currNum} drifted (${metrics.driftWords}) relative to the scene's opening anchor.`,
      });
    }
  }

  // 3. Inspect `join`, `memory`, `schedule` place/cast continuity, and unannounced pop-ins
  const prevPlaceId = resolvePlaceId(prevBox, entityMap);
  const currPlaceId = resolvePlaceId(box, entityMap);
  const prevPlaceName = prevPlaceId ? entityName(entityMap, prevPlaceId) : '';
  const currPlaceName = currPlaceId ? entityName(entityMap, currPlaceId) : '';
  const placeChanged = Boolean(prevPlaceId && currPlaceId && prevPlaceId !== currPlaceId);
  const placeDropped = Boolean(prevPlaceId && !currPlaceId);

  const prevEntities = collectBoxEntityIds(timeline, prevBox, entityMap);
  const currEntities = collectBoxEntityIds(timeline, box, entityMap);
  const carriedEntityIds = [...prevEntities].filter((id) => currEntities.has(id));
  const prevPrompt = boxPromptText(prevBox);
  const currShot1 = shot1TextOf(box);
  const prevHasExit = EXIT_CUE_RE.test(prevPrompt) || EXIT_CUE_RE.test(prevBox.ending_summary || '');
  const currHasEntrance = ENTRANCE_CUE_RE.test(currShot1);

  const droppedEntityIds = [...prevEntities].filter((id) => !currEntities.has(id) && !prevHasExit);
  const enteringEntityIds = [...currEntities].filter((id) => !prevEntities.has(id));
  const unannouncedEntityIds = (prevEntities.size > 0 || prevPlaceId) && !currHasEntrance
    ? enteringEntityIds.filter((id) => {
      const ent = entityMap.get(id);
      return !ent || ent.kind === 'character';
    })
    : [];

  const scheduleDiff = {
    prevPlaceId,
    currPlaceId,
    prevPlaceName,
    currPlaceName,
    placeChanged,
    placeDropped,
    carriedEntityIds,
    droppedEntityIds,
    enteringEntityIds,
    unannouncedEntityIds,
  };

  if (placeChanged) {
    addFinding({
      code: 'place_changed_without_new_scene',
      category: 'place',
      severity: 'critical',
      title: `Place changed (${prevPlaceName} → ${currPlaceName})`,
      detail: `Clip ${currNum} schedules ${currPlaceName} after ${prevPlaceName} without marking New scene.`,
    });
  } else if (placeDropped) {
    addFinding({
      code: 'place_dropped',
      category: 'place',
      severity: 'warning',
      title: `Dropped place (${prevPlaceName})`,
      detail: `Clip ${currNum} omits Clip ${prevNum}'s scheduled place (${prevPlaceName}) in the same scene.`,
    });
  }

  if (unannouncedEntityIds.length) {
    const names = unannouncedEntityIds.map((id) => entityName(entityMap, id)).join(', ');
    addFinding({
      code: 'unannounced_character_pop_in',
      category: 'cast',
      severity: 'critical',
      title: `Unannounced character (${names})`,
      detail: `${names} appears in Clip ${currNum} without being in Clip ${prevNum} or having an entrance/reveal cue in Shot 1.`,
      metric: {entityIds: unannouncedEntityIds},
    });
  }

  if (droppedEntityIds.length && (join !== 'cut' || currEntities.size === 0)) {
    const names = droppedEntityIds.map((id) => entityName(entityMap, id)).join(', ');
    addFinding({
      code: 'cast_dropped',
      category: 'cast',
      severity: 'warning',
      title: `On-set cast dropped (${names})`,
      detail: `${names} was on-set in Clip ${prevNum} without an exit cue and is missing from Clip ${currNum}.`,
      metric: {entityIds: droppedEntityIds},
    });
  }

  const activeBridge = inspectActiveBridge(timeline, boxIndex);
  const activeOpeningPatch = inspectActiveOpeningPatch(timeline, boxIndex);

  if (join === 'cut' && memoryMode === 'off') {
    addFinding({
      code: 'cut_memory_off',
      category: 'memory',
      severity: 'warning',
      title: 'Same-scene Cut has Visual Memory off',
      detail: `Clip ${currNum} cuts within the same scene with memory="off", giving H3 zero visual memory of Clip ${prevNum}.`,
    });
  } else if (join !== 'cut' && memoryMode === 'scene' && model.sceneHasPriorContinuation(timeline, boxIndex)) {
    addFinding({
      code: 'stale_scene_root_memory',
      category: 'memory',
      severity: 'advisory',
      title: 'Scene memory replays Clip 1 Frame 0',
      detail: 'Multi-hop continuation uses memory="scene", which can pull exited Clip 1 postures or people back into frame; "scene_tail" tracks the latest state.',
    });
  }

  const recommendedSeamMode = selectSmartSeamMode(findings, metrics);
  const recommendedMemoryMode = selectRecommendedMemoryMode(timeline, boxIndex, prevBox, box, entityMap);

  const hasDisconnection = findings.length > 0;
  let severity = 'none';
  for (const f of findings) {
    if (SEVERITY_RANK[f.severity] > SEVERITY_RANK[severity]) severity = f.severity;
  }

  if (!hasDisconnection) {
    return {
      applicable: true,
      hasDisconnection: false,
      severity: 'none',
      boxIndex,
      boxId: box.id,
      prevBoxIndex,
      prevBoxId: prevBox.id,
      joinKind: join,
      memoryMode,
      recommendedSeamMode,
      recommendedMemoryMode,
      summary: `Join from Clip ${prevNum} to Clip ${currNum} has no detected continuity disconnections.`,
      findings: [],
      metrics,
      scheduleDiff,
      activeBridge,
      activeOpeningPatch,
      recipes: [],
    };
  }

  // 4. Score & rank the 4 non-destructive 1-Click Repair Recipes
  const codes = new Set(findings.map((f) => f.code));
  const editWin = chooseEditBridgeWindow(timeline, prevBoxIndex, boxIndex);
  const patchWin = chooseOpeningPatchWindow(timeline, boxIndex);
  const prevRendered = Boolean(prevStatusBox?.video || ['done', 'outdated'].includes(prevStatusBox?.status));
  const currRendered = Boolean(statusBox?.video || ['done', 'outdated'].includes(statusBox?.status));

  const bridgePrompt = buildBridgeRepairPrompt({
    prevIndex: prevBoxIndex,
    boxIndex,
    prevBox,
    seamMode: recommendedSeamMode,
    findings,
    scheduleDiff,
    entityMap,
  });
  const patchPrompt = buildOpeningPatchRepairPrompt({
    prevIndex: prevBoxIndex,
    prevBox,
    inFrame: patchWin.inFrame,
    outFrame: patchWin.outFrame,
    findings,
    scheduleDiff,
    entityMap,
  });
  const anchorText = buildShot1ContinuityAnchor({
    prevIndex: prevBoxIndex,
    prevBox,
    findings,
    scheduleDiff,
    entityMap,
  });

  let bridgeScore = 50;
  if (codes.has('vision_join_problem')) bridgeScore += 42;
  if (codes.has('motion_speed_jump')) bridgeScore += 38;
  if (codes.has('exposure_step')) bridgeScore += 34;
  if (codes.has('contrast_flash')) bridgeScore += 30;
  if (codes.has('tail_changed')) bridgeScore += 40;
  if (codes.has('stale_continuation')) bridgeScore += 35;
  if (codes.has('mixed_protection') || codes.has('vignette_shift')) bridgeScore += 22;
  if (codes.has('unannounced_character_pop_in')) bridgeScore += 18;
  if (activeBridge?.exists && activeBridge.mode === 'edit' && !activeBridge.bypassed) bridgeScore -= 12;
  if (!editWin.available) bridgeScore = -10;

  let patchScore = 45;
  if (codes.has('seam_freeze')) patchScore += 48;
  if (codes.has('unannounced_character_pop_in')) patchScore += 44;
  if (codes.has('vision_entity_problem')) patchScore += 36;
  if (codes.has('contrast_flash')) patchScore += 28;
  if (codes.has('vision_join_problem')) patchScore += 26;
  if (codes.has('exposure_step')) patchScore += 20;
  if (activeOpeningPatch?.exists) patchScore -= 10;
  if (!patchWin.available) patchScore = -10;

  let anchorScore = 40;
  if (codes.has('cut_memory_off')) anchorScore += 48;
  if (codes.has('place_dropped')) anchorScore += 42;
  if (codes.has('cast_dropped')) anchorScore += 40;
  if (codes.has('stale_scene_root_memory')) anchorScore += 38;
  if (codes.has('scene_drift')) anchorScore += 30;
  if (codes.has('vision_place_problem')) anchorScore += 34;
  if (codes.has('unannounced_character_pop_in')) anchorScore += 26;
  if (codes.has('place_changed_without_new_scene')) anchorScore += 28;
  const anchorAvailable = !box.imported && !box.freeze;
  if (!anchorAvailable) anchorScore = -10;

  let newSceneScore = 15;
  if (codes.has('place_changed_without_new_scene')) newSceneScore += 85;
  if (codes.has('vision_place_problem')) newSceneScore += 25;
  if (codes.has('exposure_step') && Math.abs(metrics.adjacentLumaStep ?? 0) >= LIGHTNESS_STEP_CRITICAL) {
    newSceneScore += 18;
  }

  const seamModeLabel = {
    auto: 'Auto',
    motion_blur: 'Motion blur',
    rack_focus: 'Rack focus',
    foreground_pass: 'Foreground pass',
  }[recommendedSeamMode] ?? recommendedSeamMode;

  const rawRecipes = [
    {
      id: 'stitch_edit_bridge',
      score: bridgeScore,
      available: editWin.available,
      disabledReason: editWin.disabledReason,
      title: activeBridge?.exists && activeBridge.mode === 'edit'
        ? 'Refine In-Place AI Seam Bridge (0s)'
        : 'Stitch with In-Place AI Seam Bridge (0s)',
      badge: `${editWin.totalFrames}f (${editWin.leftFrames}+${editWin.rightFrames}) · +0.00 s · ${seamModeLabel}`,
      rationale: `Replaces ${editWin.leftFrames}f of Clip ${prevNum} and ${editWin.rightFrames}f of Clip ${currNum} in-place (${seamModeLabel} seam cue, zero timing shift, preserves locked audio)${!prevRendered || !currRendered ? ' — render both clips before rendering the bridge' : ''}.`,
      params: {
        mode: 'edit',
        seamMode: recommendedSeamMode,
        audioMode: 'keep_original',
        totalFrames: editWin.totalFrames,
        leftFrames: editWin.leftFrames,
        rightFrames: editWin.rightFrames,
        prompt: bridgePrompt,
      },
    },
    {
      id: 'opening_chunk_patch',
      score: patchScore,
      available: patchWin.available,
      disabledReason: patchWin.disabledReason,
      title: activeOpeningPatch?.exists
        ? `Refine Opening ${patchWin.outFrame - patchWin.inFrame}f Patch`
        : `Surgical Opening ${patchWin.outFrame - patchWin.inFrame}f Patch`,
      badge: `Frames ${patchWin.inFrame}–${patchWin.outFrame} · Keep ending`,
      rationale: `Prepares a [${patchWin.inFrame}, ${patchWin.outFrame}] opening chunk patch on Clip ${currNum} anchored to Clip ${prevNum}'s outgoing state so the rest of Clip ${currNum} stays untouched.`,
      params: {
        patchKind: 'ai_chunk',
        inFrame: patchWin.inFrame,
        outFrame: patchWin.outFrame,
        guideFrame: patchWin.inFrame,
        prompt: patchPrompt,
      },
    },
    {
      id: 'anchor_memory_place_shot1',
      score: anchorScore,
      available: anchorAvailable,
      disabledReason: anchorAvailable ? '' : 'Prompt & visual memory anchoring is unavailable on imported or freeze clips.',
      title: 'Anchor Memory, Place & Shot-1 Continuity',
      badge: `Memory → ${recommendedMemoryMode}${prevPlaceName && (placeDropped || placeChanged) ? ` · ${prevPlaceName}` : ''}`,
      rationale: CONTINUITY_PROMPT_COPY.anchorRationale(recommendedMemoryMode, prevNum),
      params: {
        targetMemory: recommendedMemoryMode,
        syncPlaceId: prevPlaceId,
        carryEntityIds: [...new Set([...carriedEntityIds, ...droppedEntityIds])],
        anchorText,
      },
    },
    {
      id: 'mark_new_scene',
      score: newSceneScore,
      available: true,
      disabledReason: '',
      title: 'Mark Explicit New scene',
      badge: 'Join → New scene',
      rationale: placeChanged
        ? `Converts Clip ${currNum} into an explicit scene break (${prevPlaceName} → ${currPlaceName}) so scene drift and continuity checks reset cleanly here.`
        : `Converts Clip ${currNum} into an explicit scene/location break so Clip ${currNum} starts a fresh scene anchor.`,
      params: {
        joinKind: 'new_scene',
      },
    },
  ];

  rawRecipes.sort((a, b) => {
    if (a.available !== b.available) return a.available ? -1 : 1;
    return b.score - a.score;
  });

  let flaggedRecommended = false;
  const recipes = rawRecipes.map((recipe, idx) => {
    const recommended = !flaggedRecommended && recipe.available;
    if (recommended) flaggedRecommended = true;
    return {
      ...recipe,
      rank: idx + 1,
      recommended,
    };
  });

  const leadTitles = findings.slice(0, 2).map((f) => f.title).join(' · ');
  const extraCount = findings.length > 2 ? ` (+${findings.length - 2} more)` : '';
  const summary = `Clip ${prevNum} → Clip ${currNum} (${join}): ${leadTitles}${extraCount}.`;

  return {
    applicable: true,
    hasDisconnection: true,
    severity,
    boxIndex,
    boxId: box.id,
    prevBoxIndex,
    prevBoxId: prevBox.id,
    joinKind: join,
    memoryMode,
    recommendedSeamMode,
    recommendedMemoryMode,
    summary,
    findings,
    metrics,
    scheduleDiff,
    activeBridge,
    activeOpeningPatch,
    recipes,
  };
}

/**
 * Recipe 1 pure mutator: configures an In-Place (`mode: 'edit'`, 0s) Seam Bridge between Clip `N-1` and Clip `N`.
 */
export function applyEditBridgeRecipe(state, boxIndex, options = {}) {
  const box = state?.boxes?.[boxIndex];
  const prevBoxIndex = resolvePrevBoxIndex(state, boxIndex);
  if (!box || prevBoxIndex === null) {
    throw new Error('In-place seam bridge requires a clip with a preceding clip on the same track.');
  }
  const context = Number.isInteger(options.context) && options.context > 0 ? options.context : 39;
  const diagnosis = options.diagnosis ?? diagnoseClipJoin(state, options.statusBox, options.prevStatusBox, boxIndex);
  const win = chooseEditBridgeWindow(state, prevBoxIndex, boxIndex);
  if (!win.available) throw new Error(win.disabledReason);

  const seamMode = model.BRIDGE_SEAM_MODES.includes(options.seamMode)
    ? options.seamMode
    : (model.BRIDGE_SEAM_MODES.includes(diagnosis.recommendedSeamMode) ? diagnosis.recommendedSeamMode : 'auto');
  const audioMode = model.BRIDGE_AUDIO_MODES.includes(options.audioMode) ? options.audioMode : 'keep_original';
  const totalFrames = Number.isInteger(options.totalFrames) ? options.totalFrames : win.totalFrames;
  const leftFrames = Number.isInteger(options.leftFrames) ? options.leftFrames : win.leftFrames;

  // Bridges in timeline.py require a fresh cut (`cut: true`); keep it same-scene (`new_scene` unset).
  if (!box.cut || box.new_scene) {
    const note = box.join?.note ?? '';
    model.setJoin(state, boxIndex, 'cut', note, context);
    if (!box.memory || box.memory === 'off') {
      box.memory = diagnosis.recommendedMemoryMode || 'scene_tail';
    }
  }

  const recipePrompt = typeof options.prompt === 'string'
    ? options.prompt
    : (diagnosis.recipes?.find((r) => r.id === 'stitch_edit_bridge')?.params?.prompt ?? '');

  let bridge = model.bridgeOf(state, boxIndex);
  if (!bridge) {
    const rightFrames = Math.max(1, totalFrames - leftFrames);
    bridge = model.insertBridge(state, boxIndex, 'edit', {
      frames: totalFrames,
      left: leftFrames,
      right: rightFrames,
      seam_mode: seamMode,
      audio_mode: audioMode,
      prompt: recipePrompt,
    });
    model.setEditCoverage(bridge, totalFrames, leftFrames);
  } else {
    if (model.bridgeMode(bridge) !== 'edit') {
      model.setBridgeMode(state, boxIndex, 'edit');
    }
    delete bridge.bypass;
    model.setEditCoverage(bridge, totalFrames, leftFrames);
    bridge.seam_mode = seamMode;
    bridge.audio_mode = audioMode;
    if (options.overwritePrompt === true || !String(bridge.prompt ?? '').trim()) {
      bridge.prompt = recipePrompt;
    }
  }

  state.requires = model.requiredFeatures(state);
  return {
    recipeId: 'stitch_edit_bridge',
    boxIndex,
    boxId: box.id,
    bridge,
    seamMode: bridge.seam_mode,
    totalFrames: bridge.left + bridge.right,
    leftFrames: bridge.left,
    rightFrames: bridge.right,
  };
}

/**
 * Recipe 2 pure mutator: prepares a `[trimIn, trimIn + 17]` opening `ai_chunk` or `keyframe_chunk` patch on Clip `N`.
 */
export function applyOpeningPatchRecipe(state, boxIndex, options = {}) {
  const box = state?.boxes?.[boxIndex];
  const prevBoxIndex = resolvePrevBoxIndex(state, boxIndex);
  if (!box || prevBoxIndex === null) {
    throw new Error('Opening continuity patch requires a clip with a preceding clip on the same track.');
  }
  const win = chooseOpeningPatchWindow(state, boxIndex);
  if (!win.available) throw new Error(win.disabledReason);

  const kind = options.patchKind === 'keyframe_chunk' ? 'keyframe_chunk' : 'ai_chunk';
  const context = Number.isInteger(options.context) && options.context > 0 ? options.context : 39;
  const diagnosis = options.diagnosis ?? diagnoseClipJoin(state, options.statusBox, options.prevStatusBox, boxIndex);
  const recipePrompt = typeof options.prompt === 'string'
    ? options.prompt
    : (diagnosis.recipes?.find((r) => r.id === 'opening_chunk_patch')?.params?.prompt
      ?? buildOpeningPatchRepairPrompt({
        prevIndex: prevBoxIndex,
        prevBox: state.boxes[prevBoxIndex],
        inFrame: win.inFrame,
        outFrame: win.outFrame,
        findings: diagnosis.findings ?? [],
        scheduleDiff: diagnosis.scheduleDiff ?? {
          prevPlaceName: '',
          currPlaceName: '',
          carriedEntityIds: [],
          unannouncedEntityIds: [],
        },
        entityMap: entityMapOf(state),
      }));

  const rendered = model.renderedFrames(state, boxIndex);
  const clipContext = model.isFresh(state, boxIndex) ? 0 : context;
  const carryBudget = Math.max(model.GRID_BASE, context);
  let snapped = null;
  try {
    snapped = model.computeSnappedPatchWindow(
      rendered,
      clipContext,
      win.inFrame,
      win.outFrame,
      'keep_ending',
      carryBudget,
      model.maxFrames(state),
    );
  } catch {
    snapped = null;
  }

  const existing = (box.patches ?? []).find((p) => !p.bypass
    && p.in_frame === win.inFrame
    && p.out_frame === win.outFrame
    && (p.kind === 'ai_chunk' || p.kind === 'keyframe_chunk'));

  let patchId;
  if (existing) {
    const updated = model.updatePatch(state, boxIndex, existing.id, {
      kind,
      ...(kind === 'keyframe_chunk' ? {guide_frame: win.inFrame} : {}),
      snapped_start: snapped?.snapped_start ?? existing.snapped_start ?? null,
      snapped_end: snapped?.snapped_end ?? existing.snapped_end ?? null,
      prompt: (options.overwritePrompt === true || !String(existing.prompt ?? '').trim())
        ? recipePrompt
        : existing.prompt,
    }, {bypassOverlapping: true});
    patchId = updated.id;
  } else {
    patchId = model.addPatch(state, boxIndex, {
      kind,
      in_frame: win.inFrame,
      out_frame: win.outFrame,
      ...(kind === 'keyframe_chunk' ? {guide_frame: win.inFrame} : {}),
      snapped_start: snapped?.snapped_start ?? null,
      snapped_end: snapped?.snapped_end ?? null,
      exit_mode: 'keep_ending',
      audio_mode: 'keep_original',
      prompt: recipePrompt,
    }, {bypassOverlapping: true});
  }

  state.requires = model.requiredFeatures(state);
  const patch = (box.patches ?? []).find((p) => p.id === patchId) ?? null;
  return {
    recipeId: 'opening_chunk_patch',
    boxIndex,
    boxId: box.id,
    patchId,
    patchKind: kind,
    inFrame: win.inFrame,
    outFrame: win.outFrame,
    patch,
  };
}

function injectAnchorIntoPlainPrompt(rawPrompt, anchorSentence) {
  const anchor = cleanSentence(anchorSentence);
  if (!anchor) return rawPrompt;
  const text = String(rawPrompt ?? '');
  const coreCheck = stripEndPunct(anchor).slice(0, 48).toLowerCase();
  if (coreCheck && text.toLowerCase().includes(coreCheck)) return text;
  if (!text.trim()) return anchor;
  const shot1Match = /(\[Shot\s+1\][ \t]*)/i.exec(text);
  if (shot1Match) {
    const insertAt = shot1Match.index + shot1Match[0].length;
    const after = text.slice(insertAt);
    const sep = after.startsWith('\n') ? '\n' : ' ';
    return `${text.slice(0, insertAt)}${sep === '\n' ? `\n${anchor}` : `${anchor} `}${after.replace(/^[ \t]+/, '')}`;
  }
  return `${anchor} ${text.trim()}`;
}

/**
 * Recipe 3 pure mutator: upgrades memory (`off` -> `scene`/`scene_tail`/`cast`, or multi-hop `scene` -> `scene_tail`),
 * syncs `schedule.place` & carried cast from Clip `N-1`, and injects a positive CFG=1 Shot 1 continuity anchor.
 */
export function applyAnchorContinuityRecipe(state, boxIndex, options = {}) {
  const box = state?.boxes?.[boxIndex];
  const prevBoxIndex = resolvePrevBoxIndex(state, boxIndex);
  if (!box || prevBoxIndex === null) {
    throw new Error('Continuity anchoring requires a clip with a preceding clip on the same track.');
  }
  if (box.imported === true || box.freeze) {
    throw new Error('Prompt & visual memory anchoring is unavailable on imported or freeze clips.');
  }

  const prevBox = state.boxes[prevBoxIndex];
  const entityMap = entityMapOf(state);
  const diagnosis = options.diagnosis ?? diagnoseClipJoin(state, options.statusBox, options.prevStatusBox, boxIndex);
  const targetMemory = options.targetMemory || diagnosis.recommendedMemoryMode || 'scene_tail';

  // 1. Upgrade disconnected memory mode
  if (!box.memory || box.memory === 'off'
    || (!box.cut && box.memory === 'scene' && model.sceneHasPriorContinuation(state, boxIndex))) {
    box.memory = targetMemory;
  }

  // 2. Sync `schedule.place` & carried cast entities from Clip N-1
  const prevPlace = resolvePlaceId(prevBox, entityMap);
  const prevSchedEntities = Array.isArray(prevBox.schedule?.entities)
    ? prevBox.schedule.entities.filter((id) => typeof id === 'string' && id.trim())
    : [];
  if (prevPlace || prevSchedEntities.length) {
    box.schedule = record(box.schedule) ? structuredClone(box.schedule) : {entities: []};
    box.schedule.entities = Array.isArray(box.schedule.entities)
      ? box.schedule.entities.filter((id) => typeof id === 'string' && id.trim())
      : [];
    if (prevPlace && (!box.schedule.place || options.overwritePlace === true)) {
      box.schedule.place = prevPlace;
    }
    for (const id of prevSchedEntities) {
      if (entityMap.get(id)?.kind === 'place') continue;
      if (!box.schedule.entities.includes(id)) box.schedule.entities.push(id);
    }
  }

  // Carry any missing `<Subject N>` cast bindings referenced in Clip N's prompt
  if (record(prevBox.cast)) {
    const currText = boxPromptText(box);
    for (const [subjectTag, entityId] of Object.entries(prevBox.cast)) {
      if (typeof entityId !== 'string' || !entityId.trim()) continue;
      if (currText.includes(subjectTag)) {
        box.cast = record(box.cast) ? {...box.cast} : {};
        if (!box.cast[subjectTag]) box.cast[subjectTag] = entityId;
      }
    }
  }

  // 3. Inject positive CFG=1 Shot 1 continuity anchor (structured `prompt_spec` or plain `prompt`)
  const anchorText = cleanSentence(
    options.anchorText
    ?? diagnosis.recipes?.find((r) => r.id === 'anchor_memory_place_shot1')?.params?.anchorText
    ?? buildShot1ContinuityAnchor({
      prevIndex: prevBoxIndex,
      prevBox,
      findings: diagnosis.findings ?? [],
      scheduleDiff: diagnosis.scheduleDiff ?? {
        prevPlaceName: '',
        currPlaceName: '',
        carriedEntityIds: [],
        droppedEntityIds: [],
        unannouncedEntityIds: [],
      },
      entityMap,
    }),
  );

  if (record(box.prompt_spec) || (!String(box.prompt ?? '').trim() && options.preferStructured === true)) {
    const spec = record(box.prompt_spec)
      ? normalizePromptSpec(box.prompt_spec)
      : createEmptyPromptSpec({advanced: true});
    // Enable `advanced` so `compilePromptSpec` emits `shots[0].continuity.continuity` & `initial_state` into `box.prompt`.
    spec.advanced = true;
    if (!Array.isArray(spec.shots) || !spec.shots.length) {
      spec.shots = createEmptyPromptSpec({advanced: true}).shots;
    }
    const shot1 = spec.shots[0];
    shot1.continuity ??= {continuity: '', recovery: ''};
    const existingCont = String(shot1.continuity.continuity || '').trim();
    const coreCheck = stripEndPunct(anchorText).slice(0, 48).toLowerCase();
    if (!existingCont) {
      shot1.continuity.continuity = anchorText;
    } else if (coreCheck && !existingCont.toLowerCase().includes(coreCheck)) {
      shot1.continuity.continuity = `${cleanSentence(existingCont)} ${anchorText}`;
    }
    const unannounced = diagnosis.scheduleDiff?.unannouncedEntityIds ?? [];
    if (unannounced.length) {
      const names = unannounced.map((id) => entityName(entityMap, id)).filter(Boolean).join(' and ');
      shot1.action_chain ??= {
        initial_state: '',
        trigger: '',
        primary_action: '',
        additional_actions: [],
        displacement: '',
        contact_or_reaction: '',
        final_state: '',
      };
      if (names && !ENTRANCE_CUE_RE.test(shot1TextOf({prompt_spec: spec}))) {
        const entranceCue = `${names} steps naturally into the frame from the doorway.`;
        shot1.action_chain.initial_state = shot1.action_chain.initial_state
          ? `${cleanSentence(shot1.action_chain.initial_state)} ${entranceCue}`
          : entranceCue;
      }
    }
    const normalized = normalizePromptSpec(spec);
    const sharedText = String(state.prompt ?? '');
    const definedTargets = new Set(
      (normalized.subject_definitions ?? []).map((item) => String(item?.target ?? '').trim()).filter(Boolean),
    );
    const compiledForScan = compilePromptSpec(normalized);
    const referencedTags = [...new Set(compiledForScan.match(/<Subject [1-9]\d*>/g) ?? [])];
    const prevDefs = Array.isArray(prevBox?.prompt_spec?.subject_definitions)
      ? prevBox.prompt_spec.subject_definitions
      : [];
    let defsAdded = false;
    for (const tag of referencedTags) {
      if (definedTargets.has(tag) || sharedText.includes(tag)) continue;
      const fromPrev = prevDefs.find((d) => String(d?.target ?? '').trim() === tag && String(d?.description ?? '').trim());
      if (fromPrev) {
        normalized.subject_definitions.push(structuredClone(fromPrev));
        definedTargets.add(tag);
        defsAdded = true;
        continue;
      }
      const mappedId = box.cast?.[tag] ?? prevBox?.cast?.[tag];
      const ent = mappedId ? entityMap.get(mappedId) : null;
      if (ent && (ent.description || ent.name)) {
        const desc = ent.name && ent.description ? `${ent.name}, ${ent.description}` : (ent.description || ent.name);
        const slot = Array.isArray(ent.pictures) && ent.pictures[0] ? String(ent.pictures[0]).replace(/^@/, '') : '';
        normalized.subject_definitions.push({
          target: tag,
          description: desc,
          sources: slot ? [{slot, role: ent.kind === 'prop' ? 'prop' : 'character'}] : [],
        });
        definedTargets.add(tag);
        defsAdded = true;
      }
    }
    const finalSpec = defsAdded ? normalizePromptSpec(normalized) : normalized;
    box.prompt_spec = finalSpec;
    box.prompt = compilePromptSpec(finalSpec);
  } else {
    let nextPrompt = injectAnchorIntoPlainPrompt(box.prompt, anchorText);
    const unannounced = diagnosis.scheduleDiff?.unannouncedEntityIds ?? [];
    if (unannounced.length && !ENTRANCE_CUE_RE.test(nextPrompt)) {
      const names = unannounced.map((id) => entityName(entityMap, id)).filter(Boolean).join(' and ');
      if (names) {
        nextPrompt = injectAnchorIntoPlainPrompt(nextPrompt, `${names} enters naturally into the frame.`);
      }
    }
    box.prompt = nextPrompt;
  }

  state.requires = model.requiredFeatures(state);
  return {
    recipeId: 'anchor_memory_place_shot1',
    boxIndex,
    boxId: box.id,
    memory: box.memory,
    place: box.schedule?.place ?? null,
    entities: [...(box.schedule?.entities ?? [])],
    anchorText,
  };
}

/**
 * Recipe 4 pure mutator: converts Clip `N`'s join to explicit `new_scene`.
 */
export function applyMarkNewSceneRecipe(state, boxIndex, options = {}) {
  const box = state?.boxes?.[boxIndex];
  const prevBoxIndex = resolvePrevBoxIndex(state, boxIndex);
  if (!box || prevBoxIndex === null) {
    throw new Error('Marking New scene requires a clip after the first clip on its track.');
  }
  const context = Number.isInteger(options.context) && options.context > 0 ? options.context : 39;
  const note = typeof options.note === 'string' ? options.note : (box.join?.note ?? '');
  model.setJoin(state, boxIndex, 'new_scene', note, context);
  if (box.memory === 'scene' || box.memory === 'scene_tail') {
    box.memory = 'off';
  }
  state.requires = model.requiredFeatures(state);
  return {
    recipeId: 'mark_new_scene',
    boxIndex,
    boxId: box.id,
    joinKind: model.joinKind(box),
  };
}

export function canDraftBridgeWithAI(editor) {
  return Boolean(
    typeof editor?.bridges?.draftWithAI === 'function'
    || typeof editor?.host?.draftBridge === 'function'
    || typeof editor?.host?.storyClient?.draftBridge === 'function',
  );
}

/**
 * Triggers existing `/h3c/story/bridge-draft` for the active bridge into `boxIndex` (never auto-queues GPU renders).
 */
export async function draftJoinBridgeWithAI(editor, boxIndex = editor?.selected) {
  if (!editor?.state?.boxes?.[boxIndex]) return null;
  if (editor.readOnly?.length || editor.promptDraftsReady?.() === false) return null;
  const box = editor.state.boxes[boxIndex];
  const bridge = model.bridgeOf(editor.state, boxIndex);
  if (!bridge || model.isReplacement(bridge)) return null;

  if (editor.selected === boxIndex && typeof editor.bridges?.draftWithAI === 'function'
    && (typeof editor.host?.draftBridge === 'function' || typeof editor.host?.storyClient?.draftBridge === 'function')) {
    return editor.bridges.draftWithAI();
  }

  const prevIdx = resolvePrevBoxIndex(editor.state, boxIndex);
  if (prevIdx === null) return null;
  const beforeBox = editor.state.boxes[prevIdx];
  const mode = model.bridgeMode(bridge);
  const isEdit = mode === 'edit';
  const isFlf = mode === 'flf2va';

  let result = null;
  if (typeof editor.host?.draftBridge === 'function') {
    result = await editor.host.draftBridge({
      beforeBoxId: beforeBox.id,
      afterBoxId: box.id,
      bridgeMode: mode,
      ...(isEdit ? {leftFrames: bridge.left, rightFrames: bridge.right, audioMode: bridge.audio_mode ?? 'keep_original'}
        : {bridgeFrames: bridge.frames}),
      ...(bridge.camera ? {camera: structuredClone(bridge.camera)} : {}),
      ...(isEdit || isFlf ? {seamMode: bridge.seam_mode ?? 'auto'} : {}),
    });
  } else if (typeof editor.host?.storyClient?.draftBridge === 'function') {
    result = await editor.host.storyClient.draftBridge({
      timeline: JSON.parse(model.serialize(editor.state)),
      before_box_id: beforeBox.id,
      after_box_id: box.id,
      bridge_mode: mode,
      ...(isEdit ? {left_frames: bridge.left, right_frames: bridge.right, audio_mode: bridge.audio_mode ?? 'keep_original'}
        : {bridge_frames: bridge.frames}),
      ...(bridge.camera ? {camera: structuredClone(bridge.camera)} : {}),
      ...(isEdit || isFlf ? {seam_mode: bridge.seam_mode ?? 'auto'} : {}),
    });
  } else {
    throw new Error('AI Draft Bridge is unavailable on this host.');
  }

  const drafted = String(result?.prompt ?? '').trim();
  if (!drafted) throw new Error(result?.error || 'AI returned an empty bridge prompt.');
  const liveIdx = editor.state.boxes.findIndex((b) => b.id === box.id);
  const liveBridge = liveIdx >= 0 ? model.bridgeOf(editor.state, liveIdx) : null;
  if (liveBridge) {
    commitWithUndoToast(editor, () => {
      liveBridge.prompt = drafted;
      return liveIdx + 1;
    }, {
      toast: (clipNum) => `Drafted bridge prompt for Clip ${clipNum}`,
    });
  }
  return result;
}

/**
 * Undo-safe 1-Click Repair Executor on `editor`.
 * Prepares exact timeline state and focuses the matching Studio panel/inspector without ever auto-queuing GPU renders.
 */
export function executeJoinRepair(editor, recipeId, options = {}) {
  if (!editor?.state?.boxes) return {ok: false, reason: 'missing_editor', error: 'Timeline editor is unavailable.'};
  if (editor.readOnly?.length || editor.promptDraftsReady?.() === false) {
    return {ok: false, reason: 'readonly', error: 'Timeline is currently read-only.'};
  }
  const boxIndex = Number.isInteger(options.boxIndex) ? options.boxIndex : editor.selected;
  const box = editor.state.boxes[boxIndex];
  if (!box) return {ok: false, reason: 'missing_box', error: 'Select a clip first.'};
  const prevBoxIndex = resolvePrevBoxIndex(editor.state, boxIndex);
  if (prevBoxIndex === null) {
    return {ok: false, reason: 'first_clip', error: 'First clip on track has no incoming join.'};
  }

  const statusBox = options.statusBox ?? editor.statusOf?.(box) ?? null;
  const prevStatusBox = options.prevStatusBox ?? editor.statusOf?.(editor.state.boxes[prevBoxIndex]) ?? null;
  const context = editor.host?.context?.() ?? 39;
  const diagnosis = options.diagnosis ?? diagnoseClipJoin(editor.state, statusBox, prevStatusBox, boxIndex);

  const stateBackup = structuredClone(editor.state);
  try {
    const outcome = commitWithUndoToast(editor, () => {
      let applied;
      if (recipeId === 'stitch_edit_bridge') {
        applied = applyEditBridgeRecipe(editor.state, boxIndex, {...options, context, diagnosis, statusBox, prevStatusBox});
      } else if (recipeId === 'opening_chunk_patch') {
        applied = applyOpeningPatchRecipe(editor.state, boxIndex, {...options, context, diagnosis, statusBox, prevStatusBox});
      } else if (recipeId === 'anchor_memory_place_shot1') {
        applied = applyAnchorContinuityRecipe(editor.state, boxIndex, {...options, context, diagnosis, statusBox, prevStatusBox});
      } else if (recipeId === 'mark_new_scene') {
        applied = applyMarkNewSceneRecipe(editor.state, boxIndex, {...options, context, diagnosis, statusBox, prevStatusBox});
      } else {
        throw new Error(`Unknown join repair recipe: ${recipeId}`);
      }

      editor.selected = boxIndex;
      if ('selectionAnchor' in editor) editor.selectionAnchor = boxIndex;
      if (editor.selectedIds instanceof Set) editor.selectedIds = new Set([box.id]);
      return applied;
    }, {
      toast: (applied) => {
        if (recipeId === 'stitch_edit_bridge') {
          return `Prepared seam bridge on Clip ${boxIndex + 1} (${applied.totalFrames}f)`;
        }
        if (recipeId === 'opening_chunk_patch') {
          const kindLabel = applied.patchKind === 'keyframe_chunk' ? 'Keyframe Fix' : 'AI Chunk';
          return `Prepared opening ${kindLabel} patch on Clip ${boxIndex + 1}`;
        }
        if (recipeId === 'anchor_memory_place_shot1') {
          return `Anchored visual memory and continuity on Clip ${boxIndex + 1}`;
        }
        if (recipeId === 'mark_new_scene') {
          return `Marked Clip ${boxIndex + 1} as New scene`;
        }
        return `Applied join repair on Clip ${boxIndex + 1}`;
      },
    });
    if (!outcome.committed) {
      editor.state = stateBackup;
      if (outcome.readOnly) {
        return {ok: false, reason: 'readonly', error: 'Timeline is currently read-only.'};
      }
      return {ok: false, reason: 'commit_failed', error: editor.followNote || 'Could not commit timeline changes.'};
    }
    const applied = outcome.result;

    let message = '';
    if (recipeId === 'stitch_edit_bridge') {
      if (typeof editor.openBridgeFor === 'function') {
        editor.openBridgeFor(boxIndex);
      } else {
        editor.setTab?.('box');
        if (editor.bridgeDetails) editor.bridgeDetails.open = true;
        editor.inspect?.({kind: 'clip', box: box.id});
      }
      message = `Prepared 0s In-Place Seam Bridge (${applied.totalFrames}f, ${applied.seamMode}). Review prompt & click Render bridge, or Ctrl+Z to undo.`;
    } else if (recipeId === 'opening_chunk_patch') {
      editor.inspect?.({kind: 'patch', boxId: box.id, patchId: applied.patchId});
      const kindLabel = applied.patchKind === 'keyframe_chunk' ? 'Keyframe Fix' : 'AI Chunk';
      message = `Prepared [${applied.inFrame}, ${applied.outFrame}] opening ${kindLabel} patch. Review prompt in Patch Inspector & render when ready, or Ctrl+Z to undo.`;
    } else if (recipeId === 'anchor_memory_place_shot1') {
      editor.promptForm?.render?.();
      if (typeof editor.focusClipPrompt === 'function') editor.focusClipPrompt();
      else editor.setTab?.('prompt');
      editor.inspect?.({kind: 'clip', box: box.id});
      message = `Anchored visual memory ("${applied.memory}"), place/cast schedule, and Shot 1 continuity. Review prompt & Retake when ready, or Ctrl+Z to undo.`;
    } else if (recipeId === 'mark_new_scene') {
      editor.setTab?.('box');
      editor.inspect?.({kind: 'clip', box: box.id});
      message = 'Marked clip as an explicit New scene break (Ctrl+Z to undo).';
    }

    return {ok: true, ...applied, message};
  } catch (error) {
    editor.state = stateBackup;
    return {ok: false, reason: 'error', error: error?.message ?? String(error)};
  }
}

export class JoinRepairAssistant {
  constructor(editor, {onApplied = null} = {}) {
    injectStyle();
    this.editor = editor;
    this.onApplied = onApplied;
    this.open = false;
    this.forceOpen = false;
    this.boxId = null;
    this.feedback = null;
    this.draftingBridge = false;

    this.root = el('div', 'h3jr-root');
    this.root.hidden = true;
    this.root.setAttribute('aria-label', 'AI Continuity Doctor and Join Repair Assistant');

    this.titleEl = el('span', 'h3jr-title', 'AI Continuity Doctor');
    this.sevEl = el('span', 'h3jr-sev');
    const closeBtn = button('Close', 'Hide join repair recipes', () => this.setOpen(false));
    const head = el('div', 'h3jr-head');
    head.append(this.titleEl, this.sevEl, closeBtn);

    this.summaryEl = el('div', 'h3jr-summary');
    this.findingsEl = el('ul', 'h3jr-findings');
    this.findingsEl.setAttribute('aria-label', 'Detected join continuity findings');
    this.recipesEl = el('div', 'h3jr-recipes');
    this.statusEl = el('div', 'h3jr-status');
    this.statusEl.setAttribute('role', 'status');
    this.statusEl.hidden = true;

    this.root.append(head, this.summaryEl, this.findingsEl, this.recipesEl, this.statusEl);
  }

  currentDiagnosis() {
    const editor = this.editor;
    const boxes = editor?.state?.boxes;
    if (!Array.isArray(boxes) || !boxes.length) return null;
    const box = editor.box?.();
    if (!box) return null;
    const boxIndex = boxes.findIndex((item) => item?.id === box.id);
    if (boxIndex < 0) return null;
    const prevIdx = resolvePrevBoxIndex(editor.state, boxIndex);
    const rawStatusBox = editor.stale ? null : (editor.statusOf?.(box) ?? null);
    let statusBox = rawStatusBox;
    if (!editor.stale && Array.isArray(editor.status?.seam_warnings) && editor.status.seam_warnings.length) {
      const topMatches = editor.status.seam_warnings.filter((w) => record(w)
        && (w.box === box.id || (!w.box && w.index === boxIndex + 1)));
      if (topMatches.length) {
        const own = Array.isArray(rawStatusBox?.seam_warnings) ? rawStatusBox.seam_warnings : [];
        statusBox = {...(rawStatusBox ?? {}), seam_warnings: [...own, ...topMatches]};
      }
    }
    const prevStatusBox = !editor.stale && prevIdx !== null ? (editor.statusOf?.(boxes[prevIdx]) ?? null) : null;
    return diagnoseClipJoin(editor.state, statusBox, prevStatusBox, boxIndex);
  }

  setOpen(nextOpen, {force = false} = {}) {
    const currentBoxId = this.editor?.box?.()?.id ?? null;
    if (currentBoxId !== this.boxId) {
      this.boxId = currentBoxId;
      if (this.feedback && this.feedback.boxId !== this.boxId) this.feedback = null;
    }
    this.open = Boolean(nextOpen);
    this.forceOpen = this.open ? Boolean(force) : false;
    this.render();
  }

  toggle() {
    this.setOpen(!this.open);
  }

  async _runRecipe(recipe, extra = {}) {
    const diagnosis = this.currentDiagnosis();
    if (!diagnosis) return;
    const res = executeJoinRepair(this.editor, recipe.id, {
      boxIndex: diagnosis.boxIndex,
      diagnosis,
      ...extra,
    });
    if (!res.ok) {
      this.feedback = {boxId: diagnosis.boxId, text: res.error || 'Could not apply join repair.', problem: true};
      this.render();
      return;
    }
    this.feedback = {boxId: diagnosis.boxId, text: res.message, problem: false};

    if (recipe.id === 'stitch_edit_bridge' && extra.draftWithAI === true) {
      this.draftingBridge = true;
      this.feedback = {boxId: diagnosis.boxId, text: 'Prepared 0s Seam Bridge — drafting AI bridge prompt…', problem: false};
      this.render();
      try {
        await draftJoinBridgeWithAI(this.editor, diagnosis.boxIndex);
        this.feedback = {
          boxId: diagnosis.boxId,
          text: 'Prepared 0s Seam Bridge & drafted AI transition prompt. Review prompt & click Render bridge.',
          problem: false,
        };
      } catch (err) {
        this.feedback = {
          boxId: diagnosis.boxId,
          text: `Prepared 0s Seam Bridge, but AI draft failed: ${err?.message ?? String(err)}`,
          problem: true,
        };
      } finally {
        this.draftingBridge = false;
      }
    }

    this.onApplied?.(res);
    this.render();
  }

  render(precomputedDiagnosis = undefined) {
    const box = this.editor?.box?.();
    if (box?.id !== this.boxId) {
      this.boxId = box?.id ?? null;
      this.forceOpen = false;
      if (this.feedback && this.feedback.boxId !== this.boxId) this.feedback = null;
    }

    const diagnosis = precomputedDiagnosis !== undefined ? precomputedDiagnosis : this.currentDiagnosis();
    const hasFeedbackForBox = Boolean(this.feedback && this.feedback.boxId === this.boxId);
    const shouldShow = this.open && Boolean(
      diagnosis && (diagnosis.hasDisconnection || hasFeedbackForBox || (this.forceOpen && diagnosis.applicable)),
    );
    this.root.hidden = !shouldShow;
    if (!shouldShow || !diagnosis) return diagnosis;

    const readOnly = (this.editor?.readOnly?.length ?? 0) > 0 || this.editor?.promptDraftsReady?.() === false;
    const sev = diagnosis.severity === 'none' ? 'advisory' : diagnosis.severity;
    this.sevEl.className = `h3jr-sev ${sev}`;
    setText(this.sevEl, diagnosis.hasDisconnection ? `${diagnosis.findings.length} ${diagnosis.findings.length === 1 ? 'issue' : 'issues'}` : 'Updated');
    setText(this.summaryEl, diagnosis.summary);

    this.findingsEl.replaceChildren(...diagnosis.findings.map((finding) => {
      const li = el('li', `h3jr-chip ${finding.severity}`, finding.title);
      li.title = finding.detail;
      li.dataset.finding = finding.code;
      return li;
    }));
    this.findingsEl.hidden = !diagnosis.findings.length;

    const aiDraftReady = canDraftBridgeWithAI(this.editor);
    this.recipesEl.replaceChildren(...diagnosis.recipes.map((recipe) => {
      const card = el('div', `h3jr-card${recipe.recommended ? ' recommended' : ''}`);
      card.dataset.recipe = recipe.id;

      const cardHead = el('div', 'h3jr-card-head');
      cardHead.append(el('span', 'h3jr-card-title', `${recipe.rank}. ${recipe.title}`));
      if (recipe.recommended) cardHead.append(el('span', 'h3jr-rec-pill', 'Recommended'));
      if (recipe.badge) cardHead.append(el('span', 'h3jr-badge', recipe.badge));

      const rationale = el('div', 'h3jr-rationale', recipe.available ? recipe.rationale : `${recipe.disabledReason} ${recipe.rationale}`);
      const actions = el('div', 'h3jr-actions');
      const disabled = readOnly || !recipe.available || this.draftingBridge;

      if (recipe.id === 'stitch_edit_bridge') {
        const applyBtn = button(
          'Prepare 0s Seam Bridge',
          recipe.disabledReason || 'Configure a zero-time in-place seam bridge and open the Bridge panel (never auto-renders)',
          () => this._runRecipe(recipe),
          recipe.recommended ? 'h3ct-primary' : '',
        );
        applyBtn.disabled = disabled;
        applyBtn.dataset.action = 'prepare-bridge';
        actions.append(applyBtn);

        const draftBtn = button(
          this.draftingBridge ? 'Drafting…' : 'Prepare & AI Draft',
          aiDraftReady
            ? 'Configure the 0s Seam Bridge and draft its transition prompt via /h3c/story/bridge-draft (never auto-renders)'
            : 'Connect Generate Text or configure an AI Story provider to use AI Draft Bridge',
          () => this._runRecipe(recipe, {draftWithAI: true}),
        );
        draftBtn.disabled = disabled || !aiDraftReady;
        draftBtn.dataset.action = 'prepare-and-draft-bridge';
        actions.append(draftBtn);
      } else if (recipe.id === 'opening_chunk_patch') {
        const aiBtn = button(
          `Prepare ${recipe.params.outFrame - recipe.params.inFrame}f AI Patch`,
          recipe.disabledReason || 'Create an opening ai_chunk patch pre-filled with a continuity repair prompt and open Patch Inspector',
          () => this._runRecipe(recipe, {patchKind: 'ai_chunk'}),
          recipe.recommended ? 'h3ct-primary' : '',
        );
        aiBtn.disabled = disabled;
        aiBtn.dataset.action = 'prepare-ai-patch';

        const kfBtn = button(
          `Keyframe Fix (f${recipe.params.inFrame})`,
          recipe.disabledReason || 'Create an opening keyframe_chunk patch anchored at the incoming frame and open Patch Inspector',
          () => this._runRecipe(recipe, {patchKind: 'keyframe_chunk'}),
        );
        kfBtn.disabled = disabled;
        kfBtn.dataset.action = 'prepare-keyframe-patch';
        actions.append(aiBtn, kfBtn);
      } else if (recipe.id === 'anchor_memory_place_shot1') {
        const anchorBtn = button(
          'Anchor Memory & Shot 1',
          recipe.disabledReason || 'Upgrade visual memory, carry Place & Cast from the previous clip, and add a Shot 1 continuity anchor',
          () => this._runRecipe(recipe),
          recipe.recommended ? 'h3ct-primary' : '',
        );
        anchorBtn.disabled = disabled;
        anchorBtn.dataset.action = 'anchor-continuity';
        actions.append(anchorBtn);
      } else if (recipe.id === 'mark_new_scene') {
        const sceneBtn = button(
          'Mark New scene',
          'Convert this join to an explicit New scene break',
          () => this._runRecipe(recipe),
          recipe.recommended ? 'h3ct-primary' : '',
        );
        sceneBtn.disabled = disabled;
        sceneBtn.dataset.action = 'mark-new-scene';
        actions.append(sceneBtn);
      }

      card.append(cardHead, rationale, actions);
      return card;
    }));
    this.recipesEl.hidden = !diagnosis.recipes.length;

    if (hasFeedbackForBox) {
      this.statusEl.hidden = false;
      this.statusEl.className = `h3jr-status${this.feedback.problem ? ' problem' : ''}`;
      setText(this.statusEl, this.feedback.text);
    } else {
      this.statusEl.hidden = true;
      setText(this.statusEl, '');
    }

    return diagnosis;
  }
}
