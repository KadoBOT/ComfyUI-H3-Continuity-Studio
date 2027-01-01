// Timeline Continuity Health Badges & Scene Exposure/Drift Sparklines.
// Pure continuity health scoring, scene trajectory math, and crisp SVG/DOM HUD builders
// over existing `/h3c/timeline/status` telemetry (`check` + `seam_warnings`).
import { ensureThemeStyle } from './h3c_theme.mjs?v=4c27dec7b1ef';
import * as model from './h3c_timeline_model.mjs?v=ffe5d5766883';
import * as tracks from './h3c_tracks.mjs?v=1d1ca8649681';
import { SEAM_METRIC_COPY } from './h3c_copy.mjs?v=9c6375399648';

const SVG_NS = 'http://www.w3.org/2000/svg';
export const CONTINUITY_BADGES_STYLE_ID = 'h3c-continuity-badges-style';

export const CONTINUITY_THRESHOLDS = Object.freeze({
  LIGHTNESS_STEP: 4.5,
  SEVERE_LIGHTNESS_STEP: 12.0,
  COLOR_STEP: 8.0,
  VIGNETTE_THRESHOLD: 0.15,
  VIGNETTE_STEP: 0.08,
  CRACKLE_THRESHOLD: 0.006,
  CRACKLE_RATIO: 1.6,
  CONTRAST_FLASH_RATIO: 0.70,
  SEVERE_CONTRAST_RATIO: 0.55,
  SPEED_RATIO_LOW: 0.5,
  SPEED_RATIO_HIGH: 2.0,
  TEXTURE_STEP: 0.25,
  SPARKLINE_FULL_SCALE_LUMA: 12.0,
});

const RED_SEAM_WARNING_KINDS = new Set([
  'stale_continuation',
  'stale_loop',
  'post_guide_reset',
  'localized_pop',
]);

const STALE_CONTINUATION_REASON_RE = /carried overlap does not match|re-rendered after .* carried|newer than continuing|\bstale[ _]continuation\b/i;

const JOIN_LABELS = Object.freeze({
  first: 'Scene start',
  continue: 'Continue',
  transition: 'Transition',
  cut: 'Cut',
  new_scene: 'New scene',
});

const CSS = `
.h3chb-seam-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex: 0 0 6px;
  box-shadow: 0 0 0 1px var(--h3c-media-backdrop);
}
.h3chb-seam-dot[hidden] { display: none !important; }
.h3chb-seam-dot.is-green,
.h3cet-root .h3cet-join-pill .h3cet-join-dot.h3chb-seam-dot.is-green { background: var(--h3c-status-ok); }
.h3chb-seam-dot.is-amber,
.h3cet-root .h3cet-join-pill .h3cet-join-dot.h3chb-seam-dot.is-amber { background: var(--h3c-status-warn); }
.h3chb-seam-dot.is-red,
.h3cet-root .h3cet-join-pill .h3cet-join-dot.h3chb-seam-dot.is-red { background: var(--h3c-status-danger); }

.h3cet-root .h3cet-join-pill[data-seam-health="green"],
.h3cet-root .h3cet-join-pill[data-seam-health="amber"],
.h3cet-root .h3cet-join-pill[data-seam-health="red"] {
  max-width: 108px;
}
.h3cet-root .h3cet-join-pill.is-seam-red {
  border-color: var(--h3c-status-danger);
}

.h3chb-pill {
  pointer-events: auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: var(--h3c-target-gap, 4px);
  min-height: var(--h3c-target-min, 24px);
  min-width: var(--h3c-target-min, 24px);
  padding: 2px 6px;
  border-radius: 999px;
  font-family: inherit;
  font-size: 11px;
  font-weight: 600;
  line-height: 1;
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.01em;
  cursor: pointer;
  flex-shrink: 0;
  white-space: nowrap;
  user-select: none;
  transition: background-color 120ms ease, border-color 120ms ease, transform 120ms ease;
}
.h3chb-pill[hidden] { display: none !important; }
.h3chb-pill.is-expanded { margin-left: auto; }
.h3cet-mem-badge:not([hidden]) + .h3chb-pill.is-expanded { margin-left: 0; }
.h3chb-pill.is-compact {
  min-height: var(--h3c-target-min, 24px);
  min-width: var(--h3c-target-min, 24px);
  padding: 2px 6px;
  margin-left: 3px;
  text-shadow: none;
}
.h3chb-pill.tone-green {
  background: var(--h3c-success-surface);
  border: 1px solid var(--h3c-success-border);
  color: var(--h3c-success-text);
}
.h3chb-pill.tone-green:hover {
  background: var(--h3c-success-surface);
  border-color: var(--h3c-status-ok);
}
.h3chb-pill.tone-amber {
  background: var(--h3c-warning-surface);
  border: 1px solid var(--h3c-warning-border);
  color: var(--h3c-warning-text);
}
.h3chb-pill.tone-amber:hover {
  background: var(--h3c-warning-surface);
  border-color: var(--h3c-status-warn);
}
.h3chb-pill.tone-red {
  background: var(--h3c-danger-surface);
  border: 1px solid var(--h3c-danger-surface-border);
  color: var(--h3c-danger-text);
}
.h3chb-pill.tone-red:hover {
  background: var(--h3c-danger-surface);
  border-color: var(--h3c-status-danger);
}
.h3chb-pill:focus-visible {
  outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset, 1px);
}
.h3chb-spark {
  display: block;
  flex-shrink: 0;
  overflow: visible;
}
.h3chb-spark-drift {
  stroke: var(--h3c-purple-text);
}
.h3chb-readout {
  line-height: 1;
  font-variant-numeric: tabular-nums;
}
.h3chb-pill.is-tight .h3chb-readout {
  display: none;
}

.h3chb-scorecard {
  position: fixed;
  z-index: 60;
  pointer-events: none;
  min-width: 218px;
  max-width: 296px;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--h3c-surface-overlay);
  border: 1px solid var(--h3c-border-strong);
  box-shadow: var(--h3c-shadow-popover);
  color: var(--h3c-text);
  font: 500 11px/1.38 system-ui, -apple-system, Segoe UI, sans-serif;
  font-variant-numeric: tabular-nums;
}
.h3chb-scorecard[hidden] { display: none !important; }
.h3chb-sc-head {
  display: flex;
  align-items: center;
  gap: 6px;
  padding-bottom: 5px;
  margin-bottom: 5px;
  border-bottom: 1px solid var(--h3c-border-subtle);
}
.h3chb-sc-title {
  font-weight: 700;
  color: var(--h3c-text-strong);
  margin-right: auto;
}
.h3chb-sc-verdict {
  font-size: 11px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 999px;
}
.h3chb-sc-verdict.tone-green { background: var(--h3c-success-surface); color: var(--h3c-success-text); border: 1px solid var(--h3c-success-border); }
.h3chb-sc-verdict.tone-amber { background: var(--h3c-warning-surface); color: var(--h3c-warning-text); border: 1px solid var(--h3c-warning-border); }
.h3chb-sc-verdict.tone-red { background: var(--h3c-danger-surface); color: var(--h3c-danger-text); border: 1px solid var(--h3c-danger-surface-border); }
.h3chb-sc-grid {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 2.5px 10px;
  align-items: baseline;
}
.h3chb-sc-key {
  font-size: 11px;
  font-weight: 600;
  color: var(--h3c-text-muted);
  white-space: nowrap;
}
.h3chb-sc-val {
  color: var(--h3c-text-strong);
  text-align: right;
  overflow-wrap: anywhere;
}
.h3chb-sc-val.is-warn { color: var(--h3c-warning-text); }
.h3chb-sc-val.is-bad { color: var(--h3c-danger-text); }
.h3chb-sc-val.is-ok { color: var(--h3c-success-text); }
.h3chb-sc-notes {
  margin-top: 5px;
  padding-top: 5px;
  border-top: 1px solid var(--h3c-border-subtle);
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 11px;
  color: var(--h3c-warning-text);
}
.h3chb-sc-notes.is-bad { color: var(--h3c-danger-text); }
.h3chb-sc-foot {
  margin-top: 5px;
  font-size: 11px;
  color: var(--h3c-text-muted);
}
`;

const isRecord = (value) => Boolean(value) && typeof value === 'object' && !Array.isArray(value);
const finiteOrNull = (value) => (typeof value === 'number' && Number.isFinite(value) ? value : null);

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function svgEl(tag, attrs = {}) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value != null) node.setAttribute(key, String(value));
  }
  return node;
}

export function injectContinuityBadgeStyles() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head) return;
  if (document.getElementById(CONTINUITY_BADGES_STYLE_ID)) return;
  const style = el('style');
  style.id = CONTINUITY_BADGES_STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function formatSigned(value, digits = 1) {
  const rounded = Number(value.toFixed(digits));
  if (Object.is(rounded, -0) || rounded === 0) return (0).toFixed(digits);
  return `${rounded > 0 ? '+' : ''}${rounded.toFixed(digits)}`;
}

function parseDriftWordsHint(words) {
  if (typeof words !== 'string' || !words.trim()) {
    return { lumaHint: null, chromaHint: 0, grainHint: 0 };
  }
  const text = words.trim().toLowerCase();
  let lumaHint = null;
  const lumaMatch = text.match(/(\d+(?:\.\d+)?)%\s*(brighter|darker)/);
  if (lumaMatch) {
    const pct = Number(lumaMatch[1]);
    if (Number.isFinite(pct)) {
      lumaHint = (lumaMatch[2] === 'brighter' ? 1 : -1) * (pct * 0.5);
    }
  }
  const chromaHint = /\b(warmer|cooler|redder|greener)\b/.test(text) ? CONTINUITY_THRESHOLDS.COLOR_STEP : 0;
  let grainHint = 0;
  const grainMatch = text.match(/(\d+(?:\.\d+)?)%\s*grainier/);
  if (grainMatch && Number.isFinite(Number(grainMatch[1]))) {
    grainHint = (Number(grainMatch[1]) / 100) * 16;
  }
  return { lumaHint, chromaHint, grainHint };
}

function collectBoxSeamWarnings(status, statusBox, check, boxId, index, stale) {
  if (stale) return [];
  const seen = new Set();
  const list = [];
  const push = (item) => {
    if (!isRecord(item)) return;
    const kind = typeof item.kind === 'string' && item.kind.trim() ? item.kind.trim() : 'warning';
    const message = typeof item.message === 'string' ? item.message.trim() : '';
    const key = `${kind}|${message}`;
    if (seen.has(key)) return;
    seen.add(key);
    list.push({ ...item, kind, message });
  };
  for (const w of Array.isArray(statusBox?.seam_warnings) ? statusBox.seam_warnings : []) push(w);
  for (const w of Array.isArray(check?.continuity?.seam_warnings) ? check.continuity.seam_warnings : []) push(w);
  for (const w of Array.isArray(status?.seam_warnings) ? status.seam_warnings : []) {
    if (w?.box === boxId || w?.index === index + 1) push(w);
  }
  return list;
}

function resolveStatusMap(boxes, status) {
  const byId = new Map();
  const rawList = status && status.ok !== false && Array.isArray(status.boxes) ? status.boxes : [];
  rawList.forEach((entry, idx) => {
    if (!isRecord(entry)) return;
    if (typeof entry.id === 'string' && entry.id) byId.set(entry.id, entry);
    else if (boxes[idx]?.id && !byId.has(boxes[idx].id)) byId.set(boxes[idx].id, entry);
  });
  return byId;
}

function extractClipTelemetry(state, index, box, statusBox, status, {
  stale = false,
  prevIndex = null,
  adjacentPrevIndex = null,
  isRendered = false,
} = {}) {
  const joinKind = prevIndex == null ? 'first' : model.joinKind(box);
  const rawCheck = !stale && isRecord(statusBox?.check) ? statusBox.check : null;
  const checkStale = Boolean(rawCheck?.stale);
  const check = rawCheck && !checkStale ? rawCheck : null;
  const cont = isRecord(check?.continuity) ? check.continuity : null;
  const drift = isRecord(check?.drift) ? check.drift : null;

  const seamWarnings = collectBoxSeamWarnings(status, statusBox, check, box.id, index, stale);
  const staleWarn = seamWarnings.find((w) => w.kind === 'stale_continuation') ?? null;
  const staleLoopWarn = seamWarnings.find((w) => w.kind === 'stale_loop') ?? null;
  const isFreshJoin = prevIndex == null || joinKind === 'cut' || joinKind === 'new_scene';
  const staleFromReason = Boolean(
    !stale
    && !isFreshJoin
    && statusBox?.status === 'outdated'
    && STALE_CONTINUATION_REASON_RE.test(String(statusBox?.reason ?? '')),
  );
  const staleContinuation = Boolean(
    staleWarn
    || (!stale && statusBox?.stale_continuation)
    || staleFromReason,
  );
  const overlapMad = finiteOrNull(staleWarn?.overlap_mad ?? statusBox?.stale_continuation?.overlap_mad);

  const adjacentLumaStep = finiteOrNull(cont?.adjacent_luma_step);
  const adjacentColorStep = finiteOrNull(cont?.adjacent_color_step);
  const vignette = finiteOrNull(cont?.vignette);
  const vignetteStep = finiteOrNull(cont?.vignette_step);
  const crackle = finiteOrNull(cont?.crackle);
  const crackleRatio = finiteOrNull(cont?.crackle_ratio);
  const contrastDropRatio = finiteOrNull(cont?.contrast_drop_ratio);

  const holds = Array.isArray(check?.holds) ? check.holds.filter(isRecord) : [];
  const joinHold = holds.find((h) => Boolean(h.join)) ?? null;
  const rawFreeze = cont?.seam_freeze;
  const seamFreeze = Boolean(
    (isRecord(rawFreeze) ? rawFreeze.frozen : rawFreeze === true)
    || joinHold,
  );

  const rawSpeed = cont?.speed_ratio;
  const speedRatio = isRecord(rawSpeed) ? finiteOrNull(rawSpeed.ratio) : finiteOrNull(rawSpeed);
  const speedFlagged = Boolean(
    (isRecord(rawSpeed) && rawSpeed.flagged)
    || (speedRatio != null && (
      speedRatio >= CONTINUITY_THRESHOLDS.SPEED_RATIO_HIGH
      || speedRatio <= CONTINUITY_THRESHOLDS.SPEED_RATIO_LOW
    )),
  );

  const resetWarn = seamWarnings.find((w) => w.kind === 'post_guide_reset') ?? null;
  const postGuideReset = Boolean(cont?.post_guide_reset === true || resetWarn);
  const postSeamJumpRatio = finiteOrNull(cont?.post_seam_jump_ratio ?? resetWarn?.post_seam_jump_ratio);
  const postResetFrame = Number.isInteger(cont?.post_reset_frame)
    ? cont.post_reset_frame
    : (Number.isInteger(resetWarn?.post_reset_frame) ? resetWarn.post_reset_frame : null);

  const popWarn = seamWarnings.find((w) => w.kind === 'localized_pop') ?? null;
  const localizedPop = Boolean(cont?.localized_pop === true || popWarn);
  const localizedPopRatio = finiteOrNull(cont?.localized_pop_ratio ?? popWarn?.localized_pop_ratio);
  const rawCell = cont?.pop_cell ?? popWarn?.pop_cell;
  const popCell = Array.isArray(rawCell) && rawCell.length >= 2
    && Number.isFinite(Number(rawCell[0])) && Number.isFinite(Number(rawCell[1]))
    ? [Number(rawCell[0]), Number(rawCell[1])]
    : null;

  const problems = Array.isArray(check?.problems) ? check.problems.filter(isRecord) : [];
  const joinProblems = problems
    .filter((p) => p.about === 'join' && typeof p.what === 'string' && p.what.trim())
    .map((p) => p.what.trim());
  const clipProblems = problems
    .filter((p) => p.about !== 'join' && typeof p.what === 'string' && p.what.trim())
    .map((p) => ({ about: String(p.about ?? 'clip'), what: p.what.trim(), shot: Number(p.shot) || 0 }));

  const continuityWarnings = (Array.isArray(cont?.warnings) ? cont.warnings : [])
    .filter((w) => typeof w === 'string' && w.trim())
    .map((w) => w.trim());

  const driftWords = typeof drift?.words === 'string' ? drift.words.trim() : '';
  const explicitDeltaE = finiteOrNull(drift?.delta_e ?? drift?.de);
  const seamDeltaE = adjacentLumaStep != null && adjacentColorStep != null
    ? Number(Math.hypot(adjacentLumaStep, adjacentColorStep).toFixed(2))
    : null;
  const driftDeltaE = explicitDeltaE ?? seamDeltaE;
  const driftTextureRatio = Array.isArray(drift?.texture) ? finiteOrNull(drift.texture[0]) : null;
  const driftBoxId = typeof drift?.box === 'string' && drift.box ? drift.box : null;
  const driftBoxIdx = driftBoxId ? (state?.boxes ?? []).findIndex((b) => b.id === driftBoxId) : -1;
  const driftBoxNumber = driftBoxIdx >= 0 ? driftBoxIdx + 1 : null;
  const driftFlagged = Boolean(
    drift?.flagged
    || driftWords
    || (explicitDeltaE != null && explicitDeltaE >= CONTINUITY_THRESHOLDS.COLOR_STEP)
    || (driftTextureRatio != null && driftTextureRatio >= 1 + CONTINUITY_THRESHOLDS.TEXTURE_STEP - 1e-9),
  );
  const checkError = typeof check?.error === 'string' && check.error.trim() ? check.error.trim() : '';

  // Classify Seam Health (`green` | `amber` | `red` | `neutral` | `none`)
  const redReasons = [];
  const amberReasons = [];

  if (staleContinuation) {
    redReasons.push(
      overlapMad != null
        ? `Stale continuation (MAD ${overlapMad.toFixed(3)})`
        : 'Stale continuation — re-render clip',
    );
  }
  if (staleLoopWarn) {
    redReasons.push(staleLoopWarn.message || 'Loop opening frame changed — re-render loop clip');
  }
  if (postGuideReset) {
    const frameTag = postResetFrame != null ? ` at +${postResetFrame}f` : '';
    const ratioTag = postSeamJumpRatio != null ? ` (${postSeamJumpRatio.toFixed(1)}x)` : '';
    redReasons.push(`Post-guide camera reset${frameTag}${ratioTag}`);
  }
  if (localizedPop) {
    const cellTag = popCell ? ` at cell (${popCell[0]}, ${popCell[1]})` : '';
    const ratioTag = localizedPopRatio != null ? ` (${localizedPopRatio.toFixed(1)}x)` : '';
    redReasons.push(`Localized subject pop-in${cellTag}${ratioTag}`);
  }
  for (const jp of joinProblems) {
    redReasons.push(jp);
  }
  if (
    joinKind !== 'new_scene'
    && adjacentLumaStep != null
    && Math.abs(adjacentLumaStep) >= CONTINUITY_THRESHOLDS.SEVERE_LIGHTNESS_STEP
  ) {
    redReasons.push(`Severe exposure jump (${formatSigned(adjacentLumaStep, 1)} L*)`);
  }
  if (
    joinKind !== 'new_scene'
    && contrastDropRatio != null
    && contrastDropRatio < CONTINUITY_THRESHOLDS.SEVERE_CONTRAST_RATIO
  ) {
    const dropPct = Math.round((1 - contrastDropRatio) * 100);
    redReasons.push(`Severe contrast collapse (-${dropPct}% std)`);
  }

  for (const sw of seamWarnings) {
    if (RED_SEAM_WARNING_KINDS.has(sw.kind)) continue;
    if (sw.kind === 'tail_changed') amberReasons.push('Preceding tail changed (trim/patch)');
    else if (sw.kind === 'mixed_protection') amberReasons.push('Mixed continuity protection');
    else if (sw.kind === 'missing_guide_frames') amberReasons.push('Missing 24fps guide_frames on previous clip');
    else if (sw.kind === 'loop_tail_trimmed') amberReasons.push('Loop closing tail trimmed');
    else amberReasons.push(sw.message || sw.kind);
  }

  if (
    joinKind !== 'new_scene'
    && adjacentLumaStep != null
    && Math.abs(adjacentLumaStep) >= CONTINUITY_THRESHOLDS.LIGHTNESS_STEP
    && Math.abs(adjacentLumaStep) < CONTINUITY_THRESHOLDS.SEVERE_LIGHTNESS_STEP
  ) {
    amberReasons.push(`Exposure step ${formatSigned(adjacentLumaStep, 1)} L*`);
  }
  if (joinKind !== 'new_scene' && adjacentColorStep != null && adjacentColorStep >= CONTINUITY_THRESHOLDS.COLOR_STEP) {
    amberReasons.push(`Color cast shift ${adjacentColorStep.toFixed(1)} C*`);
  }
  if (
    joinKind !== 'new_scene'
    && contrastDropRatio != null
    && contrastDropRatio >= CONTINUITY_THRESHOLDS.SEVERE_CONTRAST_RATIO
    && contrastDropRatio < CONTINUITY_THRESHOLDS.CONTRAST_FLASH_RATIO
  ) {
    amberReasons.push(`Contrast flash (-${Math.round((1 - contrastDropRatio) * 100)}% std)`);
  }
  if (seamFreeze) amberReasons.push('1-step freeze at join');
  if (speedFlagged && speedRatio != null) amberReasons.push(`Motion speed shift (${speedRatio.toFixed(2)}x)`);
  if (vignette != null && vignette >= CONTINUITY_THRESHOLDS.VIGNETTE_THRESHOLD) {
    amberReasons.push(`Vignette (${Math.round(vignette * 100)}% corner darkening)`);
  } else if (
    joinKind !== 'new_scene'
    && vignetteStep != null
    && Math.abs(vignetteStep) >= CONTINUITY_THRESHOLDS.VIGNETTE_STEP
  ) {
    amberReasons.push(`Vignette shift (${formatSigned(vignetteStep * 100, 0)}%)`);
  }
  if (crackle != null && crackle >= CONTINUITY_THRESHOLDS.CRACKLE_THRESHOLD) {
    amberReasons.push(`Grain/crackle spike (${crackle.toFixed(4)})`);
  } else if (
    joinKind !== 'new_scene'
    && crackleRatio != null
    && crackleRatio >= CONTINUITY_THRESHOLDS.CRACKLE_RATIO
  ) {
    amberReasons.push(`Grain/crackle jump (${crackleRatio.toFixed(2)}x)`);
  }
  if (driftFlagged) {
    amberReasons.push(
      driftWords
        ? `Drift: ${driftWords}`
        : (explicitDeltaE != null ? `Drift ΔE ${explicitDeltaE.toFixed(1)}` : 'Texture/color drift'),
    );
  }
  for (const cp of clipProblems) {
    amberReasons.push(cp.what);
  }
  for (const h of holds) {
    if (!h.join) amberReasons.push(`Holds still (${h.frames}f at ${((h.start_ms || 0) / 1000).toFixed(1)}s)`);
  }
  if (checkError) amberReasons.push(checkError);
  if (!redReasons.length && !amberReasons.length && continuityWarnings.length) {
    amberReasons.push(...continuityWarnings);
  }

  let seamLevel = 'neutral';
  let seamVisible = false;
  let seamLabel = 'Unchecked';

  if (prevIndex == null) {
    seamLevel = 'none';
    seamVisible = false;
    seamLabel = 'Scene start';
  } else if (joinKind === 'new_scene') {
    // Clean new_scene starts stay subtle neutral/hidden unless an explicit loop/join fault occurred on this box.
    const newSceneRed = staleLoopWarn || joinProblems.length > 0;
    const newSceneLoopTrim = seamWarnings.some((w) => w.kind === 'loop_tail_trimmed');
    if (newSceneRed) {
      seamLevel = 'red';
      seamVisible = true;
      seamLabel = redReasons[0] || 'Join problem';
    } else if (newSceneLoopTrim) {
      seamLevel = 'amber';
      seamVisible = true;
      seamLabel = amberReasons[0] || 'Loop tail warning';
    } else {
      seamLevel = 'neutral';
      seamVisible = false;
      seamLabel = 'New scene clean start';
    }
  } else if (!isRendered && !redReasons.length) {
    seamLevel = 'neutral';
    seamVisible = false;
    seamLabel = 'Unrendered';
  } else if (redReasons.length > 0) {
    seamLevel = 'red';
    seamVisible = true;
    seamLabel = redReasons[0];
  } else if (amberReasons.length > 0) {
    seamLevel = 'amber';
    seamVisible = true;
    seamLabel = amberReasons[0];
  } else if (isRendered && check && !checkError) {
    seamLevel = 'green';
    seamVisible = true;
    seamLabel = 'Verified clean continuity';
  } else {
    seamLevel = 'neutral';
    seamVisible = false;
    seamLabel = checkStale ? 'Check outdated (earlier render)' : (isRendered ? 'Not checked yet' : 'Unrendered');
  }

  return {
    index,
    boxId: box.id,
    prevIndex,
    adjacentPrevIndex,
    joinKind,
    isRendered,
    hasCheck: Boolean(check),
    checkStale,
    checkError,
    staleContinuation,
    overlapMad,
    seamWarnings,
    metrics: {
      adjacentLumaStep,
      adjacentColorStep,
      vignette,
      vignetteStep,
      crackle,
      crackleRatio,
      contrastDropRatio,
      seamFreeze,
      speedRatio,
      speedFlagged,
      postGuideReset,
      postSeamJumpRatio,
      postResetFrame,
      localizedPop,
      localizedPopRatio,
      popCell,
      driftWords,
      driftDeltaE,
      explicitDeltaE,
      seamDeltaE,
      driftTextureRatio,
      driftBoxId,
      driftBoxNumber,
      driftFlagged,
      joinProblems,
      clipProblems,
      continuityWarnings,
      holds,
    },
    redReasons,
    amberReasons,
    seamHealth: {
      level: seamLevel,
      visible: seamVisible,
      label: seamLabel,
      reasons: [...redReasons, ...amberReasons],
    },
  };
}

function chooseShortReadout(item, cumulativeLuma) {
  const m = item.metrics;
  const swKinds = new Set(item.seamWarnings.map((w) => w.kind));
  if (item.staleContinuation || swKinds.has('stale_loop')) return 'Stale';
  if (m.postGuideReset) return 'Reset';
  if (m.localizedPop) return 'Pop';
  if (m.joinProblems.length > 0) return 'Join!';
  if (swKinds.has('tail_changed')) return 'Tail';
  if (swKinds.has('missing_guide_frames')) return 'Guide';
  if (swKinds.has('mixed_protection')) return 'Prot';
  if (swKinds.has('loop_tail_trimmed')) return 'Trim';
  if (m.seamFreeze) return 'Hold';
  if (m.adjacentLumaStep != null && Math.abs(m.adjacentLumaStep) >= CONTINUITY_THRESHOLDS.LIGHTNESS_STEP) {
    return `Δ${formatSigned(m.adjacentLumaStep, 1)}`;
  }
  if (m.contrastDropRatio != null && m.contrastDropRatio < CONTINUITY_THRESHOLDS.CONTRAST_FLASH_RATIO) {
    return 'Flash';
  }
  if (m.adjacentLumaStep != null) {
    return `Δ${formatSigned(m.adjacentLumaStep, 1)}`;
  }
  if (m.driftFlagged) {
    return m.explicitDeltaE != null ? `ΔE${m.explicitDeltaE.toFixed(0)}` : 'Drift';
  }
  if (m.vignette != null && m.vignette >= CONTINUITY_THRESHOLDS.VIGNETTE_THRESHOLD) {
    return `V${Math.round(m.vignette * 100)}%`;
  }
  if (m.crackle != null && m.crackle >= CONTINUITY_THRESHOLDS.CRACKLE_THRESHOLD) {
    return 'Grain';
  }
  if (item.posInScene === 0) return '0.0';
  return `${formatSigned(cumulativeLuma, 1)}`;
}

function buildScorecard(item) {
  const clipNum = item.index + 1;
  const m = item.metrics;
  const joinLabel = JOIN_LABELS[item.joinKind] ?? 'Cut';
  const verdict = item.badgeLevel === 'red'
    ? (item.staleContinuation ? 'Stale seam' : 'Disconnected')
    : (item.badgeLevel === 'amber' ? 'Warning' : (item.posInScene === 0 ? 'Scene root' : 'Verified clean'));

  let seamStatus;
  if (item.prevIndex == null) {
    seamStatus = `Track start (Scene ${item.sceneNumber} root)`;
  } else if (item.joinKind === 'new_scene' && !item.seamHealth.visible) {
    seamStatus = `New scene · Scene ${item.sceneNumber} root`;
  } else {
    seamStatus = `${joinLabel} from Clip ${item.prevIndex + 1} · ${item.seamHealth.label}`;
  }

  let deltaLuma;
  if (item.posInScene === 0) {
    deltaLuma = '0.0 L* (scene baseline)';
  } else if (m.adjacentLumaStep != null) {
    const stepStr = `${formatSigned(m.adjacentLumaStep, 1)} L*`;
    const showCum = item.posInScene > 1 && Math.abs(item.cumulativeLuma - m.adjacentLumaStep) >= 0.15;
    const warnStr = Math.abs(m.adjacentLumaStep) >= CONTINUITY_THRESHOLDS.LIGHTNESS_STEP ? ' (jump)' : '';
    deltaLuma = `${stepStr}${warnStr}${showCum ? ` · scene Σ ${formatSigned(item.cumulativeLuma, 1)} L*` : ''}`;
  } else {
    deltaLuma = item.hasCheck ? '0.0 L*' : '— (run Continuity check)';
  }

  let drift;
  if (item.posInScene === 0) {
    drift = `Scene baseline (Clip ${clipNum})`;
  } else if (m.explicitDeltaE != null && m.driftWords) {
    drift = `ΔE ${m.explicitDeltaE.toFixed(1)} · ${m.driftWords}`;
  } else if (m.explicitDeltaE != null) {
    drift = `ΔE ${m.explicitDeltaE.toFixed(1)}${m.driftFlagged ? ' (drifted)' : ' (clean)'}`;
  } else if (m.driftWords) {
    const deTag = m.seamDeltaE != null ? `ΔE* ${m.seamDeltaE.toFixed(1)} · ` : '';
    drift = `${deTag}${m.driftWords}`;
  } else if (m.driftTextureRatio != null && m.driftTextureRatio >= 1 + CONTINUITY_THRESHOLDS.TEXTURE_STEP - 1e-9) {
    drift = `${Math.round((m.driftTextureRatio - 1) * 100)}% grainier (${m.driftTextureRatio.toFixed(2)}x)`;
  } else if (item.hasCheck) {
    const refTag = m.driftBoxNumber != null ? ` vs Clip ${m.driftBoxNumber}` : '';
    const deTag = m.seamDeltaE != null ? `ΔE* ${m.seamDeltaE.toFixed(1)} · ` : '';
    drift = `${deTag}Clean (0 drift${refTag})`;
  } else {
    drift = '—';
  }

  let contrastRatio;
  if (m.contrastDropRatio != null) {
    const flash = m.contrastDropRatio < CONTINUITY_THRESHOLDS.CONTRAST_FLASH_RATIO;
    const pct = Math.round((1 - m.contrastDropRatio) * 100);
    contrastRatio = flash
      ? `${m.contrastDropRatio.toFixed(2)}x (-${pct}% flash)`
      : `${m.contrastDropRatio.toFixed(2)}x (stable)`;
  } else if (item.posInScene === 0 && item.hasCheck) {
    contrastRatio = '1.00x (baseline)';
  } else if (item.joinKind === 'cut' || item.joinKind === 'new_scene') {
    contrastRatio = 'n/a (cut)';
  } else {
    contrastRatio = '—';
  }

  let vignette;
  if (m.vignette != null) {
    const pct = Math.round(m.vignette * 100);
    const stepTag = m.vignetteStep != null && Math.abs(m.vignetteStep) >= 0.02
      ? ` (${formatSigned(m.vignetteStep * 100, 0)}% step)`
      : '';
    const warnTag = m.vignette >= CONTINUITY_THRESHOLDS.VIGNETTE_THRESHOLD ? ' · dark corners' : '';
    vignette = `${pct}%${stepTag}${warnTag}`;
  } else {
    vignette = '—';
  }

  let crackle = '';
  if (
    (m.crackle != null && m.crackle >= CONTINUITY_THRESHOLDS.CRACKLE_THRESHOLD)
    || (m.crackleRatio != null && m.crackleRatio >= CONTINUITY_THRESHOLDS.CRACKLE_RATIO)
  ) {
    const base = m.crackle != null ? m.crackle.toFixed(4) : '';
    const ratio = m.crackleRatio != null ? `${base ? ' · ' : ''}${m.crackleRatio.toFixed(2)}x` : '';
    crackle = `${base}${ratio}`;
  }

  const notes = [...item.redReasons, ...item.amberReasons].slice(0, 4);
  const heading = `Clip ${clipNum} · Scene ${item.sceneNumber} (${item.posInScene + 1}/${item.sceneLength})`;

  const lines = [
    `${heading} — ${verdict}`,
    `Seam Status: ${seamStatus}`,
    `${SEAM_METRIC_COPY.brightnessShiftLabel}: ${deltaLuma}`,
    `Drift: ${drift}`,
    `Contrast Ratio: ${contrastRatio}`,
    `Vignette: ${vignette}`,
  ];
  if (crackle) lines.push(`Crackle: ${crackle}`);
  if (m.speedFlagged && m.speedRatio != null) lines.push(`Motion Speed: ${m.speedRatio.toFixed(2)}x`);
  for (const note of notes) {
    if (!lines.some((line) => line.includes(note))) lines.push(`Issue: ${note}`);
  }
  lines.push('Click to open Continuity check');

  const ariaLabel = `Clip ${clipNum} continuity: ${verdict}. Seam ${seamStatus}. ${SEAM_METRIC_COPY.brightnessShiftLabel} ${deltaLuma}. Click to open Continuity check`;

  return {
    heading,
    verdict,
    seamStatus,
    deltaLuma,
    drift,
    contrastRatio,
    vignette,
    crackle,
    notes,
    titleText: lines.join('\n'),
    ariaLabel,
  };
}

export function evaluateTimelineContinuity(state, status, {
  stale = false,
  trackIndex = null,
  isClipRendered = null,
} = {}) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  if (!boxes.length) return [];
  const ti = trackIndex ?? tracks.buildIndex(state);
  const statusById = resolveStatusMap(boxes, status);

  // Partition each video track into ordered indices first so disabled clips (#533) are skipped cleanly.
  const visitedTracks = new Set();
  const trackOrderList = [];
  const prevEnabledByIndex = new Map();
  for (let i = 0; i < boxes.length; i += 1) {
    const key = tracks.enabled(state) ? String(boxes[i]?.track ?? 'v1') : 'legacy';
    if (visitedTracks.has(key)) continue;
    visitedTracks.add(key);
    const ordered = tracks.trackIndices(state, i, ti);
    trackOrderList.push(ordered);
    let lastEnabled = null;
    for (const idx of ordered) {
      if (boxes[idx]?.disabled === true) {
        prevEnabledByIndex.set(idx, null);
      } else {
        prevEnabledByIndex.set(idx, lastEnabled);
        lastEnabled = idx;
      }
    }
  }

  const items = boxes.map((box, index) => {
    const statusBox = statusById.get(box.id) ?? null;
    const isDisabled = box?.disabled === true;
    const rawPrev = tracks.previousIndex(state, index, false, ti);
    const prevIndex = isDisabled
      ? null
      : (rawPrev != null && boxes[rawPrev]?.disabled === true ? (prevEnabledByIndex.get(index) ?? null) : rawPrev);
    const rawAdj = tracks.previousIndex(state, index, true, ti);
    const adjacentPrevIndex = isDisabled || (rawAdj != null && boxes[rawAdj]?.disabled === true) ? null : rawAdj;
    const rendered = typeof isClipRendered === 'function'
      ? Boolean(isClipRendered(index))
      : Boolean(statusBox?.video || statusBox?.status === 'done' || statusBox?.status === 'outdated');
    const item = extractClipTelemetry(state, index, box, statusBox, status, {
      stale: stale || isDisabled,
      prevIndex,
      adjacentPrevIndex,
      isRendered: isDisabled ? false : rendered,
    });
    item.disabled = isDisabled;
    if (isDisabled) {
      item.seamHealth = {
        level: 'neutral',
        visible: false,
        label: 'Disabled clip',
        reasons: [],
      };
    }
    return item;
  });

  let globalSceneCounter = 0;
  for (const indices of trackOrderList) {
    const enabledIndices = [];
    for (const idx of indices) {
      const it = items[idx];
      if (it.disabled) {
        it.sceneNumber = 0;
        it.sceneIndices = [];
        it.posInScene = 0;
        it.sceneLength = 0;
        it.cumulativeLuma = 0;
        it.driftScore = 0;
        it.showBadge = false;
        it.badgeLevel = 'green';
        it.sparkline = { lumaValues: [0], driftValues: [0], activeIndex: 0, hasDriftCurve: false };
        it.shortReadout = 'Off';
        it.scorecard = buildScorecard(it);
        it.signature = `disabled~${it.boxId}`;
      } else {
        enabledIndices.push(idx);
      }
    }

    const scenes = [];
    for (const idx of enabledIndices) {
      const it = items[idx];
      if (!scenes.length || it.joinKind === 'new_scene') {
        scenes.push([idx]);
      } else {
        scenes[scenes.length - 1].push(idx);
      }
    }

    for (const sceneIndices of scenes) {
      globalSceneCounter += 1;
      const sceneNumber = globalSceneCounter;
      const sceneHasTelemetry = sceneIndices.some((idx) => items[idx].hasCheck);
      let runningLuma = 0;
      const lumaValues = [];
      const driftValues = [];

      sceneIndices.forEach((idx, posInScene) => {
        const it = items[idx];
        const m = it.metrics;
        const parsedWords = parseDriftWordsHint(m.driftWords);
        if (posInScene === 0) {
          runningLuma = 0;
        } else if (m.adjacentLumaStep != null) {
          runningLuma += m.adjacentLumaStep;
        } else if (parsedWords.lumaHint != null) {
          runningLuma = parsedWords.lumaHint;
        }

        const deMag = m.explicitDeltaE != null
          ? m.explicitDeltaE * 0.65
          : Math.max(
              m.adjacentColorStep != null ? m.adjacentColorStep * 0.6 : 0,
              parsedWords.chromaHint * 0.6,
            );
        const texMag = m.driftTextureRatio != null && m.driftTextureRatio > 1
          ? (m.driftTextureRatio - 1) * 18
          : parsedWords.grainHint;
        const vigMag = m.vignette != null && m.vignette >= 0.06 ? m.vignette * 28 : 0;
        const driftScore = posInScene === 0 && !it.amberReasons.length && !it.redReasons.length
          ? 0
          : Number(Math.min(CONTINUITY_THRESHOLDS.SPARKLINE_FULL_SCALE_LUMA, Math.max(deMag, texMag, vigMag)).toFixed(2));

        it.sceneNumber = sceneNumber;
        it.sceneIndices = sceneIndices;
        it.posInScene = posInScene;
        it.sceneLength = sceneIndices.length;
        it.cumulativeLuma = Number(runningLuma.toFixed(2));
        it.driftScore = driftScore;
        lumaValues.push(it.cumulativeLuma);
        driftValues.push(driftScore);
      });

      const hasAnyDrift = driftValues.some((v) => v >= 0.75);

      sceneIndices.forEach((idx, posInScene) => {
        const it = items[idx];
        const isCheckedSceneAnchor = posInScene === 0 && it.isRendered && sceneIndices.length > 1 && sceneHasTelemetry;
        const showBadge = Boolean(
          it.hasCheck
          || it.seamHealth.visible
          || (posInScene === 0 && (it.redReasons.length > 0 || it.amberReasons.length > 0))
          || isCheckedSceneAnchor,
        );
        const badgeLevel = it.redReasons.length > 0
          ? 'red'
          : (it.amberReasons.length > 0 ? 'amber' : 'green');

        it.showBadge = showBadge;
        it.badgeLevel = badgeLevel;
        it.sparkline = {
          lumaValues,
          driftValues,
          activeIndex: posInScene,
          hasDriftCurve: hasAnyDrift,
        };
        it.shortReadout = chooseShortReadout(it, it.cumulativeLuma);
        it.scorecard = buildScorecard(it);
        it.signature = [
          showBadge ? 1 : 0,
          badgeLevel,
          it.seamHealth.level,
          it.seamHealth.visible ? 1 : 0,
          it.shortReadout,
          lumaValues.join(','),
          driftValues.join(','),
          it.scorecard.titleText,
        ].join('~');
      });
    }
  }

  return items;
}

export function computeSparklineGeometry(sparkline, { width = 26, height = 11 } = {}) {
  const luma = Array.isArray(sparkline?.lumaValues) && sparkline.lumaValues.length
    ? sparkline.lumaValues
    : [0];
  const drift = Array.isArray(sparkline?.driftValues) && sparkline.driftValues.length === luma.length
    ? sparkline.driftValues
    : luma.map(() => 0);
  const count = luma.length;
  const activeIdx = Math.max(0, Math.min(count - 1, Number(sparkline?.activeIndex) || 0));
  const padX = 2.2;
  const padY = 1.6;
  const plotW = Math.max(2, width - padX * 2);
  const halfH = Math.max(1.5, (height - padY * 2) / 2);
  const midY = Number((height / 2).toFixed(2));
  const fullScale = CONTINUITY_THRESHOLDS.SPARKLINE_FULL_SCALE_LUMA;

  const xAt = (i) => {
    if (count <= 1) return Number((width / 2).toFixed(2));
    return Number((padX + (i / (count - 1)) * plotW).toFixed(2));
  };
  const yForLuma = (val) => {
    const clamped = Math.max(-fullScale, Math.min(fullScale, Number(val) || 0));
    return Number((midY - (clamped / fullScale) * halfH).toFixed(2));
  };
  const yForDrift = (val) => {
    const clamped = Math.max(0, Math.min(fullScale, Number(val) || 0));
    return Number((midY - (clamped / fullScale) * halfH).toFixed(2));
  };

  const lumaCoords = count === 1
    ? [[Number(padX.toFixed(2)), yForLuma(luma[0])], [Number((width - padX).toFixed(2)), yForLuma(luma[0])]]
    : luma.map((v, i) => [xAt(i), yForLuma(v)]);

  const driftCoords = count === 1
    ? [[Number(padX.toFixed(2)), yForDrift(drift[0])], [Number((width - padX).toFixed(2)), yForDrift(drift[0])]]
    : drift.map((v, i) => [xAt(i), yForDrift(v)]);

  const bandHalf = Number(((CONTINUITY_THRESHOLDS.LIGHTNESS_STEP / fullScale) * halfH).toFixed(2));

  return {
    width,
    height,
    midY,
    padX: Number(padX.toFixed(2)),
    safeBand: {
      x: Number(padX.toFixed(2)),
      y: Number((midY - bandHalf).toFixed(2)),
      width: Number(plotW.toFixed(2)),
      height: Number((bandHalf * 2).toFixed(2)),
    },
    lumaPoints: lumaCoords.map(([x, y]) => `${x},${y}`).join(' '),
    driftPoints: driftCoords.map(([x, y]) => `${x},${y}`).join(' '),
    hasDriftCurve: Boolean(sparkline?.hasDriftCurve),
    cursor: {
      cx: xAt(activeIdx),
      cy: yForLuma(luma[activeIdx]),
      r: 1.75,
    },
  };
}

// Singleton non-interactive floating Continuity Scorecard HUD portal (zero keyboard capture, escapes overflow:hidden).
let scorecardEl = null;
let activeAnchor = null;
let portalDismissDoc = null;

export function hideContinuityScorecard() {
  if (activeAnchor) {
    if (activeAnchor.dataset?.nativeTitle && !activeAnchor.getAttribute('title')) {
      activeAnchor.title = activeAnchor.dataset.nativeTitle;
    }
    delete activeAnchor.dataset?.nativeTitle;
    activeAnchor = null;
  }
  if (scorecardEl) scorecardEl.hidden = true;
}

function attachPortalDismissListeners() {
  if (typeof document === 'undefined' || portalDismissDoc === document) return;
  portalDismissDoc = document;
  const dismissIfOpen = () => {
    if (scorecardEl && !scorecardEl.hidden) hideContinuityScorecard();
  };
  const dismissOnEscape = (event) => {
    if (scorecardEl && !scorecardEl.hidden && (event?.key === 'Escape' || event?.code === 'Escape')) {
      hideContinuityScorecard();
    }
  };
  document.addEventListener?.('scroll', dismissIfOpen, true);
  document.addEventListener?.('wheel', dismissIfOpen, { capture: true, passive: true });
  document.addEventListener?.('pointerdown', dismissIfOpen, true);
  document.addEventListener?.('keydown', dismissOnEscape, true);
}

function ensureScorecardPortal() {
  if (typeof document === 'undefined' || !document.body) return null;
  injectContinuityBadgeStyles();
  attachPortalDismissListeners();
  if (scorecardEl && scorecardEl.parentNode === document.body) return scorecardEl;
  scorecardEl = el('div', 'h3chb-scorecard');
  scorecardEl.setAttribute('data-h3c-surface', '');
  scorecardEl.setAttribute('role', 'tooltip');
  scorecardEl.hidden = true;
  document.body.append(scorecardEl);
  return scorecardEl;
}

function renderScorecardDom(portal, payload) {
  const sc = payload.scorecard;
  const tones = payload.tones ?? {};
  const head = el('div', 'h3chb-sc-head');
  head.append(
    el('span', `h3chb-seam-dot is-${payload.dotTone}`),
    el('span', 'h3chb-sc-title', sc.heading),
    el('span', `h3chb-sc-verdict tone-${payload.badgeLevel}`, sc.verdict),
  );

  const grid = el('div', 'h3chb-sc-grid');
  const addRow = (key, value, tone = '') => {
    grid.append(
      el('span', 'h3chb-sc-key', key),
      el('span', `h3chb-sc-val${tone ? ` ${tone}` : ''}`, value),
    );
  };

  addRow('Seam', sc.seamStatus, tones.seam || '');
  addRow(SEAM_METRIC_COPY.brightnessShiftLabel, sc.deltaLuma, tones.luma || '');
  addRow('Drift', sc.drift, tones.drift || '');
  addRow('Contrast', sc.contrastRatio, tones.contrast || '');
  addRow('Vignette', sc.vignette, tones.vignette || '');
  if (sc.crackle) addRow('Crackle', sc.crackle, 'is-warn');
  if (payload.motionText) addRow('Motion', payload.motionText, 'is-warn');

  const children = [head, grid];
  if (Array.isArray(sc.notes) && sc.notes.length > 0) {
    const notesEl = el('div', `h3chb-sc-notes${payload.badgeLevel === 'red' ? ' is-bad' : ''}`);
    for (const note of sc.notes) notesEl.append(el('div', null, note));
    children.push(notesEl);
  }
  children.push(el('div', 'h3chb-sc-foot', 'Click to open Continuity check'));
  portal.replaceChildren(...children);
}

function buildScorecardPayload(report) {
  const m = report.metrics;
  return {
    badgeLevel: report.badgeLevel,
    dotTone: report.seamHealth.visible ? report.seamHealth.level : report.badgeLevel,
    scorecard: report.scorecard,
    motionText: m.speedFlagged && m.speedRatio != null ? `${m.speedRatio.toFixed(2)}x` : '',
    tones: {
      seam: report.seamHealth.level === 'red'
        ? 'is-bad'
        : (report.seamHealth.level === 'amber' ? 'is-warn' : (report.seamHealth.level === 'green' ? 'is-ok' : '')),
      luma: m.adjacentLumaStep != null && Math.abs(m.adjacentLumaStep) >= CONTINUITY_THRESHOLDS.SEVERE_LIGHTNESS_STEP
        ? 'is-bad'
        : (m.adjacentLumaStep != null && Math.abs(m.adjacentLumaStep) >= CONTINUITY_THRESHOLDS.LIGHTNESS_STEP ? 'is-warn' : ''),
      drift: m.driftFlagged ? 'is-warn' : (report.hasCheck ? 'is-ok' : ''),
      contrast: m.contrastDropRatio != null && m.contrastDropRatio < CONTINUITY_THRESHOLDS.SEVERE_CONTRAST_RATIO
        ? 'is-bad'
        : (m.contrastDropRatio != null && m.contrastDropRatio < CONTINUITY_THRESHOLDS.CONTRAST_FLASH_RATIO ? 'is-warn' : ''),
      vignette: (m.vignette != null && m.vignette >= CONTINUITY_THRESHOLDS.VIGNETTE_THRESHOLD)
        || (m.vignetteStep != null && Math.abs(m.vignetteStep) >= CONTINUITY_THRESHOLDS.VIGNETTE_STEP)
        ? 'is-warn'
        : '',
    },
  };
}

function readLiveScorecardPayload(anchor, fallbackPayload) {
  const raw = anchor?.dataset?.scorecardJson;
  if (typeof raw === 'string' && raw) {
    try { return JSON.parse(raw); } catch { /* fall back */ }
  }
  return fallbackPayload;
}

function showContinuityScorecard(anchor, fallbackPayload, { suppressNativeTitle = false } = {}) {
  const rect = anchor?.getBoundingClientRect?.();
  if (!rect || !(rect.width > 0 && rect.height > 0)) return;
  // In fake_dom unit tests every element returns the default 1200x700 viewport rect; keep native title intact there.
  const vw = typeof globalThis.innerWidth === 'number' && globalThis.innerWidth > 0 ? globalThis.innerWidth : 1280;
  const vh = typeof globalThis.innerHeight === 'number' && globalThis.innerHeight > 0 ? globalThis.innerHeight : 800;
  if (rect.width >= 300 && rect.height >= 200) return;

  const payload = readLiveScorecardPayload(anchor, fallbackPayload);
  if (!payload?.scorecard) return;
  const portal = ensureScorecardPortal();
  if (!portal) return;
  if (activeAnchor && activeAnchor !== anchor) hideContinuityScorecard();

  renderScorecardDom(portal, payload);
  portal.hidden = false;
  activeAnchor = anchor;
  if (suppressNativeTitle && anchor.title) {
    anchor.dataset.nativeTitle = anchor.title;
    anchor.removeAttribute('title');
  }

  const cardRect = portal.getBoundingClientRect?.() ?? { width: 252, height: 156 };
  const cardW = cardRect.width > 0 && cardRect.width < 600 ? cardRect.width : 252;
  const cardH = cardRect.height > 0 && cardRect.height < 500 ? cardRect.height : 156;
  const centerX = rect.left + rect.width / 2;
  const left = Math.max(8, Math.min(vw - cardW - 8, Math.round(centerX - cardW / 2)));
  const placeAbove = rect.top >= cardH + 14;
  const top = placeAbove
    ? Math.max(8, Math.round(rect.top - cardH - 7))
    : Math.min(vh - cardH - 8, Math.round(rect.bottom + 7));
  portal.style.left = `${left}px`;
  portal.style.top = `${top}px`;
}

export function decorateJoinPillContinuity(pill, report) {
  if (!pill || !report) return pill;
  injectContinuityBadgeStyles();
  const level = report.seamHealth.level;
  pill.dataset.seamHealth = level;
  pill.classList.toggle('is-seam-green', level === 'green');
  pill.classList.toggle('is-seam-amber', level === 'amber');
  pill.classList.toggle('is-seam-red', level === 'red');

  const joinDot = [...(pill.children ?? [])].find((c) => c.classList?.contains?.('h3cet-join-dot'));
  if (report.seamHealth.visible) {
    if (joinDot) {
      // Recolor the existing single join dot in place so Expanded Timeline never renders duplicate "• • Cut •" dots.
      joinDot.classList.add('h3chb-seam-dot');
      joinDot.classList.toggle('is-green', level === 'green');
      joinDot.classList.toggle('is-amber', level === 'amber');
      joinDot.classList.toggle('is-red', level === 'red');
    } else {
      const existingStandalone = [...(pill.children ?? [])].find((c) => c.classList?.contains?.('h3chb-seam-dot'));
      const dot = existingStandalone ?? el('span', 'h3chb-seam-dot');
      dot.classList.toggle('is-green', level === 'green');
      dot.classList.toggle('is-amber', level === 'amber');
      dot.classList.toggle('is-red', level === 'red');
      dot.setAttribute('aria-hidden', 'true');
      if (!existingStandalone) pill.prepend(dot);
    }
    const lumaNote = report.metrics.adjacentLumaStep != null
      ? ` (Δ${formatSigned(report.metrics.adjacentLumaStep, 1)} L*)`
      : '';
    if (pill.title) {
      pill.title = `${pill.title} · Seam: ${report.seamHealth.label}${lumaNote}`;
    }
  } else if (joinDot) {
    joinDot.classList.remove('h3chb-seam-dot', 'is-green', 'is-amber', 'is-red');
  }
  return pill;
}

export function createContinuityBadge(report, {
  variant = 'expanded',
  compact = false,
  onNavigate = null,
} = {}) {
  if (activeAnchor && !activeAnchor.isConnected) hideContinuityScorecard();
  if (!report || !report.showBadge) return null;
  injectContinuityBadgeStyles();

  const isExpanded = variant === 'expanded';
  const width = isExpanded ? 26 : 24;
  const height = isExpanded ? 11 : 10;
  const geom = computeSparklineGeometry(report.sparkline, { width, height });

  const pill = el(
    'button',
    `h3chb-pill is-${variant} tone-${report.badgeLevel}${compact ? ' is-tight' : ''}`,
  );
  const scorecardPayload = buildScorecardPayload(report);
  pill.type = 'button';
  pill.dataset.continuityBadge = report.boxId;
  pill.dataset.continuityHealth = report.badgeLevel;
  pill.dataset.seamHealth = report.seamHealth.level;
  pill.dataset.clipIndex = String(report.index);
  pill.dataset.scorecardJson = JSON.stringify(scorecardPayload);
  pill.setAttribute('aria-label', report.scorecard.ariaLabel);
  pill.title = report.scorecard.titleText;

  // Constant 3-child DOM shape ([seamDot, sparkSvg, readoutSpan]) so `replaceChanged` patches in place with 0 churn!
  const dotTone = report.seamHealth.visible ? report.seamHealth.level : report.badgeLevel;
  const seamDot = el('span', `h3chb-seam-dot is-${dotTone}`);
  seamDot.setAttribute('aria-hidden', 'true');
  seamDot.hidden = !report.seamHealth.visible;

  const svg = svgEl('svg', {
    class: 'h3chb-spark',
    viewBox: `0 0 ${geom.width} ${geom.height}`,
    width: geom.width,
    height: geom.height,
    'aria-hidden': 'true',
    focusable: 'false',
  });
  const bandRect = svgEl('rect', {
    class: 'h3chb-spark-band',
    x: geom.safeBand.x,
    y: geom.safeBand.y,
    width: geom.safeBand.width,
    height: geom.safeBand.height,
    rx: 1,
    fill: 'currentColor',
    opacity: '0.11',
  });
  const zeroLine = svgEl('line', {
    class: 'h3chb-spark-zero',
    x1: geom.padX,
    y1: geom.midY,
    x2: Number((geom.width - geom.padX).toFixed(2)),
    y2: geom.midY,
    stroke: 'currentColor',
    'stroke-width': '0.75',
    'stroke-dasharray': '1.5 1.5',
    opacity: '0.34',
  });
  const driftPoly = svgEl('polyline', {
    class: 'h3chb-spark-drift',
    points: geom.driftPoints,
    fill: 'none',
    stroke: 'var(--h3c-purple-text)',
    'stroke-width': '0.95',
    'stroke-linecap': 'round',
    'stroke-linejoin': 'round',
    opacity: geom.hasDriftCurve ? '0.78' : '0',
  });
  const lumaPoly = svgEl('polyline', {
    class: 'h3chb-spark-luma',
    points: geom.lumaPoints,
    fill: 'none',
    stroke: 'currentColor',
    'stroke-width': '1.3',
    'stroke-linecap': 'round',
    'stroke-linejoin': 'round',
  });
  const cursorDot = svgEl('circle', {
    class: 'h3chb-spark-cursor',
    cx: geom.cursor.cx,
    cy: geom.cursor.cy,
    r: geom.cursor.r,
    fill: 'currentColor',
  });
  svg.append(bandRect, zeroLine, driftPoly, lumaPoly, cursorDot);

  const readout = el('span', 'h3chb-readout', report.shortReadout || '0.0');
  pill.append(seamDot, svg, readout);

  pill.addEventListener('pointerdown', (event) => {
    event.stopPropagation?.();
  });
  pill.addEventListener('pointerenter', () => {
    showContinuityScorecard(pill, scorecardPayload, { suppressNativeTitle: true });
  });
  pill.addEventListener('pointerleave', () => {
    if (activeAnchor === pill) hideContinuityScorecard();
  });
  pill.addEventListener('focus', () => {
    showContinuityScorecard(pill, scorecardPayload, { suppressNativeTitle: false });
  });
  pill.addEventListener('blur', () => {
    if (activeAnchor === pill) hideContinuityScorecard();
  });
  pill.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' || event.key === ' ' || event.code === 'Space') {
      event.preventDefault?.();
      event.stopPropagation?.();
      pill.click();
    }
  });
  pill.addEventListener('click', (event) => {
    event.preventDefault?.();
    event.stopPropagation?.();
    hideContinuityScorecard();
    const liveIdx = Number(pill.dataset?.clipIndex);
    if (typeof onNavigate === 'function') {
      onNavigate(Number.isInteger(liveIdx) && liveIdx >= 0 ? liveIdx : report.index, event);
    }
  });

  return pill;
}

export function openClipContinuityPanel(editor, index, { expandedTimeline = null } = {}) {
  hideContinuityScorecard();
  if (!editor?.state?.boxes?.[index]) return false;
  const box = editor.state.boxes[index];

  if (expandedTimeline) {
    expandedTimeline._stopInlineVideo?.();
  }
  if (editor.trackEditor && box.track) {
    editor.trackEditor.selectedTrack = box.track;
  }

  if (editor.selected !== index || (editor.selectedIds?.size ?? 0) > 1) {
    editor.select?.(index);
  }
  if (editor.selected !== index) return false;
  if (editor.picked) {
    editor.pick?.(box.id);
  }

  if (expandedTimeline && typeof expandedTimeline._minimizeTo === 'function') {
    expandedTimeline._minimizeTo({ tab: 'takes', page: 'box' });
  } else {
    editor.setTab?.('takes');
    const eventTarget = editor.trackEl ?? editor.root;
    if (eventTarget && typeof CustomEvent === 'function') {
      eventTarget.dispatchEvent?.(new CustomEvent('h3c-show-page', { bubbles: true, detail: { page: 'box' } }));
    }
    editor.inspect?.({ kind: 'clip', box: box.id });
  }

  // Ensure Takes tab is active (even in standalone node face without Studio listener) and scroll Continuity check in view.
  if (editor.activeTab !== 'takes') editor.setTab?.('takes');
  if (editor.continuityDetails && !editor.checks?.root?.hidden && !editor.continuityDetails.open) {
    editor.continuityDetails.set(true);
  }
  const targetEl = (!editor.checks?.root?.hidden ? editor.checks?.root : null) ?? editor.continuityDetails?.root;
  targetEl?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' });
  return true;
}
